#!/usr/bin/env python3
"""Create IAPs in App Store Connect from a .storekit file (idempotent). Never prints secrets.
usage: asc_iap_example.py [--only id_suffix,...] [--dry]"""
import base64, glob, json, os, subprocess, sys, tempfile, time, urllib.request, urllib.error

GAMES = os.environ.get("GAMES_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STOREKIT = os.environ.get("STOREKIT_PATH", os.path.join(GAMES, "MyGame/ios/MyGameApp/MyGame.storekit"))
BUNDLE = os.environ.get("ASC_BUNDLE_ID", "com.example.mygame")
API = "https://api.appstoreconnect.apple.com"

env = {}
for line in open(f"{GAMES}/api.env"):
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.strip().split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
ISS, KID = env["ASC_ISSUER_ID"], env["ASC_KEY_ID"]
KEY = (glob.glob(f"{GAMES}/AuthKey_{KID}.p8") or glob.glob(f"{GAMES}/AuthKey_*.p8"))[0]

def b64(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

def der_to_raw(der):
    # SEQUENCE { INTEGER r, INTEGER s }
    i = 2 if der[1] < 0x80 else 2 + (der[1] & 0x7F)
    out = b""
    for _ in range(2):
        assert der[i] == 0x02; ln = der[i + 1]; v = der[i + 2:i + 2 + ln]; i += 2 + ln
        out += v.lstrip(b"\x00").rjust(32, b"\x00")
    return out

_tok = [None, 0]
def token():
    if _tok[0] and time.time() < _tok[1] - 60: return _tok[0]
    now = int(time.time())
    h = b64(json.dumps({"alg": "ES256", "kid": KID, "typ": "JWT"}).encode())
    p = b64(json.dumps({"iss": ISS, "iat": now, "exp": now + 1100, "aud": "appstoreconnect-v1"}).encode())
    msg = f"{h}.{p}".encode()
    sig = subprocess.run(["openssl", "dgst", "-sha256", "-sign", KEY], input=msg, capture_output=True, check=True).stdout
    _tok[0], _tok[1] = f"{h}.{p}.{b64(der_to_raw(sig))}", now + 1100
    return _tok[0]

def call(method, path, body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                t = r.read(); return json.loads(t) if t else {}
        except urllib.error.HTTPError as e:
            t = e.read().decode()
            if e.code == 429 or e.code >= 500: time.sleep(3 * (attempt + 1)); continue
            raise RuntimeError(f"{method} {path} -> {e.code}: {t[:600]}")
    raise RuntimeError(f"{method} {path} failed after retries")

def get_all(path):
    out = []
    while path:
        r = call("GET", path); out += r.get("data", [])
        nxt = r.get("links", {}).get("next"); path = nxt.replace(API, "") if nxt else None
    return out

WEAP = {"rifle": "Rifle", "mg": "Machine Gun", "flamer": "Flamer", "rocket": "Rocket Launcher"}
def describe(pid, name):
    s = pid.split(".")[-1]
    fixed = {
        "commander_pack": "No ads, 5,000 coins + Gold Thunder uniform",
        "recruit_bundle": "3,000 coins, 5 grenades + Recruit uniform",
        "hero_doc": "Medic hero who revives fallen soldiers",
        "hero_blaze": "Minigun hero who shreds whole waves",
        "hero_ace": "Sharpshooter hero who marks elite targets",
        "hero_sparky": "Engineer hero who wrecks enemy defenses",
        "crate_small": "1,500 coins for upgrades",
        "crate_field": "5,000 coins for upgrades",
        "crate_big": "9,000 coins for upgrades",
    }
    if s in fixed: return fixed[s]
    if s.startswith("uniform_"): return f"{name} uniform for your whole squad"
    if s.startswith("grenade_"): return f"{name} grenade skin"
    if s.startswith("tracer_"): return f"{name} for your squad" if name.endswith("Rounds") else f"{name} tracer rounds for your squad"
    if s.startswith("banner_"): return f"{name} squad banner"
    if s.startswith("pose_"): return f"{name} victory pose"
    if s.startswith("sting_"): return f"{name} promotion sound sting"
    if s.startswith("skin_"): return f"{name.split()[0]} skin for your {WEAP[s.split('_')[1]]}"
    raise ValueError(pid)

def main():
    dry = "--dry" in sys.argv
    only = None
    if "--only" in sys.argv: only = set(sys.argv[sys.argv.index("--only") + 1].split(","))
    prods = json.load(open(STOREKIT))["products"]
    if only: prods = [p for p in prods if p["productID"].split(".")[-1] in only]
    apps = call("GET", f"/v1/apps?filter[bundleId]={BUNDLE}")["data"]
    app_id = apps[0]["id"]; print("app", apps[0]["attributes"]["name"], app_id)
    existing = {d["attributes"]["productId"]: d for d in get_all(f"/v1/apps/{app_id}/inAppPurchasesV2?limit=200")}
    print("existing IAPs:", len(existing))
    terr = [t["id"] for t in get_all("/v1/territories?limit=200")]
    for p in prods:
        pid, name, price = p["productID"], p["localizations"][0]["displayName"], p["displayPrice"]
        typ = "CONSUMABLE" if p["type"] == "Consumable" else "NON_CONSUMABLE"
        desc = describe(pid, name)
        assert len(name) <= 30 and len(desc) <= 55, (pid, name, desc)
        if dry: print("DRY", pid, typ, price, "|", name, "|", desc); continue
        if pid in existing:
            iid = existing[pid]["id"]; print("exists", pid)
        else:
            iid = call("POST", "/v2/inAppPurchases", {"data": {"type": "inAppPurchases",
                "attributes": {"name": name, "productId": pid, "inAppPurchaseType": typ, "familySharable": False},
                "relationships": {"app": {"data": {"type": "apps", "id": app_id}}}}})["data"]["id"]
            print("created", pid)
        locs = call("GET", f"/v2/inAppPurchases/{iid}/inAppPurchaseLocalizations")["data"]
        if not any(l["attributes"]["locale"] == "en-US" for l in locs):
            call("POST", "/v1/inAppPurchaseLocalizations", {"data": {"type": "inAppPurchaseLocalizations",
                "attributes": {"locale": "en-US", "name": name, "description": desc},
                "relationships": {"inAppPurchaseV2": {"data": {"type": "inAppPurchases", "id": iid}}}}})
        pts = get_all(f"/v2/inAppPurchases/{iid}/pricePoints?filter[territory]=USA&limit=200")
        pp = [x for x in pts if x["attributes"]["customerPrice"] in (price, price + "0")]
        if not pp: raise RuntimeError(f"no USA price point {price} for {pid}")
        try:
            call("POST", "/v1/inAppPurchasePriceSchedules", {"data": {"type": "inAppPurchasePriceSchedules",
                "relationships": {"inAppPurchase": {"data": {"type": "inAppPurchases", "id": iid}},
                                  "baseTerritory": {"data": {"type": "territories", "id": "USA"}},
                                  "manualPrices": {"data": [{"type": "inAppPurchasePrices", "id": "${p0}"}]}}},
                "included": [{"type": "inAppPurchasePrices", "id": "${p0}", "attributes": {"startDate": None},
                              "relationships": {"inAppPurchasePricePoint": {"data": {"type": "inAppPurchasePricePoints", "id": pp[0]["id"]}}}}]})
        except RuntimeError as e:
            print("  price:", str(e)[:200])
        try:
            call("POST", "/v1/inAppPurchaseAvailabilities", {"data": {"type": "inAppPurchaseAvailabilities",
                "attributes": {"availableInNewTerritories": True},
                "relationships": {"inAppPurchase": {"data": {"type": "inAppPurchases", "id": iid}},
                                  "availableTerritories": {"data": [{"type": "territories", "id": t} for t in terr]}}}})
        except RuntimeError as e:
            print("  availability:", str(e)[:200])
        print("  ok", typ, "$" + price, "|", name, "|", desc)

if __name__ == "__main__":
    main()
