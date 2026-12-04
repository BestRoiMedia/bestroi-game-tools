#!/usr/bin/env python3
"""Find clips in the purchased animation library.
  find.py sword slash            every word must appear in the pack, clip name, folder or kind
  find.py reload --pack Rifle_01 --kind "shoot / reload" --max 40 --json
  find.py --packs                list the packs
Prints one clip per line: seconds, kind, absolute path. Additive and non-humanoid clips are
left out unless --all is given. The clips are licensed: use them in our games and tools, never
train AI on them, never commit or push them."""
import argparse, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('words', nargs='*'); ap.add_argument('--pack'); ap.add_argument('--kind'); ap.add_argument('--max', type=int, default=25)
ap.add_argument('--all', action='store_true'); ap.add_argument('--json', action='store_true'); ap.add_argument('--packs', action='store_true')
ap.add_argument('--library', default=os.path.join(HERE, '..', '..', '_library', 'animations'))
a = ap.parse_args()
lib = os.path.abspath(a.library); path = os.path.join(lib, 'catalog.json')
if not os.path.exists(path): sys.exit(f'No catalog at {path}. Run build_catalog.py after exporting the library.')
cat = json.load(open(path))
if a.packs:
    for p in cat['packs']: print(f"{p['clips']:6,}  {p['pack']:28} {p['product']} ({p['seller'] or 'see Fab library'})")
    sys.exit()
want = [w.lower() for w in a.words]
pool = [c for c in cat['clips'] if (a.all or (c['humanoid'] and not c['additive'])) and (not a.pack or c['pack'].lower() == a.pack.lower())
        and (not a.kind or c['kind'] == a.kind)]
score = lambda c: sum(w in (c['id'] + ' ' + c['kind']).lower() for w in want)
hits = [c for c in pool if score(c) == len(want)]
partial = False
if not hits and len(want) > 1:
    # Nothing has every word: show the clips that have the most of them.
    best = max((score(c) for c in pool), default=0)
    hits = [c for c in pool if best and score(c) == best]
    partial = bool(hits)
shown = hits[:a.max]
if a.json:
    print(json.dumps({'total': len(hits), 'partial_match': partial, 'clips': [dict(c, path=os.path.join(lib, c['file'])) for c in shown]}, indent=1))
else:
    for c in shown: print(f"{c['seconds']:7.2f}s  {c['kind']:16} {os.path.join(lib, c['file'])}")
    if partial: print('No clip has every word; these have the most of them. Packs name things differently (attack, not slash).', file=sys.stderr)
    print(f"{len(hits):,} match" + ('' if len(hits) == 1 else 'es') + (f', showing {len(shown)}' if len(hits) > len(shown) else ''), file=sys.stderr)
