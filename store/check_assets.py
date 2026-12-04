#!/usr/bin/env python3
"""Check Google Play listing graphics against Play's size rules before uploading. ONE JSON object out.

    python3 ../_tools/store/check_assets.py [design/playstore]       # icon_512.png, feature_graphic_1024x500.png, screenshots/<set>/
    python3 ../_tools/store/check_assets.py FILE.png --kind screenshot|icon|feature
    python3 ../_tools/store/check_assets.py selftest

Skipped: screenshot dirs named *raw*, files starting with '_'.
Rules: icon 512x512 PNG; feature graphic 1024x500 without alpha; screenshots PNG/JPEG, each side 320..3840 px,
long side <= 2x short side (Play rejects taller, e.g. raw 1080x2400 captures), 2..8 phone shots; tablet sets
(sevenInch/tenInch) want landscape 16:9 or portrait 9:16 at >= 1080 px on the short side (WARN otherwise).
Exit 0 PASS/WARN, 1 FAIL, 2 bad input.
"""
import glob, json, os, sys
from PIL import Image


def P(code, where, detail, fix, sev="FAIL"):
    return {"code": code, "where": where, "detail": detail, "fix": fix, "severity": sev}


def check_file(p, kind):
    out = []
    try:
        im = Image.open(p)
    except OSError as e:
        return [P("UNREADABLE", p, str(e)[:120], "re-export the image")]
    w, h = im.size
    alpha = im.mode in ("RGBA", "LA") or "transparency" in im.info
    if kind == "icon":
        if (w, h) != (512, 512):
            out.append(P("ICON_SIZE", p, f"{w}x{h}", "export 512x512 PNG"))
        if im.format != "PNG":
            out.append(P("ICON_FORMAT", p, im.format, "save as PNG"))
    elif kind == "feature":
        if (w, h) != (1024, 500):
            out.append(P("FEATURE_SIZE", p, f"{w}x{h}", "export exactly 1024x500"))
        if alpha:
            out.append(P("FEATURE_ALPHA", p, "has an alpha channel", "flatten: convert('RGB')"))
    else:
        lo, hi = min(w, h), max(w, h)
        if lo < 320 or hi > 3840:
            out.append(P("SHOT_SIZE", p, f"{w}x{h}", "each side must be 320..3840 px"))
        if hi > 2 * lo:
            out.append(P("SHOT_ASPECT", p, f"{w}x{h} is {hi / lo:.2f}:1 (> 2:1)", "frame it with store/shots.py (1080x1920)"))
        if im.format not in ("PNG", "JPEG"):
            out.append(P("SHOT_FORMAT", p, str(im.format), "PNG or JPEG"))
        if kind == "tablet" and lo < 1080:
            out.append(P("TABLET_SMALL", p, f"{w}x{h}", "tablet shots read best at >= 1080 px short side", "WARN"))
    return out


def check_dir(d):
    probs, seen = [], {}
    for name, kind in (("icon_512.png", "icon"), ("feature_graphic_1024x500.png", "feature")):
        p = os.path.join(d, name)
        if os.path.exists(p):
            probs += check_file(p, kind); seen[kind] = 1
        else:
            probs.append(P("MISSING", p, f"{kind} missing", "build it before play_api.py listing"))
    root = os.path.join(d, "screenshots")
    for sd in ([root] if os.path.isdir(root) else []) + sorted(glob.glob(os.path.join(root, "*"))):
        if not os.path.isdir(sd) or "raw" in os.path.basename(sd).lower():   # raw captures are not uploaded
            continue
        files = sorted(f for f in glob.glob(os.path.join(sd, "*")) if f.lower().endswith((".png", ".jpg", ".jpeg"))
                       and not os.path.basename(f).startswith("_"))                 # _overview etc. are review sheets
        if sd == root and not files:
            continue
        kind = "tablet" if "tablet" in os.path.basename(sd) else "screenshot"
        for f in files:
            probs += check_file(f, kind)
        seen["screenshots/" if sd == root else os.path.basename(sd)] = len(files)
        if kind == "screenshot" and not 2 <= len(files) <= 8:
            probs.append(P("SHOT_COUNT", sd, f"{len(files)} files", "Play needs 2..8 (play_api.py uploads 0*.png, max 8)",
                           "WARN" if len(files) > 8 else "FAIL"))
    return probs, seen


def main():
    a = sys.argv[1:]
    if a[:1] == ["selftest"]:
        import tempfile
        d = tempfile.mkdtemp()
        Image.new("RGB", (512, 512)).save(os.path.join(d, "icon_512.png"))
        Image.new("RGBA", (1024, 500)).save(os.path.join(d, "feature_graphic_1024x500.png"))
        os.makedirs(os.path.join(d, "screenshots", "phone"))
        Image.new("RGB", (1080, 1920)).save(os.path.join(d, "screenshots", "phone", "01.png"))
        Image.new("RGB", (1080, 2400)).save(os.path.join(d, "screenshots", "phone", "02.png"))
        probs, _ = check_dir(d)
        codes = sorted(p["code"] for p in probs)
        ok = codes == ["FEATURE_ALPHA", "SHOT_ASPECT"]
        print(json.dumps({"result": "PASS" if ok else "FAIL", "problems": [] if ok else probs, "next_actions": [], "codes": codes}))
        sys.exit(0 if ok else 1)
    if "--kind" in a:
        i = a.index("--kind"); kind = a[i + 1]; files = a[:i] + a[i + 2:]
        probs = [x for f in files for x in check_file(f, kind)]; seen = {"files": len(files)}
    else:
        d = a[0] if a else "design/playstore"
        if not os.path.isdir(d):
            print(json.dumps({"result": "FAIL", "problems": [P("BAD_INPUT", d, "no such dir", "pass the store folder")], "next_actions": []}))
            sys.exit(2)
        probs, seen = check_dir(d)
    fails = [p for p in probs if p["severity"] == "FAIL"]
    print(json.dumps({"result": "FAIL" if fails else ("WARN" if probs else "PASS"), "problems": probs,
                      "next_actions": [] if fails else ["python3 ../_tools/store/play_api.py listing --dry-run"], "checked": seen}, indent=1))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
