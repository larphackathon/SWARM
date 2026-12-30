/* The conversations with the lead: one that belongs to no project, and one for each project, with a preview of what was made.
   A chat without a project never touches the project that Files and Git show. What is built there gets a project of its own.
   The lead answers. A mission begins only when something is to be built, and its technical steps stay under Details.
   An engine without a chat of its own (GET /api/chat) starts a mission for each message, as before. */
const C = {general: localStorage.getItem('swarm-chat') === 'general', canGeneral: null, ai: localStorage.getItem('swarm-ai') || '', items: [], file: null, shown: '', of: null, was: new Map(), open: localStorage.getItem('swarm-side') === 'open',
  talk: null, tree: [], from: null, kept: null, more: false, thinking: null, sent: null, old: false, reading: null};
const chatOf = () => (C.general ? '' : S.workspace); // the project this chat belongs to, or none
const begun = () => new Set((C.talk || []).map(m => m.offer?.started || m.build).filter(Boolean));
const here = () => { if (!C.general) return S.runs.filter(r => r.workspace === S.workspace); const ids = begun(); return S.runs.filter(r => ids.has(r.id)); };
const inChat = path => (C.general ? (C.talk || []).some(m => m.workspace === path) || here().some(r => r.workspace === path) : path === S.workspace);
const chatRun = () => S.runs.find(r => r.id === S.arg[0]);
const EXAMPLES = () => [...document.querySelectorAll('#goalExamples [data-example]')].map(b => [b.textContent, b.dataset.example]);
/* What a mission delivered, the page to look at first and its tests last. */
const RANK = {html: 0, pdf: 1, image: 2, markdown: 3, csv: 4}, testFile = a => /(^|[\\/])(tests?|__tests__)[\\/]|^(test_|conftest\.)|[._-](test|spec)\.\w+$/i.test(a.path || a.name) || /^(test_|conftest\.)/i.test(a.name);
const made = id => C.items.filter(a => inChat(a.workspace) && (!id || a.history?.some(h => h.run_id === id))).sort((a, b) => testFile(a) - testFile(b) || (RANK[a.kind] ?? 9) - (RANK[b.kind] ?? 9) || (b.name === 'index.html') - (a.name === 'index.html') || (b.modified_at || '').localeCompare(a.modified_at || ''));
/* Everything this chat can show: what missions made, then the other files of the project, or those its messages name. */
const others = () => (C.general ? (C.talk || []).filter(m => m.workspace && !m.undone).flatMap(m => (m.files || []).map(f => plainFile(m.workspace, f.path))) : C.tree.map(p => plainFile(S.workspace, p)));
function viewable(id) {
  const all = made(id);
  if (!id) for (const f of others()) if (!all.some(a => sameFile(a, f))) all.push(f);
  return all;
}
const fileAt = (of, path) => C.items.find(a => a.workspace === of && a.path === path) || plainFile(of, path);
const reveal = (of, path = '', text = 'Show in folder') => `<button class="btn secondary sm" data-do="reveal" data-of="${esc(of)}" data-path="${esc(path)}">${icon('projects')}${text}</button>`;
const fileRow = (of, path, tag = '') => `<li data-k="${esc(path)}"><button class="file-open" data-do="chat-open" data-of="${esc(of)}" data-path="${esc(path)}" aria-label="Open ${esc(path)}">${icon('editor')}<span class="mono">${esc(path)}</span></button>${tag ? `<span class="tag">${tag}</span>` : ''}</li>`;

PAGES.chat = {
  title: () => (C.general ? 'General chat' : base(S.workspace) || 'Welcome to SWARM'),
  note: () => (C.general ? 'Ask anything. No project needed.' : S.workspace ? 'The chat about this project and its files.' : 'An AI that answers you and builds software on this PC.'),
  actions: () => ((C.general ? viewable().length || C.open : S.workspace) ? `<button class="btn secondary" data-do="chat-side" aria-pressed="${C.open}" aria-controls="chatSide">${icon('preview')}${C.open ? 'Hide preview' : 'Preview'}</button>` : '')
    + (chatItems().length ? `<button class="btn ghost icon" data-do="chat-menu" data-menu="end" aria-haspopup="menu" aria-expanded="false" aria-label="More for this chat">${icon('more')}</button>` : ''),
  open() {
    const run = chatRun();
    if (C.general && run && !begun().has(run.id) && run.workspace === S.workspace) C.general = false; // opened from another page
    if (!S.workspace && S.state && C.canGeneral !== false) C.general = true; // nothing to set up before the first question
    if (C.of !== chatOf()) { Object.assign(C, {of: chatOf(), file: null, shown: '', talk: null, tree: [], from: null, more: false, thinking: null, sent: null}); C.was.clear(); }
    const talk = $('chatTalk'), at = S.arg[0] || '';
    if (talk.dataset.at !== at) { talk.dataset.at = at; talk._html = null; talk.textContent = ''; C.file = at && made(at)[0] || C.file; }
    this.draw();
    this.files();
    readTalk();
    readAis().then(() => this.draw());
    learn(here(), () => this.draw());
    if (S.approvals) readOperator().then(() => this.draw());
  },
  tick() {
    if (C.of !== chatOf() || !S.workspace && !C.general && C.canGeneral !== false) return this.open();
    const done = here().filter(r => C.was.has(r.id) && C.was.get(r.id) !== r.status && r.status === 'succeeded')[0];
    for (const r of here()) C.was.set(r.id, r.status);
    this.draw();
    if (!C.thinking) readTalk();
    if (S.approvals) readOperator().then(() => this.draw()); // what waits is decided here
    readAis().then(() => this.draw());
    learn(here(), () => this.draw());
    if (done) this.files().then(() => { const first = made(done.id)[0]; if (first) showOutput(first); }); // finished work opens by itself
  },
  escape() { if (C.open && small.matches) DO['chat-side'](); },
  async files() {
    try { C.items = (await api('/api/artifacts')).artifacts || []; } catch (e) { note('The outputs could not be read: ' + e.message); }
    if (!C.general && S.workspace) await readProject();
    this.draw();
  },
  draw() {
    if (S.view !== 'chat') return;
    drawHead();
    const run = chatRun(), runs = here(), talk = $('chatTalk'), low = talk.scrollHeight - talk.scrollTop - talk.clientHeight < 80 || !talk._html;
    if (!S.state) return paint(talk, skeleton(6));
    paint($('chatList'), chatPlaces(runs));
    if (!C.old && !C.talk && !S.arg[0] && (C.general || S.workspace)) paint(talk, skeleton(4)); else paint(talk, S.arg[0] ? threadTalk(run) : mainTalk(runs));
    drawSay(run);
    drawSide(run);
    if (low && !talk.querySelector('.chat-hello')) talk.scrollTop = talk.scrollHeight; // a welcome is read from its top
  }};

/* The files that lie in the project, and the last request in the general chat that made any of them. */
async function readProject() {
  const of = S.workspace, flat = nodes => nodes.flatMap(n => (n.kind === 'dir' ? flat(n.children || []) : [n.path]));
  const [tree, general] = await Promise.all([api('/api/workspace/tree?workspace=' + encodeURIComponent(of)).catch(() => null), C.canGeneral === false ? null : api('/api/chat?workspace=&limit=50').catch(() => null)]);
  if (C.general || of !== S.workspace) return;
  if (tree) C.tree = flat(tree.tree || []);
  C.from = general?.messages?.findLast(m => m.workspace === of) || null;
}

/* ---------- Which chat ----------
   The chat without a project stands alone. Each project opens like a drawer, with its missions inside. */
function chatPlaces(runs) {
  const own = S.projects.filter(p => !isTest(p)), few = own.slice(0, 8), now = !C.general && own.find(p => p.path === S.workspace);
  if (now && !few.includes(now)) few.push(now);
  const missions = runs.length ? `<div class="chat-runs">${runs.map(r => `<a href="#${r.kind === 'quick' ? 'mission' : 'chat'}/${esc(r.id)}" class="chat-item" data-k="${esc(r.id)}" ${S.arg[0] === r.id ? 'aria-current="page"' : ''}><span title="${esc(r.goal)}">${esc(r.goal)}</span>${status(r.status)}</a>`).join('')}</div>` : '';
  const here = on => (on && !S.arg[0] ? 'aria-current="page"' : '');
  return `<button class="btn secondary sm chat-pick" data-do="chat-pick" aria-haspopup="menu" aria-expanded="false" aria-label="${esc(C.general ? 'General chat' : base(S.workspace) || 'Choose a chat')}, change chat">${icon(C.general ? 'chat' : 'projects')}<span>${esc(C.general ? 'General chat' : base(S.workspace) || 'Choose a chat')}</span>${icon('chevron')}</button>
    ${C.canGeneral ? `<button class="chat-item main" data-do="chat-general" ${here(C.general)}>${icon('chat')}<span>General chat</span></button>${C.general ? missions : ''}` : ''}
    <div class="chat-head"><h2>Projects</h2><button class="nav-act" data-do="chat-new-project" data-tip="New project" aria-label="New project">${icon('plus')}</button></div>
    ${few.map(p => { const on = p === now; return `<button class="chat-item main" data-do="chat-project" data-path="${esc(p.path)}" data-k="p:${esc(p.path)}" aria-expanded="${on}" ${here(on)}>${icon('projects')}<span>${esc(p.name)}</span>${p.active_tasks ? '<span class="st run"><span class="sr">Working</span></span>' : ''}</button>${on ? missions : ''}`; }).join('') || '<p class="muted">A project keeps files and a chat about them.</p>'}
    ${own.length > few.length ? '<a class="chat-item" href="#projects"><span>All projects</span></a>' : ''}`;
}
/* Opening a project's chat makes it the active project. The general chat leaves the active project alone. */
async function openChat(path) {
  const was = C.general;
  C.general = path === '';
  if (path && !await switchWorkspace(path)) { C.general = was; return; }
  localStorage.setItem('swarm-chat', C.general ? 'general' : 'project');
  go('chat');
}
DO['chat-general'] = () => openChat('');
DO['chat-project'] = async el => { if (!S.projects.some(p => p.path === el.dataset.path)) await refreshProjects(); openChat(el.dataset.path); };
DO['chat-new-project'] = async () => { const was = S.workspace; await newProject(); if (S.workspace !== was) openChat(S.workspace); };
DO['chat-pick'] = el => menu(el, [C.canGeneral && {label: 'General chat', on: C.general, run: DO['chat-general']}, 'Projects',
  ...S.projects.filter(p => !isTest(p)).slice(0, 10).map(p => ({label: p.name, on: !C.general && p.path === S.workspace, run: () => openChat(p.path)})), '-', {label: 'New project', run: DO['chat-new-project']}, {label: 'All projects', href: 'projects'}]);

/* ---------- Which AI ----------
   Automatic lets SWARM choose. A chosen AI answers every message, and when it cannot, that is said and no other steps in. */
const picks = () => (AI.list || []).filter(a => a.can_answer !== undefined);
const picked = () => { const all = picks(); return all.find(a => a.id === C.ai) || all.flatMap(models).find(a => a.id === C.ai); };
/* Claude is one account with several models. A row with one of them chosen stands for that model. */
const models = a => (a.choose || []).map(m => ({...a, id: m.id, one: m, ...(m.can_answer || !a.can_answer ? {} : {can_answer: false, state: m.until ? 'resting' : 'offline', why: m.why, until: m.until, fix: null})}));
const pickName = a => (a.one ? a.one.name : /^claude$/i.test(a.name) ? 'Claude CLI' : aiName(a.name));
const ownState = a => stateOf(a)[0];
const whyNot = a => { const left = a.until ? (Date.parse(a.until) - Date.now()) / 1000 : 0; return [a.why || `It is ${ownState(a).toLowerCase()}.`, left > 0 && `Back in ${fmtDuration(left)}.`].filter(Boolean).join(' '); };
const pickAi = id => { C.ai = id; if (id) localStorage.setItem('swarm-ai', id); else localStorage.removeItem('swarm-ai'); PAGES.chat.draw(); $('chatText').focus(); };
DO['chat-ai'] = el => {
  const all = picks().flatMap(a => (a.can_answer && a.choose?.length ? [...(a.id === C.ai ? [a] : []), ...models(a)] : [a])),
    own = a => ({label: pickName(a), sub: a.place === 'pc' ? 'On this PC' : a.one || /^claude$/i.test(a.name) ? (a.id.startsWith('local:claude') ? 'Your own Claude Code' : `Your ${aiName(a.name)} account${a.cost === 'paid' ? ', billed per use' : ''}`) : a.model || 'Cloud', face: aiMarked(a), side: a.place === 'pc' || !a.can_answer && !a.limit_reached ? '' : meter(a)});
  const claude = a => !!a.one || /^claude$/i.test(a.name), first = (a, b) => claude(b) - claude(a), can = all.filter(a => a.can_answer).sort(first), not = all.filter(a => !a.can_answer).sort(first);
  menu(el, [{label: 'Automatic', sub: 'SWARM picks the best AI for each message', on: !C.ai || !picked(), face: face('lead'), run: () => pickAi('')},
    C.using && {label: `Stop asking ${aiName(C.using.name)} first`, sub: 'SWARM chooses again', run: async () => { if (await act(() => post('/api/chat/use', {workspace: chatOf(), id: null}), 'SWARM chooses again')) readTalk(); }},
    ...can.map(a => ({...own(a), on: a.id === C.ai, run: () => pickAi(a.id)})),
    ...(not.length ? ['Cannot answer now', ...not.map(a => ({...own(a), sub: whyNot(a), hint: a.fix?.label || '', on: a.id === C.ai || undefined, run: () => (a.fix ? go(a.fix.to) : toast(`${pickName(a)}: ${whyNot(a)}`))}))] : []),
    '-', {label: 'Connect another AI', run: () => DO['add-account']()}, {label: 'Add a local model', run: () => DO['local-add']()}]);
};
DO['chat-auto'] = () => pickAi('');

/* ---------- The conversation ----------
   Read while someone looks, and faster while the lead is thinking. */
function readTalk() {
  const of = chatOf();
  if (!of && !C.general || C.old) return Promise.resolve();
  return C.reading ??= api('/api/chat?' + new URLSearchParams({workspace: of, limit: 50})).then(r => {
    if (of !== chatOf()) return;
    AT.limits = r.attach || null; C.using = r.using || null;
    C.kept = r.old || null; // the conversations that were set aside, when the engine keeps them
    C.canGeneral = 'general' in r; // a project's chat answers false: it is not the general one, but there is one
    const had = C.talk || [], ids = new Set(r.messages.map(m => m.id)), first = r.messages[0]?.at || '';
    const older = had.filter(m => !ids.has(m.id) && m.at < first);
    if (!older.length) C.more = !!r.more;
    const wrote = C.talk && r.messages.some(m => m.files?.length && !had.some(h => h.id === m.id)); // its page gets a Preview button at once
    C.talk = [...older, ...r.messages];
    if (wrote) PAGES.chat.files();
    C.thinking = r.thinking || null;
    if (C.sent?.id && (ids.has(C.sent.id) || !r.thinking)) C.sent = null;
  }).catch(e => {
    if (e.status === 404 || !of && e.status === 400) { C.old = e.status === 404; C.canGeneral = C.general = false; if (S.view === 'chat') setTimeout(() => PAGES.chat.open()); } // an engine without this chat
    else { note('The chat could not be read: ' + e.message); C.talk ??= []; }
  }).finally(() => {
    C.reading = null;
    PAGES.chat.draw();
    if (C.thinking && S.view === 'chat' && !C.soon) C.soon = setTimeout(() => { C.soon = 0; readTalk(); }, 700);
  });
}
/* Starting afresh sets the conversation aside. The files stay, and it can come back. */
function chatItems() {
  const set = C.general ? [] : projectItems(S.workspace), old = (C.kept || []).slice(0, 6);
  return [C.kept && C.talk?.length && {label: 'Start this chat afresh', run: clearTalk}, ...(old.length ? ['Earlier conversations', ...old.map(o => ({label: cut(o.first || 'Conversation', 48), sub: `${dayName(o.at)}, ${plural(o.messages, 'message')}`, run: async () => { if (await act(() => post('/api/chat/restore', {workspace: chatOf(), id: o.id}), 'The conversation is back')) freshTalk(); }}))] : []), ...(set.length ? ['Project', ...set] : [])].filter(Boolean);
}
DO['chat-menu'] = el => menu(el, chatItems());
const freshTalk = () => { Object.assign(C, {talk: null, more: false, thinking: null, sent: null, reading: null}); readTalk(); PAGES.chat.files(); };
async function clearTalk() {
  if (await ask({title: 'Start this chat afresh?', text: 'The messages leave this chat, and your files stay. You can bring the conversation back from the same menu.', action: 'Start afresh'}) && await act(() => post('/api/chat/clear', {workspace: chatOf()}), 'This chat is empty now')) freshTalk();
}
DO['chat-older'] = async () => {
  const of = chatOf(), r = await act(() => api('/api/chat?' + new URLSearchParams({workspace: of, before: C.talk[0].id, limit: 50})));
  if (!r || of !== chatOf()) return;
  const talk = $('chatTalk'), below = talk.scrollHeight - talk.scrollTop, ids = new Set(C.talk.map(m => m.id));
  C.talk = [...r.messages.filter(m => !ids.has(m.id)), ...C.talk];
  C.more = !!r.more;
  PAGES.chat.draw();
  talk.scrollTop = talk.scrollHeight - below;
};
/* Web addresses in text that is already escaped. Only http and https open, in a new tab of this browser, and a link under
   other words says which site it leads to. */
let unsure = new Set(); // addresses that the AI wrote from memory
const plainUrl = u => { try { return new URL(u).href.replace(/\/$/, ''); } catch { return u; } };
const link = (url, name) => { let u; try { u = new URL(url.replace(/&amp;/g, '&')); } catch { return ''; } return /^https?:$/.test(u.protocol) && !u.username && !u.password ? `<a href="${esc(u.href)}" target="_blank" rel="noopener noreferrer">${name || url}</a>${name && name !== url ? ` <small class="site">${esc(u.host)}</small>` : ''}${unsure.has(plainUrl(u.href)) ? ' <small class="site" title="The AI wrote this address from memory. It may be wrong.">not checked</small>' : ''}` : ''; };
const linked = t => t.replace(/\[([^\]\n]+)\]\((https?:\/\/(?:[^\s()<>*]|\([^\s()<>*]*\))+)\)|https?:\/\/(?:(?!&(?:quot|lt|gt|#39);)[^\s<>*`])+/gi, (all, name, url) => {
  if (url) return link(url, name) || all;
  let end = all.match(/[.,;:!?'\]]*$/)[0], at = all.slice(0, all.length - end.length);
  while (at.endsWith(')') && at.split(')').length > at.split('(').length) { at = at.slice(0, -1); end = ')' + end; }
  return (link(at) || at) + end;
});
/* An answer may hold lists, bold words, links and code. Everything is escaped first. */
function rich(text, guessed) {
  unsure = new Set((guessed || []).map(plainUrl));
  const line = t => t.split(/(`[^`\n]+`)/).map((x, i) => (i % 2 ? `<code>${/^https?:\/\/\S+$/.test(x.slice(1, -1)) ? linked(x.slice(1, -1)) : x.slice(1, -1)}</code>` : linked(x))).join('').replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
  return esc(text.trim()).split(/(```[\s\S]*?(?:```|$))/).map(part => {
    if (part.startsWith('```')) return `<pre class="log" tabindex="0">${part.replace(/^```[^\n]*\n?/, '').replace(/\n?```$/, '')}</pre>`;
    return part.trim().split(/\n{2,}/).filter(Boolean).map(block => {
      const rows = block.split('\n'), item = /^\s*(?:[-*]|\d+[.)])\s+/;
      if (rows.every(r => item.test(r))) { const tag = /^\s*\d/.test(rows[0]) ? 'ol' : 'ul'; return `<${tag}>${rows.map(r => `<li>${line(r.replace(item, ''))}</li>`).join('')}</${tag}>`; }
      return `<p>${rows.map(r => line(r.replace(/^#{1,4}\s+(.+)$/, '**$1**'))).join('<br>')}</p>`;
    }).join('');
  }).join('');
}
const when = at => (at ? `<time datetime="${esc(at)}">${dayName(at) === 'Today' ? '' : dayName(at) + ' '}${time(at).slice(0, 5)}</time>` : '');
const mine = (key, at, text, files) => `<div class="said mine" data-k="${esc(key)}"><div><small>You ${when(at)}</small>${text ? `<div class="say pre">${linked(esc(text))}</div>` : ''}${attachedTo(files)}</div></div>`;
/* The lead speaks with the name and mark of the AI behind it, so a change of lead is seen. */
const leadName = d => aiName(teamOf(d).find(t => t.seat === 'lead')?.name || '');
/* Behind a gateway, the model's own provider is said too. */
const via = ai => (ai?.through ? ` <span class="via">${ai.through.provider ? `${esc(ai.through.provider)} ` : ''}through ${esc(ai.through.app)}</span>` : '');
const byline = (name, at = '', ai = null) => (name === 'This PC' ? `<b>This PC</b> ${when(at)}` : name ? `<b>${esc(name)}</b>${via(ai)} <span class="seat">Lead</span> ${when(at)}` : `<b>Lead</b> ${when(at)}`);
/* What another AI said when the lead asked it, in its own words and under its own name. */
const other = (o, key, at, by) => { const name = aiName(o.ai?.name) || 'Another AI', text = o.text?.trim(), first = text && brief(text);
  return `<div class="said lead other" data-k="${esc(key)}">${aiFace(name)}<div><small><b>${esc(name)}</b>${via(o.ai)} <span class="seat">Asked by ${esc(by || 'the lead')}</span>${o.seconds >= 1 ? `<span>${fmtDuration(o.seconds)}</span>` : ''}</small>
    <div class="say">${text ? rich(first) + (first !== text ? `<details><summary>Read all of it</summary>${rich(text)}</details>` : '') : `<p>${esc(o.error || 'It gave no answer.')}</p>`}</div>${o.question ? `<details class="did-files"><summary>What it was asked</summary><p class="pre">${esc(o.question)}</p></details>` : ''}</div></div>`; };
const lead = (key, at, html, extra = '', by = '', name = '', ai = null) => `<div class="said lead" data-k="${esc(key)}">${aiFace(name, 'lead')}<div><small${by ? ` title="${by}"` : ''}>${byline(name, at, ai)}</small>${html ? `<div class="say">${html}</div>` : ''}${extra}</div></div>`;
const row = (...buttons) => { const b = buttons.filter(Boolean).join(''); return b ? `<div class="row">${b}</div>` : ''; };
/* What the lead itself says when a mission has ended. The result is shown there, and nowhere else. */
const closing = r => r?.finished_at && r.status !== 'running' && (C.talk || []).find(m => m.role === 'lead' && !m.offer && m.build === r.id && Date.parse(m.at) > Date.parse(r.finished_at) - 10000);
/* A switch to another AI on the way to this answer is said where it happened. */
const switched = m => (m.switched ? `<p class="switched" data-k="${esc(m.id)}-sw"><span class="st ok"></span><span>${m.switched.from ? `Changed from <b>${esc(aiName(m.switched.from.name))}</b> to` : 'Changed to'} <b>${esc(aiName(m.switched.name))}</b>, as you asked.</span></p>` : '') + (m.changes || []).map(c => `<p class="switched" data-k="${esc(m.id + c.id)}"><span class="st warn"></span><span>${changeText(c)}${backAt(c)}</span></p>`).join('');
const answer = (m, own) => switched(m) + (m.others || []).map((o, i) => other(o, `${m.id}-${i}`, m.at, aiName(m.ai?.name))).join('') + reply(m, own);
function reply(m, own = true) { // own: this message is the one that shows its mission
  const by = [m.ai?.name && esc(m.ai.name) + (m.ai.place === 'pc' ? ' on this PC' : ''), m.seconds >= 1 && fmtDuration(m.seconds)].filter(Boolean).join(', ');
  if (m.state === 'failed' && !m.build) return lead(m.id, m.at, `<p>${esc(m.error || 'No AI could answer.')}</p>`, row(`<button class="btn secondary sm" data-do="chat-again" data-id="${esc(m.id)}">Try again</button>`, C.ai && picked() && '<button class="btn ghost sm" data-do="chat-auto">Let SWARM choose</button>', '<a class="btn ghost sm" href="#overview">See your AIs</a>'), by, aiName(m.ai?.name));
  const id = m.offer?.started || m.build, of = S.runs.find(r => r.id === id), last = of && closing(of), ends = last?.id === m.id ? [...result(of, known(of))[1], ['failed', 'blocked'].includes(of.status) && `<a class="btn ghost sm" href="#mission/${esc(of.id)}">${of.status === 'blocked' ? 'Why is this blocked?' : 'See why'}</a>`].filter(Boolean) : [], run = own && !last && of;
  const page = m.files?.length && !m.undone && C.items.filter(a => a.workspace === (m.workspace || S.workspace) && m.files.some(f => f.path === a.path)).sort((a, b) => testFile(a) - testFile(b) || (RANK[a.kind] ?? 9) - (RANK[b.kind] ?? 9) || (b.name === 'index.html') - (a.name === 'index.html'))[0];
  const at = m.workspace || S.workspace, list = m.files?.length && !(m.files.length === 1 && page && !m.undone) ? `<ul class="file-list">${m.files.map(f => (m.undone ? `<li><span class="mono">${esc(f.path)}</span></li>` : fileRow(at, f.path, f.change === 'new' ? 'New' : ''))).join('')}</ul>` : '';
  const files = !list ? '' : m.undone ? `<div class="did-files"><div class="undone"><span class="st warn"></span>You undid this${m.undone === true ? '' : ` ${ago(m.undone)}`}. ${m.files.every(f => f.change === 'new') ? `${m.files.length === 1 ? 'The file is' : 'These files are'} no longer in the project.` : 'The files are as they were before.'}</div>${list}</div>` : m.files.length > 4 ? `<details class="did-files"><summary>${plural(m.files.length, 'file')} changed</summary>${list}</details>` : `<div class="did-files">${list}</div>`;
  const T = m.undone ? null : m.tests, tests = !T?.state && !T?.text ? '' : `<div class="did-files tests">${!T.state ? `<span class="muted">${esc(T.text)}</span>` : status(T.state, {running: 'Running the tests', passed: 'The tests passed', failed: 'The tests did not pass'}[T.state] || say(T.state), {running: 'run', passed: 'ok', failed: 'err'}[T.state] || '')}${T.state && T.text ? `<details><summary>What the tests said</summary><pre class="log" tabindex="0">${esc(T.text)}</pre></details>` : ''}</div>`;
  const act = m.approval && !['waiting'].includes(m.approval.state) ? `<div class="did-files">${status(m.approval.state, {approved: 'You allowed it', refused: 'You refused it', done: 'Done', failed: 'It did not work', expired: 'It expired'}[m.approval.state] || say(m.approval.state), {done: 'ok', approved: 'run', failed: 'err', refused: 'warn', expired: 'warn'}[m.approval.state] || '')} <span>${esc(m.approval.text || '')}</span>${m.approval.result ? `<p class="pre">${esc(m.approval.result)}</p>` : ''}${/^https:\/\//.test(m.approval.link || '') ? `<a href="${esc(m.approval.link)}" target="_blank" rel="noopener noreferrer">Open it in ${esc(m.approval.app || 'the app')}</a>` : ''}</div>` : '';
  return lead(m.id, m.at, rich(m.text || '', m.unsure_links), act + files + tests + (m.apps?.length && !m.approval ? `<p class="fine">Looked in ${m.apps.map(esc).join(', ')}</p>` : '') + row(m.connect && `<a class="btn sm" href="#apps">Connect ${esc(m.connect.name)}</a>`, ...ends, page && !ends.some(b => b.includes('chat-show')) && `<button class="btn sm" data-do="chat-open" data-path="${esc(page.path)}" data-of="${esc(page.workspace)}">${icon('preview')}Preview ${esc(page.name)}</button>`, m.files?.length && !m.undone && reveal(at, m.files.length === 1 || !page ? m.files[0].path : page.path), T && T.state !== 'running' && `<button class="btn secondary sm" data-do="chat-test" data-id="${esc(m.id)}" title="${esc(T.command || '')}">${T.state ? 'Run the tests again' : 'Run the tests'}</button>`, m.undo && `<button class="btn ghost sm" data-do="chat-undo" data-id="${esc(m.id)}">Undo</button>`, m.undone && m.redo && `<button class="btn secondary sm" data-do="chat-redo" data-id="${esc(m.id)}">Bring it back</button>`,
    C.general && m.workspace && `<button class="btn ghost sm" data-do="chat-project" data-path="${esc(m.workspace)}">Open project ${esc(base(m.workspace))}</button>`,
    m.offer && !id && `<button class="btn sm" data-do="chat-build" data-id="${esc(m.id)}">Build it</button><button class="btn ghost sm" data-do="chat-more" data-goal="${esc(m.offer.goal)}">Change it first</button>`) + (run ? work(run) : ''), m.from === 'pc' ? '' : by, m.from === 'pc' ? 'This PC' : aiName(m.ai?.name), m.ai);
}

/* ---------- A mission in plain words ----------
   What a person wants to know: who works on it, how far it is, and what came out. */
const SEAT = {lead: 'Lead', builder: 'Builder', specialist: 'Specialist'};
const seatOf = r => (r === 'mainlead' ? 'lead' : ['backend', 'frontend', 'database', 'debugging', 'testing', 'performance'].includes(r) ? 'builder' : 'specialist');
/* At most three: the lead, the builder, and the one specialist that worked last. */
function teamOf(d) {
  if (d?.team) return d.team.slice(0, 3);
  const all = Object.values(d?.agents || {}).filter(a => a.status !== 'waiting'), pick = seat => { const of = all.filter(a => seatOf(a.role) === seat); return of.find(a => a.status === 'working') || of.at(-1); };
  return Object.keys(SEAT).map(seat => { const a = pick(seat); return a && {seat, label: seat === 'specialist' ? roleOf(a.role) : SEAT[seat], name: a.actual_model || a.model || '', state: d.live && a.status === 'working' ? 'working' : 'ready', doing: ''}; }).filter(Boolean);
}
/* What is happening at this moment, in one line. */
const NOW = {Plan: 'Working out what to do', Build: 'Making the files', Check: 'Trying it out', Review: 'Looking it over', Deliver: 'Finishing'};
function nowOf(d) {
  const said = d.progress?.at(-1)?.text, step = missionSteps(d).find(s => ['now', 'held'].includes(s.state));
  return said || (step?.name === 'Check' && (d.repairs || []).length ? 'Fixing what did not work yet' : NOW[step?.name]) || 'Starting';
}
const people = d => { const t = teamOf(d).filter(a => a.seat !== 'lead'); // the lead is the one speaking
  return t.length ? `<ul class="people" aria-label="Who helps">${t.map(a => { const name = aiName(a.name), seat = a.label || SEAT[a.seat]; return `<li class="${a.state === 'working' ? 'on' : ''}" data-k="${esc(a.seat)}">${aiFace(name, a.seat)}<span>${esc(name || seat)}</span>${name ? `<span class="seat">${esc(seat)}</span>` : ''}${a.state === 'working' ? '<span class="sr">, working</span>' : ''}</li>`; }).join('')}</ul>` : ''; };
const busyLine = text => `<div class="thinking"><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span><span>${esc(text)}</span></div>`;
/* The first words of a long answer. All of it is one press away. */
const brief = text => { const first = text.trim().split(/\n\s*\n/)[0]; if (first.length <= 260) return first; const at = first.slice(0, 260), end = at.lastIndexOf('. '); return end > 60 ? at.slice(0, end + 1) : at.replace(/\s+\S*$/, '') + '\u2026'; };
/* A result that nobody else looked at has to say so. */
const notReviewed = d => (['skipped', 'same_ai'].includes(d?.review?.state) ? `\n\n${d.review.why || (d.review.state === 'skipped' ? 'No other AI reviewed this result.' : 'The AI that made this also reviewed it. No other AI did.')}` : '');
const ENDED = {cancelled: 'You stopped it.', interrupted: 'It was interrupted, because SWARM closed.', failed: 'It did not work out.', blocked: 'It is stuck.'};
const show = r => { const f = made(r.id)[0]; return f ? `<button class="btn sm" data-do="chat-show" data-id="${esc(r.id)}">${icon('preview')}Preview ${esc(f.name)}</button>` : ''; };
/* How it ended, or how far it is, with what can be done next. */
function result(r, d, all = false) { // all: with the engine's own reason, for the mission's own chat
  if (r.status === 'queued') return ['It starts when the current mission ends.', [`<button class="btn secondary sm" data-do="unqueue" data-id="${esc(r.id)}">Remove</button>`]];
  if (never(r)) return ['You removed it before it began.', []];
  if (r.status === 'running') return [d?.paused ? 'Paused. Nothing new starts until you continue.' : '', []];
  const n = d?.files_written?.length, kept = n ? ` ${plural(n, 'file')} ${n === 1 ? 'is' : 'are'} kept.` : '', again = r.resumable !== false ? `<button class="btn secondary sm" data-do="chat-resume" data-id="${esc(r.id)}">Continue it</button>` : '';
  if (r.status === 'succeeded') return [(d?.summary || 'Done.') + notReviewed(d), [show(r)]];
  const stop = r.status === 'blocked' && d?.blocked?.why;
  return [`${stop ? `${ENDED.blocked} ${stop}` : ENDED[r.status] || say(r.status)}${kept}${all && !stop && ['failed', 'blocked'].includes(r.status) && d?.summary ? '\n\n' + d.summary : ''}`, [again, show(r)]];
}
/* The mission inside the main conversation: only what it is doing, or what came out. */
function work(r) {
  const d = known(r), open = name => `<a class="btn ghost sm" href="#${r.kind === 'quick' ? 'mission' : 'chat'}/${esc(r.id)}">${name}</a>`;
  if (r.status === 'running' && !d?.paused) return `<div class="say">${busyLine(d ? nowOf(d) : 'Starting')}</div>${d ? people(d) : ''}${row(open('Follow it'))}`;
  const [text, buttons] = result(r, d), long = r.status === 'succeeded' && brief(text) !== text.trim();
  return `<div class="say">${rich(r.status === 'succeeded' ? brief(text) : text)}</div>${row(...buttons, long && open('Read all'), ['failed', 'blocked'].includes(r.status) && `<a class="btn ghost sm" href="#mission/${esc(r.id)}">${r.status === 'blocked' ? 'Why is this blocked?' : 'See why'}</a>`)}`;
}
const needs = () => { const own = S.live && here().some(r => r.id === S.live.id), wait = S.approvals ? O.data?.pending || [] : [], out = [wait.length ? wait.map(approvalCard).join('') : S.approvals ? approvalCall(S.approvals) : '', ...(own ? missionAlerts(S.live, true) : [])].join(''); return out ? `<div class="stack" data-k="needs">${out}</div>` : ''; };
function mainTalk(runs) {
  const talk = C.talk || [], told = new Map(), since = C.more ? talk[0]?.at || '' : '';
  for (const m of talk) { const id = m.role === 'lead' && (m.offer?.started || m.build); if (id && !told.has(id)) told.set(id, m.id); }
  /* Missions that began without a message, or before the lead had a chat, stand at their own time. */
  const alone = runs.filter(r => !told.has(r.id) && (r.started_at || '9') >= since).map(r => ({at: r.started_at || '9', html: mine(r.id + 'q', r.started_at, r.goal) + lead(r.id + 'a', r.finished_at || '', '', work(r), '', leadName(known(r)))}));
  if (!S.workspace && !C.general || !talk.length && !alone.length && !C.sent && !C.thinking) return welcome();
  const said = talk.map(m => ({at: m.at, html: m.role === 'owner' ? mine(m.id, m.at, m.text, m.attachments) : answer(m, told.get(m.offer?.started || m.build) === m.id)}));
  return `${C.more ? '<button class="btn ghost sm older" data-do="chat-older">Show earlier messages</button>' : ''}${[...said, ...alone].sort((a, b) => a.at.localeCompare(b.at)).map(x => x.html).join('')}${pending()}${needs()}${noAI()}`;
}
/* Every AI was removed after the first messages: say so, because the message box is gone too. */
const noAI = () => AI.list && !canAsk() ? `<div class="stack" data-k="noai"><div class="callout warn"><div><strong>No AI is connected</strong><p>Your messages are kept. Connect an AI to go on.</p></div><button class="btn sm" data-do="add-account">Connect an account</button></div></div>` : '';
const canAsk = () => hasAI() || AI.list?.some(a => a.id !== 'local:claude' && ['resting', 'problem', 'offline'].includes(a.state)); // one that rests still leaves the box, with the reason below it
/* What was just sent, and that the lead is at it. */
function pending() {
  const t = C.thinking || C.sent && {}, ask = t?.asking, name = t?.doing === 'Running the tests' ? 'This PC' : aiName(t?.ai?.name || picked()?.name || AI.list?.find(a => a.seat === 'lead' && ['ready', 'working'].includes(a.state))?.name);
  return `${C.sent ? mine('sent', '', C.sent.text, C.sent.files) : ''}${t ? `<div class="said lead" data-k="thinking" role="status">${aiFace(name, 'lead')}<div><small>${byline(name)}</small><div class="say">${busyLine(ask ? `Asking ${aiName(ask.name)}` : t.doing || 'Thinking')}</div>${!canAsk() && C.thinking ? row('<button class="btn secondary sm" data-do="chat-stop">Stop</button>') : ''}</div></div>` : ''}`;
}
function threadTalk(r, saying = true) {
  if (!r) return empty('This mission is not in the latest list', 'Its record is still on this PC.', '<a class="btn secondary sm" href="#chat">Back to the chat</a>');
  const d = known(r), live = r.status === 'running', events = (live && S.active?.id === r.id ? S.active.events : d?.events) || [], [text, buttons] = result(r, d, true), last = closing(r), told = last && r.status === 'succeeded';
  const about = (C.talk || []).filter(m => m.build === r.id && m.at > (r.started_at || '') && !m.offer && (m !== last || told)), heard = new Set(about.map(m => m.text));
  const notes = events.filter(e => e.type === 'owner_guidance').map(e => ({at: e.at, text: e.message.replace(/^You said: /, '')})).filter(n => !heard.has(n.text));
  const said = [...about.map(m => ({at: m.at, html: m.role === 'owner' ? mine(m.id, m.at, m.text, m.attachments) : answer(m, false)})), ...notes.map(n => ({at: n.at, html: mine(n.at, n.at, n.text)}))].sort((a, b) => a.at.localeCompare(b.at));
  const log = events.filter(e => !quiet(e)).slice(-80);
  return `${mine('goal', r.started_at, d?.goal || r.goal)}${live && d && !d.paused ? lead('now', '', busyLine(nowOf(d)), people(d), '', leadName(d)) : ''}${said.map(x => x.html).join('')}
    ${text && !told ? lead('end', r.finished_at || '', rich(text), row(...buttons), '', leadName(d)) : ''}${saying ? pending() : ''}${live && d ? `<div class="stack" data-k="alerts">${missionAlerts(d).filter(a => !a.includes('data-k="paused"')).join('')}</div>` : ''}
    ${log.length ? `<details class="tech" data-k="tech"><summary>Technical details</summary><ol>${log.map((e, i) => `<li data-k="${esc(e.at + i)}"><time>${time(e.at).slice(0, 5)}</time><b>${esc(roleOf(e.role))}</b><span>${esc(e.message)}</span></li>`).join('')}</ol><a class="link" href="#mission/${esc(r.id)}">Everything about this mission</a></details>` : ''}`;
}
/* The first use, and a project without a word: what to do, in order, and something to press. */
function welcome() {
  if (settingUp()) return setupView();
  if (!hasAI() || !S.workspace && !C.general) return `<div class="chat-hello"><h2>${C.general ? 'Connect an AI to begin' : 'Set up in two steps'}</h2><p>After this, you only write what you want.</p><ol class="setup">
    ${[[...accountStep('OpenRouter, Google Gemini and Groq have free plans. SWARM needs at least one AI.'), '<button class="btn sm" data-do="add-account">Connect an account</button>'], ...(C.general ? [] : [[!!S.workspace, 'Create a project', 'A folder on this PC for the files.', '<button class="btn sm" data-do="new-project">New project</button>']])].map(([ok, name, text, button]) => `<li class="${ok ? 'ok' : ''}">${ok ? icon('check') : '<i></i>'}<div><strong>${name}</strong><p>${text}</p></div>${ok ? '<span class="muted">Done</span>' : button}</li>`).join('')}</ol></div>`;
  if (!C.general && C.tree.length) return `<div class="chat-hello has-files"><h2>What is in this project</h2>${C.from ? `<p>This came from your <button class="link" data-do="chat-general">General chat</button>. Ask here to change it.</p>` : '<p>Open a file to read it, or ask for a change below.</p>'}
    <ul class="file-list">${C.tree.slice(0, 6).map(p => fileRow(S.workspace, p)).join('')}</ul>
    <div class="row">${reveal(S.workspace, '', 'Open folder')}<a class="btn ghost sm" href="#files">${C.tree.length > 6 ? `All ${C.tree.length} files` : 'Edit files'}</a></div></div>`;
  return `<div class="chat-hello"><h2>What would you like to do?</h2><p>${C.old ? 'Say what you want built. The team works on it, and the result opens beside this chat.' : C.general ? 'Ask a question, or say what you want built. This chat belongs to no project. When something is made here, it gets a project of its own.' : 'Ask a question, or say what you want built. Small things are answered here. For bigger work the lead brings in a builder, and the result opens beside this chat.'}</p>
    <div class="row">${EXAMPLES().map(([name, text]) => `<button class="btn secondary sm" data-do="chat-example" data-example="${esc(text)}">${esc(name)}</button>`).join('')}</div>${startList()}</div>`;
}

/* ---------- Saying something ---------- */
function drawSay(run) {
  const live = run?.status === 'running', d = run && known(run), busy = !C.old && (C.thinking || C.sent);
  const ready = (S.workspace || C.general) && canAsk(),
    own = picked();
  $('chatForm').hidden = !ready || settingUp() && !C.talk?.length || S.arg[0] && !run;
  $('chatText').placeholder = live ? 'Say something about this mission' : C.old ? 'Say what you want built' : own ? `Message ${pickName(own)}` : 'Message your lead';
  $('chatText').setAttribute('aria-label', 'Message');
  $('chatSend').textContent = busy ? 'Stop' : 'Send';
  $('chatSend').classList.toggle('secondary', !!busy);
  $('chatAi').hidden = C.old || !picks().length;
  paint($('chatAi'), `<span class="sr">Who answers:</span>${own ? aiMarked(own) : face('lead')}<span>${esc(own ? pickName(own) : C.using ? `${aiName(C.using.name)} first` : 'Automatic')}</span>${own ? meter(own) : ticks(picks())}${icon('chevron')}`);
  paint($('chatHint'), C.old && !live ? `This starts a mission${S.running ? ' when the current one ends' : ''}. <button type="button" class="link" data-do="chat-more">More options</button>`
    : AI.list && !AI.list.some(a => ['ready', 'working'].includes(a.state)) ? 'No AI can answer now. <a href="#overview">See why</a>'
    : own && !own.can_answer ? `${esc(pickName(own))} cannot answer now. ${esc(whyNot(own))} ${own.fix ? `<a href="#${esc(own.fix.to)}">${esc(own.fix.label)}</a> or ` : ''}<button type="button" class="link" data-do="chat-auto">let SWARM choose</button>` : '');
  drawAttach();
  paint($('chatTop'), run ? `<div class="chat-now"><a class="btn ghost sm" href="#chat">${icon('back')}Chat</a><h2 title="${esc(run.goal)}">${esc(run.goal)}</h2>${status(run.status, d?.paused ? 'Paused' : live ? 'Working on it' : say(run.status), d?.paused ? 'warn' : tone(run.status))}
      ${live && d ? `<button class="btn secondary sm" data-do="chat-pause">${d.paused ? 'Continue' : 'Pause'}</button><button class="btn danger sm" data-do="mission-stop">Stop</button>` : ''}</div>` : '');
}
DO['chat-send'] = async () => {
  const box = $('chatText'), text = box.value.trim(), run = chatRun(), live = run?.status === 'running', of = chatOf();
  if (!C.old && (C.thinking || C.sent)) return DO['chat-stop']();
  if (!text && !AT.files.length) return box.focus();
  const clear = () => { box.value = ''; box.style.height = ''; $('chatTalk')._html = null; }; // drawn afresh, so it scrolls to what was said
  if (C.old) {
    const r = await act(() => (live ? post('/api/missions/guide', {run_id: run.id, text}) : post('/api/missions/run', {goal: text, workspace: of, preferred_model: null})));
    if (!r) return;
    clear();
    await refreshState();
    if (!live && S.arg[0]) go('chat');
    return;
  }
  const stop = attachStop();
  if (stop) return toast(stop, 'err');
  const files = AT.files.map(({id, name, kind, size, url}) => { if (url) PICS.set(id, url); return {id, name, kind, size}; });
  C.sent = {text, files};
  clear();
  if (S.arg[0] && !live) go('chat'); else PAGES.chat.draw();
  const r = await act(() => post('/api/chat', {workspace: of, text, ...(live ? {build: run.id} : {}), ...(files.length ? {files: files.map(f => f.id)} : {}), ...(picks().length ? {ai: picked()?.id || null} : {})}));
  if (of !== chatOf()) return;
  if (!r) { C.sent = null; if (!box.value) box.value = text; PAGES.chat.draw(); return; } // nothing is lost when it could not be sent
  clearAttach(true); // they belong to the message now
  if (C.sent) C.sent.id = r.id;
  await C.reading;
  readTalk();
};
DO['chat-stop'] = async () => { await act(() => post('/api/chat/stop', {workspace: chatOf()}), 'Stopped'); readTalk(); };
DO['chat-again'] = el => {
  const i = C.talk.findIndex(m => m.id === el.dataset.id), asked = C.talk.slice(0, i).findLast(m => m.role === 'owner');
  if (!asked) return;
  $('chatText').value = asked.text;
  DO['chat-send']();
};
DO['chat-build'] = async el => { const r = await act(() => post('/api/chat/build', {workspace: chatOf(), id: el.dataset.id})); if (r) { await refreshState(); await readTalk(); } };
DO['chat-test'] = async el => { if (await act(() => post('/api/chat/test', {workspace: chatOf(), id: el.dataset.id}))) readTalk(); };
DO['chat-redo'] = async el => { if (await act(() => post('/api/chat/redo', {workspace: chatOf(), id: el.dataset.id}), 'The change is back')) { readTalk(); PAGES.chat.files(); } };
DO['chat-undo'] = async el => { if (await act(() => post('/api/chat/undo', {workspace: chatOf(), id: el.dataset.id}), 'Undone. The files are as they were before')) { C.file = null; await Promise.all([readTalk(), PAGES.chat.files()]); if (C.open && !viewable(chatRun()?.id).length) setSide(false); } };
DO['chat-open'] = el => showOutput(fileAt(el.dataset.of, el.dataset.path));
$('chatText').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (C.old || !C.thinking && !C.sent) DO['chat-send'](); } });
$('chatText').addEventListener('input', e => { e.target.style.height = ''; e.target.style.height = Math.min(innerHeight * .36, e.target.scrollHeight + 2) + 'px'; });
DO['chat-example'] = el => { $('chatText').value = el.dataset.example; $('chatText').dispatchEvent(new Event('input')); $('chatText').focus(); };
DO['chat-more'] = el => { const text = el.dataset.goal || $('chatText').value; DO['new-mission'](); if (text) $('goalInput').value = text; };
DO['chat-pause'] = async () => { await act(() => post('/api/missions/pause', {run_id: S.live.id, paused: !S.live.paused})); await refreshState(); };
DO['chat-resume'] = el => resume(el.dataset.id);

/* ---------- The preview beside the chat ---------- */
function drawSide(run) {
  const el = $('chatSide'), files = viewable(run?.id);
  el.hidden = !C.open;
  $('chatWork').classList.toggle('open', C.open);
  if (!C.open) return;
  if (C.file && !files.some(a => sameFile(a, C.file)) || !C.file) C.file = files[0] || null;
  const f = C.file, now = f ? `${f.workspace}/${f.path}@${f.modified_at}` : `none ${run?.status || ''}`;
  paint($('chatFiles'), `${files.length > 1 ? `<select class="field grow" data-do="chat-file" aria-label="File to preview">${files.slice(0, 100).map((a, i) => `<option value="${i}" ${sameFile(a, f) ? 'selected' : ''}>${esc(a.path)}</option>`).join('')}</select>` : `<span class="mono grow">${esc(f?.path || 'Preview')}</span>`}
    ${f ? `<button class="btn ghost icon sm" data-do="chat-reload" data-tip="Reload" aria-label="Reload the preview">${icon('refresh')}</button><button class="btn ghost icon sm" data-do="reveal" data-of="${esc(f.workspace)}" data-path="${esc(f.path)}" data-tip="Show in folder" aria-label="Show in the Windows folder">${icon('projects')}</button><button class="btn secondary sm" data-do="chat-large">Open large</button>` : ''}<button class="btn ghost icon sm" data-do="chat-side" aria-label="Close the preview"><svg><use href="#i-close"/></svg></button>`);
  if (C.shown === now) return;
  C.shown = now;
  if (f) fillFile(f, $('chatBody'), () => C.shown === now); else $('chatBody').innerHTML = empty('Nothing to preview yet', run?.status === 'running' ? 'The team is still working. What it makes opens here.' : run ? 'This mission left no files.' : 'What SWARM makes here opens in this place.');
}
function setSide(on) { C.open = on; localStorage.setItem('swarm-side', on ? 'open' : 'shut'); C.shown = on ? '' : 'shut'; if (!on) $('chatBody').textContent = ''; PAGES.chat.draw(); }
const showOutput = f => { C.file = f; setSide(true); };
DO['chat-side'] = () => setSide(!C.open);
DO['chat-show'] = el => showOutput(made(el.dataset.id)[0]);
DO['chat-file'] = el => { C.file = viewable(chatRun()?.id)[+el.value]; PAGES.chat.draw(); };
DO['chat-reload'] = () => { C.shown = ''; PAGES.chat.files(); };
DO['chat-large'] = () => { const f = C.file; if (f.plain) return switchWorkspace(f.workspace).then(ok => ok && openFile(f.path)); go('outputs'); openArtifact(f); };
