#!/usr/bin/env python3
"""Write design/playstore/products.json (input of play_api.py products) from the iOS .storekit file, so both stores
share ONE product list (same ids, types, names, USD prices). ONE JSON object on stdout.

    python3 ../_tools/store/storekit_products.py ios/App/Game.storekit [--out design/playstore/products.json]
            [--descriptions desc.json] [--package com.example.game] [--expect 50] [--dry-run]

Descriptions: the StoreKit localization description by default (a trailing "(Category)" is cut off and kept as
"category"); --descriptions JSON overrides: {"exact": {"<id or last id part>": "text"},
"prefix": {"uniform_": "{name} uniform for your whole squad"}} ({name} = display name).
Play limits checked: title <= 55, description <= 200. Generalised from Go Commando/tools/playstore/products.py
(whose describe() table becomes that game's desc.json).
"""
import argparse, json, os, re, sys


def describe(pid, name, sk_desc, rules):
    s = pid.split(".")[-1]
    ex = rules.get("exact", {})
    if pid in ex or s in ex:
        return ex.get(pid, ex.get(s))
    for pre, tpl in rules.get("prefix", {}).items():
        if s.startswith(pre):
            return tpl.format(name=name, id=s)
    return re.sub(r"\s*\([^)]*\)\s*$", "", sk_desc).strip() or name


def convert(sk, rules):
    out, probs = [], []
    prods = list(sk.get("products", []))
    for g in sk.get("subscriptionGroups", []):
        for sub in g.get("subscriptions", []):
            probs.append({"code": "SUBSCRIPTION_SKIPPED", "where": sub.get("productID"), "detail": "subscriptions are not one-time products",
                          "fix": "create subscriptions separately"})
    for p in prods:
        loc = (p.get("localizations") or [{}])[0]
        pid, name, d = p["productID"], loc.get("displayName", p.get("referenceName", "")), loc.get("description", "")
        m = re.search(r"\(([^)]*)\)\s*$", d)
        item = {"id": pid, "type": "consumable" if p.get("type") == "Consumable" else "non_consumable", "title": name,
                "description": describe(pid, name, d, rules), "price_usd": str(p["displayPrice"]),
                "price_micros_usd": int(round(float(p["displayPrice"]) * 1_000_000))}
        if m:
            item["category"] = m.group(1)
        if len(item["title"]) > 55 or len(item["description"]) > 200:
            probs.append({"code": "TOO_LONG", "where": pid, "detail": f"title {len(item['title'])}/55, description {len(item['description'])}/200",
                          "fix": "shorten via --descriptions or the StoreKit name"})
        out.append(item)
    return out, probs


def main():
    if sys.argv[1:2] == ["selftest"]:
        sk = {"products": [{"productID": "com.x.uniform_gold", "type": "NonConsumable", "displayPrice": "1.99",
                            "localizations": [{"displayName": "Gold", "description": "Gold uniform (Uniforms)"}]},
                           {"productID": "com.x.coins", "type": "Consumable", "displayPrice": "0.99",
                            "localizations": [{"displayName": "Coins", "description": "A pile of coins (Coins)"}]}]}
        out, probs = convert(sk, {"prefix": {"uniform_": "{name} uniform for your whole squad"}})
        ok = out[0]["description"] == "Gold uniform for your whole squad" and out[1]["description"] == "A pile of coins" \
            and out[1]["type"] == "consumable" and out[0]["category"] == "Uniforms" and out[1]["price_micros_usd"] == 990000
        print(json.dumps({"result": "PASS" if ok else "FAIL", "problems": probs, "next_actions": []})); sys.exit(0 if ok else 1)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("storekit"); ap.add_argument("--out", default="design/playstore/products.json")
    ap.add_argument("--descriptions"); ap.add_argument("--package"); ap.add_argument("--expect", type=int)
    ap.add_argument("--language", default="en-US"); ap.add_argument("--dry-run", action="store_true")
    try:
        a = ap.parse_args()
        sk = json.load(open(a.storekit))
        rules = json.load(open(a.descriptions)) if a.descriptions else {}
    except (SystemExit, OSError, ValueError) as e:
        print(json.dumps({"result": "FAIL", "problems": [{"code": "BAD_INPUT", "where": "args", "detail": str(e), "fix": "see --help"}],
                          "next_actions": []})); sys.exit(2)
    out, probs = convert(sk, rules)
    if a.expect is not None and len(out) != a.expect:
        probs.append({"code": "COUNT", "where": a.storekit, "detail": f"{len(out)} products, expected {a.expect}", "fix": "check the StoreKit file"})
    fails = [p for p in probs if p["code"] != "SUBSCRIPTION_SKIPPED"]
    if not a.dry_run and not fails:
        doc = {"package": a.package, "source": a.storekit, "language": a.language, "count": len(out), "products": out}
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w") as f:
            json.dump(doc, f, indent=2); f.write("\n")
    print(json.dumps({"result": "FAIL" if fails else ("WARN" if probs else "PASS"), "problems": probs,
                      "next_actions": [] if fails else ["python3 ../_tools/store/play_api.py products --dry-run"],
                      "count": len(out), "out": None if a.dry_run or fails else a.out}, indent=1))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
