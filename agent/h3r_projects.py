"""Folder layout of the studio home, stdlib only.

<home>/Projects/<Movie>/   one self-contained folder per movie: movie.json, characters/<Name>/, shots, voices, cut, looks,
                           places, input. Paths inside the movie's own folder are stored relative ("./characters/...") and
                           resolved when the movie is loaded; old absolute paths still load.
<home>/_studio/            the ONE system folder: studio_defaults, timings, outbox, studio_version, setup choices, booking /
                           dry-run logs, _chat, test inputs, stall log, tidy logs.
<home>/_archive/           only when the user asks tidy_projects to archive movies (nothing is ever deleted).

Old homes (movies at the top level, system files beside them) keep working: a movie is found in either place, a system file is
read where it is and written into _studio. tidy_projects (plan + run here) moves an old home into this layout.
"""
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import time

BS = chr(92)
PROJECTS = "Projects"
SYS_DIR = "_studio"
ARCHIVE = "_archive"
REL = "./"                                   # marks a path stored relative to the movie's folder
SYS_FILES = ("studio_defaults.json", "timings.json", "outbox.jsonl", "studio_version.json", "setup_profile.json",
             "h3r_setup_choices.json", "setup_downloads.json", "bookings_dryrun.md", "stall_log.jsonl")
SYS_FILE_RE = re.compile(r"^(setup_profile_prev_.*\.json|tidy_log_.*\.json|.*\.jsonl)$")
SYS_FOLDERS = ("_chat", "_voice_test", "_test_inputs", "Upscaled")
BUSY_FILES = ("render.lock", "comfy_job.json")      # live state of a render: tidy refuses while they exist


# ------------------------------------------------------------------ where things are
def default_home():
    """<Videos>/Mumpitz Studio for new installs (the user's Videos folder, also when Windows moved it elsewhere)."""
    vids = None
    if os.name == "nt":
        try:
            import ctypes
            import uuid
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]
            u = uuid.UUID("{18989B1D-99B5-455B-841C-AB7C74E4DDFC}")       # FOLDERID_Videos
            g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
            p = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) == 0:
                vids = p.value
                ctypes.windll.ole32.CoTaskMemFree(p)
        except Exception:  # noqa: BLE001
            vids = None
    else:
        try:
            import subprocess
            vids = subprocess.run(["xdg-user-dir", "VIDEOS"], capture_output=True, text=True, timeout=5).stdout.strip() or None
        except Exception:  # noqa: BLE001
            vids = None
    return os.path.join(vids or os.path.join(os.path.expanduser("~"), "Videos"), "Mumpitz Studio")


def make_home(home):
    """A new home: Projects and _studio inside it."""
    for d in (home, os.path.join(home, PROJECTS), os.path.join(home, SYS_DIR)):
        os.makedirs(d, exist_ok=True)


def sys_path(home, name, write=False):
    """A system file or folder: <home>/_studio/<name>. Reading also finds it at the old place (<home>/<name>) while the
    _studio one does not exist; writing always goes to _studio."""
    new = os.path.join(home, SYS_DIR, name)
    if write:
        os.makedirs(os.path.dirname(new), exist_ok=True)
        return new
    if os.path.exists(new):
        return new
    old = os.path.join(home, name)
    return old if os.path.exists(old) else new


def _reserved(name):
    return name in (PROJECTS, SYS_DIR, ARCHIVE)


def movie_dirs(home):
    """{folder name: folder} of every movie (a folder with movie.json): <home>/Projects/* first, then old top-level ones."""
    out = {}
    for root in (os.path.join(home, PROJECTS), home):
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for d in names:
            if root == home and _reserved(d):
                continue
            if d not in out and os.path.isfile(os.path.join(root, d, "movie.json")):
                out[d] = os.path.join(root, d)
    return out


def movie_dir(home, slug):
    """The folder of movie <slug>: where it is, or <home>/Projects/<slug> for a new one."""
    new = os.path.join(home, PROJECTS, slug)
    if os.path.isfile(os.path.join(new, "movie.json")):
        return new
    old = os.path.join(home, slug)
    if not _reserved(slug) and os.path.isfile(os.path.join(old, "movie.json")):
        return old
    return new


# ------------------------------------------------------------------ relative paths in movie.json
def _nc(p):
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


def _inside(p, d):
    p, d = _nc(p), _nc(d)
    return p == d or p.startswith(d.rstrip("\\/") + os.sep)


def looks_like_path(s):
    return isinstance(s, str) and len(s) < 1000 and "\n" not in s and (
        bool(re.match(r"^[A-Za-z]:[\\/]", s)) or s.startswith(("/", "\\\\")))


def walk(obj, fn):
    """A copy of obj with every string passed through fn."""
    if isinstance(obj, dict):
        return {k: walk(v, fn) for k, v in obj.items()}
    if isinstance(obj, list):
        return [walk(v, fn) for v in obj]
    return fn(obj) if isinstance(obj, str) else obj


def mark_written(mj):
    """Note the hash of a movie.json this package wrote (the studio checks it to notice writes from outside)."""
    try:
        hd = os.path.join(os.path.dirname(mj), "_history")
        os.makedirs(hd, exist_ok=True)
        with open(mj, "rb") as f, open(os.path.join(hd, "last_write.sha256"), "w", encoding="utf-8") as o:
            o.write(hashlib.sha256(f.read()).hexdigest())
    except OSError:
        pass


def _parts(s):
    return [x for x in re.split(r"[\\/]+", s) if x]


def rebase_missing(s, root):
    """A stored absolute path from another copy of this film (copied to another folder, drive or computer; Windows or Linux
    paths): the same file below root, found by the part after root's own folder name in the stored path, also when the old path
    still exists (a copy on the same computer uses its own files, never the original's); a path that does not exist is also found
    by the longest tail of at least two parts below root. Unchanged when nothing matches."""
    if not looks_like_path(s):
        return s
    try:
        if _inside(s, root):
            return s
        there = os.path.exists(s)
    except (OSError, ValueError):
        return s
    parts = _parts(s)
    if parts and re.match(r"^[A-Za-z]:$", parts[0]):
        parts = parts[1:]
    name = os.path.basename(os.path.normpath(root)).lower()
    low = [p.lower() for p in parts]
    if name and name in low:
        i = len(low) - 1 - low[::-1].index(name)
        c = os.path.normpath(os.path.join(root, *parts[i + 1:])) if parts[i + 1:] else os.path.normpath(root)
        if os.path.exists(c):
            return c
    if there:
        return s
    for i in range(1, len(parts) - 1):
        c = os.path.normpath(os.path.join(root, *parts[i:]))
        if os.path.exists(c):
            return c
    return s


def resolve(m, pdir):
    """movie.json as loaded: './x/y' -> <pdir>/x/y (absolute); an absolute path that is missing here is found again below
    pdir (rebase_missing); everything else as it is."""
    def f(s):
        if s.startswith(REL) and len(s) > 2 and "\n" not in s:
            return os.path.normpath(os.path.join(pdir, s[2:]))
        if looks_like_path(s):
            return rebase_missing(s, pdir)
        return s
    return walk(m, f)


def relativize(m, pdir):
    """movie.json as saved: an absolute path inside the movie's folder -> './x/y' (forward slashes, any system)."""
    def f(s):
        if looks_like_path(s) and _inside(s, pdir) and _nc(s) != _nc(pdir):
            return REL + os.path.relpath(os.path.normpath(s), pdir).replace("\\", "/")
        return s
    return walk(m, f)


# ------------------------------------------------------------------ copies
def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _same(a, b):
    return os.path.isfile(a) and os.path.isfile(b) and os.path.getsize(a) == os.path.getsize(b) and sha256(a) == sha256(b)


def copy_checked(src, dst):
    """Copy with a hash check; an identical file already there is kept. 'copied' / 'same'; raises on a mismatch."""
    if os.path.exists(dst):
        if _same(src, dst):
            return "same"
        raise FileExistsError(f"{dst} exists with other content")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".copying"
    shutil.copy2(src, tmp)
    if sha256(tmp) != sha256(src):
        os.remove(tmp)
        raise IOError(f"the copy of {src} does not match (hash)")
    os.replace(tmp, dst)
    return "copied"


def _target_for(src, pdir, key, other_dirs):
    """Where a file from outside the movie goes inside it: the same sub-path as in the movie it comes from
    (characters/<key>/v1/sheet.png); a character's file always under characters/<key>/; anything else -> input/."""
    for od in sorted(other_dirs, key=len, reverse=True):
        if _inside(src, od):
            parts = os.path.relpath(os.path.normpath(src), od).split(os.sep)
            if key and len(parts) > 2 and parts[0] == "characters":
                return os.path.join(pdir, "characters", key, *parts[2:])
            if key:
                return os.path.join(pdir, "characters", key, "input", parts[-1])
            return os.path.join(pdir, *parts)
    if key:
        return os.path.join(pdir, "characters", key, "input", os.path.basename(src))
    return os.path.join(pdir, "input", os.path.basename(src))


def _map(s, where):
    """A path into a folder that moves -> the same file at the folder's new place (where: {old normcase dir: new dir})."""
    n = _nc(s)
    for old in sorted(where, key=len, reverse=True):
        if n == old:
            return where[old]
        if n.startswith(old + os.sep):
            return os.path.normpath(os.path.join(where[old], os.path.normpath(os.path.abspath(s))[len(old) + 1:]))
    return s


def bring_in(obj, home, pdir, key=None, where=None, dry=False, now_of=None):
    """Point obj (a movie or one character) at files inside pdir: paths into moved folders are mapped (where), files of other
    movies / the films folder are copied in (hash-checked; same sub-path, a character's under characters/<key>/).
    now_of(path) = where that file is right now (a dry run: before any move). Returns (obj, copies [(src, dst, bytes)],
    left [(path, why)], number of changed paths)."""
    where = where or {}
    now_of = now_of or (lambda p: p)
    others = {_nc(v) for v in where.values()} | {_nc(v) for v in movie_dirs(home).values()}
    others.discard(_nc(pdir))
    copies, left, done, changed = [], [], {}, [0]
    taken = set()

    def f(s):
        if not looks_like_path(s):
            return s
        t = _map(s, where)
        if t != s:
            changed[0] += 1
        if _inside(t, pdir):
            return t
        here = now_of(t)
        if not os.path.isfile(here):
            if not os.path.isdir(here):
                left.append((s, "missing"))
            return t
        if not _inside(t, home):
            left.append((s, "outside the films folder"))
            return t
        if _nc(t) in done:
            changed[0] += 1
            return done[_nc(t)]
        dst = _target_for(t, pdir, key, others)
        stem, ext = os.path.splitext(dst)
        k = 2
        while _nc(dst) in taken or (os.path.exists(dst) and not _same(here, dst)):
            dst = f"{stem}_{k}{ext}"
            k += 1
        if not dry:
            copy_checked(here, dst)
        taken.add(_nc(dst))
        copies.append((t, dst, os.path.getsize(here)))
        done[_nc(t)] = dst
        changed[0] += 1
        return dst
    if isinstance(obj, dict) and key is None and isinstance(obj.get("characters"), dict):
        chars = {}
        for ck, c in obj["characters"].items():          # a movie: each character's files under characters/<its key>/
            c2, cp, lf, n = bring_in(c, home, pdir, ck, where, dry, now_of)
            chars[ck] = c2
            for src, dst, b in cp:
                taken.add(_nc(dst))
            copies += cp
            left += lf
            changed[0] += n
        rest = walk({k: v for k, v in obj.items() if k != "characters"}, f)
        rest["characters"] = chars
        out = {k: rest[k] for k in obj}                    # same key order
        return out, copies, left, changed[0]
    return walk(obj, f), copies, left, changed[0]


# ------------------------------------------------------------------ tidy_projects
def _read(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def busy(home):
    """Live render state in the home (a render lock or a job this agent waits for): names of those files."""
    return [n for n in BUSY_FILES if os.path.exists(os.path.join(home, n)) or os.path.exists(os.path.join(home, SYS_DIR, n))]


ARCHIVE_OLD_DAYS = 30


def unused_cast(m):
    """(A bug once let every movie adopt every character of every other movie.) [(key, name)] of characters
    that came from another movie (from_cast) and that nothing else in movie.json names: no shot, line, voice, still, blocking.
    Any mention keeps the character."""
    rest = {k: v for k, v in m.items() if k not in ("characters", "log")}
    text = "\n".join(s for s in _strings(rest)).lower()
    out = []
    for k, c in (m.get("characters") or {}).items():
        if not c.get("from_cast"):
            continue
        names = {str(k).lower(), str(c.get("name", "")).lower(), str(c.get("name", "")).lower().replace(" ", "_")} - {""}
        if not any(re.search(r"(?<![\w])" + re.escape(n) + r"(?![\w])", text) for n in names):
            out.append((k, c.get("name", k)))
    return out


def archive_hint(m, folder, now=None):
    """Why a movie looks like a test or
    leftover (no shots / nothing rendered / an old draft without a cut), or None. Only a suggestion for the user."""
    shots = m.get("shots") or []
    if not shots:
        return "no shots"
    cut_dir = os.path.join(folder, "cut")
    if os.path.isdir(cut_dir) and any(f.lower().endswith((".mp4", ".mov")) for f in os.listdir(cut_dir)):
        return None
    if not any(s.get("state") in ("rendered", "kept", "done") or s.get("kept") or s.get("takes") for s in shots):
        return f"{len(shots)} shot(s), nothing rendered"
    try:
        age = ((now or time.time()) - os.path.getmtime(os.path.join(folder, "movie.json"))) / 86400
    except OSError:
        return None
    return f"no cut, last changed {int(age)} days ago" if age > ARCHIVE_OLD_DAYS else None


def record_files(folder):
    """The movie's own records that keep full paths in their text (look checks, progress): rewritten when the folder moves."""
    out = [os.path.join(folder, "progress.json")]
    lk = os.path.join(folder, "looks")
    if os.path.isdir(lk):
        out += [os.path.join(lk, f) for f in sorted(os.listdir(lk)) if f.lower().endswith(".json")]
    return [f for f in out if os.path.isfile(f)]


def _variants(old):
    o = os.path.normpath(old)
    return sorted({o, o.replace(BS, "/"), o.replace("/", BS)}, key=len, reverse=True)


def _strings(obj):
    acc = []
    walk(obj, lambda s: acc.append(s) or s)
    return acc


def _mentions(f, old):
    try:
        ss = [s.lower() for s in _strings(_read(f))]
    except (OSError, ValueError):
        return False
    vs = [v.lower() for v in _variants(old)]
    return any(v in s for s in ss for v in vs)


def rewrite_record(f, old, new, stamp):
    """Every text in the record that names the old folder (whole paths and paths inside sentences, e.g. a look check's 'do')
    names the new one, in the same slash style. A backup <file>.before_tidy_<stamp> stays beside it. True when it changed."""
    try:
        data = _read(f)
    except (OSError, ValueError):
        return False
    newn = os.path.normpath(new)
    subs = [(re.compile(re.escape(v), re.IGNORECASE), newn.replace(BS, "/") if (BS not in v and "/" in v) else newn.replace("/", BS))
            for v in _variants(old)]

    def fix(s):
        for pt, rep in subs:
            s = pt.sub(lambda _m: rep, s)
        return s
    changed = walk(data, fix)
    if changed == data:
        return False
    shutil.copy2(f, f + f".before_tidy_{stamp}")
    tmp = f + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(changed, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, f)
    return True


def plan(home, archive=(), archive_to=None):
    """Everything tidy_projects would do; nothing is done. Lists of (from, to): moves, archive, system; copies
    (movie, from, to, bytes); rewrites {movie: changed paths}; left (movie, path, why); not_moved (names); problems (text)."""
    home = os.path.abspath(home)
    proj = os.path.join(home, PROJECTS)
    arch = os.path.abspath(archive_to) if archive_to else os.path.join(home, ARCHIVE)
    want = {str(a).strip().lower(): str(a).strip() for a in (archive or []) if str(a).strip()}
    out = {"home": home, "moves": [], "archive": [], "system": [], "system_merge": [], "copies": [], "rewrites": {}, "records": {},
           "left": [], "not_moved": [], "problems": [], "_hints": [], "unused_cast": []}
    try:
        names = sorted(os.listdir(home))
    except OSError as e:
        out["problems"].append(f"the films folder can't be read: {e}")
        return out
    now = {}                                       # movie folder name -> where it is now
    final = {}                                     # movie folder name -> where it is after the tidy
    for d in names:
        src = os.path.join(home, d)
        if _reserved(d) or d in BUSY_FILES:
            continue
        if os.path.isfile(os.path.join(src, "movie.json")):
            dst = os.path.join(proj, d)
            if os.path.exists(dst):
                out["problems"].append(f"{d}: Projects/{d} exists already, so this folder stays where it is")
                continue
            out["moves"].append((src, dst))
            now[d], final[d] = src, dst
        elif d in SYS_FILES or d in SYS_FOLDERS or (os.path.isfile(src) and SYS_FILE_RE.match(d)):
            dst = os.path.join(home, SYS_DIR, d)
            if os.path.exists(dst):
                if os.path.isfile(src) and os.path.isfile(dst):   # merge, keep the newer, back up the other
                    out["system_merge"].append((src, dst, "root" if os.path.getmtime(src) > os.path.getmtime(dst) else "_studio"))
                else:
                    out["problems"].append(f"{d}: _studio/{d} exists already, so the old {d} stays where it is")
                continue
            out["system"].append((src, dst))
        else:
            out["not_moved"].append(d)
    for d in (sorted(os.listdir(proj)) if os.path.isdir(proj) else []):
        if d not in final and os.path.isfile(os.path.join(proj, d, "movie.json")):
            now[d] = final[d] = os.path.join(proj, d)
    for d in sorted(final):
        if d.lower() in want:
            dst = os.path.join(arch, d)
            if os.path.exists(dst):
                out["problems"].append(f"{d}: {dst} exists already, so it is not archived")
                continue
            out["archive"].append((now[d], dst))
            out["moves"] = [(s, t) for s, t in out["moves"] if s != now[d]]
            final[d] = dst
    missing = sorted(v for k, v in want.items() if k not in {d.lower() for d in final})
    if missing:
        out["problems"].append(f"no movie folder named {', '.join(missing)} to archive")
    where, back = {}, {}
    for d in final:
        for old in {os.path.join(home, d), os.path.join(proj, d)}:
            if _nc(old) != _nc(final[d]):
                where[_nc(old)] = final[d]
        back[_nc(final[d])] = now[d]
    for s, t in out["system"]:
        where[_nc(s)] = t
        back[_nc(t)] = s

    def now_of(p):                                   # before the run, a file is still at its old place
        n = _nc(p)
        for new in sorted(back, key=len, reverse=True):
            if n == new or n.startswith(new + os.sep):
                return os.path.normpath(os.path.join(back[new], n[len(new) + 1:])) if n != new else back[new]
        return p
    out["_where"], out["_now"], out["_final"], out["_now_of"] = where, now, final, now_of
    for d in sorted(final):
        try:
            m = resolve(_read(os.path.join(now[d], "movie.json")), now[d])
        except (OSError, ValueError) as e:
            out["problems"].append(f"{d}: movie.json can't be read ({type(e).__name__}); left as it is")
            continue
        out["unused_cast"] += [(d, k, n) for k, n in unused_cast(m)]
        if d.lower() not in want:
            why = archive_hint(m, now[d])
            if why:
                out["_hints"].append((d, why))
        if _nc(now[d]) != _nc(final[d]):
            nrec = sum(1 for f in record_files(now[d]) if _mentions(f, now[d]))
            if nrec:
                out["records"][d] = nrec
        _m, copies, left, n = bring_in(m, home, final[d], None, where, True, now_of)
        out["copies"] += [(d, s, t, b) for s, t, b in copies]
        out["left"] += [(d, p, why) for p, why in left]
        if n:
            out["rewrites"][d] = n
    return out


def plan_id(p):
    """A short fingerprint of a plan: the run must see the plan the user said yes to."""
    keep = {k: v for k, v in p.items() if not k.startswith("_")}
    return hashlib.sha1(json.dumps(keep, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:10]


def run(home, archive=(), archive_to=None, expect_id=None):
    """Do the plan: move the movie folders, archive, copy files in + rewrite paths (movie.json.before_tidy_<stamp> beside
    each), then the system files. Every step goes into <home>/_studio/tidy_log_<stamp>.json as it happens; a failure stops
    there and the log says what was done. Returns (plan, steps)."""
    home = os.path.abspath(home)
    p = plan(home, archive, archive_to)
    if expect_id and plan_id(p) != expect_id:
        raise RuntimeError("the folders changed since the plan was shown; show the new plan and ask again")
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    os.makedirs(os.path.join(home, SYS_DIR), exist_ok=True)
    logf = os.path.join(home, SYS_DIR, f"tidy_log_{stamp}.json")
    steps = []

    def note(*a):
        steps.append(list(a))
        with open(logf, "w", encoding="utf-8") as fh:
            json.dump({"started": stamp, "steps": steps, "left": p["left"], "not_moved": p["not_moved"],
                       "problems": p["problems"]}, fh, indent=1, ensure_ascii=False)
    note("plan", plan_id(p))
    for src, dst in p["moves"] + p["archive"]:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            os.rename(src, dst)
        except OSError:
            shutil.move(src, dst)                    # another drive (an archive folder the user gave)
        note("moved", src, dst)
    if p["unused_cast"]:                            # adopted characters nothing in the movie uses -> archive
        day = dt.datetime.now().strftime("%Y%m%d")
        for d in sorted({x[0] for x in p["unused_cast"]}):
            keys = [k for dd, k, _n in p["unused_cast"] if dd == d]
            f = p["_final"][d]
            mj = os.path.join(f, "movie.json")
            raw = _read(mj)
            shutil.copy2(mj, os.path.join(f, f"movie.json.before_tidy_{stamp}"))
            for k in keys:
                (raw.get("characters") or {}).pop(k, None)
                src = os.path.join(f, "characters", k)
                if os.path.isdir(src):
                    dst = os.path.join(home, ARCHIVE, f"adopted_cast_{day}", d, k)
                    while os.path.exists(dst):
                        dst += "_"
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.move(src, dst)
                    note("archived character", src, dst)
            tmp = mj + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(raw, fh, indent=1, ensure_ascii=False)
            os.replace(tmp, mj)
            mark_written(mj)
            note("dropped adopted characters", mj, keys)
    for d in sorted(p["records"]):
        for rf in record_files(p["_final"][d]):
            if rewrite_record(rf, p["_now"][d], p["_final"][d], stamp):
                note("rewrote record", rf)
    for d, f in sorted(p["_final"].items()):
        mj = os.path.join(f, "movie.json")
        try:
            raw = _read(mj)
        except (OSError, ValueError):
            continue
        m, copies, _left, _n = bring_in(resolve(raw, f), home, f, None, p["_where"], False)
        for s, t, b in copies:
            note("copied", s, t, b, sha256(t))
        new = relativize(m, f)
        if new != raw:
            bak = os.path.join(f, f"movie.json.before_tidy_{stamp}")
            shutil.copy2(mj, bak)
            tmp = mj + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(new, fh, indent=1, ensure_ascii=False)
            os.replace(tmp, mj)
            mark_written(mj)
            note("rewrote", mj, bak)
    for src, dst in p["system"]:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.rename(src, dst)
        note("moved", src, dst)
    for src, dst, keep in p["system_merge"]:
        if keep == "root":                          # the root one is newer: it goes into _studio, the old _studio one stays beside it
            os.rename(dst, dst + f".prev_tidy_{stamp}")
            os.rename(src, dst)
            note("merged", src, dst, dst + f".prev_tidy_{stamp}")
        else:
            os.rename(src, dst + f".older_root_{stamp}")
            note("merged", src, dst + f".older_root_{stamp}")
    note("done", logf)
    return p, steps


def summary(p, limit=40):
    """The plan in plain lines for the user (the long lists cut to limit, with the total)."""
    def cut(xs):
        return xs[:limit] + ([f"... and {len(xs) - limit} more"] if len(xs) > limit else [])
    rel = lambda x: os.path.relpath(x, p["home"]) if _inside(x, p["home"]) else x   # noqa: E731
    mb = sum(c[3] for c in p["copies"]) / 1e6
    out = {"move_movies": cut([f"{rel(s)} -> {rel(t)}" for s, t in p["moves"]]),
           "archive": cut([f"{rel(s)} -> {rel(t)}" for s, t in p["archive"]]),
           "system_files": cut([f"{rel(s)} -> {rel(t)}" for s, t in p["system"]]),
           "system_files_twice": cut([f"{rel(s)} and {rel(t)}: keeping the newer ("
                                      + ("the one in the films folder" if k == "root" else "the one in _studio")
                                      + "), the other kept beside it as a backup" for s, t, k in p.get("system_merge", [])]),
           "look_records_updated": p.get("records", {}),
           "could_archive": [f"{d}: {why}" for d, why in p.get("_hints", [])],
           "unused_characters_to_archive": cut([f"{d}: {n} (came from another movie, nothing here uses it)"
                                                for d, _k, n in p.get("unused_cast", [])]),
           "copy_in": cut([f"{d}: {rel(s)} -> {rel(t)}" for d, s, t, _b in p["copies"]]),
           "copy_total_mb": round(mb, 1),
           "paths_rewritten": p["rewrites"],
           "left_as_is": cut([f"{d}: {x} ({why})" for d, x, why in p["left"]]),
           "not_moved": p["not_moved"], "problems": p["problems"]}
    return {k: v for k, v in out.items() if v not in ([], {}, None) or k in ("move_movies",)}


if __name__ == "__main__":
    pl = plan(sys.argv[1] if len(sys.argv) > 1 else ".")
    print(json.dumps(summary(pl, 200), indent=1, ensure_ascii=False))
