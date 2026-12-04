"""House Opener stage: a Unity-ready folder (FBX + Textures/ + materials.json + house.json).

* every material the FBX uses gets an entry: `existing` (a .mat already in the game, e.g. the Suburb shell pack) or a
  URP Lit recipe with staged PNG textures (capped: 1024, 2048 for tiled floor/wall/ceiling materials).
* optional prop atlasing (`atlas_slots` per atlas, e.g. 9 = 3x3): small opaque prop materials whose UV0 stays in
  0..1 are packed into HO_PropAtlas_N (base/normal/mask atlases) and their UV0 remapped -> fewer draw calls.
"""
import bpy, os, re, json, math, shutil
import numpy as np
from mathutils import Vector
import ho_util as U

TILED_RX = re.compile(r'^(Wall_|Floor_|Ceiling_|Kitchen_marble|Roof_|Exterior_|Stairs_)', re.I)


def parse_full(path, guid):
    t = open(path, errors='ignore').read()
    def tex(*keys):
        for k in keys:
            m = re.search(r'- %s:\s*\n\s*m_Texture: \{fileID: \d+, guid: ([0-9a-f]+).*?\n\s*m_Scale: \{x: ([-\d.e]+), y: ([-\d.e]+)\}\s*\n\s*m_Offset: \{x: ([-\d.e]+), y: ([-\d.e]+)\}' % k, t)
            if m and m.group(1) in guid:
                return guid[m.group(1)], [float(m.group(2)), float(m.group(3))], [float(m.group(4)), float(m.group(5))]
        return None, [1, 1], [0, 0]
    def f(k, d=None):
        m = re.search(r'- %s: ([-\d.e]+)\n' % k, t)
        return float(m.group(1)) if m else d
    def col(k):
        m = re.search(r'- %s: \{r: ([-\d.e]+), g: ([-\d.e]+), b: ([-\d.e]+), a: ([-\d.e]+)\}' % k, t)
        return [round(float(x), 4) for x in m.groups()] if m else None
    base, tiling, offset = tex('_BaseMap', '_MainTex', '_BaseColorMap')
    info = {
        'base': base, 'tiling': tiling, 'offset': offset,
        'normal': tex('_BumpMap', '_NormalMap')[0],
        'mask': tex('_MaskMap', '_MetallicGlossMap')[0],
        'occlusion': tex('_OcclusionMap')[0],
        'emission_map': tex('_EmissionMap', '_EmissiveColorMap')[0],
        'color': col('_BaseColor') or col('_Color') or [1, 1, 1, 1],
        'emission': col('_EmissionColor'), 'emissive_on': '_EMISSION' in t,
        'smoothness': f('_Smoothness', f('_Glossiness', 0.5)), 'metallic': f('_Metallic', 0.0),
        'alpha_clip': f('_AlphaClip', 0) == 1 or '_ALPHATEST_ON' in t, 'cutoff': f('_Cutoff', 0.5),
        'transparent': f('_Surface', 0) == 1 or '_SURFACE_TYPE_TRANSPARENT' in t,
        'bump_scale': f('_BumpScale', 1.0), 'occlusion_strength': f('_OcclusionStrength', 1.0),
        'shader_guid': (re.search(r'm_Shader: \{fileID: -?\d+, guid: (\w+)', t) or [None, None])[1],
    }
    return info


def save_png(img_path, out_path, cap, non_color=False):
    if os.path.exists(out_path):
        return
    im = bpy.data.images.load(img_path, check_existing=False)
    if non_color:
        im.colorspace_settings.name = 'Non-Color'
    w, h = im.size
    if max(w, h) > cap:
        s = cap / max(w, h)
        im.scale(max(1, int(w * s)), max(1, int(h * s)))
    im.filepath_raw = out_path; im.file_format = 'PNG'
    im.save()
    bpy.data.images.remove(im)


def load_px(path, size, non_color):
    """Image -> float RGBA array (size x size), or None."""
    if not path or not os.path.exists(path):
        return None
    im = bpy.data.images.load(path, check_existing=False)
    if non_color:
        im.colorspace_settings.name = 'Non-Color'
    im.scale(size, size)
    a = np.array(im.pixels[:], dtype=np.float32).reshape(size, size, 4)
    bpy.data.images.remove(im)
    return a


def write_px(arr, out_path, non_color):
    h, w = arr.shape[:2]
    im = bpy.data.images.new(os.path.basename(out_path), w, h, alpha=True, float_buffer=False)
    if non_color:
        im.colorspace_settings.name = 'Non-Color'
    im.pixels.foreach_set(arr.ravel())
    im.filepath_raw = out_path; im.file_format = 'PNG'; im.save()
    bpy.data.images.remove(im)


def uv_in_unit(objs, mat_name):
    tot = bad = 0
    for o in objs:
        me = o.data
        idx = [i for i, m in enumerate(me.materials) if m and m.name == mat_name]
        if not idx:
            continue
        uv = me.uv_layers['UVMap'].data
        for p in me.polygons:
            if p.material_index in idx:
                for li in p.loop_indices:
                    u, v = uv[li].uv
                    tot += 1
                    if u < -0.01 or u > 1.01 or v < -0.01 or v > 1.01:
                        bad += 1
    return tot, bad


def run(job):
    out = job['out']; dest = job['dest']; name = job['name']
    os.makedirs(os.path.join(dest, 'Textures'), exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=os.path.join(out, 'work', 'gameready.blend'))
    um = U.UnityMaterials(job['assets'])
    existing_root = job.get('existing_root')          # e.g. .../Clover Bottom Shooter/Assets/SuburbNeighborhoodHousePack
    unity_assets = job.get('unity_assets_dir')        # .../Clover Bottom Shooter/Assets
    lods = [o for o in bpy.data.objects if o.type == 'MESH' and re.search(r'_LOD\d$', o.name)]
    glass = [o for o in bpy.data.objects if o.type == 'MESH' and o.name.startswith('GLASS_')]
    used = sorted({m.name for o in lods + glass for m in o.data.materials if m})
    entries = {}; notes = []
    def existing_for(n):
        if not existing_root:
            return None
        p = um.mats.get(n)
        if p and os.path.abspath(p).startswith(os.path.abspath(existing_root) + os.sep):
            return os.path.relpath(p, os.path.dirname(unity_assets)) if unity_assets else p
        return None
    infos = {}
    for n in used:
        ex = existing_for(n)
        if ex:
            entries[n] = {'existing': ex}
            continue
        p = um.mats.get(n)
        if p:
            infos[n] = parse_full(p, um.guid); infos[n]['mat_path'] = p
    # ---- atlas small opaque prop materials
    atlas_info = {}
    slots = job.get('atlas_slots') or 0
    if slots:
        cand = []
        for n, i in infos.items():
            if TILED_RX.match(n) or i['transparent'] or i['alpha_clip'] or i['emissive_on'] or not i['base']:
                continue
            if i['tiling'] != [1, 1] or i['offset'] != [0, 0]:
                continue
            tot, bad = uv_in_unit(lods, n)
            if tot == 0 or bad > 0.002 * tot:
                notes.append('not atlased (UVs outside 0..1): %s' % n); continue
            cand.append((tot, n))
        cand = [n for _, n in sorted(cand, reverse=True)]
        k = int(round(math.sqrt(slots)))
        S = job.get('atlas_size', 2048); cs = S // k; pad = max(4, cs // 64)
        groups = [cand[i:i + k * k] for i in range(0, len(cand), k * k)]
        groups = [g for g in groups if len(g) > 1]
        for gi, grp in enumerate(groups):
            an = 'HO_PropAtlas_%d' % gi
            maps = {'BaseColor': (False, (0.5, 0.5, 0.5, 1)), 'Normal': (True, (0.5, 0.5, 1.0, 1)), 'MaskMap': (True, (0.0, 1.0, 0.0, 0.3))}
            arrs = {m: np.tile(np.array(fill, np.float32), (S, S, 1)) for m, (nc, fill) in maps.items()}
            rects = {}
            for si, n in enumerate(grp):
                cx, cy = si % k, si // k
                x0, y0 = cx * cs + pad, cy * cs + pad; sz = cs - 2 * pad
                i = infos[n]
                for m, src in (('BaseColor', i['base']), ('Normal', i['normal']), ('MaskMap', i['mask'])):
                    a = load_px(src, sz, maps[m][0])
                    if a is None:
                        continue
                    if m == 'BaseColor' and i['color'][:3] != [1, 1, 1]:
                        a[..., :3] *= np.array(i['color'][:3], np.float32)
                    # edge padding: stretch border pixels into the gutter (limits mip bleeding)
                    big = np.pad(a, ((pad, pad), (pad, pad), (0, 0)), mode='edge')
                    arrs[m][y0 - pad:y0 + sz + pad, x0 - pad:x0 + sz + pad] = big
                rects[n] = (x0 / S, y0 / S, sz / S)
            for m, (nc, _) in maps.items():
                write_px(arrs[m], os.path.join(dest, 'Textures', '%s_%s.png' % (an, m)), nc)
            # remap UV0 + material slot
            amat = bpy.data.materials.get(an) or bpy.data.materials.new(an)
            for o in lods:
                me = o.data
                if an not in [m.name for m in me.materials if m]:
                    me.materials.append(amat)
                ai = [m.name if m else None for m in me.materials].index(an)
                uv = me.uv_layers['UVMap'].data
                slot = {i_: rects[m.name] for i_, m in enumerate(me.materials) if m and m.name in rects}
                for p in me.polygons:
                    r = slot.get(p.material_index)
                    if r is None:
                        continue
                    for li in p.loop_indices:
                        u, v = uv[li].uv
                        uv[li].uv = (r[0] + min(max(u, 0), 1) * r[2], r[1] + min(max(v, 0), 1) * r[2])
                    p.material_index = ai
            atlas_info[an] = {'materials': grp, 'size': S, 'grid': k}
            for n in grp:
                infos.pop(n, None)
        for o in lods:
            drop_unused_slots(o)
    # ---- textures + URP recipes
    tx = os.path.join(dest, 'Textures')
    def stage_tex(src, n, kind, cap, nc):
        if not src:
            return None
        fn = '%s_%s.png' % (n, kind)
        save_png(src, os.path.join(tx, fn), cap, nc)
        return 'Textures/' + fn
    for n, i in infos.items():
        cap = 2048 if TILED_RX.match(n) else 1024
        e = {'shader': 'Universal Render Pipeline/Lit', 'source_mat': os.path.basename(i['mat_path']),
             'baseMap': stage_tex(i['base'], n, 'BaseColor', cap, False),
             'normalMap': stage_tex(i['normal'], n, 'Normal', cap, True),
             'maskMap': stage_tex(i['mask'], n, 'MaskMap', cap, True),
             'baseColor': i['color'], 'tiling': i['tiling'], 'offset': i['offset'],
             'smoothness': i['smoothness'], 'metallic': i['metallic'], 'normalScale': i['bump_scale'],
             'occlusionStrength': i['occlusion_strength'],
             'alphaClip': bool(i['alpha_clip']), 'cutoff': i['cutoff'] if i['alpha_clip'] else None,
             'transparent': bool(i['transparent'])}
        if i['emissive_on'] or re.search(r'_on(_|$)', n):
            e['emissive'] = {'color': (i['emission'] or [1, 1, 1, 1])[:3],
                             'map': stage_tex(i['emission_map'], n, 'Emission', 1024, False)}
        if i['occlusion'] and i['occlusion'] != i['mask']:
            e['occlusionMap'] = stage_tex(i['occlusion'], n, 'Occlusion', 1024, True)
        entries[n] = e
    for an, a in atlas_info.items():
        entries[an] = {'shader': 'Universal Render Pipeline/Lit', 'atlas_of': a['materials'],
                       'baseMap': 'Textures/%s_BaseColor.png' % an, 'normalMap': 'Textures/%s_Normal.png' % an,
                       'maskMap': 'Textures/%s_MaskMap.png' % an, 'baseColor': [1, 1, 1, 1], 'tiling': [1, 1], 'offset': [0, 0],
                       'smoothness': 1.0, 'metallic': 1.0, 'alphaClip': False, 'transparent': False,
                       'note': 'mask channels as packed by the pack (R metallic, G AO, A smoothness); base tints baked in'}
    # generated materials with no .mat anywhere
    for n in used + list(atlas_info):
        if n in entries:
            continue
        if n.startswith('HO_'):
            m = bpy.data.materials.get(n)
            c = list(m.get('ho_placeholder_color', (0.02, 0.02, 0.025, 1))) if m else [0.02, 0.02, 0.025, 1]
            entries[n] = {'shader': 'Universal Render Pipeline/Lit', 'baseMap': None, 'baseColor': [round(x, 4) for x in c],
                          'smoothness': 0.05, 'metallic': 0.0, 'alphaClip': False, 'transparent': False,
                          'note': 'generated by house_opener (no pack texture)'}
    final = sorted({m.name for o in lods + glass for m in o.data.materials if m})
    missing = [n for n in final if n not in entries]
    # ---- export FBX
    root = bpy.data.objects.get(name)
    sel = [o for o in bpy.data.objects if o.type in ('MESH', 'EMPTY') and o.get('ho_role') != 'template']
    bpy.ops.object.select_all(action='DESELECT')
    for o in sel:
        o.select_set(True)
    fbx = os.path.join(dest, name + '.fbx')
    bpy.ops.export_scene.fbx(filepath=fbx, use_selection=True, object_types={'MESH', 'EMPTY'},
                             apply_unit_scale=True, apply_scale_options='FBX_SCALE_UNITS', axis_forward='-Z', axis_up='Y',
                             bake_space_transform=True, use_mesh_modifiers=True, mesh_smooth_type='FACE',
                             use_custom_props=True, add_leaf_bones=False, path_mode='STRIP', use_tspace=False)
    lod_rep = [{'name': o.name, 'tris': U.tris_of(o), 'materials': len([m for m in o.data.materials if m])} for o in sorted(lods, key=lambda o: o.name)]
    mj = {'format': 'house_opener/materials/1', 'fbx': os.path.basename(fbx), 'count': len(final),
          'urp_notes': {'maskMap': 'pack-packed map: assign to _MetallicGlossMap (R metallic, A smoothness; set Smoothness '
                                   'source = Metallic Alpha, _Smoothness acts as scale) and to _OcclusionMap (G)',
                        'tiling': 'apply to _BaseMap scale/offset (generated walls/floors have world UVs at 1 UV = 2 m)'},
          'materials': {n: entries[n] for n in final}}
    U.save_json(os.path.join(dest, 'materials.json'), mj)
    return {'fbx': fbx, 'materials': len(final), 'missing': missing, 'atlases': atlas_info, 'lods': lod_rep,
            'notes': notes, 'existing': sorted(n for n in final if 'existing' in entries.get(n, {}))}


def drop_unused_slots(o):
    me = o.data
    usedi = {p.material_index for p in me.polygons}
    for i in range(len(me.materials) - 1, -1, -1):
        if i not in usedi:
            me.materials.pop(index=i)      # Blender shifts the face indices itself
