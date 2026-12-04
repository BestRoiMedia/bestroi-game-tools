# Forge land language v1

A `land` recipe names terrain, features, cameras and image correspondences. Stable feature IDs connect the same tree, route control point or roof to its image pin across recompiles. Geometry uses a right-handed, Y-up coordinate system. On the ground each coordinate pair gives X followed by Z. The rectangular terrain is centered on the origin.

```text
land 1 approach {
    terrain hillside size 64 96 spacing 0.75 seed 581
    ridge summit at 8 17 radii 14 22 height 5
    road approach_road width 3.2 points 0 -35 -2 -12 4 8 3 18
    trail footpath width 1.2 points -7 -12 -3 1 8 9
    cedar old_tree at 5 4 height 12 lean -2 0.3
    grove north_trees at 11 18 radii 5 8 count 16 size 7
    grass verge at -6 2 radii 2 8 count 80 size 0.45
    wind west_breeze direction 1 0.28 strength 0.65
    outcrop stones at -3 7 radii 2 4 count 8 size 1
    gate torii at 3 17 width 4 height 3 yaw -9
    hall lodge at 8 19 width 7 height 4 yaw -12
    camera approach_view from 0 2 -18 to 2 3 12 fov 55
    reference painting camera approach_view image "references/approach.png"
    pin roof_mark reference painting feature lodge anchor eaves uv 0.62 0.37 tolerance 0.025
    swatch road_grit reference painting material road uv 0.42 0.85 0.55 0.96 scale 1.2
}
```

## Declarations

Use one declaration per line, with the fields in the order shown. The header and closing brace each occupy their own line. Blank lines and `#` or `//` line comments are accepted. Every declaration has a unique, case-sensitive ID. IDs begin with an ASCII letter or underscore. The remaining characters can include ASCII letters, digits, underscores and hyphens. Forward references are allowed.

| Declaration | Fields | Meaning |
|---|---|---|
| `terrain ID` | `size W D spacing S seed N` | Width along X, depth along Z, nominal sample spacing, and unsigned 32-bit seed. Every site has one terrain. |
| `ridge ID` | `at X Z radii RX RZ height H [ruggedness F]` | Signed elliptical terrain change. Positive heights raise ridges and negative heights carve hollows. |
| `road ID` or `trail ID` | `width W [wear F] points X Z X Z …` | A graded route through two or more control points. Consecutive points must differ. |
| `cedar ID` | `at X Z height H lean DX DZ` | A named tree with a horizontal offset from trunk base to tip. |
| `outcrop ID` or `grass ID` | `at X Z radii RX RZ count N size H` | An elliptical patch of jointed rock or hillside vegetation. Size is typical instance height. |
| `grove ID` | `at X Z radii RX RZ count N size H [species NAME [autumn F]]` | Cedar is the default. In a broadleaf grove, autumn from 0 to 1 shifts the green foliage toward seasonal ochre and copper. |
| `gate ID` or `hall ID` | `at X Z width W height H yaw A` | A gate or hall with its width axis along X at zero yaw. Height locates the lintel or eaves. Gates also accept an optional `walls LEFT RIGHT` in metres after yaw. The two tiled wings step with the land. A zero length opens that side. |
| `daylight ID` | `direction X Y Z sunlight D sky_fill S bounce B` | One optional daylight setup per site. The direction points from the surface toward the sun. The three gains weight direct light, diffuse skylight and indirect ground light on surfaces. |
| `wind ID` | `direction X Z strength S` | One optional horizontal wind per site. Direction points downwind and is normalized. Strength ranges from 0 (still air) to 1 (strongest bend). |
| `camera ID` | `from X Y Z to X Y Z fov A` | Eye, target and vertical field of view. The world-up frame requires horizontal separation between eye and target. |
| `reference ID` | `camera CAMERA image "PATH"` | A concept image tied to a named camera. A quoted relative path resolves from the recipe's folder. Shared references such as `../art/approach.png` are supported. |
| `pin ID` | `reference REF feature FEATURE anchor ANCHOR uv U V tolerance T` | Binds an image point to a geometric anchor. Image coordinates use the top-left origin. |
| `swatch ID` | `reference REF material MATERIAL uv U0 V0 U1 V1 scale S [rectify ground]` | Takes material detail from an axis-aligned region of a reference image and sets its world-space scale in metres. |

Daylight direction must lie above the horizon. Light gains range from 0 to 16 and default to 1. The sky backdrop retains its own exposure.

Ridge ruggedness ranges from 0 to 1 and adds spurs and gullies to a named landform. Route wear ranges from 0 (fresh) to 1 (heavily worn), with a default of 0.5. Bare lengths and positions are in metres. Angles are in degrees. FOV lies strictly between 0 and 180. Ridge height accepts either sign with a nonzero magnitude. Other heights, sizes, spacing, radii and instance counts must be positive. U, V and tolerance are normalized values from 0 through 1. The loader checks that the reference file exists. The review tools decode the image to measure its dimensions and compare the selected view.

Swatches are optional. A site can assign one swatch to each of `ground`, `road`, `grass`, `bark`, `needles`, `stone`, `timber`, `tile`, `plaster` and `leaves`. The first UV pair is the rectangle's top-left corner and the second is its bottom-right corner. Both lie in the unit square and each second coordinate must exceed its corresponding first coordinate. Scale is positive. For road or ground materials, `rectify ground` removes perspective foreshortening before the tile repeats. Choose a rectangle containing exposed ground. Forge projects a square on the terrain tangent at the crop center into the saved camera. A sky crop or grazing view can fail rectification.

GLB export embeds the processed crops as PNG base-color textures. Each named mesh keeps its painted vertex variation and its separate material assignments. Portable materials use mirrored repetition and world-space UVs with the authored scale and crop aspect. The Metal preview blends multiple projections and frequencies. The GLB uses the dominant projection on each triangle, so its material transitions can look different in close-up.

All pinnable features provide `ground` and `center` at their terrain contact. For a route this point lies halfway along its smoothed length.

| Feature | Additional anchors |
|---|---|
| Ridge | `crest` at the terrain surface under its named center |
| Road or trail | `start`, `mid`, `end`, and `point:N` for a zero-based authored control point |
| Cedar | `tip` at its height and lean offset |
| Gate | `lintel` at its declared height |
| Hall | `eaves` at its declared height |

V1 limits horizontal and vertical coordinates and dimensions to one million metres in magnitude. A terrain can use up to one million grid samples. A site can contain up to 4,000 trees, 100,000 grass tufts and 100,000 rocks. Mesh construction also enforces the native vertex budget.

## AI authoring workflow

Start from an image, read recognizable features in it, and record their normalized coordinates. Give each feature a persistent ID in the recipe. The saved camera defines how to project that feature back into the image. The author estimates depth and the landscape outside the photograph. The compiler consumes those decisions deterministically.

```sh
forge land inspect approach.forge
forge land locate approach.forge --reference autumn --uv 0.14 0.76
forge land check approach.forge
forge land capture approach.forge --reference autumn --walk cart_road --width 1280 --seconds 18 --fps 24 --out review
forge land capture approach.forge --reference autumn --stationary --seconds 4 --fps 24 --out wind-review
forge land bundle approach.forge --out approach.glb
```

`locate` reports nearby authored reference pins, the foremost named surface under that pixel in the saved 3D camera, and the intersection with the terrain beneath any occluding objects. A sky ray can miss. If the reference and the built scene diverge, their hits can identify different features. `check` returns a nonzero status when an authored pin leaves its tolerance. The distance uses normalized image coordinates, and the report includes error in source pixels. `pins_checked` counts the measurements and `views_without_pins` lists uncovered cameras by reference ID. `pins_in_tolerance` is null when there is no measurement or a view lacks pins, unless a measured pin failed. An explicit `check --reference ID` returns a nonzero status if the selected view has no pins. A bare `check` also validates terrain-only recipes.

`capture` writes the native matched still, a side-by-side comparison, labeled pin overlays, and an inspection report. Passing a named road or trail to `--walk` records an H.264 approach along its centerline. Use `--stationary` to record the saved camera into `stationary.mp4`. A still capture in the same output folder clears the previous movie listed in the inspection report.

For example, `wind meadow_breeze direction 1 0.28 strength 0.7` sends gusts along positive X and Z. The native renderer bends grass fans, verge tussocks, low herbs and seed heads from their local roots. Grass starts at rest at zero seconds, and poses and direct shadows depend on the sample time. Use `--time 1.5` to sample a still or start a movie at that offset in seconds. A native game can pass elapsed seconds as the fourth argument to `FrameRenderer::draw`. Tree canopies, exported GLB geometry, sky visibility and landscape picking use their rest pose. Native renders sample the selected material swatches in world space. The walking camera follows the same triangles as the rendered ground.

Edit a named declaration in place. Re-render from the saved camera to judge what changed. The per-part geometry fingerprint helps verify that a retained feature kept its shape and placement. A mature named cedar grows on the graded land before wheel wear. Deepening the ruts can expose its roots while preserving their geometry. Moving the ridge underneath can move the tree. A route's bed is part of the collidable terrain. Its native dressing can also appear as a named part.
