"""Visual self-check: the agent looks at its own output before showing it.

The numeric checks (face match, leak, extra people, staging, cuts) miss what only a look catches: a person bent over looking at the
ground when the action says she looks out, the wrong person's arm on a shoulder, a push-in instead of a crane, a stranger in an
"empty" place picture. Here a local vision model (the one the agent already chats with: Ollama with the 'vision' capability, or a
llama.cpp server started with a vision projector) gets a small contact sheet and a plain description of what was asked, and answers
match yes / no / unsure plus what differs. Only a clear "no" with a named difference counts; taste never does.

No new downloads, no new model: if no vision-capable model answers, the check reports "no data" and never blocks anything.
All HTTP goes through the caller's http() (mumpitz_studio_mcp._http: local only, its write allowlist).
"""
import base64
import json
import os
import re
import subprocess
import tempfile

SHEET_W = 1024      # contact sheet width; 2x2 frames of a 16:9 clip -> 1024x576


AGENT_FRAMES = 8     # in a test the agent's 4-frame sheet missed a 1-2 s action (a hand on a shoulder); 8 frames in time order


def _frames_sheet(ffmpeg, clip, out_png, n=4):
    """n frames spread over the clip, tiled in time order (left to right, top to bottom): n=4 at 10 %, 37 %, 63 %, 90 % in 2x2
    (the local model's calibrated sheet); larger n evenly from 6 % to 94 % in rows of 4, SHEET_W wide."""
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", clip], capture_output=True, text=True, errors="replace").stderr
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", r)
    dur = (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))) if m else 5.0
    tmp = tempfile.mkdtemp(prefix="h3rvis_")
    parts = []
    fr = (0.10, 0.37, 0.63, 0.90) if n == 4 else tuple(0.06 + 0.88 * i / max(1, n - 1) for i in range(n))
    for i, f in enumerate(fr):
        p = os.path.join(tmp, f"f{i}.png")
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{dur * f:.2f}", "-i", clip, "-frames:v", "1",
                        "-vf", f"scale={SHEET_W // 2 if n == 4 else SHEET_W * 3 // 8}:-2", p], capture_output=True)
        if os.path.exists(p):
            parts.append(p)
    if len(parts) < 2:
        return None
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    for p in parts:
        args += ["-i", p]
    k = len(parts)
    if k == 4 and n == 4:
        layout = "0_0|w0_0|0_h0|w0_h0"
    elif n > 4:
        layout = "|".join(("+".join(["w0"] * (i % 4)) or "0") + "_" + ("+".join(["h0"] * (i // 4)) or "0") for i in range(k))
    else:
        layout = "|".join(f"w0*{i}_0".replace("w0*0", "0") for i in range(k))
    args += ["-filter_complex", f"xstack=inputs={k}:layout={layout}", out_png]
    subprocess.run(args, capture_output=True)
    for p in parts:
        os.remove(p)
    os.rmdir(tmp)
    return out_png if os.path.exists(out_png) else None


def _still_small(ffmpeg, image, out_png):
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", image, "-vf", f"scale='min({SHEET_W},iw)':-2", out_png],
                   capture_output=True)
    return out_png if os.path.exists(out_png) else None


def find_backend(http, ollama_port, llama_port, prefer=None):
    """{'kind': 'ollama', 'root', 'model'} | {'kind': 'llama.cpp', 'root'} | None. Ollama: the preferred model (the chat model the
    user runs, or H3R_VISION_MODEL), else a loaded one, if it lists the 'vision' capability. llama.cpp: /props says modalities.vision.
    (In a test the look check loaded the studio's own qwen4-64k, 22.9 GB, in place of the user's qwen4, 23.1 GB): never
    any other installed model, so a look check never loads a model of its own; none -> None (the agent looks itself, or no data)."""
    root = f"http://127.0.0.1:{ollama_port}"
    try:
        from h3r_llm import model_key     # names compared the way Ollama reads them ('qwen4' is 'qwen4:latest')
        tags = {model_key(m.get("name") or m.get("model")): (m.get("name") or m.get("model"))
                for m in json.loads(http(root + "/api/tags", timeout=5)).get("models", [])}
        try:
            loaded = [m.get("name") or m.get("model") for m in json.loads(http(root + "/api/ps", timeout=5)).get("models", [])]
        except Exception:
            loaded = []
        keys = [model_key(x) for x in ([prefer] if prefer else []) + loaded]
        order = [tags[k] for k in dict.fromkeys(keys) if k and k in tags]
        for name in order:
            try:
                caps = json.loads(http(root + "/api/show", data={"model": name}, timeout=10)).get("capabilities") or []
            except Exception:
                continue
            if "vision" in caps:
                return {"kind": "ollama", "root": root, "model": name}
    except Exception:
        pass
    if llama_port:
        root = f"http://127.0.0.1:{llama_port}"
        try:
            props = json.loads(http(root + "/props", timeout=5))
            if (props.get("modalities") or {}).get("vision"):
                return {"kind": "llama.cpp", "root": root}
        except Exception:
            pass
    return None


ANSWER_RULES = ("Answer only with JSON: {\"people_count\": <how many people you can see anywhere, also small or far away>, "
                "\"people_per_frame\": <for a clip: a list with the number of people in each frame, in time order; for a picture: []>, "
                "\"camera_move\": <for a clip: compare the first and the last frame: \"static\", \"push in\" (closer), \"pull out\" "
                "(further), \"rise\" (camera goes up), \"lower\" (camera goes down), \"pan\" or \"unsure\"; for a picture: \"none\">, "
                "\"match\": \"yes\" | \"no\" | \"unsure\", \"differs\": \"<one short sentence naming the clear difference, empty when "
                "match is yes>\", \"differs_kind\": <what the difference is about: \"people\" (a person missing or extra, a different "
                "number of people), \"place\" (a different place or setting), \"camera\" (the camera moves a different way), \"action\" "
                "(the main movement of the shot does not happen at all: they stay seated instead of walking away, nobody runs), "
                "\"detail\" (anything else: where someone looks or turns the face, a hand gesture such as pointing or grabbing, a "
                "small object, an expression, when in the clip something happens, an action only partly done); \"none\" when match "
                "is yes>}. Say \"no\" only for a clear, visible difference in the listed points. Lighting, colour, style, small "
                "details, faces, hair and clothing, and small changes of the same person between frames never count. When the picture "
                "is ambiguous say \"unsure\". Also add \"seen\": \"<one short sentence: who and what is visible in the last frame>\", and "
                "\"action_done\": \"yes\" | \"no\" | \"partly\" | \"unsure\": for a clip, does the main movement of the request "
                "(someone walks or climbs somewhere, sits down, stands up, leaves) happen between the first and the last frame; "
                "\"no\" when the person already stands where the movement should end in the first frame; \"yes\" when the "
                "request names no such movement, and for a picture.")
ACTION_DONE = ("yes", "no", "partly", "unsure")
KINDS = ("people", "place", "camera", "action", "detail", "none")
HARD_KINDS = ("people", "place", "camera", "action")     # a difference of these kinds re-renders; "detail" is a note for the user
# an 'action' difference that is really about gaze, a gesture or timing is a detail (never re-rendered for)
DETAIL_RE = re.compile(r"\b(look(s|ing|ed)? (at|toward|towards|away|up|down|out)|eyes|gaze|glanc\w*|stares?|faces? (toward|towards)|"
                       r"turn(s|ing)? (their|his|her) (face|faces|head|heads)|point(s|ing)?|follow\w* .*with (his|her|their) eyes|"
                       r"in the first|in the last|second\b|seconds\b|too early|too late|frame \d)", re.I)
OPPOSITE = {"rise": "lower", "lower": "rise", "push in": "pull out", "pull out": "push in"}
MOVES = ("static", "push in", "pull out", "rise", "lower", "pan", "unsure", "none")
CAMERA_RE = [("rise", r"\b(crane|boom|jib)s? up\b|\bcrane\b|\brises?\b|\brising\b|\bpedestal up\b"),
             ("lower", r"\b(crane|boom|jib)s? down\b|\blowers?\b|\bdescends?\b"),
             ("push in", r"\bpush(es|ing)?[- ]in\b|\bdoll(y|ies) in\b|\bmoves? (in )?closer\b|\bpushes toward\b"),
             ("pull out", r"\bpull(s|ing)?[- ](back|out)\b|\bdoll(y|ies) (out|back)\b")]


def expected_move(camera_text):
    """A clear camera move the shot asks for ('rise', 'lower', 'push in', 'pull out'), else None (static / handheld are never judged)."""
    import re as _re
    for mv, rx in CAMERA_RE:
        if _re.search(rx, camera_text or "", _re.I):
            return mv
    return None


def question(kind, what, checks):
    """kind: 'clip' | 'place' | 'character'. what: the request in plain words. checks: the points to compare."""
    head = {"clip": "These are four frames from ONE video clip, in time order: top-left, top-right, bottom-left, bottom-right.",
            "place": "This is a generated picture of a place.",
            "character": "This is a generated character sheet of one person (several views of the same person)."}[kind]
    pts = "\n".join(f"- {c}" for c in checks)
    return f"{head}\nIt was made for this request:\n{what}\n\nCompare only these points:\n{pts}\n\n{ANSWER_RULES}"


def _parse(text):
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    m = re.search(r"\{.*\}", text, re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except ValueError:
        j = {}
    match = str(j.get("match", "")).strip().lower()
    if match not in ("yes", "no", "unsure"):
        match = "unsure"
    try:
        pc = int(j.get("people_count"))
    except (TypeError, ValueError):
        pc = None
    mv = str(j.get("camera_move") or "unsure").strip().lower()
    ppf = []
    for x in (j.get("people_per_frame") or [])[:8] if isinstance(j.get("people_per_frame"), list) else []:
        try:
            ppf.append(int(x))
        except (TypeError, ValueError):
            ppf.append(None)
    kd = str(j.get("differs_kind") or "").strip().lower()
    ad = str(j.get("action_done") or "").strip().lower()
    return {"match": match, "differs": str(j.get("differs") or "").strip()[:300], "people_count": pc,
            "seen": str(j.get("seen") or "").strip()[:300], "action_done": ad if ad in ACTION_DONE else "unsure",
            "differs_kind": kd if kd in KINDS else "",
            "camera_move": mv if mv in MOVES else "unsure", "people_per_frame": ppf}


def ask(http, backend, image_png, prompt, timeout=240, per_frame=False):
    b64 = base64.b64encode(open(image_png, "rb").read()).decode()
    if backend["kind"] == "ollama":
        body = {"model": backend["model"], "stream": False, "think": False, "options": {"temperature": 0, "num_predict": 200},
                "format": {"type": "object", "properties": {"people_count": {"type": "integer"},
                                                            "people_per_frame": {"type": "array", "items": {"type": "integer"}},
                                                            "camera_move": {"type": "string", "enum": list(MOVES)},
                                                            "match": {"type": "string", "enum": ["yes", "no", "unsure"]},
                                                            "differs": {"type": "string"},
                                                            "differs_kind": {"type": "string", "enum": list(KINDS)},
                                                            "action_done": {"type": "string", "enum": list(ACTION_DONE)}},
                           "required": ["people_count", "camera_move", "match", "differs", "differs_kind"] + (["people_per_frame"] if per_frame else [])},
                "messages": [{"role": "user", "content": prompt, "images": [b64]}]}
        j = json.loads(http(backend["root"] + "/api/chat", data=body, timeout=timeout))
        return _parse((j.get("message") or {}).get("content", ""))
    body = {"temperature": 0, "max_tokens": 200,
            "messages": [{"role": "user", "content": [{"type": "text", "text": prompt},
                                                      {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}]}]}
    j = json.loads(http(backend["root"] + "/v1/chat/completions", data=body, timeout=timeout))
    return _parse(((j.get("choices") or [{}])[0].get("message") or {}).get("content", ""))


def check(http, backend, ffmpeg, path, kind, what, checks, keep_sheet=None, want_people=None, want_move=None, want_all=None,
          want_max=None, want_action=None):
    """One look. Returns {'verdict': 'ok'|'reroll'|'no data', 'match', 'differs', 'why', 'sheet', 'people_count', 'camera_move'}.
    Two hard facts are decided here, not by the model's overall judgment: want_people=0 (an empty place) and any person seen -> re-roll;
    want_move ('rise' / 'lower' / 'push in' / 'pull out') and the model names the OPPOSITE move -> re-roll (a push-in
    that ends low reads as 'rise', so a neighbouring move never counts)."""
    if not backend:
        return {"verdict": "no data", "why": "no vision-capable local model answered"}
    out = keep_sheet or os.path.join(tempfile.gettempdir(), f"h3rvis_{os.getpid()}_{abs(hash(path)) % 10**8}.png")
    try:
        sheet = _frames_sheet(ffmpeg, path, out) if kind == "clip" else _still_small(ffmpeg, path, out)
        if not sheet:
            return {"verdict": "no data", "why": "could not make the contact sheet"}
        a = ask(http, backend, sheet, question(kind, what, checks), per_frame=bool(kind == "clip" and want_all))
    except Exception as e:
        return {"verdict": "no data", "why": f"vision check failed: {type(e).__name__}: {e}"[:200]}
    finally:
        if not keep_sheet and os.path.exists(out):
            try:
                os.remove(out)
            except OSError:
                pass
    return decide(a, want_people, want_move, keep_sheet, want_all, want_max, want_action)


MISSING_RUN = 2      # frames in a row (of the 4 on the sheet, ~2 s apart) with fewer people than the shot keeps in frame


def missing_stretch(per_frame, want_all):
    """(first, last) frame numbers (1-based) of the first run of MISSING_RUN+ frames where some people are seen but fewer than
    want_all, else None. A frame with nobody visible (a car passing far away, people too small to see) never counts."""
    run = []
    for i, n in enumerate(per_frame or []):
        if n is not None and 0 < n < want_all:
            run.append(i + 1)
            if len(run) >= MISSING_RUN:
                j = i + 1
                while j < len(per_frame) and per_frame[j] is not None and 0 < per_frame[j] < want_all:
                    j += 1
                return run[0], j
        else:
            run = []
    return None


def _only_detail(text):
    """True when EVERY part of the difference is gaze, a gesture or timing (a test: "Sun's head tilts toward the driver instead
    of resting against the side window; her eyes face forward" was downgraded to a detail for the word 'eyes', and the clip stayed kept)."""
    parts = [x.strip() for x in re.split(r"[;.]|,\s*(?:and|but|while)\b|\b(?:and also|while|but)\b", text or "") if len(x.strip()) > 3]
    return bool(parts) and all(DETAIL_RE.search(x) for x in parts)


def decide(a, want_people=None, want_move=None, keep_sheet=None, want_all=None, want_max=None, want_action=None):
    """The hard rules on one answer (from a local model or from the agent's own eyes, report_look): an empty place with people ->
    re-roll; the opposite camera move -> re-roll; match 'no' with a difference of a hard kind (people, place, camera direction, an
    action that does not happen at all) -> re-roll; any other difference (gaze, hands, a small object, timing) is only a note for
    the user; never taste."""
    a = dict(a)
    a.setdefault("match", "yes"); a.setdefault("differs", ""); a.setdefault("people_count", None); a.setdefault("camera_move", "unsure")
    res = {"match": a["match"], "differs": a["differs"], "people_count": a["people_count"], "camera_move": a["camera_move"],
           **({"people_per_frame": a["people_per_frame"]} if a.get("people_per_frame") else {}),
           **({"seen": a["seen"]} if a.get("seen") else {}),
           **({"action_done": a["action_done"]} if want_action and a.get("action_done") else {}),
           **({"sheet": keep_sheet} if keep_sheet else {})}
    if want_people == 0 and (a["people_count"] or 0) > 0:
        n = a["people_count"]
        return {"verdict": "reroll", "why": f"the look check sees {n} {'person' if n == 1 else 'people'} in a place meant to be empty",
                **dict(res, differs=f"{n} {'person' if n == 1 else 'people'} visible")}
    if want_max and (a["people_count"] or 0) > want_max:      # more people than planned, whatever 'match' says
        n = a["people_count"]
        return {"verdict": "reroll", "why": f"the look check sees {n} people; the shot plans {want_max}",
                **dict(res, differs=f"{n} people instead of {want_max}", differs_kind="people")}
    if want_move and OPPOSITE.get(want_move) == a["camera_move"]:   # only the opposite move counts (a push-in that ends low reads as 'rise')
        return {"verdict": "reroll", "why": f"the look check sees the camera {a['camera_move']} instead of {want_move}",
                **dict(res, differs=f"camera {a['camera_move']} instead of {want_move}")}
    gap = missing_stretch(a.get("people_per_frame"), want_all) if want_all and want_all >= 2 else None
    if gap:     # someone the shot keeps in frame is gone for a stretch (a person vanishing, a seat left empty)
        a0, a1 = gap
        return {"verdict": "reroll", "why": (f"a person is missing from frame {a0} to {a1} of 4 ({want_all} people should stay in the "
                                             f"frame; seen: {a['people_per_frame']})"),
                **dict(res, differs=f"only {min(n for n in a['people_per_frame'][a0 - 1:a1] if n is not None)} of {want_all} people in frames {a0}-{a1}")}
    # the shot's main movement (walks up the steps, sits down) asked for on its own: a clear "no" re-renders like an
    # action difference; "partly" is a note for the user
    if want_action and a.get("action_done") == "no":
        return {"verdict": "reroll", "why": f"the look check sees that the movement does not happen: {want_action}",
                **dict(res, differs=a["differs"] if a["match"] == "no" and a["differs"] else f"the movement does not happen: {want_action}",
                       differs_kind="action", movement_not_done=True)}
    if want_action and a.get("action_done") == "partly" and a["match"] != "no":
        return {"verdict": "ok", "note": f"the look check sees the movement only partly: {want_action} (no new render; tell the user)",
                **res}
    if a["match"] == "no" and a["differs"]:
        kind = a.get("differs_kind") or ""
        res["differs_kind"] = kind or "not named"
        if kind == "action" and _only_detail(a["differs"]):
            kind = res["differs_kind"] = "detail"
        if kind in HARD_KINDS:
            return {"verdict": "reroll", "why": f"the look check says it differs ({kind}): {a['differs']}", **res}
        return {"verdict": "ok", "note": f"the look check noticed: {a['differs']} (a detail, so no new render; tell the user)", **res}
    return {"verdict": "ok", **res}


def agent_request(ffmpeg, path, kind, what, checks, sheet_out, want_people=None, want_move=None, want_all=None, want_action=None):
    """The agent may look at pictures itself. No local vision model: the studio makes the same
    contact sheet and question; the agent looks with its own vision and answers through report_look; decide() applies the same rules."""
    os.makedirs(os.path.dirname(sheet_out), exist_ok=True)
    try:
        sheet = _frames_sheet(ffmpeg, path, sheet_out, AGENT_FRAMES) if kind == "clip" else _still_small(ffmpeg, path, sheet_out)
    except Exception as e:
        return {"verdict": "no data", "why": f"could not make the contact sheet: {type(e).__name__}"}
    if not sheet:
        return {"verdict": "no data", "why": "could not make the contact sheet"}
    q = question(kind, what, checks).split(ANSWER_RULES)[0].strip()
    if kind == "clip":
        q = q.replace("These are four frames from ONE video clip, in time order: top-left, top-right, bottom-left, bottom-right.",
                      f"These are {AGENT_FRAMES} frames from ONE video clip, in time order: left to right, then the next row. A short "
                      "action may show in only one or two frames: something seen in any frame is in the clip. When a point shows in "
                      "some frames and not in others, say so ('in part of the shot', which frames) instead of 'never'.")
    return {"verdict": "agent look", "sheet": sheet, "question": q, "want_people": want_people, "want_move": want_move,
            "want_all": want_all, **({"want_action": want_action} if want_action else {})}
