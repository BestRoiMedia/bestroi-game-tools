# Native C++ / Metal reference samurai retry

`forge_samurai_retry` constructs the scene directly through the C++ anatomy API.
It does not add an authoring language or operating system. Existing Forge and its
existing input formats remain available.

```sh
cmake -S forge -B forge/build -DCMAKE_BUILD_TYPE=Release
cmake --build forge/build --target forge_samurai_retry -j 6
forge/build/forge_samurai_retry /absolute/review/output --resolution 288 --depth
```

This is currently a local Dojo example: the driver references the saved Dojo
annotation/depth artifacts and the nine head reference images in
`forge/specs/anatomy-v1/assets/reference/`. It does not submit paid requests.
`--depth` uses an already-computed local Core ML depth estimate. It does not run
an image-generation service. `--reuse` explicitly replays the saved geometry cache;
it does not verify changed input files. Use a fresh output directory after changing
inputs, reconstruction settings or source algorithms. The cache is an authoring
artifact, not a portable production player asset.

## Actual implementation

- `reconstructImplicitFromReferenceSheets` returns the scalar grid before the
  existing reconstruction path enters isosurface extraction. No triangles are
  generated on this branch. The old mesh-output function retains its existing path.
- Explicit reference-role bindings avoid guessing which panel is the profile or
  which unequal detail crop represents the ear. Front/profile/oblique contours,
  posterior silhouette, and the previously fitted nine-view landmark report guide
  the field. That report comes from AI-annotated correspondences, not a scan.
- The posterior image is an inferred completion and remains labeled accordingly.
  Rear silhouettes constrain breadth; they do not determine unique posterior depth.
- A connected cervical loft uses reference-profile section anchors. Facial
  protrusions and oblique facial carving end at the jaw instead of becoming rings
  down the throat. Neck/mandible continuity remains visually approximate.
- Optional frontal relative depth is robustly calibrated to 132 surface samples,
  then bounded to a 6 mm change from the profile-derived front surface. Its fitted
  RMS is a calibration residual, not independent reconstruction accuracy.
- Fast-sweeping Eikonal reconditioning and a small scalar-field filter improve
  sampled geometry. The result is explicitly a level set, not an exact SDF.
- A separate high-resolution image-derived relief chart displaces the actual
  field by at most 0.3 mm. It uses shading-derived geometry, never projected RGB
  appearance or a shading-normal map. Illumination can still contaminate this
  inferred relief; it is not measured pore geometry.
- `ReferenceVolume` provides CPU trilinear evaluation, geometric relief, oriented
  placement, finite/bounds validation, and a bounded native cache reader.
  A bound from all cell-edge partial derivatives, the outside-box extension and
  relief-mask derivatives controls tracing. The geometric relief is evaluated at
  render/probe time independently of the coarser macro grid.
- Metal uses the same field and relief data for rays, normals, shadows and probes.
  GPU command failures are reported. Independent CPU/GPU probes check agreement;
  agreement does not establish correct anatomy.
- The C++ example attaches the reference field to the existing native body for
  inspection. This head is static apart from rigid placement. Existing analytic
  head expression support remains on its original path; expressions have not
  been implemented for the sampled reference head. Inapplicable analytic metrics
  return unknown rather than a zero-error PASS.
- Elbow flexion now bends around a transverse axis; the old rotation around the
  upper-arm long axis did not bend the forearm. The initial grounding search now
  starts with actual bracketed plantar intersections rather than a lower AABB bound.
- Optional flat segment ends stop garments inflating beyond their endpoints.
  The sample outfit remains a coarse analytic approximation with visible gaps and
  rigid-looking shapes. It is not a successful sewn kimono/hakama simulation and
  is not approved for gameplay or cinematics.

The reusable anatomy library still has no mesh-library dependency. This example
adapter links the legacy reference-reconstruction library, which also contains
mesh exporters; the new field branch returns before those operations. Zero mesh
geometry in the capture is not a claim that all legacy Forge code is mesh-free.

## Cache and evidence

`FREFVOL1` stores dimensions, bounds and x-fastest/z-next/y-last float32 samples.
`FREFVOL2` appends relief dimensions, four UV mapping coefficients and float32
relief heights in meters. These native Mac caches use little-endian int32/float32
and float64 bounds. Readers validate dimensions, finite data and truncation.
Rigid world placement and source provenance belong to the scene/sidecar, not the
scalar cache. Do not infer a calibrated face from the cache header alone.

The example emits front, profile, portrait and rear PNGs, canonical multiview clay
and normal sheets, macro crops, a body diagnostic, CPU/GPU reports and an actual
72-frame/24-fps native AVFoundation camera orbit. Video filenames are versioned
on repeat captures. Captures are real field renders; they are not generated images.

Current evidence lives in `Dojo/review/samurai-native-retry/`. The comparison
includes reference / Gemini baseline / current field under untextured clay.
Views are independently auto-framed; this contact sheet is not a metric overlay.

## Verification and remaining gaps

`reference_volume_and_hinge_contract` independently checks approximate sampling
against an analytic sphere, CPU/Metal parity for an asymmetric field plus relief,
cache roundtripping/rejection, flat-end evaluation and actual elbow bending.
The normal Forge geometry, language, physics, native capture and anatomy suites
are also run. Numeric gates do not approve likeness, garment fit or animation.

Eyes remain closed-looking; ear relief, side planes, jaw/neck transitions and rear
anatomy need more work. The new head has no expression deformation. Full-body
proportions are design priors. Cloth fitting and a proper two-handed sword grip
remain unapproved. The result is a stronger reference-driven static sculpt, not
a production samurai or a finished Bushido-style combat character.

Paid calls for this retry: 0 image-generation, 0 judge, 0 Tripo.
