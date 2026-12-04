#!/usr/bin/env python3
"""Cut out art generated on a flat key colour (default magenta #FF00FF) -> RGBA PNG with a soft, despilled edge.
ONE JSON object on stdout; exit 0 PASS, 1 FAIL, 2 bad input.

    python3 ../_tools/sheets/key_colour.py IMG.png [...] [--key magenta|green|#RRGGBB] [--threshold 110]
            [--soft 1.2] [--out-dir DIR] [--suffix _cut] [--no-crop]
    python3 ../_tools/sheets/key_colour.py selftest

Only key colour CONNECTED TO THE BORDER is removed, so the same hue inside a character survives (from Go Commando
tools/key_magenta.py). Generalised: any key colour ("key-ness" = distance from the key along its dominant channels),
numpy instead of per-pixel Python (same result, ~100x faster), output dir/suffix, JSON report.
Default output: <name>_cut.png next to each input (as before).
"""
import argparse, json, os, sys
import numpy as np
from PIL import Image, ImageFilter

KEYS = {"magenta": (255, 0, 255), "green": (0, 255, 0), "blue": (0, 0, 255)}


def keyness(rgb, key):
    """0..255: high where the pixel looks like the key colour (min of 'on' channels minus max of 'off' channels)."""
    on = [i for i in range(3) if key[i] >= 128]
    off = [i for i in range(3) if key[i] < 128]
    hi = rgb[..., on].min(axis=2) if on else np.full(rgb.shape[:2], 255)
    lo = rgb[..., off].max(axis=2) if off else np.zeros(rgb.shape[:2])
    return np.clip(hi - lo, 0, 255), on, off


def border_flood(mask):
    """Pixels of `mask` connected to the image border: PIL flood fill seeded every 8 px along the edges (C speed)."""
    from PIL import ImageDraw
    m = Image.fromarray((mask * 255).astype(np.uint8)).copy()   # copy: fromarray images are read-only views
    w, h = m.size
    seeds = [(x, y) for x in range(0, w, 8) for y in (0, h - 1)] + [(x, y) for y in range(0, h, 8) for x in (0, w - 1)]
    for xy in seeds:
        if m.getpixel(xy) == 255:
            ImageDraw.floodfill(m, xy, 128)
    return np.asarray(m) == 128


def cut(path, key, threshold=110, soft=1.2, crop=True):
    im = Image.open(path).convert("RGB")
    rgb = np.asarray(im).astype(np.int32)
    k, on, off = keyness(rgb, key)
    bg = border_flood(k > threshold)
    bgim = Image.fromarray((bg * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(soft))
    alpha = 255 - np.asarray(bgim).astype(np.int32)
    edge = (alpha > 0) & (alpha < 255)
    # despill: on edge pixels pull the key channels down toward the off channels
    if on and off:
        spill = np.clip(rgb[..., on].min(axis=2) - rgb[..., off].max(axis=2), 0, None)
        for c in on:
            rgb[..., c] = np.where(edge, rgb[..., c] - spill, rgb[..., c])
    out = np.dstack([np.clip(rgb, 0, 255), alpha]).astype(np.uint8)
    res = Image.fromarray(out)
    if crop:
        bbox = Image.fromarray(((alpha > 8) * 255).astype(np.uint8)).getbbox()
        if bbox:
            res = res.crop(bbox)
    return res, float(bg.mean())


def parse_key(s):
    if s in KEYS:
        return KEYS[s]
    s = s.lstrip("#")
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))


def selftest():
    im = Image.new("RGB", (64, 64), (255, 0, 255))
    px = im.load()
    for y in range(16, 48):
        for x in range(16, 48):
            px[x, y] = (40, 120, 60)
    for y in range(28, 36):
        for x in range(28, 36):
            px[x, y] = (255, 0, 255)          # enclosed magenta must survive
    import tempfile
    p = os.path.join(tempfile.mkdtemp(), "t.png"); im.save(p)
    res, share = cut(p, KEYS["magenta"], crop=False)
    a = np.asarray(res)[..., 3]
    ok = a[0, 0] == 0 and a[32, 32] == 255 and a[20, 20] == 255
    print(json.dumps({"result": "PASS" if ok else "FAIL", "problems": [], "next_actions": [],
                      "checks": {"border_removed": bool(a[0, 0] == 0), "inner_key_kept": bool(a[32, 32] == 255)}}))
    sys.exit(0 if ok else 1)


def main():
    if sys.argv[1:2] == ["selftest"]:
        selftest()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("images", nargs="+"); ap.add_argument("--key", default="magenta")
    ap.add_argument("--threshold", type=int, default=110); ap.add_argument("--soft", type=float, default=1.2)
    ap.add_argument("--out-dir"); ap.add_argument("--suffix", default="_cut"); ap.add_argument("--no-crop", action="store_true")
    try:
        a = ap.parse_args()
        key = parse_key(a.key)
    except (SystemExit, ValueError):
        sys.exit(2)
    made, problems = [], []
    for p in a.images:
        if not os.path.exists(p):
            problems.append({"code": "BAD_INPUT", "where": p, "detail": "not found", "fix": "fix the path"}); continue
        res, share = cut(p, key, a.threshold, a.soft, not a.no_crop)
        base = os.path.splitext(os.path.basename(p))[0] + a.suffix + ".png"
        dst = os.path.join(a.out_dir or os.path.dirname(p), base)
        os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
        res.save(dst, optimize=True)
        made.append({"in": p, "out": dst, "size": list(res.size), "background_share": round(share, 3)})
        if share < 0.02:
            problems.append({"code": "NO_KEY_FOUND", "where": p, "detail": f"only {share:.1%} of the image keyed out",
                             "fix": "wrong --key colour or --threshold too high; was it generated on a flat key?"})
    res_ = "FAIL" if any(x["code"] == "BAD_INPUT" for x in problems) else ("WARN" if problems else "PASS")
    print(json.dumps({"result": res_, "problems": problems, "next_actions": ["look at the cut-outs on dark and light grounds"],
                      "made": made}, indent=1))
    sys.exit(1 if res_ == "FAIL" else 0)


if __name__ == "__main__":
    main()
