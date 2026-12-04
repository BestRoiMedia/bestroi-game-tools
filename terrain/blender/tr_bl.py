"""terrain Blender worker: blender -b --factory-startup -noaudio -P tr_bl.py -- JOB.json
cmds: mesh (terrain mesh + LODs + water, GLB/FBX export, renders), scatter (proxy/real props render, optional
problem markers), extract (any .blend/.glb/.fbx scene -> objects + ground raycast grid for placecheck),
overlay (re-open a scene and render problem markers), selftest_scene (build a planted-defect scene).
Writes {"error": ...} or the result to job["result"]. Never saves over a source file.
Blender coords: (x, y, z) = Unity (x, z, y)."""
import bpy, bmesh, sys, os, json, math, traceback, random
import numpy as np
from mathutils import Vector, Matrix, Quaternion
from mathutils.bvhtree import BVHTree

CODE_COL = {'FLOATING': (0.1, 0.6, 1.0), 'BURIED': (0.6, 0.3, 0.1), 'INTERPENETRATING': (1.0, 0.1, 0.1),
            'ON_STEEP_SLOPE': (1.0, 0.6, 0.0), 'BLOCKS_PATH': (1.0, 0.0, 1.0), 'SCALE_OUTLIER': (1.0, 1.0, 0.1)}


# ------------------------------------------------------------------------------------------------ scene utils
def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def mat(name, color, rough=0.85, spec=0.2, emit=0.0, alpha=1.0, metallic=0.0):
    m = bpy.data.materials.get(name)
    if m:
        return m
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes['Principled BSDF']
    b.inputs['Base Color'].default_value = (*color, 1); b.inputs['Roughness'].default_value = rough
    b.inputs['Metallic'].default_value = metallic
    try:
        b.inputs['Specular IOR Level'].default_value = spec
    except Exception:
        pass
    if emit:
        b.inputs['Emission Color'].default_value = (*color, 1); b.inputs['Emission Strength'].default_value = emit
    if alpha < 1:
        b.inputs['Alpha'].default_value = alpha
    return m


def varied_mat(name, colors, rough=0.9):
    """Per-object colour variation through Object Info > Random (one material, many instances)."""
    m = bpy.data.materials.get(name)
    if m:
        return m
    m = bpy.data.materials.new(name); m.use_nodes = True
    nt = m.node_tree; b = nt.nodes['Principled BSDF']; b.inputs['Roughness'].default_value = rough
    try:
        b.inputs['Specular IOR Level'].default_value = 0.15
    except Exception:
        pass
    oi = nt.nodes.new('ShaderNodeObjectInfo'); cr = nt.nodes.new('ShaderNodeValToRGB')
    el = cr.color_ramp.elements
    el[0].color = (*colors[0], 1); el[1].color = (*colors[-1], 1)
    for i, c in enumerate(colors[1:-1]):
        e = el.new((i + 1) / (len(colors) - 1)); e.color = (*c, 1)
    cr.color_ramp.interpolation = 'LINEAR'
    nt.links.new(oi.outputs['Random'], cr.inputs['Fac']); nt.links.new(cr.outputs['Color'], b.inputs['Base Color'])
    return m


def link(o, coll=None):
    (coll or bpy.context.scene.collection).objects.link(o)
    return o


def mesh_from_grid(name, Z, step, cell, uv=True, mask=None):
    """Grid mesh from heights Z[row=y, col=x] (Blender x = col*cell, y = row*cell). mask: keep quads where True."""
    Zs = Z[::step, ::step]; n_r, n_c = Zs.shape; c = cell * step
    xs = np.arange(n_c) * c; ys = np.arange(n_r) * c
    X, Y = np.meshgrid(xs, ys)
    co = np.stack([X.ravel(), Y.ravel(), Zs.ravel()], 1).astype(np.float32)
    vid = np.arange(n_r * n_c).reshape(n_r, n_c)
    a = vid[:-1, :-1].ravel(); b = vid[:-1, 1:].ravel(); cc = vid[1:, 1:].ravel(); d = vid[1:, :-1].ravel()
    if mask is not None:
        mk = mask[::step, ::step]
        q = (mk[:-1, :-1] | mk[:-1, 1:] | mk[1:, 1:] | mk[1:, :-1]).ravel()
        a, b, cc, d = a[q], b[q], cc[q], d[q]
    quads = np.stack([a, b, cc, d], 1)
    used = np.unique(quads)
    remap = np.full(co.shape[0], -1, np.int64); remap[used] = np.arange(used.size)
    co = co[used]; quads = remap[quads]
    me = bpy.data.meshes.new(name)
    me.vertices.add(co.shape[0]); me.vertices.foreach_set('co', co.ravel())
    nq = quads.shape[0]
    me.loops.add(nq * 4); me.loops.foreach_set('vertex_index', quads.ravel().astype(np.int32))
    me.polygons.add(nq); me.polygons.foreach_set('loop_start', (np.arange(nq) * 4).astype(np.int32))
    me.update(calc_edges=True)
    if uv:
        world = (Z.shape[1] - 1) * cell
        ul = me.uv_layers.new(name='UVMap')
        lv = quads.ravel()
        uvs = np.stack([co[lv, 0] / world, co[lv, 1] / world], 1).astype(np.float32)
        ul.data.foreach_set('uv', uvs.ravel())
    for p in me.polygons:
        p.use_smooth = True
    o = bpy.data.objects.new(name, me)
    return o


def terrain_material(tdir, meta):
    m = bpy.data.materials.new('TERRAIN_mat'); m.use_nodes = True
    nt = m.node_tree; b = nt.nodes['Principled BSDF']
    b.inputs['Roughness'].default_value = 0.95
    try:
        b.inputs['Specular IOR Level'].default_value = 0.1
    except Exception:
        pass
    tex = nt.nodes.new('ShaderNodeTexImage'); tex.image = bpy.data.images.load(os.path.join(tdir, meta['files']['albedo']))
    tex.interpolation = 'Cubic'
    # micro detail so close-ups don't look like a smeared photo
    nz = nt.nodes.new('ShaderNodeTexNoise'); nz.inputs['Scale'].default_value = 900.0
    try:
        nz.inputs['Detail'].default_value = 6.0
    except Exception:
        pass
    mix = nt.nodes.new('ShaderNodeMix'); mix.data_type = 'RGBA'; mix.blend_type = 'MULTIPLY'
    mix.inputs['Factor'].default_value = 0.35
    nt.links.new(tex.outputs['Color'], mix.inputs['A']); nt.links.new(nz.outputs['Color'], mix.inputs['B'])
    nt.links.new(mix.outputs['Result'], b.inputs['Base Color'])
    return m


def setup_render(res=1280, aspect=0.5625, samples=32):
    s = bpy.context.scene
    s.render.engine = 'BLENDER_EEVEE'
    s.render.resolution_x = res; s.render.resolution_y = int(res * aspect)
    try:
        s.eevee.taa_render_samples = samples; s.eevee.use_shadows = True
    except Exception:
        pass
    s.view_settings.view_transform = 'AgX'
    looks = [i.identifier for i in s.view_settings.bl_rna.properties['look'].enum_items]
    for lk in ('AgX - Punchy', 'AgX - Medium High Contrast'):
        if lk in looks:
            s.view_settings.look = lk; break
    w = bpy.data.worlds.new('tr_world'); s.world = w; w.use_nodes = True
    bg = w.node_tree.nodes['Background']
    sky = None
    try:
        sky = w.node_tree.nodes.new('ShaderNodeTexSky')
        for t in ('MULTIPLE_SCATTERING', 'NISHITA', 'HOSEK_WILKIE'):
            try:
                sky.sky_type = t; break
            except Exception:
                continue
        try:
            sky.sun_elevation = math.radians(32); sky.sun_rotation = math.radians(200)
        except Exception:
            pass
        w.node_tree.links.new(sky.outputs['Color'], bg.inputs['Color'])
        bg.inputs['Strength'].default_value = 0.14
    except Exception:
        bg.inputs['Color'].default_value = (0.55, 0.65, 0.8, 1); bg.inputs['Strength'].default_value = 0.8
    sun = bpy.data.lights.new('tr_sun', 'SUN'); sun.energy = 4.5; sun.angle = math.radians(2.5); sun.color = (1.0, 0.95, 0.86)
    so = bpy.data.objects.new('tr_sun', sun); so.rotation_euler = (math.radians(55), 0, math.radians(-160)); link(so)
    return s


def camera(eye, target, lens=30, ortho=None, clip=(0.5, 5000)):
    c = bpy.data.objects.get('tr_cam')
    if c is None:
        c = link(bpy.data.objects.new('tr_cam', bpy.data.cameras.new('tr_cam')))
    bpy.context.scene.camera = c
    c.location = Vector(eye)
    c.rotation_euler = (Vector(target) - Vector(eye)).to_track_quat('-Z', 'Y').to_euler()
    c.data.type = 'ORTHO' if ortho else 'PERSP'
    if ortho:
        c.data.ortho_scale = ortho
    c.data.lens = lens; c.data.clip_start, c.data.clip_end = clip
    return c


def snap(path):
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    return path


def label(text, loc, size=2.0, color=(1, 0.9, 0.2), face=None):
    cu = bpy.data.curves.new('lbl', 'FONT'); cu.body = text; cu.size = size; cu.align_x = 'CENTER'
    o = link(bpy.data.objects.new('LBL_' + text, cu)); o.location = loc
    if face is not None:   # billboard toward the camera position
        d = Vector(face) - Vector(loc); d.z = 0
        o.rotation_euler = (math.radians(80), 0, math.atan2(d.y, d.x) - math.pi / 2 + math.pi)
        o.rotation_euler = (math.radians(80), 0, math.atan2(-d.x, d.y) + math.pi)
    cu.materials.append(mat('lbl_%.2f_%.2f_%.2f' % color, color, emit=1.6))
    try:
        o.visible_shadow = False
    except Exception:
        pass
    return o


# ------------------------------------------------------------------------------------------------ cmd: mesh
def load_tdir(tdir):
    meta = json.load(open(os.path.join(tdir, 'terrain.json')))
    H = np.load(os.path.join(tdir, 'height.npy')).astype(np.float64)
    F = np.load(os.path.join(tdir, 'fields.npz'))
    return meta, H, F


def default_view(meta):
    W = meta['world_m']; r = meta.get('spec', {}).get('render', {})
    if r.get('eye'):
        e = r['eye']; t = r.get('target', [W / 2, W / 2, meta['min_m']])
        return (e[0], e[1], e[2]), (t[0], t[1], t[2]), r.get('lens', 30)
    return (W * 0.62, -W * 0.18, meta['max_m'] * 0.9 + W * 0.15), (W * 0.5, W * 0.5, (meta['min_m'] + meta['max_m']) * 0.3), 30


# simple numpy-only helpers (Blender's python has numpy but not scipy)
def grow_levels(L, iters=3):
    for _ in range(iters):
        P = np.pad(L, 1, constant_values=np.nan)
        stack = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                stack.append(P[1 + dy:1 + dy + L.shape[0], 1 + dx:1 + dx + L.shape[1]])
        nb = np.stack(stack)
        mx = np.nanmax(np.where(np.isnan(nb), -1e9, nb), 0)
        L = np.where(np.isnan(L) & (mx > -1e8), mx, L)
    return L


def add_water(meta, H, F):
    cell = meta['cell_m']
    wat = F['water'] > 0.5
    L = grow_levels(np.where(wat, F['water_level'].astype(np.float64), np.nan), 3)
    mk = ~np.isnan(L) & (L > H - 0.02)
    Z = np.where(np.isnan(L), H - 1, L)
    w = link(mesh_from_grid('WATER', Z, 1, cell, uv=False, mask=mk))
    w.data.materials.append(mat('WATER_mat', (0.025, 0.045, 0.04), rough=0.12, spec=0.35))
    w['tr_role'] = 'water'
    return w


# ------------------------------------------------------------------------------------------------ proxies
def bm_to_obj(bm, name):
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    return me


def proxy_mesh(kind, rng):
    """Return a list of (mesh, material) parts, built at the kind's nominal size, origin at base centre, +Z up."""
    p = kind.get('proxy', 'box'); h = float(kind.get('height_m', 1.0)); r = float(kind.get('radius_m', 0.5))
    parts = []
    if p in ('tree_deciduous', 'tree', 'tree_conifer'):
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, segments=8, radius1=max(r, 0.12), radius2=max(r * 0.6, 0.08), depth=h * 0.6,
                              matrix=Matrix.Translation((0, 0, h * 0.3)))
        parts.append((bm_to_obj(bm, kind['name'] + '_trunk'), varied_mat('bark', [(0.07, 0.05, 0.035), (0.13, 0.1, 0.075)])))
        bm = bmesh.new()
        if p == 'tree_conifer':
            for i, (z, rr) in enumerate(((0.25, 0.30), (0.45, 0.24), (0.63, 0.17), (0.8, 0.1))):
                bmesh.ops.create_cone(bm, cap_ends=True, segments=10, radius1=h * rr, radius2=0.0, depth=h * 0.3,
                                      matrix=Matrix.Translation((0, 0, h * (z + 0.12))))
            cm = varied_mat('needles', [(0.025, 0.07, 0.025), (0.04, 0.1, 0.035), (0.03, 0.085, 0.04)])
        else:
            cr = h * kind.get('canopy_frac', 0.24)
            for i in range(6):
                a = i * 2.4; rad = cr * (0.55 if i else 0.0)
                c = Vector((math.cos(a) * rad, math.sin(a) * rad, h * (0.62 + 0.12 * ((i * 37) % 3) / 2)))
                m = Matrix.Translation(c) @ Matrix.Diagonal((1, 1, 0.85, 1))
                bmesh.ops.create_icosphere(bm, subdivisions=2, radius=cr * (1.0 if i == 0 else 0.75), matrix=m)
            for v in bm.verts:
                v.co += v.normal * (rng.random() - 0.5) * cr * 0.25
            cm = varied_mat('leaves_' + kind['name'], [tuple(c) for c in kind.get('colors', [(0.10, 0.20, 0.05), (0.18, 0.27, 0.07), (0.25, 0.30, 0.08)])])
        parts.append((bm_to_obj(bm, kind['name'] + '_canopy'), cm))
    elif p == 'bush':
        bm = bmesh.new()
        for i in range(3):
            a = i * 2.1
            m = Matrix.Translation((math.cos(a) * r * 0.4, math.sin(a) * r * 0.4, h * 0.45)) @ Matrix.Diagonal((1, 1, h / (r * 1.6 + 1e-6) * 0.8, 1))
            bmesh.ops.create_icosphere(bm, subdivisions=2, radius=r * 0.75, matrix=m)
        for v in bm.verts:
            v.co += v.normal * (rng.random() - 0.5) * r * 0.2
        parts.append((bm_to_obj(bm, kind['name']), varied_mat('bush_' + kind['name'], [tuple(c) for c in kind.get('colors', [(0.06, 0.14, 0.05), (0.12, 0.2, 0.07)])])))
    elif p == 'rock':
        bm = bmesh.new()
        bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0)
        for v in bm.verts:
            v.co *= 0.75 + 0.5 * rng.random()
        for v in bm.verts:
            v.co = Vector((v.co.x * r, v.co.y * r * 0.85, (v.co.z * 0.5 + 0.35) * h))
        parts.append((bm_to_obj(bm, kind['name']), varied_mat('rock_' + kind['name'], [tuple(c) for c in kind.get('colors', [(0.24, 0.23, 0.21), (0.36, 0.35, 0.32), (0.28, 0.27, 0.22)])], rough=0.8)))
    elif p == 'house':
        w, d = kind.get('size_m', [10, 8]); wh = h * 0.6
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0, 0, wh / 2)) @ Matrix.Diagonal((w, d, wh, 1)))
        parts.append((bm_to_obj(bm, kind['name'] + '_walls'), varied_mat('walls', [(0.55, 0.52, 0.45), (0.42, 0.36, 0.28), (0.6, 0.6, 0.58)])))
        bm = bmesh.new()
        vs = [bm.verts.new(v) for v in ((-w / 2 - 0.4, -d / 2 - 0.4, wh), (w / 2 + 0.4, -d / 2 - 0.4, wh), (w / 2 + 0.4, 0, h),
                                         (-w / 2 - 0.4, 0, h), (-w / 2 - 0.4, d / 2 + 0.4, wh), (w / 2 + 0.4, d / 2 + 0.4, wh))]
        for f in ((0, 1, 2, 3), (3, 2, 5, 4), (0, 3, 4), (1, 5, 2), (0, 4, 5, 1)):
            bm.faces.new([vs[i] for i in f])
        parts.append((bm_to_obj(bm, kind['name'] + '_roof'), varied_mat('roof', [(0.18, 0.08, 0.06), (0.25, 0.25, 0.27), (0.35, 0.2, 0.1)])))
    elif p in ('log', 'stump'):
        bm = bmesh.new()
        if p == 'log':
            bmesh.ops.create_cone(bm, cap_ends=True, segments=8, radius1=r, radius2=r * 0.85, depth=h,
                                  matrix=Matrix.Translation((0, 0, r)) @ Matrix.Rotation(math.pi / 2, 4, 'Y'))
        else:
            bmesh.ops.create_cone(bm, cap_ends=True, segments=8, radius1=r, radius2=r * 0.9, depth=h, matrix=Matrix.Translation((0, 0, h / 2)))
        parts.append((bm_to_obj(bm, kind['name']), varied_mat('wood', [(0.22, 0.17, 0.12), (0.3, 0.24, 0.17)])))
    else:   # box / cylinder
        bm = bmesh.new()
        if p == 'cylinder':
            bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=r, radius2=r, depth=h, matrix=Matrix.Translation((0, 0, h / 2)))
        else:
            bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0, 0, h / 2)) @ Matrix.Diagonal((2 * r, 2 * r, h, 1)))
        parts.append((bm_to_obj(bm, kind['name']), mat('proxy_' + kind['name'], tuple(kind.get('color', (0.6, 0.6, 0.6))))))
    for me, m in parts:
        me.materials.append(m)
        for pl in me.polygons:
            pl.use_smooth = p not in ('house', 'box')
    return parts


def import_model(path):
    before = set(bpy.data.objects)
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.glb', '.gltf'):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == '.fbx':
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == '.obj':
        bpy.ops.wm.obj_import(filepath=path)
    else:
        raise ValueError('model must be .glb/.gltf/.fbx/.obj: ' + path)
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == 'MESH']
    parts = []
    lo = Vector((1e9, 1e9, 1e9)); hi = -lo
    for o in meshes:
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c); lo = Vector(map(min, lo, w)); hi = Vector(map(max, hi, w))
    base = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))
    for o in meshes:
        me = o.data.copy(); me.transform(Matrix.Translation(-base) @ o.matrix_world)
        parts.append((me, None))
    for o in new:
        bpy.data.objects.remove(o, do_unlink=True)
    return parts


def unity_to_bl_pos(p):
    return Vector((p[0], p[2], p[1]))


def unity_to_bl_quat(q):
    x, y, z, w = q
    return Quaternion((w, -x, -z, -y))


def place_instances(inst_doc, rng, coll):
    kinds = {k['name']: k for k in inst_doc.get('kinds', [])}
    cache = {}
    objs = {}
    for i, it in enumerate(inst_doc['instances']):
        k = kinds.get(it['kind'], {'name': it['kind'], 'proxy': 'box', 'height_m': it.get('height_m', 1), 'radius_m': it.get('radius_m', 0.5)})
        key = it['kind'] + (':%s' % it['size_m'] if it.get('size_m') and not k.get('model') else '')
        if key not in cache:
            if k.get('model') and os.path.exists(k['model']):
                cache[key] = import_model(k['model'])
            else:
                kk = dict(k)
                if it.get('size_m'):
                    kk['size_m'] = it['size_m']
                cache[key] = [proxy_mesh(kk, random.Random(len(cache) * 7 + v)) for v in range(3)]
        variants = cache[key]
        parts = variants[i % len(variants)] if isinstance(variants[0], list) else variants
        sc = it.get('scale', [1, 1, 1]); sc = sc if isinstance(sc, list) else [sc] * 3
        for pi, (me, _) in enumerate(parts):
            o = bpy.data.objects.new('%s_%04d_%d' % (it['kind'], i, pi), me)
            o.location = unity_to_bl_pos(it['position'])
            o.rotation_mode = 'QUATERNION'; o.rotation_quaternion = unity_to_bl_quat(it['rotation'])
            o.scale = (sc[0], sc[2], sc[1])
            o['kind'] = it['kind']; o['instance'] = i
            coll.objects.link(o)
            objs.setdefault(i, []).append(o)
    return objs


def marker(code, center, size, face):
    col = CODE_COL.get(code, (1, 1, 1))
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    me = bm_to_obj(bm, 'MK_' + code)
    o = link(bpy.data.objects.new('MK_' + code, me))
    o.location = center; o.scale = size
    o.display_type = 'WIRE'
    mod = o.modifiers.new('w', 'WIREFRAME'); mod.thickness = max(0.05, min(max(size) * 0.02, min(size) * 0.12))
    me.materials.append(mat('mk_' + code, col, emit=1.6))
    try:
        o.visible_shadow = False
    except Exception:
        pass
    return o


def add_markers(problems, eye, objs_by_name=None):
    for p in problems:
        bb = p.get('bbox')
        if not bb:
            continue
        lo, hi = Vector(bb[0]), Vector(bb[1])
        c = (lo + hi) / 2; s = (hi - lo) + Vector((0.6, 0.6, 0.6))
        marker(p['code'], c, s, eye)
        label(p['code'], (c.x, c.y, hi.z + max(1.5, s.z * 0.25)), size=max(1.2, max(s) * 0.25), color=CODE_COL.get(p['code'], (1, 1, 1)), face=eye)


def cmd_scatter(job):
    reset()
    tdir = job['tdir']; meta, H, F = load_tdir(tdir)
    step = 1 if meta['size'] <= 513 else 2
    t = link(mesh_from_grid('TERRAIN', H, step, meta['cell_m']))
    t.data.materials.append(terrain_material(tdir, meta))
    if 'water' in F.files and F['water'].any():
        add_water(meta, H, F)
    inst = json.load(open(job['instances']))
    coll = bpy.data.collections.new('INSTANCES'); bpy.context.scene.collection.children.link(coll)
    objs = place_instances(inst, random.Random(1), coll)
    rd = job['renders']; os.makedirs(rd, exist_ok=True)
    setup_render(job.get('res', 1280))
    eye, tgt, lens = default_view(meta)
    if job.get('problems'):
        add_markers(job['problems'], eye)
    shots = []
    camera(eye, tgt, lens); shots.append(snap(os.path.join(rd, job.get('prefix', 'scatter') + '_34.png')))
    # ground-level view: from the first road (or the map centre) looking along it
    W = meta['world_m']
    roads = meta.get('roads') or []
    if roads and len(roads[0]['path']) > 10:
        pth = roads[0]['path']; i0 = int(len(pth) * job.get('ground_view_t', 0.12)); i1 = min(len(pth) - 1, i0 + 12)
        a = pth[i0]; b = pth[i1]
        za = float(H[int(a[1] / meta['cell_m']), int(a[0] / meta['cell_m'])])
        zb = float(H[int(b[1] / meta['cell_m']), int(b[0] / meta['cell_m'])])
        camera((a[0], a[1], za + 1.7), (b[0], b[1], zb + 1.2), 24)
        shots.append(snap(os.path.join(rd, job.get('prefix', 'scatter') + '_ground.png')))
    if job.get('focus'):
        cs = meta['cell_m']

        def gz(x, y):
            return float(H[int(np.clip(round(y / cs), 0, H.shape[0] - 1)), int(np.clip(round(x / cs), 0, H.shape[1] - 1))])
        for fi, f in enumerate(job['focus']):
            e, t = list(f['eye']), list(f['target'])
            if f.get('agl', True):      # z = metres above the ground under that point
                e[2] += gz(e[0], e[1]); t[2] += gz(t[0], t[1])
            camera(e, t, f.get('lens', 35))
            hidden = []
            if job.get('clear_view'):        # hide props between the camera and the problem so it is visible
                E, Tg = Vector(e), Vector(t); seg = Tg - E; L = seg.length
                keep = set(job.get('keep') or [])
                for ii, objs_i in objs.items():
                    if ii in keep:
                        continue
                    for o in objs_i:
                        top = (o.matrix_world @ Vector((0, 0, o.dimensions.z / max(o.scale.z, 1e-6)))) if o.dimensions.z else o.location
                        for p in (o.location, (o.location + top) / 2, top):
                            u = max(0.0, min(1.0, (p - E).dot(seg) / (L * L)))
                            if (E + seg * u - p).length < 4.0 + 0.15 * o.dimensions.x and (o.location - Tg).length > 3.0:
                                o.hide_render = True; hidden.append(o); break
            shots.append(snap(os.path.join(rd, '%s_focus%d.png' % (job.get('prefix', 'scatter'), fi))))
            for o in hidden:
                o.hide_render = False
    return {'renders': shots, 'objects': sum(len(v) for v in objs.values())}


# ------------------------------------------------------------------------------------------------ cmd: extract
def eval_world_verts(o, depsgraph, cap=4000):
    oe = o.evaluated_get(depsgraph)
    try:
        me = oe.to_mesh()
    except Exception:
        return np.zeros((0, 3))
    n = len(me.vertices)
    co = np.empty(n * 3, np.float32); me.vertices.foreach_get('co', co); co = co.reshape(-1, 3)
    M = np.array(o.matrix_world)
    w = co @ M[:3, :3].T + M[:3, 3]
    oe.to_mesh_clear()
    if len(w) > cap:
        idx = np.linspace(0, len(w) - 1, cap).astype(int)
        # keep the lowest points too (footprint)
        low = np.argsort(w[:, 2])[:cap // 4]
        w = w[np.unique(np.concatenate([idx, low]))]
    return w


def open_scene(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == '.blend':
        bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    else:
        reset()
        if ext in ('.glb', '.gltf'):
            bpy.ops.import_scene.gltf(filepath=path)
        elif ext == '.fbx':
            bpy.ops.import_scene.fbx(filepath=path)
        elif ext == '.obj':
            bpy.ops.wm.obj_import(filepath=path)
        else:
            raise ValueError('scene must be .blend/.glb/.gltf/.fbx/.obj')


def cmd_extract(job):
    import re
    open_scene(job['scene'])
    dg = bpy.context.evaluated_depsgraph_get()
    meshes = [o for o in bpy.context.scene.objects if o.type == 'MESH' and not o.hide_render and o.visible_get()]
    if not meshes:
        raise ValueError('no visible mesh objects in scene')
    rx = re.compile(job.get('ground_regex') or r'(?i)(terrain|ground|landscape|floor)')
    ground = [o for o in meshes if rx.search(o.name) or o.get('tr_role') == 'ground']
    if not ground:   # fall back: biggest XY footprint
        def area(o):
            d = o.dimensions; return d.x * d.y
        ground = [max(meshes, key=area)]
    ign = re.compile(job['ignore_regex']) if job.get('ignore_regex') else None
    # ground BVH
    verts, polys = [], []
    for g in ground:
        w = eval_world_verts(g, dg, cap=10 ** 9)
        oe = g.evaluated_get(dg); me = oe.to_mesh()
        off = sum(len(v) for v in verts)
        for p in me.polygons:
            polys.append([off + i for i in p.vertices])
        oe.to_mesh_clear(); verts.append(w)
    V = np.vstack(verts)
    bvh = BVHTree.FromPolygons([tuple(v) for v in V.tolist()], polys)
    lo = V.min(0); hi = V.max(0)
    ext = max(hi[0] - lo[0], hi[1] - lo[1])
    cell = job.get('ground_cell') or max(0.1, ext / 768)
    nx = int((hi[0] - lo[0]) / cell) + 1; ny = int((hi[1] - lo[1]) / cell) + 1
    Z = np.full((ny, nx), np.nan, np.float32); NZ = np.full((ny, nx), np.nan, np.float32)
    top = hi[2] + 10
    for r in range(ny):
        y = lo[1] + r * cell
        for c in range(nx):
            hit = bvh.ray_cast(Vector((lo[0] + c * cell, y, top)), Vector((0, 0, -1)), top - lo[2] + 20)
            if hit[0] is not None:
                Z[r, c] = hit[0].z; NZ[r, c] = abs(hit[1].z)
    # props: group by top-most non-ground ancestor
    gset = set(ground)
    groups = {}
    for o in meshes:
        if o in gset or (ign and ign.search(o.name)):
            continue
        root = o
        while root.parent is not None and root.parent not in gset:
            root = root.parent
        groups.setdefault(root.name, []).append(o)
    items = []
    for name, objs in groups.items():
        W = np.vstack([eval_world_verts(o, dg) for o in objs])
        if len(W) == 0:
            continue
        root = bpy.data.objects[name]
        kind = root.get('kind') or re.sub(r'([._]\d+)+$', '', name)
        items.append({'name': name, 'kind': str(kind), 'parts': [o.name for o in objs], 'verts': W.round(4).tolist(),
                      'max_slope_deg': root.get('max_slope_deg'), 'allow_on_path': bool(root.get('allow_on_path', False))})
    np.savez_compressed(job['ground_npz'], Z=Z, NZ=NZ, origin=np.array([lo[0], lo[1]]), cell=np.array([cell]))
    json.dump({'items': items, 'ground': [g.name for g in ground]}, open(job['items_json'], 'w'))
    return {'items': len(items), 'ground': [g.name for g in ground], 'ground_grid': [ny, nx], 'ground_cell': cell}


def cmd_overlay(job):
    open_scene(job['scene'])
    for o in list(bpy.context.scene.objects):
        if o.type in ('CAMERA', 'LIGHT'):
            o.hide_render = True
    bb = job['scene_bbox']; lo, hi = Vector(bb[0]), Vector(bb[1]); c = (lo + hi) / 2; ext = max((hi - lo).x, (hi - lo).y, 4)
    eye = c + Vector((ext * 0.55, -ext * 0.8, ext * 0.6))
    clay = mat('tr_clay', (0.35, 0.35, 0.33))
    for o in bpy.context.scene.objects:      # untextured scenes render white: give bare meshes a clay grey (never saved)
        if o.type == 'MESH' and not any(s.material for s in o.material_slots):
            o.data.materials.append(clay)
    setup_render(job.get('res', 1280))
    add_markers(job['problems'], eye)
    rd = job['renders']; os.makedirs(rd, exist_ok=True)
    camera(eye, c, 30, clip=(0.05, ext * 20)); s1 = snap(os.path.join(rd, 'placecheck_34.png'))
    camera((c.x, c.y, hi.z + ext * 2), (c.x, c.y + 0.001, lo.z), 50, ortho=ext * 1.1, clip=(0.05, ext * 20))
    bpy.context.scene.render.resolution_x = bpy.context.scene.render.resolution_y = 1024
    s2 = snap(os.path.join(rd, 'placecheck_bl_top.png'))
    return {'renders': [s1, s2]}


def cmd_selftest_scene(job):
    """Ground (bumpy plane) + crates/rocks: clean ones + planted FLOATING, BURIED, INTERPENETRATING, SCALE_OUTLIER."""
    reset()
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=60, y_segments=60, size=30)
    for v in bm.verts:
        v.co.z = 0.6 * math.sin(v.co.x * 0.15) * math.cos(v.co.y * 0.12)
    g = link(bpy.data.objects.new('Ground', bm_to_obj(bm, 'Ground')))

    def gz(x, y):
        return 0.6 * math.sin(x * 0.15) * math.cos(y * 0.12)

    def crate(name, x, y, s=1.0, dz=0.0):
        bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0, 0, 0.5)))
        o = link(bpy.data.objects.new(name, bm_to_obj(bm, name)))
        z = min(gz(x + dx, y + dy) for dx in (-.5 * s, .5 * s) for dy in (-.5 * s, .5 * s))
        o.location = (x, y, z - 0.05 + dz); o.scale = (s, s, s); o['kind'] = 'crate'
        return o
    k = 0
    for i in range(5):
        for j in range(2):
            crate('crate_ok_%d' % k, -20 + i * 6, -18 + j * 5); k += 1
    crate('crate_FLOAT', 8, -10, dz=1.2)
    crate('crate_BURY', 12, -10, dz=-0.85)
    crate('crate_PEN_a', 8, 6); crate('crate_PEN_b', 8.45, 6.3)
    crate('crate_HUGE', 16, 8, s=4.0)
    bpy.ops.wm.save_as_mainfile(filepath=job['out_blend'])
    return {'blend': job['out_blend']}


def main():
    job = json.load(open(sys.argv[sys.argv.index('--') + 1]))
    try:
        cmd = job['cmd']
        fn = {'mesh': cmd_mesh, 'scatter': cmd_scatter, 'extract': cmd_extract, 'overlay': cmd_overlay,
              'selftest_scene': cmd_selftest_scene}[cmd]
        res = fn(job)
    except Exception as e:
        res = {'error': '%s: %s' % (type(e).__name__, e), 'traceback': traceback.format_exc()}
    json.dump(res, open(job['result'], 'w'), default=str)


def cmd_mesh(job):
    reset()
    tdir = job['tdir']; meta, H, F = load_tdir(tdir)
    out = job['out_mesh']; os.makedirs(out, exist_ok=True)
    cell = meta['cell_m']; n = meta['size']
    max_tris = job.get('lod0_max_tris', 300000)
    s0 = 1
    while 2 * ((n - 1) // s0) ** 2 > max_tris:
        s0 *= 2
    root = link(bpy.data.objects.new('Terrain', None))
    mt = terrain_material(tdir, meta); lods = []
    for i, st in enumerate([s0, s0 * 2, s0 * 4]):
        o = link(mesh_from_grid('Terrain_LOD%d' % i, H, st, cell)); o.data.materials.append(mt); o.parent = root
        lods.append({'name': o.name, 'step': st, 'tris': 2 * len(o.data.polygons)})
    files = {}
    bpy.ops.object.select_all(action='DESELECT')
    for o in [root] + list(root.children):
        o.select_set(True)
    glb = os.path.join(out, 'terrain.glb')
    bpy.ops.export_scene.gltf(filepath=glb, use_selection=True, export_format='GLB', export_yup=True)
    files['glb'] = glb
    rot = Matrix.Rotation(math.pi, 4, 'Z')
    for o in root.children:
        o.data.transform(rot)
    fbx = os.path.join(out, 'terrain.fbx')
    bpy.ops.export_scene.fbx(filepath=fbx, use_selection=True, apply_scale_options='FBX_SCALE_UNITS', axis_forward='-Z', axis_up='Y',
                             bake_space_transform=True, path_mode='COPY', embed_textures=False, mesh_smooth_type='FACE')
    files['fbx'] = fbx
    for o in root.children:
        o.data.transform(rot.inverted())
        o.hide_render = not o.name.endswith('LOD0')
    if 'water' in F.files and F['water'].any():
        add_water(meta, H, F)
    rd = job['renders']; os.makedirs(rd, exist_ok=True)
    setup_render(job.get('res', 1280))
    eye, tgt, lens = default_view(meta)
    camera(eye, tgt, lens)
    shots = [snap(os.path.join(rd, 'terrain_34.png'))]
    return {'lods': lods, 'files': files, 'renders': shots}


main()
