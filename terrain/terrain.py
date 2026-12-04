#!/usr/bin/env python3
"""terrain: 3D terrain generation, rule-based scatter and placement sanity checks (AI-facing CLI).

One JSON object on stdout: {"result": PASS|WARN|FAIL, "problems": [{code, where, detail, fix}], "next_actions": [...], ...}
Exit 0 = PASS/WARN, 1 = FAIL, 2 = bad input / tool error. Run with the shared venv:
  PY=../_tools/.venv/bin/python

  $PY ../_tools/terrain/terrain.py gen SPEC.json --out DIR [--no-blender] [--res 1280]
  $PY ../_tools/terrain/terrain.py scatter DIR SCATTER.json [--out FILE.json] [--no-blender]
  $PY ../_tools/terrain/terrain.py placecheck INSTANCES.json --terrain DIR          (instances mode)
  $PY ../_tools/terrain/terrain.py placecheck SCENE.blend|.glb|.fbx [--ground-regex RX] [--corridors C.json] [--out DIR]
  $PY ../_tools/terrain/terrain.py demo [--out DIR]          Appalachian hollow: gen + scatter + placecheck
  $PY ../_tools/terrain/terrain.py doctor | selftest | schema

Spec formats: see README.md (and `schema`). Coordinates: [x, z] metres in Unity axes (x east, z north, y up).
"""
import argparse, json, os, subprocess, sys, tempfile, time, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
BLENDER = os.environ.get('BLENDER', '/Applications/Blender.app/Contents/MacOS/Blender')
SCRATCH = os.environ.get('TERRAIN_SCRATCH', '/private/tmp/claude-501/terrain')

FAIL_CODES = {'CLIPPED', 'PAD_NOT_FLAT', 'PAD_OVERLAPS', 'ROAD_TOO_STEEP', 'RIVER_UPHILL',
              'FLOATING', 'BURIED', 'INTERPENETRATING', 'ON_STEEP_SLOPE', 'BLOCKS_PATH', 'SCALE_OUTLIER',
              'KIND_EMPTY', 'BLENDER_FAILED'}


def emit(d, code=None):
    print(json.dumps(d, indent=1, default=str))
    if code is None:
        code = {'PASS': 0, 'WARN': 0, 'FAIL': 1}.get(d.get('result'), 2)
    sys.exit(code)


def bad(msg, **kw):
    emit(dict({'result': 'ERROR', 'error': msg, 'problems': [], 'next_actions': ['fix the input and rerun']}, **kw), 2)


def verdict(problems):
    if any(p['code'] in FAIL_CODES for p in problems):
        return 'FAIL'
    return 'WARN' if problems else 'PASS'


def run_blender(job, timeout=1800):
    if not os.path.exists(BLENDER):
        return {'error': 'Blender not found at %s (set BLENDER=...)' % BLENDER}
    tmp = tempfile.mkdtemp(prefix='terrain_bl_', dir=SCRATCH if os.path.isdir(SCRATCH) else None)
    jp = os.path.join(tmp, 'job.json'); job['result'] = os.path.join(tmp, 'result.json')
    json.dump(job, open(jp, 'w'), default=str)
    t = time.time()
    p = subprocess.run([BLENDER, '-b', '--factory-startup', '-noaudio', '-P', os.path.join(HERE, 'blender', 'tr_bl.py'), '--', jp],
                       capture_output=True, text=True, timeout=timeout)
    if not os.path.exists(job['result']):
        return {'error': 'Blender produced no result', 'log_tail': (p.stdout + p.stderr)[-2500:]}
    res = json.load(open(job['result']))
    res['_blender_seconds'] = round(time.time() - t, 1)
    if 'error' in res:
        log = os.path.join(tmp, 'blender.log'); open(log, 'w').write(p.stdout + p.stderr); res['log'] = log
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    return res


def load_json(path):
    try:
        return json.load(open(path))
    except FileNotFoundError:
        bad('no such file: %s' % path)
    except json.JSONDecodeError as e:
        bad('invalid JSON in %s: %s' % (path, e))


# ------------------------------------------------------------------------------------------------ gen
def do_gen(spec_path, out, blender=True, res=1280):
    import tr_gen
    spec = load_json(spec_path)
    out = os.path.abspath(out)
    try:
        t = time.time()
        meta, problems = tr_gen.generate(spec, out, os.path.dirname(os.path.abspath(spec_path)))
        gen_s = round(time.time() - t, 1)
    except tr_gen.SpecError as e:
        bad('spec: %s' % e)
    renders = [os.path.join(out, 'relief.png')]
    mesh = None
    if blender:
        r = run_blender({'cmd': 'mesh', 'tdir': out, 'out_mesh': os.path.join(out, 'mesh'), 'renders': os.path.join(out, 'renders'),
                         'lod0_max_tris': spec.get('mesh', {}).get('lod0_max_tris', 300000), 'res': res})
        if 'error' in r:
            problems.append({'code': 'BLENDER_FAILED', 'where': 'mesh', 'detail': r['error'], 'fix': 'see log: %s' % r.get('log')})
        else:
            mesh = r; renders += r['renders']
            meta['files']['mesh'] = {k: os.path.relpath(v, out) for k, v in r['files'].items()}
            meta['lods'] = r['lods']
            json.dump(meta, open(os.path.join(out, 'terrain.json'), 'w'), indent=1, default=float)
    res_ = verdict(problems)
    na = []
    for p in problems:
        if p['code'] in FAIL_CODES:
            na.append('fix %s (%s): %s, then rerun gen' % (p['code'], p['where'], p['fix']))
    na.append('Read %s (and relief.png): does it look like the intended landform? creek in the valley floor, road on a bench, '
              'pads flat beside the road, no straight-line artefacts' % (renders[-1]))
    if res_ != 'FAIL':
        na.append('scatter: terrain.py scatter %s SCATTER.json' % out)
    return {'result': res_, 'cmd': 'gen', 'out': out, 'problems': problems, 'next_actions': na, 'gen_seconds': gen_s,
            'size': meta['size'], 'world_m': meta['world_m'], 'height_m': meta['height_m'], 'range_m': [meta['min_m'], meta['max_m']],
            'stats': meta['stats'], 'pads': meta['pads'], 'roads': [{k: v for k, v in r.items() if k != 'path'} for r in meta['roads']],
            'rivers': [{k: v for k, v in r.items() if k != 'path'} for r in meta['rivers']],
            'files': meta['files'], 'lods': meta.get('lods'), 'renders': renders,
            'look_at': [{'png': p, 'question': 'Believable landform? any grid/line artefacts, cliffs where there should be slopes, '
                         'pads/roads/creek where intended?'} for p in renders]}


def cmd_gen(a):
    emit(do_gen(a.spec, a.out, not a.no_blender, a.res))


# ------------------------------------------------------------------------------------------------ scatter
def do_scatter(tdir, scatter_path, out=None, blender=True, res=1280):
    import tr_scatter, tr_check
    tdir = os.path.abspath(tdir)
    if not os.path.exists(os.path.join(tdir, 'terrain.json')):
        bad('%s has no terrain.json (run terrain.py gen first)' % tdir)
    sc = load_json(scatter_path)
    out = os.path.abspath(out or os.path.join(tdir, 'instances.json'))
    try:
        doc, problems = tr_scatter.scatter(tdir, sc, os.path.dirname(os.path.abspath(scatter_path)))
    except tr_scatter.ScatterError as e:
        bad('scatter spec: %s' % e)
    json.dump(doc, open(out, 'w'), indent=1)
    rdir = os.path.join(os.path.dirname(out), 'renders')
    os.makedirs(rdir, exist_ok=True)
    dens = tr_check.density_map(tdir, doc, os.path.join(rdir, 'scatter_density.png'))
    # placement sanity on the result (scatter must produce clean placements)
    chk = tr_check.check_instances(doc, tdir)
    problems += chk['problems']
    renders = [dens]
    if blender:
        r = run_blender({'cmd': 'scatter', 'tdir': tdir, 'instances': out, 'renders': rdir, 'res': res,
                         'focus': resolve_focus(tdir, sc.get('focus')), 'prefix': 'scatter'})
        if 'error' in r:
            problems.append({'code': 'BLENDER_FAILED', 'where': 'scatter render', 'detail': r['error'], 'fix': 'see log: %s' % r.get('log')})
        else:
            renders += r['renders']
    rs = verdict(problems)
    na = ['Read %s: density by kind; clearings around pads/road/creek as intended?' % dens]
    na += ['Read %s: believable? trees on slopes, rocks in the creek, nothing on the road or floating' % p for p in renders[1:]]
    if rs == 'FAIL':
        na.insert(0, 'fix each FAIL (rules in SCATTER.json: spacing_m, sink_m, align, dist rules) and rerun scatter')
    na.append('Unity: copy terrain_dir + instances.json; menu Tools > Terrain Tool > Import (unity/TerrainToolImport.cs)')
    return {'result': rs, 'cmd': 'scatter', 'instances': out, 'counts': doc['counts'], 'problems': problems,
            'check': {k: v for k, v in chk.items() if k != 'problems' and not k.startswith('_')}, 'renders': renders, 'next_actions': na,
            'look_at': [{'png': p, 'question': 'Does the placement look natural for this setting?'} for p in renders]}


def resolve_focus(tdir, focus):
    """Focus views: {"eye": [x,z,agl], "target": [x,z,agl]} or {"pad": NAME} = stand on the nearest road, look at the pad."""
    import numpy as np
    if not focus:
        return focus
    meta = json.load(open(os.path.join(tdir, 'terrain.json')))
    out = []
    for f in focus:
        if 'pad' in f:
            pad = next((p for p in meta['pads'] if p['name'] == f['pad']), None)
            if pad is None or not meta.get('roads'):
                continue
            c = np.array(pad['center']); road = np.asarray(meta['roads'][0]['path'], float)
            i = int(np.argmin(np.hypot(*(road - c).T)))
            j = max(0, min(len(road) - 1, i + int(f.get('back', -6))))
            e = road[j] + (road[j] - c) / (np.linalg.norm(road[j] - c) + 1e-9) * f.get('side_m', 3.0)
            out.append({'eye': [float(e[0]), float(e[1]), f.get('agl', 2.2)], 'target': [float(c[0]), float(c[1]), 3.0], 'lens': f.get('lens', 26)})
        else:
            out.append(f)
    return out


def cmd_scatter(a):
    emit(do_scatter(a.terrain, a.spec, a.out, not a.no_blender, a.res))


# ------------------------------------------------------------------------------------------------ placecheck
def do_placecheck(scene, terrain=None, out=None, ground_regex=None, corridors=None, blender=True, tol=None, ignore_regex=None, allow=None):
    import tr_check
    scene = os.path.abspath(scene)
    if not os.path.exists(scene):
        bad('no such file: %s' % scene)
    opts = dict(tol or {})
    if allow:
        opts['allow_pairs'] = allow
    cor = load_json(corridors) if corridors else None
    if scene.endswith('.json'):
        if not terrain:
            bad('instances JSON needs --terrain DIR (the gen output it was scattered on)')
        doc = load_json(scene)
        if 'instances' not in doc:
            bad('%s has no "instances" list' % scene)
        out = os.path.abspath(out or os.path.join(os.path.dirname(scene), 'placecheck'))
        os.makedirs(out, exist_ok=True)
        res = tr_check.check_instances(doc, os.path.abspath(terrain), opts, cor)
        renders = [tr_check.overlay_png(res, os.path.join(out, 'placecheck_top.png'), terrain_dir=os.path.abspath(terrain))]
        if blender and res['problems']:
            r = run_blender({'cmd': 'scatter', 'tdir': os.path.abspath(terrain), 'instances': scene, 'renders': out,
                             'problems': res['problems'][:60], 'prefix': 'placecheck', 'focus': tr_check.focus_views(res['problems']), 'clear_view': True,
                             'keep': sorted({int(p['where'].split('#')[1]) for p in res['problems'] if '#' in p['where']})})
            renders += r.get('renders', []) if 'error' not in r else []
    else:
        out = os.path.abspath(out or os.path.splitext(scene)[0] + '_placecheck')
        os.makedirs(out, exist_ok=True)
        r = run_blender({'cmd': 'extract', 'scene': scene, 'ground_regex': ground_regex, 'ignore_regex': ignore_regex,
                         'ground_npz': os.path.join(out, 'ground.npz'), 'items_json': os.path.join(out, 'items.json')})
        if 'error' in r:
            bad('Blender could not read the scene: %s' % r['error'], log=r.get('log'), traceback=r.get('traceback'))
        res = tr_check.check_scene(os.path.join(out, 'items.json'), os.path.join(out, 'ground.npz'), opts, cor)
        res['ground_objects'] = r['ground']
        renders = [tr_check.overlay_png(res, os.path.join(out, 'placecheck_top.png'))]
        if blender and res['problems']:
            o = run_blender({'cmd': 'overlay', 'scene': scene, 'problems': res['problems'][:80], 'renders': out, 'scene_bbox': res['scene_bbox']})
            renders += o.get('renders', []) if 'error' not in o else []
    problems = res['problems']
    rs = verdict(problems)
    na = []
    for code in sorted({p['code'] for p in problems}):
        n = sum(1 for p in problems if p['code'] == code)
        na.append('%d x %s: %s' % (n, code, next(p['fix'] for p in problems if p['code'] == code)))
    na += ['Read %s (problems are boxed + labelled)' % p for p in renders]
    return {'result': rs, 'cmd': 'placecheck', 'scene': scene, 'items': res['n_items'], 'by_code': res['by_code'],
            'problems': problems, 'renders': renders, 'next_actions': na, 'tolerances': res['tolerances']}


def cmd_placecheck(a):
    tol = {}
    for kv in a.tol or []:
        k, v = kv.split('='); tol[k] = float(v)
    emit(do_placecheck(a.scene, a.terrain, a.out, a.ground_regex, a.corridors, not a.no_blender, tol, a.ignore_regex, a.allow))


# ------------------------------------------------------------------------------------------------ demo / doctor / selftest
def cmd_demo(a):
    out = os.path.abspath(a.out or os.path.join(SCRATCH, 'demo_hollow'))
    g = do_gen(os.path.join(HERE, 'demo', 'hollow.json'), out, not a.no_blender, a.res)
    if g['result'] == 'FAIL':
        emit(g)
    s = do_scatter(out, os.path.join(HERE, 'demo', 'hollow_scatter.json'), None, not a.no_blender, a.res)
    res = verdict(g['problems'] + s['problems'])
    emit({'result': res, 'cmd': 'demo', 'out': out, 'gen': {k: g[k] for k in ('result', 'problems', 'stats', 'pads', 'renders')},
          'scatter': {k: s[k] for k in ('result', 'counts', 'problems', 'renders', 'check')},
          'renders': g['renders'] + s['renders'], 'next_actions': ['Read every PNG in renders'] + s['next_actions'][-1:]})


def cmd_doctor(a):
    checks = {}
    try:
        import numpy, scipy, skimage, PIL, cv2
        checks['python'] = 'ok %s numpy %s scipy %s skimage %s' % (sys.version.split()[0], numpy.__version__, scipy.__version__, skimage.__version__)
    except Exception as e:
        checks['python'] = 'MISSING %s (use ../_tools/.venv/bin/python)' % e
    if os.path.exists(BLENDER):
        v = subprocess.run([BLENDER, '-b', '--factory-startup', '--version'], capture_output=True, text=True).stdout.splitlines()
        checks['blender'] = v[0] if v else 'found'
    else:
        checks['blender'] = 'MISSING (%s)' % BLENDER
    u = '/Applications/Unity/Hub/Editor'
    checks['unity'] = ', '.join(sorted(os.listdir(u))) if os.path.isdir(u) else 'not found (only needed for unity/TerrainToolImport.cs)'
    bad_ = [k for k, v in checks.items() if 'MISSING' in v]
    emit({'result': 'FAIL' if bad_ else 'PASS', 'checks': checks, 'problems': [{'code': 'MISSING_DEP', 'where': k, 'detail': checks[k], 'fix': 'install it'} for k in bad_],
          'next_actions': ['terrain.py selftest'] if not bad_ else ['install the missing dependency']})


def cmd_selftest(a):
    import tr_selftest
    emit(tr_selftest.run(sys.modules[__name__], blender=not a.no_blender))


def cmd_schema(a):
    print(open(os.path.join(HERE, 'README.md')).read()); sys.exit(0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest='cmd', required=True)
    g = sp.add_parser('gen'); g.add_argument('spec'); g.add_argument('--out', required=True)
    g.add_argument('--no-blender', action='store_true'); g.add_argument('--res', type=int, default=1280); g.set_defaults(fn=cmd_gen)
    s = sp.add_parser('scatter'); s.add_argument('terrain'); s.add_argument('spec'); s.add_argument('--out')
    s.add_argument('--no-blender', action='store_true'); s.add_argument('--res', type=int, default=1280); s.set_defaults(fn=cmd_scatter)
    p = sp.add_parser('placecheck'); p.add_argument('scene'); p.add_argument('--terrain'); p.add_argument('--out')
    p.add_argument('--ground-regex'); p.add_argument('--ignore-regex'); p.add_argument('--corridors')
    p.add_argument('--allow', action='append', help='KIND_A:KIND_B pair allowed to interpenetrate (e.g. tree:bush)')
    p.add_argument('--tol', action='append', help='float_m=0.15 bury_m=0.3 slope_deg=35 pen_frac=0.04 scale_ratio=1.8')
    p.add_argument('--no-blender', action='store_true'); p.set_defaults(fn=cmd_placecheck)
    d = sp.add_parser('demo'); d.add_argument('--out'); d.add_argument('--no-blender', action='store_true')
    d.add_argument('--res', type=int, default=1280); d.set_defaults(fn=cmd_demo)
    sp.add_parser('doctor').set_defaults(fn=cmd_doctor)
    st = sp.add_parser('selftest'); st.add_argument('--no-blender', action='store_true'); st.set_defaults(fn=cmd_selftest)
    sp.add_parser('schema').set_defaults(fn=cmd_schema)
    a = ap.parse_args()
    os.makedirs(SCRATCH, exist_ok=True)
    a.fn(a)


if __name__ == '__main__':
    main()
