#!/usr/bin/env python3
"""Captioned store screenshots: raw captures framed on a coloured card with title + subtitle, white rounded bezel and
soft shadow (the look shared by Paw Stack, Sudoku Paws, Word Paws and Block Paw store sets). ONE JSON object out.

    python3 ../_tools/store/shots.py example > design/playstore/shots_phone.json
    python3 ../_tools/store/shots.py build design/playstore/shots_phone.json [--only 01_Home]
    python3 ../_tools/store/shots.py selftest

Spec (paths relative to the game folder; colours [r,g,b]):
  {"preset": "phone" | "tablet",            # phone 1080x1920 (Play 9:16); tablet 2560x1440 (Play 16:9)
   "canvas": [W, H], "src_dir": "android/screenshots", "out_dir": "design/playstore/screenshots/phone",
   "fonts": {"title": "path/Bold.ttf", "sub": "path/Medium.ttf"}, "sub_colour": [110, 78, 58],
   "status_boxes": [[x0,y0,x1,y1], ...],     # status-bar glyphs to erase (flat fill, or lighten+blur on art)
   "crop_top": 0,                            # or crop the status bar strip off (tablet)
   "replace": {"Game Center": "Play Games"}, # caption substitutions per store
   "items": [{"out": "01_Home", "src": "01_home", "title": "...", "sub": "...", "bg": [253,226,214], "title_colour": [222,120,96]}]}
Layout keys (preset defaults, override any): title_px, sub_px, title_y, sub_y, top, bottom_pad, bezel, radius, margin.
Play rejects aspect ratios over 2:1, so tall 1080x2400 captures are framed onto 1080x1920. Check the result with
check_assets.py. Game-specific captions/colours stay in each game's spec (or its design/appstore captions file).
"""
import json, os, sys
from PIL import Image, ImageDraw, ImageFont, ImageFilter

PRESETS = {
    "phone": {"canvas": [1080, 1920], "title_px": 88, "sub_px": 50, "title_y": 175, "sub_y": 262, "top": 330,
              "bottom_pad": 28, "bezel": 16, "radius": 76, "margin": 120, "shadow_dark": 0.6},
    "tablet": {"canvas": [2560, 1440], "title_px": 92, "sub_px": 54, "title_y": 140, "sub_y": 222, "top": 270,
               "bottom_pad": 56, "bezel": 14, "radius": 58, "margin": 200, "shadow_dark": 0.82},
}
EXAMPLE = {"preset": "phone", "src_dir": "android/screenshots", "out_dir": "design/playstore/screenshots/phone",
           "fonts": {"title": "/System/Library/Fonts/Supplemental/Arial Rounded Bold.ttf",
                     "sub": "/System/Library/Fonts/Supplemental/Arial Rounded Bold.ttf"},
           "sub_colour": [110, 78, 58], "status_boxes": [[30, 12, 440, 112], [760, 12, 1050, 112]],
           "replace": {"Game Center": "Play Games"},
           "items": [{"out": "01_Home", "src": "01_home", "title": "Cozy puzzles", "sub": "with cute pet pals",
                      "bg": [253, 226, 214], "title_colour": [222, 120, 96]}]}


def font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except (OSError, TypeError):
        return ImageFont.load_default()


def blank_status_bar(shot, boxes):
    for box in boxes:
        x0, y0, x1, y1 = box
        region = shot.crop(box).convert("RGB")
        colors = region.getcolors(1 << 16) or []
        if colors and max(colors)[0] > 0.6 * region.width * region.height:     # flat app background
            ImageDraw.Draw(shot).rectangle(box, fill=max(colors)[1] + (255,))
        else:                                                                    # painted art: lighten glyphs away, soften
            patch = region.filter(ImageFilter.MaxFilter(25)).filter(ImageFilter.MaxFilter(25)).filter(ImageFilter.GaussianBlur(8))
            mask = Image.new("L", region.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((4, 4, region.width - 4, region.height - 4), 14, fill=255)
            shot.paste(patch, (x0, y0), mask.filter(ImageFilter.GaussianBlur(4)))


def frame(shot, it, L, fonts, sub_colour, replace):
    W, H = L["canvas"]
    bg = tuple(it["bg"]); tc = tuple(it.get("title_colour", sub_colour))
    img = Image.new("RGBA", (W, H), bg + (255,)); d = ImageDraw.Draw(img)
    title, sub = it["title"], it.get("sub", "")
    for k, v in replace.items():
        title, sub = title.replace(k, v), sub.replace(k, v)
    for txt, fp, px, y, c in ((title, fonts["title"], L["title_px"], L["title_y"], tc),
                              (sub, fonts.get("sub", fonts["title"]), L["sub_px"], L["sub_y"], tuple(sub_colour))):
        if not txt:
            continue
        f = font(fp, px)
        while d.textlength(txt, font=f) > W - L["margin"] and getattr(f, "size", 10) > 12:
            f = f.font_variant(size=f.size - 4)
        d.text((W / 2, y), txt, font=f, fill=c, anchor="ms")
    bez, rad = L["bezel"], L["radius"]
    sh_h = H - L["top"] - L["bottom_pad"] - 2 * bez
    sh_w = round(shot.width * sh_h / shot.height)
    if sh_w > W - 2 * bez - 40:                       # very wide capture: fit width instead
        sh_w = W - 2 * bez - 40; sh_h = round(shot.height * sh_w / shot.width)
    shot = shot.convert("RGBA").resize((sh_w, sh_h), Image.LANCZOS)
    x0 = (W - sh_w) // 2; y0 = L["top"] + bez
    outer = (x0 - bez, y0 - bez, x0 + sh_w + bez, y0 + sh_h + bez)
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).rounded_rectangle((outer[0], outer[1] + 14, outer[2], outer[3] + 14), rad, fill=70)
    s = Image.new("RGBA", (W, H), tuple(int(v * L["shadow_dark"]) for v in bg) + (255,))
    s.putalpha(m.filter(ImageFilter.GaussianBlur(26)))
    img.alpha_composite(s)
    d = ImageDraw.Draw(img); d.rounded_rectangle(outer, rad, fill=(255, 255, 255))
    mask = Image.new("L", (sh_w, sh_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, sh_w - 1, sh_h - 1), max(0, rad - bez), fill=255)
    img.paste(shot, (x0, y0), mask)
    return img.convert("RGB")


def build(spec, only=None):
    L = dict(PRESETS[spec.get("preset", "phone")])
    L.update({k: spec[k] for k in list(PRESETS["phone"]) if k in spec})
    out_dir = spec["out_dir"]; os.makedirs(out_dir, exist_ok=True)
    made, probs = [], []
    for it in spec["items"]:
        if only and it["out"] not in only:
            continue
        src = os.path.join(spec.get("src_dir", ""), it["src"] if it["src"].endswith(".png") else it["src"] + ".png")
        if not os.path.exists(src):
            probs.append({"code": "MISSING_CAPTURE", "where": src, "detail": "raw capture not found", "fix": "capture it (chaos DEVICE mode / adb screencap)"})
            continue
        shot = Image.open(src).convert("RGBA")
        if spec.get("crop_top"):
            shot = shot.crop((0, spec["crop_top"], shot.width, shot.height))
        blank_status_bar(shot, spec.get("status_boxes", []))
        img = frame(shot, it, L, spec["fonts"], spec.get("sub_colour", [110, 78, 58]), spec.get("replace", {}))
        p = os.path.join(out_dir, it["out"] + ".png"); img.save(p)
        made.append(p)
    return made, probs


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "example":
        print(json.dumps(EXAMPLE, indent=1)); return
    if cmd == "selftest":
        import tempfile
        d = tempfile.mkdtemp()
        Image.new("RGB", (1080, 2400), (90, 160, 220)).save(os.path.join(d, "01_home.png"))
        spec = dict(EXAMPLE, src_dir=d, out_dir=os.path.join(d, "out"))
        made, probs = build(spec)
        ok = len(made) == 1 and Image.open(made[0]).size == (1080, 1920) and not probs
        print(json.dumps({"result": "PASS" if ok else "FAIL", "problems": probs, "next_actions": []})); sys.exit(0 if ok else 1)
    if cmd != "build" or len(sys.argv) < 3:
        print(__doc__); sys.exit(2)
    try:
        spec = json.load(open(sys.argv[2]))
    except (OSError, ValueError) as e:
        print(json.dumps({"result": "FAIL", "problems": [{"code": "BAD_SPEC", "where": sys.argv[2], "detail": str(e), "fix": "see `shots.py example`"}],
                          "next_actions": []})); sys.exit(2)
    only = set(sys.argv[sys.argv.index("--only") + 1].split(",")) if "--only" in sys.argv else None
    made, probs = build(spec, only)
    print(json.dumps({"result": "FAIL" if probs else "PASS", "problems": probs,
                      "next_actions": ["read every framed shot", f"python3 ../_tools/store/check_assets.py {spec['out_dir']}"],
                      "made": made}, indent=1))
    sys.exit(1 if probs else 0)


if __name__ == "__main__":
    main()
