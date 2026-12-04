#!/usr/bin/env python3
"""House Opener: turn bought house shells into enterable, game-ready houses (AI-facing CLI).

One JSON verdict on stdout. Exit 0 = PASS/WARN, 1 = FAIL, 2 = bad input / tool error.

  house_opener.py analyze SRC.fbx [--out DIR]                      structure, openings, plan PNG
  house_opener.py open SRC.fbx --out OUT [--kit KIT.json] [--assets ROOT ...] [--layout L.json]
                  [--door X,Y] [--upper auto|seal|stair] [--garage closed|none] [--rooms N] [--seed N]
  house_opener.py game-ready OUT [--budget lod0=90000,lod1=30000,lod2=8000] [--name House_B]
  house_opener.py check OUT                                        clearance, walkability, leaks, z-fight ...
  house_opener.py eyes OUT [--assets ROOT ...] [--wear worn]       EEVEE renders + contact sheet + look_at
  house_opener.py review OUT --verdict PASS|FAIL --note "..."      record Claude's visual judgement
  house_opener.py build SRC.fbx --out OUT [open options]           open + game-ready + check + eyes
  house_opener.py extract PKG.unitypackage --out DIR [--filter RX] unpack an Asset Store package safely
  house_opener.py props --kit KIT.json --assets ROOT ... --out DIR render the kit's props (front = -Y)
  house_opener.py stage OUT --dest DIR [--existing-root GAME/Assets/<ShellPack>] [--atlas 9]
                                                                    Unity folder: FBX, Textures/, materials.json, house.json
  house_opener.py selftest                                          procedural box house PASS + planted FAILs

Player/creature clearances: --player-height 1.8 --player-radius 0.35 --creature-height 2.0 (doors are
sized from these: width >= max(1.0, 2r+0.3), height >= max(2.1, creature+0.1)).
"""
import argparse, json, os, subprocess, sys, tempfile, time, shutil, tarfile, re

HERE = os.path.dirname(os.path.abspath(__file__))
BLENDER = os.environ.get('BLENDER', '/Applications/Blender.app/Contents/MacOS/Blender')
DEFAULT_KIT = os.path.join(HERE, 'kits', 'appalachian_lived_in.json')


def emit(d, code=None):
    print(json.dumps(d, indent=1, default=str))
    if code is None:
        r = d.get('result', 'PASS')
        code = 0 if r in ('PASS', 'WARN') else (2 if r == 'ERROR' else 1)
    sys.exit(code)


def run_blender(job, timeout=3600):
    if not os.path.exists(BLENDER):
        emit({'result': 'ERROR', 'error': 'Blender not found at %s (set BLENDER=...)' % BLENDER}, 2)
    tmp = tempfile.mkdtemp(prefix='house_opener_')
    jp = os.path.join(tmp, 'job.json'); job['result'] = os.path.join(tmp, 'result.json')
    json.dump(job, open(jp, 'w'))
    t = time.time()
    p = subprocess.run([BLENDER, '-b', '--factory-startup', '-noaudio', '-P', os.path.join(HERE, 'blender', 'ho_main.py'), '--', jp],
                       capture_output=True, text=True, timeout=timeout)
    if not os.path.exists(job['result']):
        tail = (p.stdout + p.stderr)[-3000:]
        emit({'result': 'ERROR', 'error': 'Blender produced no result', 'log_tail': tail}, 2)
    res = json.load(open(job['result']))
    res['_blender_seconds'] = round(time.time() - t, 1)
    if 'error' in res:
        log = os.path.join(tmp, 'blender.log'); open(log, 'w').write(p.stdout + p.stderr)
        emit({'result': 'ERROR', 'cmd': job['cmd'], 'error': res['error'], 'traceback': res.get('traceback'), 'log': log}, 2)
    shutil.rmtree(tmp, ignore_errors=True)
    return res


def default_assets(src, extra):
    """Asset roots: --assets + env HOUSE_OPENER_ASSETS (colon separated) + the source's own pack root."""
    roots = list(extra or [])
    roots += [r for r in os.environ.get('HOUSE_OPENER_ASSETS', '').split(':') if r]
    if src:
        d = os.path.dirname(os.path.abspath(src))
        for _ in range(4):
            if os.path.isdir(os.path.join(d, 'Materials')):
                roots.append(d); break
            d = os.path.dirname(d)
    out = []
    for r in roots:
        r = os.path.abspath(os.path.expanduser(r))
        if os.path.isdir(r) and r not in out:
            out.append(r)
    return out


def opts_from(a):
    o = {}
    for k in ('player_height', 'player_radius', 'creature_height', 'door_width', 'door_height', 'floor_z', 'storey_h',
              'rooms', 'seed', 'upper', 'room_area'):
        v = getattr(a, k, None)
        if v is not None:
            o[k] = v
    return o


def status_path(out):
    return os.path.join(out, 'house_opener.json')


def load_status(out):
    p = status_path(out)
    return json.load(open(p)) if os.path.exists(p) else {}


def save_status(out, st):
    json.dump(st, open(status_path(out), 'w'), indent=1, default=str)

# --------------------------------------------------------------------------------------------- commands


def cmd_analyze(a):
    src = os.path.abspath(a.src)
    if not os.path.exists(src):
        emit({'result': 'ERROR', 'error': 'no such file ' + src}, 2)
    out = os.path.abspath(a.out) if a.out else None
    job = {'cmd': 'analyze', 'src': src, 'opts': opts_from(a)}
    if out:
        os.makedirs(out, exist_ok=True); job['plan_png'] = os.path.join(out, 'analyze_plan_raw.png')
    res = run_blender(job)
    warns = []
    if res['merged_shell']:
        warns.append('MERGED_SHELL: one mesh with %d materials; openings found by material + geometry heuristics' % len(res['materials']))
    if res['single_sided_walls']:
        warns.append('THIN_WALLS: walls are single planes; open adds a closed inner lining')
    if not res['door_candidates']:
        warns.append('NO_DOOR: no existing door hole found; open will cut one on the porch side (or pass --door X,Y)')
    if not res['storeys'][0]['rects']:
        warns.append('NO_INTERIOR: no enclosed interior found at floor_z=%.2f; pass --floor-z' % res['floor_z'])
    res['result'] = 'WARN' if warns else 'PASS'
    res['warnings'] = warns
    if out:
        json.dump(res, open(os.path.join(out, 'analyze.json'), 'w'), indent=1)
        res['plan_png'] = draw_plan(out, res, 'analyze_plan.png')
    res['next_actions'] = ['house_opener.py open %s --out OUT_DIR' % a.src]
    emit(res)


def cmd_open(a):
    src = os.path.abspath(a.src)
    if not os.path.exists(src):
        emit({'result': 'ERROR', 'error': 'no such file ' + src}, 2)
    out = os.path.abspath(a.out); os.makedirs(out, exist_ok=True)
    kit = os.path.abspath(a.kit) if a.kit else DEFAULT_KIT
    job = {'cmd': 'open', 'src': src, 'out': out, 'kit': kit, 'assets': default_assets(src, a.assets),
           'opts': opts_from(a), 'garage': a.garage, 'no_dress': a.no_dress}
    if a.layout:
        job['layout'] = os.path.abspath(a.layout)
    if a.door:
        job['door'] = [float(v) for v in a.door.split(',')]
    for k in ('narrow_door', 'fault_hole', 'fault_closed'):
        if getattr(a, k, None):
            job[k] = getattr(a, k)
    res = run_blender(job)
    st = load_status(out)
    st.update({'src': src, 'kit': kit, 'assets': job['assets'], 'opened': time.strftime('%Y-%m-%d %H:%M:%S'),
               'review': 'pending', 'stages': dict(st.get('stages', {}), open='done')})
    st.pop('review_verdict', None)
    save_status(out, st)
    plan = draw_plan(out, res, 'layout_plan.png')
    summary = {'result': 'PASS', 'out': out, 'rooms': [(r['name'], r['type'], r['area']) for r in res['rooms']],
               'door': {k: res['door'].get(k) for k in ('source', 'reused', 'clear_width', 'clear_height', 'center')},
               'upper_mode': res['upper_mode'], 'glass_objects': len(res['glass_objects']),
               'props_placeholder': sorted(k for k, v in res['props'].items() if v['placeholder']),
               'props_dropped_parts': {k: v['dropped_parts'] for k, v in res['props'].items() if v['dropped_parts']},
               'notes': res['notes'], 'layout_json': os.path.join(out, 'layout.json'), 'layout_plan_png': plan,
               'next_actions': ['house_opener.py game-ready %s' % out, 'house_opener.py check %s' % out, 'house_opener.py eyes %s' % out]}
    if summary['props_placeholder']:
        summary['result'] = 'WARN'
        summary['hint'] = 'placeholder boxes for props not found under --assets; add the pack root(s) or edit the kit'
    emit(summary)


def cmd_gameready(a):
    out = os.path.abspath(a.out)
    if not os.path.exists(os.path.join(out, 'work', 'opened.blend')):
        emit({'result': 'ERROR', 'error': 'run open first (no work/opened.blend in %s)' % out}, 2)
    budget = {'lod0': 90000, 'lod1': 30000, 'lod2': 8000}
    if a.budget:
        for kv in a.budget.split(','):
            k, v = kv.split('='); budget[k.strip()] = int(v)
    st = load_status(out)
    name = a.name or ('House_' + os.path.splitext(os.path.basename(st.get('src', 'house')))[0].split('_')[-1])
    res = run_blender({'cmd': 'gameready', 'out': out, 'budget': budget, 'name': name})
    st['stages'] = dict(st.get('stages', {}), gameready='done'); st['fbx'] = res['fbx']; st['sidecar'] = res['sidecar']
    save_status(out, st)
    res['result'] = 'FAIL' if res.get('budget_fail') else 'PASS'
    res['next_actions'] = ['house_opener.py check %s' % out, 'house_opener.py eyes %s' % out]
    emit(res)


def cmd_check(a):
    out = os.path.abspath(a.out)
    if not os.path.exists(os.path.join(out, 'work', 'opened.blend')):
        emit({'result': 'ERROR', 'error': 'run open first'}, 2)
    res = run_blender({'cmd': 'check', 'out': out})
    plan = draw_check_plan(out, res)
    res['walk_plan_png'] = plan
    st = load_status(out)
    st['stages'] = dict(st.get('stages', {}), check=res['result']); st['check'] = res['result']
    save_status(out, st)
    json.dump(res, open(os.path.join(out, 'check.json'), 'w'), indent=1, default=str)
    res['review'] = st.get('review', 'pending')
    if res['result'] == 'FAIL':
        res['next_actions'] = ['fix each FAIL using its hint, re-run open (or edit layout.json and pass --layout), then check']
    else:
        res['next_actions'] = ['house_opener.py eyes %s' % out]
    emit(res)


def cmd_eyes(a):
    out = os.path.abspath(a.out)
    st = load_status(out)
    if not st:
        emit({'result': 'ERROR', 'error': 'run open first'}, 2)
    assets = default_assets(st.get('src'), (a.assets or []) + st.get('assets', []))
    kit = json.load(open(st['kit'])) if st.get('kit') and os.path.exists(st['kit']) else {}
    res = run_blender({'cmd': 'eyes', 'out': out, 'assets': assets, 'wear': a.wear or kit.get('wear'),
                       'res': a.res, 'samples': a.samples})
    sheet = contact_sheet(out, res['renders'])
    res['contact_sheet'] = sheet
    st['stages'] = dict(st.get('stages', {}), eyes='done'); st['renders'] = res['renders']; st['contact_sheet'] = sheet
    st['look_at'] = res['look_at']
    save_status(out, st)
    res['review'] = st.get('review', 'pending')
    res['result'] = 'WARN' if res['review'] == 'pending' else ('PASS' if st.get('review_verdict') == 'PASS' else 'FAIL')
    res['next_actions'] = ['Read every PNG in look_at, answer each question, then: house_opener.py review %s --verdict PASS|FAIL --note "..."' % out]
    emit(res)


def cmd_review(a):
    out = os.path.abspath(a.out)
    st = load_status(out)
    if not st.get('renders'):
        emit({'result': 'ERROR', 'error': 'no renders yet: run eyes first, then Read them'}, 2)
    rv = {'verdict': a.verdict, 'note': a.note, 'time': time.strftime('%Y-%m-%d %H:%M:%S'),
          'renders_seen': st.get('renders'), 'check': st.get('check')}
    hist = st.get('reviews', []); hist.append(rv)
    st['reviews'] = hist; st['review'] = 'done'; st['review_verdict'] = a.verdict
    save_status(out, st)
    json.dump(rv, open(os.path.join(out, 'review.json'), 'w'), indent=1)
    overall = 'PASS' if (a.verdict == 'PASS' and st.get('check') in ('PASS', 'WARN')) else 'FAIL'
    emit({'result': overall, 'review': 'done', 'verdict': a.verdict, 'check': st.get('check'), 'note': a.note})


def cmd_build(a):
    """open -> game-ready -> check -> eyes, each as its own process; stops on ERROR."""
    me = [sys.executable, os.path.abspath(__file__)]
    out = os.path.abspath(a.out)
    steps = [['open', a.src, '--out', out] + passthrough(a), ['game-ready', out] + (['--budget', a.budget] if a.budget else []),
             ['check', out], ['eyes', out]]
    results = {}
    for s in steps:
        p = subprocess.run(me + s, capture_output=True, text=True)
        try:
            r = json.loads(p.stdout)
        except Exception:
            emit({'result': 'ERROR', 'step': s[0], 'stdout': p.stdout[-2000:], 'stderr': p.stderr[-2000:]}, 2)
        results[s[0]] = {k: r.get(k) for k in ('result', 'fails', 'warns', 'notes', 'tris', 'contact_sheet', 'look_at', 'hint') if k in r}
        if r.get('result') == 'ERROR':
            emit({'result': 'ERROR', 'step': s[0], 'detail': r}, 2)
    overall = 'FAIL' if any(v.get('result') == 'FAIL' for v in results.values()) else 'WARN'
    emit({'result': overall, 'review': 'pending', 'out': out, 'steps': results,
          'next_actions': ['Read the renders listed in steps.eyes.look_at, then house_opener.py review %s --verdict PASS|FAIL --note "..."' % out]})


def passthrough(a):
    args = []
    for k in ('kit', 'layout', 'door', 'upper', 'garage', 'rooms', 'seed', 'player_height', 'player_radius', 'creature_height',
              'floor_z', 'storey_h'):
        v = getattr(a, k, None)
        if v is not None:
            args += ['--' + k.replace('_', '-'), str(v)]
    for r in (a.assets or []):
        args += ['--assets', r]
    return args


def cmd_extract(a):
    """Safe .unitypackage extraction: GUID folders -> real paths under OUT (no absolute paths / '..')."""
    pkg = os.path.abspath(os.path.expanduser(a.pkg)); out = os.path.abspath(a.out)
    if not os.path.exists(pkg):
        emit({'result': 'ERROR', 'error': 'no such package ' + pkg}, 2)
    rx = re.compile(a.filter) if a.filter else None
    os.makedirs(out, exist_ok=True)
    entries = {}
    with tarfile.open(pkg, 'r:gz') as tf:
        for m in tf.getmembers():
            parts = m.name.strip('./').split('/')
            if len(parts) != 2 or not m.isfile():
                continue
            guid, kind = parts
            entries.setdefault(guid, {})[kind] = m
        n = 0; skipped = 0
        for guid, e in entries.items():
            if 'pathname' not in e or 'asset' not in e:
                continue
            path = tf.extractfile(e['pathname']).read().decode('utf-8', 'ignore').splitlines()[0].strip()
            norm = os.path.normpath(path)
            if norm.startswith('..') or os.path.isabs(norm):
                skipped += 1; continue
            if rx and not rx.search(norm):
                continue
            dst = os.path.join(out, norm)
            if not os.path.abspath(dst).startswith(out + os.sep):
                skipped += 1; continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, 'wb') as f:
                f.write(tf.extractfile(e['asset']).read())
            if 'asset.meta' in e:
                with open(dst + '.meta', 'wb') as f:
                    f.write(tf.extractfile(e['asset.meta']).read())
            n += 1
    emit({'result': 'PASS', 'extracted': n, 'skipped_unsafe': skipped, 'out': out,
          'hint': 'pass the folder holding Materials/ and Meshes/ as --assets'})


def cmd_props(a):
    kit = os.path.abspath(a.kit) if a.kit else DEFAULT_KIT
    out = os.path.abspath(a.out); os.makedirs(out, exist_ok=True)
    res = run_blender({'cmd': 'eyes', 'mode': 'props', 'kit': kit, 'out': out, 'assets': default_assets(None, a.assets)})
    emit(dict(res, result='WARN' if res.get('missing') else 'PASS'))


def cmd_stage(a):
    """Unity-ready folder: FBX + Textures/ + materials.json + house.json, then verify with staged textures only."""
    out = os.path.abspath(a.out); dest = os.path.abspath(a.dest)
    st = load_status(out)
    if not os.path.exists(os.path.join(out, 'work', 'gameready.blend')):
        emit({'result': 'ERROR', 'error': 'run game-ready first'}, 2)
    name = a.name or os.path.splitext(os.path.basename(st.get('fbx', 'House.fbx')))[0]
    os.makedirs(dest, exist_ok=True)
    tex = os.path.join(dest, 'Textures')
    if os.path.isdir(tex):
        shutil.rmtree(tex)        # never leave stale textures from an earlier stage
    assets = default_assets(st.get('src'), (a.assets or []) + st.get('assets', []))
    ex_root = os.path.abspath(a.existing_root) if a.existing_root else None
    unity_assets = None
    if ex_root:
        d = ex_root
        while d != os.path.dirname(d) and os.path.basename(d) != 'Assets':
            d = os.path.dirname(d)
        unity_assets = d if os.path.basename(d) == 'Assets' else None
        if ex_root not in assets:
            assets.append(ex_root)
    res = run_blender({'cmd': 'stage', 'out': out, 'dest': dest, 'name': name, 'assets': assets,
                       'existing_root': ex_root, 'unity_assets_dir': unity_assets, 'atlas_slots': a.atlas,
                       'atlas_size': a.atlas_size})
    tex_bytes = recompress(tex)
    side = json.load(open(os.path.join(out, name + '.house.json')))
    mj = json.load(open(os.path.join(dest, 'materials.json')))
    side['fbx'] = name + '.fbx'
    side['materials_to_remap'] = sorted(mj['materials'])
    side['lods'] = [dict(l, budget=next((x['budget'] for x in side['lods'] if x['name'] == l['name']), None)) for l in res['lods']]
    side['materials_json'] = 'materials.json'
    if a.unity_import_json and os.path.exists(a.unity_import_json):
        side['unity_import'] = json.load(open(a.unity_import_json))
    json.dump(side, open(os.path.join(dest, name + '.house.json'), 'w'), indent=1)
    unity_project = os.path.dirname(unity_assets) if unity_assets else dest
    ver = run_blender({'cmd': 'eyes', 'mode': 'staged', 'dest': dest, 'name': name, 'unity_project': unity_project,
                       'out_renders': os.path.join(out, 'renders_staged'), 'res': 960, 'samples': 24})
    sheet = contact_sheet(os.path.join(out, 'renders_staged'), ver['renders'])
    bad = ver['materials']['unresolved'] + ver['materials']['missing_files'] + res['missing']
    emit({'result': 'FAIL' if bad else 'WARN', 'review': 'pending', 'dest': dest,
          'files': sorted(os.listdir(dest)), 'textures': len(os.listdir(tex)) if os.path.isdir(tex) else 0,
          'texture_mb': round(tex_bytes / 1e6, 1),
          'materials': res['materials'], 'existing': res['existing'], 'atlases': res['atlases'], 'lods': res['lods'],
          'unresolved': bad, 'notes': res['notes'], 'verify': ver['materials'], 'contact_sheet': sheet,
          'renders': [r['png'] for r in ver['renders']],
          'next_actions': ['Read the staged renders: no pink/untextured surfaces, atlased props look right']})


def recompress(tex_dir):
    """8-bit, optimised PNGs; alpha kept only on mask maps (smoothness) and maps whose alpha is used."""
    from PIL import Image
    total = 0
    for fn in sorted(os.listdir(tex_dir)):
        if not fn.endswith('.png'):
            continue
        p = os.path.join(tex_dir, fn)
        im = Image.open(p); im.load()
        if im.mode not in ('RGB', 'RGBA'):
            im = im.convert('RGBA')
        if im.mode == 'RGBA' and not fn.endswith('_MaskMap.png'):
            if im.getchannel('A').getextrema()[0] >= 250:
                im = im.convert('RGB')
        im.save(p, optimize=True)
        total += os.path.getsize(p)
    return total


def cmd_selftest(a):
    import house_opener_selftest as T
    emit(T.run(HERE, BLENDER, keep=a.keep))

# ------------------------------------------------------------------------------------------- drawing


def _font(size):
    from PIL import ImageFont
    for f in ('/System/Library/Fonts/Supplemental/Arial.ttf', '/System/Library/Fonts/Helvetica.ttc',
              '/Library/Fonts/Arial.ttf'):
        if os.path.exists(f):
            try:
                return ImageFont.truetype(f, size)
            except Exception:
                pass
    return ImageFont.load_default()


def draw_plan(out, res, name):
    """Top-down plan: rooms, partitions + doorways, windows, door, stair. +Y is up in the image."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    bb = res.get('bbox') or res.get('analysis', {}).get('bbox')
    lo, hi = bb['min'], bb['max']
    S = 40; pad = 30
    W = int((hi[0] - lo[0]) * S) + 2 * pad; H = int((hi[1] - lo[1]) * S) + 2 * pad
    im = Image.new('RGB', (W, H), (28, 28, 30)); d = ImageDraw.Draw(im)
    X = lambda x: pad + (x - lo[0]) * S
    Y = lambda y: H - pad - (y - lo[1]) * S
    f = _font(13)
    cols = {'living': (190, 160, 110), 'kitchen': (150, 180, 120), 'bedroom': (130, 140, 190), 'bath': (110, 180, 190),
            'hall': (170, 170, 170), 'garage': (120, 110, 100), 'storage': (160, 130, 160)}
    if 'rooms' in res:
        for r in res['rooms']:
            if r.get('storey', 0) != 0:
                continue
            x0, y0, x1, y1 = r['rect']
            d.rectangle([X(x0), Y(y1), X(x1), Y(y0)], fill=cols.get(r['type'], (150, 150, 150)), outline=(240, 240, 240))
            d.text((X(x0) + 4, Y(y1) + 3), '%s %.0fm2' % (r['name'], r['area']), fill=(0, 0, 0), font=f)
            for pr in (r.get('props') or [])[:6]:
                pass
        for pa in res.get('partitions', []):
            if pa.get('storey', 0) != 0:
                continue
            d.line([X(pa['a'][0]), Y(pa['a'][1]), X(pa['b'][0]), Y(pa['b'][1])], fill=(255, 255, 255), width=4)
            if pa.get('doorway'):
                s0, s1 = pa['doorway']
                if pa['axis'] == 'x':
                    d.line([X(s0), Y(pa['a'][1]), X(s1), Y(pa['a'][1])], fill=(60, 220, 90), width=6)
                else:
                    d.line([X(pa['a'][0]), Y(s0), X(pa['a'][0]), Y(s1)], fill=(60, 220, 90), width=6)
        st = res.get('stair')
        if st:
            x0, y0, x1, y1 = st['rect']; d.rectangle([X(x0), Y(y1), X(x1), Y(y0)], outline=(255, 200, 0), width=3)
            d.text((X(x0) + 2, Y(y1) + 2), 'stair', fill=(255, 200, 0), font=f)
    else:
        for st in res['storeys'][:1]:
            for r in st['rects']:
                x0, y0, x1, y1 = r
                d.rectangle([X(x0), Y(y1), X(x1), Y(y0)], fill=(80, 90, 110), outline=(240, 240, 240), width=2)
    def seg(op, col, w):
        if op['axis'] == 'x':
            d.line([X(op['s0']), Y(op['plane']), X(op['s1']), Y(op['plane'])], fill=col, width=w)
        else:
            d.line([X(op['plane']), Y(op['s0']), X(op['plane']), Y(op['s1'])], fill=col, width=w)
    for w_ in res.get('windows', []):
        seg(w_, (90, 200, 255) if w_.get('storey', 0) == 0 else (60, 90, 140), 5)
    for g in res.get('garage_candidates', res.get('garages', [])):
        seg(g, (200, 120, 60), 7)
    for dc in res.get('door_candidates', []):
        seg(dc, (255, 70, 60), 7)
    if res.get('door'):
        seg(res['door'], (255, 40, 40), 9)
        c = res['door']['center']; d.text((X(c[0]) + 4, Y(c[1]) + 4), 'DOOR', fill=(255, 80, 80), font=f)
    if res.get('porch'):
        bx = res['porch']['bbox']; d.rectangle([X(bx[0]), Y(bx[3]), X(bx[2]), Y(bx[1])], outline=(200, 160, 90), width=2)
        d.text((X(bx[0]) + 3, Y(bx[1]) - 16), 'porch', fill=(200, 160, 90), font=f)
    d.text((6, 6), '+Y up | blue=window  red=door  orange=garage  green=doorway', fill=(220, 220, 220), font=f)
    p = os.path.join(out, name); im.save(p)
    return p


def draw_check_plan(out, res):
    """Walk-reach map written by check (npy) -> PNG with rooms marked reachable/unreachable."""
    try:
        import numpy as np
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    paths = []
    for st in res.get('walk', {}).get('storeys', []):
        npz = st.get('npz')
        if not npz or not os.path.exists(npz):
            continue
        z = np.load(npz)
        occ, reach, free = z['occ'], z['reach'], z['free']
        img = np.zeros(occ.shape + (3,), np.uint8)
        img[...] = (30, 30, 34)
        img[free] = (70, 70, 80)
        img[reach] = (60, 170, 90)
        img[occ] = (235, 235, 235)
        im = Image.fromarray(np.transpose(img, (1, 0, 2))[::-1]).resize((occ.shape[0] * 3, occ.shape[1] * 3), Image.NEAREST)
        d = ImageDraw.Draw(im); f = _font(14)
        g = st['grid']
        X = lambda x: (x - g['x0']) / g['cell'] * 3
        Y = lambda y: im.height - (y - g['y0']) / g['cell'] * 3
        for r in st['rooms']:
            x0, y0, x1, y1 = r['rect']
            col = (90, 230, 120) if r['reachable'] else (255, 70, 60)
            d.rectangle([X(x0), Y(y1), X(x1), Y(y0)], outline=col, width=2)
            d.text((X(x0) + 4, Y(y1) + 4), r['name'] + ('' if r['reachable'] else ' UNREACHABLE'), fill=col, font=f)
        for lk in st.get('leaks', [])[:40]:
            x, y = lk[:2]; d.ellipse([X(x) - 4, Y(y) - 4, X(x) + 4, Y(y) + 4], outline=(255, 60, 200), width=2)
        d.text((6, 6), 'storey %d  green=reachable by capsule  white=blocked (inflated by radius)  pink=leak' % st['storey'], fill=(255, 255, 255), font=f)
        p = os.path.join(out, 'walk_storey%d.png' % st['storey']); im.save(p); paths.append(p)
    return paths


def contact_sheet(out, renders):
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    ims = [(r['label'], Image.open(r['png'])) for r in renders if os.path.exists(r['png'])]
    if not ims:
        return None
    tw = 640; th = int(tw * ims[0][1].height / ims[0][1].width)
    cols = 3; rows = (len(ims) + cols - 1) // cols
    sheet = Image.new('RGB', (cols * tw, rows * (th + 24)), (20, 20, 22)); d = ImageDraw.Draw(sheet); f = _font(16)
    for k, (lab, im) in enumerate(ims):
        x = (k % cols) * tw; y = (k // cols) * (th + 24)
        sheet.paste(im.convert('RGB').resize((tw, th)), (x, y + 24))
        d.text((x + 6, y + 3), lab, fill=(240, 240, 240), font=f)
    p = os.path.join(out, 'contact_sheet.png'); sheet.save(p)
    return p

# ------------------------------------------------------------------------------------------------ main


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest='cmd', required=True)

    def common(p):
        p.add_argument('--player-height', type=float); p.add_argument('--player-radius', type=float)
        p.add_argument('--creature-height', type=float); p.add_argument('--floor-z', type=float)
        p.add_argument('--storey-h', type=float)
    p = sp.add_parser('analyze'); p.add_argument('src'); p.add_argument('--out'); common(p)
    for nm in ('open', 'build'):
        p = sp.add_parser(nm); p.add_argument('src'); p.add_argument('--out', required=True); common(p)
        p.add_argument('--kit'); p.add_argument('--assets', action='append'); p.add_argument('--layout')
        p.add_argument('--door'); p.add_argument('--upper', choices=['auto', 'seal', 'stair', 'none'])
        p.add_argument('--garage', choices=['closed', 'none'], default='closed', help='closed: panel the garage hole, room typed garage; none: not a garage, wall it'); p.add_argument('--rooms', type=int)
        p.add_argument('--room-area', type=float); p.add_argument('--seed', type=int)
        p.add_argument('--door-width', type=float); p.add_argument('--door-height', type=float)
        p.add_argument('--no-dress', action='store_true')
        # selftest fault injection (planted faults)
        p.add_argument('--narrow-door', type=float, help=argparse.SUPPRESS)
        p.add_argument('--fault-hole', action='store_true', help=argparse.SUPPRESS)
        p.add_argument('--fault-closed', action='store_true', help=argparse.SUPPRESS)
        if nm == 'build':
            p.add_argument('--budget')
    p = sp.add_parser('game-ready'); p.add_argument('out'); p.add_argument('--budget'); p.add_argument('--name')
    p = sp.add_parser('check'); p.add_argument('out')
    p = sp.add_parser('eyes'); p.add_argument('out'); p.add_argument('--assets', action='append'); p.add_argument('--wear')
    p.add_argument('--res', type=int, default=960); p.add_argument('--samples', type=int, default=32)
    p = sp.add_parser('review'); p.add_argument('out'); p.add_argument('--verdict', choices=['PASS', 'FAIL'], required=True)
    p.add_argument('--note', required=True)
    p = sp.add_parser('extract'); p.add_argument('pkg'); p.add_argument('--out', required=True); p.add_argument('--filter')
    p = sp.add_parser('props'); p.add_argument('--kit'); p.add_argument('--assets', action='append'); p.add_argument('--out', required=True)
    p = sp.add_parser('stage'); p.add_argument('out'); p.add_argument('--dest', required=True); p.add_argument('--name')
    p.add_argument('--assets', action='append')
    p.add_argument('--existing-root', help="game's own copy of the shell pack: its materials are referenced, not staged")
    p.add_argument('--atlas', type=int, default=0, help='prop atlas slots per atlas (9 = 3x3); 0 = off')
    p.add_argument('--atlas-size', type=int, default=2048)
    p.add_argument('--unity-import-json', help='measured Unity placement info to embed in house.json')
    p = sp.add_parser('selftest'); p.add_argument('--keep', action='store_true')
    a = ap.parse_args()
    sys.path.insert(0, HERE)
    {'analyze': cmd_analyze, 'open': cmd_open, 'game-ready': cmd_gameready, 'check': cmd_check, 'eyes': cmd_eyes,
     'review': cmd_review, 'build': cmd_build, 'stage': cmd_stage, 'extract': cmd_extract, 'props': cmd_props, 'selftest': cmd_selftest}[a.cmd](a)


if __name__ == '__main__':
    main()
