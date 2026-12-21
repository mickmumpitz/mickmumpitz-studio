"""Scene set map: where the fixed things of a scene stand (a lighthouse, a house, a tree, a parked car), and what one camera
direction sees of them.

Why (user feedback on a test film): "the prompt tool does not seem to have spatial understanding. it always tries to add all elements to the
prompt resulting in doubling, a lighthouse that is in the background in the water". Every shot's place text named the lighthouse with no
position; the model put it behind the people, where the sea was, and S01 / S05 named it 2-4 times (place, summary, beat, action).

The map holds each thing once, with its direction seen from the scene's front view (the wide shot / master): left, centre, right
(the background of the front view) or behind (behind the front camera: only reverse shots see it), plus where it stands ('on the rocky
point'). A shot's camera direction (the same yaw table as the 360 views: h3r_location360.SHOTS) and lens decide which things are in
its frame and where; the shot's text names only those, once, with position words. The other mentions in the place text and summary are
taken out, so each thing is described once."""
import math
import re

WHERE = ("left", "centre", "right", "behind")
# direction of a thing from the scene's centre, in degrees from the front view (0 = straight ahead, + = right)
WHERE_YAW = {"left": -24.0, "centre": 0.0, "right": 24.0, "behind": 180.0}
SENSOR_W = 36.0          # full-frame width: horizontal field of view from the lens
MARGIN = 14.0            # degrees past the frame edge that still show (a wide background, a soft edge)
CLOSE_SIZES = ("MCU", "CU", "ECU", "INSERT")
# prepositions that put a thing next to the ground words of a clause ('wet rocks below a lighthouse'): the phrase is cut out
PREP_RE = (r"(?:below|beneath|under(?:neath)?|near|beside|next to|by|at the foot of|in front of|behind|with|and|under the shadow of|"
           r"around|towards?|facing|overlooked by|dominated by|in the shadow of)")
# a summary keeps where people look or go ('both turn toward the lighthouse'); only the phrases that place a thing are cut
PLACE_PREP_RE = r"(?:below|beneath|under(?:neath)?|near|beside|next to|by|at the foot of|in front of|in the shadow of|overlooked by)"


def head_noun(thing):
    """'the white lighthouse with a red gallery' -> 'lighthouse' (the word that names it in other text)."""
    core = re.split(r"\s+(?:with|on|in|of|at|near|by|that|which|whose|from)\s+", str(thing).strip(), maxsplit=1)[0]
    words = re.findall(r"[A-Za-z][A-Za-z-]*", core)
    return words[-1].lower() if words else ""


def noun_re(thing, extra=()):
    nouns = {head_noun(thing)} | {str(x).lower() for x in extra if x}
    nouns = sorted((n for n in nouns if n), key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(re.escape(n) + r"(?:e?s)?" for n in nouns) + r")\b", re.I) if nouns else None


def clean_things(things):
    """Validate a set map list; returns (list, error)."""
    out = []
    for it in things or []:
        if not isinstance(it, dict) or not str(it.get("thing", "")).strip():
            return None, "things: [{thing: 'the white lighthouse with a red gallery', where: left | centre | right | behind, placed_on: 'on the rocky point'}]"
        w = str(it.get("where", "")).strip().lower()
        w = {"center": "centre", "middle": "centre", "back": "behind", "behind the camera": "behind", "behind camera": "behind",
             "distance": "centre", "background": "centre"}.get(w, w)
        if w not in WHERE:
            return None, f"where for '{it['thing']}': one of {', '.join(WHERE)} (seen from the scene's wide shot; behind = behind that camera)"
        on = it.get("placed_on", it.get("on", ""))       # 'placed_on' (words); old 'on' kept; a bool = no place given
        on = "" if isinstance(on, bool) or on is None else str(on).strip().rstrip(".")
        out.append({"thing": str(it["thing"]).strip().rstrip("."), "where": w, "on": on,
                    "names": [str(x).strip().lower() for x in (it.get("names") or []) if str(x).strip()]})
    return out, None


def fov(lens_mm):
    return math.degrees(2 * math.atan(SENSOR_W / 2 / max(10.0, float(lens_mm))))


def visible(things, cam_yaw, lens_mm, reverse=False):
    """[(thing, position words)] in the frame, [thing] out of it. position words: 'in the background on the left', ..."""
    half = fov(lens_mm) / 2
    seen, out = [], []
    for it in things:
        rel = (WHERE_YAW[it["where"]] - cam_yaw + 180.0) % 360.0 - 180.0
        if abs(rel) > half + MARGIN:
            out.append(it)
            continue
        third = half / 3
        pos = "on the left" if rel < -third else ("on the right" if rel > third else "in the centre")
        if abs(rel) > half:
            pos = "at the left edge of the frame" if rel < 0 else "at the right edge of the frame"
        seen.append((it, pos))
    return seen, out


def strip_things(text, things, summary=False):
    """Take the things out of a place text or summary: a phrase that attaches a thing to the ground words ('below a white lighthouse
    with a red gallery') is cut out, a clause that is only about it is dropped. The rest stays word for word."""
    t = str(text or "")
    prep = PLACE_PREP_RE if summary else PREP_RE
    for it in things:
        rx = noun_re(it["thing"], it.get("names"))
        if not rx or not rx.search(t):
            continue
        # 1) a prepositional phrase holding the thing, up to the next comma / full stop / semicolon
        t2 = re.sub(r"\s*,?\s*\b" + prep + r"\s+(?:(?:an?|the|its|their|his|her)\s+)?[^,.;]*?" + rx.pattern + r"[^,.;]*", "", t, flags=re.I)
        if not rx.search(t2) or summary:
            t = t2
            continue
        # 2) whole clauses that name it
        parts = re.split(r"(?<=[,.;])\s+", t2)
        keep = []
        for p in parts:
            if not rx.search(p):
                keep.append(p)
            elif p.rstrip().endswith(".") and keep:          # a dropped sentence: the clause before it ends the sentence
                keep[-1] = keep[-1].rstrip().rstrip(",;") + "."
        t = " ".join(keep)
    t = re.sub(r"\s+([,.;])", r"\1", t)
    t = re.sub(r"([,;])\s*([.;])", r"\2", t)
    t = re.sub(r"^[\s,;.]+", "", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    if t and not t.endswith((".", "!", "?")):
        t = t.rstrip(",;") + "."
    return t[:1].upper() + t[1:] if t else t


def things_sentence(seen, close=False):
    """One sentence per visible thing, each once, with its position: 'The white lighthouse with a red gallery stands on the rocky
    point in the background on the left, on solid ground.'"""
    out = []
    for it, pos in seen:
        name = it["thing"]
        name = name[:1].upper() + name[1:]
        on = f" {it['on']}" if it.get("on") else ""
        soft = ", soft and out of focus" if close else ""
        ground = "" if re.search(r"\b(on|in|at|across|along|over|above|upon)\b", it.get("on", ""), re.I) else ", on solid ground"
        out.append(f"{name} stands{on} in the background {pos}{ground}{soft}, the only one in the picture.")
    return " ".join(out)


def detect_landmarks(text):
    """Fixed things the place text puts somewhere in the view without saying where: a landmark attached to the ground words by a
    preposition ('wet rocks below a white lighthouse', 'a field beside an old barn') or 'in the distance'. Used only for the default
    (left of the wide shot) and check_plan's question. The place the scene happens in ('a wooden pier at dusk', 'on the porch of a
    house') is not one: the people are in it, it is not a thing in the view."""
    nouns = (r"(?:lighthouse|tower|church|chapel|cathedral|temple|shrine|pagoda|castle|windmill|water tower|bridge|statue|monument|"
             r"fountain|house|cottage|cabin|barn|farmhouse|hut|mill|torii|ruins?|waterfall|silo|mast|crane|volcano|mountain|"
             r"skyscraper|tree|oak|palm)")
    name = r"(?:an?|the)\s+(?:[a-z-]+\s+){0,3}" + nouns + r"(?:\s+with\s+[^,.;]*)?"
    rx1 = re.compile(r"\b" + PLACE_PREP_RE + r"\s+(" + name + r")", re.I)
    rx2 = re.compile(r"\b(" + name + r")[^,.;]{0,30}?\bin the (?:far )?distance\b", re.I)
    found, seen = [], set()
    for rx in (rx1, rx2):
        for mm in rx.finditer(str(text or "")):
            nm = mm.group(1).strip()
            n = head_noun(nm)
            if n and n not in seen:
                seen.add(n)
                found.append(nm)
    return found


def drop_repeats(text, things, owner):
    """Each thing once: the clauses of a summary / beat that name a thing the shot's action (owner) already names are dropped
    ('The keeper helps the man up; both turn toward the lighthouse.' next to an action that turns them toward it)."""
    t = str(text or "")
    for it in things:
        rx = noun_re(it["thing"], it.get("names"))
        if not rx or not rx.search(t) or not rx.search(str(owner or "")):
            continue
        parts = re.split(r"(?<=[,.;])\s+", t)
        keep = []
        for p in parts:
            if not rx.search(p):
                keep.append(p)
            elif keep:
                keep[-1] = keep[-1].rstrip().rstrip(",;") + ("." if p.rstrip().endswith((".", ";")) or p is parts[-1] else ",")
        t = " ".join(keep).strip()
    return t
