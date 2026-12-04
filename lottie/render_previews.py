#!/usr/bin/env python3
"""Render preview GIFs + 8-frame strips (+ one contact sheet) of Lottie files. AI-facing: ONE JSON object on stdout.

    python3 ../_tools/lottie/render_previews.py [names...] [--src art/lottie] [--out art/lottie/previews]
            [--bg "#FBF3E4"] [--bg-for clear_burst=#46425A ...] [--embed-dir art/pets --embed-rename pet_=pumpkin_]
            [--contact] [--title "Game - Lottie motion"] [--font path.ttf] [--no-gif] [--frames 8]

Needs python-lottie + pycairo. If they are not importable here the script re-runs itself with $LOTTIE_PY, else
_tools/.venv, else Paw Stack's tools/.venv (DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib is set for cairo).
Merged from Paw Stack / Chess Worlds / Go Commando tools/render_lottie_previews.py and Block Paw tools/preview_lottie.py:
* background per file (--bg default, --bg-for NAME=#hex overrides; e.g. white/tintable files on a dark ground);
* image assets (Paw Stack pets) are embedded for the preview only from --embed-dir (shipped JSON is not touched);
* frame step 1 (<=30 frames), 2 (<=120), else 3; GIF at the file's fps; strips quantized (small to commit);
* --contact writes _contact_sheet.png with every strip (Go Commando).
The previewer is not the shipping player: check lottie-ios / lottie-compose before sign-off; motion goes through
../_tools/anim/onion.py per the animation rule.
"""
import argparse, base64, io, json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)


def reexec():
    if os.environ.get("_LOTTIE_PREVIEW_REEXEC"):
        return False
    for py in (os.environ.get("LOTTIE_PY"), os.path.join(TOOLS, ".venv", "bin", "python"),
               os.path.join(os.path.dirname(TOOLS), "Paw Stack", "tools", ".venv", "bin", "python")):
        if py and os.path.exists(py):
            env = dict(os.environ, _LOTTIE_PREVIEW_REEXEC="1",
                       DYLD_FALLBACK_LIBRARY_PATH=os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib"))
            ok = subprocess.run([py, "-c", "import lottie.exporters.cairo"], env=env, capture_output=True).returncode == 0
            if ok:
                sys.exit(subprocess.run([py, os.path.abspath(__file__)] + sys.argv[1:], env=env).returncode)
    return False


try:
    from lottie.objects import Animation
    from lottie.exporters.cairo import export_png
except Exception:
    reexec()
    print(json.dumps({"result": "FAIL", "problems": [{"code": "NO_PYTHON_LOTTIE", "where": "python",
                      "detail": "python-lottie + pycairo not importable and no venv found",
                      "fix": "set LOTTIE_PY to a python with `lottie` and `pycairo` installed"}], "next_actions": []}))
    sys.exit(2)
from PIL import Image, ImageDraw, ImageFont


def rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (255,)


def load(path, embed_dir=None, rename=None):
    with open(path) as fh:
        d = json.load(fh)
    for a in d.get("assets", []):
        p = a.get("p", "")
        if embed_dir and p.endswith(".png") and not p.startswith("data:"):
            name = p
            for old, new in rename or []:
                name = name.replace(old, new)
            f = os.path.join(embed_dir, name)
            if os.path.exists(f):
                im = Image.open(f).convert("RGBA").resize((a["w"], a["h"]), Image.LANCZOS)
                b = io.BytesIO(); im.save(b, "PNG")
                a["u"] = ""; a["p"] = "data:image/png;base64," + base64.b64encode(b.getvalue()).decode(); a["e"] = 1
    return Animation.load(d), d.get("fr", 60)


def render(name, a):
    anim, fps = load(os.path.join(a.src, name + ".json"), a.embed_dir, a.rename)
    op = int(anim.out_point)
    bgc = a.bg_for.get(name, a.bg)
    step = 1 if op <= 30 else (2 if op <= 120 else 3)
    frames = []
    for f in range(0, op, step):
        buf = io.BytesIO()
        export_png(anim, buf, f)
        im = Image.open(io.BytesIO(buf.getvalue())).convert("RGBA")
        bg = Image.new("RGBA", im.size, bgc)
        bg.alpha_composite(im)
        frames.append((f, bg))
    out = {"name": name, "frames": len(frames), "step": step}
    if not a.no_gif:
        sc = min(1.0, a.gif_max / max(frames[0][1].size))
        gif = [im.resize((max(1, int(im.width * sc)), max(1, int(im.height * sc))), Image.LANCZOS).convert("RGB") for _, im in frames]
        p = os.path.join(a.out, name + ".gif")
        gif[0].save(p, save_all=True, append_images=gif[1:], duration=int(1000 * step / fps), loop=0)
        out["gif"] = p
    n = max(1, min(a.frames, len(frames)))
    pick = [frames[int(i * (len(frames) - 1) / max(1, n - 1))] for i in range(n)]
    w, h = pick[0][1].size
    sc = min(1.0, a.strip_max / max(w, h))
    tw, th = max(1, int(w * sc)), max(1, int(h * sc))
    sheet = Image.new("RGB", (tw * n + (n + 1) * 4, th + 24), (240, 236, 228))
    dr = ImageDraw.Draw(sheet)
    for i, (f, im) in enumerate(pick):
        sheet.paste(im.resize((tw, th), Image.LANCZOS).convert("RGB"), (4 + i * (tw + 4), 4))
        dr.text((4 + i * (tw + 4), th + 7), f"f{f}", fill=(60, 60, 60))
    p = os.path.join(a.out, name + "_frames.png")
    sheet.quantize(256, dither=Image.Dither.NONE).save(p, optimize=True)
    out["strip"] = p
    return out


def contact(names, a):
    rows = [(n, Image.open(os.path.join(a.out, n + "_frames.png")).convert("RGB")) for n in names
            if os.path.exists(os.path.join(a.out, n + "_frames.png"))]
    if not rows:
        return None
    try:
        font = ImageFont.truetype(a.font, 22) if a.font else ImageFont.load_default()
    except OSError:
        font = ImageFont.load_default()
    W = max(im.width for _, im in rows) + 260
    H = sum(im.height + 10 for _, im in rows) + 70
    sheet = Image.new("RGB", (W, H), (240, 236, 228))
    dr = ImageDraw.Draw(sheet)
    dr.text((16, 18), a.title or f"Lottie motion ({a.src}). {a.frames} evenly spaced frames per file.", fill=(29, 29, 31), font=font)
    y = 64
    for n, im in rows:
        dr.text((16, y + im.height // 2 - 12), n, fill=(29, 29, 31), font=font)
        sheet.paste(im, (250, y)); y += im.height + 10
    p = os.path.join(a.out, "_contact_sheet.png")
    sheet.quantize(256, dither=Image.Dither.NONE).save(p, optimize=True)
    return p


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*")
    ap.add_argument("--src", default="art/lottie"); ap.add_argument("--out")
    ap.add_argument("--bg", default="#FFFFFF"); ap.add_argument("--bg-for", action="append", default=[])
    ap.add_argument("--embed-dir"); ap.add_argument("--embed-rename", action="append", default=[], help="OLD=NEW in asset file names")
    ap.add_argument("--contact", action="store_true"); ap.add_argument("--title"); ap.add_argument("--font")
    ap.add_argument("--no-gif", action="store_true"); ap.add_argument("--frames", type=int, default=8)
    ap.add_argument("--gif-max", type=int, default=480); ap.add_argument("--strip-max", type=int, default=220)
    try:
        a = ap.parse_args()
    except SystemExit as e:
        sys.exit(2 if e.code else 0)
    a.out = a.out or os.path.join(a.src, "previews")
    a.bg = rgb(a.bg)
    a.bg_for = {k: rgb(v) for k, v in (x.split("=", 1) for x in a.bg_for)}
    a.rename = [tuple(x.split("=", 1)) for x in a.embed_rename]
    if not os.path.isdir(a.src):
        print(json.dumps({"result": "FAIL", "problems": [{"code": "BAD_INPUT", "where": a.src, "detail": "no such dir",
                          "fix": "run from the game folder or pass --src"}], "next_actions": []})); sys.exit(2)
    os.makedirs(a.out, exist_ok=True)
    all_names = sorted(f[:-5] for f in os.listdir(a.src) if f.endswith(".json"))
    names = a.names or all_names
    done, problems = [], []
    for n in names:
        try:
            done.append(render(n, a))
        except Exception as e:
            problems.append({"code": "RENDER_FAILED", "where": n, "detail": f"{type(e).__name__}: {str(e)[:200]}",
                             "fix": "run validate_lottie.py on it first"})
    sheet = contact(all_names, a) if a.contact else None
    print(json.dumps({"result": "FAIL" if problems else "PASS", "problems": problems,
                      "next_actions": ["read the *_frames.png strips", "motion check: ../_tools/anim/onion.py"],
                      "rendered": done, "contact_sheet": sheet}, indent=1))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
