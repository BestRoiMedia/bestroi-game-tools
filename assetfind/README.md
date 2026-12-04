# assetfind: search all game art by text or example (AI-facing)

One index over every game in `Games/`. Find existing art before generating new art, find where an asset is
reused, and find near-duplicates.

```
PY=../_tools/.venv/bin/python   AF=../_tools/assetfind/assetfind.py
$PY $AF index                          # incremental; whole Games folder (or pass roots)
$PY $AF search "gothic arched window at night" --k 24 [--under "../Grimwood Manors"]
$PY $AF similar path/to/img.png --k 24 [--under DIR]
$PY $AF dupes [--under DIR] [--threshold 0.97]
$PY $AF stats | doctor | selftest
```
- Every query prints JSON hits (path + score) and writes a contact sheet PNG (default
  `/private/tmp/claude-501/assetfind/`, `--out` to change). Read the sheet.
- `search` uses CLIP ViT-B/32 text vs image (scores ~0.25-0.33 are good matches). `similar` uses DINOv2-small
  (>= 0.97 near-duplicate, >= 0.85 same subject/style). `dupes` = exact (same sha256, several paths) + near
  (DINO >= threshold, union-find groups, images >= 64 px), with cross-game group counts; full list in `dupes.json`.
- Index: `~/.cache/assetfind/index.sqlite` (`--db` or `ASSETFIND_DB` to override). Files are re-hashed only when
  size/mtime change; identical files share one embedding. Missing files are dropped on the next index of their root.
- Indexed: PNG, JPG, WEBP, SVG (rendered with resvg). Not indexed: GLB/FBX (no cheap thumbnailer), files > 60 MB,
  images < 16 px. Skipped dirs: Library, Builds, .git, node_modules, venvs, build outputs, DerivedData, Pods,
  .claude (worktrees), review, qa, anim_review, godot-docs. Key files (api.env, *.p8, play-service-account.json)
  are never opened.
- First full index (2026-11-08, Apple MPS): 147,365 image files scanned, 101,460 unique embedded (177 decode
  errors), ~13 min total (embedding ~130 images/s DINO+CLIP), DB 491 MB. A no-change re-index takes ~13 s.
- `dupes` groups are single-linkage, so animation frames, onion sheets and flat normal/AO maps chain into big
  groups. Groups spanning games are listed first, then those spanning folders. On the first index: 34,100 exact
  groups and 14,077 near groups (148 span games).
