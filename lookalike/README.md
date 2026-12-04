# lookalike: full-room visual identity checker (AI-facing)

Mitch's rule (Games/CLAUDE.md, 2026-11-04): no two levels may look alike. A different file or hash is not proof.
Rooms must differ in architectural silhouette, composition, dominant focal feature, material/vegetation
arrangement and foreground route shape, reviewed as full native gameplay scenes at the same scale.
This tool ranks every pair of rooms and FAILs the ones that could be mistaken for each other. It ranks; you
still look at the pair sheets before acting.

```
PY=../_tools/.venv/bin/python        # from a game folder
$PY ../_tools/lookalike/lookalike.py grimwood . --out /private/tmp/claude-501/lookalike/run      # all Grimwood rooms
$PY ../_tools/lookalike/lookalike.py grimwood . --manor r,m2 --source native --out OUT          # one-screen rooms, screenshots only
$PY ../_tools/lookalike/lookalike.py grimwood . --source composite --out OUT                    # uniform composites
$PY ../_tools/lookalike/lookalike.py compare shots/*.png --rooms-dir data/rooms --out OUT        # any game, any renders
$PY ../_tools/lookalike/lookalike.py composite . m3_01_axe_vestibule --out x.png                 # Grimwood adapter only
$PY ../_tools/lookalike/lookalike.py doctor | selftest
```

## Axes (0 = clearly different, 1 = same scene)
| axis | measure |
|---|---|
| semantic | DINOv2-base global embedding (CLS + mean patch) cosine |
| structure | edge-orientation grid, Canny edge-density layout, luminance layout, DINO patch grid at matching positions; max over mirrored B |
| palette | Lab k-means palette transport + Lab histogram intersection (weight .10: recolouring never rescues a pair) |
| focal | spectral-residual saliency layout + peak position |
| route | tile grid: aspect, interior solids, standable surfaces, entry/exit (only with tile data) |

`combined` = .30 semantic + .30 structure + .20 route + .10 focal + .10 palette (renormalised if route missing).
FAIL `LOOKALIKE` combined >= 0.60; FAIL `SAME_SCENE` DINO cos >= .85 and structure >= .80, or DINO cos >= .93;
WARN `NEAR_LOOKALIKE` combined >= 0.48; WARN `SET_OUTLIER` z >= 3 in sets of 10+ and combined >= 0.384.
Notes on a problem: `MIXED_SOURCE` (screenshot vs composite), dark lantern rooms (darkness itself makes them alike).

## Inputs
- **Native screenshots first.** The Grimwood adapter ranks every screenshot folder under `review/` and `../Builds`
  by how many rooms it covers, then by recency, and takes each room from the best folder (one device, one HUD).
  HUD, buttons and letterbox are found as pixels identical across most screenshots of the same size; they are
  masked from every measure, inpainted for DINO, and cropped away.
- **Scrolling rooms** (larger than 20x12 tiles) use the full-stage composite in `auto`: a screenshot shows only
  part of them. Composite = `stage_bg` panels or the room's `bg` layers + the room's terrain atlas tiles
  (`tile.stone`/`tile.top`) + entry (blue) / exit (orange) doors + keys (yellow) / spikes (pink) / other hazards.
- `compare` works for any game: pass full-room PNGs; add `--rooms-dir` with `<stem>.json` holding `tiles`
  (rows of `#` solid, `=` platform), `entry`/`exit` `{col,row}` to enable the route axis.

## Eyes (read them)
`OUT/pairs.png` ranked top pairs with axis bars, `OUT/pair_NN_A__B.png` large side-by-side for the top 6,
`OUT/grid.png` all rooms at the same scale (14 px per tile; untiled images assumed 20 tiles wide).
`OUT/pairs.json` every pair with raw measures.

## Calibration (2026-11-08, honest limits)
- Ground truth: Grimwood pre-redesign native captures (`review/background-placement/registered_after`), where
  the room-identity redesign replaced repeated panelled halls (Dining, Gallery, Ballroom, Butler Hall, Portrait
  Hall vs Foyer) and the glasshouse reused a few paintings across rooms. Shared-painting pairs: combined >= 0.77
  and 17 pairs hit SAME_SCENE. Panelled halls: Foyer/Dining 0.73, Foyer/Ballroom 0.70, Dining/Ballroom 0.68,
  Foyer/Gallery 0.60 FAIL; every replaced room has a partner at >= WARN (Butler 0.54, Portrait 0.49).
- Selftest (123 pairs, all must match): procedural rooms + recolour / crop / mirror / recolour+crop variants
  must FAIL; 9 real pre-redesign fixtures (`fixtures/`, 768px JPG) with the three panelled-hall pairs >= WARN
  and 12 listed distinct pairs PASS; planted variants of a real room must FAIL.
- Thresholds were set on native screenshots. Composites score lower for the same pair (Foyer/Dining 0.63 vs
  0.73), so a composite PASS near 0.45 still deserves a look. The tool cannot tell an intended motif (a
  recurring manor style) from a lookalike; it flags, you judge.

## Dependencies
`_tools/.venv` (torch MPS, transformers, opencv, scikit-image, scipy) and `_tools/vision/embed.py`.
DINOv2-base downloads once to `~/.cache/huggingface`; embeddings cache in `~/.cache/vision_embed`.
