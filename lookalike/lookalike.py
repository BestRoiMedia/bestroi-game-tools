#!/usr/bin/env python3
"""lookalike: Mitch's "Full-room visual identity" rule as a checker (AI-facing, JSON verdict on stdout).

Rule (Games/CLAUDE.md, 2026-11-04): no two levels may have similar overall looks. A different file or hash is not
proof. Rooms must differ in architectural silhouette, composition, dominant focal feature, material/vegetation
arrangement and foreground route shape. Review rooms as full native gameplay scenes at the same scale.

Commands (run with _tools/.venv/bin/python):
  lookalike.py compare IMG_OR_DIR... --out OUT [--rooms-dir DIR] [--top 12]   any set of full-room renders
  lookalike.py grimwood GAME_DIR --out OUT [--source auto|native|composite] [--native-dir DIR ...] [--rooms r01_foyer,...]
  lookalike.py composite GAME_DIR ROOM_ID --out PNG     Grimwood adapter: painting + tiles + doors + hazards
  lookalike.py doctor | selftest

Per-pair axes (each 0 = clearly different .. 1 = same scene), from calibrated raw measures:
  semantic   DINOv2-base global embedding (CLS + mean patch) cosine
  structure  silhouette/composition: edge-orientation grid, edge-density layout, luminance layout,
             DINO patch grid at matching positions (max over mirrored B: a mirrored room is still a lookalike)
  palette    Lab k-means palette transport + Lab histogram intersection
  focal      spectral-residual saliency layout + peak position
  route      tile-grid geometry (aspect, interior solids, standable surfaces, door positions); only when tile data
             exists (Grimwood adapter, or --rooms-dir with <stem>.json containing "tiles")
combined = weighted mean of available axes (semantic .30, structure .30, route .20, focal .10, palette .10).
Recolouring must not rescue a pair, so palette has a small weight and SAME_SCENE fires on semantic+structure alone.

Verdicts: LOOKALIKE (FAIL) combined >= fail_at; SAME_SCENE (FAIL) dino cos>=.85 and structure raw>=.80, or dino cos>=.93;
NEAR_LOOKALIKE (WARN) combined >= warn_at; SET_OUTLIER (WARN) z >= 3 among >= 10 rooms and combined >= .8*warn_at.
Native screenshots: HUD/letterbox found as pixels identical across most screenshots of the same size, masked from
every measure and inpainted for DINO. Mixed sources (screenshot vs composite) are flagged MIXED_SOURCE.
Eyes: OUT/grid.png (all rooms, same px per tile), OUT/pairs.png (ranked top pairs), OUT/pair_NN_A__B.png.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from vision import embed as V  # noqa: E402

ANALYSIS_W = 768
WEIGHTS = {"semantic": .30, "structure": .30, "route": .20, "focal": .10, "palette": .10}
# raw -> [0,1] anchors (lo = typical clearly-different room pair, hi = same scene re-rendered).
# Calibrated 2026-11-08 on Grimwood native screenshots (pre-redesign set with Mitch-reported lookalikes and
# the current set) plus procedural/real recolour, crop and mirror variants; see README "Calibration".
ANCHORS = {
    "semantic": (0.60, 0.95),
    "structure": (0.30, 0.90),
    "palette": (0.45, 0.95),
    "focal": (0.70, 0.95),
    "route": (0.55, 0.95),
}
FAIL_AT = 0.60
WARN_AT = 0.48
SAME_SCENE = (0.85, 0.80)
SAME_SCENE_DINO = 0.93   # global DINO this close = same painting/scene even after crop + recolour
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".svg"}


def emit(obj, code=None):
    print(json.dumps(obj, indent=1, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    if code is None:
        code = {"PASS": 0, "WARN": 0, "FAIL": 1}.get(obj.get("result"), 2)
    sys.exit(code)


def bad_input(detail, fix):
    emit({"result": "FAIL", "problems": [{"code": "BAD_INPUT", "where": "argv", "detail": detail, "fix": fix}],
          "next_actions": []}, 2)


# ------------------------------------------------------------------ rooms
@dataclass
class Room:
    id: str
    path: str = ""
    source: str = "file"          # native | composite | file
    img: Image.Image = None       # analysis image (content crop, overlay inpainted)
    weight: np.ndarray = None     # 1 = room pixels, 0 = HUD/overlay
    tiles: list = None
    entry: dict = None
    exit: dict = None
    hazards: list = field(default_factory=list)
    display: Image.Image = None   # for eyes
    notes: list = field(default_factory=list)
    dark: bool = False


def _load_analysis(path):
    im = V.load_rgb(path, 2048)
    h = round(im.height * ANALYSIS_W / im.width)
    return im.resize((ANALYSIS_W, h), Image.LANCZOS)


def overlay_masks(imgs):
    """Consensus overlay mask per same-size group: pixels near the per-pixel median in >= 55% of images
    (HUD, buttons, letterbox). Returns list of weight maps (1 = keep)."""
    import cv2
    out = [np.ones((im.height, im.width), np.float32) for im in imgs]
    groups = {}
    for i, im in enumerate(imgs):
        groups.setdefault(im.size, []).append(i)
    info = []
    for size, idx in groups.items():
        if len(idx) < 4:
            continue
        stack = np.stack([np.asarray(imgs[i], np.int16) for i in idx])
        med = np.median(stack, axis=0)
        same = (np.abs(stack - med).mean(-1) < 10).mean(0) >= 0.55
        same = cv2.morphologyEx(same.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        same = cv2.dilate(same, np.ones((7, 7), np.uint8))
        for i in idx:
            out[i] = 1.0 - same.astype(np.float32)
        info.append({"size": list(size), "images": len(idx), "overlay_fraction": round(float(same.mean()), 3)})
    return out, info


def content_crop(img, w):
    """Crop away columns/rows that are mostly overlay (letterbox, HUD gutters)."""
    colf = w.mean(0)
    rowf = w.mean(1)
    cols = np.where(colf > 0.25)[0]
    rows = np.where(rowf > 0.25)[0]
    if len(cols) < 10 or len(rows) < 10:
        return img, w
    x0, x1, y0, y1 = cols[0], cols[-1] + 1, rows[0], rows[-1] + 1
    return img.crop((x0, y0, x1, y1)), w[y0:y1, x0:x1]


def inpaint(img, w):
    import cv2
    if w.min() > 0.5:
        return img
    a = np.asarray(img)[:, :, ::-1].copy()
    m = (w < 0.5).astype(np.uint8) * 255
    r = cv2.inpaint(a, m, 5, cv2.INPAINT_TELEA)
    return Image.fromarray(r[:, :, ::-1].copy())


def prepare(rooms):
    """Fill room.img/weight from room.path (or room.img) and mask shared overlays."""
    raws = []
    for r in rooms:
        raws.append(r.img if r.img is not None else _load_analysis(r.path))
    # overlay consensus only among native/file screenshots (composites have no HUD)
    cand = [i for i, r in enumerate(rooms) if r.source != "composite"]
    masks, info = overlay_masks([raws[i] for i in cand])
    W = [np.ones((im.height, im.width), np.float32) for im in raws]
    for k, i in enumerate(cand):
        W[i] = masks[k]
    for r, im, w in zip(rooms, raws, W):
        if r.display is None:
            r.display = im
        im2, w2 = content_crop(im, w)
        if w2.min() < 0.5:
            r.notes.append(f"overlay masked {round(float(1 - w2.mean()), 3)} of crop")
        r.img = inpaint(im2, w2)
        r.dark = float(np.asarray(r.img.convert("L"), np.float32).mean()) < 30
        r.weight = w2
        r.display_crop = im2
    return info


# ------------------------------------------------------------------ features
def features(rooms):
    imgs = [r.img for r in rooms]
    dv, dp = V.dino(imgs, size="base", patches=True)
    mir = [im.transpose(Image.FLIP_LEFT_RIGHT) for im in imgs]
    _, dpm = V.dino(mir, size="base", patches=True)
    F = []
    for i, r in enumerate(rooms):
        w = r.weight
        wm = w[:, ::-1]
        im, imm = r.img, mir[i]
        f = {
            "dino": dv[i], "patch": dp[i], "patch_m": dpm[i],
            "eoh": V.edge_orient_hist(im, weight=w), "eoh_m": V.edge_orient_hist(imm, weight=wm),
            "edens": V.edge_density_map(im, weight=w), "edens_m": V.edge_density_map(imm, weight=wm),
            "lum": V.lum_layout(im), "lum_m": V.lum_layout(imm),
            "hist": V.lab_hist(im, weight=w), "pal": V.palette(im, weight=w),
            "sal": V.saliency(im, weight=w), "sal_m": V.saliency(imm, weight=wm),
            "route": route_desc(r) if r.tiles else None,
        }
        F.append(f)
    return F


def route_desc(r):
    t = r.tiles
    H, W = len(t), max(len(row) for row in t)
    solid = np.zeros((H, W), np.float32)
    plat = np.zeros((H, W), np.float32)
    for y, row in enumerate(t):
        for x, c in enumerate(row):
            if c == "#":
                solid[y, x] = 1
            elif c in "=-":
                plat[y, x] = 1
    occ = np.maximum(solid, plat)
    stand = np.zeros_like(occ)
    stand[:-1] = (occ[1:] > 0) & (occ[:-1] == 0)
    inner = solid.copy()
    if H > 2 and W > 2:
        inner = inner[1:-1, 1:-1]
        stand = stand[1:-1, 1:-1]
    import cv2
    def norm(a, n=24):
        g = cv2.resize(a, (n, n), interpolation=cv2.INTER_AREA)
        return cv2.GaussianBlur(g, (0, 0), 1.0)
    def pos(p):
        if not p:
            return None
        return np.array([(p.get("col", 0) + .5) / W, (p.get("row", 0) + .5) / H])
    return {"aspect": W / H, "inner": norm(inner), "stand": norm(stand), "entry": pos(r.entry), "exit": pos(r.exit),
            "size": (W, H)}


def _map(v, axis):
    lo, hi = ANCHORS[axis]
    return float(np.clip((v - lo) / (hi - lo), 0, 1))


def _patch_sim(a, b):
    return float((a * b).sum(-1).mean())


def pair_raw(fa, fb):
    raw = {}
    raw["dino_cos"] = V.cos(fa["dino"], fb["dino"])
    best = None
    for m in ("", "_m"):
        pb = fb["patch" + m]
        s = {
            "eoh": V.cos(fa["eoh"], fb["eoh" + m]),
            "edens": V.corr(fa["edens"], fb["edens" + m]),
            "lum": V.corr(fa["lum"], fb["lum" + m]),
            "patch": _patch_sim(fa["patch"], pb),
        }
        # patch grid similarity lives in ~[0.2, 0.8]; rescale to a correlation-like range before averaging
        s["patch_n"] = (s["patch"] - 0.25) / 0.5
        val = 0.25 * s["eoh"] + 0.25 * s["edens"] + 0.2 * s["lum"] + 0.3 * s["patch_n"]
        if best is None or val > best[0]:
            best = (val, m, s)
    raw["structure"] = best[0]
    raw["structure_mirrored"] = best[1] == "_m"
    raw.update({f"st_{k}": v for k, v in best[2].items()})
    raw["palette_transport"] = V.palette_similarity(fa["pal"], fb["pal"])
    raw["hist_inter"] = float(np.minimum(fa["hist"], fb["hist"]).sum())
    raw["palette"] = 0.6 * raw["palette_transport"] + 0.4 * raw["hist_inter"]
    sm = fb["sal_m"] if raw["structure_mirrored"] else fb["sal"]
    l1 = float(np.abs(fa["sal"] - sm).sum())
    pa = np.unravel_index(np.argmax(fa["sal"]), fa["sal"].shape)
    pb = np.unravel_index(np.argmax(sm), sm.shape)
    dist = math.hypot((pa[0] - pb[0]) / fa["sal"].shape[0], (pa[1] - pb[1]) / fa["sal"].shape[1])
    raw["focal"] = 0.6 * (1 - 0.5 * l1) + 0.4 * (1 - min(1.0, dist / 0.7))
    ra, rb = fa["route"], fb["route"]
    if ra is not None and rb is not None:
        asp = math.exp(-1.5 * abs(math.log(ra["aspect"] / rb["aspect"])))
        inner = max(V.corr(ra["inner"], rb["inner"]), V.corr(ra["inner"], rb["inner"][:, ::-1]))
        stand = max(V.corr(ra["stand"], rb["stand"]), V.corr(ra["stand"], rb["stand"][:, ::-1]))
        doors = []
        for k in ("entry", "exit"):
            if ra[k] is not None and rb[k] is not None:
                doors.append(1 - min(1.0, float(np.linalg.norm(ra[k] - rb[k])) / 0.6))
        dsim = float(np.mean(doors)) if doors else 0.5
        raw["route"] = 0.3 * asp + 0.3 * max(inner, 0) + 0.25 * max(stand, 0) + 0.15 * dsim
        raw.update(route_aspect=asp, route_inner=inner, route_stand=stand, route_doors=dsim)
    else:
        raw["route"] = None
    return raw


def pair_scores(raw):
    ax = {
        "semantic": _map(raw["dino_cos"], "semantic"),
        "structure": _map(raw["structure"], "structure"),
        "palette": _map(raw["palette"], "palette"),
        "focal": _map(raw["focal"], "focal"),
    }
    if raw["route"] is not None:
        ax["route"] = _map(raw["route"], "route")
    wsum = sum(WEIGHTS[k] for k in ax)
    comb = sum(WEIGHTS[k] * v for k, v in ax.items()) / wsum
    return {k: round(v, 3) for k, v in ax.items()}, round(comb, 3)


def evaluate(rooms, top=12):
    F = features(rooms)
    pairs = []
    for i, j in itertools.combinations(range(len(rooms)), 2):
        raw = pair_raw(F[i], F[j])
        ax, comb = pair_scores(raw)
        pairs.append({"a": rooms[i].id, "b": rooms[j].id, "i": i, "j": j, "combined": comb, "axes": ax,
                      "raw": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in raw.items()}})
    combs = np.array([p["combined"] for p in pairs]) if pairs else np.zeros(1)
    mu, sd = float(combs.mean()), float(combs.std() + 1e-6)
    problems = []
    for p in pairs:
        p["z"] = round((p["combined"] - mu) / sd, 2)
        a, b = rooms[p["i"]], rooms[p["j"]]
        mixed = a.source != b.source
        verdict, code = "PASS", None
        if (p["raw"]["dino_cos"] >= SAME_SCENE[0] and p["raw"]["structure"] >= SAME_SCENE[1]) or \
                p["raw"]["dino_cos"] >= SAME_SCENE_DINO:
            verdict, code = "FAIL", "SAME_SCENE"
        elif p["combined"] >= FAIL_AT:
            verdict, code = "FAIL", "LOOKALIKE"
        elif p["combined"] >= WARN_AT:
            verdict, code = "WARN", "NEAR_LOOKALIKE"
        elif len(rooms) >= 10 and p["z"] >= 3.0 and p["combined"] >= 0.8 * WARN_AT:
            verdict, code = "WARN", "SET_OUTLIER"
        p["verdict"] = verdict
        if code:
            hi = sorted(p["axes"].items(), key=lambda kv: -kv[1])[:3]
            detail = (f"combined {p['combined']} (z {p['z']}); closest axes: "
                      + ", ".join(f"{k} {v}" for k, v in hi))
            if p["raw"].get("structure_mirrored"):
                detail += "; structure matches when mirrored"
            if a.dark and b.dark:
                detail += "; both rooms render mostly dark (lantern rooms): darkness itself makes them alike; " \
                          "also compare lit composites (--source composite)"
            if mixed:
                detail += f"; MIXED_SOURCE {a.source}/{b.source}: compare like with like before acting"
            problems.append({"code": code, "where": f"{p['a']} vs {p['b']}", "detail": detail,
                             "fix": fix_hint(p)})
    pairs.sort(key=lambda p: -p["combined"])
    return pairs, problems, {"mean": round(mu, 3), "sd": round(sd, 3)}


def fix_hint(p):
    ax = p["axes"]
    tips = []
    if ax.get("structure", 0) >= .6:
        tips.append("change the architectural silhouette/composition (different big shapes, not props)")
    if ax.get("semantic", 0) >= .6:
        tips.append("give one room a different dominant focal feature and material/vegetation arrangement")
    if ax.get("route", 0) >= .6:
        tips.append("reshape the foreground route (aspect, platform heights, door placement)")
    if ax.get("focal", 0) >= .7:
        tips.append("move the focal point to a different part of the frame")
    if not tips:
        tips.append("review both rooms side by side in pair sheet; redesign one if they could be mistaken")
    return "Redesign one of the pair: " + "; ".join(tips) + ". Recolouring/cropping/moving props does not count."


# ------------------------------------------------------------------ eyes
def _font(sz):
    for f in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc",
              "/Library/Fonts/Arial.ttf"):
        if os.path.exists(f):
            try:
                return ImageFont.truetype(f, sz)
            except Exception:
                pass
    return ImageFont.load_default()


def _room_px_width(r, k):
    """same scale: k px per tile when tiles known, else assume a 20-tile-wide one-screen room."""
    if r.tiles:
        return max(len(row) for row in r.tiles) * k
    return 20 * k


def grid_sheet(rooms, out, k=14, max_w=3600):
    f = _font(14)
    items = []
    for r in rooms:
        im = r.display_crop
        w = _room_px_width(r, k)
        h = max(1, round(im.height * w / im.width))
        items.append((r, im.resize((w, h), Image.LANCZOS)))
    # shelf packing in given order
    x = y = 0
    rowh = 0
    pos = []
    for r, im in items:
        cw, ch = im.width + 8, im.height + 22
        if x + cw > max_w and x > 0:
            x, y, rowh = 0, y + rowh, 0
        pos.append((x, y))
        x += cw
        rowh = max(rowh, ch)
    H = y + rowh + 30
    W = max(max_w, max(p[0] + it[1].width + 8 for p, it in zip(pos, items)))
    sheet = Image.new("RGB", (W, H), (18, 20, 24))
    d = ImageDraw.Draw(sheet)
    d.text((6, H - 22), f"All rooms, same scale ({k}px per tile; untiled images assumed 20 tiles wide)",
           fill=(200, 200, 200), font=f)
    for (px, py), (r, im) in zip(pos, items):
        d.text((px + 2, py + 2), f"{r.id} [{r.source}]", fill=(235, 235, 235), font=f)
        sheet.paste(im, (px, py + 20))
    sheet.save(out)
    return out


def pair_sheet(rooms, p, out, w=900):
    a, b = rooms[p["i"]], rooms[p["j"]]
    f, fs = _font(22), _font(17)
    ia = a.display_crop.resize((w, round(a.display_crop.height * w / a.display_crop.width)), Image.LANCZOS)
    ib = b.display_crop.resize((w, round(b.display_crop.height * w / b.display_crop.width)), Image.LANCZOS)
    H = max(ia.height, ib.height) + 120
    sheet = Image.new("RGB", (2 * w + 30, H), (18, 20, 24))
    d = ImageDraw.Draw(sheet)
    col = {"FAIL": (235, 80, 70), "WARN": (240, 190, 60), "PASS": (120, 200, 120)}[p["verdict"]]
    d.text((10, 8), f"{p['verdict']}  combined {p['combined']}  z {p['z']}", fill=col, font=f)
    d.text((10, 36), "   ".join(f"{k} {v}" for k, v in p["axes"].items())
           + ("   (structure matched mirrored)" if p["raw"].get("structure_mirrored") else ""),
           fill=(220, 220, 220), font=fs)
    d.text((10, 64), f"{a.id} [{a.source}]", fill=(235, 235, 235), font=fs)
    d.text((w + 30, 64), f"{b.id} [{b.source}]", fill=(235, 235, 235), font=fs)
    sheet.paste(ia, (10, 90))
    sheet.paste(ib, (w + 20, 90))
    sheet.save(out)
    return out


def ranked_sheet(rooms, pairs, out, n=12, w=420):
    f = _font(15)
    rows = []
    for p in pairs[:n]:
        a, b = rooms[p["i"]], rooms[p["j"]]
        ia = a.display_crop.resize((w, round(a.display_crop.height * w / a.display_crop.width)), Image.LANCZOS)
        ib = b.display_crop.resize((w, round(b.display_crop.height * w / b.display_crop.width)), Image.LANCZOS)
        rows.append((p, ia, ib))
    if not rows:
        Image.new("RGB", (400, 60), (18, 20, 24)).save(out)
        return out
    rh = [max(ia.height, ib.height) + 26 for _, ia, ib in rows]
    sheet = Image.new("RGB", (2 * w + 360, sum(rh) + 10), (18, 20, 24))
    d = ImageDraw.Draw(sheet)
    y = 5
    for k, ((p, ia, ib), h) in enumerate(zip(rows, rh)):
        col = {"FAIL": (235, 80, 70), "WARN": (240, 190, 60), "PASS": (150, 200, 150)}[p["verdict"]]
        d.text((5, y), f"#{k + 1} {p['a']}  vs  {p['b']}", fill=(230, 230, 230), font=f)
        sheet.paste(ia, (5, y + 22))
        sheet.paste(ib, (w + 15, y + 22))
        tx = 2 * w + 30
        d.text((tx, y + 24), f"{p['verdict']} combined {p['combined']} z {p['z']}", fill=col, font=f)
        for m, (kk, v) in enumerate(p["axes"].items()):
            d.text((tx, y + 46 + 18 * m), f"{kk:<10} {v:.2f}", fill=(210, 210, 210), font=f)
            d.rectangle([tx + 120, y + 50 + 18 * m, tx + 120 + int(180 * v), y + 60 + 18 * m], fill=col)
        y += h
    sheet.save(out)
    return out


def run_set(rooms, out, top=12, extra=None, source_info=None):
    t0 = time.time()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if len(rooms) < 2:
        bad_input("need at least 2 rooms", "pass more images / rooms")
    ov = prepare(rooms)
    pairs, problems, stats = evaluate(rooms, top)
    eyes = {"grid": str(grid_sheet(rooms, out / "grid.png")),
            "pairs": str(ranked_sheet(rooms, pairs, out / "pairs.png", n=top))}
    pair_pngs = []
    for k, p in enumerate(pairs[:min(top, 6)]):
        pair_pngs.append(str(pair_sheet(rooms, p, out / f"pair_{k + 1:02d}_{p['a']}__{p['b']}.png")))
    eyes["pair_sheets"] = pair_pngs
    res = "FAIL" if any(p["verdict"] == "FAIL" for p in pairs) else (
        "WARN" if any(p["verdict"] == "WARN" for p in pairs) else "PASS")
    slim = [{k: v for k, v in p.items() if k not in ("i", "j")} for p in pairs]
    (out / "pairs.json").write_text(json.dumps(slim, indent=1))
    nxt = [f"Read {eyes['pairs']} and each pair sheet; confirm the flagged pairs by eye (tool ranks, you judge)"]
    if res != "PASS":
        nxt.append("For each FAIL pair, redesign ONE room (architecture, focal feature, route), then rerun")
    nxt.append(f"Read {eyes['grid']} to review all rooms side by side at the same scale")
    obj = {"result": res, "problems": problems, "next_actions": nxt, "rooms": len(rooms),
           "pairs_scored": len(pairs), "set_stats": stats, "thresholds": {"fail": FAIL_AT, "warn": WARN_AT,
           "same_scene": {"dino_cos": SAME_SCENE[0], "structure_raw": SAME_SCENE[1],
                                                       "or_dino_cos": SAME_SCENE_DINO}},
           "top_pairs": [{k: p[k] for k in ("a", "b", "verdict", "combined", "z", "axes")} for p in pairs[:top]],
           "room_sources": {r.id: {"source": r.source, "path": r.path, "notes": r.notes} for r in rooms},
           "overlay_masks": ov, "eyes": eyes, "pairs_json": str(out / "pairs.json"),
           "seconds": round(time.time() - t0, 1)}
    if source_info:
        obj["sources"] = source_info
    if extra:
        obj.update(extra)
    return obj


# ------------------------------------------------------------------ generic compare
def collect_images(args):
    files = []
    for a in args:
        p = Path(a)
        if p.is_dir():
            files += sorted(q for q in p.iterdir() if q.suffix.lower() in IMG_EXT)
        elif p.suffix.lower() in IMG_EXT and p.exists():
            files.append(p)
        else:
            bad_input(f"not an image or dir: {a}", "pass PNG/JPG/WEBP/SVG files or directories")
    return files


def cmd_compare(ns):
    files = collect_images(ns.inputs)
    rooms = []
    for f in files:
        r = Room(id=f.stem, path=str(f), source="file")
        if ns.rooms_dir:
            j = Path(ns.rooms_dir) / f"{f.stem}.json"
            if j.exists():
                d = json.loads(j.read_text())
                r.tiles, r.entry, r.exit = d.get("tiles"), d.get("entry"), d.get("exit")
        rooms.append(r)
    emit(run_set(rooms, ns.out, ns.top))


# ------------------------------------------------------------------ Grimwood adapter
class Grimwood:
    def __init__(self, game):
        self.game = Path(game)
        self.rt = self.game / "art" / "runtime"
        self.index = json.loads((self.rt / "index.json").read_text())
        self.rooms_dir = self.game / "data" / "rooms"

    def room_ids(self):
        idx = json.loads((self.rooms_dir / "index.json").read_text())
        return idx["rooms"] if isinstance(idx, dict) else idx

    def room(self, rid):
        return json.loads((self.rooms_dir / f"{rid}.json").read_text())

    def _atlas_for(self, rid):
        cands = []
        rt = self.index.get("room_tiles", {}).get(rid)
        if rt:
            cands.append(self.rt / rt)
        for sub in ("antler_terrain", "nursery_terrain"):
            d = self.rt / sub / rid
            if d.is_dir():
                cands += sorted(d.glob("*.atlas.json"))
        for c in cands:
            if c.exists():
                return c
        return None

    def _sprite(self, atlas_path, names):
        a = json.loads(atlas_path.read_text())
        pages = a["variants"]["phone"]["pages"]
        for n in names:
            s = a["sprites"].get(n)
            if s:
                pg, x, y, w, h = s["rect"]["phone"]
                im = Image.open(atlas_path.parent / pages[pg]).convert("RGBA").crop((x, y, x + w, y + h))
                return im
        return None

    def composite(self, rid, tile_px=48):
        d = self.room(rid)
        tiles = d["tiles"]
        H, W = len(tiles), max(len(r) for r in tiles)
        T = 96
        canvas = Image.new("RGB", (W * T, H * T), (10, 12, 16))
        stage = self.rt / "stage_bg" / rid / "stage.json"
        bgname = self.index.get("room_backgrounds", {}).get(rid)
        notes = []
        if stage.exists():
            s = json.loads(stage.read_text())
            cw, ch = s["canvas"]
            sx, sy = W * T / cw, H * T / ch
            for p in s["panels"]:
                x, y, w, h = p["rect"]
                im = Image.open(stage.parent / p["image"]["phone"]).convert("RGB")
                im = im.resize((max(1, round(w * sx)), max(1, round(h * sy))), Image.LANCZOS)
                canvas.paste(im, (round(x * sx), round(y * sy)))
            notes.append("stage_bg panels")
        else:
            bgname = bgname or self.index.get("fallback_background")
            bj = self.rt / "bg" / bgname / f"{bgname}.bg.json"
            if bj.exists():
                b = json.loads(bj.read_text())
                cw, ch = b["canvas"]
                layer_canvas = Image.new("RGB", (cw, ch), b.get("background", "#000000"))
                for L in sorted(b["layers"], key=lambda l: l.get("draw_index", 0)):
                    if "image" not in L or "art_rect" not in L:
                        continue
                    x, y, w, h = L["art_rect"]
                    im = Image.open(bj.parent / L["image"]["phone"]).convert("RGBA")
                    im = im.resize((max(1, round(w)), max(1, round(h))), Image.LANCZOS)
                    layer_canvas.paste(im, (round(x), round(y)), im)
                canvas.paste(layer_canvas.resize((W * T, H * T), Image.LANCZOS), (0, 0))
                notes.append(f"bg {bgname}")
            else:
                notes.append("no background found")
        atlas = self._atlas_for(rid)
        stone = top = None
        if atlas:
            stone = self._sprite(atlas, ["tile.stone_000", "tile.stone"])
            top = self._sprite(atlas, ["tile.top_000", "tile.top"])
        dr = ImageDraw.Draw(canvas, "RGBA")
        if stone is not None:
            stone = stone.resize((T, T), Image.LANCZOS)
        if top is not None:
            top = top.resize((T, max(8, round(top.height * T / top.width))), Image.LANCZOS)
        for y, row in enumerate(tiles):
            for x, c in enumerate(row):
                if c == "#":
                    if stone is not None:
                        canvas.paste(stone, (x * T, y * T), stone)
                    else:
                        dr.rectangle([x * T, y * T, x * T + T - 1, y * T + T - 1], fill=(70, 66, 74, 255),
                                     outline=(30, 28, 32, 255))
                    if y > 0 and x < len(tiles[y - 1]) and tiles[y - 1][x] != "#" and top is not None:
                        canvas.paste(top, (x * T, y * T - top.height // 3), top)
                elif c in "=-":
                    if top is not None:
                        canvas.paste(top, (x * T, y * T), top)
                    else:
                        dr.rectangle([x * T, y * T, x * T + T - 1, y * T + T // 4], fill=(120, 90, 60, 255))
        for k, colr in (("entry", (90, 160, 255, 255)), ("exit", (255, 150, 40, 255))):
            p = d.get(k)
            if p:
                x, y = p["col"] * T, p["row"] * T
                dr.rounded_rectangle([x + 14, y - T + 10, x + T - 14, y + T - 2], radius=30, fill=colr,
                                     outline=(40, 30, 20, 255), width=6)
        for hz in d.get("hazards", []):
            if "x" not in hz or "y" not in hz:
                continue
            x, y = hz["x"] * T, hz["y"] * T
            w = hz.get("w", 1) * T
            t = hz.get("type", "")
            if t == "key":
                dr.ellipse([x - 22, y - 22, x + 22, y + 22], fill=(250, 220, 60, 255))
            elif t == "spikes":
                for q in range(max(1, int(w // 32))):
                    dr.polygon([(x + q * 32, y), (x + q * 32 + 16, y - 34), (x + q * 32 + 32, y)],
                               fill=(235, 60, 110, 255))
            else:
                dr.rectangle([x, y - 20, x + w, y], fill=(200, 80, 200, 160))
        notes.append("tiles " + (atlas.parent.name if atlas else "flat blocks"))
        out = canvas.resize((W * tile_px, H * tile_px), Image.LANCZOS)
        return out, d, notes

    def native_dirs(self):
        """Newest full-screen native screenshot dirs first (mtime), searched under review/ and ../Builds."""
        dirs = []
        for root in (self.game / "review", self.game.parent / "Builds"):
            if not root.exists():
                continue
            for dp, dn, fn in os.walk(root):
                dn[:] = [x for x in dn if not x.endswith(".app") and x not in ("runtime", "overlay", "stage_bg")]
                pngs = [f for f in fn if f.endswith(".png")]
                if len(pngs) >= 6:
                    dirs.append(Path(dp))
        return dirs

    def _hits(self, d, rid):
        for name in (f"{rid}.png", f"{rid}-entry.png"):
            p = Path(d) / name
            if p.exists():
                try:
                    w, h = Image.open(p).size
                except Exception:
                    continue
                if w >= 1200 and 1.6 < w / h < 2.4:
                    return p
        return None

    def plan_native(self, ids, extra_dirs=()):
        """One consistent capture set: rank dirs by how many of the rooms they cover (then newest), take each
        room from the best-ranked dir that has it. Mixing devices breaks HUD masking and same-scale review."""
        dirs = list(extra_dirs) if extra_dirs else self.native_dirs()
        scored = []
        for d in dirs:
            hits = {rid: self._hits(d, rid) for rid in ids}
            hits = {k: v for k, v in hits.items() if v}
            if hits:
                scored.append((len(hits), Path(d).stat().st_mtime, str(d), hits))
        scored.sort(key=lambda t: (-t[0], -t[1]))
        plan = {}
        for _, _, d, hits in scored:
            for rid, p in hits.items():
                plan.setdefault(rid, p)
        return plan, [{"dir": t[2], "rooms": t[0]} for t in scored[:5]]


def cmd_composite(ns):
    g = Grimwood(ns.game)
    im, d, notes = g.composite(ns.room)
    Path(ns.out).parent.mkdir(parents=True, exist_ok=True)
    im.save(ns.out)
    emit({"result": "PASS", "problems": [], "next_actions": [f"Read {ns.out}"], "out": ns.out, "notes": notes,
          "size": list(im.size)})


def grimwood_rooms(g, ids, source, native_dirs=()):
    rooms, info = [], {"native": 0, "composite": 0}
    want = []
    for rid in ids:
        d = g.room(rid)
        if source == "native" or (source == "auto" and len(d["tiles"]) <= 12 and max(len(r) for r in d["tiles"]) <= 20):
            want.append(rid)
    plan, ranked = g.plan_native(want, native_dirs) if want else ({}, [])
    info["native_dirs_ranked"] = ranked
    for rid in ids:
        d = g.room(rid)
        one_screen = len(d["tiles"]) <= 12 and max(len(r) for r in d["tiles"]) <= 20
        nat = plan.get(rid) if (source == "native" or (source == "auto" and one_screen)) else None
        r = Room(id=rid, tiles=d["tiles"], entry=d.get("entry"), exit=d.get("exit"), hazards=d.get("hazards", []))
        if nat is not None:
            r.source, r.path = "native", str(nat)
        else:
            im, _, notes = g.composite(rid, tile_px=40)
            r.source, r.path, r.notes = "composite", f"composite:{rid}", notes
            h = round(im.height * ANALYSIS_W / im.width)
            r.img = im.resize((ANALYSIS_W, h), Image.LANCZOS)
            r.display = im
            if source == "native":
                r.notes.append("no native screenshot found")
        info[r.source] += 1
        rooms.append(r)
    return rooms, info


def cmd_grimwood(ns):
    g = Grimwood(ns.game)
    ids = ns.rooms.split(",") if ns.rooms else g.room_ids()
    if ns.manor:
        ids = [r for r in ids if r.startswith(tuple(ns.manor.split(",")))]
    rooms, info = grimwood_rooms(g, ids, ns.source, ns.native_dir or ())
    if ns.source == "auto" and info["native"] and info["composite"]:
        info["note"] = ("auto: one-screen rooms use native screenshots, scrolling stage rooms use full-stage "
                        "composites (screenshots show only part of a scrolling room). Cross-source pairs carry "
                        "MIXED_SOURCE; run --source composite for a uniform pass.")
    emit(run_set(rooms, ns.out, ns.top, source_info=info))


# ------------------------------------------------------------------ doctor / selftest
def cmd_doctor(ns):
    probs = []
    info = {}
    try:
        import cv2  # noqa: F401
        import torch  # noqa: F401
        info["device"] = V.device()
    except Exception as e:
        probs.append({"code": "DEPS", "where": "python", "detail": str(e), "fix": "use _tools/.venv/bin/python"})
    from huggingface_hub import try_to_load_from_cache
    if not isinstance(try_to_load_from_cache(V.MODELS["dino-base"], "config.json"), str):
        probs.append({"code": "NO_DINO", "where": "~/.cache/huggingface", "detail": "dinov2-base not cached",
                      "fix": "first run downloads it (~350MB); needs network once"})
    gw = HERE.parents[1] / "Grimwood Manors"
    info["grimwood_found"] = (gw / "data" / "rooms" / "index.json").exists()
    fx = HERE / "fixtures"
    info["fixtures"] = len(list(fx.glob("*.jpg"))) if fx.exists() else 0
    if info["fixtures"] < 4:
        probs.append({"code": "NO_FIXTURES", "where": str(fx), "detail": "real-room fixtures missing",
                      "fix": "restore lookalike/fixtures from git"})
    res = "FAIL" if any(p["code"] == "DEPS" for p in probs) else ("WARN" if probs else "PASS")
    emit({"result": res, "problems": probs, "next_actions": [], **info})


def _proc_room(seed, W=768, H=432):
    """Procedural 'room': back wall, arches/windows, columns, floor route; seed changes everything."""
    r = np.random.default_rng(seed)
    base = tuple(int(v) for v in r.integers(20, 110, 3))
    im = Image.new("RGB", (W, H), base)
    d = ImageDraw.Draw(im)
    style = seed % 4
    for _ in range(int(r.integers(2, 6))):
        x = int(r.integers(30, W - 150))
        y = int(r.integers(30, H // 2))
        w, h = int(r.integers(50, 160)), int(r.integers(80, 220))
        col = tuple(int(v) for v in r.integers(0, 255, 3))
        if style == 0:
            d.rectangle([x, y + w // 2, x + w, y + h], fill=col)
            d.ellipse([x, y, x + w, y + w], fill=col)
        elif style == 1:
            d.polygon([(x, y + h), (x + w // 2, y), (x + w, y + h)], fill=col)
        elif style == 2:
            d.ellipse([x, y, x + w, y + h], fill=col, outline=(0, 0, 0), width=4)
        else:
            for k in range(5):
                d.line([(x + k * w // 5, y), (x + k * w // 5, y + h)], fill=col, width=8)
    for _ in range(int(r.integers(4, 12))):
        x, y = int(r.integers(0, W)), int(r.integers(0, H))
        d.line([(x, y), (x + int(r.integers(-200, 200)), y + int(r.integers(-200, 200)))],
               fill=tuple(int(v) for v in r.integers(0, 255, 3)), width=int(r.integers(2, 10)))
    fl = tuple(int(v) for v in r.integers(40, 160, 3))
    y = int(r.integers(H - 120, H - 50))
    x = 0
    while x < W:
        w = int(r.integers(60, 220))
        d.rectangle([x, y, x + w, H], fill=fl)
        y = int(np.clip(y + r.integers(-60, 60), H // 2, H - 30))
        x += w
    return im


def _variants(im):
    import colorsys
    a = np.asarray(im).astype(np.float32) / 255
    hsv = np.vectorize(colorsys.rgb_to_hsv)
    h, s, v = hsv(a[..., 0], a[..., 1], a[..., 2])
    rgb = np.stack(np.vectorize(colorsys.hsv_to_rgb)((h + 0.42) % 1, s, v), -1)
    recol = Image.fromarray((rgb * 255).astype(np.uint8))
    W, H = im.size
    crop = im.crop((int(W * .08), int(H * .06), int(W * .92), int(H * .94))).resize((W, H), Image.LANCZOS)
    mirror = im.transpose(Image.FLIP_LEFT_RIGHT)
    from PIL import ImageEnhance
    tint = ImageEnhance.Brightness(ImageEnhance.Color(recol).enhance(0.6)).enhance(0.8)
    return {"recolour": recol, "crop": crop, "mirror": mirror, "recolour_crop": tint.crop(
        (int(W * .05), 0, W, int(H * .95))).resize((W, H), Image.LANCZOS)}


def cmd_selftest(ns):
    t0 = time.time()
    out = Path(ns.out or "/private/tmp/claude-501/lookalike-selftest")
    out.mkdir(parents=True, exist_ok=True)
    fx = HERE / "fixtures"
    meta = json.loads((fx / "fixtures.json").read_text()) if (fx / "fixtures.json").exists() else {}
    real = sorted(fx.glob("*.jpg"))
    problems, cases = [], []

    def check(name, rooms, expect):
        prepare(rooms)
        pairs, _, _ = evaluate(rooms)
        for p in pairs:
            key = tuple(sorted((p["a"], p["b"])))
            want = expect(p["a"], p["b"])
            ok = (want == "FAIL" and p["verdict"] == "FAIL") or (want == "PASS" and p["verdict"] == "PASS") or \
                 (want == "WARN+" and p["verdict"] in ("WARN", "FAIL")) or want is None
            cases.append({"set": name, "pair": key, "want": want, "got": p["verdict"], "combined": p["combined"],
                          "axes": p["axes"], "ok": ok})
            if not ok:
                problems.append({"code": "SELFTEST_MISMATCH", "where": f"{name}: {key[0]} vs {key[1]}",
                                 "detail": f"want {want} got {p['verdict']} (combined {p['combined']}, "
                                           f"axes {p['axes']})", "fix": "recalibrate ANCHORS/thresholds"})
        return pairs

    # 1) procedural: distinct rooms PASS, variants FAIL
    rooms = []
    for s in range(6):
        rooms.append(Room(id=f"proc{s}", img=_proc_room(s + 11), source="file"))
    for k, v in _variants(_proc_room(11)).items():
        rooms.append(Room(id=f"proc0_{k}", img=v, source="file"))
    check("procedural", rooms, lambda a, b: "FAIL" if a.split("_")[0] == b.split("_")[0] else
          ("PASS" if "_" not in a + b else None))
    # 2) real Grimwood fixtures: distinct rooms PASS (except listed lookalikes), planted variants FAIL
    if len(real) >= 4:
        rooms = [Room(id=p.stem, img=V.load_rgb(p, ANALYSIS_W), source="file") for p in real]
        tiles = meta.get("tiles", {})
        for r in rooms:
            if r.id in tiles:
                r.tiles = tiles[r.id]["tiles"]
                r.entry, r.exit = tiles[r.id].get("entry"), tiles[r.id].get("exit")
        base = rooms[0]
        for k, v in _variants(base.img).items():
            rv = Room(id=f"{base.id}~{k}", img=v, source="file", tiles=base.tiles, entry=base.entry, exit=base.exit)
            if k == "mirror" and base.tiles:
                rv.tiles = [row[::-1] for row in base.tiles]
            rooms.append(rv)
        known = {tuple(sorted(x)) for x in meta.get("known_lookalikes", [])}
        distinct = {tuple(sorted(x)) for x in meta.get("distinct", [])}

        def exp(a, b):
            if a.split("~")[0] == b.split("~")[0]:
                return "FAIL"
            if "~" in a + b:
                return None
            key = tuple(sorted((a, b)))
            if key in known:
                return "WARN+"
            if key in distinct:
                return "PASS"
            return None
        check("real", rooms, exp)
    else:
        problems.append({"code": "NO_FIXTURES", "where": str(fx), "detail": "real fixtures missing",
                         "fix": "restore lookalike/fixtures"})
    # 3) eyes render
    try:
        r2 = [Room(id=f"p{s}", img=_proc_room(s), source="file") for s in range(3)]
        prepare(r2)
        pairs, _, _ = evaluate(r2)
        grid_sheet(r2, out / "grid.png")
        ranked_sheet(r2, pairs, out / "pairs.png")
    except Exception as e:
        problems.append({"code": "EYES", "where": "sheets", "detail": repr(e), "fix": "bug in sheet code"})
    res = "FAIL" if problems else "PASS"
    emit({"result": res, "problems": problems, "next_actions": [] if not problems else
          ["fix calibration; selftest planted variants must FAIL and distinct rooms PASS"],
          "cases": len(cases), "failed_cases": sum(not c["ok"] for c in cases),
          "variant_pairs": [c for c in cases if c["want"] == "FAIL"],
          "known_and_distinct": [c for c in cases if c["want"] in ("PASS", "WARN+")],
          "eyes": {"grid": str(out / "grid.png"), "pairs": str(out / "pairs.png")},
          "seconds": round(time.time() - t0, 1)})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd")
    c = sp.add_parser("compare")
    c.add_argument("inputs", nargs="+")
    c.add_argument("--out", required=True)
    c.add_argument("--rooms-dir")
    c.add_argument("--top", type=int, default=12)
    g = sp.add_parser("grimwood")
    g.add_argument("game")
    g.add_argument("--out", required=True)
    g.add_argument("--source", choices=["auto", "native", "composite"], default="auto")
    g.add_argument("--native-dir", action="append", help="screenshot dir(s) to use instead of auto-discovery")
    g.add_argument("--rooms")
    g.add_argument("--manor", help="room id prefixes, e.g. r,m2")
    g.add_argument("--top", type=int, default=12)
    k = sp.add_parser("composite")
    k.add_argument("game")
    k.add_argument("room")
    k.add_argument("--out", required=True)
    sp.add_parser("doctor")
    s = sp.add_parser("selftest")
    s.add_argument("--out")
    ns = ap.parse_args()
    if not ns.cmd:
        bad_input("no command", "compare | grimwood | composite | doctor | selftest")
    {"compare": cmd_compare, "grimwood": cmd_grimwood, "composite": cmd_composite, "doctor": cmd_doctor,
     "selftest": cmd_selftest}[ns.cmd](ns)


if __name__ == "__main__":
    main()
