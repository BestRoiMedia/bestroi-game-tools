#!/usr/bin/env python3
"""Cut Tripo/Meshy models down for phones and the web.   AI-facing: one JSON verdict on stdout.

  python3 ../_tools/model_opt/model_opt.py one SRC --name NAME --out DIR [--tris 12000] [--tex 1024]
  python3 ../_tools/model_opt/model_opt.py batch LIST.json --out-root DIR      # [{"src","name","tris"?,"tex"?}, ...]

SRC = a model folder (pbr_model.glb + optional anim_<clip>.glb, as Tripo/Meshy jobs leave them) or one .glb.
Output per model: NAME.fbx (one mesh + rig, every anim_<clip>.glb as a take named <clip>), NAME_albedo/normal/ms/ao.png
at --tex px, preview_before/after.png and compare.png (look at it: silhouette and face must survive), report.json.
Unity side: copy DIR into Assets/Game/Art/Models/NAME/ and run the game's model-library sync (materials + clip loops).

Budgets (triangles): hero weapon 15k, standard enemy 8-12k, boss 15-25k, props 1-4k. Bake at 2048 (default): baking straight to 1024 smears detail; let the engine downscale per platform.
Exit 0 = PASS/WARN, 1 = FAIL, 2 = bad input.
"""
import argparse, json, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BLENDER = os.environ.get("BLENDER", "/Applications/Blender.app/Contents/MacOS/Blender")


def run_one(src, name, out, tris, tex, preview=True):
    if not os.path.exists(src):
        return {"name": name, "result": "FAIL", "error": f"missing {src}"}
    job = {"src": os.path.abspath(src), "out": os.path.abspath(out), "name": name, "tris": tris, "tex": tex, "preview": preview}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(job, f); jp = f.name
    p = subprocess.run([BLENDER, "-b", "-P", os.path.join(HERE, "optimize_blend.py"), "--", jp],
                       capture_output=True, text=True)
    os.unlink(jp)
    line = next((l for l in p.stdout.splitlines() if l.startswith("REPORT ")), None)
    if line is None:
        err = [l for l in (p.stdout + p.stderr).splitlines() if "Error" in l or "Traceback" in l or "error" in l.lower()][-8:]
        return {"name": name, "result": "FAIL", "error": "blender produced no report", "log": err}
    rep = json.loads(line[7:])
    sizes = {f: os.path.getsize(os.path.join(out, f)) for f in os.listdir(out) if f.endswith((".fbx", ".png")) and not f.startswith(("preview", "compare"))}
    rep["output_mb"] = round(sum(sizes.values()) / 1048576, 2)
    src_bytes = sum(os.path.getsize(os.path.join(src, f)) for f in os.listdir(src) if f.endswith(".glb")) if os.path.isdir(src) else os.path.getsize(src)
    rep["source_mb"] = round(src_bytes / 1048576, 2)
    if preview and os.path.exists(os.path.join(out, "preview_after.png")):
        from PIL import Image, ImageDraw
        a, b = Image.open(os.path.join(out, "preview_before.png")), Image.open(os.path.join(out, "preview_after.png"))
        c = Image.new("RGB", (a.width * 2, a.height + 24), "white"); c.paste(a, (0, 0)); c.paste(b, (a.width, 0))
        d = ImageDraw.Draw(c)
        d.text((8, a.height + 6), f"before: {rep.get('tris_before')} tris", fill="black")
        d.text((a.width + 8, a.height + 6), f"after: {rep.get('tris_after')} tris, {tex}px", fill="black")
        c.save(os.path.join(out, "compare.png")); rep["compare"] = os.path.join(out, "compare.png")
    json.dump(rep, open(os.path.join(out, "report.json"), "w"), indent=1)
    return rep


def main():
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("one"); p.add_argument("src"); p.add_argument("--name", required=True); p.add_argument("--out", required=True)
    p.add_argument("--tris", type=int, default=12000); p.add_argument("--tex", type=int, default=2048); p.add_argument("--no-preview", action="store_true")
    p = sp.add_parser("batch"); p.add_argument("list"); p.add_argument("--out-root", required=True)
    p.add_argument("--tris", type=int, default=12000); p.add_argument("--tex", type=int, default=2048); p.add_argument("--no-preview", action="store_true")
    a = ap.parse_args()
    if a.cmd == "one":
        r = run_one(a.src, a.name, a.out, a.tris, a.tex, not a.no_preview)
        r.setdefault("next_actions", [f"look at {r.get('compare')}"] if r.get("result") != "FAIL" else ["fix the error and rerun"])
        print(json.dumps(r, indent=1)); sys.exit(1 if r.get("result") == "FAIL" else 0)
    items = json.load(open(a.list)); results = []
    for it in items:
        r = run_one(it["src"], it["name"], os.path.join(a.out_root, it["name"]), it.get("tris", a.tris), it.get("tex", a.tex), not a.no_preview)
        results.append({k: r.get(k) for k in ("name", "result", "tris_before", "tris_after", "clips", "source_mb", "output_mb", "issues", "error")})
        print(f"{it['name']}: {r.get('result')} {r.get('source_mb')}MB -> {r.get('output_mb')}MB", file=sys.stderr, flush=True)
    fails = [r for r in results if r["result"] == "FAIL"]
    print(json.dumps({"result": "FAIL" if fails else "PASS", "count": len(results), "failed": len(fails), "models": results}, indent=1))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
