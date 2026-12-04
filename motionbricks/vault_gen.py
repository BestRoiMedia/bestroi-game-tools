# Best ROI Media: bake MotionBricks (NVlabs) Smart Primitive interactions to BVH, headless.
#
# Runs MotionBricks' own demo runtime (Scene Preview's character, state machine and Smart Primitive behaviours) without
# a window: the SOMA character runs at one Smart Primitive from a few metres back at a chosen speed, auto-interacts
# (vault, jump, duck...) and keeps going; every frame at 30 fps is recorded and written as a BVH (SOMA skeleton,
# centimetres, Y up, the same layout as MotionBricks' own BVH clips).
#
# Run from the motionbricks repository root (needs its uv environment and an NVIDIA GPU):
#   uv run python <path>/vault_gen.py --primitive jump_0_75m --out <OUT_DIR> --speeds 0.45,0.7,1.0
# Licence notes: MotionBricks code is Apache-2.0, its models are under the NVIDIA Open Model Agreement. The target
# poses inside the bundled Smart Primitives are sampled from NVIDIA's evaluation-licensed sample clips, so bakes made
# from the bundled primitives are for evaluation; shipping needs primitives authored from our own poses.
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

REPO = Path.cwd()
sys.path.insert(0, str(REPO))

import numpy as np  # noqa: E402
import warp as wp  # noqa: E402

from motionbricks.model.contract import ModelRig  # noqa: E402
from motionbricks.model.soma.contract import SOMA_N1_FP32_ONNX_PATH  # noqa: E402
from motionbricks.model.soma.engine import MotionBricksSOMAEngine  # noqa: E402
from motionbricks.runtime.smart_primitive import InteractionBox, compute_interaction_box_overlaps  # noqa: E402

from app.runtime.common.io.smart_primitive_document import SmartPrimitiveAssetPool  # noqa: E402
from app.runtime.common.motion import LocomotionCommand  # noqa: E402
from app.runtime.common.rig import ASSETS_ROOT, load_rig_assets, model_to_runtime  # noqa: E402
from app.runtime.common.smart_primitive_behaviors import behavior_types  # noqa: E402
from app.runtime.soma.character import SOMACharacter  # noqa: E402

FPS = 30.0


def quat_to_matrix(q):
    x, y, z, w = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def matrix_to_zxy(m):
    """Euler angles (degrees) for BVH 'Zrotation Xrotation Yrotation': R = Rz(z) Rx(x) Ry(y)."""
    x = math.asin(max(-1.0, min(1.0, m[2, 1])))
    if abs(m[2, 1]) < 0.9999:
        z = math.atan2(-m[0, 1], m[1, 1])
        y = math.atan2(-m[2, 0], m[2, 2])
    else:
        z = math.atan2(m[1, 0], m[0, 0])
        y = 0.0
    return math.degrees(z), math.degrees(x), math.degrees(y)


def transform_mul(a, b):
    """(pos, quat) composition a * b, quats xyzw."""
    pa, qa = a
    pb, qb = b
    ra = quat_to_matrix(qa)
    return pa + ra @ pb, quat_mul(qa, qb)


def quat_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return np.array([aw * bx + ax * bw + ay * bz - az * by,
                     aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw,
                     aw * bw - ax * bx - ay * by - az * bz])


def quat_inv(q):
    return np.array([-q[0], -q[1], -q[2], q[3]])


def write_bvh(path, names, parents, ref, frames_pos, frames_rot, scale=100.0):
    """Write a BVH with an axis-aligned rest pose, as BVH expects (no rest rotations).

    SOMA's rest pose carries a rotation per joint, so offsets and channels are converted: with R_i the joint's rest
    rotation in model space (forward kinematics of the reference pose), each OFFSET is R_parent * t_i and each frame's
    channel is Q_i = R_parent * L_i * R_i^-1 (root: L_root * R_root^-1), where L are the pose's local rotations. The
    BVH skeleton then stands in SOMA's true rest pose and plays the same motion.
    """
    n_j = len(names)
    rest_rot = [None] * n_j
    for i in range(n_j):
        q = np.array(ref[i][3:7])
        rest_rot[i] = q if parents[i] < 0 else quat_mul(rest_rot[parents[i]], q)
    offsets = []
    for i in range(n_j):
        t = np.array(ref[i][:3])
        offsets.append(np.zeros(3) if parents[i] < 0 else quat_to_matrix(rest_rot[parents[i]]) @ t)
    # The rest pose stands at the clip's starting hip height (SOMA's own rest has the hips at the origin). Retargeters
    # scale hip travel by rest hip height, so a zero there blows the motion up; root channels stay absolute.
    offsets[0] = np.array([0.0, float(frames_pos[0][1]), 0.0])
    children = {i: [] for i in range(n_j)}
    for i, p in enumerate(parents):
        if p >= 0:
            children[p].append(i)
    order = []
    lines = ['HIERARCHY']

    def emit(i, depth):
        ind = '\t' * depth
        off = offsets[i] * scale
        lines.append(f'{ind}{"ROOT" if parents[i] < 0 else "JOINT"} {names[i]}')
        lines.append(f'{ind}{{')
        lines.append(f'{ind}\tOFFSET {off[0]:.4f} {off[1]:.4f} {off[2]:.4f}')
        if parents[i] < 0:
            lines.append(f'{ind}\tCHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation')
        else:
            lines.append(f'{ind}\tCHANNELS 3 Zrotation Xrotation Yrotation')
        order.append(i)
        if children[i]:
            for c in children[i]:
                emit(c, depth + 1)
        else:
            lines.append(f'{ind}\tEnd Site')
            lines.append(f'{ind}\t{{')
            lines.append(f'{ind}\t\tOFFSET 0.0 0.0 0.0')
            lines.append(f'{ind}\t}}')
        lines.append(f'{ind}}}')

    emit(0, 0)
    n = len(frames_rot)
    lines += ['MOTION', f'Frames: {n}', f'Frame Time: {1.0 / FPS:.6f}']
    inv_rest = [quat_inv(r) for r in rest_rot]
    for f in range(n):
        vals = []
        for i in order:
            local = frames_rot[f][i]
            if parents[i] < 0:
                p = frames_pos[f] * scale
                vals += [p[0], p[1], p[2]]
                q = quat_mul(local, inv_rest[i])
            else:
                q = quat_mul(quat_mul(rest_rot[parents[i]], local), inv_rest[i])
            vals += list(matrix_to_zxy(quat_to_matrix(q)))
        lines.append(' '.join(f'{v:.5f}' for v in vals))
    Path(path).write_text('\n'.join(lines) + '\n')


def run(primitive: str, speed: float, max_speed: bool, out_dir: Path, engine, assets, run_up: float = 6.0):
    """One bake: the character runs at the primitive (placed at the origin, facing it) and through it."""
    asset_pool = SmartPrimitiveAssetPool(assets.clip_registry, assets.reference_pose, assets.model_to_runtime)
    reference = f'../smart_primitives/soma/{primitive}.smart_primitive.json'
    scene_dir = ASSETS_ROOT / 'scenes'
    ref_path = (scene_dir / reference).resolve()
    asset_pool.load(str(ref_path))
    behavior = behavior_types()['VelocityMatchingSequenceBehavior']
    runtime = asset_pool.instantiate(str(ref_path), behavior)
    # The gym scenes turn these primitives -90 deg about Z and run the character along +X at them.
    yaw = -math.pi / 2
    root_xf = wp.transform(wp.vec3(0.0, 0.0, 0.0), wp.quat(0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2)))
    runtime.set_node_world_transform(0, root_xf, stream=engine.stream)
    start = wp.transform(wp.vec3(-run_up, 0.0, 0.0), wp.quat_identity())
    character = SOMACharacter(engine, asset_pool=asset_pool, initial_transform=start)
    machine = character.state_machine
    machine.interaction_state.prepare(character, runtime)
    boxes = wp.empty(max(1, runtime.interaction_box_count), dtype=InteractionBox, device=engine.device)
    overlaps = wp.empty(max(1, runtime.interaction_box_count), dtype=wp.int32, device=engine.device)

    facing = np.array([1.0, 0.0, 0.0])
    poses, interacting_frames = [], []
    started = finished = False
    after = 0
    for frame in range(int(FPS * 14)):
        cmd = LocomotionCommand(facing_direction=facing, movement=facing * speed, use_max_speed=max_speed, requested_mode=None)
        character.step(1.0 / FPS, cmd)
        poses.append(character.current_pose.numpy().copy())
        interacting_frames.append(machine.is_interacting)
        if not started:
            runtime.get_world_interaction_boxes(boxes[:runtime.interaction_box_count], stream=engine.stream)
            compute_interaction_box_overlaps(boxes[:runtime.interaction_box_count], character.probe_box, overlaps[:runtime.interaction_box_count], engine.stream)
            if np.any(overlaps.numpy()[:runtime.interaction_box_count]):
                machine.start_interaction(character, runtime)
                started = True
                start_frame = frame
        elif not machine.is_interacting:
            finished = True
        if finished:
            after += 1
            if after > FPS * 1.0:
                break
    engine.synchronize()
    if not started:
        print(f'BAKE {primitive} speed {speed}: never reached the interaction box')
        return None
    return poses, start_frame, interacting_frames


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--primitive', default='jump_0_75m')
    ap.add_argument('--speeds', default='0.45,0.7,1.0')
    ap.add_argument('--out', default=os.environ.get('PC_MOTIONBRICKS_OUT', './motionbricks_out'))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    wp.init()
    wp.set_device('cuda:0')
    assets = load_rig_assets(ModelRig.SOMA)
    skeleton = assets.model.skeleton
    names = list(skeleton.joint_names)
    parents = [skeleton.joint_parent(i) for i in range(skeleton.num_joints)]
    ref = skeleton.reference_local_transforms.numpy()
    ref_pos = np.array([r[:3] for r in ref])
    to_runtime = model_to_runtime(ModelRig.SOMA)
    tr = np.array(to_runtime)
    m2r = (tr[:3], tr[3:7])
    m2r_inv_q = quat_inv(m2r[1])
    m2r_inv = (-(quat_to_matrix(m2r_inv_q) @ m2r[0]), m2r_inv_q)
    report = []
    with MotionBricksSOMAEngine(SOMA_N1_FP32_ONNX_PATH, model_to_runtime=to_runtime) as engine, wp.ScopedStream(engine.stream):
        for spec in args.speeds.split(','):
            max_speed = spec.endswith('!')
            speed = float(spec.rstrip('!'))
            res = run(args.primitive, speed, max_speed, out, engine, assets)
            if not res:
                continue
            poses, start_frame, inter = res
            # Root back to model space (Y up), the BVH clips' space; other joints are local and unchanged.
            fpos, frot = [], []
            for p in poses:
                root = (p[0][:3], p[0][3:7])
                mp, mq = transform_mul(m2r_inv, root)
                fpos.append(mp)
                rots = [q[3:7] for q in p]
                rots[0] = mq
                frot.append(rots)
            name = f'{args.primitive}_speed{speed:.2f}{"_max" if max_speed else ""}'
            # The game wants the move, not the run-up: from 0.6 s before the interaction to 0.8 s after it.
            a = max(0, start_frame - int(0.6 * FPS))
            b = min(len(poses), start_frame + int(sum(inter)) + int(0.8 * FPS))
            write_bvh(out / f'{name}.bvh', names, parents, ref, fpos[a:b], frot[a:b])
            root_path = np.array([p[0][:3] for p in poses])
            report.append({'name': name, 'frames': len(poses), 'kept_frames': [a, b], 'interaction_start_frame': start_frame,
                           'interaction_frames': int(sum(inter)), 'root_start': root_path[0].round(3).tolist(),
                           'root_end': root_path[-1].round(3).tolist(), 'max_root_height': float(root_path[:, 2].max())})
            print(f'BAKE {name}: kept frames {a}-{b} of {len(poses)}, interaction from frame {start_frame} for {sum(inter)} frames, '
                  f'root {root_path[0].round(2)} -> {root_path[-1].round(2)}, max hip height {root_path[:, 2].max():.2f} m')
    (out / f'{args.primitive}_report.json').write_text(json.dumps({'joints': names, 'bakes': report}, indent=1))
    print('BAKE joints:', len(names), names[:12])


if __name__ == '__main__':
    main()
