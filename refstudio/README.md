# refstudio/: 3D figure reference for drawing (AI-facing)

Poses a CC0 MakeHuman body in Blender and closes each finger joint until it touches the prop, then renders reference to
draw from. Nothing here paints or generates art; output goes into an easel `reference` layer and the drawing is still drawn.

```
PY=../_tools/.venv/bin/python; R="$PY ../_tools/refstudio/refstudio.py"
$R setup      # downloads MPFB 2.0.18 (sha256-pinned) into vendor/, which is git-ignored
$R doctor | selftest | schema
$R render examples/kai_staff.json --out DIR
```

Output: `<view>.ref.png` (shaded), `<view>.lines.png` (contour guide), `<view>.parts.png` (one colour per finger segment),
`joints.json` (2D, 3D, depth and visibility for every joint), `easel_ref.json` (doll joint names plus 21-point hands with
finger order front to back), `sheet.png`.

Blender runs with `BLENDER_USER_RESOURCES=vendor/blender_user`, so the normal Blender profile is never touched.

Checks: `RIG_MISFIT`, `IK_UNREACHED`, `GRIP_NOT_CLOSED` (touching is not enough: fingers must pass 100 degrees round the shaft),
`WRIST_EXTREME` (over 75 degrees), `FACING_MISMATCH` (hips read from the 3D pose, with `expect_facing` on a view).

## MPFB 2.0.18 gotchas (each cost real debugging)
- `detailed_helpers` must stay True. The rig fits to the `joint-*` groups; without them the bones keep the default body's
  positions and sit centimetres outside this body's fingers, so fingers bend wildly.
- `feet_on_ground=True` corrupts the fitted rig (alternate joints lose the offset). Fit first, then lift the armature.
- Turn on `use_deform_preserve_volume`, or bent fingers collapse into ribbons.

## Known limits
Fingers and thumb are not collision-checked against each other, so read close-ups before trusting a grip. The grip recipe is
geometric; compare it with the measured book grips in `_research/How-to-draw-books/DATA/hands/` once those are in.

Licences: MPFB add-on GPL-3.0-or-later (not stored in git). Base mesh, targets and core assets CC0.
