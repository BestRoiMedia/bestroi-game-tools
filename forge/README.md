# Forge

Native C++20 and Apple Metal 3D authoring compiler built strictly for AI agents—no Blender, no Python, no GUI state. Forge compiles declarative `.forge` recipes with dimensional units, ergonomic/carpentry standard libraries (`human.*`, `joinery.*`, `profiles.*`), named oriented sockets, parametric weathering, volume-conserving Voronoi destruction, **Jolt Physics** (rigid stability/articulation, `CharacterVirtual` playability, and XPBD soft-body cloth draping), **`xatlas`** UV unwrapping + MikkTSpace tangents, **Metal hardware-raytraced PBR texture baking, layered material synthesis & external GLB GPU texture re-projection**, **multi-archetype geodesic voxel auto-rigging + 5-finger contact grasp**, **sparse glTF 2.0 facial morph targets**, **XPBD secondary cape/hair bone chains**, **procedural creature gaits**, and **cross-skeleton humanoid motion retargeting** with analytical 2-bone IK.

## Build & Verify

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 8
ctest --test-dir build --output-on-failure
build/forge run examples/living_kenshi_entity.forge --out /tmp/forge-review/kenshi
build/forge run examples/volumetric_shrine_sanctum.forge --out /tmp/forge-review/sanctum
build/forge run examples/armored_warlord.forge --out /tmp/forge-review/warlord
build/forge run examples/quadruped_wolf_shrine.forge --out /tmp/forge-review/wolf_shrine
build/forge bundle examples/weathered_pillar.forge --out /tmp/forge-review/pillar_bundle
```

Mac: Apple Clang, Metal (with hardware raytracing) and Apple frameworks; `libcurl` for native HTTPS. CMake fetches pinned Manifold v3.5.5 (Apache-2.0), Jolt Physics v5.2.0 (MIT), `meshoptimizer` v0.22 (MIT), `xatlas` (MIT), `cgltf` v1.15 (MIT) and `nlohmann/json` 3.11.3 (MIT).

Volumetric stone authoring is available as `stone([1m, 70cm, 80cm], seed: 227,
detail: 20mm, weathering: 0.9)`. It combines fracture planes with deterministic
surface erosion and fissures, then extracts a closed native solid. Dimensions,
voxel allocation and cuts are validated. It works with normal sockets,
constraints, cached recipes and exporters; see `examples/eroded_granite.forge`.

## Calling Forge from an AI agent

Launch `build/forge` with no arguments and send one JSON object per line on stdin.
Each request receives one JSON line on stdout. Keep the process open across edits to
reuse named meshes and their measurements. Any agent that can run a local process
can use this interface.

```jsonl
{"cmd":"hello","fields":["/commands"]}
{"cmd":"check","recipe":"examples/weathered_pillar.forge","fields":["/asset","/total_triangles"],"request_id":"pillar"}
```

The second reply is `{"fields":{"/asset":"weathered_pillar","/total_triangles":172},"ok":true,"request_id":"pillar"}`.
Omit `fields` for the complete report. Failed checks always return their diagnostics.
Use `explain` to inspect a recipe's declarations before building geometry. [Agent protocol](LANGUAGE.md#agent-sessions)

To check a visual edit against an accepted capture on macOS, render the same
camera and animation time and compare the two saved PNGs. Orange pixels in the
optional overlay show where the frames differ. [Saved frame comparison](LANGUAGE.md#saved-frame-comparison)

```sh
build/forge compare-frames accepted.png candidate.png --out changes.png
```

For a landscape with moving grass, add `wind breeze direction 1 0.28 strength 0.7`
to its land recipe. Use `land capture --stationary` for a fixed-camera movie,
or `--walk` to see the gusts along a route. [Landscape authoring and capture](land/LANGUAGE.md)

## Core AI-Native Capabilities (Forge 0.9)

-4. **Native Polygon-Free Mathematical Anatomy Layer (`FANA 0.1` — `forge anatomy`, `forge_fana`, [ANATOMY.md](ANATOMY.md))**
   - **100% Polygon-Free Core (`triangles == 0`, `vertices == 0`)**: Implements `specs/anatomy-v1/` (`1,312`-slot `FANA_REGISTRY 0.1`, `206`-bone adult blueprint, `22` typed SI mathematical families) directly in C++20 and Apple Metal compute (`AnatomyFields.metal`), with `< 5e-8 m` CPU/GPU field parity and zero mesh libraries linked into `libforge_anatomy.a`.
   - **Authoritative Frames, Cavities, Spherical Lids & Held-Out Likeness**: Enforces `+X`=subject left, `+Y`=up, `+Z`=posterior, $\det(R)=+1$, and $d_{\text{clear}}(\mathbf{x})=d_{\text{body}}(\mathbf{x})-c$; builds $C^2$ Bishop-transported Fourier lofts, $G^1$-stitched trimmed bicubic charts, refractive cornea/iris/open-pupil globes wrapped by spherical-contact eyelids, coupled TMJ jaw depression+condylar glide, open nostril/oral/ear-canal cavities, and held-out `three-quarter` silhouette fitting (`IoU ~ 0.90`).
   - **20-Digit Body, $\det(F)>0$ Muscle Quadrature, Pulley Tendons & Samurai Cloth**: Instantiates 5 articulated fingers/hand (thumb CMC saddle opposition) + 5 toes/foot + 20 nail plates, 3D Gauss-quadrature volume-conserving muscles ($|\Delta V|/V_0 < 10^{-8}$), obstacle-wrapped tendons, socket-anchored `kimono_gi` + `hakama` + `obi` + rigid `sode_armor`, immutable `diff` transactions, and native `AVFoundation` H.264 `.mp4` captures with fixed `sim_dt`.

-3. **Multi-Panel Studio Clay Sheet-to-Sculpt Reconstruction (`SheetReconstruct.cpp`, `forge reconstruct`, `reconstruct_sheet`)**
   - **Zero-Boilerplate ImageGen Contact-Sheet Ingestion**: Automatically detects vertical divider rules in `1xN` turnaround sheets (`[Front | 90° Profile | 3/4 | Low-Angle 3/4]`) and `1xN` macro detail sheets (`[Eyes/Glabella | Profile Nose/Lips | 3/4 Jaw/Neck | Ear]`), strips linear studio vignettes, and classifies view roles without manual cropping.
   - **3D Craniofacial/Pinna SDF + Screened-Poisson SfS Sculpting**: Combines smooth 512-row coronal/sagittal/oblique `3/4` silhouettes (`FrontIoU > 0.94`, `SideIoU > 0.95`, `3/4 IoU > 0.92`) with an image-locked 3D craniofacial & sculpted external ear (helix, antihelix, tragus, concha cavum) SDF, NCC-aligned macro patch fusion, Kuhn Marching Tetrahedra (`watertight == true`), and sub-pixel Screened-Poisson Shape-from-Shading micro-relief.
   - **1-Line CLI, `.forge` Op & `bio_entity` Head Grafting**: Run `forge reconstruct turnaround.jpg --details details.jpg --out out_dir`, declare `reconstruct_sheet(...)` with `require sheet_fidelity(bust) <= 0.12` and `inspect sheet_compare`, or pass `head_sheet` / `detail_sheet` directly to `bio_entity(...)` to graft the reconstructed head onto a living 4D character.

-2. **Inverse Character Reconstruction, Fine Sculpting & Automatic Visual Review (`CharacterVision.cpp`, `BioEntity.cpp`, `Atmosphere.mm`)**
   - **Reference Analysis & Uncertainty Tracking**: Extracts silhouette contours, medial-axis anatomical landmarks (`crown`, `eyes`, `chin/neck`, `shoulders`, `waist/obi`, `hips`, `knees`, `ankles`), semantic skin/garment/hair layer masks, camera perspective (`fov`, `yaw`, `elevation`), and explicit `uncertain_regions`.
   - **Consistent Multi-View Reconstruction (`require view_consistency() <= 0.06`)**: Carves a 3D visual-hull occupancy & confidence volume across `front`/`side`/`back`/`closeup` references and flags cross-view height/breadth contradictions.
   - **Image-Driven Inverse Shape Fitting (`fit_reference`, `require reference_fit(...)`)**: `nvdiffrec`-inspired perspective silhouette IoU + contour-span coordinate optimizer tuning `shoulder_scale`, `hip_scale`, `head_scale`, `garment_flare`, and `build`.
   - **Intrinsic Appearance Delighting (`appearance_from`)**: Strips baked directional shadows & specular glints via smooth illumination-envelope separation to recover diffuse skin, garment, and hair PBR albedos without double-shadowing.
   - **Fine Anatomical Sculpting & Protected Regions (`anatomy { ... }`)**: Two-level manifold facial refinement + $C^2$ Wendland RBF controls (`eyelids`, `lips`, `cheekbones`, `nose`, `jaw`, `ears`), **10 closed watertight articulated fingers**, `muscle_tone` vs `subcutaneous_fat`, and locked `protected_regions`.
   - **Seamed Garments, Groomed Hair Clumps & Topology-Locked 4D Performance**: Stitched `eri` kimono collar lapel welts, `obi_tension` gather folds, 7-pleat `hakama`, `hair_density`/`hair_direction` strand clumps, and **100% invariant vertex & triangle topology** across all poses and timestamps.
   - **Automatic Visual Review (`inspect review`)**: Emits `review_closeups.png` (macro face, 5-finger hand grip, garment seams), `review_motion_strip.png` (4-pose deformation test), `review_reference_match.png`, and `review_diagnostics.json` with ranked `actionable_revisions`.

-1. **The 4D Living Entity Engine (`bio_entity` — `BioEntity.cpp`, `Atmosphere.mm`)**
   - Replaces dead static polygon character rigs with a continuous 4-layer coupled biological & physical system evaluated at any timestamp `t` (`capture animation`):
     1. **Volumetric Isochoric Musculo-Skeletal SDF**: 38 anatomical muscle & bone tapered volumes conserving exact volume under contraction ($\Delta V = 0$, $r' = r_0 \sqrt{L_0 / L}$), whole-body **Zero-Moment-Point (ZMP)** counterbalance, sculpted orbital eye sockets, surfaced via Kuhn 6-tetrahedra Marching Tetrahedra + Taubin fairing (`bodyWatertight == true`).
     2. **Neuro-Motor & Autonomic Nervous System**: Cardio-respiratory ribcage/clavicular breathing (`exertion`), $1/f$ postural sway, minimum-jerk fixation micro-saccades, exact **binocular vergence** onto `gaze_target`, 35% upper-eyelid vertical pitch tracking, spontaneous asymmetric `140ms` blinks, and VOR cervical head turn.
     3. **Zero-Penetration Tailored Garments + Principal-Strain Wrinkles**: Separate physical shells (`tunic`, `gi_hakama`, `haori_cloak`) sliding strictly outside the live musculo-skeletal SDF (`garmentSkinPenetrationM == 0`) with transverse compression-strain buckling folds (`lambda < 0.99`).
     4. **Guide-Strand Hair Groom + Biological Optics**: Scalp-rooted 3D tapered strand locks (`topknot`, `flowing`, `windswept`, `short_cropped`) colliding against the body SDF + **dermal hemoglobin subsurface wrap scatter**, **wet corneal tear-film catchlights**, and **anisotropic Marschner/Kajiya-Kay dual-lobe hair sheen**, gated by `require bio_plausibility(node) <= 0` and exported with a `.fent.json` 4D entity genome.

0. **Ray-Marched Participating Media, Inverse Cinematography, Mathematical Micro-Geometry & Machine Perception Tensors (`Atmosphere.mm`, `FieldGeometry.cpp`, `SpectralAnalysis.cpp`)**
   - **`atmosphere { ... }` + `inspect cinematic`**: Heterogeneous 3D curl-advected participating fog/incense, hardware BVH volumetric shadow-ray **crepuscular god-rays**, anisotropic Henyey-Greenstein Mie scattering, **1-bounce path-traced indirect GI**, Planckian blackbody Kelvin emitters, HDR bloom, and AgX chroma-preserving tonemapping.
   - **Inverse Radiometric Lighting Solver (`require lighting_quality() <= 0`)**: Optimizes hemisphere key/rim directions, color temperatures, and radiances to satisfy mathematical lit-to-shadow contrast ratios and figure-ground silhouette Weber contrast without manual light dragging.
   - **Continuous Mathematical Micro-Geometry (`displace`)**: Watertight-preserving Nyquist-adaptive subdivision + Swift-Hohenberg icosahedral Turing `reaction_diffusion`, Worley $F_2-F_1$ `cellular_cracks`, `strata_erosion`, architectural `fluted` grooves, and helical diamond `tsuka_wrap`.
   - **Machine Perception Tensor & $1/f^\beta$ Detail Law (`inspect perceive` + `require detail_spectrum() <= 0`)**: Emits `[AgX Beauty | Ansel Adams Zones 0–X Exposure | Optical Depth tau & Silhouette Readability | 2D Laplacian 1/f^beta Macro/Meso/Micro Spectrum]` + `perception.json`, numerically rejecting raw un-beveled 90° CG boxes or un-rested noise soup.

1. **Multi-Archetype Auto-Rigging, Articulated 5-Finger Grasp & Procedural Gaits (`Rigging.cpp`, `CreatureRig.cpp`)**
   - `auto_rig(..., archetype: "auto" | "humanoid" | "quadruped" | "winged" | "arachnid", hands: "wrist" | "articulated")` classifies creature topology from 3D occupancy + ground-contact clusters, fits full skeletal hierarchies (including 30-bone 5-finger articulated hands), and binds 4-influence weights via **interior-voxel Dijkstra** (`require rig_integrity(x) <= 0`).
   - `grip(rig, hand: "right", target: katana, style: "power" | "pinch" | "fist" | "relaxed")` curls phalanges analytically until surface contact (`require grip_quality(x) <= 2mm`).
   - `gait(rig, style: "walk" | "trot" | "gallop" | "crawl" | "flap")` synthesizes phase-coupled cyclic creature/humanoid locomotion with exact floor-clearance clamping.

2. **Parametric Facial Morph Targets → Sparse glTF 2.0 Accessors (`Morphs.cpp`)**
   - `facial_morphs(node, preset: "expressions" | "visemes" | "arkit" | "combat")` evaluates $C^2$ Wendland RBF anatomical fields on the head while strictly isolating rigid visor/helmet/eyeball/teeth materials (`rigidLeakVertices == 0`, `require morph_integrity(x) <= 0`) and exports compact glTF 2.0 `accessor.sparse` targets.

3. **Jolt XPBD Cloth Draping & Baked Secondary Bone Chains (`SecondarySim.cpp`)**
   - `drape(cloth, collider: altar, pin: "top_edge", wind: [...])` runs deterministic 60 Hz Jolt XPBD soft-body simulation at compile time (`require drape_quality(x) <= 4mm`).
   - `secondary_motion(rig, part: cape, attach_bone: "Spine1", segments: 5, wind: [...])` simulates XPBD spring chains + character-limb capsule collision and bakes joint rotations directly into standard glTF 2.0 skeletal keyframes—playable in any engine with zero custom cloth runtime.

4. **Composable Raytraced PBR Baker, Auto-Sized Atlases & External GLB Re-Projection (`Baker.mm`, `Materials.cpp`)**
   - `material NAME { substrate ... pattern "damascus"|"scales"|"hammered"|"ashlar"|"lacquer" seam_wear ... cavity_patina ... emissive ... }` compiles into Metal hardware raytracing (`baseColor.png`, MikkTSpace `normal.png`, `orm.png`, optional `emissive.png`) on a single atlas auto-sized (`512`–`4096`) from style texel density, gated by `require pbr_valid() <= 0`.
   - `import(..., reproject_pbr: true)` and `forge rebake IN.glb` GPU-raytrace external textured GLBs onto clean `xatlas` UVs while calibrating physically plausible PBR channels.

See [LANGUAGE.md](LANGUAGE.md) for full syntax and CLI reference.

## Governance & Verification Boundary

- Passing numeric spatial, physics, UV, calisthenics, grip, morph, drape, PBR calibration, and motion-quality gates filters broken geometry/motion before vision review, while `visual_approval` remains `false` until inspected in game context.
