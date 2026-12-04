"""refstudio Blender side: runs inside Blender (-b -P rs_blender.py -- JOB.json OUTDIR). Builds a CC0 MakeHuman body through
MPFB, poses it (root/spine/head, two-bone IK for arms and legs, geometric finger wrap on props), renders reference passes
and writes joints.json. Conventions: metres, character faces -Y, +X = character's LEFT, +Z up. Camera yaw 0 = in front."""
import json, math, os, re, sys, traceback
import bpy, bmesh
from mathutils import Vector, Matrix, Quaternion
from bpy_extras.object_utils import world_to_camera_view

FINGER_LIMITS = (95.0, 115.0, 80.0)   # MCP, PIP, DIP max flexion
HAND_POSES = {"open": (0, 0, 0), "relaxed": (18, 30, 15), "half": (45, 60, 30), "fist": (85, 105, 65)}
PROBLEMS = []


def problem(code, where, detail, fix, severity="FAIL"):
    PROBLEMS.append({"code": code, "where": where, "detail": detail, "fix": fix, "severity": severity})


class Rig:
    def __init__(self, arm):
        self.arm = arm; self.pb = arm.pose.bones

    def update(self): bpy.context.view_layer.update()
    def head(self, n): return self.arm.matrix_world @ self.pb[n].head
    def tail(self, n): return self.arm.matrix_world @ self.pb[n].tail
    def rotate(self, name, q, pivot=None):
        """world rotation q about the bone's head (or pivot); children follow after update()"""
        pb = self.pb[name]; m = self.arm.matrix_world @ pb.matrix
        p = m.translation.copy() if pivot is None else pivot
        new = Matrix.Translation(p) @ q.to_matrix().to_4x4() @ Matrix.Translation(-p) @ m
        pb.matrix = self.arm.matrix_world.inverted() @ new
        self.update()
    def aim(self, name, target):
        d0 = (self.tail(name) - self.head(name)).normalized(); d1 = (target - self.head(name)).normalized()
        self.rotate(name, d0.rotation_difference(d1))


def build_body(spec):
    from bl_ext.user_default.mpfb.services.humanservice import HumanService
    from bl_ext.user_default.mpfb.services.targetservice import TargetService
    macro = TargetService.get_default_macro_info_dict()
    for k in ("gender", "age", "muscle", "weight", "proportions", "height", "cupsize", "firmness"):
        if k in spec: macro[k] = float(spec[k])
    if "race" in spec: macro["race"] = spec["race"]
    body = HumanService.create_human(mask_helpers=True, detailed_helpers=not spec.get("_test_no_helpers"), extra_vertex_groups=True,
                                     feet_on_ground=False, scale=0.1, macro_detail_dict=macro)
    bpy.context.view_layer.update()
    # detailed_helpers must stay True: the rig is fitted to the joint-* helper groups, and without them the bones keep the
    # default body's positions and sit centimetres outside this body's fingers.
    # feet_on_ground=True corrupts the fitted rig in MPFB 2.0.18 (alternate joints lose the offset), so lift the rig ourselves
    arm = HumanService.add_builtin_rig(body, "default", import_weights=True)
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get(); ev = body.evaluated_get(dg); me = ev.to_mesh()
    floor = min((ev.matrix_world @ v.co).z for v in me.vertices); ev.to_mesh_clear()
    arm.location.z -= floor; bpy.context.view_layer.update()
    for m in body.modifiers:
        if m.type == "ARMATURE": m.use_deform_preserve_volume = True   # linear skinning collapses bent fingers into flat ribbons
    return body, arm


def rig_fit_error(body, rig):
    """mean distance between each finger segment's skin and its bone at rest: bones outside the fingers bend them wrong"""
    dg = bpy.context.evaluated_depsgraph_get(); ev = body.evaluated_get(dg); me = ev.to_mesh(); errs = []
    for n in ("finger3-2.R", "finger3-2.L", "finger2-2.R", "finger5-2.L"):
        gi = body.vertex_groups[n].index
        pts = [ev.matrix_world @ me.vertices[v.index].co for v in body.data.vertices
               if v.index < len(me.vertices) and any(g.group == gi and g.weight > 0.7 for g in v.groups)]
        if pts: errs.append(((sum(pts, Vector()) / len(pts)) - (rig.head(n) + rig.tail(n)) / 2).length)
    ev.to_mesh_clear()
    return max(errs) if errs else 9.9


def apply_proportions(rig, spec):
    """anime/comic proportion control: uniform head scale, so a real 7.5-head body can become the book's head count"""
    if spec.get("head_scale"):
        s = float(spec["head_scale"]); rig.pb["neck03"].scale = (1, 1, 1); rig.pb["head"].scale = (s, s, s); rig.update()


def pose_trunk(rig, p):
    root = p.get("root", {})
    if root.get("move"):
        pb = rig.pb["root"]; m = pb.matrix.copy(); m.translation += Vector(root["move"]); pb.matrix = m; rig.update()
    if root.get("rot"):
        e = root["rot"]; rig.rotate("root", world_euler(e))
    spine = p.get("spine")
    if spine:
        names = ["spine05", "spine04", "spine03", "spine02", "spine01"]
        for n in names: rig.rotate(n, world_euler([a / len(names) for a in spine]))
    neck = p.get("neck")
    if neck:
        names = ["neck01", "neck02", "neck03", "head"]
        for n in names: rig.rotate(n, world_euler([a / len(names) for a in neck]))
    for name, deg in (p.get("bones") or {}).items():
        if name not in rig.pb:
            problem("UNKNOWN_BONE", name, "no such bone in the default rig", "see bones list in joints.json", "FAIL"); continue
        pb = rig.pb[name]; pb.rotation_mode = "XYZ"; pb.rotation_euler = [math.radians(a) for a in deg]; rig.update()


def world_euler(e):
    """[forward bend about X, side bend about Y, twist about Z] degrees"""
    return (Matrix.Rotation(math.radians(e[2]), 3, "Z") @ Matrix.Rotation(math.radians(e[1]), 3, "Y") @
            Matrix.Rotation(math.radians(e[0]), 3, "X")).to_quaternion()


def two_bone(rig, chain, target, hint, where):
    """chain = (u1, u2, l1, l2). Solves elbow/knee on the hint side of the shoulder-target line."""
    u1, u2, l1, l2 = chain
    S = rig.head(u1)
    L1 = rig.pb[u1].length + rig.pb[u2].length   # rest lengths: the chain may already be bent
    L2 = rig.pb[l1].length + rig.pb[l2].length
    to = target - S; d = to.length; reach = L1 + L2
    if d > reach * 0.999:
        problem("IK_UNREACHED", where, f"target {d:.3f} m away but the limb reaches {reach:.3f} m",
                "move the target closer or the root toward it", "FAIL")
        d = reach * 0.995; target = S + to.normalized() * d
    axis = to.normalized()
    a = (L1 * L1 - L2 * L2 + d * d) / (2 * d); h = math.sqrt(max(L1 * L1 - a * a, 0))
    pole = (Vector(hint) - axis * Vector(hint).dot(axis))
    if pole.length < 1e-4: pole = axis.orthogonal()
    E = S + axis * a + pole.normalized() * h
    rig.aim(u1, E); rig.aim(u2, E); rig.aim(l1, target); rig.aim(l2, target)
    return E


def hand_frame(rig, s):
    W = rig.head(f"wrist.{s}"); idx = rig.head(f"finger2-1.{s}"); mid = rig.head(f"finger3-1.{s}"); pin = rig.head(f"finger5-1.{s}")
    F = (mid - W).normalized(); across = idx - pin
    I = (across - F * across.dot(F)).normalized()
    B = F.cross(I).normalized() if s == "R" else I.cross(F).normalized()
    return Matrix((F, I, B)).transposed(), W, (mid - W).length, F, I, B


def set_hand(rig, s, F, I, B):
    """orient the hand frame, spreading the twist down the forearm so the wrist doesn't candy-wrap"""
    M0 = hand_frame(rig, s)[0]; M1 = Matrix((F, I, B)).transposed()
    q = (M1 @ M0.inverted()).to_quaternion()
    forearm = (rig.tail(f"lowerarm02.{s}") - rig.head(f"lowerarm01.{s}")).normalized()
    v = Vector(q[1:]); proj = forearm * v.dot(forearm)
    twist = Quaternion((q.w, proj.x, proj.y, proj.z)); twist.normalize()
    ang = twist.angle * (1 if Vector(twist[1:]).dot(forearm) >= 0 else -1)
    if ang > math.pi: ang -= 2 * math.pi
    if ang < -math.pi: ang += 2 * math.pi
    for n, frac in ((f"lowerarm01.{s}", 0.25), (f"lowerarm02.{s}", 0.35)):
        rig.rotate(n, Quaternion(forearm, ang * frac))
    M0 = hand_frame(rig, s)[0]
    rig.rotate(f"wrist.{s}", (M1 @ M0.inverted()).to_quaternion())


def radial(p, C, u):
    v = p - C; return v - u * v.dot(u)


def contact_angle(pivot, tail, C, u, omega, Rc, limit):
    """smallest rotation about omega (through pivot) bringing tail onto radius Rc of axis (C, u)"""
    start = radial(tail, C, u).length
    if start <= Rc: return 0.0, True
    prev = start; a = 0.0
    while a < limit:
        a += 0.5
        q = Quaternion(omega, math.radians(a)); t = pivot + q @ (tail - pivot)
        r = radial(t, C, u).length
        if r <= Rc: return a, True
        if r > prev + 1e-5 and a > 10: return a - 0.5, False
        prev = r
    return limit, False


def finger_wrap(rig, s, n, C, u, omega, Rc, report):
    """Search MCP and PIP together: the tip must land on the shaft with no joint inside it, wrapping as far round as possible.
    The distal joint stays nearly straight (hands-holding tutorial: 2D turn 0-21 deg, estimated 0-25 in 3D); the bend lives at the PIP."""
    names = [f"finger{n}-{i}.{s}" for i in (1, 2, 3)]
    P0 = rig.head(names[0]); segs = [rig.tail(nm) - rig.head(nm) for nm in names]
    r0 = radial(P0, C, u); best = None
    def sweep(m, pi, di):
        q1 = Quaternion(omega, math.radians(m)); q2 = q1 @ Quaternion(omega, math.radians(pi)); q3 = q2 @ Quaternion(omega, math.radians(di))
        J1 = P0 + q1 @ segs[0]; J2 = J1 + q2 @ segs[1]; J3 = J2 + q3 @ segs[2]
        return J1, J2, J3
    for mi in range(0, 39):
        m = mi * 2.5
        for pk in range(0, 101):
            pi = pk * 1.25; di = min(25.0, pi * 0.35)   # DIP couples about .35 of PIP, capped at 25 (hands-holding: 2D turn 0-21; hands-mc: 14.5-25)
            J1, J2, J3 = sweep(m, pi, di)
            pts = [J1, J2, (P0 + J1) / 2, (J1 + J2) / 2, (J2 + J3) / 2]
            clear = min(radial(q, C, u).length for q in pts)
            gap = radial(J3, C, u).length - Rc
            pen_ = max(0.0, Rc - clear - 0.003)
            ang = math.degrees(radial(J3, C, u).angle(r0)) if radial(J3, C, u).length > 1e-6 else 0
            ok = abs(gap) <= 0.0045 and pen_ == 0
            # the bend lives at the PIP (hands-holding: PIP 90-125 estimated, middle phalanx crosses the bar near 75 deg); among solutions that touch,
            # prefer a PIP-led curl over an MCP-only hook. Weights estimated, tuned on grip_test and kai_staff.
            score = ang - 0.7 * max(0.0, m - pi) - 0.4 * max(0.0, 85.0 - pi) if ok else -abs(gap) - pen_ * 3
            key = (1 if ok else 0, score)
            if best is None or key > best[0]: best = (key, m, pi, di, gap, ok)
    _, m, pi, di, gap, ok = best
    for nm, a in zip(names, (m, pi, di)): rig.rotate(nm, Quaternion(omega, math.radians(a)))
    report[f"finger{n}"] = {"curl_deg": [round(m, 1), round(pi, 1), round(di, 1)], "tip_gap_m": round(gap, 4), "contact": bool(ok or abs(gap) < 0.005)}


def thumb_over(rig, s, names, C, u, R, finger_r, tilt, Rt, omega_s, g):
    """land the thumb tip on top of the index and middle fingers, 0.26-0.72 of the way from PIP to fingertip (hands-mc n=3, median .61), by a FABRIK solve that
    keeps every thumb joint outside the fingers' outer radius. Reports the landing fraction, the crossing angle with the shaft (book: near 80, range 43-87) and whether the tip is on top."""
    frac = float(g.get("thumb_frac", 0.55)); pip = (rig.head(f"finger2-2.{s}") + rig.head(f"finger3-2.{s}")) / 2; tip = (rig.tail(f"finger2-3.{s}") + rig.tail(f"finger3-3.{s}")) / 2
    target = pip + (tip - pip) * frac; rad = radial(target, C, u)
    target = C + u * (target - C).dot(u) + rad.normalized() * max(rad.length + finger_r * 1.6, Rt * 1.02)
    P = [rig.head(names[0]), rig.tail(names[0]), rig.tail(names[1]), rig.tail(names[2])]; L = [(P[i + 1] - P[i]).length for i in range(3)]; root = P[0]
    for _ in range(40):
        P[3] = target
        for i in (2, 1):
            P[i] = P[i + 1] + (P[i] - P[i + 1]).normalized() * L[i]
            r = radial(P[i], C, u)
            if 0 < r.length < Rt: P[i] += r.normalized() * (Rt - r.length)
        P[0] = root
        for i in (0, 1, 2):
            P[i + 1] = P[i] + (P[i + 1] - P[i]).normalized() * L[i]
            if i < 2:
                r = radial(P[i + 1], C, u)
                if 0 < r.length < Rt: P[i + 1] += r.normalized() * (Rt - r.length)
        if (P[3] - target).length < 5e-4: break
    for i, nm in enumerate(names): rig.aim(nm, P[i + 1])
    tip_now = rig.tail(names[2]); miss = (tip_now - target).length
    d = (tip_now - rig.head(names[2])).normalized(); cross = math.degrees(math.acos(min(1.0, abs(d.dot(u)))))
    finger = (rig.tail(f"finger3-3.{s}") - rig.head(f"finger3-2.{s}")); land = (tip_now - pip).dot(finger) / max(finger.length_squared, 1e-9)
    on_top = radial(tip_now, C, u).length > radial(tip, C, u).length
    if not (.15 <= land <= 1.25): problem("THUMB_LANDING", f"grip.{s}", f"thumb tip lands {land:.2f} of the way from PIP to fingertip (books: .26-.72; thin shafts reach only the fingertip row, past 1 is just short of it)", "adjust thumb_frac or the shaft radius", "WARN")
    if not on_top: problem("THUMB_NOT_ON_TOP", f"grip.{s}", "thumb tip is not on top of the fingers", "check thumb placement", "WARN")
    return {"style": "wrap", "tip_gap_m": round(miss, 4), "contact": miss < 0.03, "on_top": bool(on_top), "landing_frac": round(land, 3), "cross_deg": round(cross, 1), "estimated": True}


def finger_collisions(rig, s, report):
    """adjacent fingers must not share space: smallest distance between corresponding segment midpoints against the sum of radii (estimated: radius .4 of phalanx width)"""
    out = {}
    for a, b in ((2, 3), (3, 4), (4, 5)):
        worst = 1e9
        for i in (1, 2, 3):
            na, nb = f"finger{a}-{i}.{s}", f"finger{b}-{i}.{s}"
            worst = min(worst, ((rig.head(na) + rig.tail(na)) / 2 - (rig.head(nb) + rig.tail(nb)) / 2).length)
        out[f"{a}-{b}"] = round(worst, 4)
    report["finger_clearance_m"] = [[k, v] for k, v in out.items()]   # a list so the per-joint "contact" scans skip it
    return out


def do_grip(rig, g, props, arm_hint):
    s = g["hand"]; prop = props[g["prop"]]
    A, B_pt = prop["a"], prop["b"]; u = (B_pt - A).normalized()
    C = A + (B_pt - A) * float(g.get("at", 0.5)); R = prop["radius"]
    thumb_end = u if g.get("thumb_toward", "b") == "b" else -u
    back = Vector(g.get("back", (0, -1, 0))); back = (back - u * back.dot(u)).normalized()
    obl = math.radians(float(g.get("oblique", 12)))
    I = (thumb_end * math.cos(obl) + back.cross(u).normalized() * math.sin(obl) * (1 if s == "L" else -1)).normalized()
    I = (I - back * I.dot(back)).normalized()
    F = I.cross(back).normalized() if s == "R" else back.cross(I).normalized()
    _, _, plen, *_ = hand_frame(rig, s)
    palm_half = plen * 0.17
    W = C + back * (R + palm_half) - F * plen * 0.82
    two_bone(rig, (f"upperarm01.{s}", f"upperarm02.{s}", f"lowerarm01.{s}", f"lowerarm02.{s}"), W, arm_hint, f"grip.{s}")
    set_hand(rig, s, F, I, back)
    # move the small remaining wrist error away by re-solving once with the oriented hand
    two_bone(rig, (f"upperarm01.{s}", f"upperarm02.{s}", f"lowerarm01.{s}", f"lowerarm02.{s}"), W, arm_hint, f"grip.{s}")
    set_hand(rig, s, F, I, back)
    forearm = (rig.tail(f"lowerarm02.{s}") - rig.head(f"lowerarm01.{s}")).normalized()
    bend = math.degrees(forearm.angle(F))
    report = {"prop": g["prop"], "wrist_bend_deg": round(bend, 1)}
    if bend > 75:
        problem("WRIST_EXTREME", f"grip.{s}", f"wrist bent {bend:.0f} deg (a real wrist stops near 70)",
                "change back/thumb_toward, or move the root closer", "WARN")
    omega = back.cross(F).normalized(); omega_s = u if omega.dot(u) >= 0 else -u
    finger_r = plen * 0.075
    Rc = R + finger_r
    # Photos and books agree: a closed grip is four packed bands, so take out the open hand's fan before curling
    mid_u = (rig.head(f"finger3-1.{s}") + rig.head(f"finger4-1.{s}") - 2 * C).dot(u) / 2
    for n in (2, 3, 4, 5):
        for i in (1, 2, 3):
            nm = f"finger{n}-{i}.{s}"; d = (rig.tail(nm) - rig.head(nm)).normalized()
            off = (rig.head(nm) - C).dot(u) - mid_u
            want = (d - u * d.dot(u)).normalized() - u * off * (2.2 if i == 1 else 0)
            rig.rotate(nm, d.rotation_difference(want.normalized()))
    for n in (2, 3, 4, 5):
        finger_wrap(rig, s, n, C, u, omega_s, Rc, report)
    # thumb goes the opposite way round, from the heel of the palm across the front of the shaft
    th = f"finger1-1.{s}"; T = rig.head(th); rT = radial(T, C, u)
    d = rT.length
    tangent = (-omega_s).cross(rT).normalized()
    style = g.get("thumb", "wrap")
    if style == "along":
        rig.aim(th, T + thumb_end * 0.1 + tangent * 0.02)
        for nm in (f"finger1-2.{s}", f"finger1-3.{s}"): rig.aim(nm, rig.head(nm) + thumb_end * 0.1 - rT.normalized() * 0.004)
        report["thumb"] = {"style": "along", "contact": True, "tip_gap_m": 0.0}
    else:
        # The thumb crosses from the opposite side and lands ON TOP of the fingers, so it wraps a larger radius and is steered
        # along the shaft to its landing point.
        Rt = R + finger_r * 3.0
        lands = g.get("thumb_lands", "index")   # "index" = over index and middle (knife tutorial, staff photo); "seam" = band 2/3 seam on thick poles
        seam = ((rig.tail(f"finger3-3.{s}") + rig.tail(f"finger4-3.{s}")) / 2 - C).dot(u) if lands == "seam" else ((rig.tail(f"finger2-3.{s}") + rig.tail(f"finger3-3.{s}")) / 2 - C).dot(u)
        Lt = sum(rig.pb[f"finger1-{i}.{s}"].length for i in (1, 2, 3))
        tilt = max(-0.5, min(0.5, (seam - (T - C).dot(u)) / Lt))
        alpha = math.asin(min(0.98, Rt / max(d, 1e-5)))
        head_in = Quaternion(omega_s, alpha) @ (-rT.normalized())
        rig.aim(th, T + (head_in * math.sqrt(1 - tilt * tilt) + u * tilt).normalized() * 0.1)
        names = [th, f"finger1-2.{s}", f"finger1-3.{s}"]
        report["thumb"] = thumb_over(rig, s, names, C, u, R, finger_r, tilt, Rt, omega_s, g)
    finger_collisions(rig, s, report)
    # touching is not holding: the fingertips must carry on round the far side of the shaft
    wraps = [math.degrees(radial(rig.tail(f"finger{n}-3.{s}"), C, u).angle(back)) for n in (2, 3, 4, 5)]
    report["wrap_deg"] = round(sum(wraps) / 4, 1)
    if report["wrap_deg"] < 100:
        problem("GRIP_NOT_CLOSED", f"grip.{s}", f"fingers only reach {report['wrap_deg']:.0f} deg round the shaft (a held grip passes 100)",
                "use a thinner prop for this hand", "FAIL")
    bad = [k for k, v in report.items() if isinstance(v, dict) and "contact" in v and not v.get("contact")]
    if bad:
        problem("GRIP_NOT_CLOSED", f"grip.{s}", f"{bad} did not reach the prop", "shaft may be too thick for this hand; lower radius or check 'at'", "FAIL")
    return report


def do_hand_pose(rig, s, name):
    if name not in HAND_POSES:
        problem("UNKNOWN_HAND", s, f"hand pose {name}", f"use one of {sorted(HAND_POSES)}", "FAIL"); return
    _, _, _, F, I, B = hand_frame(rig, s)
    ang = HAND_POSES[name]; omega = B.cross(F).normalized()
    for n in (2, 3, 4, 5):
        for i, a in zip((1, 2, 3), ang):
            rig.rotate(f"finger{n}-{i}.{s}", Quaternion(omega, math.radians(a)))
    if name == "fist":
        rig.rotate(f"finger1-2.{s}", Quaternion(omega, math.radians(40))); rig.rotate(f"finger1-3.{s}", Quaternion(omega, math.radians(45)))


def make_props(job):
    props = {}; coll = bpy.context.scene.collection
    for name, p in (job.get("props") or {}).items():
        a = Vector(p["a"]); b = Vector(p["b"]); r = float(p.get("radius", 0.015))
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, segments=32, radius1=r, radius2=r, depth=(b - a).length)
        me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
        for poly in me.polygons: poly.use_smooth = len(poly.vertices) == 4
        ob = bpy.data.objects.new(name, me); coll.objects.link(ob)
        ob.matrix_world = Matrix.Translation((a + b) / 2) @ Vector((0, 0, 1)).rotation_difference((b - a).normalized()).to_matrix().to_4x4()
        ob.color = (*p.get("color", (0.55, 0.22, 0.2)), 1)
        props[name] = {"a": a, "b": b, "radius": r, "ob": ob}
    return props


PART_COLS = {}
def part_of(g):
    m = re.match(r"(finger\d-\d)\.([LR])", g)
    if m: return g
    m = re.match(r"(metacarpal\d|wrist)\.([LR])", g)
    if m: return f"palm.{m.group(2)}"
    for pre, nm in (("lowerarm", "forearm"), ("upperarm", "upperarm"), ("upperleg", "thigh"), ("lowerleg", "shin")):
        m = re.match(pre + r"\d+\.([LR])", g)
        if m: return f"{nm}.{m.group(1)}"
    m = re.match(r"(foot|toe\d-\d)\.([LR])", g)
    if m: return f"foot.{m.group(2)}"
    if g.startswith(("neck", "head", "jaw", "oculi", "oris", "levator", "tongue", "temporalis", "risorius", "orbicularis", "eye", "special0")): return "head"
    return "torso"


def colour_for(part):
    if part not in PART_COLS:
        i = len(PART_COLS) + 1
        h = (i * 0.61803398875) % 1.0; v = 0.55 + 0.4 * ((i * 7) % 3) / 2; s = 0.65 + 0.3 * ((i * 11) % 2)
        import colorsys
        PART_COLS[part] = colorsys.hsv_to_rgb(h, min(s, 1), v)
    return PART_COLS[part]


def paint_parts(body):
    me = body.data; names = {g.index: g.name for g in body.vertex_groups}
    dom = {}
    for v in me.vertices:
        best = None; w = 0
        for g in v.groups:
            nm = names.get(g.group, "")
            if g.weight > w and (nm.startswith(("finger", "metacarpal", "wrist", "lower", "upper", "foot", "toe", "neck", "head", "spine", "clavicle", "shoulder", "pelvis", "root", "breast", "jaw", "special", "oculi", "oris", "levator", "tongue", "temporalis", "risorius", "orbicularis", "eye"))):
                best, w = nm, g.weight
        dom[v.index] = part_of(best) if best else "torso"
    if "parts" in me.color_attributes: me.color_attributes.remove(me.color_attributes["parts"])
    attr = me.color_attributes.new("parts", "FLOAT_COLOR", "CORNER")
    from collections import Counter
    for poly in me.polygons:
        part = Counter(dom[v] for v in poly.vertices).most_common(1)[0][0]; c = colour_for(part)
        for li in poly.loop_indices: attr.data[li].color = (*c, 1)
    me.color_attributes.active_color = attr


def frame_points(rig, body, frame):
    if frame == "full":
        depsgraph = bpy.context.evaluated_depsgraph_get(); eb = body.evaluated_get(depsgraph); mesh = eb.to_mesh()
        pts = [eb.matrix_world @ v.co for i, v in enumerate(mesh.vertices) if i % 7 == 0]
        eb.to_mesh_clear(); return pts, 1.06
    m = re.match(r"(hand|foot)\.([LR])$", frame)
    if m:
        s = m.group(2)
        if m.group(1) == "hand":
            return [rig.head(f"wrist.{s}")] + [rig.tail(f"finger{n}-3.{s}") for n in range(1, 6)], 1.3
        return [rig.head(f"foot.{s}")] + [rig.tail(f"toe{n}-{2 if n == 1 else 3}.{s}") for n in range(1, 6)] + [rig.head(f"lowerleg02.{s}")], 1.25
    if frame == "hands":
        return [rig.head(f"wrist.{s}") for s in "LR"] + [rig.tail(f"finger{n}-3.{s}") for n in range(1, 6) for s in "LR"], 1.2
    problem("UNKNOWN_FRAME", frame, "unknown view frame", "use full, hands, hand.L/R, foot.L/R", "FAIL")
    return [Vector((0, 0, 1))], 1.2


def set_camera(cam, yaw, pitch, pts, scale, size, lens, close=False):
    """camera orbits the point cloud; distance fitted so every point is in frame"""
    y, p = math.radians(yaw), math.radians(pitch)
    d = Vector((math.sin(y) * math.cos(p), -math.cos(y) * math.cos(p), math.sin(p)))
    n = len(pts); c = sum(pts, Vector()) / n
    c = Vector(((min(q.x for q in pts) + max(q.x for q in pts)) / 2, (min(q.y for q in pts) + max(q.y for q in pts)) / 2, (min(q.z for q in pts) + max(q.z for q in pts)) / 2))
    cam.data.lens = lens; cam.data.sensor_fit = "VERTICAL" if size[1] >= size[0] else "HORIZONTAL"
    cam.data.sensor_height = 24; cam.data.sensor_width = 24
    rot = (-d).to_track_quat("-Z", "Y"); R = rot.to_matrix()
    right, up = R @ Vector((1, 0, 0)), R @ Vector((0, 1, 0))
    aspect_x = min(size[0] / size[1], 1.0); aspect_y = min(size[1] / size[0], 1.0)
    tan_h = (12 / lens); dist = 0.2
    for q in pts:
        v = q - c
        need = max(abs(v.dot(right)) * scale / (tan_h * aspect_x), abs(v.dot(up)) * scale / (tan_h * aspect_y)) + v.dot(d)
        dist = max(dist, need)
    cam.rotation_mode = "QUATERNION"; cam.rotation_quaternion = rot; cam.location = c + d * dist
    reach = max((q - c).length for q in pts)
    cam.data.clip_start = max(0.01, dist - reach * 1.4) if close else 0.05; cam.data.clip_end = 100
    bpy.context.view_layer.update()


def render_pass(scene, path, mode):
    s = scene.display.shading
    scene.render.engine = "BLENDER_WORKBENCH"; scene.render.filepath = path
    if mode == "ref":
        s.light = "STUDIO"; s.color_type = "OBJECT"; s.show_cavity = True; s.cavity_type = "BOTH"; s.curvature_ridge_factor = 1.2
        s.curvature_valley_factor = 1.5; s.show_object_outline = True; s.object_outline_color = (0, 0, 0)
        s.show_shadows = False
        scene.display.render_aa = "16"; scene.view_settings.view_transform = "Standard"
    else:
        s.light = "FLAT"; s.color_type = "VERTEX"; s.show_cavity = False; s.show_object_outline = False; s.show_shadows = False
        scene.display.render_aa = "OFF"; scene.view_settings.view_transform = "Raw"
    bpy.ops.render.render(write_still=True)


def joints_out(scene, cam, rig):
    names = [b.name for b in rig.pb if re.match(r"(finger|metacarpal|wrist|lowerarm|upperarm|clavicle|shoulder|spine|neck|head$|upperleg|lowerleg|foot|toe|root|pelvis)", b.name)]
    r = scene.render; W, H = r.resolution_x, r.resolution_y
    depsgraph = bpy.context.evaluated_depsgraph_get(); origin = cam.matrix_world.translation; out = {}
    def rec(p, tol):
        co = world_to_camera_view(scene, cam, p); d = (p - origin); dist = d.length
        hit, loc, *_ = scene.ray_cast(depsgraph, origin, d.normalized(), distance=dist + 1)
        vis = (not hit) or ((loc - origin).length >= dist - tol)
        return {"xy": [round(co.x * W, 2), round((1 - co.y) * H, 2)], "world": [round(c, 5) for c in p], "depth": round(dist, 4), "visible": bool(vis)}
    for n in names:
        tol = 0.018 if n.startswith(("finger", "toe")) else 0.13 if n.startswith(("spine", "root", "pelvis")) else 0.08
        out[n] = {"head": rec(rig.head(n), tol), "tail": rec(rig.tail(n), tol)}
    return out


def prop_xy(scene, cam, p):
    co = world_to_camera_view(scene, cam, p); r = scene.render
    return [round(co.x * r.resolution_x, 2), round((1 - co.y) * r.resolution_y, 2)]


def facing(rig, cam):
    """which way the pelvis faces relative to the camera: the check that catches a back drawn on a front"""
    L = rig.head("upperleg01.L"); R = rig.head("upperleg01.R"); up = Vector((0, 0, 1))
    across = (L - R); forward = across.cross(up).normalized()   # +X = character's left, faces -Y at rest
    to_cam = (cam.location - (L + R) / 2); to_cam.z = 0; to_cam.normalize(); forward.z = 0; forward.normalize()
    a = math.degrees(math.atan2(forward.cross(to_cam).z, forward.dot(to_cam)))
    b = abs(a)
    return {"yaw_deg": round(a, 1), "label": "front" if b < 30 else "three_quarter" if b < 65 else "side" if b < 115 else "three_quarter_back" if b < 150 else "back"}


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    job = json.load(open(argv[0])); out = argv[1]; os.makedirs(out, exist_ok=True)
    for ob in list(bpy.data.objects): bpy.data.objects.remove(ob, do_unlink=True)
    scene = bpy.context.scene
    body, arm = build_body(job.get("body", {})); rig = Rig(arm)
    arm.data.pose_position = "POSE"; bpy.context.view_layer.objects.active = arm
    fit = rig_fit_error(body, rig)
    if fit > 0.015:
        problem("RIG_MISFIT", "body", f"finger bones sit {fit*100:.1f} cm from the skin", "keep detailed_helpers on so the rig fits this body", "FAIL")
    body.hide_viewport = True   # keep solving fast; mesh evaluates only for rendering
    props = make_props(job); p = job.get("pose", {})
    apply_proportions(rig, job.get("body", {})); pose_trunk(rig, p)
    for s, leg in (p.get("legs") or {}).items():
        t = Vector(leg["ankle"]); hint = leg.get("knee_hint", (0, -1, 0.1))
        two_bone(rig, (f"upperleg01.{s}", f"upperleg02.{s}", f"lowerleg01.{s}", f"lowerleg02.{s}"), t, hint, f"leg.{s}")
        yaw = leg.get("toe_yaw")
        foot = f"foot.{s}"
        rest = arm.data.bones[foot].matrix_local.to_quaternion()
        pb = rig.pb[foot]; m = pb.matrix.copy(); loc = m.translation.copy()
        q = rest if yaw is None else Quaternion((0, 0, 1), math.radians(yaw)) @ rest
        mm = q.to_matrix().to_4x4(); mm.translation = loc; pb.matrix = mm; rig.update()
    grips = {}
    for s, a in (p.get("arms") or {}).items():
        two_bone(rig, (f"upperarm01.{s}", f"upperarm02.{s}", f"lowerarm01.{s}", f"lowerarm02.{s}"), Vector(a["wrist"]), a.get("elbow_hint", (1 if s == "L" else -1, 0.3, -0.5)), f"arm.{s}")
    for g in job.get("grips") or []:
        s = g["hand"]; h = (g.get("elbow_hint") or (1 if s == "L" else -1, 0.2, -0.8))
        if g.get("prop") not in props:
            problem("UNKNOWN_PROP", s, f"prop {g.get('prop')}", "declare it in job.props", "FAIL"); continue
        grips[s] = do_grip(rig, g, props, h)
    for s, name in (p.get("hands") or {}).items():
        do_hand_pose(rig, s, name)
    # Finish the mesh
    body.hide_viewport = False
    sub = body.modifiers.new("smooth", "SUBSURF"); sub.levels = sub.render_levels = 1
    paint_parts(body)
    body.color = tuple(job.get("skin_color", (0.72, 0.72, 0.74))) + (1,)
    cam_data = bpy.data.cameras.new("cam"); cam = bpy.data.objects.new("cam", cam_data); scene.collection.objects.link(cam); scene.camera = cam
    scene.render.resolution_percentage = 100; scene.render.image_settings.file_format = "PNG"; scene.render.film_transparent = False
    if scene.world is None: scene.world = bpy.data.worlds.new("w")
    scene.world.color = (1, 1, 1)
    result = {"views": {}, "grips": grips, "palette": None, "rig_fit_error_m": round(fit, 4)}
    for v in job.get("views") or [{"name": "front", "yaw": 0, "pitch": 0, "frame": "full"}]:
        size = v.get("size", job.get("size", [800, 1200])); scene.render.resolution_x, scene.render.resolution_y = size
        pts, sc = frame_points(rig, body, v.get("frame", "full"))
        set_camera(cam, v.get("yaw", 0), v.get("pitch", 0), pts, sc, size, v.get("lens", 85), close=v.get("frame", "full") != "full")
        base = os.path.join(out, v["name"])
        scene.render.use_compositing = False; scene.render.use_sequencer = False
        render_pass(scene, base + ".ref.png", "ref"); render_pass(scene, base + ".parts.png", "parts")
        result["views"][v["name"]] = {"facing": facing(rig, cam), "size": size, "joints": joints_out(scene, cam, rig), "expect_facing": v.get("expect_facing"), "camera": [round(c, 4) for c in cam.location],
                                   "props": {n: {"a": prop_xy(scene, cam, q["a"]), "b": prop_xy(scene, cam, q["b"]), "a_world": list(q["a"]), "b_world": list(q["b"]), "radius": q["radius"]} for n, q in props.items()}}
    result["palette"] = {k: [round(c, 5) for c in v] for k, v in PART_COLS.items()}
    result["height_m"] = round(rig.head("head").z, 3)
    result["problems"] = PROBLEMS
    json.dump(result, open(os.path.join(out, "blender_result.json"), "w"), indent=1)


try:
    main()
except Exception:
    traceback.print_exc(); os._exit(3)
