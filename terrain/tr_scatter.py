"""terrain scatter: rule-based placement of props/vegetation on a generated terrain.

Per kind: Poisson-disk spacing (Bridson), rule windows on terrain fields (slope, height, flow, curvature, splat
weights, signed distance to road/water/pads), noise clustering, exclusion zones, inter-kind clearance, alignment
to the ground normal or upright, seeded random scale/yaw, sink. Output: instances JSON in Unity axes (+ Godot)."""
import json, math, os
import numpy as np
from scipy.spatial import cKDTree
from scipy import ndimage as ndi
import tr_noise as N
import tr_gen as G


class ScatterError(Exception):
    pass


def P(code, where, detail, fix):
    return {"code": code, "where": where, "detail": detail, "fix": fix}


def bridson(w, h, r, rng, k=20):
    """Poisson-disk samples in [0,w)x[0,h) with min distance r."""
    cs = r / math.sqrt(2); gw = int(math.ceil(w / cs)); gh = int(math.ceil(h / cs))
    grid = -np.ones((gh, gw), np.int64)
    pts = []; active = []
    p0 = (rng.uniform(0, w), rng.uniform(0, h)); pts.append(p0); active.append(0)
    grid[int(p0[1] / cs), int(p0[0] / cs)] = 0
    r2 = r * r
    while active:
        ai = rng.integers(len(active)); bx, by = pts[active[ai]]
        found = False
        ang = rng.uniform(0, 2 * np.pi, k); rad = r * np.sqrt(rng.uniform(1, 4, k))
        for a, d in zip(ang, rad):
            x = bx + d * math.cos(a); y = by + d * math.sin(a)
            if not (0 <= x < w and 0 <= y < h):
                continue
            gx, gy = int(x / cs), int(y / cs)
            ok = True
            for yy in range(max(0, gy - 2), min(gh, gy + 3)):
                for xx in range(max(0, gx - 2), min(gw, gx + 3)):
                    j = grid[yy, xx]
                    if j >= 0:
                        px, py = pts[j]
                        if (px - x) ** 2 + (py - y) ** 2 < r2:
                            ok = False; break
                if not ok:
                    break
            if ok:
                grid[gy, gx] = len(pts); pts.append((x, y)); active.append(len(pts) - 1); found = True
                break
        if not found:
            active[ai] = active[-1]; active.pop()
    return np.array(pts)


def window_in(v, lo, hi, soft):
    """1 inside [lo, hi], ramping from 0 at the bounds over `soft` (strictly 0 outside)."""
    w = np.ones_like(v, dtype=float); soft = max(float(soft or 0), 1e-6)
    if lo is not None:
        w *= np.clip((v - lo) / soft, 0, 1)
    if hi is not None:
        w *= np.clip((hi - v) / soft, 0, 1)
    return w


def quat_mul(a, b):
    ax, ay, az, aw = a; bx, by, bz, bw = b
    return np.array([aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz])


def quat_from_to(u, v):
    u = u / np.linalg.norm(u); v = v / np.linalg.norm(v)
    c = np.cross(u, v); d = float(np.dot(u, v))
    if d < -0.9999:
        return np.array([1.0, 0, 0, 0])
    q = np.array([c[0], c[1], c[2], 1 + d]); return q / np.linalg.norm(q)


def quat_rotate(q, v):
    x, y, z, w = q; u = np.array([x, y, z])
    return 2 * np.dot(u, v) * u + (w * w - np.dot(u, u)) * v + 2 * w * np.cross(u, v)


def unity_to_godot_quat(q):
    return [-q[0], -q[1], q[2], q[3]]


def field_at(F, name, xz, grid):
    return grid.sample(F[name], xz)


def scatter(tdir, sc, sc_dir='.'):
    meta, H, F = G.load_terrain(tdir)
    grid = G.Grid(meta['size'], meta['world_m'])
    seed = int(sc.get('seed', 1)); rng = np.random.default_rng(seed)
    layers = [l['name'] for l in meta['splat_layers']]
    fields = {k: F[k] for k in ('slope', 'height', 'height01', 'flow', 'curvature', 'dist_road', 'dist_water', 'dist_pad', 'road', 'pad', 'water') if k in F}
    for i, n in enumerate(layers):
        fields['splat_' + n] = F['splat'][..., i]
    nrm = N.normals(H, grid.cell)
    excl = np.zeros(H.shape, bool)
    for e in sc.get('exclusions', []):
        if 'circle' in e:
            x, z, r = e['circle']; excl |= np.hypot(grid.X - x, grid.Z - z) <= r
        elif 'polygon' in e:
            from matplotlib.path import Path as MPath
            pth = MPath(np.asarray(e['polygon'], float)); excl |= pth.contains_points(grid.pts).reshape(H.shape)
        elif 'box' in e:
            b = e['box']; excl |= G.box_sdf(grid, b['center'], b['size_m'], b.get('rot_deg', 0)) <= 0
        else:
            raise ScatterError('exclusion needs circle [x,z,r], polygon [[x,z],..] or box {center,size_m,rot_deg}')
    fields['excluded'] = excl.astype(float)
    kinds = sc.get('kinds')
    if not kinds:
        raise ScatterError('"kinds" is empty')
    from shapely.geometry import Point, Polygon
    placed_xy = []; placed_r = []; placed_kind = []; placed_box = {}
    instances = []; counts = {}; problems = []
    for ki, K in enumerate(kinds):
        name = K.get('name')
        if not name:
            raise ScatterError('kind %d has no name' % ki)
        K.setdefault('prefab', name)
        if K.get('model') and not os.path.isabs(K['model']):
            K['model'] = os.path.abspath(os.path.join(sc_dir, K['model']))
        r_col = float(K.get('radius_m', 0.5)); hgt = float(K.get('height_m', 1.0))
        smin, smax = K.get('scale', [1.0, 1.0])
        krng = np.random.default_rng(seed * 1000 + ki)
        if K.get('place') == 'pads':
            cands = []
            for p in meta['pads']:
                if K.get('pads') and p['name'] not in K['pads']:
                    continue
                cands.append({'xz': np.array(p['center']), 'pad': p})
        elif K.get('place') == 'points':
            cands = [{'xz': np.asarray(pt, float)} for pt in K['points']]
        else:
            sp = float(K.get('spacing_m', 4.0))
            if sp < 0.3:
                raise ScatterError('%s: spacing_m %.2f too small' % (name, sp))
            pts = bridson(grid.world, grid.world, sp, krng)
            prob = np.full(len(pts), float(K.get('density', 1.0)))
            for fk, rule in (K.get('rules') or {}).items():
                if fk == 'splat':
                    for ln, rr in rule.items():
                        if 'splat_' + ln not in fields:
                            raise ScatterError('%s: splat layer %r not in terrain (%s)' % (name, ln, layers))
                        lo, hi, soft = (list(rr) + [None, None, 0.1])[:3]
                        prob *= window_in(field_at(fields, 'splat_' + ln, pts, grid), lo, hi, soft)
                    continue
                if fk not in fields:
                    raise ScatterError('%s: unknown rule field %r (have %s, splat)' % (name, fk, ', '.join(sorted(fields))))
                lo, hi, soft = (list(rule) + [None, None, 1.0])[:3]
                prob *= window_in(field_at(fields, fk, pts, grid), lo, hi, soft)
            prob *= field_at(fields, 'excluded', pts, grid) < 0.5
            cl = K.get('cluster')
            if cl:
                n = N.fractal(pts[:, 0], pts[:, 1], seed + 31 * ki + 5, 'fbm', cl.get('octaves', 3), cl.get('scale_m', 50))
                t = cl.get('threshold', 0.5); s = cl.get('softness', 0.1)
                prob *= np.clip((n - (t - s)) / (2 * s), 0, 1)
            keep = krng.uniform(0, 1, len(pts)) < prob
            cands = [{'xz': p} for p in pts[keep]]
        # inter-kind clearance
        tree = cKDTree(np.array(placed_xy)) if placed_xy else None
        pr = np.array(placed_r) if placed_r else None
        clear = K.get('clearance_m', 0.2)
        n_k = 0
        for c in cands:
            xz = c['xz']
            s = float(krng.uniform(smin, smax)) if 'pad' not in c else 1.0
            rr = r_col * s
            if tree is not None:
                near = tree.query_ball_point(xz, rr + float(pr.max()) + clear)
                if any(np.hypot(*(np.array(placed_xy[j]) - xz)) < rr + placed_r[j] + clear for j in near if j not in placed_box):
                    continue
                if any(placed_box[j].distance(Point(*xz)) < rr + clear for j in near if j in placed_box):
                    continue
            # orientation
            if 'pad' in c:
                pad = c['pad']
                road = None
                for rd in meta.get('roads', []):
                    if pad.get('along') and pad['along'].get('road') == rd['name']:
                        road = np.asarray(rd['path'], float)
                if road is not None:
                    tgt = road[np.argmin(np.hypot(*(road - xz).T))]; fwd = tgt - xz
                    yaw = math.degrees(math.atan2(fwd[0], fwd[1]))
                else:
                    yaw = 90 - pad.get('rot_deg', 0)
            else:
                yr = K.get('yaw', [0, 360])
                yaw = float(krng.uniform(yr[0], yr[1])) if isinstance(yr, list) else float(yr)
            qy = np.array([0, math.sin(math.radians(yaw) / 2), 0, math.cos(math.radians(yaw) / 2)])
            nv = nrm[int(round(xz[1] / grid.cell)), int(round(xz[0] / grid.cell))]
            al = float(K.get('align', 0.0)) if not isinstance(K.get('align'), str) else (1.0 if K['align'] == 'normal' else 0.0)
            up = np.array([0, 1.0, 0]); tn = up * (1 - al) + nv * al
            q = quat_mul(quat_from_to(up, tn / np.linalg.norm(tn)), qy) if al > 0 else qy
            # height: ground under the footprint (min for upright = nothing hangs in the air), minus sink
            br = float(K.get('base_radius_m', r_col)) * s
            ring = np.array([[math.cos(a) * br, 0, math.sin(a) * br] for a in np.linspace(0, 2 * np.pi, 8, endpoint=False)])
            wp = np.array([quat_rotate(q, v) for v in ring]) if al > 0 else ring
            gy = grid.sample(H, np.vstack([xz[None], xz[None] + wp[:, [0, 2]]]))
            mode = K.get('ground', 'min' if al < 0.5 else 'fit')
            if mode == 'min':
                y = float(gy.min())
            elif mode == 'center':
                y = float(gy[0])
            else:   # fit: base disc plane touches ground at its lowest relative point
                y = float(np.min(gy[1:] - wp[:, 1])) if al > 0 else float(gy.min())
            sink = float(K.get('sink_m', 0.0)) * s
            if 'pad' in c:
                y = float(c['pad']['height_m']) + float(K.get('pad_offset_m', 0.0)); sink = 0.0
            y -= sink
            inst = {'kind': name, 'prefab': K['prefab'], 'position': [round(float(xz[0]), 3), round(y, 3), round(float(xz[1]), 3)],
                    'rotation': [round(float(v), 6) for v in q], 'yaw_deg': round(yaw, 2), 'scale': [round(s, 4)] * 3,
                    'radius_m': round(rr, 3), 'base_radius_m': round(br, 3), 'height_m': round(hgt * s, 3), 'sink_m': round(sink, 3),
                    'max_slope_deg': K.get('max_slope_deg'), 'allow_on_path': bool(K.get('allow_on_path', False)),
                    'allow_water': bool(K.get('allow_water', False)),
                    'normal': [round(float(v), 4) for v in nv]}
            if 'pad' in c:
                inst['pad'] = c['pad']['name']; inst['size_m'] = c['pad']['size_m']
                w, d = c['pad']['size_m']; yr = math.radians(yaw)
                placed_box[len(placed_xy)] = Polygon([(xz[0] + sx * w / 2 * math.cos(yr) + sz * d / 2 * math.sin(yr),
                                                       xz[1] - sx * w / 2 * math.sin(yr) + sz * d / 2 * math.cos(yr))
                                                      for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
                rr = math.hypot(w, d) / 2
            inst['godot'] = {'position': [inst['position'][0], inst['position'][1], -inst['position'][2]], 'rotation': unity_to_godot_quat(inst['rotation'])}
            instances.append(inst)
            placed_xy.append(xz.tolist()); placed_r.append(rr); placed_kind.append(name)
            n_k += 1
            if tree is None or n_k % 400 == 0:
                tree = cKDTree(np.array(placed_xy)); pr = np.array(placed_r)
        counts[name] = n_k
        if n_k == 0 and not K.get('optional'):
            problems.append(P('KIND_EMPTY', name, 'no instance survived the rules', 'loosen rules/density/cluster threshold or check field ranges (gen output stats)'))
        if 'max_count' in K and n_k > K['max_count']:
            problems.append(P('KIND_TOO_MANY', name, '%d > max_count %d' % (n_k, K['max_count']), 'raise spacing_m or lower density'))
    doc = {'tool': 'terrain.py scatter', 'terrain': os.path.abspath(tdir), 'seed': seed,
           'conventions': {'position': 'Unity metres (x east, y up, z north), terrain origin at (0,0,0)',
                           'rotation': 'Unity quaternion [x,y,z,w]; prefab forward = +Z',
                           'godot': 'position (x, y, -z), quaternion (-x, -y, z, w)',
                           'blender': 'location (x, z, y), quaternion (w, -x, -z, -y)'},
           'counts': counts, 'kinds': kinds, 'instances': instances}
    return doc, problems
