#!/usr/bin/env python3
"""Shared OpenAI image generation (gpt-image) for every game. AI-facing: ONE JSON object on stdout.

    python3 ../_tools/imagegen/gen_image.py OUT.png "prompt" [--size 1536x1024] [--quality medium|high|low]
            [--transparent | --background auto|transparent|opaque] [--ref style.png ...] [--mask M.png]
            [--model gpt-image-2] [--purpose "why"] [--ledger art/calls.jsonl] [--budget N] [--dry-run]
    python3 ../_tools/imagegen/gen_image.py usage [--ledger art/calls.jsonl]   # paid calls so far (count + by quality)
    python3 ../_tools/imagegen/gen_image.py doctor | selftest

Drop-in for the per-game tools/gen_image.py (same positional OUT PROMPT and flags). Key: OPENAI_API_KEY from the env
(`source ../_tools/keys/load_keys.sh`), else read privately from Games/api.env. The key is never printed or logged.

* Without --ref: POST /v1/images/generations.  With --ref: POST /v1/images/edits (multipart image[] fields; --mask
  applies to the FIRST ref: transparent = repaint, opaque = keep).
* Spending guardrails (Mitch's image-gen cost rule): default quality is MEDIUM (pass --quality high on purpose), one
  image per call, and every call is appended to the ledger BEFORE it is sent (failed/aborted calls still count), then
  a result line after. --budget N (or env GEN_IMAGE_BUDGET) refuses the call when the ledger already holds N image
  calls. `usage` reports the exact calls made, for the per-job report Mitch asks for. --dry-run builds the request and
  prints it without a key, a network call or a ledger line.
* Exit 0 PASS, 1 FAIL (API error, budget exhausted, bad response), 2 bad input.
"""
import argparse, base64, json, mimetypes, os, sys, time, uuid, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://api.openai.com/v1/images/"
DEFAULT_LEDGER = os.path.join("art", "calls.jsonl")
_urlopen = urllib.request.urlopen          # replaced by selftest


def emit(result, problems=(), next_actions=(), code=None, **extra):
    d = {"result": result, "problems": list(problems), "next_actions": list(next_actions)}
    d.update(extra)
    print(json.dumps(d, indent=1))
    sys.exit(code if code is not None else (0 if result in ("PASS", "WARN") else 1))


def prob(code, where, detail, fix):
    return {"code": code, "where": where, "detail": detail, "fix": fix}


def api_key():
    k = os.environ.get("OPENAI_API_KEY")
    if not k:
        sys.path.insert(0, os.path.join(os.path.dirname(HERE), "keys"))
        import keyenv
        keyenv.load(["OPENAI_API_KEY"])
        k = os.environ.get("OPENAI_API_KEY")
    return k


def multipart(fields, files):
    b = uuid.uuid4().hex
    out = bytearray()
    for k, v in fields.items():
        out += f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    for k, path in files:
        ct = mimetypes.guess_type(path)[0] or "image/png"
        out += (f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{os.path.basename(path)}\"\r\n"
                f"Content-Type: {ct}\r\n\r\n").encode()
        with open(path, "rb") as f:
            out += f.read() + b"\r\n"
    out += f"--{b}--\r\n".encode()
    return bytes(out), "multipart/form-data; boundary=" + b


def build(a):
    """-> (endpoint, fields dict, files list). No key, no network."""
    fields = {"model": a.model, "prompt": a.prompt, "size": a.size, "quality": a.quality, "n": 1}
    bg = "transparent" if a.transparent else a.background
    if bg and bg != "auto":
        fields["background"] = bg
    if bg == "transparent" or a.ref:
        fields["output_format"] = "png"
    files = [("image[]", p) for p in a.ref] + ([("mask", a.mask)] if a.mask else [])
    return ("edits" if a.ref else "generations"), fields, files


def request(endpoint, fields, files, key):
    if endpoint == "edits":
        data, ct = multipart({k: str(v) for k, v in fields.items()}, files)
    else:
        data, ct = json.dumps(fields).encode(), "application/json"
    return urllib.request.Request(API + endpoint, data=data, headers={"Authorization": "Bearer " + key, "Content-Type": ct})


def ledger_rows(path):
    if not path or not os.path.exists(path):
        return []
    rows = []
    with open(path) as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def image_calls(rows):
    """Dispatch lines only (result lines carry "phase": "result")."""
    return [r for r in rows if r.get("kind", "image") == "image" and r.get("phase", "dispatch") == "dispatch"]


def append(path, row):
    if not path:
        return
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(row) + "\n")


def cmd_usage(ledger):
    calls = image_calls(ledger_rows(ledger))
    byq = {}
    for r in calls:
        byq[r.get("quality", "?")] = byq.get(r.get("quality", "?"), 0) + 1
    emit("PASS", ledger=ledger, image_calls=len(calls), by_quality=byq,
         last=[{k: r.get(k) for k in ("ts", "quality", "size", "purpose", "out")} for r in calls[-5:]])


def cmd_doctor():
    probs = []
    if not api_key():
        probs.append(prob("KEY_MISSING", "OPENAI_API_KEY", "not in env or Games/api.env",
                          "Mitch adds OPENAI_API_KEY to Games/api.env"))
    emit("FAIL" if probs else "PASS", probs, [] if probs else ["gen_image.py OUT.png PROMPT --dry-run  (check a request)"],
         key_present=not probs, default_ledger=DEFAULT_LEDGER)


def generate(a):
    if a.ref or a.mask:
        for p in a.ref + ([a.mask] if a.mask else []):
            if not os.path.exists(p):
                emit("FAIL", [prob("BAD_INPUT", p, "reference/mask file not found", "fix the path")], code=2)
    if a.mask and not a.ref:
        emit("FAIL", [prob("BAD_INPUT", "--mask", "--mask needs at least one --ref", "add --ref IMAGE")], code=2)
    endpoint, fields, files = build(a)
    shown = dict(fields, prompt=fields["prompt"][:200] + ("..." if len(fields["prompt"]) > 200 else ""))
    if a.dry_run:
        emit("PASS", next_actions=["rerun without --dry-run to make ONE paid image call"], dry_run=True,
             endpoint=API + endpoint, fields=shown, files=[{"field": k, "path": p} for k, p in files], paid_calls=0)
    budget = a.budget if a.budget is not None else (int(os.environ["GEN_IMAGE_BUDGET"]) if os.environ.get("GEN_IMAGE_BUDGET") else None)
    used = len(image_calls(ledger_rows(a.ledger)))
    if budget is not None and used >= budget:
        emit("FAIL", [prob("BUDGET_EXHAUSTED", a.ledger, f"{used} image calls already in the ledger, budget {budget}",
                           "reuse an existing image, or ask for a bigger budget before spending more")], paid_calls=0)
    key = api_key()
    if not key:
        emit("FAIL", [prob("KEY_MISSING", "OPENAI_API_KEY", "not in env or Games/api.env",
                           "source ../_tools/keys/load_keys.sh")], code=2)
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    append(a.ledger, {"ts": ts, "kind": "image", "phase": "dispatch", "model": a.model, "quality": a.quality,
                      "size": a.size, "endpoint": endpoint, "purpose": a.purpose, "out": a.out, "refs": a.ref,
                      "mask": a.mask, "tool": "_tools/imagegen/gen_image.py"})
    t0 = time.time()
    try:
        with _urlopen(request(endpoint, fields, files, key), timeout=900) as r:
            data = json.load(r)
        b64 = data["data"][0]["b64_json"]
    except urllib.error.HTTPError as e:
        msg = e.read().decode(errors="replace")[:800]
        append(a.ledger, {"ts": ts, "phase": "result", "out": a.out, "ok": False, "http": e.code})
        emit("FAIL", [prob("API_ERROR", endpoint, f"HTTP {e.code}: {msg}",
                           "fix the request (size/model/prompt policy); do not loop retries on paid calls")], paid_calls=1)
    except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as e:
        append(a.ledger, {"ts": ts, "phase": "result", "out": a.out, "ok": False, "error": type(e).__name__})
        emit("FAIL", [prob("NO_IMAGE", endpoint, f"{type(e).__name__}: {str(e)[:300]}",
                           "the call may still have been billed (it is in the ledger); check before retrying")], paid_calls=1)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "wb") as f:
        f.write(base64.b64decode(b64))
    usage = data.get("usage")
    append(a.ledger, {"ts": ts, "phase": "result", "out": a.out, "ok": True, "seconds": round(time.time() - t0, 1),
                      "usage": usage})
    emit("PASS", next_actions=[f"look at {a.out} before using it", "gen_image.py usage  (report calls used)"],
         out=a.out, paid_calls=1, ledger=a.ledger, ledger_image_calls=used + 1, quality=a.quality, usage=usage)


def parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out")
    ap.add_argument("prompt")
    ap.add_argument("--size", default="1024x1024")
    ap.add_argument("--model", default="gpt-image-2")
    ap.add_argument("--quality", default="medium", choices=["low", "medium", "high", "auto"])
    ap.add_argument("--transparent", action="store_true")
    ap.add_argument("--background", default="auto", choices=["auto", "transparent", "opaque"])
    ap.add_argument("--ref", action="append", default=[], help="reference image (repeatable) -> images/edits")
    ap.add_argument("--mask", default=None, help="PNG mask for the FIRST --ref (transparent = repaint)")
    ap.add_argument("--purpose", default="")
    ap.add_argument("--ledger", default=os.environ.get("GEN_IMAGE_LEDGER", DEFAULT_LEDGER))
    ap.add_argument("--budget", type=int, default=None, help="max image calls allowed in the ledger")
    ap.add_argument("--dry-run", action="store_true")
    return ap


# ---------------------------------------------------------------- selftest (offline, mocked HTTP)
def selftest():
    import io, tempfile
    global _urlopen
    d = tempfile.mkdtemp()
    png = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
    sent = []

    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_ok(req, timeout=0):
        sent.append(req)
        return Resp(json.dumps({"data": [{"b64_json": png}], "usage": {"total_tokens": 1}}).encode())

    def fake_err(req, timeout=0):
        sent.append(req)
        raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(b'{"error":"x"}'))

    def run(argv):
        try:
            generate(parser().parse_args(argv))
        except SystemExit as e:
            return e.code
    os.environ["OPENAI_API_KEY"] = os.environ.get("OPENAI_API_KEY") or "sk-test"
    led = os.path.join(d, "calls.jsonl")
    ref = os.path.join(d, "ref.png"); open(ref, "wb").write(b"\x89PNGref")
    checks = {}
    real_stdout = sys.stdout; sys.stdout = io.StringIO()
    try:
        _urlopen = fake_ok
        checks["dry_run_no_call"] = run([os.path.join(d, "a.png"), "p", "--dry-run", "--ledger", led]) == 0 and not sent
        checks["gen_ok"] = run([os.path.join(d, "a.png"), "p", "--ledger", led]) == 0 and os.path.exists(os.path.join(d, "a.png"))
        checks["gen_endpoint"] = sent[-1].full_url.endswith("/generations") and json.loads(sent[-1].data)["quality"] == "medium"
        checks["edits_multipart"] = run([os.path.join(d, "b.png"), "p", "--ref", ref, "--mask", ref, "--ledger", led]) == 0 \
            and sent[-1].full_url.endswith("/edits") and b'name="mask"' in sent[-1].data and b'name="image[]"' in sent[-1].data
        _urlopen = fake_err
        checks["api_error_fail_and_logged"] = run([os.path.join(d, "c.png"), "p", "--ledger", led]) == 1 \
            and len(image_calls(ledger_rows(led))) == 3
        n = len(sent)
        checks["budget_blocks"] = run([os.path.join(d, "e.png"), "p", "--ledger", led, "--budget", "3"]) == 1 and len(sent) == n
        checks["mask_without_ref_bad_input"] = run([os.path.join(d, "f.png"), "p", "--mask", ref, "--ledger", led]) == 2
    finally:
        sys.stdout = real_stdout
        if os.environ.get("OPENAI_API_KEY") == "sk-test":
            del os.environ["OPENAI_API_KEY"]
    bad = [k for k, v in checks.items() if not v]
    emit("FAIL" if bad else "PASS", [prob("SELFTEST", k, "check failed", "see gen_image.py selftest()") for k in bad],
         checks=checks, paid_calls=0)


if __name__ == "__main__":
    argv = sys.argv[1:]
    if argv[:1] == ["selftest"]:
        selftest()
    elif argv[:1] == ["doctor"]:
        cmd_doctor()
    elif argv[:1] == ["usage"]:
        u = argparse.ArgumentParser(); u.add_argument("--ledger", default=os.environ.get("GEN_IMAGE_LEDGER", DEFAULT_LEDGER))
        cmd_usage(u.parse_args(argv[1:]).ledger)
    else:
        try:
            args = parser().parse_args(argv)
        except SystemExit as e:
            sys.exit(2 if e.code else 0)
        generate(args)
