/* Files that go along with a message: chosen, dropped or pasted. Each is kept by SWARM on this PC first, and goes to an AI only with Send.
   The engine says what fits (attach in GET /api/chat) and what each AI can read (reads in GET /api/ais). Without attach there is no button. */
const AT = {files: [], limits: null, n: 0, left: [], check: null};
const PICS = new Map(); // photos of sent messages, by file, as this page's own copies
const KIND_SAY = {text: 'text', image: 'photos', pdf: 'PDF files', audio: 'sound', video: 'video', other: 'this kind of file'};
const kindOf = f => (/^image\//.test(f.type) ? 'image' : /^video\//.test(f.type) ? 'video' : /^audio\//.test(f.type) ? 'audio' : f.type === 'application/pdf' ? 'pdf' : /^text\/|json|xml|javascript/.test(f.type) || /\.(md|txt|py|js|ts|tsx|jsx|css|html?|json|ya?ml|toml|csv|ps1|cmd|sh|java|c|cpp|h|cs|go|rs|rb|php|sql|ini|cfg|log)$/i.test(f.name) ? 'text' : 'other');
/* Never taken from a folder: secrets, and what only fills it up. */
const PRIVATE = /(^|\/)(\.env[^/]*|id_(rsa|dsa|ecdsa|ed25519)[^/]*|[^/]+\.(pem|key|pfx|p12|kdbx)|\.npmrc|\.netrc|credentials[^/]*)$/i, FILLER = /(^|\/)(\.git|node_modules|__pycache__|\.venv|venv|dist|build|\.next|\.cache)\//;
const sumOf = (k, all = AT.files) => all.reduce((n, f) => n + (f[k] || 0), 0);
/* Who can read a kind: true, false, or null when nobody knows. */
function readable(kind) {
  if (kind === 'other') return false;
  const own = picked(), who = own ? [own] : picks().filter(a => a.can_answer), says = who.map(a => a.reads?.[kind] ?? (kind === 'text' ? true : null));
  return says.includes(true) ? true : says.includes(null) || !who.length ? null : false;
}
const refusedBy = kind => { const own = picked(); return kind === 'other' ? 'No AI can read this kind of file' : own ? `${pickName(own)} cannot read ${KIND_SAY[kind]}` : `None of your AIs can read ${KIND_SAY[kind]} now`; };
function addFiles(list, folder = false) {
  if (!AT.limits) return toast('Files need a newer SWARM engine.', 'err');
  const L = AT.limits, all = [...list].map(f => (f.file ? f : {file: f, path: f.webkitRelativePath || f.name})), hidden = all.filter(x => PRIVATE.test(x.path)), good = all.filter(x => !PRIVATE.test(x.path) && !(folder && FILLER.test(x.path)));
  AT.left = hidden.map(x => ({name: x.path, why: 'may hold keys or passwords'}));
  if (L.max_files && AT.files.length + good.length > L.max_files) return toast(`At most ${plural(L.max_files, 'file')} fit in one message. You chose ${good.length}. Choose fewer, or a smaller folder.`, 'err');
  const big = good.filter(x => L.max_file_bytes && x.file.size > L.max_file_bytes), take = good.filter(x => !big.includes(x));
  AT.left.push(...big.map(x => ({name: x.path, why: `is larger than ${sizeOf(L.max_file_bytes)}`})));
  if (L.max_bytes && sumOf('size') + take.reduce((n, x) => n + x.file.size, 0) > L.max_bytes) return toast(`Together at most ${sizeOf(L.max_bytes)} fit in one message.`, 'err');
  const fresh = take.map(x => { const kind = kindOf(x.file); return {key: ++AT.n, file: x.file, name: x.file.name, path: x.path, size: x.file.size, kind, state: 'waiting', url: kind === 'image' && !/svg/.test(x.file.type) ? URL.createObjectURL(x.file) : '', of: chatOf()}; });
  AT.files.push(...fresh);
  drawAttach();
  sendUp();
}
/* One after another, so that a folder does not hold SWARM up. */
async function sendUp() {
  if (AT.busy) return;
  AT.busy = true;
  for (let f; (f = AT.files.find(x => x.state === 'waiting'));) {
    f.state = 'up';
    drawAttach();
    try {
      const r = await api('/api/chat/files?' + new URLSearchParams({workspace: f.of, name: f.name, path: f.path}), {method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: f.file});
      Object.assign(f, {state: 'ok', id: r.id, kind: r.kind || f.kind, tokens: r.tokens ?? null, note: r.note || ''});
      if (!AT.files.includes(f)) dropUp(f); // taken away while it was on its way
    } catch (e) { AT.files = AT.files.filter(x => x !== f); dropUp(f); AT.left.push({name: f.path, why: '', said: e.message}); }
    f.file = null;
    drawAttach();
  }
  AT.busy = false;
  checkFiles();
}
/* The engine says what the files cost and who can read them, before anything is sent. */
let checkFor = '';
async function checkFiles() {
  const ids = AT.files.filter(f => f.id).map(f => f.id), ai = picked()?.id || null, of = chatOf(), what = JSON.stringify([of, ai, ids]);
  if (what === checkFor) return;
  checkFor = what; AT.check = null;
  if (!ids.length) return;
  try { const r = await post('/api/chat/check', {workspace: of, ai, files: ids}); if (what === checkFor) { AT.check = r; drawAttach(); } } catch (e) { if (e.status !== 404) note('The files could not be checked: ' + e.message); }
}
const dropUp = f => { if (f.url) URL.revokeObjectURL(f.url); f.url = ''; if (f.id) post('/api/chat/files/remove', {id: f.id}).catch(e => note('A file could not be taken back: ' + e.message)); };
const clearAttach = (keep = false) => { for (const f of AT.files) { if (!keep) dropUp(f); } AT.files = []; AT.left = []; AT.check = null; checkFor = ''; drawAttach(); };
/* Why this message cannot go yet, or nothing. */
function attachStop() {
  if (AT.files.some(f => ['waiting', 'up'].includes(f.state))) return 'The files are still being read. Try again in a moment.';
  if (AT.check) return AT.check.ok ? '' : AT.check.why || 'No AI can read these files.';
  const no = AT.files.find(f => readable(f.kind) === false);
  if (no) return `${refusedBy(no.kind)}. Remove ${no.name}, or choose another AI.`;
  const L = roomNow();
  return L.max_tokens && sumOf('tokens') > L.max_tokens ? `This is about ${fmtNum(sumOf('tokens'))} tokens, and at most ${fmtNum(L.max_tokens)} fit. Remove some files.` : '';
}
/* Free accounts take less than your own plan or a model on this PC. */
const roomNow = () => { const a = picked() || AT.check?.ai && picks().find(x => x.id === AT.check.ai.id), own = a && (a.place === 'pc' || ['plan', 'paid'].includes(a.cost)); return {...AT.limits, ...(own ? {} : AT.limits.free || {})}; };
/* A rough idea of what it costs, against what is left where that is known. */
function attachCost() {
  const t = AT.check?.tokens ?? sumOf('tokens'), open = AT.check?.tokens == null && AT.files.some(f => f.state === 'ok' && f.tokens == null), own = picked(), L = roomNow();
  const l = own && (own.limits || []).find(x => x.unit === 'tokens' && x.remaining > 0), part = l && t ? Math.round(t / l.remaining * 100) : null;
  return [`${plural(AT.files.length, 'file')}, ${sizeOf(sumOf('size'))}${L.max_bytes ? ` of ${sizeOf(L.max_bytes)}` : ''}`, t && `about ${fmtNum(t)} tokens${open ? ' or more' : ''}`, !t && open && 'use not known', part != null && `${part}% of what ${pickName(own)} has left`, L.max_tokens && t > L.max_tokens / 2 && (!own || own.place !== 'pc') && 'a lot for a free plan'].filter(Boolean).join(', ');
}
function drawAttach() {
  $('chatPlus').hidden = !AT.limits || C.old;
  if (AT.files.length && AT.files[0].of !== chatOf()) return clearAttach(); // another chat
  if (AT.files.length && !AT.busy) checkFiles(); // the chosen AI may have changed
  const L = AT.limits && roomNow(), t = sumOf('tokens'), b = sumOf('size'), used = !L ? 0 : Math.min(1, Math.max(L.max_tokens ? t / L.max_tokens : 0, L.max_bytes ? b / L.max_bytes : 0));
  const c = AT.check, left = AT.left.slice(0, 3).map(x => x.said ? `${x.name}: ${x.said}` : `${x.name} ${x.why}`).join('. ');
  paint($('chatAttach'), `${AT.left.length ? `<div class="at-left" data-k="left"><span class="st warn"></span><span>Left out: ${esc(left)}${AT.left.length > 3 ? `, and ${AT.left.length - 3} more` : ''}</span><button type="button" data-do="attach-seen" aria-label="Dismiss">${icon('close')}</button></div>` : ''}${!AT.files.length ? '' : `<ul>${AT.files.slice(0, 12).map(f => { const no = c?.ok ? '' : readable(f.kind) === false ? refusedBy(f.kind) : '';
    return `<li class="${no ? 'no' : ''}" data-k="a${f.key}" title="${esc([f.path, no || f.note].filter(Boolean).join('. '))}">${f.url ? `<img src="${esc(f.url)}" alt="">` : icon(f.kind === 'text' ? 'editor' : 'artifacts')}<span><b>${esc(f.name)}</b><small>${no ? esc(no) : ['waiting', 'up'].includes(f.state) ? 'Reading' : `${sizeOf(f.size)}${f.tokens ? `, ~${fmtNum(f.tokens)} tokens` : ''}`}</small></span><button type="button" data-do="attach-remove" data-key="${f.key}" aria-label="Remove ${esc(f.name)}">${icon('close')}</button></li>`; }).join('')}${AT.files.length > 12 ? `<li data-k="more"><span>and ${AT.files.length - 12} more</span></li>` : ''}</ul>
    <div class="at-sum">${bar(used, 'Room used in this message')}<small>${esc(attachCost())}</small><button type="button" class="link" data-do="attach-clear">Remove all</button></div>${c && !c.ok ? `<div class="at-left" data-k="why"><span class="st err"></span><span>${esc(c.why || 'No AI can read these files.')}</span>${(c.instead || []).slice(0, 2).map(a => `<button type="button" class="btn secondary sm" data-do="attach-ai" data-id="${esc(a.id)}">Use ${esc(aiName(a.name))}</button>`).join('')}</div>` : ''}`}`);
}
DO['attach-remove'] = el => { const f = AT.files.find(x => x.key === +el.dataset.key); AT.files = AT.files.filter(x => x !== f); if (f) dropUp(f); drawAttach(); $('chatText').focus(); };
DO['attach-seen'] = () => { AT.left = []; drawAttach(); };
DO['attach-ai'] = el => { pickAi(el.dataset.id); $('chatText').focus(); };
DO['attach-clear'] = () => { clearAttach(); $('chatText').focus(); };
DO['attach-menu'] = el => menu(el, [{label: 'Files, photos and video', sub: AT.limits.max_file_bytes ? `At most ${sizeOf(AT.limits.max_file_bytes)} each` : '', run: () => $('pickFiles').click()}, {label: 'A folder', sub: 'Keys and passwords are left out', run: () => $('pickFolder').click()}]);
for (const [id, folder] of [['pickFiles', false], ['pickFolder', true]]) $(id).onchange = e => { addFiles(e.target.files, folder); e.target.value = ''; $('chatText').focus(); };
$('chatText').addEventListener('paste', e => { const files = [...(e.clipboardData?.files || [])]; if (files.length && AT.limits) { e.preventDefault(); addFiles(files); } });
/* A dropped folder is read with everything in it, up to a little more than what fits. */
async function walkDrop(entry, out, path = '') {
  if (out.length > 2000 || FILLER.test(path + entry.name + '/')) return;
  if (entry.isFile) return out.push({file: await new Promise((ok, no) => entry.file(ok, no)), path: path + entry.name});
  const reader = entry.createReader();
  for (let part; (part = await new Promise((ok, no) => reader.readEntries(ok, no))).length;) for (const x of part) await walkDrop(x, out, path + entry.name + '/');
}
const dropZone = document.querySelector('.chat-main'), carries = e => AT.limits && !$('chatForm').hidden && [...(e.dataTransfer?.types || [])].includes('Files');
dropZone.addEventListener('dragover', e => { if (carries(e)) { e.preventDefault(); dropZone.classList.add('drop'); } });
dropZone.addEventListener('dragleave', e => { if (!dropZone.contains(e.relatedTarget)) dropZone.classList.remove('drop'); });
dropZone.addEventListener('drop', async e => {
  dropZone.classList.remove('drop');
  if (!carries(e)) return;
  e.preventDefault();
  const entries = [...e.dataTransfer.items].map(i => i.webkitGetAsEntry?.()).filter(Boolean), out = entries.length ? [] : [...e.dataTransfer.files];
  try { for (const x of entries) await walkDrop(x, out); addFiles(out, entries.some(x => x.isDirectory)); } catch (err) { toast('It could not be read: ' + err.message, 'err'); }
});
for (const type of ['dragover', 'drop']) addEventListener(type, e => { if ([...(e.dataTransfer?.types || [])].includes('Files') && !dropZone.contains(e.target)) e.preventDefault(); }); // a file beside the chat must not replace this page
/* The bytes need the owner's key, so a photo is fetched and not linked. */
async function readPic(id) {
  PICS.set(id, '');
  try { const key = localStorage.getItem('swarm-owner'), r = await fetch('/api/chat/files/raw?id=' + encodeURIComponent(id), {headers: key ? {'X-Swarm-Owner': key} : {}}); if (!r.ok) return; const b = await r.blob(); if (!/^image\/(png|jpeg|gif|webp|bmp|avif)$/.test(b.type)) return; PICS.set(id, URL.createObjectURL(b)); if (S.view === 'chat') PAGES.chat.draw(); } catch { /* its name stays */ }
}
const picture = f => { if (f.kind !== 'image') return ''; if (!PICS.has(f.id)) readPic(f.id); return PICS.get(f.id) ? `<li class="pic"><img src="${esc(PICS.get(f.id))}" alt="${esc(f.name)}" title="${esc(f.name)}"></li>` : ''; };
const attachedTo = files => (files?.length ? `<ul class="at-sent">${files.slice(0, 8).map(f => picture(f) || `<li>${icon(f.kind === 'text' ? 'editor' : 'artifacts')}<span>${esc(f.name)}</span><small>${sizeOf(f.size)}</small></li>`).join('')}${files.length > 8 ? `<li>and ${files.length - 8} more</li>` : ''}</ul>` : '');
