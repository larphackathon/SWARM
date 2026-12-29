/* Apps the owner connects, such as GitHub. Reading runs directly, a change waits under Approvals.
   A token goes out once, in the request that connects the app, and never comes back to this page. */
const AP = {data: null, old: false, reading: null, soon: 0, of: null};
const hubReady = () => !!AP.data?.some(a => a.id === 'github' && a.state === 'connected' && !a.look_only && a.changes.includes('create_pull_request'));
function readApps() {
  if (AP.old) return Promise.resolve();
  return AP.reading ||= api('/api/apps').then(r => {
    const waited = new Set((AP.data || []).filter(a => a.sign_in).map(a => a.id));
    AP.data = r.apps;
    AP.error = null;
    for (const a of r.apps) if (waited.has(a.id) && !a.sign_in && a.state === 'connected') toast(`${a.name} is connected`, 'ok');
  }, e => { if (e.status === 404) AP.old = true; else AP.error = e; }).finally(() => {
    AP.reading = null;
    PAGES.apps.draw();
    if (!AP.soon && S.view === 'apps' && AP.data?.some(a => a.sign_in)) AP.soon = setTimeout(() => { AP.soon = 0; readApps(); }, 2000);
  });
}
const appFace = a => `<i class="face app-face" aria-hidden="true">${esc(a.name[0].toUpperCase())}</i>`;
const appId = a => `data-id="${esc(a.id)}"`;
const names = all => all.map(n => esc(n.replace(/_/g, ' '))).join(', ');
const waitingFor = a => `<span class="st run">Waiting for your sign-in</span>${/^https?:/.test(a.sign_in) ? `<a class="btn ghost sm" href="${esc(a.sign_in)}" target="_blank" rel="noopener noreferrer">Open the page again</a>` : ''}`;
/* The ways this app can be connected, the easiest one first. */
function waysOf(a, word = 'Connect') {
  if (a.sign_in) return waitingFor(a);
  const [first, ...more] = [['sign_in', word, `Sign in to ${a.name}`], ['gh', word === 'Connect' ? 'Use my GitHub sign-in' : word, 'Uses the sign-in of the GitHub program on this PC'], ['token', word, `Connect ${a.name} with a token`]].filter(([way]) => a.ways.includes(way));
  const button = ([way, label, tip], i) => `<button class="btn ${i ? 'ghost' : ''} sm" data-do="app-${way}" ${appId(a)} title="${esc(tip)}" aria-label="${esc(i ? `Use a token for ${a.name}` : `${label}: ${a.name}`)}">${i ? 'Use a token' : label}</button>`;
  return more.map(x => button(x, 1)).join('') + button(first, 0);
}
const freeApp = a => `<li data-k="${esc(a.id)}">${appFace(a)}<div><strong>${esc(a.name)}</strong><p>${esc(a.about)}</p></div><span class="acc-do">${waysOf(a)}</span></li>`;
function heldApp(a) {
  const out = a.state !== 'connected', flick = (key, title, text, on) => `<label class="setting"><span><b>${title}</b><p>${text}</p></span><input class="switch" type="checkbox" role="switch" data-do="app-set" data-key="${key}" ${appId(a)} ${on ? 'checked' : ''}></label>`;
  return `<section class="panel app-card" data-k="${esc(a.id)}"><div class="panel-head">${appFace(a)}<h2>${esc(a.name)}</h2>${out ? status('signed_out', 'Sign in again', 'err') : status('connected', 'Connected', 'ok')}<button class="btn ghost icon sm" data-do="app-menu" ${appId(a)} aria-haspopup="menu" aria-label="More for ${esc(a.name)}">${icon('more')}</button></div>
    <p class="muted ${a.own ? 'mono' : ''}">${esc(a.who ? `Signed in as ${a.who}` : a.about)}${a.way === 'gh' ? ', through the GitHub program on this PC' : ''}</p>
    ${out || a.error ? `<div class="callout warn"><div><strong>${esc(a.name)} cannot be used now</strong><p>${esc(a.error || 'The sign-in has ended.')}</p></div>${out ? waysOf(a, 'Sign in again') : `<button class="btn secondary sm" data-do="app-test" ${appId(a)}>Try again</button>`}</div>` : ''}
    ${flick('look_only', 'Only look, never change', 'The AIs may read here and change nothing.', a.look_only)}${a.own ? flick('free_reads', 'Reading runs without asking', 'Off: you allow each look, because SWARM does not know this app.', a.free_reads) : ''}
    <details><summary>What the AIs can do here</summary><p><b>${a.free_reads ? 'Runs directly' : 'Asks you'}:</b> ${names(a.reads) || 'nothing'}</p><p><b>${a.look_only ? 'Turned off' : 'Asks you each time'}:</b> ${names(a.changes) || 'nothing'}</p></details></section>`;
}
PAGES.apps = {title: 'Apps', note: 'Connect the apps you use, and your AIs can work with them in the chat.',
  actions: () => (AP.data ? '<button class="btn secondary" data-do="app-own">Another app</button>' : ''),
  open() { this.draw(); readApps(); },
  draw() {
    if (S.view !== 'apps') return;
    drawHead();
    const el = $('view-apps');
    if (AP.old) return paint(el, empty('This version has no apps yet', 'Update SWARM to connect GitHub and others.'));
    if (!AP.data) return AP.error ? failed(el, AP.error, readApps) : paint(el, skeleton(6));
    const held = AP.data.filter(a => a.state !== 'off'), free = AP.data.filter(a => a.state === 'off');
    const more = free.length ? `<section class="panel" data-k="free"><h2>${held.length ? 'More apps' : 'Apps you can connect'}</h2><ul class="setup">${free.map(freeApp).join('')}</ul></section>` : '';
    const rules = `<section class="panel" data-k="rules"><h2>What happens with an app</h2><ul class="plain"><li>Your AIs read in it when you ask for something there. Before every change, SWARM shows you exactly what will be sent, and you allow or refuse it.</li><li>Your sign-in is encrypted on this PC and goes only to that app. No AI sees it.</li><li>What an AI reads in an app goes to the company of that AI, like your messages do.</li></ul></section>`;
    paint(el, `<div class="narrow-page">${held.map(heldApp).join('')}
      ${held.length ? rules + more : more + rules}</div>`);
  }};

const appOf = el => AP.data.find(a => a.id === el.dataset.id);
/* The tab is opened at the press, because a browser blocks one that opens later. */
async function signIn(body) {
  const tab = window.open('about:blank', '_blank');
  if (tab) tab.opener = null;
  const r = await act(() => post('/api/apps/connect', {...body, way: 'sign_in'}));
  const page = /^https?:/.test(r?.sign_in || '') && r.sign_in;
  if (tab) { if (page) tab.location.replace(page); else tab.close(); }
  await readApps();
  return !!page;
}
const connectApp = async body => { const r = await act(() => post('/api/apps/connect', body)); if (r) { toast(`${r.app.name} is connected`, 'ok'); await readApps(); } return r; };
DO['app-sign_in'] = el => signIn({id: el.dataset.id});
DO['app-gh'] = async el => {
  if (await ask({title: 'Use your GitHub sign-in?', text: 'SWARM asks the GitHub program on this PC for its sign-in each time it is needed, and keeps no copy. It can do there what that account can do. For fewer rights, use a token.', action: 'Use it'})) connectApp({id: el.dataset.id, way: 'gh'});
};
function appDialog(a) {
  AP.of = a;
  document.querySelectorAll('dialog[open]').forEach(d => d.close());
  $('appForm').reset();
  $('appTitle').textContent = a ? `Connect ${a.name}` : 'Connect another app';
  $('appNote').innerHTML = a ? `${/^https:/.test(a.token_url || '') ? `<a href="${esc(a.token_url)}" target="_blank" rel="noopener noreferrer">Open ${esc(a.name)}'s token page</a>. ` : ''}${esc(a.token_note || '')}` : 'Any app with an MCP server can be connected. SWARM asks you before every use until you change that.';
  $('appOwn').hidden = !!a;
  appRows();
  $('appDialog').showModal();
  $(a ? 'appToken' : 'appUrl').focus();
}
const appWay = () => (AP.of ? 'token' : document.querySelector('[name="appWay"]:checked').value);
const appRows = () => { $('appTokenRow').hidden = appWay() !== 'token'; };
$('appForm').addEventListener('change', appRows);
DO['app-token'] = el => appDialog(appOf(el));
DO['app-own'] = () => appDialog(null);
$('appForm').onsubmit = async e => {
  e.preventDefault();
  const way = appWay(), token = $('appToken').value.trim(), url = $('appUrl').value.trim(), button = e.submitter;
  if (!AP.of && !/^https?:\/\/\S+$/i.test(url)) return invalid($('appUrl'), 'This is not an address. An example is https://mcp.example.com/mcp');
  if (way === 'token' && !token) return invalid($('appToken'), 'Paste the token.');
  const body = AP.of ? {id: AP.of.id} : {url, name: $('appName').value.trim()};
  if (button) button.disabled = true;
  const ok = await (way === 'sign_in' ? signIn(body) : connectApp({...body, way, ...(way === 'token' ? {token} : {})}));
  if (button) button.disabled = false;
  if (ok) { $('appDialog').close(); $('appForm').reset(); }
};
DO['app-set'] = async el => { await act(() => post('/api/apps/update', {id: el.dataset.id, [el.dataset.key]: el.checked}), 'Saved'); $('view-apps')._html = null; readApps(); };
DO['app-test'] = async el => { const r = await act(() => post('/api/apps/test', {id: el.dataset.id})); if (r) toast(r.message, 'ok'); readApps(); };
DO['app-menu'] = el => {
  const a = appOf(el);
  menu(el, [{label: 'Test', run: () => DO['app-test'](el)}, a.ways.includes('sign_in') && {label: 'Sign in again', run: () => DO['app-sign_in'](el)}, a.ways.includes('token') && {label: 'Use another token', run: () => DO['app-token'](el)}, '-',
    {label: 'Disconnect', danger: true, run: async () => { if (await ask({title: `Disconnect ${a.name}?`, text: 'The sign-in is deleted from this PC. Nothing in the app itself changes.', action: 'Disconnect', danger: true})) { const r = await act(() => post('/api/apps/disconnect', {id: a.id})); if (r) toast(r.ended || a.way !== 'token' ? `${a.name} is disconnected` : `Disconnected. The token still exists at ${a.name}, so delete it there if you no longer need it.`, 'ok'); readApps(); } }}].filter(Boolean));
};
