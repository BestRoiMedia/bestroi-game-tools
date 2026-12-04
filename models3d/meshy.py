#!/usr/bin/env python3
"""Shared Meshy REST API client (stdlib only). AI-facing: progress on stderr, ONE JSON object on stdout.
Docs: https://docs.meshy.ai/en/api

    python3 ../_tools/models3d/meshy.py balance
    python3 ../_tools/models3d/meshy.py image3d IMAGE.png --out DIR --label NAME [--polycount 12000] [--no-pbr]
            [--no-texture] [--model latest] [--texture-prompt "..."] [--dry-run]
    python3 ../_tools/models3d/meshy.py text3d "prompt" --out DIR --label NAME [--polycount N] [--refine-prompt "..."]
    python3 ../_tools/models3d/meshy.py retexture (--task ID | --model-file X.glb) (--prompt "..." | --style-image IMG)
            --out DIR --label NAME [--keep-uv]
    python3 ../_tools/models3d/meshy.py rig MODEL.glb --out DIR --label NAME [--height 1.8]   (humanoid, faces +Z)
    python3 ../_tools/models3d/meshy.py animate RIG_TASK_ID --actions 654,98,177 --out DIR --label NAME [--fps 30]
    python3 ../_tools/models3d/meshy.py get KIND TASK_ID [--out DIR]     (KIND = image-to-3d | text-to-3d | retexture | rigging | animations)
    python3 ../_tools/models3d/meshy.py selftest

Key: MESHY_API_KEY (env or Games/api.env, never printed). Same spending guardrails as tripo.py: credit log
($MODELS_COSTS or ./art/models/COSTS.md), OUT/dispatch.json before each paid create (rerun resumes, a lost answer
is refused), creates sent once, --dry-run, exit 3 = out of credits.
Each run writes OUT/task.json, OUT/model.glb, OUT/textures/*.png, OUT/thumb.png (rig/animation: every result URL).
text3d = preview task (OUT/preview) + refine task (OUT): two paid tasks.
"""
import argparse, base64, json, mimetypes, os, sys, time, urllib.error, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import costlog
from costlog import emit, log

BASE = "https://api.meshy.ai/openapi"
PATHS = {"image-to-3d": "/v1/image-to-3d", "text-to-3d": "/v2/text-to-3d", "retexture": "/v1/retexture",
         "remesh": "/v1/remesh", "rigging": "/v1/rigging", "animations": "/v1/animations"}


class OutOfCredits(Exception):
    pass


def _key():
    k = os.environ.get("MESHY_API_KEY")
    if not k:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "keys"))
        import keyenv
        keyenv.load(["MESHY_API_KEY"])
        k = os.environ.get("MESHY_API_KEY")
    if not k:
        emit("FAIL", [{"code": "KEY_MISSING", "where": "MESHY_API_KEY", "detail": "not in env or Games/api.env",
                       "fix": "source ../_tools/keys/load_keys.sh"}], code=2)
    return k


def api(method, path, body=None, tries=4):
    data = json.dumps(body).encode() if body is not None else None
    for i in range(tries):
        req = urllib.request.Request(BASE + path, data=data, method=method,
                                     headers={"Authorization": "Bearer " + _key(), "Content-Type": "application/json"})
        try:
            with costlog._urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")[:600]
            if e.code == 402 or "insufficient" in msg.lower():
                raise OutOfCredits(f"Meshy {e.code}: {msg}")
            if e.code in (429, 500, 502, 503, 504) and i < tries - 1:
                time.sleep(10 * (i + 1)); continue
            raise RuntimeError(f"Meshy {method} {path} -> {e.code}: {msg}")
        except (urllib.error.URLError, TimeoutError):
            if i < tries - 1:
                time.sleep(10 * (i + 1)); continue
            raise


def data_uri(path, ct=None):
    ct = ct or mimetypes.guess_type(path)[0] or "image/png"
    with open(path, "rb") as f:
        return f"data:{ct};base64," + base64.b64encode(f.read()).decode()


def balance():
    return api("GET", "/v1/balance")


def get(kind, tid):
    return api("GET", f"{PATHS[kind]}/{tid}")


def wait(kind, tid, poll=8, timeout=3600):
    t0 = time.time()
    while True:
        t = get(kind, tid)
        st = t.get("status")
        if st in ("SUCCEEDED", "FAILED", "CANCELED"):
            return t
        log(f"  meshy {kind} {tid[:8]} {st} {t.get('progress', 0)}%")
        if time.time() - t0 > timeout:
            raise TimeoutError(f"Meshy task {tid} still {st}; rerun with the same --out to resume (no new spend)")
        time.sleep(poll)


def download(task, out):
    os.makedirs(out, exist_ok=True)
    costlog.write_json(os.path.join(out, "task.json"), task)
    res = task.get("result") or {}
    if isinstance(res, dict):            # rigging / animation tasks keep their urls under "result"
        def walk(d, pre):
            for k, u in d.items():
                if isinstance(u, dict):
                    walk(u, pre + k + "_")
                elif isinstance(u, str) and u.startswith("http"):
                    ext = os.path.splitext(u.split("?")[0])[1] or ".bin"
                    costlog.dl(u, os.path.join(out, pre + k.replace("_url", "") + ext))
        walk(res, "")
    mu = task.get("model_urls") or {}
    if mu.get("glb"):
        costlog.dl(mu["glb"], os.path.join(out, "model.glb"))
    for i, tex in enumerate(task.get("texture_urls") or []):
        for k, u in tex.items():
            if u:
                costlog.dl(u, os.path.join(out, "textures", f"{i}_{k}.png"))
    if task.get("thumbnail_url"):
        costlog.dl(task["thumbnail_url"], os.path.join(out, "thumb.png"))
    return out


def run(kind, make_body, out, label, dry=False, preview=None, poll=8):
    if dry:
        emit("PASS", next_actions=["rerun without --dry-run to send the paid Meshy task"], dry_run=True,
             endpoint=BASE + PATHS[kind], body=preview, paid_calls=0)
    try:
        tid = costlog.prior_dispatch(out, "meshy")
    except costlog.AmbiguousDispatch as e:
        emit("FAIL", [{"code": "AMBIGUOUS_DISPATCH", "where": out, "detail": str(e), "fix": "do not resend blindly"}], paid_calls=0)
    resumed = bool(tid)
    if not tid:
        body = make_body()
        os.makedirs(out, exist_ok=True)
        costlog.record_dispatch(out, "meshy", kind, label, costlog.summarize(body))
        tid = api("POST", PATHS[kind], body, tries=1)["result"]
        costlog.record_dispatch(out, "meshy", kind, label, costlog.summarize(body), task_id=tid)
        with open(os.path.join(out, "task_id.txt"), "w") as f:
            f.write(f"{kind} {tid}\n")
    log(f"meshy {kind} task {tid} ({label}){' resumed' if resumed else ''}")
    t = wait(kind, tid, poll=poll)
    rec = json.load(open(os.path.join(out, "dispatch.json")))
    if not rec.get("cost_logged"):
        costlog.log_cost("meshy", kind, tid, label, t.get("consumed_credits", "?"), t.get("status"))
        rec["cost_logged"] = True; costlog.write_json(os.path.join(out, "dispatch.json"), rec)
    if t["status"] != "SUCCEEDED":
        emit("FAIL", [{"code": "TASK_" + t["status"], "where": tid, "detail": str((t.get("task_error") or {}).get("message"))[:300],
                       "fix": "change the input/prompt; the credits for this task are already logged"}],
             task_id=tid, credits=t.get("consumed_credits"), paid_calls=0 if resumed else 1)
    download(t, out)
    t["_resumed"] = resumed
    return t


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("balance"); sp.add_parser("selftest")
    def common(p):
        p.add_argument("--out", required=True); p.add_argument("--label", required=True); p.add_argument("--dry-run", action="store_true")
    p = sp.add_parser("image3d"); p.add_argument("image"); common(p); p.add_argument("--polycount", type=int)
    p.add_argument("--no-pbr", action="store_true"); p.add_argument("--no-texture", action="store_true")
    p.add_argument("--model", default="latest"); p.add_argument("--texture-prompt"); p.add_argument("--topology", default="triangle")
    p = sp.add_parser("text3d"); p.add_argument("prompt"); common(p); p.add_argument("--polycount", type=int)
    p.add_argument("--refine-prompt"); p.add_argument("--model", default="latest")
    p = sp.add_parser("retexture"); p.add_argument("--task"); p.add_argument("--model-file"); p.add_argument("--prompt")
    p.add_argument("--style-image"); common(p); p.add_argument("--keep-uv", action="store_true")
    p = sp.add_parser("rig"); p.add_argument("model"); common(p); p.add_argument("--height", type=float, default=1.8)
    p = sp.add_parser("animate"); p.add_argument("rig_task"); p.add_argument("--actions", required=True); common(p)
    p.add_argument("--fps", type=int, default=30)
    p = sp.add_parser("get"); p.add_argument("kind", choices=sorted(PATHS)); p.add_argument("task"); p.add_argument("--out")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        sys.exit(2 if e.code else 0)
    if a.cmd == "selftest":
        return selftest()
    for f in [getattr(a, "image", None), getattr(a, "model_file", None), getattr(a, "style_image", None),
              a.model if a.cmd == "rig" else None]:
        if f and not os.path.exists(f):
            emit("FAIL", [{"code": "BAD_INPUT", "where": f, "detail": "file not found", "fix": "fix the path"}], code=2)
    try:
        if a.cmd == "balance":
            emit("PASS", balance=balance(), paid_calls=0)
        if a.cmd == "get":
            t = get(a.kind, a.task)
            if a.out and t.get("status") == "SUCCEEDED":
                download(t, a.out)
            emit("PASS", **{k: t.get(k) for k in ("id", "status", "progress", "consumed_credits")}, paid_calls=0)
        paid = 0
        if a.cmd == "image3d":
            def body(img):
                b = {"image_url": img, "ai_model": a.model, "should_texture": not a.no_texture, "target_formats": ["glb"],
                     "topology": a.topology}
                if not a.no_texture: b["enable_pbr"] = not a.no_pbr
                if a.texture_prompt: b["texture_prompt"] = a.texture_prompt
                if a.polycount: b.update(should_remesh=True, target_polycount=a.polycount)
                return b
            t = run("image-to-3d", lambda: body(data_uri(a.image)), a.out, a.label, a.dry_run, body(f"<data uri of {a.image}>"))
        elif a.cmd == "text3d":
            b = {"mode": "preview", "prompt": a.prompt, "ai_model": a.model, "target_formats": ["glb"]}
            if a.polycount: b.update(should_remesh=True, target_polycount=a.polycount)
            if a.dry_run:
                emit("PASS", ["two paid tasks: preview then refine"], dry_run=True, endpoint=BASE + PATHS["text-to-3d"],
                     body=b, paid_calls=0)
            pv = run("text-to-3d", lambda: b, os.path.join(a.out, "preview"), a.label + " preview")
            paid += 0 if pv["_resumed"] else 1
            rb = {"mode": "refine", "preview_task_id": pv["id"], "enable_pbr": True, "target_formats": ["glb"]}
            if a.refine_prompt: rb["texture_prompt"] = a.refine_prompt
            t = run("text-to-3d", lambda: rb, a.out, a.label + " refine")
        elif a.cmd == "retexture":
            if not (a.task or a.model_file) or not (a.prompt or a.style_image):
                emit("FAIL", [{"code": "BAD_INPUT", "where": "retexture", "detail": "need --task or --model-file, and --prompt or --style-image",
                               "fix": "add the missing flag"}], code=2)
            def body(real):
                b = {"enable_pbr": True, "target_formats": ["glb"], "enable_original_uv": a.keep_uv}
                if a.task: b["input_task_id"] = a.task
                else: b["model_url"] = data_uri(a.model_file, "application/octet-stream") if real else f"<data uri of {a.model_file}>"
                if a.style_image: b["image_style_url"] = data_uri(a.style_image) if real else f"<data uri of {a.style_image}>"
                else: b["text_style_prompt"] = a.prompt
                return b
            t = run("retexture", lambda: body(True), a.out, a.label, a.dry_run, body(False))
        elif a.cmd == "rig":
            t = run("rigging", lambda: {"model_url": data_uri(a.model, "model/gltf-binary"), "height_meters": a.height},
                    a.out, a.label, a.dry_run, {"model_url": f"<data uri of {a.model}>", "height_meters": a.height})
        elif a.cmd == "animate":
            b = {"rig_task_id": a.rig_task, "action_ids": [int(x) for x in a.actions.split(",")],
                 "post_process": {"operation_type": "change_fps", "fps": a.fps}}
            t = run("animations", lambda: b, a.out, a.label, a.dry_run, b)
        paid += 0 if t["_resumed"] else 1
        emit("PASS", [], [f"inspect {a.out} (thumb.png, model.glb)"], task_id=t.get("id"), status=t.get("status"),
             credits=t.get("consumed_credits"), out=a.out, paid_calls=paid, credit_log=costlog.costs_path())
    except OutOfCredits as e:
        emit("FAIL", [{"code": "OUT_OF_CREDITS", "where": "meshy", "detail": str(e)[:300], "fix": "stop; tell Mitch"}], code=3)
    except (RuntimeError, TimeoutError, urllib.error.URLError) as e:
        emit("FAIL", [{"code": "API_ERROR", "where": "meshy", "detail": str(e)[:400],
                       "fix": "rerun with the same --out: a recorded task resumes without new spend"}])


def selftest():
    import io, tempfile, contextlib
    d = tempfile.mkdtemp()
    os.environ["MODELS_COSTS"] = os.path.join(d, "COSTS.md")
    had = os.environ.get("MESHY_API_KEY"); os.environ["MESHY_API_KEY"] = "msy_test"
    sent = []

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake(req, timeout=0):
        url = req.full_url if hasattr(req, "full_url") else req
        m = getattr(req, "get_method", lambda: "GET")()
        sent.append((m, url))
        if m == "POST":
            return R(json.dumps({"result": "pv1" if b'"preview"' in req.data else "rf1"}).encode())
        if url.endswith("/pv1") or url.endswith("/rf1"):
            return R(json.dumps({"id": url.rsplit("/", 1)[1], "status": "SUCCEEDED", "consumed_credits": 10,
                                 "model_urls": {"glb": "https://x/m.glb"}}).encode())
        if url.startswith("https://x/"):
            return R(b"glb")
        raise AssertionError(url)

    real = costlog._urlopen; costlog._urlopen = fake
    out = os.path.join(d, "chair")

    def call(argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            try:
                main(argv)
            except SystemExit as e:
                return e.code, json.loads(buf.getvalue() or "{}")
        return 0, {}
    checks = {}
    try:
        c, j = call(["text3d", "a chair", "--out", out, "--label", "c", "--dry-run"])
        checks["dry_run"] = c == 0 and not sent
        c, j = call(["text3d", "a chair", "--out", out, "--label", "c"])
        checks["preview_refine"] = c == 0 and j["paid_calls"] == 2 and os.path.exists(os.path.join(out, "model.glb"))
        n = len(sent)
        c, j = call(["text3d", "a chair", "--out", out, "--label", "c"])
        checks["rerun_no_spend"] = c == 0 and j["paid_calls"] == 0 and not [s for s in sent[n:] if s[0] == "POST"]
        checks["credit_log_once_each"] = open(os.environ["MODELS_COSTS"]).read().count("| meshy |") == 2
    finally:
        costlog._urlopen = real
        if had: os.environ["MESHY_API_KEY"] = had
        else: os.environ.pop("MESHY_API_KEY", None)
        os.environ.pop("MODELS_COSTS", None)
    bad = [k for k, v in checks.items() if not v]
    emit("FAIL" if bad else "PASS", [{"code": "SELFTEST", "where": k, "detail": "failed", "fix": "see meshy.py selftest()"} for k in bad],
         checks=checks, paid_calls=0)


if __name__ == "__main__":
    main()
