"""terrain selftest: small procedural cases; every planted defect must FAIL with the right code."""
import copy, json, os, shutil, time
import numpy as np

SPEC = {
    "name": "selftest", "seed": 3, "size": 129, "world_m": 128, "height_m": 60,
    "layers": [{"type": "fbm", "scale_m": 90, "octaves": 5, "amp_m": 18}, {"type": "ridged", "scale_m": 50, "octaves": 4, "amp_m": 8}],
    "shapes": [{"type": "valley", "path": [[64, -5], [60, 60], [70, 133]], "width_m": 100, "floor_m": 16, "depth_m": 22, "soften": 0.8},
               {"type": "ramp", "from": [64, 0], "to": [64, 128], "rise_m": 6}],
    "erosion": {"stream_power": {"iterations": 10, "k": 0.006}, "thermal": {"iterations": 8, "talus_deg": 36}},
    "rivers": [{"name": "creek", "route": "auto", "from": [62, 126], "to": [64, 2], "width_m": 3, "depth_m": 1.0, "meander": {"amp_m": 2, "scale_m": 30}}],
    "roads": [{"name": "lane", "route": "auto", "from": [74, 3], "to": [70, 110], "width_m": 4, "shoulder_m": 1, "max_grade": 0.14, "avoid_water_m": 6}],
    "pads": [{"name": "pad_a", "along": {"road": "lane", "t": 0.5}, "size_m": [9, 7]}],
    "splat": {"resolution": 128},
}
SCATTER = {
    "seed": 2,
    "kinds": [
        {"name": "hut", "place": "pads", "proxy": "house", "height_m": 5, "radius_m": 4, "max_slope_deg": 6},
        {"name": "tree", "proxy": "tree_deciduous", "spacing_m": 5, "density": 0.9, "height_m": 12, "radius_m": 0.35, "scale": [0.85, 1.15],
         "rules": {"slope": [None, 38, 3], "dist_road": [3, None, 1], "dist_water": [2, None, 1], "dist_pad": [5, None, 2]}, "max_slope_deg": 40},
        {"name": "rock", "proxy": "rock", "spacing_m": 6, "density": 0.4, "height_m": 0.8, "radius_m": 0.6, "align": 0.7, "sink_m": 0.15,
         "scale": [0.8, 1.3], "rules": {"slope": [None, 40, 3], "dist_road": [2.5, None, 1], "dist_pad": [3, None, 1]}, "max_slope_deg": 45},
    ],
}


def run(T, blender=True):
    import tr_gen, tr_scatter, tr_check
    root = os.path.join(T.SCRATCH, 'selftest_%d' % int(time.time()))
    os.makedirs(root, exist_ok=True)
    cases = []

    def case(name, ok, detail=''):
        cases.append({'case': name, 'result': 'PASS' if ok else 'FAIL', 'detail': detail})

    # 1 clean gen + file formats
    tdir = os.path.join(root, 'gen')
    meta, probs = tr_gen.generate(copy.deepcopy(SPEC), tdir)
    fails = [p for p in probs if p['code'] in T.FAIL_CODES]
    case('gen_clean', not fails, '; '.join('%s %s' % (p['code'], p['detail']) for p in probs))
    raw = np.fromfile(os.path.join(tdir, 'heightmap.raw'), dtype='<u2')
    H = np.load(os.path.join(tdir, 'height.npy'))
    ok = raw.size == 129 * 129 and np.abs(raw.reshape(129, 129) / 65535.0 * meta['height_m'] - H).max() < meta['height_m'] / 60000
    case('raw_16bit_le_2^n+1', bool(ok), 'size %d, row 0 = z 0' % raw.size)
    import cv2
    png = cv2.imread(os.path.join(tdir, 'heightmap.png'), cv2.IMREAD_UNCHANGED)
    case('png16_north_up', png is not None and png.dtype == np.uint16 and np.array_equal(np.flipud(png), raw.reshape(129, 129)))
    from PIL import Image
    sc = np.asarray(Image.open(os.path.join(tdir, 'splat_control0.png'))).astype(int)
    s1 = np.asarray(Image.open(os.path.join(tdir, 'splat_control1.png'))).astype(int) if os.path.exists(os.path.join(tdir, 'splat_control1.png')) else 0
    tot = sc.sum(-1) + (s1.sum(-1) if not np.isscalar(s1) else 0)
    case('splat_weights_sum_1', bool(np.abs(tot - 255).max() <= 4), 'max dev %d' % np.abs(tot - 255).max())
    case('road_and_creek_exist', meta['stats']['road_cells'] > 50 and meta['stats']['water_cells'] > 50, str(meta['stats']))

    # 2 planted gen defects
    bad = copy.deepcopy(SPEC); bad['height_m'] = 12
    _, p = tr_gen.generate(bad, os.path.join(root, 'gen_clip'))
    case('planted_CLIPPED', any(x['code'] == 'CLIPPED' for x in p))
    bad = copy.deepcopy(SPEC); bad['roads'] = [{'name': 'climb', 'path': [[66, 64], [124, 70]], 'max_grade': 0.06}]; bad['pads'] = []
    _, p = tr_gen.generate(bad, os.path.join(root, 'gen_steep'))
    case('planted_ROAD_TOO_STEEP', any(x['code'] == 'ROAD_TOO_STEEP' for x in p))
    bad = copy.deepcopy(SPEC); bad['pads'] = [{"name": "pad_creek", "center": [62, 64], "size_m": [10, 8], "height_m": 40, "blend_m": 1}]
    _, p = tr_gen.generate(bad, os.path.join(root, 'gen_pad'))
    case('planted_PAD_bad', any(x['code'] in ('PAD_NOT_FLAT', 'PAD_OVERLAPS') for x in p), ','.join(x['code'] for x in p))
    try:
        tr_gen.generate(dict(SPEC, size=100), os.path.join(root, 'gen_size')); case('planted_bad_size_rejected', False)
    except tr_gen.SpecError:
        case('planted_bad_size_rejected', True)

    # 3 clean scatter + its placecheck
    doc, sp = tr_scatter.scatter(tdir, copy.deepcopy(SCATTER))
    chk = tr_check.check_instances(doc, tdir)
    case('scatter_clean', doc['counts']['tree'] > 50 and doc['counts']['hut'] == 1 and not chk['problems'] and not sp,
         'counts %s problems %s' % (doc['counts'], chk['by_code']))
    json.dump(doc, open(os.path.join(root, 'instances.json'), 'w'))

    # 4 planted placement defects (instances mode)
    d2 = copy.deepcopy(doc); ins = d2['instances']
    trees = [i for i, x in enumerate(ins) if x['kind'] == 'tree']; rocks = [i for i, x in enumerate(ins) if x['kind'] == 'rock']
    F = np.load(os.path.join(tdir, 'fields.npz'))
    plant = {}
    i = trees[0]; ins[i]['position'][1] += 2.0; plant['FLOATING'] = i
    i = rocks[0]; ins[i]['position'][1] -= 3.0; plant['BURIED'] = i
    j = trees[1]; dup = copy.deepcopy(ins[j]); dup['position'][0] += 0.2; ins.append(dup); plant['INTERPENETRATING'] = j
    sl = F['slope']; r, c = np.unravel_index(np.argmax(np.where(F['water'] > 0, 0, sl)), sl.shape)
    i = trees[2]; ins[i]['position'] = [c * meta['cell_m'], float(H[r, c]) - 0.5, r * meta['cell_m']]; plant['ON_STEEP_SLOPE'] = i
    road = np.argwhere(F['road'] > 0.9)[len(np.argwhere(F['road'] > 0.9)) // 3]
    i = trees[3]; ins[i]['position'] = [road[1] * meta['cell_m'], float(H[road[0], road[1]]), road[0] * meta['cell_m']]; plant['BLOCKS_PATH'] = i
    i = trees[4]; ins[i]['height_m'] *= 4; ins[i]['scale'] = [v * 4 for v in ins[i]['scale']]; plant['SCALE_OUTLIER'] = i
    pc = os.path.join(root, 'planted_instances.json'); json.dump(d2, open(pc, 'w'))
    res = tr_check.check_instances(d2, tdir)
    for code, idx in plant.items():
        hit = [p for p in res['problems'] if p['code'] == code and (p['where'] == 'tree#%d' % idx or p['where'] == 'rock#%d' % idx
                                                                  or p.get('other') in ('tree#%d' % idx,))]
        case('planted_%s' % code, bool(hit), hit[0]['detail'] if hit else 'not reported; got %s' % res['by_code'])
    renders = []
    if blender:
        # 5 terrain mesh export (GLB/FBX + LODs)
        r = T.run_blender({'cmd': 'mesh', 'tdir': tdir, 'out_mesh': os.path.join(tdir, 'mesh'), 'renders': os.path.join(tdir, 'renders'),
                           'lod0_max_tris': 40000, 'res': 480})
        ok = 'error' not in r and all(os.path.exists(f) for f in r.get('files', {}).values()) and \
            r['lods'][0]['tris'] > r['lods'][1]['tris'] > r['lods'][2]['tris']
        case('mesh_glb_fbx_lods', ok, r.get('error') or str(r.get('lods')))
        renders += r.get('renders', [])
        # 6 scene mode (.blend): planted crates
        blend = os.path.join(root, 'crates.blend')
        r = T.run_blender({'cmd': 'selftest_scene', 'out_blend': blend})
        if 'error' in r:
            case('scene_build', False, r['error'])
        else:
            out = T.do_placecheck(blend, out=os.path.join(root, 'crates_pc'), blender=True)
            names = {}
            for p in out['problems']:
                names.setdefault(p['code'], set()).add(p['where'])
            exp = {'FLOATING': 'crate_FLOAT', 'BURIED': 'crate_BURY', 'INTERPENETRATING': 'crate_PEN', 'SCALE_OUTLIER': 'crate_HUGE'}
            for code, nm in exp.items():
                case('scene_planted_%s' % code, any(nm in w for w in names.get(code, ())), str(names.get(code)))
            clean = [p for p in out['problems'] if 'crate_ok' in p['where'] and p['code'] != 'INTERPENETRATING']
            case('scene_clean_crates_pass', not clean, str([(p['code'], p['where']) for p in clean]))
            renders += out['renders']
    nfail = sum(c['result'] == 'FAIL' for c in cases)
    return {'result': 'FAIL' if nfail else 'PASS', 'cmd': 'selftest', 'cases': cases, 'failed': nfail, 'scratch': root, 'renders': renders,
            'problems': [{'code': 'SELFTEST', 'where': c['case'], 'detail': c['detail'], 'fix': 'tool bug: fix the code'} for c in cases if c['result'] == 'FAIL'],
            'next_actions': ['Read the renders (placecheck_*.png should box the planted crates)'] if not nfail else ['fix the failing cases']}
