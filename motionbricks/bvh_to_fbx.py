# Best ROI Media: BVH (MotionBricks bakes, SOMA skeleton) -> FBX that Unreal imports as a skeletal mesh + animation.
# Unreal can't import BVH, and a skeleton needs a mesh, so each bone gets a small skinned box (a stand-in body that is
# never seen: the game retargets the animation onto its own mannequin).
#   blender --background --python bvh_to_fbx.py -- IN_DIR OUT_DIR
import sys
from pathlib import Path

import bpy
import bmesh

args = sys.argv[sys.argv.index('--') + 1:]
src, dst = Path(args[0]), Path(args[1])
dst.mkdir(parents=True, exist_ok=True)


def clear():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete()
    for block in (bpy.data.meshes, bpy.data.armatures, bpy.data.actions):
        for b in list(block):
            block.remove(b)


def stand_in_mesh(arm):
    """One 4 cm box at every bone's head, weighted 100% to that bone."""
    me = bpy.data.meshes.new('SOMA_StandIn')
    ob = bpy.data.objects.new('SOMA_StandIn', me)
    bpy.context.collection.objects.link(ob)
    bm = bmesh.new()
    for bone in arm.data.bones:
        head = arm.matrix_world @ bone.head_local
        r = bmesh.ops.create_cube(bm, size=0.04)
        for v in r['verts']:
            v.co += head
    bm.to_mesh(me)
    bm.free()
    # Vertex groups: 8 verts per bone in creation order.
    for i, bone in enumerate(arm.data.bones):
        vg = ob.vertex_groups.new(name=bone.name)
        vg.add(list(range(i * 8, i * 8 + 8)), 1.0, 'REPLACE')
    mod = ob.modifiers.new('Armature', 'ARMATURE')
    mod.object = arm
    ob.parent = arm
    return ob


for bvh in sorted(src.glob('*.bvh')):
    clear()
    # MotionBricks BVH: centimetres, Y up.
    bpy.ops.import_anim.bvh(filepath=str(bvh), global_scale=0.01, axis_forward='-Z', axis_up='Y',
                            rotate_mode='NATIVE', use_fps_scale=False, update_scene_fps=True, update_scene_duration=True)
    arm = next(o for o in bpy.context.scene.objects if o.type == 'ARMATURE')
    arm.name = 'SOMA'
    arm.data.name = 'SOMA'
    mesh = stand_in_mesh(arm)
    action = arm.animation_data.action
    action.name = bvh.stem
    # Each clip's own range at exactly 30 fps (the scene keeps the previous file's length otherwise, and Unreal
    # rejects an FBX whose timeline doesn't land on its frames).
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.0
    scene.frame_start, scene.frame_end = int(round(action.frame_range[0])), int(round(action.frame_range[1]))
    bpy.ops.object.select_all(action='DESELECT')
    arm.select_set(True)
    mesh.select_set(True)
    bpy.context.view_layer.objects.active = arm
    out = dst / f'{bvh.stem}.fbx'
    bpy.ops.export_scene.fbx(filepath=str(out), use_selection=True, object_types={'ARMATURE', 'MESH'},
                             add_leaf_bones=False, bake_anim=True, bake_anim_use_all_actions=False,
                             bake_anim_use_nla_strips=False, bake_anim_force_startend_keying=True, bake_anim_step=1.0, bake_anim_simplify_factor=0.0,
                             armature_nodetype='NULL', axis_forward='-Z', axis_up='Y', apply_unit_scale=True,
                             global_scale=1.0)
    print(f'FBX {out} frames {int(action.frame_range[1] - action.frame_range[0] + 1)} bones {len(arm.data.bones)}')
