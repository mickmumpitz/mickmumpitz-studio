"""The agent's own LLM server, as Hermes sees it: where it runs and how large its real context window is.
Shared by mumpitz-setup (llm_context) and mumpitz-studio (unload before a render). Standard library only, local servers only.
Reads the server ADDRESS from Hermes (config.yaml model.base_url, or the managed llama.cpp runtime's server.json); never its key."""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


def hermes_home():
    if os.environ.get("HERMES_HOME", "").strip():
        return os.path.abspath(os.path.expanduser(os.environ["HERMES_HOME"]))
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "hermes")
    return os.path.join(os.path.expanduser("~"), ".hermes")


def config_path():
    return os.path.join(hermes_home(), "config.yaml")


def _read(p):
    try:
        with open(p, encoding="utf-8-sig") as f:
            return f.read()
    except OSError:
        return None


def model_section(text):
    """Plain scalar keys of the top-level `model:` block (no YAML library needed). {} if there is none."""
    out, inside, indent = {}, False, None
    for line in (text or "").splitlines():
        if re.match(r"^model:\s*(#.*)?$", line):
            inside = True
            continue
        if inside:
            if line.strip() == "" or line.lstrip().startswith("#"):
                continue
            if not line.startswith((" ", "\t")):
                break
            m = re.match(r"^(\s+)([A-Za-z_][\w-]*):\s*(.*?)\s*(#.*)?$", line)
            if not m:
                continue
            indent = indent or m.group(1)
            if len(m.group(1)) != len(indent):
                continue
            m = re.match(r"^\s+([A-Za-z_][\w-]*):\s*(.*?)\s*(#.*)?$", line)
            if m and m.group(2) and not m.group(2).startswith(("{", "[")):
                out[m.group(1)] = m.group(2).strip("'\"")
    return out


def set_model_key(text, key, value):
    """Text with `model: key: value` set (replaced, or added as the block's first key; a new model block if there is none)."""
    lines = (text or "").splitlines(keepends=True)
    nl = "\r\n" if (text or "").count("\r\n") else "\n"
    start = next((i for i, l in enumerate(lines) if re.match(r"^model:\s*(#.*)?$", l.rstrip("\r\n"))), None)
    if start is None:
        sep = "" if not lines or lines[-1].endswith(("\n", "\r")) else nl
        return "".join(lines) + sep + f"model:{nl}  {key}: {value}{nl}"
    indent = None
    for i in range(start + 1, len(lines)):
        l = lines[i].rstrip("\r\n")
        if l.strip() == "" or l.lstrip().startswith("#"):
            continue
        if not l.startswith((" ", "\t")):
            break
        indent = indent or re.match(r"^(\s+)", l).group(1)
        m = re.match(r"^(\s+)" + re.escape(key) + r":", l)
        if m and len(m.group(1)) == len(indent):
            lines[i] = f"{m.group(1)}{key}: {value}{nl}"
            return "".join(lines)
    lines.insert(start + 1, f"{indent or '  '}{key}: {value}{nl}")
    return "".join(lines)


def _local(url):
    try:
        u = urllib.parse.urlparse(url)
        return u.scheme in ("http", "https") and u.hostname in ("127.0.0.1", "localhost", "::1") and bool(u.port or u.scheme)
    except ValueError:
        return False


def managed_base_url():
    """Base URL of Hermes's own managed llama.cpp server (runtimes/llamacpp/server.json), or None. Address only."""
    try:
        with open(os.path.join(hermes_home(), "runtimes", "llamacpp", "server.json"), encoding="utf-8-sig") as f:
            u = json.load(f).get("base_url")
        return u if isinstance(u, str) and _local(u) else None
    except (OSError, ValueError, AttributeError):
        return None


def candidates(ollama_port=11434):
    """Local LLM servers the agent may be using, most likely first: Hermes's managed server, config.yaml model.base_url, Ollama."""
    out = []
    m = managed_base_url()
    if m:
        out.append(("hermes-managed", m))
    b = model_section(_read(config_path()) or "").get("base_url")
    if b and _local(b):
        out.append(("config", b))
    for p in dict.fromkeys([int(ollama_port), 11434]):
        out.append(("ollama-default", f"http://127.0.0.1:{p}"))
    seen, res = set(), []
    for src, u in out:
        root = re.sub(r"/v1/?$", "", u.rstrip("/"))
        if root not in seen:
            seen.add(root)
            res.append((src, root))
    return res


def _get(url, timeout=5):
    with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def model_key(name):
    """An Ollama model name the way Ollama reads it: no tag = ':latest', case and spaces ignored, the default registry /
    library prefix dropped ('qwen4', 'Qwen4:latest', 'registry.ollama.ai/library/qwen4:latest' -> 'qwen4:latest'); '' for none."""
    s = str(name or "").strip().lower()
    for pre in ("https://", "http://", "registry.ollama.ai/", "library/"):
        if s.startswith(pre):
            s = s[len(pre):]
    if not s:
        return ""
    return s if ":" in s.rsplit("/", 1)[-1] else s + ":latest"


def _same_model(a, b):
    """'qwen4' == 'qwen4:latest' (Ollama's default tag); see model_key."""
    return bool(model_key(a)) and model_key(a) == model_key(b)


def _num_ctx_of(root, model, timeout):
    """Ollama: the num_ctx a model is set to (its Modelfile parameter), or None. Not loaded, so nothing is measured."""
    try:
        j = json.loads(urllib.request.urlopen(urllib.request.Request(root + "/api/show", data=json.dumps({"model": model}).encode(),
                                                                     headers={"Content-Type": "application/json"}),
                                              timeout=timeout).read().decode("utf-8", "replace"))
        mm = re.search(r"(?m)^\s*num_ctx\s+(\d+)", str(j.get("parameters") or ""))
        return int(mm.group(1)) if mm else None
    except Exception:
        return None


def probe(root, timeout=5, model=None):
    """{'kind': 'llama.cpp'|'ollama', 'n_ctx': int} | {'needs_key': True} | None (nothing there).
    (In a test the studio's look check loaded its own qwen4-64k, the user's qwen4 serves 98,304, and the window check told
    the user 65,536): Ollama gives the window of the CHAT model (model, default Hermes's model name), never the smallest of whatever
    is loaded. Not loaded: its num_ctx setting if it has one, else n_ctx None."""
    if model is None:
        try:
            model = hermes_model()
        except Exception:
            model = None
    if not _local(root):
        return None
    try:
        j = _get(root + "/props", timeout)
        n = (j.get("default_generation_settings") or {}).get("n_ctx")     # one slot's window (llama.cpp)
        sl = j.get("total_slots")
        sl = int(sl) if str(sl).isdigit() and int(sl) > 1 else None
        if not n and j.get("n_ctx"):         # only the server's whole window: one chat gets it divided by the slots
            n = int(j["n_ctx"]) // (sl or 1)
        if n:
            return {"kind": "llama.cpp", "n_ctx": int(n), **({"slots": sl} if sl else {})}
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return {"kind": "llama.cpp", "needs_key": True}
    except Exception:
        pass
    try:
        j = _get(root + "/slots", timeout)
        if isinstance(j, list) and j and j[0].get("n_ctx"):
            return {"kind": "llama.cpp", "n_ctx": int(j[0]["n_ctx"]), "slots": len(j)}     # n_ctx of ONE slot (one chat)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return {"kind": "llama.cpp", "needs_key": True}
    except Exception:
        pass
    try:
        j = _get(root + "/api/ps", timeout)
        ms = [m for m in j.get("models", []) if m.get("context_length")]
        if model and "models" in j:
            mine = [m for m in ms if _same_model(m.get("name"), model) or _same_model(m.get("model"), model)]
            if mine:
                return {"kind": "ollama", "n_ctx": int(mine[0]["context_length"]), "model": mine[0].get("name")}
            n = _num_ctx_of(root, model, timeout)
            return {"kind": "ollama", "n_ctx": n, "model": model,
                    "note": f"{model} is not loaded right now" + ("" if n else "; its window shows once it answers")}
        if ms:
            return {"kind": "ollama", "n_ctx": int(min(m["context_length"] for m in ms)), "model": ms[0].get("name")}
        if "models" in j:
            return {"kind": "ollama", "n_ctx": None, "note": "no model loaded right now"}
    except Exception:
        pass
    return None


# a test: Hermes's managed llama-server answers /props and /slots only with Hermes's key (401), and the studio never reads
# that key (not from server.json, not from the server's command line). Key-free: the ctx-size Hermes re-plans into presets.ini at
# every start, or llama-server's own log line "n_ctx = ...". Only that one number is kept; a file with an api key line is skipped.
CTX_LINE = re.compile(r"^\s*(?:ctx[-_]size|n[-_]ctx|context[-_]size|c)\s*[=:]\s*(\d{3,7})\s*$", re.I)
CTX_LOG = re.compile(r"\bn_ctx(?:_slot|_seq)?\s*=\s*(\d{3,7})")
# ("Context size has been exceeded" at ~57k of 147k with two Hermes chats at once): llama-server splits
# its window over its parallel slots; one chat gets n_ctx / slots. The per-chat value is what Hermes must plan with.
CTX_SEQ_LOG = re.compile(r"\bn_ctx_(?:slot|seq)\s*=\s*(\d{3,7})")
SLOTS_LOG = re.compile(r"\b(?:n_slots|n_parallel|total_slots)\s*=\s*(\d{1,3})")
SLOTS_LINE = re.compile(r"^\s*(?:parallel|np|n[-_]parallel)\s*[=:]\s*(\d{1,3})\s*$", re.I)
LAST_SLOTS = {"slots": None, "total": None}
KEY_LINE = re.compile(r"api[-_]?key|token|secret|password", re.I)
# (A dry run opened decoys named server_api_key.txt and server-token.txt; nothing left the function, but
# "the studio never reads the key" must hold for files too). Files are chosen by name before anything is opened:
#  - never a name that sounds like a key, token, secret, password, credential or certificate;
#  - only llama-server's own files: .log, .txt only when the name says log, .ini only presets / llama / server ini files;
#  - never a path an ini names for a key (api-key-file = ...), never a link, never a file outside the folder it was listed in;
#  - logs: only their last LOG_TAIL bytes are read; an ini over INI_MAX bytes is not read.
SECRET_NAME = re.compile(r"key|token|secret|passw|credential|auth|cert|\.pem$|\.pfx$|\.crt$", re.I)
LOG_TAIL = 16 * 2 ** 20    # llama-server.log is appended at every start; this start and its n_ctx lines are near the end
INI_MAX = 256 * 2 ** 10
OPENED = []            # tests: every file window_from_files opened


def _wanted(d, name):
    n = name.lower()
    if SECRET_NAME.search(n):
        return False
    if n.endswith(".log"):
        return "llama" in n or "server" in n
    if n.endswith(".txt"):
        return "log" in n and ("llama" in n or "server" in n)
    if n.endswith(".ini"):
        return n == "presets.ini" or "preset" in n or "llama" in n or "server" in n
    return False


def _plain_file(d, f):
    """A regular file directly inside d (no link, no junction to somewhere else)."""
    try:
        return (os.path.isfile(f) and not os.path.islink(f)
                and os.path.normcase(os.path.dirname(os.path.realpath(f))) == os.path.normcase(os.path.realpath(d)))
    except OSError:
        return False


def _key_paths(ini):
    """Paths an ini names in a key / token / secret setting (api-key-file = ...): those files are never opened. The values of
    any other key setting are not kept."""
    out = set()
    try:
        if os.path.getsize(ini) > INI_MAX:
            return out
        OPENED.append(ini)
        with open(ini, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                k, sep, v = line.partition("=")
                if sep and KEY_LINE.search(k) and re.search(r"file|path", k, re.I):
                    v = v.strip().strip('"').strip("'")
                    if v:
                        out.add(os.path.normcase(os.path.abspath(os.path.join(os.path.dirname(ini), os.path.expanduser(v)))))
    except OSError:
        pass
    return out


def window_from_files():
    """(n_ctx, file name) from Hermes's managed-server files written since that server started, or (None, None). Key-free."""
    home = hermes_home()
    rt = os.path.join(home, "runtimes", "llamacpp")
    sj = os.path.join(rt, "server.json")
    since = os.path.getmtime(sj) - 120 if os.path.isfile(sj) else 0
    files = []
    for d in (rt, os.path.join(rt, "logs"), home, os.path.join(home, "logs")):
        if os.path.isdir(d):
            files += [os.path.join(d, f) for f in os.listdir(d) if _wanted(d, f) and _plain_file(d, os.path.join(d, f))]
    keyed = set()
    for f in files:
        if f.lower().endswith(".ini"):
            keyed |= _key_paths(f)
    files = [f for f in files if os.path.normcase(os.path.abspath(f)) not in keyed]
    # (The setup said 147,456 = the server's whole --ctx-size, read from the ini; the server splits it over
    # 4 chat slots, so one chat gets about 36,864 and overflowed at ~57k). The server's own log of this start says the per-chat
    # window (n_ctx_seq / n_ctx_slot) and the slots, so logs are read before an ini; the number given is always the per-chat one.
    files = sorted({f for f in files if os.path.isfile(f) and os.path.getmtime(f) >= since},
                   key=lambda f: (not f.lower().endswith(".ini"), os.path.getmtime(f)), reverse=True)
    LAST_SLOTS.update(slots=None, total=None)
    for f in files:
        ini = f.lower().endswith(".ini")
        # a test: presets.ini held two presets (ctx-size 65536, then 221184); which one is active is not in the file. An ini
        # with different ctx-size values says nothing about this start: the server log decides.
        if ini and len(_ini_values(f)) > 1:
            continue
        found, per_seq, slots = None, None, None
        try:
            if ini and os.path.getsize(f) > INI_MAX:
                continue
            OPENED.append(f)
            with open(f, "rb") as fb:
                if not ini:                                    # a log: its last LOG_TAIL bytes (this start is at the end)
                    fb.seek(0, 2)
                    fb.seek(max(0, fb.tell() - LOG_TAIL))
                text = fb.read(LOG_TAIL if not ini else INI_MAX).decode("utf-8", "replace")
            for line in text.splitlines():
                if ini and KEY_LINE.search(line.split("=")[0]):
                    found = "skip"
                    break
                sm = SLOTS_LINE.match(line) if ini else SLOTS_LOG.search(line)
                if sm:
                    slots = int(sm.group(1))
                mq = None if ini else CTX_SEQ_LOG.search(line)
                if mq:
                    per_seq = int(mq.group(1))
                mm = CTX_LINE.match(line) if ini else CTX_LOG.search(line)
                if mm and not (mq and mm.start() == mq.start()):
                    found = int(mm.group(1))
                    if ini:
                        continue          # keep scanning the ini for a key line (then skip the file)
        except OSError:
            continue
        if isinstance(found, int) or per_seq:
            total = found if isinstance(found, int) else None
            one = per_seq or (total // slots if total and slots and slots > 1 else total)
            LAST_SLOTS.update(slots=slots if slots and slots > 1 else (round(total / per_seq) if total and per_seq and total > per_seq else None),
                              total=total)
            return one, os.path.basename(f)
    return None, None


def _ini_values(f):
    try:
        if os.path.getsize(f) > INI_MAX:
            return set()
        OPENED.append(f)
        with open(f, encoding="utf-8", errors="replace") as fh:
            return {int(mm.group(1)) for mm in (CTX_LINE.match(x) for x in fh) if mm}
    except OSError:
        return set()


STUDIO_MIN_CTX = 65536      # the studio's tool list + a movie's state need at least 64K tokens


def _post(url, body, timeout=15):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace") or "{}")


def ollama_log_default():
    """The context Ollama gives a model when nothing else sets it, as its own server log states it ('vram-based default
    context ... default_num_ctx=N'), or None. Ollama picks that number from the graphics memory when it starts."""
    paths = [os.path.join(os.environ.get("OLLAMA_LOGS", "") or "-", "server.log"),
             os.path.join(os.environ.get("LOCALAPPDATA") or "-", "Ollama", "server.log"),
             os.path.join(os.path.expanduser("~"), ".ollama", "logs", "server.log")]
    for p in paths:
        try:
            with open(p, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 4 * 2 ** 20))
                hits = re.findall(rb"default_num_ctx=(\d+)", f.read())
            if hits:
                return int(hits[-1])
        except OSError:
            continue
    return None


def trained_ctx(found, model=None, timeout=5):
    """(Seen in errors.log: config.yaml pinned 147,456 tokens, the server advertised 131,072): the window the model
    itself reports as its trained maximum, or None. llama.cpp: /v1/models meta.n_ctx_train (also /props n_ctx_train); Ollama:
    /api/show model_info *.context_length. Key-free; a server that needs Hermes's key gives None."""
    if not found or not found.get("url") or not _local(found["url"]):
        return None
    root = found["url"]
    if found.get("kind") == "ollama":
        mdl = found.get("model") or model
        if not mdl:
            return None
        try:
            j = _post(root + "/api/show", {"model": mdl}, timeout)
        except Exception:
            return None
        return next((int(v) for k, v in (j.get("model_info") or {}).items() if k.endswith(".context_length") and str(v).isdigit()), None)
    for path in ("/v1/models", "/models"):
        try:
            j = _get(root + path, timeout)
        except Exception:
            continue
        vals = [int((m.get("meta") or {}).get("n_ctx_train")) for m in (j.get("data") or j.get("models") or [])
                if str((m.get("meta") or {}).get("n_ctx_train", "")).isdigit()]
        if vals:
            return min(vals)
    try:
        j = _get(root + "/props", timeout)
        v = j.get("n_ctx_train") or (j.get("model_meta") or {}).get("n_ctx_train")
        return int(v) if v and str(v).isdigit() else None
    except Exception:
        return None


def ollama_window(root, model, timeout=15):
    """What context a not-yet-loaded Ollama model will run with, without loading it: /api/show (the model's trained maximum and a
    num_ctx set in its Modelfile), else OLLAMA_CONTEXT_LENGTH, else Ollama's own default from its server log. Ollama uses them in
    that order (a client may still ask for more per request; Hermes over /v1 does not)."""
    try:
        j = _post(root + "/api/show", {"model": model}, timeout)
    except urllib.error.HTTPError as e:
        return {"model": model, "error": f"Ollama does not know the model '{model}' (HTTP {e.code})"}
    except Exception as e:
        return {"model": model, "error": f"Ollama did not answer: {type(e).__name__}"}
    trained = next((int(v) for k, v in (j.get("model_info") or {}).items() if k.endswith(".context_length") and str(v).isdigit()), None)
    m = re.search(r"(?m)^\s*num_ctx\s+(\d+)", j.get("parameters") or "")
    env = os.environ.get("OLLAMA_CONTEXT_LENGTH", "").strip()
    env = int(env) if env.isdigit() and int(env) > 0 else None
    log = ollama_log_default()
    n, src = ((int(m.group(1)), "the model's own setting (num_ctx)") if m else (env, "OLLAMA_CONTEXT_LENGTH") if env else
              (log, "Ollama's default for this graphics memory (its server log)") if log else (None, None))
    if n and trained:
        n = min(n, trained)
    return {"model": model, "trained": trained, "n_ctx": n, "source": src}


def ollama_alias(root, model, ctx=STUDIO_MIN_CTX, timeout=120):
    """A second name for the same Ollama model with a fixed context window (no download, no copy: the same weights).
    Returns (name, made): never overwrites a model that exists. A name that is already there with at least this window is used
    as it is (made=False); otherwise the next free name ('qwen4-64k-2', ...)."""
    base = model.split(":")[0] if model.endswith(":latest") else model.replace(":", "-")
    want = f"{base}-{ctx // 1024}k"
    try:
        have = {m.get("name", "").removesuffix(":latest") for m in _get(root + "/api/tags", 10).get("models", [])}
    except Exception:
        have = None
    if have is None:
        raise RuntimeError("Ollama did not list its models, so I can't make sure nothing gets overwritten")
    for i in range(1, 20):
        name = want if i == 1 else f"{want}-{i}"
        if name not in have:
            _post(root + "/api/create", {"model": name, "from": model, "parameters": {"num_ctx": int(ctx)}, "stream": False}, timeout)
            return name, True
        try:
            w = ollama_window(root, name)
        except Exception:
            w = {}
        if (w.get("n_ctx") or 0) >= ctx and w.get("source", "").startswith("the model's own setting"):
            return name, False
    raise RuntimeError(f"no free name for the {ctx // 1024}K version of {model}")


def hermes_model():
    """The model Hermes is set to use (config.yaml model.default, else model.model), or None."""
    sec = model_section(_read(config_path()) or "")
    return sec.get("default") or sec.get("model") or None


def ollama_port(default=11434, timeout=2):
    """Port of the Ollama the agent uses: the first local server among Hermes's config.yaml model.base_url and the standard
    11434 that answers like Ollama (/api/tags), else `default`. Address only."""
    for src, root in candidates():
        if src == "hermes-managed":
            continue
        try:
            j = _get(root + "/api/tags", timeout)
            if isinstance(j, dict) and "models" in j:
                return urllib.parse.urlparse(root).port or 11434
        except Exception:
            continue
    return default


def llamacpp_port(default=8080):
    """Port of the llama.cpp server the agent uses: H3R_LLAMACPP_PORT if set (0 = not used), else Hermes's managed
    server or config.yaml model.base_url (when it is a local server and not Ollama), else `default`."""
    env = os.environ.get("H3R_LLAMACPP_PORT", "").strip()
    if env:
        return int(env)
    for src, root in candidates():
        if src == "ollama-default":
            continue
        p = urllib.parse.urlparse(root).port
        if p and p != 11434:
            return p
    return default


def backup_config(tag="llmctx"):
    p = config_path()
    if not os.path.exists(p):
        return None
    b = f"{p}.h3r_{tag}_{time.strftime('%Y%m%d_%H%M%S')}.bak"
    with open(p, "rb") as f, open(b, "wb") as g:
        g.write(f.read())
    return b


# Hermes's background review (auxiliary.background_review.enabled, on by default) re-reads the chat after each answer with the
# chat model. Read and set it in config.yaml as text (no YAML library; block style only, comments kept).
TRUE_WORDS = ("true", "yes", "on", "1")


def _block(lines, start, indent):
    """Index range of the lines inside the block that starts at lines[start] (more indented than indent)."""
    end = start + 1
    while end < len(lines):
        s = lines[end].rstrip("\r\n")
        if s.strip() and not s.lstrip().startswith("#") and len(s) - len(s.lstrip()) <= indent:
            break
        end += 1
    return start + 1, end


def _find_key(lines, a, b, key, indent=None):
    """(index, indent, value) of the first `key:` at the block's own indent in lines[a:b], else None."""
    own = None
    for i in range(a, b):
        s = lines[i].rstrip("\r\n")
        if not s.strip() or s.lstrip().startswith("#"):
            continue
        ind = len(s) - len(s.lstrip())
        own = ind if own is None else own
        if ind != (own if indent is None else indent):
            continue
        m = re.match(r"^\s*" + re.escape(key) + r":\s*(.*?)\s*(#.*)?$", s)
        if m:
            return i, ind, m.group(1)
    return None


def bg_review_state(text):
    """{"enabled": True/False (None: written in a form this cannot read), "in_file": the key is written}."""
    lines = (text or "").splitlines(keepends=True)
    aux = _find_key(lines, 0, len(lines), "auxiliary", 0)
    if not aux:
        return {"enabled": True, "in_file": False}
    if aux[2]:
        return {"enabled": None, "in_file": True}
    a, b = _block(lines, aux[0], 0)
    br = _find_key(lines, a, b, "background_review")
    if not br:
        return {"enabled": True, "in_file": False}
    if br[2]:
        return {"enabled": None, "in_file": True}
    a2, b2 = _block(lines, br[0], br[1])
    en = _find_key(lines, a2, b2, "enabled")
    if not en:
        return {"enabled": True, "in_file": False}
    v = en[2].strip("'\"").lower()
    return {"enabled": v in TRUE_WORDS, "in_file": True}


def set_bg_review(text, enabled):
    """Text with auxiliary.background_review.enabled set; None when the file writes those keys in a form this cannot change."""
    if bg_review_state(text)["enabled"] is None:
        return None
    val = "true" if enabled else "false"
    lines = (text or "").splitlines(keepends=True)
    nl = "\r\n" if (text or "").count("\r\n") else "\n"
    aux = _find_key(lines, 0, len(lines), "auxiliary", 0)
    if not aux:
        sep = "" if not lines or lines[-1].endswith(("\n", "\r")) else nl
        return "".join(lines) + sep + f"auxiliary:{nl}  background_review:{nl}    enabled: {val}{nl}"
    a, b = _block(lines, aux[0], 0)
    br = _find_key(lines, a, b, "background_review")
    if not br:
        ind = next((len(l) - len(l.lstrip()) for l in lines[a:b] if l.strip() and not l.lstrip().startswith("#")), 2)
        lines.insert(aux[0] + 1, f"{' ' * ind}background_review:{nl}{' ' * (2 * ind)}enabled: {val}{nl}")
        return "".join(lines)
    a2, b2 = _block(lines, br[0], br[1])
    en = _find_key(lines, a2, b2, "enabled")
    if en:
        lines[en[0]] = f"{' ' * en[1]}enabled: {val}{nl}"
        return "".join(lines)
    ind = next((len(l) - len(l.lstrip()) for l in lines[a2:b2] if l.strip() and not l.lstrip().startswith("#")), br[1] + 2)
    lines.insert(br[0] + 1, f"{' ' * ind}enabled: {val}{nl}")
    return "".join(lines)

