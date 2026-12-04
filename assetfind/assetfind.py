#!/usr/bin/env python3
"""assetfind: search art across every game by text (CLIP) or by example image (DINOv2); find near-duplicates.
AI-facing: one JSON object on stdout, exit 0 PASS/WARN, 1 FAIL, 2 bad input. Run with _tools/.venv/bin/python.

  assetfind.py index [ROOT ...] [--limit N] [--max-seconds S]   incremental (path size+mtime, then sha256)
  assetfind.py search "moonlit gothic window" [--k 24] [--under PATH] [--out DIR]
  assetfind.py similar IMG [--k 24] [--under PATH] [--out DIR]
  assetfind.py dupes [--under PATH] [--threshold 0.97] [--min-side 64] [--out DIR]
  assetfind.py stats | doctor | selftest

ROOT defaults to the Games folder. Index: ~/.cache/assetfind/index.sqlite (env ASSETFIND_DB). Images: PNG, JPG,
WEBP, SVG (rendered with resvg). GLB is not indexed (no cheap thumbnailer). Skipped: Library, Builds, .git,
node_modules, venvs, build outputs, .claude worktrees, review/QA capture dirs, files > 60 MB, images < 16 px,
and the key files (api.env, *.p8, play-service-account.json are never opened). Identical files share one embedding.
Eyes: every search/similar/dupes writes a contact sheet PNG (path + score under each thumbnail).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from vision import embed as V  # noqa: E402

Image.MAX_IMAGE_PIXELS = 300_000_000
GAMES = HERE.parents[1]
DB = Path(os.environ.get("ASSETFIND_DB", Path.home() / ".cache" / "assetfind" / "index.sqlite"))
OUT_DEFAULT = Path("/private/tmp/claude-501/assetfind")
EXT = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
SKIP_DIRS = {"Library", "Builds", ".git", "node_modules", ".venv", "venv", "__pycache__", "build", "DerivedData",
             "Pods", ".gradle", "Temp", "Logs", "obj", "intermediates", ".claude", "review", "qa", "godot-docs",
             ".build", "xcuserdata", "site-packages", "anim_review", "Captures"}
SKIP_SUFFIX_DIRS = (".app", ".xcarchive", ".framework", ".appex", ".xcassets_tmp")
KEY_FILES = {"api.env", "play-service-account.json"}
MAX_BYTES = 60 << 20
DINO = "small"


def emit(obj, code=None):
    print(json.dumps(obj, indent=1, default=str))
    sys.exit({"PASS": 0, "WARN": 0, "FAIL": 1}.get(obj.get("result"), 2) if code is None else code)


def bad(detail, fix):
    emit({"result": "FAIL", "problems": [{"code": "BAD_INPUT", "where": "argv", "detail": detail, "fix": fix}],
          "next_actions": []}, 2)


# ------------------------------------------------------------------ db
def db(path=None):
    p = Path(path or DB)
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(p)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, sha TEXT, size INT, mtime REAL, "
              "w INT, h INT, seen REAL)")
    c.execute("CREATE INDEX IF NOT EXISTS files_sha ON files(sha)")
    c.execute("CREATE TABLE IF NOT EXISTS emb(sha TEXT PRIMARY KEY, dino BLOB, clip BLOB, w INT, h INT, err TEXT)")
    return c


def walk(roots):
    for root in roots:
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if d not in SKIP_DIRS and not d.endswith(SKIP_SUFFIX_DIRS)
                     and not d.startswith(".venv")]
            for f in fn:
                if f in KEY_FILES or f.endswith(".p8"):
                    continue
                if os.path.splitext(f)[1].lower() in EXT:
                    yield os.path.join(dp, f)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def thumb(path, side=256):
    """Fast decode to <= side px RGB on neutral grey (alpha kept as shape)."""
    if path.lower().endswith(".svg"):
        return V.render_svg(path, width=side)
    im = Image.open(path)
    w, h = im.size
    if w < 16 or h < 16:
        raise ValueError(f"tiny {w}x{h}")
    im.draft("RGB", (side * 2, side * 2))
    if getattr(im, "n_frames", 1) > 1:
        im.seek(0)
    im.thumbnail((side, side), Image.BILINEAR, reducing_gap=2.0)
    return V.flatten(im), (w, h)


def _prep(path):
    try:
        r = thumb(path)
        if isinstance(r, tuple):
            im, wh = r
        else:
            im, wh = r, r.size
        return path, im, wh, None
    except Exception as e:  # noqa: BLE001
        return path, None, (0, 0), repr(e)[:200]


def cmd_index(ns):
    t0 = time.time()
    roots = [Path(r).resolve() for r in (ns.roots or [GAMES])]
    for r in roots:
        if not r.exists():
            bad(f"root not found: {r}", "pass an existing folder")
    c = db(ns.db)
    now = time.time()
    known = {p: (s, sz, mt) for p, s, sz, mt in c.execute("SELECT path, sha, size, mtime FROM files")}
    have_emb = {s for (s,) in c.execute("SELECT sha FROM emb")}
    paths = list(walk(roots))
    scanned = len(paths)
    todo_hash = []
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            continue
        if st.st_size > MAX_BYTES or st.st_size == 0:
            continue
        k = known.get(p)
        if k and k[1] == st.st_size and abs(k[2] - st.st_mtime) < 1e-3:
            c.execute("UPDATE files SET seen=? WHERE path=?", (now, p))
            continue
        todo_hash.append((p, st.st_size, st.st_mtime))
    c.commit()
    # hash new/changed files
    with ThreadPoolExecutor(8) as ex:
        hashed = list(ex.map(lambda t: (t, sha256(t[0])), todo_hash))
    for (p, sz, mt), s in hashed:
        c.execute("INSERT OR REPLACE INTO files(path, sha, size, mtime, w, h, seen) VALUES(?,?,?,?,?,?,?)",
                  (p, s, sz, mt, 0, 0, now))
    c.commit()
    # embed unseen shas (one representative path each)
    rep = {}
    for p, s in c.execute("SELECT path, sha FROM files WHERE seen=?", (now,)):
        if s not in have_emb and s not in rep:
            rep[s] = p
    items = list(rep.items())
    if ns.limit:
        items = items[:ns.limit]
    embedded = errors = 0
    stopped_early = False
    B = 64
    with ThreadPoolExecutor(8) as ex:
        for s0 in range(0, len(items), B):
            if ns.max_seconds and time.time() - t0 > ns.max_seconds:
                stopped_early = True
                break
            chunk = items[s0:s0 + B]
            res = list(ex.map(lambda it: _prep(it[1]), chunk))
            ok = [(it[0], r) for it, r in zip(chunk, res) if r[1] is not None]
            for it, r in zip(chunk, res):
                if r[1] is None:
                    c.execute("INSERT OR REPLACE INTO emb(sha, dino, clip, w, h, err) VALUES(?,?,?,?,?,?)",
                              (it[0], None, None, 0, 0, r[3]))
                    errors += 1
            if ok:
                ims = [r[1] for _, r in ok]
                dv = V.dino(ims, size=DINO, batch=64, cache=False, keys=[s for s, _ in ok])
                cv = V.clip_image(ims, batch=64, cache=False, keys=[s for s, _ in ok])
                for (s, r), d, cl in zip(ok, dv, cv):
                    c.execute("INSERT OR REPLACE INTO emb(sha, dino, clip, w, h, err) VALUES(?,?,?,?,?,?)",
                              (s, d.astype(np.float16).tobytes(), cl.astype(np.float16).tobytes(),
                               r[2][0], r[2][1], None))
                embedded += len(ok)
            c.commit()
    # forget files under these roots that disappeared
    gone = 0
    for root in roots:
        cur = c.execute("DELETE FROM files WHERE path LIKE ? AND seen < ?", (str(root) + "/%", now))
        gone += cur.rowcount
    c.commit()
    n_files, = c.execute("SELECT COUNT(*) FROM files").fetchone()
    n_emb, = c.execute("SELECT COUNT(*) FROM emb WHERE dino IS NOT NULL").fetchone()
    dt = time.time() - t0
    remaining = len(rep) - embedded - errors
    res = "WARN" if (stopped_early or remaining > 0) else "PASS"
    probs = []
    if remaining > 0:
        probs.append({"code": "PARTIAL", "where": "index", "detail": f"{remaining} images not embedded yet",
                      "fix": "rerun index (incremental) without --limit/--max-seconds"})
    emit({"result": res, "problems": probs,
          "next_actions": ["assetfind.py search \"...\" or similar IMG"] if res == "PASS" else
          ["rerun: assetfind.py index (continues where it stopped)"],
          "roots": [str(r) for r in roots], "scanned_images": scanned, "hashed_new_or_changed": len(todo_hash),
          "embedded_now": embedded, "decode_errors": errors, "removed_missing": gone,
          "index_files": n_files, "index_unique_embedded": n_emb,
          "db": str(ns.db or DB), "db_mb": round(Path(ns.db or DB).stat().st_size / 1e6, 1),
          "seconds": round(dt, 1), "images_per_second": round(embedded / dt, 1) if dt else None})


# ------------------------------------------------------------------ query helpers
def load_matrix(c, kind, under=None):
    q = (f"SELECT f.path, e.{kind}, e.w, e.h, e.sha FROM files f JOIN emb e ON e.sha=f.sha "
         f"WHERE e.{kind} IS NOT NULL")
    args = []
    if under:
        q += " AND f.path LIKE ?"
        args.append(str(Path(under).resolve()) + "%")
    rows = c.execute(q, args).fetchall()
    if not rows:
        return [], None, [], []
    paths = [r[0] for r in rows]
    M = np.frombuffer(b"".join(r[1] for r in rows), np.float16).reshape(len(rows), -1).astype(np.float32)
    return paths, M, [(r[2], r[3]) for r in rows], [r[4] for r in rows]


def _font(sz):
    for f in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        if os.path.exists(f):
            try:
                return ImageFont.truetype(f, sz)
            except Exception:
                pass
    return ImageFont.load_default()


def contact(items, out, title, cell=200, cols=6):
    """items: [(path, label)] -> sheet PNG with checkerboard behind transparency."""
    f, ft = _font(11), _font(16)
    rows = max(1, (len(items) + cols - 1) // cols)
    H = 34 + rows * (cell + 34)
    sheet = Image.new("RGB", (cols * (cell + 8) + 8, H), (24, 26, 30))
    d = ImageDraw.Draw(sheet)
    d.text((8, 8), title[:160], fill=(235, 235, 235), font=ft)
    for k, (p, lab) in enumerate(items):
        x = 8 + (k % cols) * (cell + 8)
        y = 34 + (k // cols) * (cell + 34)
        try:
            im = V.render_svg(p, width=cell) if p.lower().endswith(".svg") else Image.open(p)
            im.draft("RGB", (cell * 2, cell * 2))
            im = im.convert("RGBA")
            im.thumbnail((cell, cell), Image.LANCZOS)
            bg = Image.new("RGBA", im.size, (90, 90, 90, 255))
            chk = Image.new("RGBA", im.size, (130, 130, 130, 255))
            m = Image.new("L", im.size, 0)
            md = ImageDraw.Draw(m)
            for yy in range(0, im.height, 12):
                for xx in range((yy // 12) % 2 * 12, im.width, 24):
                    md.rectangle([xx, yy, xx + 11, yy + 11], fill=255)
            bg.paste(chk, mask=m)
            bg.alpha_composite(im)
            sheet.paste(bg.convert("RGB"), (x + (cell - im.width) // 2, y + (cell - im.height) // 2))
        except Exception as e:  # noqa: BLE001
            d.text((x, y + cell // 2), f"unreadable {e!r}"[:40], fill=(240, 90, 90), font=f)
        rel = os.path.relpath(p, GAMES) if p.startswith(str(GAMES)) else p
        d.text((x, y + cell + 2), lab, fill=(250, 210, 90), font=f)
        d.text((x, y + cell + 16), ("..." + rel[-34:]) if len(rel) > 37 else rel, fill=(200, 200, 200), font=f)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return str(out)


def _rank(paths, M, q, k, shas, dedupe=True):
    s = M @ q
    order = np.argsort(-s)
    out, seen = [], set()
    for i in order:
        if dedupe and shas[i] in seen:
            continue
        seen.add(shas[i])
        out.append((paths[i], float(s[i])))
        if len(out) >= k:
            break
    return out


def _slug(t):
    return "".join(ch if ch.isalnum() else "_" for ch in t)[:40]


def cmd_search(ns):
    c = db(ns.db)
    paths, M, _, shas = load_matrix(c, "clip", ns.under)
    if M is None:
        emit({"result": "FAIL", "problems": [{"code": "EMPTY_INDEX", "where": str(ns.db or DB),
              "detail": "no embedded images (under filter?)", "fix": "run assetfind.py index"}],
              "next_actions": ["assetfind.py index"]})
    t = V.clip_text([ns.text, f"a game art asset: {ns.text}"]).mean(0)
    t = t / np.linalg.norm(t)
    hits = _rank(paths, M, t, ns.k, shas)
    out = Path(ns.out or OUT_DEFAULT) / f"search_{_slug(ns.text)}.png"
    sheet = contact([(p, f"{s:.3f}") for p, s in hits], out, f'CLIP search: "{ns.text}"')
    emit({"result": "PASS", "problems": [], "next_actions": [f"Read {sheet} to check the hits by eye"],
          "query": ns.text, "searched": len(paths), "hits": [{"path": p, "score": round(s, 4)} for p, s in hits],
          "contact_sheet": sheet, "note": "CLIP cosine; ~0.25+ is a decent match for short prompts"})


def cmd_similar(ns):
    if not Path(ns.image).exists():
        bad(f"no such image {ns.image}", "pass an image path")
    c = db(ns.db)
    paths, M, _, shas = load_matrix(c, "dino", ns.under)
    if M is None:
        emit({"result": "FAIL", "problems": [{"code": "EMPTY_INDEX", "where": str(ns.db or DB),
              "detail": "no embedded images", "fix": "run assetfind.py index"}], "next_actions": []})
    r = _prep(str(Path(ns.image).resolve()))
    if r[1] is None:
        bad(f"cannot decode {ns.image}: {r[3]}", "pass a PNG/JPG/WEBP/SVG")
    q = V.dino([r[1]], size=DINO, cache=False)[0]
    hits = _rank(paths, M, q, ns.k, shas)
    out = Path(ns.out or OUT_DEFAULT) / f"similar_{_slug(Path(ns.image).stem)}.png"
    sheet = contact([(str(Path(ns.image).resolve()), "QUERY")] + [(p, f"{s:.3f}") for p, s in hits], out,
                    f"DINO similar to {ns.image}")
    emit({"result": "PASS", "problems": [], "next_actions": [f"Read {sheet}"], "query": ns.image,
          "searched": len(paths), "hits": [{"path": p, "score": round(s, 4)} for p, s in hits],
          "contact_sheet": sheet, "note": "DINOv2 cosine; >= 0.97 near-duplicate, >= 0.85 same subject/style"})


def cmd_dupes(ns):
    import torch
    c = db(ns.db)
    paths, M, wh, shas = load_matrix(c, "dino", ns.under)
    if M is None:
        emit({"result": "FAIL", "problems": [{"code": "EMPTY_INDEX", "where": "index", "detail": "nothing indexed",
              "fix": "run assetfind.py index"}], "next_actions": []})
    t0 = time.time()
    # exact duplicates (same sha, several paths)
    by_sha = {}
    for p, s in zip(paths, shas):
        by_sha.setdefault(s, []).append(p)
    exact = [v for v in by_sha.values() if len(v) > 1]
    # near duplicates over unique shas
    uniq = {}
    for i, s in enumerate(shas):
        if s not in uniq and min(wh[i]) >= ns.min_side:
            uniq[s] = i
    idx = np.array(list(uniq.values()), dtype=int)
    X = torch.from_numpy(M[idx]).to(V.device()).half()
    n = len(idx)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    edges = 0
    Bk = 4096
    for s0 in range(0, n, Bk):
        S = X[s0:s0 + Bk] @ X.T
        ii, jj = torch.nonzero(S >= ns.threshold, as_tuple=True)
        ii, jj = ii.cpu().numpy() + s0, jj.cpu().numpy()
        for a, b in zip(ii, jj):
            if a < b:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[ra] = rb
                    edges += 1
    groups = {}
    for k in range(n):
        groups.setdefault(find(k), []).append(k)
    near = [g for g in groups.values() if len(g) > 1]
    near_out = []
    for g in near:
        members = [paths[idx[k]] for k in g]
        games = sorted({os.path.relpath(m, GAMES).split(os.sep)[0] for m in members})
        dirs = sorted({os.path.dirname(m) for m in members})
        kind = "cross_game" if len(games) > 1 else ("cross_dir" if len(dirs) > 1 else "same_dir")
        near_out.append({"count": len(members), "kind": kind, "games": games, "dirs": len(dirs),
                         "paths": members[:12]})
    # single-linkage chains frame sequences into huge groups: rank cross-game, then cross-dir, then same-dir
    order = {"cross_game": 0, "cross_dir": 1, "same_dir": 2}
    near_out.sort(key=lambda g: (order[g["kind"]], -g["count"]))
    cross = [g for g in near_out if g["kind"] == "cross_game"]
    sheet_items = []
    for g in near_out[:8]:
        for k, p in enumerate(g["paths"][:6]):
            sheet_items.append((p, f"group {near_out.index(g) + 1}" + (" (x%d)" % g["count"] if k == 0 else "")))
    out = Path(ns.out or OUT_DEFAULT) / "dupes.png"
    sheet = contact(sheet_items, out, f"near-duplicate groups (DINO >= {ns.threshold}): cross-game first, then cross-dir, then same-dir; largest first", cols=6)
    report = Path(ns.out or OUT_DEFAULT) / "dupes.json"
    report.write_text(json.dumps({"exact": exact, "near": near_out}, indent=1))
    emit({"result": "PASS", "problems": [], "next_actions": [f"Read {sheet}", f"full groups in {report}"],
          "images": len(paths), "unique_checked": n, "exact_dup_groups": len(exact),
          "exact_dup_files": sum(len(v) for v in exact), "near_dup_groups": len(near_out),
          "near_dup_cross_game_groups": len(cross),
          "near_dup_cross_dir_groups": sum(g["kind"] == "cross_dir" for g in near_out),
          "note": "groups are single-linkage: animation frames chain into large same_dir groups; "
                  "cross_game/cross_dir groups are listed first", "top_groups": near_out[:10], "contact_sheet": sheet,
          "report": str(report), "seconds": round(time.time() - t0, 1)})


def cmd_stats(ns):
    c = db(ns.db)
    n_files, = c.execute("SELECT COUNT(*) FROM files").fetchone()
    n_emb, = c.execute("SELECT COUNT(*) FROM emb WHERE dino IS NOT NULL").fetchone()
    n_err, = c.execute("SELECT COUNT(*) FROM emb WHERE err IS NOT NULL").fetchone()
    per = {}
    for (p,) in c.execute("SELECT path FROM files"):
        g = os.path.relpath(p, GAMES).split(os.sep)[0] if p.startswith(str(GAMES)) else "(outside Games)"
        per[g] = per.get(g, 0) + 1
    emit({"result": "PASS", "problems": [], "next_actions": [], "files": n_files, "unique_embedded": n_emb,
          "decode_errors": n_err, "per_game": dict(sorted(per.items(), key=lambda kv: -kv[1])),
          "db": str(ns.db or DB), "db_mb": round(Path(ns.db or DB).stat().st_size / 1e6, 1)})


def cmd_doctor(ns):
    probs = []
    info = {"db": str(ns.db or DB), "games_root": str(GAMES)}
    try:
        info["device"] = V.device()
    except Exception as e:  # noqa: BLE001
        probs.append({"code": "DEPS", "where": "python", "detail": repr(e), "fix": "use _tools/.venv/bin/python"})
    try:
        import subprocess
        subprocess.run(["resvg", "--version"], capture_output=True, check=True)
    except Exception:
        probs.append({"code": "NO_RESVG", "where": "PATH", "detail": "SVGs will fail", "fix": "brew install resvg"})
    if Path(ns.db or DB).exists():
        c = db(ns.db)
        info["indexed_files"], = c.execute("SELECT COUNT(*) FROM files").fetchone()
    else:
        probs.append({"code": "NO_INDEX", "where": str(DB), "detail": "index not built", "fix": "assetfind.py index"})
    res = "FAIL" if any(p["code"] == "DEPS" for p in probs) else ("WARN" if probs else "PASS")
    emit({"result": res, "problems": probs, "next_actions": [], **info})


def cmd_selftest(ns):
    """Builds a temp tree (shapes, an SVG, a copy, a near-dup, a key file decoy, a skipped dir), indexes it into a
    temp DB and checks: incremental reindex embeds 0, CLIP text finds the red circle, DINO finds the near-dup,
    dupes groups copy+near-dup, skipped/key files are never indexed."""
    import tempfile
    from PIL import ImageDraw as D
    probs = []
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "Games"
        (root / "gameA" / "art").mkdir(parents=True)
        (root / "gameB" / "art").mkdir(parents=True)
        (root / "gameA" / "Library").mkdir()
        rng = np.random.default_rng(0)

        def shape(kind, col, size=256, seed=0):
            im = Image.new("RGB", (size, size), (235, 235, 230))
            d = D.Draw(im)
            if kind == "circle":
                d.ellipse([40, 40, 216, 216], fill=col)
            elif kind == "square":
                d.rectangle([50, 50, 206, 206], fill=col)
            elif kind == "tri":
                d.polygon([(128, 30), (226, 220), (30, 220)], fill=col)
            elif kind == "noise":
                im = Image.fromarray(np.random.default_rng(seed).integers(0, 255, (size, size, 3), dtype=np.uint8))
            return im
        shape("circle", (220, 30, 30)).save(root / "gameA/art/red_circle.png")
        shape("square", (30, 60, 220)).save(root / "gameA/art/blue_square.png")
        shape("tri", (40, 180, 60)).save(root / "gameB/art/green_triangle.png")
        n = shape("noise", None, seed=3)
        n.save(root / "gameA/art/texture.png")
        n.save(root / "gameB/art/texture_copy.png")
        n2 = np.asarray(n).astype(int)
        n2[:20] = 255 - n2[:20]
        n2 = np.clip(n2 + rng.integers(-6, 6, n2.shape), 0, 255).astype(np.uint8)
        Image.fromarray(n2).save(root / "gameB/art/texture_edit.jpg", quality=92)
        (root / "gameB/art/star.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200"><polygon points="100,10 40,198 190,78 '
            '10,78 160,198" fill="gold"/></svg>')
        shape("circle", (0, 0, 0)).save(root / "gameA/Library/skip_me.png")
        (root / "api.env").write_text("NOT_A_SECRET=1\n")
        db_path = Path(td) / "idx.sqlite"
        py = sys.executable
        import subprocess

        def run(*a):
            r = subprocess.run([py, __file__, *a, "--db", str(db_path)], capture_output=True, text=True)
            try:
                return json.loads(r.stdout)
            except Exception:
                return {"result": "CRASH", "stderr": r.stderr[-800:]}
        r1 = run("index", str(root))
        if r1.get("embedded_now") != 6:
            probs.append({"code": "INDEX_COUNT", "where": "index", "detail": f"expected 6 unique embedded, got "
                          f"{r1.get('embedded_now')} ({r1.get('stderr', '')})", "fix": "check walk/skip rules"})
        r2 = run("index", str(root))
        if r2.get("embedded_now") != 0 or r2.get("hashed_new_or_changed") != 0:
            probs.append({"code": "NOT_INCREMENTAL", "where": "index", "detail": str(r2)[:300],
                          "fix": "size+mtime short-circuit broken"})
        st = run("stats")
        paths = []
        c = sqlite3.connect(db_path)
        paths = [p for (p,) in c.execute("SELECT path FROM files")]
        if any("Library" in p or p.endswith("api.env") for p in paths):
            probs.append({"code": "SKIP_RULE", "where": "walk", "detail": "skipped dir/key file indexed",
                          "fix": "fix SKIP_DIRS / KEY_FILES"})
        out = Path(td) / "eyes"
        s = run("search", "a red circle", "--k", "3", "--out", str(out))
        top = s.get("hits", [{}])[0].get("path", "")
        if not top.endswith("red_circle.png"):
            probs.append({"code": "CLIP_SEARCH", "where": "search", "detail": f"top hit {top}",
                          "fix": "check CLIP embeddings"})
        s2 = run("search", "a gold star", "--k", "3", "--out", str(out))
        if not s2.get("hits", [{}])[0].get("path", "").endswith("star.svg"):
            probs.append({"code": "SVG_SEARCH", "where": "search", "detail": str(s2.get("hits"))[:300],
                          "fix": "check resvg rendering"})
        sm = run("similar", str(root / "gameA/art/texture.png"), "--k", "3", "--out", str(out))
        names = [Path(h["path"]).name for h in sm.get("hits", [])]
        if "texture_edit.jpg" not in names[:3]:
            probs.append({"code": "DINO_SIMILAR", "where": "similar", "detail": str(names),
                          "fix": "check DINO embeddings"})
        du = run("dupes", "--threshold", "0.9", "--out", str(out))
        if du.get("exact_dup_groups") != 1 or du.get("near_dup_groups", 0) < 1:
            probs.append({"code": "DUPES", "where": "dupes", "detail": str({k: du.get(k) for k in (
                "exact_dup_groups", "near_dup_groups", "top_groups")})[:400], "fix": "check dupes grouping"})
        sheet_ok = Path(s.get("contact_sheet", "/nonexistent")).exists()
        if not sheet_ok:
            probs.append({"code": "EYES", "where": "contact sheet", "detail": "no sheet written", "fix": "bug"})
        # copy the eyes out for reading
        keep = OUT_DEFAULT / "selftest"
        keep.mkdir(parents=True, exist_ok=True)
        for f in out.glob("*.png"):
            (keep / f.name).write_bytes(f.read_bytes())
        emit({"result": "FAIL" if probs else "PASS", "problems": probs, "next_actions": [],
              "checks": {"index": {k: r1.get(k) for k in ("scanned_images", "embedded_now", "decode_errors")},
                         "reindex_embedded": r2.get("embedded_now"), "indexed_paths": len(paths),
                         "search_top": Path(top).name, "similar_top3": names,
                         "dupes": {k: du.get(k) for k in ("exact_dup_groups", "near_dup_groups")}},
              "eyes": str(keep)})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db")
    sp = ap.add_subparsers(dest="cmd")
    a = sp.add_parser("index")
    a.add_argument("roots", nargs="*")
    a.add_argument("--limit", type=int)
    a.add_argument("--max-seconds", type=float)
    s = sp.add_parser("search")
    s.add_argument("text")
    s.add_argument("--k", type=int, default=24)
    s.add_argument("--under")
    s.add_argument("--out")
    m = sp.add_parser("similar")
    m.add_argument("image")
    m.add_argument("--k", type=int, default=24)
    m.add_argument("--under")
    m.add_argument("--out")
    d = sp.add_parser("dupes")
    d.add_argument("--under")
    d.add_argument("--threshold", type=float, default=0.97)
    d.add_argument("--min-side", type=int, default=64)
    d.add_argument("--out")
    for name in ("stats", "doctor", "selftest"):
        sp.add_parser(name)
    for p in sp.choices.values():
        p.add_argument("--db", default=argparse.SUPPRESS)
    ns = ap.parse_args()
    if not ns.cmd:
        bad("no command", "index | search | similar | dupes | stats | doctor | selftest")
    {"index": cmd_index, "search": cmd_search, "similar": cmd_similar, "dupes": cmd_dupes, "stats": cmd_stats,
     "doctor": cmd_doctor, "selftest": cmd_selftest}[ns.cmd](ns)


if __name__ == "__main__":
    main()
