"""terrain placecheck: physical placement sanity for scattered instances or any 3D scene.

Codes (all FAIL): FLOATING, BURIED, INTERPENETRATING, ON_STEEP_SLOPE, BLOCKS_PATH, SCALE_OUTLIER.
Internal coordinates are Blender-style (x, y, z-up); instances (Unity x, y-up, z) map to (x, z, y).
Ground = terrain heightfield (instances mode) or a raycast grid of the scene's ground meshes (scene mode)."""
import json, math, os
import numpy as np
from scipy.spatial import cKDTree, ConvexHull, Delaunay
from scipy import ndimage as ndi
from PIL import Image, ImageDraw, ImageFont

TOL = {'float_m': 0.12, 'float_edge_m': 0.3, 'bury_m': 0.3, 'bury_frac': 0.2, 'slope_deg': 35.0, 'pen_m': 0.08,
       'pen_frac': 0.03, 'scale_ratio': 1.8, 'min_kind_n': 4}
CODE_RGB = {'FLOATING': (30, 150, 255), 'BURIED': (160, 80, 30), 'INTERPENETRATING': (255, 30, 30),
            'ON_STEEP_SLOPE': (255, 150, 0), 'BLOCKS_PATH': (255, 0, 255), 'SCALE_OUTLIER': (255, 255, 40)}
FIX = {
    'FLOATING': 'snap the base to the ground (y = min ground under the footprint) or sink it (sink_m); on slopes align to the normal',
    'BURIED': 'raise it to the ground (sink_m too large, or wrong pivot: pivot must be at the base)',
    'INTERPENETRATING': 'move one apart (raise spacing_m / clearance_m) or allow the pair if intended (--allow A:B)',
    'ON_STEEP_SLOPE': 'add a slope rule (rules.slope max) or move it to flatter ground / a pad',
    'BLOCKS_PATH': 'keep it out of the corridor (rules.dist_road [min,..] >= radius + margin) or mark allow_on_path',
    'SCALE_OUTLIER': 'clamp the scale range for this kind, or fix the model import scale (cm vs m)',
}


class Ground:
    def __init__(self, Z, origin, cell, NZ=None):
        self.Z = Z.astype(float); self.o = np.asarray(origin, float); self.cell = float(cell)
        valid = ~np.isnan(self.Z)
        if not valid.all():   # fill holes with nearest valid
            idx = ndi.distance_transform_edt(~valid, return_distances=False, return_indices=True)
            self.Z = self.Z[tuple(idx)]
        self.valid = valid
        gy, gx = np.gradient(self.Z, self.cell)
        self.slope = np.degrees(np.arctan(np.hypot(gx, gy)))

    def _rc(self, xy):
        xy = np.atleast_2d(xy)
        c = (xy[:, 0] - self.o[0]) / self.cell; r = (xy[:, 1] - self.o[1]) / self.cell
        return r, c

    def z(self, xy):
        r, c = self._rc(xy)
        return ndi.map_coordinates(self.Z, [np.clip(r, 0, self.Z.shape[0] - 1), np.clip(c, 0, self.Z.shape[1] - 1)], order=1, mode='nearest')

    def slope_at(self, xy):
        r, c = self._rc(xy)
        return ndi.map_coordinates(self.slope, [np.clip(r, 0, self.Z.shape[0] - 1), np.clip(c, 0, self.Z.shape[1] - 1)], order=1, mode='nearest')

    def inside(self, xy):
        r, c = self._rc(xy)
        return (r >= 0) & (c >= 0) & (r <= self.Z.shape[0] - 1) & (c <= self.Z.shape[1] - 1)


def quat_rotate(q, v):
    x, y, z, w = q; u = np.array([x, y, z])
    return 2 * np.dot(u, v) * u + (w * w - np.dot(u, u)) * v + 2 * w * np.cross(u, v)


def U2B(p):
    return np.array([p[0], p[2], p[1]], float)


def prob(code, it, detail, extra=None):
    d = {'code': code, 'where': it['name'], 'kind': it['kind'], 'detail': detail, 'fix': FIX[code],
         'xyz': [round(float(v), 2) for v in it['center']], 'bbox': [list(map(float, it['lo'])), list(map(float, it['hi']))]}
    if extra:
        d.update(extra)
    d['bbox'] = [[round(float(v), 3) for v in d['bbox'][0]], [round(float(v), 3) for v in d['bbox'][1]]]
    return d


# ------------------------------------------------------------------------------------------------ item builders
def items_from_instances(doc):
    items = []
    for i, ins in enumerate(doc['instances']):
        c = U2B(ins['position']); q = ins['rotation']
        r = float(ins.get('radius_m', 0.5)); br = float(ins.get('base_radius_m', r)); h = float(ins.get('height_m', 1.0))
        ring = [np.zeros(3)] + [np.array([math.cos(a) * br, 0, math.sin(a) * br]) for a in np.linspace(0, 2 * np.pi, 12, endpoint=False)]
        foot = np.array([U2B(np.asarray(ins['position']) + quat_rotate(q, v)) for v in ring])
        top = U2B(np.asarray(ins['position']) + quat_rotate(q, np.array([0, h, 0])))
        if ins.get('size_m'):    # boxes (houses on pads): footprint corners
            w, d = ins['size_m']; yaw = math.radians(ins.get('yaw_deg', 0))
            corners = []
            for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1), (0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)):
                lx, lz = sx * w / 2 * 0.95, sz * d / 2 * 0.95
                corners.append([ins['position'][0] + lx * math.cos(yaw) + lz * math.sin(yaw), ins['position'][2] - lx * math.sin(yaw) + lz * math.cos(yaw), ins['position'][1]])
            foot = np.array(corners); r = max(w, d) / 2
        rb = max(r, 0.12 * h)      # marker box: include the canopy/rock body, not just the trunk
        lo = np.array([c[0] - rb, c[1] - rb, min(c[2], top[2])]); hi = np.array([c[0] + rb, c[1] + rb, max(c[2], top[2])])
        items.append({'name': '%s#%d' % (ins['kind'], i), 'kind': ins['kind'], 'index': i, 'center': c, 'foot': foot, 'radius': r,
                      'height': h, 'z0': c[2], 'z1': c[2] + h, 'lo': lo, 'hi': hi, 'sink': float(ins.get('sink_m', 0.0)),
                      'max_slope': ins.get('max_slope_deg'), 'allow_on_path': ins.get('allow_on_path', False),
                      'allow_water': ins.get('allow_water', False), 'shape': 'box' if ins.get('size_m') else 'cyl',
                      'size': ins.get('size_m'), 'yaw': ins.get('yaw_deg', 0)})
    return items


def items_from_scene(items_json):
    raw = json.load(open(items_json))['items']
    items = []
    for i, it in enumerate(raw):
        V = np.asarray(it['verts'], float)
        lo, hi = V.min(0), V.max(0); h = hi[2] - lo[2]
        low = V[V[:, 2] <= lo[2] + max(0.03, 0.04 * h)]
        foot = low
        if len(low) >= 3:
            try:
                hull = ConvexHull(low[:, :2]); foot = low[hull.vertices]
            except Exception:
                pass
        cen = np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]])
        foot = np.vstack([foot, [[foot[:, 0].mean(), foot[:, 1].mean(), lo[2]]]])
        items.append({'name': it['name'], 'kind': it['kind'], 'index': i, 'center': cen, 'foot': foot, 'verts': V,
                      'radius': 0.5 * max(hi[0] - lo[0], hi[1] - lo[1]), 'height': h, 'z0': lo[2], 'z1': hi[2], 'lo': lo, 'hi': hi,
                      'sink': 0.0, 'max_slope': it.get('max_slope_deg'), 'allow_on_path': it.get('allow_on_path', False),
                      'allow_water': False, 'shape': 'mesh'})
    return items


# ------------------------------------------------------------------------------------------------ checks
def run_checks(items, ground, tol, corridors=None, road_dist=None, water_dist=None, allow_pairs=()):
    problems = []
    allow = set()
    for a in allow_pairs or []:
        x, y = a.split(':'); allow |= {(x, y), (y, x)}
    for it in items:
        f = it['foot']
        gz = ground.z(f[:, :2])
        gap = f[:, 2] - gz
        h = max(it['height'], 1e-3)
        # FLOATING: hovering (all of the base above ground) or a hanging edge
        edge_tol = max(tol['float_edge_m'], 0.08 * it['radius'])
        if gap.min() > tol['float_m']:
            problems.append(prob('FLOATING', it, 'base %.2f m above the ground everywhere (max %.2f m)' % (gap.min(), gap.max()),
                                 {'gap_m': round(float(gap.min()), 3)}))
        elif gap.max() > edge_tol and it['shape'] != 'mesh' or (it['shape'] == 'mesh' and gap.max() > edge_tol and (gap > edge_tol).mean() > 0.25):
            problems.append(prob('FLOATING', it, 'base edge %.2f m above the ground (downhill side hangs)' % gap.max(),
                                 {'gap_m': round(float(gap.max()), 3)}))
        # BURIED
        cz = float(ground.z(it['center'][None, :2])[0])
        depth = cz - it['z0']
        allowed = it['sink'] + max(tol['bury_m'], tol['bury_frac'] * h)
        if it['shape'] == 'cyl':
            allowed += it.get('radius', 0) * math.tan(math.radians(min(float(ground.slope_at(it['center'][None, :2])[0]), 60)))
        if depth > allowed or it['z1'] < cz:
            problems.append(prob('BURIED', it, '%.2f m below the ground at its centre (%.0f%% of its height; allowed %.2f m)' % (depth, 100 * depth / h, allowed),
                                 {'depth_m': round(float(depth), 3)}))
        # ON_STEEP_SLOPE (mean over the footprint)
        sl = float(np.mean(ground.slope_at(f[:, :2])))
        lim = it['max_slope'] if it.get('max_slope') is not None else tol['slope_deg']
        if sl > lim + 1.0:
            problems.append(prob('ON_STEEP_SLOPE', it, 'ground slope %.0f deg > %.0f deg' % (sl, lim), {'slope_deg': round(sl, 1)}))
        # BLOCKS_PATH
        if not it.get('allow_on_path'):
            hit = None
            if road_dist is not None:
                if it['shape'] == 'box':      # footprint corners/edges against the road's signed distance
                    dd = float(road_dist(it['foot'][:, :2]).min()) + it['radius']
                else:
                    dd = float(road_dist(it['center'][None, :2])[0])
                if dd < it['radius'] * 0.9:
                    hit = 'road (%.1f m from its edge, footprint radius %.1f m)' % (dd, it['radius'])
            for cor in corridors or []:
                pth = np.asarray(cor['path'], float); half = cor.get('width_m', 2.0) / 2
                seg_d = _dist_to_poly(it['center'][:2], pth)
                if seg_d < half + it['radius'] * 0.9:
                    hit = 'corridor %s (centre %.1f m from its centreline, half width %.1f)' % (cor.get('name', '?'), seg_d, half)
            if hit:
                problems.append(prob('BLOCKS_PATH', it, 'in walkable ' + hit))
    # INTERPENETRATING
    if items:
        C = np.array([it['center'][:2] for it in items]); R = np.array([it['radius'] for it in items])
        tree = cKDTree(C)
        pairs = tree.query_pairs(float(R.max()) * 2)
        hulls = {}
        for i, j in sorted(pairs):
            a, b = items[i], items[j]
            if (a['kind'], b['kind']) in allow:
                continue
            if a['z1'] < b['z0'] or b['z1'] < a['z0']:
                continue
            if a['shape'] == 'mesh':
                if np.any(a['hi'][:2] < b['lo'][:2]) or np.any(b['hi'][:2] < a['lo'][:2]):
                    continue
                fa = _inside_frac(a['verts'], b, hulls); fb = _inside_frac(b['verts'], a, hulls)
                if max(fa, fb) > tol['pen_frac']:
                    problems.append(prob('INTERPENETRATING', a, 'overlaps %s: %.0f%% / %.0f%% of vertices inside the other' % (b['name'], fa * 100, fb * 100),
                                         {'other': b['name'], 'bbox': [list(np.minimum(a['lo'], b['lo'])), list(np.maximum(a['hi'], b['hi']))]}))
            else:
                d = float(np.hypot(*(C[i] - C[j])))
                ov = R[i] + R[j] - d
                if a['shape'] == 'box' or b['shape'] == 'box':
                    ov = min(ov, _box_overlap(a, b))
                if ov > tol['pen_m']:
                    problems.append(prob('INTERPENETRATING', a, 'overlaps %s by %.2f m (centres %.2f m apart)' % (b['name'], ov, d),
                                         {'other': b['name'], 'bbox': [list(np.minimum(a['lo'], b['lo'])), list(np.maximum(a['hi'], b['hi']))]}))
    # SCALE_OUTLIER per kind
    by = {}
    for it in items:
        by.setdefault(it['kind'], []).append(it)
    for k, its in by.items():
        if len(its) < tol['min_kind_n']:
            continue
        hs = np.array([max(it['height'], 1e-4) for it in its]); med = float(np.median(hs))
        for it, hv in zip(its, hs):
            ratio = hv / med
            if ratio > tol['scale_ratio'] or ratio < 1 / tol['scale_ratio']:
                problems.append(prob('SCALE_OUTLIER', it, 'height %.2f m is %.2fx the %s median %.2f m' % (hv, ratio, k, med), {'ratio': round(float(ratio), 2)}))
    return problems


def _dist_to_poly(p, pth):
    a = pth[:-1]; b = pth[1:]; ab = b - a
    t = np.clip(((p - a) * ab).sum(1) / np.maximum((ab * ab).sum(1), 1e-9), 0, 1)
    return float(np.min(np.hypot(*(a + ab * t[:, None] - p).T)))


def _footprint_poly(it):
    from shapely.geometry import Polygon, Point
    if it['shape'] == 'box':
        return Polygon(it['foot'][:4, :2])
    return Point(*it['center'][:2]).buffer(it['radius'], 16)


def _box_overlap(a, b):
    """Penetration depth estimate between footprints where at least one is a box (houses on pads)."""
    pa, pb = _footprint_poly(a), _footprint_poly(b)
    inter = pa.intersection(pb)
    if inter.is_empty:
        return 0.0
    return min(math.sqrt(inter.area), inter.area / max(1e-6, min(a['radius'], b['radius'])))


def _inside_frac(V, other, cache):
    key = other['name']
    if key not in cache:
        W = other['verts']
        try:
            cache[key] = Delaunay(W[ConvexHull(W).vertices])
        except Exception:
            cache[key] = None
    d = cache[key]
    if d is None:
        return 0.0
    # shrink test points slightly toward their own centroid so touching faces don't count
    c = V.mean(0); Vs = c + (V - c) * 0.98
    return float((d.find_simplex(Vs) >= 0).mean())


def summarize(problems):
    out = {}
    for p in problems:
        out[p['code']] = out.get(p['code'], 0) + 1
    return out


def terrain_ground(tdir):
    import tr_gen as G
    meta, H, F = G.load_terrain(tdir)
    g = Ground(H, (0.0, 0.0), meta['cell_m'])
    grid = G.Grid(meta['size'], meta['world_m'])

    def road_dist(xy):
        return grid.sample(F['dist_road'], np.atleast_2d(xy))

    def water_dist(xy):
        return grid.sample(F['dist_water'], np.atleast_2d(xy))
    has_road = bool((F['road'] > 0.5).any())
    return meta, g, (road_dist if has_road else None), water_dist


def check_instances(doc, tdir, opts=None, corridors=None):
    tol = dict(TOL); tol.update({k: v for k, v in (opts or {}).items() if k in TOL})
    meta, g, rd, wd = terrain_ground(tdir)
    items = items_from_instances(doc)
    problems = run_checks(items, g, tol, (corridors or {}).get('corridors') if isinstance(corridors, dict) else corridors, rd, wd,
                          (opts or {}).get('allow_pairs', ()))
    return {'problems': problems, 'n_items': len(items), 'by_code': summarize(problems), 'tolerances': tol, 'mode': 'instances',
            'scene_bbox': [[0, 0, meta['min_m']], [meta['world_m'], meta['world_m'], meta['max_m']]], '_items': items}


def check_scene(items_json, ground_npz, opts=None, corridors=None):
    tol = dict(TOL); tol.update({k: v for k, v in (opts or {}).items() if k in TOL})
    z = np.load(ground_npz)
    g = Ground(z['Z'], z['origin'], float(z['cell'][0]))
    items = items_from_scene(items_json)
    problems = run_checks(items, g, tol, (corridors or {}).get('corridors') if isinstance(corridors, dict) else corridors, None, None,
                          (opts or {}).get('allow_pairs', ()))
    if items:
        lo = np.min([it['lo'] for it in items], 0); hi = np.max([it['hi'] for it in items], 0)
    else:
        lo = np.array([g.o[0], g.o[1], 0]); hi = lo + 1
    return {'problems': problems, 'n_items': len(items), 'by_code': summarize(problems), 'tolerances': tol, 'mode': 'scene',
            'scene_bbox': [lo.tolist(), hi.tolist()], '_items': items, '_ground': g}


# ------------------------------------------------------------------------------------------------ pictures
def _font(sz):
    for f in ('/System/Library/Fonts/Supplemental/Arial Bold.ttf', '/System/Library/Fonts/Helvetica.ttc', '/Library/Fonts/Arial.ttf'):
        if os.path.exists(f):
            try:
                return ImageFont.truetype(f, sz)
            except Exception:
                pass
    return ImageFont.load_default()


KIND_COLS = [(200, 40, 40), (40, 110, 230), (120, 120, 120), (150, 220, 90), (10, 80, 60), (230, 200, 30), (40, 140, 40), (170, 60, 200), (240, 130, 30), (90, 50, 20)]


def density_map(tdir, doc, out_png, size=1024):
    meta = json.load(open(os.path.join(tdir, 'terrain.json')))
    rel = Image.open(os.path.join(tdir, 'relief.png')).convert('RGB').resize((size, size), Image.BILINEAR)
    rel = Image.blend(rel, Image.new('RGB', rel.size, (235, 235, 230)), 0.35)
    d = ImageDraw.Draw(rel); W = meta['world_m']; s = size / W
    kinds = list(doc['counts'].keys()); col = {k: KIND_COLS[i % len(KIND_COLS)] for i, k in enumerate(kinds)}
    for feat, rgb in (('rivers', (30, 90, 200)), ('roads', (120, 80, 40))):
        for f in meta.get(feat, []):
            pts = [(x * s, (W - z) * s) for x, z in f['path']]
            if len(pts) > 1:
                d.line(pts, fill=rgb, width=max(2, int(f.get('width_m', 4) * s)))
    for ins in doc['instances']:
        x, z = ins['position'][0] * s, (W - ins['position'][2]) * s
        r = max(1.5, ins.get('radius_m', 0.5) * s * (1.0 if ins.get('size_m') else 1.6))
        if ins.get('size_m'):
            w, dd = ins['size_m']; yaw = math.radians(ins.get('yaw_deg', 0)); pts = []
            for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                lx, lz = sx * w / 2, sz * dd / 2
                pts.append(((ins['position'][0] + lx * math.cos(yaw) + lz * math.sin(yaw)) * s,
                            (W - (ins['position'][2] - lx * math.sin(yaw) + lz * math.cos(yaw))) * s))
            d.polygon(pts, fill=col[ins['kind']], outline=(255, 255, 255))
        else:
            d.ellipse([x - r, z - r, x + r, z + r], fill=col[ins['kind']])
    f = _font(18); y = 8
    for k in kinds:
        d.rectangle([8, y, 26, y + 18], fill=col[k], outline=(0, 0, 0)); d.text((32, y), '%s  %d' % (k, doc['counts'][k]), fill=(0, 0, 0), font=f); y += 24
    d.text((size - 70, 8), 'N ^', fill=(0, 0, 0), font=_font(22))
    rel.save(out_png)
    return out_png


def overlay_png(res, out_png, terrain_dir=None, size=1024):
    items = res['_items']; probs = res['problems']
    if terrain_dir:
        meta = json.load(open(os.path.join(terrain_dir, 'terrain.json')))
        img = Image.open(os.path.join(terrain_dir, 'relief.png')).convert('RGB').resize((size, size))
        x0, y0, ext = 0.0, 0.0, meta['world_m']
    else:
        g = res['_ground']
        lo, hi = res['scene_bbox'][0], res['scene_bbox'][1]
        gx0, gy0 = g.o; gx1 = gx0 + (g.Z.shape[1] - 1) * g.cell; gy1 = gy0 + (g.Z.shape[0] - 1) * g.cell
        x0, y0 = min(lo[0], gx0), min(lo[1], gy0); ext = max(max(hi[0], gx1) - x0, max(hi[1], gy1) - y0)
        gz, gyy = np.gradient(g.Z, g.cell)
        hs = np.clip(0.6 + (-gz * 0.5 + gyy * 0.5) * 0.6, 0, 1)
        im = Image.fromarray((np.flipud(hs) * 200 + 30).astype(np.uint8)).convert('RGB')
        img = Image.new('RGB', (size, size), (40, 40, 40))
        s0 = size / ext
        im = im.resize((max(1, int(g.Z.shape[1] * g.cell * s0)), max(1, int(g.Z.shape[0] * g.cell * s0))))
        img.paste(im, (int((gx0 - x0) * s0), int(size - (gy1 - y0) * s0)))
    s = size / ext
    d = ImageDraw.Draw(img, 'RGBA')

    def px(x, y):
        return (x - x0) * s, size - (y - y0) * s
    bad = {}
    for p in probs:
        bad.setdefault(p['where'], []).append(p['code'])
    for it in items:
        if it['shape'] == 'mesh' and len(it['foot']) >= 3:
            pts = [px(*v[:2]) for v in it['foot'][:-1]]
            d.polygon(pts, outline=(255, 255, 255, 200))
        else:
            cx, cy = px(*it['center'][:2]); r = max(1.5, it['radius'] * s)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255, 90))
    f = _font(max(12, size // 70))
    for name, codes in bad.items():
        it = next((i for i in items if i['name'] == name), None)
        if it is None:
            continue
        cx, cy = px(*it['center'][:2]); r = max(8, it['radius'] * s * 1.8)
        c = CODE_RGB.get(codes[0], (255, 255, 255))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=c + (255,), width=3)
        d.text((cx + r + 2, cy - r), '/'.join(sorted(set(codes))), fill=c + (255,), font=f, stroke_width=2, stroke_fill=(0, 0, 0))
    y = 6
    for code, rgb in CODE_RGB.items():
        n = res['by_code'].get(code, 0)
        d.rectangle([6, y, 22, y + 16], fill=rgb + (255,)); d.text((28, y), '%s %d' % (code, n), fill=(255, 255, 255), font=f, stroke_width=2, stroke_fill=(0, 0, 0)); y += 22
    img.save(out_png)
    return out_png


def focus_views(problems, n=3):
    out = []
    seen = []
    for p in problems:
        c = np.array(p['xyz'])
        if any(np.hypot(*(c[:2] - s[:2])) < 15 for s in seen):
            continue
        seen.append(c)
        ext = max(6.0, float(np.max(np.array(p['bbox'][1]) - np.array(p['bbox'][0]))) * 2.5)
        out.append({'eye': [c[0] + ext * 0.8, c[1] - ext * 1.1, ext * 1.0 + 3.0], 'target': [c[0], c[1], 0.5], 'lens': 30, 'agl': True})
        if len(out) >= n:
            break
    return out
