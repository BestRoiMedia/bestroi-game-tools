#!/usr/bin/env python3
"""director: a short script becomes a finished video, in five stages. AI-facing: one JSON report per command.

  director.py storyboard SCRIPT.json      script -> shot list (storyboard.json + board.png); checks the cast stays consistent
  director.py animatic   SCRIPT.json      timed still boards + temporary audio -> animatic.mp4 (judge timing before spending)
  director.py shots      SCRIPT.json [--only s03 s05] [--redo]   each shot: Wan on the desktop, or a camera move over a still
  director.py assemble   SCRIPT.json [--no-resolve]   timeline -> preview.mp4 (ffmpeg) + a DaVinci Resolve project on the desktop
  director.py check      SCRIPT.json      QA: cuts and flashes, black or frozen frames, audio, length, captions, onion, sheets
  director.py run        SCRIPT.json [--from STAGE] [--to STAGE]   the stages in order, resuming from any of them
  director.py review     SCRIPT.json SHOT --verdict ok|redo --note "..."   record your up-close look at a shot (limbs, model)
  director.py status | voiceplan | doctor | selftest

Exit 0 PASS/WARN, 1 FAIL, 2 bad input. Outputs go in the script's folder (or "out" in the script).
The tool itself makes no paid calls. `voiceplan` writes a plan for _tools/audio/eleven_voice.py, which is the
only paid step and keeps its own capped ledger. Wan, cutout and Resolve run on the desktop (one GPU job at a time).

SCRIPT.json (paths are relative to the script file):
{
  "id": "story_m5_intro", "title": "...", "fps": 24, "size": [1920, 1080],
  "cast": {"Juno": {"look": "glasses, black bun, pink cardigan, first-aid satchel", "refs": ["../../art/characters/juno_sheet.png"],
                    "voice_id": "...", "voice_name": "Jessica", "direction": "..."}},
  "style": "words added to every Wan prompt", "negative": "extra words for Wan's negative prompt",
  "audio": {"music": {"file": "...", "gain_db": -16, "duck_db": 9}, "ambience": [{"file": "...", "gain_db": -20}],
            "sfx": [{"file": "...", "shot": "s05", "offset": 0.3, "gain_db": -8}], "voice_dir": "audio/voice/runtime"},
  "beats": [{"id": "b01", "action": "what happens", "characters": ["Juno"], "speaker": "Juno", "line": "spoken words",
             "delivery": "[nervous] spoken words with ElevenLabs tags", "offscreen": false, "title": "optional caption title",
             "shot": {"framing": "wide|group|medium|close", "move": "still|push|pan|wan_i2v|wan_flf|wan_control",
                      "keyframe": "k.png", "end_keyframe": "k2.png", "control": "rough.mp4", "prompt": "motion words",
                      "seed": 1, "min_duration": 4.0, "camera": {multiplane camera moves}, "planes": [multiplane layers]}}]
}
"""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
VENV_PY = os.path.join(TOOLS, ".venv", "bin", "python")
PY = VENV_PY if os.path.exists(VENV_PY) else sys.executable
WAN = os.path.join(TOOLS, "wan", "wan.py")
ONION = os.path.join(TOOLS, "anim", "onion.py")
EARS = os.path.join(TOOLS, "ears", "ears.py")
MOTIONEYES = os.path.join(TOOLS, "motioneyes", "motioneyes.py")
LIPSYNC = os.path.join(TOOLS, "anim", "lipsync", "lipsync.py")
sys.path.insert(0, os.path.join(TOOLS, "anim", "multiplane"))
sys.path.insert(0, os.path.join(TOOLS, "keys"))
import localenv  # noqa: E402

STAGES = ["storyboard", "animatic", "shots", "assemble", "check"]
WAN_W, WAN_H, WAN_FPS, WAN_MAX = 960, 544, 16, 81
LEAD, TAIL = 0.4, 0.55         # seconds of picture before a line starts and after it ends
WPS = 2.6                       # words per second, for estimating a line before it is recorded
PC = localenv.get("WAN_HOST", "")
PC_ROOT = localenv.get("PC_ROOT", "")
RESOLVE_EXE = r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe"
RESOLVE_API = r"C:\ProgramData\Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting"
RESOLVE_LIB = r"C:\Program Files\Blackmagic Design\DaVinci Resolve\fusionscript.dll"
PC_PY = r"C:\Program Files\Python312\python.exe"
MOVES = {"still", "push", "pan", "wan_i2v", "wan_flf", "wan_control"}
NEG_BASE = ("text, captions, letters, watermark, extra limbs, extra arms, extra fingers, deformed hands, distorted face, "
            "melting, morphing, realistic, photo, 3d render, blurry, flicker, camera shake")


# ---------------------------------------------------------------- small helpers
def emit(obj, code=None):
    print(json.dumps(obj, indent=1))
    if code is None:
        code = {"PASS": 0, "WARN": 0}.get(obj.get("result"), 1)
    sys.exit(code)


def prob(level, code, where, detail, fix):
    return {"severity": level, "code": code, "where": where, "detail": detail, "fix": fix}


def verdict(problems):
    if any(p["severity"] == "FAIL" for p in problems):
        return "FAIL"
    return "WARN" if problems else "PASS"


def jload(p):
    with open(p) as f:
        return json.load(f)


def jsave(p, obj):
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, p)


def run(cmd, timeout=None, check=True, nice=True, **kw):
    if nice and os.name != "nt" and cmd[0] not in ("ssh", "scp"):
        cmd = ["nice", "-n", "15"] + list(cmd)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
    if check and r.returncode != 0:
        raise RuntimeError("%s failed (%d): %s" % (os.path.basename(str(cmd[3 if cmd[0] == "nice" else 0])), r.returncode,
                                                   (r.stderr or r.stdout)[-1500:]))
    return r


def json_out(r):
    """the last JSON object a tool printed"""
    txt = r.stdout.strip()
    i = txt.find("{")
    try:
        return json.loads(txt[i:]) if i >= 0 else {}
    except json.JSONDecodeError:
        return {"raw": txt[-800:]}


def ffprobe_duration(path):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path], nice=False)
    return float(r.stdout.strip())


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()[:16]


def fingerprint(obj, files=()):
    h = hashlib.sha256(json.dumps(obj, sort_keys=True).encode())
    for f in files:
        if f and os.path.exists(f):
            h.update(sha(f).encode())
    return h.hexdigest()[:16]


def srt_time(t):
    ms = int(round(t * 1000))
    return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


# ---------------------------------------------------------------- project
class Project:
    def __init__(self, script_path):
        self.script_path = os.path.abspath(script_path)
        self.base = os.path.dirname(self.script_path)
        self.s = jload(self.script_path)
        self.out = self.path(self.s.get("out", "."))
        self.fps = int(self.s.get("fps", 24))
        self.size = tuple(self.s.get("size", [1920, 1080]))
        self.id = self.s.get("id") or os.path.splitext(os.path.basename(script_path))[0]

    def path(self, p):
        if p is None:
            return None
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(self.base, p))

    def o(self, *parts):
        return os.path.join(self.out, *parts)

    @property
    def board(self):
        p = self.o("storyboard.json")
        if not os.path.exists(p):
            raise SystemExit(json.dumps({"result": "FAIL", "problems": [prob("FAIL", "NO_STORYBOARD", p, "storyboard not built",
                                                                                "run: director.py storyboard SCRIPT")]}))
        return jload(p)

    def voice_file(self, beat_id):
        d = self.path(self.s.get("audio", {}).get("voice_dir", "audio/voice/runtime"))
        for ext in (".mp3", ".wav", ".m4a"):
            p = os.path.join(d, beat_id + ext)
            if os.path.exists(p):
                return p
        return None


# ---------------------------------------------------------------- 1. storyboard
def default_framing(beat):
    n = len(beat.get("characters", []))
    return "wide" if n == 0 else ("group" if n >= 3 else "medium")


def default_move(framing, beat):
    sh = beat.get("shot", {})
    if sh.get("end_keyframe"):
        return "wan_flf"
    if sh.get("control"):
        return "wan_control"
    return "push" if framing == "wide" and not beat.get("characters") else "wan_i2v"


def storyboard(P):
    s = P.s
    problems = []
    cast = s.get("cast", {})
    for name, c in cast.items():
        refs = [P.path(r) for r in c.get("refs", [])]
        if not refs:
            problems.append(prob("WARN", "CAST_NO_REF", name, "no reference art for this character",
                                 "add refs: the approved model sheet keeps them on model across shots"))
        for r in refs:
            if not os.path.exists(r):
                problems.append(prob("FAIL", "CAST_REF_MISSING", name, r, "fix the path to the approved art"))
        if not c.get("look"):
            problems.append(prob("WARN", "CAST_NO_LOOK", name, "no 'look' line", "write the features that must never change"))
    shots, t = [], 0.0
    seen = set()
    for i, b in enumerate(s.get("beats", [])):
        bid = b.get("id") or "b%02d" % (i + 1)
        if bid in seen:
            problems.append(prob("FAIL", "DUPLICATE_BEAT", bid, "beat id used twice", "give each beat its own id"))
        seen.add(bid)
        sh = dict(b.get("shot", {}))
        framing = sh.get("framing") or default_framing(b)
        move = sh.get("move") or default_move(framing, b)
        sid = "s%02d" % (i + 1)
        where = "%s (%s)" % (sid, bid)
        if move not in MOVES:
            problems.append(prob("FAIL", "BAD_MOVE", where, move, "use one of " + ", ".join(sorted(MOVES))))
        chars = b.get("characters", [])
        for c in chars:
            if c not in cast:
                problems.append(prob("FAIL", "UNKNOWN_CHARACTER", where, c, "add %s to cast with refs and look" % c))
        spk = b.get("speaker")
        if spk and spk not in cast:
            problems.append(prob("FAIL", "UNKNOWN_SPEAKER", where, spk, "add the speaker to cast (voice_id)"))
        if spk and spk not in chars and not b.get("offscreen"):
            problems.append(prob("WARN", "SPEAKER_NOT_SEEN", where, "%s speaks but is not in the shot" % spk,
                                 "add them to characters or set offscreen: true"))
        kf = P.path(sh.get("keyframe"))
        ekf = P.path(sh.get("end_keyframe"))
        if not kf:
            problems.append(prob("WARN", "NO_KEYFRAME", where, "no keyframe yet; the animatic draws a text board",
                                 "make one from approved art or comfy_qwen.py, then set shot.keyframe"))
        elif not os.path.exists(kf):
            problems.append(prob("FAIL", "KEYFRAME_MISSING", where, kf, "fix the path"))
        if move == "wan_flf" and not ekf:
            problems.append(prob("FAIL", "NO_END_KEYFRAME", where, "wan_flf needs end_keyframe", "add one or use wan_i2v"))
        # duration: the recorded line if there is one, else an estimate
        line = b.get("line", "")
        vf = P.voice_file(bid)
        if vf:
            vdur, vsrc = ffprobe_duration(vf), "recorded"
        elif line:
            vdur, vsrc = len(line.split()) / WPS + 0.3, "estimate"
        else:
            vdur, vsrc = 0.0, "none"
        need = (LEAD + vdur + TAIL) if line else 0
        dur = max(float(sh.get("min_duration", 3.0)), need)
        if sh.get("duration"):
            dur = float(sh["duration"])
            if line and dur < need - 0.05:
                problems.append(prob("FAIL", "LINE_LONGER_THAN_SHOT", where, "line needs %.2f s, shot is %.2f s" % (need, dur),
                                     "remove the fixed duration or trim the line"))
        frames = int(math.ceil(dur * P.fps))
        dur = frames / P.fps
        if move.startswith("wan_"):
            clip_s = WAN_MAX / WAN_FPS
            if dur > clip_s * 1.45:
                problems.append(prob("WARN", "SHOT_LONGER_THAN_WAN", where,
                                     "%.2f s shot, one Wan clip is %.2f s; the rest holds the last frame" % (dur, clip_s),
                                     "split the beat into two shots or accept a held ending"))
        # the consistency step (ViMax's character-consistency idea, done with fixed rules): every visible character's
        # 'look' goes into the motion prompt, and their refs are recorded per shot.
        looks = ["%s: %s" % (c, cast[c]["look"]) for c in chars if c in cast and cast[c].get("look")]
        prompt = ", ".join(x for x in [sh.get("prompt", b.get("action", "")), "; ".join(looks), s.get("style", "")] if x)
        if re.search(r"\b(text|caption|subtitle|title|letters)\b", sh.get("prompt", ""), re.I):
            problems.append(prob("WARN", "TEXT_IN_PROMPT", where, "the prompt asks for text", "captions are real text, never drawn"))
        shots.append({
            "id": sid, "beat": bid, "start": round(t, 4), "duration": round(dur, 4), "frames": frames,
            "framing": framing, "move": move, "characters": chars, "speaker": spk, "offscreen": bool(b.get("offscreen")),
            "line": line, "title": b.get("title", ""), "action": b.get("action", ""),
            "voice": {"file": vf, "duration": round(vdur, 3), "source": vsrc},
            "keyframe": kf, "end_keyframe": ekf, "control": P.path(sh.get("control")),
            "refs": {c: [P.path(r) for r in cast.get(c, {}).get("refs", [])] for c in chars},
            "prompt": prompt, "negative": ", ".join(x for x in [NEG_BASE, s.get("negative", ""), sh.get("negative", "")] if x),
            "seed": int(sh.get("seed", 1)), "camera": sh.get("camera"), "planes": sh.get("planes"), "keep": sh.get("keep"),
            "onion": bool(chars) and move.startswith("wan_") and not sh.get("no_onion"),
        })
        t += dur
    board = {"tool": "director.storyboard", "id": P.id, "title": s.get("title", ""), "fps": P.fps, "size": list(P.size),
             "duration": round(t, 3), "shots": shots, "script_sha": sha(P.script_path)}
    os.makedirs(P.out, exist_ok=True)
    jsave(P.o("storyboard.json"), board)
    try:
        board_sheet(P, board, P.o("board.png"))
    except Exception as e:  # the sheet is a convenience
        problems.append(prob("WARN", "BOARD_SHEET", "board.png", str(e)[:200], "check Pillow"))
    return {"tool": "director.storyboard", "result": verdict(problems), "shots": len(shots), "duration": round(t, 2),
            "out": P.o("storyboard.json"), "board": P.o("board.png"), "problems": problems,
            "next_actions": ["read board.png", "director.py animatic " + P.script_path]}


def font(sz):
    from PIL import ImageFont
    for f in ("/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/Supplemental/Arial.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if os.path.exists(f):
            return ImageFont.truetype(f, sz)
    return ImageFont.load_default()


def text_board(shot, size, path):
    """a plain board for a shot that has no keyframe yet (animatic only)"""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", size, (24, 30, 34))
    d = ImageDraw.Draw(im)
    f = font(max(14, size[1] // 22))
    y = size[1] // 8
    for chunk in [shot["id"] + "  " + shot["framing"] + "  " + shot["move"], shot["action"],
                  ", ".join(shot["characters"])]:
        for ln in wrap(chunk, 48):
            d.text((size[0] // 12, y), ln, fill=(220, 220, 210), font=f)
            y += int(f.size * 1.4)
    im.save(path)
    return path


def wrap(s, n):
    out, cur = [], ""
    for w in (s or "").split():
        if len(cur) + len(w) + 1 > n:
            out.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    return out + ([cur] if cur else [])


def board_sheet(P, board, path):
    from PIL import Image, ImageDraw
    tw, th = 384, 216
    cols = 3
    rows = max(1, math.ceil(len(board["shots"]) / cols))
    im = Image.new("RGB", (cols * (tw + 16) + 16, rows * (th + 110) + 16), (16, 18, 20))
    d = ImageDraw.Draw(im)
    f, fs = font(15), font(12)
    for i, sh in enumerate(board["shots"]):
        x, y = 16 + (i % cols) * (tw + 16), 16 + (i // cols) * (th + 110)
        if sh["keyframe"] and os.path.exists(sh["keyframe"]):
            k = Image.open(sh["keyframe"]).convert("RGB")
            k.thumbnail((tw, th))
            im.paste(k, (x, y))
        else:
            d.rectangle((x, y, x + tw, y + th), outline=(90, 90, 90))
        d.text((x, y + th + 6), "%s  %.1fs  %s  %s" % (sh["id"], sh["duration"], sh["framing"], sh["move"]), fill=(240, 220, 160), font=f)
        txt = ("%s: %s" % (sh["speaker"], sh["line"])) if sh["line"] else sh["action"]
        for j, ln in enumerate(wrap(txt, 58)[:4]):
            d.text((x, y + th + 28 + j * 16), ln, fill=(200, 200, 200), font=fs)
    im.save(path)


# ---------------------------------------------------------------- 2. animatic
def temp_voice(P, shot, out_wav):
    """the recorded line if it exists, else macOS `say` (free), else a quiet tone of the estimated length"""
    if shot["voice"]["file"]:
        return shot["voice"]["file"], "recorded"
    if shutil.which("say") and not os.environ.get("DIRECTOR_NO_SAY"):
        aiff = out_wav[:-4] + ".aiff"
        run(["say", "-o", aiff, shot["line"]], timeout=60)
        run(["ffmpeg", "-y", "-v", "error", "-i", aiff, "-ar", "48000", "-ac", "2", out_wav], timeout=60)
        os.remove(aiff)
        return out_wav, "say"
    d = shot["voice"]["duration"] or 1.0
    run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=330:d=%.2f" % d, "-af", "volume=0.05",
         "-ar", "48000", "-ac", "2", out_wav], timeout=60)
    return out_wav, "tone"


def write_srt(entries, path):
    with open(path, "w") as f:
        for i, (a, b, txt) in enumerate(entries, 1):
            f.write("%d\n%s --> %s\n%s\n\n" % (i, srt_time(a), srt_time(b), txt))


def caption_text(shot):
    return "%s: %s" % (shot["speaker"], shot["line"]) if shot["speaker"] else shot["line"]


def animatic(P):
    board = P.board
    W, H = P.size
    d = P.o("animatic")
    os.makedirs(d, exist_ok=True)
    problems, parts, subs, audio_in = [], [], [], []
    for sh in board["shots"]:
        img = sh["keyframe"] if sh["keyframe"] and os.path.exists(sh["keyframe"]) else text_board(sh, (W, H), os.path.join(d, sh["id"] + "_board.png"))
        seg = os.path.join(d, sh["id"] + ".mp4")
        run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", img, "-t", "%.4f" % sh["duration"], "-r", str(P.fps),
             "-vf", "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,format=yuv420p" % (W, H, W, H),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", seg], timeout=300)
        parts.append(seg)
        if sh["line"]:
            wav, src = temp_voice(P, sh, os.path.join(d, sh["id"] + "_voice.wav"))
            vd = ffprobe_duration(wav)
            a = sh["start"] + LEAD
            audio_in.append((wav, a))
            subs.append((a, a + vd, caption_text(sh)))
            if a + vd > sh["start"] + sh["duration"] + 0.02:
                problems.append(prob("WARN", "LINE_RUNS_OVER", sh["id"], "%s line (%.2f s) runs past the cut" % (src, vd),
                                     "lengthen the shot (min_duration) or record the real line and rebuild the storyboard"))
        if sh["title"]:
            subs.append((sh["start"] + 0.3, sh["start"] + min(sh["duration"] - 0.2, 3.5), sh["title"]))
    subs.sort()
    srt = os.path.join(d, "animatic.srt")
    write_srt(subs, srt)
    silent = os.path.join(d, "_picture.mp4")
    concat(parts, silent)
    mix = os.path.join(d, "_audio.wav")
    mix_audio(P, board["duration"], [(w, a, 0.0) for w, a in audio_in], None, [], [], mix)
    out = P.o("animatic.mp4")
    mux(silent, mix, srt, out, board["duration"])
    return {"tool": "director.animatic", "result": verdict(problems), "out": out, "srt": srt,
            "duration": round(ffprobe_duration(out), 3), "planned": board["duration"], "problems": problems,
            "next_actions": ["watch animatic.mp4 for timing (motioneyes sheet if you cannot watch)",
                             "director.py shots " + P.script_path]}


def concat(parts, out):
    lst = out + ".txt"
    with open(lst, "w") as f:
        for p in parts:
            f.write("file '%s'\n" % p.replace("'", "'\\''"))
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out], timeout=600)
    os.remove(lst)


def mix_audio(P, total, voices, music, ambience, sfx, out):
    """voices: [(file, at_s, gain_db)]; music: {file, gain_db, duck_db}; ambience: [{file, gain_db}];
    sfx: [(file, at_s, gain_db)]. Music ducks under the voices. Ends with a short fade and a limiter."""
    cmd = ["ffmpeg", "-y", "-v", "error"]
    filt, n = [], 0
    vlabels, blabels = [], []
    for f, at, g in voices:
        cmd += ["-i", f]
        ms = int(at * 1000)
        filt.append("[%d:a]aresample=48000,aformat=channel_layouts=stereo,volume=%.2fdB,adelay=%d|%d[v%d]" % (n, g, ms, ms, n))
        vlabels.append("[v%d]" % n)
        n += 1
    for f, at, g in sfx:
        cmd += ["-i", f]
        ms = int(at * 1000)
        filt.append("[%d:a]aresample=48000,aformat=channel_layouts=stereo,volume=%.2fdB,adelay=%d|%d[x%d]" % (n, g, ms, ms, n))
        blabels.append("[x%d]" % n)
        n += 1
    for a in ambience:
        cmd += ["-stream_loop", "-1", "-i", a["file"]]
        filt.append("[%d:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:%.3f,volume=%.2fdB,afade=t=in:d=1.0[m%d]"
                    % (n, total, a.get("gain_db", -20), n))
        blabels.append("[m%d]" % n)
        n += 1
    cmd += ["-f", "lavfi", "-t", "%.3f" % total, "-i", "anullsrc=r=48000:cl=stereo"]
    filt.append("[%d:a]anull[sil]" % n)
    n += 1
    if vlabels:
        filt.append("%samix=inputs=%d:normalize=0:duration=longest[vox]" % ("".join(vlabels), len(vlabels)))
    if music:
        cmd += ["-stream_loop", "-1", "-i", music["file"]]
        filt.append("[%d:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:%.3f,volume=%.2fdB,afade=t=in:d=1.5,"
                    "afade=t=out:st=%.3f:d=2.0[mus0]" % (n, total, music.get("gain_db", -16), max(0, total - 2.0)))
        n += 1
        if vlabels:
            filt.append("[vox]asplit=2[vox][vsc]")
            ratio = max(2.0, min(20.0, 10 ** (music.get("duck_db", 9) / 20.0) * 2))
            filt.append("[mus0][vsc]sidechaincompress=threshold=0.02:ratio=%.1f:attack=40:release=450[mus]" % ratio)
        else:
            filt.append("[mus0]anull[mus]")
        blabels.append("[mus]")
    labels = (["[vox]"] if vlabels else []) + blabels + ["[sil]"]
    filt.append("%samix=inputs=%d:normalize=0:duration=longest,atrim=0:%.3f,afade=t=out:st=%.3f:d=0.6,"
                "alimiter=limit=0.89:level=false[out]" % ("".join(labels), len(labels), total, max(0, total - 0.6)))
    cmd += ["-filter_complex", ";".join(filt), "-map", "[out]", "-ar", "48000", "-ac", "2", out]
    run(cmd, timeout=600)


def mux(video, audio, srt, out, total):
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", video, "-i", audio]
    if srt and os.path.getsize(srt) > 0:
        cmd += ["-i", srt, "-map", "0:v", "-map", "1:a", "-map", "2:s", "-c:s", "mov_text", "-metadata:s:s:0", "language=eng"]
    else:
        cmd += ["-map", "0:v", "-map", "1:a"]
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", "%.4f" % total, "-movflags", "+faststart", out]
    run(cmd, timeout=600)


# ---------------------------------------------------------------- 3. shots
def plane_spec(P, sh):
    """a multiplane spec for a camera move over a still (or over the shot's own planes)"""
    W, H = P.size
    layers = sh.get("planes")
    if not layers:
        from PIL import Image
        kw, kh = Image.open(sh["keyframe"]).size
        layers = [{"id": "still", "art": sh["keyframe"], "at": [(W - kw) / 2.0, (H - kh) / 2.0], "z": 0}]
    else:
        layers = [dict(L, art=P.path(L["art"])) for L in layers]
    n = sh["frames"]
    cam = sh.get("camera") or {}
    moves = cam.get("moves")
    if moves is None:
        if sh["move"] == "push":
            moves = [{"type": "push", "start": 0, "end": n - 1, "from": 0, "to": cam.get("push", -70), "ease": "inout"}]
        elif sh["move"] == "pan":
            dx = cam.get("pan", 140)
            moves = [{"type": "pan", "start": 0, "end": n - 1, "from": [-dx, 0], "to": [dx, 0], "ease": "inout"}]
        else:
            moves = []
    return {"name": sh["id"], "canvas": [W, H], "fps": P.fps, "duration_frames": n,
            "camera": {"rest": cam.get("rest", {"x": 0, "y": 0, "z": 0}), "moves": moves}, "layers": layers}


def fade_at(keys, f, default=1.0):
    """layer opacity at frame f from [[frame, opacity], ...] (linear between keys, held outside them)"""
    if not keys:
        return default
    keys = sorted(keys)
    if f <= keys[0][0]:
        return keys[0][1]
    for (fa, a), (fb, b) in zip(keys, keys[1:]):
        if fa <= f <= fb:
            return a + (b - a) * (f - fa) / float(max(1, fb - fa))
    return keys[-1][1]


def render_planes(P, sh, frames_dir):
    """raster render of a multiplane camera move. Camera and depth maths are multiplane.py's own (Toonz model)."""
    import multiplane as mp
    from PIL import Image
    spec = plane_spec(P, sh)
    S = mp.norm_spec(spec, P.base)
    W, H = P.size
    C = (W / 2.0, H / 2.0)
    arts = {L["id"]: Image.open(L["art"]).convert("RGBA") for L in S["layers"]}
    os.makedirs(frames_dir, exist_ok=True)
    for f in range(S["duration_frames"]):
        cam = mp.cam_at(S, f)
        canvas = Image.new("RGBA", (W, H), (10, 12, 14, 255))
        for L in mp.draw_order(S):
            sc, ox, oy, _ = mp.layer_xform(L, cam, S)
            ax, ay = L["at"]
            # screen = C + (A - C) * sc + o, with A = at + art pixel  ->  art pixel = (screen - C - o)/sc + C - at
            a, c = 1.0 / sc, (-C[0] - ox) / sc + C[0] - ax
            e, ff = 1.0 / sc, (-C[1] - oy) / sc + C[1] - ay
            layer = arts[L["id"]].transform((W, H), Image.AFFINE, (a, 0, c, 0, e, ff), resample=Image.BICUBIC)
            op = fade_at(L.get("fade"), f, L.get("opacity", 1.0))
            if op < 0.999:
                layer.putalpha(layer.getchannel("A").point(lambda v, o=op: int(v * o)))
            canvas.alpha_composite(layer)
        canvas.convert("RGB").save(os.path.join(frames_dir, "%05d.png" % f))
    return S


def wan_frames(sh):
    need = int(math.ceil(sh["duration"] * WAN_FPS))
    k = max(1, min((WAN_MAX - 1) // 4, int(math.ceil((need - 1) / 4.0))))
    return 4 * k + 1


def encode_frames(frames_dir, src_fps, P, out_mp4, duration, slow_max=1.45):
    """frames -> the project size and rate. Short clips are slowed a little, then the last frame holds."""
    W, H = P.size
    n = len([f for f in os.listdir(frames_dir) if f.endswith(".png")])
    natural = n / float(src_fps)
    slow = min(slow_max, max(1.0, duration / natural))
    hold = max(0.0, duration - natural * slow)
    vf = "setpts=%.4f*PTS,scale=%d:%d:force_original_aspect_ratio=increase:flags=lanczos,crop=%d:%d,fps=%d" % (slow, W, H, W, H, P.fps)
    # always pad a little before the trim: slowing and resampling can end one frame short of the planned length, and
    # those missing frames add up along the timeline until `check` reads a planned cut as a cut inside the next shot
    vf += ",tpad=stop_mode=clone:stop_duration=%.3f" % (hold + 2.0 / P.fps)
    vf += ",trim=duration=%.4f,format=yuv420p" % duration
    run(["ffmpeg", "-y", "-v", "error", "-framerate", str(src_fps), "-i", os.path.join(frames_dir, "%05d.png"), "-vf", vf,
         "-r", str(P.fps), "-c:v", "libx264", "-preset", "medium", "-crf", "17", out_mp4], timeout=900)
    return {"natural_s": round(natural, 3), "slowed": round(slow, 3), "held_s": round(hold, 3)}


def shots(P, only=None, redo=False):
    board = P.board
    problems, done = [], []
    for sh in board["shots"]:
        if only and sh["id"] not in only:
            continue
        d = P.o("shots", sh["id"])
        meta_p = os.path.join(d, "shot.json")
        fp = shot_fingerprint(sh)
        if not redo and os.path.exists(meta_p):
            m = jload(meta_p)
            if m.get("fingerprint") == fp and os.path.exists(m.get("mp4", "")):
                done.append({"shot": sh["id"], "result": m["result"], "reused": True})
                problems += m.get("problems", [])
                continue
        wk = os.path.join(d, "wan", "key.txt")
        same_take = os.path.exists(wk) and open(wk).read() == wan_key(sh) and not redo
        if os.path.isdir(d):
            # never delete a take: the old shot folder goes to shots/_takes/<id>_<time>/ (a Wan take with the same
            # inputs is moved back and reused instead of being made again)
            arch = P.o("shots", "_takes", "%s_%s" % (sh["id"], time.strftime("%Y%m%d_%H%M%S")))
            os.makedirs(os.path.dirname(arch), exist_ok=True)
            shutil.move(d, arch)
            os.makedirs(d)
            if same_take:
                shutil.move(os.path.join(arch, "wan"), os.path.join(d, "wan"))
        else:
            os.makedirs(d)
        meta = {"shot": sh["id"], "move": sh["move"], "fingerprint": fp, "problems": [], "paid_calls": 0}
        t0 = time.time()
        try:
            if not sh["keyframe"] or not os.path.exists(sh["keyframe"]):
                raise RuntimeError("no keyframe")
            if sh["move"].startswith("wan_"):
                meta.update(make_wan_shot(P, sh, d))
            else:
                render_planes(P, sh, os.path.join(d, "frames"))
                meta["encode"] = encode_frames(os.path.join(d, "frames"), P.fps, P, os.path.join(d, "shot.mp4"), sh["duration"])
                shutil.rmtree(os.path.join(d, "frames"))
            meta["mp4"] = os.path.join(d, "shot.mp4")
            contact_sheet(meta["mp4"], os.path.join(d, "sheet.png"), sh["id"])
            meta["sheet"] = os.path.join(d, "sheet.png")
        except Exception as e:
            meta["problems"].append(prob("FAIL", "SHOT_FAILED", sh["id"], str(e)[:600],
                                         "fix the input, or set this beat's shot.move to push/still and rerun with --only"))
        meta["seconds"] = round(time.time() - t0, 1)
        meta["result"] = verdict(meta["problems"])
        jsave(meta_p, meta)
        problems += meta["problems"]
        done.append({"shot": sh["id"], "result": meta["result"], "seconds": meta["seconds"]})
    return {"tool": "director.shots", "result": verdict(problems), "shots": done, "problems": problems,
            "next_actions": ["read every shots/<id>/sheet.png up close: count limbs, check faces and props",
                             "director.py review SCRIPT SHOT --verdict ok|redo --note ...",
                             "director.py assemble " + P.script_path]}


def shot_fingerprint(sh):
    """what the finished shot depends on; optional fields that are unset do not count, so adding a new option to the
    tool never invalidates shots that were already made"""
    keys = ("move", "prompt", "negative", "seed", "frames", "camera", "planes", "keyframe", "end_keyframe", "keep")
    return fingerprint({k: sh.get(k) for k in keys if sh.get(k) is not None}, [sh["keyframe"], sh["end_keyframe"], sh["control"]])


def wan_key(sh):
    return fingerprint({k: sh[k] for k in ("move", "prompt", "negative", "seed", "frames", "keyframe", "end_keyframe", "control")},
                       [sh["keyframe"], sh["end_keyframe"], sh["control"]])


def make_wan_shot(P, sh, d):
    out = os.path.join(d, "wan")
    nfr = wan_frames(sh)
    if os.path.exists(os.path.join(out, "report.json")) and os.path.exists(os.path.join(out, "key.txt")):
        rep = jload(os.path.join(out, "report.json"))
        rep["reused_take"] = True
        return finish_wan_shot(P, sh, d, out, rep)
    common = ["--prompt", sh["prompt"], "--negative", sh["negative"], "--w", str(WAN_W), "--h", str(WAN_H),
              "--frames", str(nfr), "--seed", str(sh["seed"])]
    if sh["move"] == "wan_i2v":
        cmd = [PY, WAN, "i2v", sh["keyframe"], out] + common
    elif sh["move"] == "wan_flf":
        cmd = [PY, WAN, "flf", sh["keyframe"], sh["end_keyframe"], out] + common
    else:
        cmd = [PY, WAN, "control", sh["keyframe"], sh["control"], out] + common
    r = run(cmd, timeout=2400, check=False)
    rep = json_out(r)
    if r.returncode != 0 or rep.get("result") != "PASS":
        raise RuntimeError("wan: " + json.dumps(rep.get("problems", rep))[:500])
    with open(os.path.join(out, "key.txt"), "w") as f:
        f.write(wan_key(sh))
    return finish_wan_shot(P, sh, d, out, rep)


def finish_wan_shot(P, sh, d, out, rep):
    """encode the take (or the kept part of it: shot.keep = [first, last] Wan frame), then cutout + onion on what is used"""
    meta = {"wan": {k: rep.get(k) for k in ("frames", "size", "seed", "seconds", "prompt", "reused_take")}, "problems": []}
    src = os.path.join(out, "frames")
    if sh.get("keep"):
        a, b = sh["keep"]
        used = os.path.join(d, "used")
        os.makedirs(used)
        files = sorted(f for f in os.listdir(src) if f.endswith(".png"))[a:b + 1]
        for i, f in enumerate(files):
            shutil.copy(os.path.join(src, f), os.path.join(used, "%05d.png" % i))
        src = used
        meta["keep"] = [a, b]
    meta["encode"] = encode_frames(src, WAN_FPS, P, os.path.join(d, "shot.mp4"), sh["duration"])
    if meta["encode"]["held_s"] > 0.5:
        meta["problems"].append(prob("WARN", "LONG_HOLD", sh["id"], "last frame held %.2f s" % meta["encode"]["held_s"], "keep more frames or shorten the shot"))
    if sh["onion"]:
        cut = os.path.join(d, "cut")
        rc = run([PY, WAN, "cutout", src, cut], timeout=1800, check=False)
        crep = json_out(rc)
        if rc.returncode != 0:
            meta["problems"].append(prob("FAIL", "CUTOUT_FAILED", sh["id"], json.dumps(crep)[:300], "rerun; is ComfyUI up?"))
        else:
            ro = run([PY, ONION, "frames", cut, "--fps", str(WAN_FPS), "--out", os.path.join(d, "onion")], timeout=1800, check=False)
            orep = json_out(ro)
            meta["onion"] = {"result": orep.get("result"), "counts": orep.get("counts")}
            if orep.get("result") not in ("PASS", "WARN"):
                meta["problems"].append(prob("FAIL", "ONION_FAIL", sh["id"], json.dumps(orep.get("counts")),
                                             "read %s/onion; redo with another seed, pin with wan_flf, or use push over the keyframe" % d))
    return meta


def contact_sheet(mp4, out, label, n=8):
    from PIL import Image, ImageDraw
    dur = ffprobe_duration(mp4)
    tmp = tempfile.mkdtemp()
    try:
        tiles = []
        for i in range(n):
            t = min(dur - 0.05, (i + 0.5) * dur / n)
            p = os.path.join(tmp, "%02d.png" % i)
            run(["ffmpeg", "-y", "-v", "error", "-ss", "%.3f" % t, "-i", mp4, "-frames:v", "1", "-vf", "scale=640:-2", p], timeout=60)
            tiles.append((t, Image.open(p).convert("RGB")))
        w, h = tiles[0][1].size
        sheet = Image.new("RGB", (w * 4, (h + 22) * int(math.ceil(n / 4.0))), (12, 12, 12))
        dr = ImageDraw.Draw(sheet)
        for i, (t, im) in enumerate(tiles):
            x, y = (i % 4) * w, (i // 4) * (h + 22)
            sheet.paste(im, (x, y + 22))
            dr.text((x + 6, y + 4), "%s  %.2fs" % (label, t), fill=(240, 220, 150), font=font(14))
        sheet.save(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 4. assemble
def speech_span(wav, text="", keep=None):
    """(start, end, how) of speech inside a voice file: the lipsync.py mouth track (Rhubarb) when it works, else
    ffmpeg silencedetect. keep = where to save the mouth track (it is the timing a mouth-swap pass would use)."""
    try:
        out = keep or os.path.join(tempfile.mkdtemp(), "line.lipsync.json")
        r = run([PY, LIPSYNC, "track", wav, "--text", text, "--fps", "24", "--out", out], timeout=180, check=False)
        if os.path.exists(out):
            cues = jload(out).get("cues", [])
            talk = [c for c in cues if c.get("shape") != "rest"]
            if talk:
                return talk[0]["f"] / 24.0, (talk[-1]["f"] + talk[-1]["len"]) / 24.0, "lipsync"
    except Exception:
        pass
    r = run(["ffmpeg", "-v", "info", "-i", wav, "-af", "silencedetect=n=-38dB:d=0.12", "-f", "null", "-"], timeout=60, check=False)
    dur = ffprobe_duration(wav)
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    a = ends[0] if starts and starts[0] < 0.01 and ends else 0.0
    b = starts[-1] if starts and (not ends or starts[-1] > ends[-1]) else dur
    return a, b, "silencedetect"


def build_timeline(P, board):
    au = P.s.get("audio", {})
    tl = {"id": P.id, "fps": P.fps, "size": list(P.size), "duration": board["duration"], "video": [], "voice": [], "music": None,
          "ambience": [], "sfx": [], "captions": []}
    problems = []
    for sh in board["shots"]:
        mp4 = P.o("shots", sh["id"], "shot.mp4")
        if not os.path.exists(mp4):
            problems.append(prob("FAIL", "SHOT_NOT_MADE", sh["id"], mp4, "run director.py shots"))
        tl["video"].append({"shot": sh["id"], "file": mp4, "start": sh["start"], "duration": sh["duration"], "frames": sh["frames"]})
        if sh["line"]:
            vf = P.voice_file(sh["beat"])
            if not vf:
                problems.append(prob("WARN", "TEMP_VOICE", sh["id"], "no recorded line; preview uses no voice here",
                                     "run voiceplan + eleven_voice.py, then storyboard again"))
            else:
                at = sh["start"] + LEAD
                a, b, how = speech_span(vf, sh["line"], P.o("assemble", "mouth", sh["id"] + ".lipsync.json"))
                tl["voice"].append({"shot": sh["id"], "speaker": sh["speaker"], "file": vf, "at": round(at, 3),
                                    "duration": round(ffprobe_duration(vf), 3), "gain_db": 0.0})
                tl["captions"].append({"shot": sh["id"], "start": round(at + a, 3), "end": round(min(at + b + 0.35, sh["start"] + sh["duration"] - 0.05), 3),
                                       "text": caption_text(sh), "timing": how})
                if at + ffprobe_duration(vf) > sh["start"] + sh["duration"] + 0.02:
                    problems.append(prob("FAIL", "LINE_PAST_CUT", sh["id"], "voice runs past the cut", "run storyboard again (it reads the recorded length)"))
        if sh["title"]:
            tl["captions"].append({"shot": sh["id"], "start": round(sh["start"] + 0.4, 3),
                                   "end": round(sh["start"] + min(sh["duration"] - 0.3, 3.6), 3), "text": sh["title"], "timing": "title"})
    tl["captions"].sort(key=lambda c: c["start"])
    if au.get("music"):
        tl["music"] = dict(au["music"], file=P.path(au["music"]["file"]))
    for a in au.get("ambience", []):
        tl["ambience"].append(dict(a, file=P.path(a["file"])))
    starts = {sh["id"]: sh["start"] for sh in board["shots"]}
    for x in au.get("sfx", []):
        tl["sfx"].append(dict(x, file=P.path(x["file"]), at=round(starts.get(x.get("shot"), 0.0) + float(x.get("offset", 0)), 3)))
    for item in ([tl["music"]] if tl["music"] else []) + tl["ambience"] + tl["sfx"]:
        if not os.path.exists(item["file"]):
            problems.append(prob("FAIL", "AUDIO_MISSING", item["file"], "file not found", "fix the path in audio"))
    return tl, problems


def assemble(P, resolve=True):
    board = P.board
    os.makedirs(P.o("assemble", "mouth"), exist_ok=True)
    tl, problems = build_timeline(P, board)
    jsave(P.o("timeline.json"), tl)
    if any(p["severity"] == "FAIL" for p in problems):
        return {"tool": "director.assemble", "result": "FAIL", "problems": problems, "next_actions": []}
    d = P.o("assemble")
    os.makedirs(d, exist_ok=True)
    pic = os.path.join(d, "_picture.mp4")
    concat([v["file"] for v in tl["video"]], pic)
    faded = os.path.join(d, "_picture_fade.mp4")
    T = tl["duration"]
    run(["ffmpeg", "-y", "-v", "error", "-i", pic, "-vf", "fade=t=in:d=0.5,fade=t=out:st=%.3f:d=0.7,format=yuv420p" % max(0, T - 0.7),
         "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-r", str(P.fps), faded], timeout=900)
    mix = os.path.join(d, "mix.wav")
    mix_audio(P, T, [(v["file"], v["at"], v["gain_db"]) for v in tl["voice"]], tl["music"], tl["ambience"],
              [(x["file"], x["at"], x.get("gain_db", -8)) for x in tl["sfx"]], mix)
    srt = P.o("captions.srt")
    write_srt([(c["start"], c["end"], c["text"]) for c in tl["captions"]], srt)
    out = P.o(P.id + ".mp4")
    mux(faded, mix, srt, out, T)
    for f in (pic,):
        os.remove(f)
    rep = {"tool": "director.assemble", "out": out, "srt": srt, "timeline": P.o("timeline.json"),
           "duration": round(ffprobe_duration(out), 3), "planned": T, "problems": problems}
    if resolve:
        rr = resolve_project(P, tl, mix, srt)
        rep["resolve"] = rr
        problems += rr.get("problems", [])
    rep["result"] = verdict(problems)
    rep["next_actions"] = ["director.py check " + P.script_path]
    return rep


# ---------------------------------------------------------------- Resolve on the desktop
RESOLVE_JOB_PY = r'''
import json, os, sys, time
job = json.load(open(sys.argv[1], encoding="utf-8"))
sys.path.append(os.path.join(os.environ["RESOLVE_SCRIPT_API"], "Modules"))
import DaVinciResolveScript as dvr
r = None
for i in range(60):
    r = dvr.scriptapp("Resolve")
    if r:
        break
    time.sleep(3)
out = {"connected": bool(r), "problems": []}
def done():
    print("DIRECTOR_JSON " + json.dumps(out)); sys.stdout.flush(); sys.exit(0)
if not r:
    out["problems"].append("could not connect to Resolve"); done()
out["version"] = r.GetVersionString()
pm = r.GetProjectManager()
cur = pm.GetCurrentProject()
if cur and cur.GetName() == job["project"]:
    pm.CloseProject(cur)
if job["project"] in (pm.GetProjectListInCurrentFolder() or []):
    pm.DeleteProject(job["project"])
p = pm.CreateProject(job["project"])
if not p:
    out["problems"].append("CreateProject failed"); done()
for k, v in (("timelineFrameRate", str(job["fps"])), ("timelinePlaybackFrameRate", str(job["fps"])),
             ("timelineResolutionWidth", str(job["size"][0])), ("timelineResolutionHeight", str(job["size"][1]))):
    p.SetSetting(k, v)
mp = p.GetMediaPool()
root = mp.GetRootFolder()
files = sorted(set([c["file"] for c in job["clips"]]))
items = mp.ImportMedia(files) or []
by = {}
for it in items:
    by[os.path.normcase(it.GetClipProperty("File Path"))] = it
tl = mp.CreateEmptyTimeline(job["timeline"])
p.SetCurrentTimeline(tl)
need_audio = max([c["track"] for c in job["clips"] if c["kind"] == "audio"] + [1])
while tl.GetTrackCount("audio") < need_audio:
    tl.AddTrack("audio", "stereo")
for i, name in enumerate(job.get("audio_track_names", []), 1):
    if i <= tl.GetTrackCount("audio"):
        tl.SetTrackName("audio", i, name)
tl.SetTrackName("video", 1, "shots")
start = tl.GetStartFrame()
# subtitles first: AppendToTimeline ignores recordFrame for a subtitle file and puts it after the last clip, so it goes
# on while the timeline is still empty (it then sits at the timeline start with the SRT's own times)
subs = None
if job.get("srt"):
    try:
        if tl.GetTrackCount("subtitle") < 1:
            tl.AddTrack("subtitle")
        s_items = mp.ImportMedia([job["srt"]]) or []
        if s_items:
            subs = mp.AppendToTimeline([s_items[0]])
            first = (tl.GetItemListInTrack("subtitle", 1) or [None])[0]
            out["first_caption_frame"] = first.GetStart() - start if first else None
    except Exception as e:
        out["problems"].append("subtitles: %r" % e)
placed = 0
for c in job["clips"]:
    it = by.get(os.path.normcase(c["file"]))
    if not it:
        out["problems"].append("not imported: " + c["file"]); continue
    info = {"mediaPoolItem": it, "startFrame": 0, "endFrame": int(c["frames"]), "trackIndex": c["track"],
            "recordFrame": start + int(c["record"]), "mediaType": 1 if c["kind"] == "video" else 2}
    res = mp.AppendToTimeline([info])
    if res:
        placed += 1
    else:
        out["problems"].append("AppendToTimeline failed: " + os.path.basename(c["file"]))
counts = {}
for kind in ("video", "audio", "subtitle"):
    counts[kind] = [len(tl.GetItemListInTrack(kind, i) or []) for i in range(1, tl.GetTrackCount(kind) + 1)]
out.update({"project": p.GetName(), "timeline": tl.GetName(), "placed": placed, "wanted": len(job["clips"]),
            "track_items": counts, "timeline_frames": tl.GetEndFrame() - tl.GetStartFrame(), "subtitles_added": bool(subs)})
pm.SaveProject()
if job.get("drp"):
    out["exported_drp"] = bool(pm.ExportProject(job["project"], job["drp"], False))
done()
'''


RESOLVE_PROBE_PY = r'''
import os, sys
sys.path.append(os.path.join(os.environ["RESOLVE_SCRIPT_API"], "Modules"))
import DaVinciResolveScript as dvr
r = dvr.scriptapp("Resolve")
print("DIRECTOR_PROBE " + (r.GetVersionString() if r else "none"))
'''


def ps_encoded(script):
    import base64
    return base64.b64encode(script.encode("utf-16-le")).decode()


def ssh(cmd, timeout=120, check=True):
    return run(["ssh", "-o", "ConnectTimeout=15", "-o", "BatchMode=yes", PC, cmd], timeout=timeout, check=check)


def resolve_call(tag, script_text, args, timeout):
    """run a Python script against Resolve on the desktop, with a hard timeout. On timeout, only this tool's own
    script process is stopped (matched by its file name), never anything else."""
    if script_text is not None:
        path = "%s\\director_%s.py" % (PC_ROOT, tag)
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(script_text)
        subprocess.run(["scp", "-q", f.name, "%s:%s" % (PC, path.replace("\\", "/"))], timeout=60)
        os.remove(f.name)
        args = [path] + list(args)
    ps = ("$env:RESOLVE_SCRIPT_API='%s'; $env:RESOLVE_SCRIPT_LIB='%s'; & '%s' %s") % (
        RESOLVE_API, RESOLVE_LIB, PC_PY, " ".join("'%s'" % a for a in args))
    try:
        r = ssh("powershell -NoProfile -EncodedCommand " + ps_encoded(ps), timeout=timeout, check=False)
        return r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        name = os.path.basename(args[0].replace("\\", "/"))
        kill = ("Get-CimInstance Win32_Process -Filter \"name='python.exe'\" | Where-Object { $_.CommandLine -like '*%s*' } | "
                "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }") % name
        ssh("powershell -NoProfile -EncodedCommand " + ps_encoded(kill), timeout=60, check=False)
        return None


def resolve_running():
    r = ssh('tasklist /FI "IMAGENAME eq Resolve.exe" /NH', timeout=60, check=False)
    return "Resolve.exe" in r.stdout


def launch_resolve():
    """Resolve must start inside the logged-in desktop session, so it is launched by an Interactive scheduled task"""
    ps = ("$a = New-ScheduledTaskAction -Execute '%s'; "
          "$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive; "
          "Register-ScheduledTask -TaskName 'DirectorResolve' -Action $a -Principal $p -Force | Out-Null; "
          "Start-ScheduledTask -TaskName 'DirectorResolve'") % RESOLVE_EXE
    ssh("powershell -NoProfile -EncodedCommand " + ps_encoded(ps), timeout=90)


def resolve_project(P, tl, mix, srt):
    """copy the media to the desktop and build a real Resolve project there (shots on V1, voice / music / ambience /
    sfx on A1-A4, captions on the subtitle track), then save it and export a .drp next to the preview"""
    problems = []
    remote = "%s\\%s" % (PC_ROOT, P.id)
    stage = tempfile.mkdtemp()
    try:
        media = os.path.join(stage, P.id)
        os.makedirs(os.path.join(media, "media"))
        clips, names = [], {}

        def put(path):
            key = os.path.abspath(path)
            if key not in names:
                nm = "%02d_%s" % (len(names), os.path.basename(path))
                if os.path.basename(path) == "shot.mp4":
                    nm = "%s.mp4" % os.path.basename(os.path.dirname(path))
                shutil.copy(path, os.path.join(media, "media", nm))
                names[key] = nm
            return remote + "\\media\\" + names[key]

        fps = P.fps
        for v in tl["video"]:
            clips.append({"kind": "video", "track": 1, "file": put(v["file"]), "record": round(v["start"] * fps), "frames": v["frames"]})
        for v in tl["voice"]:
            clips.append({"kind": "audio", "track": 1, "file": put(v["file"]), "record": round(v["at"] * fps),
                          "frames": int(v["duration"] * fps)})
        if tl["music"]:
            clips.append({"kind": "audio", "track": 2, "file": put(tl["music"]["file"]), "record": 0,
                          "frames": int(min(ffprobe_duration(tl["music"]["file"]), tl["duration"]) * fps)})
        for a in tl["ambience"]:              # a looping bed: repeat it end to end, as the preview mix does
            seg, at = int(ffprobe_duration(a["file"]) * fps), 0
            total_f = int(round(tl["duration"] * fps))
            while at < total_f and seg > 0:
                clips.append({"kind": "audio", "track": 3, "file": put(a["file"]), "record": at, "frames": min(seg, total_f - at)})
                at += seg
        for x in tl["sfx"]:
            clips.append({"kind": "audio", "track": 4, "file": put(x["file"]), "record": round(x["at"] * fps),
                          "frames": max(1, int(min(ffprobe_duration(x["file"]), tl["duration"] - x["at"]) * fps))})
        shutil.copy(srt, os.path.join(media, "captions.srt"))
        shutil.copy(mix, os.path.join(media, "media", "preview_mix.wav"))
        job = {"project": P.s.get("resolve_project", P.id), "timeline": P.id + " v1", "fps": fps, "size": list(P.size),
               "clips": clips, "srt": remote + "\\captions.srt", "drp": remote + "\\" + P.id + ".drp",
               "audio_track_names": ["voice", "music", "ambience", "sfx"]}
        with open(os.path.join(media, "job.json"), "w") as f:
            json.dump(job, f, indent=1)
        with open(os.path.join(media, "resolve_build.py"), "w") as f:
            f.write(RESOLVE_JOB_PY)
        ssh('if not exist "%s" mkdir "%s"' % (PC_ROOT, PC_ROOT), timeout=60)
        # Resolve first: if it will not answer, stop before touching the media an existing project uses
        launched = False
        if not resolve_running():
            launch_resolve()
            launched = True
            for _ in range(40):
                time.sleep(3)
                if resolve_running():
                    break
            time.sleep(20)   # the project manager answers a little after the window appears
        ver = resolve_call("probe", RESOLVE_PROBE_PY, [], 90)
        if not ver or "DIRECTOR_PROBE none" in ver or "DIRECTOR_PROBE" not in ver:
            problems.append(prob("FAIL", "RESOLVE_NOT_ANSWERING", "desktop",
                                 "Resolve did not answer scripting within 90 s%s" % (" after launch" if launched else ""),
                                 "look at the desktop: Resolve stuck on its splash ('Loading Fairlight Engine') usually means an audio "
                                 "device problem; a dialog can also block it. Fix that, then run assemble again. The preview mp4 is already made."))
            return {"problems": problems, "launched_resolve": launched}
        ssh('if exist "%s" rmdir /s /q "%s"' % (remote, remote), timeout=60, check=False)
        tar = subprocess.Popen(["tar", "-cf", "-", "-C", stage, P.id], stdout=subprocess.PIPE)
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", PC, 'tar -xf - -C "%s"' % PC_ROOT], stdin=tar.stdout,
                           capture_output=True, text=True, timeout=900)
        tar.wait()
        if r.returncode != 0:
            raise RuntimeError("copy to desktop failed: " + r.stderr[-400:])
        out_txt = resolve_call("build", None, [remote + "\\resolve_build.py", remote + "\\job.json"], 420)
        m = re.search(r"DIRECTOR_JSON (\{.*\})", out_txt or "")
        res = json.loads(m.group(1)) if m else {"problems": ["no answer from Resolve within 420 s (a dialog may be open): " + (out_txt or "")[-400:]]}
        res["launched_resolve"] = launched
        res["remote_folder"] = remote
        for p in res.get("problems", []):
            problems.append(prob("WARN" if p.startswith("subtitles") else "FAIL", "RESOLVE", "Resolve", p,
                                 "look at Resolve on the desktop (a dialog may be open), then rerun assemble"))
        if res.get("placed") is not None and res["placed"] != res.get("wanted"):
            problems.append(prob("FAIL", "RESOLVE_CLIPS", "Resolve", "%s of %s clips placed" % (res["placed"], res["wanted"]),
                                 "read the problems list"))
        plan_frames = sum(v["frames"] for v in tl["video"])
        if res.get("timeline_frames") is not None and abs(res["timeline_frames"] - plan_frames) > 2:
            problems.append(prob("FAIL", "RESOLVE_LENGTH", "Resolve", "timeline %s frames, plan %s" % (res["timeline_frames"], plan_frames),
                                 "look at the timeline in Resolve; a clip or the captions landed in the wrong place"))
        if tl["captions"] and res.get("first_caption_frame") is not None:
            want = round(tl["captions"][0]["start"] * fps)
            if abs(res["first_caption_frame"] - want) > 2:
                problems.append(prob("WARN", "RESOLVE_CAPTIONS", "Resolve", "first caption at frame %s, plan %s" % (res["first_caption_frame"], want),
                                     "captions.srt can be imported by hand in Resolve"))
        if res.get("exported_drp"):
            drp_local = P.o(P.id + ".drp")
            g = subprocess.run(["scp", "-q", "%s:%s" % (PC, (remote + "\\" + P.id + ".drp").replace("\\", "/")), drp_local],
                               capture_output=True, timeout=300)
            res["drp_local"] = drp_local if g.returncode == 0 else None
        res["problems"] = problems
        return res
    except Exception as e:
        problems.append(prob("FAIL", "RESOLVE", "desktop", str(e)[:500], "check ssh, then rerun assemble"))
        return {"problems": problems}
    finally:
        shutil.rmtree(stage, ignore_errors=True)


# ---------------------------------------------------------------- 5. check
def check(P, contact=True):
    board = P.board
    tlp = P.o("timeline.json")
    out = P.o(P.id + ".mp4")
    problems = []
    if not os.path.exists(out) or not os.path.exists(tlp):
        emit({"tool": "director.check", "result": "FAIL", "problems": [prob("FAIL", "NOT_ASSEMBLED", out, "no video", "run assemble")]}, 1)
    tl = jload(tlp)
    d = P.o("check")
    os.makedirs(d, exist_ok=True)
    rep = {"tool": "director.check", "video": out}
    # length against the plan
    dur = ffprobe_duration(out)
    rep["duration"] = {"video": round(dur, 3), "planned": board["duration"]}
    if abs(dur - board["duration"]) > 1.5 / P.fps + 0.05:
        problems.append(prob("FAIL", "LENGTH", out, "%.3f s, plan %.3f s" % (dur, board["duration"]), "assemble again; a shot has the wrong length"))
    for sh in board["shots"]:
        sp = P.o("shots", sh["id"], "shot.mp4")
        if os.path.exists(sp):
            sd = ffprobe_duration(sp)
            if abs(sd - sh["duration"]) > 1.5 / P.fps:
                problems.append(prob("FAIL", "SHOT_LENGTH", sh["id"], "%.3f s, plan %.3f s" % (sd, sh["duration"]), "shots --only %s --redo" % sh["id"]))
    # cuts (PySceneDetect): every planned cut should be found, and nothing else
    planned = [sh["start"] for sh in board["shots"][1:]]
    try:
        from scenedetect import detect, ContentDetector
        scenes = detect(out, ContentDetector(threshold=27.0, min_scene_len=6))
        found = [s[0].seconds for s in scenes[1:]]
        tol = 2.5 / P.fps
        bad = [t for t in found if not any(abs(t - p) <= tol for p in planned)]
        missed = [p for p in planned if not any(abs(t - p) <= tol for t in found)]
        rep["cuts"] = {"planned": planned, "found": [round(t, 3) for t in found]}
        rep["cuts"]["unplanned"] = []
        for t in bad:
            sh = shot_at(board, t)
            spike = diff_spike(out, t)
            rep["cuts"]["unplanned"].append({"t": round(t, 3), "shot": sh, "spike": spike})
            if spike is not None and spike < 2.5:
                problems.append(prob("WARN", "FAST_MOTION", "%s at %.2f s" % (sh, t),
                                     "the detector fired on steady fast motion (frame change only %.1fx its neighbours), not a cut" % spike,
                                     "slow the camera move if it judders"))
            else:
                problems.append(prob("FAIL", "BAD_CUT", "%s at %.2f s" % (sh, t), "a cut or jump inside a shot (frame change %sx its neighbours)" % spike,
                                     "read check/%s.png; redo that shot or replace it with a camera move" % sh))
        for t in missed:
            problems.append(prob("WARN", "SOFT_CUT", "%.2f s" % t, "planned cut not detected (shots look alike)", "fine if intended"))
    except Exception as e:
        problems.append(prob("WARN", "SCENEDETECT", out, str(e)[:200], "install: uv pip install --python .venv/bin/python scenedetect"))
    # flashes (motioneyes, WCAG 2.3.1)
    r = run([PY, MOTIONEYES, "flicker", out, "--out", os.path.join(d, "motioneyes"), "--seconds", "%.1f" % (dur + 1)], timeout=900, check=False)
    me = json_out(r)
    rep["flashes"] = {"result": me.get("result"), "codes": sorted({p.get("code") for p in me.get("problems", me.get("issues", [])) if isinstance(p, dict)})}
    for p in me.get("problems", me.get("issues", [])) or []:
        if isinstance(p, dict) and p.get("code") in ("FLASH", "FLASH_SMALL"):
            problems.append(prob("FAIL" if p["code"] == "FLASH" else "WARN", p["code"], p.get("where", out), str(p.get("detail", ""))[:200],
                                 "find the shot in the flicker sheet and redo it"))
    # black and frozen frames
    r = run(["ffmpeg", "-v", "info", "-i", out, "-vf", "blackdetect=d=0.12:pix_th=0.08,freezedetect=n=0.0008:d=1.2", "-an", "-f", "null", "-"],
            timeout=900, check=False)
    blacks = [(float(a), float(b)) for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", r.stderr)]
    fz_s = [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", r.stderr)]
    fz_e = [float(x) for x in re.findall(r"freeze_end: ([\d.]+)", r.stderr)]
    rep["black"], rep["frozen"] = blacks, list(zip(fz_s, fz_e + [dur] * (len(fz_s) - len(fz_e))))
    for a, b in blacks:
        if a > 0.6 and b < dur - 0.8:
            problems.append(prob("FAIL", "BLACK", "%s %.2f-%.2f s" % (shot_at(board, a), a, b), "black frames mid-video", "redo that shot"))
    for a, b in rep["frozen"]:
        sh = next((s for s in board["shots"] if s["id"] == shot_at(board, a + 0.05)), None)
        if sh and sh["move"] == "still":
            continue
        held = P.o("shots", sh["id"], "shot.json") if sh else None
        hs = jload(held).get("encode", {}).get("held_s", 0) if held and os.path.exists(held) else 0
        lvl = "WARN" if hs and (b - a) <= hs + 0.3 else "FAIL"
        problems.append(prob(lvl, "FROZEN", "%s %.2f-%.2f s" % (sh["id"] if sh else "?", a, b),
                             "picture does not move for %.2f s%s" % (b - a, " (planned hold %.2f s)" % hs if hs else ""),
                             "shorten the shot, slow the clip, or give it a camera move"))
    # audio (ears) on the final mix and on each voice line
    wav = os.path.join(d, "final_mix.wav")
    run(["ffmpeg", "-y", "-v", "error", "-i", out, "-vn", "-ac", "2", "-ar", "48000", wav], timeout=300)
    r = run([PY, EARS, "check", wav, "--kind", "music", "--loop", "no", "--out", os.path.join(d, "ears_mix")], timeout=600, check=False)
    em = json_out(r)
    rep["audio_mix"] = summarize_ears(em)
    vfiles = [v["file"] for v in tl["voice"]]
    if vfiles:
        r = run([PY, EARS, "check"] + vfiles + ["--kind", "vo", "--loop", "no", "--out", os.path.join(d, "ears_voice")], timeout=600, check=False)
        rep["audio_voice"] = summarize_ears(json_out(r))
    for part in ("audio_mix", "audio_voice"):
        for p in (rep.get(part) or {}).get("fails", []):
            problems.append(prob("FAIL", "AUDIO_" + p, part, "ears reported " + p, "read %s/ears_* sheets" % d))
    # captions: one per line, inside its shot, not overlapping, real text track present
    caps = tl["captions"]
    for sh in board["shots"]:
        if sh["line"] and not any(c["shot"] == sh["id"] and c["text"].endswith(sh["line"]) for c in caps):
            problems.append(prob("FAIL", "CAPTION_MISSING", sh["id"], sh["line"][:60], "assemble again with the recorded line"))
    for a, b in zip(caps, caps[1:]):
        if b["start"] < a["end"] - 0.01:
            problems.append(prob("WARN", "CAPTION_OVERLAP", "%s/%s" % (a["shot"], b["shot"]), "two captions at once", "shorten the title"))
    r = run(["ffprobe", "-v", "error", "-select_streams", "s", "-show_entries", "stream=codec_name", "-of", "csv=p=0", out], check=False, nice=False)
    rep["caption_track"] = r.stdout.strip() or None
    if not rep["caption_track"] and caps:
        problems.append(prob("FAIL", "NO_CAPTION_TRACK", out, "captions are not in the file", "assemble again"))
    # onion and the up-close look, per shot
    rv = review_load(P)
    rep["shots"] = []
    for sh in board["shots"]:
        mp = P.o("shots", sh["id"], "shot.json")
        m = jload(mp) if os.path.exists(mp) else {}
        r_ = rv.get(sh["id"], {})
        stale = bool(r_) and r_.get("fingerprint") != m.get("fingerprint")
        row = {"shot": sh["id"], "move": sh["move"], "onion": (m.get("onion") or {}).get("result"),
               "review": None if stale else r_.get("verdict"), "review_stale": stale}
        if sh["onion"] and row["onion"] not in ("PASS", "WARN"):
            problems.append(prob("FAIL", "ONION", sh["id"], "character motion without an onion PASS", "shots --only %s --redo" % sh["id"]))
        if sh["characters"] and sh["move"].startswith("wan_") and row["review"] != "ok":
            problems.append(prob("FAIL" if row["review"] == "redo" else "WARN", "NOT_LOOKED_AT", sh["id"],
                                 "nobody has read this shot's frames up close" if not row["review"] else "marked redo: " + rv[sh["id"]].get("note", ""),
                                 "read shots/%s/sheet.png and frames, count limbs, then director.py review" % sh["id"]))
        if contact and os.path.exists(P.o("shots", sh["id"], "shot.mp4")):
            cs = os.path.join(d, sh["id"] + ".png")
            contact_sheet(P.o("shots", sh["id"], "shot.mp4"), cs, sh["id"])
            row["sheet"] = cs
        rep["shots"].append(row)
    if contact:
        contact_sheet(out, os.path.join(d, "whole.png"), P.id, n=12 if dur > 20 else 8)
    rep["problems"] = problems
    rep["result"] = verdict(problems)
    rep["next_actions"] = ["read check/whole.png and every check/sNN.png yourself", "fix every FAIL, then check again"]
    jsave(os.path.join(d, "check.json"), rep)
    return rep


def diff_spike(video, t, win=0.5):
    """how much the biggest frame-to-frame change near t stands out from the typical change around it.
    A real cut is a lone spike (often 5x or more); a fast pan or busy motion is a plateau (about 1x)."""
    from PIL import Image, ImageChops, ImageStat
    tmp = tempfile.mkdtemp()
    try:
        run(["ffmpeg", "-v", "error", "-ss", "%.3f" % max(0, t - win), "-i", video, "-t", "%.3f" % (2 * win), "-vf", "scale=320:-2",
             os.path.join(tmp, "%04d.png")], timeout=120)
        fs = sorted(os.listdir(tmp))
        d = [ImageStat.Stat(ImageChops.difference(Image.open(os.path.join(tmp, a)).convert("L"),
                                                  Image.open(os.path.join(tmp, b)).convert("L"))).mean[0] for a, b in zip(fs, fs[1:])]
        if len(d) < 3:
            return None
        srt = sorted(d)
        med = srt[len(srt) // 2]
        return round(max(d) / max(med, 0.5), 2)
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def summarize_ears(rep):
    codes = set()
    def walk(x):
        if isinstance(x, dict):
            c = x.get("code")
            sev = x.get("severity") or x.get("level")
            if c:
                codes.add((c, sev))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(rep)
    lufs = None
    for k in ("integrated_lufs", "lufs", "I"):
        lufs = lufs or find_key(rep, k)
    return {"result": rep.get("result"), "codes": sorted({c for c, _ in codes}),
            "fails": sorted({c for c, s in codes if s == "FAIL"}), "lufs": lufs, "true_peak": find_key(rep, "true_peak_db") or find_key(rep, "true_peak")}


def find_key(x, k):
    if isinstance(x, dict):
        if k in x and not isinstance(x[k], (dict, list)):
            return x[k]
        for v in x.values():
            r = find_key(v, k)
            if r is not None:
                return r
    elif isinstance(x, list):
        for v in x:
            r = find_key(v, k)
            if r is not None:
                return r
    return None


def shot_at(board, t):
    for sh in board["shots"]:
        if sh["start"] - 1e-6 <= t < sh["start"] + sh["duration"]:
            return sh["id"]
    return board["shots"][-1]["id"]


# ---------------------------------------------------------------- review, status, voice plan
def review_load(P):
    p = P.o("review.json")
    return jload(p) if os.path.exists(p) else {}


def review(P, shot, verdict_, note):
    rv = review_load(P)
    mp = P.o("shots", shot, "shot.json")
    if not os.path.exists(mp):
        emit({"tool": "director.review", "result": "FAIL", "problems": [prob("FAIL", "NO_SHOT", shot, "not made yet", "run shots")]}, 2)
    rv[shot] = {"verdict": verdict_, "note": note, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "fingerprint": jload(mp).get("fingerprint")}
    jsave(P.o("review.json"), rv)
    return {"tool": "director.review", "result": "PASS", "shot": shot, "verdict": verdict_, "problems": [], "next_actions": []}


def status(P):
    st = {}
    st["storyboard"] = os.path.exists(P.o("storyboard.json"))
    st["animatic"] = os.path.exists(P.o("animatic.mp4"))
    if st["storyboard"]:
        b = jload(P.o("storyboard.json"))
        made = [s["id"] for s in b["shots"] if os.path.exists(P.o("shots", s["id"], "shot.mp4"))]
        st["shots"] = "%d/%d" % (len(made), len(b["shots"]))
        st["stale_storyboard"] = b.get("script_sha") != sha(P.script_path)
    st["assemble"] = os.path.exists(P.o(P.id + ".mp4"))
    cj = P.o("check", "check.json")
    st["check"] = jload(cj)["result"] if os.path.exists(cj) else None
    return {"tool": "director.status", "result": "PASS", "status": st, "problems": [], "next_actions": []}


def voiceplan(P, out=None, max_attempts=None):
    """writes a plan for _tools/audio/eleven_voice.py (the paid step stays in that tool, with its own ledger and cap)"""
    s = P.s
    cast = s.get("cast", {})
    lines = []
    problems = []
    for i, b in enumerate(s.get("beats", [])):
        if not b.get("line"):
            continue
        c = cast.get(b.get("speaker"), {})
        if not c.get("voice_id"):
            problems.append(prob("FAIL", "NO_VOICE_ID", b.get("speaker"), "cast entry has no voice_id", "use the game's stock cast"))
            continue
        spoken = b.get("delivery") or b["line"]
        if re.sub(r"\[[^\]]*\]\s*", "", spoken).strip() != b["line"].strip():
            problems.append(prob("FAIL", "DELIVERY_CHANGES_WORDS", b.get("id"), "tags aside, delivery must equal the line",
                                 "only add [tags]; the caption and the speech must match"))
        lines.append({"id": b["id"], "speaker": b["speaker"], "text": b["line"], "voice_id": c["voice_id"], "spoken_text": spoken})
    au = s.get("audio", {})
    plan = {"format": "gw-voice-plan/1", "provider": "ElevenLabs", "model_id": au.get("voice_model", "eleven_v3"),
            "output_format": "mp3_44100_128", "max_attempts": int(max_attempts or au.get("voice_max_attempts", len(lines))),
            "ledger_root": ".", "voice_settings": au.get("voice_settings", {"stability": 0.0}),
            "cast": {k: {kk: v.get(kk) for kk in ("voice_id", "voice_name", "direction")} for k, v in cast.items() if v.get("voice_id")},
            "lines": lines}
    path = out or P.path(au.get("voice_plan", "audio/voice/plan.json"))
    if os.path.exists(path) and os.path.exists(os.path.join(os.path.dirname(path), "calls.jsonl")):
        problems.append(prob("FAIL", "PAID_HISTORY", path, "this plan already has paid calls; not overwritten", "write to a new folder"))
    else:
        jsave(path, plan)
    return {"tool": "director.voiceplan", "result": verdict(problems), "plan": path, "lines": len(lines), "problems": problems,
            "next_actions": ["eleven_voice.py generate %s --key-file <Games>/api.env   (paid, %d requests max)" % (path, plan["max_attempts"]),
                             "eleven_voice.py prepare %s --runtime %s" % (path, P.path(au.get("voice_dir", "audio/voice/runtime"))),
                             "director.py storyboard SCRIPT (re-times shots from the recorded lines)"]}


def doctor():
    problems = []
    for tool in ("ffmpeg", "ffprobe", "ssh", "tar"):
        if not shutil.which(tool):
            problems.append(prob("FAIL", "MISSING", tool, "not on PATH", "brew install " + tool))
    try:
        import scenedetect  # noqa
    except ImportError:
        problems.append(prob("WARN", "NO_SCENEDETECT", "python", "PySceneDetect missing; check skips cut detection",
                             "uv pip install --python _tools/.venv/bin/python scenedetect"))
    for p in (WAN, ONION, EARS, MOTIONEYES, LIPSYNC):
        if not os.path.exists(p):
            problems.append(prob("FAIL", "MISSING", p, "shared tool missing", "git pull _tools"))
    desk = {}
    try:
        r = ssh('if exist "%s" (echo resolve_ok) & if exist "%s" (echo python_ok)' % (RESOLVE_EXE, PC_PY), timeout=40, check=False)
        desk = {"reachable": r.returncode == 0, "resolve": "resolve_ok" in r.stdout, "python312": "python_ok" in r.stdout,
                "resolve_running": resolve_running() if r.returncode == 0 else None}
        if not desk["reachable"]:
            problems.append(prob("WARN", "DESKTOP", PC, "cannot reach the desktop", "is Tailscale up?"))
    except Exception as e:
        problems.append(prob("WARN", "DESKTOP", PC, str(e)[:200], "is Tailscale up?"))
    return {"tool": "director.doctor", "result": verdict(problems), "desktop": desk, "problems": problems, "next_actions": []}


def run_all(P, frm, to, resolve=True):
    i0, i1 = STAGES.index(frm), STAGES.index(to)
    reports = []
    for st in STAGES[i0:i1 + 1]:
        rep = {"storyboard": lambda: storyboard(P), "animatic": lambda: animatic(P), "shots": lambda: shots(P),
               "assemble": lambda: assemble(P, resolve), "check": lambda: check(P)}[st]()
        reports.append({"stage": st, "result": rep["result"], "problems": rep.get("problems", [])})
        if rep["result"] == "FAIL" and st != "check":
            return {"tool": "director.run", "result": "FAIL", "stopped_at": st, "stages": reports, "problems": rep["problems"],
                    "next_actions": ["fix the FAILs, then: director.py run SCRIPT --from " + st]}
    allp = [p for r in reports for p in r["problems"]]
    return {"tool": "director.run", "result": verdict(allp), "stages": reports, "problems": allp,
            "next_actions": ["read check/whole.png and each shot sheet"]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in STAGES + ["status", "voiceplan"]:
        s = sub.add_parser(name)
        s.add_argument("script")
        if name == "shots":
            s.add_argument("--only", nargs="*")
            s.add_argument("--redo", action="store_true")
        if name == "assemble":
            s.add_argument("--no-resolve", action="store_true")
        if name == "check":
            s.add_argument("--no-sheets", action="store_true")
        if name == "voiceplan":
            s.add_argument("--out")
            s.add_argument("--max-attempts", type=int)
    r = sub.add_parser("run")
    r.add_argument("script")
    r.add_argument("--from", dest="frm", default="storyboard", choices=STAGES)
    r.add_argument("--to", default="check", choices=STAGES)
    r.add_argument("--no-resolve", action="store_true")
    rv = sub.add_parser("review")
    rv.add_argument("script")
    rv.add_argument("shot")
    rv.add_argument("--verdict", required=True, choices=["ok", "redo"])
    rv.add_argument("--note", default="")
    sub.add_parser("doctor")
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "doctor":
        emit(doctor())
    if a.cmd == "selftest":
        import test_director
        emit(test_director.selftest())
    if not os.path.exists(a.script):
        emit({"tool": "director", "result": "FAIL", "problems": [prob("FAIL", "NO_SCRIPT", a.script, "not found", "pass SCRIPT.json")]}, 2)
    P = Project(a.script)
    if a.cmd == "storyboard":
        emit(storyboard(P))
    if a.cmd == "animatic":
        emit(animatic(P))
    if a.cmd == "shots":
        emit(shots(P, a.only, a.redo))
    if a.cmd == "assemble":
        emit(assemble(P, not a.no_resolve))
    if a.cmd == "check":
        emit(check(P, not a.no_sheets))
    if a.cmd == "run":
        emit(run_all(P, a.frm, a.to, not a.no_resolve))
    if a.cmd == "review":
        emit(review(P, a.shot, a.verdict, a.note))
    if a.cmd == "status":
        emit(status(P))
    if a.cmd == "voiceplan":
        emit(voiceplan(P, a.out, a.max_attempts))


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    main()
