# Forge language 0.7

Reference-driven outdoor scenes use the separate [Forge land v1 grammar](land/LANGUAGE.md). A land recipe names landforms, routes, vegetation, structures, cameras, image pins and material swatches. Use the native `forge land` commands to check the composition, inspect a point in the reference, capture a walk or export a GLB.

Forge is a compact declarative 3D/4D authoring language built strictly for AI agents in C++20 and Apple Metal. It compiles `.forge` files into a cached recipe DAG backed by Manifold solid CSG, **Inverse Character Reconstruction (`concept` landmark/uncertainty analysis + multi-view visual-hull consistency + `nvdiffrec`-inspired silhouette/contour shape fitting + intrinsic shadow/specular delighting)**, **Topology-Locked 4D Living Entities (`bio_entity` + `anatomy` $C^2$ Wendland facial/10-digit hand sculpting + protected regions + seamed garments + groomed hair clumps)**, continuous mathematical field displacement (`reaction_diffusion`, `strata_erosion`, `fluted`, `tsuka_wrap`, `cellular_cracks`), Jolt Physics (rigid bodies, `CharacterVirtual`, and XPBD soft-body cloth), `meshoptimizer` LODs, `xatlas` UV unwrapping + MikkTSpace tangents, Metal hardware-raytraced PBR baking/preview, **heterogeneous ray-marched participating media**, an **inverse radiometric lighting solver**, **Automatic Visual Review (`inspect review` macro close-ups + deformation strips + actionable failure revisions)**, and a **4-panel Machine Perception Tensor**.

## File, materials and statements

One `asset NAME { ... }` per UTF-8 `.forge` file. Names begin with a letter or underscore and continue with letters, digits or underscores. Newlines or `;` separate statements. `#` and `//` start comments. Nested call expressions such as `ground(box([1m, 2m, 1m]))` are supported directly.

```text
asset armored_warlord {
    role "character"
    use_style "iron_armory"

    material folded_tamahagane {
        substrate "forged_steel"
        pattern "damascus"
        scale 18.0
        bump 0.025
        seam_wear 0.38
        cavity_patina 0.28
        roughness 0.22
        metallic 0.96
    }

    rigged  = auto_rig("statue.glb", archetype: "humanoid", hands: "articulated", height: 180cm)
    morphed = facial_morphs(rigged, preset: "arkit", active: "jawOpen", weight: 0.8)
    gripped = grip(morphed, hand: "right", target: katana, style: "power")
    walking = gait(gripped, style: "walk", duration: 1.2s, time: 0.3s)
    warlord = secondary_motion(walking, part: cape, attach_bone: "Spine1", segments: 5, wind: [0.3, 0, 1.2])

    require rig_integrity(rigged) <= 0
    require morph_integrity(morphed) <= 0
    require grip_quality(gripped) <= 2mm
    require motion_quality(warlord) <= 5mm
    require pbr_valid() <= 0
    show warlord, katana
    inspect pbr sockets
}
```

## Values, units, axes and standard library (`human.*`, `joinery.*`, `profiles.*`)

- Length: `m`, `cm`, `mm`; volume tolerances: `m3`, `cm3`, `mm3`; angles: `deg`, `rad`; time: `s`, `ms`.
- World convention: right-handed, +Y up, forward -Z.
- **`human.*`**: `height` (`1.75m`), `eye_height` (`1.63m`), `shoulder_width` (`0.46m`), `hip_width` (`0.36m`), `arm_reach` (`0.72m`), `door_min` (`2.03m`), `door_width` (`0.90m`), `corridor_min` (`1.20m`), `stair_riser` (`0.18m`), `stair_tread` (`0.28m`), `seat_height` (`0.45m`), `table_height` (`0.75m`), `counter_height` (`0.90m`), `railing_height` (`1.05m`), `grip` / `grip_diameter` (`3.4cm`), `grip_radius` (`1.7cm`), `capsule_radius` (`30cm`), `step_max` (`22cm`).
- **`joinery.*`**: `clearance` (`0.2mm`), `bevel_fine` (`2mm`), `bevel_timber` (`4mm`), `bevel_stone` (`8mm`), `tatami_length` (`1.91m`), `tatami_width` (`0.955m`), `tatami_thickness` (`5.5cm`), `shoji_height` (`1.82m`), `shoji_width` (`0.91m`).
- **`profiles.*`**: `profiles.blade`, `profiles.octagon` / `profiles.grip`, `profiles.hexagon`, `profiles.ibeam`, `profiles.molding`, `profiles.roof_tile`, `profiles.lap_step`.

## Declarative Layered Materials (`material NAME { ... }`)

Replaces human multi-UDIM / 80-node shader graphs with a single auto-sized atlas (`512`–`4096` from `style` texel density):
- `substrate`: canonical physical base (`"forged_steel"`, `"dark_oak"`, `"aged_cedar"`, `"granite"`, `"leather"`, `"cloth"`, etc.).
- `pattern`: `"auto"`, `"wood"`, `"metal"`, `"stone"`, `"woven"`, `"damascus"`, `"scales"`, `"hammered"`, `"ashlar"`, `"lacquer"`.
- `scale`, `bump`, `seam_wear` (raytraced convex bevel polish), `cavity_patina` (AO crevice patina), `roughness`, `metallic`, `albedo [r,g,b]`, `patina_color [r,g,b]`, `emissive [r,g,b]`.

## Anatomical Sculpting & Protected Regions (`anatomy NAME { ... }`)

```text
anatomy kenshi_sculpt {
    eyelids 0.35                  # -1..+1 palpebral fold & supratarsal crease
    lips 0.28                     # -1..+1 cupid's bow & vermilion fullness
    cheekbones 0.48               # -1..+1 zygomatic arch projection
    nose 0.34                     # -1..+1 nasal bridge & tip
    jaw 0.36                      # -1..+1 mandibular angle & chin
    ears 0.25                     # -1..+1 bilateral auricular helix & lobe
    fingers 0.68                  # 0..1 curl on all 10 articulated fingers
    muscle_tone 0.65              # 0..1 inter-muscular groove sharpness
    subcutaneous_fat 0.20         # 0..1 adipose smoothing
    head_scale 1.0                # proportion controls (also optimized by fit_reference)
    shoulder_scale 1.0
    hip_scale 1.0
    protected_regions ["eyes", "grip", "joints", "soles"]
}
```

## Participating Media & Inverse Cinematography (`atmosphere { ... }`)

```text
atmosphere {
    preset "shrine_incense"       # chiaroscuro, golden_hour, moonlit_fog, overcast, shrine_incense
    density 0.095                 # extinction sigma_t (m^-1)
    height_falloff 0.42           # vertical mist scale height
    anisotropy 0.82               # Henyey-Greenstein forward Mie god-ray scattering g
    plume [0.55, 1.5]             # 3D curl-advected heterogeneous mist/incense [amp, scale]
    gi_bounces 1                  # 1-bounce path-traced indirect diffuse global illumination
    sun_kelvin 3600               # Planckian blackbody temperature (K)
    contrast 4.4                  # target lit-to-shadow luminance contrast ratio
    rim_separation 0.26           # minimum figure-ground silhouette Weber contrast
    bloom 0.24                    # HDR bloom + AgX display transform
}
```

## Operations

| Expression | Meaning |
|---|---|
| `box([x,y,z], bevel: 2mm, material: "cedar")` | Centered solid with optional rounded bevel |
| `stone([80cm, 50cm, 65cm], seed: 37, detail: 12mm, weathering: 0.7)` | Deterministic closed volumetric rock with fracture planes, eroded surface and fissures; supports cuts/sockets |
| `reconstruct_sheet(turnaround: turn_sheet, details: det_sheet, height: 42cm, grid_resolution: 224, relief: 1.0, pedestal: true, material: "clay")` | Multi-panel ImageGen gray-clay turnaround + macro detail sheet reconstructor: auto-splits `1xN` sheets, extracts vignette-compensated silhouettes (`front`, `side_left`/`side_right`, `three_quarter`, `low_angle`), carves a watertight 3D craniofacial/pinna/neck SDF + Screened-Poisson SfS + NCC-aligned macro eye/ear relief, and emits `node.Crown`, `node.Eyes`, `node.NoseTip`, `node.LeftEar`, `node.RightEar`, `node.NeckBase` sockets |
| `bio_entity(height: 1.78m, build: 0.56, pose: "guard"\|"stance"\|"strike"\|"stride"\|"meditate", anatomy: kenshi_sculpt, head_sheet: turn_sheet, detail_sheet: det_sheet, fit_reference: front_ref, appearance_from: front_ref, exertion: 0.45, gaze_target: [x,y,z], garment: "none"\|"tunic"\|"gi_hakama"\|"haori_cloak", seam_relief: 3mm, obi_tension: 0.68, hair: "none"\|"topknot"\|"flowing"\|"windswept"\|"short_cropped", hair_density: 1.2, hair_direction: [x,y,z], wind: [x,y,z], time: 0s)` | Topology-locked 4D Living Entity: canonical rest mesh + optional `head_sheet`/`detail_sheet` 3D head-sculpt grafting + 10 articulated digits + sculpted facial landmarks + inverse silhouette fitting + intrinsic delighting + seamed garments + groomed strand clumps + `.fent.json` genome |
| `extrude(profile: profiles.blade, height: 72cm, divisions: 8, twist: 0deg, taper: 0.72)` | Extrude planar polygon or stdlib profile along Z |
| `revolve(profile: [[radius,z],...], segments: 64, degrees: 360deg)` | Lathe a profile around Z |
| `union(a,b,...)`, `subtract(a,b,...)`, `intersect(a,b,...)`, `hull(a,b,...)` | Exact solid CSG & convex hull |
| `paint(a, material: "dark_oak")` | Explicitly replace material region names |
| `mortise(a, socket: "top", dimensions: [w, depth, t])` | Cut oriented mortise cavity; adds `<socket>.mortise` & `<socket>.mortise_bottom` |
| `tenon(a, socket: "bottom", dimensions: [w, len, t])` | Fuse oriented tenon; adds `<socket>.tenon_shoulder` & `<socket>.tenon_tip` |
| `weather(a, age: 0.6, seed: 1)` | Parametric aging (`0..1`) from dihedral edge curvature, raycast AO crevices and world-up exposure |
| `displace(a, field: "reaction_diffusion"\|"strata_erosion"\|"fluted"\|"tsuka_wrap"\|"cellular_cracks", amplitude: 8mm, frequency: 10.0, lobes: 12)` | Watertight-preserving adaptive tessellation + continuous 3D mathematical field displacement |
| `fracture(a, pieces: 6, seed: 42, grain: [0,1,0])` | Volume-conserving 3D Voronoi / anisotropic wood-grain splinter decomposition |
| `carve`, `cut`, `transform`, `mirror`, `linear_array`, `radial_array`, `ground`, `socket` | Parametric solid & socket transforms |
| `import("model.glb", height: 178cm, forward: "+X", clip: "walk", loop: true, reproject_pbr: true)` | Native GLB skin/animation evaluator + optional GPU source-albedo re-projection onto clean `xatlas` UVs |
| `auto_rig(mesh_or_path, archetype: "auto"\|"humanoid"\|"quadruped"\|"winged"\|"arachnid", hands: "wrist"\|"articulated", height: 178cm)` | Multi-archetype skeleton extraction + optional 30-bone 5-finger hands + volumetric geodesic voxel skinning |
| `grip(rig_node, hand: "right"\|"left"\|"both", target: prop_node, style: "power"\|"pinch"\|"fist"\|"relaxed")` | Contact-driven 5-finger phalanx curl stopping at surface contact against `target` |
| `gait(rig_node, style: "walk"\|"trot"\|"gallop"\|"crawl"\|"flap", speed: 1.8, duration: 1.2s, time: 0.3s, loop: true)` | Phase-coupled procedural locomotion generator across humanoids, quadrupeds, arachnids and winged rigs |
| `facial_morphs(node, preset: "expressions"\|"visemes"\|"arkit"\|"combat", active: "jawOpen", weight: 0.85)` | Compact $C^2$ Wendland RBF facial blendshapes with rigid armor/visor/eyeball isolation → sparse glTF 2.0 morph accessors |
| `drape(cloth_node, collider: solid_node, pin: "none"\|"top_edge"\|"top_corners"\|"corners"\|"center", duration: 0.8s, wind: [x,y,z])` | Compile-time Jolt XPBD soft-body cloth draping with rigid-body collision |
| `secondary_motion(rig_node, part: cape_node, attach_bone: "Spine1", prefix: "Cape", segments: 5, stiffness: 0.45, wind: [x,y,z])` | XPBD spring-chain simulation + body-capsule collision baked directly into standard glTF skeletal animation keyframes |
| `retarget(rig_node, source: "mocap.glb", clip: "walk", time: 0s, loop: true, lock_feet: true, grip_offset: [...], left_hand_target: [...], max_wrist_bend: 120deg)` | Cross-skeleton humanoid retargeting + leg-length hip scaling + analytical 2-bone foot-lock & off-hand weapon-grip IK |
| `include("part.forge", param: val)` & `select_state(state, intact: a, damaged: b)` | Modular parameterized child recipes and state variants |

## Compiler Assertions (`require`)

```text
require grounding(post) <= 0.1mm
require contact(blade.bottom, hilt.top) < 0.2mm
require interpenetration(post, floor) <= 0.1mm3
require stability(lantern) <= 2deg
require articulation(door, jamb, socket: "hinge", axis: [0, 1, 0], sweep: 90deg) <= 0.1mm3
require playable(from: [0m, 0m, 2m], to: [0m, 0m, -2m]) <= 12cm
require budget(triangles) <= 12000
require style_compliance() <= 0
require uv_valid(part) <= 0
require rig_integrity(hero) <= 0
require grip_quality(gripped) <= 2mm
require morph_integrity(morphed) <= 0
require drape_quality(draped) <= 4mm
require motion_quality(warlord) <= 5mm
require pbr_valid() <= 0
require lighting_quality() <= 0
require detail_spectrum() <= 0
require bio_plausibility(kenshi) <= 0
require view_consistency() <= 0.06
require reference_fit(kenshi, front_ref) <= 0.25
require sheet_fidelity(bust) <= 0.12
```

`stability` measures peak drift or lean across the simulated steps and reports
whether the body has settled at the end. The simulation floor covers the authored
location of the bodies. `drape_quality` measures residual penetration at cloth
vertices after simulation, including floor penetration before floor correction
and distance to the nearest surface for vertices inside a closed collider.
Open surfaces still participate in cloth contact.

## Inspection Modes (`inspect`)

- `clay`, `wireframe`, `sockets`, `slice`
- `pbr` displays the material's emissive color alongside its directly lit and ambient color.
- `overlay` writes a reference comparison for each declared concept image. Name the concept or image `front`, `side`, or `back` to select its camera. The inspection manifest records the inferred role and camera for each sheet. Close-ups use the front camera.
- `sheet_compare`: **Studio Clay Reference-vs-3D-Sculpt Comparison Suite** (`sheet_turnaround_compare.png` stacking the original `1x4` ImageGen turnaround sheet above matched `[Front | Left Profile | 3/4 | Low-Angle 3/4]` 16°-FOV telephoto softbox gray-clay Metal renders, plus `sheet_details_compare.png` stacking the `1x4` macro detail sheet above matched `[Eyes/Forehead | Profile Nose/Lips | 3/4 Jaw/Neck | Left Ear]` pure-3D geometry macro renders + `sheet_compare.json`).
- `review`: **Automatic Visual Review Suite** (`review_closeups.png` macro shots locked onto `node.Head` front/3-4, `node.RightHand` 5-finger grip, and `node.Hips` garment seams/obi; `review_motion_strip.png` 4-pose topology-locked deformation strip; `review_reference_match.png` landmark/residual heatmap when `concept` references exist; and `review_diagnostics.json` with ranked `actionable_revisions`).
- `cinematic`: 5-view 38°-FOV perspective Metal hardware-raytraced **volumetric path-tracer** (28-step ray-marched Beer-Lambert participating media + BVH volumetric shadow god-rays + Henyey-Greenstein Mie scattering + 1-bounce indirect GI + HDR bloom + AgX display transform).
- `perceive`: **4-Panel Machine Perception Tensor** (`[1. Volumetric AgX Beauty | 2. Ansel Adams Zones 0–X Exposure Map | 3. Optical Depth tau & Silhouette Edge Readability | 4. 2D Laplacian Pyramid 1/f^beta Macro/Meso/Micro Energy]`) + `perception.json`.

## Agent sessions

Run `forge` without arguments from the desired working directory. Write one JSON
object per line and read one reply per line. Requests run in order. `hello` lists
the commands available in the running build. An optional `request_id` is echoed
on successes and errors for parsed requests, including `quit`.

```jsonl
{"cmd":"explain","recipe":"examples/weathered_pillar.forge","fields":["/asset"]}
{"cmd":"check","recipe":"examples/weathered_pillar.forge","cache_directory":".forge-cache","fields":["/assertions/0/pass","/total_triangles"]}
{"cmd":"quit"}
```

`explain` compiles the source to its recipe representation. `check` evaluates
geometry and spatial assertions. To export the geometry, use `build` with an
`out` directory. A `.forge` parameter override must name a declared parameter
and match its value type. Explicit units must match its declared dimension.
Bare numbers use the parameter's base unit. An `include` preserves the units
of values passed by the parent recipe.

Including one selected output preserves the asset's rig, clips, morphs, and
review data. Its sockets are available both by their original names and with
the child output name as a prefix. Including several outputs assembles their
geometry, shards and named sockets into one mesh.

The build report lists the selected outputs that respond to time under
`animated_outputs`. An animation capture can follow a clip or gait through
an include, a selected variant, or a derived output.

`bundle` applies parameter overrides to its primary asset and every exported
variant. `variant` selects the primary state. Set `all_variants` to false
(`--no-variants` on the CLI) to export only that state. The bundle passes its
spatial checks when every exported state passes. A failing package lists its
`failed_assertions` with the measured value, limit, and source of each
`.forge` assertion. A failure inherited from a child also reports the
`include_chain` from the parent to that child.

On success, an optional `fields` array selects JSON Pointers into the command
report. The reply places matching values in a `fields` object keyed by the
original pointers. Use array indices for list items, `~1` for a literal slash
in a key, and `~0` for a tilde. Missing paths are omitted. An empty array asks
for an acknowledgement with empty `fields`. Omitting the option returns the
full report. Requests with malformed selectors fail before the command runs.
An `ok: false` reply preserves its full diagnostics, including failed assertions
or the line and column of a recipe syntax error.

GLB import, bounds, texture projection and rig extraction use the default scene.
When a document declares scenes without selecting a default, Forge uses its
first scene. Files without scene declarations use their document nodes.
Normalization keeps alternative scenes and shared roots in the output GLB.
With `reproject_pbr: true`, the source UVs follow the same sampled pose and
morph weights as the imported mesh.

## Saved frame comparison

On macOS, `compare-frames` compares two single-frame PNGs at native resolution.
Use the same camera, resolution, lighting and animation time to isolate an edit.
By default, a single changed pixel fails the comparison. Both inputs are decoded
to 8-bit premultiplied sRGB with alpha. Fully transparent pixels compare by their
visible contribution. Each frame supports up to 33,554,432 pixels.

```sh
forge compare-frames accepted.png candidate.png --region 120 60 160 200 \
  --threshold 8 --max-changed-fraction 0.01 --out face-changes.png
```

```jsonl
{"cmd":"compare_frames","before":"accepted.png","after":"candidate.png","region":[120,60,160,200],"threshold":8,"max_changed_fraction":0.01,"out":"face-changes.png"}
```

The region is `[x, y, width, height]` in pixels with the origin at the top
left. Omit it to compare the whole frame. A pixel counts as changed when any
channel differs by more than `threshold` (0–255). This example allows up to
1% of the selected pixels to change. The report includes the count, fraction,
largest channel difference, and bounding rectangle in full-image coordinates.
`mean_absolute_channel_delta` and `rms_channel_delta` measure the magnitude
of changes across every compared RGBA channel, including values below the threshold.
The optional output is a new PNG of the measured region with changes highlighted
in orange. Choose a fresh output path for each comparison. A difference over
the allowance returns `ok: false` and CLI exit code 2 with the measurements.

## CLI Commands

For a provider `stage` dry run, `new_paid_calls` gives the planned number of new
paid tasks and `paid_calls_executed` is zero. An executed stage reports the count
it submitted. Concurrent writers using the same asset manifest share its dispatch
record, so a later caller can resume the recorded task. A failed, cancelled, banned,
or expired task returns `ok: false`, its status, task ID, and the saved task report
path even with `fields: []`. Rechecking the same recorded terminal failure reads
the local result and uses zero paid calls.

- `forge game build FILE.forge --out GAME.json` compiles a top-level `game` declaration for a player. The equivalent JSON-lines command is `game_build` with `recipe` and `out` paths. See the [game language](game/README.md) for states, events, actors, and zones.
- `forge reconstruct TURNAROUND.jpg [--details DETAILS.jpg] [--height 0.42] [--res 224] [--no-pedestal] [--out DIR]`: zero-boilerplate 1-command sheet-to-sculpt pipeline emitting watertight `sculpt.glb`, `sculpt.obj`, `sheet_turnaround_compare.png`, `sheet_details_compare.png`, and multi-view IoU diagnostics JSON.
- `forge check | build | run | explain FILE.forge [--out DIR] [--cache DIR] [--param K=V] [--variant V]`
- `forge bundle FILE.forge [--out DIR]`: emits auto-sized `baked_pbr.glb` (`baseColor.png`, `normal.png`, `orm.png`, optional `emissive.png`), `LOD0`–`LOD3`, `collision.glb`, `physics.json`, `impostor_atlas.png`, `<node>_rigged.glb` (with sparse morphs + retargeted/gait/secondary clips), and `<node>_morphed.glb`.
- `forge rebake INPUT.glb [--out OUT.glb] [--res N]`: unwraps messy external GLBs onto a single `xatlas` layout and GPU closest-hit re-projects source textures alongside raytraced AO + calibrated PBR maps.
  Rebake writes to a separate output file. Use zero for automatic texture sizing
  with `--res` or the `bundle` agent command's `bake_resolution`. Explicit
  requests of 64–8192 pixels fit the baker's 128–4096 range for both UV packing
  and texture generation.
- `forge retarget TARGET.glb SOURCE.glb [--out OUT.glb] [--clip NAME] [--no-lock-feet] [--max-wrist-bend DEG]` appends the clip to a separate copy of the target. Imported-target retarget bundles use the same exporter. The original scene, mesh primitives, materials, textures, weights, bind data and existing clips carry through. On a name collision the new clip receives a `_forge` suffix and the report gives its name. GLBs with relative external resources must be exported beside the target.
- `forge motion-check MODEL.glb --clip NAME [--max-wrist-bend DEG]` checks the skinned triangle mesh at every animation key and the midpoint of every interval. It reports the extreme edges and their times, the worst fraction of compressed or stretched edges, and the maximum distance between corresponding vertices at the two endpoints. Endpoint distance helps diagnose a loop seam on an in-place walk. The JSONL command is `{"cmd":"motion_check","path":"MODEL.glb","clip":"walk"}`.
- The retarget solver and the serialized GLB audit measure wrist bend from the elbow through the wrist to the middle knuckle. The default maximum is 120°. A failure identifies the clip, joint, angle, time and preceding zero-based key. `at_key: false` identifies an interval midpoint. Rigs without a recognized chain report `unavailable`. For a differently articulated character, supply a measured limit with `max_wrist_bend` in the recipe, `--max-wrist-bend` on the CLI, or `max_wrist_bend_deg` on JSONL requests. Pose plausibility and artistic intent still need in-game review.
- Retarget publication requires passing skeletal checks and a successful audit of the staged GLB. The deformation gate rejects nonfinite vertices, a frame with more than 1% of measured edges outside 0.3–3 times their rest length, or a single edge stretched over fourfold and lengthened by more than 6% of the character’s bounding-box diagonal. It skips rest edges shorter than 0.01% of that diagonal. Inspect foot contact, timing, interpenetration and acting on the textured character at gameplay speed.
- `forge diff BEFORE.forge AFTER.forge [--out DIR]` & `forge registry add | query`
- `forge anatomy parse-registry | audit-coverage | run | diff ...` (and standalone `forge_fana`): executes versioned `FANA_REGISTRY 0.1` & `FANA_RECIPE 0.1` polygon-free semantic anatomy & garment recipes — see [ANATOMY.md](ANATOMY.md).
