# Forge validation (0.1 – 0.9)

Implemented and exercised on Mitch's Apple Silicon Mac (Apple M5 Max), 2026-11-26. Forge's runtime uses C++20, Jolt Physics (including XPBD `SoftBodySharedSettings`), `meshoptimizer`, `xatlas`, `cgltf`, Manifold, plus native Metal (including `<metal_raytracing>` hardware BVH acceleration structures and polygon-free `AnatomyFields.metal` compute raymarching) and Apple image/video API bridges. No Blender, Python subprocess, or human GUI appears in the Forge sources or build targets.

## Landscape wind and feature pass, 2026-11-27

The Release build passed all 17 Forge suites and the 11 shipped asset recipes passed all 40 declared assertions. The Dojo passed all seven game suites. The native review clips use the original Dojo countryside, its material samples and a fixed camera. Each clip contains 120 frames at 1280 × 720 and 24 fps.

| Area | Observed result |
|---|---|
| Landscape and capture | With wind strength 0 and 0.86, the opening PNGs matched in all 921,600 pixels. At 1.5 seconds, 375,673 pixels changed by more than eight channel levels, with zero differences in the 450 × 120 sky sample. Native render tests checked pinned roots, rigid scenery and repeatability after seeking backwards. Wind moves grass, herbs and seed heads. Trees and exported GLBs retain the rest pose. |
| Modeling, destruction and physics | A tangential cut preserves the six original bark faces. A rigid body at X = 500 m stays on the floor, and debris at that offset settles on the floor. Cloth uses the supplied solid colliders when measuring penetration. A deliberately embedded swatch that previously reported zero now fails the 4 mm check at 237.5 mm. The pedestal swatch still has visible facets. |
| Lighting, characters and anatomy | Quick PBR inspection displays emissive surfaces. In the shrine comparison all 507 changed pixels were on the lamp, and the zero-emission control matched exactly. Individual character reference plates use their own matched cameras. Editing the requested height or replacing a plate invalidates the fit in an existing AI session. Two FANA revisions with cranial widths of 150 and 170 mm now coexist and identify the changed subject. Sculpt likeness still needs visual review. |
| Assets, rigs and animation | Import, bounds, rig selection, retargeting and animation publishing follow the selected GLB scene. A two-metre asset with an inactive alternate at 100 m previously measured 102 m and now measures two. The five native views of the diagnostic rig matched when the alternate was added. Texture projection samples the same pose as the mesh. |
| AI sessions and delivery | Saved-frame comparison reports mean absolute and RMS channel differences over the selected region. Failed provider stages preserve the task ID and manifest in compact responses. The offline provider tests executed zero paid calls. The registry rejects malformed and incompatible indexes before changing them. Game compilation rejects output paths that alias source recipes or referenced assets. |
| Dojo integration | The cedar sample passes its take clock to the landscape renderer. The accepted calm cut matched all 214 decoded video frames and all 168 decoded audio blocks. Eight automated playthroughs completed 489 steps without a reported bug. |

To reproduce the meadow view, copy the Dojo's `game/land/approach.forge` to `meadow.forge` beside its original reference image and add these declarations before the closing brace. The meadow camera gives a close view of the animation. The original approach camera carries the painting's alignment pins.

```text
wind meadow_breeze direction 1 0.28 strength 0.86
camera meadow_eye from -5 1.14 -14 to -1.5 1.40 -4 fov 58
reference meadow camera meadow_eye image "approach-reference.png"
```

Run `forge land capture meadow.forge --reference meadow --width 1280 --stationary --seconds 5 --fps 24 --out wind-review`. Change the strength to zero and use a separate output directory for the still-air control.

## First feature pass, 2026-11-27

The Release CLI passed all 40 declared assertions across the 11 top-level
`examples/*.forge` recipes. These examples exercise modeling, joinery, socket
placement, destruction, physical stability, door articulation, playability,
humanoid and creature rigs, grip, morphs, cloth, procedural materials,
lighting and spectral detail. The shrine also rendered its cinematic and
perception views, and the armored warlord exported its baked PBR bundle.

| Area | What the pass demonstrated |
|---|---|
| Recipes, variants and assemblies | A misspelled override raises an error. A failing child or variant reports the assertion and source location. An included walking mannequin retains its rig and produces the same six frames as the directly rendered character. |
| Character references and animation | The same test silhouette on white and alpha scored 0.851 in both native overlays. Duplicate or backwards animation times are rejected before sampling. These checks measure segmentation and clip structure. Sculpt likeness and pose quality need visual review. |
| Land and anatomy | The landscape report distinguishes unmeasured views from passing pins. A head-only atlas fails a requested full-body coverage audit. |
| Sculpting and material baking | Invalid numeric settings are rejected before output is created. UV packing and texture baking use the same effective resolution, including automatic sizing. Rebaking refuses an output that points back to the source model. |
| Game packages and agent workflows | An invalid attachment reports the offending source token. Concurrent registry updates retain distinct assets, and simultaneous review notes survive. Provider budget, resume and ambiguous-submission handling were tested offline. |
| Saved frame comparison | The accepted 960 × 540 cedar portrait matched its repeat across all 518,400 pixels. In a matched pair of 1280 × 720 captures from the earlier hair repair, a 422 × 492 head region contained 31,120 pixels differing by more than eight channel levels. A 250 × 140 background region had zero at that threshold. |

The geometry, physics, cloth, shading and export examples above provide regression
coverage for existing output. The frame comparison highlights visible changes.
Whether an intended edit improves the artwork is an artistic judgment.

## Earlier automated contracts (`ctest --test-dir build` & `build-asan`)

All **seven** CTest suites pass in both Release (`build`) and AddressSanitizer + UndefinedBehaviorSanitizer (`build-asan`, `ASAN_OPTIONS=detect_leaks=0`):

0. **`dojo_scene_codec` (`forge_dojo_adapter_tests`)**: Dojo scene assembly & binary/JSON codec round-trip contract.

1. **`geometry_contract` (`forge_tests`)**: physical joinery subtraction; closed plane cuts and volume conservation; tapered/twisted extrusion; hollow revolution; union/intersection volumes; mirror orientation; invalid-plane rejection.
2. **`language_pipeline_contract` (`forge_language_tests`)**: dimensional conversion and errors; unknown/missing parameters; immutable bindings; named socket position/orientation; flush overlap; material and face provenance through repeated carves/cuts; dependency cycles; persistent cache hits and selective invalidation; native GLB skin animation/normalization fixtures; native provider planning and paid-stage budget guards.
3. **`systems_physics_bundle_contract` (`forge_systems_tests`)**:
   - **Jolt Physics, Playability & XPBD Soft-Body Cloth Draping**: rigid-body gravity stability pass vs tip-over rejection; hinge articulation sweep pass vs obstructed-door collision rejection; `CharacterVirtual` human capsule doorway navigation; compile-time 60 Hz Jolt XPBD soft-body cloth draping (`drape`) over rigid colliders with cross-thickness struts and `require drape_quality() <= 4mm`.
   - **Convex Decomposition & Analytical Mass/Acoustics**: concave L-shape multi-hull decomposition; analytical box volume/mass/$I_{xx}$ inertia verification; open-top hollow crate cavity detection (`hollow_cavity_detected: true` → hollow foley tag).
   - **Ergonomics, Profiles, Joinery & Style/Budget Linting**: `human.*`, `joinery.*`, `profiles.*`, `mortise` & `tenon`, `use_style`, `role`, `require budget(triangles)` and `require style_compliance()` (including custom layered `material` substrate inheritance).
   - **Weathering, Voronoi Destruction & Variants**: `weather(age: 0.72)`, 100% volume-conserving anisotropic wood-grain Voronoi `fracture`, and `variants` + `select_state`.
   - **Automatic UV Unwrapping & MikkTSpace Tangents (`xatlas`)**: crease/material-aware UV charting, 6px gutter padding, orthogonal `VEC4` tangents (`nanTangents == 0`), chart-overlap raster verification, and `require uv_valid(node) <= 0`.
   - **Multi-Archetype Auto-Rigging, Articulated 5-Finger Grasp & Procedural Gaits**: automatic 3D occupancy/ground-cluster archetype classification (`humanoid` 21/51 joints, `quadruped` 25 joints, `winged` 19 joints, `arachnid` 35 joints), interior-voxel Dijkstra geodesic weight binding (verified zero cross-limb bleed), 5-pose calisthenics gate (`require rig_integrity(node) <= 0`), contact-driven 5-finger raycast grasp (`grip` + `require grip_quality(node) <= 2mm`), and cyclic procedural gaits (`walk`, `trot`, `gallop`, `crawl`, `flap` with zero floor penetration).
   - **Sparse Facial Morph Targets (`Morphs.cpp`)**: $C^2$ Wendland RBF anatomical fields (`expressions`, `visemes`, `arkit`, `combat`), strict rigid armor/visor/eyeball isolation (`rigidLeakVertices == 0`), `require morph_integrity(node) <= 0`, and sparse glTF 2.0 `accessor.sparse` export validated via `cgltf`.
   - **XPBD Secondary Bone Chains & Humanoid Retargeting + IK**: `secondary_motion` XPBD spring chains + character-limb capsule collision baked directly into standard glTF 2.0 skeletal keyframes; Mixamo/Unreal/Unity/Tripo humanoid retargeting + analytical 2-bone foot-locking and two-handed weapon-grip IK (`require motion_quality(node)`).
   - **Composable Layered PBR Calibration, Inverse Lighting Solver & $1/f^\beta$ Detail Spectrum Gates**: `material NAME { ... }` (`require pbr_valid() <= 0`), continuous watertight-preserving `displace` (`reaction_diffusion`, `strata_erosion`, `fluted`, `tsuka_wrap`, `cellular_cracks`), `solveInverseLightingRig` (`require lighting_quality() <= 0` + adversarial whiteout/blackout rejection), and 3-octave dihedral/material `analyzeDetailSpectrum` (`require detail_spectrum() <= 0` rejecting raw un-beveled 90° CG boxes).
   - **4D Living Entity & Inverse Character Reconstruction (`BioEntity.cpp`, `CharacterVision.cpp`)**: `bio_entity` coupled 38-volume isochoric ($\Delta V=0$) musculo-skeletal anatomy, **100% invariant canonical vertex & triangle topology across poses/frames**, `anatomy { ... }` $C^2$ Wendland facial sculpting + 10 articulated fingers + `protected_regions`, stitched garment `seam_relief` welts + `obi_tension` folds, `hair_density`/`hair_direction` clumps, reference landmark & uncertainty analysis, multi-view visual-hull consistency (`require view_consistency()` pass + adversarial contradiction rejection), inverse silhouette shape fitting (`fit_reference` + `require reference_fit()`), intrinsic shadow/specular delighting (`appearance_from`), and `.fent.json` export.
   - **Multi-Panel Studio Gray-Clay Sheet-to-Sculpt Reconstruction (`SheetReconstruct.cpp`)**: native `1x4` turnaround & `1x4` macro detail sheet auto-splitting, vignette-compensated studio clay silhouette segmentation, 3D craniofacial/pinna SDF + Screened-Poisson SfS + NCC macro eye/ear fusion (`watertight == true`, `frontSilhouetteIoU > 0.94`, `sideSilhouetteIoU > 0.95`), `require sheet_fidelity(node)` contract gate, and `bio_entity(..., head_sheet: ..., detail_sheet: ...)` head-sculpt grafting.
4. **`native_gpu_video_contract` (`forge_preview_tests`)**: actual Metal five-view PNG contact sheets (`clay`, hardware-raytraced 3D GGX `pbr`, **volumetric path-traced `cinematic`**, **`inspect sheet_compare` matched studio-clay turnaround & macro detail comparison sheets**, **`inspect review` macro face/hand/seam closeups + 4-pose deformation strip + `review_diagnostics.json`**, **4-panel `perceive` Machine Perception Tensor** + `perception.json`, X-ray `sockets`, concept `overlay` IoU), `diffVisual` heatmaps, $4\times 4$ octahedral `impostor_atlas.png`, Jolt `fracture` MP4 video + H.264 exact rational timestamps, and hardware-raytraced `bakeRaytracedPBR`.
5. **`anatomy_math_gates_g0_g5` (`forge_anatomy_gate_tests`)**: `FANA 0.1` polygon-free mathematical contract (`1,312`-feature `registry.fana` parser, `206`-bone adult blueprint, `22` `FAMILIES.tsv` contracts, dimensional SI unit typechecker, `UNBOUND` instantiation rejection, 8-panel `rear_missing` flag & spoofed `"back"` camera rejection, $\det(R)=+1$ bilateral frames, $d_{\text{clear}}=d_{\text{body}}-c$ sign, $C^2$ Bishop Fourier lofts, $G^1$ trimmed bicubic seam stitching, spherical globe/lid contact & blink seal, coupled TMJ oral/nostril/ear cavities, held-out `three-quarter` silhouette IoU $\ge 0.78$, 20 digits + 20 nails, 3D Gauss-quadrature muscle $\det(F)>0$ volume conservation, obstacle pulley tendons, multi-pose samurai cloth clearances, and immutable `diff` transactions).
6. **`anatomy_gpu_video_g1_g6` (`forge_anatomy_gpu_tests`)**: Apple Metal `AnatomyFields.metal` CPU/GPU field & gradient parity ($\max|\Delta d| < 5\times 10^{-8}\,\text{m}$), 6-view clay/normal/region/uncertainty diagnostic sheets, 2D sagittal/axial signed-field slices, macro close-up crops, and native `AVFoundation` H.264 `.mp4` turntable/pose captures with decoupled fixed `sim_dt`.

## Actual CLI & visual assets inspected

- `examples/living_kenshi_entity.forge`: `1.78m` 4D `bio_entity` swordmaster in `guard` pose on a `cellular_cracks` granite stage with a folded-Damascus `tamahagane_steel` katana (`tsuka_wrap` hilt) mounted flush to `kenshi.node.RightHand`, binocular eyeballs converged onto `[-0.30m, 1.68m, -2.40m]`, pleated `gi_hakama` garment, and `windswept` strand hair; verified via `require bio_plausibility`, `cinematic`, `perceive`, `sockets`, `kenshi.fent.json`, and 4D `animation.mp4`.
- `examples/volumetric_shrine_sanctum.forge`: Colonnaded sanctuary with `fluted` cedar pillars, `cellular_cracks` granite plinth, Swift-Hohenberg `reaction_diffusion` bronze relic monolith + glowing `spirit_ember`, rendered through `shrine_incense` curl-advected participating mist (`density 0.095`, `anisotropy 0.82`, `gi_bounces 1`, `sun_kelvin 3600`); visually inspected in both 5-view `cinematic` god-ray sheet and 4-panel `perceive` Machine Perception Tensor.
- `examples/armored_warlord.forge`: 56-joint warlord (`21` humanoid + `30` articulated finger phalanges + `5` XPBD secondary cape bones), `combat` sparse facial morph (`battleCry`) with rigid `forged_steel` visor isolation, right-hand contact power-grip around a `folded_tamahagane` Damascus katana, exported via `forge bundle` and visually inspected in Metal `pbr` and X-ray `sockets` sheets.
- `examples/quadruped_wolf_shrine.forge`: 25-bone quadruped wolf (`archetype: "auto"`) in a procedural diagonal `trot` gait alongside a Jolt XPBD `drape`d cloth over a granite altar; visually inspected in Metal `pbr` and X-ray `sockets` sheets.
- `examples/playable_hall.forge`, `examples/rigged_samurai_mannequin.forge`, and `examples/weathered_pillar.forge`: verified backward-compatible.

## Cost

- **Paid image, vision-judge, or Tripo calls used: 0.**
