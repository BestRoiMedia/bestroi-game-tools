#!/usr/bin/env python3
"""Shared Google Play Android Publisher v3 helper (stdlib + openssl RS256 service-account JWT). Never prints the key.
AI-facing: progress on stderr, ONE JSON object on stdout; exit 0 PASS, 1 FAIL, 2 bad input.

    python3 ../_tools/store/play_api.py check            [--config store.json | --package com.example.game]
    python3 ../_tools/store/play_api.py listing          [--dry-run]   # en-US text + icon + feature graphic + screenshots + contact
    python3 ../_tools/store/play_api.py upload [--track internal] [--dry-run]   # AAB -> testing track as a DRAFT release
    python3 ../_tools/store/play_api.py products [--only id1,id2] [--dry-run]   # one-time products from products.json
    python3 ../_tools/store/play_api.py example-config | selftest

Config (game's design/playstore/store.json by default; every key can be a flag):
  {"package": "com.example.game", "dir": "design/playstore", "aab": "android/app/build/outputs/bundle/release/app-release.aab",
   "contact_email": "support@bestroi.media", "contact_website": "https://bestroi.media", "release_name": "1.0",
   "release_notes": "First internal build.", "language": "en-US",
   "shots": {"phoneScreenshots": "phone", "sevenInchScreenshots": "tablet7", "tenInchScreenshots": "tablet10_land"}}
DIR holds listing.md (sections "## App name...", "## Short description...", "## Full description..."), icon_512.png,
feature_graphic_1024x500.png, screenshots/<set>/0*.png and products.json ({"products": [{id,title,description,price_usd}]}).
Key: $PLAY_SA_KEY, else Games/play-service-account.json (read privately, never printed).

Ground rules kept from Go Commando/tools/playstore/play_api.py: never production, never "send for review" (commit uses
changesNotSentForReview where Play allows; a never-published app keeps drafts), releases are DRAFT, products use the
NEW monetization API (oneTimeProducts; legacy inappproducts returns 403). Terms/declarations/review stay Mitch's clicks.
"""
import argparse, base64, glob, json, os, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request

GAMES = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HOST = "https://androidpublisher.googleapis.com"
ALLOWED_TRACKS = ("internal", "alpha", "beta")       # never production
DEFAULTS = {"dir": "design/playstore", "aab": "android/app/build/outputs/bundle/release/app-release.aab",
            "contact_email": "support@bestroi.media", "contact_website": "https://bestroi.media", "language": "en-US",
            "release_name": "1.0", "release_notes": "Internal test build.",
            "shots": {"phoneScreenshots": "phone", "sevenInchScreenshots": "tablet7", "tenInchScreenshots": "tablet10_land"}}
_tok = None
_urlopen = urllib.request.urlopen


def emit(result, problems=(), next_actions=(), code=None, **kw):
    d = {"result": result, "problems": list(problems), "next_actions": list(next_actions)}
    d.update(kw)
    print(json.dumps(d, indent=1))
    sys.exit(code if code is not None else (0 if result in ("PASS", "WARN") else 1))


def prob(code, where, detail, fix):
    return {"code": code, "where": where, "detail": detail, "fix": fix}


def log(m):
    print(m, file=sys.stderr, flush=True)


def token():
    global _tok
    if _tok:
        return _tok
    kp_src = os.environ.get("PLAY_SA_KEY") or os.path.join(GAMES, "play-service-account.json")
    if not os.path.exists(kp_src):
        emit("FAIL", [prob("KEY_MISSING", "PLAY_SA_KEY", "service-account JSON not found", "Mitch keeps it in Games/")], code=2)
    with open(kp_src) as f:
        d = json.load(f)
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    now = int(time.time())
    h = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    p = b64(json.dumps({"iss": d["client_email"], "scope": "https://www.googleapis.com/auth/androidpublisher",
                        "aud": d["token_uri"], "iat": now, "exp": now + 3600}).encode())
    fd, kp = tempfile.mkstemp(); os.close(fd); os.chmod(kp, 0o600)
    try:
        with open(kp, "w") as f:
            f.write(d["private_key"])
        sig = subprocess.run(["openssl", "dgst", "-sha256", "-sign", kp], input=f"{h}.{p}".encode(),
                             capture_output=True, check=True).stdout
    finally:
        os.unlink(kp)
    body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                   "assertion": f"{h}.{p}.{b64(sig)}"}).encode()
    _tok = json.load(_urlopen(d["token_uri"], body))["access_token"]
    return _tok


class Play:
    def __init__(self, cfg):
        self.cfg = cfg
        self.api = f"{HOST}/androidpublisher/v3/applications/{cfg['package']}"
        self.up = f"{HOST}/upload/androidpublisher/v3/applications/{cfg['package']}"

    def call(self, method, url, body=None, data=None, ctype=None, params=None, timeout=600):
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        headers = {"Authorization": "Bearer " + token()}
        if body is not None:
            data = json.dumps(body).encode(); headers["Content-Type"] = "application/json"
        elif data is not None:
            headers["Content-Type"] = ctype or "application/octet-stream"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            r = _urlopen(req, timeout=timeout).read()
            return json.loads(r) if r else {}
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{method} {url.split('?')[0]} -> {e.code}: {e.read().decode()[:600]}")

    def edit(self):
        return self.call("POST", self.api + "/edits", {})["id"]

    def commit(self, eid):
        try:
            return self.call("POST", f"{self.api}/edits/{eid}:commit", params={"changesNotSentForReview": "true"})
        except RuntimeError as e:
            if "changesNotSentForReview must not be set" not in str(e):
                raise
            return self.call("POST", f"{self.api}/edits/{eid}:commit")


def listing_text(path):
    t = open(path).read()
    secs = {}
    for chunk in t.split("\n## ")[1:]:
        head, _, body = chunk.partition("\n")
        secs[head.strip().lower()] = body.strip()
    def sec(prefix):
        for k, v in secs.items():
            if k.startswith(prefix):
                return v
        raise KeyError(f"listing.md has no '## {prefix}...' section")
    title = sec("app name").split("\n")[0].strip()
    short = sec("short description").split("\n")[0].strip()
    full = sec("full description").strip()
    probs = [prob("TOO_LONG", n, f"{len(v)} > {lim} chars", "shorten it")
             for n, v, lim in (("title", title, 30), ("short", short, 80), ("full", full, 4000)) if len(v) > lim]
    return title, short, full, probs


def listing_plan(cfg):
    d = cfg["dir"]
    title, short, full, probs = listing_text(os.path.join(d, "listing.md"))
    images = {k: os.path.join(d, f) for k, f in (("icon", "icon_512.png"), ("featureGraphic", "feature_graphic_1024x500.png"))}
    probs += [prob("MISSING", p, f"{k} image missing", "build it (store/check_assets.py lists the sizes)")
              for k, p in images.items() if not os.path.exists(p)]
    shots = {k: sorted(glob.glob(os.path.join(d, "screenshots", folder, "0*.png")))[:8] for k, folder in cfg["shots"].items()}
    if not shots.get("phoneScreenshots"):
        probs.append(prob("MISSING", "phoneScreenshots", "no phone screenshots", "store/shots.py builds them"))
    return {"title": title, "short": short, "full_chars": len(full), "images": images, "shots": shots}, full, probs


def cmd_check(p):
    eid = p.edit()
    tracks = [(t["track"], [(r.get("status"), r.get("versionCodes")) for r in t.get("releases", [])])
              for t in p.call("GET", f"{p.api}/edits/{eid}/tracks").get("tracks", [])]
    langs = [l["language"] for l in p.call("GET", f"{p.api}/edits/{eid}/listings").get("listings", [])]
    bundles = [b.get("versionCode") for b in p.call("GET", f"{p.api}/edits/{eid}/bundles").get("bundles", [])]
    p.call("DELETE", f"{p.api}/edits/{eid}")
    emit("PASS", tracks=tracks, listings=langs, bundles=bundles)


def cmd_listing(p, cfg, dry):
    plan, full, probs = listing_plan(cfg)
    if probs or dry:
        emit("FAIL" if probs else "PASS", probs, [] if probs else ["rerun without --dry-run to upload (no review is requested)"],
             dry_run=dry, plan=plan)
    lang = cfg["language"]
    eid = p.edit()
    p.call("PUT", f"{p.api}/edits/{eid}/listings/{lang}", {"language": lang, "title": plan["title"],
                                                            "shortDescription": plan["short"], "fullDescription": full})
    p.call("PATCH", f"{p.api}/edits/{eid}/details", {"defaultLanguage": lang, "contactEmail": cfg["contact_email"],
                                                     "contactWebsite": cfg["contact_website"]})
    for kind, f in plan["images"].items():
        p.call("DELETE", f"{p.api}/edits/{eid}/listings/{lang}/{kind}")
        p.call("POST", f"{p.up}/edits/{eid}/listings/{lang}/{kind}", data=open(f, "rb").read(), ctype="image/png",
               params={"uploadType": "media"}); log(f"uploaded {kind}")
    for kind, files in plan["shots"].items():
        if not files:
            continue
        p.call("DELETE", f"{p.api}/edits/{eid}/listings/{lang}/{kind}")
        for f in files:
            p.call("POST", f"{p.up}/edits/{eid}/listings/{lang}/{kind}", data=open(f, "rb").read(), ctype="image/png",
                   params={"uploadType": "media"})
        log(f"uploaded {kind} {len(files)}")
    emit("PASS", next_actions=["Mitch reviews the listing in Play Console (nothing was sent for review)"],
         commit=p.commit(eid).get("id"), plan=plan)


def cmd_upload(p, cfg, track, dry):
    if track not in ALLOWED_TRACKS:
        emit("FAIL", [prob("TRACK_NOT_ALLOWED", track, "only testing tracks", "production releases are Mitch's call in Play Console")], code=2)
    if not os.path.exists(cfg["aab"]):
        emit("FAIL", [prob("MISSING", cfg["aab"], "AAB not found", "./gradlew bundleRelease first")], code=2)
    rel = {"name": cfg["release_name"], "status": "draft",
           "releaseNotes": [{"language": cfg["language"], "text": cfg["release_notes"]}]}
    if dry:
        emit("PASS", next_actions=["rerun without --dry-run"], dry_run=True, track=track, aab=cfg["aab"],
             aab_mb=round(os.path.getsize(cfg["aab"]) / 1e6, 1), release=rel)
    eid = p.edit()
    b = p.call("POST", f"{p.up}/edits/{eid}/bundles", data=open(cfg["aab"], "rb").read(),
               ctype="application/octet-stream", params={"uploadType": "media"}, timeout=1800)
    rel["versionCodes"] = [str(b["versionCode"])]
    p.call("PUT", f"{p.api}/edits/{eid}/tracks/{track}", {"track": track, "releases": [rel]})
    emit("PASS", next_actions=["Mitch rolls the draft out / sends for review himself"], version_code=b["versionCode"],
         track=track, commit=p.commit(eid).get("id"))


def product_body(pkg, prod, lang):
    return {"packageName": pkg, "productId": prod["id"],
            "listings": [{"languageCode": lang, "title": prod["title"], "description": prod["description"]}],
            "purchaseOptions": [{"purchaseOptionId": "buy", "buyOption": {"legacyCompatible": True},
                                 "regionalPricingAndAvailabilityConfigs": []}]}


def usd_price(s):
    units, _, rest = str(s).partition(".")
    return {"currencyCode": "USD", "units": units, "nanos": int(rest.ljust(9, "0")[:9] or 0)}


def cmd_products(p, cfg, only, dry):
    path = os.path.join(cfg["dir"], "products.json")
    if not os.path.exists(path):
        emit("FAIL", [prob("MISSING", path, "products.json missing", "store/storekit_products.py writes it from the .storekit file")], code=2)
    prods = json.load(open(path))["products"]
    if only:
        prods = [x for x in prods if x["id"] in only or x["id"].split(".")[-1] in only]
    probs = [prob("TOO_LONG", x["id"], "title > 55 or description > 200 chars", "shorten it")
             for x in prods if len(x["title"]) > 55 or len(x["description"]) > 200]
    if dry or probs:
        emit("FAIL" if probs else "PASS", probs, [], dry_run=dry, count=len(prods),
             products=[{k: x[k] for k in ("id", "title", "price_usd")} for x in prods],
             note="needs an AAB with the BILLING permission on a track first")
    done, fails = [], []
    for x in prods:
        try:
            body = product_body(cfg["package"], x, cfg["language"])
            conv = p.call("POST", f"{p.api}/pricing:convertRegionPrices", {"price": usd_price(x["price_usd"])})
            body["purchaseOptions"][0]["regionalPricingAndAvailabilityConfigs"] = [
                {"regionCode": r, "price": v["price"], "availability": "AVAILABLE"} for r, v in conv.get("convertedRegionPrices", {}).items()]
            body["regionsVersion"] = conv.get("regionVersion")
            other = conv.get("convertedOtherRegionsPrice")
            if other:
                body["purchaseOptions"][0]["newRegionsConfig"] = {"usdPrice": other["usdPrice"], "eurPrice": other["eurPrice"], "availability": "AVAILABLE"}
            p.call("PATCH", f"{p.api}/onetimeproducts/{x['id']}", body, params={
                "allowMissing": "true", "updateMask": "listings,purchaseOptions",
                "regionsVersion.version": conv.get("regionVersion", {}).get("version", "2025/03")})
            p.call("POST", f"{p.api}/oneTimeProducts/{x['id']}/purchaseOptions:batchUpdateStates", {"requests": [
                {"activatePurchaseOptionRequest": {"packageName": cfg["package"], "productId": x["id"], "purchaseOptionId": "buy"}}]})
            done.append(x["id"]); log(f"ok {x['id']}")
        except RuntimeError as e:
            fails.append(prob("PRODUCT_FAILED", x["id"], str(e)[:300], "fix and rerun (idempotent: PATCH allowMissing)"))
    emit("FAIL" if fails else "PASS", fails, [], created_or_updated=len(done), total=len(prods))


def load_cfg(a):
    cfg = dict(DEFAULTS)
    path = a.config or os.path.join(DEFAULTS["dir"], "store.json")
    if os.path.exists(path):
        cfg.update(json.load(open(path)))
    for k in ("package", "dir", "aab"):
        if getattr(a, k, None):
            cfg[k] = getattr(a, k)
    return cfg


def selftest():
    d = tempfile.mkdtemp()
    open(os.path.join(d, "listing.md"), "w").write("# x\n\n## App name (≤30): 9 chars\nPaw Stack\n\n## Short description (≤80)\n"
                                                   "Stack cute pets.\n\n## Full description (≤4000)\nLong text.\n")
    t, s, f, probs = listing_text(os.path.join(d, "listing.md"))
    body = product_body("com.x", {"id": "com.x.coins", "title": "Coins", "description": "d"}, "en-US")
    checks = {"listing_parse": (t, s, f) == ("Paw Stack", "Stack cute pets.", "Long text.") and not probs,
              "price": usd_price("4.99") == {"currencyCode": "USD", "units": "4", "nanos": 990000000},
              "product_body": body["purchaseOptions"][0]["buyOption"]["legacyCompatible"] is True,
              "no_production": "production" not in ALLOWED_TRACKS}
    bad = [k for k, v in checks.items() if not v]
    emit("FAIL" if bad else "PASS", [prob("SELFTEST", k, "failed", "see selftest()") for k in bad], checks=checks)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["check", "listing", "upload", "upload-internal", "products", "example-config", "selftest"])
    ap.add_argument("--config"); ap.add_argument("--package"); ap.add_argument("--dir"); ap.add_argument("--aab")
    ap.add_argument("--track", default="internal"); ap.add_argument("--only"); ap.add_argument("--dry-run", action="store_true")
    try:
        a = ap.parse_args()
    except SystemExit as e:
        sys.exit(2 if e.code else 0)
    if a.cmd == "selftest":
        selftest()
    if a.cmd == "example-config":
        print(json.dumps(dict(DEFAULTS, package="com.example.game"), indent=1)); return
    cfg = load_cfg(a)
    if not cfg.get("package"):
        emit("FAIL", [prob("NO_PACKAGE", "config", "package name unknown", "add design/playstore/store.json or --package")], code=2)
    p = Play(cfg)
    try:
        if a.cmd == "check":
            cmd_check(p)
        elif a.cmd == "listing":
            cmd_listing(p, cfg, a.dry_run)
        elif a.cmd in ("upload", "upload-internal"):
            cmd_upload(p, cfg, a.track, a.dry_run)
        elif a.cmd == "products":
            cmd_products(p, cfg, set(a.only.split(",")) if a.only else None, a.dry_run)
    except (RuntimeError, KeyError, urllib.error.URLError) as e:
        emit("FAIL", [prob("API_ERROR", a.cmd, str(e)[:500], "read the error; the app record/terms may need Mitch in Play Console")])


if __name__ == "__main__":
    main()
