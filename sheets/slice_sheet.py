#!/usr/bin/env python3
"""Cut a sprite sheet (items on a flat plain background) into transparent PNGs. ONE JSON object on stdout.

Usage: python3 ../_tools/sheets/slice_sheet.py SHEET.png OUT_DIR name1,name2,... [--size 256] [--tol 36] [--pad 0.04]
Shared copy of Paw Stack / Block Paw tools/slice_sheet.py (identical originals). Needs numpy + scipy; if scipy is
missing here it re-runs with $SHEETS_PY, _tools/.venv or Paw Stack's tools/.venv. Exit 0 PASS, 1 FAIL, 2 bad input.

Background = flood fill from the sheet border over near-background colours only, so light parts
*inside* an item's outline (highlights, ice, white fur) are kept. Items are found as the N largest
connected shapes and named in reading order (top-to-bottom rows, then left-to-right).
"""
import argparse, json, os, subprocess, sys
import numpy as np
from PIL import Image
try:
    from scipy import ndimage
except ImportError:
    _t = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for _py in (os.environ.get("SHEETS_PY"), os.path.join(_t, ".venv/bin/python"), os.path.join(os.path.dirname(_t), "Paw Stack/tools/.venv/bin/python")):
        if _py and os.path.exists(_py) and not os.environ.get("_SLICE_REEXEC") and \
                subprocess.run([_py, "-c", "import scipy"], capture_output=True).returncode == 0:
            sys.exit(subprocess.run([_py, os.path.abspath(__file__)] + sys.argv[1:], env=dict(os.environ, _SLICE_REEXEC="1")).returncode)
    print(json.dumps({"result": "FAIL", "problems": [{"code": "NO_SCIPY", "where": "python", "detail": "scipy not importable",
                      "fix": "set SHEETS_PY to a python with numpy+scipy"}], "next_actions": []})); sys.exit(2)

ap = argparse.ArgumentParser()
ap.add_argument("sheet")
ap.add_argument("out")
ap.add_argument("names")
ap.add_argument("--size", type=int, default=256)
ap.add_argument("--tol", type=int, default=36)
ap.add_argument("--pad", type=float, default=0.04, help="transparent margin as share of side")
a = ap.parse_args()

names = a.names.split(",")
rgb = np.asarray(Image.open(a.sheet).convert("RGB")).astype(np.int32)
H, W = rgb.shape[:2]
edge = np.concatenate([rgb[:6].reshape(-1, 3), rgb[-6:].reshape(-1, 3), rgb[:, :6].reshape(-1, 3), rgb[:, -6:].reshape(-1, 3)])
bg = np.median(edge, axis=0)

near = np.abs(rgb - bg).sum(axis=2) < a.tol
lab, _ = ndimage.label(near)
border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
solid = ~np.isin(lab, list(border))
solid = ndimage.binary_opening(solid, iterations=2)

items, n = ndimage.label(solid)
sizes = ndimage.sum(solid, items, range(1, n + 1))
order = np.argsort(sizes)[::-1][: len(names)]
if len(order) < len(names):
    print(json.dumps({"result": "FAIL", "problems": [{"code": "TOO_FEW_ITEMS", "where": a.sheet,
          "detail": f"found only {len(order)} items, expected {len(names)}",
          "fix": "lower --tol, or check the sheet background is flat and items don't touch"}], "next_actions": []}))
    sys.exit(1)
boxes = ndimage.find_objects(items)
found = []
for idx in order:
    sl = boxes[idx]
    cy = (sl[0].start + sl[0].stop) / 2
    cx = (sl[1].start + sl[1].stop) / 2
    found.append((cy, cx, idx + 1, sl))

# Reading order: group into rows by centre y.
found.sort(key=lambda f: f[0])
rows, current = [], [found[0]]
for f in found[1:]:
    height = current[0][3][0].stop - current[0][3][0].start
    if abs(f[0] - current[0][0]) < height * 0.5:
        current.append(f)
    else:
        rows.append(current)
        current = [f]
rows.append(current)
ordered = [f for row in rows for f in sorted(row, key=lambda f: f[1])]

os.makedirs(a.out, exist_ok=True)
made = []
for name, (_, _, label, sl) in zip(names, ordered):
    mask = ndimage.binary_fill_holes(items[sl] == label)
    alpha = ndimage.gaussian_filter(mask.astype(np.float32), 0.7)
    crop = rgb[sl]
    rgba = np.dstack([crop, (alpha * 255).clip(0, 255)]).astype(np.uint8)
    img = Image.fromarray(rgba)
    side = int(max(img.size) * (1 + 2 * a.pad))
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    sq.resize((a.size, a.size), Image.LANCZOS).save(os.path.join(a.out, name + ".png"))
    made.append({"name": name, "file": os.path.join(a.out, name + ".png"), "crop": [img.width, img.height]})
print(json.dumps({"result": "PASS", "problems": [], "next_actions": ["look at every cut-out (names follow reading order)"],
                  "items": made}, indent=1))
