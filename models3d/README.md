# models3d: Tripo + Meshy clients with spending guardrails (AI-facing JSON)

```sh
python3 ../_tools/models3d/tripo.py image3d ref.png --out art/models/fly --label fly --face-limit 16000 [--dry-run]
python3 ../_tools/models3d/tripo.py rig-check --task TID --out art/models/fly/rig-check --label fly
python3 ../_tools/models3d/tripo.py rig --task TID --rig-type biped --spec mixamo --out art/models/fly/rigged --label fly
python3 ../_tools/models3d/meshy.py image3d ref.png --out DIR --label NAME | text3d | retexture | rig | animate | get
python3 ../_tools/models3d/tripo.py balance ; python3 ../_tools/models3d/{tripo,meshy}.py selftest
```
- Superset of Go Commando's `tripo.py`/`meshy.py` (Chess Worlds had the same tripo and an older meshy without
  rig/animate) plus Fly Another Day's `model_pipeline.py`/`rig_models.py` (Tripo rig-check/rig, dispatch records).
- **Guardrails:** credits per task appended to `$MODELS_COSTS` or `./art/models/COSTS.md` (run from the game folder);
  `OUT/dispatch.json` written BEFORE every paid create and updated with the task id; rerunning with the same `--out`
  resumes that task (no new spend); a record without an id (lost response) is refused, never re-sent; paid creates
  are sent once (the originals retried creates on 5xx/timeouts, which could double-bill); `--dry-run` shows the body
  without key/upload/request; exit 3 = out of credits.
- Progress goes to stderr; stdout is one JSON object with `credits` and `paid_calls`.
- Views of a finished GLB: `../_tools/refsheet/render_views.py` (covers Fly Another Day's `render_mesh_views.py`).
