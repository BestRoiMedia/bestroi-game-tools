"""House Opener: analyze a house shell (runs inside Blender).

Finds: merged vs separate meshes, materials (classified by name), UV sets, tris, floor level, eave height,
storeys, glass windows (connected glass faces), hole loops (existing openings), door-material clusters,
the interior plan per storey (slice + flood fill), interior rectangles, wall thickness and volume.
"""
import bpy, bmesh, math, re
from collections import defaultdict
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np
import ho_util as U

CLASS_RX = [
    ('glass', r'glass|glazing|windowpane|window_glass'),
    ('garage', r'garage'),
    ('door', r'door'),
    ('frame', r'frame|trim|molding|moulding|sill'),
    ('roof', r'roof|shingle|gutter|chimney'),
    ('floor', r'floor|porch|deck|plank_floor'),
    ('foundation', r'foundation|concrete|plinth'),
    ('wall', r'wall|siding|plank|brick|stone|clapboard|wood'),
]


def classify(name):
    low = name.lower()
    for cls, rx in CLASS_RX:
        if re.search(rx, low):
            return cls
    return 'other'


def load_shell(src):
    """Import + recentre. Returns (objects, pivot_offset)."""
    objs = [o for o in U.import_model(src) if o.type == 'MESH']
    lo, hi = U.world_bbox(objs)
    off = Vector((-(lo.x + hi.x) / 2, -(lo.y + hi.y) / 2, -lo.z))
    U.translate_all(objs, off)
    for o in objs:
        o['ho_role'] = 'shell'
        for m in o.data.materials:
            if m is not None and 'ho_unity_name' not in m:
                m['ho_unity_name'] = m.name
    return objs, [round(-off.x, 4), round(-off.y, 4), round(-off.z, 4)]


def material_stats(objs):
    st = {}
    for o in objs:
        me = o.data
        for p in me.polygons:
            m = me.materials[p.material_index].name if me.materials and me.materials[p.material_index] else '(none)'
            s = st.setdefault(m, {'class': classify(m), 'tris': 0, 'area': 0.0, 'z': [1e9, -1e9]})
            s['tris'] += len(p.vertices) - 2; s['area'] += p.area
            for i in p.vertices:
                z = (o.matrix_world @ me.vertices[i].co).z
                s['z'][0] = min(s['z'][0], z); s['z'][1] = max(s['z'][1], z)
    for s in st.values():
        s['area'] = round(s['area'], 2); s['z'] = [round(s['z'][0], 3), round(s['z'][1], 3)]
    return st


def face_classes(o):
    me = o.data
    return [classify(me.materials[p.material_index].name) if me.materials and me.materials[p.material_index] else 'other'
            for p in me.polygons]


def detect_floor(objs, hi_z):
    """Ground-floor level = the strongest band of upward faces between 5 cm and 2 m (porch deck, sill plates,
    foundation top). Falls back to the lowest wall-material vertex."""
    bins = defaultdict(float)
    wall_min = []
    for o in objs:
        me = o.data; fc = face_classes(o)
        for p, c in zip(me.polygons, fc):
            z = p.center.z
            if p.normal.z > 0.95 and 0.05 < z < 2.0 and c not in ('roof', 'glass'):
                bins[round(z / 0.02) * 0.02] += p.area * (2.0 if c == 'floor' else 1.0)
            if c == 'wall' and abs(p.normal.z) < 0.2:
                wall_min.append(min(me.vertices[i].co.z for i in p.vertices))
    if bins:
        z, a = max(bins.items(), key=lambda kv: kv[1])
        if a > 1.0:
            return round(z, 3), 'up_faces'
    if wall_min:
        return round(float(np.percentile(wall_min, 5)), 3), 'wall_base'
    return 0.0, 'default'


def detect_eave(objs, floor_z):
    zs = []
    for o in objs:
        me = o.data; fc = face_classes(o)
        for p, c in zip(me.polygons, fc):
            if (c == 'roof' or 0.2 < abs(p.normal.z) < 0.97) and p.area > 0.2 and p.center.z > floor_z + 1.8:
                zs.append(min(me.vertices[i].co.z for i in p.vertices))
    if not zs:
        return None
    return round(float(np.percentile(zs, 3)), 3)


def components(o, mask_fn):
    """Connected components (shared vertex after weld) of faces where mask_fn(face, cls) is true."""
    bm = bmesh.new(); bm.from_mesh(o.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.002)
    bm.faces.ensure_lookup_table()
    mats = o.data.materials
    sel = set(f.index for f in bm.faces if mask_fn(f, classify(mats[f.material_index].name) if mats and mats[f.material_index] else 'other'))
    seen = set(); comps = []
    for fi in sel:
        if fi in seen:
            continue
        st = [fi]; seen.add(fi); comp = []
        while st:
            f = bm.faces[st.pop()]; comp.append(f)
            for v in f.verts:
                for g in v.link_faces:
                    if g.index in sel and g.index not in seen:
                        seen.add(g.index); st.append(g.index)
        pts = [v.co.copy() for f in comp for v in f.verts]
        n = Vector((0, 0, 0)); area = 0.0
        for f in comp:
            n += f.normal * f.calc_area(); area += f.calc_area()
        comps.append({'pts': pts, 'normal': n.normalized() if n.length > 1e-9 else Vector((0, 0, 1)), 'area': area,
                      'faces': len(comp)})
    bm.free()
    return comps


def bbox_of(pts):
    lo = [min(p[i] for p in pts) for i in range(3)]; hi = [max(p[i] for p in pts) for i in range(3)]
    return lo, hi


def opening_from_bbox(lo, hi, normal, kind, source):
    """Describe a vertical opening by its wall axis ('x' = wall runs along X, normal along Y)."""
    nx, ny = abs(normal.x), abs(normal.y)
    if nx < 0.5 and ny < 0.5:
        # use the thin bbox axis instead
        axis = 'x' if (hi[1] - lo[1]) < (hi[0] - lo[0]) else 'y'
        sign = 0
    else:
        axis = 'x' if ny >= nx else 'y'
        sign = (1 if normal.y > 0 else -1) if axis == 'x' else (1 if normal.x > 0 else -1)
    if axis == 'x':
        plane = (lo[1] + hi[1]) / 2; s0, s1 = lo[0], hi[0]
    else:
        plane = (lo[0] + hi[0]) / 2; s0, s1 = lo[1], hi[1]
    return {'kind': kind, 'source': source, 'axis': axis, 'plane': round(plane, 3), 'out_sign': sign,
            's0': round(s0, 3), 's1': round(s1, 3), 'z0': round(lo[2], 3), 'z1': round(hi[2], 3),
            'width': round(s1 - s0, 3), 'height': round(hi[2] - lo[2], 3),
            'center': [round((lo[0] + hi[0]) / 2, 3), round((lo[1] + hi[1]) / 2, 3), round((lo[2] + hi[2]) / 2, 3)]}


def merge_windows(wins):
    """Merge glass clusters of one window (panes split by muntins) into one opening."""
    out = []
    for w in sorted(wins, key=lambda w: (w['axis'], w['plane'], w['s0'])):
        m = None
        for o in out:
            if o['axis'] == w['axis'] and abs(o['plane'] - w['plane']) < 0.25 and w['s0'] <= o['s1'] + 0.2 and \
               abs(w['z0'] - o['z0']) < 0.2 and abs(w['z1'] - o['z1']) < 0.2:
                m = o; break
        if m is None:
            out.append(dict(w))
        else:
            m['s0'] = min(m['s0'], w['s0']); m['s1'] = max(m['s1'], w['s1'])
            m['z0'] = min(m['z0'], w['z0']); m['z1'] = max(m['z1'], w['z1'])
            m['width'] = round(m['s1'] - m['s0'], 3); m['height'] = round(m['z1'] - m['z0'], 3)
            c = m['center']
            if m['axis'] == 'x':
                m['center'] = [round((m['s0'] + m['s1']) / 2, 3), c[1], round((m['z0'] + m['z1']) / 2, 3)]
            else:
                m['center'] = [c[0], round((m['s0'] + m['s1']) / 2, 3), round((m['z0'] + m['z1']) / 2, 3)]
    return out


def hole_loops(o, floor_z):
    """Boundary-edge loops that form vertical rectangles: existing door/garage holes in the shell."""
    bm = bmesh.new(); bm.from_mesh(o.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.002)
    bnd = [e for e in bm.edges if len(e.link_faces) == 1]
    adj = defaultdict(list)
    for e in bnd:
        for v in e.verts:
            adj[v.index].append(e)
    seen = set(); out = []
    for e in bnd:
        if e.index in seen:
            continue
        st = [e]; seen.add(e.index); comp = []
        while st:
            x = st.pop(); comp.append(x)
            for v in x.verts:
                for y in adj[v.index]:
                    if y.index not in seen:
                        seen.add(y.index); st.append(y)
        pts = [v.co.copy() for x in comp for v in x.verts]
        lo, hi = bbox_of(pts)
        ex, ey, ez = hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]
        thin, wide = min(ex, ey), max(ex, ey)
        if thin < 0.4 and 0.7 <= wide <= 6.0 and 1.8 <= ez <= 3.4 and abs(lo[2] - floor_z) < 0.3:
            nrm = Vector((0, 1, 0)) if ex >= ey else Vector((1, 0, 0))
            kind = 'garage' if wide > 2.2 else 'door'
            out.append(opening_from_bbox(lo, hi, nrm, kind, 'hole_loop'))
    bm.free()
    # dedupe (inner/outer loops of the same hole)
    ded = []
    for h in sorted(out, key=lambda h: -h['width']):
        if not any(d['axis'] == h['axis'] and abs(d['plane'] - h['plane']) < 0.5 and h['s0'] < d['s1'] and h['s1'] > d['s0'] for d in ded):
            ded.append(h)
    return ded


def plan_mask(objs, grid, z_list, extra_fill=(), close_r=0.25, skip=None):
    """Interior plan at a storey: rasterise slices at each z, close small gaps, flood from outside."""
    wall = grid.zeros()
    for z in z_list:
        for a, b, _ in U.slice_segments(objs, z, skip=skip):
            grid.raster_segment(wall, a, b)
    for a, b in extra_fill:
        grid.raster_segment(wall, a, b)
    rc = max(1, int(round(close_r / grid.cell)))
    closed = U.dilate(wall, rc)
    outside = U.flood(~closed, U.border_seeds(closed.shape))
    inside = ~outside & ~closed
    inside = U.dilate(inside, rc) & ~U.dilate(wall, 1)
    return wall, inside


def largest_rects(mask, grid, min_side=2.0, min_area=5.0, max_rects=4, cover=0.93):
    """Greedy maximal-rectangle cover of the interior mask (axis aligned), in metres."""
    m = mask.copy(); total = mask.sum(); rects = []
    if total == 0:
        return rects
    while len(rects) < max_rects:
        best = None
        h = np.zeros(m.shape[1], dtype=int)
        for i in range(m.shape[0]):
            h = np.where(m[i], h + 1, 0)
            st = []
            for j in range(len(h) + 1):
                cur = h[j] if j < len(h) else 0
                start = j
                while st and st[-1][1] >= cur:
                    s, hh = st.pop()
                    area = hh * (j - s)
                    if best is None or area > best[0]:
                        best = (area, i - hh + 1, s, i, j - 1)
                    start = s
                st.append((start, cur))
        if best is None or best[0] == 0:
            break
        area, i0, j0, i1, j1 = best
        x0, y0 = grid.xy(i0, j0); x1, y1 = grid.xy(i1, j1)
        w, d = x1 - x0, y1 - y0
        if min(w, d) < min_side or w * d < min_area:
            break
        rects.append([round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)])
        m[i0:i1 + 1, j0:j1 + 1] = False
        if 1 - m.sum() / total >= cover:
            break
    return rects


def refine_rect(rect, bvh, z, max_d=1.5):
    """Snap each rect edge to the nearest shell surface by casting rays outward from inside."""
    x0, y0, x1, y1 = rect
    out = list(rect)
    for k, (axis, sign) in enumerate([('x', -1), ('y', -1), ('x', 1), ('y', 1)]):
        hits = []
        for t in np.linspace(0.15, 0.85, 9):
            if axis == 'x':
                y = y0 + (y1 - y0) * t; x = (x0 if sign < 0 else x1) - sign * 0.3
                o = Vector((x, y, z)); d = Vector((sign, 0, 0))
            else:
                x = x0 + (x1 - x0) * t; y = (y0 if sign < 0 else y1) - sign * 0.3
                o = Vector((x, y, z)); d = Vector((0, sign, 0))
            loc, nrm, idx, dist = bvh.ray_cast(o, d, max_d)
            if loc is not None:
                hits.append(loc.x if axis == 'x' else loc.y)
        if len(hits) >= 3:
            out[k] = round(float(np.median(hits)), 3)
    return out


def wall_thickness(bvh, rects, z):
    th = []
    for r in rects:
        cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        for d in (Vector((1, 0, 0)), Vector((-1, 0, 0)), Vector((0, 1, 0)), Vector((0, -1, 0))):
            o = Vector((cx, cy, z))
            loc, n, i, dist = bvh.ray_cast(o, d, 40)
            if loc is None:
                continue
            loc2, n2, i2, d2 = bvh.ray_cast(loc + d * 0.003, d, 0.8)
            th.append(round(d2 + 0.003, 3) if loc2 is not None else 0.0)
    if not th:
        return None, True
    med = float(np.median(th))
    return round(med, 3), med < 0.02


def bvh_of(objs):
    verts = []; polys = []
    for o in objs:
        base = len(verts)
        mw = o.matrix_world
        verts.extend([mw @ v.co for v in o.data.vertices])
        polys.extend([[base + i for i in p.vertices] for p in o.data.polygons])
    return BVHTree.FromPolygons(verts, polys, epsilon=0.0)


def analyze_scene(objs, opts):
    """Core analysis on already-loaded shell objects (shared by analyze and open)."""
    lo, hi = U.world_bbox(objs)
    floor_z, floor_src = (opts['floor_z'], 'override') if opts.get('floor_z') is not None else detect_floor(objs, hi.z)
    eave = detect_eave(objs, floor_z)
    # windows
    wins = []
    doors_mat = []
    for o in objs:
        for c in components(o, lambda f, cls: cls == 'glass'):
            l, h = bbox_of(c['pts'])
            if c['area'] < 0.05:
                continue
            wins.append(opening_from_bbox(l, h, c['normal'], 'window', 'glass'))
        for c in components(o, lambda f, cls: cls == 'door' and abs(f.normal.z) < 0.3):
            l, h = bbox_of(c['pts'])
            if h[2] - l[2] > 1.6 and c['area'] > 0.8:
                doors_mat.append(opening_from_bbox(l, h, c['normal'], 'door', 'door_material'))
    wins = merge_windows(wins)
    holes = []
    for o in objs:
        holes += hole_loops(o, floor_z)
    storey_h = opts.get('storey_h')
    if not storey_h:
        storey_h = min(3.0, max(2.5, (eave - floor_z) if eave else 2.8))
        if eave and eave - floor_z > 4.8:
            storey_h = min(3.0, (eave - floor_z) / 2)
    storey_h = round(storey_h, 3)
    upper_wins = [w for w in wins if w['center'][2] > floor_z + storey_h + 0.3]
    two_full = bool(eave and eave - floor_z > 4.8)
    upper = 'none'
    if two_full:
        upper = 'full'
    elif upper_wins or (hi.z - floor_z) > storey_h + 2.6:
        upper = 'attic'
    grid = U.Grid((lo.x, lo.y), (hi.x, hi.y), cell=opts.get('cell', 0.1), pad=1.0)
    fills = []
    for h in holes:
        if h['axis'] == 'x':
            fills.append(((h['s0'], h['plane']), (h['s1'], h['plane'])))
        else:
            fills.append(((h['plane'], h['s0']), (h['plane'], h['s1'])))
    storeys = []
    levels = [floor_z] + ([floor_z + storey_h] if upper != 'none' else [])
    bvh = bvh_of(objs)
    foot = (hi.x - lo.x) * (hi.y - lo.y)
    for si, fz in enumerate(levels):
        zl = [fz + 0.5, fz + 1.3, fz + min(2.2, storey_h - 0.4)]
        # close gaps of growing size until an interior appears (door holes, then garage-sized holes)
        for cr in (0.25, 0.65, 1.3, 2.6):
            wall, inside = plan_mask(objs, grid, zl, extra_fill=fills, close_r=cr)
            if float(inside.sum()) * grid.cell ** 2 > 0.3 * foot:
                break
        area = float(inside.sum()) * grid.cell ** 2
        rects = largest_rects(inside, grid)
        rects = [refine_rect(r, bvh, fz + 1.2) for r in rects]
        st = {'index': si, 'floor_z': round(fz, 3), 'height': storey_h, 'interior_area_m2': round(area, 2),
              'rects': rects, 'slice_z': [round(z, 3) for z in zl]}
        if si > 0:
            # usable upper storey = area where full standing height is available
            wall2, inside2 = plan_mask(objs, grid, [fz + 1.9], extra_fill=fills)
            st['standing_area_m2'] = round(float((inside & inside2).sum()) * grid.cell ** 2, 2)
        storeys.append(st)
        if si == 0:
            mask0, wall0 = inside, wall
    th, thin = wall_thickness(bvh, storeys[0]['rects'], floor_z + 1.2)
    # door candidates: holes > ray-scanned open columns > door-material
    scanned = scan_openings(bvh, storeys[0]['rects'], floor_z, holes)
    holes += scanned
    door_cands = [h for h in holes if h['kind'] == 'door'] + doors_mat
    garage_cands = [h for h in holes if h['kind'] == 'garage']
    for d in door_cands + garage_cands:
        d['outward'] = outward_sign(d, storeys[0]['rects'])
    for w in wins:
        w['outward'] = outward_sign(w, storeys[0]['rects'] if w['center'][2] < floor_z + storey_h else
                                    (storeys[1]['rects'] if len(storeys) > 1 else storeys[0]['rects']))
        w['storey'] = 0 if w['center'][2] < floor_z + storey_h else 1
    porch = detect_porch(objs, floor_z, storeys[0]['rects'])
    tris = sum(U.tris_of(o) for o in objs)
    uvs = sorted(set(len(o.data.uv_layers) for o in objs))
    return {
        'bbox': {'min': [round(v, 3) for v in lo], 'max': [round(v, 3) for v in hi],
                 'size': [round(hi[i] - lo[i], 3) for i in range(3)]},
        'meshes': len(objs), 'merged_shell': len(objs) == 1 and len(objs[0].data.materials) > 3,
        'tris': tris, 'uv_sets': uvs, 'has_uv2': all(len(o.data.uv_layers) >= 2 for o in objs),
        'floor_z': floor_z, 'floor_source': floor_src, 'eave_z': eave, 'storey_height': storey_h,
        'upper': upper, 'storeys': storeys,
        'windows': wins, 'door_candidates': door_cands, 'garage_candidates': garage_cands,
        'porch': porch,
        'wall_thickness_m': th, 'single_sided_walls': thin,
        'interior_volume_m3': round(sum(s['interior_area_m2'] for s in storeys[:1]) * storey_h, 1),
        '_grid': grid, '_mask0': mask0, '_wall0': wall0, '_bvh': bvh,
    }


def scan_openings(bvh, rects, fz, known, step=0.1):
    """Open columns in the exterior walls: horizontal rays from 0.5 m inside each rect edge at 0.3/1.0/1.8 m
    above the floor all pass >= 0.6 m beyond the edge.  Runs >= 0.7 m wide become door (or garage) holes."""
    out = []
    def inside_any(x, y):
        return any(r[0] - 0.05 < x < r[2] + 0.05 and r[1] - 0.05 < y < r[3] + 0.05 for r in rects)
    for r in rects:
        for edge in 'NSEW':
            if edge in 'NS':
                axis = 'x'; plane = r[3] if edge == 'N' else r[1]; sgn = 1 if edge == 'N' else -1
                lo_s, hi_s = r[0], r[2]
            else:
                axis = 'y'; plane = r[2] if edge == 'E' else r[0]; sgn = 1 if edge == 'E' else -1
                lo_s, hi_s = r[1], r[3]
            run = []
            ss = list(np.arange(lo_s + 0.15, hi_s - 0.15, step))
            for s in ss + [None]:
                open_ = False
                if s is not None:
                    beyond = (s, plane + sgn * 0.7) if axis == 'x' else (plane + sgn * 0.7, s)
                    if not inside_any(*beyond):
                        open_ = True
                        for h in (0.3, 1.0, 1.8):
                            o = Vector((s, plane - sgn * 0.5, fz + h)) if axis == 'x' else Vector((plane - sgn * 0.5, s, fz + h))
                            d = Vector((0, sgn, 0)) if axis == 'x' else Vector((sgn, 0, 0))
                            loc, n, i, dist = bvh.ray_cast(o, d, 1.1)
                            if loc is not None:
                                open_ = False; break
                if open_:
                    run.append(s)
                    continue
                if run and run[-1] - run[0] + step >= 0.7:
                    s0, s1 = run[0] - step / 2, run[-1] + step / 2
                    if not any(k['axis'] == axis and abs(k['plane'] - plane) < 0.6 and k['s0'] < s1 and k['s1'] > s0 for k in known + out):
                        # height: ray up the middle of the run from inside the plane
                        mid = (s0 + s1) / 2
                        top = fz + 2.4
                        for hz in np.arange(1.8, 3.6, 0.05):     # first height where the wall closes above
                            o = Vector((mid, plane - sgn * 0.5, fz + hz)) if axis == 'x' else Vector((plane - sgn * 0.5, mid, fz + hz))
                            d = Vector((0, sgn, 0)) if axis == 'x' else Vector((sgn, 0, 0))
                            loc, n, i, dist = bvh.ray_cast(o, d, 1.1)
                            if loc is not None:
                                top = fz + hz; break
                        lo3 = [s0, plane - 0.05, fz] if axis == 'x' else [plane - 0.05, s0, fz]
                        hi3 = [s1, plane + 0.05, top] if axis == 'x' else [plane + 0.05, s1, top]
                        nrm = Vector((0, 1, 0)) if axis == 'x' else Vector((1, 0, 0))
                        op = opening_from_bbox(lo3, hi3, nrm, 'garage' if s1 - s0 > 2.2 else 'door', 'ray_scan')
                        op['plane'] = round(plane, 3)
                        out.append(op)
                run = []
    return out


def outward_sign(op, rects):
    """+1/-1: which side of the opening plane is outside (away from the interior rects)."""
    c = op['center']
    best = None
    for r in rects:
        cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        d = (c[1] - cy) if op['axis'] == 'x' else (c[0] - cx)
        dist = abs(c[0] - cx) + abs(c[1] - cy)
        if best is None or dist < best[0]:
            best = (dist, 1 if d > 0 else -1)
    return best[1] if best else 1


def detect_porch(objs, floor_z, rects):
    """Upward faces at floor level outside the interior rects (porch deck)."""
    pts = []; area = 0.0
    for o in objs:
        me = o.data; fc = face_classes(o)
        for p, c in zip(me.polygons, fc):
            if p.normal.z > 0.95 and abs(p.center.z - floor_z) < 0.12:
                x, y = p.center.x, p.center.y
                if not any(r[0] - 0.2 < x < r[2] + 0.2 and r[1] - 0.2 < y < r[3] + 0.2 for r in rects):
                    pts.append((x, y, p.area)); area += p.area
    if area < 2.0:
        return None
    cx = sum(x * a for x, y, a in pts) / area; cy = sum(y * a for x, y, a in pts) / area
    xs = [x for x, y, a in pts]; ys = [y for x, y, a in pts]
    return {'center': [round(cx, 3), round(cy, 3), round(floor_z, 3)], 'area_m2': round(area, 2),
            'bbox': [round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)]}


def mask_png(path, grid, layers):
    """Write a plan PNG: layers = [(mask, (r,g,b))] painted in order."""
    img = np.ones((grid.ny, grid.nx, 4), dtype=np.float32)
    img[..., :3] = 0.12
    for m, col in layers:
        mm = m.T
        for k in range(3):
            img[..., k][mm] = col[k]
    im = bpy.data.images.new('plan', grid.nx, grid.ny, alpha=True)
    im.pixels.foreach_set(img.ravel())
    im.filepath_raw = path; im.file_format = 'PNG'; im.save()
    bpy.data.images.remove(im)


def run(job):
    U.reset_scene()
    objs, pivot = load_shell(job['src'])
    a = analyze_scene(objs, job.get('opts', {}))
    grid = a.pop('_grid'); mask0 = a.pop('_mask0'); wall0 = a.pop('_wall0'); a.pop('_bvh')
    a['pivot_offset'] = pivot
    a['materials'] = material_stats(objs)
    a['src'] = job['src']
    if job.get('plan_png'):
        lay = [(mask0, (0.85, 0.8, 0.6)), (wall0, (0.95, 0.95, 0.95))]
        rect_m = grid.zeros()
        for r in a['storeys'][0]['rects']:
            si, sj = grid.rect_slices(*r)
            edge = grid.zeros(); edge[si, sj] = True
            inner = U.dilate(~edge, 1) & edge
            rect_m |= inner
        lay.append((rect_m, (0.2, 0.6, 1.0)))
        op = grid.zeros()
        for w in a['windows']:
            if w['storey'] == 0:
                a_, b_ = ((w['s0'], w['plane']), (w['s1'], w['plane'])) if w['axis'] == 'x' else ((w['plane'], w['s0']), (w['plane'], w['s1']))
                grid.raster_segment(op, a_, b_)
        lay.append((U.dilate(op, 1), (0.3, 0.9, 1.0)))
        dm = grid.zeros()
        for d in a['door_candidates'] + a['garage_candidates']:
            a_, b_ = ((d['s0'], d['plane']), (d['s1'], d['plane'])) if d['axis'] == 'x' else ((d['plane'], d['s0']), (d['plane'], d['s1']))
            grid.raster_segment(dm, a_, b_)
        lay.append((U.dilate(dm, 2), (1.0, 0.3, 0.2)))
        mask_png(job['plan_png'], grid, lay)
        a['plan_png'] = job['plan_png']
    return a
