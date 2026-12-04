#!/usr/bin/env python3
"""Structure check of hand-authored Lottie (bodymovin 5.7) files against the subset that plays the SAME in
lottie-ios 4.x and lottie-android/compose 6.x. AI-facing: ONE JSON object on stdout; exit 0 PASS, 1 FAIL, 2 bad input.

    python3 ../_tools/lottie/validate_lottie.py [FILE.json | DIR ...]      # default: art/lottie
            [--fps 60|any] [--allow-images] [--no-load]
    python3 ../_tools/lottie/validate_lottie.py selftest

Checks (from Go Commando/tools/validate_lottie.py, + Block Paw's keyframe dimension check):
top-level keys, fps, ip < op, shape layers only (image layers with --allow-images, as Paw Stack's pet_* files),
parent references, allowed shape items (gr sh el rc fl st tr), no expressions / effects / masks / mattes /
gradients / trim paths / repeaters / text, NO NEGATIVE SCALE (Android drops those layers), keyframe times strictly
increasing (equal times = WARN), easing on every non-hold key, keyframe value dimensions equal, path keyframe vertex counts equal between
interpolated neighbours, i/o/v lengths equal, colours in 0..1, markers inside the comp. If python-lottie is importable
(env LOTTIE_PY interpreter is NOT re-execed here; use --no-load to skip) each file is also loaded with it.
"""
import json, os, sys

SHAPES = {"gr", "sh", "el", "rc", "fl", "st", "tr"}
BANNED_KEYS = {"x": "expression", "ef": "effects", "masksProperties": "masks", "tt": "track matte", "td": "matte source"}
WARN_CODES = {"KEY_SAME_TIME"}
FIX = {
    "NEGATIVE_SCALE": "mirror by reflecting path coordinates instead of scaling by -100 (Android drops the layer)",
    "UNSUPPORTED": "rebuild with gr/sh/el/rc/fl/st/tr only (no gradients, trims, repeaters, text)",
    "BANNED": "remove expressions/effects/masks/mattes; bake the motion into keyframes",
    "KEY_ORDER": "keyframe times must strictly increase (lotlib.anim() dedupes)",
    "KEY_SAME_TIME": "WARN: drop or nudge one key (lotlib.anim() collapses equal times; check rounding of t)",
    "EASING": "every non-hold keyframe except the last needs i/o easing",
    "VERTS": "path keys that interpolate must have the same vertex count",
    "STRUCTURE": "fix the JSON structure named in detail",
    "FPS": "author at the game's fps (default 60) or pass --fps any",
    "LOAD": "python-lottie could not load the file; fix the structure error it names",
}


def P(code, where, detail):
    return {"code": code, "where": where, "detail": detail, "fix": FIX.get(code, FIX["STRUCTURE"])}


def check_prop(p, where, errs, kind=None):
    if not isinstance(p, dict) or "a" not in p or "k" not in p:
        errs.append(P("STRUCTURE", where, "malformed property")); return
    if "x" in p:
        errs.append(P("BANNED", where, "expression"))
    if p["a"] == 1:
        kfs = p["k"]
        if not isinstance(kfs, list) or not kfs:
            errs.append(P("STRUCTURE", where, "animated property without keyframes")); return
        last = None
        for i, k in enumerate(kfs):
            if "t" not in k:
                errs.append(P("STRUCTURE", where, f"keyframe {i} has no t")); continue
            if last is not None and k["t"] < last:
                errs.append(P("KEY_ORDER", where, f"keyframe times go backwards ({last} -> {k['t']})"))
            elif last is not None and k["t"] == last:
                errs.append(P("KEY_SAME_TIME", where, f"two keyframes at t={last} (a jump; players differ on which wins)"))
            last = k["t"]
            if i < len(kfs) - 1 and not k.get("h") and ("o" not in k or "i" not in k):
                errs.append(P("EASING", where, f"keyframe {i} missing easing"))
            if "s" not in k:
                continue
            if i > 0 and "s" in kfs[0] and kind != "path" and isinstance(k["s"], list) and len(k["s"]) != len(kfs[0]["s"]):
                errs.append(P("STRUCTURE", where, f"keyframe {i} value dimension {len(k['s'])} != {len(kfs[0]['s'])}"))
            if kind == "scale" and any(v < 0 for v in k["s"][:2]):
                errs.append(P("NEGATIVE_SCALE", where, f"scale {k['s']}"))
            if kind == "path":
                sh = k["s"][0]
                if not (len(sh["v"]) == len(sh["i"]) == len(sh["o"])):
                    errs.append(P("VERTS", where, "v/i/o length mismatch"))
                if i < len(kfs) - 1 and not k.get("h") and "s" in kfs[i + 1] and len(kfs[i + 1]["s"][0]["v"]) != len(sh["v"]):
                    errs.append(P("VERTS", where, "interpolated path keys have different vertex counts"))
            if kind == "color" and not all(0 <= c <= 1 for c in k["s"]):
                errs.append(P("STRUCTURE", where, "colour out of 0..1"))
    else:
        if kind == "scale" and isinstance(p["k"], list) and any(v < 0 for v in p["k"][:2]):
            errs.append(P("NEGATIVE_SCALE", where, f"scale {p['k']}"))
        if kind == "path":
            sh = p["k"]
            if not (len(sh["v"]) == len(sh["i"]) == len(sh["o"])):
                errs.append(P("VERTS", where, "v/i/o length mismatch"))
        if kind == "color" and not all(0 <= c <= 1 for c in p["k"]):
            errs.append(P("STRUCTURE", where, "colour out of 0..1"))


def check_tr(t, where, errs):
    for key in ("a", "p", "s", "r", "o"):
        if key not in t:
            errs.append(P("STRUCTURE", where, f"transform missing {key}"))
        else:
            check_prop(t[key], f"{where}.{key}", errs, "scale" if key == "s" else None)


def check_items(items, where, errs, stats):
    if not items or items[-1].get("ty") != "tr":
        errs.append(P("STRUCTURE", where, "group must end with a transform"))
    for it in items:
        ty = it.get("ty")
        stats[ty] = stats.get(ty, 0) + 1
        w = f"{where}/{it.get('nm')}"
        if ty not in SHAPES:
            errs.append(P("UNSUPPORTED", w, f"shape item '{ty}'")); continue
        for k in BANNED_KEYS:
            if k in it:
                errs.append(P("BANNED", w, BANNED_KEYS[k]))
        if ty == "gr":
            check_items(it.get("it", []), w, errs, stats)
        elif ty == "sh":
            check_prop(it.get("ks"), w, errs, "path")
        elif ty in ("fl", "st"):
            check_prop(it.get("c"), w + ".c", errs, "color")
            check_prop(it.get("o"), w + ".o", errs)
            if ty == "st":
                check_prop(it.get("w"), w + ".w", errs)
        elif ty in ("el", "rc"):
            check_prop(it.get("p"), w + ".p", errs)
            check_prop(it.get("s"), w + ".s", errs)
        elif ty == "tr":
            check_tr(it, w, errs)


IDENTITY = {"ty": "tr", "a": {"a": 0, "k": [0, 0]}, "p": {"a": 0, "k": [0, 0]}, "s": {"a": 0, "k": [100, 100]},
            "r": {"a": 0, "k": 0}, "o": {"a": 0, "k": 100}}


def validate_doc(d, name, fps=60, allow_images=False):
    errs, stats = [], {}
    for key in ("v", "fr", "ip", "op", "w", "h", "layers"):
        if key not in d:
            errs.append(P("STRUCTURE", name, f"missing top-level '{key}'"))
    if errs:
        return errs, stats
    if fps != "any" and d.get("fr") != fps:
        errs.append(P("FPS", name, f"fps {d.get('fr')} != {fps}"))
    if not d["ip"] < d["op"]:
        errs.append(P("STRUCTURE", name, "ip >= op"))
    assets = d.get("assets") or []
    if assets and not allow_images:
        errs.append(P("UNSUPPORTED", name, "assets present (images / precomps not allowed; --allow-images for image layers)"))
    for a_ in assets:
        if "layers" in a_:
            errs.append(P("UNSUPPORTED", name, f"precomp asset {a_.get('id')}"))
    ids = {a_.get("id") for a_ in assets}
    inds = [L.get("ind") for L in d["layers"]]
    if len(set(inds)) != len(inds):
        errs.append(P("STRUCTURE", name, "duplicate layer ind"))
    for L in d["layers"]:
        w = f"{name}:{L.get('nm')}"
        ty = L.get("ty")
        if ty == 2 and allow_images:
            if L.get("refId") not in ids:
                errs.append(P("STRUCTURE", w, f"image layer refId {L.get('refId')} not in assets"))
        elif ty != 4:
            errs.append(P("UNSUPPORTED", w, f"layer type {ty} (only shape layers{' + image' if allow_images else ''})"))
        for k in BANNED_KEYS:
            if k in L:
                errs.append(P("BANNED", w, BANNED_KEYS[k]))
        if L.get("hasMask"):
            errs.append(P("BANNED", w, "mask"))
        if "parent" in L and L["parent"] not in inds:
            errs.append(P("STRUCTURE", w, f"parent {L['parent']} missing"))
        if not L.get("ip", 0) < L.get("op", 0):
            errs.append(P("STRUCTURE", w, "layer ip >= op"))
        for key in ("a", "p", "s", "r", "o"):
            if key in L.get("ks", {}):
                check_prop(L["ks"][key], f"{w}.ks.{key}", errs, "scale" if key == "s" else None)
            else:
                errs.append(P("STRUCTURE", w, f"ks missing {key}"))
        if ty == 4:
            check_items(L.get("shapes", []) + [IDENTITY], w, errs, stats)
    for m in d.get("markers", []):
        if not (0 <= m.get("tm", 0) and m.get("tm", 0) + m.get("dr", 0) <= d["op"]):
            errs.append(P("STRUCTURE", name, f"marker {m.get('cm')} outside comp"))
    return errs, stats


def files_from(args):
    out = []
    for a in args or ["art/lottie"]:
        if os.path.isdir(a):
            out += [os.path.join(a, f) for f in sorted(os.listdir(a)) if f.endswith(".json")]
        else:
            out.append(a)
    return out


def selftest():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import lotlib as L
    good = L.comp("t", 100, 100, 30, [L.layer("a", [L.group("g", [L.ellipse(20), L.fill("#FF0000")])], 0, 30,
                                                 s=L.pop_scale(0))])
    bad = json.loads(json.dumps(good))
    bad["layers"][0]["ks"]["s"] = L.static([-100, 100, 100])
    bad["layers"][0]["shapes"][0]["it"].insert(0, {"ty": "gf", "nm": "grad"})
    e1, _ = validate_doc(good, "good")
    e2, _ = validate_doc(bad, "bad")
    codes = {e["code"] for e in e2}
    ok = not e1 and {"NEGATIVE_SCALE", "UNSUPPORTED"} <= codes
    print(json.dumps({"result": "PASS" if ok else "FAIL", "problems": [] if ok else e1 + e2, "next_actions": [],
                      "checks": {"good_passes": not e1, "bad_flags": sorted(codes)}}, indent=1))
    sys.exit(0 if ok else 1)


def main(argv):
    if argv[:1] == ["selftest"]:
        selftest()
    fps, allow, load, rest = 60, False, True, []
    it = iter(argv)
    for a in it:
        if a == "--fps":
            v = next(it, "60"); fps = v if v == "any" else int(v)
        elif a == "--allow-images":
            allow = True
        elif a == "--no-load":
            load = False
        elif a in ("-h", "--help"):
            print(__doc__); sys.exit(0)
        else:
            rest.append(a)
    files = files_from(rest)
    if not files:
        print(json.dumps({"result": "FAIL", "problems": [P("STRUCTURE", ",".join(rest) or "art/lottie", "no .json files")],
                          "next_actions": []})); sys.exit(2)
    Animation = None
    if load:
        try:
            from lottie.objects import Animation
        except Exception:
            Animation = None
    problems, report = [], []
    for f in files:
        try:
            d = json.load(open(f))
        except (OSError, ValueError) as e:
            problems.append(P("STRUCTURE", f, f"unreadable: {e}")); continue
        name = os.path.basename(f)
        errs, stats = validate_doc(d, name, fps, allow)
        if Animation and not errs:
            try:
                Animation.load(d)
            except Exception as e:
                errs.append(P("LOAD", name, str(e)[:200]))
        problems += errs
        report.append({"file": f, "ok": not [e for e in errs if e["code"] not in WARN_CODES], "layers": len(d.get("layers", [])), "frames": d.get("op"),
                       "size_kb": os.path.getsize(f) // 1024, "shapes": stats})
    fails = [p for p in problems if p["code"] not in WARN_CODES]
    res = "FAIL" if fails else ("WARN" if problems else "PASS")
    print(json.dumps({"result": res, "problems": problems[:200], "next_actions":
                      ([] if fails else ["render previews: ../_tools/lottie/render_previews.py", "check on device (lottie-ios / compose)"]),
                      "valid": sum(r["ok"] for r in report), "total": len(report), "python_lottie_load": bool(Animation),
                      "files": report}, indent=1))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
