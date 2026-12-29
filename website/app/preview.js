/* The website's preview of SWARM. The files beside this one are the real interface, unchanged. This file stands in
   for the program behind it: it answers from sample.json, and refuses whatever would need SWARM itself.
   Nothing is sent anywhere, and nothing here can reach a PC that runs SWARM. */
(() => {
  const NO = 'This is a preview, so nothing runs here. SWARM does this on your own PC.';
  const real = window.fetch.bind(window), start = Date.now();
  const stamp = /^\d{4}-\d\d-\d\dT[\d:.]+(\+00:00|Z)$/;
  /* The sample was made at one moment. Its times move along, so that a mission is always a few minutes old. */
  const sample = real('sample.json').then(r => r.text()).then(text => {
    const late = start - Date.parse(JSON.parse(text).at);
    return JSON.parse(text, (k, v) => (k !== 'at' || typeof v === 'string') && typeof v === 'string' && stamp.test(v) ? new Date(Date.parse(v) + late).toISOString() : v).get;
  });
  const answer = (body, status = 200) => new Response(JSON.stringify(body), {status, headers: {'Content-Type': 'application/json'}});
  const file = q => `../preview/${encodeURIComponent(q.get('workspace'))}/${q.get('path').split('/').map(encodeURIComponent).join('/')}`;
  function search(all, q) {
    const has = (...parts) => parts.join(' ').toLowerCase().includes(q);
    return {projects: all['/api/projects'].projects.filter(p => has(p.name)), runs: all['/api/state'].runs.filter(r => has(r.goal)), artifacts: all['/api/artifacts'].artifacts.filter(a => has(a.project, a.path))};
  }
  function handoffs(rows, q) {
    const words = (q.get('q') || '').toLowerCase().split(/\s+/), kind = q.get('kind'), from = +q.get('offset') || 0;
    const found = rows.filter(h => (!kind || h.kind === kind) && words.every(w => `${h.goal} ${h.role} ${h.detail}`.toLowerCase().includes(w)));
    return {total: found.length, items: found.slice(from, from + (+q.get('limit') || 50))};
  }
  window.fetch = async (url, opts = {}) => {
    const {pathname, searchParams: q, search: rest} = new URL(url, 'https://preview.invalid');
    if (!pathname.startsWith('/api/')) return real(url, opts);
    if (pathname === '/api/workspace/preferences' && opts.method === 'POST') return answer({}); // the look is kept in this browser
    if (opts.method === 'POST') return answer({error: NO}, 400);
    if (pathname === '/api/artifacts/raw') return real(file(q));
    const all = await sample;
    if (pathname === '/api/search') return answer(search(all, (q.get('q') || '').toLowerCase()));
    if (pathname === '/api/handoffs') return answer(handoffs(all[pathname].items, q));
    if (pathname === '/api/chat') return answer(all[pathname][q.get('workspace')] || {messages: [], more: false, thinking: null, general: true});
    const body = all[pathname + rest] ?? all[pathname];
    return body ? answer(body) : answer({error: /handoff$/.test(pathname) ? NO : 'The preview has no sample for this.'}, 404);
  };
  /* Downloads lead to the sample file itself. */
  document.addEventListener('click', e => {
    const a = e.target.closest?.('a[href^="/api/artifacts/raw"]');
    if (a) a.href = file(new URL(a.href).searchParams);
  }, true);
})();
