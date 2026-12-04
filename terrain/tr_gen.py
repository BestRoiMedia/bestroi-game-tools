"""terrain gen: SPEC.json -> heightmap (RAW/PNG16/npy), splats, flow/slope/curvature maps, masks, features, gates.
Runs in the shared venv (numpy/scipy/skimage). Blender mesh/render is driven from terrain.py.

Conventions (also written into terrain.json):
  spec/world points are [x, z] metres, Unity axes: x = east, z = north, y = up. Grid row = z / cell, col = x / cell.
  heightmap.raw: uint16 little-endian, row 0 = z 0 (south) = Unity TerrainData heights[0, *]; import with Flip OFF.
  *.png maps are north-up images (image row 0 = north = max z), i.e. vertically flipped vs RAW/npy.
  height world y = raw / 65535 * height_m.
"""
import json, os, math
import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree
from PIL import Image
import tr_noise as N

DEFAULT_SPLAT = [
    {"name": "grass", "color": [0.36, 0.42, 0.18], "base": True, "when": {"slope": [None, 28, 6]}},
    {"name": "dirt", "color": [0.40, 0.31, 0.21], "when": {"flow": [1.6, None, 0.6]}, "force": {"road": 1.0, "pad": 0.7}},
    {"name": "rock", "color": [0.42, 0.40, 0.37], "when": {"slope": [33, None, 6]}},
    {"name": "sand", "color": [0.55, 0.50, 0.40], "when": {"dist_water": [None, 1.5, 1.5]}},
]


class SpecError(Exception):
    pass


def P(code, where, detail, fix):
    return {"code": code, "where": where, "detail": detail, "fix": fix}


# ------------------------------------------------------------------------------------------------ geometry
def catmull(pts, per_seg=8):
    pts = np.asarray(pts, float)
    if len(pts) < 3:
        return pts
    p = np.vstack([pts[0], pts, pts[-1]]); out = []
    for i in range(1, len(p) - 2):
        p0, p1, p2, p3 = p[i - 1], p[i], p[i + 1], p[i + 2]
        for t in np.linspace(0, 1, per_seg, endpoint=False):
            t2, t3 = t * t, t * t * t
            out.append(0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2 + (-p0 + 3 * p1 - 3 * p2 + p3) * t3))
    out.append(pts[-1])
    return np.array(out)


def resample(poly, step):
    poly = np.asarray(poly, float)
    seg = np.hypot(*np.diff(poly, axis=0).T); s = np.concatenate([[0], np.cumsum(seg)])
    if s[-1] <= 0:
        return poly[:1], np.zeros(1)
    t = np.arange(0, s[-1], step); t = np.append(t, s[-1])
    return np.stack([np.interp(t, s, poly[:, 0]), np.interp(t, s, poly[:, 1])], 1), t


class Grid:
    def __init__(self, size, world_m):
        self.n = size; self.world = float(world_m); self.cell = self.world / (size - 1)
        ax = np.arange(size) * self.cell
        self.X, self.Z = np.meshgrid(ax, ax)          # [row=z, col=x]
        self.pts = np.stack([self.X.ravel(), self.Z.ravel()], 1)

    def sample(self, h, xz):
        xz = np.asarray(xz, float)
        c = np.clip(xz[:, 0] / self.cell, 0, self.n - 1.0001); r = np.clip(xz[:, 1] / self.cell, 0, self.n - 1.0001)
        return ndi.map_coordinates(h, [r, c], order=1, mode='nearest')

    def to_rc(self, xz):
        return (int(round(np.clip(xz[1] / self.cell, 0, self.n - 1))), int(round(np.clip(xz[0] / self.cell, 0, self.n - 1))))


def poly_field(grid, samples, reach):
    """Nearest sample index + distance for every cell within reach (others: idx=-1, dist=inf)."""
    tree = cKDTree(samples)
    d, i = tree.query(grid.pts, distance_upper_bound=reach)
    i = np.where(np.isfinite(d), i, -1)
    return d.reshape(grid.n, grid.n), i.reshape(grid.n, grid.n)


def auto_route(grid, cost, a, b, smooth_m=6.0):
    from skimage.graph import route_through_array
    path, _ = route_through_array(cost, grid.to_rc(a), grid.to_rc(b), fully_connected=True, geometric=True)
    xz = np.array([[c * grid.cell, r * grid.cell] for r, c in path], float)
    xz, _ = resample(xz, grid.cell)
    sig = max(1.0, smooth_m / grid.cell)
    sm = np.stack([ndi.gaussian_filter1d(xz[:, 0], sig, mode='nearest'), ndi.gaussian_filter1d(xz[:, 1], sig, mode='nearest')], 1)
    sm[0], sm[-1] = xz[0], xz[-1]
    return sm


def feature_path(grid, f, cost=None):
    if f.get('path'):
        pts = np.asarray(f['path'], float)
        return catmull(pts, 12) if f.get('spline', True) else pts
    if f.get('route') == 'auto' and f.get('from') and f.get('to'):
        if cost is None:
            raise SpecError('%s: auto route needs a cost field' % f.get('name'))
        via = [f['from']] + list(f.get('via', [])) + [f['to']]
        out = []
        for a, b in zip(via[:-1], via[1:]):
            seg = auto_route(grid, cost, a, b, f.get('smooth_m', 8.0))
            out.append(seg if not out else seg[1:])
        return np.vstack(out)
    raise SpecError('%s: give "path": [[x,z],...] or "route": "auto" with "from"/"to"' % f.get('name', 'feature'))


def meander(poly, amp_m, scale_m, seed, step=1.0):
    """Offset a path sideways by smooth 1D noise (natural creek bends); ends stay put."""
    smp, s = resample(poly, step)
    if len(smp) < 4 or not amp_m:
        return smp
    tan = np.gradient(smp, axis=0); tan /= np.linalg.norm(tan, axis=1, keepdims=True) + 1e-9
    nrm = np.stack([-tan[:, 1], tan[:, 0]], 1)
    pn = N.Perlin(seed)
    off = sum(pn(s / (scale_m / 2 ** o), np.full_like(s, 3.7 + o)) * 0.5 ** o for o in range(3)) * amp_m
    taper = N.smoothstep(0, min(40.0, s[-1] / 4), s) * N.smoothstep(0, min(40.0, s[-1] / 4), s[-1] - s)
    return smp + nrm * (off * taper)[:, None]


def box_sdf(grid, center, size, rot_deg):
    cx, cz = center; hx, hz = size[0] / 2.0, size[1] / 2.0; a = math.radians(rot_deg)
    dx = grid.X - cx; dz = grid.Z - cz
    lx = dx * math.cos(a) + dz * math.sin(a); lz = -dx * math.sin(a) + dz * math.cos(a)
    qx = np.abs(lx) - hx; qz = np.abs(lz) - hz
    out = np.hypot(np.maximum(qx, 0), np.maximum(qz, 0)); ins = np.minimum(np.maximum(qx, qz), 0)
    return out + ins


def window(v, lo, hi, soft):
    w = np.ones_like(v, dtype=float); soft = max(float(soft or 0), 1e-6)
    if lo is not None:
        w *= N.smoothstep(lo - soft * 0.5, lo + soft * 0.5, v)
    if hi is not None:
        w *= 1 - N.smoothstep(hi - soft * 0.5, hi + soft * 0.5, v)
    return w


def load_mask_image(path, n):
    im = Image.open(path).convert('F') if not path.endswith('.npy') else None
    a = np.load(path).astype(float) if im is None else np.asarray(im, float)
    if a.max() > 1.0:
        a = a / (65535.0 if a.max() > 255 else 255.0)
    if a.shape != (n, n):
        a = np.asarray(Image.fromarray(a.astype(np.float32)).resize((n, n), Image.BILINEAR))
    return np.flipud(a) if im is not None else a   # images are north-up


# ------------------------------------------------------------------------------------------------ generation
def validate(spec):
    n = int(spec.get('size', 513))
    if n < 33 or ((n - 1) & (n - 2)) != 0:
        raise SpecError('size %d must be 2^n+1 (33, 65, 129, 257, 513, 1025, 2049, 4097) for Unity terrain' % n)
    if float(spec.get('world_m', 0)) <= 0 or float(spec.get('height_m', 0)) <= 0:
        raise SpecError('world_m and height_m must be > 0')
    return n


def base_height(spec, grid, seed):
    h = np.zeros((grid.n, grid.n))
    for li, L in enumerate(spec.get('layers', [{"type": "fbm", "scale_m": grid.world / 2, "amp_m": spec['height_m'] * 0.5}])):
        X, Z = grid.X, grid.Z
        w = L.get('warp')
        if w:
            X, Z = N.warp_coords(X, Z, seed + 31 * li, w.get('amp_m', 30), w.get('scale_m', 200), w.get('octaves', 3))
        n = N.fractal(X, Z, seed + li * 1013, L.get('type', 'fbm'), L.get('octaves', 6), L.get('scale_m', 200),
                      L.get('lacunarity', 2.0), L.get('gain', 0.5), L.get('sharpness', 2.0))
        if L.get('contrast'):
            n = np.clip((n - 0.5) * L['contrast'] + 0.5, 0, 1)
        v = n * L.get('amp_m', 50) + L.get('offset_m', 0)
        m = L.get('mask')
        if m:
            ref = h if m.get('by', 'height') == 'height' else None
            v *= window(ref, m.get('min'), m.get('max'), m.get('soft', 10)) if ref is not None else 1
        h += v
    return h


def grade_valley_floor(grid, h, s):
    """Valley floor climbs steadily from its mouth at <= floor_grade: humps are cut, pits (e.g. where side valleys
    stacked their depth) are filled. Whole cross-section moves with the floor, fading out up the walls."""
    poly = catmull(s['path'], 16); smp, _ = resample(poly, grid.cell * 0.5)
    half = s.get('width_m', 100) / 2.0; floor = s.get('floor_m', 0) / 2.0
    d, idx = poly_field(grid, smp, 1e9)
    fl = np.full(len(smp), np.inf)
    near = d <= floor + grid.cell * 2
    np.minimum.at(fl, idx[near], h[near])
    ok = np.isfinite(fl)
    if not ok.any():
        return h
    fl = np.interp(np.arange(len(smp)), np.where(ok)[0], fl[ok])
    fl = ndi.gaussian_filter1d(fl, max(1.0, 10.0 / (grid.cell * 0.5)), mode='nearest')
    mouth = s.get('mouth', 'start' if fl[0] <= fl[-1] else 'end')
    order = np.arange(len(fl)) if mouth == 'start' else np.arange(len(fl))[::-1]
    g = s['floor_grade'] * grid.cell * 0.5; gmin = s.get('floor_min_grade', 0.004) * grid.cell * 0.5
    F = fl.copy(); prev = fl[order[0]]
    for i in order[1:]:
        F[i] = float(np.clip(fl[i], prev + gmin, prev + g)); prev = F[i]
    delta = fl - F
    wv = 1 - N.smoothstep(0, 1, np.clip((d - floor) / (half * s.get('floor_reach', 0.6)), 0, 1))
    return h - delta[idx] * wv


def apply_shapes(spec, grid, h):
    h = _apply_shapes(spec, grid, h)
    for s in spec.get('shapes', []):
        if s.get('type') == 'valley' and s.get('floor_grade'):
            h = grade_valley_floor(grid, h, s)
    return h


def _apply_shapes(spec, grid, h):
    for s in spec.get('shapes', []):
        t = s.get('type')
        if t == 'valley':
            poly = catmull(s['path'], 16); smp, _ = resample(poly, grid.cell * 0.5)
            half = s.get('width_m', 100) / 2.0; floor = s.get('floor_m', 0) / 2.0
            d, _ = poly_field(grid, smp, half + floor + 1)
            d = np.where(np.isfinite(d), d, 1e9)
            u = np.clip((d - floor) / half, 0, 1)
            prof = (1 - u) ** s.get('power', 1.6) if s.get('profile', 'v') == 'v' else 1 - N.smoothstep(0, 1, u)
            depth = s.get('depth_m', 50)
            if s.get('depth_end_m') is not None:     # deepen/shallow along the path (e.g. hollow mouth deeper)
                _, idx = poly_field(grid, smp, 1e9)
                tt = idx / max(1, len(smp) - 1)
                depth = depth + (s['depth_end_m'] - depth) * tt
            h = h - depth * prof
            if s.get('soften'):          # calm the noise on the valley floor (room for creek, road, houses)
                sm = ndi.gaussian_filter(h, s.get('soften_m', 20) / grid.cell)
                w = s['soften'] * (1 - N.smoothstep(0, 1, np.clip((d - floor) / (half * s.get('soften_reach', 0.5)), 0, 1)))
                h = h * (1 - w) + sm * w
        elif t == 'ramp':
            a = np.asarray(s['from'], float); b = np.asarray(s['to'], float); ab = b - a
            tt = np.clip(((grid.X - a[0]) * ab[0] + (grid.Z - a[1]) * ab[1]) / (ab @ ab), 0, 1)
            h = h + tt * s.get('rise_m', 20)
        elif t == 'plateau':
            d = np.hypot(grid.X - s['center'][0], grid.Z - s['center'][1])
            w = 1 - N.smoothstep(s.get('radius_m', 40), s.get('radius_m', 40) + s.get('falloff_m', 20), d)
            h = h * (1 - w) + np.maximum(h, s.get('height_m', 50)) * w if s.get('mode', 'raise') == 'raise' else h * (1 - w) + s['height_m'] * w
        elif t == 'mask':
            m = load_mask_image(s['image'], grid.n)
            if s.get('op', 'add') == 'add':
                h = h + m * s.get('amp_m', 10)
            elif s['op'] == 'flatten':
                h = h * (1 - m) + s.get('height_m', float(np.median(h))) * m
            elif s['op'] == 'mul':
                h = h * (1 - m * (1 - s.get('factor', 0.5)))
        elif t == 'edge_rise':                                    # lift map borders (closes a hollow)
            e = np.minimum.reduce([grid.X, grid.Z, grid.world - grid.X, grid.world - grid.Z])
            sides = s.get('sides', 'nsew')
            dd = []
            if 'w' in sides: dd.append(grid.X)
            if 'e' in sides: dd.append(grid.world - grid.X)
            if 's' in sides: dd.append(grid.Z)
            if 'n' in sides: dd.append(grid.world - grid.Z)
            e = np.minimum.reduce(dd) if dd else e
            h = h + s.get('rise_m', 30) * (1 - N.smoothstep(0, s.get('width_m', 80), e))
        else:
            raise SpecError('unknown shape type %r (valley, ramp, plateau, mask, edge_rise)' % t)
    return h


def soften_edit(h, new, cell, sigma_m=1.2):
    """Round the kinks of an edit (bank toes/tops) without touching the untouched terrain."""
    ch = new - h
    m = ndi.gaussian_filter((np.abs(ch) > 1e-4).astype(float), sigma_m / cell)
    return new * (1 - 0.6 * m) + ndi.gaussian_filter(new, sigma_m / cell) * 0.6 * m


def carve_road(grid, h, f, protect, seed):
    poly = feature_path(grid, f)
    smp, s = resample(poly, grid.cell * 0.5)
    half = f.get('width_m', 4.5) / 2.0; sh = f.get('shoulder_m', 4.0)
    th = grid.sample(h, smp)
    sig = max(1.0, f.get('grade_smooth_m', 24.0) / (grid.cell * 0.5))
    T = ndi.gaussian_filter1d(th, sig, mode='nearest')
    g = f.get('max_grade', 0.12) * 0.95; ds = grid.cell * 0.5
    mc = f.get('max_cut_m', 4.0); mf = f.get('max_fill_m', 3.0)
    for _ in range(4):                      # grade limiter (forward/backward clamp), within max cut/fill of the ground
        for i in range(1, len(T)):
            T[i] = np.clip(T[i], T[i - 1] - g * ds, T[i - 1] + g * ds)
        for i in range(len(T) - 2, -1, -1):
            T[i] = np.clip(T[i], T[i + 1] - g * ds, T[i + 1] + g * ds)
        T = np.clip(T, th - mc, th + mf)
    f['_cutfill'] = (float((th - T).max()), float((T - th).max()))
    tb = math.tan(math.radians(f.get('bank_deg', 32)))
    d, idx = poly_field(grid, smp, half + sh + f.get('max_bank_m', 40))
    inside = idx >= 0
    tgt = np.where(inside, T[np.clip(idx, 0, None)], h)
    core = inside & (d <= half)
    x = np.where(inside, np.maximum(0, d - half - sh), 0)     # flat shoulder, then cut/fill banks at bank_deg
    new = np.where(inside, tgt + np.clip(h - tgt, -x * tb, x * tb), h)
    new = soften_edit(h, new, grid.cell)
    # keep earlier features (pads) where protected, except the road core itself wins
    new = np.where(core, new, new * (1 - protect) + h * protect)
    mask = np.where(inside, 1 - N.smoothstep(half - 0.5 * grid.cell, half + 0.5 * grid.cell, d), 0)
    return new, mask, smp, T, half


def carve_river(grid, h, f, protect):
    cost = None
    if f.get('route') == 'auto':
        lo, hi = np.percentile(h, 1), np.percentile(h, 99)
        hn = (h - lo) / (hi - lo + 1e-9)
        cost = 1 + f.get('height_cost', 400.0) * hn ** 2
    poly = feature_path(grid, f, cost)
    smp, s = resample(poly, grid.cell * 0.5)
    th = grid.sample(ndi.minimum_filter(h, size=3), smp)
    th = ndi.gaussian_filter1d(th, max(1.0, f.get('bed_smooth_m', 6.0) / (grid.cell * 0.5)), mode='nearest')
    if th[0] < th[-1]:
        flip = True; th = th[::-1]
    else:
        flip = False
    depth = f.get('depth_m', 1.2); wd = f.get('water_depth_m', depth * 0.6)
    bed = np.minimum.accumulate(th) - depth
    bed -= np.linspace(0, f.get('min_drop_m', 0.5), len(bed))       # guarantee downhill flow
    if flip:
        bed = bed[::-1]
    half = f.get('width_m', 5) / 2.0; bank = f.get('bank_m', 5)
    d, idx = poly_field(grid, smp, half + bank + f.get('max_bank_m', 25))
    inside = idx >= 0
    B = np.where(inside, bed[np.clip(idx, 0, None)], 0)
    u = np.clip(d / half, 0, 1)
    chan = B + depth * 0.85 * u ** 2
    tb = math.tan(math.radians(f.get('bank_deg', 35)))
    carved = np.where(d <= half, chan, B + depth * 0.85 + np.maximum(d - half, 0) * tb * (0.35 + 0.65 * N.smoothstep(0, bank, d - half)))
    new = np.where(inside, np.minimum(h, carved), h)
    # banks don't eat pads/roads (only the wetted channel cuts through them: fords / PAD_OVERLAPS)
    new = np.where(d <= half, new, new * (1 - protect) + h * protect)
    level = np.where(inside, B + wd, np.nan)
    wet = inside & (d <= half + grid.cell) & (new < level)          # water stays in its channel
    return new, wet, np.where(wet, level, np.nan), smp, bed + wd, half


def flatten_pad(grid, h, p):
    sd = box_sdf(grid, p['center'], p.get('size_m', [12, 10]), p.get('rot_deg', 0))
    core = sd <= 0
    ht = p.get('height_m', 'auto')
    tgt = float(np.median(h[core])) if ht == 'auto' or ht is None else float(ht)
    if ht == 'auto' and p.get('_road_y') is not None:     # pads along a road stay near road level (driveable)
        tgt = float(np.clip(tgt, p['_road_y'] - p.get('max_above_road_m', 1.5), p['_road_y'] + p.get('max_above_road_m', 1.5)))
    if ht == 'auto' and p.get('bias_m'):
        tgt += p['bias_m']
    b = p.get('blend_m', 8); tb = math.tan(math.radians(p.get('bank_deg', 30)))
    x = np.maximum(sd - p.get('apron_m', 1.0), 0)
    banked = tgt + np.clip(h - tgt, -x * tb, x * tb)            # cut/fill banks no steeper than bank_deg
    w = 1 - N.smoothstep(0, b, sd)                               # plus a soft blend for the first metres
    new = banked * (1 - w) + tgt * w
    new = np.where(sd <= 0, tgt, soften_edit(h, new, grid.cell))
    return new, core, w, tgt


def compute_splat(spec, grid, h, fields):
    layers = spec.get('splat', {}).get('layers', DEFAULT_SPLAT)
    rng_seed = spec.get('seed', 1)
    W = []
    for li, L in enumerate(layers):
        w = np.full(h.shape, float(L.get('weight', 1.0)))
        for k, rule in (L.get('when') or {}).items():
            if k not in fields:
                raise SpecError('splat layer %s: unknown field %r (have %s)' % (L['name'], k, ', '.join(sorted(fields))))
            lo, hi, soft = (list(rule) + [None, None, 1.0])[:3]
            w = w * window(fields[k], lo, hi, soft)
        nz = L.get('noise')
        if nz:
            n = N.fractal(grid.X, grid.Z, rng_seed + 500 + li, 'fbm', 4, nz.get('scale_m', 30))
            w = w * np.clip(1 - nz.get('amount', 0.5) + (n - 0.5) * 2 * nz.get('amount', 0.5) + nz.get('amount', 0.5) * 0.0, 0, None)
        for mk, s in (L.get('force') or {}).items():
            w = np.maximum(w, fields[mk] * s)
        if L.get('base'):
            w = w + 1e-3
        W.append(w)
    W = np.stack(W, -1)
    # forced layers suppress others under their masks
    for li, L in enumerate(layers):
        for mk, s in (L.get('force') or {}).items():
            m = fields[mk] * s
            for lj in range(len(layers)):
                if lj != li:
                    W[..., lj] *= (1 - m)
    W = W / np.maximum(W.sum(-1, keepdims=True), 1e-9)
    return layers, W


def albedo(layers, W, grid, seed, h, slope):
    col = np.zeros(h.shape + (3,))
    for li, L in enumerate(layers):
        c = np.asarray(L.get('color', [0.5, 0.5, 0.5]), float)
        n = N.fractal(grid.X, grid.Z, seed + 900 + li, 'fbm', 5, L.get('tex_scale_m', 6.0))
        n2 = N.fractal(grid.X, grid.Z, seed + 950 + li, 'fbm', 3, 40.0)
        var = 0.78 + 0.44 * n * 0.6 + 0.44 * n2 * 0.4
        col += W[..., li:li + 1] * c[None, None, :] * var[..., None]
    return np.clip(col, 0, 1)


def hillshade(h, cell, az=315, alt=40):
    gx, gz = N.gradient(h, cell)
    out = 0
    for a, wgt in ((az, 0.6), (az - 60, 0.2), (az + 60, 0.2)):
        azr = math.radians(a); altr = math.radians(alt)
        lx, lz, ly = math.cos(altr) * math.sin(azr), math.cos(altr) * math.cos(azr), math.sin(altr)
        n = np.stack([-gx, np.ones_like(h), -gz], -1); n /= np.linalg.norm(n, axis=-1, keepdims=True)
        out = out + wgt * np.clip(n[..., 0] * lx + n[..., 1] * ly + n[..., 2] * lz, 0, 1)
    return out


def save_png8(path, a, mode=None):
    a = np.flipud(a)
    if a.dtype != np.uint8:
        a = (np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8)
    Image.fromarray(a, mode).save(path)


def generate(spec, out, spec_dir='.'):
    n = validate(spec)
    seed = int(spec.get('seed', 1))
    grid = Grid(n, spec['world_m'])
    os.makedirs(out, exist_ok=True)
    problems = []
    for s in spec.get('shapes', []):
        if s.get('image') and not os.path.isabs(s['image']):
            s['image'] = os.path.join(spec_dir, s['image'])
    h = base_height(spec, grid, seed)
    h = apply_shapes(spec, grid, h)
    tr = spec.get('terrace')
    if tr:
        lo, hi = h.min(), h.max(); h01 = (h - lo) / (hi - lo + 1e-9)
        h = lo + N.terrace(h01, tr.get('steps', 8), tr.get('strength', 0.3), tr.get('sharp', 0.5)) * (hi - lo)
    er = spec.get('erosion', {})
    stats = {}
    if er.get('stream_power'):
        sp = dict(er['stream_power']); h0 = h.copy()
        h = N.stream_power(h, grid.cell, **sp)
        stats['stream_power_mean_change_m'] = round(float(np.abs(h - h0).mean()), 3)
    if er.get('hydraulic'):
        hy = dict(er['hydraulic']); h0 = h.copy()
        h = N.hydraulic(h, grid.cell, seed=seed, **hy)
        stats['hydraulic_mean_change_m'] = round(float(np.abs(h - h0).mean()), 3)
    if er.get('thermal'):
        th = er['thermal']
        h = N.thermal(h, grid.cell, th.get('iterations', 20), th.get('talus_deg', 36), th.get('rate', 0.5))
    if er.get('smooth_m'):
        h = ndi.gaussian_filter(h, er['smooth_m'] / grid.cell)

    # route rivers, then roads (avoiding rivers) on the eroded terrain; pads may sit "along" a road;
    # carve order: pads -> roads (protecting pads) -> rivers (cut fords through roads)
    river_paths = []
    for f in spec.get('rivers', []):
        f = dict(f)
        if f.get('route') == 'auto':
            lo, hi = np.percentile(h, 1), np.percentile(h, 99); hn = (h - lo) / (hi - lo + 1e-9)
            f['path'] = feature_path(grid, f, 1 + f.get('height_cost', 400.0) * hn ** 2).tolist(); f['spline'] = False
            f.pop('route', None)
        if f.get('meander'):
            mz = f['meander']
            base = np.asarray(catmull(f['path'], 12) if f.get('spline', True) else f['path'], float)
            f['path'] = meander(base, mz.get('amp_m', 5), mz.get('scale_m', 50), seed + 77).tolist(); f['spline'] = False
        river_paths.append(f)
    wd_pre = None
    if river_paths:
        allr = np.vstack([resample(np.asarray(catmull(f['path'], 12) if f.get('spline', True) else f['path']), grid.cell * 0.5)[0] for f in river_paths])
        dd, _ = cKDTree(allr).query(grid.pts); wd_pre = dd.reshape(n, n) - max(f.get('width_m', 5) for f in river_paths) / 2
    road_paths = {}
    for f in spec.get('roads', []):
        f = dict(f)
        if f.get('route') == 'auto':
            sl = N.slope_deg(h, grid.cell)
            g = np.tan(np.radians(sl)) / max(f.get('max_grade', 0.12), 1e-3)
            cost = 1 + f.get('slope_cost', 4.0) * g ** 2
            if wd_pre is not None:
                cost = cost + f.get('water_cost', 30.0) * (1 - N.smoothstep(0, f.get('avoid_water_m', 8), wd_pre))
            f['path'] = feature_path(grid, f, cost).tolist(); f['spline'] = False; f.pop('route', None)
        road_paths[f.get('name', 'road_%d' % len(road_paths))] = f

    # carve order: roads -> pads (beside the finished road, never editing it) -> rivers (cut fords)
    protect = np.zeros_like(h)
    road_mask = np.zeros_like(h); road_keep = np.zeros_like(h); roads_out = []; road_T = {}
    for name, f in road_paths.items():
        h, m, smp, T, half = carve_road(grid, h, f, protect, seed)
        road_mask = np.maximum(road_mask, m)
        d_, i_ = poly_field(grid, smp, half + f.get('shoulder_m', 1.0) + grid.cell)
        road_keep = np.maximum(road_keep, np.where(i_ >= 0, 1 - N.smoothstep(half + f.get('shoulder_m', 1.0) - grid.cell, half + f.get('shoulder_m', 1.0) + grid.cell, d_), 0))
        road_T[name] = (smp, T)
        roads_out.append({'name': f.get('name', 'road'), 'width_m': f.get('width_m', 4.5), 'max_grade': f.get('max_grade', 0.12),
                          'path': smp[::max(1, int(4 / grid.cell))].round(2).tolist(), '_smp': smp,
                          'max_cut_m': round(f['_cutfill'][0], 2), 'max_fill_m': round(f['_cutfill'][1], 2)})
    protect = np.maximum(protect, road_keep)

    pad_mask = np.zeros_like(h); pad_core = np.zeros_like(h, bool); pads_out = []
    spec_pads = []
    for p in spec.get('pads', []):
        p = dict(p)
        al = p.get('along')
        if al:
            if al.get('road') not in road_T:
                raise SpecError('pad %s: along.road %r is not a road name (%s)' % (p.get('name'), al.get('road'), list(road_T)))
            smp, T = road_T[al['road']]; rf = road_paths[al['road']]
            side = al.get('side', 'auto')
            sl = N.slope_deg(h, grid.cell)
            sz = p.get('size_m', [12, 10])
            off = al.get('offset_m', rf.get('width_m', 4.5) / 2 + rf.get('shoulder_m', 1.0) + sz[1] / 2 + al.get('gap_m', 3))
            best = None
            # search a little along the road (search_t) and both sides: clear of the creek, on the gentlest ground
            for dt in np.linspace(-al.get('search_t', 0.04), al.get('search_t', 0.04), 9):
                ti = int(np.clip(al.get('t', 0.5) + dt, 0, 1) * (len(smp) - 1))
                tan = smp[min(ti + 4, len(smp) - 1)] - smp[max(ti - 4, 0)]; tan /= (np.linalg.norm(tan) + 1e-9)
                nrm = np.array([-tan[1], tan[0]])
                for sg in ((1, -1) if side == 'auto' else ((1,) if side == 'left' else (-1,))):
                    c = smp[ti] + sg * nrm * off
                    rot = math.degrees(math.atan2(tan[1], tan[0]))
                    box = box_sdf(grid, c, sz, rot) <= 1.0
                    if not box.any():
                        continue
                    wmin = float(wd_pre[box].min()) if wd_pre is not None else 1e9
                    rmin = float(np.min(np.hypot(*(smp - c).T)))
                    score = 0.25 * float(sl[box].mean()) + abs(dt) * 60 + (1000 if wmin < al.get('water_gap_m', 4) else 0) \
                        + (1000 if rmin < off - 0.5 else 0)
                    if best is None or score < best[0]:
                        best = (score, ti, sg, nrm, rot)
            if best is None:
                raise SpecError('pad %s: no room along road %s' % (p.get('name'), al['road']))
            _, i, sgn, nrm, rotd = best
            tan = np.array([math.cos(math.radians(rotd)), math.sin(math.radians(rotd))])
            p['center'] = (smp[i] + sgn * nrm * off).tolist()
            p['_road_y'] = float(T[i])
            p['rot_deg'] = p.get('rot_deg', rotd)
        spec_pads.append(p)
        hp, core, w, tgt = flatten_pad(grid, h, p)
        h = hp * (1 - protect) + h * protect
        pad_mask = np.maximum(pad_mask, w * (1 - protect)); pad_core |= core
        protect = np.maximum(protect, (box_sdf(grid, p['center'], p.get('size_m', [12, 10]), p.get('rot_deg', 0)) <= p.get('protect_m', 2)).astype(float))
        pads_out.append({'name': p.get('name', 'pad_%d' % len(pads_out)), 'center': [round(float(v), 2) for v in p['center']],
                         'size_m': p.get('size_m', [12, 10]), 'rot_deg': round(float(p.get('rot_deg', 0)), 2), 'height_m': round(tgt, 3),
                         'along': p.get('along')})

    water = np.zeros_like(h, bool); level = np.full(h.shape, np.nan); rivers_out = []
    for f in river_paths:
        h, wet, lv, smp, wl, half = carve_river(grid, h, f, protect)
        water |= wet; level = np.where(wet, lv, level)
        rivers_out.append({'name': f.get('name', 'river'), 'width_m': f.get('width_m', 5), 'path': smp[::max(1, int(4 / grid.cell))].round(2).tolist(),
                           'water_level_start_m': round(float(wl[0]), 2), 'water_level_end_m': round(float(wl[-1]), 2), '_smp': smp, '_wl': wl})

    # ---- fit into [0, height_m]
    yoff = 0.0
    if spec.get('normalize', 'fit') == 'fit':
        yoff = -float(h.min()) + spec.get('floor_margin_m', 1.0)
        h = h + yoff; level = level + yoff
        for p in pads_out:
            p['height_m'] = round(p['height_m'] + yoff, 3)
        for r in rivers_out:
            r['water_level_start_m'] = round(r['water_level_start_m'] + yoff, 2); r['water_level_end_m'] = round(r['water_level_end_m'] + yoff, 2)
            r['_wl'] = r['_wl'] + yoff
    Hm = float(spec['height_m'])
    clipped = float(((h <= 0) | (h >= Hm)).mean())
    if clipped > 0.002:
        problems.append(P('CLIPPED', 'heightmap', '%.2f%% of cells outside 0..height_m (%.1f m); range %.1f..%.1f m' % (clipped * 100, Hm, h.min(), h.max()),
                          'raise "height_m" to >= %.0f or lower layer amp_m / shape depth_m' % (h.max() - min(0, h.min()) + 5)))
    hc = np.clip(h, 0, Hm)

    # ---- derived maps
    cell = grid.cell
    slope = N.slope_deg(hc, cell)
    curv = N.curvature(hc, cell)
    acc = N.flow_accumulation_mfd(hc, cell)
    flow = np.log10(acc)
    def sdist(mask):
        if not mask.any():
            return np.full(h.shape, 1e4)
        out_d = ndi.distance_transform_edt(~mask) * cell; in_d = ndi.distance_transform_edt(mask) * cell
        return np.where(mask, -in_d, out_d)
    fields = {'slope': slope, 'height': hc, 'height01': (hc - hc.min()) / (np.ptp(hc) + 1e-9), 'flow': flow, 'curvature': curv,
              'dist_road': sdist(road_mask > 0.5), 'dist_water': sdist(water), 'dist_pad': sdist(pad_core),
              'road': road_mask, 'pad': np.where(pad_core, 1.0, 0.0), 'water': water.astype(float)}
    layers, W = compute_splat(spec, grid, hc, fields)
    # ---- gates
    for p in spec_pads:
        core = box_sdf(grid, p['center'], p.get('size_m', [12, 10]), p.get('rot_deg', 0)) <= -cell
        if core.any():
            mx = float(slope[core].max())
            if mx > spec.get('gates', {}).get('pad_max_slope_deg', 3.0):
                problems.append(P('PAD_NOT_FLAT', p.get('name', 'pad'), 'max slope %.1f deg inside pad' % mx,
                                  'move the pad off the road/creek, or give it its own height_m / smaller blend_m'))
            sh = core & (water | (road_mask > 0.5))
            if sh.any():
                problems.append(P('PAD_OVERLAPS', p.get('name', 'pad'), 'pad overlaps %s' % ('water' if (core & water).any() else 'road'),
                                  'move the pad centre away from the road/creek by at least half its size'))
        ring = (box_sdf(grid, p['center'], p.get('size_m', [12, 10]), p.get('rot_deg', 0)) > 0) & (box_sdf(grid, p['center'], p.get('size_m', [12, 10]), p.get('rot_deg', 0)) < p.get('blend_m', 8))
        if ring.any() and float(np.percentile(slope[ring], 98)) > 50:
            problems.append(P('PAD_CUT_BANK', p.get('name', 'pad'), 'blend ring reaches %.0f deg (cut bank)' % np.percentile(slope[ring], 98),
                              'raise blend_m or use height_m closer to the surrounding ground'))
    for r in roads_out:
        smp = r.pop('_smp'); y = grid.sample(hc, smp); ds = grid.cell * 0.5
        span = max(1, int(round(4.0 / ds)))
        gr = np.abs(y[span:] - y[:-span]) / (span * ds) if len(y) > span else np.zeros(1)
        wet_s = ndi.binary_dilation(grid.sample(water.astype(float), smp) > 0.01, iterations=int(10 / ds) + span)
        if len(y) > span:
            gr = np.where(wet_s[span:] | wet_s[:-span], 0, gr)        # fords/bridges are checked separately
        r['max_grade_found'] = round(float(gr.max()), 3); r['length_m'] = round(float(len(smp) * ds), 1)
        if gr.max() > r['max_grade'] * 1.3:
            i = int(np.argmax(gr))
            problems.append(P('ROAD_TOO_STEEP', r['name'], 'grade %.0f%% at x=%.0f z=%.0f (max %.0f%%)' % (gr.max() * 100, smp[i][0], smp[i][1], r['max_grade'] * 100),
                              'add "via" points that switch back across the slope, raise max_grade, or soften the terrain there'))
        wet = grid.sample(water.astype(float), smp) > 0.5
        if wet.any():
            idx = np.where(wet)[0]
            groups = np.split(idx, np.where(np.diff(idx) > 4)[0] + 1)
            r['crossings'] = [{'x': round(float(smp[g[len(g) // 2]][0]), 1), 'z': round(float(smp[g[len(g) // 2]][1]), 1)} for g in groups]
            problems.append(P('ROAD_CROSSES_WATER', r['name'], '%d crossing(s): %s' % (len(groups), r['crossings']),
                              'expected for a ford/bridge: place a bridge prefab at each crossing, or reroute with avoid_water_m'))
        r['_y'] = None; r.pop('_y')
    for r in rivers_out:
        wl = r.pop('_wl'); r.pop('_smp')
        up = np.diff(wl)
        if r['water_level_start_m'] < r['water_level_end_m']:
            up = -up
        if up.max() > 0.05:
            problems.append(P('RIVER_UPHILL', r['name'], 'water level rises %.2f m' % up.max(), 'swap from/to so the river runs downhill'))
    spikes = np.abs(hc - ndi.median_filter(hc, 3)) > max(1.5, 2.5 * cell)
    if spikes.mean() > 0.001:
        problems.append(P('SPIKES', 'heightmap', '%.2f%% of cells are 1-cell spikes/pits' % (spikes.mean() * 100),
                          'lower hydraulic erode/capacity, add erosion.smooth_m 1-2, or raise thermal iterations'))
    if float(np.percentile(slope, 90)) < 2:
        problems.append(P('FLAT', 'heightmap', 'terrain is nearly flat (90th pct slope %.1f deg)' % np.percentile(slope, 90), 'raise layer amp_m'))

    # ---- write files
    raw = np.round(np.clip(hc / Hm, 0, 1) * 65535).astype('<u2')
    raw.tofile(os.path.join(out, 'heightmap.raw'))
    import cv2
    cv2.imwrite(os.path.join(out, 'heightmap.png'), np.flipud(raw).astype(np.uint16))
    np.save(os.path.join(out, 'height.npy'), hc.astype(np.float32))
    res = int(spec.get('splat', {}).get('resolution', n - 1))
    files = {'raw': 'heightmap.raw', 'png16': 'heightmap.png', 'npy': 'height.npy', 'splat_control': [], 'splat_layers': {}}
    Wr = np.stack([np.asarray(Image.fromarray(W[..., i].astype(np.float32)).resize((res, res), Image.BILINEAR)) for i in range(W.shape[-1])], -1)
    Wr = Wr / np.maximum(Wr.sum(-1, keepdims=True), 1e-9)
    for ci in range(0, len(layers), 4):
        ch = np.zeros((res, res, 4))
        for k in range(4):
            if ci + k < len(layers):
                ch[..., k] = Wr[..., ci + k]
        fn = 'splat_control%d.png' % (ci // 4); save_png8(os.path.join(out, fn), ch, 'RGBA'); files['splat_control'].append(fn)
    for i, L in enumerate(layers):
        fn = 'splat_%s.png' % L['name']; save_png8(os.path.join(out, fn), Wr[..., i]); files['splat_layers'][L['name']] = fn
    save_png8(os.path.join(out, 'slope.png'), slope / 90.0); files['slope'] = 'slope.png'
    save_png8(os.path.join(out, 'flow.png'), flow / max(flow.max(), 1e-6)); files['flow'] = 'flow.png'
    save_png8(os.path.join(out, 'curvature.png'), np.clip(0.5 + curv * 2.0, 0, 1)); files['curvature'] = 'curvature.png'
    save_png8(os.path.join(out, 'mask_road.png'), road_mask); save_png8(os.path.join(out, 'mask_water.png'), water.astype(float))
    save_png8(os.path.join(out, 'mask_pad.png'), pad_mask)
    np.savez_compressed(os.path.join(out, 'fields.npz'), water_level=np.nan_to_num(level, nan=-1).astype(np.float32),
                        **{k: v.astype(np.float32) for k, v in fields.items()}, splat=W.astype(np.float32))
    alb = albedo(layers, W, grid, seed, hc, slope)
    files['albedo'] = 'albedo.png'
    Image.fromarray((np.flipud(alb) * 255).astype(np.uint8)).save(os.path.join(out, 'albedo.png'))
    hs = hillshade(hc, cell)
    rel = alb * (0.35 + 0.85 * hs[..., None])
    wc = np.array([0.18, 0.30, 0.34])
    rel = np.where(water[..., None], rel * 0.35 + wc * 0.65, rel)
    Image.fromarray((np.flipud(np.clip(rel, 0, 1)) * 255).astype(np.uint8)).save(os.path.join(out, 'relief.png'))
    files['relief'] = 'relief.png'
    meta = {
        'tool': 'terrain.py gen', 'name': spec.get('name', 'terrain'), 'seed': seed, 'size': n, 'world_m': grid.world, 'cell_m': cell,
        'height_m': Hm, 'y_offset_m': round(yoff, 3), 'min_m': round(float(hc.min()), 3), 'max_m': round(float(hc.max()), 3),
        'conventions': {'axes': 'Unity: x east, z north, y up. Blender: (x, y=z_unity, z=y_unity). Godot: (x, y, -z_unity).',
                        'raw': 'uint16 LE, row 0 = z 0 (south) = TerrainData heights[0,*], Flip Vertically OFF, byte order Windows(little)',
                        'png': 'north-up images (row 0 = max z); Unity Texture2D GetPixel(x, y=0) = z 0'},
        'splat_layers': [{'name': L['name'], 'color': L.get('color', [0.5, 0.5, 0.5]), 'texture': L.get('texture')} for L in layers],
        'splat_resolution': res, 'files': files, 'pads': pads_out, 'roads': roads_out, 'rivers': rivers_out,
        'stats': dict(stats, water_cells=int(water.sum()), road_cells=int((road_mask > 0.5).sum()),
                      slope_p50=round(float(np.median(slope)), 1), slope_p95=round(float(np.percentile(slope, 95)), 1)),
        'spec': {k: v for k, v in spec.items() if not k.startswith('_')},
    }
    json.dump(meta, open(os.path.join(out, 'terrain.json'), 'w'), indent=1, default=float)
    return meta, problems


def load_terrain(tdir):
    meta = json.load(open(os.path.join(tdir, 'terrain.json')))
    h = np.load(os.path.join(tdir, 'height.npy')).astype(float)
    F = dict(np.load(os.path.join(tdir, 'fields.npz')))
    return meta, h, F
