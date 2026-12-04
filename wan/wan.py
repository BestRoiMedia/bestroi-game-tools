#!/usr/bin/env python3
"""wan: make animation with Wan 2.2 on the desktop's ComfyUI, from this Mac. Free to run. One JSON report on stdout.

  wan.py doctor
  wan.py flf START.png END.png OUT --prompt "..." [--w 480 --h 720 --frames 81 --seed 1]     motion between two approved poses
  wan.py i2v IMAGE.png OUT --prompt "..." [--w 480 --h 720 --frames 81 --seed 1]             motion from one image
  wan.py control START.png CONTROL.mp4 OUT --prompt "..." [--w 640 --h 960 --frames 49]    Fun Control: follow a rough animation
  wan.py cutout IN_DIR OUT_DIR [--model birefnet]                                 transparent frames, on the desktop GPU
  wan.py holes CUT_DIR SRC_DIR                                                               re-clear enclosed background in frames already cut out
  wan.py selftest

OUT gets frames/NNNNN.png, clip.mp4 (16 fps, Wan's own rate) and report.json.
--frames must be 4n+1. --w and --h must be multiples of 16. Images are flattened onto their own colours and scaled to fit.
Exit 0 PASS, 1 FAIL, 2 bad input. Then: onion.py frames OUT/frames --fps 16, and framereview for Mitch.
"""
import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "keys"))
import localenv  # noqa: E402

HOST = localenv.get("WAN_HOST", "")
HIGH = "Wan2.2-I2V-A14B-HighNoise-Q5_K_M.gguf"
LOW = "Wan2.2-I2V-A14B-LowNoise-Q5_K_M.gguf"
CTRL_HIGH = "Wan2.2-Fun-A14B-Control_HighNoise-Q5_K_M.gguf"
CTRL_LOW = "Wan2.2-Fun-A14B-Control_LowNoise-Q5_K_M.gguf"
LORA_HIGH = "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors"
LORA_LOW = "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors"
VAE = "wan_2.1_vae.safetensors"
TEXT = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
NEG = "realistic, photo, 3d render, blurry, flicker, deformed hands, extra fingers, extra limbs, distorted face, text, watermark, camera shake"
FPS = 16
STEPS, SWITCH = 4, 2


def emit(obj, code):
    print(json.dumps(obj, indent=1))
    sys.exit(code)


def fail(code_name, where, detail, fix, exit_code=1, **kw):
    emit({"tool": "wan", "result": "FAIL", "problems": [{"code": code_name, "where": where, "detail": detail, "fix": fix, "severity": "FAIL"}], "next_actions": [], **kw}, exit_code)


def graph(mode, start, end, prompt, neg, w, h, frames, seed, prefix):
    """the ComfyUI job: two Wan stages, each with its 4-step speed add-on"""
    g = {
        "high": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": HIGH}},
        "low": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": LOW}},
        "lh": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["high", 0], "lora_name": LORA_HIGH, "strength_model": 1.0}},
        "ll": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["low", 0], "lora_name": LORA_LOW, "strength_model": 1.0}},
        "sh": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["lh", 0], "shift": 5.0}},
        "sl": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["ll", 0], "shift": 5.0}},
        "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": TEXT, "type": "wan", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": VAE}},
        "pos": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": prompt}},
        "neg": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": neg}},
        "a": {"class_type": "LoadImage", "inputs": {"image": start}},
    }
    common = {"positive": ["pos", 0], "negative": ["neg", 0], "vae": ["vae", 0], "width": w, "height": h, "length": frames, "batch_size": 1}
    if mode == "control":
        g["high"]["inputs"]["unet_name"], g["low"]["inputs"]["unet_name"] = CTRL_HIGH, CTRL_LOW
        g["cv"] = {"class_type": "LoadVideo", "inputs": {"file": end}}
        g["cvf"] = {"class_type": "GetVideoComponents", "inputs": {"video": ["cv", 0]}}
        g["cond"] = {"class_type": "Wan22FunControlToVideo", "inputs": dict(common, ref_image=["a", 0], control_video=["cvf", 0])}
    elif mode == "flf":
        g["b"] = {"class_type": "LoadImage", "inputs": {"image": end}}
        g["cond"] = {"class_type": "WanFirstLastFrameToVideo", "inputs": dict(common, start_image=["a", 0], end_image=["b", 0])}
    else:
        g["cond"] = {"class_type": "WanImageToVideo", "inputs": dict(common, start_image=["a", 0])}
    g["k1"] = {"class_type": "KSamplerAdvanced", "inputs": {"model": ["sh", 0], "add_noise": "enable", "noise_seed": seed, "steps": STEPS, "cfg": 1.0,
                                                           "sampler_name": "euler", "scheduler": "simple", "positive": ["cond", 0], "negative": ["cond", 1],
                                                           "latent_image": ["cond", 2], "start_at_step": 0, "end_at_step": SWITCH, "return_with_leftover_noise": "enable"}}
    g["k2"] = {"class_type": "KSamplerAdvanced", "inputs": {"model": ["sl", 0], "add_noise": "disable", "noise_seed": seed, "steps": STEPS, "cfg": 1.0,
                                                           "sampler_name": "euler", "scheduler": "simple", "positive": ["cond", 0], "negative": ["cond", 1],
                                                           "latent_image": ["k1", 0], "start_at_step": SWITCH, "end_at_step": 10000, "return_with_leftover_noise": "disable"}}
    g["dec"] = {"class_type": "VAEDecode", "inputs": {"samples": ["k2", 0], "vae": ["vae", 0]}}
    g["save"] = {"class_type": "SaveImage", "inputs": {"images": ["dec", 0], "filename_prefix": prefix}}
    return g


class Tunnel:
    def __enter__(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.p = subprocess.Popen(["ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=30",
                                   "-L", "%d:127.0.0.1:8188" % self.port, HOST], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for _ in range(100):
            if self.p.poll() is not None:
                fail("NO_TUNNEL", HOST, self.p.stderr.read().decode()[-300:], "check Tailscale and that the desktop is on")
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.5).close()
                self.base = "http://127.0.0.1:%d" % self.port
                urllib.request.urlopen(self.base + "/system_stats", timeout=10).read()
                return self
            except OSError:
                time.sleep(0.2)
        fail("NO_COMFY", HOST, "ComfyUI did not answer on the desktop", "start ComfyUI on the desktop")

    def __exit__(self, *a):
        self.p.terminate()

    def get(self, path, timeout=60):
        return urllib.request.urlopen(self.base + path, timeout=timeout).read()

    def post(self, path, obj):
        r = urllib.request.Request(self.base + path, data=json.dumps(obj).encode(), headers={"Content-Type": "application/json"})
        return urllib.request.urlopen(r, timeout=60).read()

    def upload(self, path):
        from PIL import Image
        if path.lower().endswith((".mp4", ".webm", ".mov")):
            raw = open(path, "rb").read()
            name = "wan_%s%s" % (hashlib.sha256(raw).hexdigest()[:16], os.path.splitext(path)[1].lower())
            b = uuid.uuid4().hex
            body = (("--%s\r\nContent-Disposition: form-data; name=\"image\"; filename=\"%s\"\r\nContent-Type: video/mp4\r\n\r\n" % (b, name)).encode() + raw +
                    ("\r\n--%s\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n--%s--\r\n" % (b, b)).encode())
            r = urllib.request.Request(self.base + "/upload/image", data=body, headers={"Content-Type": "multipart/form-data; boundary=" + b})
            return json.load(urllib.request.urlopen(r, timeout=120))["name"]
        with Image.open(path) as im:
            rgb = im.convert("RGBA")
            flat = Image.merge("RGB", rgb.split()[:3])     # the frame's own colours; alpha is only a mask for other tools
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as t:
            flat.save(t.name)
            raw = open(t.name, "rb").read()
        os.unlink(t.name)
        name = "wan_%s.png" % hashlib.sha256(raw).hexdigest()[:16]
        b = uuid.uuid4().hex
        body = (("--%s\r\nContent-Disposition: form-data; name=\"image\"; filename=\"%s\"\r\nContent-Type: image/png\r\n\r\n" % (b, name)).encode() + raw +
                ("\r\n--%s\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n--%s--\r\n" % (b, b)).encode())
        r = urllib.request.Request(self.base + "/upload/image", data=body, headers={"Content-Type": "multipart/form-data; boundary=" + b})
        return json.load(urllib.request.urlopen(r, timeout=120))["name"]


def run_job(a, mode):
    if a.frames % 4 != 1:
        fail("BAD_FRAMES", "--frames", "%d is not 4n+1" % a.frames, "use 49, 65 or 81", 2)
    if a.w % 16 or a.h % 16:
        fail("BAD_SIZE", "--w/--h", "%dx%d" % (a.w, a.h), "use multiples of 16", 2)
    inputs = [a.start] + ([a.end] if mode in ("flf", "control") else [])
    for p in inputs:
        if not os.path.isfile(p):
            fail("NO_IMAGE", p, "file not found", "pass an existing image", 2)
    os.makedirs(os.path.join(a.out, "frames"), exist_ok=True)
    prefix = "wan/%s" % uuid.uuid4().hex[:10]
    t0 = time.time()
    with Tunnel() as c:
        names = [c.upload(p) for p in inputs]
        c.post("/free", {"unload_models": True, "free_memory": True})
        g = graph(mode, names[0], names[1] if mode in ("flf", "control") else None, a.prompt, a.negative, a.w, a.h, a.frames, a.seed, prefix)
        try:
            pid = json.loads(c.post("/prompt", {"prompt": g, "client_id": "wan-cli"}))["prompt_id"]
        except urllib.error.HTTPError as e:
            fail("JOB_REFUSED", "ComfyUI", e.read().decode()[:1200], "fix the job")
        while True:
            time.sleep(4)
            h = json.loads(c.get("/history/" + pid)).get(pid)
            if h and h.get("status", {}).get("completed") or (h and h.get("status", {}).get("status_str") == "error"):
                break
            if time.time() - t0 > a.timeout:
                fail("TIMEOUT", "ComfyUI", "no result after %d s" % a.timeout, "raise --timeout or look at the desktop")
        if h["status"].get("status_str") == "error":
            msgs = [m for m in h["status"].get("messages", []) if m[0] == "execution_error"]
            fail("JOB_ERROR", "ComfyUI", json.dumps(msgs)[:1400], "read the error")
        imgs = h["outputs"]["save"]["images"]
        for i, im in enumerate(imgs):
            q = urllib.parse.urlencode({"filename": im["filename"], "subfolder": im["subfolder"], "type": im["type"]})
            open(os.path.join(a.out, "frames", "%05d.png" % i), "wb").write(c.get("/view?" + q))
    secs = round(time.time() - t0, 1)
    mp4 = os.path.join(a.out, "clip.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", os.path.join(a.out, "frames", "%05d.png"), "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", mp4], check=True)
    rep = {"tool": "wan." + mode, "result": "PASS", "frames": len(imgs), "size": [a.w, a.h], "seed": a.seed, "seconds": secs, "paid_calls": 0, "prompt": a.prompt, "out": a.out, "problems": [],
           "next_actions": ["python3 ../_tools/anim/onion.py frames %s/frames --fps %d" % (a.out, FPS), "python3 ../_tools/anim/framereview/review.py serve %s/frames --fps %d" % (a.out, FPS)]}
    json.dump(rep, open(os.path.join(a.out, "report.json"), "w"), indent=1)
    emit(rep, 0)


def clear_holes(rgba, min_area=24, tol=16):
    """the background model leaves enclosed gaps (between hair and shoulder, say) solid: clear flat-background regions inside the figure"""
    import numpy as np
    import cv2
    a = np.array(rgba)
    corners = np.vstack([a[:24, :24, :3].reshape(-1, 3), a[:24, -24:, :3].reshape(-1, 3), a[-24:, :24, :3].reshape(-1, 3), a[-24:, -24:, :3].reshape(-1, 3)])
    bg = np.median(corners, axis=0)
    near = np.abs(a[..., :3].astype(np.int32) - bg).max(axis=2) < tol
    n, lab, stats, _ = cv2.connectedComponentsWithStats(near.astype(np.uint8), connectivity=4)
    keep = np.isin(lab, [j for j in range(1, n) if stats[j, cv2.CC_STAT_AREA] >= min_area])
    # grow by a pixel to take the soft rim, but only over colours still close to the background
    rim = (cv2.dilate(keep.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0) & (np.abs(a[..., :3].astype(np.int32) - bg).max(axis=2) < tol * 2)
    alpha = a[..., 3].astype(np.float32)
    alpha[keep | rim] = 0
    a[..., 3] = cv2.GaussianBlur(alpha, (0, 0), 0.5).astype(np.uint8)
    a[..., 3] = np.minimum(a[..., 3], np.array(rgba)[..., 3])
    return a


def cutout(a):
    from PIL import Image
    import io
    names = sorted(f for f in os.listdir(a.indir) if f.lower().endswith(".png"))
    if not names:
        fail("NO_FRAMES", a.indir, "no png frames", "pass a folder of frames", 2)
    os.makedirs(a.outdir, exist_ok=True)
    model = {"toonout": "birefnet_finetuned_toonout.pth", "birefnet": "birefnet.safetensors"}[a.model]
    t0 = time.time()
    with Tunnel() as c:
        for n in names:
            up = c.upload(os.path.join(a.indir, n))
            g = {"i": {"class_type": "LoadImage", "inputs": {"image": up}},
                 "m": {"class_type": "LoadBackgroundRemovalModel", "inputs": {"bg_removal_name": model}},
                 "r": {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["m", 0], "image": ["i", 0]}},
                 "v": {"class_type": "MaskToImage", "inputs": {"mask": ["r", 0]}},
                 "save": {"class_type": "SaveImage", "inputs": {"images": ["v", 0], "filename_prefix": "wan/cut_" + uuid.uuid4().hex[:8]}}}
            try:
                pid = json.loads(c.post("/prompt", {"prompt": g, "client_id": "wan-cli"}))["prompt_id"]
            except urllib.error.HTTPError as e:
                fail("JOB_REFUSED", "ComfyUI", e.read().decode()[:1200], "fix the job")
            while True:
                time.sleep(0.4)
                h = json.loads(c.get("/history/" + pid)).get(pid)
                if h and (h.get("status", {}).get("completed") or h.get("status", {}).get("status_str") == "error"):
                    break
                if time.time() - t0 > a.timeout:
                    fail("TIMEOUT", "ComfyUI", "cutout timed out", "raise --timeout")
            if h["status"].get("status_str") == "error":
                fail("JOB_ERROR", n, json.dumps([m for m in h["status"]["messages"] if m[0] == "execution_error"])[:1400], "read the error")
            im = h["outputs"]["save"]["images"][0]
            q = urllib.parse.urlencode({"filename": im["filename"], "subfolder": im["subfolder"], "type": im["type"]})
            mask = Image.open(io.BytesIO(c.get("/view?" + q))).convert("L")
            src = Image.open(os.path.join(a.indir, n)).convert("RGB")
            if mask.size != src.size:
                mask = mask.resize(src.size, Image.LANCZOS)
            corners = [mask.getpixel(p) for p in ((2, 2), (src.width - 3, 2), (2, src.height - 3), (src.width - 3, src.height - 3))]
            if sum(corners) / 4 > 127:
                mask = mask.point(lambda v: 255 - v)      # the node reports background, not subject
            src.putalpha(mask)
            Image.fromarray(clear_holes(src)).save(os.path.join(a.outdir, n))
    emit({"tool": "wan.cutout", "result": "PASS", "frames": len(names), "model": a.model, "seconds": round(time.time() - t0, 1), "out": a.outdir, "problems": [], "next_actions": []}, 0)


def doctor():
    with Tunnel() as c:
        need = {"UnetLoaderGGUF": [HIGH, LOW], "LoraLoaderModelOnly": [LORA_HIGH, LORA_LOW], "VAELoader": [VAE], "CLIPLoader": [TEXT]}
        field = {"UnetLoaderGGUF": "unet_name", "LoraLoaderModelOnly": "lora_name", "VAELoader": "vae_name", "CLIPLoader": "clip_name"}
        problems = []
        for node, files in need.items():
            have = json.loads(c.get("/object_info/" + node))[node]["input"]["required"][field[node]][0]
            for f in files:
                if f not in have:
                    problems.append({"code": "MODEL_MISSING", "where": node, "detail": f, "fix": "install it on the desktop", "severity": "FAIL"})
        q = json.loads(c.get("/queue"))
        emit({"tool": "wan.doctor", "result": "FAIL" if problems else "PASS", "busy": len(q["queue_running"]) + len(q["queue_pending"]), "problems": problems, "next_actions": []}, 1 if problems else 0)


def selftest():
    g = graph("flf", "a.png", "b.png", "p", "n", 480, 720, 81, 7, "x")
    i = graph("i2v", "a.png", None, "p", "n", 480, 720, 81, 7, "x")
    checks = [("first-last uses both images", g["cond"]["inputs"]["end_image"] == ["b", 0] and g["cond"]["class_type"] == "WanFirstLastFrameToVideo"),
              ("single image has no end frame", "end_image" not in i["cond"]["inputs"] and "b" not in i),
              ("stage one starts the noise and hands over", g["k1"]["inputs"]["add_noise"] == "enable" and g["k1"]["inputs"]["return_with_leftover_noise"] == "enable"),
              ("stage two finishes without new noise", g["k2"]["inputs"]["add_noise"] == "disable" and g["k2"]["inputs"]["latent_image"] == ["k1", 0]),
              ("stages meet at the same step", g["k1"]["inputs"]["end_at_step"] == g["k2"]["inputs"]["start_at_step"]),
              ("control uses the Fun Control models and video", graph("control", "a.png", "c.mp4", "p", "n", 480, 720, 49, 7, "x")["high"]["inputs"]["unet_name"] == CTRL_HIGH and graph("control", "a.png", "c.mp4", "p", "n", 480, 720, 49, 7, "x")["cond"]["inputs"]["control_video"] == ["cvf", 0]),
              ("every link points at a real node", all(v[0] in g for n in g.values() for v in n["inputs"].values() if isinstance(v, list)))]
    bad = [n for n, ok in checks if not ok]
    emit({"tool": "wan.selftest", "result": "FAIL" if bad else "PASS", "passed": len(checks) - len(bad), "total": len(checks), "problems": [{"code": "SELFTEST", "where": n, "detail": "failed", "fix": "see wan.py", "severity": "FAIL"} for n in bad], "next_actions": []}, 1 if bad else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor")
    sub.add_parser("selftest")
    for name in ("flf", "i2v", "control"):
        s = sub.add_parser(name)
        s.add_argument("start")
        if name in ("flf", "control"):
            s.add_argument("end")
        s.add_argument("out")
        s.add_argument("--prompt", required=True)
        s.add_argument("--negative", default=NEG)
        s.add_argument("--w", type=int, default=480)
        s.add_argument("--h", type=int, default=720)
        s.add_argument("--frames", type=int, default=81)
        s.add_argument("--seed", type=int, default=1)
        s.add_argument("--timeout", type=int, default=1800)
    cu = sub.add_parser("cutout")
    cu.add_argument("indir")
    cu.add_argument("outdir")
    cu.add_argument("--model", choices=["birefnet", "toonout"], default="birefnet")
    cu.add_argument("--timeout", type=int, default=1800)
    ho = sub.add_parser("holes")
    ho.add_argument("cutdir")
    ho.add_argument("srcdir")
    a = ap.parse_args()
    if a.cmd == "holes":
        from PIL import Image
        import numpy as np
        names = sorted(f for f in os.listdir(a.cutdir) if f.lower().endswith(".png"))
        for n in names:
            src = Image.open(os.path.join(a.srcdir, n)).convert("RGB")
            cut = Image.open(os.path.join(a.cutdir, n)).convert("RGBA")
            src.putalpha(cut.split()[3])
            Image.fromarray(clear_holes(src)).save(os.path.join(a.cutdir, n))
        emit({"tool": "wan.holes", "result": "PASS", "frames": len(names), "problems": [], "next_actions": []}, 0)
    elif a.cmd == "cutout":
        cutout(a)
    elif a.cmd == "doctor":
        doctor()
    elif a.cmd == "selftest":
        selftest()
    else:
        run_job(a, a.cmd)


if __name__ == "__main__":
    main()
