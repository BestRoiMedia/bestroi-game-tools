#!/usr/bin/env python3
"""Contact sheet from PackThumbs output: sheet.py THUMB_DIR OUT.png [cols]. Label = index number + tris."""
import sys, os
from PIL import Image, ImageDraw
d, out = sys.argv[1], sys.argv[2]; cols = int(sys.argv[3]) if len(sys.argv) > 3 else 12
rows = [l.rstrip("\n").split("\t") for l in open(os.path.join(d, "index.txt"))]
T = 160; R = (len(rows) + cols - 1) // cols
c = Image.new("RGB", (cols * T, R * (T + 26)), "white"); dr = ImageDraw.Draw(c)
for i, r in enumerate(rows):
    x, y = (i % cols) * T, (i // cols) * (T + 26)
    c.paste(Image.open(os.path.join(d, r[0] + ".png")).resize((T, T)), (x, y))
    dr.text((x + 2, y + T), f"{r[0]} {int(r[1])//1000}k {r[2]}", fill="black")
    dr.text((x + 2, y + T + 12), os.path.basename(r[3])[:-7][:24], fill="black")
c.save(out); print(out, len(rows))
