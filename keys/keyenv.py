#!/usr/bin/env python3
"""Python side of keys/load_keys.sh: load Games/api.env into os.environ without printing a value.

    sys.path.insert(0, "<Games>/_tools/keys"); import keyenv
    keyenv.load(["TRIPO_API_KEY"])          # or keyenv.load() for every name; returns the NAMES loaded
    keyenv.require("OPENAI_API_KEY")        # value from env (loading api.env if needed) or SystemExit naming the key

CLI (names only, never values):  python3 keyenv.py names | check NAME... | selftest
Env: GAMES_API_ENV overrides the file path. Existing environment values win over the file (same as sourcing first).
Merged from Fly Another Day/tools/model_pipeline.py keys() (partition on '=', strip quotes).
"""
import json, os, sys, tempfile

GAMES = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def env_file():
    return os.environ.get("GAMES_API_ENV") or os.path.join(GAMES, "api.env")


def parse(path=None):
    """{NAME: value}. Callers must never print the values."""
    out = {}
    p = path or env_file()
    if not os.path.exists(p):
        return out
    with open(p) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, _, val = line.partition("=")
            name = name.replace("export ", "").strip()
            if not name.replace("_", "").isalnum() or name[0].isdigit():
                continue
            out[name] = val.strip().strip("\"'")
    return out


def load(names=None, path=None, override=False):
    got = []
    for k, v in parse(path).items():
        if names and k not in names:
            continue
        if override or not os.environ.get(k):
            os.environ[k] = v
        got.append(k)
    return got


def require(name):
    if not os.environ.get(name):
        load([name])
    v = os.environ.get(name)
    if not v:
        raise SystemExit(f"{name} not set: add it to Games/api.env or `source ../_tools/keys/load_keys.sh`")
    return v


def _selftest():
    d = tempfile.mkdtemp()
    p = os.path.join(d, "api.env")
    with open(p, "w") as f:
        f.write("# c\nFOO_KEY=\"abc\"\nexport BAR_KEY = 'xyz'\nbad line\n9X=1\nEMPTY=\n")
    os.environ.pop("FOO_KEY", None); os.environ.pop("BAR_KEY", None)
    ok = parse(p) == {"FOO_KEY": "abc", "BAR_KEY": "xyz", "EMPTY": ""}
    got = load(["FOO_KEY"], p)
    ok = ok and got == ["FOO_KEY"] and os.environ.get("FOO_KEY") == "abc" and "BAR_KEY" not in os.environ
    os.environ.pop("FOO_KEY", None)
    return ok


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "names"
    if cmd == "names":
        print(json.dumps({"result": "PASS", "file": env_file(), "names": sorted(parse()), "problems": [], "next_actions": []}))
    elif cmd == "check":
        d = parse(); miss = [n for n in sys.argv[2:] if not (os.environ.get(n) or d.get(n))]
        print(json.dumps({"result": "FAIL" if miss else "PASS", "problems": [
            {"code": "KEY_MISSING", "where": n, "detail": f"{n} is not set in env or api.env",
             "fix": f"add {n}=... to Games/api.env (Mitch)"} for n in miss], "next_actions": []}))
        sys.exit(1 if miss else 0)
    elif cmd == "selftest":
        ok = _selftest()
        print(json.dumps({"result": "PASS" if ok else "FAIL", "problems": [], "next_actions": []}))
        sys.exit(0 if ok else 1)
    else:
        print(__doc__); sys.exit(2)
