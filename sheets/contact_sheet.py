#!/usr/bin/env python3
"""Labelled contact sheet from image globs (side-by-side review of art, moodboards, cut-outs). ONE JSON object out.

    python3 ../_tools/sheets/contact_sheet.py --out art/contact_sheet.png --title "Paw Stack - art" \
        --row "Pet blocks=art/tiles/block_*.png" --row "Backgrounds=art/ui/bg_*.png:420" [--size 150] [--width 2200]
        [--bg "#FBF3E4"] [--ink "#785A46"] [--checker] [--no-labels] [--font path.ttf]
    python3 ../_tools/sheets/contact_sheet.py --spec sheet.json      # {"out","title","size","rows":[{"title","glob"|"files","size"}]}

Row syntax: "TITLE=GLOB[:SIZE]" (GLOB may be several, comma-separated). Images keep aspect inside SIZE x SIZE cells,
wrap at --width, and are labelled with their file name. --checker draws transparent art on a checkerboard.
Generic version of the layout in Paw Stack / Chess Worlds tools/make_contact_sheet.py (rows of thumbnails + labels);
the game-specific parts of those (mock gameplay screen, pet pose grid) stay in the games.
"""
import argparse, glob, json, os, sys
from PIL import Image, ImageDraw, ImageFont


def font(sz, path=None):
    for f in ([path] if path else []) + ["/System/Library/Fonts/Supplemental/Arial Rounded Bold.ttf", "/System/Library/Fonts/Helvetica.ttc"]:
        if f and os.path.exists(f):
            return ImageFont.truetype(f, sz)
    return ImageFont.load_default()


def rgb(h):
    h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def checker(w, h, s=12):
    im = Image.new("RGBA", (w, h), (235, 235, 235, 255)); d = ImageDraw.Draw(im)
    for y in range(0, h, s):
        for x in range((y // s) % 2 * s, w, 2 * s):
            d.rectangle((x, y, x + s - 1, y + s - 1), fill=(205, 205, 205, 255))
    return im


def parse_rows(a):
    rows = []
    if a.spec:
        spec = json.load(open(a.spec))
        for k in ("out", "title", "size", "width", "bg", "ink"):
            if k in spec and getattr(a, k) in (None, ap_defaults.get(k)):
                setattr(a, k, spec[k])
        for r in spec["rows"]:
            files = r.get("files") or sorted(f for g in r["glob"].split(",") for f in glob.glob(g.strip()))
            rows.append((r["title"], files, r.get("size", a.size)))
    for r in a.row:
        title, _, rest = r.partition("=")
        size = a.size
        if ":" in rest and rest.rsplit(":", 1)[1].isdigit():
            rest, size = rest.rsplit(":", 1); size = int(size)
        rows.append((title, sorted(f for g in rest.split(",") for f in glob.glob(g.strip())), size))
    return rows


ap_defaults = {"size": 150, "width": 2200, "bg": "#FBF3E4", "ink": "#785A46", "title": None, "out": None}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out"); ap.add_argument("--title"); ap.add_argument("--row", action="append", default=[])
    ap.add_argument("--spec"); ap.add_argument("--size", type=int, default=150); ap.add_argument("--width", type=int, default=2200)
    ap.add_argument("--bg", default="#FBF3E4"); ap.add_argument("--ink", default="#785A46")
    ap.add_argument("--checker", action="store_true"); ap.add_argument("--no-labels", action="store_true"); ap.add_argument("--font")
    try:
        a = ap.parse_args()
        rows = parse_rows(a)
    except (SystemExit, OSError, ValueError, KeyError) as e:
        print(json.dumps({"result": "FAIL", "problems": [{"code": "BAD_INPUT", "where": "args", "detail": str(e),
                          "fix": "see --help"}], "next_actions": []})); sys.exit(2)
    if not a.out or not rows:
        print(json.dumps({"result": "FAIL", "problems": [{"code": "BAD_INPUT", "where": "args", "detail": "need --out and at least one row",
                          "fix": "add --out X.png --row 'Title=glob'"}], "next_actions": []})); sys.exit(2)
    W, ink, bg = a.width, rgb(a.ink), rgb(a.bg)
    sheet = Image.new("RGBA", (W, 20000), bg + (255,))
    d = ImageDraw.Draw(sheet)
    y = 30
    if a.title:
        d.text((40, y), a.title, fill=ink, font=font(44, a.font)); y += 80
    problems, count = [], 0
    lab = 0 if a.no_labels else 40
    for title, files, size in rows:
        if not files:
            problems.append({"code": "EMPTY_ROW", "where": title, "detail": "glob matched no files", "fix": "check the glob"})
            continue
        d.text((40, y), f"{title} ({len(files)})", fill=ink, font=font(28, a.font)); y += 44
        x = 40
        for f in files:
            if x + size > W - 40:
                x = 40; y += size + lab + 10
            try:
                im = Image.open(f).convert("RGBA")
            except OSError as e:
                problems.append({"code": "UNREADABLE", "where": f, "detail": str(e)[:120], "fix": "check the file"}); continue
            im.thumbnail((size, size), Image.LANCZOS)
            ox, oy = x + (size - im.width) // 2, y + (size - im.height) // 2
            if a.checker:
                sheet.alpha_composite(checker(im.width, im.height), (ox, oy))
            sheet.alpha_composite(im, (ox, oy))
            if not a.no_labels:
                name = os.path.splitext(os.path.basename(f))[0]
                d.text((x + size // 2, y + size + 6), name[:max(6, size // 8)], fill=ink, font=font(15, a.font), anchor="mt")
            x += size + 16; count += 1
            if y > 19000:
                break
        y += size + lab + 30
    sheet = sheet.crop((0, 0, W, min(y, 20000)))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    sheet.convert("RGB").save(a.out, optimize=True)
    print(json.dumps({"result": "WARN" if problems else "PASS", "problems": problems, "next_actions": [f"read {a.out}"],
                      "out": a.out, "size": list(sheet.size), "images": count}, indent=1))


if __name__ == "__main__":
    main()
