"""House Opener check gates (runs inside Blender on OUT/work/opened.blend).

Gates (FAIL unless noted):
  DOOR_CLEARANCE   every exterior door / interior doorway >= required width & height (rays in the opening)
  UNREACHABLE      capsule (radius r, height max(player, creature)) flood from the street must reach every room
  LEAK             rays from each room escape to the sky / void through a gap (not a door or glass)
  BACKFACE         rays from inside hit the back of a single-sided face (= see-through in a culling engine)
  OPEN_MESH        generated walls/floors/ceilings with boundary edges (must be closed boxes)
  FLIPPED          generated closed parts with inward normals (negative volume)
  ZFIGHT           coplanar overlapping faces with the same facing (generated geometry; shell-only -> WARN)
  TRI_BUDGET       LOD triangle counts over budget (after game-ready)
  SCALE            house size / storey / door heights outside sane metre ranges
  SOCKETS          required gameplay sockets missing
"""
import bpy, bmesh, math, os, json
from collections import defaultdict
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np
import ho_util as U


def render_objs():
    out = []
    for o in bpy.data.objects:
        if o.type != 'MESH' or o.hide_render:
            continue
        if o.get('ho_role') in ('template', 'collider', 'cutter') or o.name.endswith('_col') or o.name.startswith('UCX_') \
                or o.name.startswith('LBL_') or o.name.startswith('House_LOD'):
            continue
        if any(c.name in ('HO_TEMPLATES', 'HO_COLLIDERS', 'HO_LOD') for c in o.users_collection):
            continue
        out.append(o)
    return out


class Scene:
    def __init__(self, objs):
        self.objs = objs
        verts, polys, self.face_obj, self.face_n = [], [], [], []
        dg = bpy.context.evaluated_depsgraph_get()
        for oi, o in enumerate(objs):
            mw = o.matrix_world
            base = len(verts)
            me = o.data
            verts.extend([mw @ v.co for v in me.vertices])
            nm = mw.to_3x3()
            for p in me.polygons:
                polys.append([base + i for i in p.vertices])
                self.face_obj.append(oi)
                self.face_n.append((nm @ p.normal).normalized())
        self.bvh = BVHTree.FromPolygons(verts, polys, epsilon=0.0)

    def ray(self, o, d, dist=200.0):
        loc, n, idx, t = self.bvh.ray_cast(Vector(o), Vector(d), dist)
        if loc is None:
            return None
        return loc, self.face_n[idx], self.objs[self.face_obj[idx]], t


def role(o):
    r = o.get('ho_role')
    if r:
        return r
    return 'interior'


def clearance(S, center, along, up_z0, heights, max_d=3.0):
    """Clear width across an opening (rays both ways along the wall) and clear height (rays up)."""
    c = Vector(center)
    widths = []
    for h in heights:
        o = Vector((c.x, c.y, up_z0 + h))
        a = S.ray(o, along, max_d); b = S.ray(o, -along, max_d)
        widths.append((a[3] if a else max_d) + (b[3] if b else max_d))
    hs = []
    for off in (-0.25, 0.0, 0.25):
        o = Vector((c.x, c.y, up_z0 + 0.05)) + along * off
        r = S.ray(o, Vector((0, 0, 1)), 6.0)
        hs.append((r[3] if r else 6.0) + 0.05)
    return round(min(widths), 3), round(min(hs), 3)


def run(job):
    out = job['out']
    meta = json.load(open(os.path.join(out, 'open.json')))
    bpy.ops.wm.open_mainfile(filepath=os.path.join(out, 'work', 'opened.blend'))
    p = meta['params']
    fails, warns = [], []
    def F(code, msg, hint, **kw):
        fails.append(dict(code=code, msg=msg, hint=hint, **kw))
    def W(code, msg, hint='', **kw):
        warns.append(dict(code=code, msg=msg, hint=hint, **kw))
    objs = render_objs()
    S = Scene(objs)
    r_ = p['player_radius']; Hc = max(p['player_height'], p['creature_height'])
    req_w = max(1.0, 2 * r_ + 0.25)
    req_h = max(2.1, p['creature_height'] + 0.05, p['player_height'] + 0.15)
    fz = meta['floor_z']
    # ---------------------------------------------------------------- door clearance
    doors = []
    d = meta['door']
    along = Vector((1, 0, 0)) if d['axis'] == 'x' else Vector((0, 1, 0))
    c = [ (d['s0'] + d['s1']) / 2, d['plane'] ] if d['axis'] == 'x' else [ d['plane'], (d['s0'] + d['s1']) / 2 ]
    hts = [0.15, 0.5, 1.0, 1.5, 1.9, min(Hc, 2.05)]
    w, h = clearance(S, (c[0], c[1], 0), along, fz + 0.01, hts)
    doors.append({'name': 'front', 'width': w, 'height': h, 'center': [round(c[0], 3), round(c[1], 3), fz]})
    for i, pa in enumerate(meta['partitions']):
        if not pa.get('doorway'):
            continue
        ds = (pa['doorway'][0] + pa['doorway'][1]) / 2
        along = Vector((1, 0, 0)) if pa['axis'] == 'x' else Vector((0, 1, 0))
        cc = (ds, pa['a'][1]) if pa['axis'] == 'x' else (pa['a'][0], ds)
        z0 = [r['floor_z'] for r in meta['rooms'] if r['storey'] == pa.get('storey', 0)][0]
        w, h = clearance(S, (cc[0], cc[1], 0), along, z0, hts)
        doors.append({'name': 'doorway_%d' % i, 'width': w, 'height': h, 'center': [round(cc[0], 3), round(cc[1], 3), z0]})
    for dd in doors:
        if dd['width'] < req_w - 0.005 or dd['height'] < req_h - 0.005:
            F('DOOR_CLEARANCE', '%s is %.2f x %.2f m; needs >= %.2f x %.2f (capsule r=%.2f, creature %.1f m)' % (
                dd['name'], dd['width'], dd['height'], req_w, req_h, r_, p['creature_height']),
              'widen the opening: open --door-width %.2f (front) / doorway_width in layout; move props out of the opening' % req_w,
              where=dd['center'])
    # ---------------------------------------------------------------- walkability
    walk = {'storeys': []}
    storeys = sorted(set(r['storey'] for r in meta['rooms']))
    bb = meta['analysis']['bbox']
    grid = U.Grid((bb['min'][0], bb['min'][1]), (bb['max'][0], bb['max'][1]), cell=0.05, pad=2.0)
    st_info = meta.get('stair')
    free_by_storey = {}
    for si in storeys:
        rooms = [r for r in meta['rooms'] if r['storey'] == si]
        sfz = rooms[0]['floor_z']
        occ = grid.zeros()
        skip = lambda o: (o.get('ho_role') == 'prop' and o.get('ho_prop', '').lower().startswith('carpet'))
        zs = [sfz + h for h in (0.35, 0.7, 1.0, 1.4, 1.75, Hc - 0.05)]
        for z in zs:
            for a, b, _ in U.slice_segments(objs, z, skip=skip):
                grid.raster_segment(occ, a, b)
        if st_info:
            if si == 1:
                si_, sj_ = grid.rect_slices(*st_info['well']); occ[si_, sj_] = True
            if si == 0:
                # the stair itself is walkable from its bottom end only: block its sides, keep the run passable
                pass
        infl = U.disk_dilate(occ, int(math.ceil(r_ / grid.cell)))
        free = ~infl
        if si == 0:
            seeds = U.border_seeds(free.shape)
        else:
            seeds = []
            if st_info:   # nearest free cell to the stair top (within 1 m)
                ti, tj = grid.ij(*st_info['top'][:2]); R = int(1.0 / grid.cell)
                best = None
                for di in range(-R, R + 1):
                    for dj in range(-R, R + 1):
                        i_, j_ = ti + di, tj + dj
                        if 0 <= i_ < free.shape[0] and 0 <= j_ < free.shape[1] and free[i_, j_]:
                            d2 = di * di + dj * dj
                            if best is None or d2 < best[0]:
                                best = (d2, (i_, j_))
                if best:
                    seeds = [best[1]]
        reach = U.flood(free, seeds)
        rinfo = []
        for r in rooms:
            x0, y0, x1, y1 = r['inner']
            sl = grid.rect_slices(x0 + 0.05, y0 + 0.05, x1 - 0.05, y1 - 0.05)
            fr = free[sl].sum(); rc = reach[sl].sum(); tot = max(1, free[sl].size)
            rinfo.append({'name': r['name'], 'rect': r['inner'], 'reachable': bool(rc > 20),
                          'reach_frac': round(rc / tot, 3)})
            if rc <= 20:
                F('UNREACHABLE', 'room %s (storey %d) cannot be reached by a %.2f m radius capsule from %s' % (
                    r['name'], si, r_, 'the street' if si == 0 else 'the stair top'),
                  'check the plan: give a partition next to %s a doorway >= %.2f m wide or move props out of its doorway path' % (r['name'], req_w),
                  where=[round((x0 + x1) / 2, 2), round((y0 + y1) / 2, 2), sfz])
            elif rc / tot < 0.35:
                W('CRAMPED', 'room %s: only %.0f%% of its floor is walkable' % (r['name'], 100 * rc / tot),
                  'fewer/smaller props in the kit for type %s' % r['type'])
        if si == 0 and st_info:
            bi, bj = grid.ij(*st_info['bottom'][:2])
            if not reach[max(0, bi - 3):bi + 4, max(0, bj - 3):bj + 4].any():
                F('UNREACHABLE', 'stair bottom is not reachable', 'move props away from the stair foot', where=st_info['bottom'])
        npz = os.path.join(out, 'work', 'walk_s%d.npz' % si)
        np.savez_compressed(npz, occ=infl, reach=reach, free=free)
        free_by_storey[si] = (reach | free, sfz)
        walk['storeys'].append({'storey': si, 'rooms': rinfo, 'npz': npz,
                                'grid': {'x0': grid.x0, 'y0': grid.y0, 'cell': grid.cell}, 'leaks': []})
    # ---------------------------------------------------------------- leaks / backfaces
    door_rect = meta['door']
    def through_door(o, dvec, t):
        """Does the ray o + dvec*t cross the front-door opening (or an open garage)?"""
        ops = [door_rect] + [g for g in meta.get('garages', []) if False]
        for op in ops:
            if op['axis'] == 'x':
                if abs(dvec.y) < 1e-6:
                    continue
                k = (op['plane'] - o.y) / dvec.y
                if k <= 0 or k > t + 0.5:
                    continue
                q = o + dvec * k
                if op['s0'] - 0.02 <= q.x <= op['s1'] + 0.02 and fz - 0.05 <= q.z <= op['z1'] + 0.02:
                    return True
            else:
                if abs(dvec.x) < 1e-6:
                    continue
                k = (op['plane'] - o.x) / dvec.x
                if k <= 0 or k > t + 0.5:
                    continue
                q = o + dvec * k
                if op['s0'] - 0.02 <= q.y <= op['s1'] + 0.02 and fz - 0.05 <= q.z <= op['z1'] + 0.02:
                    return True
        return False
    leak_n = 0; back_n = 0; frame_n = 0; prop_back = 0; samples = []
    def near_window(q):
        for w_ in meta['windows']:
            s_ = q.x if w_['axis'] == 'x' else q.y
            n_ = q.y if w_['axis'] == 'x' else q.x
            if w_['s0'] - 0.2 <= s_ <= w_['s1'] + 0.2 and w_['z0'] - 0.2 <= q.z <= w_['z1'] + 0.2 and abs(n_ - w_['plane']) < 0.45:
                return True
        return False
    for r in meta['rooms']:
        x0, y0, x1, y1 = r['inner']
        fm, _ = free_by_storey.get(r['storey'], (None, 0))
        origins = []
        for (fx, fy) in ((0.5, 0.5), (0.25, 0.25), (0.75, 0.75), (0.25, 0.75), (0.75, 0.25)):
            # sample from walkable (capsule-free) cells only: never from inside furniture or stairs
            px, py = x0 + (x1 - x0) * fx, y0 + (y1 - y0) * fy
            if fm is not None:
                ci, cj = grid.ij(px, py); best = None; R = int(0.8 / grid.cell)
                for di in range(-R, R + 1, 2):
                    for dj in range(-R, R + 1, 2):
                        i_, j_ = ci + di, cj + dj
                        if 0 <= i_ < fm.shape[0] and 0 <= j_ < fm.shape[1] and fm[i_, j_]:
                            q = grid.xy(i_, j_)
                            if x0 < q[0] < x1 and y0 < q[1] < y1 and (best is None or di * di + dj * dj < best[0]):
                                best = (di * di + dj * dj, q)
                if best is None:
                    continue
                px, py = best[1]
            origins.append((px, py))
        for (px, py) in origins:
            for hz in (1.0, 1.75):
                o = Vector((px, py, r['floor_z'] + hz))
                for el in (-35, -10, 0, 12, 30, 60, 89):
                    for k in range(36):
                        az = 2 * math.pi * k / 36
                        dvec = Vector((math.cos(az) * math.cos(math.radians(el)), math.sin(az) * math.cos(math.radians(el)),
                                       math.sin(math.radians(el))))
                        hit = S.ray(o, dvec, 300)
                        if hit is None:
                            if not through_door(o, dvec, 300):
                                leak_n += 1
                                if len(samples) < 60:
                                    samples.append(('leak', r['name'], [round(v, 2) for v in o], [round(v, 2) for v in dvec]))
                            continue
                        loc, n, ob, t = hit
                        if role(ob) in ('glass',):
                            continue
                        if n.dot(dvec) > 0.05:   # back face
                            if through_door(o, dvec, t):
                                continue
                            if role(ob) == 'prop':
                                prop_back += 1
                                continue
                            if role(ob) == 'shell' and near_window(loc):
                                frame_n += 1
                                continue
                            back_n += 1
                            if len(samples) < 60:
                                samples.append(('backface', r['name'], [round(v, 2) for v in loc], ob.name))
    for s_ in samples:
        st = [w_ for w_ in walk['storeys'] if any(rr['name'] == s_[1] for rr in w_['rooms'])]
        if st:
            st[0]['leaks'].append(s_[2])
    if leak_n:
        ex = [s_ for s_ in samples if s_[0] == 'leak'][:6]
        F('LEAK', '%d rays escape from inside to the void (first: %s)' % (leak_n, ex),
          'a lining/ceiling/floor piece is missing or an opening has no jamb; look at the pink marks on walk_storey*.png')
    if back_n:
        ex = [s_ for s_ in samples if s_[0] == 'backface'][:8]
        F('BACKFACE', '%d rays from inside hit back faces (see-through in Unity): %s' % (back_n, ex),
          'close the gap in front of those faces (lining/jamb/ceiling), or make that part double-sided')
    if prop_back:
        W('PROP_BACKFACE', '%d rays see back faces of pack props (single-sided prop parts)' % prop_back, 'cosmetic, pack asset')
    if frame_n:
        W('WINDOW_FRAME_BACKFACE', '%d rays see the back of the shell\'s own window frames through window openings' % frame_n,
          'cosmetic: frames look hollow from inside; nothing behind them but glass/outside')
    # ---------------------------------------------------------------- mesh integrity
    open_objs, flipped = [], []
    shell_open = 0
    for o in objs:
        rl = role(o)
        if rl in ('prop',):
            continue
        bm = bmesh.new(); bm.from_mesh(o.data)
        if rl == 'shell':
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0005)
        nb = sum(1 for e in bm.edges if not e.is_manifold)
        if rl == 'shell':
            shell_open += nb
        elif rl in ('interior', 'glass') and nb:
            open_objs.append((o.name, nb))
        if rl in ('interior', 'glass') and nb == 0:
            vol = bm.calc_volume(signed=True)
            if vol < -1e-6:
                flipped.append(o.name)
        bm.free()
    if open_objs:
        F('OPEN_MESH', 'generated parts with open/non-manifold edges: %s' % open_objs[:10],
          'generated walls/slabs must be closed boxes; re-run open (a cut or weld broke them)')
    if flipped:
        F('FLIPPED', 'generated parts with inward normals: %s' % flipped[:10], 'recalculate normals outside for those parts')
    if shell_open:
        W('SHELL_OPEN_EDGES', 'source shell has %d open/non-manifold edges (normal for exterior-only shells)' % shell_open,
          'covered by the inner lining; LEAK/BACKFACE gates verify nothing shows through')
    # ---------------------------------------------------------------- z-fighting
    zf_gen, zf_shell = zfight(objs)
    if zf_gen:
        F('ZFIGHT', '%d coplanar overlapping face pairs involve generated geometry: %s' % (len(zf_gen), zf_gen[:6]),
          'offset one of the surfaces by >= 2 mm (floors are lifted 1 cm above the porch level for this reason)')
    if zf_shell:
        W('ZFIGHT_SHELL', '%d coplanar overlapping face pairs inside the bought shell itself: %s' % (len(zf_shell), zf_shell[:4]),
          'source asset issue; usually hidden decals/trim')
    # ---------------------------------------------------------------- scale
    sz = bb['size']
    if max(sz) > 120 or max(sz) < 3:
        F('SCALE', 'house bbox %s m is not house-sized' % sz, 'units are probably cm/mm: rescale the source or fix FBX unit scale')
    sh = meta['storey_height']
    if not 2.2 <= sh <= 4.2:
        W('SCALE', 'storey height %.2f m looks odd' % sh, 'pass --storey-h / --floor-z')
    # ---------------------------------------------------------------- sockets
    names = [o.name for o in bpy.data.objects]
    need = ['SOCKET_door_front', 'SOCKET_porch']
    for n_ in need:
        if n_ not in names:
            F('SOCKETS', 'missing %s' % n_, 're-run open')
    if not any(n_.startswith('SOCKET_window_') for n_ in names) and meta['windows']:
        F('SOCKETS', 'no SOCKET_window_*', 're-run open')
    for r in meta['rooms']:
        if 'SOCKET_light_%s' % r['name'] not in names:
            F('SOCKETS', 'missing SOCKET_light_%s' % r['name'], 're-run open')
    glass = [o for o in objs if role(o) == 'glass']
    if meta['windows'] and len(glass) < len(meta['windows']):
        W('GLASS', '%d windows but %d glass objects' % (len(meta['windows']), len(glass)), 'some windows have no glass faces in the shell')
    # ---------------------------------------------------------------- tri budget (after game-ready)
    tri = None
    sc = os.path.join(out, 'sidecar_path.txt')
    gr = os.path.join(out, 'gameready.json')
    if os.path.exists(gr):
        g = json.load(open(gr))
        tri = g.get('lods')
        for l in g.get('lods', []):
            if l['tris'] > l['budget']:
                F('TRI_BUDGET', '%s has %d tris > budget %d' % (l['name'], l['tris'], l['budget']),
                  'game-ready --budget %s=%d, or lower max_prop_tris in the kit' % (l['name'][-4:].lower(), l['tris']))
    else:
        W('NOT_GAME_READY', 'game-ready has not been run; tri budgets unchecked', 'house_opener.py game-ready OUT')
    res = 'FAIL' if fails else ('WARN' if warns else 'PASS')
    return {'result': res, 'fails': fails, 'warns': warns, 'doors': doors,
            'required': {'door_width': round(req_w, 3), 'door_height': round(req_h, 3), 'capsule_radius': r_, 'capsule_height': Hc},
            'walk': walk, 'rays': {'leaks': leak_n, 'backfaces': back_n, 'window_frame_backfaces': frame_n}, 'lods': tri}


def _clip(poly, edge_a, edge_b):
    """Sutherland-Hodgman: keep the part of poly left of edge a->b (2D, CCW clip polygon)."""
    out = []
    def inside(p):
        return (edge_b[0] - edge_a[0]) * (p[1] - edge_a[1]) - (edge_b[1] - edge_a[1]) * (p[0] - edge_a[0]) >= -1e-9
    def inter(p, q):
        x1, y1 = p; x2, y2 = q; x3, y3 = edge_a; x4, y4 = edge_b
        den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if abs(den) < 1e-12:
            return q
        t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))
    for i in range(len(poly)):
        cur, prv = poly[i], poly[i - 1]
        if inside(cur):
            if not inside(prv):
                out.append(inter(prv, cur))
            out.append(cur)
        elif inside(prv):
            out.append(inter(prv, cur))
    return out


def _area(poly):
    return 0.5 * sum(poly[i - 1][0] * poly[i][1] - poly[i][0] * poly[i - 1][1] for i in range(len(poly)))


def _ccw(t):
    return t if _area(t) >= 0 else t[::-1]


def tri_overlap(a, b):
    poly = list(a)
    for i in range(3):
        if not poly:
            return 0.0
        poly = _clip(poly, b[i], b[(i + 1) % 3])
    return abs(_area(poly)) if len(poly) >= 3 else 0.0


def zfight(objs):
    """Coplanar (within 2 mm), same-facing, overlapping triangles from different faces (axis-aligned planes)."""
    buckets = defaultdict(list)
    for oi, o in enumerate(objs):
        rl = role(o)
        if rl == 'prop':
            continue
        mw = o.matrix_world; nm = mw.to_3x3()
        me = o.data
        me.calc_loop_triangles()
        for lt in me.loop_triangles:
            if lt.area < 0.001:
                continue
            n = (nm @ lt.normal).normalized()
            ax = max(range(3), key=lambda i: abs(n[i]))
            if abs(n[ax]) < 0.999:
                continue
            vs = [mw @ me.vertices[i].co for i in lt.vertices]
            d = sum(v[ax] for v in vs) / 3
            u_ax, v_ax = [i for i in range(3) if i != ax]
            t2 = _ccw([(v[u_ax], v[v_ax]) for v in vs])
            key = (ax, n[ax] > 0, int(round(d / 0.002)))
            buckets[key].append((oi, lt.polygon_index, t2, d, rl))
    gen, shell = [], []
    seen = set()
    for key, fs in buckets.items():
        ax, sgn, k = key
        others = fs + buckets.get((ax, sgn, k + 1), [])
        if len(others) < 2:
            continue
        for i, a in enumerate(fs):
            ab = (min(p[0] for p in a[2]), min(p[1] for p in a[2]), max(p[0] for p in a[2]), max(p[1] for p in a[2]))
            for b in others[i + 1:]:
                if a[0] == b[0] and a[1] == b[1]:
                    continue
                if abs(a[3] - b[3]) > 0.002:
                    continue
                if max(p[0] for p in b[2]) <= ab[0] or min(p[0] for p in b[2]) >= ab[2] or \
                        max(p[1] for p in b[2]) <= ab[1] or min(p[1] for p in b[2]) >= ab[3]:
                    continue
                if tri_overlap(a[2], b[2]) < 0.0005:
                    continue
                kk = tuple(sorted(((a[0], a[1]), (b[0], b[1]))))
                if kk in seen:
                    continue
                seen.add(kk)
                c = [round(sum(p[0] for p in a[2]) / 3, 2), round(sum(p[1] for p in a[2]) / 3, 2)]
                rec = [objs[a[0]].name, objs[b[0]].name, 'xyz'[ax] + '=%.3f' % a[3], c]
                if {a[4], b[4]} <= {'shell', 'glass'}:     # source shell + its own glass
                    shell.append(rec)
                else:
                    gen.append(rec)
    return gen, shell
