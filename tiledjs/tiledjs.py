#!/usr/bin/env python3
"""tiledjs.py: run Tiled's own engine headlessly (scripts, project extensions, exports) (AI-facing).

Prints ONE JSON object {result, problems[{code,severity,where,detail,fix}], next_actions, outputs, metrics};
exit 0 = PASS/WARN, 1 = FAIL, 2 = bad input.

  tiledjs.py doctor                                       # Tiled path/version, formats, headless capabilities
  tiledjs.py formats [--project P.tiled-project] [--ext FILE.js ...]
  tiledjs.py run SCRIPT.js [--project P] [--ext FILE.js ...] [-- ARG ...]
  tiledjs.py export MAP OUT [--format F] [--project P] [--ext ...] [--embed-tilesets] [--detach-templates]
                    [--resolve-types] [--minimize]         # F may be a format registered by a project extension
  tiledjs.py automap MAP --rules rules.txt --out OUT [--project P]
  tiledjs.py selftest

This is the *engine* runner only. File-format work (load/lint/render/generate TMJ) lives in _tools/maps/ (tmjlib.py);
use this when you need Tiled itself: its JS API, a game's own Tiled extensions (custom formats, validators), or
Tiled's exporters (tscn, lua, gmx, yy, ...).

How it runs (Tiled 1.12.2, measured):
- `Tiled --new-instance -e wrapper.js ARGS`: evaluates JS with no window and quits. Our wrapper reads a job JSON,
  eval()s each extension file (Tiled's CLI does NOT load a project's extensionsPath, so `--export-map` cannot see
  custom formats; we load them ourselves), then evaluates SCRIPT.js with globals:
     ARGS   = the strings after `--`          RESULT = {} (set fields; returned in outputs.result)
  plus the full `tiled` API (tiled.mapFormatForFile(f).read(f), TileMap/TileLayer editing, format.write, File,
  TextFile, Process). tiled.log/warn/error lines come back in outputs.log. Errors thrown come back as FAIL.
- Built-in formats use Tiled's real `--export-map`.
- automap: Tiled 1.12.2 refuses AutoMapping outside the editor ("not supported for detached maps"; tiled.open
  says "Editor not available" under -e). The command runs it anyway (so a future Tiled that allows it just works)
  and otherwise FAILs with AUTOMAP_NEEDS_EDITOR and the manual step. doctor reports `automap_headless`.
- .mjs (ES module) extensions cannot be eval()ed: reported as WARN EXT_MODULE.
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile

TILED = os.environ.get("TILED", "/Applications/Tiled.app/Contents/MacOS/Tiled")
BUILTIN = None  # filled by formats()

WRAPPER = r"""
var __job = (function(){ var f = new TextFile(tiled.scriptArguments[0], TextFile.ReadOnly); var t = f.readAll(); f.close(); return JSON.parse(t); })();
var __out = {ok: true, phase: "ext", errors: [], loaded: [], result: null, formats: null};
function __save() { var f = new TextFile(__job.result_path, TextFile.WriteOnly); f.write(JSON.stringify(__out)); f.commit(); }
function __read(p) { var f = new TextFile(p, TextFile.ReadOnly); var t = f.readAll(); f.close(); return t; }
var ARGS = __job.args || [];
var RESULT = {};
for (var __i = 0; __i < __job.ext.length; __i++) {
  try { (0, eval)(__read(__job.ext[__i])); __out.loaded.push(__job.ext[__i]); }
  catch (e) { __out.ok = false; __out.errors.push({where: __job.ext[__i], detail: String(e), stack: e.stack || ""}); }
}
__out.formats = {map: tiled.mapFormats, tileset: tiled.tilesetFormats};
__out.phase = "script";
if (__job.script) {
  try { (0, eval)(__read(__job.script)); __out.result = RESULT; }
  catch (e) { __out.ok = false; __out.errors.push({where: __job.script, detail: String(e), stack: e.stack || ""}); }
}
__out.phase = "done";
__save();
"""

EXPORT_JS = r"""
var src = ARGS[0], dst = ARGS[1], fmtName = ARGS[2];
var inF = tiled.mapFormatForFile(src);
if (!inF) throw new Error("no reader for " + src);
var map = inF.read(src);
var outF = tiled.mapFormat(fmtName);
if (!outF) throw new Error("unknown format " + fmtName + " (have " + tiled.mapFormats.join(",") + ")");
var err = outF.write(map, dst);
if (err) throw new Error("write failed: " + err);
RESULT.written = dst;
"""

AUTOMAP_JS = r"""
var src = ARGS[0], rules = ARGS[1], dst = ARGS[2];
var inF = tiled.mapFormatForFile(src);
var map = inF.read(src);
var before = {};
for (var i = 0; i < map.layerCount; i++) before[map.layerAt(i).name] = 1;
map.autoMap(rules);
var outF = tiled.mapFormatForFile(dst) || inF;
var err = outF.write(map, dst);
if (err) throw new Error("write failed: " + err);
RESULT.written = dst;
"""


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


def need_tiled():
    if not os.path.exists(TILED):
        emit([P("NO_TILED", TILED, "Tiled not found", "install Tiled to /Applications or set TILED")])


def tiled(args, timeout=300, cwd=None):
    r = subprocess.run([TILED, "--new-instance"] + args, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def project_exts(project, extra):
    """Extension .js files: the project's extensionsPath (Tiled CLI ignores it) plus --ext files."""
    files, probs = [], []
    if project:
        if not os.path.isfile(project):
            bad_input(f"{project}: project not found", "pass a .tiled-project file")
        try:
            pj = json.load(open(project))
        except ValueError as e:
            bad_input(f"{project}: not JSON ({e})", "pass a .tiled-project file")
        ep = pj.get("extensionsPath") or "extensions"
        ep = ep if os.path.isabs(ep) else os.path.join(os.path.dirname(os.path.abspath(project)), ep)
        if os.path.isdir(ep):
            for root, _d, fs in os.walk(ep):
                for f in sorted(fs):
                    if f.endswith(".js"):
                        files.append(os.path.join(root, f))
                    elif f.endswith(".mjs"):
                        probs.append(P("EXT_MODULE", os.path.join(root, f), "ES-module extension cannot be loaded headless",
                                       "convert it to a plain .js extension, or run it in the Tiled GUI", "WARN"))
    for f in extra or []:
        if not os.path.isfile(f):
            bad_input(f"--ext {f}: not found", "pass extension .js files")
        files.append(os.path.abspath(f))
    return files, probs


def evaluate(script_path, args, exts, timeout=300):
    tmp = tempfile.mkdtemp(prefix="tiledjs_")
    wrap, job, res = (os.path.join(tmp, n) for n in ("wrapper.js", "job.json", "result.json"))
    open(wrap, "w").write(WRAPPER)
    json.dump({"ext": exts, "script": os.path.abspath(script_path) if script_path else None,
               "args": list(args), "result_path": res}, open(job, "w"))
    rc, out = tiled(["-e", wrap, job], timeout=timeout)
    data = None
    if os.path.exists(res):
        try:
            data = json.load(open(res))
        except ValueError:
            data = None
    shutil.rmtree(tmp, ignore_errors=True)
    log = [l for l in out.splitlines() if l.strip() and not l.startswith("Evaluating '")]
    return data, log


def eval_verdict(data, log, probs):
    if data is None:
        probs.append(P("TILED_SCRIPT", None, "\n".join(log[-15:]) or "no result written",
                       "the wrapper itself failed: check the Tiled version (doctor)"))
        return
    for e in data.get("errors", []):
        detail = e["detail"]
        code = "AUTOMAP_NEEDS_EDITOR" if "detached maps" in detail or "Editor not available" in detail else "SCRIPT_ERROR"
        fix = ("Tiled only automaps maps open in the editor: open the map in Tiled and run Map > AutoMap (Cmd+M), "
               "or let maps/ apply the rule in Python" if code == "AUTOMAP_NEEDS_EDITOR"
               else "fix the script at the named line (stack in detail)")
        probs.append(P(code, e["where"], (detail + (" | " + e["stack"] if e.get("stack") else ""))[:600], fix))
    for l in log:
        if re.search(r"^\s*\"?At line \d+: Error", l):
            probs.append(P("SCRIPT_ERROR", None, l[:400], "fix the script at that line"))


def cmd_formats(a):
    need_tiled()
    exts, probs = project_exts(a.project, a.ext)
    data, log = evaluate(None, [], exts)
    eval_verdict(data, log, probs)
    emit(probs, [], {"formats": (data or {}).get("formats"), "extensions": exts})


def cmd_run(a):
    need_tiled()
    if not os.path.isfile(a.script):
        bad_input(f"{a.script}: not found", "pass a .js file")
    exts, probs = project_exts(a.project, a.ext)
    data, log = evaluate(a.script, a.args, exts, timeout=a.timeout)
    eval_verdict(data, log, probs)
    emit(probs, [], {"result": (data or {}).get("result"), "log": log[-200:], "extensions": (data or {}).get("loaded")})


def builtin_formats():
    rc, out = tiled(["--export-formats"], timeout=60)
    maps, cur = [], None
    for l in out.splitlines():
        if l.startswith("Map export formats"):
            cur = maps
        elif l.startswith("Tileset export formats"):
            cur = None
        elif cur is not None and l.strip():
            cur.append(l.strip())
    return maps


def cmd_export(a):
    need_tiled()
    if not os.path.isfile(a.map):
        bad_input(f"{a.map}: not found", "pass a .tmx/.tmj map")
    fmt = a.format or os.path.splitext(a.out)[1].lstrip(".").replace("tmj", "json")
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    probs = []
    flags = (["--embed-tilesets"] if a.embed_tilesets else []) + (["--detach-templates"] if a.detach_templates else []) \
        + (["--resolve-types-and-properties"] if a.resolve_types else []) + (["--minimize"] if a.minimize else [])
    if fmt in builtin_formats() and not (a.project or a.ext):
        rc, out = tiled(flags + ["--export-map", fmt, os.path.abspath(a.map), os.path.abspath(a.out)])
        if rc != 0 or not os.path.exists(a.out):
            probs.append(P("EXPORT_FAILED", a.map, out.strip()[-400:], "check the map opens in Tiled; check --format"))
        emit(probs, [], {"written": os.path.abspath(a.out) if os.path.exists(a.out) else None, "format": fmt,
                         "engine": "tiled --export-map"})
    exts, probs = project_exts(a.project, a.ext)
    if flags:
        probs.append(P("FLAGS_IGNORED", None, f"{flags} only apply to built-in exports", "drop them or use a built-in format", "WARN"))
    tmp = tempfile.mkdtemp(prefix="tiledjs_exp_")
    s = os.path.join(tmp, "export.js"); open(s, "w").write(EXPORT_JS)
    data, log = evaluate(s, [os.path.abspath(a.map), os.path.abspath(a.out), fmt], exts)
    shutil.rmtree(tmp, ignore_errors=True)
    eval_verdict(data, log, probs)
    if not os.path.exists(a.out) and not any(p["severity"] == "FAIL" for p in probs):
        probs.append(P("EXPORT_FAILED", a.out, "format reported success but wrote nothing", "check the extension's write()"))
    emit(probs, [], {"written": os.path.abspath(a.out) if os.path.exists(a.out) else None, "format": fmt,
                     "engine": "tiled -e + extensions", "extensions": exts, "log": log[-50:]})


def cmd_automap(a):
    need_tiled()
    for f in (a.map, a.rules):
        if not os.path.isfile(f):
            bad_input(f"{f}: not found", "pass the map and the rules.txt (or a rule map)")
    exts, probs = project_exts(a.project, a.ext)
    tmp = tempfile.mkdtemp(prefix="tiledjs_am_")
    s = os.path.join(tmp, "automap.js"); open(s, "w").write(AUTOMAP_JS)
    data, log = evaluate(s, [os.path.abspath(a.map), os.path.abspath(a.rules), os.path.abspath(a.out)], exts)
    shutil.rmtree(tmp, ignore_errors=True)
    eval_verdict(data, log, probs)
    emit(probs, ["python3 ../_tools/maps/maps.py lint " + a.out] if os.path.exists(a.out) else [],
         {"written": os.path.abspath(a.out) if os.path.exists(a.out) else None})


def version():
    rc, out = tiled(["--version"], timeout=60)
    m = re.search(r"(\d+\.\d+\.\d+)", out)
    return m.group(1) if m else None


def fixture(tmp):
    """Tiny 4x3 map + 1x1 rule map + 2-tile tileset, written as test data (format code lives in maps/)."""
    from PIL import Image
    im = Image.new("RGBA", (32, 16), (200, 50, 50, 255)); im.paste((50, 50, 200, 255), (16, 0, 32, 16))
    im.save(os.path.join(tmp, "tiles.png"))
    json.dump({"columns": 2, "image": "tiles.png", "imageheight": 16, "imagewidth": 32, "margin": 0, "name": "tiles",
               "spacing": 0, "tilecount": 2, "tileheight": 16, "tilewidth": 16, "type": "tileset", "version": "1.10"},
              open(os.path.join(tmp, "tiles.tsj"), "w"))

    def mp(layers, w, h):
        return {"height": h, "width": w, "infinite": False, "orientation": "orthogonal", "renderorder": "right-down",
                "tileheight": 16, "tilewidth": 16, "type": "map", "version": "1.10", "nextlayerid": len(layers) + 1,
                "nextobjectid": 1, "tilesets": [{"firstgid": 1, "source": "tiles.tsj"}],
                "layers": [{"id": i + 1, "name": n, "type": "tilelayer", "width": w, "height": h, "x": 0, "y": 0,
                            "opacity": 1, "visible": True, "data": d} for i, (n, d) in enumerate(layers)]}
    json.dump(mp([("base", [1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0]), ("deco", [0] * 12)], 4, 3),
              open(os.path.join(tmp, "level.tmj"), "w"))
    json.dump(mp([("input_base", [1]), ("output_deco", [2])], 1, 1), open(os.path.join(tmp, "rule1.tmj"), "w"))
    open(os.path.join(tmp, "rules.txt"), "w").write("rule1.tmj\n")
    os.makedirs(os.path.join(tmp, "extensions"))
    open(os.path.join(tmp, "extensions", "probe.js"), "w").write(
        'tiled.registerMapFormat("probe", {name: "Probe", extension: "probe.txt", write: function(map, fn) {'
        ' var f = new TextFile(fn, TextFile.WriteOnly); f.write("w=" + map.width + " h=" + map.height +'
        ' " layers=" + map.layerCount); f.commit(); return undefined; }});\n')
    json.dump({"extensionsPath": "extensions", "folders": ["."], "propertyTypes": []},
              open(os.path.join(tmp, "game.tiled-project"), "w"))
    open(os.path.join(tmp, "count.js"), "w").write(
        "var m = tiled.mapFormatForFile(ARGS[0]).read(ARGS[0]); var n = 0;"
        "var L = m.layerAt(0); for (var y = 0; y < m.height; y++) for (var x = 0; x < m.width; x++) if (L.cellAt(x, y).tileId >= 0) n++;"
        "RESULT.tiles = n; RESULT.layers = m.layerCount; tiled.log('counted ' + n);\n")
    open(os.path.join(tmp, "broken.js"), "w").write("var x = 1;\nnotAFunction();\n")


def capabilities():
    tmp = tempfile.mkdtemp(prefix="tiledjs_cap_")
    fixture(tmp)
    s = os.path.join(tmp, "a.js"); open(s, "w").write(AUTOMAP_JS)
    data, log = evaluate(s, [os.path.join(tmp, "level.tmj"), os.path.join(tmp, "rules.txt"), os.path.join(tmp, "o.tmj")], [])
    ok = bool(data and data.get("ok") and os.path.exists(os.path.join(tmp, "o.tmj")))
    shutil.rmtree(tmp, ignore_errors=True)
    return {"evaluate": data is not None, "automap_headless": ok}


def cmd_doctor(a):
    need_tiled()
    probs = []
    info = {"tiled": TILED, "version": version(), "builtin_map_formats": builtin_formats()}
    try:
        info.update(capabilities())
    except ImportError:
        probs.append(P("NO_PILLOW", None, "Pillow missing: capability probe skipped", "use _tools/.venv/bin/python", "WARN"))
    if info.get("evaluate") is False:
        probs.append(P("NO_EVALUATE", TILED, "Tiled -e did not run the wrapper", "Tiled 1.9+ is needed for --evaluate"))
    emit(probs, ["tiledjs.py selftest"], info)


def cmd_selftest(a):
    tmp = tempfile.mkdtemp(prefix="tiledjs_selftest_")
    fixture(tmp)
    me = [sys.executable, os.path.abspath(__file__)]
    probs, steps = [], {}

    def step(name, args, want):
        r = subprocess.run(me + args, capture_output=True, text=True, timeout=300)
        try:
            v = json.loads(r.stdout)
        except ValueError:
            probs.append(P("SELFTEST", name, "no JSON: " + (r.stderr or r.stdout)[-300:], "fix the command")); return None
        steps[name] = v["result"]
        if v["result"] not in want:
            probs.append(P("SELFTEST", name, json.dumps(v["problems"])[:400], "fix the command"))
        return v

    j = lambda *p: os.path.join(tmp, *p)
    v = step("run", ["run", j("count.js"), "--", j("level.tmj")], ("PASS",))
    if v and v["outputs"].get("result") != {"tiles": 2, "layers": 2}:
        probs.append(P("SELFTEST", "run", f"RESULT {v['outputs'].get('result')}", "check the wrapper's ARGS/RESULT"))
    v = step("run_error", ["run", j("broken.js")], ("FAIL",))
    if v and not any(p["code"] == "SCRIPT_ERROR" for p in v["problems"]):
        probs.append(P("SELFTEST", "run_error", "thrown error not reported as SCRIPT_ERROR", "fix eval_verdict"))
    v = step("formats_project", ["formats", "--project", j("game.tiled-project")], ("PASS",))
    if v and "probe" not in ((v["outputs"].get("formats") or {}).get("map") or []):
        probs.append(P("SELFTEST", "formats_project", "project extension format not registered", "check project_exts"))
    step("export_builtin", ["export", j("level.tmj"), j("out", "level.lua"), "--format", "lua"], ("PASS",))
    if not os.path.exists(j("out", "level.lua")):
        probs.append(P("SELFTEST", "export_builtin", "level.lua not written", "check --export-map call"))
    step("export_extension", ["export", j("level.tmj"), j("out", "level.probe.txt"), "--format", "probe",
                              "--project", j("game.tiled-project")], ("PASS",))
    got = open(j("out", "level.probe.txt")).read() if os.path.exists(j("out", "level.probe.txt")) else ""
    if got != "w=4 h=3 layers=2":
        probs.append(P("SELFTEST", "export_extension", f"probe output {got!r}", "check EXPORT_JS"))
    v = step("automap", ["automap", j("level.tmj"), "--rules", j("rules.txt"), "--out", j("out", "am.tmj")], ("PASS", "FAIL"))
    if v and v["result"] == "FAIL" and not any(p["code"] == "AUTOMAP_NEEDS_EDITOR" for p in v["problems"]):
        probs.append(P("SELFTEST", "automap", json.dumps(v["problems"])[:300], "automap failed for another reason"))
    if not probs:
        shutil.rmtree(tmp, ignore_errors=True)
    emit(probs, [], {"steps": steps, "automap_headless": steps.get("automap") == "PASS", "scratch": tmp if probs else None})


def main():
    argv = sys.argv[1:]
    extra = []
    if "--" in argv:
        i = argv.index("--"); argv, extra = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor"); sub.add_parser("selftest")
    for n in ("formats", "run", "export", "automap"):
        p = sub.add_parser(n)
        p.add_argument("--project"); p.add_argument("--ext", action="append")
        if n == "run":
            p.add_argument("script"); p.add_argument("--timeout", type=float, default=300)
        if n == "export":
            p.add_argument("map"); p.add_argument("out"); p.add_argument("--format")
            for f in ("embed-tilesets", "detach-templates", "resolve-types", "minimize"):
                p.add_argument("--" + f, action="store_true")
        if n == "automap":
            p.add_argument("map"); p.add_argument("--rules", required=True); p.add_argument("--out", required=True)
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        if e.code:
            bad_input("bad arguments", "see tiledjs.py -h")
        raise
    a.args = extra
    {"doctor": cmd_doctor, "selftest": cmd_selftest, "formats": cmd_formats, "run": cmd_run, "export": cmd_export,
     "automap": cmd_automap}[a.cmd](a)


if __name__ == "__main__":
    main()
