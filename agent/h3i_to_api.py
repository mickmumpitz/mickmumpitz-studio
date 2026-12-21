"""h3i_to_api.py: convert the flat H3R-CHARACTER-CREATOR workflow (default; any flat core-node workflow works) (UI format) to an API prompt and check it against a ComfyUI's /object_info
(read only: GET /object_info, nothing is queued or rendered). Reports missing node types, missing required inputs, widget values that are not in
a combo's list, links whose types do not match. Used for the dry-run check on the office test instance :8198 and to make the API prompts of the
cloud test from the workflow itself.
    python h3i_to_api.py [--host http://127.0.0.1:8198] [--workflow <json>] [--out <api.json>] [--set "NAME=Grace_sheet"] ...
`--set` overrides widget values by node title prefix: "<title prefix>=<value>" (the first widget of that node)."""
import argparse
import json
import os
import sys
import urllib.request

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
WF = os.path.join(os.path.dirname(HERE), "workflows", "261029_MICKMUMPITZ_H3R-CHARACTER-CREATOR_1-0.json")
NOTE_TYPES = {"MarkdownNote", "Note", "Reroute"}


def object_info(host):
    return json.loads(urllib.request.urlopen(host + "/object_info", timeout=120).read())


def _bypass_slot(n, slot, want):
    """The input a bypassed node (mode 4) passes to its output `slot`, as the ComfyUI frontend picks it (ExecutableNodeDTO
    getBypassSlotIndex): the consumer wants any type -> the same slot (else the first input); else the same slot when its type is
    exactly the output's type; else the first input of exactly that type; else none (the link is dropped)."""
    ins = n.get("inputs") or []
    if not ins:
        return None
    if want in ("*", "", None):
        return slot if slot < len(ins) else 0
    out_t = (n.get("outputs") or [{}])[slot].get("type") if slot < len(n.get("outputs") or []) else None
    if slot < len(ins) and ins[slot].get("type") == out_t and out_t not in ("*", ""):
        return slot
    return next((i for i, x in enumerate(ins) if x.get("type") == out_t), None)


def resolve(nodes, links, lid, want=None):
    """A link id -> (origin node id, origin slot) of the node that really runs, or None. Follows Reroutes and bypassed (mode 4)
    nodes, also chains of them, like the frontend; a muted (mode 2) or missing origin, or an unconnected pass-through input, gives None
    (the frontend leaves such an input out of the prompt)."""
    seen = set()
    while lid is not None and lid not in seen:
        seen.add(lid)
        l = links.get(lid)
        n = nodes.get(l[1]) if l else None
        if n is None:
            return None
        if n["type"] == "Reroute":
            lid = ((n.get("inputs") or [{}])[0]).get("link")
            continue
        mode = n.get("mode", 0)
        if mode == 2:
            return None
        if mode == 4:
            k = _bypass_slot(n, l[2], want)
            lid = n["inputs"][k].get("link") if k is not None else None
            continue
        return l[1], l[2]
    return None


def convert(wf, oi, problems):
    links = {l[0]: l for l in wf["links"]}
    nodes = {n["id"]: n for n in wf["nodes"]}
    api = {}
    for n in wf["nodes"]:
        t = n["type"]
        if t in NOTE_TYPES or n.get("mode") in (2, 4):
            continue
        if t not in oi:
            problems.append(f"missing node type {t} (node {n['id']} '{n.get('title')}')")
            continue
        spec = oi[t]["input"]
        order = list(spec.get("required", {}).items()) + list(spec.get("optional", {}).items())
        linked = {i["name"]: i for i in n.get("inputs", []) if i.get("link") is not None}
        src = {name: resolve(nodes, links, i["link"], i.get("type")) for name, i in linked.items()}   # bypass / reroute followed
        widgets = list(n.get("widgets_values") or [])
        wi = 0
        inputs = {}
        for name, d in order:
            typ, opts = d[0], (d[1] if len(d) > 1 else {})
            if typ == "COMFY_AUTOGROW_V3":  # autogrow group (values.a, images.image_1 ...): only its linked members count
                for lname, li in linked.items():
                    if lname.startswith(name + ".") and src[lname]:
                        inputs[lname] = [str(src[lname][0]), src[lname][1]]
                continue
            is_widget = isinstance(typ, list) or typ in ("INT", "FLOAT", "STRING", "BOOLEAN", "COMBO")
            if name in linked and src[name] is None and is_widget:
                pass   # its source is bypassed / muted with nothing to pass on: the widget value counts (below), like the frontend
            elif name in linked and src[name] is None:
                if name in spec.get("required", {}):
                    problems.append(f"node {n['id']} '{n.get('title')}' {t}: required input {name} comes from a bypassed or muted "
                                    "node that passes nothing on")
                continue
            if name in linked and src[name] is not None:
                o_id, o_slot = src[name]
                inputs[name] = [str(o_id), o_slot]
                src_t = nodes[o_id]["outputs"][o_slot]["type"]
                if not is_widget and typ != "*" and "MATCHTYPE" not in typ and src_t not in typ.split(","):
                    problems.append(f"node {n['id']} input {name}: link type {src_t} != {typ}")
                if is_widget and wi < len(widgets):
                    wi += 1  # a linked widget input still occupies its slot in widgets_values
                    if opts.get("control_after_generate") and wi < len(widgets) and isinstance(widgets[wi], str):
                        wi += 1
                continue
            if is_widget:
                if wi >= len(widgets):
                    if name in spec.get("required", {}):
                        problems.append(f"node {n['id']} '{n.get('title')}' {t}: widget {name} has no value")
                    continue
                v = widgets[wi]
                wi += 1
                if opts.get("control_after_generate") and wi < len(widgets) and isinstance(widgets[wi], str) and widgets[wi] in ("fixed", "increment", "decrement", "randomize"):
                    wi += 1
                if isinstance(typ, list) and v not in typ and t == "LoadImage" and name == "image":
                    print(f"  note: node {n['id']} LoadImage '{v}' is not in the server's input folder (copy the file there; not a graph problem)")
                elif isinstance(typ, list) and v not in typ:
                    problems.append(f"node {n['id']} {t}.{name}: '{v}' is not in the list of the server")
                inputs[name] = v
            elif name in spec.get("required", {}):
                problems.append(f"node {n['id']} '{n.get('title')}' {t}: required input {name} is not connected")
        for name in linked:
            if name not in inputs and src[name] is not None and name not in dict(order):
                problems.append(f"node {n['id']} {t}: connected input {name} is unknown to the server")
        api[str(n["id"])] = {"class_type": t, "inputs": inputs, "_meta": {"title": n.get("title") or t}}
    return api


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="http://127.0.0.1:8198")
    ap.add_argument("--workflow", default=WF)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    wf = json.load(open(a.workflow, encoding="utf-8"))
    problems = []
    api = convert(wf, object_info(a.host), problems)
    print(f"{os.path.basename(a.workflow)}: {len(api)} API nodes, {len(problems)} problems")
    for p in problems:
        print("  -", p)
    if a.out and not problems:
        json.dump(api, open(a.out, "w", encoding="utf-8"), indent=1)
        print("wrote", a.out)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
