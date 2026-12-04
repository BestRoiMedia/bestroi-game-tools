"""Blender side of model_opt.py (run through model_opt.py, not directly).
blender -b -P optimize_blend.py -- JOB.json

Takes one Tripo/Meshy model folder (pbr_model.glb and optional anim_<clip>.glb files) or a single GLB, and writes:
  OUT/<name>.fbx               one mesh, one rig, every clip as its own take (static models: mesh only)
  OUT/<name>_albedo.png        base colour (sRGB)
  OUT/<name>_normal.png        OpenGL normal map
  OUT/<name>_ms.png            Unity URP metallic/smoothness: R = metallic, A = 1 - roughness
  OUT/<name>_ao.png            occlusion (from ORM.R) when the source has one
  OUT/preview_before.png / preview_after.png, and a JSON report on stdout (line starting with REPORT ).
"""
import bpy, json, os, sys, math
import numpy as np
from mathutils import Vector

job = json.load(open(sys.argv[sys.argv.index("--") + 1]))
src, out, name = job["src"], job["out"], job["name"]
target_tris, tex = int(job["tris"]), int(job["tex"])
os.makedirs(out, exist_ok=True)
report = {"name": name, "issues": []}


def tris_of(o):
    return sum(len(p.vertices) - 2 for p in o.data.polygons)


def import_glb(path):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    return [o for o in bpy.data.objects if o not in before]


# ------------------------------------------------------------------ gather sources
bpy.ops.wm.read_factory_settings(use_empty=True)
if os.path.isdir(src):
    anims = sorted(f for f in os.listdir(src) if f.startswith("anim_") and f.endswith(".glb"))
    base_file = os.path.join(src, anims[0]) if anims else os.path.join(src, "pbr_model.glb")
else:
    anims, base_file = [], src
if not os.path.exists(base_file):
    print("REPORT " + json.dumps({"result": "FAIL", "error": f"no model in {src}"})); sys.exit(1)

objs = import_glb(base_file)
arm = next((o for o in objs if o.type == "ARMATURE"), None)
meshes = [o for o in objs if o.type == "MESH" and (arm is None or o.parent == arm or o.find_armature() == arm)]
# drop helpers Tripo leaves in rigged exports (e.g. an unskinned Icosphere)
for o in objs:
    if o.type == "MESH" and o not in meshes:
        report["issues"].append(f"dropped helper mesh {o.name}"); bpy.data.objects.remove(o)
if not meshes:
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
report["tris_before"] = sum(tris_of(m) for m in meshes)


def clip_name(fname):
    return os.path.splitext(fname)[0][len("anim_"):]


if arm is not None:
    bones = [b.name for b in arm.data.bones]
    first = arm.animation_data.action if arm.animation_data else None
    if first: first.name = clip_name(anims[0]); first.use_fake_user = True
    clips = [first.name] if first else []
    for f in anims[1:]:
        new = import_glb(os.path.join(src, f))
        a2 = next((o for o in new if o.type == "ARMATURE"), None)
        act = a2.animation_data.action if a2 and a2.animation_data else None
        if act is None or [b.name for b in a2.data.bones] != bones:
            report["issues"].append(f"skipped {f}: no action or different skeleton")
        else:
            act.name = clip_name(f); act.use_fake_user = True; clips.append(act.name)
        for o in new: bpy.data.objects.remove(o, do_unlink=True)
    report["clips"] = clips
    report["bones"] = len(bones)

# ------------------------------------------------------------------ preview helper
def bounds():
    pts = [m.matrix_world @ Vector(c) for m in meshes for c in m.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return lo, hi


def render(path):
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items] else "BLENDER_EEVEE"
    sc.render.resolution_x, sc.render.resolution_y = 640, 640
    sc.view_settings.view_transform = "Standard"
    if sc.world is None:
        sc.world = bpy.data.worlds.new("w")
    sc.world.use_nodes = True
    bg = sc.world.node_tree.nodes["Background"]; bg.inputs[0].default_value = (0.8, 0.8, 0.8, 1); bg.inputs[1].default_value = 1.0
    lo, hi = bounds(); c = (lo + hi) / 2; ext = max(hi - lo)
    cam = bpy.data.objects.get("_prevcam")
    if cam is None:
        cd = bpy.data.cameras.new("_prevcam"); cd.type = "ORTHO"
        cam = bpy.data.objects.new("_prevcam", cd); sc.collection.objects.link(cam)
    cam.data.ortho_scale = ext * 1.15
    d = Vector((1, -1, 0.5)).normalized()   # three-quarter view
    cam.location = c + d * ext * 3
    cam.rotation_euler = (c - cam.location).to_track_quat("-Z", "Y").to_euler()
    sc.camera = cam; sc.render.filepath = path
    bpy.ops.render.render(write_still=True)


if job.get("preview", True):
    render(os.path.join(out, "preview_before.png"))

# ------------------------------------------------------------------ decimate
# One texture set per model: join multiple meshes first (keeps vertex groups / skin weights).
if len(meshes) > 1:
    with bpy.context.temp_override(active_object=meshes[0], selected_editable_objects=meshes):
        bpy.ops.object.join()
    meshes = [meshes[0]]
m = meshes[0]


def px(img):
    a = np.empty(img.size[0] * img.size[1] * 4, dtype=np.float32); img.pixels.foreach_get(a)
    return a.reshape(img.size[1], img.size[0], 4)


def save(arr, fname, noncolor):
    h, w = arr.shape[:2]
    im = bpy.data.images.new(fname, w, h, alpha=True)
    if noncolor: im.colorspace_settings.name = "Non-Color"
    im.pixels.foreach_set(arr.astype(np.float32).ravel())
    im.filepath_raw = os.path.join(out, fname); im.file_format = "PNG"; im.save()
    return fname


def source_images(obj):
    found = {}
    for slot in obj.data.materials:
        if slot and slot.use_nodes:
            for n in slot.node_tree.nodes:
                if n.type == "TEX_IMAGE" and n.image:
                    nm = n.image.name.lower()
                    # check "normal" first: "NormalGL" contains the letters "orm"
                    kind = "normal" if "normal" in nm else "orm" if nm.startswith("orm") or "_orm" in nm or "metal" in nm or "rough" in nm else "color"
                    found.setdefault(kind, (n.image, n))
    return found


src_imgs = source_images(m)
report["textures_in"] = {k: list(v[0].size) for k, v in src_imgs.items()}
want = max(200, target_tris)
baked = {}
if tris_of(m) > want:
    # Collapse decimation tears Tripo's fragmented UV atlases (light speckles along seams), so the reduced mesh
    # gets a fresh unwrap and the original's colour / ORM / normal detail is baked onto it (selected-to-active).
    hi = m.copy(); hi.data = m.data.copy(); bpy.context.scene.collection.objects.link(hi)
    if arm is not None: arm.data.pose_position = "REST"
    mod = m.modifiers.new("dec", "DECIMATE"); mod.decimate_type = "COLLAPSE"
    mod.ratio = want / tris_of(m); mod.use_collapse_triangulate = True
    m.modifiers.move(m.modifiers.find("dec"), 0)   # decimate before the armature modifier
    with bpy.context.temp_override(object=m, active_object=m):
        bpy.ops.object.modifier_apply(modifier="dec")
    # fresh UVs on the low mesh
    for uv in list(m.data.uv_layers): m.data.uv_layers.remove(uv)
    m.data.uv_layers.new(name="UVMap")
    bpy.ops.object.select_all(action="DESELECT"); m.select_set(True); bpy.context.view_layer.objects.active = m
    bpy.ops.object.mode_set(mode="EDIT"); bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(60), island_margin=0.004)
    bpy.ops.object.mode_set(mode="OBJECT")
    # one bake material on the low mesh with a target image node
    bm = bpy.data.materials.new("bake"); bm.use_nodes = True
    m.data.materials.clear(); m.data.materials.append(bm)
    for poly in m.data.polygons: poly.material_index = 0
    tgt = bm.node_tree.nodes.new("ShaderNodeTexImage"); bm.node_tree.nodes.active = tgt
    sc = bpy.context.scene; sc.render.engine = "CYCLES"; sc.cycles.samples = 1; sc.cycles.device = "CPU"
    lo_, hi_ = bounds(); ext = max(hi_ - lo_)
    bk = sc.render.bake; bk.use_selected_to_active = True; bk.cage_extrusion = ext * 0.01
    bk.max_ray_distance = ext * 0.04; bk.margin = 8; bk.use_clear = True

    def bake(kind, src_kind, noncolor):
        img = bpy.data.images.new(f"bake_{kind}", tex, tex, alpha=False)
        if noncolor: img.colorspace_settings.name = "Non-Color"
        tgt.image = img
        mats = [sl for sl in hi.data.materials if sl and sl.use_nodes]
        restore = []
        if src_kind is not None:   # route the source texture straight to an emission shader
            for mt in mats:
                nt = mt.node_tree; outn = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
                old = outn.inputs["Surface"].links[0].from_socket if outn.inputs["Surface"].links else None
                em = nt.nodes.new("ShaderNodeEmission")
                srcn = next((n for n in nt.nodes if n.type == "TEX_IMAGE" and n.image == src_imgs[src_kind][0]), None)
                if srcn is None: continue
                nt.links.new(srcn.outputs["Color"], em.inputs["Color"]); nt.links.new(em.outputs[0], outn.inputs["Surface"])
                restore.append((nt, outn, old, em))
        bpy.ops.object.select_all(action="DESELECT"); hi.select_set(True); m.select_set(True)
        bpy.context.view_layer.objects.active = m
        if src_kind is not None:
            bpy.ops.object.bake(type="EMIT")
        else:
            bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT")
        for nt, outn, old, em in restore:
            nt.nodes.remove(em)
            if old is not None: nt.links.new(old, outn.inputs["Surface"])
        return img

    if "color" in src_imgs: baked["color"] = bake("color", "color", False)
    if "orm" in src_imgs: baked["orm"] = bake("orm", "orm", True)
    baked["normal"] = bake("normal", None, True)
    bpy.data.objects.remove(hi, do_unlink=True)
    if arm is not None: arm.data.pose_position = "POSE"
    report["baked"] = True
report["tris_after"] = tris_of(m)

# ------------------------------------------------------------------ textures
imgs = baked if baked else {k: v[0] for k, v in src_imgs.items()}
files = {}
for kind, img in imgs.items():
    if img.size[0] > tex or img.size[1] > tex:
        img.scale(tex, tex)
    a = px(img)
    if kind == "color":
        a[..., 3] = 1.0; files["albedo"] = save(a, f"{name}_albedo.png", False)
    elif kind == "normal":
        a[..., 3] = 1.0; files["normal"] = save(a, f"{name}_normal.png", True)
    else:  # glTF ORM: R occlusion, G roughness, B metallic
        ms = np.zeros_like(a); ms[..., 0] = a[..., 2]; ms[..., 3] = 1.0 - a[..., 1]
        files["ms"] = save(ms, f"{name}_ms.png", True)
        ao = np.ones_like(a); ao[..., 0] = ao[..., 1] = ao[..., 2] = a[..., 0]
        if float(a[..., 0].min()) < 0.98: files["ao"] = save(ao, f"{name}_ao.png", True)
report["textures_out"] = files
if "albedo" not in files: report["issues"].append("no base colour texture found")

# final material on the low mesh, wired to the saved files (used by the preview; Unity builds its own from the PNGs)
fm = bpy.data.materials.new(f"{name}_mat"); fm.use_nodes = True; nt = fm.node_tree
bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
def tex_node(fname, noncolor):
    n = nt.nodes.new("ShaderNodeTexImage"); n.image = bpy.data.images.load(os.path.join(out, fname))
    if noncolor: n.image.colorspace_settings.name = "Non-Color"
    return n
if "albedo" in files: nt.links.new(tex_node(files["albedo"], False).outputs["Color"], bsdf.inputs["Base Color"])
if "ms" in files:
    t = tex_node(files["ms"], True); sep = nt.nodes.new("ShaderNodeSeparateColor"); inv = nt.nodes.new("ShaderNodeMath")
    inv.operation = "SUBTRACT"; inv.inputs[0].default_value = 1.0
    nt.links.new(t.outputs["Color"], sep.inputs[0]); nt.links.new(sep.outputs[0], bsdf.inputs["Metallic"])
    nt.links.new(t.outputs["Alpha"], inv.inputs[1]); nt.links.new(inv.outputs[0], bsdf.inputs["Roughness"])
if "normal" in files:
    nm_ = nt.nodes.new("ShaderNodeNormalMap"); nt.links.new(tex_node(files["normal"], True).outputs["Color"], nm_.inputs["Color"])
    nt.links.new(nm_.outputs[0], bsdf.inputs["Normal"])
m.data.materials.clear(); m.data.materials.append(fm)

if job.get("preview", True):
    render(os.path.join(out, "preview_after.png"))
if bpy.data.objects.get("_prevcam"): bpy.data.objects.remove(bpy.data.objects["_prevcam"])

# ------------------------------------------------------------------ export
bpy.ops.object.select_all(action="DESELECT")
for m in meshes: m.select_set(True)
if arm is not None:
    arm.select_set(True)
    if arm.animation_data: arm.animation_data.action = None
fbx = os.path.join(out, f"{name}.fbx")
bpy.ops.export_scene.fbx(filepath=fbx, use_selection=True, object_types={"ARMATURE", "MESH"},
                         apply_scale_options="FBX_SCALE_UNITS", axis_forward="-Z", axis_up="Y",
                         add_leaf_bones=False, bake_anim=arm is not None, bake_anim_use_all_actions=True,
                         bake_anim_use_nla_strips=False, bake_anim_simplify_factor=0.5,
                         path_mode="STRIP", embed_textures=False, mesh_smooth_type="FACE")
report["fbx"] = fbx
report["fbx_mb"] = round(os.path.getsize(fbx) / 1048576, 2)
report["result"] = "WARN" if report["issues"] else "PASS"
print("REPORT " + json.dumps(report))
