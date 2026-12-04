#!/usr/bin/env python3
"""Shared Tripo REST API v3 client (stdlib only). AI-facing: progress on stderr, ONE JSON object on stdout.
Docs: https://developers.tripo3d.ai/en/docs        Mitch has ~15,000 Tripo credits: spend deliberately.

    python3 ../_tools/models3d/tripo.py balance
    python3 ../_tools/models3d/tripo.py image3d IMAGE.png --out DIR --label NAME [--face-limit 12000]
            [--quality detailed|standard] [--geometry detailed|standard] [--smart-low-poly] [--no-texture] [--dry-run]
    python3 ../_tools/models3d/tripo.py multiview3d --views VIEWS.json | --front F.png [--left L.png --back B.png --right R.png]
            --out DIR --label NAME [--face-limit N] [--generate-parts] [--delight on|off] [--dry-run]
            (VIEWS.json = refsheet split output: its "tripo_inputs" {front,left,back,right} are used)
    python3 ../_tools/models3d/tripo.py text3d "prompt" --out DIR --label NAME [--face-limit N] [--negative "..."] [--dry-run]
    python3 ../_tools/models3d/tripo.py texture --task TASK_ID --prompt "..." --out DIR --label NAME [--dry-run]
    python3 ../_tools/models3d/tripo.py rig-check --task TASK_ID --out DIR --label NAME          # can it be rigged?
    python3 ../_tools/models3d/tripo.py rig --task TASK_ID --rig-type biped --spec mixamo --out DIR --label NAME
    python3 ../_tools/models3d/tripo.py animate --task RIG_TASK --preset walk --preset run --out DIR --label NAME [--in-place]
    python3 ../_tools/models3d/tripo.py get TASK_ID [--out DIR]
    image3d / multiview3d / text3d take --model P2-20260801 (game-ready native quads, 100+ credits) and --quad.
    rig takes --spec unreal (UE mannequin bone names) and --format fbx.
    python3 ../_tools/models3d/tripo.py selftest                                                 # offline, mocked HTTP

Key: TRIPO_API_KEY from env (`source ../_tools/keys/load_keys.sh`), else read privately from Games/api.env. Never printed.
Spending guardrails:
  * every finished task appends its reported credits_consumed to the credit log ($MODELS_COSTS or ./art/models/COSTS.md);
  * OUT/dispatch.json is written BEFORE a paid create and gets the task id after; a rerun with the same OUT resumes
    that task (no new spend); a record without an id (lost answer) is refused instead of re-sent;
  * paid creates are sent ONCE (no automatic retry); polling/downloads/uploads do retry;
  * --dry-run prints the request body (image = file name) without a key, an upload or a request;
  * exit 3 = out of credits (stop, do not retry). Exit 1 FAIL, 2 bad input.
Each run writes OUT/task.json, OUT/model.glb (+ other outputs) and OUT/render.png.
"""
import argparse, json, mimetypes, os, sys, time, uuid, urllib.error, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import costlog
from costlog import emit, log

BASE = "https://openapi.tripo3d.ai/v3"
MODEL = "v3.1-20260211"
TEX_V35 = "v3.5-20260815"      # texture model; the API default stays v3.0-20250812 until 2026-11-16, so it is always sent
RIG_MODEL = "v3.0-20260909"
P2 = "P2-20260801"             # game-ready low poly with native quads (100 credits base vs 10-20 for H3.1)
MODELS = (MODEL, P2, "P1-20260311", "v3.0-20250812", "v2.5-20250123")
P_DROP = ("geometry_quality", "smart_low_poly", "generate_parts", "texture_alignment")   # not accepted by P-series models
BIPED_PRESETS = ("idle", "walk", "run", "dive", "climb", "jump", "slash", "shoot", "hurt", "fall", "turn")   # rig v3.0


def model_rules(b, a):
    """Apply --model / --quad to a generation body: P-series drops the H-only fields; quad is P2 or H3.1 (FBX out)."""
    b["model"] = a.model
    if a.model.startswith("P"):
        for k in P_DROP: b.pop(k, None)
    if a.quad:
        if a.model not in (P2, MODEL):
            emit("FAIL", [{"code": "BAD_INPUT", "where": "--quad", "detail": f"quad needs {P2} or {MODEL}", "fix": "change --model"}], code=2)
        b["quad"] = True
    return b
DONE = ("success", "failed", "cancelled", "banned", "expired")


class OutOfCredits(Exception):
    pass


def _key():
    k = os.environ.get("TRIPO_API_KEY")
    if not k:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "keys"))
        import keyenv
        keyenv.load(["TRIPO_API_KEY"])
        k = os.environ.get("TRIPO_API_KEY")
    if not k:
        emit("FAIL", [{"code": "KEY_MISSING", "where": "TRIPO_API_KEY", "detail": "not in env or Games/api.env",
                       "fix": "source ../_tools/keys/load_keys.sh"}], code=2)
    if k.startswith("tcli_"):
        emit("FAIL", [{"code": "WRONG_KEY", "where": "TRIPO_API_KEY", "detail": "this is a Tripo client id (tcli_...), not a secret key (tsk_...)",
                       "fix": "create a secret key at platform.tripo3d.ai -> API Keys and put it in api.env (Mitch)"}], code=2)
    return k


def _send(req, tries=4):
    for i in range(tries):
        try:
            with costlog._urlopen(req, timeout=180) as r:
                d = json.load(r)
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")[:600]
            low = msg.lower()
            if e.code == 402 or (e.code == 403 and "credit" in low) or "insufficient" in low or "balance" in low:
                raise OutOfCredits(f"Tripo {e.code}: {msg}")
            if e.code in (429, 500, 502, 503, 504) and i < tries - 1:
                time.sleep(10 * (i + 1)); continue
            raise RuntimeError(f"Tripo {req.get_method()} {req.full_url} -> {e.code}: {msg}")
        except (urllib.error.URLError, TimeoutError):
            if i < tries - 1:
                time.sleep(10 * (i + 1)); continue
            raise
        if d.get("code", 0) != 0:
            m = json.dumps(d)[:600]
            if "credit" in m.lower() or "balance" in m.lower():
                raise OutOfCredits(m)
            raise RuntimeError("Tripo error: " + m)
        return d.get("data", d)


def api(method, path, body=None, tries=4):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Authorization": "Bearer " + _key(), "Content-Type": "application/json"})
    return _send(req, tries)


def upload(path):
    b = uuid.uuid4().hex
    ct = mimetypes.guess_type(path)[0] or "image/png"
    with open(path, "rb") as f:
        raw = f.read()
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{os.path.basename(path)}\"\r\n"
            f"Content-Type: {ct}\r\n\r\n").encode() + raw + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(BASE + "/files", data=body, method="POST",
                                 headers={"Authorization": "Bearer " + _key(), "Content-Type": "multipart/form-data; boundary=" + b})
    return _send(req)["file_token"]


def balance():
    return api("GET", "/account/balance")


def get(tid):
    return api("GET", f"/tasks/{tid}")


def wait(tid, poll=8, timeout=3600):
    t0 = time.time()
    while True:
        t = get(tid)
        st = t.get("status")
        if st in DONE:
            return t
        log(f"  tripo {tid[:8]} {st} {t.get('progress', 0)}%")
        if time.time() - t0 > timeout:
            raise TimeoutError(f"Tripo task {tid} still {st}; rerun with the same --out to resume (no new spend)")
        time.sleep(poll)


def download(t, out):
    os.makedirs(out, exist_ok=True)
    costlog.write_json(os.path.join(out, "task.json"), t)
    for k, u in (t.get("output") or {}).items():
        if isinstance(u, str) and u.startswith("http"):
            ext = os.path.splitext(u.split("?")[0])[1] or ".bin"
            name = {"model_url": "model", "rendered_image_url": "render"}.get(k, k.replace("_url", ""))
            costlog.dl(u, os.path.join(out, name + ext))
    if not os.path.exists(os.path.join(out, "model.glb")):
        for f in os.listdir(out):
            if f.endswith(".glb"):
                os.replace(os.path.join(out, f), os.path.join(out, "model.glb")); break
    return out


def run(path, make_body, out, label, dry=False, preview=None, poll=8):
    """make_body() is only called when a paid request is really sent (so uploads don't happen on resume/dry-run)."""
    if dry:
        emit("PASS", next_actions=["rerun without --dry-run to send ONE paid Tripo task"], dry_run=True,
             endpoint=BASE + path, body=preview, paid_calls=0)
    try:
        tid = costlog.prior_dispatch(out, "tripo")
    except costlog.AmbiguousDispatch as e:
        emit("FAIL", [{"code": "AMBIGUOUS_DISPATCH", "where": out, "detail": str(e), "fix": "do not resend blindly"}], paid_calls=0)
    resumed = bool(tid)
    if not tid:
        body = make_body()
        os.makedirs(out, exist_ok=True)
        costlog.record_dispatch(out, "tripo", path, label, costlog.summarize(body))
        tid = api("POST", path, body, tries=1)["task_id"]
        costlog.record_dispatch(out, "tripo", path, label, costlog.summarize(body), task_id=tid)
        with open(os.path.join(out, "task_id.txt"), "w") as f:
            f.write(tid + "\n")
    log(f"tripo {path} task {tid} ({label}){' resumed' if resumed else ''}")
    t = wait(tid, poll=poll)
    rec = json.load(open(os.path.join(out, "dispatch.json")))
    if not rec.get("cost_logged"):
        costlog.log_cost("tripo", t.get("type", path), tid, label, t.get("credits_consumed", "?"), t.get("status"))
        rec["cost_logged"] = True; costlog.write_json(os.path.join(out, "dispatch.json"), rec)
    if t["status"] != "success":
        emit("FAIL", [{"code": "TASK_" + t["status"].upper(), "where": tid, "detail": str(t.get("error_message"))[:300],
                       "fix": "change the input/prompt; the credits for this task are already logged"}],
             task_id=tid, credits=t.get("credits_consumed"), paid_calls=0 if resumed else 1)
    if path.endswith("rig-check"):
        costlog.write_json(os.path.join(out, "task.json"), t)
    else:
        download(t, out)
    return t, resumed


def finish(t, out, resumed):
    emit("PASS", next_actions=[f"inspect {out}/render.png and the GLB (e.g. ../_tools/refsheet/render_views.py)"],
         task_id=t.get("task_id"), status=t.get("status"), credits=t.get("credits_consumed"), out=out,
         output=t.get("output") if not (t.get("output") or {}).get("model_url") else None,
         paid_calls=0 if resumed else 1, credit_log=costlog.costs_path())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("balance"); sp.add_parser("selftest")
    def common(p):
        p.add_argument("--out", required=True); p.add_argument("--label", required=True)
        p.add_argument("--dry-run", action="store_true")
    def texopts(p):      # Texture V3.5 (2026-11): sent explicitly, never left to the API default (which changes on 2026-11-16).
        p.add_argument("--texture-version", default=TEX_V35, help="v3.5-20260815 (default) | v3.0-20250812 | v2.5-20250123")
        p.add_argument("--delight", choices=("on", "off"), default="off",
                       help="v3.5 only: on = lighting and shadow removed from the base colour; off (default here) = the picture's shading kept")
    def modelopts(p):    # 2026-11: P2 = native quad, game-ready low poly (face limit 48-50,000; 48-25,000 with --quad)
        p.add_argument("--model", default=MODEL, choices=MODELS, help=f"{MODEL} (default, highest detail) | {P2} (game-ready quads)")
        p.add_argument("--quad", action="store_true", help="quad mesh (P2, or H3.1 which then returns FBX); +5 credits")
    p = sp.add_parser("image3d"); p.add_argument("image"); common(p); p.add_argument("--face-limit", type=int); modelopts(p)
    p.add_argument("--quality", default="detailed"); p.add_argument("--geometry", default="detailed")
    p.add_argument("--smart-low-poly", action="store_true"); p.add_argument("--no-texture", action="store_true"); texopts(p)
    p = sp.add_parser("multiview3d"); common(p); modelopts(p); p.add_argument("--views", help="refsheet views.json (uses tripo_inputs)")
    for slot in ("front", "left", "back", "right"): p.add_argument("--" + slot)
    p.add_argument("--face-limit", type=int); p.add_argument("--quality", default="detailed"); p.add_argument("--geometry", default="detailed")
    p.add_argument("--generate-parts", action="store_true", help="segmented parts; forces texture and PBR off (Tripo rule)")
    p.add_argument("--smart-low-poly", action="store_true"); texopts(p)
    p = sp.add_parser("text3d"); p.add_argument("prompt"); common(p); p.add_argument("--face-limit", type=int)
    p.add_argument("--negative"); texopts(p); modelopts(p)
    p = sp.add_parser("texture"); p.add_argument("--task"); p.add_argument("--file", help="a model file (glb/fbx/obj) to upload instead of --task")
    p.add_argument("--prompt"); p.add_argument("--image", help="one reference picture for the texture"); common(p)
    p.add_argument("--quality", default="detailed"); texopts(p)
    p = sp.add_parser("rig-check"); p.add_argument("--task", required=True); common(p)
    p = sp.add_parser("rig"); p.add_argument("--task", required=True); common(p)
    p.add_argument("--rig-type", default="biped", help="biped | quadruped | hexapod | octopod | avian | serpentine | aquatic | others")
    p.add_argument("--spec", default="mixamo", choices=("tripo", "mixamo", "actorcore", "unity", "unreal", "vrm"),
                   help="biped bone naming; unreal = UE mannequin names (retargets onto Manny without a chain map)")
    p.add_argument("--rig-model", default=RIG_MODEL); p.add_argument("--format", default="glb", choices=("glb", "fbx"))
    p = sp.add_parser("animate", help="preset motions on a rigged model (10 credits each, up to 5 per call)")
    p.add_argument("--task", required=True, help="the rig task (or a later task on the rigged model)"); common(p)
    p.add_argument("--preset", action="append", required=True,
                   help="repeatable; biped (rig v3.0): " + " ".join(BIPED_PRESETS) + "; or a full id such as preset:quadruped:walk")
    p.add_argument("--format", default="fbx", choices=("glb", "fbx")); p.add_argument("--in-place", action="store_true")
    p.add_argument("--no-geometry", action="store_true", help="skeleton + motion only")
    p = sp.add_parser("get"); p.add_argument("task"); p.add_argument("--out")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        sys.exit(2 if e.code else 0)
    if a.cmd == "selftest":
        return selftest()
    try:
        if a.cmd == "balance":
            emit("PASS", balance=balance(), paid_calls=0)
        if a.cmd == "get":
            t = get(a.task)
            if a.out and t.get("status") == "success":
                download(t, a.out)
            emit("PASS", **{k: t.get(k) for k in ("task_id", "status", "progress", "credits_consumed")}, paid_calls=0)
        if a.cmd == "image3d":
            if not os.path.exists(a.image):
                emit("FAIL", [{"code": "BAD_INPUT", "where": a.image, "detail": "image not found", "fix": "fix the path"}], code=2)
            def body(token=None):
                b = {"input": token, "model": MODEL, "texture": not a.no_texture, "pbr": not a.no_texture,
                     "texture_quality": a.quality, "geometry_quality": a.geometry, "texture_alignment": "original_image"}
                if not a.no_texture:
                    b["texture_version"] = a.texture_version
                    if a.texture_version == TEX_V35: b["delight"] = a.delight == "on"
                if a.face_limit: b["face_limit"] = a.face_limit
                if a.smart_low_poly: b["smart_low_poly"] = True
                return model_rules(b, a)
            t, r = run("/generation/image-to-model", lambda: body(upload(a.image)), a.out, a.label, a.dry_run,
                       body(f"<file_token of {os.path.basename(a.image)}>"))
        elif a.cmd == "multiview3d":
            slots = {}
            if a.views:
                vj = json.load(open(a.views)); base = os.path.dirname(os.path.abspath(a.views))
                for k, v in (vj.get("tripo_inputs") or {}).items():
                    slots[k] = v if os.path.exists(v) else os.path.join(base, os.path.basename(v))
            for k in ("front", "left", "back", "right"):
                if getattr(a, k): slots[k] = getattr(a, k)
            if "front" not in slots or len(slots) < 2:
                emit("FAIL", [{"code": "BAD_INPUT", "where": "views", "detail": "need front + at least one more view", "fix": "give --views or --front/--left/..."}], code=2)
            for k, v in slots.items():
                if not os.path.exists(v):
                    emit("FAIL", [{"code": "BAD_INPUT", "where": v, "detail": f"{k} view not found", "fix": "fix the path"}], code=2)
            order = [k for k in ("front", "left", "back", "right") if k in slots]
            def mbody(tokens):
                b = {"inputs": [{k: tokens[k]} for k in order], "model": MODEL}
                if a.generate_parts:
                    b.update({"texture": False, "pbr": False, "generate_parts": True, "geometry_quality": a.geometry})
                else:
                    b.update({"texture": True, "pbr": True, "texture_quality": a.quality, "geometry_quality": a.geometry,
                              "texture_alignment": "original_image", "texture_version": a.texture_version})
                    if a.texture_version == TEX_V35: b["delight"] = a.delight == "on"
                    if a.smart_low_poly: b["smart_low_poly"] = True
                if a.face_limit: b["face_limit"] = a.face_limit
                return model_rules(b, a)
            t, r = run("/generation/multiview-to-model", lambda: mbody({k: upload(slots[k]) for k in order}), a.out, a.label,
                       a.dry_run, mbody({k: f"<file_token of {os.path.basename(slots[k])}>" for k in order}))
        elif a.cmd == "text3d":
            b = {"prompt": a.prompt, "model": MODEL, "texture": True, "pbr": True, "texture_quality": "detailed",
                 "geometry_quality": "detailed", "texture_version": a.texture_version}
            if a.texture_version == TEX_V35: b["delight"] = a.delight == "on"
            if a.face_limit: b["face_limit"] = a.face_limit
            if a.negative: b["negative_prompt"] = a.negative
            model_rules(b, a)
            t, r = run("/generation/text-to-model", lambda: b, a.out, a.label, a.dry_run, b)
        elif a.cmd == "texture":
            # input: a task id, or (--file) a model file uploaded first. Guidance: --prompt text, or --image (one reference picture),
            # or neither when --task is a Tripo generation (it then reuses that task's own picture).
            def tbody(inp, img=None):
                b = {"input": inp, "pbr": True, "texture_quality": a.quality, "model": a.texture_version}
                if a.texture_version == TEX_V35: b["delight"] = a.delight == "on"
                if a.image: b["texture_prompt"] = {"image": {"type": os.path.splitext(a.image)[1].lstrip(".").lower() or "png", "file_token": img}}
                elif a.prompt: b["texture_prompt"] = {"text": a.prompt}
                return b
            if not a.task and not a.file:
                emit("FAIL", [{"code": "BAD_INPUT", "where": "texture", "detail": "need --task or --file", "fix": "give one"}], code=2)
            t, r = run("/models/texture", lambda: tbody(upload(a.file) if a.file else a.task, upload(a.image) if a.image else None),
                       a.out, a.label, a.dry_run, tbody("<file_token of %s>" % os.path.basename(a.file) if a.file else a.task, "<file_token>"))
        elif a.cmd == "rig-check":
            b = {"input": a.task}
            t, r = run("/animations/rig-check", lambda: b, a.out, a.label, a.dry_run, b)
        elif a.cmd == "rig":
            b = {"input": a.task, "model": a.rig_model, "rig_type": a.rig_type, "out_format": a.format}
            if a.rig_type == "biped": b["spec"] = a.spec      # spec applies to bipeds only
            t, r = run("/animations/rig", lambda: b, a.out, a.label, a.dry_run, b)
        elif a.cmd == "animate":
            if len(a.preset) > 5:
                emit("FAIL", [{"code": "BAD_INPUT", "where": "--preset", "detail": "Tripo takes at most 5 per call", "fix": "split into several runs"}], code=2)
            ids = [x if x.startswith("preset:") else "preset:" + x for x in a.preset]
            b = {"input": a.task, "out_format": a.format, "export_with_geometry": not a.no_geometry, "animate_in_place": a.in_place}
            b.update({"animation": ids[0]} if len(ids) == 1 else {"animations": ids})
            t, r = run("/animations/retarget", lambda: b, a.out, a.label, a.dry_run, b)
        finish(t, a.out, r)
    except OutOfCredits as e:
        emit("FAIL", [{"code": "OUT_OF_CREDITS", "where": "tripo", "detail": str(e)[:300], "fix": "stop; tell Mitch"}], code=3)
    except (RuntimeError, TimeoutError, urllib.error.URLError) as e:
        emit("FAIL", [{"code": "API_ERROR", "where": "tripo", "detail": str(e)[:400],
                       "fix": "rerun with the same --out: a recorded task resumes without new spend"}])


# ---------------------------------------------------------------- selftest (offline, mocked HTTP)
def selftest():
    import io, tempfile, contextlib
    d = tempfile.mkdtemp()
    os.environ["MODELS_COSTS"] = os.path.join(d, "COSTS.md")
    had_key = os.environ.get("TRIPO_API_KEY")
    os.environ["TRIPO_API_KEY"] = "tsk_test"
    sent = []

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake(req, timeout=0):
        url = req.full_url if hasattr(req, "full_url") else req
        sent.append((getattr(req, "get_method", lambda: "GET")(), url))
        if url.endswith("/files"):
            return R(json.dumps({"code": 0, "data": {"file_token": "ft1"}}).encode())
        if url.endswith("/generation/image-to-model"):
            return R(json.dumps({"code": 0, "data": {"task_id": "t-123"}}).encode())
        if "/tasks/" in url:
            return R(json.dumps({"code": 0, "data": {"task_id": "t-123", "status": "success", "type": "image_to_model",
                                                     "credits_consumed": 30, "output": {"model_url": "https://x/m.glb"}}}).encode())
        if url.startswith("https://x/"):
            return R(b"glb")
        raise AssertionError(url)

    real = costlog._urlopen; costlog._urlopen = fake
    img = os.path.join(d, "ref.png"); open(img, "wb").write(b"\x89PNG")
    out = os.path.join(d, "m1")

    def call(argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            try:
                main(argv)
            except SystemExit as e:
                return e.code, json.loads(buf.getvalue() or "{}")
        return 0, json.loads(buf.getvalue() or "{}")
    checks = {}
    try:
        c, j = call(["image3d", img, "--out", out, "--label", "t", "--dry-run"])
        checks["dry_run_sends_nothing"] = c == 0 and not sent and j["body"]["input"].startswith("<file_token")
        c, j = call(["image3d", img, "--out", out, "--label", "t"])
        posts = [s for s in sent if s[0] == "POST" and s[1].endswith("image-to-model")]
        checks["create_once_and_download"] = c == 0 and len(posts) == 1 and os.path.exists(os.path.join(out, "model.glb"))
        checks["credits_logged"] = "| 30 |" in open(os.environ["MODELS_COSTS"]).read()
        n = len(sent)
        c, j = call(["image3d", img, "--out", out, "--label", "t"])
        checks["rerun_resumes_no_new_create"] = c == 0 and j["paid_calls"] == 0 and \
            not [s for s in sent[n:] if s[0] == "POST"] and open(os.environ["MODELS_COSTS"]).read().count("t-123") == 1
        out2 = os.path.join(d, "m2"); os.makedirs(out2)
        costlog.write_json(os.path.join(out2, "dispatch.json"), {"provider": "tripo", "sent": "x"})
        n = len(sent)
        c, j = call(["image3d", img, "--out", out2, "--label", "t"])
        checks["ambiguous_refused"] = c == 1 and j["problems"][0]["code"] == "AMBIGUOUS_DISPATCH" and len(sent) == n
    finally:
        costlog._urlopen = real
        if had_key: os.environ["TRIPO_API_KEY"] = had_key
        else: os.environ.pop("TRIPO_API_KEY", None)
        os.environ.pop("MODELS_COSTS", None)
    bad = [k for k, v in checks.items() if not v]
    emit("FAIL" if bad else "PASS", [{"code": "SELFTEST", "where": k, "detail": "failed", "fix": "see tripo.py selftest()"} for k in bad],
         checks=checks, paid_calls=0)


if __name__ == "__main__":
    main()
