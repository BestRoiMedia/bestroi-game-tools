#!/usr/bin/env python3
"""tiles: seamless pixel-art tiles from GPT (Best ROI Media). AI-facing, one JSON verdict per command.

GPT cannot hit an exact 16x16 grid or make one tile wrap by itself. So it draws the SAME tile repeated in a 4x4
block; we recover its pixel grid (pixel.py), find the tile period/phase, take the per-pixel majority across all
16 copies (noise drops out, edges wrap by construction), snap to the master palette and score the seams.

  tiles.py gen SPEC.json [--only NAME ...] [--dry]     paid: 1 image per tile not yet drawn (logged by the game's logger)
  tiles.py clean SPEC.json [--only NAME ...]           free: raw/<name>.png -> tiles/<name>.png + preview + verdict
  tiles.py sheet SPEC.json                             free: tiles/*.png -> the tileset image (+ _n normal map)

SPEC: {"tile": 16, "palette": "art/palette/borough.gpl", "only_ramps": ["night","brick","tan","amber"],
       "raw": "art/tiles/raw", "out": "art/tiles/clean", "logger": "tools/gen_logged.sh",
       "style": "...common prompt...", "refs": ["art/moodboard/A_hideout.png"],
       "tiles": [{"name": "hideout_floor", "prompt": "...what the tile shows...", "id": 10}],
       "sheet": {"image": "art/final/tiles/borough_tiles.png", "columns": 8, "rows": 8, "normal": true}}
"""
import argparse, json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
import pixel  # noqa: E402


def emit(res, probs=(), nxt=(), out=None, met=None):
    print(json.dumps({"tool": "tiles", "result": res, "problems": list(probs), "next_actions": list(nxt), "outputs": out or {}, "metrics": met or {}}, indent=1))
    sys.exit(1 if res == "FAIL" else 0)


def prompt_for(spec, t):
    n = spec.get("tile", 16)
    return (f"Pixel art game tile texture: {t['prompt']} Draw ONE {n}x{n} pixel tile and repeat that exact same tile in a "
            f"4 by 4 grid that fills the whole square image edge to edge, so the 16 copies are identical and join seamlessly "
            f"(the pattern must wrap: its left edge continues its right edge and its top edge continues its bottom edge). "
            f"Big crisp square pixels, each art pixel exactly 16x16 screen pixels, no anti-aliasing, no blur, no gradients, "
            f"no grid lines, no gaps or borders between copies, no text. {t.get('style_override') or spec.get('style', '')}")


def cmd_gen(a):
    spec = json.load(open(a.spec)); os.makedirs(spec["raw"], exist_ok=True)
    done = []
    for t in spec["tiles"]:
        if a.only and t["name"] not in a.only:
            continue
        out = os.path.join(spec["raw"], t["name"] + ".png")
        if os.path.exists(out):
            done.append((t["name"], "exists")); continue
        cmd = [spec.get("logger", "tools/gen_logged.sh"), out, spec.get("quality", "medium"), "tile " + t["name"], prompt_for(spec, t),
               "--size", "1024x1024"] + sum([["--ref", r] for r in t.get("refs", spec.get("refs", []))], [])
        if a.dry:
            done.append((t["name"], "would call")); continue
        r = subprocess.run(cmd, capture_output=True, text=True)
        done.append((t["name"], (r.stdout or r.stderr).strip()[-160:]))
    emit("PASS", [], [f"python3 {sys.argv[0]} clean {a.spec}"], {}, {"tiles": done})


def _native(img_rgb):
    mask = np.ones(img_rgb.shape[:2], bool)
    g = pixel.detect_grid(img_rgb, mask)
    if not g:
        return None, None
    rgba = np.dstack([img_rgb, np.full(img_rgb.shape[:2], 255, np.uint8)])
    return pixel.downsample(rgba, mask, g["pitch"], g["off_x"], g["off_y"])[..., :3].astype(np.int32), g


def _period(nat, axis):
    """Repeat length along an axis (autocorrelation on native pixels); None if the texture does not repeat."""
    dim = nat.shape[axis]; base = np.abs(np.diff(nat, axis=axis)).sum(-1).mean() + 1e-6
    scores = []
    for p in range(4, dim // 2 + 1):
        a = nat.take(range(0, dim - p), axis=axis); b = nat.take(range(p, dim), axis=axis)
        scores.append((float(np.abs(a - b).sum(-1).mean()) / base, p))
    if not scores:
        return None
    best = min(scores)[0]
    for sc, p in scores:   # smallest period that is nearly as good as the best (avoid picking 2x / 3x the period)
        if sc <= best * 1.15 + 0.02:
            return p if sc < 0.6 else None
    return None


def _wrap_seam(t):
    t = t.astype(np.int32)
    inner = (np.abs(np.diff(t, axis=1)).sum(-1).mean() + np.abs(np.diff(t, axis=0)).sum(-1).mean()) / 2 + 1e-6
    return float(max(np.abs(t[:, 0] - t[:, -1]).sum(-1).mean(), np.abs(t[0] - t[-1]).sum(-1).mean()) / inner)


def recover_darkest(img_rgb, n):
    """Interior of a dark area (pits, voids): the 16x16 window with the lowest brightness that still wraps."""
    nat, g = _native(img_rgb)
    if nat is None:
        return None, {"error": "no pixel grid found"}
    H, W = nat.shape[:2]; best = None
    for oy in range(0, H - n + 1):
        for ox in range(0, W - n + 1):
            w = nat[oy:oy + n, ox:ox + n]; sc = float(w.mean()) + 6 * _wrap_seam(w)
            if best is None or sc < best[0]:
                best = (sc, ox, oy)
    _, ox, oy = best
    return nat[oy:oy + n, ox:ox + n].astype(np.uint8), {"pitch": round(g["pitch"], 2), "native": [W, H], "period": n, "pick": "darkest",
                                                         "phase": [ox, oy], "copies": 1, "agreement": 1.0}


def recover(img_rgb, n):
    """GPT image -> native pixels -> measure the real repeat on each axis -> a 16 or 32 square that wraps:
    exact repeats are averaged (majority colour per pixel over every copy); other textures use the window whose
    wrap seams are the least visible."""
    nat, g = _native(img_rgb)
    if nat is None:
        return None, {"error": "no pixel grid found"}
    H, W = nat.shape[:2]
    px, py = _period(nat, 1), _period(nat, 0)
    S = n if (px and py and n % px == 0 and n % py == 0) else 2 * n
    exact = bool(px and py and S % px == 0 and S % py == 0)
    if H < S or W < S:
        return None, {"error": f"native image {W}x{H} smaller than the tile {S}"}
    best = None
    for oy in range(0, min(S, H - S + 1)):
        for ox in range(0, min(S, W - S + 1)):
            sc = _wrap_seam(nat[oy:oy + S, ox:ox + S])
            if best is None or sc < best[0]:
                best = (sc, ox, oy)
    sc, ox, oy = best
    m = {"pitch": round(g["pitch"], 2), "native": [W, H], "period": S, "repeat": [px, py], "exact": exact, "phase": [ox, oy]}
    if exact:
        ny, nx = (H - oy) // S, (W - ox) // S
        blocks = nat[oy:oy + ny * S, ox:ox + nx * S].reshape(ny, S, nx, S, 3).transpose(0, 2, 1, 3, 4).reshape(-1, S, S, 3)
        codes = (blocks[..., 0] >> 3) << 10 | (blocks[..., 1] >> 3) << 5 | (blocks[..., 2] >> 3)
        tile = np.zeros((S, S, 3), np.uint8); agree = []
        for y in range(S):
            for x in range(S):
                vals, cnt = np.unique(codes[:, y, x], return_counts=True)
                top = vals[cnt.argmax()]; agree.append(cnt.max() / codes.shape[0])
                tile[y, x] = np.median(blocks[:, y, x][codes[:, y, x] == top], axis=0)
        m.update(copies=int(blocks.shape[0]), agreement=round(float(np.mean(agree)), 2))
    else:
        tile = nat[oy:oy + S, ox:ox + S].astype(np.uint8)
        m.update(copies=1, agreement=1.0)
    return tile, m


def seam_score(tile):
    """Mean colour jump across the wrap seams vs inside the tile (1.0 = seams look like the interior)."""
    t = tile.astype(np.int32)
    inner_x = np.abs(np.diff(t, axis=1)).sum(-1).mean(); inner_y = np.abs(np.diff(t, axis=0)).sum(-1).mean()
    seam_x = np.abs(t[:, 0] - t[:, -1]).sum(-1).mean(); seam_y = np.abs(t[0] - t[-1]).sum(-1).mean()
    inner = (inner_x + inner_y) / 2 + 1e-6
    return round(float(max(seam_x, seam_y) / inner), 2)


def cmd_clean(a):
    spec = json.load(open(a.spec)); n = spec.get("tile", 16); os.makedirs(spec["out"], exist_ok=True)
    pal = pixel.load_palette(spec["palette"])
    if spec.get("only_ramps"):
        pal = [c for c in pal if any(c[1].startswith(r) for r in spec["only_ramps"])] or pal
    probs, met = [], {}
    for t in spec["tiles"]:
        if a.only and t["name"] not in a.only:
            continue
        src = os.path.join(spec["raw"], t["name"] + ".png")
        if not os.path.exists(src):
            probs.append({"level": "WARN", "check": "RAW", "where": t["name"], "detail": "not drawn yet", "hint": "tiles.py gen"}); continue
        img = np.array(Image.open(src).convert("RGB"))
        tile, m = recover_darkest(img, n) if t.get("pick") == "darkest" else recover(img, n)
        if tile is None:
            probs.append({"level": "FAIL", "check": "GRID", "where": t["name"], "detail": m["error"], "hint": "redraw"}); continue
        k = tile.shape[0]
        rgba = np.dstack([tile, np.full((k, k), 255, np.uint8)])
        tp = pal
        if t.get("ramps"):   # per-tile palette subset (e.g. concrete: night/brick/tan only)
            tp = [c for c in pixel.load_palette(spec["palette"]) if c[1] in t["ramps"]] or pal
        snapped, _ = pixel.snap_palette(rgba, tp)
        if spec.get("orphans", True) and not t.get("keep_noise"):
            snapped, _ = pixel.clean_orphans(snapped, passes=spec.get("orphan_passes", 1))
        if t.get("transparent_key"):   # e.g. overlay tiles: a key colour becomes alpha 0
            k = pixel.hex2rgb(t["transparent_key"]); snapped[(np.abs(tile.astype(int) - k).sum(-1) < 60)] = 0
        Image.fromarray(snapped.astype(np.uint8)).save(os.path.join(spec["out"], t["name"] + ".png"))
        m["seam"] = seam_score(snapped[..., :3]); m["colours"] = int(len(np.unique(snapped.reshape(-1, 4), axis=0)))
        if m["agreement"] < 0.6:
            probs.append({"level": "FAIL", "check": "COPIES", "where": t["name"], "detail": f"copies disagree ({m['agreement']})", "hint": "GPT did not repeat one tile: redraw"})
        if m["seam"] > 2.2 and not t.get("seam_ok"):
            probs.append({"level": "FAIL", "check": "SEAM", "where": t["name"], "detail": f"seam {m['seam']}x the interior contrast", "hint": "redraw; the pattern does not wrap"})
        # preview: 4x4 tiled at x6
        prev = Image.fromarray(np.tile(snapped.astype(np.uint8), (4, 4, 1))).resize((k * 4 * 6, k * 4 * 6), Image.NEAREST)
        prev.save(os.path.join(spec["out"], t["name"] + "_preview.png"))
        met[t["name"]] = m
    res = "FAIL" if any(p["level"] == "FAIL" for p in probs) else ("WARN" if probs else "PASS")
    emit(res, probs, ["look at the *_preview.png files", f"python3 {sys.argv[0]} sheet {a.spec}"], {"dir": spec["out"]}, met)


def cmd_sheet(a):
    spec = json.load(open(a.spec)); n = spec.get("tile", 16); sh = spec["sheet"]
    cols, rows = sh.get("columns", 8), sh.get("rows", 8)
    img = np.zeros((rows * n, cols * n, 4), np.uint8)
    missing = []
    for t in spec["tiles"]:
        p = os.path.join(spec["out"], t["name"] + ".png")
        if not os.path.exists(p):
            missing.append(t["name"]); continue
        tile = np.array(Image.open(p).convert("RGBA"))
        ids = t.get("ids") or [t["id"]]
        k = tile.shape[0] // n   # 1 = single tile, 2 = 32x32 pattern -> 4 ids (tl, tr, bl, br)
        for q, i in enumerate(ids):
            qx, qy = (q % 2, q // 2) if k == 2 else (0, 0)
            img[(i // cols) * n:(i // cols + 1) * n, (i % cols) * n:(i % cols + 1) * n] = tile[qy * n:(qy + 1) * n, qx * n:(qx + 1) * n]
    os.makedirs(os.path.dirname(sh["image"]), exist_ok=True)
    Image.fromarray(img).save(sh["image"])
    out = {"image": sh["image"]}
    if sh.get("normal"):
        nm = pixel.normal_map(img, strength=sh.get("normal_strength", 0.6))
        npth = os.path.splitext(sh["image"])[0] + "_n.png"; Image.fromarray(nm).save(npth); out["normal"] = npth
    emit("WARN" if missing else "PASS", [{"level": "WARN", "check": "MISSING", "detail": ", ".join(missing), "hint": "draw them"}] if missing else [],
         [], out, {"tiles": len(spec["tiles"]) - len(missing)})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("gen", cmd_gen), ("clean", cmd_clean), ("sheet", cmd_sheet)):
        s = sp.add_parser(name); s.add_argument("spec"); s.add_argument("--only", nargs="*"); s.add_argument("--dry", action="store_true"); s.set_defaults(fn=fn)
    a = ap.parse_args(); a.fn(a)


if __name__ == "__main__":
    main()
