# Forge implicit head and reference-analysis experiment

Native C++20 / Metal character-field experiment, isolated from Forge's mesh
character implementation. `.fhead` defines semantic proportions, appearance and
camera; analytic fields are evaluated directly by a Metal compute kernel.
There is no triangulation, vertex/index buffer, raster draw, mesh acceleration
structure or mesh export in this head renderer. Apple bridges load images and
write PNG/H.264. No Python or Blender is used by these tools.

## Build

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 4
ctest --test-dir build --output-on-failure
build/forge_implicit_head samurai.fhead --out /absolute/path/head.png --width 1200 --height 1800 --samples 16
```

Apple Silicon/macOS, Apple Clang, CMake and native frameworks. `Head.metal` is
loaded from the build-time source directory. Keep that source directory with the
binary. The optional `forge_reference_audit` adapter links the existing Forge
0.7 build at `../build`; configure `FORGE07_BUILD` to use another built checkout.
Rebuild Forge first when its interfaces change. The adapter calls reference
loading, analysis and consistency functions; it does not call mesh generation.

## Agent tools

- `--diagnostic 1`: untextured clay; `2`: world normals; `3`: depth; `4`: semantic
  material regions. Face and neck are separate regions. `0` is the beauty view.
- `--landmarks targets.ftarget`: project named 3D anatomical landmarks and solve
  a native thin-plate-spline appearance correspondence. Sidecars record targets,
  projected locations, correspondence residuals and annotation provenance.
- `--fit-camera 1`: bounded coordinate descent over camera yaw/pitch/distance,
  vertical target and head width. This fits sparse annotated landmarks, not all
  facial anatomy. It writes a reproducible `.resolved.fhead`.
- `--reference portrait.png`: transfer photographic appearance onto the actual
  implicit surface using the landmark correspondence. Requires `--landmarks`.
  Broad illumination is approximately normalized; remaining photographic light
  and projection/stretching errors are possible. This is an appearance prior,
  not recovered geometry. Geometry review must use clay/profile diagnostics.
- `--sweep eye_depth:-0.36:-0.30:3`: render a bounded parameter sweep, with native
  images and a machine-readable variant manifest. Supported fields: eye_depth,
  eye_spacing, lip_projection, nose_width, head_width, jaw_width.
- `--profile file.fprofile`: use native reference scanlines as a light macro-shape
  prior. Default `--profile-mode cage` blends this 12% into the cranial/jaw field
  before explicit facial features. `--profile-mode raw` displays the experimental
  silhouette-only reconstruction. Raw reconstruction is not likeness-approved.
- `--yaw radians`: inspect another camera angle. Reference appearance projection
  remains anchored to the recipe's reference camera, rather than following the
  new output camera.
- `--movie path.mp4 --frames 72 --fps 24`: native camera orbit and continuous
  eyelid-field blink; PNG and movie sidecars record source/timing/configuration.
  This is a camera movement, not a skeletal neck-turn clip.

## Head definition v1

First line: `forge_implicit_head 1`. Unique named fields, numeric arguments and
`#` comments. Required fields are in `samurai.fhead`. Unknown/duplicate fields,
missing required fields, extra tokens and nonfinite numbers are rejected.

Required: head_width, jaw_width, nose_projection, eye_opening (0.6–1.4); age
(0–1); skin/hair/background (linear RGB 0–1); camera_yaw/camera_pitch (radians),
camera_distance (3–10 internal units), fov_degrees (20–70).

Optional anatomy controls: eye_depth (-.45 to -.20), eye_spacing (.20–.35),
lip_projection (-.58 to -.44), nose_width (.7–1.5), cranium_height (.8–1.2),
neck_width (.8–1.3), brow_height (.25–.38), camera_target_y (-.5 to .5),
hair_visibility (0 hides the hair cap/knot, 1 shows it). Anatomical positions
are internal sculpting units, not a physical-scale contract.

## Reference files

`.ftarget`: header `forge_face_landmarks 1`, then `name x y` with normalized
image coordinates (X right, Y down). Four to 24 unique supported anatomical
landmarks are required. These are explicitly annotated correspondences, not
claims of automatic anatomical recognition.

`forge_reference_audit SHEET OUT_DIRECTORY CALIBRATION` splits a four-panel
reference sheet with native ImageIO, audits views through Forge 0.7, exports the
actual masks and a 128-row `head.fprofile`. Opaque padding is restored before
analysis, so transparent letterbox margins do not turn the gray backdrop into
foreground. Whole-body landmark labels from Forge's analyzer are not applied
to a head-only reference.

Calibration header: `forge_head_calibration 1`. Two rows named `front` and `side`,
each followed by crown Y, chin Y, center/ear X, eye Y, nose-tip Y, and mouth Y.
Coordinates refer to the square analysis images. The fixed crown-to-chin span
is 1.78 internal units. `.fprofile` contains 128 width/front/back/relief samples,
with finite/bounds validation and smoothed cubic interpolation. These are field
samples, not connected vertices or triangles.

## Verification and limits

Native tests cover GPU multiview/finite-pixel rendering; zero-mesh reporting;
invalid schema, ranges, duplicates and truncated profiles; raw/cage profile
paths; identity appearance correspondence; camera recovery from independent
synthetic projections; landmark residuals and duplicate-target rejection.

The Forge 0.7 retry references and actual captures are in the Dojo project at
`review/implicit-head/forge07`. Both generated clay sheets are useful references,
but silhouette matching does not reconstruct a face. The raw visual-hull/profile
result loses facial structure. The anatomical prior and reference appearance
improve the preview, but clay/profile views still fail an exact likeness match.
The jaw, ears, lids, cranial proportions and hair need further work. No final
visual, animation, physics or game-integration approval is implied.

Lighting uses direct GGX, approximate skin wrap, sampled AO and soft-shadow
estimates; it is not full subsurface transport. Hair remains a field cap/groomed
knot, not a full strand simulation. No image-trained 3D reconstruction model,
collisions, cutting, full expressions, teeth/tongue, arbitrary field graph or
Dojo runtime character integration is implemented here. Main Forge 0.7's mesh
BioEntity pipeline remains separate and is not described as polygon-free.

## All-eight-view retry (26 November 2026)

`forge_atlas_fit` consumes eight explicitly named image panels and AI-annotated
observations. It loads each actual image, calibrates orthographic cameras,
triangulates named controls, and writes a versioned `.fsculpt` inverse field,
eight `.fview` cameras, residual report and control table. Missing views,
duplicate IDs and invalid observations are errors. Detail-sheet crop boundaries
are explicit: this sheet has **unequal** panels, not four equal quarters.

```
forge_atlas_fit crop details.png crops 0:.313:.502:.789:1
forge_atlas_fit head.fobservations source.png.fpoints fit
forge_implicit_head samurai.fhead --out clay.png --diagnostic 1 \
  --sculpt fit/head.fsculpt --view fit/three-quarter.fview
forge_atlas_fit review fit/atlas-report.json stable-renders depth-renders comparison.png
```

Observations begin `forge_anatomy_observations 1`. View rows are
`view ID IMAGE YAW_DEGREES PITCH_DEGREES fixed|solve CROWN_Y CHIN_Y CENTER_X`.
Pins are `pin VIEW_ID CONTROL_NAME U V CONFIDENCE`, with normalized image UV.
Fixed cameras use a crown-to-chin span of 1.78 internal units. Solved cameras
start at the supplied orientation. Generated panels can disagree; calibration
residuals must remain visible. Their residuals describe annotated control
triangulation, **not** measured final-surface likeness.

`--probes FILE` casts named rays against the actual GPU field and writes
`OUTPUT.png.fpoints`. Input starts `forge_field_probes 1`, followed by
`NAME ORIGIN_X ORIGIN_Y ORIGIN_Z DIRECTION_X DIRECTION_Y DIRECTION_Z`.
Source controls are GPU hits, not guessed coordinates. `.fsculpt` version 2
stores control count, strength, conservative distance scale, three inverse
affine rows, then named target centers/radii/inverse-displacement weights.
A sampled Jacobian check reduces local warp strength; this is not a proof of
invertibility everywhere. The large parameter block uses an MTLBuffer rather
than exceeding Metal's 4 KB inline-argument limit.

### Native learned-depth experiment

`forge_depth_infer MODEL.mlpackage fit/atlas-report.json depth` estimates depth
for **all eight decoded panels**, locally using Core ML's CPU/GPU runtime via
Objective-C++. No Python interpreter or cloud inference is used.

The tested model is Apple's [Depth Anything V2 Small FP16](https://huggingface.co/apple/coreml-depth-anything-v2-small),
listed in [Apple's model catalog](https://developer.apple.com/machine-learning/models/).
Its repository license is Apache 2.0. Download its `.mlpackage` (Manifest.json,
Data/com.apple.CoreML/model.mlmodel, Data/com.apple.CoreML/weights/weight.bin)
into the ignored `models/` directory; model weights are not bundled here.
Tested weight.bin SHA-256:
`fa60d9b6a155734f59029ebb882fd54e549bfaee3539c1a9cbd2cbbab64a0fed`.
This is a pretrained **2D depth estimator**, not a trained 3D face reconstructor.

`.fdepth` is little-endian `FDEPTH01`, uint32 width/height, then finite float32
relative-nearness samples in image-row order. Depth is not metric ground truth.
The PNG beside it is a percentile-normalized diagnostic, not the raw samples.

```
forge_implicit_head samurai.fhead --out candidate.png --diagnostic 1 \
  --sculpt fit/head.fsculpt --view fit/three-quarter.fview \
  --depth-atlas depth --atlas fit/atlas-report.json
```

**Experimental, not visually approved:** `--depth-atlas` audits/calibrates every
map but currently uses only the **front** map for the dense face surface. The
other seven panels affect the sparse fitted prior. Dense averaging of all eight
maps produced seams and secondary surfaces and was rejected. The retained
candidate raymarches a 160³ scalar volume over the fitted prior; it has zero
vertices, triangles, UVs, or projected photo colors. It improves nose and mouth
readability but still has patch seams, closed-looking eyes, incorrect ear
structure, and jaw/neck errors. It must not be called a finished samurai or
successful multiview dense reconstruction. The volume is a prototype and not
yet an editable/exported character asset.

Native AVFoundation video capture remains available with `--movie`, `--frames`
and `--fps`. The depth candidate supports camera orbit around a **static**
volume; it does not animate expressions or blink. Analytic mode retains its
existing blink. Reports distinguish this explicitly.

Current Dojo evidence: `review/implicit-head/all-references/` contains all 179
observations, 40 probed controls, eight calibrated cameras, all depth maps,
actual clay captures, `all-eight-comparison.png`, and `depth-orbit.mp4`.
No new paid image, judge or Tripo calls were made for this retry. Three native
CTest suites pass, including actual identity-warp pixel equivalence and
missing/duplicate-reference rejection. Passing tests do not approve the art.

## Rear coverage correction

The original eight-panel set contained **no posterior view**. Panel count is
not full-head coverage. The fitter now accepts 8–32 views, still requires the
eight original semantic view IDs, and reports `coverage.rear_reference_present`
separately. A `back` view must face within 30 degrees of the rear with pitch
within 45 degrees; relabeling a front camera cannot satisfy this check.
This audits declared camera orientation, not automatic image classification.

The Dojo retry at `review/implicit-head/rear-coverage/` adds one inferred rear
concept generated from the existing front/profile references. It is a proposed
posterior design, not a recovered observation of an unknown original back.
Nine views, 196 annotated observations and 48 actual GPU surface controls now
constrain the fit. Side measurements constrain posterior depth; a rear view
alone does not determine it. The former isolated neck ellipsoid was replaced
with a tapered continuous neck entering the cranial base, with a broader smooth
union at the join. Source controls were re-probed after changing the field.

`forge_atlas_fit review REPORT BEFORE_DIR AFTER_DIR OUTPUT [LEFT_LABEL RIGHT_LABEL]`
now sizes its contact sheet to the actual number of selected references. The
depth experiment accepts the expanded atlas; it still uses frontal depth over
the all-view sparse prior and does not claim dense posterior reconstruction.
Native rear orbit capture and front/profile regression captures are saved.
The rear surface remains smooth and approximate; no final likeness approval.
This correction used **1 built-in image-generation call**, 0 paid judge calls,
and 0 Tripo calls. Native tests cover missing rear coverage, a ninth rear view,
and a front-facing camera incorrectly labeled as a back view.
