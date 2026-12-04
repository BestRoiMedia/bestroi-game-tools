#!/usr/bin/env python3
"""World Labs (Marble) World API: picture or text -> 3D world (Gaussian splats, collider mesh, panorama).

Paid: every `generate` costs credits ($1 = 1,250 credits). Draft ~150-230, marble-1.1 ~1,500-1,580,
marble-1.1-plus up to ~3,080. HQ mesh export 3,500. Polling, PLY export and downloads are free.
Every paid call is appended to OUT/calls.jsonl and _tools/worldlabs/ledger.jsonl with its credit cost.

Key: WORLDLABS_API_KEY in Games/api.env (read here, never printed).

Usage (from anywhere):
  worldlabs.py generate --image PIC.png --out DIR [--prompt "..."] [--model marble-1.0-draft] [--seed N]
  worldlabs.py generate --text "..."    --out DIR [--model marble-1.1]
  worldlabs.py fetch WORLD_ID --out DIR          # re-download assets of an existing world
  worldlabs.py export WORLD_ID --out DIR --ply   # free PLY splat export
  worldlabs.py credits
"""
import argparse, base64, io, json, os, pathlib, sys, time, datetime
import requests

BASE = "https://api.worldlabs.ai/marble/v1"
HERE = pathlib.Path(__file__).resolve().parent
GAMES = HERE.parent.parent
MODELS = ["marble-1.0-draft", "marble-1.0", "marble-1.1", "marble-1.1-plus"]


def key():
    k = os.environ.get("WORLDLABS_API_KEY")
    if k:
        return k
    f = GAMES / "api.env"
    for line in f.read_text().splitlines():
        if line.startswith("WORLDLABS_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    sys.exit("WORLDLABS_API_KEY not found in Games/api.env")


def H(json_body=True):
    h = {"WLT-Api-Key": key()}
    if json_body:
        h["Content-Type"] = "application/json"
    return h


def log(out, rec):
    rec["at"] = datetime.datetime.now().isoformat(timespec="seconds")
    for p in [out / "calls.jsonl", HERE / "ledger.jsonl"]:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as f:
            f.write(json.dumps(rec) + "\n")


def image_b64(path, max_side=2048):
    from PIL import Image
    im = Image.open(path).convert("RGB")
    s = max_side / max(im.size)
    if s < 1:
        im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return base64.b64encode(buf.getvalue()).decode(), im.size


def upload_media(path):
    """Media-asset flow (fallback if inline base64 is refused)."""
    from PIL import Image
    im = Image.open(path).convert("RGB")
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=92)
    r = requests.post(f"{BASE}/media-assets:prepare_upload", headers=H(),
                      json={"file_name": pathlib.Path(path).stem[:56] + ".jpg", "kind": "image", "extension": "jpg"})
    r.raise_for_status()
    j = r.json()
    ma = j["media_asset"]
    mid = ma.get("media_asset_id") or ma.get("id")
    up = j["upload_info"]
    hdr = dict(up.get("required_headers") or {})
    hdr["Content-Type"] = "image/jpeg"
    requests.request(up.get("upload_method", "PUT"), up["upload_url"], headers=hdr, data=buf.getvalue()).raise_for_status()
    return mid


def post_generate(body):
    for attempt in range(6):
        r = requests.post(f"{BASE}/worlds:generate", headers=H(), json=body)
        if r.status_code == 429:
            wait = float(r.headers.get("Retry-After", 20 * (attempt + 1)))
            print(f"rate limited, waiting {wait:.0f}s", file=sys.stderr); time.sleep(wait); continue
        return r
    return r


def poll(op_id, every=15, timeout=1800):
    t0 = time.time()
    while True:
        r = requests.get(f"{BASE}/operations/{op_id}", headers=H(False))
        r.raise_for_status()
        op = r.json()
        if op.get("done"):
            return op
        st = ((op.get("metadata") or {}).get("progress") or {}).get("status")
        print(f"  {int(time.time()-t0)}s {st}", file=sys.stderr)
        if time.time() - t0 > timeout:
            sys.exit(f"timed out; resume with: fetch {(op.get('metadata') or {}).get('world_id')}")
        time.sleep(every)


def download(url, dest):
    with requests.get(url, stream=True) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for c in r.iter_content(1 << 20):
                f.write(c)
    return dest


def save_world(world, out, full_res=False):
    out.mkdir(parents=True, exist_ok=True)
    (out / "world.json").write_text(json.dumps(world, indent=2))
    a = world.get("assets") or {}
    got = {}
    if a.get("thumbnail_url"):
        got["thumbnail"] = download(a["thumbnail_url"], out / "thumbnail.webp")
    pano = (a.get("imagery") or {}).get("pano_url")
    if pano:
        ext = pathlib.Path(pano.split("?")[0]).suffix or ".png"
        got["pano"] = download(pano, out / f"pano{ext}")
    spz = (a.get("splats") or {}).get("spz_urls") or {}
    for k in ["100k", "500k"] + (["full_res"] if full_res else []):
        if spz.get(k):
            got[f"spz_{k}"] = download(spz[k], out / f"splats_{k}.spz")
    col = (a.get("mesh") or {}).get("collider_mesh_url")
    if col:
        got["collider"] = download(col, out / "collider.glb")
    if a.get("caption"):
        (out / "caption.txt").write_text(a["caption"])
    return {k: str(v) for k, v in got.items()}


def cmd_generate(a):
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.model not in MODELS:
        sys.exit(f"model must be one of {MODELS}")
    body = {"model": a.model, "display_name": (a.name or out.name)[:64]}
    if a.seed is not None:
        body["seed"] = a.seed
    if a.image:
        b64, size = image_b64(a.image)
        ip = {"source": "data_base64", "data_base64": b64, "extension": "jpg"}
        if a.pano is not None:
            ip["is_pano"] = a.pano
        wp = {"type": "image", "image_prompt": ip}
        if a.prompt:
            wp["text_prompt"] = a.prompt
    elif a.text:
        wp = {"type": "text", "text_prompt": a.text}
    else:
        sys.exit("give --image or --text")
    body["world_prompt"] = wp
    r = post_generate(body)
    if a.image and r.status_code in (400, 413, 422):
        print(f"inline image refused ({r.status_code}: {r.text[:200]})", file=sys.stderr)
        print("inline image refused, using media upload", file=sys.stderr)
        ip = {"source": "media_asset", "media_asset_id": upload_media(a.image)}
        if a.pano is not None:
            ip["is_pano"] = a.pano
        body["world_prompt"]["image_prompt"] = ip
        r = post_generate(body)
    if r.status_code >= 300:
        log(out, {"op": "generate", "model": a.model, "status": r.status_code, "error": r.text[:500], "credits": 0})
        sys.exit(f"generate failed {r.status_code}: {r.text[:500]}")
    op_id = r.json()["operation_id"]
    print(f"operation {op_id} started ({a.model}); about 5 min", file=sys.stderr)
    op = poll(op_id)
    cost = (op.get("cost") or {}).get("total_credits")
    if op.get("error"):
        log(out, {"op": "generate", "model": a.model, "operation_id": op_id, "error": op["error"], "credits": cost})
        sys.exit(f"generation failed: {op['error']}")
    world = op.get("response") or {}
    wid = world.get("id") or (op.get("metadata") or {}).get("world_id")
    if not (world.get("assets")):
        world = requests.get(f"{BASE}/worlds/{wid}", headers=H(False)).json().get("world", world)
    got = save_world(world, out, a.full_res)
    rec = {"op": "generate", "model": a.model, "operation_id": op_id, "world_id": wid, "credits": cost,
           "usd": round(cost / 1250, 3) if cost else None, "input": a.image or a.text, "out": str(out)}
    log(out, rec)
    print(json.dumps({"result": "OK", **rec, "files": got, "marble_url": world.get("world_marble_url")}, indent=2))


def cmd_fetch(a):
    r = requests.get(f"{BASE}/worlds/{a.world_id}", headers=H(False)); r.raise_for_status()
    world = r.json().get("world") or r.json()
    print(json.dumps(save_world(world, pathlib.Path(a.out), a.full_res), indent=2))


def cmd_export(a):
    body = {"asset_type": "splats", "format": "ply"} if a.ply else {"asset_type": "mesh", "format": "glb"}
    if not a.ply and not a.yes_paid:
        sys.exit("HQ mesh export costs 3,500 credits ($2.80). Re-run with --yes-paid.")
    r = requests.post(f"{BASE}/worlds/{a.world_id}:export", headers=H(), json=body); r.raise_for_status()
    j = r.json()
    op = poll(j["operation_id"]) if "operation_id" in j else {"response": j}
    res = op.get("response") or {}
    out = pathlib.Path(a.out); out.mkdir(parents=True, exist_ok=True)
    if res.get("url"):
        dest = download(res["url"], out / f"export.{body['format']}")
        print(dest)
    cost = (op.get("cost") or {}).get("total_credits")
    log(out, {"op": "export", **body, "world_id": a.world_id, "credits": cost})


def cmd_credits(a):
    r = requests.get(f"{BASE}/credits", headers=H(False))
    print(r.status_code, r.text[:500])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    g = s.add_parser("generate")
    g.add_argument("--image"); g.add_argument("--text"); g.add_argument("--prompt")
    g.add_argument("--model", default="marble-1.0-draft"); g.add_argument("--seed", type=int)
    g.add_argument("--out", required=True); g.add_argument("--name")
    g.add_argument("--pano", type=lambda v: v.lower() == "true", default=None)
    g.add_argument("--full-res", action="store_true")
    f = s.add_parser("fetch"); f.add_argument("world_id"); f.add_argument("--out", required=True)
    f.add_argument("--full-res", action="store_true")
    e = s.add_parser("export"); e.add_argument("world_id"); e.add_argument("--out", required=True)
    e.add_argument("--ply", action="store_true"); e.add_argument("--yes-paid", action="store_true")
    s.add_parser("credits")
    a = p.parse_args()
    {"generate": cmd_generate, "fetch": cmd_fetch, "export": cmd_export, "credits": cmd_credits}[a.cmd](a)


if __name__ == "__main__":
    main()
