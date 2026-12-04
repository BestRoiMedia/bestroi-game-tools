#!/usr/bin/env node
// worldlabs/render.mjs: render a World Labs .spz splat world from chosen cameras (free, local, Playwright + Spark).
//
//   node render.mjs --spz WORLD/splats_500k.spz --out DIR [--size 1280x720] [--fov 60]
//        [--views "name:px,py,pz:tx,ty,tz;..."]                     still shots
//        [--move "px,py,pz:tx,ty,tz>px,py,pz:tx,ty,tz" --frames 96 --fps 24]   camera move -> DIR/move.mp4
//
// Coordinates: the world is flipped to y-up (Marble splats are y-down/OpenCV). The input picture's camera sits
// at the origin looking toward -Z. Units are roughly metres when the world has a scale factor.
import { createRequire } from 'module';
import { execSync } from 'child_process';
import fs from 'fs'; import http from 'http'; import path from 'path';
const require = createRequire(import.meta.url);
const pw = (() => { const root = execSync('npm root -g').toString().trim();
  for (const m of ['playwright', '@playwright/test']) { try { return require(m); } catch {} try { return require(path.join(root, m)); } catch {} }
  console.error('playwright not found: npm i -g @playwright/test'); process.exit(2); })();

const a = {}; const av = process.argv.slice(2);
for (let i = 0; i < av.length; i++) if (av[i].startsWith('--')) a[av[i].slice(2)] = av[i + 1] && !av[i + 1].startsWith('--') ? av[++i] : true;
if (!a.spz || !a.out) { console.error('need --spz and --out'); process.exit(2); }
const [W, H] = (a.size || '1280x720').split('x').map(Number);
const fov = Number(a.fov || 60);
const out = path.resolve(a.out); fs.mkdirSync(out, { recursive: true });
const spz = path.resolve(a.spz);

const page = `<!doctype html><html><head><style>html,body{margin:0;background:#000;overflow:hidden}</style>
<script type="importmap">{"imports":{"three":"https://cdn.jsdelivr.net/npm/three@0.180.0/build/three.module.js","three/addons/":"https://cdn.jsdelivr.net/npm/three@0.180.0/examples/jsm/",
"@sparkjsdev/spark":"https://cdn.jsdelivr.net/npm/@sparkjsdev/spark@2.4.0/dist/spark.module.js"}}</script></head><body>
<script type="module">
import * as THREE from 'three'; import { SplatMesh, SparkRenderer } from '@sparkjsdev/spark';
const r = new THREE.WebGLRenderer({antialias:false, preserveDrawingBuffer:true}); r.setSize(${W},${H}); r.setPixelRatio(1);
document.body.appendChild(r.domElement);
const scene = new THREE.Scene(); const cam = new THREE.PerspectiveCamera(${fov}, ${W}/${H}, 0.01, 1000);
scene.add(new SparkRenderer({renderer: r}));
const s = new SplatMesh({url: '/world.spz'}); s.quaternion.set(1,0,0,0); scene.add(s);
await s.initialized;
window.setCam = async (p, t) => { cam.position.set(...p); cam.lookAt(...t); cam.updateMatrixWorld();
  for (let i = 0; i < 4; i++) { r.render(scene, cam); await new Promise(q => requestAnimationFrame(q)); } return true; };
window.ready = true;
</script></body></html>`;

const srv = http.createServer((q, res) => {
  if (q.url.startsWith('/world.spz')) { res.writeHead(200, { 'Content-Type': 'application/octet-stream' }); fs.createReadStream(spz).pipe(res); }
  else { res.writeHead(200, { 'Content-Type': 'text/html' }); res.end(page); }
}).listen(0, '127.0.0.1');
await new Promise(q => srv.on('listening', q));
const browser = await pw.chromium.launch({ headless: true, args: ['--use-angle=metal', '--enable-gpu', '--ignore-gpu-blocklist', '--enable-unsafe-swiftshader'] });
const pg = await browser.newPage({ viewport: { width: W, height: H } });
const logs = []; pg.on('console', m => logs.push(m.text())); pg.on('pageerror', e => logs.push('ERR ' + e.message));
await pg.goto(`http://127.0.0.1:${srv.address().port}/`);
try { await pg.waitForFunction('window.ready === true', null, { timeout: 180000 }); }
catch (e) { console.log(JSON.stringify({ result: 'FAIL', error: 'splats did not load', logs: logs.slice(-20) })); process.exit(1); }

const P = s => s.split(',').map(Number);
const shots = [];
if (a.views) for (const v of a.views.split(';').filter(Boolean)) {
  const [name, p, t] = v.split(':'); await pg.evaluate(([p, t]) => window.setCam(p, t), [P(p), P(t)]);
  const f = path.join(out, `${name}.png`); await pg.screenshot({ path: f }); shots.push(f);
}
let mp4 = null;
if (a.move) {
  const [A, B] = a.move.split('>').map(x => x.split(':').map(P)); const n = Number(a.frames || 96); const fps = Number(a.fps || 24);
  const fd = path.join(out, 'move_frames'); fs.rmSync(fd, { recursive: true, force: true }); fs.mkdirSync(fd);
  for (let i = 0; i < n; i++) {
    const u = n === 1 ? 0 : i / (n - 1); const e = u * u * (3 - 2 * u);
    const L = (x, y) => x.map((v, k) => v + (y[k] - v) * e);
    await pg.evaluate(([p, t]) => window.setCam(p, t), [L(A[0], B[0]), L(A[1], B[1])]);
    await pg.screenshot({ path: path.join(fd, `f${String(i).padStart(4, '0')}.png`) });
  }
  mp4 = path.join(out, 'move.mp4');
  execSync(`ffmpeg -y -loglevel error -framerate ${fps} -i "${fd}/f%04d.png" -c:v libx264 -pix_fmt yuv420p -crf 18 "${mp4}"`);
}
await browser.close(); srv.close();
console.log(JSON.stringify({ result: 'OK', shots, mp4, errors: logs.filter(l => l.startsWith('ERR')).slice(0, 5) }, null, 1));
