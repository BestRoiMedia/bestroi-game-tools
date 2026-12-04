# adobe/: Illustrator 2026 + Photoshop 2026 scripting bridge (AI-facing)

Drives the installed apps through `osascript` -> `do javascript` (ExtendScript). One JSON object on stdout
(`result`, `problems[]` with code/where/detail/fix, `next_actions`); exit 0 PASS/WARN, 1 FAIL, 2 bad input.

```
PY=../_tools/.venv/bin/python
$PY ../_tools/adobe/adobe.py doctor                     # installed / running / versions (never launches an app)
$PY ../_tools/adobe/adobe.py ops                        # every op and its parameters
$PY ../_tools/adobe/adobe.py ai IN.svg --ops '[{"op":"offset","distance":1.5},{"op":"export_png","path":"o.png","scale":2}]'
$PY ../_tools/adobe/adobe.py ai-brush IN.svg --brush "Charcoal - Feather" \
     --library "/Applications/Adobe Illustrator 2026/Presets.localized/en_US/Brushes/Artistic/Artistic_ChalkCharcoalPencil.ai" \
     --stroke-width 0.6 --out-svg o.svg --out-png o.png
$PY ../_tools/adobe/adobe.py ai-trace IN.png --preset "Black and White Logo" --out-svg o.svg
$PY ../_tools/adobe/adobe.py ps IN.png --ops '[{"op":"add_noise","amount":3},{"op":"export_layers","dir":"layers"}]'
$PY ../_tools/adobe/adobe.py selftest                   # offline: job building, op validation, error mapping
```
- **Illustrator ops**: `info`, `list_brushes`, `brush` (real brush, optionally loaded from a brush library .ai;
  `stroke_color: "fill"` strokes each path in its own fill colour; `min_area` skips small paths), `trace` (Image Trace
  with a preset / max colours / fidelities, then expand), `offset` (Offset Path live effect, expanded), `outline_stroke`,
  `expand_appearance`, `effect` (any LiveEffect XML, e.g. Roughen), `menu` (executeMenuCommand), `export_svg`,
  `export_png` (scale), `save_ai` (a copy).
- **Photoshop ops**: `info`, `gaussian_blur`, `add_noise`, `unsharp`, `median`, `resize`, `action` (set + name),
  `select_layer`, `flatten`, `export_png`, `export_layers` (each top-level layer alone -> DIR/NN_name.png).
- Safety: the input file is never written (an output path equal to the input FAILs); the script ALWAYS closes the
  document without saving (also on errors) and turns dialogs/alerts off; an app the run launched is quit afterwards
  (`--leave-open` keeps it). `--no-launch` FAILs instead of launching. `--keep` keeps the job dir (job.json, run.jsx).
- Errors are mapped: AUTOMATION_PERMISSION (-1743: Mitch enables the app under System Settings > Privacy & Security
  > Automation for the terminal/Claude app), APP_TIMEOUT (a modal dialog or a busy app), APP_NOT_RUNNING,
  SCRIPT_ERROR (ExtendScript message + line), OUTPUT_MISSING. Don't retry in a loop; report the fix.
- Live-tested 2026-11-08 (one run each, no permission prompt appeared): Illustrator 30.8.2 opened a pen SVG, exported
  SVG/PNG, applied Offset Path and the Charcoal - Feather brush from the Artistic library (13 s); Photoshop 27.11.0
  applied Add Noise + Gaussian Blur and exported the PNG + layers (15 s). Not live-tested yet: `trace`, `action`,
  `outline_stroke`, `effect`, `save_ai` (same mechanism; first use should be watched).

- **Illustrator 2027 (seen 2026-11-23):** the `outline_stroke` op opens a modal "Offset Path" dialog and the run hits
  APP_TIMEOUT; the dialog must be cancelled (Escape) in the app. Export-only ops (`export_svg`, `export_png`) work.
  The installed app reports itself as "Adobe Illustrator 2027" (doctor still shows 30.8.2).
