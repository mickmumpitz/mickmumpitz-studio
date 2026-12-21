"""ffmpeg for the Mumpitz Studio: found on this computer, or installed after the user's yes (the pack ships no ffmpeg binaries).

Where it is looked for (first hit wins): the H3R_FFMPEG setting; the path the setup recorded in the setup profile; bin/<platform>/ next
to the studio (an older install that still has it); <films folder>/_studio/bin/<platform>/ (where the setup puts a downloaded
one); ffmpeg on PATH; winget's link folder (Windows); ComfyUI's own imageio-ffmpeg (the setup looks there and records the path).

How it is installed (only after the user's yes, and only when downloads are on): Windows with winget: winget install Gyan.FFmpeg
(a GPL full build); otherwise the static LGPL build from FFmpeg-Builds (setup/ffmpeg_sources.json: link, and the sha256 either
fixed there or read from that release's checksums file), unpacked into <films folder>/_studio/bin/<platform>/; macOS with
Homebrew: brew install ffmpeg. Nothing needs admin rights, nothing changes PATH."""
import glob
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCES = os.path.join(HERE, "setup", "ffmpeg_sources.json")
EXE = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
FETCH_HOSTS = ("github.com",)


def platform_key():
    import platform
    mach = platform.machine().lower()
    arch = "arm64" if mach in ("arm64", "aarch64") else "x64"
    osn = "win" if os.name == "nt" else "linux" if sys.platform.startswith("linux") else "macos" if sys.platform == "darwin" else "other"
    return f"{osn}-{arch}"


def sources():
    with open(SOURCES, encoding="utf-8") as f:
        return json.load(f)


def _ok(p):
    if p and os.path.isfile(p):
        if os.name != "nt" and not os.access(p, os.X_OK):
            try:
                os.chmod(p, os.stat(p).st_mode | 0o755)     # a zip unpack can leave it without its exec bit
            except OSError:
                pass
        return True
    return False


def home_bin(home):
    return os.path.join(home, "_studio", "bin", platform_key()) if home else None


def winget_paths():
    la = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or not la:
        return []
    out = [os.path.join(la, "Microsoft", "WinGet", "Links", "ffmpeg.exe")]
    out += sorted(glob.glob(os.path.join(la, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*", "*", "bin", "ffmpeg.exe")))
    return out


def comfy_paths(comfy):
    """imageio-ffmpeg inside ComfyUI's own Python (portable, venv or .venv), without starting that Python."""
    if not comfy:
        return []
    pats = [os.path.join(comfy, "python_embeded", "Lib", "site-packages", "imageio_ffmpeg", "binaries", "ffmpeg*"),
            os.path.join(comfy, "*", "python_embeded", "Lib", "site-packages", "imageio_ffmpeg", "binaries", "ffmpeg*"),
            os.path.join(comfy, "*venv", "Lib", "site-packages", "imageio_ffmpeg", "binaries", "ffmpeg*"),
            os.path.join(comfy, "*venv", "lib", "python*", "site-packages", "imageio_ffmpeg", "binaries", "ffmpeg*")]
    hits = []
    for p in pats:
        hits += [h for h in sorted(glob.glob(p)) if not h.lower().endswith((".txt", ".md"))]
    return hits


def profile_path(home):
    if not home:
        return None
    try:
        with open(os.path.join(home, "_studio", "setup_profile.json"), encoding="utf-8") as f:
            return json.load(f).get("ffmpeg")
    except (OSError, ValueError, AttributeError):
        return None


def find(home=None, comfy=None, pack_dir=None):
    """(path, where) of the first ffmpeg found, or (None, None)."""
    tries = [("setting H3R_FFMPEG", os.environ.get("H3R_FFMPEG")), ("setup profile", profile_path(home)),
             ("the studio's bin folder", os.path.join(pack_dir or HERE, "bin", platform_key().replace("macos", "other"), EXE)),
             ("the films folder's bin", os.path.join(home_bin(home), EXE) if home else None),
             ("PATH", shutil.which("ffmpeg"))]
    tries += [("winget", p) for p in winget_paths()] + [("ComfyUI's imageio-ffmpeg", p) for p in comfy_paths(comfy)]
    for where, p in tries:
        if _ok(p):
            return os.path.abspath(p), where
    return None, None


def plan(home=None):
    """How ffmpeg would be installed here: {method, what, license, mb, command?} (nothing is run)."""
    src = sources()
    pk = platform_key()
    if pk.startswith("win") and shutil.which("winget"):
        w = src["winget"]
        return {"method": "winget", "what": f"winget install {w['id']} ({w['what']})", "license": w["license"],
                "mb": w.get("approx_mb"), "command": ["winget", "install", "--id", w["id"], "-e", "--source", "winget",
                                                      "--accept-package-agreements", "--accept-source-agreements", "--silent"]}
    if pk.startswith("macos"):
        if shutil.which("brew"):
            b = src["brew"]
            return {"method": "brew", "what": "brew install ffmpeg (Homebrew)", "license": b["license"], "mb": b.get("approx_mb"),
                    "command": ["brew", "install", "ffmpeg"]}
        return {"method": "manual", "what": "no ready build for macOS here", "license": None, "mb": None,
                "manual": src["manual"]}
    s = (src.get("download") or {}).get(pk)
    if not s:
        return {"method": "manual", "what": f"no ready build for {pk}", "license": None, "mb": None, "manual": src["manual"]}
    return {"method": "download", "what": f"{s['name']} from {s['from']}, unpacked into {home_bin(home) or '<films folder>/_studio/bin'}",
            "license": s["license"], "mb": s.get("approx_mb"), "source": s}


def _sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _fetch(url, dst):
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or u.hostname not in FETCH_HOSTS:
        raise ValueError(f"download host {u.hostname} is not allowed")
    req = urllib.request.Request(url, headers={"User-Agent": "mumpitz-setup"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dst, "wb") as f:
        shutil.copyfileobj(r, f, 8 << 20)


def _resolve(s, fetch, tmp):
    """(url, sha256) of the archive to download. The sha256 is fixed in ffmpeg_sources.json, or it is the line for the archive in
    its release's checksums file. The upstream release keeps only its newest FFmpeg versions, so the named file goes away one day:
    then the newest numbered build of the same kind in that checksums file is taken (same platform, same licence)."""
    if s.get("sha256"):
        return s["url"], s["sha256"].lower()
    ck = os.path.join(tmp, "checksums.sha256")
    fetch(s["checksums_url"], ck)
    rows = {}
    for line in open(ck, encoding="utf-8", errors="replace"):
        parts = line.split()
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            rows[parts[-1].lstrip("*")] = parts[0].lower()
    name = os.path.basename(urllib.parse.urlparse(s["url"]).path)
    if name in rows:
        return s["url"], rows[name]
    m = re.fullmatch(r"(ffmpeg-n)\d+(?:\.\d+)*(-latest-.+-)\d+(?:\.\d+)*(\.zip|\.tar\.xz)", name)
    if m:
        pat = re.compile(re.escape(m.group(1)) + r"(\d+(?:\.\d+)*)" + re.escape(m.group(2)) + r"\1" + re.escape(m.group(3)))
        hits = [(tuple(int(x) for x in mm.group(1).split(".")), n) for n in rows for mm in [pat.fullmatch(n)] if mm]
        if hits:
            newest = max(hits)[1]
            return s["url"].rsplit("/", 1)[0] + "/" + newest, rows[newest]
    raise ValueError(f"the release's checksums file has no line for {name}")


def _want_sha(s, fetch, tmp):
    """The sha256 the archive must have (see _resolve)."""
    return _resolve(s, fetch, tmp)[1]


def _member(names, exe):
    hit = [n for n in names if re.search(r"(^|/)bin/" + re.escape(exe) + r"$", n)]
    if len(hit) != 1:
        raise ValueError(f"the archive does not hold exactly one bin/{exe}")
    n = hit[0]
    if n.startswith(("/", "\\")) or ".." in n.split("/"):
        raise ValueError("unexpected archive layout")
    return n


def install_download(home, s, fetch=None):
    """Download the archive, check its sha256, write only ffmpeg (and the licence file) into <home>/_studio/bin/<platform>/."""
    import uuid
    fetch = fetch or _fetch
    dst_dir = home_bin(home)
    os.makedirs(dst_dir, exist_ok=True)
    tmp = os.path.join(os.path.dirname(dst_dir), f".ffmpeg_tmp_{uuid.uuid4().hex[:8]}")
    os.makedirs(tmp)
    try:
        url, want = _resolve(s, fetch, tmp)
        s = {**s, "url": url}
        arc = os.path.join(tmp, "ffmpeg_archive")
        fetch(url, arc)
        got = _sha256_file(arc)
        if got != want:
            raise ValueError(f"the download's sha256 is {got[:16]}..., expected {want[:16]}...: not used")
        exe = "ffmpeg.exe" if str(s.get("platform", "")).startswith("win") else "ffmpeg"
        lic = None
        if s["url"].endswith(".zip"):
            with zipfile.ZipFile(arc) as z:
                n = _member(z.namelist(), exe)
                data = z.read(n)
                ln = [x for x in z.namelist() if x.endswith("LICENSE.txt") and x.count("/") <= 1]
                lic = z.read(ln[0]) if ln else None
        else:
            with tarfile.open(arc) as tf:
                names = tf.getnames()
                n = _member(names, exe)
                data = tf.extractfile(n).read()
                ln = [x for x in names if x.endswith("LICENSE.txt") and x.count("/") <= 1]
                lic = tf.extractfile(ln[0]).read() if ln else None
        out = os.path.join(dst_dir, exe)
        with open(out + ".part", "wb") as f:
            f.write(data)
        os.replace(out + ".part", out)
        if os.name != "nt":
            os.chmod(out, 0o755)
        if lic:
            with open(os.path.join(dst_dir, "LICENSE.txt"), "wb") as f:
                f.write(lic)
        return {"ok": True, "path": out, "sha256_archive": want}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def install(home, p, run=None, fetch=None, comfy=None):
    """Run the plan p (from plan()) after the user's yes. Returns {ok, path | error, fix}."""
    run = run or subprocess.run
    if p["method"] in ("winget", "brew"):
        try:
            q = run(p["command"], capture_output=True, text=True, timeout=1800)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"{p['method']} did not run: {type(e).__name__}: {e}"[:300]}
        path, where = find(home, comfy)
        if q.returncode != 0 and not path:
            return {"ok": False, "error": (f"{p['method']} failed: " + (q.stderr or q.stdout or "")[-300:]).strip(),
                    "fix": "install ffmpeg by hand: " + sources()["manual"]}
        if not path:
            return {"ok": False, "error": f"{p['method']} finished, but ffmpeg is not found yet",
                    "fix": "open a new terminal or restart Hermes (the new PATH is read at start), then ask me again"}
        return {"ok": True, "path": path, "where": where}
    if p["method"] == "download":
        try:
            return install_download(home, p["source"], fetch=fetch)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {e}"[:300], "fix": "install ffmpeg by hand: " + sources()["manual"]}
    return {"ok": False, "error": p.get("what") or "no install method here", "fix": "install ffmpeg by hand: " + sources()["manual"]}
