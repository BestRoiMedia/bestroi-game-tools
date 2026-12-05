# bestroi-game-tools

31 MIT-licensed game-production tools and pipeline integrations by Best ROI Media.

Full interactive catalog: https://bestroi.media/open-source

## Tool Index
- **3D, Worlds & Assets:** `forge/`, `models3d/`, `worldlabs/`, `model_opt/`, `refsheet/`, `refstudio/`, `assetfind/`, `unity_pack_audit/`
- **2D Art, Sprites & Vector:** `pixel/`, `sheets/`, `lottie/`, `illustrator/`, `adobe/`, `laigter/`, `light2d/`, `imagegen/`
- **Video, Audio & Motion:** `wan/`, `director/`, `audio/`, `fmod/`, `animlib/`, `motionbricks/`, `mixamo/`
- **Levels, QA & Store Ops:** `house_opener/`, `terrain/`, `tiledjs/`, `lookalike/`, `vision/`, `store/`, `ios/`, `keys/`

## Configuration
Copy `.env.example` to `.local.env` (or export environment variables) for optional GPU host or API overrides.

## License
MIT License (see `LICENSE`). See `THIRD_PARTY_NOTICES.md` for optional external runtime dependencies.

## Verified Tool Outputs

All outputs below were generated locally using synthetic/procedural inputs ($0 paid API calls). Browse interactive galleries at [bestroi.media/open-source](https://bestroi.media/open-source).

### `terrain` — WARN · 513x513 heightmap (512m), stream-power + hydraulic erosion, 2 ford crossings flagged

```sh
python3 terrain/terrain.py demo --out ./demo/terrain
```

**3/4 Blender render of eroded hollow heightfield, creek, and road bench**

![Three-quarter Blender render of procedurally eroded hollow terrain with carved creek and road](docs/showcase/terrain/terrain_34.png)

**Shaded relief map with carved valleys, road, and flat building pads**

![Shaded relief map showing dendritic valleys, road cut, and flat building pads](docs/showcase/terrain/relief.png)

**Rule-based Poisson-disk scatter density map over terrain masks**

![Top-down Poisson-disk prop scatter density map respecting slope, road, and water rules](docs/showcase/terrain/scatter_density.png)

<details>
<summary>Actual CLI JSON verdict</summary>

```json
{
  "result": "WARN",
  "cmd": "gen",
  "size": 513,
  "world_m": 512.0,
  "height_m": 180.0,
  "range_m": [1.0, 138.217],
  "stats": {
    "stream_power_mean_change_m": 1.106,
    "hydraulic_mean_change_m": 0.298,
    "water_cells": 1858,
    "road_cells": 2008,
    "slope_p50": 30.8,
    "slope_p95": 44.1
  },
  "problems": [
    {
      "code": "ROAD_CROSSES_WATER",
      "where": "hollow_road",
      "detail": "2 crossing(s)"
    }
  ]
}
```

</details>

### `house-opener` — PASS · Procedural box house opened, partitioned, LOD-baked, and walkability-verified

```sh
python3 house_opener/house_opener.py selftest
```

**Generated interior room partition and doorway layout plan**

![2D floor plan partitioning rooms and doorways inside procedural house shell](docs/showcase/house-opener/layout_plan.png)

**Walkability & player-clearance verification map (storey 0)**

![Walkability clearance heatmap for ground storey rooms and doorways](docs/showcase/house-opener/walk_storey0.png)

**Headless Blender EEVEE interior & cutaway contact sheet**

![EEVEE multi-angle interior and cutaway contact sheet of opened house](docs/showcase/house-opener/contact_sheet.png)

<details>
<summary>Actual CLI JSON verdict</summary>

```json
{
  "result": "WARN",
  "fails": [],
  "doors": [
    { "name": "front", "width": 1.094, "height": 2.24 },
    { "name": "doorway_0", "width": 1.1, "height": 2.2 }
  ],
  "warns": [
    { "code": "SHELL_OPEN_EDGES", "msg": "source shell has 132 open/non-manifold edges" }
  ]
}
```

</details>

### `model-opt` — PASS · 15,744 → 2,500 tris (6.3x reduction), albedo & normal maps baked

```sh
python3 model_opt/model_opt.py one ./demo/sculpt_high.glb --name sculpt --out ./demo/opt --tris 2500 --tex 1024
```

**Before (15,744 tris) vs. after (2,500 tris, 1024px) silhouette & texture match**

![Side-by-side before and after decimation render comparing 15,744 vs 2,500 triangles](docs/showcase/model-opt/compare.png)

**Baked 1024px tangent-space normal map preserving surface curvature**

![Baked 1024px tangent-space normal map from high-poly to decimated mesh](docs/showcase/model-opt/totem_normal.png)

<details>
<summary>Actual CLI JSON verdict</summary>

```json
{
  "name": "sculpt",
  "result": "PASS",
  "issues": [],
  "tris_before": 15744,
  "tris_after": 2500,
  "baked": true,
  "textures_out": {
    "albedo": "sculpt_albedo.png",
    "normal": "sculpt_normal.png"
  }
}
```

</details>

### `pixel` — PASS · 0.00 mean OKLab dE, 8 palette colors locked, tangent normal map generated

```sh
python3 pixel/pixel.py run ./demo/shield_raw.png --frames 1 --palette ./demo/palette.gpl --cell 48x48 --height 42 --out ./demo/pixel
```

**Grid-snapped, OKLab palette-locked 48x48 sprite (4x preview)**

![4x upscaled grid-snapped and palette-locked pixel-art shield sprite](docs/showcase/pixel/strip_x4.png)

**Generated Unity tangent-space normal map (G-up)**

![Generated Unity tangent-space normal map for pixel-art shield sprite](docs/showcase/pixel/shield_n.png)

<details>
<summary>Actual CLI JSON verdict</summary>

```json
{
  "result": "PASS",
  "problems": [],
  "metrics": {
    "pitch_source": "rescaled to height",
    "pitch": 3.357,
    "snap": { "mean_de": 0.0, "max_de": 0.0, "colours_used": 8 },
    "frame_heights": [42],
    "frame_widths": [36]
  }
}
```

</details>

### `lottie-kit` — PASS · 1/1 valid bodymovin JSON (60 fps, 3 layers, 0 negative scales)

```sh
python3 lottie/validate_lottie.py ./demo/lottie --fps 60 && python3 lottie/render_previews.py --src ./demo/lottie --out ./demo/out --contact
```

**Rendered 60 fps procedural Lottie preview GIF**

![Animated GIF preview of procedural geometric star and ring Lottie composition](docs/showcase/lottie-kit/badge_pulse.gif)

**Quantized multi-frame strip output for motion review**

![8-frame horizontal strip of procedural Lottie badge animation](docs/showcase/lottie-kit/badge_pulse_frames.png)

<details>
<summary>Actual CLI JSON verdict</summary>

```json
{
  "result": "PASS",
  "problems": [],
  "valid": 1,
  "total": 1,
  "python_lottie_load": true,
  "files": [
    { "file": "./demo/lottie/badge_pulse.json", "ok": true, "layers": 3, "frames": 60, "size_kb": 3 }
  ]
}
```

</details>

### `sheets` — PASS · 4 magenta-keyed props isolated cleanly onto checkerboard contact sheet

```sh
python3 sheets/key_colour.py ./demo/raw/*.png --key magenta --out-dir ./demo/keyed && python3 sheets/contact_sheet.py --out ./demo/contact_sheet.png --title "Synthetic Prop Kit" --row "Keyed=./demo/keyed/*.png:200" --checker
```

**Chroma-keyed props arranged on checkerboard contact sheet**

![Checkerboard contact sheet of four chroma-keyed synthetic prop sprites](docs/showcase/sheets/contact_sheet.png)

<details>
<summary>Actual CLI JSON verdict</summary>

```json
{
  "result": "PASS",
  "problems": [],
  "made": [
    { "out": "./demo/keyed/coin_cut.png", "size": [139, 139], "background_share": 0.632 },
    { "out": "./demo/keyed/emerald_cut.png", "size": [141, 153], "background_share": 0.73 },
    { "out": "./demo/keyed/orb_cut.png", "size": [131, 131], "background_share": 0.674 },
    { "out": "./demo/keyed/potion_cut.png", "size": [131, 131], "background_share": 0.674 }
  ]
}
```

</details>

### `light2d` — PASS · 15/15 synthetic lighting, CVD hazard, and route-readability cases passed

```sh
python3 light2d/light2d.py selftest
```

**Light-source and opening containment overlay (lights.png)**

![Light-source and window/door opening anchor containment diagnostic overlay](docs/showcase/light2d/lights.png)

**Hazard contrast across normal + 3 color-blindness simulations**

![Hazard contrast check across normal vision, protanopia, deuteranopia, and tritanopia](docs/showcase/light2d/hazards.png)

**Playable route median L* luminance heatmap**

![Playable corridor median L* luminance heatmap over 2D room](docs/showcase/light2d/route_heatmap.png)

<details>
<summary>Actual CLI JSON verdict</summary>

```json
{
  "result": "PASS",
  "problems": [],
  "cases": 15,
  "passed": 15
}
```

</details>

### `lookalike` — PASS · 3 distinct rooms, 3 pairs scored (mean similarity 0.011, max 0.034)

```sh
python3 lookalike/lookalike.py compare ./demo/rooms/*.png --out ./demo/lookalike
```

**Ranked room-pair similarity breakdown (pairs.png)**

![Ranked room-pair similarity report with DINOv2, structure, palette, and focal bars](docs/showcase/lookalike/pairs.png)

**Top-scoring room pair side-by-side inspection sheet**

![Side-by-side comparison of top-scoring synthetic room pair](docs/showcase/lookalike/pair_01.png)

**Uniform-scale room overview grid (grid.png)**

![All three synthetic rooms displayed at uniform scale](docs/showcase/lookalike/grid.png)

<details>
<summary>Actual CLI JSON verdict</summary>

```json
{
  "result": "PASS",
  "rooms": 3,
  "pairs_scored": 3,
  "set_stats": { "mean": 0.011, "sd": 0.016 },
  "top_pairs": [
    {
      "a": "flooded_cellar",
      "b": "hall_arch",
      "verdict": "PASS",
      "combined": 0.034
    }
  ]
}
```

</details>

### `audio-pipeline` — PASS · 0.9967 spectral seam match, 14.99s bar-aligned loop extracted offline ($0)

```sh
python3 audio/loopfind.py loop ./demo/ambient_raw.wav ./demo/ambient_loop.wav --xfade 1.0
```

<details>
<summary>Actual CLI JSON verdict</summary>

```json
{
  "result": "PASS",
  "problems": [],
  "loop": {
    "loop_start_s": 0.627,
    "loop_end_s": 15.613,
    "loop_len_s": 14.986,
    "match_spectral": 0.992,
    "candidates_checked": 5
  },
  "seam": {
    "click_ratio": 0.196,
    "level_jump_db": 1.5,
    "spectral_match": 0.9967,
    "ok": true
  }
}
```

</details>
