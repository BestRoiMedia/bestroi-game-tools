#!/usr/bin/env python3
"""Six-view reference sheets (GPT image) -> Tripo multiview-to-model.   AI-facing: JSON verdict on stdout.

Mitch's rule: every Tripo reference sheet shows front, back, left, right, top and bottom.
Tripo v3 multiview-to-model accepts only four slots (front, left, back, right; front required). So all six views
are drawn in ONE image (one call keeps them consistent), split, four go to Tripo, and top + bottom are kept for QA
(compare against the model rendered from above/below).

Views are named in OBJECT terms. For kind "long" (guns, tools, vehicles) the object's front is the muzzle/nose end,
and the Tripo slots are remapped so Tripo sees the side profile as its front:
    tripo.front = object right side (muzzle pointing to image right)    tripo.back  = object left side
    tripo.left  = object front (muzzle end-on)                          tripo.right = object back (butt end-on)
For kind "upright" (characters, creatures, props) the mapping is identity.

Usage (from a game folder, after `source tools/load_keys.sh`):
  python3 ../_tools/refsheet/refsheet.py sheet SPEC.json [--quality medium] [--candidates 1]
  python3 ../_tools/refsheet/refsheet.py split SPEC.json [--sheet PATH] [--boxes BOXES.json]   # manual boxes when views touch
  (paid route with spend guardrails: make the sheet with imagegen/gen_image.py using `refsheet.py prompt SPEC`, and send
   views.json with `models3d/tripo.py multiview3d --views views.json`; `sheet`/`tripo` below have no ledger/cost log)
  python3 ../_tools/refsheet/refsheet.py tripo SPEC.json [--face-limit N] [--model v3.1-20260211]
SPEC.json: {"name": "salt_iron_coachgun", "kind": "long", "out": "art/weapons/salt_iron_coachgun",
            "subject": "<what the object is, materials, details>", "style": "<optional style line>"}
Keys are read from the environment only and never printed.
"""
import argparse, base64, json, mimetypes, os, sys, time, uuid, urllib.error, urllib.request
from collections import deque

VIEWS = ["front", "back", "left", "right", "top", "bottom"]
TRIPO_MAP = {"long": {"front": "right", "back": "left", "left": "front", "right": "back"},
             "upright": {"front": "front", "back": "back", "left": "left", "right": "right"}}

LAYOUT = {
    "long": (
        "Landscape orthographic reference sheet, pure flat white background, six separate views with wide white gaps "
        "between them, nothing touching. LEFT TWO-THIRDS of the sheet, four long views stacked top to bottom, all at "
        "the same scale and aligned: (1) RIGHT SIDE profile with the muzzle/front end pointing to the RIGHT; "
        "(2) LEFT SIDE profile with the muzzle/front end pointing to the LEFT; (3) TOP view looking straight down, "
        "front end pointing RIGHT; (4) BOTTOM view looking straight up from underneath, front end pointing RIGHT. "
        "RIGHT THIRD of the sheet, two end-on views stacked: (5) upper: FRONT view looking straight into the "
        "muzzle/front end; (6) lower: BACK view looking straight at the rear/butt end. "),
    "upright": (
        "Landscape orthographic reference sheet, pure flat white background, six separate views in a 3 by 2 grid with "
        "wide white gaps, nothing touching, all at the same scale with feet/base aligned. TOP ROW left to right: "
        "FRONT view, RIGHT SIDE view, BACK view. BOTTOM ROW left to right: LEFT SIDE view, TOP view looking straight "
        "down, BOTTOM view looking straight up. Neutral pose (A-pose for characters). "),
}
COMMON = ("True orthographic projection, no perspective, no camera tilt. Even, soft, shadowless studio lighting; "
          "no cast shadows, no reflections of the room, no motion lines, no text, no labels, no arrows, no "
          "measurement lines, no border frames. Every view shows the identical object with identical colours, "
          "proportions and details; each detail appears consistently in every view where it would be visible. "
          "Clean readable shapes suitable as input for 3D modelling.")


def out_line(d, code=0):
    print(json.dumps(d, indent=1)); sys.exit(code)


def load_spec(p):
    s = json.load(open(p))
    for k in ("name", "kind", "out", "subject"):
        if k not in s: out_line({"result": "FAIL", "error": f"spec missing '{k}'"}, 2)
    if s["kind"] not in LAYOUT: out_line({"result": "FAIL", "error": "kind must be long|upright"}, 2)
    os.makedirs(s["out"], exist_ok=True)
    return s


def prompt_for(s):
    return (f"Subject: {s['subject']} " + (f"Style: {s['style']} " if s.get("style") else "")
            + LAYOUT[s["kind"]] + COMMON)


# ---------------------------------------------------------------- sheet
def cmd_sheet(a):
    s = load_spec(a.spec)
    key = os.environ.get("OPENAI_API_KEY") or out_line({"result": "FAIL", "error": "OPENAI_API_KEY not set: source tools/load_keys.sh"}, 2)
    prompt = prompt_for(s)
    body = {"model": a.model, "prompt": prompt, "size": "1536x1024", "quality": a.quality, "n": a.candidates}
    req = urllib.request.Request("https://api.openai.com/v1/images/generations", data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=900) as r: d = json.load(r)
    except urllib.error.HTTPError as e:
        out_line({"result": "FAIL", "error": f"OpenAI {e.code}: {e.read().decode(errors='replace')[:400]}"}, 1)
    paths = []
    for i, im in enumerate(d["data"]):
        p = os.path.join(s["out"], "sheet.png" if i == 0 else f"sheet_{i}.png")
        open(p, "wb").write(base64.b64decode(im["b64_json"])); paths.append(p)
    json.dump({"prompt": prompt, "model": a.model, "quality": a.quality, "size": "1536x1024", "usage": d.get("usage")},
              open(os.path.join(s["out"], "sheet_meta.json"), "w"), indent=1)
    out_line({"result": "PASS", "sheets": paths, "image_calls": 1, "images": len(paths),
              "next_actions": [f"look at {paths[0]}, then: refsheet.py split {a.spec}"]})


# ---------------------------------------------------------------- split
def components(mask, min_px):
    h, w = len(mask), len(mask[0]); seen = [[False] * w for _ in range(h)]; comps = []
    for y in range(h):
        for x in range(w):
            if mask[y][x] and not seen[y][x]:
                q = deque([(y, x)]); seen[y][x] = True; n = 0; x0 = x1 = x; y0 = y1 = y; pts = []
                while q:
                    cy, cx = q.popleft(); n += 1; pts.append((cx, cy))
                    x0, x1, y0, y1 = min(x0, cx), max(x1, cx), min(y0, cy), max(y1, cy)
                    for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                        if 0 <= ny < h and 0 <= nx < w and mask[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = True; q.append((ny, nx))
                if n >= min_px: comps.append({"n": n, "box": (x0, y0, x1 + 1, y1 + 1), "pts": pts})
    return comps


def cmd_split(a):
    from PIL import Image, ImageFilter, ImageChops
    s = load_spec(a.spec)
    sheet = a.sheet or os.path.join(s["out"], "sheet.png")
    im = Image.open(sheet).convert("RGB"); W, H = im.size
    bg = Image.new("RGB", im.size, im.getpixel((3, 3)))
    diff = ImageChops.difference(im, bg).convert("L").point(lambda v: 255 if v > 28 else 0)
    S = 4  # work at 1/4 scale; dilate so parts of one view merge but separate views stay apart
    small = diff.resize((W // S, H // S), Image.BOX).point(lambda v: 255 if v > 20 else 0).filter(ImageFilter.MaxFilter(5))
    sw, sh = small.size; px = small.load()
    mask = [[px[x, y] > 0 for x in range(sw)] for y in range(sh)]
    comps = sorted(components(mask, 40), key=lambda c: -c["n"])
    issues = []
    if a.boxes:   # manual override: {"front": [x0,y0,x1,y1], ...} in sheet pixels, when views touch or are drawn out of order
        bx = json.loads(open(a.boxes).read() if os.path.exists(a.boxes) else a.boxes)
        comps = [{"n": 0, "box": tuple(v), "pts": None, "name": k} for k, v in bx.items()]
        if sorted(bx) != sorted(VIEWS): out_line({"result": "FAIL", "error": f"--boxes needs exactly {VIEWS}"}, 2)
    elif len(comps) < 6:
        out_line({"result": "FAIL", "error": f"found {len(comps)} separate views, need 6",
                  "hint": "views touch or one is missing: regenerate the sheet (gaps between views), or fix by hand-cropping into views/*.png",
                  "boxes": [c["box"] for c in comps]}, 1)
    if len(comps) > 6:
        issues.append(f"WARN {len(comps)} blobs; kept the 6 largest (dropped specks/text)")
    comps = comps[:6]
    for c in comps:
        if a.boxes: continue
        x0, y0, x1, y1 = c["box"]; c["box"] = (x0 * S, y0 * S, x1 * S, y1 * S)
        c["aspect"] = (x1 - x0) / max(1, (y1 - y0)); c["cx"] = (x0 + x1) / 2 * S; c["cy"] = (y0 + y1) / 2 * S
    names = {}
    if a.boxes:
        names = {c["name"]: c for c in comps}
    elif s["kind"] == "long":
        ends = sorted(comps, key=lambda c: c["aspect"])[:2]; longs = [c for c in comps if c not in ends]
        if min(c["aspect"] for c in longs) < 1.6 or max(c["aspect"] for c in ends) > 1.6:
            issues.append("WARN aspect split unclear: check that the end-on views were identified correctly")
        if min(e["cx"] for e in ends) < max(l["cx"] for l in longs) * 0.9:
            issues.append("WARN end views not in the right-hand column as asked")
        for n, c in zip(["right", "left", "top", "bottom"], sorted(longs, key=lambda c: c["cy"])): names[n] = c
        for n, c in zip(["front", "back"], sorted(ends, key=lambda c: c["cy"])): names[n] = c
    else:
        rows = sorted(comps, key=lambda c: c["cy"]); top, bot = rows[:3], rows[3:]
        for n, c in zip(["front", "right", "back"], sorted(top, key=lambda c: c["cx"])): names[n] = c
        for n, c in zip(["left", "top", "bottom"], sorted(bot, key=lambda c: c["cx"])): names[n] = c
    vd = os.path.join(s["out"], "views"); os.makedirs(vd, exist_ok=True)
    pad = 24; files = {}; crops = {}
    for n in VIEWS:
        x0, y0, x1, y1 = names[n]["box"]
        if names[n]["pts"] is None:   # manual box: crop exactly, no padding (boxes are drawn by hand)
            crops[n] = im.crop((x0, y0, x1, y1)); continue
        # keep only this view's own pixels (neighbouring views can poke into the padded box)
        own = Image.new("L", (sw, sh), 0); op = own.load()
        for (px_, py_) in names[n]["pts"]: op[px_, py_] = 255
        own = own.filter(ImageFilter.MaxFilter(3)).resize((W, H), Image.NEAREST)
        solo = Image.composite(im, Image.new("RGB", im.size, (255, 255, 255)), own)
        crops[n] = solo.crop((max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad)))
        if min(crops[n].size) < 64: issues.append(f"WARN {n} view only {crops[n].size} px: low detail for Tripo")
    # one shared square canvas at native scale: every view keeps the same pixels-per-unit (Tripo needs equal scale)
    side = max(max(c.size) for c in crops.values())
    for n, crop in crops.items():
        canvas = Image.new("RGB", (side, side), (255, 255, 255))
        canvas.paste(crop, ((side - crop.width) // 2, (side - crop.height) // 2))
        p = os.path.join(vd, f"{n}.png"); canvas.save(p); files[n] = p
    tm = TRIPO_MAP[s["kind"]]
    tripo = {slot: files[v] for slot, v in tm.items()}
    qa = {v: files[v] for v in VIEWS if v not in tm.values()}
    # labelled check sheet so a human/vision pass can confirm the mapping at a glance
    from PIL import ImageDraw
    cs = Image.new("RGB", (6 * 260, 300), "white"); d = ImageDraw.Draw(cs)
    for i, v in enumerate(VIEWS):
        cs.paste(Image.open(files[v]).resize((250, 250)), (i * 260 + 5, 5))
        slot = next((k for k, vv in tm.items() if vv == v), "QA only")
        d.text((i * 260 + 8, 262), f"{v}  ->  tripo:{slot}", fill="black")
    cs.save(os.path.join(s["out"], "views_check.png"))
    json.dump({"views": files, "tripo_inputs": tripo, "qa_views": qa}, open(os.path.join(s["out"], "views.json"), "w"), indent=1)
    out_line({"result": "WARN" if issues else "PASS", "issues": issues, "views": files, "tripo_inputs": tripo,
              "qa_views": qa, "check_sheet": os.path.join(s["out"], "views_check.png"),
              "next_actions": [f"look at views_check.png: each label must match the view; then refsheet.py tripo {a.spec}"]})


# ---------------------------------------------------------------- tripo
TBASE = "https://openapi.tripo3d.ai/v3"


def tkey():
    k = os.environ.get("TRIPO_API_KEY")
    if not k: out_line({"result": "FAIL", "error": "TRIPO_API_KEY not set: source tools/load_keys.sh"}, 2)
    return k


def tsend(req):
    for i in range(4):
        try:
            with urllib.request.urlopen(req, timeout=180) as r: d = json.load(r)
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")[:500]
            if e.code in (429, 500, 502, 503, 504) and i < 3: time.sleep(10 * (i + 1)); continue
            out_line({"result": "FAIL", "error": f"Tripo {e.code}: {msg}"}, 3 if "credit" in msg.lower() else 1)
        if d.get("code", 0) != 0: out_line({"result": "FAIL", "error": json.dumps(d)[:500]}, 1)
        return d.get("data", d)


def tapi(method, path, body=None):
    return tsend(urllib.request.Request(TBASE + path, data=json.dumps(body).encode() if body is not None else None,
                 method=method, headers={"Authorization": "Bearer " + tkey(), "Content-Type": "application/json"}))


def tupload(path):
    b = uuid.uuid4().hex; ct = mimetypes.guess_type(path)[0] or "image/png"
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{os.path.basename(path)}\"\r\n"
            f"Content-Type: {ct}\r\n\r\n").encode() + open(path, "rb").read() + f"\r\n--{b}--\r\n".encode()
    return tsend(urllib.request.Request(TBASE + "/files", data=body, method="POST", headers={
        "Authorization": "Bearer " + tkey(), "Content-Type": "multipart/form-data; boundary=" + b}))["file_token"]


def cmd_tripo(a):
    s = load_spec(a.spec)
    vj = os.path.join(s["out"], "views.json")
    if not os.path.exists(vj): out_line({"result": "FAIL", "error": "run split first"}, 2)
    tin = json.load(open(vj))["tripo_inputs"]
    inputs = [{slot: tupload(tin[slot])} for slot in ("front", "left", "back", "right")]
    body = {"inputs": inputs, "model": a.model, "texture": True, "pbr": True, "texture_quality": "detailed",
            "geometry_quality": "detailed", "texture_alignment": "original_image"}
    if a.face_limit: body["face_limit"] = a.face_limit
    tid = tapi("POST", "/generation/multiview-to-model", body)["task_id"]
    td = os.path.join(s["out"], "tripo"); os.makedirs(td, exist_ok=True)
    open(os.path.join(td, "task_id.txt"), "w").write(tid + "\n")
    t0 = time.time()
    while True:
        t = tapi("GET", f"/tasks/{tid}")
        if t.get("status") in ("success", "failed", "cancelled", "banned", "expired"): break
        print(f"tripo {tid[:8]} {t.get('status')} {t.get('progress', 0)}%", file=sys.stderr, flush=True)
        if time.time() - t0 > 3600: out_line({"result": "FAIL", "error": "timeout", "task_id": tid}, 1)
        time.sleep(8)
    json.dump(t, open(os.path.join(td, "task.json"), "w"), indent=1)
    if t["status"] != "success": out_line({"result": "FAIL", "task_id": tid, "status": t["status"], "error": t.get("error_message")}, 1)
    got = []
    for k, u in (t.get("output") or {}).items():
        if isinstance(u, str) and u.startswith("http"):
            ext = os.path.splitext(u.split("?")[0])[1] or ".bin"
            p = os.path.join(td, {"model_url": "model", "pbr_model_url": "pbr_model", "rendered_image_url": "render"}.get(k, k.replace("_url", "")) + ext)
            with urllib.request.urlopen(u, timeout=300) as r: open(p, "wb").write(r.read())
            got.append(p)
    out_line({"result": "PASS", "task_id": tid, "credits": t.get("credits_consumed"), "files": got,
              "next_actions": ["render the model from top and bottom and compare with views/top.png + views/bottom.png"]})


def main():
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("sheet"); p.add_argument("spec"); p.add_argument("--quality", default="medium")
    p.add_argument("--model", default="gpt-image-2"); p.add_argument("--candidates", type=int, default=1)
    p = sp.add_parser("split"); p.add_argument("spec"); p.add_argument("--sheet")
    p.add_argument("--boxes", help='JSON file or string {"front":[x0,y0,x1,y1],...} for all six views (manual split)')
    p = sp.add_parser("tripo"); p.add_argument("spec"); p.add_argument("--face-limit", type=int)
    p.add_argument("--model", default="v3.1-20260211")
    p = sp.add_parser("prompt"); p.add_argument("spec")
    a = ap.parse_args()
    if a.cmd == "prompt": print(prompt_for(load_spec(a.spec))); return
    {"sheet": cmd_sheet, "split": cmd_split, "tripo": cmd_tripo}[a.cmd](a)


if __name__ == "__main__":
    main()
