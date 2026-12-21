"""Stall watchdog for a ComfyUI job (in a test a character-sheet job hung 11 min after "MiniMaxH3Image
prepared for dynamic VRAM loading" with the CPU idle and the GPU at 14 % / 1.3 W, and nobody was told).

A job counts as stalled when, for stall_s seconds, ALL activity signals we can read are quiet:
  - ComfyUI's own events for this prompt (websocket: executing / progress / executed / cached), read on a small listener thread;
  - the GPU (nvidia-smi utilization >= GPU_BUSY_PCT %);
  - the ComfyUI process's CPU time (>= CPU_BUSY of one core: loading a model from disk keeps it busy, a hang does not).
A signal we cannot read on this computer is left out; when none can be read the watchdog never fires (old behaviour).
Standard library only. Reads only; the caller decides what to do (interrupt its own prompt, retry once, tell the user)."""
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse

STALL_MIN = float(os.environ.get("H3R_STALL_MIN", "5") or 5)    # minutes of full quiet before a job counts as stalled
GPU_BUSY_PCT = 40
CPU_BUSY = 0.15                                                    # share of one core
SAMPLE_S = 20                                                      # GPU / CPU are read at most this often


class Stalled(RuntimeError):
    """The job showed no activity for stall_s seconds (see the module text)."""


def _ws_connect(host, port, path, timeout=5):
    """A minimal websocket client handshake (RFC 6455) on a plain socket; returns the socket or raises."""
    s = socket.create_connection((host, port), timeout=timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = s.recv(4096)
        if not chunk:
            raise OSError("websocket closed during the handshake")
        head += chunk
    if b" 101 " not in head.split(b"\r\n", 1)[0]:
        raise OSError("no websocket upgrade: " + head.split(b"\r\n", 1)[0].decode(errors="replace"))
    return s, head.split(b"\r\n\r\n", 1)[1]


def _ws_frames(s, buf=b""):
    """Yield (opcode, payload) of server frames (unmasked); answers pings."""
    def need(n):
        nonlocal buf
        while len(buf) < n:
            chunk = s.recv(65536)
            if not chunk:
                raise OSError("websocket closed")
            buf += chunk
        out, buf = buf[:n], buf[n:]
        return out
    while True:
        b0, b1 = need(2)
        op, ln = b0 & 0x0F, b1 & 0x7F
        if ln == 126:
            ln = int.from_bytes(need(2), "big")
        elif ln == 127:
            ln = int.from_bytes(need(8), "big")
        mask = need(4) if b1 & 0x80 else None
        data = need(ln)
        if mask:
            data = bytes(c ^ mask[i % 4] for i, c in enumerate(data))
        if op == 9:                                    # ping -> pong (client frames are masked)
            m = os.urandom(4)
            s.sendall(bytes([0x8A, 0x80 | len(data)]) + m + bytes(c ^ m[i % 4] for i, c in enumerate(data)))
            continue
        if op == 8:
            return
        yield op, data


def gpu_busy():
    """True / False from nvidia-smi (any GPU at >= GPU_BUSY_PCT %), None when it cannot be read."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return None
    try:
        out = subprocess.run([smi, "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=15).stdout
        vals = [float(x) for x in out.split() if re.fullmatch(r"\d+(\.\d+)?", x)]
        return max(vals) >= GPU_BUSY_PCT if vals else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def port_pid(port):
    """The process id listening on a local TCP port, or None."""
    try:
        if os.name == "nt":
            out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=20).stdout
            for l in out.splitlines():
                p = l.split()
                if len(p) >= 5 and p[3].upper() == "LISTENING" and p[1].rsplit(":", 1)[-1] == str(port):
                    return int(p[4])
            return None
        inodes = set()
        for f in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                for l in open(f).read().splitlines()[1:]:
                    p = l.split()
                    if p[3] == "0A" and int(p[1].rsplit(":", 1)[1], 16) == int(port):
                        inodes.add(p[9])
            except OSError:
                pass
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                for fd in os.listdir(f"/proc/{d}/fd"):
                    t = os.readlink(f"/proc/{d}/fd/{fd}")
                    if t.startswith("socket:[") and t[8:-1] in inodes:
                        return int(d)
            except OSError:
                continue
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return None


def cpu_seconds(pid):
    """CPU time (user + system, seconds) a process used so far, or None."""
    if not pid:
        return None
    try:
        if os.name == "nt":
            out = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-Process -Id {int(pid)}).TotalProcessorTime.TotalSeconds"],
                                 capture_output=True, text=True, timeout=20).stdout.strip().replace(",", ".")
            return float(out) if out else None
        f = open(f"/proc/{int(pid)}/stat").read().rsplit(")", 1)[1].split()
        return (int(f[11]) + int(f[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


STAGE_HOOK = None        # callable(text): the studio shows the job's stage live (MCP progress); None = quiet
STAGE_WORDS = (("Loader", "loading the model (the first job after a start, or after another kind of job, takes longer)"),
               ("Conditioning", "reading the reference pictures and the description"),
               ("TextEncode", "reading the description"), ("Sampler", "drawing"), ("KSampler", "drawing"),
               ("VAEDecode", "finishing"), ("VAEEncode", "reading the reference pictures"), ("Save", "saving"))


def stages_for(api):
    """{node id: plain stage words} for the nodes of a graph that take time (by class name; others say nothing)."""
    out = {}
    for nid, n in (api or {}).items():
        ct = str((n or {}).get("class_type", ""))
        for part, words in STAGE_WORDS:
            if part.lower() in ct.lower():
                out[str(nid)] = words
                break
    return out


class Watch:
    """Watch one prompt on one ComfyUI. Call poll() in the wait loop: returns the quiet seconds; raises Stalled past stall_s."""

    def __init__(self, base, prompt_id, client_id, stall_s=None, gpu=None, cpu=None, pid_of=None, ws=True, stages=None):
        self.stages, self._said = stages or {}, None
        gpu, cpu, pid_of = gpu or gpu_busy, cpu or cpu_seconds, pid_of or port_pid
        u = urllib.parse.urlparse(base)
        self.host, self.port, self.pid = u.hostname, u.port or 80, str(prompt_id)
        self.stall_s = float(stall_s if stall_s is not None else STALL_MIN * 60)
        self.t_act = time.time()
        self.t_progress = time.time()   # the job's own events only (a computer swapping memory keeps the CPU busy)
        self.signals = set()            # what we could read: ws / gpu / cpu
        self.last_event = None
        self.server_silent = None        # set by the caller when the server stops answering HTTP
        self._gpu, self._cpu, self._next = gpu, cpu, 0.0
        self._cpid = pid_of(self.port) if pid_of else None
        self._cpu0 = (time.time(), self._cpu(self._cpid)) if self._cpid else None
        if self._cpu0 and self._cpu0[1] is None:
            self._cpu0 = None
        self._stop = False
        self._sock = None
        if ws:
            threading.Thread(target=self._listen, args=(client_id,), daemon=True, name="h3r-watchdog-ws").start()

    def _listen(self, client_id):
        try:
            self._sock, rest = _ws_connect(self.host, self.port, "/ws?clientId=" + urllib.parse.quote(str(client_id)))
            self._sock.settimeout(None)
            self.signals.add("ws")
            for op, data in _ws_frames(self._sock, rest):
                if self._stop:
                    break
                if op != 1:
                    self.t_act = self.t_progress = time.time()       # binary frames are previews of the running sampler
                    continue
                try:
                    msg = json.loads(data)
                except ValueError:
                    continue
                d = msg.get("data") or {}
                if str(d.get("prompt_id", "")) == self.pid or (msg.get("type") in ("progress", "progress_state") and not d.get("prompt_id")):
                    self.t_act = self.t_progress = time.time()
                    self.last_event = msg.get("type")
                    self._stage(msg.get("type"), d)
        except (OSError, ValueError):
            self.signals.discard("ws")

    def _stage(self, kind, d):
        """Tell the studio the stage in plain words: a node that takes time starts, or the sampler's step i of n."""
        if not STAGE_HOOK:
            return
        say = None
        if kind == "executing" and d.get("node") is not None:
            say = self.stages.get(str(d.get("node")))
        elif kind == "progress" and d.get("max"):
            w = self.stages.get(str(d.get("node")), "drawing")
            say = f"{w}: step {int(d.get('value', 0))} of {int(d['max'])}"
        if say and say != self._said:
            self._said = say
            try:
                STAGE_HOOK(say)
            except Exception:  # noqa: BLE001
                pass

    def poll(self):
        now = time.time()
        if now >= self._next:
            self._next = now + SAMPLE_S
            g = self._gpu() if self._gpu else None
            if g is not None:
                self.signals.add("gpu")
                if g:
                    self.t_act = now
            if self._cpu0:
                c = self._cpu(self._cpid)
                if c is not None:
                    self.signals.add("cpu")
                    t_prev, c_prev = self._cpu0
                    if (c - c_prev) / max(now - t_prev, 1e-6) >= CPU_BUSY:
                        self.t_act = now
                    self._cpu0 = (now, c)
        quiet = now - self.t_act
        limit = self.stall_s * (1 if self.signals - {"ws"} else 2)   # events only (no GPU / CPU reading): twice as patient
        if self.signals and quiet > limit:
            raise Stalled(f"no activity for {round(quiet / 60, 1)} min (watched: {', '.join(sorted(self.signals))})")
        return quiet

    def close(self):
        self._stop = True
        try:
            if self._sock:
                self._sock.close()
        except OSError:
            pass


STALL_HELP = ("Please restart ComfyUI (close its window and start it again the way you usually do), then tell me to try again. "
              "Nothing is lost.")


def interrupt_own(base, pid, wait_s=60):
    """Stop ONE prompt by its id (running: /interrupt with the id; waiting: delete it from the queue). True when ComfyUI let go."""
    import urllib.request
    def get(path):
        return json.loads(urllib.request.urlopen(base + path, timeout=10).read())
    def ids(q, keys):
        return [str(it[1]) for k in keys for it in (q.get(k) or []) if len(it) > 1]
    try:
        q = get("/queue")
        if pid in ids(q, ("queue_running",)):
            body, path = {"prompt_id": pid}, "/interrupt"
        elif pid in ids(q, ("queue_pending",)):
            body, path = {"delete": [pid]}, "/queue"
        else:
            return True
        urllib.request.urlopen(urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                                      headers={"Content-Type": "application/json"}), timeout=15).read()
        t0 = time.time()
        while time.time() - t0 < wait_s:
            time.sleep(3)
            if pid not in ids(get("/queue"), ("queue_running", "queue_pending")):
                return True
    except (OSError, ValueError):
        return False
    return False



# (ComfyUI was restarted while create_character waited; the studio waited 831 s and
# said "TimeoutError: timed out"). Two cases are told at once instead of after the stall time:
#  - nothing listens on the port any more (connection refused GONE_REFUSED times in a row, ~12 s): ComfyUI has stopped;
#  - ComfyUI answers but knows the job nowhere (not running, not waiting, no history) GONE_LOST times in a row: it was restarted
#    and lost the job -> queued once more by the caller.
GONE_REFUSED = 3
GONE_LOST = 3
GONE_HELP = ("ComfyUI has stopped (its window was closed or it crashed). Start it again the way you usually do, then tell me to try "
             "again; nothing is lost, the job stays planned.")


class ServerGone(RuntimeError):
    """Nothing listens on the ComfyUI port any more."""


class JobLost(RuntimeError):
    """ComfyUI answers but has no trace of our job (it was restarted)."""


class UserStopped(RuntimeError):
    """(The user cleared the queue / pressed Cancel): the job was interrupted or taken out of ComfyUI's queue
    while ComfyUI kept running. No retry, no next take."""


USER_STOPPED = "stopped by the user in ComfyUI (Cancel / queue cleared); nothing more is rendered for it"


def refused(e):
    """True for 'nothing listens on this port' (also wrapped in urllib's URLError; Windows error 10061)."""
    r = getattr(e, "reason", e)
    return isinstance(r, ConnectionRefusedError) or getattr(r, "winerror", None) == 10061 or getattr(r, "errno", None) in (111, 61, 10061)


def job_known(base, pid, http):
    """True when ComfyUI's queue (running or waiting) holds the job; None when the queue cannot be read."""
    try:
        q = json.loads(http(f"{base}/queue"))
    except Exception:  # noqa: BLE001
        return None
    return any(len(x) > 1 and x[1] == pid for x in (q.get("queue_running") or []) + (q.get("queue_pending") or []))


class Gone:
    """Counts the two 'gone' signs for one job; call refused_once / no_history_once in the wait loop."""

    def __init__(self, base, pid, http):
        self.base, self.pid, self.http, self.ref, self.lost, self.down = base, pid, http, 0, 0, False

    def ok(self):
        self.ref = 0

    def refused_once(self, e):
        if not refused(e):
            return False
        self.ref += 1
        self.down = True            # the server was seen down during this job: a missing job afterwards means a restart
        if self.ref >= GONE_REFUSED:
            raise ServerGone(GONE_HELP)
        return True

    def no_history_once(self):
        self.ref = 0
        k = job_known(self.base, self.pid, self.http)
        self.lost = self.lost + 1 if k is False else 0
        if self.lost >= GONE_LOST:
            if not self.down:       # ComfyUI stayed up, so someone took the job out of its queue
                raise UserStopped(USER_STOPPED)
            raise JobLost("ComfyUI was restarted and lost the job")


def queue_and_wait(base, api, client_id, http, timeout_s=1800, poll_s=2, kinds=("images",), notes=None, live=True, _retry=False):
    """Queue a job and wait for its output files, with the stall watchdog: a stall stops only this job and tries once more
    (a plain note goes into notes); a second stall, or a ComfyUI that does not let go, raises RuntimeError with the restart advice.
    http(url, data=None, timeout=...) is the caller's guarded HTTP function."""
    resp = json.loads(http(base + "/prompt", {"prompt": api, "client_id": client_id}))
    if resp.get("node_errors"):
        raise RuntimeError("ComfyUI refused part of the job: " + json.dumps(resp["node_errors"])[:700])
    pid, t0 = resp["prompt_id"], time.time()
    w = Watch(base, pid, client_id, stages=stages_for(api)) if (live and STALL_MIN > 0) else None
    g = Gone(base, pid, http)
    try:
        while time.time() - t0 < timeout_s:
            time.sleep(poll_s)
            try:
                h = json.loads(http(f"{base}/history/{pid}")).get(pid)
                g.ok()
            except (OSError, ValueError) as e:      # includes timeouts: a server that stops answering counts as quiet
                if g.refused_once(e):
                    continue
                if w:
                    w.poll()
                if not w or not w.signals:
                    raise
                w.server_silent = type(e).__name__
                continue
            if not h:
                g.no_history_once()
                if w:
                    w.poll()
                continue
            st = h.get("status", {})
            if st.get("status_str") == "error":
                if any(m and m[0] == "execution_interrupted" for m in st.get("messages", [])):
                    raise UserStopped(USER_STOPPED)
                msgs = [m for m in st.get("messages", []) if m and m[0] == "execution_error"]
                raise RuntimeError("ComfyUI error: " + (msgs[0][1].get("exception_message", "")[:400] if msgs else "unknown"))
            if st.get("completed"):
                files = [{"filename": it["filename"], "subfolder": it.get("subfolder", ""), "type": it.get("type", "output")}
                         for o in h.get("outputs", {}).values() for k in kinds for it in o.get(k, [])]
                return files, round(time.time() - t0, 1)
    except JobLost:
        if not _retry:
            if notes is not None:
                notes.append("ComfyUI was restarted while this was being made, so I started it again.")
            return queue_and_wait(base, api, client_id, http, timeout_s, poll_s, kinds, notes, live, _retry=True)
        raise RuntimeError("ComfyUI lost this job twice (it was restarted). Tell me to try again once it is running.") from None
    except Stalled as e:
        if w:
            w.close()
        gone = interrupt_own(base, pid)
        if gone and not _retry:
            if notes is not None:
                notes.append(f"The render stopped responding (no progress, computer idle for {round(STALL_MIN)} min), so I stopped "
                             "it and started it again.")
            return queue_and_wait(base, api, client_id, http, timeout_s, poll_s, kinds, notes, live, _retry=True)
        raise RuntimeError(("The render stopped responding twice. " if gone else "The render stopped responding and ComfyUI does "
                            "not react to a stop. ") + STALL_HELP + f" ({e})") from None
    finally:
        if w:
            w.close()
    raise TimeoutError(f"no result after {timeout_s // 60} min (prompt {pid})")


if __name__ == "__main__":     # a quick look at what this computer offers: python h3r_watchdog.py [port]
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8188
    pid = port_pid(port)
    print({"gpu_busy": gpu_busy(), "comfy_pid": pid, "cpu_seconds": cpu_seconds(pid)})
