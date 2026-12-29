/* A new copy of SWARM: what was found on this PC, the first keys, and models that run here.
   Nothing that is found is used before the owner says yes. An engine without GET /api/setup or /api/local shows none of this. */
const SU = {data: null, old: false, at: 0};
const FOUND = {login: 'A signed-in program', key: 'A key in Windows', local: 'A model on this PC'};
async function readSetup(now = false) {
  if (SU.old || !now && Date.now() - SU.at < 15000) return;
  SU.at = Date.now();
  try { SU.data = await api('/api/setup'); } catch (e) { if (e.status === 404) SU.old = true; else note('The setup could not be read: ' + e.message); }
}
/* ---------- AI programs on this PC ----------
   Looking starts nothing and signs nobody in. SWARM never installs a program: it says how, and the owner does it.
   An engine without GET /api/programs lists what it found the older way. */
const PG = {list: null, old: false, at: 0, busy: false};
const PROGRAM_SAY = {missing: ['Not on this PC', ''], signed_out: ['Not signed in', 'warn'], found: ['Found', 'run'], ready: ['In use', 'ok'], off: ['Not used', '']};
async function readPrograms(now = false) {
  if (PG.old || !now && Date.now() - PG.at < 15000) return;
  PG.at = Date.now();
  try { PG.list = (await api('/api/programs')).programs || []; } catch (e) { if (e.status === 404) PG.old = true; else note('The AI programs could not be read: ' + e.message); }
}
const programStep = s => `<li>${esc(s.text)}${/^https:\/\//.test(s.url || '') ? ` <a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(new URL(s.url).host)}</a>` : ''}${s.command ? `<span class="cmd"><code>${esc(s.command)}</code><button class="btn ghost sm" data-do="copy-command" data-text="${esc(s.command)}" aria-label="Copy ${esc(s.command)}">Copy</button></span>` : ''}</li>`;
function programRow(p) {
  const [word, kind] = PROGRAM_SAY[p.state] || [say(p.state), ''], b = (use, text, look = '') => `<button class="btn ${look} sm" data-do="program-${use ? 'yes' : 'no'}" data-id="${esc(p.id)}" aria-label="${text}: ${esc(p.name)}">${text}</button>`;
  return `<li class="prog" data-k="p:${esc(p.id)}">${aiFace(aiName(p.name))}<div><strong>${esc(p.name)}</strong>${p.version ? ` <small>${esc(p.version)}</small>` : ''}${p.why ? `<p>${esc(p.why)}</p>` : ''}${p.note && !['ready', 'missing'].includes(p.state) ? `<p>${esc(p.note)}</p>` : ''}${p.steps?.length && !['ready', 'found'].includes(p.state) ? `<details ${p.state === 'signed_out' ? 'open' : ''}><summary>${p.state === 'missing' ? 'How to get it' : p.state === 'signed_out' ? 'How to sign in' : 'What it needs'}</summary><ol>${p.steps.map(programStep).join('')}</ol></details>` : ''}</div>${status(p.state, word, kind)}${p.state === 'found' ? b(false, 'No', 'ghost') + b(true, 'Use it') : p.state === 'ready' ? b(false, 'Stop using', 'ghost') : p.state === 'off' ? b(true, 'Use it') : ''}</li>`;
}
const programList = () => `<ul class="setup">${PG.list.map(programRow).join('')}</ul>`;
const programsPanel = () => (!PG.list && !PG.old ? '<section class="panel" data-k="programs"><h2>AI programs on this PC</h2><p class="muted" role="status">Looking for them. This can take about 10 seconds.</p></section>' : PG.list?.length ? `<section class="panel" data-k="programs"><div class="panel-head"><h2>AI programs on this PC</h2><button class="btn secondary sm" data-do="programs-check" ${PG.busy ? 'disabled' : ''}>${PG.busy ? 'Looking' : 'Look again'}</button></div><p class="muted">Each uses its own sign-in and plan. SWARM never sees the password, and uses a program only after you say yes.</p>${programList()}</section>` : '');
const afterProgram = async () => { AI.at = USE.at = 0; await Promise.all([readPrograms(true), readSetup(true)]); await refreshState(); PAGES[S.view]?.open?.(...S.arg); };
const answerProgram = use => async el => { if (await act(() => post('/api/setup/answer', {id: PG.list.find(p => p.id === el.dataset.id)?.account_id || el.dataset.id, use}), use ? 'SWARM may use it now' : 'SWARM leaves it alone')) await afterProgram(); };
DO['program-yes'] = answerProgram(true);
DO['program-no'] = answerProgram(false);
const drawHere = () => PAGES[S.view]?.draw?.();
DO['programs-check'] = async () => { PG.busy = true; drawHere(); const r = await act(() => post('/api/programs/check')); PG.busy = false; drawHere(); if (!r) return; await afterProgram(); const n = PG.list.filter(p => p.state !== 'missing').length; toast(n ? `${plural(n, 'AI program')} on this PC` : 'No AI program found'); };
DO['copy-command'] = el => navigator.clipboard.writeText(el.dataset.text).then(() => toast('Command copied', 'ok'), () => toast('The browser did not allow copying.', 'err'));
/* What was found besides those programs. */
const otherFinds = () => (SU.data?.found || []).filter(f => !(PG.list?.length && f.kind === 'login'));
const openFinds = () => [...otherFinds().filter(f => f.answer == null), ...(PG.list || []).filter(p => p.state === 'found')];
const settingUp = () => !!SU.data && !SU.data.done;
const foundRow = f => `<li data-k="${esc(f.id)}">${aiFace(aiName(f.name))}<div><strong>${esc(f.name)}</strong><p>${esc([FOUND[f.kind], f.where].filter(Boolean).join(': '))}</p>${f.detail ? `<small>${esc(f.detail)}</small>` : ''}</div>
  ${f.answer == null ? `<button class="btn ghost sm" data-do="found-no" data-id="${esc(f.id)}" aria-label="No, do not use ${esc(f.name)}">No</button><button class="btn sm" data-do="found-yes" data-id="${esc(f.id)}" aria-label="Use it: ${esc(f.name)}">Use it</button>` : `<span class="muted">${f.answer === 'yes' ? 'In use' : 'Not used'}</span><button class="btn ghost sm" data-do="${f.answer === 'yes' ? 'found-no' : 'found-yes'}" data-id="${esc(f.id)}" aria-label="${f.answer === 'yes' ? 'Stop using' : 'Use it:'} ${esc(f.name)}">${f.answer === 'yes' ? 'Stop using' : 'Use it'}</button>`}</li>`;
const answerFound = use => async el => { if (await act(() => post('/api/setup/answer', {id: el.dataset.id, use}), use ? 'SWARM may use it now' : 'SWARM leaves it alone')) { AI.at = USE.at = 0; await readSetup(true); await refreshState(); PAGES[S.view]?.open?.(...S.arg); } };
DO['found-yes'] = answerFound(true);
DO['found-no'] = answerFound(false);
/* Found, after the first setup: asked on the page of the accounts. */
const otherPanel = () => { const all = otherFinds(); return all.length ? `<section class="panel" data-k="found"><h2>Found on this PC</h2><p class="muted">SWARM uses these only after you say yes.</p><ul class="setup">${all.map(foundRow).join('')}</ul></section>` : ''; };
/* The first page of a new copy: one thing to answer, one thing to add, and go. */
function setupView() {
  const finds = otherFinds(), here = (PG.list || []).filter(p => p.state !== 'missing').length + finds.length, open = openFinds().length, ok = hasAI();
  const step = (n, done, title, text, body) => `<li class="su-step ${done ? 'ok' : ''}" data-k="su${n}"><span class="su-n">${done ? icon('check') : n}</span><div><h3>${title}</h3><p>${text}</p>${body}</div></li>`;
  return `<div class="chat-hello su" data-k="setup"><h2>Welcome to SWARM</h2><p>It runs on this PC only. This copy has no keys in it, and yours stay here, encrypted.</p><ol>
    ${step(1, !open, here ? 'Found on this PC' : 'Nothing found on this PC', here ? 'Nothing is used before you say yes.' : 'No signed-in program, key or running model. That is fine.', `${finds.length ? `<ul class="setup">${finds.map(foundRow).join('')}</ul>` : ''}${!PG.list && !PG.old ? '<p class="muted" role="status">Looking for AI programs. This can take about 10 seconds.</p>' : PG.list?.length ? `${programList()}<button class="btn secondary sm" data-do="programs-check" ${PG.busy ? 'disabled' : ''}>${PG.busy ? 'Looking' : 'Look again'}</button>` : ''}`)}
    ${step(2, ok, 'Add an AI', gateHere() ? 'One is enough. FreeLLMAPI is on this PC. Paste its unified key.' : `One is enough. Recommended: FreeLLMAPI, a free, open source app by someone else that joins many providers. Get it from ${gateLinks()}.`, `<div class="row"><button class="btn ${ok ? 'secondary' : ''} sm" data-do="add-account" data-provider="freellmapi">Connect FreeLLMAPI</button><button class="btn secondary sm" data-do="add-account" data-provider="gemini">Connect a provider directly</button><button class="btn secondary sm" data-do="local-add">Add a local model</button></div>`)}
    ${step(3, false, 'Start', ok ? `${plural((AI.list || []).filter(canDo).length, 'AI')} can work.` : 'Ready as soon as one AI can work.', `<button class="btn sm" data-do="setup-done" ${ok ? '' : 'disabled'}>Start using SWARM</button><p class="muted">From then on, SWARM asks its website once a day for a newer version. It sends nothing about you, and you can turn it off in Settings.</p>`)}</ol></div>`;
}
DO['setup-done'] = async () => { if (!await act(() => post('/api/setup/done'))) return; await readSetup(true); PAGES.chat.draw(); $('chatText').focus(); };

/* ---------- Models on this PC that the owner adds ---------- */
const LO = {data: null, old: false, found: null};
const LOCAL_SAY = {ready: ['Ready', 'ok'], busy: ['Working', 'run'], working: ['Working', 'run'], starting: ['Starting', 'run'], missing: ['File not found', 'err'], stopped: ['Not running', ''], offline: ['Not running', ''], failed: ['Not working', 'err'], problem: ['Not working', 'err']};
const sizeOf = n => (n == null ? '' : n >= 1073741824 ? `${(n / 1073741824).toFixed(1)} GB` : n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`);
async function readLocal() {
  if (LO.old) return;
  try { LO.data = await api('/api/local'); } catch (e) { if (e.status === 404) LO.old = true; else note('The local models could not be read: ' + e.message); }
}
const placeName = m => [m.kind === 'file' ? 'Model file' : 'Server', m.address || m.path, sizeOf(m.size)].filter(Boolean).join(', ');
function localPanel(own4 = () => true) { // which of them this page shows
  if (LO.old || !LO.data) return '';
  const own = (LO.data.models || []).filter(own4), found = (LO.found || []).map((f, i) => ({...f, id: String(i)})).filter(f => !f.known);
  return `<section class="panel local" data-k="local"><div class="panel-head"><h2>Your local models</h2><button class="btn secondary sm" data-do="local-detect">Detect</button><button class="btn sm" data-do="local-add">Add a model</button></div>
    ${LO.found ? (found.length ? `<p class="muted">Found just now. Nothing is used before you add it.</p><ul class="setup">${found.map(f => `<li data-k="f:${esc(f.id)}">${aiFace(aiName(f.name))}<div><strong>${esc(f.name)}</strong><p class="mono">${esc(placeName(f))}</p></div><button class="btn sm" data-do="local-use" data-id="${esc(f.id)}" aria-label="Add ${esc(f.name)}">Add</button></li>`).join('')}</ul>` : '<p class="muted">Nothing new found. Start your model server, or say below which folder holds your model files.</p>') : ''}
    ${own.length ? `<ul class="setup">${own.map(m => { const [word, kind] = LOCAL_SAY[m.state] || [say(m.state), ''], id = `data-id="${esc(m.id)}"`, up = ['ready', 'busy', 'working'].includes(m.state);
      return `<li data-k="${esc(m.id)}">${aiFace(aiName(m.name))}<div><strong>${esc(m.name)}</strong><p class="mono">${esc(placeName(m))}</p>${m.why || !up && m.kind === 'file' && m.can_start === false && m.why_not ? `<small>${esc(m.why || m.why_not)}</small>` : ''}</div>${status(m.state, word, kind)}${(m.can_start ?? m.kind === 'file') && !up && m.state !== 'starting' ? `<button class="btn sm" data-do="local-start" ${id}>Start</button>` : `<button class="btn secondary sm" data-do="local-test" ${id}>Test</button>`}<button class="btn ghost icon sm" data-do="local-menu" data-menu="end" ${id} aria-haspopup="menu" aria-expanded="false" aria-label="Actions for ${esc(m.name)}">${icon('more')}</button></li>`; }).join('')}</ul>` : LO.found ? '' : '<p class="muted">Works with llama.cpp, Ollama, LM Studio and any server that speaks the OpenAI format.</p>'}${foldersPart()}</section>`;
}
/* A browser cannot say where a folder is, so its path is typed, or taken from what SWARM suggests. */
function foldersPart() {
  const own = LO.data.folders || [], more = (LO.data.suggested_folders || []).filter(f => !own.includes(f));
  if (!LO.data.folders) return '';
  return `<details class="folders" data-k="folders"><summary>${own.length ? `Looks for model files in ${plural(own.length, 'folder')}` : 'Look for model files in a folder'}</summary><ul>${own.map(f => `<li data-k="${esc(f)}"><span class="mono">${esc(f)}</span><button class="btn ghost sm" data-do="folder-off" data-path="${esc(f)}" aria-label="Remove ${esc(f)}">Remove</button></li>`).join('')}${more.map(f => `<li data-k="s:${esc(f)}"><span class="mono muted">${esc(f)}</span><button class="btn ghost sm" data-do="folder-on" data-path="${esc(f)}" aria-label="Look in ${esc(f)}">Look here</button></li>`).join('')}</ul>
    <form class="filters" data-send="folder-add"><input class="field mono grow" data-folder placeholder="D:\\Models" aria-label="Folder with model files" spellcheck="false" autocomplete="off"><button class="btn secondary sm">Look there</button></form></details>`;
}
const detect = async body => { const r = await act(() => post('/api/local/detect', body)); if (r) { LO.found = r.found || []; await afterLocal(); } return r; };
DO['folder-on'] = el => detect({folders: [...LO.data.folders, el.dataset.path]});
DO['folder-off'] = el => detect({folders: LO.data.folders.filter(f => f !== el.dataset.path)});
DO['folder-add'] = async form => { const box = (form?.querySelector ? form : document.querySelector('.view.on .folders')).querySelector('[data-folder]'), path = box.value.trim().replace(/^"|"$/g, ''); if (!path) return invalid(box, 'Write the path of the folder.'); if (await detect({folders: [...new Set([...LO.data.folders, path])]})) box.value = ''; };
const afterLocal = async () => { AI.at = 0; await readLocal(); refreshState(); if (['resources', 'accounts'].includes(S.view)) PAGES[S.view].draw(); };
DO['local-detect'] = () => detect({});
const addLocal = async body => {
  const r = await act(() => post('/api/local/add', body));
  if (r) { toast(r.check && !r.check.ok ? `Added, but it does not answer yet. ${r.check.message || ''}` : 'Added', r.check && !r.check.ok ? 'warn' : 'ok'); await afterLocal(); }
  return r;
};
DO['local-use'] = async el => { const f = LO.found[+el.dataset.id]; if (await addLocal(f.kind === 'file' ? {path: f.path, program: f.program || null, name: f.name} : {address: f.address, model: f.model || null, name: f.name})) { f.known = true; PAGES[S.view].draw?.(); } };
const localStep = (step, done) => async el => { const r = await act(() => post(`/api/local/${step}`, {id: el.dataset.id})); if (r) toast(r.ok === false ? `It did not answer. ${r.message || r.error || ''}` : r.seconds != null ? `It answered in ${r.seconds}s` : done, r.ok === false ? 'err' : 'ok'); afterLocal(); };
DO['local-test'] = localStep('test', 'It answered');
DO['local-start'] = localStep('start', 'Starting. It is ready after its first answer.');
DO['local-stop'] = localStep('stop', 'Stopped');
DO['local-menu'] = el => {
  const m = LO.data.models.find(x => x.id === el.dataset.id);
  menu(el, [{label: 'Test', run: () => DO['local-test'](el)}, m.can_stop && {label: 'Stop', run: () => DO['local-stop'](el)}, m.can_remove !== false && '-',
    m.can_remove !== false && {label: 'Remove', danger: true, run: async () => { if (await ask({title: `Remove ${m.name}?`, text: 'SWARM forgets it. The model itself stays on this PC.', action: 'Remove', danger: true})) localStep('remove', 'Removed')(el); }}]);
};
const localKind = () => document.querySelector('[name="locKind"]:checked').value;
const localRows = () => { const file = localKind() === 'file'; $('locAddressRow').hidden = file; $('locPathRow').hidden = $('locProgramRow').hidden = !file; };
$('localForm').addEventListener('change', localRows);
DO['local-add'] = () => {
  if (LO.old) return go('resources/pc');
  document.querySelectorAll('dialog[open]').forEach(d => d.close());
  localRows();
  $('localDialog').showModal();
  $(localKind() === 'file' ? 'locPath' : 'locAddress').focus();
};
$('localForm').onsubmit = async e => {
  e.preventDefault();
  const file = localKind() === 'file', name = $('locName').value.trim(), address = $('locAddress').value.trim(), path = $('locPath').value.trim().replace(/^"|"$/g, '');
  if (file && !/\.gguf$/i.test(path)) return invalid($('locPath'), 'Give the full path of a .gguf file.');
  let url = null;
  if (!file) { try { url = new URL(/^https?:\/\//i.test(address) ? address : 'http://' + address); } catch { return invalid($('locAddress'), 'This is not an address. An example is http://127.0.0.1:8080'); } }
  const away = url && !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname);
  if (away && !await ask({title: 'Use a model on another computer?', text: `What you write goes to ${url.host}. Add it only if that computer is yours.`, action: 'Add it', danger: true})) return;
  if (await addLocal(file ? {path, program: $('locProgram').value.trim().replace(/^"|"$/g, '') || null, name: name || null} : {address: url.href.replace(/\/$/, ''), name: name || null, ...(away ? {other_pc: true} : {})})) { $('localDialog').close(); $('localForm').reset(); }
};
