"""Side-by-side: sheet views (top row) vs model renders (bottom row). compare.py VIEWS_DIR RENDER_DIR OUT.png"""
import sys
from PIL import Image, ImageDraw
vd, rd, out = sys.argv[1:4]
V = ["front", "back", "left", "right", "top", "bottom"]
S = 300; im = Image.new("RGB", (6 * S, 2 * S + 30), "white"); d = ImageDraw.Draw(im)
for i, v in enumerate(V):
    for r, src in enumerate((vd, rd)):
        t = Image.open(f"{src}/{v}.png").convert("RGB"); t.thumbnail((S - 10, S - 10))
        im.paste(t, (i * S + (S - t.width) // 2, r * S + (S - t.height) // 2))
    d.text((i * S + 8, 2 * S + 8), f"{v}: sheet (top) / model (bottom)", fill="black")
im.save(out)
