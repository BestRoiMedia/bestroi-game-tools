#!/usr/bin/env python3
"""asepipe: Aseprite production pipeline for pixel-art characters (Best ROI Media). AI-facing: one JSON verdict per
command on stdout ({"result","problems","next_actions","outputs","metrics"}), exit 0 = PASS/WARN, 1 = FAIL, 2 = bad input.

Cleaned frames (from pixel.py run) in -> ONE editable .aseprite source file per character (layers, tags, timing,
palette) -> packed + trimmed atlas sheets (+ Aseprite JSON) per hair style, onion verdicts per anim, normal maps
(Laigter), a manifest fragment, and a recoloured review sheet. Mitch (or an agent) can open the .aseprite file, scrub the
onion skin and fix pixels by hand; `export` re-reads the .aseprite file, so hand edits flow straight into the game.

COMMANDS
  build SPEC.json      frames -> canonical heads pasted (no face flicker) -> hair layers -> SOURCE.aseprite
  export SPEC.json     SOURCE.aseprite -> per style: OUT/<name>__<style>.png/.json/_n.png; onion verdicts; manifest
  preview SPEC.json --out PNG [--look look.json]   recoloured contact sheet of the EXPORTED atlas (what ships)
  doctor               aseprite + laigter + onion.py + pixel.py found

SPEC (paths relative to the game folder you run from)
  {"name": "kid_outfit_hoodie", "cell": [96, 80], "pivot": [48, 74],
   "source": "art/hero/kid_outfit_hoodie.aseprite", "out": "art/final/hero",
   "palette": "art/palette/borough.gpl", "keys": "data/defs/hero_keys.json",
   "heads": "art/hero/heads", "hair": "art/hero/hair", "styles": ["bald", "cap", ...],   ("bald" = no hair layer)
   "onion_dir": "art/onion", "alias": ["kid"],               (extra sheet names that get the same verdicts)
   "anims": [{"name": "walk", "src": "art/hero/clean/walk_{d}/frames", "dirs": ["S","E","N"], "fps": 16, "loop": true,
              "select": [0,1,2,3,4,5,6,7], "facing": ["S",...] (per frame, optional; default = the dir; "none" = keep),
              "events": {"swing_active": 1}, "onion": {"min_px": 60}, "keep_face": false}]}
  keep_face: keep each frame's drawn face (expressions: hurt; spins) and only place hair. "as": manifest anim name.
  Tags are "<name>_<dir>" (or "<name>" when dirs has one entry and "dirs1": true).
"""
import argparse, json, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
import pixel  # noqa: E402

ASE = os.environ.get("ASEPRITE", "/Applications/Aseprite.app/Contents/MacOS/aseprite")
LAIGTER = os.environ.get("LAIGTER", "/Applications/laigter.app/Contents/MacOS/laigter")
ONION = os.path.join(HERE, "..", "anim", "onion.py")


def emit(result, problems=(), next_actions=(), outputs=None, metrics=None, code=None):
    print(json.dumps({"result": result, "problems": list(problems), "next_actions": list(next_actions),
                      "outputs": outputs or {}, "metrics": metrics or {}}, indent=1))
    sys.exit(code if code is not None else (1 if result == "FAIL" else 0))


def P(level, check, detail, hint, where=None):
    return {"level": level, "check": check, "where": where, "detail": detail, "hint": hint}


def tags_of(spec):
    """[(tag, anim, dir, frame paths, facings)]"""
    out = []
    for a in spec["anims"]:
        dirs = a.get("dirs", ["S"])
        for d in dirs:
            src = a["src"].replace("{d}", d)
            if not os.path.isdir(src):
                raise SystemExit(json.dumps({"result": "FAIL", "problems": [P("FAIL", "SRC", f"missing {src}", "run pixel.py run first")]}))
            files = sorted(f for f in os.listdir(src) if f.endswith(".png"))
            sel = a.get("select", list(range(len(files))))
            paths = [os.path.join(src, files[i]) for i in sel]
            fac = a.get("facing") or [d] * len(paths)
            if isinstance(fac, str):
                fac = [fac] * len(paths)
            tag = a["name"] if (a.get("dirs1") and len(dirs) == 1) else f"{a['name']}_{d}"
            out.append((tag, a, d, paths, fac))
    return out


def build_frames(spec, work):
    """Composite canonical heads, split hair per style. Returns [(tag, anim, dir, [base.png], {style: [hair.png]})]."""
    cw, ch = spec["cell"]
    skin = json.load(open(spec["keys"]))["keys"]["kskin"] if spec.get("keys") else None
    heads = pixel.load_lib(spec.get("heads")) if skin else None
    styles = spec.get("styles", ["bald"]) if skin else []
    hairs = {s: pixel.load_lib(os.path.join(spec["hair"], s)) for s in styles if s != "bald"}
    res, probs = [], []
    for tag, a, d, paths, fac in tags_of(spec):
        frames = [np.array(Image.open(p).convert("RGBA")) for p in paths]
        for i, f in enumerate(frames):
            if f.shape[:2] != (ch, cw):
                probs.append(P("FAIL", "CELL", f"{paths[i]} is {f.shape[1]}x{f.shape[0]}, spec cell {cw}x{ch}", "re-run pixel.py with the spec cell", tag))
        strip = np.concatenate(frames, axis=1)
        ff = {(0, c): fac[c] for c in range(len(frames))}
        # keep_face: keep the drawn face (expressions, spins) and only place the hair at its head anchor
        if skin is None:   # plain character (enemies, townsfolk): frames as drawn
            base, rep = strip, {"skipped": []}
        else:
            base, rep = pixel.overlay_sheet(strip, cw, ch, ff, skin, None if a.get("keep_face") else heads, None)
        for r, c, why in rep["skipped"]:
            if fac[c] != "none":
                probs.append(P("WARN", "HEAD", f"frame {c}: {why}", "keeps its drawn head", tag))
        os.makedirs(os.path.join(work, tag), exist_ok=True)
        bp = []
        for c in range(len(frames)):
            p = os.path.join(work, tag, f"{c:03d}_base.png"); Image.fromarray(base[:, c * cw:(c + 1) * cw]).save(p); bp.append(p)
        hp = {}
        for s, lib in hairs.items():
            withh, _ = pixel.overlay_sheet(base, cw, ch, ff, skin, None, lib)
            diff = np.any(withh != base, axis=2)
            layer = np.zeros_like(base); layer[diff] = withh[diff]
            hp[s] = []
            for c in range(len(frames)):
                p = os.path.join(work, tag, f"{c:03d}_hair_{s}.png"); Image.fromarray(layer[:, c * cw:(c + 1) * cw]).save(p); hp[s].append(p)
        res.append((tag, a, d, bp, hp))
    return res, probs


LUA_BUILD = r'''
local spec = json.decode(io.open(app.params.plan):read("a"))
local spr = Sprite(spec.cw, spec.ch, ColorMode.RGB)
if spec.palette ~= "" then pcall(function() spr:setPalette(Palette{ fromFile = spec.palette }) end) end
local body = spr.layers[1]; body.name = "body"
local hl = {}
for _, s in ipairs(spec.styles) do local l = spr:newLayer(); l.name = "hair_" .. s; l.isVisible = (s == spec.styles[1]); hl[s] = l end
local fi = 0
for ti, t in ipairs(spec.tags) do
  local first = fi + 1
  for k, fr in ipairs(t.frames) do
    fi = fi + 1
    if fi > 1 then spr:newEmptyFrame() end
    spr.frames[fi].duration = t.dur
    spr:newCel(body, fi, Image{ fromFile = fr.base }, Point(0, 0))
    for _, s in ipairs(spec.styles) do if fr.hair[s] then spr:newCel(hl[s], fi, Image{ fromFile = fr.hair[s] }, Point(0, 0)) end end
  end
  t.first = first; t.last = fi
end
-- tags last: Aseprite grows a tag when frames are appended after it
for _, t in ipairs(spec.tags) do local tg = spr:newTag(t.first, t.last); tg.name = t.name end
spr:saveAs(spec.out)
print(json.encode({ frames = #spr.frames, layers = #spr.layers, tags = #spr.tags }))
'''


def cmd_build(a):
    spec = json.load(open(a.spec))
    work = os.path.join(os.path.dirname(spec["source"]), "_work_" + spec["name"])
    shutil.rmtree(work, ignore_errors=True)
    frames, probs = build_frames(spec, work)
    if any(p["level"] == "FAIL" for p in probs):
        emit("FAIL", probs, ["fix the frames named in problems (pixel.py run with the right --cell)"])
    styles = [s for s in spec.get("styles", ["bald"]) if s != "bald"] if spec.get("keys") else []
    plan = {"cw": spec["cell"][0], "ch": spec["cell"][1], "palette": os.path.abspath(spec["palette"]) if spec.get("palette") else "",
            "styles": styles, "out": os.path.abspath(spec["source"]),
            "tags": [{"name": tag, "dur": max(1, round(1000 / an.get("fps", 8))),
                      "frames": [{"base": os.path.abspath(b), "hair": {s: os.path.abspath(hp[s][i]) for s in hp}} for i, b in enumerate(bp)]}
                     for tag, an, d, bp, hp in frames]}
    pj = os.path.join(work, "plan.json"); json.dump(plan, open(pj, "w"))
    lua = os.path.join(work, "build.lua"); open(lua, "w").write(LUA_BUILD)
    r = subprocess.run([ASE, "-b", "--script-param", f"plan={os.path.abspath(pj)}", "--script", lua], capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(spec["source"]):
        emit("FAIL", probs + [P("FAIL", "ASEPRITE", (r.stderr or r.stdout)[-500:], "check the Lua error")], ["fix and rerun build"])
    info = json.loads(r.stdout.strip().splitlines()[-1])
    emit("WARN" if probs else "PASS", probs, [f"python3 {sys.argv[0]} export {a.spec}", f"open {spec['source']} in Aseprite to review or hand-fix"],
         {"source": spec["source"], "work": work}, info)


def onion_check(spec, tag, an, frame_pngs, tmp):
    d = os.path.join(tmp, "onion_" + tag); os.makedirs(d, exist_ok=True)
    for i, p in enumerate(frame_pngs):
        shutil.copy(p, os.path.join(d, f"{i:03d}.png"))
    if len(frame_pngs) < 2:
        return {"result": "PASS", "note": "single frame"}
    cmd = [sys.executable, ONION, "frames", d, "--fps", str(an.get("fps", 8)), "--out", os.path.join(tmp, "onion_out_" + tag), "--no-previews"]
    if an.get("loop"):
        cmd.append("--loop")
    opts = dict(an.get("onion") or {})
    opts.update((an.get("onion_dir") or {}).get(tag.rsplit("_", 1)[-1], {}))   # per-direction overrides, e.g. {"E": {...}}
    for k, v in opts.items():
        cmd += [f"--{k.replace('_', '-')}", str(v)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return json.loads(r.stdout)
    except Exception:
        return {"result": "FAIL", "error": (r.stderr or r.stdout)[-400:]}


def cmd_export(a):
    spec = json.load(open(a.spec))
    src = spec["source"]
    if not os.path.exists(src):
        emit("FAIL", [P("FAIL", "SOURCE", f"missing {src}", "run build first")], [f"python3 {sys.argv[0]} build {a.spec}"])
    out = spec["out"]; os.makedirs(out, exist_ok=True)
    styles = spec.get("styles", ["bald"])
    plain = not styles          # no hair styles: one sheet named after the spec
    if plain:
        styles = [None]
    nm_of = lambda st: spec["name"] if st is None else f"{spec['name']}__{st}"
    probs, outputs, sheets = [], {}, {}
    tmp = tempfile.mkdtemp(prefix="asepipe_")
    # flatten every frame of the source per style (what ships) for onion + palette checks
    for s in styles:
        name = nm_of(s)
        layers = ["--layer", "body"] + ([] if s in ("bald", None) else ["--layer", f"hair_{s}"])
        png, js = os.path.join(out, name + ".png"), os.path.join(out, name + ".json")
        cmd = [ASE, "-b", *layers, src, "--sheet-type", "packed", "--trim", "--shape-padding", "2", "--border-padding", "1",
               "--sheet", png, "--data", js, "--format", "json-array", "--list-tags", "--filename-format", "{tag}#{tagframe}"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0 or not os.path.exists(png):
            emit("FAIL", [P("FAIL", "EXPORT", (r.stderr or r.stdout)[-400:], "check the layer names in the source", name)])
        # normal map (Laigter), alpha copied from the sheet
        nrm = os.path.join(out, name + "_n.png")
        try:
            subprocess.run([LAIGTER, "--no-gui", "-d", os.path.abspath(png), "-n"], capture_output=True, text=True, timeout=120)
            lp = os.path.splitext(png)[0] + "_n.png"
            if os.path.exists(lp):
                n = Image.open(lp).convert("RGBA"); al = Image.open(png).convert("RGBA").split()[3]; n.putalpha(al); n.save(nrm)
            else:
                probs.append(P("WARN", "NORMALS", "laigter wrote no normal map", "falls back to no normal map", name))
        except Exception as e:
            probs.append(P("WARN", "NORMALS", str(e)[:200], "laigter failed; sheet ships without a normal map", name))
        outputs[name] = {"image": png, "atlas": js, "normal": nrm if os.path.exists(nrm) else None}
        # palette / alpha check on the shipped sheet
        if spec.get("palette"):
            r2 = subprocess.run([sys.executable, os.path.join(HERE, "pixel.py"), "verify", png, "--palette", spec["palette"]]
                                + (["--keys", spec["keys"]] if spec.get("keys") else []), capture_output=True, text=True)
            try:
                v = json.loads(r2.stdout)
                for p in v.get("problems", []):
                    if p["level"] == "FAIL":
                        probs.append(P("FAIL", "VERIFY:" + p.get("check", ""), str(p.get("detail"))[:200], p.get("hint", ""), name))
            except Exception:
                probs.append(P("WARN", "VERIFY", "pixel.py verify gave no JSON", "run it by hand", name))
        # frames per tag from the shipped atlas, for onion
        atlas = json.load(open(js)); sheet = Image.open(png).convert("RGBA")
        cw, ch = spec["cell"]
        byname = {}
        for f in atlas["frames"]:
            fr, ss = f["frame"], f["spriteSourceSize"]
            cell = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            cell.paste(sheet.crop((fr["x"], fr["y"], fr["x"] + fr["w"], fr["y"] + fr["h"])), (ss["x"], ss["y"]))
            byname[f["filename"]] = cell
        sheets[name] = (atlas, byname)
    # onion: once per tag on the first hair style (hair is a rigid overlay at the head anchor; heads are canonical)
    first = nm_of(styles[0])
    atlas, byname = sheets[first]
    verdicts = {}
    for tag, an, d, paths, fac in tags_of(spec):
        fdir = os.path.join(tmp, "frames_" + tag); os.makedirs(fdir, exist_ok=True)
        fps = []
        for i in range(len(paths)):
            im = byname.get(f"{tag}#{i}")
            if im is None:
                probs.append(P("FAIL", "TAG", f"{tag} frame {i} missing from the export", "rebuild the source", first)); continue
            p = os.path.join(fdir, f"{i:03d}.png"); im.save(p); fps.append(p)
        v = onion_check(spec, tag, an, fps, tmp)
        verdicts.setdefault(an["name"], {})[tag] = v
        if v.get("result") == "FAIL":
            fails = [x for x in v.get("issues", v.get("problems", [])) if str(x.get("level", "")).upper() == "FAIL"][:3]
            probs.append(P("FAIL", "ONION", json.dumps(fails)[:300], "fix the drawing in the source .aseprite (or redraw the strip), never the export", tag))
    # verdict files: one per anim (all dirs must PASS), for every sheet name (styles + aliases)
    names = [nm_of(s) for s in styles] + spec.get("alias", [])
    od = spec.get("onion_dir", "art/onion")
    for nm in names:
        os.makedirs(os.path.join(od, nm), exist_ok=True)
        for anim, per in verdicts.items():
            ok = all(v.get("result") in ("PASS", "WARN") for v in per.values())
            json.dump({"result": "PASS" if ok else "FAIL", "tool": "onion.py via asepipe", "per_dir": {k: v.get("result") for k, v in per.items()},
                       "warnings": {k: v.get("issues", v.get("problems", []))[:5] for k, v in per.items() if v.get("result") == "WARN"}},
                      open(os.path.join(od, nm, anim + ".json"), "w"), indent=1)
    # manifest fragment
    frag = {}
    for s in styles:
        nm = nm_of(s)
        anims = {}
        for an in spec["anims"]:
            dirs = an.get("dirs", ["S"])
            ent = {"tag": an["name"], "fps": an.get("fps", 8), "loop": bool(an.get("loop", False)),
                   "dirs": 1 if (an.get("dirs1") and len(dirs) == 1) else (3 if dirs == ["S", "E", "N"] else len(dirs))}
            if an.get("events"):
                ent["events"] = an["events"]
            anims[an.get("as", an["name"])] = ent
        o = outputs[nm]
        frag[nm] = {"image": os.path.relpath(o["image"], "art"), "atlas": os.path.relpath(o["atlas"], "art"),
                    "cell": spec["cell"], "pivot": spec["pivot"], "placeholder": False, "anims": anims}
        if o["normal"]:
            frag[nm]["normal"] = os.path.relpath(o["normal"], "art")
    fp = os.path.join(out, spec["name"] + ".sprites.json"); json.dump(frag, open(fp, "w"), indent=1)
    shutil.rmtree(tmp, ignore_errors=True)
    res = "FAIL" if any(p["level"] == "FAIL" for p in probs) else ("WARN" if probs else "PASS")
    emit(res, probs, ([f"python3 {sys.argv[0]} preview {a.spec} --out REVIEW.png and LOOK at it"] if res != "FAIL" else
                      ["read problems; fix the source .aseprite or the strip, then export again"]),
         {"sheets": outputs, "manifest_fragment": fp},
         {"sheets": len(outputs), "anims": len(verdicts), "onion": {k: {t: v.get("result") for t, v in per.items()} for k, per in verdicts.items()}})


def cmd_preview(a):
    spec = json.load(open(a.spec))
    styles = spec.get("styles", ["bald"])
    style = a.style or (styles[0] if styles else None)
    nm = spec["name"] if style is None else f"{spec['name']}__{style}"
    atlas = json.load(open(os.path.join(spec["out"], nm + ".json"))); sheet = Image.open(os.path.join(spec["out"], nm + ".png")).convert("RGBA")
    m = {}
    if a.look:
        look = json.load(open(a.look))   # {"#keyhex": "#to", ...}
        hx = lambda h: tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))
        m = {hx(k): hx(v) for k, v in look.items()}
    cw, ch = spec["cell"]; S = a.scale
    tags = [(t["name"], t["from"], t["to"]) for t in atlas["meta"]["frameTags"]]
    W = 100 + 12 * cw * S; H = len(tags) * ch * S
    out = Image.new("RGB", (W, H), (38, 36, 52))
    from PIL import ImageDraw
    dr = ImageDraw.Draw(out)
    for r, (tn, f0, f1) in enumerate(tags):
        dr.text((4, r * ch * S + 6), tn, fill=(255, 230, 120))
        for c, fi in enumerate(range(f0, f1 + 1)):
            if c >= 12: break
            f = atlas["frames"][fi]; fr, ss = f["frame"], f["spriteSourceSize"]
            cell = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            cell.paste(sheet.crop((fr["x"], fr["y"], fr["x"] + fr["w"], fr["y"] + fr["h"])), (ss["x"], ss["y"]))
            if m:
                px = cell.load()
                for y in range(ch):
                    for x in range(cw):
                        p = px[x, y]
                        if p[3] and p[:3] in m: px[x, y] = m[p[:3]] + (255,)
            big = cell.resize((cw * S, ch * S), Image.NEAREST)
            out.paste(big, (100 + c * cw * S, r * ch * S), big)
    out.save(a.out)
    emit("PASS", [], ["look at the review sheet"], {"review": a.out}, {"tags": len(tags), "style": style})


def cmd_doctor(a):
    probs = []
    for n, p in (("aseprite", ASE), ("laigter", LAIGTER), ("onion.py", ONION), ("pixel.py", os.path.join(HERE, "pixel.py"))):
        if not os.path.exists(p):
            probs.append(P("FAIL", "MISSING", f"{n} not found at {p}", f"install {n} or set the env var"))
    emit("FAIL" if probs else "PASS", probs, [], {"aseprite": ASE, "laigter": LAIGTER})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("build"); s.add_argument("spec"); s.set_defaults(fn=cmd_build)
    s = sp.add_parser("export"); s.add_argument("spec"); s.set_defaults(fn=cmd_export)
    s = sp.add_parser("preview"); s.add_argument("spec"); s.add_argument("--out", required=True); s.add_argument("--look")
    s.add_argument("--style"); s.add_argument("--scale", type=int, default=3); s.set_defaults(fn=cmd_preview)
    s = sp.add_parser("doctor"); s.set_defaults(fn=cmd_doctor)
    a = ap.parse_args(); a.fn(a)


if __name__ == "__main__":
    main()
