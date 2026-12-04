"""House Opener: shared helpers that run inside Blender (bpy, bmesh, mathutils, numpy).

Conventions (everything in Blender space, metres, Z up):
  * The house is re-centred on import: footprint centre at x=y=0, lowest point at z=0.  The applied
    translation is reported as `pivot_offset` so a game can line the output up with the original prefab.
  * Plan grids are numpy arrays indexed [ix, iy] with cell size `cell` and origin `(x0, y0)`.
  * Generated objects carry custom properties: ho_role ('shell', 'glass', 'interior', 'prop', 'collider',
    'socket', 'cutter', 'stair'), ho_room, ho_storey.
"""
import bpy, bmesh, os, re, json, math, hashlib, time
from collections import deque
from mathutils import Vector, Matrix
import numpy as np

# ----------------------------------------------------------------------------------------------- scene

def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.unit_settings.system = 'METRIC'
    s.unit_settings.scale_length = 1.0
    return s


def import_model(path):
    """Import FBX/GLB/GLTF/OBJ/BLEND; returns the list of new objects (transforms applied)."""
    before = set(bpy.data.objects)
    ext = os.path.splitext(path)[1].lower()
    if ext == '.fbx':
        bpy.ops.import_scene.fbx(filepath=path, use_custom_normals=True)
    elif ext in ('.glb', '.gltf'):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == '.obj':
        bpy.ops.wm.obj_import(filepath=path)
    elif ext == '.blend':
        with bpy.data.libraries.load(path) as (src, dst):
            dst.objects = list(src.objects)
        for o in dst.objects:
            if o is not None:
                bpy.context.scene.collection.objects.link(o)
    else:
        raise ValueError('unsupported model type ' + ext)
    new = [o for o in bpy.data.objects if o not in before]
    apply_transforms(new)
    return new


def apply_transforms(objs):
    """Bake parent + object transforms into mesh data so every mesh lives in world metres."""
    bpy.context.view_layer.update()
    mws = {o.name: o.matrix_world.copy() for o in objs}
    fix_children_axes(objs, mws)
    for o in objs:
        if o.type == 'MESH':
            if o.data.users > 1:
                o.data = o.data.copy()
            o.data.transform(mws[o.name])
    for o in objs:
        if o.type == 'MESH':
            o.parent = None
            o.matrix_world = Matrix.Identity(4)
    for o in [o for o in objs if o.type != 'MESH']:
        bpy.data.objects.remove(o, do_unlink=True)
    for o in objs:
        try:
            if o.type == 'MESH':
                o.data.update()
        except ReferenceError:
            pass


def _wbbox(o, m):
    pts = [m @ v.co for v in o.data.vertices] if o.type == 'MESH' and len(o.data.vertices) else [m.translation]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return lo, hi


def _box_dist(lo, hi, p):
    return Vector((max(lo.x - p.x, 0, p.x - hi.x), max(lo.y - p.y, 0, p.y - hi.y), max(lo.z - p.z, 0, p.z - hi.z))).length


def fix_children_axes(objs, mws):
    """3ds Max FBX files (PreRotation -90 + Lcl Rotation +90 on the root, GeometricRotation on every node) import
    with child nodes still in the Y-up frame: drawers/doors/curtain fabric end up lying behind the prop.
    For each child of a mesh root, try the 90-degree frame fix about the root and keep it when the child lands
    nearer the root's bounds (the parts of a prop sit on or in the prop)."""
    from mathutils import Matrix as Mx
    rx = [Mx.Rotation(math.radians(90), 4, 'X'), Mx.Rotation(math.radians(-90), 4, 'X')]
    for o in objs:
        if o.type != 'MESH' or o.parent is None or o.parent.type != 'MESH' or o.parent not in objs:
            continue
        root = o.parent
        while root.parent is not None and root.parent in objs:
            root = root.parent
        R = mws[root.name]
        rlo, rhi = _wbbox(root, R)
        lo, hi = _wbbox(o, mws[o.name])
        best = (_box_dist(rlo, rhi, (lo + hi) / 2), None)
        for r in rx:
            cand = R @ r @ R.inverted() @ mws[o.name]
            clo, chi = _wbbox(o, cand)
            d = _box_dist(rlo, rhi, (clo + chi) / 2)
            if d < best[0] - 0.02:
                best = (d, cand)
        if best[1] is not None:
            mws[o.name] = best[1]


def mesh_objects(role=None):
    out = []
    for o in bpy.data.objects:
        if o.type != 'MESH':
            continue
        if role is None or o.get('ho_role') == role or (isinstance(role, (list, tuple, set)) and o.get('ho_role') in role):
            out.append(o)
    return out


def tris_of(o):
    return sum(len(p.vertices) - 2 for p in o.data.polygons)


def world_bbox(objs):
    lo = Vector((1e9, 1e9, 1e9)); hi = Vector((-1e9, -1e9, -1e9))
    for o in objs:
        for v in o.data.vertices:
            p = o.matrix_world @ v.co
            lo = Vector((min(lo.x, p.x), min(lo.y, p.y), min(lo.z, p.z)))
            hi = Vector((max(hi.x, p.x), max(hi.y, p.y), max(hi.z, p.z)))
    return lo, hi


def translate_all(objs, d):
    for o in objs:
        if o.type == 'MESH':
            o.data.transform(Matrix.Translation(d))
            o.data.update()


def link(o, coll_name=None):
    sc = bpy.context.scene
    if coll_name:
        coll = bpy.data.collections.get(coll_name)
        if coll is None:
            coll = bpy.data.collections.new(coll_name)
            sc.collection.children.link(coll)
        coll.objects.link(o)
    else:
        sc.collection.objects.link(o)
    return o

# ------------------------------------------------------------------------------------------ materials

def get_mat(name, color=(0.6, 0.6, 0.6, 1.0)):
    m = bpy.data.materials.get(name)
    if m is None:
        m = bpy.data.materials.new(name)
        m.diffuse_color = color
        m.use_nodes = True
        bsdf = m.node_tree.nodes.get('Principled BSDF')
        if bsdf:
            bsdf.inputs['Base Color'].default_value = color
        m['ho_placeholder_color'] = list(color)
    return m


class UnityMaterials:
    """Resolve material names to the textures of Unity `.mat` files under one or more asset roots.

    Only used for the eyes renders (the exported FBX keeps material NAMES so Unity remaps them to the pack's
    own materials).  Index is cached in ~/.cache/house_opener.
    """
    TEX_KEYS = ('_BaseMap', '_MainTex', '_BaseColorMap')

    def __init__(self, roots):
        self.roots = [r for r in roots if r and os.path.isdir(r)]
        self.guid = {}
        self.mats = {}
        self._load()

    def _load(self):
        key = hashlib.sha1('|'.join(sorted(self.roots)).encode()).hexdigest()[:16]
        cache_dir = os.path.expanduser('~/.cache/house_opener'); os.makedirs(cache_dir, exist_ok=True)
        cache = os.path.join(cache_dir, 'guid_%s.json' % key)
        if os.path.exists(cache) and time.time() - os.path.getmtime(cache) < 7 * 86400:
            d = json.load(open(cache)); self.guid = d['guid']; self.mats = d['mats']; return
        for root in self.roots:
            for dp, dns, fns in os.walk(root):
                for fn in fns:
                    if not fn.endswith('.meta'):
                        continue
                    p = os.path.join(dp, fn)
                    try:
                        with open(p, 'r', errors='ignore') as f:
                            for _ in range(4):
                                line = f.readline()
                                if line.startswith('guid:'):
                                    self.guid[line.split()[1]] = p[:-5]
                                    break
                    except OSError:
                        pass
                    if fn.endswith('.mat.meta'):
                        stem = fn[:-9]
                        cur = self.mats.get(stem)
                        if cur is None or self._rank(p[:-5]) < self._rank(cur):
                            self.mats[stem] = p[:-5]
        json.dump({'guid': self.guid, 'mats': self.mats}, open(cache, 'w'))

    @staticmethod
    def _rank(path):
        low = path.lower()
        return (('hdrp' in low) * 2 + ('built' in low) * 2 + ('urp' in low) * 1, len(path))

    def has(self, name):
        return name in self.mats

    def parse(self, name):
        p = self.mats.get(name)
        if not p:
            return None
        txt = open(p, errors='ignore').read()
        info = {'path': p, 'tex': None, 'scale': (1.0, 1.0), 'normal': None, 'color': (1, 1, 1, 1),
                'transparent': False, 'cutout': False, 'emission': None, 'emission_tex': None, 'smooth': 0.3}
        for k in self.TEX_KEYS:
            m = re.search(r'- %s:\s*\n\s*m_Texture: \{fileID: \d+, guid: ([0-9a-f]+).*?\n\s*m_Scale: \{x: ([-\d.e]+), y: ([-\d.e]+)\}' % k, txt)
            if m and m.group(1) in self.guid:
                info['tex'] = self.guid[m.group(1)]; info['scale'] = (float(m.group(2)), float(m.group(3)))
                break
        m = re.search(r'- _BumpMap:\s*\n\s*m_Texture: \{fileID: \d+, guid: ([0-9a-f]+)', txt)
        if m and m.group(1) in self.guid:
            info['normal'] = self.guid[m.group(1)]
        m = re.search(r'- _EmissionMap:\s*\n\s*m_Texture: \{fileID: \d+, guid: ([0-9a-f]+)', txt)
        if m and m.group(1) in self.guid:
            info['emission_tex'] = self.guid[m.group(1)]
        for k in ('_BaseColor', '_Color'):
            m = re.search(r'- %s: \{r: ([-\d.e]+), g: ([-\d.e]+), b: ([-\d.e]+), a: ([-\d.e]+)\}' % k, txt)
            if m:
                info['color'] = tuple(float(x) for x in m.groups()); break
        m = re.search(r'- _EmissionColor: \{r: ([-\d.e]+), g: ([-\d.e]+), b: ([-\d.e]+)', txt)
        if m:
            e = tuple(float(x) for x in m.groups())
            if max(e) > 0.01 and '_EMISSION' in txt:
                info['emission'] = e
        if re.search(r'- _Surface: 1\b', txt):
            info['transparent'] = True
        if re.search(r'- _AlphaClip: 1\b', txt):
            info['cutout'] = True
        m = re.search(r'- _Smoothness: ([-\d.e]+)', txt)
        if m:
            info['smooth'] = float(m.group(1))
        return info


def _img(path):
    if not path or not os.path.exists(path):
        return None
    try:
        return bpy.data.images.load(path, check_existing=True)
    except Exception:
        return None


def build_render_material(mat, info, with_normal=True):
    """Rebuild `mat` node tree from a parsed Unity material (render only)."""
    mat.use_nodes = True
    nt = mat.node_tree; nt.nodes.clear()
    out = nt.nodes.new('ShaderNodeOutputMaterial')
    bsdf = nt.nodes.new('ShaderNodeBsdfPrincipled')
    nt.links.new(bsdf.outputs['BSDF'], out.inputs['Surface'])
    col = info['color']
    bsdf.inputs['Base Color'].default_value = (col[0], col[1], col[2], 1)
    bsdf.inputs['Roughness'].default_value = max(0.5, 1.0 - info['smooth'])   # URP smoothness reads glossier in EEVEE
    uv = nt.nodes.new('ShaderNodeUVMap'); uv.uv_map = ''
    mp = nt.nodes.new('ShaderNodeMapping')
    mp.inputs['Scale'].default_value = (info['scale'][0], info['scale'][1], 1)
    nt.links.new(uv.outputs['UV'], mp.inputs['Vector'])
    img = _img(info['tex'])
    alpha_src = None
    if img:
        tex = nt.nodes.new('ShaderNodeTexImage'); tex.image = img
        nt.links.new(mp.outputs['Vector'], tex.inputs['Vector'])
        if col[:3] != (1, 1, 1):
            mix = nt.nodes.new('ShaderNodeMix'); mix.data_type = 'RGBA'; mix.blend_type = 'MULTIPLY'
            mix.inputs['Factor'].default_value = 1.0
            nt.links.new(tex.outputs['Color'], mix.inputs['A'])
            mix.inputs['B'].default_value = (col[0], col[1], col[2], 1)
            nt.links.new(mix.outputs['Result'], bsdf.inputs['Base Color'])
        else:
            nt.links.new(tex.outputs['Color'], bsdf.inputs['Base Color'])
        alpha_src = tex.outputs['Alpha']
    if with_normal and info.get('normal'):
        nimg = _img(info['normal'])
        if nimg:
            nimg.colorspace_settings.name = 'Non-Color'
            nt_ = nt.nodes.new('ShaderNodeTexImage'); nt_.image = nimg
            nt.links.new(mp.outputs['Vector'], nt_.inputs['Vector'])
            nm = nt.nodes.new('ShaderNodeNormalMap'); nm.inputs['Strength'].default_value = 0.6
            nt.links.new(nt_.outputs['Color'], nm.inputs['Color'])
            nt.links.new(nm.outputs['Normal'], bsdf.inputs['Normal'])
    if info.get('emission'):
        e = info['emission']
        bsdf.inputs['Emission Color'].default_value = (e[0], e[1], e[2], 1)
        bsdf.inputs['Emission Strength'].default_value = 1.0
        eimg = _img(info.get('emission_tex'))
        if eimg:
            et = nt.nodes.new('ShaderNodeTexImage'); et.image = eimg
            nt.links.new(mp.outputs['Vector'], et.inputs['Vector'])
            nt.links.new(et.outputs['Color'], bsdf.inputs['Emission Color'])
    if info['transparent'] or 'glass' in mat.name.lower():
        bsdf.inputs['Alpha'].default_value = min(col[3], 0.35)
        bsdf.inputs['Roughness'].default_value = 0.05
        try:
            mat.surface_render_method = 'BLENDED'
        except Exception:
            pass
    elif info['cutout'] and alpha_src is not None:
        nt.links.new(alpha_src, bsdf.inputs['Alpha'])
        try:
            mat.surface_render_method = 'DITHERED'
        except Exception:
            pass
    return mat


def dress_materials_for_render(roots, wear=None):
    """Swap every material in the file for a textured render material where a Unity .mat is found."""
    um = UnityMaterials(roots)
    found, missing = [], []
    for mat in bpy.data.materials:
        name = mat.get('ho_unity_name', mat.name)
        cand = [name]
        if wear:
            base = re.sub(r'_(clean|worn)$', '', name)
            cand = [base + '_' + wear, name, base]
        info = None
        for c in cand:
            info = um.parse(c)
            if info:
                break
        if info:
            build_render_material(mat, info); found.append(name)
        else:
            missing.append(name)
            if mat.use_nodes and mat.node_tree.nodes.get('Principled BSDF') is None and 'ho_placeholder_color' in mat:
                pass
    return {'textured': len(found), 'untextured': sorted(missing)}

# ------------------------------------------------------------------------------------- mesh building

def box_mesh(name, lo, hi, mat=None, role='interior', coll='HO_INTERIOR', uv_scale=1.0):
    """Closed, outward-facing axis-aligned box with world-scaled box UVs (1 UV unit = 1/uv_scale m)."""
    lo = Vector(lo); hi = Vector(hi)
    bm = bmesh.new()
    vs = [bm.verts.new((x, y, z)) for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, hi.z)]
    idx = lambda i, j, k: vs[i * 4 + j * 2 + k]
    faces = [
        (idx(0, 0, 0), idx(0, 0, 1), idx(0, 1, 1), idx(0, 1, 0)),  # -x
        (idx(1, 0, 0), idx(1, 1, 0), idx(1, 1, 1), idx(1, 0, 1)),  # +x
        (idx(0, 0, 0), idx(1, 0, 0), idx(1, 0, 1), idx(0, 0, 1)),  # -y
        (idx(0, 1, 0), idx(0, 1, 1), idx(1, 1, 1), idx(1, 1, 0)),  # +y
        (idx(0, 0, 0), idx(0, 1, 0), idx(1, 1, 0), idx(1, 0, 0)),  # -z
        (idx(0, 0, 1), idx(1, 0, 1), idx(1, 1, 1), idx(0, 1, 1)),  # +z
    ]
    for f in faces:
        bm.faces.new(f)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me); bm.free()
    box_uv(me, uv_scale)
    o = bpy.data.objects.new(name, me)
    if mat is not None:
        me.materials.append(mat)
    o['ho_role'] = role
    link(o, coll)
    return o


def box_uv(me, scale=1.0, name='UVMap'):
    """World-space box projection, 1 UV unit per `1/scale` metres."""
    uvl = me.uv_layers.get(name) or me.uv_layers.new(name=name)
    for p in me.polygons:
        n = p.normal
        ax = max(range(3), key=lambda i: abs(n[i]))
        for li in p.loop_indices:
            co = me.vertices[me.loops[li].vertex_index].co
            if ax == 0:
                u, v = co.y, co.z
            elif ax == 1:
                u, v = co.x, co.z
            else:
                u, v = co.x, co.y
            uvl.data[li].uv = (u * scale, v * scale)


def join(objs, name):
    objs = [o for o in objs if o is not None]
    if not objs:
        return None
    if len(objs) == 1:
        objs[0].name = name; return objs[0]
    bpy.ops.object.select_all(action='DESELECT')
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    bpy.ops.object.join()
    o = bpy.context.view_layer.objects.active
    o.name = name
    return o


def wall_with_openings(name, p0, p1, z0, z1, thick, openings, mat, inward=None, coll='HO_INTERIOR', role='interior'):
    """Straight wall from p0 to p1 (2D, axis-aligned), height z0..z1, thickness `thick` centred on the line
    (or offset to the `inward` side when given: +1/-1 along the wall normal).  `openings` is a list of
    (s0, s1, oz0, oz1) in metres along the wall from p0.  Built as closed boxes around the holes."""
    p0 = Vector((p0[0], p0[1])); p1 = Vector((p1[0], p1[1]))
    L = (p1 - p0).length
    d = (p1 - p0) / L
    nrm = Vector((-d.y, d.x))
    if inward is None:
        o0, o1 = -thick / 2, thick / 2
    else:
        o0, o1 = (0, thick) if inward > 0 else (-thick, 0)
    ops = [(max(0, a), min(L, b), max(z0, oz0), min(z1, oz1)) for a, b, oz0, oz1 in openings
           if b > 0 and a < L and oz1 > z0 and oz0 < z1 and b - a > 1e-4]
    # grid decomposition: robust to overlapping/adjacent openings
    xs = sorted(set([0.0, L] + [v for a, b, _, _ in ops for v in (a, b)]))
    zs = sorted(set([z0, z1] + [v for _, _, a, b in ops for v in (a, b)]))
    cols = []
    for i in range(len(xs) - 1):
        xa, xb = xs[i], xs[i + 1]
        if xb - xa < 1e-4:
            continue
        xm = (xa + xb) / 2
        solid = []
        for k in range(len(zs) - 1):
            za, zb = zs[k], zs[k + 1]
            if zb - za < 1e-4:
                continue
            zm = (za + zb) / 2
            hole = any(a <= xm <= b and oa <= zm <= ob for a, b, oa, ob in ops)
            if hole:
                continue
            if solid and abs(solid[-1][1] - za) < 1e-6:
                solid[-1] = (solid[-1][0], zb)
            else:
                solid.append((za, zb))
        if cols and cols[-1][2] == solid and abs(cols[-1][1] - xa) < 1e-6:
            cols[-1] = (cols[-1][0], xb, solid)
        else:
            cols.append((xa, xb, solid))
    pieces = [(xa, xb, za, zb) for xa, xb, solid in cols for za, zb in solid]
    objs = []
    for i, (a, b, za, zb) in enumerate(pieces):
        c0 = p0 + d * a + nrm * o0
        c1 = p0 + d * b + nrm * o1
        lo = (min(c0.x, c1.x), min(c0.y, c1.y), za)
        hi = (max(c0.x, c1.x), max(c0.y, c1.y), zb)
        objs.append(box_mesh('%s_%d' % (name, i), lo, hi, mat, role=role, coll=coll))
    return join(objs, name)


def weld(o, dist=0.0005):
    bm = bmesh.new(); bm.from_mesh(o.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=dist)
    bm.to_mesh(o.data); bm.free(); o.data.update()


def empty(name, loc, rot_z=0.0, size=0.3, coll='HO_SOCKETS', props=None):
    e = bpy.data.objects.new(name, None)
    e.empty_display_type = 'ARROWS'; e.empty_display_size = size
    e.location = Vector(loc); e.rotation_euler = (0, 0, rot_z)
    e['ho_role'] = 'socket'
    for k, v in (props or {}).items():
        e[k] = v
    link(e, coll)
    return e

# ------------------------------------------------------------------------------------------ plan grid

class Grid:
    def __init__(self, lo, hi, cell=0.05, pad=1.0):
        self.cell = cell
        self.x0 = lo[0] - pad; self.y0 = lo[1] - pad
        self.nx = int(math.ceil((hi[0] - lo[0] + 2 * pad) / cell)) + 1
        self.ny = int(math.ceil((hi[1] - lo[1] + 2 * pad) / cell)) + 1

    def zeros(self, dtype=bool):
        return np.zeros((self.nx, self.ny), dtype=dtype)

    def ij(self, x, y):
        return int(round((x - self.x0) / self.cell)), int(round((y - self.y0) / self.cell))

    def xy(self, i, j):
        return self.x0 + i * self.cell, self.y0 + j * self.cell

    def rect_slices(self, x0, y0, x1, y1):
        i0, j0 = self.ij(min(x0, x1), min(y0, y1)); i1, j1 = self.ij(max(x0, x1), max(y0, y1))
        return slice(max(0, i0), min(self.nx, i1 + 1)), slice(max(0, j0), min(self.ny, j1 + 1))

    def raster_segment(self, mask, a, b):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        n = max(1, int(L / (self.cell * 0.5)))
        for k in range(n + 1):
            t = k / n
            i, j = self.ij(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            if 0 <= i < self.nx and 0 <= j < self.ny:
                mask[i, j] = True


def slice_segments(objs, z, skip=None):
    """Intersect every face of `objs` with the plane Z=z; returns 2D segments [(a, b, obj_name)]."""
    segs = []
    for o in objs:
        if skip and skip(o):
            continue
        me = o.data
        mw = o.matrix_world
        co = [mw @ v.co for v in me.vertices]
        for p in me.polygons:
            vs = [co[i] for i in p.vertices]
            pts = []
            n = len(vs)
            for k in range(n):
                a = vs[k]; b = vs[(k + 1) % n]
                if (a.z - z) * (b.z - z) < 0:
                    t = (z - a.z) / (b.z - a.z)
                    pts.append((a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t))
                elif abs(a.z - z) < 1e-6:
                    pts.append((a.x, a.y))
            if len(pts) >= 2:
                segs.append((pts[0], pts[-1], o.name))
    return segs


def dilate(mask, r_cells):
    """Square dilation (fast, numpy only)."""
    if r_cells <= 0:
        return mask.copy()
    out = mask.copy()
    for _ in range(r_cells):
        m = out
        n = m.copy()
        n[1:, :] |= m[:-1, :]; n[:-1, :] |= m[1:, :]
        n[:, 1:] |= m[:, :-1]; n[:, :-1] |= m[:, 1:]
        out = n
    return out


def disk_dilate(mask, r_cells):
    """Round dilation by r_cells (for capsule radius clearance)."""
    if r_cells <= 0:
        return mask.copy()
    out = mask.copy()
    nx, ny = mask.shape
    for di in range(-r_cells, r_cells + 1):
        for dj in range(-r_cells, r_cells + 1):
            if di * di + dj * dj > r_cells * r_cells:
                continue
            src = mask[max(0, -di):nx - max(0, di), max(0, -dj):ny - max(0, dj)]
            out[max(0, di):nx - max(0, -di), max(0, dj):ny - max(0, -dj)] |= src
    return out


def flood(free, seeds):
    """4-connected flood fill over `free` from seed cells; returns reached mask."""
    nx, ny = free.shape
    seen = np.zeros_like(free, dtype=bool)
    dq = deque()
    for i, j in seeds:
        if 0 <= i < nx and 0 <= j < ny and free[i, j] and not seen[i, j]:
            seen[i, j] = True; dq.append((i, j))
    while dq:
        i, j = dq.popleft()
        for a, b in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
            if 0 <= a < nx and 0 <= b < ny and free[a, b] and not seen[a, b]:
                seen[a, b] = True; dq.append((a, b))
    return seen


def border_seeds(shape):
    nx, ny = shape
    return [(i, 0) for i in range(nx)] + [(i, ny - 1) for i in range(nx)] + \
           [(0, j) for j in range(ny)] + [(nx - 1, j) for j in range(ny)]


def save_json(path, d):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'w') as f:
        json.dump(d, f, indent=1, default=lambda x: list(x) if hasattr(x, '__iter__') else str(x))
