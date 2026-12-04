#!/usr/bin/env python3
"""adobe bridge: script Illustrator 2026 and Photoshop 2026 from the command line (AI-facing).

One JSON object on stdout: {"result": PASS|WARN|FAIL, "problems": [...], "next_actions": [...], ...}.
Exit 0 PASS/WARN, 1 FAIL, 2 bad input.

  adobe.py doctor                                   # installed? running? (never launches an app)
  adobe.py ai IN.svg --ops OPS.json|'[...]' [--timeout 180] [--no-launch] [--leave-open] [--keep]
  adobe.py ps IN.png --ops OPS.json|'[...]' [--timeout 180] [--no-launch]
  adobe.py ai-brush IN.svg --brush NAME [--library LIB.ai] --out-svg O.svg --out-png O.png [--stroke-width 1]
  adobe.py ai-trace IN.png --preset "Black and White Logo" --out-svg O.svg [--out-png O.png]
  adobe.py ops                                      # every op with its parameters
  adobe.py selftest                                 # offline: job building, op validation, error mapping

How it works: the CLI writes a job JSON + a generated ExtendScript (jsx/common.jsxinc + jsx/ai_ops.jsx or
jsx/ps_ops.jsx) into a temp dir and runs it with
  osascript -e 'tell application id "com.adobe.illustrator" to do javascript "$.evalFile(...)"'.
The script opens the input, applies the ops, writes outputs, ALWAYS closes the document without saving (also on
errors) and suppresses dialogs. The input file is never written. The first run may trigger a macOS Automation
prompt ("<terminal> wants to control Adobe Illustrator"): Mitch clicks OK once; if it was denied, enable it in
System Settings > Privacy & Security > Automation.
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
APPS = {
    "ai": {"name": "Adobe Illustrator", "bundle": "com.adobe.illustrator", "path": "/Applications/Adobe Illustrator 2026/Adobe Illustrator.app",
           "proc": "Adobe Illustrator", "script": "ai_ops.jsx"},
    "ps": {"name": "Adobe Photoshop 2026", "bundle": "com.adobe.Photoshop", "path": "/Applications/Adobe Photoshop 2026/Adobe Photoshop 2026.app",
           "proc": "Adobe Photoshop 2026", "script": "ps_ops.jsx"},
}
OPS = {
    "ai": {
        "info": {}, "list_brushes": {},
        "brush": {"name": "str (e.g. 'Charcoal - Feather', '5 pt. Round')", "library": "path to a brush library .ai (optional)",
                  "stroke_width": "num (optional)", "stroke_color": "'fill' (stroke = the path's fill) | '#rrggbb'",
                  "only_stroked": "bool", "min_area": "num (skip small paths, pt^2)"},
        "trace": {"preset": "'[Default]' | 'High Fidelity Photo' | 'Low Fidelity Photo' | '3 Colors' | '6 Colors' | '16 Colors' | "
                            "'Shades of Gray' | 'Black and White Logo' | 'Sketched Art' | 'Silhouettes' | 'Line Art' | 'Technical Drawing'",
                  "max_colors": "int", "path_fidelity": "num", "corner_fidelity": "num", "noise_fidelity": "num", "expand": "bool (default true)"},
        "offset": {"distance": "num pt (negative shrinks)", "joins": "0 miter | 1 round | 2 bevel", "miter": "num"},
        "outline_stroke": {}, "expand_appearance": {},
        "effect": {"xml": "LiveEffect XML string", "expand": "bool"},
        "menu": {"command": "executeMenuCommand id", "select_all": "bool"},
        "export_svg": {"path": "out .svg (required)", "precision": "int"},
        "export_png": {"path": "out .png (required)", "scale": "num (1 = 100%)", "transparent": "bool"},
        "save_ai": {"path": "out .ai copy (required)"},
    },
    "ps": {
        "info": {}, "gaussian_blur": {"radius": "num px"}, "add_noise": {"amount": "num %", "mono": "bool"},
        "unsharp": {"amount": "num %", "radius": "num", "threshold": "int"}, "median": {"radius": "num"},
        "resize": {"width": "px (required)", "height": "px"}, "action": {"set": "action set (required)", "name": "action (required)"},
        "select_layer": {"name": "layer name (required)"}, "flatten": {},
        "export_png": {"path": "out .png (required)"}, "export_layers": {"dir": "out dir (required)"},
    },
}
REQUIRED = {"brush": ["name"], "effect": ["xml"], "menu": ["command"], "export_svg": ["path"], "export_png": ["path"],
            "save_ai": ["path"], "resize": ["width"], "action": ["set", "name"], "select_layer": ["name"], "export_layers": ["dir"],
            "offset": ["distance"]}
OUT_KEYS = ("path", "dir")


def emit(obj, code=None):
    probs = obj.setdefault("problems", [])
    if "result" not in obj:
        sev = [p.get("severity", "FAIL") for p in probs]
        obj["result"] = "FAIL" if "FAIL" in sev else "WARN" if sev else "PASS"
    obj.setdefault("next_actions", [])
    print(json.dumps(obj, indent=1))
    sys.exit(code if code is not None else (1 if obj["result"] == "FAIL" else 0))


def prob(code, where, detail, fix, sev="FAIL"):
    return {"code": code, "where": where, "detail": detail, "fix": fix, "severity": sev}


def is_running(app):
    r = subprocess.run(["pgrep", "-x", APPS[app]["proc"]], capture_output=True, text=True)
    return r.returncode == 0


def validate(app, inp, ops):
    """-> list of problems (bad input) ; also makes output paths absolute and protects the input"""
    probs = []
    if not os.path.exists(inp): probs.append(prob("NO_INPUT", inp, "input file does not exist", "pass an existing file"))
    if not isinstance(ops, list) or not ops: probs.append(prob("NO_OPS", "ops", "ops must be a non-empty list", "see `adobe.py ops`")); return probs
    src = os.path.realpath(inp)
    for i, o in enumerate(ops):
        name = o.get("op") if isinstance(o, dict) else None
        if name not in OPS[app]:
            probs.append(prob("UNKNOWN_OP", f"ops[{i}]", f"'{name}' is not a {app} op", f"one of: {', '.join(OPS[app])}")); continue
        for k in REQUIRED.get(name, []):
            if k not in o: probs.append(prob("MISSING_PARAM", f"ops[{i}].{k}", f"{name} needs '{k}'", f"see `adobe.py ops`"))
        for k in OUT_KEYS:
            if k in o:
                o[k] = os.path.abspath(o[k])
                if os.path.realpath(o[k]) == src:
                    probs.append(prob("WOULD_OVERWRITE_INPUT", f"ops[{i}].{k}", "output path is the input file", "write to a new path; originals stay untouched"))
                os.makedirs(o[k] if k == "dir" else os.path.dirname(o[k]), exist_ok=True)
        if name == "brush" and o.get("library") and not os.path.exists(o["library"]):
            probs.append(prob("NO_LIBRARY", f"ops[{i}].library", o["library"], "pass a brush library .ai path"))
    return probs


def build_job(app, inp, ops, td):
    job = {"input": os.path.abspath(inp), "ops": ops}
    jp, rp = os.path.join(td, "job.json"), os.path.join(td, "result.json")
    json.dump(job, open(jp, "w"))
    common = open(os.path.join(HERE, "jsx", "common.jsxinc")).read()
    body = open(os.path.join(HERE, "jsx", APPS[app]["script"])).read().replace('#include "common.jsxinc"', "")
    wrapper = os.path.join(td, "run.jsx")
    open(wrapper, "w").write(f"var JOB_PATH = {json.dumps(jp)};\nvar RESULT_PATH = {json.dumps(rp)};\n" + common + "\n" + body)
    return wrapper, rp


def osa_command(app, wrapper, timeout):
    js = f'$.evalFile(new File({json.dumps(wrapper)}))'
    return ["osascript", "-e", f"with timeout of {int(timeout)} seconds",
            "-e", f'tell application id "{APPS[app]["bundle"]}" to do javascript {json.dumps(js)}', "-e", "end timeout"]


def classify(stderr, rc):
    s = stderr or ""
    if "-1743" in s or "Not authorized to send Apple events" in s:
        return prob("AUTOMATION_PERMISSION", "macOS Automation", "macOS blocked this terminal from controlling the app",
                    "Mitch: System Settings > Privacy & Security > Automation > (the terminal / Claude app) > enable the Adobe app, then rerun once")
    if "-1712" in s or "timed out" in s.lower():
        return prob("APP_TIMEOUT", "osascript", "the app did not answer in time (busy, launching, or a modal dialog is open)",
                    "look at the app: close any dialog; rerun with a larger --timeout only once")
    if "-600" in s or "-609" in s or "isn’t running" in s or "isn't running" in s:
        return prob("APP_NOT_RUNNING", "osascript", s.strip()[:200], "launch the app (or drop --no-launch)")
    if "-1728" in s or "-2741" in s:
        return prob("APPLESCRIPT_ERROR", "osascript", s.strip()[:300], "check the bundle id / script syntax")
    return prob("OSASCRIPT_FAILED", "osascript", f"rc {rc}: {s.strip()[:300]}", "read the message; rerun doctor")


def quit_app(app):
    subprocess.run(["osascript", "-e", f'tell application id "{APPS[app]["bundle"]}" to quit'], capture_output=True, text=True, timeout=60)


def run_job(app, inp, ops, timeout=180, no_launch=False, keep=False, leave_open=False):
    probs = validate(app, inp, ops)
    if probs: return {"tool": f"adobe.{app}", "problems": probs, "result": "FAIL"}, 2
    if not os.path.exists(APPS[app]["path"]):
        return {"tool": f"adobe.{app}", "problems": [prob("NOT_INSTALLED", APPS[app]["path"], "app not found", "install it or fix APPS in adobe.py")]}, 1
    was_running = is_running(app)
    if no_launch and not was_running:
        return {"tool": f"adobe.{app}", "problems": [prob("APP_NOT_RUNNING", APPS[app]["name"], "not running and --no-launch given",
                                                          f"open -a '{APPS[app]['path']}' or drop --no-launch")]}, 1
    td = tempfile.mkdtemp(prefix=f"adobe_{app}_")
    wrapper, rp = build_job(app, inp, ops, td)
    t0 = time.time()
    try:
        r = subprocess.run(osa_command(app, wrapper, timeout), capture_output=True, text=True, timeout=timeout + 15)
        rc, err = r.returncode, r.stderr
    except subprocess.TimeoutExpired:
        rc, err = -1, "timed out (subprocess)"
    res = {"tool": f"adobe.{app}", "app": APPS[app]["name"], "was_running": was_running, "seconds": round(time.time() - t0, 1), "job_dir": td}
    if rc == 0 and not was_running and not leave_open:
        quit_app(app); res["quit_after"] = True      # leave the Mac the way we found it
    if rc != 0:
        res["problems"] = [classify(err, rc)]
        res["next_actions"] = ["do not retry in a loop: report the problem's fix to Mitch"]
        return res, 1
    if not os.path.exists(rp):
        res["problems"] = [prob("NO_RESULT", rp, "script ran but wrote no result (ExtendScript syntax error?)", "run the jsx in the ExtendScript debugger")]
        return res, 1
    out = json.load(open(rp)); res.update({"log": out.get("log"), "info": out.get("info"), "outputs": out.get("outputs")})
    probs = []
    if not out.get("ok"): probs.append(prob("SCRIPT_ERROR", APPS[app]["script"], out.get("error") or "unknown", "fix the op parameters (see `adobe.py ops`)"))
    for p in out.get("outputs") or []:
        if not os.path.exists(p): probs.append(prob("OUTPUT_MISSING", p, "the app reported an output that is not on disk", "check the path/permissions"))
    res["problems"] = probs
    pngs = [p for p in out.get("outputs") or [] if p.endswith(".png")]
    res["next_actions"] = [f"Read {pngs[0]} to look at the result"] if pngs else []
    if not keep and not probs: shutil.rmtree(td, ignore_errors=True); res.pop("job_dir")
    return res, 1 if probs else 0


def load_ops(s):
    if os.path.exists(s): return json.load(open(s))
    return json.loads(s)


def cmd_doctor():
    info, probs = {}, []
    for k, a in APPS.items():
        inst = os.path.exists(a["path"]); run = is_running(k) if inst else False
        ver = None
        if inst:
            r = subprocess.run(["defaults", "read", os.path.join(a["path"], "Contents/Info"), "CFBundleShortVersionString"], capture_output=True, text=True)
            ver = r.stdout.strip() or None
        info[k] = {"app": a["name"], "installed": inst, "running": run, "version": ver, "bundle": a["bundle"]}
        if not inst: probs.append(prob("NOT_INSTALLED", a["path"], "not installed", "install from Creative Cloud", "WARN"))
    info["osascript"] = shutil.which("osascript")
    emit({"tool": "adobe.doctor", "apps": info, "problems": probs,
          "note": "doctor never launches an app; the first scripted run may show a macOS Automation prompt Mitch must accept"})


def selftest():
    cases = []
    def case(n, ok, d=""): cases.append({"case": n, "ok": bool(ok), "detail": d})
    td = tempfile.mkdtemp(prefix="adobe_selftest_"); svg = os.path.join(td, "a.svg")
    open(svg, "w").write('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M1 1L9 1L9 9Z" fill="#123456"/></svg>')
    ok_ops = [{"op": "offset", "distance": 2}, {"op": "export_svg", "path": os.path.join(td, "o.svg")}]
    case("valid_ops_accepted", not validate("ai", svg, json.loads(json.dumps(ok_ops))))
    case("planted_unknown_op_FAILS", any(p["code"] == "UNKNOWN_OP" for p in validate("ai", svg, [{"op": "explode"}])))
    case("planted_missing_param_FAILS", any(p["code"] == "MISSING_PARAM" for p in validate("ps", svg, [{"op": "action", "set": "x"}])))
    case("planted_overwrite_input_FAILS", any(p["code"] == "WOULD_OVERWRITE_INPUT" for p in validate("ai", svg, [{"op": "export_svg", "path": svg}])))
    case("planted_missing_input_FAILS", any(p["code"] == "NO_INPUT" for p in validate("ai", svg + ".nope", ok_ops)))
    w, rp = build_job("ai", svg, ok_ops, td); txt = open(w).read()
    case("wrapper_has_job_and_ops", "JOB_PATH" in txt and "function toJSON" in txt and "OPS[o.op](o)" in txt and "#include" not in txt)
    case("wrapper_always_closes", "DONOTSAVECHANGES" in txt and "finally" in txt and "DONTDISPLAYALERTS" in txt)
    wp, _ = build_job("ps", svg, [{"op": "info"}], td); tp = open(wp).read()
    case("ps_wrapper_dialogs_off", "DialogModes.NO" in tp and "DONOTSAVECHANGES" in tp)
    cmd = osa_command("ai", w, 60)
    case("osa_targets_bundle", 'application id "com.adobe.illustrator"' in " ".join(cmd) and "with timeout of 60 seconds" in cmd)
    case("map_permission_error", classify("execution error: Not authorized to send Apple events to Adobe Illustrator. (-1743)", 1)["code"] == "AUTOMATION_PERMISSION")
    case("map_timeout", classify("AppleEvent timed out. (-1712)", 1)["code"] == "APP_TIMEOUT")
    # every jsx op name the CLI accepts exists in the jsx (and vice versa)
    for app in ("ai", "ps"):
        src = open(os.path.join(HERE, "jsx", APPS[app]["script"])).read()
        names = set(re.findall(r"^\s{4}(\w+): function", src, re.M))
        case(f"{app}_ops_match_jsx", names == set(OPS[app]), f"cli-only {set(OPS[app]) - names}, jsx-only {names - set(OPS[app])}")
    fails = [c for c in cases if not c["ok"]]
    return {"tool": "adobe.selftest", "result": "FAIL" if fails else "PASS", "cases": cases,
            "problems": [prob("SELFTEST", c["case"], c["detail"], "adobe bridge regression") for c in fails]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd")
    for k in ("ai", "ps"):
        p = sp.add_parser(k); p.add_argument("input"); p.add_argument("--ops", required=True)
        p.add_argument("--timeout", type=int, default=180); p.add_argument("--no-launch", action="store_true"); p.add_argument("--keep", action="store_true")
        p.add_argument("--leave-open", action="store_true", help="do not quit the app afterwards even if this run launched it")
    p = sp.add_parser("ai-brush"); p.add_argument("input"); p.add_argument("--brush", required=True); p.add_argument("--library")
    p.add_argument("--stroke-width", type=float); p.add_argument("--out-svg"); p.add_argument("--out-png"); p.add_argument("--scale", type=float, default=2)
    p.add_argument("--timeout", type=int, default=180); p.add_argument("--no-launch", action="store_true")
    p = sp.add_parser("ai-trace"); p.add_argument("input"); p.add_argument("--preset", default="[Default]"); p.add_argument("--max-colors", type=int)
    p.add_argument("--out-svg", required=True); p.add_argument("--out-png"); p.add_argument("--timeout", type=int, default=180); p.add_argument("--no-launch", action="store_true")
    sp.add_parser("doctor"); sp.add_parser("ops"); sp.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "doctor": cmd_doctor()
    elif a.cmd == "ops": emit({"tool": "adobe.ops", "ops": OPS, "required": REQUIRED, "problems": []})
    elif a.cmd == "selftest": emit(selftest())
    elif a.cmd in ("ai", "ps"):
        try: ops = load_ops(a.ops)
        except Exception as e: emit({"problems": [prob("BAD_OPS", "--ops", str(e), "pass a JSON list or a .json file")]}, 2)
        res, code = run_job(a.cmd, a.input, ops, a.timeout, a.no_launch, a.keep, a.leave_open); emit(res, code)
    elif a.cmd == "ai-brush":
        ops = [{"op": "brush", "name": a.brush}]
        if a.library: ops[0]["library"] = a.library
        if a.stroke_width: ops[0]["stroke_width"] = a.stroke_width
        if a.out_svg: ops.append({"op": "export_svg", "path": a.out_svg})
        if a.out_png: ops.append({"op": "export_png", "path": a.out_png, "scale": a.scale})
        res, code = run_job("ai", a.input, ops, a.timeout, a.no_launch); emit(res, code)
    elif a.cmd == "ai-trace":
        ops = [{"op": "trace", "preset": a.preset}]
        if a.max_colors: ops[0]["max_colors"] = a.max_colors
        ops.append({"op": "export_svg", "path": a.out_svg})
        if a.out_png: ops.append({"op": "export_png", "path": a.out_png})
        res, code = run_job("ai", a.input, ops, a.timeout, a.no_launch); emit(res, code)
    else: ap.print_help(); sys.exit(2)


if __name__ == "__main__":
    main()
