# lottie: hand-authored Lottie helpers, validator, previews

```sh
python3 ../_tools/lottie/validate_lottie.py [art/lottie] [--fps 60|any] [--allow-images]      # JSON verdict
python3 ../_tools/lottie/render_previews.py [names] --bg "#FBF3E4" --bg-for clear_burst=#46425A --contact
python3 ../_tools/lottie/validate_lottie.py selftest
```
- `lotlib.py`: the shared builder helpers (`anim`, `hold`, `ellipse/rect/path/anim_path`, `fill/stroke/tint`,
  `group/layer/image_layer/comp/marker`, `star_path/heart_path/paw_items/sparkle_path/bolt_path/shard_path`,
  `pop_scale/fade/fly/cyclic_track`, `check_negative_scale`, `write`). Games keep their own animation functions and
  palettes in `tools/make_lottie.py` and import these instead of carrying a copy.
- `validate_lottie.py`: Go Commando's checker generalised (dirs/files, fps option, image layers for Paw Stack pets,
  JSON problems with fixes). Equal keyframe times are WARN (`KEY_SAME_TIME`): all four puzzle games have some.
- `render_previews.py`: GIF + 8-frame strip per file + contact sheet; re-runs itself with a python-lottie interpreter
  (`$LOTTIE_PY`, `_tools/.venv`, Paw Stack's venv). `--embed-dir/--embed-rename` embeds image assets for preview only.
- Motion still goes through `../_tools/anim/onion.py` (animation rule); previews are not the shipping player.
