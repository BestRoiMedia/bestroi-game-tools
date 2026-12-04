#!/usr/bin/env python3
"""refstudio: a 3D figure-reference studio for drawing (AI-facing; one JSON verdict on stdout, exit 0 PASS/WARN, 1 FAIL, 2 bad input).

Poses a CC0 MakeHuman body (Blender + MPFB, in an ISOLATED profile: Mitch's own Blender settings are never touched), closes
each finger joint until it really touches the prop, then renders reference passes and exact joint positions to draw from.
This is reference, not generated art: nothing here paints, and nothing from it is the finished picture.

  refstudio.py setup                      download MPFB (sha256-pinned) and install it into refstudio/vendor/
  refstudio.py doctor | selftest
  refstudio.py render JOB.json --out DIR  -> DIR/<view>.ref.png (shaded), .lines.png (contour guide), .parts.png (one colour per
                                             finger segment), joints.json, easel_ref.json, sheet.png
  refstudio.py schema                     job format and conventions

Run with ../_tools/.venv/bin/python.
"""
import argparse, hashlib, json, os, shutil, subprocess, sys, tempfile, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENDOR = HERE / "vendor"; USER = VENDOR / "blender_user"; ZIP = VENDOR / "download" / "mpfb-2.0.18.zip"
MPFB = USER / "extensions" / "user_default" / "mpfb"
BLENDER = os.environ.get("BLENDER", "/Applications/Blender.app/Contents/MacOS/Blender")
SHA = "c075b3e9b94b8e5556a5f03f4653602d02ea306de08126e8f55ed6dee28a2dad"
URL = f"https://extensions.blender.org/download/sha256:{SHA}/add-on-mpfb-v2.0.18.zip?repository=%2Fapi%2Fv1%2Fextensions%2F&blender_version_min=4.2.0"
LICENCE = "MPFB add-on: GPL-3.0-or-later, not stored in git. Base mesh, targets and core assets: CC0 (MakeHuman)."
SCHEMA = """Job JSON (metres; character faces -Y; +X = the character's LEFT; +Z up; floor z=0; camera yaw 0 = in front of her):
{"body": {"gender": 0(female)..1(male), "age", "muscle", "weight", "proportions", "height", "cupsize", "firmness" (each 0..1), "head_scale": 1.25},
 "props": {"staff": {"a": [x,y,z], "b": [x,y,z], "radius": 0.016, "color": [r,g,b]}},
 "pose": {"root": {"move": [x,y,z], "rot": [fwd,side,twist]}, "spine": [fwd,side,twist], "neck": [fwd,side,twist],
          "legs": {"L": {"ankle": [x,y,z], "knee_hint": [x,y,z], "toe_yaw": deg}, "R": {...}},
          "arms": {"L": {"wrist": [x,y,z], "elbow_hint": [x,y,z]}},
          "hands": {"L": "open|relaxed|half|fist"}, "bones": {"bone": [ex,ey,ez]}},
 "grips": [{"hand": "R", "prop": "staff", "at": 0.4 (0=a..1=b), "thumb_toward": "a|b", "back": [x,y,z] (where the back of the hand faces),
            "thumb": "wrap|along", "oblique": 12, "elbow_hint": [x,y,z]}],
 "views": [{"name": "front", "yaw": 0, "pitch": 0, "frame": "full|hands|hand.L|hand.R|foot.L|foot.R", "size": [800,1200], "lens": 85,
            "expect_facing": "front|three_quarter|side|three_quarter_back|back"}]}"""


def emit(o, code=None):
    print(json.dumps(o, indent=1))
    sys.exit(code if code is not None else (1 if o.get("result") == "FAIL" else 0))


def bad(detail, fix):
    emit({"result": "FAIL", "problems": [{"code": "BAD_INPUT", "where": "cli", "detail": detail, "fix": fix, "severity": "FAIL"}], "next_actions": [fix]}, 2)


def blender_env():
    env = dict(os.environ); env["BLENDER_USER_RESOURCES"] = str(USER); return env


def installed():
    return (MPFB / "services" / "humanservice.py").exists()


def cmd_setup(a):
    ZIP.parent.mkdir(parents=True, exist_ok=True); USER.mkdir(parents=True, exist_ok=True)
    if not ZIP.exists():
        req = urllib.request.Request(URL, headers={"User-Agent": "Blender/5.2 refstudio"})
        with urllib.request.urlopen(req, timeout=300) as r, open(ZIP, "wb") as f: shutil.copyfileobj(r, f)
    got = hashlib.sha256(ZIP.read_bytes()).hexdigest()
    if got != SHA:
        ZIP.unlink()
        emit({"result": "FAIL", "problems": [{"code": "CHECKSUM", "where": "download", "detail": got, "fix": "retry; do not bypass the pin", "severity": "FAIL"}], "next_actions": []})
    if not installed():
        subprocess.run([BLENDER, "--command", "extension", "install-file", "-r", "user_default", "-e", str(ZIP)], env=blender_env(), capture_output=True, timeout=300)
    ok = installed()
    emit({"result": "PASS" if ok else "FAIL", "problems": [] if ok else [{"code": "INSTALL", "where": "blender", "detail": "MPFB did not install", "fix": "check Blender 4.2+", "severity": "FAIL"}],
          "licence": LICENCE, "profile": str(USER), "next_actions": ["refstudio.py selftest"]})


def cmd_doctor(a):
    probs = []
    if not Path(BLENDER).exists(): probs.append({"code": "NO_BLENDER", "where": BLENDER, "detail": "Blender not found", "fix": "set BLENDER", "severity": "FAIL"})
    if not installed(): probs.append({"code": "NO_MPFB", "where": str(MPFB), "detail": "MPFB not installed", "fix": "refstudio.py setup", "severity": "FAIL"})
    ver = subprocess.run([BLENDER, "--version"], capture_output=True, text=True).stdout.splitlines()[0] if not probs or Path(BLENDER).exists() else None
    emit({"result": "FAIL" if probs else "PASS", "problems": probs, "blender": ver, "profile": str(USER), "licence": LICENCE, "next_actions": ["refstudio.py selftest"] if not probs else ["refstudio.py setup"]})


def run_blender(job_path, out):
    r = subprocess.run([BLENDER, "-b", "-P", str(HERE / "rs_blender.py"), "--", str(job_path), str(out)], env=blender_env(), capture_output=True, text=True, timeout=600)
    p = Path(out) / "blender_result.json"
    if not p.exists():
        tail = [l for l in (r.stdout + r.stderr).splitlines() if "INFO" not in l][-12:]
        return None, "\n".join(tail)
    return json.loads(p.read_text()), None


def groups_of(palette):
    """merge a finger's segments into one label so contour lines follow fingers, not phalanx colour seams"""
    import re
    out = {}
    for name, rgb in palette.items():
        m = re.match(r"(finger\d)-\d(\.[LR])", name)
        out[tuple(round(c * 255) for c in rgb)] = (m.group(1) + m.group(2)) if m else name
    return out


def make_lines(parts_png, palette, out_png):
    import numpy as np, cv2
    im = cv2.imread(str(parts_png), cv2.IMREAD_COLOR)[:, :, ::-1].astype(int)
    keys = groups_of(palette); names = sorted(set(keys.values())); idx = {n: i + 2 for i, n in enumerate(names)}
    rgb = np.array(list(keys)); lab = np.array([idx[keys[tuple(k)]] for k in rgb])
    h, w = im.shape[:2]; flat = im.reshape(-1, 3)
    uniq, inv = np.unique(flat, axis=0, return_inverse=True); inv = inv.ravel()
    d = np.abs(uniq[:, None, :] - rgb[None, :, :]).sum(2); near = d.argmin(1); md = d.min(1)
    ul = lab[near].copy(); ul[md > 12] = 1      # 1 = prop/other
    ul[(uniq >= 250).all(1)] = 0                # 0 = background
    L = ul[inv].reshape(h, w)
    e = (L[:, 1:] != L[:, :-1]); f = (L[1:, :] != L[:-1, :])
    # parts that meet on the skin (hip, knee, shoulder...) make a jagged colour seam, which is not a line an artist would draw
    seam = [("head", "torso")]
    for x in "LR":
        seam += [("torso", f"upperarm.{x}"), (f"upperarm.{x}", f"forearm.{x}"), (f"forearm.{x}", f"palm.{x}"),
                 ("torso", f"thigh.{x}"), (f"thigh.{x}", f"shin.{x}"), (f"shin.{x}", f"foot.{x}")]
    for p, q in seam:
        if p in idx and q in idx:
            a, b = idx[p], idx[q]
            e &= ~(((L[:, 1:] == a) & (L[:, :-1] == b)) | ((L[:, 1:] == b) & (L[:, :-1] == a)))
            f &= ~(((L[1:, :] == a) & (L[:-1, :] == b)) | ((L[1:, :] == b) & (L[:-1, :] == a)))
    edge = np.zeros((h, w), np.uint8); edge[:, 1:] |= e; edge[1:, :] |= f
    edge = cv2.dilate(edge, np.ones((2, 2), np.uint8))
    canvas = np.full((h, w), 255, np.uint8); canvas[edge > 0] = 0
    canvas = cv2.GaussianBlur(canvas, (0, 0), 0.6)
    cv2.imwrite(str(out_png), canvas)
    return int(edge.sum())


def pt(j, bone, end="head"): return j[bone][end]


HAND = {"wrist": ("wrist", "head"), "thumb_cmc": ("finger1-1", "head"), "thumb_mcp": ("finger1-2", "head"), "thumb_ip": ("finger1-3", "head"), "thumb_tip": ("finger1-3", "tail")}
for i, n in ((2, "index"), (3, "middle"), (4, "ring"), (5, "pinky")):
    HAND.update({f"{n}_mcp": (f"finger{i}-1", "head"), f"{n}_pip": (f"finger{i}-2", "head"), f"{n}_dip": (f"finger{i}-3", "head"), f"{n}_tip": (f"finger{i}-3", "tail")})


def easel_ref(view):
    """keylib joint names for the easel doll (near/far by real depth) + 21-point hands with occlusion, front to back"""
    j = view["joints"]
    def xy(b, e="head"): return j[b][e]["xy"]
    mid = lambda a, b: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
    near_arm = "L" if j["upperarm01.L"]["head"]["depth"] < j["upperarm01.R"]["head"]["depth"] else "R"
    near_leg = "L" if j["upperleg01.L"]["head"]["depth"] < j["upperleg01.R"]["head"]["depth"] else "R"
    out = {"pelvis": mid(xy("upperleg01.L"), xy("upperleg01.R")), "neck": xy("neck01"), "head_c": mid(xy("head"), xy("head", "tail")), "crown": xy("head", "tail")}
    for tag, side in (("n", near_arm), ("f", "R" if near_arm == "L" else "L")):
        out.update({f"sh_{tag}": xy(f"upperarm01.{side}"), f"el_{tag}": xy(f"lowerarm01.{side}"), f"wr_{tag}": xy(f"wrist.{side}"), f"hd_{tag}": xy(f"finger3-3.{side}", "tail")})
    for tag, side in (("n", near_leg), ("f", "R" if near_leg == "L" else "L")):
        out.update({f"hip_{tag}": xy(f"upperleg01.{side}"), f"kn_{tag}": xy(f"lowerleg01.{side}"), f"an_{tag}": xy(f"foot.{side}"), f"toe_{tag}": xy(f"toe3-1.{side}")})
    hands = {}
    for s in "LR":
        pts = {}; vis = {}; dep = {}
        for k, (b, e) in HAND.items():
            r = j[(b + "." + s)][e]; pts[k] = r["xy"]; vis[k] = r["visible"]; dep[k] = r["depth"]
        order = sorted(("thumb", "index", "middle", "ring", "pinky"), key=lambda f: dep[f + "_tip"])
        hands[s] = {"points": pts, "visible": vis, "tips_near_to_far": order}
    return {"doll_joints": out, "near_arm": near_arm, "near_leg": near_leg, "hands": hands, "facing": view["facing"], "size": view["size"]}


def contact_sheet(out, names):
    import numpy as np, cv2
    rows = []
    for n in names:
        tiles = [cv2.imread(str(Path(out) / f"{n}.{p}.png")) for p in ("ref", "lines", "parts")]
        h = 420; rows.append(np.hstack([cv2.resize(t, (int(t.shape[1] * h / t.shape[0]), h), interpolation=cv2.INTER_AREA) for t in tiles]))
    w = max(r.shape[1] for r in rows)
    rows = [np.hstack([r, np.full((r.shape[0], w - r.shape[1], 3), 255, np.uint8)]) for r in rows]
    cv2.imwrite(str(Path(out) / "sheet.png"), np.vstack(rows))


def render(job_path, out):
    Path(out).mkdir(parents=True, exist_ok=True)
    job = json.loads(Path(job_path).read_text())
    res, err = run_blender(job_path, out)
    if res is None:
        return {"result": "FAIL", "problems": [{"code": "BLENDER_ERROR", "where": str(job_path), "detail": err, "fix": "read the traceback; check the job with refstudio.py schema", "severity": "FAIL"}], "next_actions": ["refstudio.py doctor"]}
    probs = list(res["problems"]); erefs = {}
    for name, v in res["views"].items():
        ex = v.get("expect_facing")
        if ex and v["facing"]["label"] != ex:
            probs.append({"code": "FACING_MISMATCH", "where": name, "detail": f"expected {ex}, the hips read {v['facing']['label']} (yaw {v['facing']['yaw_deg']})", "fix": "fix the camera yaw or root rotation", "severity": "FAIL"})
        n = make_lines(Path(out) / f"{name}.parts.png", res["palette"], Path(out) / f"{name}.lines.png")
        if n < 50: probs.append({"code": "EMPTY_LINES", "where": name, "detail": "no contour lines produced", "fix": "check the framing", "severity": "FAIL"})
        erefs[name] = easel_ref(v)
    if res["views"]: contact_sheet(out, list(res["views"]))
    (Path(out) / "joints.json").write_text(json.dumps({"views": res["views"], "grips": res["grips"], "rig_fit_error_m": res["rig_fit_error_m"]}))
    (Path(out) / "easel_ref.json").write_text(json.dumps(erefs, indent=1))
    (Path(out) / "blender_result.json").unlink()
    worst = "FAIL" if any(p["severity"] == "FAIL" for p in probs) else "WARN" if probs else "PASS"
    return {"result": worst, "problems": probs, "out": str(out), "views": {k: v["facing"] for k, v in res["views"].items()}, "grips": res["grips"],
            "rig_fit_error_m": res["rig_fit_error_m"], "files": ["sheet.png", "joints.json", "easel_ref.json"],
            "next_actions": [f"Read {out}/sheet.png and zoom the hands before trusting the grip", "use <view>.ref.png as an easel `reference` layer; easel_ref.json holds doll joints and 21-point hands"]}


def cmd_render(a):
    if not Path(a.job).exists(): bad(f"no such job {a.job}", "pass a job JSON; see refstudio.py schema")
    try: json.loads(Path(a.job).read_text())
    except Exception as e: bad(f"invalid JSON: {e}", "fix the job file")
    if not installed(): bad("MPFB is not installed", "refstudio.py setup")
    emit(render(a.job, a.out))


BASE = {"body": {"gender": 0.0, "weight": 0.45},
        "props": {"staff": {"a": [-0.9, -0.33, 1.0], "b": [0.9, -0.33, 1.0], "radius": 0.016}},
        "grips": [{"hand": "R", "prop": "staff", "at": 0.40, "thumb_toward": "b", "back": [0, -0.6, 0.8]}],
        "views": [{"name": "v", "yaw": 0, "pitch": 5, "frame": "hand.R", "size": [300, 300]}]}


def cmd_selftest(a):
    import copy
    results = []
    def case(name, mutate, expect):
        j = copy.deepcopy(BASE); mutate(j)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "j.json"; p.write_text(json.dumps(j)); r = render(p, Path(d) / "o")
        results.append({"case": name, "ok": bool(expect(r)), "got": r["result"], "codes": sorted({x["code"] for x in r["problems"]}), "grips": None})
    codes = lambda r: {x["code"] for x in r["problems"]}
    case("clean_grip_closes", lambda j: None, lambda r: r["result"] != "FAIL" and all(v.get("contact") for k, v in r["grips"]["R"].items() if isinstance(v, dict)))
    case("rig_fits_this_body", lambda j: None, lambda r: r["rig_fit_error_m"] < 0.015)
    def far(j): j["props"]["staff"]["a"][1] = j["props"]["staff"]["b"][1] = -3.0
    case("planted_unreachable_staff", far, lambda r: "IK_UNREACHED" in codes(r))
    def thick(j): j["props"]["staff"]["radius"] = 0.2
    case("planted_shaft_too_thick", thick, lambda r: "GRIP_NOT_CLOSED" in codes(r))
    def flip(j): j["views"][0].update(yaw=180, expect_facing="front")
    case("planted_back_view_called_front", flip, lambda r: "FACING_MISMATCH" in codes(r))
    def wrong(j): j["pose"] = {"bones": {"nope": [0, 0, 0]}}
    case("planted_unknown_bone", wrong, lambda r: "UNKNOWN_BONE" in codes(r))
    def nohelp(j): j["body"]["_test_no_helpers"] = True
    case("planted_rig_misfit", nohelp, lambda r: "RIG_MISFIT" in codes(r))
    bad_cases = [r for r in results if not r["ok"]]
    emit({"result": "FAIL" if bad_cases else "PASS", "passed": len(results) - len(bad_cases), "total": len(results), "cases": results,
          "problems": [{"code": "SELFTEST", "where": r["case"], "detail": str(r["codes"]), "fix": "see rs_blender.py", "severity": "FAIL"} for r in bad_cases], "next_actions": []})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("setup").set_defaults(fn=cmd_setup); sp.add_parser("doctor").set_defaults(fn=cmd_doctor); sp.add_parser("selftest").set_defaults(fn=cmd_selftest)
    sp.add_parser("schema").set_defaults(fn=lambda a: emit({"result": "PASS", "schema": SCHEMA, "problems": [], "next_actions": []}))
    r = sp.add_parser("render"); r.add_argument("job"); r.add_argument("--out", required=True); r.set_defaults(fn=cmd_render)
    a = ap.parse_args(); a.fn(a)


if __name__ == "__main__":
    main()
