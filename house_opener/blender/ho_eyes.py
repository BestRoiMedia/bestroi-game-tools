"""House Opener eyes: EEVEE renders Claude reads to judge the result (runs inside Blender)."""
import bpy, math, os, json, re
from mathutils import Vector
import ho_util as U


def setup_render(res=960, samples=32, aspect=0.625):
    s = bpy.context.scene
    s.render.engine = 'BLENDER_EEVEE'
    s.render.resolution_x = res; s.render.resolution_y = int(res * aspect)
    s.render.film_transparent = False
    try:
        s.eevee.taa_render_samples = samples
        s.eevee.use_shadows = True
        s.eevee.use_raytracing = True
    except Exception:
        pass
    s.view_settings.view_transform = 'AgX'
    s.view_settings.look = 'AgX - Medium High Contrast' if 'AgX - Medium High Contrast' in [i.identifier for i in s.view_settings.bl_rna.properties['look'].enum_items] else 'None'
    try:
        bpy.context.preferences.system.gl_texture_limit = 'CLAMP_2048'
    except Exception:
        pass
    return s


def world(strength=0.35, color=(0.32, 0.4, 0.55)):
    s = bpy.context.scene
    w = bpy.data.worlds.new('ho_world'); s.world = w; w.use_nodes = True
    bg = w.node_tree.nodes['Background']
    bg.inputs[0].default_value = (*color, 1); bg.inputs[1].default_value = strength
    return w


def light(name, kind, loc, energy, color=(1, 1, 1), rot=(0, 0, 0), size=0.1):
    l = bpy.data.lights.new(name, kind); l.energy = energy; l.color = color
    if kind in ('POINT', 'SPOT'):
        l.shadow_soft_size = size
    if kind == 'SUN':
        l.angle = 0.05
    o = bpy.data.objects.new(name, l); o.location = loc; o.rotation_euler = rot
    bpy.context.scene.collection.objects.link(o)
    return o


def camera(name='ho_cam'):
    c = bpy.data.objects.get(name)
    if c is None:
        c = bpy.data.objects.new(name, bpy.data.cameras.new(name)); bpy.context.scene.collection.objects.link(c)
    bpy.context.scene.camera = c
    return c


def look(cam, eye, target, lens=24, ortho=None, clip=(0.05, 400)):
    cam.location = Vector(eye)
    cam.rotation_euler = (Vector(target) - Vector(eye)).to_track_quat('-Z', 'Y').to_euler()
    cam.data.type = 'ORTHO' if ortho else 'PERSP'
    if ortho:
        cam.data.ortho_scale = ortho
    cam.data.lens = lens; cam.data.sensor_width = 36
    cam.data.clip_start, cam.data.clip_end = clip


def snap(path):
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    return path


def label(text, loc, size=0.45, rot_z=0.0, color=(1, 0.9, 0.2)):
    cu = bpy.data.curves.new('lbl', 'FONT'); cu.body = text; cu.size = size; cu.align_x = 'CENTER'
    o = bpy.data.objects.new('LBL_' + text, cu); o.location = loc; o.rotation_euler = (0, 0, rot_z)
    m = bpy.data.materials.new('lbl'); m.use_nodes = True
    b = m.node_tree.nodes['Principled BSDF']; b.inputs['Base Color'].default_value = (*color, 1)
    b.inputs['Emission Color'].default_value = (*color, 1); b.inputs['Emission Strength'].default_value = 2.0
    cu.materials.append(m)
    bpy.context.scene.collection.objects.link(o)
    o['ho_label'] = 1
    try:
        o.visible_shadow = False
    except Exception:
        pass
    return o


def hide_non_render():
    for c in bpy.data.collections:
        if c.name in ('HO_TEMPLATES', 'HO_COLLIDERS', 'HO_LOD'):
            c.hide_render = True
    for o in bpy.data.objects:
        if o.get('ho_role') in ('collider', 'template', 'cutter') or o.name.endswith('_col') or o.name.startswith('UCX_'):
            o.hide_render = True


def run(job):
    if job.get('mode') == 'props':
        return run_props(job)
    if job.get('mode') == 'staged':
        return run_staged(job)
    out = job['out']; rd = os.path.join(out, 'renders'); os.makedirs(rd, exist_ok=True)
    meta = json.load(open(os.path.join(out, 'open.json')))
    bpy.ops.wm.open_mainfile(filepath=os.path.join(out, 'work', 'opened.blend'))
    hide_non_render()
    mats = U.dress_materials_for_render(job.get('assets', []), job.get('wear'))
    s = setup_render(job.get('res', 960), job.get('samples', 32))
    world(0.45, (0.35, 0.42, 0.55))
    shell = [o for o in bpy.data.objects if o.get('ho_role') == 'shell']
    lo, hi = U.world_bbox(shell); c = (lo + hi) / 2; size = max(hi.x - lo.x, hi.y - lo.y)
    moon = light('ho_moon', 'SUN', (0, 0, 20), 2.2, (0.75, 0.82, 1.0), rot=(math.radians(50), 0, math.radians(35)))
    lights = []
    for o in bpy.data.objects:
        if o.name.startswith('SOCKET_light_'):
            lights.append(light('L_' + o.name, 'POINT', o.location - Vector((0, 0, 0.25)), 260, (1.0, 0.78, 0.55), size=0.15))
    door = meta['door']; sign = door.get('outward', 1)
    out_n = Vector((0, sign, 0)) if door['axis'] == 'x' else Vector((sign, 0, 0))
    dc = Vector(door['center']); fz = meta['floor_z']
    renders, look_at = [], []

    def add(name, lab, q):
        p = snap(os.path.join(rd, name + '.png')); renders.append({'label': lab, 'png': p})
        look_at.append({'png': p, 'question': q})

    cam = camera()
    # 1 exterior 3/4 from the door side
    side = Vector((out_n.y, -out_n.x, 0))
    dist = max(size, 12.0)
    eye = c + out_n * dist * 1.0 + side * dist * 0.6 + Vector((0, 0, dist * 0.45))
    look(cam, eye, c + Vector((0, 0, -1.0)), lens=28)
    add('01_exterior_34', 'exterior 3/4 (door side)',
        'Exterior: does the house still read as the original bought model (no holes, stretched textures, '
        'floating glass, light-coloured lining poking through roof/walls)? Is the front door opening obvious and framed?')
    # 2 cutaway top (clip plane just under the ceiling)
    top = hi.z + 5
    ceil = min(r['ceil_z'] for r in meta['rooms'] if r['storey'] == 0)
    labels = []
    for r in meta['rooms']:
        if r['storey'] == 0:
            x0, y0, x1, y1 = r['inner']
            labels.append(label('%s' % r['name'], ((x0 + x1) / 2, (y0 + y1) / 2, r['floor_z'] + 1.95), 0.32))
    for l in lights:
        l.data.energy = 120
    sun_top = light('ho_top', 'SUN', (0, 0, 30), 2.5, (1, 0.97, 0.9), rot=(math.radians(15), 0, math.radians(20)))
    look(cam, (c.x, c.y, top), (c.x, c.y, 0), ortho=size * 1.08, clip=(top - (ceil - 0.05), top + 10))
    add('02_cutaway_top', 'cutaway top (roof + ceilings clipped)',
        'Plan: are all rooms closed boxes with walls flush to the shell, doorways where the plan says, furniture '
        'against walls (not floating, not intersecting walls or each other), clear walk paths from the front door to every room?')
    for l in labels:
        bpy.data.objects.remove(l, do_unlink=True)
    sun_top.hide_render = True
    for l in lights:
        l.data.energy = 260
    # 3 first person approach (outside, looking at the door)
    eye = dc + out_n * 3.6; eye.z = fz + 1.65
    tgt = dc.copy(); tgt.z = fz + 1.35
    look(cam, eye, tgt, lens=20)
    add('03_fp_approach', 'first person: approaching the front door',
        'Approach: is the doorway at least player-sized (no lintel at head height), does the frame meet the siding cleanly, '
        'and can you see a lit, furnished interior through it (not sky, not black void, not backfaces)?')
    # 4 first person at the threshold looking in
    eye = dc + out_n * 0.25; eye.z = fz + 1.65
    tgt = dc - out_n * 4.0; tgt.z = fz + 1.2
    look(cam, eye, tgt, lens=16)
    add('04_fp_threshold', 'first person: on the threshold looking in',
        'Threshold: does the interior read as a lived-in Appalachian home (worn wallpaper, wood floors, furniture '
        'that suits the room), with no gaps between lining, floor and ceiling, no z-fighting flicker patterns?')
    # 5+ one view per room
    bpy.context.view_layer.update()
    props = [o for o in bpy.data.objects if o.get('ho_role') == 'prop']
    for i, r in enumerate(meta['rooms']):
        x0, y0, x1, y1 = r['inner']; z = r['floor_z'] + 1.7
        best = None
        ins = 0.45
        for cx, cy in ((x0 + ins, y0 + ins), (x1 - ins, y0 + ins), (x0 + ins, y1 - ins), (x1 - ins, y1 - ins)):
            blocked = 0
            for o in props:
                lo_, hi_ = obj_bbox(o)
                if lo_.x - 0.6 < cx < hi_.x + 0.6 and lo_.y - 0.6 < cy < hi_.y + 0.6 and hi_.z > r['floor_z'] + 0.6 and lo_.z < z + 0.2:
                    blocked += 1 + (hi_.z - lo_.z)
            score = -blocked
            if best is None or score > best[0]:
                best = (score, cx, cy)
        _, cx, cy = best
        tx, ty = x0 + x1 - cx, y0 + y1 - cy
        look(cam, (cx, cy, z), (tx, ty, r['floor_z'] + 0.9), lens=14)
        add('%02d_room_%s' % (5 + i, r['name']), 'room: %s (%s, %.0f m2)' % (r['name'], r['type'], r['area']),
            'Room %s (%s): does it look like a %s in a lived-in rural home? Any floating or sunken props, props '
            'clipping walls, blocked doorways/windows, missing wall/ceiling pieces, or see-through gaps to the outside?' % (
                r['name'], r['type'], r['type']))
    return {'renders': renders, 'look_at': look_at, 'materials': mats}


def obj_bbox(o):
    pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
    return Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))), \
        Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))


def run_props(job):
    import ho_props as P
    U.reset_scene()
    kit = json.load(open(job['kit']))
    lib = P.PropLib(job.get('assets', []), wear=kit.get('wear'), max_tris=kit.get('max_prop_tris'))
    names = []
    for room, items in kit.get('rooms', {}).items():
        for it in items:
            if it['prop'] not in names:
                names.append(it['prop'])
    # rows stacked in Z (a catalogue, props float), front view along +Y
    for nm in names:
        lib.template(nm, None)
    per_row = 8
    rows = [names[i:i + per_row] for i in range(0, len(names), per_row)]
    z = 0.0
    for row in rows[::-1]:
        x = 0.0
        rh = max(lib.report[n]['size'][2] for n in row)
        for nm in row:
            sz = lib.report[nm]['size']
            lib.place(nm, (x + max(sz[0], 1.2) / 2, 0, z + 0.35), 0.0, 'lineup')
            label(nm, (x + max(sz[0], 1.2) / 2, -0.8, z + 0.05), 0.13, color=(1, 1, 1)).rotation_euler = (math.pi / 2, 0, 0)
            x += max(sz[0], 1.2) + 0.35
        z += rh + 0.75
    bpy.data.collections['HO_TEMPLATES'].hide_render = True
    U.dress_materials_for_render(job.get('assets', []), kit.get('wear'))
    s = setup_render(1600, 16, aspect=0.6)
    world(0.9, (0.6, 0.6, 0.62))
    light('k', 'SUN', (0, 0, 10), 3.0, rot=(math.radians(55), 0, math.radians(-25)))
    bpy.context.view_layer.update()
    props = [o for o in bpy.data.objects if o.get('ho_role') == 'prop']
    lo, hi = Vector((1e9, 1e9, 0)), Vector((-1e9, -1e9, 0))
    for o in props:
        a, b = obj_bbox(o)
        lo = Vector((min(lo.x, a.x), min(lo.y, a.y), 0)); hi = Vector((max(hi.x, b.x), max(hi.y, b.y), max(hi.z, b.z)))
    c = (lo + hi) / 2; c.z = hi.z / 2
    cam = camera()
    look(cam, (c.x, lo.y - 30, c.z + 3), (c.x, 0, c.z), ortho=max(hi.x - lo.x, hi.z / 0.6) * 1.05)
    p = snap(os.path.join(job['out'], 'props_lineup.png'))
    missing = [k for k, v in lib.report.items() if v['placeholder']]
    return {'png': p, 'props': lib.report, 'missing': missing,
            'look_at': [{'png': p, 'question': 'Each prop: facing the camera (front = -Y), upright, complete (no missing doors/fabric), textured? '
                                                'Placeholders show as brown boxes.'}]}


def run_staged(job):
    """Render a staged Unity folder using ONLY its own Textures/ + materials.json (and `existing` .mat files)."""
    dest = job['dest']
    U.reset_scene()
    mj = json.load(open(os.path.join(dest, 'materials.json')))
    side = json.load(open(os.path.join(dest, job['name'] + '.house.json')))
    bpy.ops.import_scene.fbx(filepath=os.path.join(dest, mj['fbx']))
    for o in list(bpy.data.objects):   # show LOD0 only, hide colliders
        if o.type == 'MESH' and (re.search(r'_LOD[12]$', o.name) or o.name.startswith('UCX_') or o.name.endswith('_col')):
            o.hide_render = True
    um = None
    report = {'staged': [], 'existing': [], 'unresolved': [], 'missing_files': []}
    for mat in bpy.data.materials:
        n = re.sub(r'\.\d{3}$', '', mat.name)
        e = mj['materials'].get(n)
        if e is None:
            report['unresolved'].append(n); paint_pink(mat); continue
        if 'existing' in e:
            p = os.path.join(job['unity_project'], e['existing'])
            if not os.path.exists(p):
                report['missing_files'].append(e['existing']); paint_pink(mat); continue
            if um is None:
                um = U.UnityMaterials([os.path.dirname(os.path.dirname(p))])
            info = um.parse(os.path.splitext(os.path.basename(p))[0])
            U.build_render_material(mat, info); report['existing'].append(n); continue
        def f(k):
            v = e.get(k)
            if not v:
                return None
            q = os.path.join(dest, v)
            if not os.path.exists(q):
                report['missing_files'].append(v); return None
            return q
        info = {'tex': f('baseMap'), 'scale': tuple(e.get('tiling', [1, 1])), 'normal': f('normalMap'),
                'color': tuple(e.get('baseColor', [1, 1, 1, 1])), 'transparent': e.get('transparent', False),
                'cutout': e.get('alphaClip', False), 'emission': tuple(e['emissive']['color']) if e.get('emissive') else None,
                'emission_tex': f('emissive') if False else ((os.path.join(dest, e['emissive']['map'])) if e.get('emissive') and e['emissive'].get('map') else None),
                'smooth': 0.3}
        if e.get('baseMap') and not info['tex']:
            paint_pink(mat); continue
        U.build_render_material(mat, info); report['staged'].append(n)
    s = setup_render(job.get('res', 960), job.get('samples', 24))
    world(0.45, (0.35, 0.42, 0.55))
    light('ho_moon', 'SUN', (0, 0, 20), 2.2, (0.75, 0.82, 1.0), rot=(math.radians(50), 0, math.radians(35)))
    socks = {o.name: o for o in bpy.data.objects if o.name.startswith('SOCKET_')}
    for nm, o in socks.items():
        if nm.startswith('SOCKET_light_'):
            light('L_' + nm, 'POINT', o.matrix_world.translation - Vector((0, 0, 0.25)), 260, (1.0, 0.78, 0.55), size=0.15)
    lods = [o for o in bpy.data.objects if o.name.endswith('_LOD0')]
    lo, hi = U.world_bbox(lods); c = (lo + hi) / 2; size = max(hi.x - lo.x, hi.y - lo.y)
    rd = os.path.join(job['out_renders']); os.makedirs(rd, exist_ok=True)
    cam = camera(); renders = []
    rooms = [r for r in side['rooms'] if r['storey'] == 0]
    ceil = min(r['ceiling_y'] for r in rooms)
    top = hi.z + 5
    look(cam, (c.x, c.y, top), (c.x, c.y, 0), ortho=size * 1.08, clip=(top - (ceil - 0.05), top + 10))
    sun_top = light('ho_top', 'SUN', (0, 0, 30), 2.5, (1, 0.97, 0.9), rot=(math.radians(15), 0, math.radians(20)))
    renders.append({'label': 'STAGED cutaway', 'png': snap(os.path.join(rd, 'staged_cutaway.png'))})
    sun_top.hide_render = True
    d = socks['SOCKET_door_front']; dp = d.matrix_world.translation.copy()
    fwd = d.matrix_world.to_3x3() @ Vector((0, -1, 0)); fwd.z = 0; fwd.normalize()   # socket -Y (Unity +Z) = outward
    eye = dp + fwd * 3.6; eye.z = dp.z + 1.65; tgt = dp.copy(); tgt.z += 1.35
    look(cam, eye, tgt, lens=20)
    renders.append({'label': 'STAGED approach', 'png': snap(os.path.join(rd, 'staged_fp_approach.png'))})
    eye = dp + fwd * 0.1; eye.z = dp.z + 1.65; tgt = dp - fwd * 4; tgt.z = dp.z + 1.2
    look(cam, eye, tgt, lens=16)
    renders.append({'label': 'STAGED threshold', 'png': snap(os.path.join(rd, 'staged_fp_threshold.png'))})
    for r in rooms:
        x0, y0, x1, y1 = r['rect_blender']; z = r['floor_y'] + 1.7
        look(cam, (x0 + 0.45, y0 + 0.45, z), (x1 - 0.3, y1 - 0.3, r['floor_y'] + 0.9), lens=14)
        renders.append({'label': 'STAGED room ' + r['name'], 'png': snap(os.path.join(rd, 'staged_room_%s.png' % r['name']))})
    look(cam, c + Vector((size * 0.9, -size * 0.9, size * 0.5)), c, lens=28)
    renders.append({'label': 'STAGED exterior', 'png': snap(os.path.join(rd, 'staged_exterior.png'))})
    return {'renders': renders, 'materials': report}


def paint_pink(mat):
    mat.use_nodes = True
    b = mat.node_tree.nodes.get('Principled BSDF') or mat.node_tree.nodes.new('ShaderNodeBsdfPrincipled')
    b.inputs['Base Color'].default_value = (1, 0, 1, 1)
