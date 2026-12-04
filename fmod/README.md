# fmod/: FMOD Studio from the command line (AI-facing)

`fmod.py` drives FMOD Studio 2.04 headless and reads projects without Studio. One JSON verdict on stdout
(`result`, `problems[{code,severity,where,detail,fix}]`, `next_actions`), exit 0 PASS/WARN, 1 FAIL, 2 bad input.

```
PY=../_tools/.venv/bin/python
$PY ../_tools/fmod/fmod.py doctor                                  # fmodstudiocl, version, ffmpeg, Studio open?, live port
$PY ../_tools/fmod/fmod.py new audio/fmod/MyGame                    # -> audio/fmod/MyGame/MyGame.fspro
$PY ../_tools/fmod/fmod.py add-events P.fspro --audio sfx/*.wav --each --folder SFX/UI --bank SFX
$PY ../_tools/fmod/fmod.py add-events P.fspro --audio rain.wav --folder Amb --loop --3d --bank Ambience
$PY ../_tools/fmod/fmod.py add-events P.fspro --spec events.json    # [{name, folder, audio[], loop, spatial, bank}]
$PY ../_tools/fmod/fmod.py info P.fspro                             # events (path, banks, audio, loop, 3D, params), banks
$PY ../_tools/fmod/fmod.py validate P.fspro --loudness [--strict] [--diagnostic]
$PY ../_tools/fmod/fmod.py build P.fspro [--banks SFX,Music] [--platforms Desktop]
$PY ../_tools/fmod/fmod.py live ping | live eval job.js | live add-events --audio a.wav --bank SFX
$PY ../_tools/fmod/fmod.py selftest                                 # scratch project: new, add, info, validate, build
```

- **Headless engine:** `/Applications/FMOD Studio.app/Contents/MacOS/fmodstudiocl` is a shell wrapper that runs Studio
  with `FMODSTUDIOCMDLINE=1 -platform minimal` (no window). We use its own `-build`, `-diagnostic` and `-script`
  flags; edits (`new`, `add-events`) are FMOD Scripting API JS run inside it. A build takes ~1 s for a small project.
- **info/validate** parse `Metadata/**/*.xml` directly (read-only, no Studio). Checks: `EVENT_NO_BANK` (WARN,
  FAIL with `--strict`; events only used inside other events are exempt), `EVENT_EMPTY`, `AUDIO_MISSING`,
  `AUDIO_REF_BROKEN`, `AUDIO_UNUSED` (INFO), `NO_MASTER_BANK`, `XML_PARSE`; `--loudness` (ffmpeg EBU R128):
  `SILENT`, `PEAK_HOT` (> -1 dBFS), `LOUDNESS_OUTLIER` (> 8 LU from its folder's median);
  `--diagnostic` adds Studio's own check.
- **add-events** is idempotent (an existing `event:/path` is skipped, INFO `EXISTS`), creates folders and banks,
  one file = Single instrument, several = Multi instrument (random playlist), `--loop`, `--3d` (adds the Spatializer).
  It refuses while the Studio GUI is open (two Studios on one project corrupt it): use `live add-events`.
- **live:** while Mitch has Studio open, its scripting terminal listens on `127.0.0.1:3663` (JS in, result string out).
  We never launch Studio; if nothing listens the verdict is `LIVE_NOT_OPEN`. Live mode is untested against a running
  GUI (no GUI was opened while building this); `live ping` is the first thing to try.
- Built banks land in `<project>/Build/<platform>/*.bank` (+ `Master.strings.bank`); copy them into the game.
- Studio 2.04 banks need FMOD Engine 2.04.x in the game (bank/engine major versions must match).
- The FMOD manual ships in the bundle: `Contents/Resources/documentation/FMOD Studio User Manual/` (scripting API pages).
