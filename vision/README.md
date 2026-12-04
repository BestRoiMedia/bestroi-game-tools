# vision: shared embeddings + classical descriptors

Small library other tools import (`lookalike`, `assetfind`). No paid calls; models run locally (MPS).

```python
import sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))     # -> _tools
from vision import embed as V
v = V.dino(["a.png", pil_img], size="base")          # (N, 2*D) L2-normalised CLS + mean-patch
v, grid = V.dino(paths, patches=True)                # + (N, 16, 16, D) patch grid
c = V.clip_image(paths); t = V.clip_text(["moonlit window"]); scores = c @ t.T
V.edge_orient_hist(img), V.edge_density_map(img), V.lum_layout(img), V.lab_hist(img)
V.palette(img) -> (lab_centres, weights); V.palette_similarity(p1, p2); V.saliency(img); V.cos(a, b); V.corr(a, b)
V.load_rgb(path, max_side)   # PNG/JPG/WEBP, SVG via resvg; alpha flattened on grey
```
- Models: `facebook/dinov2-small`, `facebook/dinov2-base`, `openai/clip-vit-base-patch32` (HF cache, offline after
  first download). DINO input is the whole frame squashed to 224 (no centre crop: full rooms matter).
- Disk cache `~/.cache/vision_embed/<model>/v1/` keyed by file sha256, pixel hash, or your `keys=`; `cache=False`
  for bulk indexers with their own store. Classical descriptors accept `weight=` (H x W, 0 = ignore, e.g. HUD).
- `_tools/.venv/bin/python vision/embed.py doctor | selftest` (selftest: recolour ranks closer than a different
  scene for DINO and edges; palette catches recolour; CLIP ranks red/blue text correctly; cache round trip).
