#!/usr/bin/env python3
"""laigter.py: batch normal / specular / occlusion / parallax maps with Laigter, headless (AI-facing).

Prints ONE JSON object {result, problems[{code,where,detail,fix}], next_actions, outputs, metrics};
exit 0 = PASS/WARN, 1 = FAIL, 2 = bad input.

  laigter.py doctor
  laigter.py maps INPUT... --out DIR [--normal] [--specular] [--occlusion] [--parallax] [--all]
             [--preset FILE] [--set depth=300 --set tileable=1 ...] [--keep-alpha|--no-alpha] [--check-changes]
  laigter.py keys                    # the --set names and the Laigter preset codes they write
  laigter.py selftest                # one scratch sprite through every map type

INPUT is a PNG file or a directory (its *.png, recursive with -r, skipping files that already look like maps:
*_n/_s/_o/_p.png). Default map type is --normal. Outputs land in DIR flat as <name>_n.png, _s, _o, _p.

How Laigter is driven (flags read from its source, github.com/azagaya/laigter main.cpp; installed build 1.15.1):
  laigter --no-gui -d a.png,b.png -l OUT --flatten -n -c -o -p [-r preset]
We ALWAYS pass an explicit comma list of files, never a directory: in directory mode Laigter re-ingests its own
*_n.png outputs and skips everything under the working directory when -l is empty. We never pass the
*-suffix options (declared without a value in 1.15, and occlusion-suffix reads the specular value), and we never
run --help or anything without --no-gui (Mitch's Laigter install vanished after an earlier probe; doctor re-checks
the app is still there after every run).
--set builds a temporary "[Laigter Preset]" file (tab-separated code/value lines, PresetsManager::applyPresets).
"""
import argparse, json, os, shutil, subprocess, sys, tempfile

LAIGTER = os.environ.get("LAIGTER", "/Applications/laigter.app/Contents/MacOS/laigter")
SUFFIX = {"normal": "_n", "specular": "_s", "occlusion": "_o", "parallax": "_p"}
FLAG = {"normal": "-n", "specular": "-c", "occlusion": "-o", "parallax": "-p"}
# friendly --set name -> exact Laigter preset code (trailing spaces are part of several codes)
PRESET_KEYS = {
    "depth": "EnhanceHeight ", "blur": "EnhanceSoft ", "bevel_depth": "BumpHeight ", "bevel_distance": "BumpDistance",
    "bevel_blur": "BumpSoft ", "bevel_soft": "BumpCut ", "tileable": "Tile ", "invert_x": "InvertX ",
    "invert_y": "InvertY ", "parallax_type": "ParallaxType", "parallax_thresh": "BinaryThreshold ",
    "parallax_focus": "BinaryFocus ", "parallax_soft": "ParallaxSoft ", "parallax_min": "BinaryMinHeight ",
    "parallax_erode_dilate": "BinaryErodeDilate ", "parallax_brightness": "HeightMapBrightness ",
    "parallax_contrast": "HeightMapContrast ", "parallax_invert": "InvertParallax ",
    "specular_blur": "SpecularBlur ", "specular_bright": "SpecularBright ", "specular_contrast": "SpecularContrast ",
    "specular_thresh": "SpecularThresh ", "specular_invert": "SpecularInvert ", "occlusion_blur": "OcclusionBlur ",
    "occlusion_bright": "OcclusionBright ", "occlusion_invert": "OcclusionInvert ",
    "occlusion_thresh": "OcclusionThresh ", "occlusion_contrast": "OcclusionContrast ",
    "occlusion_distance": "OcclusionDistance ", "occlusion_distance_mode": "OcclusionDistanceMode ",
    "normal_use_alpha": "Normal Use Alpha ", "specular_use_alpha": "Specular Use Alpha ",
    "occlusion_use_alpha": "Occlussion Use Alpha ", "parallax_use_alpha": "Parallax Use Alpha ",
}


def P(code, where, detail, fix, sev="FAIL"):
    return {"code": code, "severity": sev, "where": where, "detail": detail, "fix": fix}


def emit(problems=(), next_actions=(), outputs=None, metrics=None, code=None):
    problems = list(problems)
    sev = {p["severity"] for p in problems}
    result = "FAIL" if "FAIL" in sev else ("WARN" if "WARN" in sev else "PASS")
    print(json.dumps({"result": result, "problems": problems, "next_actions": list(next_actions),
                      "outputs": outputs or {}, "metrics": metrics or {}}, indent=1))
    sys.exit(code if code is not None else (1 if result == "FAIL" else 0))


def bad_input(detail, fix):
    emit([P("BAD_INPUT", None, detail, fix)], code=2)


def app_present():
    return os.path.isfile(LAIGTER) and os.access(LAIGTER, os.X_OK)


def is_map(name):
    stem = os.path.splitext(name)[0]
    return any(stem.endswith(s) for s in SUFFIX.values())


def collect(inputs, recursive):
    files = []
    for i in inputs:
        if os.path.isdir(i):
            for root, dirs, fs in os.walk(i):
                files += [os.path.join(root, f) for f in sorted(fs) if f.lower().endswith(".png") and not is_map(f)]
                if not recursive:
                    break
        elif os.path.isfile(i):
            files.append(i)
        else:
            bad_input(f"{i}: not found", "pass PNG files or a folder of PNGs")
    return [os.path.abspath(f) for f in files]


def write_preset(base, sets, tmp):
    lines = ["[Laigter Preset]"]
    if base:
        with open(base, "rb") as f:
            body = f.read().decode("utf-8", "replace").split("\n")
        if not body or body[0].strip() != "[Laigter Preset]":
            bad_input(f"{base}: first line is not [Laigter Preset]", "export a preset from Laigter's Presets window")
        lines += [l for l in body[1:] if l.strip()]
    for s in sets:
        if "=" not in s:
            bad_input(f"--set {s}: expected name=value", "see `laigter.py keys`")
        k, v = s.split("=", 1)
        if k not in PRESET_KEYS:
            bad_input(f"--set {k}: unknown name", "see `laigter.py keys` for valid names")
        try:
            int(v)
        except ValueError:
            bad_input(f"--set {k}={v}: Laigter preset values are integers", "use 0/1 for switches")
        code = PRESET_KEYS[k]
        lines = [l for l in lines if l.split("\t")[0] != code] + [f"{code}\t{v}"]
    path = os.path.join(tmp, "job.preset")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    return path


def check_map(src, out, kind, keep_alpha, probs):
    """Size match, not empty, normals not flat; optionally copy the sprite's alpha."""
    try:
        from PIL import Image, ImageStat
    except ImportError:
        probs.append(P("NO_PILLOW", out, "Pillow missing: output not verified", "run with _tools/.venv/bin/python", "WARN"))
        return {}
    s, m = Image.open(src).convert("RGBA"), Image.open(out).convert("RGBA")
    if s.size != m.size:
        probs.append(P("SIZE_MISMATCH", out, f"map {m.size} vs sprite {s.size}", "rerun; do not resize maps by hand"))
    alpha = s.split()[3]
    mask = alpha.point(lambda a: 255 if a > 8 else 0)
    if mask.getbbox() is None:
        probs.append(P("EMPTY_SPRITE", src, "sprite is fully transparent", "check the input PNG"))
        return {}
    st = ImageStat.Stat(m.convert("RGB"), mask)
    spread = round(sum(st.stddev) / 3, 2)
    if kind == "normal":
        mean = [round(x) for x in st.mean]
        if spread < 2.0:
            probs.append(P("FLAT_NORMAL", out, f"normal map is flat (mean {mean}, spread {spread})",
                           "raise depth (--set depth=400) or bevel_depth; flat art needs bevel to get shape", "WARN"))
        if mean[2] < 128:
            probs.append(P("NORMAL_Z", out, f"blue channel mean {mean[2]} < 128: not a tangent-space normal map",
                           "check invert flags / input"))
    elif spread < 0.5:
        probs.append(P("FLAT_MAP", out, f"{kind} map has no variation (spread {spread})",
                       f"tune {kind}_bright/{kind}_contrast/{kind}_thresh with --set", "WARN"))
    if keep_alpha and m.size == s.size:
        m.putalpha(alpha)
        m.save(out)
    return {"spread": spread}


def cmd_maps(a):
    kinds = [k for k in SUFFIX if a.all or getattr(a, k)] or ["normal"]
    files = collect(a.inputs, a.recursive)
    if not files:
        bad_input("no input PNGs (map-looking *_n/_s/_o/_p files are skipped)", "pass sprite PNGs")
    if not app_present():
        emit([P("NO_LAIGTER", LAIGTER, "Laigter binary not found", "install Laigter to /Applications or set LAIGTER")])
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    names = [os.path.basename(f) for f in files]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        bad_input(f"duplicate file names {sorted(dup)} would collide in the flat output", "run per folder")
    tmp = tempfile.mkdtemp(prefix="laigter_")
    preset = write_preset(a.preset, a.set or [], tmp) if (a.preset or a.set) else None
    probs, outputs = [], {}
    # comma-separated list; a path containing a comma goes alone through the single-file branch
    batches, cur = [], []
    for f in files:
        if "," in f:
            batches.append([f])
        else:
            cur.append(f)
            if len(cur) >= 64:
                batches.append(cur); cur = []
    if cur:
        batches.append(cur)
    for b in batches:
        cmd = [LAIGTER, "--no-gui", "-d", ",".join(b), "-l", out, "--flatten"] + [FLAG[k] for k in kinds]
        cmd += (["-r", preset] if preset else []) + (["--check-changes"] if a.check_changes else [])
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60 + 20 * len(b))
            if r.returncode != 0:
                probs.append(P("LAIGTER_EXIT", b[0], f"exit {r.returncode}: {(r.stderr or r.stdout)[-300:]}",
                               "run doctor; try one file"))
        except subprocess.TimeoutExpired:
            probs.append(P("LAIGTER_TIMEOUT", b[0], "Laigter did not finish", "split the batch; check for huge images"))
    for f in files:
        stem, ext = os.path.splitext(os.path.basename(f))
        rec = {}
        for k in kinds:
            o = os.path.join(out, stem + SUFFIX[k] + ext)
            if not os.path.exists(o):
                if not a.check_changes:
                    probs.append(P("NO_OUTPUT", o, f"Laigter wrote no {k} map for {f}", "check the PNG opens; rerun"))
                continue
            rec[k] = {"path": o, **check_map(f, o, k, a.keep_alpha, probs)}
        outputs[f] = rec
    if not app_present():
        probs.append(P("LAIGTER_GONE", LAIGTER, "Laigter binary disappeared after the run", "tell Mitch; reinstall"))
    shutil.rmtree(tmp, ignore_errors=True)
    emit(probs, ["review a lit preview in the engine (normals are judged under a moving light, not as images)"],
         outputs, {"files": len(files), "maps": sum(len(v) for v in outputs.values()), "kinds": kinds,
                   "preset": a.preset, "set": a.set or []})


def cmd_doctor(_a):
    probs, info = [], {"laigter": LAIGTER}
    if not app_present():
        probs.append(P("NO_LAIGTER", LAIGTER, "Laigter binary not found", "install Laigter or set LAIGTER"))
    else:
        try:
            info["version"] = next((s for s in subprocess.run(["strings", LAIGTER], capture_output=True, text=True,
                                    timeout=30).stdout.split("\n") if s.count(".") == 2 and s.replace(".", "").isdigit()
                                    and s.startswith("1.")), None)
        except Exception:
            info["version"] = None
    try:
        import PIL  # noqa
    except ImportError:
        probs.append(P("NO_PILLOW", None, "Pillow missing (output checks skipped)", "use _tools/.venv/bin/python", "WARN"))
    emit(probs, ["laigter.py selftest"], info)


def cmd_keys(_a):
    emit([], [], {"keys": {k: v.strip() for k, v in PRESET_KEYS.items()}})


def cmd_selftest(_a):
    from PIL import Image, ImageDraw
    tmp = tempfile.mkdtemp(prefix="laigter_selftest_")
    src = os.path.join(tmp, "src"); os.makedirs(src)
    im = Image.new("RGBA", (48, 48), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    d.ellipse((6, 6, 42, 42), fill=(180, 120, 60, 255)); d.rectangle((18, 18, 30, 30), fill=(240, 220, 160, 255))
    im.save(os.path.join(src, "blob.png"))
    Image.new("RGBA", (8, 8), (0, 0, 0, 255)).save(os.path.join(src, "blob_n.png"))   # must be skipped
    out = os.path.join(tmp, "out")
    r = subprocess.run([sys.executable, os.path.abspath(__file__), "maps", src, "--out", out, "--all",
                        "--set", "depth=250"], capture_output=True, text=True)
    probs = []
    try:
        v = json.loads(r.stdout)
    except Exception:
        emit([P("SELFTEST", "maps", "no JSON from maps", r.stderr[-300:])])
    got = sorted(os.listdir(out)) if os.path.isdir(out) else []
    want = ["blob_n.png", "blob_o.png", "blob_p.png", "blob_s.png"]
    if got != want:
        probs.append(P("SELFTEST", out, f"outputs {got} != {want}", "see the maps verdict", "FAIL"))
    if v["result"] == "FAIL":
        probs.append(P("SELFTEST", "maps", json.dumps(v["problems"])[:400], "fix the maps command"))
    if os.path.exists(os.path.join(out, "blob_n.png")):
        n = Image.open(os.path.join(out, "blob_n.png")).convert("RGBA")
        if n.getpixel((0, 0))[3] != 0:
            probs.append(P("SELFTEST", "alpha", "transparent corner not kept transparent", "check --keep-alpha"))
    shutil.rmtree(tmp, ignore_errors=True)
    emit(probs, [], {"maps_verdict": v["result"], "outputs": got})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("maps")
    m.add_argument("inputs", nargs="+")
    m.add_argument("--out", required=True)
    for k in SUFFIX:
        m.add_argument("--" + k, action="store_true")
    m.add_argument("--all", action="store_true")
    m.add_argument("--preset")
    m.add_argument("--set", action="append")
    m.add_argument("-r", "--recursive", action="store_true")
    m.add_argument("--keep-alpha", dest="keep_alpha", action="store_true", default=True)
    m.add_argument("--no-alpha", dest="keep_alpha", action="store_false")
    m.add_argument("--check-changes", action="store_true")
    for n in ("doctor", "keys", "selftest"):
        sub.add_parser(n)
    try:
        a = ap.parse_args()
    except SystemExit as e:
        if e.code:
            bad_input("bad arguments", "see laigter.py -h")
        raise
    {"maps": cmd_maps, "doctor": cmd_doctor, "keys": cmd_keys, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
