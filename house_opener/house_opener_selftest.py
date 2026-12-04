"""House Opener selftest: a procedural box house must PASS; planted faults must FAIL with hints.
No bought content is used (placeholder props from fixtures/selftest_kit.json)."""
import json, os, subprocess, sys, tempfile, shutil, time

CASES = [
    # name, fixture storeys, extra open args, expected result, codes that must appear (any-of for FAIL)
    ('box_house_pass', 1, [], 'PASS', []),
    ('door_too_narrow', 1, ['--narrow-door', '0.7'], 'FAIL', ['DOOR_CLEARANCE']),
    ('unreachable_room', 1, ['--fault-closed'], 'FAIL', ['UNREACHABLE']),
    ('hole_in_wall', 1, ['--fault-hole'], 'FAIL', ['LEAK', 'BACKFACE']),
    ('two_storey_stair', 2, ['--upper', 'stair'], 'PASS', []),
]


def run(here, blender, keep=False):
    t0 = time.time()
    tmp = tempfile.mkdtemp(prefix='house_opener_selftest_')
    cli = [sys.executable, os.path.join(here, 'house_opener.py')]
    env = dict(os.environ); env.pop('HOUSE_OPENER_ASSETS', None)
    sys.path.insert(0, here)
    import house_opener as H
    fx = {}
    for st in (1, 2):
        path = os.path.join(tmp, 'selftest_house_%d.fbx' % st)
        H.run_blender({'cmd': 'selftest_build', 'path': path, 'storeys': st})
        fx[st] = path
    kit = os.path.join(here, 'fixtures', 'selftest_kit.json')
    results = []
    ok_all = True
    for name, st, extra, want, codes in CASES:
        out = os.path.join(tmp, name)
        steps = {}
        def step(args):
            p = subprocess.run(cli + args, capture_output=True, text=True, env=env)
            try:
                return json.loads(p.stdout)
            except Exception:
                return {'result': 'ERROR', 'stdout': p.stdout[-1500:], 'stderr': p.stderr[-1500:]}
        r = step(['open', fx[st], '--out', out, '--kit', kit] + extra); steps['open'] = r.get('result')
        if r.get('result') == 'ERROR':
            results.append({'case': name, 'ok': False, 'error': r}); ok_all = False; continue
        r = step(['game-ready', out]); steps['game-ready'] = r.get('result')
        c = step(['check', out]); steps['check'] = c.get('result')
        got = c.get('result')
        fail_codes = sorted({f['code'] for f in c.get('fails', [])})
        hints_ok = all(f.get('hint') for f in c.get('fails', []))
        if want == 'PASS':
            ok = got in ('PASS', 'WARN')
        else:
            ok = got == 'FAIL' and any(k in fail_codes for k in codes) and hints_ok
        extra_info = {}
        if name == 'two_storey_stair':
            meta = json.load(open(os.path.join(out, 'open.json')))
            extra_info = {'upper_mode': meta['upper_mode'], 'stair': bool(meta.get('stair')),
                          'upper_rooms': [r_['name'] for r_ in meta['rooms'] if r_['storey'] == 1]}
            ok = ok and meta['upper_mode'] == 'stair' and bool(meta.get('stair')) and bool(extra_info['upper_rooms'])
        if name == 'box_house_pass':
            e = step(['eyes', out, '--res', '480', '--samples', '8']); steps['eyes'] = e.get('result')
            extra_info['renders'] = len(e.get('renders', []))
            ok = ok and extra_info['renders'] >= 5 and e.get('review') == 'pending'
        ok_all &= ok
        results.append({'case': name, 'ok': ok, 'want': want, 'got': got, 'fail_codes': fail_codes,
                        'hints': [f['hint'] for f in c.get('fails', [])][:3], 'steps': steps, **extra_info})
    if not keep:
        shutil.rmtree(tmp, ignore_errors=True)
    return {'result': 'PASS' if ok_all else 'FAIL', 'cases': results, 'seconds': round(time.time() - t0, 1),
            'kept': tmp if keep else None}
