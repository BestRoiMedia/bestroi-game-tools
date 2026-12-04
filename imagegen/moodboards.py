#!/usr/bin/env python3
"""Art-direction mood boards from a JSON spec: every style x every shot, one gen_image.py call each. AI-facing JSON.

    python3 ../_tools/imagegen/moodboards.py example > art/moodboard/spec.json
    python3 ../_tools/imagegen/moodboards.py run art/moodboard/spec.json --dry-run          # list calls, spend nothing
    python3 ../_tools/imagegen/moodboards.py run art/moodboard/spec.json --max-calls 6 [--only A] [--jobs 3]
    python3 ../_tools/imagegen/moodboards.py selftest

Spec: {"out": "art/moodboard", "size": "1536x1024", "quality": "medium", "common": "...",
       "template": "{style} {prompt} {common}",           # optional; how the three parts are joined
       "styles": {"A": "STYLE A ...", "B": "..."},
       "shots": [{"name": "street", "prompt": "Gameplay screenshot: ...", "size": "1536x1024"}]}
Files: OUT/<style>_<shot>.png (+ .log). Existing files are skipped (no re-spend) unless --force.
Guardrail: a real run needs --max-calls >= the number of calls it would make (Mitch's cost rule: cap every job);
calls go through gen_image.py, so they are logged to the ledger and count toward its --budget.
Replaces Borough/tools/moodboards.sh and Grimwood Manors/tools/moodboards.sh (same A/B/C x shots pattern, prompts
hard-coded in bash and run as unbounded background jobs).
"""
import argparse, concurrent.futures as cf, json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
GEN = os.path.join(HERE, "gen_image.py")

EXAMPLE = {
    "out": "art/moodboard", "size": "1536x1024", "quality": "medium",
    "common": "Original game, original characters, not based on any existing game or franchise. No text, no logos, no watermarks.",
    "template": "{style} {prompt} {common}",
    "styles": {"A": "STYLE A 'Storybook Gothic': soft painted storybook illustration, gentle gouache textures.",
               "B": "STYLE B 'Ink & Candy': bold thick black outlines, flat saturated colours with one cel-shade step."},
    "shots": [{"name": "gameplay", "prompt": "Landscape 16:9 side-view 2D platformer gameplay screenshot of one room."},
              {"name": "heroes", "prompt": "Character lineup on a plain dark background.", "size": "1536x1024"}],
}


def out_json(result, problems=(), next_actions=(), code=None, **kw):
    d = {"result": result, "problems": list(problems), "next_actions": list(next_actions)}
    d.update(kw)
    print(json.dumps(d, indent=1))
    sys.exit(code if code is not None else (0 if result in ("PASS", "WARN") else 1))


def plan(spec, only=None):
    tpl = spec.get("template", "{style} {prompt} {common}")
    calls = []
    for sid, style in spec["styles"].items():
        if only and sid not in only:
            continue
        for shot in spec["shots"]:
            prompt = tpl.format(style=style, prompt=shot["prompt"], common=spec.get("common", "")).strip()
            calls.append({"style": sid, "shot": shot["name"],
                          "out": os.path.join(spec.get("out", "art/moodboard"), f"{sid}_{shot['name']}.png"),
                          "size": shot.get("size", spec.get("size", "1536x1024")),
                          "quality": shot.get("quality", spec.get("quality", "medium")), "prompt": prompt})
    return calls


def run_one(c, ledger, python):
    cmd = [python, GEN, c["out"], c["prompt"], "--size", c["size"], "--quality", c["quality"],
           "--purpose", f"moodboard {c['style']}_{c['shot']}"]
    if ledger:
        cmd += ["--ledger", ledger]
    r = subprocess.run(cmd, capture_output=True, text=True)
    with open(c["out"] + ".log", "w") as f:
        f.write(r.stdout + r.stderr)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"result": "FAIL", "problems": [{"code": "NO_JSON", "where": c["out"], "detail": r.stderr[-300:], "fix": "see .log"}]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("example"); sp.add_parser("selftest")
    r = sp.add_parser("run")
    r.add_argument("spec"); r.add_argument("--dry-run", action="store_true"); r.add_argument("--max-calls", type=int)
    r.add_argument("--only", nargs="*"); r.add_argument("--jobs", type=int, default=3); r.add_argument("--force", action="store_true")
    r.add_argument("--ledger", default=None, help="passed to gen_image.py (default: its art/calls.jsonl)")
    try:
        a = ap.parse_args()
    except SystemExit as e:
        sys.exit(2 if e.code else 0)
    if a.cmd == "example":
        print(json.dumps(EXAMPLE, indent=1)); return
    if a.cmd == "selftest":
        calls = plan(EXAMPLE)
        ok = len(calls) == 4 and calls[0]["out"].endswith("A_gameplay.png") and calls[0]["prompt"].startswith("STYLE A") \
            and "No text" in calls[0]["prompt"] and len(plan(EXAMPLE, ["B"])) == 2
        out_json("PASS" if ok else "FAIL", checks={"plan": ok}, paid_calls=0)
    try:
        spec = json.load(open(a.spec))
        calls = plan(spec, a.only)
    except (OSError, ValueError, KeyError) as e:
        out_json("FAIL", [{"code": "BAD_SPEC", "where": a.spec, "detail": str(e), "fix": "see `moodboards.py example`"}], code=2)
    todo = [c for c in calls if a.force or not os.path.exists(c["out"])]
    skipped = [c["out"] for c in calls if c not in todo]
    if a.dry_run:
        out_json("PASS", [], [f"moodboards.py run {a.spec} --max-calls {len(todo)}"], dry_run=True, would_call=len(todo),
                 skipped_existing=skipped, calls=[{k: c[k] for k in ("out", "size", "quality")} | {"prompt": c["prompt"][:160]} for c in todo],
                 paid_calls=0)
    if a.max_calls is None or a.max_calls < len(todo):
        out_json("FAIL", [{"code": "NEEDS_CAP", "where": a.spec, "detail": f"this run makes {len(todo)} paid image calls; --max-calls is {a.max_calls}",
                           "fix": f"pass --max-calls {len(todo)} (or fewer styles with --only) once the spend is intended"}], paid_calls=0)
    os.makedirs(spec.get("out", "art/moodboard"), exist_ok=True)
    py = sys.executable or "python3"
    with cf.ThreadPoolExecutor(max(1, a.jobs)) as ex:
        res = list(ex.map(lambda c: (c, run_one(c, a.ledger, py)), todo))
    probs = [p for _, r_ in res for p in r_.get("problems", [])]
    paid = sum(r_.get("paid_calls", 0) for _, r_ in res)
    made = [c["out"] for c, r_ in res if r_.get("result") == "PASS"]
    out_json("FAIL" if probs else "PASS", probs, ["look at every board image before showing Mitch",
                                                 "python3 ../_tools/sheets/contact_sheet.py --row 'A=art/moodboard/A_*.png' ... (side by side)"],
             made=made, skipped_existing=skipped, paid_calls=paid)


if __name__ == "__main__":
    main()
