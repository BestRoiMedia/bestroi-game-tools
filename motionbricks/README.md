# MotionBricks bakes (NVIDIA NVlabs/motionbricks)

MotionBricks is NVIDIA's real-time generative motion model (SIGGRAPH 2026). It generates motion between context poses
and target poses. "Smart Primitives" place target poses around an object, which gives vaults, ducks, jumps and sits.
We use it **offline as a clip generator**: bake moves to BVH, convert to FBX, retarget onto the game mannequin, then
check them like any other clip.

**Setup (Windows desktop, NVIDIA GPU).** The repo is in `<PC_AI_ROOT>\motionbricks`, cloned at v0.2.0 with `git lfs pull`
and `python -m uv sync`. The first run builds a TensorRT plan, which takes a few minutes; later runs reuse it.

**Pipeline**
1. Bake. Run this from `<PC_AI_ROOT>\motionbricks`:
   `python -m uv run python vault_gen.py --primitive jump_0_75m --speeds 0.6,1.0,1.0! --out <OUT_DIR>`
   - It runs MotionBricks' own runtime headless. The character runs at the primitive from 6 m back; a speed ending
     in `!` means a full sprint.
   - It records every frame at 30 fps and keeps 0.6 s before the move to 0.8 s after it.
   - The BVH it writes uses SOMA's true rest pose, converted to BVH's no-rest-rotation form (self-tested to 1e-15),
     standing at the clip's hip height so retargeters scale hip travel correctly.
2. Convert to FBX:
   `blender --background --python bvh_to_fbx.py -- <OUT_DIR> <OUT_DIR>/fbx`
   - Each bone gets a stand-in box mesh, because Unreal needs a mesh to make a skeleton.
   - Each clip is exported at exactly 30 fps over its own frame range. Unreal rejects the clip otherwise.
3. Import and retarget in Unreal: Conspiracy Run `ue/tools/import_motionbricks.py`, run with
   `tools/cr.sh pyed import_motionbricks.py`.
   - It builds an IK rig for SOMA automatically. Unreal's auto-characterisation maps the hips root plus spine, head,
     arm, leg and finger chains.
   - It builds a retargeter onto the mannequin. Unreal 5.8 retargeters are an op stack, so it adds the default ops;
     a new retargeter has none and outputs the rest pose.
   - It retargets the clips into `/Game/CR/Animation/MotionBricks/` and lists them as `Eval.MotionBricks.*` rows in
     the animation map.
4. Check: `tools/cr.sh reel 'Eval.MotionBricks' '-CRReelYaw=0 -CRReelT=2.6+3.0+3.3+3.7'`. The reel draws the
   obstacle under each clip and photographs it side-on.

**Licence.**
- MotionBricks code is Apache-2.0. The models are under the NVIDIA Open Model Agreement, which per its README
  allows commercial use; read the agreement before shipping.
- The bundled Smart Primitives' target poses come from NVIDIA's evaluation-only sample clips. Bakes made from them
  are for evaluation and must not ship.
- To ship, author primitives from our own poses: take them from our mocap packs, retargeted onto SOMA.
