#!/usr/bin/env python3
"""fmod.py: FMOD Studio projects from the command line (AI-facing).

Prints ONE JSON object {result, problems[{code,severity,where,detail,fix}], next_actions, outputs, metrics};
exit 0 = PASS/WARN, 1 = FAIL, 2 = bad input.

  fmod.py doctor                                   # fmodstudiocl, version, ffmpeg, is Studio open / live port
  fmod.py new DIR/Name                             # empty project -> DIR/Name/Name.fspro (headless)
  fmod.py info PROJECT.fspro                       # events (path, banks, audio, loop, 3D, params), banks, params
  fmod.py validate PROJECT.fspro [--loudness] [--strict]
  fmod.py build PROJECT.fspro [--banks A,B] [--platforms Desktop] [--ignore-warnings] [--export-guids]
  fmod.py diagnostic PROJECT.fspro                 # Studio's own corruption/consistency check
  fmod.py add-events PROJECT.fspro --audio a.wav [b.wav ...] [--folder SFX/UI] [--bank SFX]
          [--loop] [--3d] [--name NAME] [--each]    # --each: one event per file, else one event (multi = random)
  fmod.py add-events PROJECT.fspro --spec events.json      # [{name, folder, audio[], loop, spatial, bank}]
  fmod.py live ping | live eval (FILE.js | --code JS) | live add-events ... (same flags, no PROJECT)
  fmod.py selftest

How it works
- Headless: /Applications/FMOD Studio.app/Contents/MacOS/fmodstudiocl (a wrapper that runs the app with
  FMODSTUDIOCMDLINE=1 -platform minimal: no window). `-build`, `-diagnostic`, `-script` are FMOD's own flags
  (User Manual 16.13). Edits (new, add-events) run FMOD's Scripting API inside that headless Studio via -script.
- info/validate parse the project's XML metadata directly (Metadata/**/*.xml: objects with class, id, properties,
  relationships). No Studio needed, read-only.
- live: Studio's scripting terminal listens on TCP 127.0.0.1:3663 while the GUI is open (UTF-8 JavaScript in,
  evaluated result string out). We never launch the GUI; if nothing listens we say so.
- Writes refuse to run headless while the Studio GUI is open (two Studios on one project corrupt it): use `live`.
"""
import argparse, glob, json, os, re, socket, statistics, subprocess, sys, tempfile, time, wave, math, struct, shutil
import xml.etree.ElementTree as ET

APP = os.environ.get("FMOD_STUDIO_APP", "/Applications/FMOD Studio.app")
CL = os.path.join(APP, "Contents/MacOS/fmodstudiocl")
LIVE_HOST, LIVE_PORT = "127.0.0.1", int(os.environ.get("FMOD_LIVE_PORT", "3663"))
HERE = os.path.dirname(os.path.abspath(__file__))
SPATIAL = {"SpatialiserEffect", "ObjectSpatialiserEffect", "ThirdPartySpatialiserEffect"}
SOUNDS = {"SingleSound", "MultiSound", "EventSound", "ProgrammerSound", "ScattererSound", "CommandSound",
          "SilenceSound", "PluginSound"}


# ---------------------------------------------------------------- verdict plumbing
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


def need_project(path):
    if not path or not path.endswith(".fspro") or not os.path.isfile(path):
        bad_input(f"{path}: not an .fspro file", "pass the project's .fspro path")
    return os.path.abspath(path)


# ---------------------------------------------------------------- Studio processes / live port
def gui_open():
    """True when a Studio GUI process runs (headless runs we start finish before we return)."""
    r = subprocess.run(["pgrep", "-f", "FMOD Studio.app/Contents/MacOS/fmodstudio( |$)"], capture_output=True, text=True)
    pids = [p for p in r.stdout.split() if p.strip()]
    if not pids:
        return False
    # a headless instance has -platform minimal on its command line
    for pid in pids:
        cmd = subprocess.run(["ps", "-o", "args=", "-p", pid], capture_output=True, text=True).stdout
        if "-platform minimal" not in cmd:
            return True
    return False


def live_listening(timeout=0.5):
    try:
        with socket.create_connection((LIVE_HOST, LIVE_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def live_eval(code, timeout=30.0):
    """Send JS to Studio's terminal; returns the evaluated string. Raises OSError when not listening."""
    with socket.create_connection((LIVE_HOST, LIVE_PORT), timeout=2.0) as s:
        s.sendall(code.encode("utf-8"))
        s.settimeout(timeout)
        chunks, deadline = [], time.time() + timeout
        while time.time() < deadline:
            try:
                b = s.recv(65536)
            except socket.timeout:
                break
            if not b:
                break
            chunks.append(b)
            s.settimeout(0.6)  # after the first reply, stop when Studio goes quiet
        return b"".join(chunks).decode("utf-8", "replace")


# ---------------------------------------------------------------- headless CLI
def run_cl(args, cwd=None, timeout=900):
    if not os.path.exists(CL):
        emit([P("NO_FMOD", CL, "fmodstudiocl not found", "install FMOD Studio to /Applications or set FMOD_STUDIO_APP")])
    r = subprocess.run(["/bin/sh", CL] + args, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


NOISE = re.compile(r"^(Writing|Finalizing|Creating restore|Destroying restore|Clearing unsaved|Copying |Cloning)")


def tail(out, n=25):
    lines = [l for l in out.splitlines() if l.strip() and not NOISE.match(l)]
    return lines[-n:]


def run_script(js, project=None, timeout=900):
    """Run JS in headless Studio. The script logs '@@RESULT <json>' once; returns (dict|None, output)."""
    tmp = tempfile.mkdtemp(prefix="fmodjs_")
    f = os.path.join(tmp, "job.js")
    with open(f, "w") as fh:
        fh.write(js)
    rc, out = run_cl(["-script", f] + ([project] if project else []), cwd=tmp, timeout=timeout)
    shutil.rmtree(tmp, ignore_errors=True)
    m = re.findall(r"@@RESULT (.*)", out)
    try:
        return (json.loads(m[-1]) if m else None), out
    except ValueError:
        return None, out


# ---------------------------------------------------------------- XML metadata model
def load_model(fspro):
    root = os.path.dirname(fspro)
    objs = {}
    for x in glob.glob(os.path.join(root, "Metadata", "**", "*.xml"), recursive=True):
        try:
            tree = ET.parse(x)
        except ET.ParseError as e:
            objs.setdefault("__errors__", []).append((x, str(e)))
            continue
        for o in tree.getroot().iter("object"):
            props = {}
            for p in o.findall("property"):
                v = p.find("value")
                props[p.get("name")] = v.text if v is not None else None
            rels = {r.get("name"): [d.text for d in r.findall("destination")] for r in o.findall("relationship")}
            objs[o.get("id")] = {"class": o.get("class"), "props": props, "rels": rels, "file": x}
    return objs


def folder_path(objs, fid, master_cls):
    parts, seen = [], set()
    while fid and fid in objs and fid not in seen:
        seen.add(fid)
        o = objs[fid]
        if o["class"] == master_cls:
            break
        parts.append(o["props"].get("name") or "?")
        fid = (o["rels"].get("folder") or [None])[0]
    return "/".join(reversed(parts))


def assets_root(fspro, objs):
    for o in objs.values():
        if isinstance(o, dict) and o["class"] == "MasterAssetFolder":
            p = o["props"].get("assetLocation") or o["props"].get("path")
            if p:
                return p if os.path.isabs(p) else os.path.join(os.path.dirname(fspro), p)
    return os.path.join(os.path.dirname(fspro), "Assets")


def describe(fspro):
    objs = load_model(fspro)
    errs = objs.pop("__errors__", [])
    aroot = assets_root(fspro, objs)
    by_cls = {}
    for i, o in objs.items():
        by_cls.setdefault(o["class"], []).append(i)
    banks = {i: objs[i]["props"].get("name") for i in by_cls.get("Bank", [])}
    audio = {}
    for i in by_cls.get("AudioFile", []):
        rel = objs[i]["props"].get("assetPath") or ""
        audio[i] = {"asset": rel, "path": os.path.join(aroot, rel), "length": float(objs[i]["props"].get("length") or 0),
                    "channels": objs[i]["props"].get("channelCount"), "khz": objs[i]["props"].get("frequencyInKHz")}
    params = {}
    for i in by_cls.get("ParameterPreset", []):
        gp = objs.get((objs[i]["rels"].get("parameter") or [None])[0], {"props": {}})
        params[i] = {"name": objs[i]["props"].get("name"),
                     "path": "parameter:/" + "/".join(filter(None, [folder_path(objs, (objs[i]["rels"].get("folder") or [None])[0], "MasterParameterPresetFolder"), objs[i]["props"].get("name")])),
                     "min": float(gp["props"].get("minimum", 0) or 0), "max": float(gp["props"].get("maximum", 1) or 1),
                     "type": gp["props"].get("parameterType", "0")}
    gp_owner = {(objs[i]["rels"].get("parameter") or [None])[0]: i for i in by_cls.get("ParameterPreset", [])}
    referenced_events = {d for o in objs.values() if o["class"] == "EventSound" for d in o["rels"].get("event", [])}
    events = []
    by_file = {}
    for i, o in objs.items():
        by_file.setdefault(o["file"], []).append(i)
    for i in by_cls.get("Event", []):
        e = objs[i]
        fpath = folder_path(objs, (e["rels"].get("folder") or [None])[0], "MasterEventFolder")
        path = "event:/" + "/".join(filter(None, [fpath, e["props"].get("name")]))
        local = [objs[j] for j in by_file[e["file"]]]
        sounds = [o for o in local if o["class"] in SOUNDS]
        children = {d for o in sounds for d in o["rels"].get("sounds", [])}
        top = [j for j in by_file[e["file"]] if objs[j]["class"] in SOUNDS and j not in children]
        files = sorted({audio[d]["asset"] if d in audio else "<missing " + d + ">"
                        for o in sounds for d in o["rels"].get("audioFile", [])})
        looping = any((o["props"].get("looping") or "").lower() == "true" for o in sounds)
        spatial = any(o["class"] in SPATIAL for o in local)
        pnames = []
        for o in local:
            if o["class"] == "ParameterProxy":
                pr = (o["rels"].get("preset") or [None])[0]
                pnames.append(params.get(pr, params.get(gp_owner.get(pr), {})).get("name", pr))
        events.append({"id": i, "path": path, "banks": [banks.get(b, b) for b in e["rels"].get("banks", [])],
                       "instruments": len(top), "audio": files, "loop": looping, "spatial_3d": spatial,
                       "parameters": pnames, "referenced_by_event": i in referenced_events,
                       "audio_ids": [d for o in sounds for d in o["rels"].get("audioFile", [])]})
    platforms = [{"name": objs[i]["props"].get("name"), "dir": objs[i]["props"].get("subDirectory")}
                 for i in by_cls.get("Platform", [])]
    return {"objs": objs, "events": sorted(events, key=lambda e: e["path"]), "banks": banks, "audio": audio,
            "params": params, "platforms": platforms, "xml_errors": errs, "assets_root": aroot}


# ---------------------------------------------------------------- loudness (ffmpeg ebur128)
def loudness(path):
    r = subprocess.run(["ffmpeg", "-nostats", "-hide_banner", "-i", path, "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=300)
    s = r.stderr[r.stderr.rfind("Summary:"):]
    i = re.search(r"I:\s+(-?[\d.]+|-inf) LUFS", s)
    pk = re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", s)
    f = lambda m: (None if not m else (-math.inf if m.group(1) == "-inf" else float(m.group(1))))
    return f(i), f(pk)


# ---------------------------------------------------------------- commands
def cmd_doctor(a):
    probs, info = [], {"fmodstudiocl": CL}
    if not os.path.exists(CL):
        probs.append(P("NO_FMOD", CL, "fmodstudiocl not found", "install FMOD Studio or set FMOD_STUDIO_APP"))
    else:
        rc, out = run_cl(["-version"], timeout=60)
        info["version"] = (re.search(r"Version ([\d.]+)", out) or [None, None])[1]
        if not info["version"]:
            probs.append(P("CL_VERSION", CL, out[-300:], "run fmodstudiocl -version by hand"))
    info["ffmpeg"] = shutil.which("ffmpeg")
    if not info["ffmpeg"]:
        probs.append(P("NO_FFMPEG", None, "ffmpeg missing: --loudness unavailable", "brew install ffmpeg", "WARN"))
    info["studio_gui_open"] = gui_open()
    info["live_port_listening"] = live_listening()
    nxt = ["fmod.py selftest"]
    if info["studio_gui_open"] and not info["live_port_listening"]:
        probs.append(P("LIVE_PORT_CLOSED", f"{LIVE_HOST}:{LIVE_PORT}", "Studio is open but its script server is not listening",
                       "in Studio: Preferences > Scripting, enable the script server (port 3663)", "WARN"))
    emit(probs, nxt, info)


def cmd_new(a):
    target = os.path.abspath(a.path.rstrip("/"))
    name = os.path.basename(target)
    if name.endswith(".fspro"):
        name = name[:-6]; target = os.path.dirname(target)
    final = os.path.join(target, name + ".fspro") if os.path.basename(target) == name else os.path.join(target, name, name + ".fspro")
    if os.path.exists(final):
        bad_input(f"{final} exists", "pick a new folder")
    # studio.project.save(X/Name.fspro) writes into X/Name/Name.fspro
    parent = os.path.dirname(os.path.dirname(final))
    os.makedirs(parent, exist_ok=True)
    js = ("studio.project.save(%s); console.log('@@RESULT ' + JSON.stringify({path: studio.project.filePath}));"
          % json.dumps(os.path.join(parent, name + ".fspro")))
    res, out = run_script(js)
    if not res or not os.path.exists(final):
        emit([P("NEW_FAILED", final, "\n".join(tail(out)), "check write access; run doctor")])
    emit([], [f"fmod.py add-events {final} --audio ... --bank SFX", f"fmod.py build {final}"], {"project": final})


def cmd_info(a):
    fs = need_project(a.project)
    d = describe(fs)
    out = {"project": fs, "assets_root": d["assets_root"], "platforms": d["platforms"],
           "banks": sorted(d["banks"].values()),
           "events": [{k: v for k, v in e.items() if k not in ("id", "audio_ids")} for e in d["events"]],
           "parameters": sorted(d["params"].values(), key=lambda p: p["path"]),
           "audio_files": sorted(v["asset"] for v in d["audio"].values())}
    probs = [P("XML_PARSE", x, err, "restore the file from source control") for x, err in d["xml_errors"]]
    emit(probs, ["fmod.py validate " + fs], out,
         {"events": len(d["events"]), "banks": len(d["banks"]), "audio": len(d["audio"]), "parameters": len(d["params"])})


def cmd_validate(a):
    fs = need_project(a.project)
    d = describe(fs)
    probs = [P("XML_PARSE", x, err, "restore the file from source control") for x, err in d["xml_errors"]]
    unassigned = "FAIL" if a.strict else "WARN"
    used = set()
    for e in d["events"]:
        used.update(e["audio_ids"])
        if not e["banks"] and not e["referenced_by_event"]:
            probs.append(P("EVENT_NO_BANK", e["path"], "event is in no bank: it will not ship",
                           "assign it: fmod.py live eval / in Studio right-click > Assign to Bank", unassigned))
        if e["instruments"] == 0:
            probs.append(P("EVENT_EMPTY", e["path"], "event has no instruments", "add audio or delete the event", "WARN"))
        for aid in e["audio_ids"]:
            if aid not in d["audio"]:
                probs.append(P("AUDIO_REF_BROKEN", e["path"], f"instrument points at missing AudioFile {aid}",
                               "re-import the audio file in Studio"))
    for aid, af in d["audio"].items():
        if not os.path.exists(af["path"]):
            probs.append(P("AUDIO_MISSING", af["asset"], f"asset file not on disk: {af['path']}",
                           "restore the file into Assets/ (same relative path) or relink it in Studio"))
        if aid not in used:
            probs.append(P("AUDIO_UNUSED", af["asset"], "imported but used by no event", "delete it or use it", "INFO"))
    if not any(b for b in d["objs"].values() if b["class"] == "Bank" and (b["props"].get("isMasterBank") == "true")):
        probs.append(P("NO_MASTER_BANK", fs, "no master bank", "create one in Studio (Banks tab)"))
    metrics = {"events": len(d["events"]), "banks": len(d["banks"]), "audio": len(d["audio"])}
    if a.loudness:
        if not shutil.which("ffmpeg"):
            probs.append(P("NO_FFMPEG", None, "ffmpeg missing", "brew install ffmpeg", "WARN"))
        else:
            lufs = {}
            for af in d["audio"].values():
                if not os.path.exists(af["path"]):
                    continue
                i, pk = loudness(af["path"])
                lufs[af["asset"]] = {"lufs": i, "peak_dbfs": pk}
                if i is None or i < -70:
                    probs.append(P("SILENT", af["asset"], f"integrated loudness {i} LUFS", "replace the file"))
                if pk is not None and pk > -1.0:
                    probs.append(P("PEAK_HOT", af["asset"], f"true peak {pk:.1f} dBFS > -1",
                                   "lower gain / limit to -1 dBTP (audio/process_sfx.py peak-normalises)", "WARN"))
            groups = {}
            for k, v in lufs.items():
                if v["lufs"] is not None and v["lufs"] > -70:
                    groups.setdefault(k.split("/")[0] if "/" in k else ".", []).append((k, v["lufs"]))
            for g, items in groups.items():
                if len(items) < 3:
                    continue
                med = statistics.median(x for _, x in items)
                for k, x in items:
                    if abs(x - med) > 8:
                        probs.append(P("LOUDNESS_OUTLIER", k, f"{x:.1f} LUFS vs folder median {med:.1f}",
                                       "match it to its neighbours (gain in Studio or re-render)", "WARN"))
            metrics["loudness"] = lufs
    if a.diagnostic:
        rc, out = run_cl(["-diagnostic", fs], cwd=os.path.dirname(fs))
        for l in tail(out, 200):
            if re.search(r"\b(error|corrupt|invalid)\b", l, re.I):
                probs.append(P("STUDIO_DIAGNOSTIC", fs, l[:300], "open the project in Studio and fix the named object"))
    nxt = ["fmod.py build " + fs] if not any(p["severity"] == "FAIL" for p in probs) else []
    emit(probs, nxt, {"project": fs}, metrics)


def cmd_build(a):
    fs = need_project(a.project)
    probs = []
    if gui_open():
        probs.append(P("STUDIO_OPEN", fs, "Studio GUI is running; if it has this project open the build can fail on the lock",
                       "close the project in Studio or build there (File > Build)", "WARN"))
    d = describe(fs)
    args = ["-build"]
    if a.banks:
        args += ["-banks", a.banks]
    if a.platforms:
        args += ["-platforms", a.platforms]
    if a.ignore_warnings:
        args.append("-ignore-warnings")
    if a.export_guids:
        args.append("-export-guids")
    t0 = time.time() - 2
    rc, out = run_cl(args + [fs], cwd=os.path.dirname(fs))
    ok = "Build completed successfully" in out
    for l in out.splitlines():
        if re.search(r"\b(warning)\b", l, re.I):
            probs.append(P("BUILD_WARNING", fs, l.strip()[:300], "fix it or pass --ignore-warnings", "WARN"))
        elif re.search(r"\berror\b", l, re.I) and not (ok and "FSBank error (7)" in l):
            probs.append(P("BUILD_ERROR", fs, l.strip()[:300], "fix the named event/asset; run validate"))
    if not ok:
        probs.append(P("BUILD_FAILED", fs, "\n".join(tail(out)), "run fmod.py validate; read the lines above"))
    built = []
    want_banks = [b.strip() for b in a.banks.split(",")] if a.banks else sorted(d["banks"].values())
    plats = [p for p in d["platforms"] if not a.platforms or p["name"] in [x.strip() for x in a.platforms.split(",")]]
    build_dir = os.path.join(os.path.dirname(fs), "Build")
    for p in plats:
        for b in want_banks:
            f = os.path.join(build_dir, p["dir"] or p["name"], b + ".bank")
            if os.path.exists(f) and os.path.getmtime(f) >= t0:
                built.append({"bank": b, "platform": p["name"], "path": f, "bytes": os.path.getsize(f)})
            elif ok:
                probs.append(P("BANK_NOT_WRITTEN", f, "bank expected but not (re)written", "check the bank name / platform"))
    emit(probs, ["copy Build/<platform>/*.bank into the game's StreamingAssets (or FMOD for Unity bank path)"],
         {"project": fs, "banks": built}, {"seconds": round(time.time() - t0, 1)})


def cmd_diagnostic(a):
    fs = need_project(a.project)
    rc, out = run_cl(["-diagnostic", fs], cwd=os.path.dirname(fs))
    lines = tail(out, 200)
    probs = [P("STUDIO_DIAGNOSTIC", fs, l[:300], "open the project in Studio and fix the named object")
             for l in lines if re.search(r"\b(error|corrupt|invalid)\b", l, re.I) and "FSBank error (7)" not in l]
    emit(probs, [], {"project": fs, "log": lines[-40:]})


# ---- add-events: one JS body shared by headless (-script) and live (TCP 3663)
ADD_JS = r"""
(function(){
var job = %s;
var res = {created: [], skipped: [], errors: []};
var ws = studio.project.workspace;
function child(folder, name, cls) {
  var it = folder.items || [];
  for (var i = 0; i < it.length; i++) if (it[i].name == name && it[i].isOfType(cls)) return it[i];
  return null;
}
function ensureFolder(path) {
  var f = ws.masterEventFolder;
  if (!path) return f;
  var parts = path.split("/");
  for (var i = 0; i < parts.length; i++) {
    if (!parts[i]) continue;
    var c = child(f, parts[i], "EventFolder");
    if (!c) { c = studio.project.create("EventFolder"); c.name = parts[i]; c.folder = f; }
    f = c;
  }
  return f;
}
function ensureBank(name) {
  var b = studio.project.lookup("bank:/" + name);
  if (!b) { b = studio.project.create("Bank"); b.name = name; b.folder = ws.masterBankFolder; }
  return b;
}
for (var k = 0; k < job.events.length; k++) {
  var e = job.events[k];
  var path = "event:/" + (e.folder ? e.folder + "/" : "") + e.name;
  try {
    if (studio.project.lookup(path)) { res.skipped.push(path); continue; }
    var assets = [];
    for (var j = 0; j < e.audio.length; j++) {
      var a = studio.project.importAudioFile(e.audio[j]);
      if (!a) throw new Error("import failed: " + e.audio[j]);
      assets.push(a);
    }
    var ev = ws.addEvent(e.name, !!e.spatial);
    ev.folder = ensureFolder(e.folder);
    var tr = ev.addGroupTrack("Audio 1");
    var len = 0; for (var j = 0; j < assets.length; j++) len = Math.max(len, assets[j].length);
    var inst;
    if (assets.length == 1) { inst = tr.addSound(ev.timeline, "SingleSound", 0, len); inst.audioFile = assets[0]; }
    else {
      inst = tr.addSound(ev.timeline, "MultiSound", 0, len);
      for (var j = 0; j < assets.length; j++) {
        var s = studio.project.create("SingleSound"); s.audioFile = assets[j]; inst.relationships.sounds.add(s);
      }
    }
    if (e.loop) inst.looping = true;
    if (e.bank) ev.relationships.banks.add(ensureBank(e.bank));
    res.created.push({path: ev.getPath(), files: e.audio.length, loop: !!e.loop, spatial: !!e.spatial, bank: e.bank || null});
  } catch (err) { res.errors.push(path + ": " + err); }
}
if (job.save) studio.project.save();
res.project = studio.project.filePath;
return JSON.stringify(res);
})()
"""


def job_from_args(a):
    if a.spec:
        try:
            events = json.load(open(a.spec))
        except Exception as e:
            bad_input(f"--spec {a.spec}: {e}", "pass a JSON list of {name, folder, audio[], loop, spatial, bank}")
    else:
        if not a.audio:
            bad_input("no --audio files", "pass --audio a.wav [b.wav ...] or --spec events.json")
        if a.each:
            events = [{"name": os.path.splitext(os.path.basename(f))[0], "audio": [f]} for f in a.audio]
        else:
            events = [{"name": a.name or os.path.splitext(os.path.basename(a.audio[0]))[0], "audio": a.audio}]
        for e in events:
            e.update({"folder": a.folder or "", "loop": a.loop, "spatial": a.spatial, "bank": a.bank})
    for e in events:
        if not e.get("name") or not e.get("audio"):
            bad_input(f"event {e}: needs name and audio[]", "fix the spec")
        e["audio"] = [os.path.abspath(f) for f in e["audio"]]
        for f in e["audio"]:
            if not os.path.isfile(f):
                bad_input(f"{f}: audio file not found", "pass existing .wav/.ogg/.flac/.mp3 files")
        e.setdefault("folder", ""); e["folder"] = (e["folder"] or "").strip("/")
    return {"events": events, "save": True}


def add_verdict(res, out, project):
    probs = []
    if res is None:
        emit([P("SCRIPT_FAILED", project, "\n".join(tail(out or "")), "read the Studio output; run doctor")])
    for err in res.get("errors", []):
        probs.append(P("ADD_EVENT", err.split(":")[0], err, "check the audio file format and names"))
    for s in res.get("skipped", []):
        probs.append(P("EXISTS", s, "event already exists: left unchanged", "rename or delete it first", "INFO"))
    nxt = [f"fmod.py validate {res.get('project') or project}", f"fmod.py build {res.get('project') or project}"]
    emit(probs, nxt, res)


def cmd_add_events(a):
    fs = need_project(a.project)
    if gui_open() and not a.force:
        emit([P("STUDIO_OPEN", fs, "Studio GUI is running: a second (headless) Studio writing the same project corrupts it",
                "use `fmod.py live add-events ...` (same flags) or close Studio; --force if it has another project open")])
    job = job_from_args(a)
    js = "var __r = " + (ADD_JS % json.dumps(job)).strip() + ";\nconsole.log('@@RESULT ' + __r);\n"
    res, out = run_script(js, fs)
    if res is not None:
        res = json.loads(res) if isinstance(res, str) else res
    add_verdict(res, out, fs)


def cmd_live(a):
    if not live_listening():
        open_ = gui_open()
        emit([P("LIVE_NOT_OPEN", f"{LIVE_HOST}:{LIVE_PORT}",
                "FMOD Studio is open but its script server is not listening" if open_ else "FMOD Studio is not open",
                "ask Mitch to open the project in FMOD Studio (we never launch it); for headless work drop `live`"
                if not open_ else "Studio Preferences > Scripting: enable the script server on port 3663")])
    if a.live_cmd == "ping":
        out = live_eval("JSON.stringify({version: studio.version.productVersion + '.' + studio.version.majorVersion + '.' + studio.version.minorVersion, project: studio.project.filePath})")
        emit([], [], {"reply": out.strip()})
    if a.live_cmd == "eval":
        code = a.code if a.code else (open(a.file).read() if a.file else None)
        if not code:
            bad_input("live eval needs FILE.js or --code", "pass JS")
        out = live_eval(code, timeout=a.timeout)
        emit([], [], {"reply": out})
    if a.live_cmd == "add-events":
        job = job_from_args(a)
        job["save"] = not a.no_save
        out = live_eval((ADD_JS % json.dumps(job)).strip(), timeout=a.timeout)
        m = re.search(r"\{.*\}", out, re.S)
        try:
            res = json.loads(m.group(0)) if m else None
        except ValueError:
            res = None
        add_verdict(res, out, "live")


def write_tone(path, freq, secs, amp=0.4, rate=48000):
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * freq * i / rate)))
                               for i in range(int(rate * secs))))


def cmd_selftest(a):
    tmp = tempfile.mkdtemp(prefix="fmod_selftest_")
    me = [sys.executable, os.path.abspath(__file__)]
    probs, steps = [], {}

    def step(name, args, want=("PASS", "WARN")):
        r = subprocess.run(me + args, capture_output=True, text=True, timeout=900)
        try:
            v = json.loads(r.stdout)
        except ValueError:
            probs.append(P("SELFTEST", name, "no JSON: " + (r.stderr or r.stdout)[-300:], "fix the command"))
            return None
        steps[name] = v["result"]
        if v["result"] not in want:
            probs.append(P("SELFTEST", name, json.dumps(v["problems"])[:500], "fix the command"))
        return v

    for n, f, s in (("click", 1200, 0.15), ("whoosh", 300, 0.5), ("drone", 90, 2.0)):
        write_tone(os.path.join(tmp, n + ".wav"), f, s)
    proj = os.path.join(tmp, "Scratch", "Scratch.fspro")
    if gui_open():
        emit([P("STUDIO_OPEN", None, "Studio GUI is open; selftest runs a headless Studio and will not risk it",
                "close Studio and rerun", "WARN")])
    step("new", ["new", os.path.join(tmp, "Scratch")])
    step("add_ui", ["add-events", proj, "--audio", os.path.join(tmp, "click.wav"), os.path.join(tmp, "whoosh.wav"),
                    "--each", "--folder", "UI", "--bank", "SFX"])
    step("add_amb", ["add-events", proj, "--audio", os.path.join(tmp, "drone.wav"), "--folder", "Amb/Night",
                     "--loop", "--3d", "--bank", "Ambience"])
    v = step("info", ["info", proj])
    if v:
        ev = {e["path"]: e for e in v["outputs"].get("events", [])}
        want = {"event:/UI/click", "event:/UI/whoosh", "event:/Amb/Night/drone"}
        if set(ev) != want:
            probs.append(P("SELFTEST", "info", f"events {sorted(ev)} != {sorted(want)}", "check add-events/describe"))
        else:
            d = ev["event:/Amb/Night/drone"]
            if not (d["loop"] and d["spatial_3d"] and d["banks"] == ["Ambience"]):
                probs.append(P("SELFTEST", "info", f"drone flags wrong: {d}", "check ADD_JS loop/3D/bank"))
            if ev["event:/UI/click"]["spatial_3d"]:
                probs.append(P("SELFTEST", "info", "click should be 2D", "check addEvent spatial flag"))
    step("add_again_idempotent", ["add-events", proj, "--audio", os.path.join(tmp, "drone.wav"), "--folder", "Amb/Night"])
    v = step("validate", ["validate", proj, "--loudness"])
    v = step("build", ["build", proj])
    if v:
        got = sorted(b["bank"] for b in v["outputs"].get("banks", []))
        if got != ["Ambience", "Master", "SFX"]:
            probs.append(P("SELFTEST", "build", f"banks built {got}", "check build parsing"))
    # break it: unassigned event + missing asset must be reported
    step("add_orphan", ["add-events", proj, "--audio", os.path.join(tmp, "click.wav"), "--name", "Orphan"])
    os.remove(os.path.join(tmp, "Scratch", "Assets", "whoosh.wav"))
    v = step("validate_broken", ["validate", proj, "--strict"], want=("FAIL",))
    if v:
        codes = {p["code"] for p in v["problems"]}
        for c in ("EVENT_NO_BANK", "AUDIO_MISSING"):
            if c not in codes:
                probs.append(P("SELFTEST", "validate_broken", f"{c} not reported ({sorted(codes)})", "fix validate"))
    v = step("live", ["live", "ping"], want=("PASS", "FAIL"))
    if v and v["result"] == "FAIL" and v["problems"][0]["code"] != "LIVE_NOT_OPEN":
        probs.append(P("SELFTEST", "live", "unexpected live failure", json.dumps(v["problems"])[:300]))
    if not probs:
        shutil.rmtree(tmp, ignore_errors=True)
    emit(probs, [], {"steps": steps, "scratch": None if not probs else tmp})


def add_event_flags(p):
    p.add_argument("--audio", nargs="+")
    p.add_argument("--spec")
    p.add_argument("--folder", default="")
    p.add_argument("--bank")
    p.add_argument("--name")
    p.add_argument("--loop", action="store_true")
    p.add_argument("--3d", dest="spatial", action="store_true")
    p.add_argument("--each", action="store_true")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor"); sub.add_parser("selftest")
    sub.add_parser("new").add_argument("path")
    sub.add_parser("info").add_argument("project")
    v = sub.add_parser("validate"); v.add_argument("project")
    v.add_argument("--loudness", action="store_true"); v.add_argument("--strict", action="store_true")
    v.add_argument("--diagnostic", action="store_true")
    b = sub.add_parser("build"); b.add_argument("project")
    b.add_argument("--banks"); b.add_argument("--platforms")
    b.add_argument("--ignore-warnings", action="store_true"); b.add_argument("--export-guids", action="store_true")
    sub.add_parser("diagnostic").add_argument("project")
    ae = sub.add_parser("add-events"); ae.add_argument("project"); add_event_flags(ae)
    ae.add_argument("--force", action="store_true")
    lv = sub.add_parser("live"); ls = lv.add_subparsers(dest="live_cmd", required=True)
    ls.add_parser("ping")
    le = ls.add_parser("eval"); le.add_argument("file", nargs="?"); le.add_argument("--code")
    le.add_argument("--timeout", type=float, default=30)
    la = ls.add_parser("add-events"); add_event_flags(la)
    la.add_argument("--no-save", action="store_true"); la.add_argument("--timeout", type=float, default=120)
    try:
        a = ap.parse_args()
    except SystemExit as e:
        if e.code:
            bad_input("bad arguments", "see fmod.py -h")
        raise
    {"doctor": cmd_doctor, "new": cmd_new, "info": cmd_info, "validate": cmd_validate, "build": cmd_build,
     "diagnostic": cmd_diagnostic, "add-events": cmd_add_events, "live": cmd_live, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
