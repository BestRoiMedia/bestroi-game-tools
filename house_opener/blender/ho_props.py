"""House Opener: prop library (pack FBX props -> clean single-mesh templates) and room dressing."""
import bpy, os, re, math, random
from mathutils import Vector, Matrix
import numpy as np
import ho_util as U

LOD_RX = re.compile(r'_LOD0*[1-9]\d*$|LOD0*[1-9]$', re.I)


class PropLib:
    """Finds `<Name>.fbx` under asset roots; imports once as a hidden template (one mesh, origin at the
    bottom centre, front = -Y, which is the Unity +Z forward convention of the Finward packs)."""

    def __init__(self, roots, wear=None, max_tris=None):
        self.roots = [r for r in roots if r and os.path.isdir(r)]
        self.index = {}
        for root in self.roots:
            for dp, dns, fns in os.walk(root):
                for fn in fns:
                    st, ext = os.path.splitext(fn)
                    if ext.lower() in ('.fbx', '.glb', '.obj') and not st.lower().endswith('_col'):
                        self.index.setdefault(st.lower(), os.path.join(dp, fn))
        self.templates = {}
        self.report = {}
        self.wear = wear
        self.max_tris = max_tris
        self.um = U.UnityMaterials(self.roots) if self.roots else None

    def path(self, name):
        return self.index.get(name.lower())

    def template(self, name, size_hint=None):
        if name in self.templates:
            return self.templates[name]
        p = self.path(name)
        rep = {'name': name, 'source': p, 'placeholder': p is None, 'dropped_parts': []}
        if p is None:
            sz = size_hint or (0.6, 0.6, 0.8)
            o = U.box_mesh('TPL_' + name, (-sz[0] / 2, -sz[1] / 2, 0), (sz[0] / 2, sz[1] / 2, sz[2]),
                           U.get_mat('HO_Placeholder', (0.55, 0.35, 0.2, 1)), role='template', coll='HO_TEMPLATES')
        else:
            new = [o for o in U.import_model(p) if o.type == 'MESH']
            for o in list(new):
                if LOD_RX.search(o.name):
                    new.remove(o); bpy.data.objects.remove(o, do_unlink=True)
            stem = os.path.splitext(os.path.basename(p))[0].lower()
            def vol(o):
                l, h = U.world_bbox([o]); return (h.x - l.x + .01) * (h.y - l.y + .01) * (h.z - l.z + .01)
            named = [o for o in new if o.name.lower().split('.')[0] in (stem, stem + '_lod00', stem + '_lod0')]
            root = (named[0] if named else max(new, key=vol)) if new else None
            if root is not None and len(new) > 1:
                rl, rh = U.world_bbox([root])
                keep = [root]
                for o in new:
                    if o is root:
                        continue
                    l, h = U.world_bbox([o])
                    if U._box_dist(rl, rh, (l + h) / 2) < 0.6:
                        keep.append(o)
                    else:
                        rep['dropped_parts'].append(o.name); bpy.data.objects.remove(o, do_unlink=True)
                new = keep
            for o in new:
                for k in range(len(o.data.uv_layers) - 1, 0, -1):
                    o.data.uv_layers.remove(o.data.uv_layers[k])
                if o.data.uv_layers:
                    o.data.uv_layers[0].name = 'UVMap'
            o = U.join(new, 'TPL_' + name)
            lo, hi = U.world_bbox([o])
            o.data.transform(Matrix.Translation((-(lo.x + hi.x) / 2, -(lo.y + hi.y) / 2, -lo.z)))
            self._fix_materials(o)
            if self.max_tris and U.tris_of(o) > self.max_tris:
                before = U.tris_of(o)
                m = o.modifiers.new('dec', 'DECIMATE'); m.ratio = max(0.05, self.max_tris / before)
                bpy.context.view_layer.objects.active = o
                with bpy.context.temp_override(object=o):
                    bpy.ops.object.modifier_apply(modifier='dec')
                rep['decimated_from'] = before
            o['ho_role'] = 'template'
            coll = bpy.data.collections.get('HO_TEMPLATES') or bpy.data.collections.new('HO_TEMPLATES')
            if coll.name not in bpy.context.scene.collection.children:
                bpy.context.scene.collection.children.link(coll)
            for c in list(o.users_collection):
                c.objects.unlink(o)
            coll.objects.link(o)
        coll = bpy.data.collections['HO_TEMPLATES']
        coll.hide_render = True
        lo, hi = U.world_bbox([o])
        rep['size'] = [round(hi[i] - lo[i], 3) for i in range(3)]
        rep['tris'] = U.tris_of(o)
        self.templates[name] = o; self.report[name] = rep
        return o

    def _fix_materials(self, o):
        for i, m in enumerate(o.data.materials):
            if m is None:
                continue
            base = m.get('ho_unity_name', m.name)
            base = re.sub(r'\.\d{3}$', '', base)
            want = base
            if self.wear and self.um is not None:
                stem = re.sub(r'_(clean|worn)$', '', base)
                for c in (stem + '_' + self.wear, base, stem):
                    if self.um.has(c):
                        want = c; break
            if want != m.name:
                ex = bpy.data.materials.get(want)
                if ex is None:
                    m.name = want; ex = m
                o.data.materials[i] = ex
            o.data.materials[i]['ho_unity_name'] = o.data.materials[i].name

    def place(self, name, loc, rot_z, room, scale=None):
        t = self.templates[name]
        o = bpy.data.objects.new('PROP_%s_%s' % (room, name), t.data)
        o.location = Vector(loc); o.rotation_euler = (0, 0, rot_z)
        if scale:
            o.scale = scale
        o['ho_role'] = 'prop'; o['ho_room'] = room; o['ho_prop'] = name
        U.link(o, 'HO_PROPS')
        return o


# ------------------------------------------------------------------------------------------- dressing

class RoomGrid:
    """Occupancy for one room's free floor (inner rect), 5 cm cells."""

    def __init__(self, inner, cell=0.05):
        self.x0, self.y0, self.x1, self.y1 = inner
        self.cell = cell
        self.nx = max(1, int((self.x1 - self.x0) / cell)); self.ny = max(1, int((self.y1 - self.y0) / cell))
        self.occ = np.zeros((self.nx, self.ny), bool)    # furniture
        self.keep = np.zeros((self.nx, self.ny), bool)   # walk paths / door zones

    def sl(self, x0, y0, x1, y1):
        i0 = int(math.floor((min(x0, x1) - self.x0) / self.cell)); i1 = int(math.ceil((max(x0, x1) - self.x0) / self.cell))
        j0 = int(math.floor((min(y0, y1) - self.y0) / self.cell)); j1 = int(math.ceil((max(y0, y1) - self.y0) / self.cell))
        return slice(max(0, i0), min(self.nx, i1)), slice(max(0, j0), min(self.ny, j1)), \
            (i0 >= -1 and j0 >= -1 and i1 <= self.nx + 1 and j1 <= self.ny + 1)

    def free(self, r, ignore_keep=False):
        si, sj, inside = self.sl(*r)
        if not inside:
            return False
        if self.occ[si, sj].any():
            return False
        if not ignore_keep and self.keep[si, sj].any():
            return False
        return True

    def mark(self, r, keep=False):
        si, sj, _ = self.sl(*r)
        (self.keep if keep else self.occ)[si, sj] = True


def footprint(cx, cy, w, d, rot):
    """Axis-aligned footprint of a w x d item rotated by a multiple of 90 degrees."""
    q = int(round(rot / (math.pi / 2))) % 4
    if q % 2:
        w, d = d, w
    return (cx - w / 2, cy - d / 2, cx + w / 2, cy + d / 2)


def walls_of(inner):
    """The 4 walls of a room as (name, rot so that the prop's back (+Y) touches the wall, fn(s, depth)->centre)."""
    x0, y0, x1, y1 = inner
    return [
        ('N', 0.0, (x0, x1), lambda s, d: (s, y1 - d / 2)),            # back toward +Y
        ('S', math.pi, (x0, x1), lambda s, d: (s, y0 + d / 2)),
        ('E', math.pi / 2, (y0, y1), lambda s, d: (x1 - d / 2, s)),     # rot +90: +Y -> -X? see below
        ('W', -math.pi / 2, (y0, y1), lambda s, d: (x0 + d / 2, s)),
    ]


def back_dir(rot):
    """World direction of the prop's back (+Y local) after rotation about Z."""
    return Vector((-math.sin(rot), math.cos(rot)))


def fix_wall_rot(name):
    # back (+Y local) must point at the wall: N wall -> +Y (rot 0); S -> -Y (pi); E -> +X (rot -pi/2); W -> -X (rot +pi/2)
    return {'N': 0.0, 'S': math.pi, 'E': -math.pi / 2, 'W': math.pi / 2}[name]


def dress_room(lib, room, kit_items, openings, rng, sockets):
    """Place kit items in one room. `openings`: list of dicts {wall:'N'|'S'|'E'|'W', s0, s1, z0, z1, kind}
    in room-wall coordinates (s along X for N/S, along Y for E/W). Returns placed list + report."""
    inner = room['inner']; fz = room['floor_z']; cz = room['ceil_z']
    g = RoomGrid(inner)
    x0, y0, x1, y1 = inner
    W, D = x1 - x0, y1 - y0
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    # keep-out: doors (zone in front) + corridor from each door to the room centre
    door_pts = []
    for op in openings:
        if op['kind'] not in ('door', 'doorway', 'garage', 'stair'):
            continue
        s0, s1 = op['s0'] - 0.15, op['s1'] + 0.15
        dep = 1.0
        if op['wall'] == 'N':
            r = (s0, y1 - dep, s1, y1); p = ((op['s0'] + op['s1']) / 2, y1 - 0.6)
        elif op['wall'] == 'S':
            r = (s0, y0, s1, y0 + dep); p = ((op['s0'] + op['s1']) / 2, y0 + 0.6)
        elif op['wall'] == 'E':
            r = (x1 - dep, s0, x1, s1); p = (x1 - 0.6, (op['s0'] + op['s1']) / 2)
        else:
            r = (x0, s0, x0 + dep, s1); p = (x0 + 0.6, (op['s0'] + op['s1']) / 2)
        if op['kind'] == 'stair':
            r = op['rect']; p = op['entry']
        g.mark(r, keep=True); door_pts.append(p)
    # walk corridors (0.9 m): a Manhattan spanning tree over the door points; every edge is an L whose
    # bend sits nearer the room centre, joined to the nearest point already on the network
    hw = 0.45
    if door_pts:
        net = [door_pts[0]]
        todo = list(door_pts[1:])
        while todo:
            best = None
            for q in todo:
                for n_ in net:
                    dd = abs(q[0] - n_[0]) + abs(q[1] - n_[1])
                    if best is None or dd < best[0]:
                        best = (dd, q, n_)
            _, q, n_ = best
            todo.remove(q)
            bends = [(q[0], n_[1]), (n_[0], q[1])]
            bend = min(bends, key=lambda b: math.hypot(b[0] - cx, b[1] - cy))
            for (p0, p1) in ((q, bend), (bend, n_)):
                g.mark((min(p0[0], p1[0]) - hw, min(p0[1], p1[1]) - hw, max(p0[0], p1[0]) + hw, max(p0[1], p1[1]) + hw), keep=True)
            net += [q, bend]
    for st in room.get('blocked', []):
        g.mark(st)
    placed = []
    rep = []
    for it in kit_items:
        cnt = it.get('count', 1)
        if isinstance(cnt, list):
            cnt = rng.randint(cnt[0], cnt[1])
        for k in range(cnt):
            if it.get('min_area') and W * D < it['min_area']:
                break
            res = place_item(lib, it, room, g, openings, placed, rng)
            used = it['prop']
            for alt in it.get('alt', []):      # smaller stand-ins when the first choice does not fit
                if res is not None:
                    break
                it2 = dict(it, prop=alt)
                res = place_item(lib, it2, room, g, openings, placed, rng)
                if res is not None:
                    used = alt; it = it2
            rep.append({'prop': used, 'placed': res is not None, 'how': it.get('place')})
            if res is None:
                continue
            o, fp = res
            placed.append({'obj': o, 'fp': fp, 'item': it})
            top = o.location.z + lib.report[it['prop']]['size'][2] * (o.scale.z if o.scale else 1)
            if it.get('loot'):
                sockets.append(('loot', room['name'], (o.location.x, o.location.y, top + 0.02), o.rotation_euler.z))
            if it.get('hide'):
                # hide spot: beside the item, inside the room, on free floor
                hx, hy = hide_spot(fp, inner, g)
                if hx is not None:
                    sockets.append(('hide', room['name'], (hx, hy, fz), 0.0))
    room['_grid'] = g
    return placed, rep


def hide_spot(fp, inner, g):
    x0, y0, x1, y1 = fp
    for (hx, hy) in (((x0 + x1) / 2, y0 - 0.45), ((x0 + x1) / 2, y1 + 0.45), (x0 - 0.45, (y0 + y1) / 2), (x1 + 0.45, (y0 + y1) / 2)):
        r = (hx - 0.3, hy - 0.3, hx + 0.3, hy + 0.3)
        if inner[0] < r[0] and r[2] < inner[2] and inner[1] < r[1] and r[3] < inner[3] and g.free(r, ignore_keep=True):
            return hx, hy
    return None, None


def place_item(lib, it, room, g, openings, placed, rng):
    name = it['prop']
    t = lib.template(name, it.get('size'))
    sz = lib.report[name]['size']
    w, d, h = sz
    inner = room['inner']; fz = room['floor_z']; cz = room['ceil_z']
    x0, y0, x1, y1 = inner
    how = it.get('place', 'wall')
    margin = it.get('margin', 0.03)
    if how == 'ceiling':
        z = cz - h
        o = lib.place(name, ((x0 + x1) / 2, (y0 + y1) / 2, z), 0.0, room['name'])
        return o, None
    if how in ('center', 'floor'):
        ignore = how == 'floor'
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        rots = [0.0, math.pi / 2] if (x1 - x0) >= (y1 - y0) else [math.pi / 2, 0.0]
        if it.get('long_axis') == 'short':
            rots = rots[::-1]
        offs = sorted(((dx, dy) for dx in np.arange(-(x1 - x0) / 2, (x1 - x0) / 2, 0.2)
                       for dy in np.arange(-(y1 - y0) / 2, (y1 - y0) / 2, 0.2)), key=lambda q: q[0] ** 2 + q[1] ** 2)
        for rot in rots:
            for dx, dy in offs:
                fp = footprint(cx + dx, cy + dy, w + 2 * margin, d + 2 * margin, rot)
                if fp[0] < x0 + 0.5 or fp[2] > x1 - 0.5 or fp[1] < y0 + 0.5 or fp[3] > y1 - 0.5:
                    if not ignore:
                        continue
                    if fp[0] < x0 or fp[2] > x1 or fp[1] < y0 or fp[3] > y1:
                        continue
                if ignore:
                    if any(p['item'].get('place') == 'floor' and overlap(fp, p['fp']) for p in placed):
                        continue
                elif not g.free(fp):
                    continue
                o = lib.place(name, (cx + dx, cy + dy, fz + (0.004 if ignore else 0)), rot, room['name'])
                if not ignore:
                    g.mark(fp)
                return o, fp
        return None
    if how == 'around':  # chairs around the last placed table
        tables = [p for p in placed if p['item'].get('place') == 'center' and p['item'].get('table')]
        if not tables:
            return None
        tfp = tables[-1]['fp']
        tcx, tcy = (tfp[0] + tfp[2]) / 2, (tfp[1] + tfp[3]) / 2
        cands = [((tfp[0] + tfp[2]) / 2, tfp[1] - d / 2 + 0.15, 0.0), ((tfp[0] + tfp[2]) / 2, tfp[3] + d / 2 - 0.15, math.pi),
                 (tfp[0] - d / 2 + 0.15, tcy, -math.pi / 2), (tfp[2] + d / 2 - 0.15, tcy, math.pi / 2)]
        for (px, py, rot) in cands:
            fp = footprint(px, py, w, d, rot)
            if fp[0] < x0 or fp[2] > x1 or fp[1] < y0 or fp[3] > y1:
                continue
            if any(overlap(fp, p['fp']) for p in placed if p['fp'] and p['item'].get('place') == 'around'):
                continue
            # chairs face the table: front (-Y local) toward table centre
            o = lib.place(name, (px, py, fz), rot + math.pi, room['name'])
            return o, fp
        return None
    if how == 'window':
        wins = [op for op in openings if op['kind'] == 'window' and op['s1'] - op['s0'] >= 0.5 and op['z1'] - op['z0'] >= 0.6]
        used = [p.get('win') for p in placed if p.get('win')]
        for op in wins:
            key = (op['wall'], op['s0'])
            if any(u == key for u in [p['item'].get('_win') for p in placed]):
                continue
            rot = fix_wall_rot(op['wall'])
            span = op['s1'] - op['s0'] + 0.4
            sx = span / w if it.get('fit_width') else 1.0
            s = (op['s0'] + op['s1']) / 2
            dd = d + 0.02
            if op['wall'] in ('N', 'S'):
                px, py = s, (y1 - dd / 2) if op['wall'] == 'N' else (y0 + dd / 2)
            else:
                px, py = (x1 - dd / 2) if op['wall'] == 'E' else (x0 + dd / 2), s
            top = min(cz - 0.03, op['z1'] + 0.15)
            pz = top - h if it.get('hang') else fz
            o = lib.place(name, (px, py, pz), rot, room['name'], scale=(sx, 1, 1))
            it2 = dict(it); it2['_win'] = key
            placed.append({'obj': o, 'fp': None, 'item': it2})
            return o, None
        return None
    if how == 'wall_hang':
        for wall_name, _, (a, b), fn in walls_of(inner):
            rot = fix_wall_rot(wall_name)
            for s in np.arange(a + w / 2 + 0.4, b - w / 2 - 0.4, 0.2):
                if any(op['wall'] == wall_name and op['s0'] - w / 2 - 0.2 < s < op['s1'] + w / 2 + 0.2 for op in openings):
                    continue
                px, py = fn(s, d + 0.02)
                fp = footprint(px, py, w, d, rot)
                if any(p['fp'] and p['item'].get('place') == 'wall_hang' and overlap(fp, p['fp'], 0.4) for p in placed):
                    continue
                zc = fz + it.get('height', 1.55)
                o = lib.place(name, (px, py, zc - h / 2), rot, room['name'])
                return o, fp
        return None
    # wall / corner / beside
    best = None
    walls = walls_of(inner)
    rng.shuffle(walls)
    for wall_name, _, (a, b), fn in walls:
        rot = fix_wall_rot(wall_name)
        if it.get('wall') and wall_name not in it['wall']:
            continue
        L = b - a
        if w + 0.1 > L:
            continue
        for s in np.arange(a + w / 2 + margin, b - w / 2 - margin + 1e-6, 0.1):
            # tall items must not cover windows / doors on this wall
            blocked = False
            for op in openings:
                if op['wall'] != wall_name:
                    continue
                if s + w / 2 > op['s0'] - 0.05 and s - w / 2 < op['s1'] + 0.05:
                    if op['kind'] != 'window' or (fz + h) > op['z0'] + 0.15:   # low furniture may sit under a sill
                        blocked = True; break
            if blocked:
                continue
            px, py = fn(s, d + 2 * margin)
            fp = footprint(px, py, w + 2 * margin, d + 2 * margin, rot)
            if not g.free(fp):
                continue
            pref = it.get('prefer', 'any')
            if pref == 'center':
                score = -abs(s - (a + b) / 2)
            elif pref == 'corner':
                score = -min(s - a, b - s)
            elif pref == 'beside' and placed:
                ref = [p for p in placed if p['fp'] and p['item']['prop'] == it.get('beside')]
                if not ref:
                    score = -abs(s - (a + b) / 2)
                else:
                    rf = ref[-1]['fp']
                    score = -math.hypot(px - (rf[0] + rf[2]) / 2, py - (rf[1] + rf[3]) / 2)
            else:
                score = rng.random()
            if best is None or score > best[0]:
                best = (score, px, py, rot, fp)
    if best is None:
        return None
    _, px, py, rot, fp = best
    o = lib.place(name, (px, py, fz), rot, room['name'])
    g.mark(fp)
    return o, fp


def overlap(a, b, pad=0.0):
    return a[0] < b[2] + pad and a[2] > b[0] - pad and a[1] < b[3] + pad and a[3] > b[1] - pad
