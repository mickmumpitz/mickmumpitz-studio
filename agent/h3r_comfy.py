"""Start, stop and restart the ComfyUI the setup knows (shared by the studio and the setup agent).

Only ONE ComfyUI is ever touched: the one whose folder the installer recorded in the films folder (h3r_setup_choices.json),
on the port the studio renders on. A process on that port that does not run from that folder is someone else's and is left
alone. Nothing is updated or deleted; a stop ends the process, a start runs the same Python and start line the user's own
start file uses, in its own window.

(A test film: after one character job Windows had 14 GB of commit left, the agent had to ask the user to close ComfyUI's
window and start it again, and said "restarting ComfyUI is something only you can do".)
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

START_WAIT_S = 240
STOP_WAIT_S = 30


def choices(path):
    """What the installer recorded about the ComfyUI: {} when there is no record or it names no folder."""
    try:
        c = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return c if isinstance(c, dict) and c.get("comfyui_folder") and os.path.isdir(c["comfyui_folder"]) else {}


def _norm(p):
    return os.path.normcase(os.path.abspath(str(p)))


def _under(path, folder):
    try:
        return os.path.commonpath([_norm(path), _norm(folder)]) == _norm(folder)
    except ValueError:                       # another drive
        return False


def home_of(ch):
    """The folder that holds the whole install: the portable's top folder (python_embeded next to ComfyUI), else the code folder."""
    root = ch["comfyui_folder"]
    up = os.path.dirname(root)
    return up if os.path.isdir(os.path.join(up, "python_embeded")) else root


def listener(port):
    """The process that listens on the port: a psutil.Process, None when nothing listens; raises when it cannot be read."""
    import psutil
    for cn in psutil.net_connections(kind="tcp"):
        if cn.laddr and cn.laddr.port == int(port) and cn.status == psutil.CONN_LISTEN and cn.pid:
            return psutil.Process(cn.pid)
    return None


def is_ours(proc, ch):
    """True when the process runs from the recorded ComfyUI: its Python, its working folder or its main.py lies in that install."""
    home = home_of(ch)
    try:
        cand = [proc.exe(), proc.cwd()] + [a for a in proc.cmdline() if a.lower().endswith(".py")]
    except Exception:  # noqa: BLE001
        return False
    out = False
    for c in cand:
        if not c:
            continue
        if not os.path.isabs(c):
            try:
                c = os.path.join(proc.cwd(), c)
            except Exception:  # noqa: BLE001
                continue
        out = out or _under(c, home)
    return out


def up(port, timeout=5):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/system_stats", timeout=timeout).read()
        return True
    except Exception:  # noqa: BLE001
        return False


def queue(port):
    """(running, waiting) job counts, or (None, None) when the server does not answer."""
    try:
        q = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/queue", timeout=10).read())
        return len(q.get("queue_running") or []), len(q.get("queue_pending") or [])
    except Exception:  # noqa: BLE001
        return None, None


def start_command(ch, port):
    """(argv, cwd, how) to start the recorded ComfyUI. From the user's own start file where it has the usual line
    ('python ... main.py ...'), so its options are kept; else the recorded Python with main.py. The browser is not opened
    again, and the port is the studio's."""
    root, py = ch["comfyui_folder"], ch.get("python")
    args, cwd, how = None, root, "its Python with main.py"
    for bat in ch.get("start_with") or []:
        if "cpu" in os.path.basename(bat).lower() and len(ch.get("start_with") or []) > 1:
            continue                                     # run_cpu.bat is never the one to pick when another exists
        try:
            lines = open(bat, encoding="utf-8", errors="replace").read().splitlines()
        except OSError:
            continue
        line = next((x for x in lines if "main.py" in x and not x.strip().lower().startswith(("rem", "::"))), None)
        if not line:
            continue
        parts = re.findall(r'"[^"]*"|\S+', line.strip())
        parts = [p.strip('"') for p in parts]
        i = next((k for k, p in enumerate(parts) if p.lower().endswith("main.py")), None)
        if i is None or i == 0:
            continue
        bdir = os.path.dirname(bat)
        exe = parts[0].lstrip(".\\/")
        exe = parts[0] if os.path.isabs(parts[0]) else os.path.join(bdir, exe)
        if not os.path.isfile(exe):
            exe = py
        if not exe or not os.path.isfile(exe):
            continue
        main = parts[i] if os.path.isabs(parts[i]) else os.path.join(bdir, parts[i].lstrip(".\\/"))
        if not os.path.isfile(main):
            main = os.path.join(root, "main.py")
        args = [exe] + parts[1:i] + [main] + [p for p in parts[i + 1:] if p not in ("pause", "%*")]
        cwd, how = bdir, f"the start line of {os.path.basename(bat)}"
        break
    if args is None:
        if not py or not os.path.isfile(py):
            return None, None, "no Python is recorded for this ComfyUI"
        args = [py, "-s", os.path.join(root, "main.py")]
    if "--port" in args:
        k = args.index("--port")
        if k + 1 < len(args):
            args[k + 1] = str(int(port))
    elif int(port) != 8188:
        args += ["--port", str(int(port))]
    if "--disable-auto-launch" not in args and "--auto-launch" not in args:
        args.append("--disable-auto-launch")
    return args, cwd, how


def state(ch, port):
    """{"known", "running", "ours", "pid", "gb", "jobs_running", "jobs_waiting", "folder"} for the recorded ComfyUI."""
    out = {"known": bool(ch), "folder": ch.get("comfyui_folder") if ch else None, "port": int(port), "running": False,
           "ours": None, "pid": None, "gb": None}
    try:
        p = listener(port)
    except Exception as e:  # noqa: BLE001
        out["unreadable"] = str(e)[:120]
        out["running"] = up(port)
        return out
    if p is None:
        return out
    out.update(running=True, pid=p.pid, ours=bool(ch) and is_ours(p, ch))
    try:
        out["gb"] = round(p.memory_info().rss / 2 ** 30, 1)
    except Exception:  # noqa: BLE001
        pass
    out["jobs_running"], out["jobs_waiting"] = queue(port)
    return out


def stop(ch, port):
    """End the recorded ComfyUI on the port (its process, its children, and the start file's own window). (ok, text)."""
    import psutil
    try:
        p = listener(port)
    except Exception as e:  # noqa: BLE001
        return False, f"the process on port {port} could not be read ({str(e)[:100]})"
    if p is None:
        return True, "it was not running"
    if not is_ours(p, ch):
        return False, (f"the program on port {port} does not run from {ch['comfyui_folder']}: it is another ComfyUI or another "
                       "program, and I leave it alone")
    procs = [p]
    try:
        procs += p.children(recursive=True)
        par = p.parent()
        # the start file's window: cmd.exe (or a shell) that ran one of the recorded start files
        names = [os.path.basename(b).lower() for b in ch.get("start_with") or []]
        if par is not None and par.name().lower() in ("cmd.exe", "sh", "bash") and \
                any(n in " ".join(par.cmdline()).lower() for n in names):
            procs.append(par)
    except Exception:  # noqa: BLE001
        pass
    for x in procs:
        try:
            x.terminate()
        except Exception:  # noqa: BLE001
            pass
    _, alive = psutil.wait_procs(procs, timeout=STOP_WAIT_S)
    for x in alive:
        try:
            x.kill()
        except Exception:  # noqa: BLE001
            pass
    psutil.wait_procs(alive, timeout=10)
    t0 = time.time()
    while time.time() - t0 < 10:
        try:
            if listener(port) is None:
                return True, "stopped"
        except Exception:  # noqa: BLE001
            break
        time.sleep(0.5)
    return (not up(port)), ("stopped" if not up(port) else f"it still answers on port {port}")


def start(ch, port, wait_s=START_WAIT_S, log=None):
    """Start the recorded ComfyUI in its own window and wait until it answers. (ok, text, seconds)."""
    if up(port):
        return True, "it is running already", 0
    args, cwd, how = start_command(ch, port)
    if not args:
        return False, how, 0
    kw = {"cwd": cwd, "stdin": subprocess.DEVNULL}
    out = None
    if sys.platform == "win32":
        # its own console window, like a double-click on the start file: the user sees ComfyUI's lines and can close it
        flags = subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP
        kw.pop("stdin")
        try:
            subprocess.Popen(args, creationflags=flags | 0x01000000, **kw)      # CREATE_BREAKAWAY_FROM_JOB: outlives the agent
        except OSError:
            subprocess.Popen(args, creationflags=flags, **kw)
    else:
        if log:
            out = open(log, "ab")
        subprocess.Popen(args, stdout=out or subprocess.DEVNULL, stderr=subprocess.STDOUT, start_new_session=True, **kw)
    t0 = time.time()
    while time.time() - t0 < wait_s:
        if up(port, timeout=3):
            return True, f"started with {how}", round(time.time() - t0)
        time.sleep(2)
    return False, (f"started with {how}, but it does not answer on port {port} after {int(wait_s)} s. Its window shows why"
                   + (f" (its lines are in {log})" if out else "")), round(time.time() - t0)


def control(action, ch, port, force=False, own_running=0, foreign=0, log=None):
    """The tool's answer for action = status | start | stop | restart. own_running / foreign: jobs in the queue (the caller
    counts them: this agent's own, and other people's). A stop with someone else's jobs is refused; with this agent's own
    running job it needs force (the user's own yes)."""
    action = str(action or "status").lower()
    if action not in ("status", "start", "stop", "restart"):
        return {"ok": False, "error": "action is one of status, start, stop, restart"}
    if not ch:
        return {"ok": False, "known": False,
                "error": "no ComfyUI is recorded for this studio (the setup writes it down when it installs or checks one)",
                "tell_user": "I don't know which ComfyUI belongs to the studio yet, so I can't start or stop it. Please start or "
                             "restart it yourself, or run the setup once so it is written down."}
    st = state(ch, port)
    if action == "status":
        return {"ok": True, **st, "can_control": st["ours"] is not False}
    if st["running"] and st["ours"] is False:
        return {"ok": False, **st,
                "error": f"the program on port {port} does not run from {ch['comfyui_folder']}",
                "tell_user": f"Another ComfyUI (or another program) is using port {port}, not the one set up for the studio. I leave "
                             "it alone; please close it yourself, then I can start the studio's one."}
    if action in ("stop", "restart") and st["running"]:
        if foreign:
            return {"ok": False, **st, "error": f"{foreign} job(s) in its queue are not this agent's",
                    "tell_user": "ComfyUI is working on jobs that are not mine, so I don't stop it. Tell me when they are done."}
        if own_running and not force:
            return {"ok": False, **st, "needs_yes": True,
                    "ask_user": "A render is running in ComfyUI right now. Restarting stops it and that take is lost. Shall I "
                                "restart anyway?",
                    "then": "yes: call this tool again with force=true. no: wait for the render to finish."}
    res = {"ok": True, "action": action, "folder": ch["comfyui_folder"], "port": int(port)}
    if action in ("stop", "restart"):
        ok, txt = stop(ch, port)
        res["stopped"] = txt
        if not ok:
            return {**res, "ok": False, "error": txt, "tell_user": "I could not stop ComfyUI: " + txt + "."}
        if action == "stop":
            return {**res, "tell_user": "ComfyUI is stopped." if txt == "stopped" else "ComfyUI was not running."}
    ok, txt, secs = start(ch, port, log=log)
    res.update(started=txt, seconds=secs)
    if not ok:
        return {**res, "ok": False, "error": txt,
                "tell_user": "I started ComfyUI, but it does not answer yet. Its window shows what it is doing; tell me when it "
                             "is up, or what it says."}
    return {**res, "tell_user": ("ComfyUI is running again (restarted in about " + str(secs) + " s)." if action == "restart"
                                 else "ComfyUI is running." if secs == 0 else f"ComfyUI is running (started in about {secs} s).")}
