#!/usr/bin/env python3
"""director selftest: a tiny three-shot scene built from coloured boards and tones, no network, no desktop, no paid calls.
Runs every local stage (storyboard, animatic, shots with camera moves, assemble without Resolve, check) and a few
planted faults. `director.py selftest` prints one JSON verdict."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import director as D  # noqa: E402


def make_fixture(root):
    from PIL import Image, ImageDraw
    os.makedirs(os.path.join(root, "k"))
    for i, col in enumerate([(200, 60, 40), (40, 120, 200), (60, 170, 80)]):
        im = Image.new("RGB", (400, 240), col)
        d = ImageDraw.Draw(im)
        for x in range(0, 400, 40):            # texture so camera moves are visible to the frozen-frame check
            d.line((x, 0, x + 120, 240), fill=tuple(min(255, c + 60) for c in col), width=6)
        d.ellipse((150 + i * 20, 80, 230 + i * 20, 160), fill=(240, 230, 200))
        im.save(os.path.join(root, "k", "k%d.png" % i))
    os.makedirs(os.path.join(root, "audio", "voice", "runtime"))
    os.makedirs(os.path.join(root, "audio", "music"))
    run = lambda *a: subprocess.run(["ffmpeg", "-y", "-v", "error"] + list(a), check=True)
    # a fake "line": two tone bursts with silence around them, so speech timing has something to find
    run("-f", "lavfi", "-i", "sine=f=220:d=0.4", "-f", "lavfi", "-i", "sine=f=330:d=0.9", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
        "-filter_complex", "[2]atrim=0:0.3[a];[2]atrim=0:0.2[b];[2]atrim=0:0.3[c];[a][0][b][1][c]concat=n=5:v=0:a=1,volume=0.4",
        "-ar", "44100", os.path.join(root, "audio", "voice", "runtime", "b02.mp3"))
    run("-f", "lavfi", "-i", "sine=f=110:d=8", "-af", "volume=0.2", os.path.join(root, "audio", "music", "m.mp3"))
    script = {
        "id": "selftest_scene", "title": "selftest", "fps": 12, "size": [320, 180],
        "cast": {"Ann": {"look": "red coat", "refs": ["k/k1.png"], "voice_id": "x"}},
        "audio": {"music": {"file": "audio/music/m.mp3", "gain_db": -18}},
        "beats": [
            {"id": "b01", "action": "an empty room", "title": "TITLE", "shot": {"move": "push", "keyframe": "k/k0.png", "min_duration": 2.0}},
            {"id": "b02", "action": "Ann speaks", "characters": ["Ann"], "speaker": "Ann", "line": "Hello there friend.",
             "shot": {"move": "pan", "keyframe": "k/k1.png", "min_duration": 1.0}},
            {"id": "b03", "action": "the room again", "shot": {"move": "push", "keyframe": "k/k2.png", "min_duration": 2.0,
                                                               "camera": {"push": -120}}},
        ]}
    p = os.path.join(root, "scene.json")
    with open(p, "w") as f:
        json.dump(script, f)
    return p


def selftest():
    os.environ["DIRECTOR_NO_SAY"] = "1"
    tests = []

    def t(name, ok, detail=""):
        tests.append({"test": name, "ok": bool(ok), "detail": detail})

    t("wan_frames 4n+1 and capped", all((D.wan_frames({"duration": d}) - 1) % 4 == 0 and D.wan_frames({"duration": d}) <= 81
                                         for d in (0.5, 3.0, 5.0, 9.0)))
    root = tempfile.mkdtemp(prefix="director_selftest_")
    try:
        sp = make_fixture(root)
        P = D.Project(sp)
        sb = D.storyboard(P)
        t("storyboard PASS/WARN", sb["result"] in ("PASS", "WARN"), sb["problems"])
        b = P.board
        t("three shots, contiguous", len(b["shots"]) == 3 and abs(b["shots"][1]["start"] - b["shots"][0]["duration"]) < 1e-6)
        t("line shot fits the recorded line", b["shots"][1]["duration"] >= b["shots"][1]["voice"]["duration"] + D.LEAD)
        t("cast look reaches the prompt", "red coat" in b["shots"][1]["prompt"])
        an = D.animatic(P)
        t("animatic made, length matches plan", an["result"] in ("PASS", "WARN") and abs(an["duration"] - b["duration"]) < 0.2,
          {"got": an.get("duration"), "plan": b["duration"]})
        sh = D.shots(P)
        t("shots made", sh["result"] in ("PASS", "WARN"), sh["problems"])
        again = D.shots(P)
        t("shots resume (unchanged shots reused)", all(x.get("reused") for x in again["shots"]))
        fp_before = D.jload(P.o("shots", "s01", "shot.json"))["fingerprint"]
        b0 = D.jload(P.o("storyboard.json"))
        b0["shots"][0]["new_option_nobody_set"] = None
        t("an unset new option does not change a shot's fingerprint", D.shot_fingerprint(b0["shots"][0]) == fp_before)
        s_ = D.jload(sp)
        s_["beats"][0]["shot"]["camera"] = {"push": -90}
        D.jsave(sp, s_)
        P = D.Project(sp)
        D.storyboard(P)
        D.shots(P, only=["s01"])
        takes = os.listdir(P.o("shots", "_takes")) if os.path.isdir(P.o("shots", "_takes")) else []
        t("a remade shot archives the old take instead of deleting it", any(x.startswith("s01_") for x in takes), takes)
        D.review(P, "s02", "ok", "selftest")
        asm = D.assemble(P, resolve=False)
        t("assemble PASS", asm["result"] in ("PASS", "WARN"), asm["problems"])
        tl = D.jload(P.o("timeline.json"))
        t("caption timed to the speech inside the line", tl["captions"] and any(c["shot"] == "s02" and c["start"] > b["shots"][1]["start"] + D.LEAD + 0.1
                                                                            for c in tl["captions"]), tl["captions"])
        ck = D.check(P, contact=True)
        codes = sorted({p["code"] for p in ck["problems"]})
        t("check: planned cuts found, nothing unplanned", "BAD_CUT" not in codes and ck.get("cuts", {}).get("found"), ck.get("cuts"))
        t("check: length, captions, black, flashes clean", not ({"LENGTH", "CAPTION_MISSING", "BLACK", "FLASH", "NO_CAPTION_TRACK"} & set(codes)), codes)
        t("check: contact sheets written", os.path.exists(P.o("check", "whole.png")) and os.path.exists(P.o("check", "s01.png")))
        # planted: a fixed duration shorter than the line
        s = D.jload(sp)
        s["beats"][1]["shot"]["duration"] = 0.5
        D.jsave(sp, s)
        sb2 = D.storyboard(D.Project(sp))
        t("planted: line longer than shot FAILs", any(p["code"] == "LINE_LONGER_THAN_SHOT" for p in sb2["problems"]))
        # planted: delivery that changes the words
        s["beats"][1]["shot"].pop("duration")
        s["beats"][1]["delivery"] = "[happy] Hello there, my friend."
        D.jsave(sp, s)
        vp = D.voiceplan(D.Project(sp), out=os.path.join(root, "vp", "plan.json"))
        t("planted: delivery changing the words FAILs", any(p["code"] == "DELIVERY_CHANGES_WORDS" for p in vp["problems"]))
        # planted: unknown character
        s["beats"][2]["characters"] = ["Bob"]
        D.jsave(sp, s)
        sb3 = D.storyboard(D.Project(sp))
        t("planted: unknown character FAILs", any(p["code"] == "UNKNOWN_CHARACTER" for p in sb3["problems"]))
        # planted: an unplanned cut inside a shot is a BAD_CUT
        P2 = D.Project(sp)
        s["beats"][2]["characters"] = []
        D.jsave(sp, s)
        D.storyboard(P2)
        bad = P2.o("shots", "s03", "shot.mp4")
        half = D.jload(P2.o("storyboard.json"))["shots"][2]["duration"] / 2
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=320x180:r=12:d=%.3f" % half,
                        "-f", "lavfi", "-i", "color=c=black:s=320x180:r=12:d=%.3f" % half, "-filter_complex", "[0][1]concat=n=2:v=1[v]",
                        "-map", "[v]", "-pix_fmt", "yuv420p", bad], check=True)
        D.assemble(P2, resolve=False)
        ck2 = D.check(P2, contact=False)
        t("planted: cut inside a shot is a BAD_CUT", any(p["code"] == "BAD_CUT" for p in ck2["problems"]), ck2.get("cuts"))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    fails = [x for x in tests if not x["ok"]]
    return {"tool": "director.selftest", "result": "FAIL" if fails else "PASS", "passed": len(tests) - len(fails), "total": len(tests),
            "tests": tests, "problems": [D.prob("FAIL", "TEST", x["test"], json.dumps(x["detail"])[:300], "fix director.py") for x in fails],
            "next_actions": []}


if __name__ == "__main__":
    print(json.dumps(selftest(), indent=1))
