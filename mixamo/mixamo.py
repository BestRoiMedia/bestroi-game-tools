#!/usr/bin/env python3
"""mixamo.py: shared Mixamo animation library for every game (AI-facing: JSON on stdout, exit 0 ok / 1 problems / 2 bad input).

Clips live in `_tools/mixamo/library/` (FBX, skeleton only, X Bot rig, 30 fps) with `manifest.json`. Games copy the
clips they use with `install`. The FBX files are git-ignored (size and licence: no standalone redistribution); the
manifest and wishlist are committed, so the library can be re-exported from Mixamo at any time.

  python3 ../_tools/mixamo/mixamo.py list    [--tag walk] [--prefix haint_]           # what's in the library
  python3 ../_tools/mixamo/mixamo.py ingest  --meta RESULTS.json [--from ~/Downloads]   # move downloads into library
  python3 ../_tools/mixamo/mixamo.py inspect [DIR]                                      # Blender: frames, root travel
  python3 ../_tools/mixamo/mixamo.py install  --game . [--tag ...] [--prefix ...] [--names a,b] [--dest Assets/Game/Art/Mixamo]
        copies clips + their manifest entries into the game and installs the Unity import rules (Humanoid clips,
        loop/root settings from the manifest)

Getting new clips (Claude, in Mitch's signed-in mixamo.com tab; downloads need his OK):
  1. inject mixamo_page.js with the Chrome javascript tool; `await MX.search('zombie crawl')`
  2. add entries to library/wishlist.json ({"file", "prefix" or "id", "tags", "inPlace"})
  3. `await MX.download([{id, file, inPlace}])` -> ~/Downloads/<file>.fbx, returns per-clip meta: save it as RESULTS.json
  4. `ingest --meta RESULTS.json`, then `inspect`, then run clips through the Blender onion checker (_tools/anim/blender)
Mixamo's CSP blocks the page from posting files anywhere but Adobe, so browser downloads are the only route.
Licence: Mixamo clips are royalty-free inside games; don't redistribute the raw files on their own.
"""
import argparse, hashlib, json, os, shutil, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BLENDER = os.environ.get("BLENDER", "/Applications/Blender.app/Contents/MacOS/Blender")
LICENCE = "Mixamo (Adobe): royalty-free for use in games/projects; do not redistribute raw animation files standalone."


def out(obj, code=0):
    print(json.dumps(obj, indent=2)); sys.exit(code)


def load_manifest(dest: Path):
    p = dest / "manifest.json"
    return json.loads(p.read_text()) if p.exists() else {"source": "mixamo", "licence": LICENCE, "clips": {}}


def save_manifest(dest: Path, m):
    (dest / "manifest.json").write_text(json.dumps(m, indent=2, sort_keys=True))


LIB = HERE / "library"


def wishlist():
    p = LIB / "wishlist.json"
    return {c["file"]: c for c in json.loads(p.read_text()).get("clips", [])} if p.exists() else {}


# ---------------------------------------------------------------- ingest
def cmd_ingest(a):
    src = Path(os.path.expanduser(a.src)); LIB.mkdir(exist_ok=True)
    meta = json.loads(Path(a.meta).read_text()) if a.meta else []
    if isinstance(meta, dict): meta = meta.get("results", [])
    wish = wishlist(); m = load_manifest(LIB); moved, missing, failed = [], [], []
    for r in meta:
        if not r.get("ok"): failed.append({"file": r.get("file"), "error": r.get("error")}); continue
        name = Path(r["file"]).name; f = src / name
        if not f.exists():
            # Chrome adds " (1)" on clashes: take the newest match
            cands = sorted(src.glob(Path(name).stem + "*.fbx"), key=lambda p: p.stat().st_mtime)
            if not cands: missing.append(name); continue
            f = cands[-1]
        body = f.read_bytes()
        if not body.startswith(b"Kaydara FBX Binary"): failed.append({"file": name, "error": "not a binary FBX"}); continue
        shutil.move(str(f), LIB / name)
        w = wish.get(Path(name).stem, {})
        m["clips"][name] = {**w, **{k: v for k, v in r.items() if k != "ok"}, "file": name, "bytes": len(body),
                            "sha256": hashlib.sha256(body).hexdigest(), "ingested": time.strftime("%Y-%m-%dT%H:%M:%S")}
        moved.append(name)
    save_manifest(LIB, m)
    ok = bool(moved) and not missing and not failed
    out({"verdict": "PASS" if ok else ("WARN" if moved else "FAIL"), "library": str(LIB), "moved": len(moved),
         "missing": missing, "failed": failed, "total_in_library": len(m["clips"])}, 0 if moved else 1)


def select(m, a):
    names = set(a.names.split(",")) if getattr(a, "names", None) else None
    out_ = []
    for n, e in sorted(m["clips"].items()):
        stem = Path(n).stem
        if names and stem not in names and n not in names: continue
        if a.prefix and not stem.startswith(a.prefix): continue
        if a.tag and a.tag not in (e.get("tags") or []): continue
        out_.append((n, e))
    return out_


def cmd_list(a):
    m = load_manifest(LIB)
    rows = [{"clip": Path(n).stem, "tags": e.get("tags"), "seconds": e.get("duration"), "inPlace": e.get("inPlace"),
             "flags": (e.get("inspect") or {}).get("flags")} for n, e in select(m, a)]
    out({"library": str(LIB), "count": len(rows), "clips": rows})


# ---------------------------------------------------------------- install
def cmd_install(a):
    game = Path(a.game)
    if not (game / "Assets").is_dir(): out({"verdict": "FAIL", "error": f"{game} is not a Unity project"}, 2)
    m = load_manifest(LIB); chosen = select(m, a)
    if not chosen: out({"verdict": "FAIL", "error": "no clips match"}, 2)
    dest = game / a.dest
    if "Mixamo" not in dest.parts: dest = dest / "Mixamo"   # the importer keys off a folder named Mixamo
    dest.mkdir(parents=True, exist_ok=True)
    gm = load_manifest(dest)
    for n, e in chosen:
        shutil.copy2(LIB / n, dest / n); gm["clips"][n] = e
    save_manifest(dest, gm)
    ed = game / "Assets" / "Editor" / "Mixamo"; ed.mkdir(parents=True, exist_ok=True)
    shutil.copy(HERE / "unity" / "MixamoClipImporter.cs", ed / "MixamoClipImporter.cs")
    out({"verdict": "PASS", "dest": str(dest), "installed": [Path(n).stem for n, _ in chosen],
         "importer": str(ed / "MixamoClipImporter.cs"),
         "note": "Humanoid clips: the target character's model must also import as Humanoid (Avatar) to play them"})


# ---------------------------------------------------------------- inspect
INSPECT_PY = r'''
import bpy, json, sys, math
from mathutils import Vector
path = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=path, automatic_bone_orientation=False)
arm = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
r = {"file": path}
if not arm or not arm.animation_data or not arm.animation_data.action:
    r["error"] = "no armature/action"; print("@@" + json.dumps(r)); sys.exit()
act = arm.animation_data.action
f0, f1 = (int(x) for x in act.frame_range)
sc = bpy.context.scene
hips = next((b for b in arm.pose.bones if b.name.lower().endswith("hips")), arm.pose.bones[0])
pts = []
for f in range(f0, f1 + 1):
    sc.frame_set(f); pts.append((arm.matrix_world @ hips.head).copy())
sx = arm.matrix_world.to_scale().x or 1.0
travel = (Vector((pts[-1].x, pts[-1].y, 0)) - Vector((pts[0].x, pts[0].y, 0))).length
zs = [p.z for p in pts]
first = arm.pose.bones
r.update({"frames": f1 - f0 + 1, "fps": sc.render.fps, "bones": len(arm.pose.bones),
          "mixamo_rig": any(b.name.startswith("mixamorig") for b in arm.pose.bones),
          "hips": hips.name, "root_travel_m": round(travel, 3), "hips_height_m": [round(min(zs), 3), round(max(zs), 3)],
          "loop_gap_m": round((pts[-1] - pts[0]).length, 3)})
print("@@" + json.dumps(r))
'''


def cmd_inspect(a):
    dest = Path(a.dir); m = load_manifest(dest)
    if not Path(BLENDER).exists(): out({"verdict": "FAIL", "error": f"Blender not found at {BLENDER} (set BLENDER=)"}, 2)
    script = HERE / ".inspect_fbx.py"; script.write_text(INSPECT_PY)
    rows, bad = [], 0
    for f in sorted(dest.glob("*.fbx")):
        p = subprocess.run([BLENDER, "-b", "--factory-startup", "--python", str(script), "--", str(f)], capture_output=True, text=True, timeout=300)
        line = next((l for l in p.stdout.splitlines() if l.startswith("@@")), None)
        info = json.loads(line[2:]) if line else {"error": (p.stderr or p.stdout)[-400:]}
        e = m["clips"].setdefault(f.name, {"file": f.name})
        flags = []
        if "error" in info: flags.append("UNREADABLE")
        else:
            # Blender imports Mixamo FBX in centimetres scaled 0.01: travel is in metres already
            if e.get("inPlace") and info["root_travel_m"] > 0.25: flags.append("ROOT_MOTION_IN_INPLACE_CLIP")
            if e.get("loopable") and not e.get("inPlace") and info["loop_gap_m"] > 0.05 and info["root_travel_m"] < 0.05: flags.append("LOOP_GAP")
            if info["frames"] < 8: flags.append("SHORT")
            if not info["mixamo_rig"]: flags.append("NOT_MIXAMO_RIG")
        info["flags"] = flags; e["inspect"] = info
        bad += bool(flags); rows.append({"file": f.name, **{k: info.get(k) for k in ("frames", "root_travel_m", "hips_height_m", "error")}, "flags": flags})
    save_manifest(dest, m)
    script.unlink(missing_ok=True)
    out({"verdict": "WARN" if bad else "PASS", "dir": str(dest), "clips": rows,
         "next": "run each clip through the Blender onion checker (_tools/anim/blender) before it ships"}, 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    g = sp.add_parser("ingest"); g.add_argument("--meta", required=True); g.add_argument("--from", dest="src", default="~/Downloads")
    i = sp.add_parser("inspect"); i.add_argument("dir", nargs="?", default=str(LIB))
    for name in ("list", "install"):
        p = sp.add_parser(name); p.add_argument("--tag"); p.add_argument("--prefix"); p.add_argument("--names")
        if name == "install": p.add_argument("--game", default="."); p.add_argument("--dest", default="Assets/Game/Art/Mixamo")
    a = ap.parse_args()
    {"ingest": cmd_ingest, "inspect": cmd_inspect, "list": cmd_list, "install": cmd_install}[a.cmd](a)


if __name__ == "__main__":
    main()
