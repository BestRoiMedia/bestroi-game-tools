"""Vectorised numpy terrain primitives: gradient noise (fBm/ridged/billow), domain warp, terraces,
hydraulic (batched droplets) + thermal erosion, depression fill, D8 flow accumulation, slope, curvature.
All functions work on float arrays h[row, col] in metres with a cell size in metres. row = world z (Unity), col = x."""
import heapq
import numpy as np
from scipy import ndimage as ndi


# ------------------------------------------------------------------ gradient noise (Perlin-style, seeded)
class Perlin:
    def __init__(self, seed):
        rng = np.random.default_rng(seed)
        p = rng.permutation(256)
        self.p = np.concatenate([p, p]).astype(np.int64)
        ang = rng.uniform(0, 2 * np.pi, 256)
        self.g = np.stack([np.cos(ang), np.sin(ang)], 1)

    def __call__(self, x, y):
        xi = np.floor(x).astype(np.int64); yi = np.floor(y).astype(np.int64)
        xf = x - xi; yf = y - yi
        xi &= 255; yi &= 255
        p, g = self.p, self.g

        def grad(ix, iy, dx, dy):
            h = p[p[ix] + iy] & 255
            return g[h, 0] * dx + g[h, 1] * dy
        u = xf * xf * xf * (xf * (xf * 6 - 15) + 10)
        v = yf * yf * yf * (yf * (yf * 6 - 15) + 10)
        n00 = grad(xi, yi, xf, yf); n10 = grad(xi + 1, yi, xf - 1, yf)
        n01 = grad(xi, yi + 1, xf, yf - 1); n11 = grad(xi + 1, yi + 1, xf - 1, yf - 1)
        a = n00 + u * (n10 - n00); b = n01 + u * (n11 - n01)
        return (a + v * (b - a)) * 1.41  # ~[-1, 1]


def fractal(X, Z, seed, kind='fbm', octaves=6, scale_m=200.0, lacunarity=2.0, gain=0.5, sharpness=2.0):
    """X, Z world metre grids. Returns ~[0,1] (fbm/billow) or [0,1] ridged."""
    out = np.zeros_like(X); amp = 1.0; tot = 0.0; f = 1.0 / max(scale_m, 1e-6); w = np.ones_like(X)
    rng = np.random.default_rng(seed + 17)
    for o in range(int(octaves)):
        a = rng.uniform(0, 2 * np.pi)        # rotate every octave: hides Perlin's axis-aligned lattice creases
        ca, sa = np.cos(a), np.sin(a)
        u = (X * ca - Z * sa) * f + rng.uniform(0, 200); v = (X * sa + Z * ca) * f + rng.uniform(0, 200)
        n = Perlin(seed * 7919 + o * 104729)(u, v)
        if kind == 'ridged':
            r = (1.0 - np.abs(n)) ** sharpness
            r = r * w; w = np.clip(r * 1.6, 0, 1)          # successive octaves weighted by previous ridges
            out += r * amp
        elif kind == 'billow':
            out += (np.abs(n) * 2 - 1) * amp
        else:
            out += n * amp
        tot += amp; amp *= gain; f *= lacunarity
    out /= tot
    if kind == 'ridged':
        return np.clip(out, 0, 1)
    return np.clip(out * 0.5 + 0.5, 0, 1)


def warp_coords(X, Z, seed, amp_m, scale_m, octaves=3):
    if not amp_m:
        return X, Z
    wx = fractal(X, Z, seed + 101, 'fbm', octaves, scale_m) * 2 - 1
    wz = fractal(X, Z, seed + 202, 'fbm', octaves, scale_m) * 2 - 1
    return X + wx * amp_m, Z + wz * amp_m


def terrace(h01, steps, strength=0.5, sharp=0.5):
    """Soft terraces on a 0..1 field: steps flat benches, strength 0..1 blend."""
    if not steps:
        return h01
    t = h01 * steps; fl = np.floor(t); fr = t - fl
    k = 1.0 / max(1e-3, (1 - sharp))
    fr2 = np.clip((fr - 0.5) * k + 0.5, 0, 1); fr2 = fr2 * fr2 * (3 - 2 * fr2)
    return h01 * (1 - strength) + ((fl + fr2) / steps) * strength


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0 + 1e-12), 0, 1)
    return t * t * (3 - 2 * t)


# ------------------------------------------------------------------ derivatives
def gradient(h, cell):
    gz, gx = np.gradient(h, cell)
    return gx, gz


def slope_deg(h, cell):
    gx, gz = gradient(h, cell)
    return np.degrees(np.arctan(np.hypot(gx, gz)))


def curvature(h, cell, sigma=2.0):
    """Laplacian of a lightly smoothed field. >0 = concave (gullies), <0 = convex (ridges). 1/m."""
    return ndi.laplace(ndi.gaussian_filter(h, sigma)) / (cell * cell)


def normals(h, cell):
    gx, gz = gradient(h, cell)
    n = np.stack([-gx, np.ones_like(h), -gz], -1)
    return n / np.linalg.norm(n, axis=-1, keepdims=True)


# ------------------------------------------------------------------ thermal erosion
def thermal(h, cell, iterations=30, talus_deg=34.0, rate=0.5):
    h = h.copy(); t = np.tan(np.radians(talus_deg))
    offs = [(-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
            (-1, -1, 1.414), (-1, 1, 1.414), (1, -1, 1.414), (1, 1, 1.414)]
    for _ in range(int(iterations)):
        pad = np.pad(h, 1, mode='edge')
        moves = []; total = np.zeros_like(h)
        for dy, dx, d in offs:
            nb = pad[1 + dy:1 + dy + h.shape[0], 1 + dx:1 + dx + h.shape[1]]
            ex = (h - nb) - t * d * cell
            ex = np.where(ex > 0, ex, 0.0)
            moves.append(ex); total += ex
        mx = np.maximum.reduce(moves)
        frac = np.where(total > 0, rate * 0.5 * mx / (total + 1e-12), 0.0)
        dh = np.zeros_like(h)
        for (dy, dx, d), ex in zip(offs, moves):
            m = ex * frac
            dh -= m
            # deposit into neighbour: shift opposite
            sh = np.zeros_like(h)
            ys = slice(max(0, dy), h.shape[0] + min(0, dy)); yd = slice(max(0, -dy), h.shape[0] + min(0, -dy))
            xs = slice(max(0, dx), h.shape[1] + min(0, dx)); xd = slice(max(0, -dx), h.shape[1] + min(0, -dx))
            sh[ys, xs] = m[yd, xd]
            dh += sh
        h += dh
    return h


# ------------------------------------------------------------------ hydraulic erosion (batched droplets)
def _bilinear(h, x, y):
    H, W = h.shape
    x = np.clip(x, 0, W - 1.001); y = np.clip(y, 0, H - 1.001)
    x0 = x.astype(np.int64); y0 = y.astype(np.int64); fx = x - x0; fy = y - y0
    a = h[y0, x0]; b = h[y0, x0 + 1]; c = h[y0 + 1, x0]; d = h[y0 + 1, x0 + 1]
    hv = a * (1 - fx) * (1 - fy) + b * fx * (1 - fy) + c * (1 - fx) * fy + d * fx * fy
    gx = (b - a) * (1 - fy) + (d - c) * fy
    gy = (c - a) * (1 - fx) + (d - b) * fx
    return hv, gx, gy, x0, y0, fx, fy


def hydraulic(h, cell, droplets=60000, seed=1, steps=48, batch=2048, inertia=0.08, capacity=6.0,
              min_slope=0.01, erode=0.35, deposit=0.25, evaporate=0.02, gravity=4.0, radius=2, max_change_m=0.6,
              max_step_m=0.08, max_vel=6.0):
    """Hans Beyer style droplet erosion, many droplets simulated at once. Works in cell units internally."""
    rng = np.random.default_rng(seed)
    H, W = h.shape
    hu = h / cell  # heights in cell units so slope math is isotropic
    change = np.zeros_like(hu)
    done = 0
    while done < droplets:
        n = min(batch, droplets - done); done += n
        x = rng.uniform(1, W - 2, n); y = rng.uniform(1, H - 2, n)
        dx = np.zeros(n); dy = np.zeros(n); vel = np.ones(n); water = np.ones(n); sed = np.zeros(n)
        alive = np.ones(n, bool)
        for _ in range(steps):
            hv, gx, gy, x0, y0, fx, fy = _bilinear(hu, x, y)
            dx = dx * inertia - gx * (1 - inertia); dy = dy * inertia - gy * (1 - inertia)
            ln = np.hypot(dx, dy)
            alive &= ln > 0.02                      # droplets on flats/crests stop (random walks make speckle)
            dx = dx / np.maximum(ln, 1e-9); dy = dy / np.maximum(ln, 1e-9)
            nx = x + dx; ny = y + dy
            alive &= (nx > 0) & (nx < W - 1.001) & (ny > 0) & (ny < H - 1.001)
            if not alive.any():
                break
            nh = _bilinear(hu, nx, ny)[0]
            dh = nh - hv
            cap = np.maximum(-dh, min_slope) * vel * water * capacity
            dep_mask = (sed > cap) | (dh > 0)
            amt_dep = np.where(dh > 0, np.minimum(dh, sed), (sed - cap) * deposit)
            amt_ero = np.minimum(np.minimum((cap - sed) * erode, -dh), max_step_m / cell)
            amt_dep = np.where(dep_mask & alive, amt_dep, 0.0)
            amt_ero = np.where((~dep_mask) & alive, np.maximum(amt_ero, 0.0), 0.0)
            delta = amt_dep - amt_ero      # +deposit / -erode at (x0,y0) cell corners, bilinear weights
            sed = sed - amt_dep + amt_ero
            w00 = (1 - fx) * (1 - fy); w10 = fx * (1 - fy); w01 = (1 - fx) * fy; w11 = fx * fy
            for oy, ox, w in ((0, 0, w00), (0, 1, w10), (1, 0, w01), (1, 1, w11)):
                np.add.at(change, (y0 + oy, x0 + ox), delta * w)
            vel = np.minimum(np.sqrt(np.maximum(vel * vel + (-dh) * gravity, 0.0)), max_vel)
            water *= (1 - evaporate)
            x = np.where(alive, nx, x); y = np.where(alive, ny, y)
        # apply this batch with a small brush so channels are not 1-cell spikes
        if radius:
            ero = np.minimum(change, 0); dep = np.maximum(change, 0)
            change = ndi.gaussian_filter(ero + dep, radius * 0.5)
        if max_change_m:
            change = np.clip(change, -max_change_m / cell, max_change_m / cell)
        hu += change
        change[:] = 0
    return hu * cell


# ------------------------------------------------------------------ stream-power (landscape evolution) erosion
def stream_power(h, cell, iterations=30, k=0.002, m=0.5, n=1.0, max_step_m=0.6, diffusion=0.15, max_res=513, protect=None):
    """Detachment-limited fluvial incision E = k A^m S^n (A = drainage area m^2) + hillslope diffusion.
    Carves dendritic valley networks (Appalachian hollows). Runs at <= max_res and upsamples the change."""
    H = h.shape[0]
    f = 1
    while (H - 1) // f + 1 > max_res:
        f *= 2
    hs = h[::f, ::f].copy(); c = cell * f
    # all drainage leaves through the map border: fade incision there or it saws notches into the edges
    rr, cc = np.mgrid[0:hs.shape[0], 0:hs.shape[1]]
    e = np.minimum.reduce([rr, cc, hs.shape[0] - 1 - rr, hs.shape[1] - 1 - cc])
    edge = smoothstep(0, max(4, hs.shape[0] // 24), e.astype(float))
    h0 = hs.copy()
    for _ in range(int(iterations)):
        A = flow_accumulation_mfd(hs, c) * c * c
        gz, gx = np.gradient(hs, c)
        S = np.hypot(gx, gz)
        E = np.minimum(k * A ** m * S ** n, max_step_m) * edge
        lo = ndi.minimum_filter(hs, size=3)
        new = np.maximum(hs - E, np.minimum(hs, lo + 1e-3))
        if diffusion:
            new = new + diffusion * ndi.laplace(new)
        hs = new
    d = hs - h0
    if f > 1:
        d = ndi.zoom(d, f, order=1)[:H, :H]
        if d.shape != h.shape:
            d = np.pad(d, ((0, H - d.shape[0]), (0, H - d.shape[1])), mode='edge')
    return h + d


# ------------------------------------------------------------------ hydrology
def fill_depressions(h, eps=1e-4):
    """Priority-flood (Barnes 2014) with epsilon so every cell drains to the border."""
    H, W = h.shape
    f = h.copy().ravel(); closed = np.zeros(H * W, bool); pq = []
    for r in range(H):
        for c in (0, W - 1):
            i = r * W + c
            if not closed[i]:
                closed[i] = True; heapq.heappush(pq, (f[i], i))
    for c in range(W):
        for r in (0, H - 1):
            i = r * W + c
            if not closed[i]:
                closed[i] = True; heapq.heappush(pq, (f[i], i))
    fl = f.tolist(); cl = closed.tolist()
    nbr = (-W - 1, -W, -W + 1, -1, 1, W - 1, W, W + 1)
    while pq:
        v, i = heapq.heappop(pq)
        r, c = divmod(i, W)
        for d in nbr:
            j = i + d
            if j < 0 or j >= H * W or cl[j]:
                continue
            rj, cj = divmod(j, W)
            if abs(rj - r) > 1 or abs(cj - c) > 1:
                continue
            cl[j] = True
            if fl[j] <= v:
                fl[j] = v + eps
            heapq.heappush(pq, (fl[j], j))
    return np.array(fl).reshape(H, W)


def flow_accumulation(h, cell):
    """D8 on a depression-filled copy. Returns contributing area in cells (>=1) and receiver index."""
    H, W = h.shape
    f = fill_depressions(h)
    pad = np.pad(f, 1, mode='edge')
    best = np.zeros((H, W)); rec = np.full((H, W), -1, np.int64)
    rr, cc = np.mgrid[0:H, 0:W]
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            nb = pad[1 + dy:1 + dy + H, 1 + dx:1 + dx + W]
            drop = (f - nb) / (np.hypot(dx, dy))
            m = drop > best
            ny = np.clip(rr + dy, 0, H - 1); nx = np.clip(cc + dx, 0, W - 1)
            rec = np.where(m, ny * W + nx, rec); best = np.where(m, drop, best)
    order = np.argsort(-f.ravel(), kind='stable')
    acc = np.ones(H * W)
    recf = rec.ravel()
    al = acc.tolist(); rl = recf.tolist()
    for i in order.tolist():
        j = rl[i]
        if j >= 0:
            al[j] += al[i]
    return np.array(al).reshape(H, W), rec


def flow_accumulation_mfd(h, cell, p=1.1, filled=None):
    """Multiple-flow-direction (Freeman/Quinn) accumulation: no D8 straight-line artefacts.
    Solves A = 1 + W^T A on the depression-filled DEM as a triangular system (cells sorted high -> low)."""
    import scipy.sparse as sp
    from scipy.sparse.linalg import spsolve_triangular
    H, W = h.shape
    f = fill_depressions(h) if filled is None else filled
    pad = np.pad(f, 1, mode='edge')
    idx = np.arange(H * W).reshape(H, W)
    rows, cols, ws = [], [], []
    tot = np.zeros((H, W))
    parts = []
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            nb = pad[1 + dy:1 + dy + H, 1 + dx:1 + dx + W]
            d = np.hypot(dx, dy)
            drop = (f - nb) / (d * cell)
            ok = drop > 0
            ry, rx = np.mgrid[0:H, 0:W]
            ny, nx = ry + dy, rx + dx
            ok &= (ny >= 0) & (ny < H) & (nx >= 0) & (nx < W)
            w = np.where(ok, np.maximum(drop, 0) ** p * (0.5 if d > 1 else 1.0), 0.0)
            tot += w
            parts.append((ok, w, np.clip(ny, 0, H - 1), np.clip(nx, 0, W - 1)))
    for ok, w, ny, nx in parts:
        src = idx[ok]; dst = idx[ny[ok], nx[ok]]
        rows.append(dst); cols.append(src); ws.append(w[ok] / tot[ok])
    rows = np.concatenate(rows); cols = np.concatenate(cols); ws = np.concatenate(ws)
    order = np.argsort(-f.ravel(), kind='stable'); rank = np.empty_like(order); rank[order] = np.arange(order.size)
    M = sp.csr_matrix((-ws, (rank[rows], rank[cols])), shape=(H * W, H * W)) + sp.identity(H * W, format='csr')
    A = spsolve_triangular(M, np.ones(H * W), lower=True)
    out = np.empty(H * W); out[order] = A
    return out.reshape(H, W)
