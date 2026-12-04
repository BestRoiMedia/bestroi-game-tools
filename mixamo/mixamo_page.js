// mixamo_page.js: paste/inject into a signed-in https://www.mixamo.com tab. Defines window.MX.
// Uses the page's own session; the access token never leaves this function scope and is never returned or logged.
//
//   await MX.search('zombie walk', {limit: 20})        -> [{id, name, desc, type, duration, loopable, inplace}]
//   await MX.download([{id, file, inPlace, mirror, fps, trim}])
//        exports each clip (skeleton only, FBX 2019, 30 fps) and saves it as ~/Downloads/<file>.fbx (browser
//        download; the site's CSP blocks any other route). Returns per-clip meta for `mixamo.py ingest --meta`.
//   await MX.character()                               -> {id, name} of the rig clips are exported on (default X Bot)
// Each result: {id, file, ok, duration, loopable, inPlace, error}. Mixamo is rate limited: clips go one at a time.
(() => {
  const H = () => ({ Authorization: 'Bearer ' + localStorage.access_token, 'X-Api-Key': 'mixamo2', Accept: 'application/json', 'Content-Type': 'application/json' });
  const api = async (path, opt = {}) => {
    const r = await fetch('/api/v1/' + path, { ...opt, headers: H() });
    if (!r.ok) throw new Error(`${path.split('?')[0]} -> HTTP ${r.status}`);
    return r.json();
  };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let charCache = null;

  async function character() {
    if (!charCache) { const c = await api('characters/primary'); charCache = { id: c.primary_character_id, name: c.primary_character_name }; }
    return charCache;
  }

  async function search(query, { limit = 24, page = 1, type = 'Motion' } = {}) {
    const r = await api(`products?page=${page}&limit=${limit}&order=&type=${encodeURIComponent(type)}&query=${encodeURIComponent(query)}`);
    const c = await character();
    const out = [];
    for (const x of r.results) {
      let d = {};
      try { d = (await api(`products/${x.id}?similar=0&character_id=${c.id}`)).details || {}; } catch {}
      out.push({ id: x.id, name: x.name, desc: x.description, type: x.type, duration: d.duration, loopable: d.loopable, inplace: d.supports_inplace });
    }
    return { total: r.pagination?.num_results, results: out };
  }

  async function exportOne(item) {
    const c = await character();
    const d = (await api(`products/${item.id}?similar=0&character_id=${c.id}`)).details;
    const g = { ...d.gms_hash };
    g.params = (g.params || []).map((p) => p[1]).join(',');
    if (item.inPlace != null && d.supports_inplace) g.inplace = !!item.inPlace;
    if (item.mirror != null) g.mirror = !!item.mirror;
    if (item.trim) g.trim = item.trim;
    const body = {
      character_id: c.id, gms_hash: [g], type: 'Motion', product_name: item.file || item.id,
      preferences: { format: 'fbx7_2019', skin: 'false', fps: String(item.fps || 30), reducekf: '0' },
    };
    await api('animations/export', { method: 'POST', body: JSON.stringify(body) });
    for (let i = 0; i < 90; i++) {   // ~3 min
      await sleep(2000);
      const m = await api(`characters/${c.id}/monitor`);
      if (m.status === 'completed') return { url: m.job_result, details: d };
      if (m.status === 'failed') throw new Error('export failed: ' + (m.message || JSON.stringify(m.job_result || '')));
    }
    throw new Error('export timed out');
  }

  // Mixamo's CSP (connect-src) blocks the page from reading the S3 result or posting to localhost, so each clip
  // is saved the way the site's own Download button does it: a browser download into ~/Downloads, named <file>.fbx.
  // Then `mixamo.py ingest --wishlist W --meta RESULTS.json` moves them into the library.
  async function download(items) {
    const results = [];
    for (const item of items) {
      const file = (item.file || item.id).replace(/[^\w.-]+/g, '_').replace(/\.fbx$/i, '') + '.fbx';
      try {
        const { url, details } = await exportOne(item);
        const a = document.createElement('a'); a.href = url; a.download = file; document.body.appendChild(a); a.click(); a.remove();
        results.push({ id: item.id, file, ok: true, duration: details.duration, loopable: details.loopable,
          inPlace: !!item.inPlace && !!details.supports_inplace, fps: item.fps || 30, character: (await character()).name });
      } catch (e) { results.push({ id: item.id, file, ok: false, error: String(e.message || e) }); }
      await sleep(2500);
    }
    return results;
  }

  window.MX = { search, download, character, version: 1 };
  return 'MX ready';
})();
