# laigter/: batch normal / specular / occlusion / parallax maps (AI-facing)

`laigter.py` runs Laigter 1.15.1 (`/Applications/laigter.app`) headless on sprites. One JSON verdict on stdout,
exit 0 PASS/WARN, 1 FAIL, 2 bad input.

```
PY=../_tools/.venv/bin/python
$PY ../_tools/laigter/laigter.py doctor
$PY ../_tools/laigter/laigter.py maps art/sprites --out art/sprites_maps --normal            # default is --normal
$PY ../_tools/laigter/laigter.py maps hero.png door.png --out out --all --set depth=400 --set bevel_depth=60
$PY ../_tools/laigter/laigter.py maps tiles/ -r --out out --normal --set tileable=1 --preset art/laigter/stone.preset
$PY ../_tools/laigter/laigter.py keys          # every --set name and the Laigter preset code it writes
$PY ../_tools/laigter/laigter.py selftest
```

- Outputs: `<name>_n.png` (normal), `_s` (specular), `_o` (occlusion), `_p` (parallax), flat in `--out`. The sprite's
  alpha is copied onto each map (`--no-alpha` to skip), as `pixel/asepipe.py` already did for normals.
- Checks: `NO_OUTPUT`, `SIZE_MISMATCH`, `NORMAL_Z` (FAIL), `FLAT_NORMAL` / `FLAT_MAP` (WARN with the knob to turn),
  `LAIGTER_GONE` (the app vanished after a run).
- Flags come from Laigter's source (`main.cpp`): `--no-gui -d a.png,b.png -l OUT --flatten -n -c -o -p -r preset`.
  We always pass an explicit file list (directory mode re-ingests old `_n.png` outputs) and never the `*-suffix`
  options (broken in 1.15). We never run `--help` or Laigter without `--no-gui`.
- `--set` writes a temporary `[Laigter Preset]` file (tab-separated codes); `--preset` takes one exported from
  Laigter's Presets window, and `--set` values override it.
- Normal maps are judged lit in the engine under a moving light, not as images.
