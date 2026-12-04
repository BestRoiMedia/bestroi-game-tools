# terrain/: 3D terrain + rule-based scatter + placement sanity (AI-facing)

One JSON verdict on stdout (`result` PASS/WARN/FAIL, `problems` [{code, where, detail, fix}], `next_actions`,
`renders`, `look_at`). Exit 0 PASS/WARN, 1 FAIL, 2 bad input. numpy/scipy/skimage in the shared venv; Blender
(headless, `--factory-startup`, never saves over a source file) for meshes, renders and scene reading.

```
PY=../_tools/.venv/bin/python
$PY ../_tools/terrain/terrain.py gen SPEC.json --out DIR [--no-blender]        # heightmap + maps + mesh + renders
$PY ../_tools/terrain/terrain.py scatter DIR SCATTER.json [--out DIR/instances.json]
$PY ../_tools/terrain/terrain.py placecheck DIR/instances.json --terrain DIR    # instances mode
$PY ../_tools/terrain/terrain.py placecheck SCENE.blend|.glb|.fbx [--ground-regex RX] [--corridors C.json] [--allow tree:bush]
$PY ../_tools/terrain/terrain.py demo [--out DIR]      # Appalachian hollow (demo/hollow*.json): gen + scatter
$PY ../_tools/terrain/terrain.py doctor | selftest [--no-blender]
../_tools/terrain/unity/test_import.sh DIR [DIR/instances.json]   # compile + run the Unity importer in a scratch project
```
Read every PNG in `renders` before calling a terrain finished (gates catch geometry, not taste).

## Coordinates (written into terrain.json and instances.json)
- Spec points are `[x, z]` metres in **Unity axes**: x east, z north, y up; terrain origin (0,0,0) at the south-west corner.
- `heightmap.raw`: uint16 **little-endian**, size `(2^n+1)^2`, row 0 = z 0 = `TerrainData.heights[0,*]`. Unity's own
  Import Raw: Depth 16, Byte Order Windows, Flip Vertically **off**, size = world_m x height_m x world_m.
- `*.png` maps are north-up images (row 0 = max z). Unity `Texture2D` y = 0 is the bottom row = z 0, so they load straight.
- World height = `raw / 65535 * height_m`. `normalize: "fit"` (default) shifts the lowest point to `floor_margin_m`.
- Blender = (x, y = Unity z, z = Unity y). `terrain.fbx` is pre-rotated so a default FBX import lands exactly on the
  RAW terrain in Unity; `terrain.glb` follows glTF/Godot (x, y, -z). Instances carry Unity pos/quaternion and a `godot` block.

## gen: SPEC.json
```jsonc
{"name": "hollow", "seed": 11, "size": 513, "world_m": 512, "height_m": 180,     // size must be 2^n+1
 "layers": [ {"type": "fbm|ridged|billow", "scale_m": 300, "octaves": 6, "amp_m": 46, "gain": 0.5, "lacunarity": 2,
              "sharpness": 1.6, "contrast": 1, "warp": {"amp_m": 45, "scale_m": 260}} ],      // summed; octaves rotated
 "shapes": [                                                // hand-authored control, applied in order
   {"type": "valley", "path": [[x,z],...], "width_m": 400, "floor_m": 44, "depth_m": 70, "depth_end_m": 58,
    "profile": "v|u", "power": 1.25, "soften": 0.85, "soften_m": 24},     // soften = calm noise on the floor
   {"type": "ramp", "from": [x,z], "to": [x,z], "rise_m": 22},
   {"type": "plateau", "center": [x,z], "radius_m": 40, "falloff_m": 20, "height_m": 80, "mode": "raise|set"},
   {"type": "edge_rise", "sides": "wen", "rise_m": 40, "width_m": 150},  // close a hollow / bowl
   {"type": "mask", "image": "paint.png", "op": "add|flatten|mul", "amp_m": 10}],  // painted masks (north-up PNG/npy)
 "terrace": {"steps": 8, "strength": 0.3, "sharp": 0.5},
 "erosion": {"stream_power": {"iterations": 40, "k": 0.008, "diffusion": 0.02},   // dendritic valleys (MFD flow)
             "hydraulic": {"droplets": 40000, "steps": 56, "capacity": 5, "erode": 0.3, "deposit": 0.25},
             "thermal": {"iterations": 25, "talus_deg": 34}, "smooth_m": 0.8},
 "rivers": [{"name": "creek", "route": "auto", "from": [x,z], "to": [x,z], "via": [], "width_m": 5, "depth_m": 1.4,
             "water_depth_m": 0.6, "bank_m": 5, "bank_deg": 35, "meander": {"amp_m": 5, "scale_m": 45}}],  // or "path"
 "roads":  [{"name": "road", "route": "auto", "from": [x,z], "to": [x,z], "width_m": 4.5, "shoulder_m": 1, "max_grade": 0.11,
             "bank_deg": 32, "max_cut_m": 4, "max_fill_m": 3, "avoid_water_m": 14, "water_cost": 40, "slope_cost": 6}],
 "pads":   [{"name": "house_1", "along": {"road": "road", "t": 0.2, "side": "auto|left|right", "gap_m": 3},
             "size_m": [13, 10], "blend_m": 3, "bank_deg": 30, "height_m": "auto", "max_above_road_m": 1.5},
            {"name": "barn", "center": [x,z], "size_m": [16, 12], "rot_deg": 20}],
 "splat": {"resolution": 512, "layers": [
   {"name": "grass", "color": [0.33,0.40,0.17], "base": true, "weight": 1.2, "when": {"slope": [null, 22, 8]}},
   {"name": "dirt", "when": {"flow": [2.2, null, 0.6]}, "force": {"road": 1.0}, "noise": {"scale_m": 25, "amount": 0.5}}]},
 "mesh": {"lod0_max_tris": 300000},
 "render": {"eye": [x, z, y], "target": [x, z, y], "lens": 30}}
```
- Order: noise -> shapes -> terraces -> erosion -> route rivers/roads -> carve roads -> pads (beside the finished road,
  never editing it) -> carve rivers (banks spare roads/pads; the wet channel cuts fords).
- Auto routes are least-cost paths (skimage): rivers follow low ground, roads minimise slope and keep `avoid_water_m`.
  Roads are grade-limited within max cut/fill; cut/fill banks and pad banks are capped at `bank_deg`.
- Splat `when` fields: `slope` (deg), `height` (m), `height01`, `flow` (log10 cells, MFD), `curvature` (1/m, + = gully),
  `dist_road`, `dist_water`, `dist_pad` (signed m, negative inside), `road`, `pad`, `water` (0..1). Each `[min, max, soft]`.
- Outputs in DIR: `heightmap.raw`, `heightmap.png` (16-bit), `height.npy`, `splat_control0..N.png` (RGBA, 4 layers each),
  `splat_<layer>.png`, `slope.png`, `flow.png`, `curvature.png`, `mask_road|water|pad.png`, `fields.npz`, `albedo.png`,
  `relief.png`, `mesh/terrain.glb|fbx` (`Terrain_LOD0..2` under `Terrain`, Unity LODGroup naming), `renders/terrain_34.png`,
  `terrain.json` (meta, pads, road/river paths + crossings, files).
- Gates: FAIL `CLIPPED`, `PAD_NOT_FLAT`, `PAD_OVERLAPS`, `ROAD_TOO_STEEP`, `RIVER_UPHILL`; WARN `PAD_CUT_BANK`,
  `ROAD_CROSSES_WATER` (place a bridge/ford at each listed crossing), `SPIKES`, `FLAT`.

## scatter: SCATTER.json
```jsonc
{"seed": 5,
 "kinds": [   // processed in order; earlier kinds win space (put houses/rocks before trees, trees before bushes)
  {"name": "house", "prefab": "Houses/Farmhouse", "place": "pads", "pads": ["house_1"], "proxy": "house", "height_m": 7.5},
  {"name": "oak", "prefab": "Trees/WhiteOak", "proxy": "tree_deciduous|tree_conifer|bush|rock|log|stump|box|cylinder",
   "model": "props/oak.glb",             // optional real model for the Blender render (pivot = base centre, metres)
   "spacing_m": 6, "density": 0.85,       // Poisson-disk min spacing, then thinned by density x rules x cluster
   "rules": {"slope": [null, 42, 4], "dist_road": [3.5, null, 1.5], "dist_water": [3, null], "splat": {"rock": [null, 0.4]}},
   "cluster": {"scale_m": 60, "threshold": 0.45, "softness": 0.12},
   "radius_m": 0.4, "base_radius_m": 0.4, "height_m": 19, "scale": [0.75, 1.25], "yaw": [0, 360],
   "align": 0.0,                          // 0 upright .. 1 ground normal
   "ground": "min|center|fit", "sink_m": 0.2, "clearance_m": 0.2, "max_slope_deg": 44,
   "allow_on_path": false, "colors": [[r,g,b], ...]},
  {"name": "marker", "place": "points", "points": [[x,z], ...]}],
 "exclusions": [{"circle": [x, z, r]}, {"polygon": [[x,z], ...]}, {"box": {"center": [x,z], "size_m": [w,d], "rot_deg": 0}}],
 "focus": [{"pad": "house_1", "back": -8}, {"eye": [x, z, agl], "target": [x, z, agl], "lens": 30}]}
```
- Rule windows are strict (0 outside `[min, max]`, ramp over `soft` inside). Pad houses face the road (+Z forward).
- Output `instances.json`: `{kind, prefab, position, rotation (quat xyzw), yaw_deg, scale, radius_m, height_m, sink_m,
  normal, godot{position, rotation}}` + counts; `renders/scatter_density.png` (top-down by kind, roads/creek drawn),
  `scatter_34.png`, `scatter_ground.png` (eye level on the road), `scatter_focus*.png`. The result is placechecked.
- `KIND_EMPTY` FAIL when a kind places nothing (unless `"optional": true`).

## placecheck
- **Instances mode** (`instances.json --terrain DIR`): base disc/footprint corners vs the heightfield; road = `dist_road`.
- **Scene mode** (.blend/.glb/.fbx/.obj): Blender reads the scene, ground = meshes matching `--ground-regex`
  (default terrain|ground|landscape|floor, else the widest mesh), raycast into a grid; every other top-level object
  (children merged) is a prop, kind = custom property `kind` or the name without `.001`/`_12` suffixes.
  `--corridors C.json` = `{"corridors": [{"name": "trail", "path": [[x,y],...], "width_m": 2.5}]}` in Blender XY.
- Codes (all FAIL), each with a `bbox` and fix: `FLOATING` (whole base above ground > `float_m`, or a hanging edge
  > `float_edge_m`), `BURIED` (> max(`bury_m`, `bury_frac` x height) + sink + slope allowance), `INTERPENETRATING`
  (footprint overlap > `pen_m`; meshes: > `pen_frac` of vertices inside the other's hull; `--allow A:B`),
  `ON_STEEP_SLOPE` (> kind `max_slope_deg` or `slope_deg`), `BLOCKS_PATH` (footprint in the road/corridor unless
  `allow_on_path`), `SCALE_OUTLIER` (height > `scale_ratio` x or < 1/`scale_ratio` of the kind median, >= 4 of a kind).
  Tune with `--tol float_m=0.1 --tol slope_deg=30`.
- Renders: `placecheck_top.png` (colour-coded rings + labels), Blender `placecheck_34.png` + `placecheck_focus*.png`
  (wire boxes + labels; props between camera and problem are hidden) or `placecheck_bl_top.png` in scene mode.

## Unity: `unity/TerrainToolImport.cs`
Editor script (not added to any game): menu **Tools > Terrain Tool > Import Terrain Folder...**, or batch
`-executeMethod BestRoi.TerrainTool.TerrainToolImport.Batch -terrainDir DIR [-instances F] [-prefabRoot Assets/Prefabs]
[-out Assets/TerrainTool] [-scene S.unity] [-preview P.png] [-report R.json] [-trees oak,hemlock]`.
RAW -> TerrainData, splat controls -> alphamaps + TerrainLayers (reuses `<out>/Layers/<name>.terrainlayer` or any
TerrainLayer asset with that name, else a flat-colour layer), instances -> prefabs (`<prefabRoot>/<prefab>.prefab`, else a
prefab with the same leaf name, else a grey `MISSING_` placeholder; listed in the report) or Terrain tree instances.
`unity/test_import.sh` compiles and runs it against a throwaway project in scratch.

## Demo: Appalachian hollow (Clover Bottom)
`terrain.py demo` = `demo/hollow.json` (512 m, closed on three sides, creek auto-routed with meanders, dirt road on the
bench with fords, four house pads along the road, stream-power gullies) + `demo/hollow_scatter.json` (houses on pads,
creek rocks in the water, boulders, hemlocks along the creek, poplars in coves, oaks on slopes, laurel understory).

## Options not installed (no purchases)
Gaea / World Machine / World Creator give stronger erosion and texture outputs and could feed `heightmap.raw` +
masks into `scatter`/`placecheck` (any 16-bit RAW + splat PNGs with a hand-written terrain.json). Unity's Terrain
Tools package (free) adds brush-based erosion inside the editor.

## Limits
- Droplet hydraulic erosion is a light detail pass; stream-power does the valley shaping. Single-tile terrains only.
- Roads are one path each (no junction blending); bridges are reported as crossings, not built.
- Scene-mode interpenetration uses convex hulls (concave props such as arches can false-positive: `--allow`).
- Proxy renders are for layout judgement; real look needs real prefabs (`model` per kind) or Unity.
