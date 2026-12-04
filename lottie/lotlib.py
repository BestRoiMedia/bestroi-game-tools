"""Shared helpers for hand-authored Lottie (bodymovin 5.7 JSON), stdlib only.

    sys.path.insert(0, "../_tools/lottie"); from lotlib import *
    L.FPS = 60                                   # module default; comp(..., fps=) overrides per file
    data = comp("pop", 200, 200, 40, [layer("Star", [group("s", [star_path(60, 28), fill("#FFD34D")])], 0, 40,
                                             p=(100, 100), s=pop_scale(0))])
    check_negative_scale(data); write("art/lottie", "pop", data)

Merged from the per-game tools/make_lottie.py copies (Paw Stack, Chess Worlds, Block Paw, Word Paws; Go Commando's
lottie_kit.py is promoted separately). Only features that play the same in lottie-ios 4.x and lottie-compose 6.x:
shape layers (+ optional image layers), groups, ellipse/rect/path (incl. animated paths), fills, strokes, keyframed
transforms, markers. Validate with validate_lottie.py, preview with render_previews.py, motion with anim/onion.py.

Units/conventions: points are (x, y) tuples; animated values are lists of (t, value[, ease]) keyframes; eases are
(out_x, out_y, in_x, in_y) cubic-bezier tuples. Layer order in comp(): first = TOP (Lottie order).
Tinting (Chess Worlds): name fills "Tint" / strokes "Tint Stroke" (tint(), tint_stroke()) so one dynamic property
recolours them: iOS keypath "**.Tint.Color"; Compose rememberLottieDynamicProperty(COLOR, ..., "**", "Tint").
"""
import json, math, os

FPS = 60

LINEAR = (0.0, 0.0, 1.0, 1.0)
SOFT = (0.42, 0.0, 0.58, 1.0)        # gentle ease in-out
OUT = (0.22, 0.85, 0.35, 1.0)        # quick start, soft landing
OUT_SOFT = (0.3, 0.6, 0.4, 1.0)
IN = (0.55, 0.0, 0.75, 0.6)          # slow start (fades / falls)
WHITE = "#FFFFFF"
PRECISION_BIG = 20                   # values >= this are rounded to integers (keeps files small)


def hex_rgba(h, a=1.0):
    h = h.lstrip("#")
    return [round(int(h[i:i + 2], 16) / 255.0, 4) for i in (0, 2, 4)] + [a]


def r2(v):
    if isinstance(v, (list, tuple)):
        return [r2(x) for x in v]
    v = round(float(v), 0 if abs(v) >= PRECISION_BIG else 2)
    return int(v) if v == int(v) else v


def static(v):
    return {"a": 0, "k": r2(v)}


def anim(points):
    """[(t, value, ease?), ...] -> animated property. Duplicate/backwards times are collapsed (last wins)."""
    clean = []
    for p in points:
        if clean and p[0] <= clean[-1][0]:
            clean[-1] = p
        else:
            clean.append(p)
    if len(clean) == 1:
        return static(clean[0][1])
    kfs = []
    for idx, p in enumerate(clean):
        t, v = p[0], p[1]
        ease = p[2] if len(p) > 2 else SOFT
        k = {"t": r2(t), "s": r2(v if isinstance(v, (list, tuple)) else [v])}
        if idx < len(clean) - 1:
            k["o"] = {"x": [ease[0]], "y": [ease[1]]}
            k["i"] = {"x": [ease[2]], "y": [ease[3]]}
        kfs.append(k)
    return {"a": 1, "k": kfs}


def hold(points):
    """Like anim() but every key holds (steps)."""
    a = anim(points)
    if a["a"]:
        for k in a["k"]:
            k["h"] = 1; k.pop("i", None); k.pop("o", None)
    return a


def prop(v):
    if isinstance(v, dict):
        return v
    if isinstance(v, list) and v and isinstance(v[0], tuple):
        return anim(v)
    return static(v)


# ---------------------------------------------------------------- shapes
def ellipse(w, h=None, p=(0, 0)):
    return {"ty": "el", "nm": "Ellipse", "d": 1, "p": static(list(p)), "s": prop([w, w if h is None else h])}


def rect(w, h, r=0, p=(0, 0)):
    return {"ty": "rc", "nm": "Rect", "d": 1, "p": static(list(p)), "s": prop([w, h]), "r": static(r)}


def path(verts, ins=None, outs=None, closed=True):
    ins = ins or [(0, 0)] * len(verts)
    outs = outs or [(0, 0)] * len(verts)
    return {"ty": "sh", "nm": "Path", "d": 1, "ks": {"a": 0, "k": {"c": closed, "v": r2(verts), "i": r2(ins), "o": r2(outs)}}}


def anim_path(frames, closed=True):
    """frames: [(t, verts, ease?)] with straight segments. Every key must have the same vertex count."""
    kfs = []
    for idx, f in enumerate(frames):
        t, v = f[0], f[1]
        ease = f[2] if len(f) > 2 else SOFT
        z = [(0, 0)] * len(v)
        k = {"t": t, "s": [{"c": closed, "v": r2(v), "i": z, "o": z}]}
        if idx < len(frames) - 1:
            k["o"] = {"x": [ease[0]], "y": [ease[1]]}
            k["i"] = {"x": [ease[2]], "y": [ease[3]]}
        kfs.append(k)
    return {"ty": "sh", "nm": "Path", "d": 1, "ks": {"a": 1, "k": kfs}}


def fill(color, opacity=100, name="Fill 1"):
    return {"ty": "fl", "nm": name, "c": {"a": 0, "k": hex_rgba(color)}, "o": prop(opacity), "r": 1}


def stroke(color, width, opacity=100, name="Stroke 1"):
    return {"ty": "st", "nm": name, "c": {"a": 0, "k": hex_rgba(color)}, "o": prop(opacity), "w": prop(width),
            "lc": 2, "lj": 2, "ml": 4}


def tint(opacity=100):
    return fill(WHITE, opacity, "Tint")


def tint_stroke(width, opacity=100):
    return stroke(WHITE, width, opacity, "Tint Stroke")


def tr(p=(0, 0), s=(100, 100), r=0, o=100, a=(0, 0)):
    return {"ty": "tr", "nm": "Transform", "a": prop(list(a)), "p": prop(list(p) if isinstance(p, tuple) else p),
            "s": prop(list(s) if isinstance(s, tuple) else s), "r": prop(r), "o": prop(o),
            "sk": static(0), "sa": static(0)}


def group(name, items, **t):
    return {"ty": "gr", "nm": name, "it": list(items) + [tr(**t)]}


# ---------------------------------------------------------------- layers + comp
def _ks(p, s, r, o, a=(0, 0)):
    return {"o": prop(o), "r": prop(r), "p": prop(list(p) + [0] if isinstance(p, tuple) else p),
            "a": static(list(a) + [0]), "s": prop(list(s) + [100] if isinstance(s, tuple) else s)}


def layer(name, shapes, ip, op, p=(0, 0), s=(100, 100), r=0, o=100, a=(0, 0), parent=None):
    L = {"ddd": 0, "ind": 0, "ty": 4, "nm": name, "sr": 1, "ks": _ks(p, s, r, o, a), "ao": 0,
         "shapes": shapes, "ip": ip, "op": op, "st": 0, "bm": 0}
    if parent is not None:
        L["parent"] = parent
    return L


def image_layer(name, ref_id, ip, op, w, h, p=(0, 0), s=(100, 100), r=0, o=100):
    """Image layer anchored bottom-centre (Paw Stack pets). Validate with --allow-images."""
    return {"ddd": 0, "ind": 0, "ty": 2, "nm": name, "refId": ref_id, "sr": 1, "ks": _ks(p, s, r, o, a=(w / 2, h)),
            "ao": 0, "ip": ip, "op": op, "st": 0, "bm": 0}


def image_asset(ref_id, filename, w, h):
    return {"id": ref_id, "w": w, "h": h, "u": "", "p": filename, "e": 0}


def comp(name, w, h, frames, layers, markers=None, assets=None, fps=None):
    """layers: first = top. Assigns ind 1..n in that order (parent= refers to these numbers)."""
    for i, L in enumerate(layers, 1):
        L["ind"] = i
    return {"v": "5.7.4", "fr": fps or FPS, "ip": 0, "op": frames, "w": w, "h": h, "nm": name, "ddd": 0,
            "assets": assets or [], "layers": layers, "markers": markers or []}


def marker(name, t, dur):
    return {"cm": name, "tm": t, "dr": dur}


def kv(x, y=None):
    return [x, x if y is None else y, 100]


# ---------------------------------------------------------------- geometry
def sparkle_path(R, pinch=0.62):
    tips = [(0, -R), (R, 0), (0, R), (-R, 0)]
    tan = [(-x * pinch, -y * pinch) for x, y in tips]
    return path(tips, tan, tan)


def poly_round(poly, f=0.25):
    """Closed polygon with softened corners."""
    n = len(poly)
    verts, ins, outs = [], [], []
    for k in range(n):
        V, Pp, N = poly[k], poly[k - 1], poly[(k + 1) % n]
        A = (V[0] + (Pp[0] - V[0]) * f, V[1] + (Pp[1] - V[1]) * f)
        B = (V[0] + (N[0] - V[0]) * f, V[1] + (N[1] - V[1]) * f)
        verts += [A, B]
        ins += [(0, 0), ((V[0] - B[0]) * 0.6, (V[1] - B[1]) * 0.6)]
        outs += [((V[0] - A[0]) * 0.6, (V[1] - A[1]) * 0.6), (0, 0)]
    return path(verts, ins, outs)


def star_path(outer, inner, points=5, f=0.2):
    poly = []
    for k in range(points * 2):
        ang = -math.pi / 2 + k * math.pi / points
        rad = outer if k % 2 == 0 else inner
        poly.append((rad * math.cos(ang), rad * math.sin(ang)))
    return poly_round(poly, f)


def heart_path(scale=1.0):
    s = scale
    v = [(0, 14 * s), (-16 * s, -2 * s), (-8 * s, -14 * s), (0, -7 * s), (8 * s, -14 * s), (16 * s, -2 * s)]
    i = [(6 * s, 6 * s), (0, 6 * s), (-6 * s, 0), (-2 * s, -5 * s), (-4 * s, 0), (0, -6 * s)]
    o = [(-6 * s, -6 * s), (0, -6 * s), (4 * s, 0), (2 * s, -5 * s), (6 * s, 0), (0, 6 * s)]
    return path(v, i, o)


def paw_items(s=1.0):
    """Paw print (~36 x 34 units at s=1, centred): list of ellipses; add a fill after them in a group."""
    return [ellipse(22 * s, 18 * s, (0, 7 * s)), ellipse(9 * s, 11 * s, (-13 * s, -5 * s)),
            ellipse(9 * s, 11 * s, (-5 * s, -12 * s)), ellipse(9 * s, 11 * s, (5 * s, -12 * s)),
            ellipse(9 * s, 11 * s, (13 * s, -5 * s))]


def shard_path(rnd, size):
    pts = [(rnd.uniform(-size, -size * 0.3), rnd.uniform(-size, size * 0.2)),
           (rnd.uniform(size * 0.2, size), rnd.uniform(-size * 0.8, 0)),
           (rnd.uniform(-size * 0.2, size * 0.6), rnd.uniform(size * 0.4, size))]
    return path(pts)


def bolt_path(length, amp, rnd, steps=9):
    """Jagged horizontal bolt centred on the origin (open path, stroke it)."""
    pts = [(-length / 2 + length * k / steps, 0 if k in (0, steps) else rnd.uniform(-amp, amp)) for k in range(steps + 1)]
    return path(pts, closed=False)


# ---------------------------------------------------------------- motion recipes
def pop_scale(t0, peak=120, dip=94, d=(8, 6, 6), base=100):
    a, b, c = d
    return [(t0, kv(0), OUT), (t0 + a, kv(peak), SOFT), (t0 + a + b, kv(dip), SOFT), (t0 + a + b + c, kv(base))]


def fade(t_hold, t_end, start=0):
    return [(start, 100, LINEAR), (t_hold, 100, IN), (t_end, 0)]


def fly(cx, cy, ang, dist, d, dur, ease=OUT):
    return [(d, [cx, cy, 0], ease), (d + dur, [cx + math.cos(ang) * dist, cy + math.sin(ang) * dist, 0])]


def cyclic_track(points, start, period):
    """points: local-time [(u, value, ease?)] with lifetime < period -> absolute keys on [0, period] that wrap
    seamlessly (frame `period` equals frame 0). From Block Paw / Word Paws paw_loader."""
    def eval_local(u):
        if u <= points[0][0]:
            return points[0][1]
        for a, b in zip(points, points[1:]):
            if a[0] <= u <= b[0]:
                f = (u - a[0]) / float(b[0] - a[0]) if b[0] > a[0] else 1
                return [x + (y - x) * f for x, y in zip(a[1], b[1])]
        return points[-1][1]
    times = sorted(set([0, period] + [(p[0] + start) % period for p in points]))
    ease_at = {(p[0] + start) % period: (p[2] if len(p) > 2 else LINEAR) for p in points}
    return [(t, eval_local((t - start) % period), ease_at.get(t, LINEAR)) for t in times]


# ---------------------------------------------------------------- checks + output
def check_negative_scale(obj, where="root"):
    """AssertionError if any transform scale has a negative component (Android drops such layers)."""
    if isinstance(obj, dict):
        if obj.get("ty") == "tr" or ("a" in obj and "p" in obj and "s" in obj and "o" in obj and "r" in obj):
            s = obj.get("s", {})
            vals = []
            if isinstance(s, dict):
                k = s.get("k")
                if s.get("a"):
                    for kf in k:
                        vals += kf.get("s", [])
                elif isinstance(k, list):
                    vals += k
            assert all(v >= 0 for v in vals if isinstance(v, (int, float))), f"negative scale in {where}"
        for kk, v in obj.items():
            check_negative_scale(v, where + "/" + str(kk))
    elif isinstance(obj, list):
        for v in obj:
            check_negative_scale(v, where)


def write(out_dir, name, data, check=True):
    """Write OUT_DIR/name.json compactly; returns a one-line summary dict."""
    if check:
        check_negative_scale(data, name)
    os.makedirs(out_dir, exist_ok=True)
    p = os.path.join(out_dir, name + ".json")
    with open(p, "w") as f:
        json.dump(data, f, separators=(",", ":"))
    return {"file": p, "size": f"{data['w']}x{data['h']}", "seconds": round(data["op"] / data["fr"], 2),
            "layers": len(data["layers"]), "kb": os.path.getsize(p) // 1024}
