"""House Opener: open a shell into an enterable, dressed house (runs inside Blender).

Steps: analyze -> layout (JSON spec or automatic BSP split) -> exterior door cut (reuse a hole when one exists)
-> glass split into GLASS_window_N objects -> inner lining (closed boxes, thick walls) with window/door
openings and jambs -> floors/ceilings per storey -> partitions with doorways -> stair or seal of the upper
storey -> garage closure -> dressing from pack props -> gameplay sockets.  Saves OUT/work/opened.blend.
"""
import bpy, bmesh, math, json, os, random
from mathutils import Vector, Matrix
import numpy as np
import ho_util as U
import ho_analyze as A
import ho_props as P

DEF = {
    'player_height': 1.8, 'player_radius': 0.35, 'creature_height': 2.0,
    'door_width': 1.1, 'door_height': 2.2, 'doorway_width': 1.1, 'doorway_height': 2.2,
    'lining': 0.10, 'gap': 0.02, 'partition': 0.12, 'slab': 0.15,
    'room_area': 15.0, 'min_room_side': 2.3, 'upper': 'auto', 'seed': 7,
    'stair_width': 1.0, 'rise': 0.18, 'going': 0.27,
}


def params(job):
    p = dict(DEF); p.update({k: v for k, v in job.get('opts', {}).items() if v is not None})
    p['door_width'] = max(p['door_width'], 2 * p['player_radius'] + 0.3, 1.0)
    p['door_height'] = max(p['door_height'], p['player_height'] + 0.3, p['creature_height'] + 0.1, 2.1)
    p['doorway_width'] = max(p['doorway_width'], p['door_width'] if p.get('same_doorways') else 1.0)
    p['doorway_height'] = max(p['doorway_height'], p['creature_height'] + 0.1, 2.1)
    return p

# --------------------------------------------------------------------------------------------- layout


def snap_rect_edges(rects, op):
    """A rect edge stuck inside a door/garage hole plane (rays found no wall there) -> move it to the hole."""
    sgn = op.get('outward', 1)
    for r in rects:
        if op['axis'] == 'x':
            k = 3 if sgn > 0 else 1
            if not (op['s0'] < r[2] and op['s1'] > r[0]):
                continue
        else:
            k = 2 if sgn > 0 else 0
            if not (op['s0'] < r[3] and op['s1'] > r[1]):
                continue
        gap = (op['plane'] - r[k]) * sgn
        if 0.15 < gap < 0.7:
            r[k] = round(op['plane'] - sgn * 0.05, 3)


def clip_rects(rects):
    """Make refined rects non-overlapping (later rects shrink away from earlier ones)."""
    out = []
    for r in rects:
        r = list(r)
        for q in out:
            ox = min(r[2], q[2]) - max(r[0], q[0]); oy = min(r[3], q[3]) - max(r[1], q[1])
            if ox <= 0.01 or oy <= 0.01:
                continue
            if ox >= oy:  # overlap is a horizontal band -> move y edge
                if r[1] < q[1]:
                    r[3] = min(r[3], q[1])
                else:
                    r[1] = max(r[1], q[3])
            else:
                if r[0] < q[0]:
                    r[2] = min(r[2], q[0])
                else:
                    r[0] = max(r[0], q[2])
        if r[2] - r[0] > 1.5 and r[3] - r[1] > 1.5:
            out.append([round(v, 3) for v in r])
    return out


def resplit_L(rects, min_side):
    """For two rects forming an L, choose the cut that maximises the thinner side."""
    if len(rects) != 2:
        return rects
    a, b = rects
    def ms(rs):
        return min(min(r[2] - r[0], r[3] - r[1]) for r in rs)
    alt = None
    # b hangs off a's y-side and spans part of a's x-range: alternative = extend b through a
    if abs(b[3] - a[1]) < 0.05 or abs(b[1] - a[3]) < 0.05:
        if b[0] > a[0] + 0.5 and abs(b[2] - a[2]) < 0.3:
            alt = [[a[0], a[1], b[0], a[3]], [b[0], min(a[1], b[1]), a[2], max(a[3], b[3])]]
        elif b[2] < a[2] - 0.5 and abs(b[0] - a[0]) < 0.3:
            alt = [[b[2], a[1], a[2], a[3]], [a[0], min(a[1], b[1]), b[2], max(a[3], b[3])]]
    elif abs(b[2] - a[0]) < 0.05 or abs(b[0] - a[2]) < 0.05:
        if b[1] > a[1] + 0.5 and abs(b[3] - a[3]) < 0.3:
            alt = [[a[0], a[1], a[2], b[1]], [min(a[0], b[0]), b[1], max(a[2], b[2]), a[3]]]
        elif b[3] < a[3] - 0.5 and abs(b[1] - a[1]) < 0.3:
            alt = [[a[0], b[3], a[2], a[3]], [min(a[0], b[0]), a[1], max(a[2], b[2]), b[3]]]
    if alt and ms(alt) > ms(rects) + 0.2:
        return alt
    return rects


def edge_openings(rect, ops, tol=0.75):
    """Openings lying on one of rect's 4 edges -> {'N'|'S'|'E'|'W': [(s0, s1, op)]}."""
    x0, y0, x1, y1 = rect
    out = {'N': [], 'S': [], 'E': [], 'W': []}
    for op in ops:
        if op['axis'] == 'x':
            if op['s1'] < x0 or op['s0'] > x1:
                continue
            if abs(op['plane'] - y1) < tol:
                out['N'].append((op['s0'], op['s1'], op))
            elif abs(op['plane'] - y0) < tol:
                out['S'].append((op['s0'], op['s1'], op))
        else:
            if op['s1'] < y0 or op['s0'] > y1:
                continue
            if abs(op['plane'] - x1) < tol:
                out['E'].append((op['s0'], op['s1'], op))
            elif abs(op['plane'] - x0) < tol:
                out['W'].append((op['s0'], op['s1'], op))
    return out


def split_ok(region, axis, c, ops, p):
    """Can a partition at coordinate c (axis 'x' => line x=c) split region without hitting openings?"""
    x0, y0, x1, y1 = region
    half = p['partition'] / 2 + 0.12
    for op in ops:
        if axis == 'x' and op['axis'] == 'x' and (abs(op['plane'] - y0) < 0.45 or abs(op['plane'] - y1) < 0.45):
            if op['s0'] - half < c < op['s1'] + half:
                return False
        if axis == 'y' and op['axis'] == 'y' and (abs(op['plane'] - x0) < 0.45 or abs(op['plane'] - x1) < 0.45):
            if op['s0'] - half < c < op['s1'] + half:
                return False
    return True


def bsp(region, count, ops, p, rooms, parts, rng):
    x0, y0, x1, y1 = region
    W, D = x1 - x0, y1 - y0
    ms = p['min_room_side']
    if count <= 1 or (W < 2 * ms and D < 2 * ms):
        rooms.append([round(v, 3) for v in region]); return
    k = count // 2
    axes = ['x', 'y'] if W >= D else ['y', 'x']
    for axis in axes:
        a, b = (x0, x1) if axis == 'x' else (y0, y1)
        if b - a < 2 * ms:
            continue
        ideal = a + (b - a) * k / count
        cands = sorted(np.arange(a + ms, b - ms + 1e-6, 0.05), key=lambda c: abs(c - ideal))
        for c in cands:
            if split_ok(region, axis, c, ops, p):
                c = round(float(c), 3)
                if axis == 'x':
                    line = ((c, y0), (c, y1)); r1 = [x0, y0, c, y1]; r2 = [c, y0, x1, y1]
                else:
                    line = ((x0, c), (x1, c)); r1 = [x0, y0, x1, c]; r2 = [x0, c, x1, y1]
                part = {'a': line[0], 'b': line[1], 'axis': 'y' if axis == 'x' else 'x'}
                parts.append(part)
                # doorway on this partition: near the end closer to the region centre of mass of openings
                dw = p['doorway_width']
                L = (y1 - y0) if axis == 'x' else (x1 - x0)
                lo_end = (y0 if axis == 'x' else x0)
                pos_opts = [lo_end + 0.45 + dw / 2, lo_end + L / 2, lo_end + L - 0.45 - dw / 2]
                pos = pos_opts[rng.randint(0, 2)] if L > dw + 1.4 else lo_end + L / 2
                part['doorway'] = [round(pos - dw / 2, 3), round(pos + dw / 2, 3)]
                # record doorway as an opening so later splits avoid it
                dop = {'kind': 'doorway', 'axis': part['axis'], 'plane': c, 's0': part['doorway'][0], 's1': part['doorway'][1],
                       'z0': 0, 'z1': 9}
                ops2 = ops + [dop]
                bsp(r1, k, ops2, p, rooms, parts, rng)
                bsp(r2, count - k, ops2, p, rooms, parts, rng)
                return
    rooms.append([round(v, 3) for v in region])


def fix_intrusions(rects, shell, fz, notes, max_d=0.6):
    """Shell geometry poking into a rect near an edge (wall stubs at L-junctions, window stools, trim) is
    hidden by moving that edge inward; cut lines shared by two rects move for both."""
    pts = []
    for z in (fz + 0.3, fz + 1.0, fz + 1.7, fz + 2.3):
        for a, b, _ in U.slice_segments(shell, z):
            pts += [a, b, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)]
    moves = {}   # (rect index, edge k) -> new coordinate
    far = 0
    for ri, r in enumerate(rects):
        for (x, y) in pts:
            if not (r[0] + 0.02 < x < r[2] - 0.02 and r[1] + 0.02 < y < r[3] - 0.02):
                continue
            ds = [(x - r[0], 0), (y - r[1], 1), (r[2] - x, 2), (r[3] - y, 3)]
            d, k = min(ds)
            if d > max_d:
                far += 1; continue
            new = r[k] + (d + 0.03) * (1 if k < 2 else -1)
            cur = moves.get((ri, k))
            if cur is None or (k < 2 and new > cur) or (k >= 2 and new < cur):
                moves[(ri, k)] = new
    # collinear exterior edges move together (no steps between neighbouring rooms' linings)
    for (ri, k), v in list(moves.items()):
        for rj, q in enumerate(rects):
            if rj != ri and abs(q[k] - rects[ri][k]) < 0.06:
                cur = moves.get((rj, k))
                if cur is None or (k < 2 and v > cur) or (k >= 2 and v < cur):
                    moves[(rj, k)] = v
    out = [list(r) for r in rects]
    for (ri, k), v in moves.items():
        old = rects[ri][k]
        out[ri][k] = round(v, 3)
        # the same line seen from the neighbour rect (shared cut) moves too
        opp = (k + 2) % 4
        for rj, q in enumerate(rects):
            if rj != ri and abs(q[opp] - old) < 0.06:
                ov = (min(q[3], rects[ri][3]) - max(q[1], rects[ri][1])) if k in (0, 2) else (min(q[2], rects[ri][2]) - max(q[0], rects[ri][0]))
                if ov > 0.3:
                    out[rj][opp] = round(v, 3)
        notes.append('shell intrudes %.2f m into the interior: rect edge moved %.3f -> %.3f' % (abs(v - old) - 0.03, old, v))
    if far:
        notes.append('%d shell slice points stand free inside rooms (chimney/stair?): check the renders' % far)
    return out


def auto_layout(st, ext_ops, p, rng, garage_ops, door, rects=None):
    if rects is None:
        rects = resplit_L(clip_rects(st['rects']), p['min_room_side'])
    total = sum((r[2] - r[0]) * (r[3] - r[1]) for r in rects)
    rooms, parts = [], []
    ops = list(ext_ops)
    # shared edges between rects -> partitions with a wide opening
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            sh = shared_edge(rects[i], rects[j])
            if sh:
                (a, b, axis) = sh
                L = (b[0] - a[0]) if axis == 'x' else (b[1] - a[1])
                if L < p['doorway_width'] + 0.3:
                    continue
                mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                s = mid[0] if axis == 'x' else mid[1]
                w = min(L - 0.5, max(p['doorway_width'], 1.4))
                part = {'a': a, 'b': b, 'axis': axis, 'doorway': [round(s - w / 2, 3), round(s + w / 2, 3)]}
                # a perimeter window/door straddling this partition's end -> open that end full height
                line_c = a[1] if axis == 'x' else a[0]
                s_lo, s_hi = (a[0], b[0]) if axis == 'x' else (a[1], b[1])
                for op in ext_ops:
                    if op['axis'] == axis:
                        continue
                    if op['s0'] - 0.2 < line_c < op['s1'] + 0.2:
                        if abs(op['plane'] - s_lo) < 0.6:
                            part['doorway'] = [round(s_lo, 3), round(min(s_hi - 0.3, s_lo + max(w, abs(op['plane'] - s_lo) + 1.2)), 3)]
                            part['archway'] = True
                        elif abs(op['plane'] - s_hi) < 0.6:
                            part['doorway'] = [round(max(s_lo + 0.3, s_hi - max(w, 1.2)), 3), round(s_hi, 3)]
                            part['archway'] = True
                parts.append(part)
                plane = a[1] if axis == 'x' else a[0]
                ops.append({'kind': 'doorway', 'axis': axis, 'plane': plane, 's0': part['doorway'][0], 's1': part['doorway'][1], 'z0': 0, 'z1': 9})
    for r in rects:
        area = (r[2] - r[0]) * (r[3] - r[1])
        is_garage = any(edge_openings(r, garage_ops)[k] for k in 'NSEW')
        n = 1 if is_garage and area < 30 else max(1, int(round(area / p['room_area'])))
        if p.get('rooms'):
            n = max(1, int(round(p['rooms'] * area / total)))
        bsp(r, n, ops, p, rooms, parts, rng)
    return rooms, parts


def shared_edge(r, q):
    if abs(r[3] - q[1]) < 0.06 or abs(r[1] - q[3]) < 0.06:
        y = r[3] if abs(r[3] - q[1]) < 0.06 else r[1]
        a, b = max(r[0], q[0]), min(r[2], q[2])
        if b - a > 0.5:
            return ((a, y), (b, y), 'x')
    if abs(r[2] - q[0]) < 0.06 or abs(r[0] - q[2]) < 0.06:
        x = r[2] if abs(r[2] - q[0]) < 0.06 else r[0]
        a, b = max(r[1], q[1]), min(r[3], q[3])
        if b - a > 0.5:
            return ((x, a), (x, b), 'y')
    return None


def assign_types(rooms, door, garage_ops, kit, adj):
    """rooms: list of dicts with rect/area. Door room -> living (hall if small); garage room -> garage;
    smallest -> bath; biggest neighbour of living -> kitchen; rest bedrooms/storage."""
    for r in rooms:
        r['type'] = None
    for r in rooms:
        if any(edge_openings(r['rect'], garage_ops)[k] for k in 'NSEW'):
            r['type'] = 'garage'
    dr = None
    if door:
        for r in rooms:
            if r['type'] is None and any(edge_openings(r['rect'], [door])[k] for k in 'NSEW'):
                dr = r; break
    rest = [r for r in rooms if r['type'] is None]
    if dr is None and rest:
        dr = max(rest, key=lambda r: r['area'])
    if dr is not None:
        dr['type'] = 'living' if dr['area'] >= 9 else 'hall'
    rest = [r for r in rooms if r['type'] is None]
    if len(rest) >= 2:
        sm = min(rest, key=lambda r: r['area'])
        if sm['area'] <= 12 or len(rest) >= 3:
            sm['type'] = 'bath'
    rest = [r for r in rooms if r['type'] is None]
    if rest:
        nb = [r for r in rest if dr is not None and r['name'] in adj.get(dr['name'], [])] or rest
        max(nb, key=lambda r: r['area'])['type'] = 'kitchen'
    beds = 0
    for r in sorted([r for r in rooms if r['type'] is None], key=lambda r: -r['area']):
        r['type'] = 'bedroom' if beds < 2 else 'storage'; beds += 1
    if dr is not None and dr['type'] == 'hall' and not any(r['type'] == 'living' for r in rooms):
        big = [r for r in rooms if r['type'] in ('bedroom', 'storage')]
        if big:
            max(big, key=lambda r: r['area'])['type'] = 'living'

# --------------------------------------------------------------------------------------------- build


def pick_door(a, p, ops, rects, forced=None):
    """Front door: forced point > existing hole on the porch side > door-material cluster > synthesized."""
    porch = a.get('porch')
    cands = list(a['door_candidates'])
    if forced:
        fx, fy = forced
        best = None
        for c in cands:
            dd = math.hypot(c['center'][0] - fx, c['center'][1] - fy)
            if dd < 2.0 and (best is None or dd < best[0]):
                best = (dd, c)
        if best:
            return dict(best[1], reused=True)
        return synth_door(a, p, ops, rects, (fx, fy))
    if cands:
        def score(c):
            s = 0.0
            if porch:
                s -= math.hypot(c['center'][0] - porch['center'][0], c['center'][1] - porch['center'][1])
            if c['source'] == 'hole_loop':
                s += 3
            return s
        return dict(max(cands, key=score), reused=True)
    target = porch['center'][:2] if porch else (0, a['bbox']['min'][1])
    return synth_door(a, p, ops, rects, target)


def synth_door(a, p, ops, rects, target):
    fz = a['floor_z']; w = p['door_width']; best = None
    for r in rects:
        eo = edge_openings(r, ops)
        for wall, (axis, plane, s_lo, s_hi, sign) in {
            'N': ('x', r[3], r[0], r[2], 1), 'S': ('x', r[1], r[0], r[2], -1),
            'E': ('y', r[2], r[1], r[3], 1), 'W': ('y', r[0], r[1], r[3], -1)}.items():
            for s in np.arange(s_lo + w / 2 + 0.4, s_hi - w / 2 - 0.4, 0.1):
                if any(o0 - 0.3 < s + w / 2 and o1 + 0.3 > s - w / 2 for o0, o1, _ in eo[wall]):
                    continue
                pt = (s, plane) if axis == 'x' else (plane, s)
                dd = math.hypot(pt[0] - target[0], pt[1] - target[1])
                if best is None or dd < best[0]:
                    best = (dd, axis, plane, s, sign)
    if best is None:
        raise RuntimeError('no wall span wide enough for a door; pass --door X,Y')
    _, axis, plane, s, sign = best
    c = [s, plane, fz + p['door_height'] / 2] if axis == 'x' else [plane, s, fz + p['door_height'] / 2]
    return {'kind': 'door', 'source': 'synthesized', 'axis': axis, 'plane': round(plane, 3), 'out_sign': sign,
            'outward': sign, 's0': round(s - w / 2, 3), 's1': round(s + w / 2, 3), 'z0': fz, 'z1': fz + p['door_height'],
            'width': w, 'height': p['door_height'], 'center': c, 'reused': False}


def cut_shell(objs, axis, plane, s0, s1, z0, z1, depth=0.45):
    """Remove shell faces inside an axis-aligned box (bisect first so the cut is clean)."""
    removed = 0
    for o in objs:
        bm = bmesh.new(); bm.from_mesh(o.data)
        def inbox(co, pad=0.0):
            s = co.x if axis == 'x' else co.y
            n = co.y if axis == 'x' else co.x
            return s0 - pad <= s <= s1 + pad and plane - depth - pad <= n <= plane + depth + pad and z0 - pad <= co.z <= z1 + pad
        near = [f for f in bm.faces if any(inbox(v.co, 0.3) for v in f.verts)]
        if not near:
            bm.free(); continue
        geom = list(set(near)) + list({e for f in near for e in f.edges}) + list({v for f in near for v in f.verts})
        for (co, no) in (((s0, 0, 0) if axis == 'x' else (0, s0, 0), (1, 0, 0) if axis == 'x' else (0, 1, 0)),
                         ((s1, 0, 0) if axis == 'x' else (0, s1, 0), (1, 0, 0) if axis == 'x' else (0, 1, 0)),
                         ((0, 0, z1), (0, 0, 1))):
            res = bmesh.ops.bisect_plane(bm, geom=geom, plane_co=co, plane_no=no)
            geom = [g for g in res['geom'] if g.is_valid] + [g for g in geom if g.is_valid]
            geom = list(set(geom))
        kill = [f for f in bm.faces if inbox(f.calc_center_median(), -0.002)]
        removed += len(kill)
        bmesh.ops.delete(bm, geom=kill, context='FACES')
        bm.to_mesh(o.data); bm.free(); o.data.update()
    return removed


def split_glass(objs, coll='HO_GLASS'):
    """Move glass faces out of the shell into one closed (solidified) object per window cluster."""
    out = []
    for o in objs:
        fc = A.face_classes(o)
        idx = [i for i, c in enumerate(fc) if c == 'glass']
        if not idx:
            continue
        bpy.ops.object.select_all(action='DESELECT')
        bm = bmesh.new(); bm.from_mesh(o.data)
        bm.faces.ensure_lookup_table()
        sel = set(idx)
        # copy glass faces into a new mesh
        gbm = bmesh.new()
        vmap = {}
        for i in idx:
            f = bm.faces[i]
            vs = []
            for v in f.verts:
                if v.index not in vmap:
                    vmap[v.index] = gbm.verts.new(v.co)
                vs.append(vmap[v.index])
            try:
                nf = gbm.faces.new(vs); nf.material_index = 0
            except ValueError:
                pass
        mat = o.data.materials[o.data.polygons[idx[0]].material_index]
        bmesh.ops.delete(bm, geom=[bm.faces[i] for i in idx], context='FACES')
        bm.to_mesh(o.data); bm.free(); o.data.update()
        me = bpy.data.meshes.new('glass_all'); gbm.to_mesh(me); gbm.free()
        me.materials.append(mat)
        g = bpy.data.objects.new('glass_all', me); U.link(g, coll)
        # separate by loose parts, then cluster parts into windows
        bpy.context.view_layer.objects.active = g; g.select_set(True)
        bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.mesh.remove_doubles(threshold=0.002)
        bpy.ops.mesh.separate(type='LOOSE'); bpy.ops.object.mode_set(mode='OBJECT')
        out += [x for x in bpy.context.selected_objects]
    return out


def cluster_glass(parts, windows):
    """Assign glass parts to analysed windows -> one joined, solidified GLASS_window_N per window."""
    groups = {}
    for g in parts:
        lo, hi = U.world_bbox([g]); c = (lo + hi) / 2
        best = None
        for i, w in enumerate(windows):
            if w['axis'] == 'x':
                d = abs(c.y - w['plane']) + max(0, w['s0'] - c.x, c.x - w['s1']) + max(0, w['z0'] - c.z, c.z - w['z1'])
            else:
                d = abs(c.x - w['plane']) + max(0, w['s0'] - c.y, c.y - w['s1']) + max(0, w['z0'] - c.z, c.z - w['z1'])
            if best is None or d < best[0]:
                best = (d, i)
        groups.setdefault(best[1] if best and best[0] < 0.6 else -1, []).append(g)
    res = {}
    for i, gs in groups.items():
        name = 'GLASS_window_%d' % i if i >= 0 else 'GLASS_misc'
        o = U.join(gs, name)
        mod = o.modifiers.new('solid', 'SOLIDIFY'); mod.thickness = 0.008; mod.offset = 0
        bpy.context.view_layer.objects.active = o
        with bpy.context.temp_override(object=o):
            bpy.ops.object.modifier_apply(modifier='solid')
        o['ho_role'] = 'glass'; o['ho_window'] = i
        res[i] = o
    return res


def run(job):
    p = params(job)
    rng = random.Random(p['seed'])
    U.reset_scene()
    out = job['out']; work = os.path.join(out, 'work'); os.makedirs(work, exist_ok=True)
    shell, pivot = A.load_shell(job['src'])
    a = A.analyze_scene(shell, job.get('opts', {}))
    a.pop('_grid'); a.pop('_mask0'); a.pop('_wall0'); a.pop('_bvh')
    kit = json.load(open(job['kit'])) if job.get('kit') else {'rooms': {}, 'materials': {}}
    mats = kit.get('materials', {})
    layout_in = json.load(open(job['layout'])) if job.get('layout') else None
    notes = []
    fz = a['floor_z']
    if job.get('garage') == 'none' and a['garage_candidates']:
        notes.append('%d garage-sized holes treated as wall (--garage none): lining closes them' % len(a['garage_candidates']))
        a['garage_candidates'] = []
    st0 = a['storeys'][0]
    if not st0['rects']:
        raise RuntimeError('no interior found in the shell (floor_z=%.2f); pass --floor-z or a --layout' % fz)
    # ---- exterior openings at ground level
    wins0 = [w for w in a['windows'] if w['storey'] == 0]
    wins1 = [w for w in a['windows'] if w['storey'] == 1]
    for g in a['garage_candidates'] + a['door_candidates']:
        snap_rect_edges(st0['rects'], g)
    rects0 = clip_rects(st0['rects'])
    ext_ops = wins0 + a['garage_candidates']
    door = pick_door(a, p, ext_ops, rects0, forced=tuple(job['door']) if job.get('door') else None)
    if door['width'] < p['door_width'] - 0.01 or door['height'] < p['door_height'] - 0.01:
        # widen/heighten an existing hole that is too small
        c = (door['s0'] + door['s1']) / 2
        w = max(door['width'], p['door_width'])
        door['s0'], door['s1'] = round(c - w / 2, 3), round(c + w / 2, 3); door['width'] = w
        door['z1'] = max(door['z1'], fz + p['door_height']); door['height'] = door['z1'] - fz
        notes.append('existing door hole enlarged to %.2f x %.2f m' % (door['width'], door['height']))
    door['z0'] = fz
    gone = [w for w in a['windows'] if w['axis'] == door['axis'] and abs(w['plane'] - door['plane']) < 0.45
            and w['s0'] < door['s1'] - 0.02 and w['s1'] > door['s0'] + 0.02 and w['z0'] < door['z1'] - 0.02]
    if gone:
        notes.append('%d glass panes inside the door hole removed with the cut (sidelights)' % len(gone))
        a['windows'] = [w for w in a['windows'] if w not in gone]
        wins0 = [w for w in a['windows'] if w['storey'] == 0]
        ext_ops = wins0 + a['garage_candidates']
    if job.get('narrow_door'):   # selftest fault injection
        door['s1'] = door['s0'] + job['narrow_door']; door['width'] = job['narrow_door']
    ext_ops_all = ext_ops + [door]
    # ---- upper storey policy
    upper_mode = p['upper']
    if upper_mode == 'auto':
        upper_mode = 'stair' if a['upper'] == 'full' else ('seal' if a['upper'] == 'attic' else 'none')
    if upper_mode == 'stair' and (len(a['storeys']) < 2 or a['storeys'][1].get('standing_area_m2', 0) < 15):
        notes.append('upper storey too small for a stair; sealed instead'); upper_mode = 'seal'
    if a['upper'] == 'none':
        upper_mode = 'none'
    # ---- layout
    storey_defs = []
    if layout_in:
        for si, sd in enumerate(layout_in['storeys']):
            storey_defs.append({'rooms': [dict(r) for r in sd['rooms']], 'parts': sd.get('partitions'),
                                'floor_z': sd.get('floor_z', fz + si * a['storey_height'])})
    else:
        base = resplit_L(clip_rects(st0['rects']), p['min_room_side'])
        base = fix_intrusions(base, shell, fz, notes)
        rooms_r, parts = auto_layout(st0, ext_ops_all, p, rng, a['garage_candidates'], door, rects=base)
        storey_defs.append({'rooms': [{'rect': r} for r in rooms_r], 'parts': parts, 'floor_z': fz})
        if upper_mode == 'stair':
            st1 = a['storeys'][1]
            rr, pp = auto_layout(st1, wins1, p, rng, [], None)
            storey_defs.append({'rooms': [{'rect': r} for r in rr], 'parts': pp, 'floor_z': st1['floor_z']})
    # ---- selftest fault injection (planted faults must FAIL check)
    if job.get('fault_closed'):
        cand = [pa for pa in (storey_defs[0]['parts'] or []) if pa.get('doorway')]
        if cand:
            cand[-1]['_fault_closed'] = True; notes.append('FAULT: doorway of a partition closed')
    if job.get('fault_hole'):
        storey_defs[0]['rooms'][0]['_fault_hole'] = 'any'; notes.append('FAULT: hole punched in a lining wall')
    # ---- build per storey
    lib = P.PropLib(job.get('assets', []), wear=kit.get('wear'), max_tris=kit.get('max_prop_tris', 6000))
    m_wall_default = U.get_mat(mats.get('wall', 'HO_Wall'), (0.75, 0.72, 0.65, 1))
    m_floor_default = U.get_mat(mats.get('floor', 'HO_Floor'), (0.45, 0.32, 0.2, 1))
    m_ceil = U.get_mat(mats.get('ceiling', 'HO_Ceiling'), (0.85, 0.85, 0.82, 1))
    m_trim = U.get_mat(mats.get('trim', 'HO_Trim'), (0.9, 0.9, 0.88, 1))
    m_black = U.get_mat(mats.get('blackout', 'HO_Blackout'), (0.02, 0.02, 0.025, 1))
    m_garage = U.get_mat(mats.get('garage_door', 'Door_GarageWhite'), (0.85, 0.85, 0.85, 1))
    for m in (m_wall_default, m_floor_default, m_ceil, m_trim, m_black, m_garage):
        m['ho_unity_name'] = m.name
    uvs = kit.get('uv_scale', {})
    T, G = p['lining'], p['gap']
    head0 = max([w['z1'] for w in wins0] + [door['z1']])
    eave = a['eave_z'] or (fz + a['storey_height'])
    ceil0 = min(max(head0 + 0.08, fz + 2.45), max(fz + 2.3, min(fz + a['storey_height'] - p['slab'], eave - p['slab'] - 0.02)))
    if job.get('ceil_z'):
        ceil0 = job['ceil_z']
    if door['z1'] > ceil0 - 0.02:
        door['z1'] = ceil0 - 0.02; door['height'] = door['z1'] - fz
    all_rooms = []; all_parts = []; sockets = []; dress_rep = {}; stair = None
    cut_n = cut_shell(shell, door['axis'], door['plane'], door['s0'], door['s1'], fz - 0.05, door['z1'])
    glass_parts = split_glass(shell)
    glass = cluster_glass(glass_parts, a['windows'])
    for si, sd in enumerate(storey_defs):
        sfz = sd['floor_z']
        sceil = ceil0 if si == 0 else min(sfz + a['storey_height'] - p['slab'], sfz + 2.7)
        if si > 0:
            sceil = max(sfz + 2.2, sceil)
        ops_here = (ext_ops_all if si == 0 else wins1)
        rooms = sd['rooms']
        for k, r in enumerate(rooms):
            r.setdefault('name', 's%d_room%d' % (si, k))
            rc = r['rect']; r['area'] = round((rc[2] - rc[0]) * (rc[3] - rc[1]), 2)
            r['storey'] = si; r['floor_z'] = round(sfz + 0.01, 3); r['ceil_z'] = round(sceil, 3)
        parts = sd['parts'] if sd['parts'] is not None else derive_parts(rooms, p)
        adj = adjacency(rooms, parts)
        if not all(r.get('type') for r in rooms):
            if si == 0:
                assign_types(rooms, door, a['garage_candidates'], kit, adj)
            else:   # upstairs: bedrooms, one bath, rest storage (the stair room is a hall)
                for k, r in enumerate(sorted(rooms, key=lambda r: -r['area'])):
                    r['type'] = 'bedroom' if k < 2 else ('bath' if k == 2 else 'storage')
        # unique readable names
        cnt = {}
        for r in rooms:
            if r['name'].startswith('s%d_room' % si) or r['name'].startswith('room'):
                t = r['type']; cnt[t] = cnt.get(t, 0) + 1
                r['name'] = t if si == 0 and cnt[t] == 1 else '%s%d%s' % (t, cnt[t], '' if si == 0 else '_up')
        # stair (ground storey hosts it)
        if si == 0 and upper_mode == 'stair' and len(storey_defs) > 1:
            stair = plan_stair(rooms, parts, ops_here, p, sfz, storey_defs[1]['floor_z'], storey_defs[1]['rooms'])
            if stair is None:
                notes.append('no wall run long enough for a stair; upper storey sealed'); upper_mode = 'seal'
                storey_defs = storey_defs[:1]
        build_storey(si, rooms, parts, ops_here, door if si == 0 else None, p, sfz, sceil,
                     kit, mats, uvs, m_ceil, m_trim, stair, a, notes)
        for pa in parts:
            pa['storey'] = si
        all_rooms += rooms; all_parts += parts
        if si >= 1:
            pass
        if si == len(storey_defs) - 1:
            break
    # ---- seal or nothing above
    if upper_mode in ('seal', 'none'):
        for i, w in enumerate(a['windows']):
            if w['storey'] == 1:
                blackout_window(w, m_black, i)
    if stair:
        build_stair(stair, p, m_trim, U.get_mat(mats.get('stair', 'HO_Stair'), (0.4, 0.28, 0.18, 1)))
    # ---- garage closure
    for gi, gop in enumerate(a['garage_candidates']):
        if job.get('garage', 'closed') == 'closed':
            close_garage(gop, m_garage, gi)
    # ---- door frame + threshold
    door_frame(door, p, m_trim, fz)
    # ---- dressing
    rng2 = random.Random(p['seed'] + 1)
    for r in all_rooms:
        items = kit.get('rooms', {}).get(r['type'], [])
        if job.get('no_dress'):
            items = []
        ops_r = room_openings(r, all_parts, ext_ops_all if r['storey'] == 0 else wins1, stair)
        r['openings'] = ops_r
        placed, rep = P.dress_room(lib, r, items, ops_r, rng2, sockets)
        dress_rep[r['name']] = rep
        g = r.pop('_grid', None)
        if g is not None:
            np.savez_compressed(os.path.join(work, 'dress_%s.npz' % r['name']), occ=g.occ, keep=g.keep,
                                origin=np.array([g.x0, g.y0, g.cell]))
        r['props'] = [pl['item']['prop'] for pl in placed if pl.get('obj')]
    # ---- sockets
    make_sockets(door, a, all_rooms, sockets, glass, stair, p)
    # ---- leave shell untouched apart from cut + glass; tag
    for o in shell:
        o.name = 'SHELL_' + o.name
    bpy.data.collections['HO_TEMPLATES'].hide_viewport = True if 'HO_TEMPLATES' in bpy.data.collections else None
    layout_out = {'storeys': []}
    for si in range(len(storey_defs)):
        layout_out['storeys'].append({
            'floor_z': storey_defs[si]['floor_z'],
            'rooms': [{k: r[k] for k in ('name', 'type', 'rect')} for r in all_rooms if r['storey'] == si],
            'partitions': [{k: pa[k] for k in ('a', 'b', 'axis', 'doorway', 'archway') if k in pa} for pa in all_parts if pa['storey'] == si]})
    U.save_json(os.path.join(out, 'layout.json'), layout_out)
    meta = {
        'src': job['src'], 'pivot_offset': pivot, 'params': p, 'upper_mode': upper_mode,
        'floor_z': fz, 'ceil_z': [r['ceil_z'] for r in all_rooms][:1], 'storey_height': a['storey_height'],
        'door': door, 'door_cut_faces': cut_n, 'windows': a['windows'], 'garages': a['garage_candidates'],
        'porch': a['porch'], 'rooms': [{k: r[k] for k in ('name', 'type', 'rect', 'inner', 'area', 'storey', 'floor_z', 'ceil_z', 'props')} for r in all_rooms],
        'partitions': all_parts, 'stair': stair, 'props': lib.report, 'dressing': dress_rep,
        'glass_objects': sorted(o.name for o in glass.values()), 'notes': notes, 'analysis': {k: a[k] for k in (
            'bbox', 'meshes', 'merged_shell', 'tris', 'floor_z', 'eave_z', 'upper', 'wall_thickness_m', 'single_sided_walls')},
    }
    U.save_json(os.path.join(out, 'open.json'), meta)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(work, 'opened.blend'), compress=True)
    return meta


def derive_parts(rooms, p):
    parts = []
    for i in range(len(rooms)):
        for j in range(i + 1, len(rooms)):
            sh = shared_edge(rooms[i]['rect'], rooms[j]['rect'])
            if sh:
                a, b, axis = sh
                L = (b[0] - a[0]) if axis == 'x' else (b[1] - a[1])
                s0 = (a[0] if axis == 'x' else a[1])
                dw = p['doorway_width']
                parts.append({'a': a, 'b': b, 'axis': axis,
                              'doorway': [round(s0 + L / 2 - dw / 2, 3), round(s0 + L / 2 + dw / 2, 3)] if L > dw + 0.3 else None})
    return parts


def adjacency(rooms, parts):
    adj = {}
    for pa in parts:
        if not pa.get('doorway'):
            continue
        ds = (pa['doorway'][0] + pa['doorway'][1]) / 2
        pt = (ds, pa['a'][1]) if pa['axis'] == 'x' else (pa['a'][0], ds)
        touching = []
        for r in rooms:
            x0, y0, x1, y1 = r['rect']
            if x0 - 0.1 <= pt[0] <= x1 + 0.1 and y0 - 0.1 <= pt[1] <= y1 + 0.1:
                touching.append(r['name'])
        for n in touching:
            adj.setdefault(n, set()).update(t for t in touching if t != n)
    return adj


def room_inner(r, parts, ext_ops, p):
    """Room rect minus lining on exterior edges and half a partition on interior edges."""
    x0, y0, x1, y1 = r['rect']
    T, G, H = p['lining'], p['gap'], p['partition'] / 2
    def interior(edge):
        for pa in parts:
            a, b = pa['a'], pa['b']
            if edge == 'W' and pa['axis'] == 'y' and abs(a[0] - x0) < 0.06 and min(b[1], y1) - max(a[1], y0) > 0.3:
                return True
            if edge == 'E' and pa['axis'] == 'y' and abs(a[0] - x1) < 0.06 and min(b[1], y1) - max(a[1], y0) > 0.3:
                return True
            if edge == 'S' and pa['axis'] == 'x' and abs(a[1] - y0) < 0.06 and min(b[0], x1) - max(a[0], x0) > 0.3:
                return True
            if edge == 'N' and pa['axis'] == 'x' and abs(a[1] - y1) < 0.06 and min(b[0], x1) - max(a[0], x0) > 0.3:
                return True
        return False
    off = {e: (H if interior(e) else G + T) for e in 'NSEW'}
    return [round(x0 + off['W'], 3), round(y0 + off['S'], 3), round(x1 - off['E'], 3), round(y1 - off['N'], 3)], off


def exterior_intervals(rect, edge, rooms, parts):
    """Intervals of a room edge NOT covered by a partition (=> exterior wall needing lining)."""
    x0, y0, x1, y1 = rect
    if edge in ('N', 'S'):
        lo, hi = x0, x1; y = y1 if edge == 'N' else y0
        cov = [(max(pa['a'][0], lo), min(pa['b'][0], hi)) for pa in parts if pa['axis'] == 'x' and abs(pa['a'][1] - y) < 0.06]
    else:
        lo, hi = y0, y1; x = x1 if edge == 'E' else x0
        cov = [(max(pa['a'][1], lo), min(pa['b'][1], hi)) for pa in parts if pa['axis'] == 'y' and abs(pa['a'][0] - x) < 0.06]
    cov = sorted([c for c in cov if c[1] - c[0] > 0.01])
    out = []; cur = lo
    for a, b in cov:
        if a > cur + 0.01:
            out.append((cur, a))
        cur = max(cur, b)
    if cur < hi - 0.01:
        out.append((cur, hi))
    return out


def build_storey(si, rooms, parts, ops, door, p, fz, ceil, kit, mats, uvs, m_ceil, m_trim, stair, a, notes):
    T, G = p['lining'], p['gap']
    slab = p['slab']
    for r in rooms:
        r['inner'], off = room_inner(r, parts, ops, p)
        t = r['type']
        m_wall = U.get_mat(mats.get('wall_' + t, mats.get('wall', 'HO_Wall')), (0.75, 0.72, 0.65, 1)); m_wall['ho_unity_name'] = m_wall.name
        m_floor = U.get_mat(mats.get('floor_' + t, mats.get('floor', 'HO_Floor')), (0.45, 0.32, 0.2, 1)); m_floor['ho_unity_name'] = m_floor.name
        x0, y0, x1, y1 = r['rect']
        cz = r['ceil_z']; rfz = r['floor_z']
        # floor + ceiling slabs (full rect, under/over the lining)
        holes = []
        if stair and si == 1:
            holes.append(stair['well'])
        if stair and si == 0:
            holes.append(stair['well'])
        H_ = p['partition'] / 2 + 1e-6
        srect = (x0 + (G if off['W'] > H_ else 0), y0 + (G if off['S'] > H_ else 0),
                 x1 - (G if off['E'] > H_ else 0), y1 - (G if off['N'] > H_ else 0))
        fl = slab_with_holes('FLOOR_%s' % r['name'], srect, rfz - slab, rfz, m_floor,
                             holes if si == 1 else [], uvs.get('floor', 0.5))
        fl['ho_room'] = r['name']; fl['ho_storey'] = si
        ce = slab_with_holes('CEIL_%s' % r['name'], srect, cz, cz + p['slab'] * 0.8, m_ceil,
                             holes if si == 0 else [], uvs.get('ceiling', 0.5))
        ce['ho_room'] = r['name']; ce['ho_storey'] = si
        # lining on exterior intervals of each edge
        for edge in 'NSEW':
            for (s_a, s_b) in exterior_intervals(r['rect'], edge, rooms, parts):
                if edge in ('N', 'S'):
                    plane = y1 if edge == 'N' else y0
                    inward = -1 if edge == 'N' else 1
                    cy_ = y1 if edge == 'N' else y0
                    def corner_off(side):
                        iv = exterior_intervals(r['rect'], side, rooms, parts)
                        if any(abs(a - cy_) < 0.06 or abs(b - cy_) < 0.06 for a, b in iv):
                            return G + T
                        cx_ = x0 if side == 'W' else x1
                        for pa in parts:   # archway reaching this corner: linings of both rooms meet on the cut line
                            if pa.get('archway') and pa['axis'] == 'y' and abs(pa['a'][0] - cx_) < 0.06 and \
                                    pa['doorway'][0] - 0.06 <= cy_ <= pa['doorway'][1] + 0.06:
                                return 0.0
                        return off[side]
                    off = dict(off, W=corner_off('W'), E=corner_off('E'))
                    # trim ends where perpendicular linings sit (the room's own W/E lining)
                    a_ = max(s_a, x0 + off['W'] - (0 if off['W'] < G + T - 1e-6 else 0)) if s_a <= x0 + 1e-6 else s_a
                    b_ = min(s_b, x1 - off['E']) if s_b >= x1 - 1e-6 else s_b
                    if s_a <= x0 + 1e-6:
                        a_ = x0 + off['W'] if off['W'] >= G + T - 1e-6 else x0 + off['W']
                    lp = plane + inward * G
                    p0, p1 = (a_, lp), (b_, lp)
                    axis = 'x'
                else:
                    plane = x1 if edge == 'E' else x0
                    inward = -1 if edge == 'E' else 1
                    a_, b_ = s_a, s_b
                    if s_a <= y0 + 1e-6:
                        a_ = y0 + G
                    if s_b >= y1 - 1e-6:
                        b_ = y1 - G
                    lp = plane + inward * G
                    p0, p1 = (lp, a_), (lp, b_)
                    axis = 'y'
                op_list = []
                for op in ops:
                    if op['axis'] != axis or abs(op['plane'] - plane) > 0.75:
                        continue
                    o0, o1 = op['s0'] - a_, op['s1'] - a_
                    if o1 <= 0 or o0 >= (b_ - a_):
                        continue
                    if op['kind'] == 'window':
                        if op['z0'] > cz or op['z1'] < rfz:
                            continue
                        sh = 0.03
                        op_list.append((o0 + sh, o1 - sh, max(rfz, op['z0'] + sh), min(cz, op['z1'] - sh)))
                        if not op.get('_jambed'):
                            jambs(op, axis, lp, inward, T, m_trim, r['name']); op['_jambed'] = True
                    else:
                        op_list.append((o0, o1, rfz - 0.01, min(cz, op['z1'])))
                        op['lining_inner'] = round(lp + inward * T, 4)
                        op['lining_outer'] = round(lp, 4)
                        op['rect_edge'] = round(plane, 4)
                if r.get('_fault_hole') in (edge, 'any'):
                    r['_fault_hole'] = 'done'
                    L = b_ - a_
                    op_list.append((L / 2 - 0.4, L / 2 + 0.4, rfz + 0.8, rfz + 1.6))
                # wall_with_openings builds along p0->p1, offset toward `inward` side along the wall normal
                d = Vector((p1[0] - p0[0], p1[1] - p0[1])).normalized()
                nrm = Vector((-d.y, d.x))
                want = Vector((0, inward)) if axis == 'x' else Vector((inward, 0))
                side = 1 if nrm.dot(want) > 0 else -1
                wobj = U.wall_with_openings('LINING_%s_%s_%d' % (r['name'], edge, int(s_a * 100)), p0, p1, rfz, cz, T,
                                            op_list, m_wall, inward=side)
                if wobj:
                    wobj['ho_room'] = r['name']; wobj['ho_storey'] = si
                    wobj['ho_ext'] = [1 if axis == 'x' else 0, -inward]   # collider grows this way to the shell
                    U.box_uv(wobj.data, uvs.get('wall', 0.5))
    # partitions
    for k, pa in enumerate(parts):
        a_, b_ = pa['a'], pa['b']
        dz0 = fz + 0.01
        cz = max(r['ceil_z'] for r in rooms)
        L = math.hypot(b_[0] - a_[0], b_[1] - a_[1])
        s_base = a_[0] if pa['axis'] == 'x' else a_[1]
        ops_ = []
        if pa.get('doorway'):
            top = cz + 1 if pa.get('archway') else dz0 + p['doorway_height']
            ops_.append((pa['doorway'][0] - s_base, pa['doorway'][1] - s_base, dz0 - 0.01, top))
        if pa.get('_fault_closed'):
            ops_ = []
        m_wall = U.get_mat(mats.get('wall', 'HO_Wall'))
        # trim the partition so it stops at the lining on exterior ends
        pa0 = Vector(a_); pa1 = Vector(b_)
        if pa['axis'] == 'x':
            pa0.x += end_trim(pa0, rooms, parts, pa, p)
            pa1.x -= end_trim(pa1, rooms, parts, pa, p)
            ops_ = [(o0 - (pa0.x - a_[0]), o1 - (pa0.x - a_[0]), z0, z1) for o0, o1, z0, z1 in ops_]
        else:
            pa0.y += end_trim(pa0, rooms, parts, pa, p)
            pa1.y -= end_trim(pa1, rooms, parts, pa, p)
            ops_ = [(o0 - (pa0.y - a_[1]), o1 - (pa0.y - a_[1]), z0, z1) for o0, o1, z0, z1 in ops_]
        wobj = U.wall_with_openings('PART_s%d_%d' % (si, k), (pa0.x, pa0.y), (pa1.x, pa1.y), dz0, cz, p['partition'], ops_, m_wall)
        if wobj:
            wobj['ho_storey'] = si
            U.box_uv(wobj.data, uvs.get('wall', 0.5))
        if pa.get('doorway') and not pa.get('_fault_closed'):
            # doorway casing (trim) on both faces
            pass


def end_trim(pt, rooms, parts, me, p):
    """Partition end trim: stop at the lining on the exterior, at the crossing partition's face at a T."""
    if is_ext_end(pt, rooms, parts, me):
        return p['gap'] + p['lining']
    for o in parts:
        if o is me:
            continue
        a, b = Vector(o['a']), Vector(o['b'])
        if o['axis'] == 'x' and abs(pt.y - a.y) < 0.06 and a.x + 0.07 < pt.x < b.x - 0.07:
            return p['partition'] / 2
        if o['axis'] == 'y' and abs(pt.x - a.x) < 0.06 and a.y + 0.07 < pt.y < b.y - 0.07:
            return p['partition'] / 2
    return 0.0


def is_ext_end(pt, rooms, parts, me):
    """True if a partition end point lies on the house exterior (needs to stop at the lining)."""
    hits = 0
    for r in rooms:
        x0, y0, x1, y1 = r['rect']
        if x0 - 0.06 <= pt.x <= x1 + 0.06 and y0 - 0.06 <= pt.y <= y1 + 0.06:
            on_edge = abs(pt.x - x0) < 0.06 or abs(pt.x - x1) < 0.06 or abs(pt.y - y0) < 0.06 or abs(pt.y - y1) < 0.06
            if on_edge:
                hits += 1
    # an end touching only the 2 rooms it separates and lying on their outer boundary -> exterior
    for o in parts:
        if o is me:
            continue
        a, b = Vector(o['a']), Vector(o['b'])
        if o['axis'] == 'x' and abs(pt.y - a.y) < 0.06 and a.x - 0.06 <= pt.x <= b.x + 0.06:
            return False
        if o['axis'] == 'y' and abs(pt.x - a.x) < 0.06 and a.y - 0.06 <= pt.y <= b.y + 0.06:
            return False
    return True


def slab_with_holes(name, rect, z0, z1, mat, holes, uv):
    x0, y0, x1, y1 = rect
    pieces = [(x0, y0, x1, y1)]
    for h in holes:
        hx0, hy0, hx1, hy1 = h
        nxt = []
        for (a0, b0, a1, b1) in pieces:
            if hx1 <= a0 or hx0 >= a1 or hy1 <= b0 or hy0 >= b1:
                nxt.append((a0, b0, a1, b1)); continue
            if hx0 > a0: nxt.append((a0, b0, hx0, b1))
            if hx1 < a1: nxt.append((hx1, b0, a1, b1))
            cx0, cx1 = max(a0, hx0), min(a1, hx1)
            if hy0 > b0: nxt.append((cx0, b0, cx1, hy0))
            if hy1 < b1: nxt.append((cx0, hy1, cx1, b1))
        pieces = nxt
    objs = [U.box_mesh('%s_%d' % (name, i), (q[0], q[1], z0), (q[2], q[3], z1), mat) for i, q in enumerate(pieces)
            if q[2] - q[0] > 0.01 and q[3] - q[1] > 0.01]
    o = U.join(objs, name)
    U.box_uv(o.data, uv)
    return o


def jambs(op, axis, lp, inward, T, m_trim, room):
    """Window reveal: closes the gap between the lining and the glass plane around the opening."""
    gp = op['plane']
    if (gp - lp) * (-inward) < 0.005:      # glass sits inside the lining thickness: no gap to close
        return
    depth0 = lp + inward * 0.002            # start 2 mm inside the lining (no coplanar faces)
    lo_n, hi_n = sorted((depth0, gp))
    t = 0.035
    s0, s1, z0, z1 = op['s0'], op['s1'], op['z0'], op['z1']
    boxes = []
    for (a0, a1, b0, b1) in ((s0 - t, s0 + 0.0, z0 - t, z1 + t), (s1, s1 + t, z0 - t, z1 + t), (s0, s1, z0 - t, z0), (s0, s1, z1, z1 + t)):
        if axis == 'x':
            boxes.append(U.box_mesh('JAMB', (a0, lo_n, b0), (a1, hi_n, b1), m_trim))
        else:
            boxes.append(U.box_mesh('JAMB', (lo_n, a0, b0), (hi_n, a1, b1), m_trim))
    o = U.join(boxes, 'JAMB_%s_%d' % (room, int(s0 * 100)))
    o['ho_room'] = room


def door_frame(door, p, m_trim, fz):
    axis, plane, s0, s1, z1 = door['axis'], door['plane'], door['s0'], door['s1'], door['z1']
    sign = door.get('outward', 1)
    n_in = door.get('lining_inner', plane - sign * (p['gap'] + p['lining'])) - sign * 0.02
    n_out = plane + sign * 0.08
    lo_n, hi_n = sorted((n_in, n_out))
    t = 0.05
    boxes = []
    # jambs + header (inside the cut, so clear width = s1-s0-2t)
    e = 0.003
    for (a0, a1, b0, b1) in ((s0 + e, s0 + e + t, fz, z1 - t), (s1 - e - t, s1 - e, fz, z1 - t), (s0 + e, s1 - e, z1 - t, z1 - e)):
        if axis == 'x':
            boxes.append(U.box_mesh('DF', (a0, lo_n, b0), (a1, hi_n, b1), m_trim))
        else:
            boxes.append(U.box_mesh('DF', (lo_n, a0, b0), (hi_n, a1, b1), m_trim))
    U.join(boxes, 'DOORFRAME_front')
    # threshold slab spanning the wall thickness
    if axis == 'x':
        U.box_mesh('THRESHOLD_front', (s0 + 0.012, lo_n - 0.012, fz - 0.15), (s1 - 0.012, hi_n + 0.012, fz + 0.016), m_trim)
    else:
        U.box_mesh('THRESHOLD_front', (lo_n - 0.012, s0 + 0.012, fz - 0.15), (hi_n + 0.012, s1 - 0.012, fz + 0.016), m_trim)
    door['clear_width'] = round(s1 - s0 - 2 * (t + e), 3)
    door['clear_height'] = round(z1 - t - (fz + 0.01), 3)


def blackout_window(w, m, i):
    sign = w.get('outward', 1)
    n = w['plane'] - sign * 0.2
    pad = 0.15
    if w['axis'] == 'x':
        o = U.box_mesh('SEAL_window_%d' % i, (w['s0'] - pad, n - 0.03, w['z0'] - pad), (w['s1'] + pad, n, w['z1'] + pad), m)
    else:
        o = U.box_mesh('SEAL_window_%d' % i, (n - 0.03, w['s0'] - pad, w['z0'] - pad), (n, w['s1'] + pad, w['z1'] + pad), m)
    o['ho_role'] = 'interior'


def close_garage(g, m, i):
    t = 0.06; pad = 0.1
    sign = g.get('outward', 1)
    e = g.get('rect_edge', g['plane'] - sign * 0.12) - sign * 0.012   # 12 mm inside: never coplanar with the shell
    lo_n, hi_n = sorted((e, e + sign * t))
    if g['axis'] == 'x':
        o = U.box_mesh('GARAGEDOOR_%d' % i, (g['s0'] - pad, lo_n, g['z0']), (g['s1'] + pad, hi_n, g['z1'] + pad), m)
    else:
        o = U.box_mesh('GARAGEDOOR_%d' % i, (lo_n, g['s0'] - pad, g['z0']), (hi_n, g['s1'] + pad, g['z1'] + pad), m)
    # garage door texture covers the whole panel once (0..1)
    me = o.data; uvl = me.uv_layers[0]
    for poly in me.polygons:
        for li in poly.loop_indices:
            co = me.vertices[me.loops[li].vertex_index].co
            s = (co.x if g['axis'] == 'x' else co.y)
            u = (s - g['s0']) / max(0.01, g['s1'] - g['s0']); v = (co.z - g['z0']) / max(0.01, g['z1'] - g['z0'])
            uvl.data[li].uv = (u if sign < 0 else 1 - u, v)
    o['ho_role'] = 'interior'


def room_openings(r, parts, ext_ops, stair):
    """Openings on the room's walls, in the room-wall coordinates used by the dresser."""
    x0, y0, x1, y1 = r['rect']
    out = []
    eo = edge_openings(r['rect'], ext_ops, tol=0.75)
    for wall, lst in eo.items():
        for s0, s1, op in lst:
            kind = 'window' if op['kind'] == 'window' else ('garage' if op['kind'] == 'garage' else 'door')
            out.append({'wall': wall, 's0': s0, 's1': s1, 'z0': op['z0'], 'z1': op['z1'], 'kind': kind})
    for pa in parts:
        if not pa.get('doorway') or pa.get('_fault_closed'):
            continue
        a, b = pa['a'], pa['b']
        d0, d1 = pa['doorway']
        if pa['axis'] == 'x':
            y = a[1]
            if not (x0 - 0.05 <= (d0 + d1) / 2 <= x1 + 0.05):
                continue
            if abs(y - y1) < 0.06:
                out.append({'wall': 'N', 's0': d0, 's1': d1, 'z0': 0, 'z1': 9, 'kind': 'doorway'})
            elif abs(y - y0) < 0.06:
                out.append({'wall': 'S', 's0': d0, 's1': d1, 'z0': 0, 'z1': 9, 'kind': 'doorway'})
        else:
            x = a[0]
            if not (y0 - 0.05 <= (d0 + d1) / 2 <= y1 + 0.05):
                continue
            if abs(x - x1) < 0.06:
                out.append({'wall': 'E', 's0': d0, 's1': d1, 'z0': 0, 'z1': 9, 'kind': 'doorway'})
            elif abs(x - x0) < 0.06:
                out.append({'wall': 'W', 's0': d0, 's1': d1, 'z0': 0, 'z1': 9, 'kind': 'doorway'})
    if stair and r['name'] == stair['room']:
        out.append({'wall': 'X', 's0': 0, 's1': 0, 'z0': 0, 'z1': 9, 'kind': 'stair', 'rect': stair['keep'], 'entry': stair['bottom'][:2]})
    if stair and r.get('storey') == 1:
        w = stair['well']; t = stair['top']
        if x0 - 0.05 <= t[0] <= x1 + 0.05 and y0 - 0.05 <= t[1] <= y1 + 0.05 or \
                (w[0] < x1 and w[2] > x0 and w[1] < y1 and w[3] > y0):
            # landing + well: keep clear (well itself is a hole, landing must stay walkable)
            keep = (min(w[0], t[0] - 0.7), min(w[1], t[1] - 0.7), max(w[2], t[0] + 0.7), max(w[3], t[1] + 0.7))
            out.append({'wall': 'X', 's0': 0, 's1': 0, 'z0': 0, 'z1': 9, 'kind': 'stair', 'rect': keep, 'entry': t[:2]})
    return out

# ---------------------------------------------------------------------------------------------- stair


def plan_stair(rooms, parts, ops, p, fz0, fz1, upper_rooms):
    rise_total = fz1 - fz0
    n = max(2, int(math.ceil(rise_total / p['rise'])))
    run = (n - 1) * p['going']
    w = p['stair_width']
    order = sorted(rooms, key=lambda r: (r['type'] not in ('hall', 'living'), -r['area']))
    for r in order:
        inner, _ = room_inner(r, parts, ops, p)
        x0, y0, x1, y1 = inner
        ro = room_openings(dict(r, rect=r['rect']), parts, ops, None)
        for wall in ('N', 'S', 'E', 'W'):
            along = (x1 - x0) if wall in ('N', 'S') else (y1 - y0)
            if along < run + 1.5:
                continue
            a, b = (x0, x1) if wall in ('N', 'S') else (y0, y1)
            for start in np.arange(a + 1.3, b - run + 1e-6, 0.1):
                end = start + run
                if any(op['wall'] == wall and op['s0'] - 0.2 < end and op['s1'] + 0.2 > start for op in ro):
                    continue
                for direction in (1, -1):
                    s_bot, s_top = (start, end) if direction > 0 else (end, start)
                    if wall == 'N':
                        rect = (start, y1 - w, end, y1); bot = (s_bot - direction * 0.5, y1 - w / 2); top = (s_top + direction * 0.4, y1 - w / 2)
                    elif wall == 'S':
                        rect = (start, y0, end, y0 + w); bot = (s_bot - direction * 0.5, y0 + w / 2); top = (s_top + direction * 0.4, y0 + w / 2)
                    elif wall == 'E':
                        rect = (x1 - w, start, x1, end); bot = (x1 - w / 2, s_bot - direction * 0.5); top = (x1 - w / 2, s_top + direction * 0.4)
                    else:
                        rect = (x0, start, x0 + w, end); bot = (x0 + w / 2, s_bot - direction * 0.5); top = (x0 + w / 2, s_top + direction * 0.4)
                    # the top landing must be inside an upper room and the bottom inside this room
                    if not any(u['rect'][0] + 0.3 < top[0] < u['rect'][2] - 0.3 and u['rect'][1] + 0.3 < top[1] < u['rect'][3] - 0.3 for u in upper_rooms):
                        continue
                    if not (x0 + 0.3 < bot[0] < x1 - 0.3 and y0 + 0.3 < bot[1] < y1 - 0.3):
                        continue
                    # stairwell = stair footprint shrunk at the bottom end so headroom >= 2.1
                    head = 2.15
                    k = int(math.ceil(head / p['rise']))
                    open_from = k * p['going'] - 0.3
                    if wall in ('N', 'S'):
                        wx0, wx1 = (start + max(0, open_from), end + 0.05) if direction > 0 else (start - 0.05, end - max(0, open_from))
                        well = (wx0, rect[1], wx1, rect[3])
                    else:
                        wy0, wy1 = (start + max(0, open_from), end + 0.05) if direction > 0 else (start - 0.05, end - max(0, open_from))
                        well = (rect[0], wy0, rect[2], wy1)
                    keep = (min(rect[0], bot[0] - 0.6), min(rect[1], bot[1] - 0.6), max(rect[2], bot[0] + 0.6), max(rect[3], bot[1] + 0.6))
                    return {'room': r['name'], 'wall': wall, 'direction': direction, 'rect': [round(v, 3) for v in rect],
                            'well': [round(v, 3) for v in well], 'keep': [round(v, 3) for v in keep], 'steps': n,
                            'rise': round(rise_total / n, 4), 'going': p['going'], 'z0': fz0, 'z1': fz1,
                            'bottom': [round(bot[0], 3), round(bot[1], 3), fz0], 'top': [round(top[0], 3), round(top[1], 3), fz1]}
    return None


def build_stair(st, p, m_trim, m_stair):
    x0, y0, x1, y1 = st['rect']
    n = st['steps']; rise = st['rise']; g = st['going']; z0 = st['z0'] + 0.01
    boxes = []
    along_x = st['wall'] in ('N', 'S')
    start = x0 if along_x else y0
    end = x1 if along_x else y1
    for i in range(n - 1):
        h = z0 + rise * (i + 1)
        if st['direction'] > 0:
            a, b = start + i * g, start + (i + 1) * g
        else:
            a, b = end - (i + 1) * g, end - i * g
        if along_x:
            boxes.append(U.box_mesh('STEP', (a, y0, z0 - 0.01), (b, y1, h), m_stair))
        else:
            boxes.append(U.box_mesh('STEP', (x0, a, z0 - 0.01), (x1, b, h), m_stair))
    o = U.join(boxes, 'STAIR_main'); o['ho_role'] = 'interior'
    U.box_uv(o.data, 1.0)
    # guard rail along the open side of the stairwell on the upper floor
    wx0, wy0, wx1, wy1 = st['well']
    rail_h = 0.95; t = 0.05
    if along_x:
        yy = y0 if st['wall'] == 'N' else y1 - t
        U.box_mesh('RAIL_stairwell', (wx0, yy, st['z1']), (wx1, yy + t, st['z1'] + rail_h), m_trim)
    else:
        xx = x0 if st['wall'] == 'E' else x1 - t
        U.box_mesh('RAIL_stairwell', (xx, wy0, st['z1']), (xx + t, wy1, st['z1'] + rail_h), m_trim)

# --------------------------------------------------------------------------------------------- sockets


def make_sockets(door, a, rooms, sockets, glass, stair, p):
    """Directional sockets (door, garage, porch, window) face OUTWARD along their local -Y in Blender, which is
    +Z (transform.forward) in Unity after the -Z-forward FBX export."""
    sign = door.get('outward', 1)
    c = door['center']
    fz = a['floor_z']
    if door['axis'] == 'x':
        loc = (c[0], door['plane'] + sign * 0.15, fz); rot = math.pi if sign > 0 else 0.0
    else:
        loc = (door['plane'] + sign * 0.15, c[1], fz); rot = math.pi / 2 if sign > 0 else -math.pi / 2
    U.empty('SOCKET_door_front', loc, rot, props={'kind': 'door', 'width': door.get('clear_width', door['width']),
                                                  'height': door.get('clear_height', door['height'])})
    for i, g in enumerate(a['garage_candidates']):
        gs = g.get('outward', 1)
        if g['axis'] == 'x':
            U.empty('SOCKET_door_garage_%d' % i, (g['center'][0], g['plane'] + gs * 0.15, fz), math.pi if gs > 0 else 0.0, props={'kind': 'garage'})
        else:
            U.empty('SOCKET_door_garage_%d' % i, (g['plane'] + gs * 0.15, g['center'][1], fz), math.pi / 2 if gs > 0 else -math.pi / 2, props={'kind': 'garage'})
    if a.get('porch'):
        pc = a['porch']['center']
        U.empty('SOCKET_porch', (pc[0], pc[1], pc[2]), rot, props={'kind': 'porch'})
    else:
        if door['axis'] == 'x':
            U.empty('SOCKET_porch', (c[0], door['plane'] + sign * 1.8, fz), rot, props={'kind': 'porch'})
        else:
            U.empty('SOCKET_porch', (door['plane'] + sign * 1.8, c[1], fz), rot, props={'kind': 'porch'})
    for i, w in enumerate(a['windows']):
        ws = w.get('outward', 1)
        rz = (math.pi if ws > 0 else 0.0) if w['axis'] == 'x' else (math.pi / 2 if ws > 0 else -math.pi / 2)
        gname = glass[i].name if i in glass else ''
        U.empty('SOCKET_window_%d' % i, tuple(w['center']), rz,
                props={'kind': 'window', 'glass': gname, 'storey': w['storey'], 'width': w['width'], 'height': w['height'],
                       'sealed': bool(w['storey'] == 1 and not stair)})
    for r in rooms:
        x0, y0, x1, y1 = r['inner']
        U.empty('SOCKET_light_%s' % r['name'], ((x0 + x1) / 2, (y0 + y1) / 2, r['ceil_z'] - 0.05), 0.0, props={'kind': 'light', 'room': r['name']})
        U.empty('SOCKET_room_%s' % r['name'], ((x0 + x1) / 2, (y0 + y1) / 2, r['floor_z']), 0.0,
                props={'kind': 'room', 'room': r['name'], 'type': r['type'], 'storey': r['storey']})
    cnt = {}
    for kind, room, loc, rz in sockets:
        cnt[(kind, room)] = cnt.get((kind, room), 0) + 1
        U.empty('SOCKET_%s_%s_%d' % (kind, room, cnt[(kind, room)]), loc, rz, props={'kind': kind, 'room': room})
    # rooms with no loot/hide: add floor spots in free corners
    for r in rooms:
        if not cnt.get(('loot', r['name'])):
            x0, y0, x1, y1 = r['inner']
            U.empty('SOCKET_loot_%s_1' % r['name'], (x0 + 0.4, y0 + 0.4, r['floor_z']), 0.0, props={'kind': 'loot', 'room': r['name']})
    if stair:
        U.empty('SOCKET_stair_bottom', tuple(stair['bottom']), 0.0, props={'kind': 'stair'})
        U.empty('SOCKET_stair_top', tuple(stair['top']), 0.0, props={'kind': 'stair'})
