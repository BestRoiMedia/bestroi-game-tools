#!/usr/bin/env python3
"""pixel: AI-facing pixel-art production tool (Best ROI Media). GPT "pixel art" in -> grid-exact, palette-locked sprite
frames + normal maps + emissive masks + onion-ready frame folders out. One JSON verdict on stdout per command:
  {"result": "PASS|WARN|FAIL", "problems": [{"level","check","frame","detail","hint"}], "next_actions": [...],
   "outputs": {...}, "metrics": {...}}
Exit 0 = PASS/WARN, 1 = FAIL, 2 = bad input. Dependencies: numpy, Pillow (+ ../anim/onion.py for the motion check).

COMMANDS
  doctor                              deps + onion.py + selftest pointer
  run IMG --frames N [opts]           full pipeline on one GPT image (a strip of N frames in one row, or N=1 sprite)
      --palette P.gpl|P.png           master palette (required). --only "#hex,#hex"  restrict to a draw subset
      --cell WxH  --pivot X,Y         output cell + feet anchor (default 48x48, 24,44)
      --height H                      median frame height in art px (sets the pixel pitch: native grid if it already
                                      matches within 12 %, else rescaled so the median frame is H px tall)
      --pitch P                       force the source pixel pitch (source px per art px)
      --key "#00ff00"                 chroma key colour (default pure green)
      --outline auto|keep|add         sel-out rule (auto: recolour silhouette; add: grow a 1 px outline first)
      --outline-colour "#1a1626"
      --anchor feet|body              registration: x from the torso (body, default) or the feet; y = lowest row
      --airborne                      do not pin y to the baseline (falls, jumps): keep the drawn vertical offsets
      --keyramp SPEC.json             (if --only is omitted, the spec's drawn colours become the snap palette)
                                      recolour into key ramps (hero paper doll) and flag pixels that don't map cleanly
      --cols C                        frames per row (an 8-frame strip drawn as 2 rows of 4: --frames 8 --cols 4)
      --norm-height H                 drop redundant body rows (never the head) until the median frame is H px tall
      --norm-ratio R                  drop R x median height rows (for strips that are not standing poses)
      --mirror                        flip the result horizontally (draw facing right, need facing left, or vice versa)
      --fps F --loop                  run onion.py on the frames (fps of the clip)
      --out DIR                       frames/NNN.png (cell size), strip.png, strip_x4.png, onion/, verdict.json
  extract IMG --frames N [--cols C] [--k 24] [--swatch S.png]   the drawing's own colours (native grid, k-means)
  verify DIR_OR_PNG --palette P [--keys hero_keys.json] [--cell WxH]
                                      palette lock, binary alpha, closed outline, orphans, key colours
  keyramp IMG --spec SPEC.json --out OUT.png         map drawn colours to key ramps; unmapped/ambiguous pixels listed
  head-extract FRAME.png --keys SPEC --out heads/S.png    cut a canonical head (+ anchor json) to polish by hand
  overlay SHEET --cell WxH --facing F.json --keys SPEC [--heads DIR] [--hair DIR] --out OUT.png
                                      paste the canonical head (drawn once per direction) over every frame's drawn
                                      head at the scalp anchor (keeps a bat drawn in front of the face), then the
                                      hair style on top. DIR = S.png/E.png/N.png + .json {"anchor":[x,y]}; W mirrors E
      --body-shrink F                 (run) drop F x the body rows below the head (pose-independent scale fix)
  normals IMG [--out IMG_n.png] [--strength 1.0] [--bevel 3]   normal map (Unity tangent space, G up)
  emissive IMG --colours "#hex,..." [--out IMG_e.png]          emissive mask from palette colours
  assemble --layout LAYOUT.json --out SHEET.png                frame folders -> one sheet (rows in layout order)
  selftest                                                     synthetic round-trips, no network, ~10 s

KEYRAMP SPEC
  {"keys": {"kskin": ["#ff80ff","#e060e0","#c040c0"], ...},       target ramps (light, mid, dark)
   "map": {"#f3cba3": "kskin0", "#d6a27a": "kskin1", "#1a1626": "fixed", ...},   drawn colour -> key tone or fixed
   "max_de": 14}                                                  source colour further than this from every mapped
                                                                  colour = UNMAPPED; second class within 15 % = AMBIGUOUS
"""
import argparse, glob, json, math, os, shutil, subprocess, sys

try:
    import numpy as np
    from PIL import Image
except ImportError as e:  # pragma: no cover
    print(json.dumps({"result": "FAIL", "problems": [{"level": "FAIL", "check": "DEPS", "detail": str(e),
                      "hint": "pip3 install numpy pillow"}], "next_actions": ["pip3 install numpy pillow"]}))
    sys.exit(2)

HERE = os.path.dirname(os.path.abspath(__file__))
ONION = os.path.join(os.path.dirname(HERE), "anim", "onion.py")
GLINTS_DEFAULT = ["#ffffff", "#f4f4ee"]


# ------------------------------------------------------------------------------------------------ colour maths
def hex2rgb(h):
    h = h.strip().lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def rgb2hex(c):
    return "#%02x%02x%02x" % tuple(int(v) for v in c[:3])


def srgb_to_oklab(rgb):
    """rgb: (...,3) uint8/float 0..255 -> (...,3) OKLab (L 0..1)."""
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    l = 0.4122214708 * c[..., 0] + 0.5363325363 * c[..., 1] + 0.0514459929 * c[..., 2]
    m = 0.2119034982 * c[..., 0] + 0.6806995451 * c[..., 1] + 0.1073969566 * c[..., 2]
    s = 0.0883024619 * c[..., 0] + 0.2817188376 * c[..., 1] + 0.6299787005 * c[..., 2]
    l, m, s = np.cbrt(l), np.cbrt(m), np.cbrt(s)
    return np.stack([0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
                     1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
                     0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s], -1)


def de(a, b):
    """OKLab distance x100 (roughly CIE dE scale)."""
    return np.linalg.norm(np.asarray(a) - np.asarray(b), axis=-1) * 100.0


def load_palette(path, only=None):
    """-> list of (hex, ramp_name, ramp_index). .gpl keeps ramp names from the 'name<idx>' labels; .png = 1 px/colour."""
    cols = []
    if path.lower().endswith(".gpl"):
        for line in open(path):
            p = line.split()
            if len(p) >= 3 and all(x.isdigit() for x in p[:3]):
                name = p[3] if len(p) > 3 else "c"
                base = name.rstrip("0123456789") or "c"
                idx = int(name[len(base):]) if name[len(base):].isdigit() else 0
                cols.append((rgb2hex([int(x) for x in p[:3]]), base, idx))
    else:
        im = np.array(Image.open(path).convert("RGB")).reshape(-1, 3)
        seen = []
        for c in im:
            h = rgb2hex(c)
            if h not in seen:
                seen.append(h)
        cols = [(h, "c", i) for i, h in enumerate(seen)]
    if only:
        want = [x.strip().lower() for x in only.split(",") if x.strip()]
        known = {c[0]: c for c in cols}
        cols = [known.get(h, (h, "extra%d" % i, 0)) for i, h in enumerate(want)]  # extras: no ramp neighbours
    return cols


# ------------------------------------------------------------------------------------------------ steps
def chroma_key(rgba, key="#00ff00", tol=None):
    """Opaque mask: not the flat key background. Handles soft/despilled edges: green-dominant pixels are background."""
    a = rgba.astype(np.int32)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    kr, kg, kb = hex2rgb(key)
    if (kr, kg, kb) == (0, 255, 0):
        bg = (g > 110) & (g > r * 1.35 + 18) & (g > b * 1.35 + 18)
    else:
        lab = srgb_to_oklab(a[..., :3])
        bg = de(lab, srgb_to_oklab(np.array([kr, kg, kb]))) < (tol or 18)
    if rgba.shape[-1] == 4:
        bg |= a[..., 3] < 128
    return ~bg


def _edge_profiles(rgb, mask):
    lab = srgb_to_oklab(rgb)
    lab[~mask] = 0
    dx = np.abs(np.diff(lab, axis=1)).sum(-1)
    dy = np.abs(np.diff(lab, axis=0)).sum(-1)
    mx = mask[:, 1:] | mask[:, :-1]
    my = mask[1:, :] | mask[:-1, :]
    px = (dx * mx).sum(0)  # edge strength between column i and i+1
    py = (dy * my).sum(1)
    return px, py


def _best_pitch(prof, lo=2.5, hi=40.0):
    """Pixel pitch from the edge profile: comb score on the FFT (fundamental + 2 harmonics), then the phase that puts
    grid lines on the strongest edges. Returns (pitch, offset, score)."""
    n = len(prof)
    if n < 16 or prof.sum() <= 0:
        return None
    x = prof / (prof.mean() + 1e-9) - 1.0
    N = 1
    while N < n * 8:
        N *= 2
    F = np.abs(np.fft.rfft(x, N))
    freqs = np.fft.rfftfreq(N)  # cycles per source px
    bg = np.median(F) + 1e-9

    def amp(f):
        return np.interp(f, freqs, F) if f < 0.5 else 0.0

    best = (None, -1)
    for p in np.arange(lo, min(hi, n / 4), 0.02):
        f = 1.0 / p
        sc = (amp(f) + 0.6 * amp(2 * f) + 0.3 * amp(3 * f)) / bg
        if sc > best[1]:
            best = (float(p), float(sc))
    p = best[0]
    if p is None:
        return None
    ks = np.arange(0, n / p + 1)
    bo, bs = 0.0, -1e9
    for off in np.arange(0, p, 0.1):
        pos = np.round(off + ks * p - 0.5).astype(int)
        pos = pos[(pos >= 0) & (pos < n)]
        sc = x[pos].mean()
        if sc > bs:
            bo, bs = float(off), float(sc)
    return (p, bo, best[1])


def detect_grid(rgb, mask):
    """Detect the source pixel grid: pitch (src px per art px) + offsets. Square pixels assumed (x/y averaged)."""
    px, py = _edge_profiles(rgb, mask)
    bx, by = _best_pitch(px), _best_pitch(py)
    if not bx or not by:
        return None
    # harmonics: if one axis locked to 2x the other, take the smaller (true) pitch when it scores well
    p = (bx[0] + by[0]) / 2
    if abs(bx[0] - by[0]) / max(bx[0], by[0]) > 0.15:
        p = min(bx[0], by[0])
    return {"pitch": p, "pitch_x": bx[0], "pitch_y": by[0], "off_x": bx[1], "off_y": by[1],
            "score": min(bx[2], by[2])}


def downsample(rgba, mask, pitch, off_x, off_y, inner=0.6):
    """Per-cell mode (colours quantised to 4 bits/channel inside the inner part of each cell). Alpha by majority."""
    H, W = mask.shape
    nx = int(math.floor((W - off_x) / pitch))
    ny = int(math.floor((H - off_y) / pitch))
    out = np.zeros((ny, nx, 4), np.uint8)
    q = (rgba[..., :3] >> 3).astype(np.int32)
    code = (q[..., 0] << 10) | (q[..., 1] << 5) | q[..., 2]
    m = (1 - inner) / 2
    for j in range(ny):
        y0, y1 = int(off_y + (j + m) * pitch), int(math.ceil(off_y + (j + 1 - m) * pitch))
        y1 = max(y1, y0 + 1)
        for i in range(nx):
            x0, x1 = int(off_x + (i + m) * pitch), int(math.ceil(off_x + (i + 1 - m) * pitch))
            x1 = max(x1, x0 + 1)
            mk = mask[y0:y1, x0:x1]
            if mk.mean() < 0.5:
                continue
            cs = code[y0:y1, x0:x1][mk]
            vals, cnt = np.unique(cs, return_counts=True)
            top = vals[cnt.argmax()]
            sel = rgba[y0:y1, x0:x1, :3][mk][cs == top]
            out[j, i, :3] = np.median(sel, axis=0)
            out[j, i, 3] = 255
    return out


def snap_palette(img, pal, keep_ramps=True):
    """Snap opaque pixels to palette (OKLab). keep_ramps: two clearly different source tones that land on the same
    palette entry are split onto neighbouring tones of that ramp (keeps the drawn light/mid/dark separation)."""
    hexes = [c[0] for c in pal]
    prgb = np.array([hex2rgb(h) for h in hexes])
    plab = srgb_to_oklab(prgb)
    op = img[..., 3] > 0
    src = img[..., :3][op]
    if len(src) == 0:
        return img.copy(), {}
    uniq, inv, cnt = np.unique(src, axis=0, return_inverse=True, return_counts=True)
    inv = inv.reshape(-1)
    ulab = srgb_to_oklab(uniq)
    d = de(ulab[:, None, :], plab[None, :, :])
    assign = d.argmin(1)
    err = d[np.arange(len(uniq)), assign]
    if keep_ramps:
        ramp_of = {i: (pal[i][1], pal[i][2]) for i in range(len(pal))}
        by_ramp = {}
        for i, (r, k) in ramp_of.items():
            by_ramp.setdefault(r, {})[k] = i
        for target in set(assign.tolist()):
            members = np.where(assign == target)[0]
            if len(members) < 2:
                continue
            Ls = ulab[members, 0]
            spread = (Ls.max() - Ls.min()) * 100
            if spread < 9:
                continue
            r, k = ramp_of[target]
            lighter, darker = by_ramp[r].get(k + 1), by_ramp[r].get(k - 1)
            tL = plab[target, 0]
            for mi in members:
                dl = (ulab[mi, 0] - tL) * 100
                alt = lighter if dl > 4.5 else (darker if dl < -4.5 else None)
                if alt is not None and d[mi, alt] < err[mi] * 1.8 + 4:
                    assign[mi] = alt
    out = img.copy()
    out[..., :3][op] = prgb[assign[inv]]
    stats = {"mean_de": float((err[inv]).mean()), "max_de": float(err.max()), "colours_used": int(len(set(assign.tolist())))}
    return out, stats


def neighbours4(a):
    """Stack of the 4-neighbour views (up, down, left, right) with edge padding (transparent)."""
    p = np.pad(a, ((1, 1), (1, 1)) + ((0, 0),) * (a.ndim - 2))
    return [p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]]


def code_of(img):
    c = img[..., :3].astype(np.int64)
    k = (c[..., 0] << 16) | (c[..., 1] << 8) | c[..., 2]
    return np.where(img[..., 3] > 0, k, -1)


def clean_orphans(img, glints=GLINTS_DEFAULT, passes=2):
    """Remove stray pixels: opaque specks with <=1 opaque 4-neighbour, 1 px transparent holes, and single pixels whose
    colour differs from all 4 neighbours (unless a glint colour) -> majority neighbour colour. Returns (img, count)."""
    out = img.copy()
    gl = set(int(h.lstrip("#"), 16) for h in glints)
    fixed = 0
    for _ in range(passes):
        a = out[..., 3] > 0
        na = sum(n.astype(int) for n in neighbours4(a))
        speck = a & (na <= 1)
        hole = (~a) & (na == 4)
        k = code_of(out)
        nk = neighbours4(k)
        diff_all = a & np.logical_and.reduce([n != k for n in nk]) & (na >= 3)
        for v in gl:
            diff_all &= k != v
        ys, xs = np.where(diff_all | hole)
        H, W = a.shape
        for y, x in zip(ys, xs):
            vals = []
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                yy, xx = y + dy, x + dx
                if 0 <= yy < H and 0 <= xx < W and out[yy, xx, 3] > 0:
                    vals.append(tuple(out[yy, xx]))
            if vals:
                best = max(set(vals), key=vals.count)
                if vals.count(best) >= 2 or hole[y, x]:
                    out[y, x] = best
                    fixed += 1
        out[speck] = 0
        fixed += int(speck.sum())
    return out, fixed


def ramp_info(pal):
    """hex -> (ramp, idx, darkest_hex_of_ramp_used_for_selout)."""
    by = {}
    for h, r, i in pal:
        by.setdefault(r, []).append((i, h))
    info = {}
    for h, r, i in pal:
        tones = sorted(by[r])
        # sel-out tone: 2 steps darker than this tone within the ramp (clamped), never lighter than tone 1
        j = [t[0] for t in tones].index(i)
        info[h] = (r, i, tones[max(0, min(j - 2, 1 if len(tones) > 2 else 0))][1] if j >= 2 else tones[0][1])
    return info


def enforce_outline(img, pal, mode="auto", colour="#1a1626"):
    """Sel-out: silhouette pixels on the shadow side (transparent below/right) and dark/ground edges -> outline colour;
    on the lit side (transparent above/left only) -> the material's dark tone. 'add' first grows a 1 px outline ring."""
    out = img.copy()
    oc = np.array(hex2rgb(colour), np.uint8)
    if mode == "keep":
        return out, 0
    if mode == "add":
        a = out[..., 3] > 0
        up, dn, lf, rt = neighbours4(a)
        ring = (~a) & (up | dn | lf | rt)
        out[ring, :3] = oc
        out[ring, 3] = 255
    a = out[..., 3] > 0
    up, dn, lf, rt = neighbours4(a)
    edge = a & ~(up & dn & lf & rt)
    shadow = edge & (~dn | ~rt)
    lit = edge & ~shadow
    info = ramp_info(pal)
    olab = srgb_to_oklab(oc)
    changed = 0
    H, W = a.shape
    for y, x in zip(*np.where(edge)):
        h = rgb2hex(out[y, x])
        cur = out[y, x, :3].copy()
        if shadow[y, x]:
            # already dark enough (within dE 12 of the outline) stays
            if de(srgb_to_oklab(cur), olab) > 12:
                out[y, x, :3] = oc
        else:
            dark = info.get(h, (None, None, colour))[2]
            if srgb_to_oklab(cur)[0] > srgb_to_oklab(hex2rgb(dark))[0] + 0.02:
                out[y, x, :3] = hex2rgb(dark)
        if (out[y, x, :3] != cur).any():
            changed += 1
    return out, changed


def components(mask):
    """4-connected components -> list of (ys, xs)."""
    H, W = mask.shape
    lab = np.zeros((H, W), np.int32)
    comps = []
    n = 0
    for y0, x0 in zip(*np.where(mask)):
        if lab[y0, x0]:
            continue
        n += 1
        stack = [(y0, x0)]
        lab[y0, x0] = n
        ys, xs = [], []
        while stack:
            y, x = stack.pop()
            ys.append(y); xs.append(x)
            for yy, xx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= yy < H and 0 <= xx < W and mask[yy, xx] and not lab[yy, xx]:
                    lab[yy, xx] = n
                    stack.append((yy, xx))
        comps.append((np.array(ys), np.array(xs)))
    return comps


def split_frames(mask, n):
    """Split a horizontal strip into n frame column ranges [(x0, x1)], using empty-column gaps; components are
    grouped by x-centre so a bat or smear that touches a neighbour stays with its owner."""
    W = mask.shape[1]
    if n == 1:
        cols = np.where(mask.any(0))[0]
        return [(int(cols.min()), int(cols.max()) + 1)] if len(cols) else []
    comps = [c for c in components(mask) if len(c[0]) >= max(4, mask.sum() * 0.002)]
    if not comps:
        return []
    # 1-D k-means on component x-centres weighted by size, init evenly across the occupied span
    cx = np.array([c[1].mean() for c in comps]); wt = np.array([len(c[0]) for c in comps], float)
    occ = np.where(mask.any(0))[0]
    lo, hi = occ.min(), occ.max()
    cent = np.linspace(lo + (hi - lo) / (2 * n), hi - (hi - lo) / (2 * n), n)
    for _ in range(30):
        lab = np.abs(cx[:, None] - cent[None, :]).argmin(1)
        new = np.array([np.average(cx[lab == k], weights=wt[lab == k]) if (lab == k).any() else cent[k] for k in range(n)])
        if np.allclose(new, cent):
            break
        cent = new
    groups = []
    for k in range(n):
        xs = np.concatenate([comps[i][1] for i in range(len(comps)) if lab[i] == k]) if (lab == k).any() else np.array([])
        groups.append((k, xs, [i for i in range(len(comps)) if lab[i] == k]))
    return [(int(g[1].min()), int(g[1].max()) + 1, g[2]) if len(g[1]) else None for g in groups], comps


def register(frame, cell, pivot, anchor="body", airborne=False, base_y=None):
    """Place a cropped frame into a cell so its feet sit on the pivot. Returns (cell_img, info)."""
    a = frame[..., 3] > 0
    ys, xs = np.where(a)
    h = ys.max() - ys.min() + 1
    top = ys.min()
    if anchor == "feet":
        band = ys >= ys.max() - 2
    else:
        band = (ys >= top + h * 0.25) & (ys <= top + h * 0.62)
    ax = int(round(np.median(xs[band]))) if band.any() else int(round(xs.mean()))
    ay = int(ys.max()) if (base_y is None or not airborne) else base_y
    cw, ch = cell
    out = np.zeros((ch, cw, 4), np.uint8)
    dx, dy = pivot[0] - ax, pivot[1] - ay
    clipped = 0
    for y, x in zip(ys, xs):
        yy, xx = y + dy, x + dx
        if 0 <= yy < ch and 0 <= xx < cw:
            out[yy, xx] = frame[y, x]
        else:
            clipped += 1
    return out, {"anchor": [ax, ay], "height": int(h), "width": int(xs.max() - xs.min() + 1), "clipped": clipped}


def keyramp_map(img, spec):
    """Recolour drawn colours into key ramps. Returns (img, report)."""
    keys = spec["keys"]
    mp = {k.lower(): v for k, v in spec["map"].items() if not k.startswith("_")}
    fixed_out = {k.lower(): v for k, v in spec.get("fixed_out", {}).items()}
    max_de = spec.get("max_de", 14)
    src_hex = list(mp.keys())
    slab = srgb_to_oklab(np.array([hex2rgb(h) for h in src_hex]))
    cls = [mp[h] if mp[h] == "fixed" else mp[h].rstrip("012") for h in src_hex]
    out = img.copy()
    op = out[..., 3] > 0
    unmapped, ambiguous = [], []
    k = code_of(out)
    for v in np.unique(k[op]):
        c = np.array([(v >> 16) & 255, (v >> 8) & 255, v & 255])
        d = de(srgb_to_oklab(c)[None, :], slab)
        o = np.argsort(d)
        best = o[0]
        where = np.argwhere(k == v)
        tgt = mp[src_hex[best]]
        if d[best] > max_de:
            unmapped.append({"colour": rgb2hex(c), "pixels": int(len(where)), "nearest": src_hex[best],
                             "de": round(float(d[best]), 1), "first": [int(where[0][1]), int(where[0][0])]})
        else:
            for j in o[1:]:
                if cls[j] != cls[best]:
                    if d[j] <= d[best] * 1.15 + 0.5 and d[best] > 0.5:
                        ambiguous.append({"colour": rgb2hex(c), "pixels": int(len(where)), "a": src_hex[best],
                                          "b": src_hex[j], "first": [int(where[0][1]), int(where[0][0])]})
                    break
        if tgt == "fixed":
            newc = hex2rgb(fixed_out.get(src_hex[best], src_hex[best]))
        else:
            newc = hex2rgb(keys[tgt[:-1]][int(tgt[-1])])
        out[k == v, :3] = newc
    return out, {"unmapped": unmapped, "ambiguous": ambiguous,
                 "unmapped_pixels": sum(u["pixels"] for u in unmapped),
                 "ambiguous_pixels": sum(a["pixels"] for a in ambiguous)}


def normal_map(img, strength=1.0, bevel=3):
    """Height = bevelled distance to the silhouette (capped at `bevel` px) + 0.35 x lightness rank within the sprite
    (lit tones a touch higher) - dark interior lines (creases). Normals from a 3x3 Sobel, Unity convention (G up).
    Quantised to 1/8 steps so the map stays as crisp as the pixel art."""
    a = img[..., 3] > 0
    H, W = a.shape
    # chamfer distance inside the alpha
    INF = 99
    d = np.where(a, INF, 0).astype(np.float64)
    for _ in range(bevel + 1):
        up, dn, lf, rt = neighbours4(d)
        d = np.where(a, np.minimum(d, np.minimum(np.minimum(up, dn), np.minimum(lf, rt)) + 1), 0)
    hgt = np.minimum(d, bevel) / bevel
    hgt = np.sqrt(np.clip(hgt, 0, 1))  # rounded bevel
    L = srgb_to_oklab(img[..., :3])[..., 0]
    if a.any():
        lv = L[a]
        lo, hi = np.percentile(lv, 5), np.percentile(lv, 95)
        rank = np.clip((L - lo) / max(1e-6, hi - lo), 0, 1)
        hgt = hgt + 0.35 * rank * (hgt > 0)
    hgt[~a] = 0
    p = np.pad(hgt, 1, mode="edge")
    gx = (p[:-2, 2:] + 2 * p[1:-1, 2:] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[1:-1, :-2] + p[2:, :-2])
    gy = (p[2:, :-2] + 2 * p[2:, 1:-1] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[:-2, 1:-1] + p[:-2, 2:])
    nx, ny, nz = -gx * strength, gy * strength, np.ones_like(gx)  # image y is down; Unity tangent Y is up
    n = np.stack([nx, ny, nz], -1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    n = np.round(n * 8) / 8
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    out = np.zeros((H, W, 4), np.uint8)
    out[..., :3] = np.clip((n + 1) / 2 * 255 + 0.5, 0, 255).astype(np.uint8)
    out[..., 3] = np.where(a, 255, 0)
    out[~a, :3] = (128, 128, 255)
    return out


def emissive_mask(img, colours):
    want = set(int(h.strip().lstrip("#"), 16) for h in colours if h.strip())
    k = code_of(img)
    m = np.isin(k, list(want)) if want else np.zeros(k.shape, bool)
    out = np.zeros_like(img)
    out[m] = img[m]
    out[..., 3] = np.where(m, 255, 0)
    return out, int(m.sum())


def verify_img(img, pal_hexes, keys_allowed=None, cell=None, glints=GLINTS_DEFAULT):
    probs = []
    a = img[..., 3]
    soft = int(((a > 0) & (a < 255)).sum())
    if soft:
        probs.append(P("FAIL", "ALPHA", None, f"{soft} semi-transparent pixels", "alpha must be 0 or 255"))
    allowed = set(int(h.lstrip("#"), 16) for h in (keys_allowed or pal_hexes))
    k = code_of(img)
    op = a > 0
    bad = op & ~np.isin(k, list(allowed))
    if bad.any():
        y, x = np.argwhere(bad)[0]
        probs.append(P("FAIL", "PALETTE", None, f"{int(bad.sum())} off-palette pixels (first at {x},{y})",
                       "re-run pixel.py run (snap) or keyramp; never hand-pick colours outside the palette"))
    _, orph = clean_orphans(img, glints, passes=1)
    if orph:
        probs.append(P("WARN", "ORPHANS", None, f"{orph} stray pixels", "pixel.py run cleans them; check glints"))
    return probs


def P(level, check, frame, detail, hint):
    return {"level": level, "check": check, "frame": frame, "detail": detail, "hint": hint}


def verdict(probs, next_actions, outputs=None, metrics=None):
    lv = [p["level"] for p in probs]
    res = "FAIL" if "FAIL" in lv else ("WARN" if "WARN" in lv else "PASS")
    return {"result": res, "problems": probs, "next_actions": next_actions, "outputs": outputs or {},
            "metrics": metrics or {}}


def emit(v, code=None):
    print(json.dumps(v, indent=1))
    sys.exit(code if code is not None else (1 if v["result"] == "FAIL" else 0))


def save(img, path, scale=1):
    im = Image.fromarray(np.ascontiguousarray(img, dtype=np.uint8))
    if scale != 1:
        im = im.resize((im.width * scale, im.height * scale), Image.NEAREST)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    im.save(path)


def load(path):
    return np.array(Image.open(path).convert("RGBA"))


# ------------------------------------------------------------------------------------------------ pipeline
def _gap_split(occ, k):
    """Split a 1-D occupancy into k runs at the k-1 widest empty gaps. Returns [(a, b)] or None."""
    idx = np.where(occ)[0]
    if len(idx) == 0:
        return None
    if k == 1:
        return [(int(idx.min()), int(idx.max()) + 1)]
    gaps = []
    for i in range(1, len(idx)):
        if idx[i] - idx[i - 1] > 1:
            gaps.append((idx[i] - idx[i - 1], idx[i - 1] + 1, idx[i]))
    if len(gaps) < k - 1:
        return None
    gaps = sorted(sorted(gaps, reverse=True)[:k - 1], key=lambda g: g[1])
    runs, a = [], int(idx.min())
    for _, g0, g1 in gaps:
        runs.append((a, int(g0))); a = int(g1)
    runs.append((a, int(idx.max()) + 1))
    return runs


def split_source(mask, n, cols=None):
    """Frames in a grid (row-major): rows split at the widest empty row gaps, each row at the widest column gaps.
    cols = frames per row (default n = one row). Returns [(y0, y1, x0, x1)] or None."""
    cols = cols or n
    rows = int(math.ceil(n / cols))
    # ignore specks when finding gaps
    occ_r = mask.sum(1) > max(2, mask.shape[1] * 0.002)
    bands = _gap_split(occ_r, rows)
    if bands is None:
        return None
    out = []
    for r, (y0, y1) in enumerate(bands):
        k = min(cols, n - r * cols)
        occ_c = mask[y0:y1].sum(0) > 1
        runs = _gap_split(occ_c, k)
        if runs is None:
            return None
        for (x0, x1) in runs:
            out.append((y0, y1, x0, x1))
    return out


def frame_grid(crop, mk, lo=3.0, hi=24.0):
    px, py = _edge_profiles(crop[..., :3], mk)
    bx, by = _best_pitch(px, lo, hi), _best_pitch(py, lo, hi)
    if not bx or not by:
        return None
    return bx, by


def phase(prof, p):
    x = prof / (prof.mean() + 1e-9) - 1
    n = len(x); ks = np.arange(0, n / p + 1); best = (-9, 0.0)
    for off in np.arange(0, p, 0.1):
        pos = np.round(off + ks * p - 0.5).astype(int); pos = pos[(pos >= 0) & (pos < n)]
        sc = x[pos].mean()
        if sc > best[0]:
            best = (sc, float(off))
    return best[1]


def remove_rows(frames, k, protect_top=0.38, protect_bottom=2):
    """Height normalisation without resampling: drop the k most redundant pixel rows (rows nearly equal to the row
    above), chosen once for the whole strip in feet-aligned coordinates, never in the head (top 42 %) or the soles.
    Returns (frames, removed_rows_from_bottom)."""
    if k <= 0:
        return frames, []
    H = frames[0].shape[0]
    bots, tops = [], []
    for f in frames:
        ys = np.where(f[..., 3].any(1))[0]
        bots.append(ys.max()); tops.append(ys.min())
    hmed = int(np.median([b - t + 1 for b, t in zip(bots, tops)]))
    energy = np.zeros(hmed)
    for f, b in zip(frames, bots):
        k_ = code_of(f)
        for d in range(1, hmed):  # d = rows above the sole row
            y = b - d
            if y - 1 < 0:
                continue
            energy[d] += (k_[y] != k_[y - 1]).sum() + 0.5 * ((k_[y] >= 0).sum() == 0)
    cand = [d for d in range(protect_bottom, int(hmed * (1 - protect_top)))]
    chosen = []
    order = sorted(cand, key=lambda d: energy[d])
    for gap in (3, 2, 1):  # spread removals out first, then allow neighbours
        for d in order:
            if len(chosen) >= k:
                break
            if d not in chosen and all(abs(d - c) >= gap for c in chosen):
                chosen.append(d)
    out = []
    for f, b in zip(frames, bots):
        drop = set(b - d for d in chosen)
        keep = [y for y in range(H) if y not in drop]
        g = np.zeros_like(f)
        nf = f[keep]
        g[H - len(keep):] = nf  # shift down: rows above the removed ones move down, feet stay
        out.append(g)
    return out, sorted(chosen)


def pipeline(src, n, pal, cell=(48, 48), pivot=(24, 44), height=None, pitch=None, key="#00ff00", outline="auto",
             outline_colour="#1a1626", anchor="body", airborne=False, keyspec=None, mirror=False, glints=GLINTS_DEFAULT,
             cols=None, norm_height=None, norm_ratio=None, body_shrink=None):
    probs, metrics = [], {}
    mask = chroma_key(src, key)
    if mask.mean() < 0.002:
        return None, [P("FAIL", "KEY", None, "nothing left after chroma key", "background must be flat #00FF00")], {}, {}
    boxes = split_source(mask, n, cols)
    if not boxes:
        probs.append(P("FAIL", "FRAMES", None, f"could not find {n} separate frames" + (f" in rows of {cols}" if cols else ""),
                       "redraw the strip: frames evenly spaced with clear green gaps (or fix --frames/--cols)"))
        return None, probs, metrics, {}
    crops = []
    for (y0, y1, x0, x1) in boxes:
        m = 6
        Y0, Y1, X0, X1 = max(0, y0 - m), min(src.shape[0], y1 + m), max(0, x0 - m), min(src.shape[1], x1 + m)
        crops.append((src[Y0:Y1, X0:X1], mask[Y0:Y1, X0:X1] & True, (Y0, X0)))
    src_h = []
    for c, mk, _ in crops:
        ys = np.where(mk.any(1))[0]
        src_h.append(int(ys.max() - ys.min() + 1))
    # ---- pitch: forced, or the median of per-frame FFT estimates; with --height as a prior when they disagree
    grids = [frame_grid(c, mk) for c, mk, _ in crops]
    est = [((g[0][0] + g[1][0]) / 2) for g in grids if g]
    p = float(pitch) if pitch else (float(np.median(est)) if est else None)
    metrics["pitch_source"] = "forced" if pitch else "native"
    if height and not pitch:
        want = float(np.median(src_h)) / height
        if not p or abs(p - want) / want > 0.12:
            p = want; metrics["pitch_source"] = "rescaled to height"
    if not p or p < 1.5:
        p = 1.0
    metrics["pitch"] = round(p, 3)
    metrics["pitch_per_frame"] = [round(e, 2) for e in est]
    small = []
    for c, mk, _ in crops:
        if p > 1.0:
            px_, py_ = _edge_profiles(c[..., :3], mk)
            ox, oy = phase(px_, p), phase(py_, p)
        else:
            ox = oy = 0
        s_ = downsample(c, mk, p, ox, oy)
        if mirror:
            s_ = s_[:, ::-1].copy()
        small.append(s_)
    # ---- joint palette snap (one mapping for the whole strip)
    Hm = max(s.shape[0] for s in small)
    joint = np.concatenate([np.pad(s, ((0, Hm - s.shape[0]), (0, 1), (0, 0))) for s in small], 1)
    snapped, st = snap_palette(joint, pal)
    metrics["snap"] = st
    if st.get("mean_de", 0) > 9:
        probs.append(P("WARN", "SNAP", None, f"mean colour error dE {st['mean_de']:.1f}",
                       "the drawing strays from the palette; pass --only with the right ramps or redraw"))
    frames_s, x = [], 0
    for s in small:
        fr = snapped[:Hm, x:x + s.shape[1]]
        x += s.shape[1] + 1
        fr, _ = clean_orphans(fr, glints)
        # keep only the largest blob + anything near it (drops stray specks from neighbours)
        frames_s.append(fr)
    # ---- register into cells
    frames, infos = [], []
    drawn_bottoms = []
    for fi, fr in enumerate(frames_s):
        ys, xs = np.where(fr[..., 3] > 0)
        if len(ys) == 0:
            probs.append(P("FAIL", "FRAMES", fi, "empty frame", "redraw"))
            return None, probs, metrics, {}
        crop = fr[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        drawn_bottoms.append(int(ys.max()) + crops[fi][2][0] / p)
        # register into a taller working cell (row normalisation may shrink tall frames into the final cell)
        tall = (cell[0], cell[1] + 48)
        cellimg, info = register(crop, tall, (pivot[0], pivot[1] + 48), anchor, False)
        frames.append(cellimg); infos.append(info)
    if airborne:
        lowest = max(drawn_bottoms)
        for fi in range(len(frames)):
            lift = int(round(lowest - drawn_bottoms[fi]))
            if lift > 0:
                f = np.zeros_like(frames[fi]); f[:frames[fi].shape[0] - lift] = frames[fi][lift:]; frames[fi] = f
    keyrep = None
    if keyspec:
        tot = {"unmapped": [], "ambiguous": [], "unmapped_pixels": 0, "ambiguous_pixels": 0}
        for fi in range(len(frames)):
            frames[fi], rep = keyramp_map(frames[fi], keyspec)
            for kx in ("unmapped", "ambiguous"):
                for u in rep[kx]:
                    u["frame"] = fi
                tot[kx] += rep[kx]
            tot["unmapped_pixels"] += rep["unmapped_pixels"]; tot["ambiguous_pixels"] += rep["ambiguous_pixels"]
        keyrep = tot
        if tot["unmapped_pixels"]:
            probs.append(P("FAIL", "KEYRAMP", None, f"{tot['unmapped_pixels']} pixels don't map to a key ramp: "
                           + ", ".join(sorted(set(u['colour'] for u in tot['unmapped'])))[:300],
                           "add the colour to the spec map (to a key tone or fixed) or redraw that part"))
        if tot["ambiguous_pixels"]:
            probs.append(P("WARN", "KEYRAMP", None, f"{tot['ambiguous_pixels']} pixels sit between two classes",
                           "check those pixels in the x4 strip; refine the spec map"))
    # ---- height normalisation
    if body_shrink and keyspec:
        hh = head_height(frames, keyspec["keys"]["kskin"])
        metrics["head_height"] = hh
        if hh:
            hs = [i["height"] for i in infos]
            norm_ratio = max(0.0, (np.median(hs) - hh) * body_shrink / np.median(hs))
    if norm_height or norm_ratio:
        hs = [i["height"] for i in infos]
        k = int(round(np.median(hs) - norm_height)) if norm_height else int(round(np.median(hs) * norm_ratio))
        frames, removed = remove_rows(frames, k)
        metrics["rows_removed"] = removed
        for fi, f in enumerate(frames):
            ys, xs = np.where(f[..., 3] > 0)
            infos[fi]["height"] = int(ys.max() - ys.min() + 1)
    # ---- crop the working cells to the final cell
    for fi in range(len(frames)):
        over = int((frames[fi][:48, :, 3] > 0).sum())
        if over:
            infos[fi]["clipped"] += over
        frames[fi] = frames[fi][48:].copy()
    # ---- outline + keyramp per frame
    for fi in range(len(frames)):
        frames[fi], _ = enforce_outline(frames[fi], pal, outline, outline_colour)
        frames[fi], _ = clean_orphans(frames[fi], glints, passes=1)
    # ---- consistency
    hts = np.array([i["height"] for i in infos]); wds = np.array([i["width"] for i in infos])
    metrics["frame_heights"] = hts.tolist(); metrics["frame_widths"] = wds.tolist()
    metrics["source_heights"] = src_h
    medh = float(np.median(hts))
    for fi, i in enumerate(infos):
        if i["clipped"]:
            probs.append(P("FAIL", "CELL", fi, f"{i['clipped']} pixels fall outside the {cell[0]}x{cell[1]} cell",
                           "use a bigger --cell or a smaller --height"))
        if abs(i["height"] - medh) > max(3, medh * 0.14) and not airborne:
            probs.append(P("WARN", "HEIGHT", fi, f"height {i['height']} vs median {medh:.0f}",
                           "off-model scale in that frame? (fine for crouch/jump poses)"))
    if est and len(est) > 1 and (max(est) - min(est)) / np.median(est) > 0.2:
        probs.append(P("WARN", "PITCH", None, f"frames drawn at different pixel sizes {metrics['pitch_per_frame']}",
                       "GPT changed scale between frames; check the x4 strip for mushy frames"))
    hist = []
    for f in frames:
        k_ = code_of(f); v, c = np.unique(k_[k_ >= 0], return_counts=True)
        hist.append(dict(zip(v.tolist(), c.tolist())))
    allc = {}
    for h in hist:
        for k_, c in h.items():
            allc[k_] = allc.get(k_, 0) + c
    tot_px = sum(allc.values()) or 1
    major = [k_ for k_, c in allc.items() if c / tot_px > 0.06]
    for fi, h in enumerate(hist):
        miss = [rgb2hex(((m >> 16) & 255, (m >> 8) & 255, m & 255)) for m in major if h.get(m, 0) == 0]
        if miss:
            probs.append(P("WARN", "CONSISTENCY", fi, "missing main colours " + ",".join(miss),
                           "this frame may be off-model (a part vanished or changed colour)"))
    metrics["colours"] = len(allc)
    return frames, probs, metrics, {"keyramp": keyrep, "infos": infos}


def run_onion(frames_dir, fps, loop, out_dir):
    if not os.path.exists(ONION):
        return {"result": "SKIPPED", "reason": "onion.py not found"}
    cmd = [sys.executable, ONION, "frames", frames_dir, "--fps", str(fps), "--out", out_dir, "--no-verify",
           "--min-px", "8"]
    if loop:
        cmd.append("--loop")
    r = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return json.loads(r.stdout)
    except Exception:
        return {"result": "ERROR", "stderr": r.stderr[-800:], "stdout": r.stdout[-400:]}


def cmd_run(a):
    keyspec0 = json.load(open(a.keyramp)) if a.keyramp else None
    only = a.only or (",".join(k for k in keyspec0["map"] if not k.startswith("_")) if keyspec0 else None)
    pal = load_palette(a.palette, only)
    src = load(a.img)
    cell = tuple(int(x) for x in a.cell.lower().split("x"))
    pivot = tuple(int(x) for x in a.pivot.split(","))
    keyspec = json.load(open(a.keyramp)) if a.keyramp else None
    frames, probs, metrics, extra = pipeline(src, a.frames, pal, cell, pivot, a.height, a.pitch, a.key, a.outline,
                                             a.outline_colour, a.anchor, a.airborne, keyspec, a.mirror,
                                             cols=a.cols, norm_height=a.norm_height, norm_ratio=a.norm_ratio,
                                             body_shrink=a.body_shrink)
    out = a.out or os.path.splitext(a.img)[0] + "_px"
    outputs = {}
    nxt = []
    if frames is None:
        emit(verdict(probs, ["redraw the strip (see hints), then rerun: pixel.py run ..."], outputs, metrics))
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(os.path.join(out, "frames"))
    os.makedirs(os.path.join(out, "frames_x4"))
    for i, f in enumerate(frames):
        save(f, os.path.join(out, "frames", "%03d.png" % i))
        save(f, os.path.join(out, "frames_x4", "%03d.png" % i), 4)
    strip = np.concatenate(frames, 1)
    save(strip, os.path.join(out, "strip.png")); save(strip, os.path.join(out, "strip_x4.png"), 4)
    outputs.update({"frames": os.path.join(out, "frames"), "strip": os.path.join(out, "strip.png"),
                    "strip_x4": os.path.join(out, "strip_x4.png")})
    if extra.get("keyramp"):
        json.dump(extra["keyramp"], open(os.path.join(out, "keyramp.json"), "w"), indent=1)
        outputs["keyramp"] = os.path.join(out, "keyramp.json")
    if a.fps and len(frames) > 1:
        on = run_onion(os.path.join(out, "frames_x4"), a.fps, a.loop, os.path.join(out, "onion"))
        metrics["onion"] = {"result": on.get("result"), "issues": on.get("issues", [])[:8]}
        outputs["onion"] = os.path.join(out, "onion")
        json.dump(on, open(os.path.join(out, "onion.json"), "w"), indent=1)
        outputs["onion_json"] = os.path.join(out, "onion.json")
        if on.get("result") == "FAIL":
            for iss in on.get("issues", []):
                if iss.get("level") == "FAIL":
                    probs.append(P("FAIL", "ONION_" + iss.get("check", "?"), iss.get("frame_to"),
                                   f"{iss.get('point')} {iss.get('track')} {iss.get('value_px')}px", iss.get("hint", "")))
            nxt.append("look at onion/*_onion.png; redraw the strip (or fix registration with --anchor feet) and rerun")
    v = verdict(probs, nxt, outputs, metrics)
    if v["result"] != "FAIL" and not nxt:
        v["next_actions"] = [f"look at {outputs['strip_x4']} yourself", "pixel.py normals <assembled sheet>",
                             "pixel.py assemble --layout LAYOUT.json --out SHEET.png"]
    json.dump(v, open(os.path.join(out, "verdict.json"), "w"), indent=1)
    emit(v)


def cmd_verify(a):
    pal = load_palette(a.palette) if a.palette else []
    allowed = None
    if a.keys:
        kj = json.load(open(a.keys))
        allowed = [c for r in kj["keys"].values() for c in r] + kj.get("fixed", [])
    paths = sorted(glob.glob(os.path.join(a.path, "*.png"))) if os.path.isdir(a.path) else [a.path]
    probs = []
    for pth in paths:
        img = load(pth)
        for p in verify_img(img, [c[0] for c in pal], allowed):
            p["frame"] = os.path.basename(pth)
            probs.append(p)
    emit(verdict(probs, [] if not probs else ["fix each FAIL (hints), rerun verify"], {"checked": len(paths)}))


def cmd_keyramp(a):
    img = load(a.img)
    out, rep = keyramp_map(img, json.load(open(a.spec)))
    save(out, a.out)
    probs = []
    if rep["unmapped_pixels"]:
        probs.append(P("FAIL", "KEYRAMP", None, f"{rep['unmapped_pixels']} unmapped pixels", "extend the spec map"))
    if rep["ambiguous_pixels"]:
        probs.append(P("WARN", "KEYRAMP", None, f"{rep['ambiguous_pixels']} ambiguous pixels", "refine the spec"))
    emit(verdict(probs, [], {"out": a.out}, rep))


def fill_holes(m):
    """Fill enclosed holes of a boolean mask (flood from the border)."""
    H, W = m.shape
    outside = np.zeros_like(m)
    stack = [(y, x) for y in range(H) for x in (0, W - 1) if not m[y, x]] + \
            [(y, x) for x in range(W) for y in (0, H - 1) if not m[y, x]]
    for y, x in stack:
        outside[y, x] = True
    while stack:
        y, x = stack.pop()
        for yy, xx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= yy < H and 0 <= xx < W and not m[yy, xx] and not outside[yy, xx]:
                outside[yy, xx] = True
                stack.append((yy, xx))
    return ~outside


def dilate(m, r=1):
    for _ in range(r):
        up, dn, lf, rt = neighbours4(m)
        m = m | up | dn | lf | rt
    return m


def head_region(frame, skin_hexes, max_rows=22):
    """The head: the topmost sizeable skin cluster in the upper half, holes filled (eyes, mouth), plus its 1 px ring.
    Returns (mask, anchor (x, y) = top-centre of the skin, skin_mask) or None."""
    k = code_of(frame)
    sk = np.isin(k, [int(h.lstrip("#"), 16) for h in skin_hexes])
    a = frame[..., 3] > 0
    if not sk.any():
        return None
    ys = np.where(a.any(1))[0]
    top, bot = ys.min(), ys.max()
    lim = int(top + (bot - top) * 0.6)
    sk2 = sk.copy(); sk2[lim:] = False
    comps = [c for c in components(sk2) if len(c[0]) >= 12]
    if not comps:
        return None
    c = min(comps, key=lambda c: c[0].min())  # topmost
    m = np.zeros_like(sk); m[c] = True
    y0 = c[0].min()
    m[y0 + max_rows:] = False
    filled = fill_holes(m)
    region = dilate(filled, 1) & a
    row = c[1][c[0] <= y0 + 1]
    return region, (int(round((row.min() + row.max()) / 2)), int(y0)), filled


def cmd_head_extract(a):
    """Cut a canonical head (region + ring) out of one frame -> HEAD.png + HEAD.json {anchor}."""
    fr = load(a.frame)
    spec = json.load(open(a.keys))
    hr = head_region(fr, spec["keys"]["kskin"])
    if hr is None:
        emit(verdict([P("FAIL", "HEAD", None, "no skin head found", "pick a frame where the face is visible")], []))
    reg, anc, _ = hr
    ys, xs = np.where(reg)
    crop = np.zeros((ys.max() - ys.min() + 1, xs.max() - xs.min() + 1, 4), np.uint8)
    sub = fr[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    rm = reg[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    crop[rm] = sub[rm]
    save(crop, a.out)
    meta = {"anchor": [anc[0] - int(xs.min()), anc[1] - int(ys.min())], "from": a.frame}
    json.dump(meta, open(os.path.splitext(a.out)[0] + ".json", "w"))
    emit(verdict([], ["polish the head by hand (pixel edits), then pixel.py overlay"], {"head": a.out}, meta))


def _paste(out, ov, anc_ov, X, Y, cell_box, protect=None):
    y0c, y1c, x0c, x1c = cell_box
    for y in range(ov.shape[0]):
        for x in range(ov.shape[1]):
            if ov[y, x, 3] == 0:
                continue
            yy, xx = Y + y - anc_ov[1], X + x - anc_ov[0]
            if y0c <= yy < y1c and x0c <= xx < x1c:
                if protect is not None and protect[yy - y0c, xx - x0c]:
                    continue
                out[yy, xx] = ov[y, x]


def overlay_sheet(sheet, cw, ch, frames_facing, skin, heads=None, hair=None):
    """frames_facing: {(row, col): facing S|E|N|W|none}. heads/hair: {facing: (img, anchor)} (W = mirrored E).
    Heads replace the drawn head (erase the old head region, paste the canonical one; pixels of other parts that
    were drawn IN FRONT of the face, e.g. a bat, are kept). Hair goes on top at the same anchor."""
    out = sheet.copy()
    report = {"replaced": 0, "skipped": [], "anchors": {}}
    skin_codes = [int(h.lstrip("#"), 16) for h in skin]

    def get(lib, fac):
        if lib is None:
            return None
        if fac in lib:
            return lib[fac]
        if fac == "W" and "E" in lib:
            img, anc = lib["E"]
            return img[:, ::-1].copy(), (img.shape[1] - 1 - anc[0], anc[1])
        return None

    for (r, c), fac in sorted(frames_facing.items()):
        if fac == "none":
            continue
        box = (r * ch, (r + 1) * ch, c * cw, (c + 1) * cw)
        fr = out[box[0]:box[1], box[2]:box[3]].copy()
        if fr[..., 3].max() == 0:
            continue
        hr = head_region(fr, skin)
        if hr is None:
            report["skipped"].append([r, c, "no head"]); continue
        reg, anc, filled = hr
        report["anchors"][f"{r}:{c}"] = list(anc)
        hd = get(heads, fac)
        protect = None
        if hd is not None:
            k = code_of(fr)
            inside = filled & ~np.isin(k, skin_codes) & (fr[..., 3] > 0)
            # foreign pixels inside the face (not eyes/mouth: those are few and dark/white) = something in front
            foreign = inside & ~np.isin(k, [0x1a1626, 0xf4f4ee, 0x2a2638, 0xffffff])
            protect = dilate(foreign, 0) if foreign.sum() >= 3 else None
            cleared = fr.copy()
            er = reg & ~(protect if protect is not None else np.zeros_like(reg))
            cleared[er] = 0
            out[box[0]:box[1], box[2]:box[3]] = cleared
            img, a_ = hd
            _paste(out, img, a_, box[2] + anc[0], box[0] + anc[1], box, protect)
            report["replaced"] += 1
        hh = get(hair, fac)
        if hh is not None:
            img, a_ = hh
            _paste(out, img, a_, box[2] + anc[0], box[0] + anc[1], box, protect)
    return out, report


def load_lib(d):
    """DIR with S.png/E.png/N.png (+ .json {anchor}) -> {facing: (img, anchor)}"""
    lib = {}
    if not d or not os.path.isdir(d):
        return None
    for fac in ("S", "E", "N", "W"):
        p = os.path.join(d, fac + ".png")
        if os.path.exists(p):
            meta = json.load(open(os.path.join(d, fac + ".json")))
            lib[fac] = (load(p), tuple(meta["anchor"]))
    return lib


def cmd_overlay(a):
    """overlay SHEET --cell WxH --facing FACING.json --keys SPEC [--heads DIR] [--hair DIR] --out OUT.png
    FACING.json: {"rows": {"0": "S", "1": "E", ...}} or {"frames": {"r:c": "S"}}; unlisted = none."""
    cw, ch = (int(x) for x in a.cell.lower().split("x"))
    sheet = load(a.sheet)
    fj = json.load(open(a.facing))
    ff = {}
    cols = sheet.shape[1] // cw
    for r, fac in fj.get("rows", {}).items():
        for c in range(cols):
            ff[(int(r), c)] = fac
    for rc, fac in fj.get("frames", {}).items():
        r, c = rc.split(":"); ff[(int(r), int(c))] = fac
    skin = json.load(open(a.keys))["keys"]["kskin"]
    out, rep = overlay_sheet(sheet, cw, ch, ff, skin, load_lib(a.heads), load_lib(a.hair))
    save(out, a.out)
    probs = [P("WARN", "HEAD", f"{r}:{c}", why, "frame keeps its drawn head") for r, c, why in rep["skipped"]]
    emit(verdict(probs, ["look at the result x4"], {"out": a.out}, {"replaced": rep["replaced"]}))


def head_height(frames, skin):
    hs = []
    for f in frames:
        hr = head_region(f, skin)
        if hr:
            ys = np.where(hr[2])[0]
            hs.append(ys.max() - ys.min() + 1)
    return float(np.median(hs)) if hs else None


def cmd_normals(a):
    img = load(a.img)
    out = a.out or os.path.splitext(a.img)[0] + "_n.png"
    save(normal_map(img, a.strength, a.bevel), out)
    emit(verdict([], [], {"normal": out}))


def cmd_emissive(a):
    img = load(a.img)
    out = a.out or os.path.splitext(a.img)[0] + "_e.png"
    m, n = emissive_mask(img, a.colours.split(","))
    save(m, out)
    emit(verdict([], [], {"emissive": out}, {"emissive_pixels": n}))


def cmd_assemble(a):
    """LAYOUT: {"cell":[w,h], "columns": C, "rows": [{"frames_dir": D, "mirror": false, "repeat_from": null}, ...]}"""
    lay = json.load(open(a.layout))
    cw, ch = lay["cell"]
    rows = lay["rows"]
    C = lay.get("columns") or max(len(glob.glob(os.path.join(r["frames_dir"], "*.png"))) for r in rows)
    sheet = np.zeros((ch * len(rows), cw * C, 4), np.uint8)
    probs = []
    base = os.path.dirname(os.path.abspath(a.layout))
    for ri, r in enumerate(rows):
        d = r["frames_dir"] if os.path.isabs(r["frames_dir"]) else os.path.join(base, r["frames_dir"])
        fs = sorted(glob.glob(os.path.join(d, "*.png")))
        if r.get("frames"):
            fs = fs[:r["frames"]]
        if not fs:
            probs.append(P("FAIL", "ASSEMBLE", ri, f"no frames in {d}", "run pixel.py run first"))
            continue
        for ci, f in enumerate(fs[:C]):
            im = load(f)
            if r.get("mirror"):
                im = im[:, ::-1]
            if im.shape[:2] != (ch, cw):
                probs.append(P("FAIL", "ASSEMBLE", ri, f"{f} is {im.shape[1]}x{im.shape[0]}", "cell size mismatch"))
                continue
            sheet[ri * ch:(ri + 1) * ch, ci * cw:(ci + 1) * cw] = im
    save(sheet, a.out)
    emit(verdict(probs, ["pixel.py normals " + a.out], {"sheet": a.out}, {"rows": len(rows), "columns": C}))


def kmeans_lab(lab, w, k, iters=40, seed=1):
    rng = np.random.default_rng(seed)
    # k-means++ init
    cent = [lab[rng.choice(len(lab), p=w / w.sum())]]
    for _ in range(1, k):
        d = np.min([((lab - c) ** 2).sum(1) for c in cent], 0) * w
        if d.sum() <= 0:
            break
        cent.append(lab[rng.choice(len(lab), p=d / d.sum())])
    cent = np.array(cent)
    for _ in range(iters):
        lab_ = ((lab[:, None, :] - cent[None]) ** 2).sum(-1).argmin(1)
        new = np.array([np.average(lab[lab_ == j], axis=0, weights=w[lab_ == j]) if (lab_ == j).any() else cent[j]
                        for j in range(len(cent))])
        if np.allclose(new, cent, atol=1e-5):
            break
        cent = new
    return cent, lab_


def extract_colours(imgs, k):
    """Representative drawn colours of native-grid frames: weighted k-means in OKLab, returned as the nearest real
    pixel colour of each cluster (so the palette is colours the drawing actually uses)."""
    px = np.concatenate([i[..., :3][i[..., 3] > 0] for i in imgs])
    uniq, cnt = np.unique(px, axis=0, return_counts=True)
    lab = srgb_to_oklab(uniq)
    cent, lbl = kmeans_lab(lab, cnt.astype(float), k)
    out = []
    for j in range(len(cent)):
        m = lbl == j
        if not m.any():
            continue
        idx = np.where(m)[0]
        best = idx[((lab[idx] - cent[j]) ** 2).sum(1).argmin()]
        out.append((rgb2hex(uniq[best]), int(cnt[m].sum()), float(cent[j][0])))
    return sorted(out, key=lambda t: -t[1])


def cmd_extract(a):
    """Native-grid downsample of the frames (no palette snap) -> the drawing's own colours (k-means)."""
    src = load(a.img)
    mask = chroma_key(src)
    boxes = split_source(mask, a.frames, a.cols) or [(0, src.shape[0], 0, src.shape[1])]
    smalls = []
    for (y0, y1, x0, x1) in boxes:
        c, mk = src[y0:y1, x0:x1], mask[y0:y1, x0:x1]
        g = frame_grid(c, mk)
        p = a.pitch or (((g[0][0] + g[1][0]) / 2) if g else 1)
        px_, py_ = _edge_profiles(c[..., :3], mk)
        smalls.append(downsample(c, mk, p, phase(px_, p), phase(py_, p)))
    cols = extract_colours(smalls, a.k)
    if a.swatch:
        sw = np.zeros((24, 24 * len(cols), 4), np.uint8)
        for i, (h, _, _) in enumerate(cols):
            sw[:, i * 24:(i + 1) * 24, :3] = hex2rgb(h); sw[:, i * 24:(i + 1) * 24, 3] = 255
        save(sw, a.swatch, 2)
    emit(verdict([], ["assign each colour to a key tone or fixed in a keyramp spec; use the spec colours as --only"],
                 {"swatch": a.swatch}, {"colours": [{"hex": h, "pixels": n, "L": round(L, 3)} for h, n, L in cols]}))


def cmd_doctor(a):
    probs = []
    if not os.path.exists(ONION):
        probs.append(P("WARN", "ONION", None, "onion.py missing", "clone game-tools fully"))
    v = verdict(probs, ["python3 pixel.py selftest"], {"onion": ONION},
                {"numpy": np.__version__, "pillow": Image.__version__, "python": sys.version.split()[0]})
    emit(v)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("doctor"); s.set_defaults(fn=cmd_doctor)
    s = sp.add_parser("run"); s.set_defaults(fn=cmd_run)
    s.add_argument("img"); s.add_argument("--frames", type=int, default=1); s.add_argument("--palette", required=True)
    s.add_argument("--only"); s.add_argument("--cell", default="48x48"); s.add_argument("--pivot", default="24,44")
    s.add_argument("--height", type=float); s.add_argument("--pitch", type=float); s.add_argument("--key", default="#00ff00")
    s.add_argument("--outline", default="auto", choices=["auto", "keep", "add"])
    s.add_argument("--outline-colour", default="#1a1626"); s.add_argument("--anchor", default="body", choices=["body", "feet"])
    s.add_argument("--airborne", action="store_true"); s.add_argument("--keyramp"); s.add_argument("--mirror", action="store_true")
    s.add_argument("--fps", type=int); s.add_argument("--loop", action="store_true"); s.add_argument("--out")
    s.add_argument("--cols", type=int, help="frames per row when the strip is drawn in several rows")
    s.add_argument("--norm-height", type=int, help="drop redundant body rows until the median frame is this tall")
    s.add_argument("--norm-ratio", type=float, help="drop this fraction of the median height (non-standing strips)")
    s.add_argument("--body-shrink", type=float, help="drop this fraction of the BODY rows (below the head); scale-free "
                   "across poses, needs --keyramp (head = the kskin cluster)")
    s = sp.add_parser("extract"); s.set_defaults(fn=cmd_extract)
    s.add_argument("img"); s.add_argument("--frames", type=int, default=1); s.add_argument("--cols", type=int)
    s.add_argument("--k", type=int, default=24); s.add_argument("--pitch", type=float); s.add_argument("--swatch")
    s = sp.add_parser("verify"); s.set_defaults(fn=cmd_verify)
    s.add_argument("path"); s.add_argument("--palette"); s.add_argument("--keys"); s.add_argument("--cell")
    s = sp.add_parser("keyramp"); s.set_defaults(fn=cmd_keyramp)
    s.add_argument("img"); s.add_argument("--spec", required=True); s.add_argument("--out", required=True)
    s = sp.add_parser("overlay"); s.set_defaults(fn=cmd_overlay)
    s.add_argument("sheet"); s.add_argument("--cell", required=True); s.add_argument("--facing", required=True)
    s.add_argument("--keys", required=True); s.add_argument("--heads"); s.add_argument("--hair"); s.add_argument("--out", required=True)
    s = sp.add_parser("head-extract"); s.set_defaults(fn=cmd_head_extract)
    s.add_argument("frame"); s.add_argument("--keys", required=True); s.add_argument("--out", required=True)
    s = sp.add_parser("normals"); s.set_defaults(fn=cmd_normals)
    s.add_argument("img"); s.add_argument("--out"); s.add_argument("--strength", type=float, default=1.0)
    s.add_argument("--bevel", type=int, default=3)
    s = sp.add_parser("emissive"); s.set_defaults(fn=cmd_emissive)
    s.add_argument("img"); s.add_argument("--colours", required=True); s.add_argument("--out")
    s = sp.add_parser("assemble"); s.set_defaults(fn=cmd_assemble)
    s.add_argument("--layout", required=True); s.add_argument("--out", required=True)
    s = sp.add_parser("selftest"); s.set_defaults(fn=lambda a: __import__("selftest").main())
    a = ap.parse_args()
    if a.cmd == "selftest":
        sys.path.insert(0, HERE)
    a.fn(a)


if __name__ == "__main__":
    main()
