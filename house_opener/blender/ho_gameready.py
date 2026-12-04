"""House Opener game-ready: LODs, merge by material, UV2 lightmap UVs, colliders, sockets, FBX + sidecar JSON.

Output (OUT/):
  <Name>.fbx            root empty <Name> with children:
                          <Name>_LOD0/1/2      merged static meshes (one submesh per material), UV0 + UV2
                          GLASS_window_N       breakable glass, one object per window (closed, 8 mm)
                          COLLIDERS/UCX_*      box colliders (convex) / *_col mesh colliders
                          SOCKET_*             gameplay empties (door, windows, porch, loot, hide, light, room, stair)
  <Name>.house.json     sidecar: sockets, rooms, doors + clearances, tris per LOD, materials to remap, colliders
  gameready.json        stage report (read by check for TRI_BUDGET)
"""
import bpy, bmesh, math, os, json, re
from mathutils import Vector, Matrix
import ho_util as U

SMALL_PROP = 0.55      # props smaller than this (max dimension, m) are dropped from LOD1
NO_COLLIDE = re.compile(r'carpet|painting|lamp_ceiling|lamp_hanging|blinds|curtain|poster|towel|rag|shelf_short|mirror', re.I)


def realize(o):
    if o.data.users > 1:
        o.data = o.data.copy()
    o.data.transform(o.matrix_world)
    o.matrix_world = Matrix.Identity(4)


def norm_uv(o):
    me = o.data
    for k in range(len(me.uv_layers) - 1, 0, -1):
        me.uv_layers.remove(me.uv_layers[k])
    if not me.uv_layers:
        U.box_uv(me, 0.5)
    me.uv_layers[0].name = 'UVMap'


def dup(objs, suffix):
    out = []
    for o in objs:
        c = o.copy(); c.data = o.data.copy(); c.name = o.name + suffix
        bpy.context.scene.collection.objects.link(c)
        out.append(c)
    return out


def decimate(o, ratio):
    if ratio >= 0.999:
        return
    m = o.modifiers.new('dec', 'DECIMATE'); m.ratio = max(0.02, ratio); m.use_collapse_triangulate = True
    bpy.context.view_layer.objects.active = o
    with bpy.context.temp_override(object=o, active_object=o):
        bpy.ops.object.modifier_apply(modifier='dec')


def uv2(o, margin=0.004):
    me = o.data
    if 'UV2' not in me.uv_layers:
        me.uv_layers.new(name='UV2')
    me.uv_layers.active = me.uv_layers['UV2']
    bpy.ops.object.select_all(action='DESELECT')
    o.select_set(True); bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=margin, area_weight=0.0,
                             correct_aspect=True, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode='OBJECT')
    me.uv_layers.active = me.uv_layers['UVMap']
    for i, l in enumerate(me.uv_layers):
        l.active_render = (l.name == 'UVMap')


def components_boxes(o):
    """Connected components of a mesh -> list of (lo, hi) world boxes."""
    bm = bmesh.new(); bm.from_mesh(o.data)
    bm.verts.ensure_lookup_table()
    seen = set(); out = []
    for v in bm.verts:
        if v.index in seen:
            continue
        st = [v]; seen.add(v.index); pts = []
        while st:
            x = st.pop(); pts.append(o.matrix_world @ x.co)
            for e in x.link_edges:
                w = e.other_vert(x)
                if w.index not in seen:
                    seen.add(w.index); st.append(w)
        lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
        hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
        out.append((lo, hi))
    bm.free()
    return out


def to_unity(v):
    """Blender (x, y, z) metres -> Unity position after FBX export (-Z forward, Y up, baked space transform)."""
    return [round(-v[0], 4), round(v[2], 4), round(-v[1], 4)]


def run(job):
    out = job['out']; name = job['name']; budget = job['budget']
    meta = json.load(open(os.path.join(out, 'open.json')))
    bpy.ops.wm.open_mainfile(filepath=os.path.join(out, 'work', 'opened.blend'))
    for o in list(bpy.data.objects):
        if o.get('ho_role') == 'template' or o.name.startswith('LBL_'):
            bpy.data.objects.remove(o, do_unlink=True)
    meshes = [o for o in bpy.data.objects if o.type == 'MESH']
    for o in meshes:
        realize(o); norm_uv(o)
    glass = [o for o in meshes if o.get('ho_role') == 'glass']
    shell = [o for o in meshes if o.get('ho_role') == 'shell']
    props = [o for o in meshes if o.get('ho_role') == 'prop']
    inter = [o for o in meshes if o not in glass and o not in shell and o not in props]
    # ---- colliders (built before merging, from the clean parts)
    cols = []
    def ucx(nm, lo, hi):
        c = U.box_mesh(nm, lo, hi, None, role='collider', coll='HO_COLLIDERS'); cols.append(c); return c
    import ho_analyze as A
    sbvh = A.bvh_of(shell)
    k = 0
    fl = meta['floor_z']
    for o in inter:
        for lo, hi in components_boxes(o):
            ext = o.get('ho_ext')
            if ext:   # exterior lining: thicken the collider out through the siding (rays find the shell)
                ax, sgn = int(ext[0]), int(ext[1])
                dvec = Vector((0, 0, 0)); dvec[ax] = sgn
                c = (lo + hi) / 2
                ds = []
                for t in (0.2, 0.5, 0.8):
                    q = Vector(c); q[1 - ax if ax < 2 else 0] = lo[1 - ax] + (hi[1 - ax] - lo[1 - ax]) * t
                    q[ax] = hi[ax] if sgn > 0 else lo[ax]
                    loc, n, i, d = sbvh.ray_cast(q, dvec, 0.8)
                    if loc is not None:
                        ds.append(d)
                grow = (min(ds) if ds else 0.0) + 0.04
                if sgn > 0:
                    hi[ax] += grow
                else:
                    lo[ax] -= grow
            if (hi - lo).length < 0.05:
                continue
            k += 1; ucx('UCX_%s_%03d' % (re.sub(r'[^A-Za-z0-9]+', '_', o.name.split('_')[0]), k), lo, hi)
    for o in props:
        pn = o.get('ho_prop', o.name)
        if NO_COLLIDE.search(pn):
            continue
        lo, hi = U.world_bbox([o])
        if max(hi - lo) < 0.25 or lo.z > fl + 1.2:
            continue
        k += 1; ucx('UCX_prop_%s_%03d' % (pn, k), lo, hi)
    shell_col = dup(shell, '_coltmp')
    sc = U.join(shell_col, 'SHELL_col')
    st = U.tris_of(sc)
    decimate(sc, min(1.0, 3000 / max(1, st)))
    for m in list(sc.data.materials):
        pass
    sc.data.materials.clear(); sc['ho_role'] = 'collider'
    for c in list(sc.users_collection):
        c.objects.unlink(sc)
    bpy.data.collections['HO_COLLIDERS'].objects.link(sc)
    cols.append(sc)
    # ---- LOD sets
    big_props = [o for o in props if max(U.world_bbox([o])[1] - U.world_bbox([o])[0]) >= SMALL_PROP]
    lod_src = {
        'LOD0': shell + inter + props,
        'LOD1': shell + inter + big_props,
        'LOD2': shell + [o for o in inter if re.match(r'(LINING|PART|FLOOR|CEIL|SEAL|GARAGEDOOR|DOORFRAME|THRESHOLD)', o.name)],
    }
    lods = []
    for lname, src in lod_src.items():
        cp = dup(src, '_' + lname)
        # props / shell decimation to meet the budget (structural boxes stay)
        b = budget.get(lname.lower(), 10 ** 9)
        tri_box = sum(U.tris_of(o) for o in cp if not (o.name.startswith('SHELL') or o.name.startswith('PROP_')))
        heavy = [o for o in cp if o.name.startswith('SHELL') or o.name.startswith('PROP_')]
        tri_heavy = sum(U.tris_of(o) for o in heavy)
        if tri_box + tri_heavy > b and tri_heavy > 0:
            ratio = max(0.05, (b - tri_box) / tri_heavy * 0.97)
            for o in heavy:
                decimate(o, ratio)
        j = U.join(cp, '%s_%s' % (name, lname))
        # merge by material: join already shares one slot per material; drop duplicate slots
        dedupe_slots(j)
        uv2(j)
        lods.append({'name': j.name, 'tris': U.tris_of(j), 'budget': b, 'materials': len(j.data.materials)})
    # decimation can push LOD1/2 vertices a few mm outside LOD0: clamp them so every LOD has LOD0's bounds
    # (games place houses by renderer bounds)
    l0 = bpy.data.objects[lods[0]['name']]
    blo, bhi = U.world_bbox([l0])
    for l in lods[1:]:
        o = bpy.data.objects[l['name']]
        for v in o.data.vertices:
            v.co = Vector((min(max(v.co.x, blo.x), bhi.x), min(max(v.co.y, blo.y), bhi.y), min(max(v.co.z, blo.z), bhi.z)))
        o.data.update()
    for o in glass:
        uv2(o)
    # ---- remove the source parts, build the hierarchy
    keep = {c.name for c in cols}
    for o in shell + inter + props:
        try:
            if o.name not in keep:
                bpy.data.objects.remove(o, do_unlink=True)
        except ReferenceError:
            pass
    root = bpy.data.objects.new(name, None); bpy.context.scene.collection.objects.link(root)
    colroot = bpy.data.objects.new('COLLIDERS', None); bpy.context.scene.collection.objects.link(colroot)
    colroot.parent = root
    for l in lods:
        bpy.data.objects[l['name']].parent = root
    for o in glass:
        o.parent = root
    for c in cols:
        c.parent = colroot
    sockets = [o for o in bpy.data.objects if o.type == 'EMPTY' and o.name.startswith('SOCKET_')]
    for s_ in sockets:
        s_.parent = root
    # ---- export
    fbx = os.path.join(out, name + '.fbx')
    bpy.ops.object.select_all(action='DESELECT')
    for o in [root, colroot] + [bpy.data.objects[l['name']] for l in lods] + glass + cols + sockets:
        o.select_set(True)
    bpy.ops.export_scene.fbx(filepath=fbx, use_selection=True, object_types={'MESH', 'EMPTY'},
                             apply_unit_scale=True, apply_scale_options='FBX_SCALE_UNITS', axis_forward='-Z', axis_up='Y',
                             bake_space_transform=True, use_mesh_modifiers=True, mesh_smooth_type='FACE',
                             use_custom_props=True, add_leaf_bones=False, path_mode='STRIP', use_tspace=False)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, 'work', 'gameready.blend'), compress=True)
    # ---- sidecar
    sock = []
    for s_ in sockets:
        p_ = s_.matrix_world.translation
        props_ = {k_: (v if isinstance(v, (int, float, str, bool)) else str(v)) for k_, v in s_.items() if not k_.startswith('ho_')}
        sock.append({'name': s_.name, 'kind': s_.get('kind', s_.name.split('_')[1]), 'room': s_.get('room'),
                     'blender': [round(v, 4) for v in p_], 'unity': to_unity(p_),
                     'yaw_deg_blender': round(math.degrees(s_.rotation_euler.z), 2),
                     'outward_unity': to_unity(s_.matrix_world.to_3x3() @ Vector((0, -1, 0))), 'props': props_})
    mats = sorted({m.name for l in lods for m in bpy.data.objects[l['name']].data.materials if m} |
                  {m.name for o in glass for m in o.data.materials if m})
    side = {
        'format': 'house_opener/1', 'name': name, 'fbx': os.path.basename(fbx), 'units': 'metres',
        'axes': 'FBX exported -Z forward, Y up, space transform baked: unity = (-x_blender, z_blender, -y_blender); '
                'directional sockets (door/garage/porch/window) have transform.forward (+Z) pointing OUTWARD',
        'source': meta['src'], 'pivot_offset_blender': meta['pivot_offset'],
        'lods': lods, 'lod_screen_heights': [0.45, 0.18, 0.04],
        'materials_to_remap': mats,
        'glass': [{'object': o.name, 'window': o.get('ho_window'), 'tris': U.tris_of(o)} for o in glass],
        'colliders': {'boxes': sum(1 for c in cols if c.name.startswith('UCX_')), 'mesh': [c.name for c in cols if c.name.endswith('_col')]},
        'rooms': [{'name': r['name'], 'type': r['type'], 'storey': r['storey'], 'area_m2': r['area'],
                   'floor_y': r['floor_z'], 'ceiling_y': r['ceil_z'],
                   'rect_blender': r['inner'],
                   'center_unity': to_unity(((r['inner'][0] + r['inner'][2]) / 2, (r['inner'][1] + r['inner'][3]) / 2, r['floor_z']))}
                  for r in meta['rooms']],
        'doors': [{'name': 'front', 'socket': 'SOCKET_door_front', 'width': meta['door'].get('clear_width'),
                   'height': meta['door'].get('clear_height'), 'reused_existing_hole': meta['door'].get('reused')}] +
                 [{'name': 'doorway_%d' % i, 'width': round(pa['doorway'][1] - pa['doorway'][0], 3), 'archway': bool(pa.get('archway'))}
                  for i, pa in enumerate(meta['partitions']) if pa.get('doorway')],
        'clearance_requirements': {k_: meta['params'][k_] for k_ in ('player_height', 'player_radius', 'creature_height')},
        'upper_storey': meta['upper_mode'], 'stair': meta.get('stair'),
        'sockets': sock,
    }
    chk = os.path.join(out, 'check.json')
    if os.path.exists(chk):
        c = json.load(open(chk))
        side['check'] = {'result': c.get('result'), 'doors': c.get('doors')}
    sp = os.path.join(out, name + '.house.json')
    U.save_json(sp, side)
    rep = {'fbx': fbx, 'sidecar': sp, 'lods': lods, 'glass': len(glass), 'colliders': len(cols), 'sockets': len(sockets),
           'materials': len(mats), 'budget_fail': any(l['tris'] > l['budget'] for l in lods)}
    U.save_json(os.path.join(out, 'gameready.json'), rep)
    return rep


def dedupe_slots(o):
    me = o.data
    first = {}
    remap = {}
    for i, m in enumerate(me.materials):
        key = m.name if m else None
        if key in first:
            remap[i] = first[key]
        else:
            first[key] = i
    if not remap:
        return
    for p in me.polygons:
        if p.material_index in remap:
            p.material_index = remap[p.material_index]
    # drop unused slots from the end backwards
    used = {p.material_index for p in me.polygons}
    for i in range(len(me.materials) - 1, -1, -1):
        if i not in used and i in remap:
            me.materials.pop(index=i)      # Blender shifts the face indices itself
