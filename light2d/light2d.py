#!/usr/bin/env python3
"""light2d.py: lighting + readability checks for 2D painted rooms (AI-facing).

ONE JSON object on stdout: {"result": PASS|WARN|FAIL, "problems": [...], "next_actions": [...], ...}.
Exit 0 PASS/WARN, 1 FAIL, 2 bad input. Uses the scene2d/1 + anchors/1 formats of ../anchors (see its README).

  check --scene DIR/scene.json [--anchors A.json] --out DIR [--only lights,hazards,route]
  check --grimwood GAME_DIR --room ROOM_ID [--bg BG_NAME] [--anchors A.json] --out DIR
  doctor | selftest

Checks and codes:
  LIGHT_NO_SOURCE          glow whose centre is not on a light-source anchor (candle/lantern/lamp/fireplace/window),
                           or sits on a candle/lantern/lamp/fireplace with nothing bright painted under it (FAIL)
  LIGHT_SOURCE_DIM         nothing bright under the glow but it is on a window (moonlight) or no anchors (WARN)
  SOURCE_UNVERIFIED        no anchors file (WARN)
  LIGHTNING_OUTSIDE_WINDOW lightning pixels outside window anchors (>3% outside = FAIL)
  SHADOW_FIGURE_NO_OPENING shadow-figure pixels outside window/doorway anchors (>5% outside = FAIL)
  HAZARD_UNREADABLE        hazard telegraph sprite vs the room behind it: silhouette edge contrast (CIEDE76 across the
                           outline) and colour distinctness (share of hazard pixels far from every nearby background
                           colour). FAIL when both are low in normal vision; HAZARD_CVD_UNREADABLE (WARN) when only a
                           protan/deutan/tritan simulation (Machado 2009) is low.
  DARK_ROUTE               hero-sized corridor boxes over every standable cell whose background L* is too dark for the
                           hero's ink outline to read (FAIL >=30% of the route, WARN >=10%). Rooms flagged dark
                           (intentional veil + hero light) report DARK_ROOM_INTENTIONAL instead.
Eyes: lights.png (anchors + light masks), hazards.png (normal + CVD crops with metrics), route_heatmap.png.
"""
import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

def _venv_reexec():
    """Re-run under _tools/.venv when the current python lacks the deps (e.g. plain `python3 anchors.py`)."""
    try:
        import cv2, numpy, PIL  # noqa: F401
    except ImportError:
        venv = Path(__file__).resolve().parents[1] / '.venv/bin/python'
        if venv.exists() and Path(sys.executable).resolve() != venv.resolve():
            os.execv(str(venv), [str(venv)] + sys.argv)


_venv_reexec()
sys.path.insert(0, str(HERE.parent / 'anchors'))
os.environ.setdefault('TRANSFORMERS_VERBOSITY', 'error')

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from core import (CVD, KIND_COLORS, bad_input, bbox, dilate_mask, emit, label, load_anchors,  # noqa: E402
                  mask_outline, problem, rgb_to_lab, simulate_cvd, tint, to_np_rgb, verdict)

TH = {
    'lightning_outside': 0.03, 'shadow_outside': 0.05,
    'source_lum_delta': 0.10,         # brightest painted pixel near the glow centre vs its surroundings (rel. luminance)
    # hazard: FAIL when edge AND distinctness are both under the fail pair; WARN under the warn pair
    'edge_de_fail': 10.0, 'distinct_fail': 0.12, 'edge_de_warn': 14.0, 'distinct_warn': 0.20, 'distinct_de': 20.0,
    # route: a corridor box is dark when the median background L* behind the hero is under dark_L
    'dark_L': 8.0, 'dark_fail_frac': 0.40, 'dark_warn_frac': 0.15,
}


def composite_layers(scene, lights=False, hazards=True):
    """background + ambient renders (+ lighting renders) + foreground (with/without hazards)."""
    img = scene.background().convert('RGBA')
    for p in scene.doc.get('placements', []):
        if not p.get('render'):
            continue
        if p.get('kind', 'ambient') == 'ambient' or lights:
            img.alpha_composite(Image.open(scene.file(p['render'])).convert('RGBA'))
    f = scene.doc.get('foreground') or {}
    key = 'image' if hazards else ('static_image' if f.get('static_image') else None)
    if key and f.get(key):
        from core import load_canvas_image
        img.alpha_composite(load_canvas_image(scene.file(f[key]), f.get('rect', [0, 0, scene.W, scene.H]), scene.canvas))
    return img


# ------------------------------------------------------------------ lights

def check_lights(scene, anchors_doc, out_dir):
    from anchors import anchor_masks, attach
    from core import rel_luminance
    anchors = anchor_masks(scene, anchors_doc)
    lit = to_np_rgb(composite_layers(scene, lights=False, hazards=False))
    lum = rel_luminance(lit)
    hero_h = float(scene.hero['height'])
    rows, probs = [], []
    win = np.zeros(scene.shape, bool)
    opening = np.zeros(scene.shape, bool)
    for a, am in anchors:
        if a['kind'] == 'window':
            win |= am
        if a['kind'] in ('window', 'doorway'):
            opening |= am
    win_d, open_d = dilate_mask(win, 3), dilate_mask(opening, 3)
    for p in scene.doc.get('placements', []):
        kind = p.get('kind', 'ambient')
        if kind not in ('glow', 'lightning', 'shadow'):
            continue
        row = {'id': p['id'], 'kind': kind, 'text': p.get('text', '')[:120]}
        if p.get('error'):
            probs.append(problem('PLACEMENT_INVALID', p['id'], p['error'], 'fix the clip/atlas reference'))
            rows.append(row)
            continue
        m = scene.region(p)
        row['footprint'] = bbox(m)
        codes = []
        if kind == 'glow':
            if anchors:
                res = attach(p, 'glow', m, anchors, hero_h, scene)
                row.update(anchor=res.get('anchor'), anchor_kind=res.get('anchor_kind'))
                bad = [c for c in res['problems'] if c[0] in ('NO_ANCHOR', 'WRONG_KIND', 'FLOATING')]
                if bad:
                    codes.append(('LIGHT_NO_SOURCE', 'FAIL', bad[0][1], 'centre the glow on a real painted light source '
                                  'or remove it; never paint/stamp a lamp to justify it'))
                if any(c[0] == 'ANCHOR_UNCONFIRMED' for c in res['problems']):
                    codes.append(('ANCHOR_UNCONFIRMED', 'WARN', f'anchor {res.get("anchor")} is a draft',
                                  'confirm the anchors file'))
            # painted source: something bright under the glow centre
            if p.get('emission'):
                ex, ey = [int(round(v)) for v in p['emission']]
                b = row['footprint'] or [ex, ey, 20, 20]
                r = int(max(16, 0.2 * max(b[2], b[3])))
                y0, y1, x0, x1 = max(0, ey - r), min(scene.H, ey + r + 1), max(0, ex - r), min(scene.W, ex + r + 1)
                core_max = float(np.percentile(lum[y0:y1, x0:x1], 99.5))
                R = 3 * r
                Y0, Y1, X0, X1 = max(0, ey - R), min(scene.H, ey + R + 1), max(0, ex - R), min(scene.W, ex + R + 1)
                around = float(np.median(lum[Y0:Y1, X0:X1]))
                row['source_luminance'] = round(core_max, 3)
                row['surround_luminance'] = round(around, 3)
                if core_max - around < TH['source_lum_delta']:
                    dim = f'no bright painted source under the glow centre ({core_max:.2f} vs surroundings {around:.2f})'
                    if row.get('anchor_kind') in ('candle', 'lantern', 'lamp', 'fireplace'):
                        codes.append(('LIGHT_NO_SOURCE', 'FAIL', dim + f' on {row["anchor_kind"]} {row["anchor"]}: unlit?',
                                      'glows need a visible flame/lamp in the painting at their centre'))
                    else:   # moonlit windows are legitimately dim; without anchors we cannot tell what it is
                        codes.append(('LIGHT_SOURCE_DIM', 'WARN', dim, 'look at lights.png: is there a real window/'
                                      'flame there? confirm anchors so the check can decide'))
            if not anchors:
                codes.append(('SOURCE_UNVERIFIED', 'WARN', 'no anchors file: only the brightness test ran',
                              'draft + confirm anchors (anchors.py draft-room / confirm) and pass --anchors'))
        elif kind == 'lightning':
            out = float((m & ~win_d).sum() / max(1, m.sum()))
            row['outside_window_fraction'] = round(out, 3)
            if out > TH['lightning_outside']:
                codes.append(('LIGHTNING_OUTSIDE_WINDOW', 'FAIL', f'{out:.1%} of lightning pixels fall outside window '
                              f'anchors' + ('' if win.any() else ' (no window anchors at all)'),
                              'clip lightning to the real window aperture (inset from frames/mullions)'))
        else:
            out = float((m & ~open_d).sum() / max(1, m.sum()))
            row['outside_opening_fraction'] = round(out, 3)
            if out > TH['shadow_outside']:
                codes.append(('SHADOW_FIGURE_NO_OPENING', 'FAIL', f'{out:.1%} of the figure is outside window/doorway '
                              'anchors', 'clip the figure behind a real window or doorway opening'))
        seen = set()
        codes = [c for c in codes if not (c[0] in seen or seen.add(c[0]))]   # one problem per code per light
        row['codes'] = [c[0] for c in codes]
        for c, sev, d, fix in codes:
            probs.append(problem(c, p['id'], d, fix, severity=sev))
        rows.append(row)
    # eyes
    img = composite_layers(scene, lights=True, hazards=True)
    img.alpha_composite(Image.new('RGBA', img.size, (0, 0, 0, 80)))
    for a, am in anchors:
        if a['kind'] in ('window', 'doorway', 'candle', 'lantern', 'lamp', 'fireplace'):
            img.alpha_composite(mask_outline(am, KIND_COLORS[a['kind']], 3 if a.get('confirmed') else 1))
    d = ImageDraw.Draw(img)
    byid = {p['id']: p for p in scene.doc.get('placements', [])}
    for r in rows:
        p = byid[r['id']]
        if not p.get('mask'):
            continue
        m = scene.region(p)
        bad = [c for c in r.get('codes', []) if c not in ('ANCHOR_UNCONFIRMED', 'SOURCE_UNVERIFIED')]
        col = (255, 40, 40) if bad else ((255, 170, 0) if r.get('codes') else (60, 255, 90))
        if r['kind'] == 'lightning':
            img.alpha_composite(tint(m & ~win_d, (255, 0, 0), 170))
        if r['kind'] == 'shadow':
            img.alpha_composite(tint(m & ~open_d, (255, 0, 0), 170))
        img.alpha_composite(mask_outline(m, col, 2))
        d = ImageDraw.Draw(img)
        if p.get('emission'):
            ex, ey = p['emission']
            d.ellipse([ex - 7, ey - 7, ex + 7, ey + 7], outline=col, width=3)
        b = bbox(m)
        if b:
            label(d, (b[0], min(img.height - 20, b[1] + b[3] + 2)), f"{r['id'][:28]} {','.join(r['codes']) or 'OK'}", col, 14)
    label(d, (420, 8), f'light2d lights: {scene.doc.get("name")}  (red fill = outside opening; circle = glow centre)',
          (255, 255, 255), 18)
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    out = Path(out_dir) / 'lights.png'
    img.convert('RGB').save(out)
    return rows, probs, out


# ------------------------------------------------------------------ hazards

def hazard_metrics(rgb_with, rgb_without, hm):
    """Silhouette edge contrast + colour distinctness of hazard pixels vs the surrounding background."""
    import cv2
    lab_w, lab_o = rgb_to_lab(rgb_with), rgb_to_lab(rgb_without)
    inner = hm & ~(cv2.erode(hm.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0)
    outer = dilate_mask(hm, 3) & ~hm
    if inner.sum() < 5 or outer.sum() < 5:
        return None
    # nearest inner pixel for each outer pixel
    _, idx = cv2.distanceTransformWithLabels((~inner).astype(np.uint8), cv2.DIST_L2, 3,
                                             labelType=cv2.DIST_LABEL_PIXEL)
    iy, ix = np.nonzero(inner)
    lut = np.zeros(idx.max() + 1, int)
    lut[idx[iy, ix]] = np.arange(len(iy))
    oy, ox = np.nonzero(outer)
    k = lut[idx[oy, ox]]
    de = np.linalg.norm(lab_w[oy, ox] - lab_w[iy[k], ix[k]], axis=-1)
    edge = float(np.median(de))
    # distinctness: hazard colours vs the room's dominant colours around it (k-means palette of the ring, so
    # thin highlight lines in the background don't count as "the background has that colour too")
    ring = dilate_mask(hm, 40) & ~dilate_mask(hm, 2)
    rng = np.random.default_rng(0)
    bgc = lab_o[ring].astype(np.float32)
    if len(bgc) > 6000:
        bgc = bgc[rng.choice(len(bgc), 6000, replace=False)]
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
    k = int(min(6, max(1, len(bgc) // 50)))
    _, lab_k, centers = cv2.kmeans(bgc, k, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    share = np.bincount(lab_k.ravel(), minlength=k) / len(bgc)
    centers = centers[share >= 0.05]
    hz = lab_w[hm]
    if len(hz) > 4000:
        hz = hz[rng.choice(len(hz), 4000, replace=False)]
    dmin = np.linalg.norm(hz[:, None, :] - centers[None], axis=-1).min(1)
    distinct = float((dmin > TH['distinct_de']).mean())
    return {'edge_contrast_de': round(edge, 2), 'distinct_fraction': round(distinct, 3)}


def check_hazards(scene, out_dir):
    from core import load_canvas_image
    with_h = to_np_rgb(composite_layers(scene, hazards=True))
    without = to_np_rgb(composite_layers(scene, hazards=False))
    rows, probs, tiles = [], [], []
    for h in scene.doc.get('hazards', []):
        row = {'id': h['id'], 'type': h.get('type'), 'skin': h.get('skin')}
        if not h.get('sprite'):
            row['skipped'] = h.get('note', 'no sprite')
            rows.append(row)
            continue
        spr = np.asarray(load_canvas_image(scene.file(h['sprite']), [0, 0, scene.W, scene.H], scene.canvas))
        hm = spr[..., 3] > 128
        if hm.sum() < 30:
            row['skipped'] = 'sprite off-screen or empty'
            rows.append(row)
            continue
        # the hazard drawn alone over the room without hazards (other hazards must not count as its background)
        a = spr[..., 3:4].astype(np.float32) / 255
        alone = without * (1 - a) + spr[..., :3].astype(np.float32) / 255 * a
        metrics = {'normal': hazard_metrics(alone, without, hm)}
        for cvd in CVD:
            metrics[cvd] = hazard_metrics(simulate_cvd(alone, cvd), simulate_cvd(without, cvd), hm)
        row['metrics'] = metrics

        def low(mm, lvl='fail'):
            return mm is None or (mm['edge_contrast_de'] < TH['edge_de_' + lvl] and
                                  mm['distinct_fraction'] < TH['distinct_' + lvl])
        codes = []
        nm = metrics['normal']
        txt = f"edge contrast {nm['edge_contrast_de']} dE, distinct colours {nm['distinct_fraction']:.0%}" if nm else 'n/a'
        if low(nm):
            codes.append(('HAZARD_UNREADABLE', 'FAIL', f'telegraph blends into the room: {txt}',
                          'give the hazard a dark ink outline / danger colour that the room does not use nearby, '
                          'or calm the background behind it'))
        elif low(nm, 'warn'):
            codes.append(('HAZARD_LOW_CONTRAST', 'WARN', f'telegraph only weakly separated: {txt}',
                          'look at hazards.png; strengthen value contrast if it does not pop in the native room'))
        bad = [c for c in CVD if low(metrics[c])]
        if bad and not low(nm):
            codes.append(('HAZARD_CVD_UNREADABLE', 'WARN', f'blends into the room under {bad} simulation',
                          'separate the hazard by lightness (outline/value), not hue alone'))
        row['codes'] = [c[0] for c in codes]
        for c, sev, d, fix in codes:
            probs.append(problem(c, h['id'], d, fix, severity=sev))
        rows.append(row)
        b = bbox(hm)
        pad = 50
        box = (max(0, b[0] - pad), max(0, b[1] - pad), min(scene.W, b[0] + b[2] + pad), min(scene.H, b[1] + b[3] + pad))
        tiles.append((h['id'], row, alone, box))
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    out = Path(out_dir) / 'hazards.png'
    if tiles:
        views = ['normal'] + list(CVD)
        cw = 240
        sheet = Image.new('RGB', (cw * len(views), (cw + 60) * len(tiles)), (15, 15, 15))
        for i, (hid, row, alone, box) in enumerate(tiles):
            for j, v in enumerate(views):
                src = alone if v == 'normal' else simulate_cvd(alone, v)
                crop = Image.fromarray((np.clip(src, 0, 1) * 255).astype(np.uint8)).crop(box)
                s = cw / max(crop.width, crop.height)
                crop = crop.resize((max(1, int(crop.width * s)), max(1, int(crop.height * s))))
                sheet.paste(crop, (j * cw, i * (cw + 60) + 40))
                mm = row['metrics'][v]
                bad = mm is None or (mm['edge_contrast_de'] < TH['edge_de_fail'] and mm['distinct_fraction'] < TH['distinct_fail'])
                txt = f"{v[:6]} e{mm['edge_contrast_de']:.0f} d{mm['distinct_fraction']:.2f}" if mm else f'{v}: n/a'
                label(ImageDraw.Draw(sheet), (j * cw + 3, i * (cw + 60) + 20), txt, (255, 80, 80) if bad else (120, 255, 120), 14)
            label(ImageDraw.Draw(sheet), (3, i * (cw + 60) + 1), f"{hid}  {','.join(row['codes']) or 'readable'}", (255, 255, 255), 14)
        sheet.save(out)
    return rows, probs, (out if tiles else None)


# ------------------------------------------------------------------ route

def check_route(scene, out_dir):

    rgb = to_np_rgb(composite_layers(scene, lights=True, hazards=False))
    bg_only = scene.background().convert('RGBA')
    for p in scene.doc.get('placements', []):
        if p.get('render'):
            bg_only.alpha_composite(Image.open(scene.file(p['render'])).convert('RGBA'))
    L = rgb_to_lab(to_np_rgb(bg_only))[..., 0]
    route = scene.doc.get('route', [])
    vals = []
    for r in route:
        x, y, w, h = [int(v) for v in r['rect']]
        x0, y0, x1, y1 = max(0, x), max(0, y), min(scene.W, x + w), min(scene.H, y + h)
        if x1 <= x0 or y1 <= y0:
            continue
        vals.append((r['id'], (x0, y0, x1, y1), float(np.median(L[y0:y1, x0:x1]))))
    dark = [v for v in vals if v[2] < TH['dark_L']]
    frac = len(dark) / max(1, len(vals))
    probs = []
    info = {'route_boxes': len(vals), 'dark_boxes': len(dark), 'dark_fraction': round(frac, 3),
            'median_route_L': round(float(np.median([v[2] for v in vals])), 2) if vals else None,
            'darkest': sorted([(v[0], round(v[2], 1)) for v in vals], key=lambda t: t[1])[:5]}
    if scene.doc.get('dark'):
        probs.append(problem('DARK_ROOM_INTENTIONAL', scene.doc.get('name', '-'),
                             f'room is flagged dark (veil + hero light); {frac:.0%} of the route is below L*{TH["dark_L"]}',
                             'route readability here depends on the hero light radius: review a native capture',
                             severity='WARN'))
    elif frac >= TH['dark_fail_frac']:
        probs.append(problem('DARK_ROUTE', 'route', f'{frac:.0%} of the hero route ({len(dark)}/{len(vals)} boxes) sits on '
                             f'background darker than L*{TH["dark_L"]}: the hero outline will not read',
                             'lift the background value behind the route (or add a motivated light), keep hazards distinct'))
    elif frac >= TH['dark_warn_frac']:
        probs.append(problem('DARK_ROUTE', 'route', f'{frac:.0%} of the hero route is darker than L*{TH["dark_L"]}: '
                             f'{[d[0] for d in dark][:8]}', 'check those spots in the heatmap/native capture',
                             severity='WARN'))
    # eyes: L* heatmap with route boxes
    img = Image.fromarray((rgb * 255).astype(np.uint8)).convert('RGBA')
    img.alpha_composite(tint(L < TH['dark_L'], (0, 120, 255), 110))       # blue = background too dark for the hero
    d = ImageDraw.Draw(img)
    for rid, (x0, y0, x1, y1), l in vals:
        col = (255, 40, 40) if l < TH['dark_L'] else (60, 255, 90)
        d.rectangle([x0, y0, x1 - 1, y1 - 1], outline=col, width=2)
        d.text((x0 + 2, y0 + 2), f'{l:.0f}', fill=col)
    label(d, (420, 8), f'route darkness {scene.doc.get("name")}: blue = background L* < {TH["dark_L"]}; box = hero corridor (number = median L*, red = dark)',
          (255, 255, 255), 17)
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    out = Path(out_dir) / 'route_heatmap.png'
    img.convert('RGB').save(out)
    return info, probs, out


# ------------------------------------------------------------------ CLI

def load_scene(args):
    from scene import Scene
    if args.scene:
        return Scene(args.scene)
    if args.grimwood and args.room:
        import grimwood
        return Scene(grimwood.build_scene(args.grimwood, args.room, Path(args.out) / 'scene', args.bg))
    bad_input('check needs --scene SCENE.json or --grimwood GAME --room ROOM')


def cmd_check(args):
    Path(args.out).mkdir(parents=True, exist_ok=True)
    scene = load_scene(args)
    anchors_doc = load_anchors(args.anchors) if args.anchors else None
    only = set((args.only or 'lights,hazards,route').split(','))
    problems, extra, eyes = [], {}, []
    if 'lights' in only:
        rows, pr, out = check_lights(scene, anchors_doc, args.out)
        problems += pr
        extra['lights'] = rows
        eyes.append(str(out))
    if 'hazards' in only:
        rows, pr, out = check_hazards(scene, args.out)
        problems += pr
        extra['hazards'] = rows
        if out:
            eyes.append(str(out))
    if 'route' in only:
        info, pr, out = check_route(scene, args.out)
        problems += pr
        extra['route'] = info
        eyes.append(str(out))
    res = verdict(problems)
    nxt = [f'Read {e}' for e in eyes]
    if res == 'FAIL':
        nxt.append('fix each FAIL in the game data/art (not by loosening thresholds), then rerun')
    emit(res, problems, nxt, scene=str(scene.path), eyes=eyes, thresholds=TH, notes=scene.doc.get('notes', []), **extra)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd')
    k = sub.add_parser('check')
    k.add_argument('--scene')
    k.add_argument('--grimwood')
    k.add_argument('--room')
    k.add_argument('--bg')
    k.add_argument('--anchors')
    k.add_argument('--out', required=True)
    k.add_argument('--only', help='comma list of lights,hazards,route')
    sub.add_parser('doctor')
    st = sub.add_parser('selftest')
    st.add_argument('--out', default='/private/tmp/claude-501/light2d_selftest')
    args = ap.parse_args()
    try:
        if args.cmd == 'check':
            cmd_check(args)
        elif args.cmd == 'doctor':
            probs = []
            try:
                import cv2  # noqa
                import matplotlib  # noqa
            except ImportError as e:
                probs.append(problem('DEP_MISSING', 'python', str(e), 'use _tools/.venv/bin/python'))
            emit(verdict(probs), probs, [], python=sys.executable, thresholds=TH,
                 anchors_tool=str(HERE.parent / 'anchors/anchors.py'))
        elif args.cmd == 'selftest':
            import selftest
            selftest.run_light2d(args)
        else:
            ap.print_help(sys.stderr)
            sys.exit(2)
    except (FileNotFoundError, ValueError, KeyError, json.JSONDecodeError) as e:
        bad_input(f'{type(e).__name__}: {e}', 'check paths and the formats in `anchors.py schema`')
    except Exception as e:  # never die without the JSON contract
        import traceback
        emit('FAIL', [problem('INTERNAL_ERROR', '-', f'{type(e).__name__}: {e}', 'tool bug: read traceback')],
             [], code=2, traceback=traceback.format_exc()[-2000:])


if __name__ == '__main__':
    main()
