"""Runs inside Blender (headless): builds the H3R gray-box set from a job file and renders it from the shot camera.
    blender --background --factory-startup --python h3r_layout_blender.py -- <job.json>
Workbench, flat gray studio light with cavity and outlines (the look that was tested with 'Exact layout')."""
import json
import math
import sys

import bpy

job = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))
sc = bpy.context.scene
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)


def parent_empty(name, x, y, z, rot):
    e = bpy.data.objects.new(name, None)
    sc.collection.objects.link(e)
    e.location = (x, y, z)
    e.rotation_euler = (0, 0, math.radians(rot))
    return e


def box(name, loc, size, parent=None):
    bpy.ops.mesh.primitive_cube_add(location=loc)
    o = bpy.context.object
    o.name = name
    o.scale = (size[0] / 2, size[1] / 2, size[2] / 2)
    if parent:
        o.parent = parent
    return o


def cyl(name, loc, r, depth, parent=None, r2=None, verts=24):
    if r2 is None:
        bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=r, depth=depth, location=loc)
    else:
        bpy.ops.mesh.primitive_cone_add(vertices=verts, radius1=r, radius2=r2, depth=depth, location=loc)
    o = bpy.context.object
    o.name = name
    if parent:
        o.parent = parent
    return o


def sphere(name, loc, r, parent=None):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=loc)
    o = bpy.context.object
    o.name = name
    if parent:
        o.parent = parent
    return o


box("ground", (0, 0, -0.05), (400, 400, 0.1))
for ob in job["objects"]:
    k, (w, d, h), z0 = ob["kind"], ob["size"], ob["z"] or 0.0
    p = parent_empty(ob["name"], ob["at"][0], ob["at"][1], z0, ob["rotate"])
    n = ob["name"]
    if k in ("box", "wall", "platform", "door", "window"):
        box(n + "_m", (0, 0, h / 2), (w, d, h), p)
    elif k == "stairs":
        N = ob["steps"]
        for i in range(N):
            box(f"{n}_{i:03d}", (0, i * d / N + d / N / 2, (i + 1) * h / N / 2), (w, d / N, (i + 1) * h / N), p)
            # each riser a darker gray, so the steps read as steps in the gray clip
            box(f"{n}_{i:03d}_riser", (0, i * d / N - 0.006, (i + 0.5) * h / N), (w * 0.999, 0.012, h / N * 0.96), p)
    elif k == "arch":                         # a wall with an opening, the top of the opening arched (slices, no booleans)
        ow, oh = ob["opening"]
        side = (w - ow) / 2
        for s in (-1, 1):
            box(f"{n}_side{s}", (s * (ow / 2 + side / 2), 0, h / 2), (side, d, h), p)
        r = ow / 2
        spring = oh - r if ob.get("round", True) else oh
        M = 14
        for i in range(M):
            x0 = -ow / 2 + i * ow / M
            xm = x0 + ow / M / 2
            top = spring + (math.sqrt(max(0.0, r * r - xm * xm)) if ob.get("round", True) else 0.0)
            box(f"{n}_head{i:02d}", (xm, 0, (top + h) / 2), (ow / M + 0.002, d, max(0.02, h - top)), p)
    elif k == "cylinder":
        cyl(n + "_m", (0, 0, h / 2), w / 2, h, p)
    elif k == "cone":
        cyl(n + "_m", (0, 0, h / 2), w / 2, h, p, r2=0.0)
    elif k == "sphere":
        sphere(n + "_m", (0, 0, w / 2), w / 2, p)
    elif k == "gate":
        for s in (-1, 1):
            cyl(f"{n}_post{s}", (s * w * 0.42, 0, h / 2), max(0.1, w * 0.04), h, p)
        box(n + "_top", (0, 0, h - 0.18), (w * 1.12, max(0.25, d), 0.36), p)
        box(n + "_mid", (0, 0, h * 0.8), (w * 0.9, max(0.2, d * 0.7), 0.22), p)
    elif k == "tree" and ob.get("crown") == "cone":
        cyl(n + "_trunk", (0, 0, h * 0.2), max(0.12, w * 0.07), h * 0.4, p)
        cyl(n + "_crown", (0, 0, h * 0.62), w / 2, h * 0.76, p, r2=0.0, verts=16)
    elif k == "tree":                         # a broadleaf tree: trunk + a round crown of overlapping balls
        cyl(n + "_trunk", (0, 0, h * 0.25), max(0.12, w * 0.07), h * 0.5, p)
        for j, (dx, dy, dz, f) in enumerate(((0, 0, 0.68, 1.0), (-0.22, 0.05, 0.62, 0.8), (0.22, -0.05, 0.62, 0.8),
                                             (0.05, 0.2, 0.75, 0.75), (-0.05, -0.2, 0.8, 0.7))):
            sphere(f"{n}_crown{j}", (dx * w, dy * w, h * dz), w * 0.32 * f, p)
    elif k == "car":
        box(n + "_body", (0, 0, h * 0.33), (w, d, h * 0.42), p)
        box(n + "_cabin", (0, -d * 0.05, h * 0.75), (w * 0.88, d * 0.5, h * 0.45), p)
        for sx in (-1, 1):
            for sy in (-1, 1):
                o = cyl(f"{n}_wheel{sx}{sy}", (sx * w * 0.45, sy * d * 0.32, h * 0.22), h * 0.22, w * 0.14, p)
                o.rotation_euler = (0, math.radians(90), 0)
    elif k == "table":
        box(n + "_top", (0, 0, h - 0.03), (w, d, 0.06), p)
        for sx in (-1, 1):
            for sy in (-1, 1):
                box(f"{n}_leg{sx}{sy}", (sx * (w / 2 - 0.06), sy * (d / 2 - 0.06), (h - 0.06) / 2), (0.06, 0.06, h - 0.06), p)
    elif k == "chair":
        box(n + "_seat", (0, 0, 0.45), (w, d, 0.06), p)
        box(n + "_back", (0, d / 2 - 0.03, (0.45 + h) / 2), (w, 0.06, h - 0.45), p)
        for sx in (-1, 1):
            for sy in (-1, 1):
                box(f"{n}_leg{sx}{sy}", (sx * (w / 2 - 0.04), sy * (d / 2 - 0.04), 0.22), (0.05, 0.05, 0.44), p)
    elif k == "bed":
        box(n + "_m", (0, 0, h / 2), (w, d, h), p)
        box(n + "_head", (0, d / 2 - 0.05, h + 0.35), (w, 0.1, 0.7), p)
    elif k == "lantern":                      # stone lantern: foot, post, fire box, roof, knob
        box(n + "_foot", (0, 0, h * 0.06), (w, d, h * 0.12), p)
        cyl(n + "_post", (0, 0, h * 0.34), w * 0.22, h * 0.44, p, verts=8)
        box(n + "_fire", (0, 0, h * 0.65), (w * 0.7, d * 0.7, h * 0.18), p)
        cyl(n + "_roof", (0, 0, h * 0.82), w * 0.75, h * 0.16, p, r2=w * 0.12, verts=4).rotation_euler = (0, 0, math.radians(45))
        sphere(n + "_knob", (0, 0, h * 0.94), w * 0.1, p)
    elif k == "roof":                         # a hipped roof: four-sided, wider than it is high
        o = cyl(n + "_m", (0, 0, h / 2), 0.7071, h, p, r2=0.12, verts=4)
        o.rotation_euler = (0, 0, math.radians(45))
        o.scale = (w, d, 1)
    elif k == "pagoda":                       # tiers of walls, each under a wide roof, smaller going up
        T = ob.get("tiers") or 3
        z, th = 0.0, h / (T + 0.6)
        for i in range(T):
            f = 1.0 - i * 0.18
            box(f"{n}_wall{i}", (0, 0, z + th * 0.35), (w * 0.62 * f, d * 0.62 * f, th * 0.7), p)
            r = cyl(f"{n}_roof{i}", (0, 0, z + th * 0.85), 0.7071, th * 0.3, p, r2=0.45, verts=4)
            r.rotation_euler = (0, 0, math.radians(45))
            r.scale = (w * f, d * f, 1)
            z += th
        cyl(n + "_spire", (0, 0, z + th * 0.3), 0.12, th * 0.6, p, verts=8)
    elif k == "house":                        # walls and a gabled roof
        box(n + "_walls", (0, 0, h * 0.32), (w, d, h * 0.64), p)
        r = cyl(n + "_roof", (0, 0, h * 0.82), 0.5, w, p, verts=3)
        r.rotation_euler = (math.radians(90), 0, math.radians(90))
        r.scale = (d * 1.25, h * 0.36 / 0.75 * 1.0, 1.08)
    elif k == "railing":
        N = max(2, int(w / 1.2) + 1)
        for i in range(N):
            box(f"{n}_post{i}", (-w / 2 + i * w / (N - 1), 0, h / 2), (0.08, 0.08, h), p)
        box(n + "_rail", (0, 0, h - 0.03), (w, 0.08, 0.06), p)
        box(n + "_mid", (0, 0, h * 0.5), (w, 0.04, 0.04), p)
    elif k == "counter":                      # cabinets with a top that overhangs at the front
        box(n + "_cab", (0, 0.02, (h - 0.04) / 2), (w, d - 0.04, h - 0.04), p)
        box(n + "_top", (0, 0, h - 0.02), (w + 0.02, d + 0.03, 0.04), p)
    elif k == "boat":                         # hull narrowing to the bow (+y), low seats
        box(n + "_hull", (0, -d * 0.1, h * 0.25), (w, d * 0.8, h * 0.5), p)
        o = cyl(n + "_bow", (0, d * 0.3, h * 0.25), 0.7071, h * 0.5, p, r2=0.05, verts=4)
        o.rotation_euler = (0, 0, math.radians(45)); o.scale = (w * 0.98, d * 0.4, 1)
        box(n + "_seat", (0, -d * 0.1, h * 0.5), (w * 0.9, 0.3, 0.06), p)
    elif k == "bench":
        box(n + "_seat", (0, 0, h - 0.03), (w, d, 0.06), p)
        for sx in (-1, 1):
            box(f"{n}_leg{sx}", (sx * (w / 2 - 0.1), 0, (h - 0.06) / 2), (0.08, d * 0.9, h - 0.06), p)
    elif k == "lamppost":
        cyl(n + "_pole", (0, 0, h * 0.47), w * 0.25, h * 0.94, p, verts=12)
        box(n + "_lamp", (0, 0, h * 0.96), (w * 1.2, w * 1.2, h * 0.08), p)
    elif k == "rock":
        o = sphere(n + "_m", (0, 0, h / 2), 0.5, p)
        o.scale = (w, d, h)
    elif k == "bush":
        o = sphere(n + "_m", (0, 0, h / 2), 0.5, p)
        o.scale = (w, d, h)


COLORS = {"red": (0.80, 0.08, 0.06), "blue": (0.06, 0.25, 0.85), "green": (0.08, 0.60, 0.15), "yellow": (0.95, 0.80, 0.05),
          "purple": (0.50, 0.12, 0.70), "orange": (0.95, 0.42, 0.04), "cyan": (0.05, 0.70, 0.80), "pink": (0.95, 0.40, 0.65)}
GRAY = (0.8, 0.8, 0.8, 1.0)
RISER = (0.52, 0.52, 0.52, 1.0)          # the stairs' risers
for o in bpy.data.objects:
    if o.type == "MESH":
        o.color = RISER if o.name.endswith("_riser") else GRAY


def limb(name, a, b, r, parent, r2=None):
    """A rounded segment from a to b (local metres): a cylinder (or a taper) with a ball at each end."""
    from mathutils import Vector
    va, vb = Vector(a), Vector(b)
    v = vb - va
    mid = (va + vb) / 2
    o = cyl(name, tuple(mid), r, max(0.01, v.length), parent, r2=r2, verts=16)
    o.rotation_mode = "QUATERNION"
    o.rotation_quaternion = v.to_track_quat("Z", "Y")
    sphere(name + "_a", tuple(va), r, parent)
    sphere(name + "_b", tuple(vb), r2 if r2 is not None else r, parent)
    return o


def figure(f):
    """A mannequin 1.72 m tall at scale k, facing -y (the nose shows where the face is). Joints (metres over its feet / seat)."""
    k = f["height"] / 1.72
    p = parent_empty("fig_" + f["name"], f["at"][0], f["at"][1], f["z"], f["facing"])
    n = f["name"]
    pose = f["pose"]
    S = lambda *v: tuple(x * k for x in v)
    if pose == "lying":
        limb(n + "_body", S(0, -0.55, 0.14), S(0, 0.45, 0.14), 0.16 * k, p)
        limb(n + "_legL", S(-0.09, -0.55, 0.1), S(-0.1, -1.4, 0.07), 0.07 * k, p)
        limb(n + "_legR", S(0.09, -0.55, 0.1), S(0.1, -1.4, 0.07), 0.07 * k, p)
        limb(n + "_armL", S(-0.22, 0.4, 0.14), S(-0.25, -0.2, 0.08), 0.045 * k, p)
        limb(n + "_armR", S(0.22, 0.4, 0.14), S(0.25, -0.2, 0.08), 0.045 * k, p)
        h = sphere(n + "_head", S(0, 0.72, 0.15), 0.11 * k, p); h.scale = (1, 1.18, 1)
        return
    if pose == "sitting":       # on a seat at z = 0: hips on it, thighs forward, shins down, hands on the thighs
        hip, sh, neck0, neck1, head = 0.1, 0.56, 0.6, 0.68, 0.78
        for s in (-1, 1):
            limb(f"{n}_thigh{s}", S(s * 0.1, 0.02, hip), S(s * 0.11, -0.44, hip + 0.02), 0.075 * k, p, r2=0.06 * k)
            limb(f"{n}_shin{s}", S(s * 0.11, -0.44, hip + 0.02), S(s * 0.11, -0.47, -0.38), 0.055 * k, p, r2=0.045 * k)
            limb(f"{n}_foot{s}", S(s * 0.11, -0.47, -0.41), S(s * 0.11, -0.62, -0.42), 0.04 * k, p)
            limb(f"{n}_uarm{s}", S(s * 0.2, 0.0, sh), S(s * 0.22, -0.08, sh - 0.27), 0.045 * k, p, r2=0.04 * k)
            limb(f"{n}_farm{s}", S(s * 0.22, -0.08, sh - 0.27), S(s * 0.14, -0.33, hip + 0.12), 0.04 * k, p, r2=0.032 * k)
        limb(n + "_pelvis", S(0, 0.03, hip + 0.02), S(0, 0.02, hip + 0.14), 0.15 * k, p)
        limb(n + "_torso", S(0, 0.02, hip + 0.14), S(0, 0.0, sh - 0.14), 0.13 * k, p, r2=0.145 * k)
        limb(n + "_shoulders", S(-0.18, 0.0, sh - 0.02), S(0.18, 0.0, sh - 0.02), 0.06 * k, p)
        limb(n + "_neck", S(0, 0.0, neck0), S(0, -0.01, neck1), 0.05 * k, p)
        h = sphere(n + "_head", S(0, -0.02, head), 0.105 * k, p); h.scale = (0.9, 1.0, 1.2)
        box(n + "_nose", S(0, -0.125, head - 0.01), S(0.035, 0.05, 0.045), p)
        return
    # standing / walking: feet at z = 0
    sw = (0.24 if pose == "walking" else 0.0) * f.get("stride_sign", 1)   # stride: one leg forward, the opposite arm forward
    for s in (-1, 1):
        fwd = -sw * s                            # left leg (s=-1) forward (-y) when walking
        limb(f"{n}_thigh{s}", S(s * 0.09, 0, 0.92), S(s * 0.1, fwd * 0.5, 0.5), 0.075 * k, p, r2=0.06 * k)
        limb(f"{n}_shin{s}", S(s * 0.1, fwd * 0.5, 0.5), S(s * 0.1, fwd, 0.08), 0.055 * k, p, r2=0.045 * k)
        limb(f"{n}_foot{s}", S(s * 0.1, fwd, 0.05), S(s * 0.1, fwd - 0.17, 0.04), 0.04 * k, p)
        arm = sw * s * 0.8                       # the opposite arm swings
        limb(f"{n}_uarm{s}", S(s * 0.2, 0, 1.42), S(s * 0.23, -arm * 0.5, 1.13), 0.045 * k, p, r2=0.04 * k)
        limb(f"{n}_farm{s}", S(s * 0.23, -arm * 0.5, 1.13), S(s * 0.24, -arm, 0.86), 0.04 * k, p, r2=0.032 * k)
    limb(n + "_pelvis", S(0, 0, 0.9), S(0, 0, 1.02), 0.15 * k, p)
    limb(n + "_torso", S(0, 0, 1.02), S(0, 0, 1.28), 0.13 * k, p, r2=0.145 * k)
    limb(n + "_shoulders", S(-0.18, 0, 1.4), S(0.18, 0, 1.4), 0.06 * k, p)
    limb(n + "_neck", S(0, 0, 1.46), S(0, -0.01, 1.54), 0.05 * k, p)
    h = sphere(n + "_head", S(0, -0.02, 1.63), 0.105 * k, p); h.scale = (0.9, 1.0, 1.2)
    box(n + "_nose", S(0, -0.125, 1.62), S(0.035, 0.05, 0.045), p)


def key_path(f, empty):
    """The figure follows its keyframes [frame, x, y, z, facing]."""
    for fr, x, y, z, fc in f["keys"]:
        empty.location = (x, y, z)
        empty.rotation_euler = (0, 0, math.radians(fc))
        empty.keyframe_insert("location", frame=fr)
        empty.keyframe_insert("rotation_euler", frame=fr)


STEP_FRAMES = 6                           # the stride changes every 6 frames (two steps a second at 24 fps)
for f in job["figures"]:
    c = COLORS.get(f.get("color"), COLORS["red"]) if job.get("colors", True) else GRAY[:3]
    sets = [dict(f)] if not f.get("keys") else [dict(f, stride_sign=1), dict(f, name=f["name"] + "_b", stride_sign=-1)]
    for si, g in enumerate(sets):
        before = set(bpy.data.objects)
        figure(g)
        new = set(bpy.data.objects) - before
        for o in new:
            if o.type == "MESH":
                o.color = (c[0], c[1], c[2], 1.0)
        if f.get("keys"):
            key_path(f, bpy.data.objects["fig_" + g["name"]])
            if f.get("pose") == "walking":
                for o in new:
                    if o.type != "MESH":
                        continue
                    for fr in range(1, job["frames"] + 1, STEP_FRAMES):
                        o.hide_render = ((fr - 1) // STEP_FRAMES) % 2 != si
                        o.keyframe_insert("hide_render", frame=fr)
            elif si == 1:                 # not walking (sitting on a moving thing ...): one set only
                for o in new:
                    if o.type == "MESH":
                        o.hide_render = True

cj = job["camera"]
bpy.ops.object.camera_add()
cam = bpy.context.object
sc.camera = cam
cam.data.sensor_width = 36
cam.data.clip_end = 2000
tgt = bpy.data.objects.new("target", None)
sc.collection.objects.link(tgt)
con = cam.constraints.new("TRACK_TO")
con.target = tgt
con.track_axis = "TRACK_NEGATIVE_Z"
con.up_axis = "UP_Y"
N = max(1, job["frames"])
sc.frame_start, sc.frame_end = 1, N
sc.render.fps = job.get("fps", 24)
for fr, c in ((1, cj["start"]), (N, cj["end"])):
    cam.location = c["pos"]
    cam.keyframe_insert("location", frame=fr)
    tgt.location = c["look"]
    tgt.keyframe_insert("location", frame=fr)
    cam.data.lens = c["lens"]
    cam.data.keyframe_insert("lens", frame=fr)

if job.get("depth"):
    # A/B (H3R_LAYOUT_CTL=depth): the same set as a depth image, near = bright, far = black: camera distance through a
    # map range into an emission material on every object, on a black world. One range for the whole clip (no flicker).
    from mathutils import Vector
    pts = []
    for o in bpy.data.objects:
        if o.type == "MESH" and max(o.dimensions) <= 40:
            pts += [o.matrix_world @ Vector(c) for c in o.bound_box]
    cps = [Vector(cj["start"]["pos"]), Vector(cj["end"]["pos"])]
    ds = [(p - c).length for p in pts for c in cps] or [30.0]
    far, near = 1.15 * max(ds), max(0.3, 0.8 * min(ds))
    mat = bpy.data.materials.new("h3r_depth")
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    cd = nt.nodes.new("ShaderNodeCameraData")
    inv = nt.nodes.new("ShaderNodeMath")          # disparity (1 / distance), like a depth model's output
    inv.operation = "DIVIDE"
    inv.inputs[0].default_value = 1.0
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value, mr.inputs["From Max"].default_value = 1.0 / far, 1.0 / near
    mr.inputs["To Min"].default_value, mr.inputs["To Max"].default_value = 0.0, 1.0
    mr.clamp = True
    em = nt.nodes.new("ShaderNodeEmission")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(cd.outputs["View Z Depth"], inv.inputs[1])
    nt.links.new(inv.outputs["Value"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    bpy.context.view_layer.material_override = mat
    w = bpy.data.worlds.new("h3r_black")
    w.color = (0, 0, 0)
    w.use_nodes = True
    for n in w.node_tree.nodes:
        if n.type == "BACKGROUND":
            n.inputs[0].default_value = (0, 0, 0, 1)
            n.inputs[1].default_value = 0.0
    sc.world = w
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE", "CYCLES"):
        try:
            sc.render.engine = eng
            break
        except TypeError:
            continue
    if sc.render.engine == "CYCLES":
        sc.cycles.samples = 4
    try:
        sc.view_settings.view_transform = "Standard"
    except TypeError:
        pass
    print("H3R DEPTH near", round(near, 2), "far", round(far, 2), sc.render.engine)
else:
    sc.render.engine = "BLENDER_WORKBENCH"
sh = sc.display.shading
sh.light = "STUDIO"
sh.color_type = "OBJECT"          # set gray, each person in their own colour
sh.show_cavity = True
sh.show_object_outline = True
sh.show_shadows = True
sc.render.resolution_x, sc.render.resolution_y = job["width"], job["height"]
sc.render.resolution_percentage = 100
isf = sc.render.image_settings
if job.get("still"):
    if hasattr(isf, "media_type"):
        isf.media_type = "IMAGE"
    isf.file_format = "PNG"
    sc.frame_set(1)
    sc.render.filepath = job["out"]
    bpy.ops.render.render(write_still=True)
else:
    if hasattr(isf, "media_type"):
        isf.media_type = "VIDEO"
    try:
        isf.file_format = "FFMPEG"
    except TypeError:
        pass
    sc.render.ffmpeg.format = "MPEG4"
    sc.render.ffmpeg.codec = "H264"
    sc.render.ffmpeg.constant_rate_factor = "HIGH"
    sc.render.filepath = job["out"]
    bpy.ops.render.render(animation=True)
print("H3R LAYOUT DONE", job["out"])
