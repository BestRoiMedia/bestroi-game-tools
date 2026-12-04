"""Blender: render a GLB orthographically from the six refsheet views, for comparison with views/*.png.
blender -b -P render_views.py -- MODEL.glb OUTDIR KIND(long|upright)
Orientation measured on a Tripo v3.1 multiview GLB (salt_iron_coachgun, 2026-11-06): after Blender's glTF import the
Tripo-front slot faces +X and Tripo-left faces +Y. For kind=long that puts the object's right side at +X and the
muzzle/nose at +Y. If renders come out rotated, fix the V tables here (check views_check.png against qa_compare.png)."""
import bpy, sys, math
from mathutils import Vector, Matrix
glb, out, kind = sys.argv[sys.argv.index("--") + 1:][:3]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)
# skip the bone-display Icosphere the glTF importer adds for rigged GLBs (it inflated the frame to 2 m)
objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and not o.name.startswith("Icosphere")]
for o in bpy.context.scene.objects:
    if o.type == "MESH" and o.name.startswith("Icosphere"): o.hide_render = True
pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
ctr = (lo + hi) / 2; ext = max(hi - lo)
sc = bpy.context.scene
sc.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items] else "BLENDER_EEVEE"
sc.render.resolution_x = sc.render.resolution_y = 768
sc.render.film_transparent = False
w = bpy.data.worlds.new("w"); sc.world = w; w.use_nodes = True
w.node_tree.nodes["Background"].inputs[0].default_value = (1, 1, 1, 1); w.node_tree.nodes["Background"].inputs[1].default_value = 1.0
sc.view_settings.view_transform = "Standard"
cam_d = bpy.data.cameras.new("c"); cam_d.type = "ORTHO"; cam_d.ortho_scale = ext * 1.1
cam = bpy.data.objects.new("c", cam_d); sc.collection.objects.link(cam); sc.camera = cam
X, Y, Z = Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))
if kind == "long":   # view: (camera direction from centre, image-up)
    V = {"right": (X, Z), "left": (-X, Z), "front": (Y, Z), "back": (-Y, Z), "top": (Z, -X), "bottom": (-Z, X)}
else:   # object faces +X (Tripo-front), its left is +Y
    V = {"front": (X, Z), "back": (-X, Z), "left": (Y, Z), "right": (-Y, Z), "top": (Z, X), "bottom": (-Z, -X)}
for name, (d, up) in V.items():
    pos = ctr + d * ext * 3
    fwd = (ctr - pos).normalized(); right = fwd.cross(up).normalized(); u = right.cross(fwd)
    m = Matrix((right, u, -fwd)).transposed().to_4x4(); m.translation = pos
    cam.matrix_world = m
    sc.render.filepath = f"{out}/{name}.png"
    bpy.ops.render.render(write_still=True)
