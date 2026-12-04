#!/usr/bin/env python3
"""Build the catalog, search page and readme for the purchased animation library.
Usage: build_catalog.py [LIBRARY_DIR]   (default: ../../_library/animations)
Reads LIBRARY_DIR/index/*.jsonl written by the Unreal export; writes catalog.json,
CATALOG.md, index.html and README.md into LIBRARY_DIR. The clips themselves are licensed
files: they stay in the library folder and are never added to a git repository."""
import json, os, re, sys, html, collections
HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '..', '..', '_library', 'animations'))
PACKS = {  # folder -> (product, seller, Fab listing); blank where not confirmed on Fab
    'FightingAnimsetPro': ('Fighting Animset Pro', 'Kubold', 'https://www.fab.com/listings/950a94a9-b25d-4bad-a108-ba190ac91387'),
    'SnSAnimsetPro': ('Sword & Shield Animset Pro', 'Kubold', 'https://www.fab.com/listings/fb5752ea-c1b4-45f0-b067-7b5816a84299'),
    'Rifle_01': ('Rifle Animset Pro', 'Kubold', 'https://www.fab.com/listings/e0eed5c5-54a6-41cc-bfa9-62b26c309bca'),
    'Pistol_Pro': ('Pistol Animset Pro', 'Kubold', 'https://www.fab.com/listings/c5caff8c-6815-4e81-b825-aeb95967411e'),
    'Mobility': ('Mobility', '', ''),
    'MCO_Mocap_Basics': ('MCO Mocap Basics', 'MoCap Online', ''),
    'MC_GreetTalk': ('MC Greet & Talk Animation Pack', 'MoCap Central', 'https://www.fab.com/listings/d1d73f0e-ff08-4f24-bf7c-6a00aef6af77'),
    'MC_Idles_Pack': ('MC Idles Animation Pack', 'MoCap Central', 'https://www.fab.com/listings/a14e1356-8a12-492a-8312-accecfbbc6f0'),
    'MC_Seated_Pack': ('MC Seated Animation Pack', 'MoCap Central', 'https://www.fab.com/listings/7c1ac5c5-9da0-4e47-b7a5-36ce1b55a21d'),
    'Sword_Animations': ('Sword Animation Pack', '9CG', ''),
    'SwordShieldAnimV1': ('Sword and Shield Animation Pack', '9CG', 'https://www.fab.com/listings/ac3b99c6-27d2-450e-98ca-a998f9e83442'),
    'UltimateHitReactionSystem': ('Ultimate Hit Reaction System', 'Star Exile Studio', 'https://www.fab.com/listings/0c79e08b-0440-4dfc-9321-79ba4a9dcbe3'),
    'UltimateTraversals': ('Ultimate Traversal Anims', 'RamsterZ', 'https://www.fab.com/listings/0c2604d2-fdee-40a1-b5f7-f5d70d319643'),
    'LowPolyAnimatedModernGuns': ('Low Poly Animated - Modern Guns Pack', 'Infima Games', 'https://www.fab.com/listings/6914a185-4b14-475c-8f4f-cc0a6a3c589f'),
    'InfimaGames': ('Infima Games content', 'Infima Games', ''),
    'Deaths': ('Death animations', '', ''),
    'FactoryDistrictBundle': ('Factory District Bundle', '', ''),
}
KINDS = [('death', r'death|die|dying|dead|kill'), ('hit reaction', r'hit|react|stagger|flinch|knock|stun|damage|pain'),
         ('attack', r'attack|slash|strike|swing|stab|thrust|punch|kick|combo|chop|cut|smash|uppercut|jab|hook|bash'),
         ('block / parry', r'block|parry|guard|deflect|shield'), ('dodge / roll', r'dodge|roll|evade|sidestep|dash'),
         ('shoot / reload', r'fire|shoot|reload|aim|recoil|ads|equip|holster|draw'), ('jump / fall', r'jump|fall|land|leap|hop|vault'),
         ('climb / traverse', r'climb|ledge|ladder|mantle|travers|slide|crawl|swim|hang|wall'), ('crouch', r'crouch|sneak|prone'),
         ('sit', r'sit|seat|chair'), ('talk / greet', r'talk|greet|wave|gesture|convers|bow|salute|clap|cheer|point|nod'),
         ('turn', r'turn|pivot|rotate'), ('run / sprint', r'run|sprint|jog'), ('walk', r'walk|strafe|step|move|locomotion'), ('idle', r'idle|stand|pose|rest|breath|wait')]

def words(name):
    s = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', name)
    return [w.lower() for w in re.split(r'[^A-Za-z0-9]+', s) if w]

clips = []
for fn in sorted(os.listdir(os.path.join(LIB, 'index'))):
    if not fn.endswith('.jsonl'): continue
    for line in open(os.path.join(LIB, 'index', fn)):
        r = json.loads(line)
        if r.get('status') != 'exported' or not os.path.exists(os.path.join(LIB, r['file'])): continue
        w = words(r['name']) + words('/'.join(r['asset'].split('/')[3:-1]))
        text = ' '.join(w)
        kind = next((k for k, pattern in KINDS if re.search(r'\b(' + pattern + r')', text)), 'other')
        product, seller, listing = PACKS.get(r['pack'], (r['pack'], '', ''))
        clips.append({'id': r['file'][4:-4], 'pack': r['pack'], 'product': product, 'seller': seller, 'name': r['name'],
                      'file': r['file'], 'seconds': r.get('seconds', 0), 'frames': r.get('frames', 0), 'kind': kind,
                      'humanoid': bool(r.get('humanoid')), 'additive': bool(r.get('additive')), 'root_motion': bool(r.get('root_motion')),
                      'skeleton': r.get('skeleton', ''), 'words': sorted(set(w))})
clips.sort(key=lambda c: c['id'].lower())
packs = collections.OrderedDict()
for c in clips:
    p = packs.setdefault(c['pack'], {'pack': c['pack'], 'product': c['product'], 'seller': c['seller'], 'listing': PACKS.get(c['pack'], ('', '', ''))[2],
                                     'clips': 0, 'humanoid': 0, 'additive': 0, 'seconds': 0.0, 'kinds': collections.Counter()})
    p['clips'] += 1; p['humanoid'] += c['humanoid']; p['additive'] += c['additive']; p['seconds'] += c['seconds']; p['kinds'][c['kind']] += 1
for p in packs.values(): p['kinds'] = dict(p['kinds'].most_common()); p['minutes'] = round(p.pop('seconds') / 60, 1)
RULES = ['These clips are purchased under the Fab Standard License. They may be used, edited and shipped inside our games and tools.',
         'They may NOT be used to train, develop or build datasets for AI models (every listing says "Allows usage with AI: No").',
         'They may NOT be shared on their own. Never commit or push them: this folder is outside every git repository on purpose.']
json.dump({'library': LIB, 'rules': RULES, 'packs': list(packs.values()), 'clips': clips}, open(os.path.join(LIB, 'catalog.json'), 'w'))

md = ['# Purchased animation library', '', f'{len(clips):,} clips in {len(packs)} packs. Folder: `{LIB}`', '', '## Rules', ''] + ['- ' + r for r in RULES] + [
    '', '## Finding a clip', '',
    '- People: open `index.html` in this folder and type in the search box.',
    '- Agents: `python3 Games/_tools/animlib/find.py sword slash` (add `--pack NAME`, `--kind attack`, `--max 40`, `--json`), or read `catalog.json`.',
    '', '## Using a clip in Forge', '', '```', 'moving = retarget(my_rig, source: "<absolute path to the .fbx>")', 'checked = motion_physics(moving, correct: false)', '```',
    '', 'Additive clips (aim offsets, leans) are deltas on another pose and do not retarget on their own. Clips marked not humanoid animate weapons or props.',
    '', '## Packs', '', '| Folder | Product | Seller | Clips | Humanoid | Additive | Minutes | Mostly |', '|---|---|---|---:|---:|---:|---:|---|']
for p in packs.values():
    product = f"[{p['product']}]({p['listing']})" if p['listing'] else p['product']
    md.append(f"| `{p['pack']}` | {product} | {p['seller'] or 'see Fab library'} | {p['clips']:,} | {p['humanoid']:,} | {p['additive']:,} | {p['minutes']} | {', '.join(f'{k} {v}' for k, v in list(p['kinds'].items())[:4])} |")
open(os.path.join(LIB, 'CATALOG.md'), 'w').write('\n'.join(md) + '\n')
open(os.path.join(LIB, 'README.md'), 'w').write('\n'.join(md[:md.index('## Packs')]) + '\nSee `CATALOG.md` for the packs.\n')

rows = [[c['pack'], c['name'], c['kind'], c['seconds'], int(c['humanoid']), int(c['additive']), c['file']] for c in clips]
page = '''<!doctype html><meta charset="utf-8"><title>Animation library</title>
<style>body{font:15px -apple-system,Segoe UI,sans-serif;margin:24px;color:#1c1c1e;background:#fafafa}h1{font-size:22px;margin:0 0 4px}
.note{background:#fff4e5;border:1px solid #f0c98a;border-radius:8px;padding:10px 14px;margin:12px 0;max-width:900px}
input,select{font:inherit;padding:8px 10px;border:1px solid #c7c7cc;border-radius:8px;margin:0 8px 8px 0}input{width:340px}
table{border-collapse:collapse;width:100%;background:#fff}th,td{text-align:left;padding:6px 10px;border-bottom:1px solid #e5e5ea}th{position:sticky;top:0;background:#f2f2f7}
td.n{text-align:right;font-variant-numeric:tabular-nums}code{font-size:12px;color:#555;cursor:pointer}#count{color:#666;margin:6px 0}
@media (prefers-color-scheme:dark){body{background:#1c1c1e;color:#f2f2f7}table{background:#2c2c2e}th{background:#3a3a3c}th,td{border-color:#48484a}.note{background:#3a2f1c;border-color:#7a5c22}code{color:#aeaeb2}input,select{background:#2c2c2e;color:inherit;border-color:#636366}}</style>
<h1>Purchased animation library</h1><div>__TOTAL__ clips in __NPACKS__ packs &middot; <code>__LIB__</code></div>
<div class="note">__RULES__</div>
<input id="q" placeholder="Search: sword slash, reload, sit talk..." autofocus><select id="pack"><option value="">All packs</option></select><select id="kind"><option value="">All kinds</option></select>
<label><input type="checkbox" id="hum" checked style="width:auto"> people only</label> <label><input type="checkbox" id="add" style="width:auto"> include additive</label>
<div id="count"></div><table><thead><tr><th>Pack</th><th>Clip</th><th>Kind</th><th>Seconds</th><th>File (click to copy the path)</th></tr></thead><tbody id="rows"></tbody></table>
<script>const LIB=__LIBJSON__,D=__DATA__;const $=i=>document.getElementById(i);
for(const [id,col] of [['pack',0],['kind',2]])for(const v of [...new Set(D.map(r=>r[col]))].sort()){const o=document.createElement('option');o.textContent=v;$(id).append(o)}
function draw(){const w=$('q').value.toLowerCase().split(/\\s+/).filter(Boolean),p=$('pack').value,k=$('kind').value,h=$('hum').checked,a=$('add').checked;
const m=D.filter(r=>(!p||r[0]==p)&&(!k||r[2]==k)&&(!h||r[4])&&(a||!r[5])&&w.every(x=>(r[0]+' '+r[1]+' '+r[2]+' '+r[6]).toLowerCase().includes(x)));
$('count').textContent=m.length.toLocaleString()+' clips'+(m.length>400?' (showing the first 400)':'');
$('rows').innerHTML=m.slice(0,400).map(r=>`<tr><td>${r[0]}</td><td>${r[1]}</td><td>${r[2]}</td><td class=n>${r[3].toFixed(2)}</td><td><code title="Copy path">${LIB}/${r[6]}</code></td></tr>`).join('')}
for(const i of ['q','pack','kind','hum','add'])$(i).addEventListener('input',draw);
$('rows').addEventListener('click',e=>{if(e.target.tagName=='CODE'){navigator.clipboard.writeText(e.target.textContent);e.target.style.color='#34c759'}});draw()</script>'''
page = (page.replace('__TOTAL__', f'{len(clips):,}').replace('__NPACKS__', str(len(packs))).replace('__LIB__', html.escape(LIB))
        .replace('__RULES__', '<br>'.join(html.escape(r) for r in RULES)).replace('__LIBJSON__', json.dumps(LIB)).replace('__DATA__', json.dumps(rows)))
open(os.path.join(LIB, 'index.html'), 'w').write(page)
print(json.dumps({'clips': len(clips), 'packs': {p['pack']: p['clips'] for p in packs.values()}, 'library': LIB}, indent=1))
