"""Shared helpers for the paid 3D clients (tripo.py, meshy.py): credit log, downloader, dispatch records, JSON out.

Credit log: Markdown table at $MODELS_COSTS, else ./art/models/COSTS.md (run from the game folder, as before).
Dispatch record (merged from Fly Another Day/tools/rig_models.py + model_pipeline.py): OUT/dispatch.json is written
BEFORE a paid create request and updated with the task id after. A record without a task id means the request may
have been billed but the answer was lost: the tools refuse to send again (no double spend) and say how to recover.
"""
import datetime, json, os, sys, time, urllib.request

_urlopen = urllib.request.urlopen     # selftests swap this


def costs_path(override=None):
    return override or os.environ.get("MODELS_COSTS") or os.path.join(os.getcwd(), "art", "models", "COSTS.md")


def log_cost(provider, kind, tid, label, credits, note="", path=None):
    p = costs_path(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    new = not os.path.exists(p)
    with open(p, "a") as f:
        if new:
            f.write("# API credits log\n\nAppended automatically by _tools/models3d/meshy.py and tripo.py "
                    "(credits as reported by the provider).\n\n"
                    "| when | provider | task type | task id | label | credits | note |\n|---|---|---|---|---|---|---|\n")
        when = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        f.write(f"| {when} | {provider} | {kind} | {tid} | {label} | {credits} | {note} |\n")
    return p


def dl(url, path, tries=3):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    for i in range(tries):
        try:
            with _urlopen(url, timeout=300) as r, open(path, "wb") as f:
                f.write(r.read())
            return path
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(5)


def write_json(p, data):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, p)


class AmbiguousDispatch(Exception):
    pass


def prior_dispatch(out, provider):
    """-> task id to resume, or None if nothing was sent. Raises AmbiguousDispatch if a send has no recorded id."""
    p = os.path.join(out, "dispatch.json")
    if not os.path.exists(p):
        return None
    d = json.load(open(p))
    if d.get("provider") not in (None, provider):
        return None
    if d.get("task_id"):
        return d["task_id"]
    raise AmbiguousDispatch(f"{p} records a {provider} request with no task id (sent at {d.get('sent')}); it may have "
                            "been billed. Check the provider dashboard; then either `get` that task into OUT or delete "
                            "dispatch.json on purpose before sending again.")


def record_dispatch(out, provider, kind, label, body_summary, task_id=None):
    p = os.path.join(out, "dispatch.json")
    d = json.load(open(p)) if os.path.exists(p) else {}
    d.update({"provider": provider, "kind": kind, "label": label, "request": body_summary})
    d.setdefault("sent", datetime.datetime.now().isoformat(timespec="seconds"))
    if task_id:
        d["task_id"] = task_id
    write_json(p, d)


def summarize(body):
    """Request body with data URIs / long strings shortened (for dispatch.json and --dry-run)."""
    if isinstance(body, dict):
        return {k: summarize(v) for k, v in body.items()}
    if isinstance(body, list):
        return [summarize(v) for v in body]
    if isinstance(body, str) and body.startswith("data:"):
        return body[:40] + f"...({len(body)} chars)"
    return body


def emit(result, problems=(), next_actions=(), code=None, **kw):
    d = {"result": result, "problems": list(problems), "next_actions": list(next_actions)}
    d.update(kw)
    print(json.dumps(d, indent=1))
    sys.exit(code if code is not None else (0 if result in ("PASS", "WARN") else 1))


def log(msg):
    print(msg, file=sys.stderr, flush=True)
