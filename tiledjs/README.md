# tiledjs/: Tiled's own engine, headless (AI-facing)

Runs Tiled 1.12.2 (`/Applications/Tiled.app`) without a window: its JavaScript API, a game's own Tiled extensions
(custom formats, validators) and its exporters. One JSON verdict on stdout, exit 0 PASS/WARN, 1 FAIL, 2 bad input.

**For map files (load, lint, render, generate TMJ) use [`../maps/`](../maps/) (`tmjlib.py`, `maps.py`).** This
directory only provides the Tiled-engine runner; it contains no file-format code.

```
PY=../_tools/.venv/bin/python
$PY ../_tools/tiledjs/tiledjs.py doctor                        # version, formats, evaluate ok, automap_headless
$PY ../_tools/tiledjs/tiledjs.py run tools/check_rooms.js --project game.tiled-project -- maps/room1.tmj
$PY ../_tools/tiledjs/tiledjs.py export maps/room1.tmx out/room1.tscn --format tscn      # Tiled's --export-map
$PY ../_tools/tiledjs/tiledjs.py export maps/room1.tmj out/room1.lvl --format mygame --project game.tiled-project
$PY ../_tools/tiledjs/tiledjs.py formats --project game.tiled-project
$PY ../_tools/tiledjs/tiledjs.py automap maps/room1.tmj --rules maps/rules.txt --out out/room1.tmj
$PY ../_tools/tiledjs/tiledjs.py selftest
```

- **run:** your script gets `ARGS` (strings after `--`), fills `RESULT` (returned as `outputs.result`), and has the
  whole `tiled` API (`tiled.mapFormatForFile(f).read(f)`, layer/tile/object editing, `format.write`, `TextFile`,
  `Process`). `tiled.log` lines come back in `outputs.log`; a thrown error is `SCRIPT_ERROR` with its stack.
- **Extensions:** Tiled's CLI does not load a project's `extensionsPath`, so `--export-map` cannot see custom
  formats. We `eval()` each `.js` there (plus `--ext FILE.js`) before your script, so registered formats work in
  `export`/`run`. `.mjs` module extensions can't be loaded this way (WARN `EXT_MODULE`).
- **automap:** Tiled 1.12.2 refuses AutoMapping outside the editor ("not supported for detached maps"; `tiled.open`
  says "Editor not available"). The command still tries, so a future Tiled that allows it just works; today it
  FAILs with `AUTOMAP_NEEDS_EDITOR` (open the map in Tiled, Map > AutoMap). `doctor` shows `automap_headless`.
- Every call uses `--new-instance`, so a Tiled window Mitch has open is never touched.
