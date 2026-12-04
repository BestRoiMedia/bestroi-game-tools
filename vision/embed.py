"""Shared image/text embeddings + classical descriptors for _tools (AI-facing helpers).

Import from any tool:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # -> _tools
    from vision import embed as V

Learned embeddings (transformers, MPS when available, local HF cache in ~/.cache/huggingface):
    V.dino(images, size="small"|"base", patches=False) -> (N, D) L2-normalised CLS+mean-patch vectors
                                                       (+ (N, gh, gw, D) patch grids when patches=True)
    V.clip_image(images) -> (N, 512) L2-normalised      V.clip_text(["a moonlit hall"]) -> (N, 512)
`images` are file paths and/or PIL images. Results are cached on disk (~/.cache/vision_embed/<model>/) by file
sha256, by a hash of the pixels for PIL images, or by your own `keys=`; `cache=False` skips the disk cache
(bulk indexers that keep their own store, e.g. assetfind). Patch grids are stored only when patches=True.

Classical descriptors (numpy/opencv, no model):
    load_rgb(path, max_side)               PNG/JPG/WEBP/SVG (SVG via resvg) -> PIL RGB
    edge_orient_hist(img, grid, bins)      spatial grid of magnitude-weighted edge-orientation histograms
    lum_layout(img, shape)                 downsampled z-normalised luminance layout
    lab_hist(img, bins)                    normalised Lab colour histogram
    palette(img, k)                        k-means Lab palette (centres, weights)
    palette_similarity(p1, p2)             1 - EMD-like palette distance, in [0, 1]
    saliency(img, shape)                   spectral-residual saliency map, sums to 1
    cos(a, b)                              cosine similarity
Doctor / selftest:  python3 vision/embed.py doctor | selftest
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

CACHE = Path(os.environ.get("VISION_EMBED_CACHE", Path.home() / ".cache" / "vision_embed"))
MODELS = {
    "dino-small": "facebook/dinov2-small",
    "dino-base": "facebook/dinov2-base",
    "clip": "openai/clip-vit-base-patch32",
}
_loaded: dict = {}
PREP_VERSION = "v1"


# ---------------------------------------------------------------- io
def sha256_file(path, chunk=1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sha256_image(img: Image.Image) -> str:
    h = hashlib.sha256()
    h.update(f"{img.mode}{img.size}".encode())
    h.update(img.tobytes())
    return h.hexdigest()


def render_svg(path, width=512) -> Image.Image:
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "o.png"
        subprocess.run(["resvg", "--width", str(width), str(path), str(out)],
                       check=True, capture_output=True, timeout=60)
        return flatten(Image.open(out))


def flatten(img: Image.Image, bg=(128, 128, 128)) -> Image.Image:
    """RGBA/P/L -> RGB composited on a neutral grey (so transparent sprites compare by shape)."""
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        base = Image.new("RGB", img.size, bg)
        base.paste(img, mask=img.split()[-1])
        return base
    return img.convert("RGB")


def load_rgb(path, max_side: int | None = None) -> Image.Image:
    p = str(path)
    if p.lower().endswith(".svg"):
        img = render_svg(p, width=max_side or 512)
    else:
        img = Image.open(p)
        img.draft("RGB", (max_side or 4096, max_side or 4096))
        img = flatten(img)
    if max_side and max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.LANCZOS)
    return img


def _as_image(x) -> Image.Image:
    return x if isinstance(x, Image.Image) else load_rgb(x, 1024)


# ---------------------------------------------------------------- models
def device():
    import torch
    if torch.backends.mps.is_available():
        return "mps"
    return "cuda" if torch.cuda.is_available() else "cpu"


def _model(key):
    if key in _loaded:
        return _loaded[key]
    import torch  # noqa: F401
    from transformers import AutoImageProcessor, AutoModel, CLIPModel, CLIPProcessor
    from transformers.utils import logging as tlog
    tlog.set_verbosity_error()
    tlog.disable_progress_bar()
    name = MODELS[key]
    M, P = (CLIPModel, CLIPProcessor) if key == "clip" else (AutoModel, AutoImageProcessor)
    try:  # cached weights: no network round trip
        m, proc = M.from_pretrained(name, local_files_only=True), P.from_pretrained(name, local_files_only=True)
    except Exception:
        m, proc = M.from_pretrained(name), P.from_pretrained(name)
    m = m.eval().to(device())
    _loaded[key] = (m, proc)
    return _loaded[key]


def _key_for(x) -> str:
    if isinstance(x, Image.Image):
        return "img-" + sha256_image(x)
    return sha256_file(x)


def _cache_get(model, key):
    f = CACHE / model / PREP_VERSION / key[:2] / f"{key}.npz"
    if f.exists():
        try:
            return dict(np.load(f))
        except Exception:
            return None
    return None


def _cache_put(model, key, arrs: dict):
    f = CACHE / model / PREP_VERSION / key[:2] / f"{key}.npz"
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, **arrs)
    os.replace(tmp, f)


def _l2(v):
    v = np.asarray(v, dtype=np.float32)
    return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-8)


def dino(images, size="small", patches=False, batch=16, keys=None, cache=True):
    """DINOv2 embeddings. Square 224 centre-free resize (whole frame kept, aspect squashed) so
    the full room is seen; vector = concat(CLS, mean patch) L2-normalised. patches=True also
    returns the 16x16 patch grid (normalised per patch) for spatial comparisons."""
    import torch
    key_model = f"dino-{size}"
    out_v, out_p = [None] * len(images), [None] * len(images)
    todo = []
    keys = keys or [None] * len(images)
    for i, x in enumerate(images):
        k = keys[i] or (_key_for(x) if cache else None)
        keys[i] = k
        c = _cache_get(key_model, k) if cache else None
        if c is not None and (not patches or "patches" in c):
            out_v[i] = c["vec"]
            out_p[i] = c.get("patches")
        else:
            todo.append(i)
    if todo:
        m, _ = _model(key_model)
        mean = np.array([0.485, 0.456, 0.406], np.float32)
        std = np.array([0.229, 0.224, 0.225], np.float32)
        for s in range(0, len(todo), batch):
            idx = todo[s:s + batch]
            arr = []
            for i in idx:
                im = _as_image(images[i]).resize((224, 224), Image.BICUBIC)
                arr.append((np.asarray(im, np.float32) / 255 - mean) / std)
            t = torch.from_numpy(np.stack(arr).transpose(0, 3, 1, 2)).to(device())
            with torch.no_grad():
                h = m(pixel_values=t).last_hidden_state.float().cpu().numpy()
            for j, i in enumerate(idx):
                cls, pt = h[j, 0], h[j, 1:]
                vec = _l2(np.concatenate([_l2(cls), _l2(pt.mean(0))]))
                g = int(round(np.sqrt(pt.shape[0])))
                grid = _l2(pt.reshape(g, g, -1)).astype(np.float16)
                out_v[i], out_p[i] = vec, grid
                if cache:
                    _cache_put(key_model, keys[i], {"vec": vec, "patches": grid} if patches else {"vec": vec})
    V = np.stack(out_v).astype(np.float32)
    if patches:
        return V, np.stack(out_p).astype(np.float32)
    return V


def clip_image(images, batch=32, keys=None, cache=True):
    import torch
    out = [None] * len(images)
    todo = []
    keys = keys or [None] * len(images)
    for i, x in enumerate(images):
        k = keys[i] or (_key_for(x) if cache else None)
        keys[i] = k
        c = _cache_get("clip", k) if cache else None
        if c is not None:
            out[i] = c["vec"]
        else:
            todo.append(i)
    if todo:
        m, proc = _model("clip")
        for s in range(0, len(todo), batch):
            idx = todo[s:s + batch]
            ims = [_as_image(images[i]) for i in idx]
            inp = proc(images=ims, return_tensors="pt").to(device())
            with torch.no_grad():
                f = m.get_image_features(**inp)
                f = getattr(f, "pooler_output", f)
            f = _l2(f.float().cpu().numpy())
            for j, i in enumerate(idx):
                out[i] = f[j]
                if cache:
                    _cache_put("clip", keys[i], {"vec": f[j]})
    return np.stack(out).astype(np.float32)


def clip_text(texts):
    import torch
    m, proc = _model("clip")
    inp = proc(text=list(texts), return_tensors="pt", padding=True).to(device())
    with torch.no_grad():
        f = m.get_text_features(**inp)
        f = getattr(f, "pooler_output", f)
    return _l2(f.float().cpu().numpy())


def cos(a, b) -> float:
    a, b = np.ravel(a).astype(np.float64), np.ravel(b).astype(np.float64)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))


# ---------------------------------------------------------------- classical
def _gray(img: Image.Image, w=None, h=None) -> np.ndarray:
    if w:
        img = img.resize((w, h), Image.BILINEAR)
    return np.asarray(img.convert("L"), np.float32) / 255.0


def edge_orient_hist(img, grid=(4, 8), bins=8, size=(512, 288), weight=None):
    """HOG-like: (gh, gw, bins) magnitude-weighted orientation histograms (orientation mod 180),
    each cell L2-normalised, flattened. `weight` (H,W in [0,1]) masks pixels (e.g. HUD)."""
    import cv2
    g = _gray(img, *size)
    g = cv2.GaussianBlur(g, (0, 0), 1.2)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    if weight is not None:
        mag = mag * cv2.resize(weight.astype(np.float32), size, interpolation=cv2.INTER_AREA)
    ang = (np.arctan2(gy, gx) % np.pi) / np.pi * bins
    b0 = np.floor(ang).astype(int) % bins
    frac = ang - np.floor(ang)
    gh, gw = grid
    H, W = g.shape
    out = np.zeros((gh, gw, bins), np.float32)
    ys = (np.arange(H) * gh // H)
    xs = (np.arange(W) * gw // W)
    cell = ys[:, None] * gw + xs[None, :]
    flat = out.reshape(-1)
    np.add.at(flat, (cell * bins + b0).ravel(), (mag * (1 - frac)).ravel())
    np.add.at(flat, (cell * bins + (b0 + 1) % bins).ravel(), (mag * frac).ravel())
    out = flat.reshape(gh, gw, bins)
    out = out / (np.linalg.norm(out, axis=-1, keepdims=True) + 1e-6)
    return out.ravel()


def edge_density_map(img, shape=(9, 16), size=(512, 288), weight=None):
    """Where the structure is: Canny edge density per cell, z-normalised (silhouette layout)."""
    import cv2
    g = (_gray(img, *size) * 255).astype(np.uint8)
    e = cv2.Canny(cv2.GaussianBlur(g, (5, 5), 1.5), 40, 110).astype(np.float32) / 255
    if weight is not None:
        e = e * cv2.resize(weight.astype(np.float32), size, interpolation=cv2.INTER_AREA)
    d = cv2.resize(e, (shape[1], shape[0]), interpolation=cv2.INTER_AREA)
    return (d - d.mean()) / (d.std() + 1e-6)


def lum_layout(img, shape=(9, 16)):
    g = _gray(img, 256, 144)
    import cv2
    d = cv2.resize(g, (shape[1], shape[0]), interpolation=cv2.INTER_AREA)
    return (d - d.mean()) / (d.std() + 1e-6)


def _lab(img, size=(160, 90)):
    from skimage.color import rgb2lab
    return rgb2lab(np.asarray(img.resize(size, Image.BILINEAR), np.float32) / 255.0).reshape(-1, 3)


def lab_hist(img, bins=(8, 12, 12), weight=None):
    lab = _lab(img)
    w = None
    if weight is not None:
        import cv2
        w = cv2.resize(weight.astype(np.float32), (160, 90), interpolation=cv2.INTER_AREA).ravel()
    h, _ = np.histogramdd(lab, bins=bins, range=((0, 100), (-60, 60), (-60, 60)), weights=w)
    h = h.ravel()
    return h / (h.sum() + 1e-9)


def palette(img, k=6, weight=None, seed=0):
    """k-means palette in Lab: (centres (k,3), weights (k,))."""
    from scipy.cluster.vq import kmeans2
    lab = _lab(img)
    if weight is not None:
        import cv2
        w = cv2.resize(weight.astype(np.float32), (160, 90), interpolation=cv2.INTER_AREA).ravel()
        lab = lab[w > 0.5]
    rng = np.random.default_rng(seed)
    sample = lab[rng.choice(len(lab), min(len(lab), 6000), replace=False)]
    c, lbl = kmeans2(sample, k, minit="++", seed=seed)
    wts = np.bincount(lbl, minlength=k).astype(np.float32)
    keep = wts > 0
    return c[keep], wts[keep] / wts.sum()


def palette_similarity(p1, p2, scale=40.0) -> float:
    """Greedy transport between two Lab palettes (dE76); returns exp(-cost/scale) in (0, 1]."""
    (c1, w1), (c2, w2) = p1, p2
    D = np.linalg.norm(c1[:, None, :] - c2[None, :, :], axis=-1)
    a, b = w1.copy(), w2.copy()
    cost = 0.0
    for idx in np.argsort(D, axis=None):
        i, j = divmod(int(idx), D.shape[1])
        f = min(a[i], b[j])
        if f > 0:
            cost += f * D[i, j]
            a[i] -= f
            b[j] -= f
    return float(np.exp(-cost / scale))


def saliency(img, shape=(9, 16), weight=None):
    """Spectral-residual saliency (Hou & Zhang 2007) on a 128px image; returns (shape) map summing to 1."""
    import cv2
    g = _gray(img, 128, 72)
    F = np.fft.fft2(g)
    logA = np.log(np.abs(F) + 1e-8)
    res = logA - cv2.blur(logA, (3, 3))
    sal = np.abs(np.fft.ifft2(np.exp(res + 1j * np.angle(F)))) ** 2
    sal = cv2.GaussianBlur(sal.astype(np.float32), (0, 0), 3)
    if weight is not None:
        sal = sal * cv2.resize(weight.astype(np.float32), (128, 72), interpolation=cv2.INTER_AREA)
    m = cv2.resize(sal, (shape[1], shape[0]), interpolation=cv2.INTER_AREA)
    return m / (m.sum() + 1e-12)


def corr(a, b) -> float:
    a, b = np.ravel(a).astype(np.float64), np.ravel(b).astype(np.float64)
    a, b = a - a.mean(), b - b.mean()
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))


# ---------------------------------------------------------------- CLI
def _emit(obj, code):
    print(json.dumps(obj, indent=1))
    sys.exit(code)


def doctor():
    probs = []
    info = {}
    try:
        import torch
        import transformers
        info.update(torch=torch.__version__, transformers=transformers.__version__, device=device())
    except Exception as e:  # pragma: no cover
        probs.append({"code": "NO_TORCH", "where": "python", "detail": str(e),
                      "fix": "run with _tools/.venv/bin/python"})
    from huggingface_hub import try_to_load_from_cache
    for k, name in MODELS.items():
        f = try_to_load_from_cache(name, "config.json")
        info[k] = "cached" if isinstance(f, str) else "missing (downloads on first use)"
    try:
        subprocess.run(["resvg", "--version"], capture_output=True, check=True)
        info["resvg"] = "ok"
    except Exception:
        probs.append({"code": "NO_RESVG", "where": "PATH", "detail": "resvg missing: SVG input disabled",
                      "fix": "brew install resvg"})
    info["cache"] = str(CACHE)
    res = "FAIL" if any(p["code"] == "NO_TORCH" for p in probs) else ("WARN" if probs else "PASS")
    _emit({"result": res, "problems": probs, "next_actions": [], **info}, 1 if res == "FAIL" else 0)


def selftest():
    """Procedural checks: same image > recolour > different; CLIP text ranks matching colour."""
    rng = np.random.default_rng(1)
    def scene(seed):
        r = np.random.default_rng(seed)
        a = np.zeros((288, 512, 3), np.uint8) + r.integers(20, 90, 3).astype(np.uint8)
        from PIL import ImageDraw
        im = Image.fromarray(a)
        d = ImageDraw.Draw(im)
        for _ in range(12):
            x, y = r.integers(0, 480), r.integers(0, 260)
            w, h = r.integers(20, 160), r.integers(20, 160)
            col = tuple(int(v) for v in r.integers(0, 255, 3))
            (d.rectangle if r.random() < .5 else d.ellipse)([x, y, x + w, y + h], fill=col)
        return im
    A, B = scene(1), scene(2)
    A2 = Image.fromarray(np.asarray(A)[:, :, ::-1].copy())  # channel swap recolour
    probs = []
    checks = {}
    v = dino([A, A2, B])
    checks["dino_recolour"] = round(cos(v[0], v[1]), 3)
    checks["dino_different"] = round(cos(v[0], v[2]), 3)
    if not checks["dino_recolour"] > checks["dino_different"]:
        probs.append({"code": "DINO_ORDER", "where": "dino", "detail": str(checks), "fix": "check model weights"})
    e = [edge_orient_hist(x) for x in (A, A2, B)]
    checks["edge_recolour"], checks["edge_different"] = round(cos(e[0], e[1]), 3), round(cos(e[0], e[2]), 3)
    if not checks["edge_recolour"] > checks["edge_different"]:
        probs.append({"code": "EDGE_ORDER", "where": "edge_orient_hist", "detail": str(checks), "fix": "bug"})
    p = [palette(x) for x in (A, A, A2)]
    checks["palette_same"], checks["palette_recolour"] = (round(palette_similarity(p[0], p[1]), 3),
                                                          round(palette_similarity(p[0], p[2]), 3))
    if not checks["palette_same"] > checks["palette_recolour"]:
        probs.append({"code": "PALETTE_ORDER", "where": "palette", "detail": str(checks), "fix": "bug"})
    red = Image.new("RGB", (224, 224), (220, 20, 20))
    blue = Image.new("RGB", (224, 224), (20, 40, 220))
    t = clip_text(["a plain red square", "a plain blue square"])
    iv = clip_image([red, blue])
    s = iv @ t.T
    checks["clip_diag"] = [round(float(s[0, 0] - s[0, 1]), 3), round(float(s[1, 1] - s[1, 0]), 3)]
    if not (s[0, 0] > s[0, 1] and s[1, 1] > s[1, 0]):
        probs.append({"code": "CLIP_ORDER", "where": "clip", "detail": str(checks), "fix": "check model weights"})
    # cache round trip
    v2 = dino([A])
    if cos(v2[0], v[0]) < 0.999:
        probs.append({"code": "CACHE", "where": "dino cache", "detail": "cached vector differs", "fix": "clear cache"})
    _emit({"result": "FAIL" if probs else "PASS", "problems": probs, "next_actions": [], "checks": checks},
          1 if probs else 0)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "doctor"
    if cmd == "doctor":
        doctor()
    elif cmd == "selftest":
        selftest()
    else:
        _emit({"result": "FAIL", "problems": [{"code": "BAD_CMD", "where": "argv", "detail": cmd,
                                                "fix": "doctor | selftest"}], "next_actions": []}, 2)
