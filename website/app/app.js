/* SWARM shell: pages and addresses, sidebar, status bar, projects, files, preview, terminal, search. ui.js is loaded before it. */
const S = {
  view: '', arg: [],
  workspace: '', projects: [], treeFiles: [],
  openTabs: [], activeTab: null, // tabs: {path, content, savedContent, dirty}
  state: null, runs: [], models: [], providers: {}, active: null, running: false, approvals: 0, live: null,
  termHistory: [], termHistIdx: -1, termRunning: false,
  log: [], // what went wrong in this window, shown in Activity
};
const note = message => { S.log.unshift({at: new Date().toISOString(), message}); S.log.length = Math.min(S.log.length, 50); };

/* ---------- Pages ----------
   A page says its title, note, actions and tabs, and how it opens. Every page gets the same header from them.
   Addresses: #page/part/part. Pages are added by the files that own them:
   PAGES.name = {title, note, crumb, actions, tabs, open(...parts), tick()}. Text values may be functions. */
const PAGES = {};
const MOVED = {ai: 'overview', history: 'missions', editor: 'files', artifacts: 'outputs', operator: 'approvals', usage: 'models/usage', analytics: 'models/performance', diffs: 'mission/latest/changes', agents: 'specialists', home: 'overview', providers: 'models', apps_page: 'apps', shortcuts: 'settings/shortcuts', privacy: 'settings/privacy', updates: 'settings'};
const val = x => (typeof x === 'function' ? x() : x) || '';
const go = to => { if (location.hash === '#' + to) openPage(); else location.hash = to; };
function openPage() {
  const [first, ...rest] = decodeURIComponent(location.hash.slice(1)).split('/');
  const name = MOVED[first] ? MOVED[first].split('/')[0] : first;
  const arg = MOVED[first] ? MOVED[first].split('/').slice(1) : rest;
  const next = PAGES[name] ? name : 'chat', same = next === S.view;
  if (first && !PAGES[name]) toast(`There is no page called ${first.slice(0, 40)}. This is the chat.`, 'warn');
  S.view = next;
  S.arg = PAGES[name] ? arg : [];
  openMenu?.close(false);
  drawer(false);
  const nav = {mission: 'missions', resources: 'accounts'}[next] || next, before = navMark();
  for (const a of document.querySelectorAll('[data-view]')) { if (a.dataset.view === nav) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); }
  groupOpen(!!document.querySelector('.nav-group[data-group] [aria-current]') || localStorage.getItem('swarm-more') === 'open', false);
  for (const v of document.querySelectorAll('.view')) v.classList.toggle('on', v.id === 'view-' + next);
  if (!same) { $('view-' + next).scrollTop = 0; $('view-' + next).classList.remove('under'); slide(before, navMark(), '::before'); }
  const tab = tabMark();
  drawHead();
  if (same) slide(tab, tabMark(), '::after');
  PAGES[next].open?.(...S.arg);
  drawPeek();
}
/* The mark of the current page or tab moves from the old place to the new one. */
const placeOf = el => el && {el, r: el.getBoundingClientRect()};
const navMark = () => placeOf(document.querySelector('.side-nav [aria-current]'));
const tabMark = () => placeOf(document.querySelector('.page-head .tabs [aria-current]'));
function slide(from, to, part) {
  if (!from || !to || calm.matches || !from.r.width || !to.r.width) return;
  const dx = from.r.left - to.r.left, dy = from.r.top - to.r.top;
  if (dx || dy) to.el.animate([{transformOrigin: 'left', transform: `translate(${dx}px, ${dy}px) scaleX(${dy ? 1 : from.r.width / to.r.width})`}, {transformOrigin: 'left', transform: 'none'}], {duration: 320, easing: 'cubic-bezier(.22, 1, .36, 1)', pseudoElement: part});
}
const PROJECT_PAGES = new Set(['files', 'git', 'memory']); // these show one project, so they say which and can change it
function drawHead() {
  const p = PAGES[S.view];
  if (!p) return;
  const tabs = val(p.tabs) || [], title = val(p.title), actions = (PROJECT_PAGES.has(S.view) && S.projects.length ? `<button class="btn secondary" data-do="project-menu" data-menu="end" aria-haspopup="menu" aria-expanded="false" aria-label="Project ${esc(base(S.workspace) || 'not chosen')}, change it">${icon('projects')}${esc(base(S.workspace) || 'Choose a project')}${icon('chevron')}</button>` : '') + val(p.actions), text = val(p.note);
  $('pageHead').dataset.page = S.view;
  paint($('pageHead'), `<div class="ph-row"><div class="ph-title">${p.crumb ? `<a class="crumb" href="#${p.crumb[0]}">${icon('back')}${p.crumb[1]}</a>` : ''}<h1 title="${esc(title)}">${esc(title)}</h1>${text ? `<div class="ph-note">${text}</div>` : ''}</div>
    ${actions ? `<div class="ph-actions">${actions}</div>` : ''}</div>${val(p.extra)}
    ${tabs.length ? `<nav class="tabs" aria-label="${esc(title.slice(0, 60))}: parts">${tabs.map(([to, label, count]) => `<a href="#${to}" data-k="${to}" ${to === [S.view, ...S.arg].join('/') || to === val(p.tab) ? 'aria-current="page"' : ''}>${label}${count ? `<small>${count}</small>` : ''}</a>`).join('')}</nav>` : ''}`);
  document.title = `${S.approvals ? `(${S.approvals}) ` : ''}${title.slice(0, 60)} | SWARM${S.running ? ', running' : ''}`;
}
addEventListener('hashchange', openPage);

/* ---------- Sidebar and appearance ---------- */
const small = matchMedia('(max-width: 760px)'), medium = matchMedia('(max-width: 1100px)');
const drawer = on => { $('app').classList.toggle('drawer', on); if (on) document.querySelector('.side-nav [aria-current], .side-nav a').focus(); };
function sideWidth(narrow = localStorage.getItem('swarm-sidebar') ? localStorage.getItem('swarm-sidebar') === 'narrow' : medium.matches) {
  if (small.matches) narrow = false;
  $('app').classList.toggle('narrow', narrow);
  $('btnSidebar').setAttribute('aria-expanded', !narrow);
  for (const g of document.querySelectorAll('.nav-group')) g.querySelector('.nav-list').inert = g.classList.contains('shut') && !narrow; // the narrow sidebar shows every page
}
sideWidth();
for (const m of [small, medium]) m.addEventListener('change', () => { drawer(false); sideWidth(); });
DO.sidebar = () => {
  if (small.matches) return drawer(!$('app').classList.contains('drawer'));
  const narrow = !$('app').classList.contains('narrow');
  localStorage.setItem('swarm-sidebar', narrow ? 'narrow' : 'wide');
  sideWidth(narrow);
};
$('scrim').onclick = () => drawer(false);
/* What is not needed every day waits under More. It opens by itself when one of its pages does. */
function groupOpen(on, keep = true) {
  const g = document.querySelector('.nav-group[data-group]');
  g.classList.toggle('shut', !on);
  g.querySelector('.nav-head').setAttribute('aria-expanded', on);
  g.querySelector('.nav-list').inert = !on && !$('app').classList.contains('narrow');
  if (keep) localStorage.setItem('swarm-more', on ? 'open' : 'shut');
}
groupOpen(localStorage.getItem('swarm-more') === 'open', false);
document.querySelector('.nav-group[data-group] .nav-head').onclick = e => groupOpen(e.currentTarget.getAttribute('aria-expanded') !== 'true');

// Appearance is saved by SWARM, so every browser on this PC gets it.
const LOOK = {theme: 'dark', density: 'comfortable', glow: 'full', motion: 'system'}, daylight = matchMedia('(prefers-color-scheme: light)');
const themeNow = () => (LOOK.theme === 'system' ? (daylight.matches ? 'light' : 'dark') : LOOK.theme);
/* The whole page fades from one look to the other, instead of each part at its own speed. */
function fadeOver(change) {
  if (calm.matches || !document.startViewTransition || document.visibilityState !== 'visible') return change();
  document.documentElement.classList.add('relook');
  document.startViewTransition(change).finished.finally(() => document.documentElement.classList.remove('relook'));
}
daylight.addEventListener('change', () => { if (LOOK.theme === 'system') fadeOver(() => document.documentElement.setAttribute('data-theme', themeNow())); });
function applyLook(kind, value, keep = true) {
  LOOK[kind] = value;
  const set = () => document.documentElement.setAttribute('data-' + kind, kind === 'theme' ? themeNow() : value);
  if (keep && kind !== 'motion') fadeOver(set); else set();
  if (S.view === 'settings') PAGES.settings.open(...S.arg);
  if (!keep) return;
  localStorage.setItem('swarm-' + kind, value);
  if (['theme', 'density'].includes(kind)) post('/api/workspace/preferences', {[kind]: value}).catch(e => toast(e.message, 'err'));
}
for (const kind of Object.keys(LOOK)) applyLook(kind, localStorage.getItem('swarm-' + kind) || LOOK[kind], false);
DO.look = el => applyLook(el.dataset.kind, el.type === 'checkbox' ? (el.checked ? el.dataset.on : el.dataset.off) : el.dataset.value);
const swapTheme = () => applyLook('theme', themeNow() === 'dark' ? 'light' : 'dark');
const THEMES = [['dark', 'Dark'], ['light', 'Light'], ['system', 'Same as Windows']];
$('btnOwner').dataset.menu = 'start';
DO['owner-menu'] = el => menu(el, ['Theme', ...THEMES.map(([v, label]) => ({label, on: LOOK.theme === v, run: () => applyLook('theme', v)})), '-',
  {label: 'All projects', href: 'projects'}, {label: 'Keyboard shortcuts', href: 'settings/shortcuts'}, {label: 'Help', href: 'help'}]);

/* ---------- Status bar ---------- */
/* A listed model can take work only when its gateway has a key for it. */
const reachable = m => (m.status ? !['not connected', 'excluded', 'not verified free'].includes(m.status) && !/needs/i.test(m.status) : m.reason !== 'unavailable') && S.providers[m.provider] !== false;
const canWork = m => !(m.cooldown_s > 0) && reachable(m);
function drawStatus() {
  const a = S.active, d = S.live;
  const ais = AI.list, can = (ais || []).filter(a => ['working', 'ready'].includes(a.state)).length, bad = (ais || []).filter(a => a.state === 'problem').length;
  paint($('statusbar'), `
    ${S.running ? `<a href="#mission/${esc(a.id || 'current')}">${status(d?.paused ? 'waiting' : 'running', d?.paused ? 'Paused' : 'Running', d?.paused ? 'warn' : 'run')}<span class="sb-goal">${d && !d.paused ? esc(nowOf(d)) + ': ' : ''}${esc((a.goal || '').split('\n')[0])}</span></a>` : `<span>${status('idle', 'Idle')}</span>`}
    ${S.state?.queue?.length ? `<a href="#missions">${S.state.queue.length} queued</a>` : ''}
    ${S.approvals ? `<a href="#approvals">${status('waiting', plural(S.approvals, 'approval') + ' waiting', 'warn')}</a>` : ''}<span class="grow"></span>
    ${ais ? `<a href="#accounts">${ticks(ais)}${can ? `${can} of ${plural(ais.length, 'AI')} ready` : 'No AI can work now'}${bad ? `, ${bad} not working` : ''}</a>` : ''}
    <button data-do="terminal" id="btnTerminal" aria-pressed="${!$('terminal').hidden}" data-tip="Ctrl J">${icon('terminal')}Terminal</button>`);
}

/* ---------- Live state ---------- */
async function refreshState() {
  let st;
  try { st = await api('/api/state'); } catch (e) { note('The state could not be read: ' + e.message); return; }
  const was = S.active && `${S.active.id}:${S.active.running ? 'running' : S.active.status}`;
  S.state = st;
  S.runs = (st.runs || []).map(r => ({...r, goal: cut(r.goal)}));
  for (const q of st.queue || []) q.goal = cut(q.goal);
  S.models = st.models || [];
  S.providers = st.providers || {};
  S.approvals = st.approvals || 0;
  readAis();
  if (!UP.at || Date.now() - UP.at > 1800000) readUpdate(true);
  readSetup().then(() => settingUp() && readPrograms()).then(() => { if (settingUp() && S.view === 'chat') PAGES.chat.draw(); });
  S.active = st.active;
  S.running = !!st.active?.running;
  S.live = S.running && st.active.kind === 'mission' ? await api('/api/missions/' + st.active.id).catch(() => S.live) : null;
  const now = S.active && `${S.active.id}:${S.active.running ? 'running' : S.active.status}`;
  if (was && now !== was && S.active && !S.running) {
    toast(`${S.active.status === 'succeeded' ? 'Finished' : say(S.active.status)}: ${(S.active.goal || '').slice(0, 80)}`, S.active.status === 'succeeded' ? 'ok' : 'warn');
    refreshProjects();
  }
  const count = (view, n) => { for (const a of document.querySelectorAll(`[data-view="${view}"]`)) { if (n) a.dataset.count = n; else delete a.dataset.count; } };
  count('approvals', S.approvals);
  for (const a of document.querySelectorAll('[data-view="missions"]')) a.classList.toggle('live', S.running);
  const options = '<option value="">Choose for me</option>' + S.models.filter(m => reachable(m) || m.cooldown_s > 0).map(m => `<option value="${esc(m.key)}">${esc(m.key)}${m.cooldown_s > 0 ? ' (resting)' : ''}</option>`).join('');
  if (document.activeElement !== $('preferredModel')) paint($('preferredModel'), options);
  drawStatus();
  drawHead();
  PAGES[S.view]?.tick?.();
  drawPeek();
}

/* ---------- Projects ---------- */
const isTest = p => p.path.startsWith('.agent-test-sandbox') && p.path !== S.workspace;
async function refreshProjects() {
  try {
    const got = await api('/api/projects');
    S.projects = got.projects || [];
    S.removed = got.removed; // only an engine that can bring projects back sends this
    const saved = localStorage.getItem('swarm-workspace');
    if (!S.workspace) S.workspace = S.projects.some(p => p.path === saved) ? saved : S.projects[0]?.path || '';
    showWorkspace();
    if (S.workspace) await refreshTree();
  } catch (e) {
    note('Projects could not be loaded: ' + e.message);
    if (S.view === 'projects' && !S.projects.length) return failed($('view-projects'), e, refreshProjects);
  }
  if (S.view === 'projects') drawProjects();
}
function showWorkspace() {
  $('termPrompt').textContent = `PS ${base(S.workspace) || 'project'}>`;
  const sel = $('goalProject'), chosen = sel.value;
  paint(sel, S.projects.filter(p => !isTest(p)).map(p => `<option value="${esc(p.path)}">${esc(p.name)}</option>`).join('') || '<option value="">No project yet</option>');
  sel.value = $('newMission').open && chosen ? chosen : S.workspace;
  drawHead();
}
async function switchWorkspace(path) {
  if (path === S.workspace) return true;
  if (S.openTabs.some(t => t.dirty) && !await ask({title: 'Switch project?', text: 'Files with unsaved changes will be closed and those changes lost.', action: 'Switch without saving', danger: true})) return false;
  S.workspace = path;
  localStorage.setItem('swarm-workspace', path);
  S.openTabs = [];
  S.activeTab = null;
  renderEditorTabs();
  showWorkspace();
  await refreshTree();
  if (S.view === 'chat' && S.arg[0] && !C.general) go('chat'); // another project has other missions
  else if (['projects', 'memory', 'git', 'chat'].includes(S.view)) PAGES[S.view].open();
  return true;
}
DO['project-menu'] = el => menu(el, ['Active project', ...S.projects.filter(p => !isTest(p)).slice(0, 10).map(p => ({label: p.name, on: p.path === S.workspace, run: () => switchWorkspace(p.path)})), '-',
  {label: 'New project', run: newProject}, {label: 'All projects', href: 'projects'}]);
async function newProject() {
  const name = await ask({title: 'New project', text: 'A project is a folder inside SWARM. Missions work in it.', action: 'Create project', value: ''});
  if (!name) return;
  if (/[\\/:*?"<>|]|\.\./.test(name)) return toast('A name can have letters, numbers, spaces and dashes. These cannot be used: \\ / : * ? " < > |', 'err');
  const r = await act(() => post('/api/projects', {name}));
  if (!r) return;
  await refreshProjects();
  if (await switchWorkspace(r.path)) toast(`Created ${name}. It is now the active project.`, 'ok');
}
DO['new-project'] = newProject;
DO['use-project'] = el => switchWorkspace(el.dataset.path);
DO['project-files'] = async el => { if (await switchWorkspace(el.dataset.path)) go('files'); };
PAGES.projects = {title: 'Projects', note: 'Each project is a folder inside SWARM. Missions, files and memory belong to one.', actions: () => '<button class="btn secondary" data-do="new-project">New project</button>',
  open() { if (S.projects.length) drawProjects(); else paint($('view-projects'), skeleton()); refreshProjects(); }};
function drawProjects() {
  const own = S.projects.filter(p => !isTest(p)), tests = S.projects.filter(isTest);
  const table = rows => `<div class="table-wrap"><table class="records"><thead><tr><th>Project</th><th>Made with</th><th>Runs</th><th>Last work</th><th>Folder</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${rows.map(p => `<tr data-k="${esc(p.path)}">
    <td class="strong main">${esc(p.name)}${p.path === S.workspace ? ' <span class="tag">Active</span>' : ''}</td><td data-l="Made with">${(p.stack || []).map(esc).join(', ')}</td><td class="num" data-l="Runs">${p.active_tasks ? `<span>${p.runs}, ${status('running')}</span>` : p.runs}</td><td data-l="Last work">${ago(p.last_activity)}</td><td data-l="Folder"><button class="file-open" data-do="reveal" data-of="${esc(p.path)}" title="Open this folder in Windows"><span class="mono">${esc(p.path)}</span></button></td>
    <td class="cell-actions">${p.path === S.workspace ? '' : `<button class="btn ghost sm" data-do="use-project" data-path="${esc(p.path)}">Make active</button>`}<button class="btn ghost sm" data-do="project-files" data-path="${esc(p.path)}">Files</button>${p.can_change ? `<button class="btn ghost icon sm" data-do="project-more" data-menu="end" data-path="${esc(p.path)}" aria-haspopup="menu" aria-expanded="false" aria-label="More for ${esc(p.name)}">${icon('more')}</button>` : ''}</td></tr>`).join('')}</tbody></table></div>`;
  paint($('view-projects'), `${own.length ? table(own) : empty('No projects yet', 'A mission needs a project to write its files in.', '<button class="btn" data-do="new-project">New project</button>')}
    ${tests.length ? `<details><summary>SWARM's own test folders (${tests.length})</summary>${table(tests)}</details>` : ''}
    ${S.removed?.length ? `<details data-k="removed"><summary>Removed projects (${S.removed.length})</summary><ul class="removed">${S.removed.map(p => `<li data-k="${esc(p.id)}"><span>${esc(p.name)}</span><small>${ago(p.at)}</small><button class="btn secondary sm" data-do="project-back" data-id="${esc(p.id)}">Bring back</button></li>`).join('')}</ul></details>` : ''}`);
}
/* A project keeps its chat, missions and memory under a new name. Removing sets it aside: nothing is deleted. */
async function renameProject(path) {
  const was = base(path), name = (await ask({title: 'Rename project', text: 'Its files, chat and missions stay with it.', action: 'Rename', value: was}))?.trim();
  if (!name || name === was) return;
  if (S.openTabs.some(t => t.dirty) && path === S.workspace) return toast('Save or close your open files first.', 'warn');
  const r = await act(() => post('/api/projects/rename', {path, name}), 'Renamed');
  if (r) await movedProject(path, r.path);
}
async function removeProject(path) {
  if (!await ask({title: `Remove ${base(path)}?`, text: 'It leaves your lists. Its files are kept, and you can bring it back under Projects.', action: 'Remove', danger: true})) return;
  const r = await act(() => post('/api/projects/remove', {path}), 'Removed. You can bring it back under Projects.');
  if (r) await movedProject(path, '');
}
async function movedProject(from, to) {
  const active = from === S.workspace;
  if (active) { S.openTabs = []; S.activeTab = null; renderEditorTabs(); localStorage.removeItem('swarm-workspace'); S.workspace = to; if (to) localStorage.setItem('swarm-workspace', to); }
  await refreshProjects();
  await refreshState();
  if (S.view === 'projects') drawProjects();
  else if (active) PAGES[S.view].open?.(...S.arg);
}
const projectItems = path => (S.projects.find(p => p.path === path)?.can_change ? [{label: 'Rename', run: () => renameProject(path)}, {label: 'Remove', danger: true, run: () => removeProject(path)}] : []);
DO['project-more'] = el => menu(el, [{label: 'Open its chat', run: () => openChat(el.dataset.path)}, '-', ...projectItems(el.dataset.path)]);
DO['project-back'] = async el => { if (await act(() => post('/api/projects/restore', {id: el.dataset.id}), 'The project is back')) { // a taken name got a number
    await refreshProjects(); drawProjects();
  } };

/* ---------- Files ---------- */
async function refreshTree() {
  if (!S.workspace) return;
  try {
    const data = await api('/api/workspace/tree?workspace=' + encodeURIComponent(S.workspace));
    S.treeFiles = [];
    S.ticket = data.ticket || '';
    S.treeOf = S.workspace;
    const walk = (nodes, path) => nodes.map(n => {
      const here = path + n.name;
      if (n.kind === 'dir') return `<details class="tree-dir" data-k="d:${esc(here)}" open><summary>${icon('chevron')}${esc(n.name)}</summary><div>${walk(n.children || [], here + '/')}</div></details>`;
      S.treeFiles.push(n.path);
      return `<button class="tree-row" data-k="${esc(n.path)}" data-do="open-file" data-path="${esc(n.path)}" ${S.activeTab === n.path ? 'aria-current="true"' : ''}>${esc(n.name)}</button>`;
    }).join('');
    paint($('fileTree'), walk(data.tree || [], '') || '<p class="muted">This project has no files yet.</p>');
    drawPages();
  } catch (e) { paint($('fileTree'), `<p class="muted">${esc(e.message)}</p>`); }
}
DO['show-active'] = () => (S.workspace ? showInFolder(S.workspace, S.activeTab || '') : toast('Choose a project first.'));
DO['open-file'] = el => openFile(el.dataset.path);
PAGES.files = {title: 'Files', note: () => S.workspace ? `Read and edit ${esc(base(S.workspace))}.` : 'Choose a project first.', open: refreshTree};
PAGES.preview = {title: 'Preview', note: 'See a page of your project, or an app that runs on this PC, at any size.', open: refreshTree};
$('btnRefreshTree').onclick = refreshTree;
$('btnNewFile').onclick = async () => {
  if (!S.workspace) return;
  const rel = await ask({title: 'New file', text: 'Name it relative to the project, for example src/util.py.', action: 'Create file', value: ''});
  if (!rel || !await act(() => post('/api/workspace/create', {workspace: S.workspace, path: rel, kind: 'file', content: ''}))) return;
  await refreshTree();
  openFile(rel);
};
$('btnSplitPreview').onclick = e => { const on = $('inlinePreviewPane').hidden; $('inlinePreviewPane').hidden = !on; e.currentTarget.setAttribute('aria-pressed', on); if (on && isPage(S.activeTab || '') && S.ticket) loadPage(S.activeTab, 'inlinePreviewFrame'); };

async function openFile(relPath) {
  const existing = S.openTabs.find(t => t.path === relPath);
  if (existing) {
    S.activeTab = relPath;
    renderEditorTabs();
    go('files');
    return;
  }
  try {
    const data = await api(`/api/workspace/file?workspace=${encodeURIComponent(S.workspace)}&path=${encodeURIComponent(relPath)}`);
    S.openTabs.push({path: relPath, content: data.content, savedContent: data.content, dirty: false});
    S.activeTab = relPath;
    renderEditorTabs();
    go('files');
    refreshTree();
  } catch (e) {
    toast(e.message, 'err');
  }
}

function renderEditorTabs() {
  const tabsEl = $('editorTabs');
  tabsEl.innerHTML = S.openTabs.map(t => `
    <div class="ed-tab ${t.path === S.activeTab ? 'active' : ''}" data-ed-tab="${esc(t.path)}">
      <button data-show-tab="${esc(t.path)}" title="${esc(t.path)}">${esc(base(t.path))}</button>${t.dirty ? '<span class="dirty" title="Unsaved">&#9679;</span>' : ''}<button class="x" data-close-tab="${esc(t.path)}" aria-label="Close ${esc(t.path)}">&times;</button>
    </div>`).join('');
  tabsEl.querySelectorAll('[data-show-tab]').forEach(el => { el.onclick = () => { S.activeTab = el.dataset.showTab; renderEditorTabs(); }; });
  tabsEl.querySelectorAll('[data-close-tab]').forEach(el => {
    el.onclick = async () => {
      const p = el.dataset.closeTab;
      if (S.openTabs.find(t => t.path === p)?.dirty && !await ask({title: 'Close without saving?', text: `Changes to ${p} will be lost.`, action: 'Close without saving', danger: true})) return;
      S.openTabs = S.openTabs.filter(t => t.path !== p);
      if (S.activeTab === p) S.activeTab = S.openTabs[0]?.path || null;
      renderEditorTabs();
    };
  });

  const cur = S.openTabs.find(t => t.path === S.activeTab);
  if (!cur) {
    $('codeArea').value = '';
    $('editorFileMeta').textContent = 'No file open';
    $('btnSaveFile').disabled = true;
    updateGutter();
    return;
  }
  $('codeArea').value = cur.content;
  $('editorFileMeta').textContent = `${cur.path}${cur.dirty ? ' (unsaved)' : ''}`;
  $('btnSaveFile').disabled = !cur.dirty;
  updateGutter();
}

function updateGutter() {
  const lines = ($('codeArea').value || '').split('\n').length;
  let s = '';
  for (let i = 1; i <= lines; i++) s += i + '\n';
  $('lineGutter').textContent = s;
}

$('codeArea').addEventListener('input', () => {
  const cur = S.openTabs.find(t => t.path === S.activeTab);
  if (cur) {
    cur.content = $('codeArea').value;
    cur.dirty = cur.content !== cur.savedContent;
    $('btnSaveFile').disabled = !cur.dirty;
    $('editorFileMeta').textContent = `${cur.path}${cur.dirty ? ' (unsaved)' : ''}`;
    renderEditorTabsOnlyDirty();
  }
  updateGutter();
});
addEventListener('scroll', e => { if (e.target.matches?.('.view.scroll')) e.target.classList.toggle('under', e.target.scrollTop > 4); }, {capture: true, passive: true});
$('codeArea').addEventListener('scroll', () => { $('lineGutter').scrollTop = $('codeArea').scrollTop; });

function renderEditorTabsOnlyDirty() {
  document.querySelectorAll('.ed-tab').forEach(el => {
    const t = S.openTabs.find(x => x.path === el.dataset.edTab);
    if (!t) return;
    const dot = el.querySelector('.dirty');
    if (t.dirty && !dot) el.insertBefore(Object.assign(document.createElement('span'), {className:'dirty', innerHTML:'&#9679;'}), el.querySelector('.x'));
    if (!t.dirty && dot) dot.remove();
  });
}

async function saveActiveFile() {
  const cur = S.openTabs.find(t => t.path === S.activeTab);
  if (!cur) return;
  try {
    await api('/api/workspace/save', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({workspace: S.workspace, path: cur.path, content: cur.content}),
    });
    cur.savedContent = cur.content;
    cur.dirty = false;
    renderEditorTabs();
    toast(`Saved ${cur.path}`, 'ok');
  } catch (e) {
    toast('Save failed: ' + e.message, 'err');
  }
}
$('btnSaveFile').onclick = saveActiveFile;

/* Enter goes from match to match. The keyboard stays in Find, so another Enter can never replace the match in the file. */
$('editorFind').addEventListener('keydown', e => {
  if (e.key !== 'Enter') return;
  e.preventDefault();
  const q = e.target.value, ta = $('codeArea');
  if (!q) return;
  const next = ta.value.indexOf(q, ta.selectionEnd), hit = next !== -1 ? next : ta.value.indexOf(q);
  if (hit === -1) return toast(`"${q}" is not in this file.`, 'warn');
  ta.setSelectionRange(hit, hit + q.length);
  ta.scrollTop = ta.value.slice(0, hit).split('\n').length * parseFloat(getComputedStyle(ta).lineHeight) - ta.clientHeight / 2;
});

/* ---------- Preview ---------- */
/* A page of the project comes from its saved file, with an origin of its own: it cannot act as SWARM. */
const isPage = path => /\.html?$/i.test(path);
const OPEN_SANDBOX = 'allow-scripts allow-forms allow-modals', APP_SANDBOX = OPEN_SANDBOX + ' allow-same-origin';
function showFrame(frameId, src, sandbox) {
  $(frameId).setAttribute('sandbox', sandbox);
  $(frameId).src = src;
  if (frameId === 'previewFrame') { $('previewFrame').hidden = false; $('previewEmpty').hidden = true; }
}
function loadPage(path, frameId) {
  if (S.treeOf !== S.workspace) return;
  showFrame(frameId, `/preview/~${S.ticket}/${encodeURIComponent(S.workspace)}/${path.split('/').map(encodeURIComponent).join('/')}`, OPEN_SANDBOX);
  if (frameId === 'previewFrame') $('btnPreviewExternal').hidden = true;
}
function drawPages() {
  const pages = S.ticket ? S.treeFiles.filter(isPage) : [], box = $('previewPage');
  box.hidden = !pages.length;
  if (document.activeElement !== box) paint(box, `<option value="">A page of ${esc(base(S.workspace))}</option>${pages.slice(0, 100).map(p => `<option value="${esc(p)}">${esc(p)}</option>`).join('')}`);
}
$('previewPage').onchange = e => { if (e.target.value) { loadPage(e.target.value, 'previewFrame'); $('previewUrl').value = ''; } };
async function loadPreview(url, frameId) {
  const u = (url || '').trim();
  if (!/^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?(\/|$)/i.test(u)) {
    invalid($(frameId === 'previewFrame' ? 'previewUrl' : 'inlinePreviewUrl'), 'Enter an address on this PC, such as http://127.0.0.1:8000/');
    return;
  }
  if (new URL(u).port === location.port) { toast('That is SWARM itself. Enter the address of your app.', 'warn'); return; }
  const there = await api('/api/preview/check?url=' + encodeURIComponent(u)).catch(() => null); // without this answer, the page is simply tried
  if (there && !there.ok) return invalid($(frameId === 'previewFrame' ? 'previewUrl' : 'inlinePreviewUrl'), there.why || 'Nothing answers at this address. Start your app first, then press Load again.');
  showFrame(frameId, u, APP_SANDBOX);
  if (frameId === 'previewFrame') { $('btnPreviewExternal').href = u; $('btnPreviewExternal').hidden = false; $('previewPage').value = ''; }
}
$('previewForm').onsubmit = e => { e.preventDefault(); loadPreview($('previewUrl').value, 'previewFrame'); };
$('inlinePreviewForm').onsubmit = e => { e.preventDefault(); loadPreview($('inlinePreviewUrl').value, 'inlinePreviewFrame'); };
for (const [id, size] of [['btnPreviewDesktop', ''], ['btnPreviewTablet', 'tablet'], ['btnPreviewMobile', 'mobile']]) $(id).onclick = e => {
  $('previewFrame').className = 'preview-frame ' + size;
  e.target.parentElement.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', b === e.target));
};
$('btnPreviewRefresh').onclick = () => { $('previewFrame').src = $('previewFrame').src; };

/* ---------- Terminal ---------- */
function showTerminal(on = $('terminal').hidden, focus = on) {
  $('terminal').hidden = !on;
  localStorage.setItem('swarm-terminal', on ? 'open' : '');
  drawStatus();
  if (on) { pollTerminal(); if (focus) $('termInput').focus(); }
}
DO.terminal = () => showTerminal();
{
  const t = $('terminal'), size = h => { h = Math.max(140, Math.min(innerHeight - 260, h)); t.style.height = h + 'px'; $('resizer').setAttribute('aria-valuenow', Math.round(h)); };
  $('resizer').onpointerdown = e => {
    const from = e.clientY, h = t.offsetHeight;
    $('resizer').setPointerCapture(e.pointerId);
    $('resizer').onpointermove = m => size(h + from - m.clientY);
    $('resizer').onpointerup = () => { $('resizer').onpointermove = null; };
  };
  $('resizer').onkeydown = e => { const by = {ArrowUp: 24, ArrowDown: -24}[e.key]; if (by) { e.preventDefault(); size(t.offsetHeight + by); } };
}
async function runTerminalCommand() {
  const command = $('termInput').value.trim();
  if (!command || !S.workspace) return;
  S.termHistory.push(command);
  S.termHistIdx = S.termHistory.length;
  $('termInput').value = '';
  if (await act(() => post('/api/terminal/run', {workspace: S.workspace, command}))) pollTerminal();
}
$('btnTermRun').onclick = runTerminalCommand;
$('termInput').addEventListener('keydown', e => {
  if (e.key === 'Enter') runTerminalCommand();
  else if (e.key === 'ArrowUp' && S.termHistIdx > 0) $('termInput').value = S.termHistory[--S.termHistIdx];
  else if (e.key === 'ArrowDown') { S.termHistIdx = Math.min(S.termHistory.length, S.termHistIdx + 1); $('termInput').value = S.termHistory[S.termHistIdx] || ''; }
});
$('btnTermStop').onclick = async () => { await act(() => post('/api/terminal/cancel')); pollTerminal(); };
$('btnTermHome').onclick = async () => { await act(() => post('/api/terminal/reset', {workspace: S.workspace})); pollTerminal(); };
$('btnTermClear').onclick = () => { $('termOut').textContent = ''; };
async function pollTerminal() {
  try {
    const st = await api('/api/terminal/status?workspace=' + encodeURIComponent(S.workspace));
    if (st.cwd) { $('termPrompt').textContent = `PS ${base(st.cwd)}>`; $('termPrompt').title = st.cwd; }
    if (!S.termHistory.length && st.history) { S.termHistory = st.history.map(h => h.command).reverse(); S.termHistIdx = S.termHistory.length; }
    S.termRunning = st.running;
    $('btnTermStop').disabled = !st.running;
    const c = st.current;
    if (!c) return;
    $('termStatus').textContent = st.running ? 'Running' : c.status === 'succeeded' ? `Done in ${(c.elapsed_ms / 1000).toFixed(1)}s` : `${say(c.error_class || c.status)}${c.exit_code == null ? '' : ` (exit ${c.exit_code})`}`;
    $('termStatus').className = 'st ' + tone(c.status);
    const past = (st.history || []).filter(h => h.id !== c.id).slice(0, 8).reverse().map(h => `PS ${h.cwd}> ${h.command}\n${h.output_tail || ''}${h.error_class ? `[${h.error_class}]\n` : ''}\n`).join('');
    const text = `${past}PS ${c.cwd}> ${c.command}\n${c.output || ''}`;
    if (S.termText !== text) { S.termText = text; $('termOut').textContent = text; $('termOut').scrollTop = $('termOut').scrollHeight; }
  } catch (e) { note('The terminal could not be read: ' + e.message); }
}

/* ---------- Search ---------- */
const P = {mode: 'cmd', sel: 0, shown: [], hits: [], hitsFor: '', from: null};
function openPalette(mode = 'cmd') {
  if (!$('palette').open) { P.from = document.activeElement; $('palette').showModal(); }
  P.mode = mode;
  $('cmdInput').value = '';
  $('cmdInput').placeholder = mode === 'file' ? 'Open a file by name' : 'Pages, projects, missions, files or commands';
  drawPalette();
  $('cmdInput').focus();
}
DO.palette = () => openPalette();
const ALIAS = {settings: 'appearance theme dark light windows compact spacing', accounts: 'keys api key provider connect', resources: 'capacity limits quota credit usage', 'resources/switches': 'handoffs fallback changes', models: 'catalog free', apps: 'github notion linear connect integrations connectors mcp tools', activity: 'log events history', approvals: 'computer actions operator', missions: 'history runs', memory: 'notes', outputs: 'files artifacts', 'settings/privacy': 'security data', specialists: 'roles team lead builder specialists', overview: 'ais working faults status'};
const pages = () => [...document.querySelectorAll('.side-nav .nav-item')].map(n => [n.dataset.view, n.textContent.trim()]).concat([['resources', 'AI accounts: use now'], ['resources/switches', 'AI accounts: switches'], ['resources/pc', 'Models on this PC'], ['settings/autonomy', 'What SWARM does on its own'], ['models/usage', 'Models: usage'], ['models/performance', 'Models: performance'], ['approvals/rules', 'Approvals: rules'], ['approvals/log', 'Approvals: log'], ['approvals/muse', 'Approvals: computer goal'], ['settings/privacy', 'Privacy and safety'], ['settings/shortcuts', 'Keyboard shortcuts'], ['help', 'Help']]);
function drawPalette() {
  const q = $('cmdInput').value, low = q.trim().toLowerCase();
  const all = P.mode === 'file' ? S.treeFiles.map(f => ({label: f, hint: 'file', run: () => openFile(f)})) : [
    {label: 'New mission', hint: 'Alt N', run: () => DO['new-mission']()},
    ...pages().map(([to, label]) => ({label, also: ALIAS[to], hint: 'page', run: () => go(to)})),
    ...(S.running ? [{label: 'Stop the running work', hint: 'action', run: () => DO['mission-stop']()}] : []),
    {label: 'New project', hint: 'action', run: newProject}, {label: 'Connect an account', hint: 'action', run: () => DO['add-account']()},
    {label: 'Find free models', hint: 'action', run: () => DO['find-models']()}, {label: 'Show or hide the terminal', hint: 'Ctrl J', run: () => showTerminal()},
    {label: 'Switch between light and dark', hint: 'action', run: swapTheme}, {label: 'Save the open file', hint: 'Ctrl S', run: saveActiveFile}];
  P.shown = [...all.filter(c => `${c.label} ${c.also || ''}`.toLowerCase().includes(low)), ...(low && P.hitsFor === low && P.mode === 'cmd' ? P.hits : [])].slice(0, 40);
  P.sel = 0;
  $('cmdList').innerHTML = P.shown.map((c, i) => `<div class="pal-item" role="option" id="pal-${i}" data-pi="${i}"><span>${esc(c.label)}</span><small>${esc(c.hint)}</small></div>`).join('') || '<p class="muted">No matches</p>';
  markPalette();
  if (low.length < 2 || P.mode !== 'cmd' || P.hitsFor === low) return;
  clearTimeout(P.timer);
  P.timer = setTimeout(async () => {
    const r = await api('/api/search?q=' + encodeURIComponent(low)).catch(() => null);
    if (!r || $('cmdInput').value.trim().toLowerCase() !== low) return;
    P.hitsFor = low;
    P.hits = [...r.projects.map(p => ({label: p.name, hint: 'project', run: () => switchWorkspace(p.path)})), ...r.runs.map(x => ({label: x.goal, hint: say(x.status), run: () => go('mission/' + x.id)})),
      ...r.artifacts.map(x => ({label: `${x.project} / ${x.path}`, hint: 'output', run: () => { go('outputs'); openArtifact(x); }}))];
    drawPalette();
  }, 200);
}
function markPalette() {
  for (const el of $('cmdList').querySelectorAll('[data-pi]')) el.setAttribute('aria-selected', +el.dataset.pi === P.sel);
  const cur = $('pal-' + P.sel);
  if (cur) { $('cmdInput').setAttribute('aria-activedescendant', cur.id); cur.scrollIntoView({block: 'nearest'}); } else $('cmdInput').removeAttribute('aria-activedescendant');
}
const pick = i => { const it = P.shown[i]; if (!it) return; $('palette').close(); it.run(); };
$('cmdInput').oninput = drawPalette;
$('cmdList').onclick = e => { const el = e.target.closest('[data-pi]'); if (el) pick(+el.dataset.pi); };
$('cmdInput').onkeydown = e => {
  if (e.key === 'Enter') { e.preventDefault(); pick(P.sel); }
  else if (e.key === 'Tab') e.preventDefault(); // the list is reached with the arrow keys
  else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); P.sel = Math.max(0, Math.min(P.shown.length - 1, P.sel + (e.key === 'ArrowDown' ? 1 : -1))); markPalette(); }
};

/* ---------- Keyboard ---------- */
const KEYS = [['Search or run a command', 'Ctrl K'], ['New mission', 'Alt N'], ['Start the mission you wrote', 'Ctrl Enter'], ['The current mission', 'Alt M'], ['Approvals', 'Alt A'], ['Open a file by name', 'Ctrl P'], ['Save the open file', 'Ctrl S'], ['Narrow or wide sidebar', 'Ctrl B'], ['Show or hide the terminal', 'Ctrl J'], ['Close what is open on top', 'Esc']];
document.addEventListener('keydown', e => {
  const k = e.key.toLowerCase(), run = f => { e.preventDefault(); f(); };
  if (e.key === 'Escape') { if ($('artViewer').classList.contains('full')) DO['art-full'](); else if ($('app').classList.contains('drawer')) drawer(false); else PAGES[S.view]?.escape?.(); return; }
  if (e.ctrlKey && !e.altKey) {
    if (k === 'k') run(openPalette);
    else if (k === 'p') run(() => openPalette('file'));
    else if (document.querySelector('dialog[open]')) return;
    else if (k === 's') run(saveActiveFile);
    else if (k === 'b') run(DO.sidebar);
    else if (k === 'j' || e.key === '`') run(() => showTerminal());
  } else if (e.altKey && !e.ctrlKey) {
    if (k === 'n') run(() => DO['new-mission']());
    else if (k === 'm') run(() => go('mission/latest'));
    else if (k === 'a') run(() => go('approvals'));
  }
});

/* ---------- Start ---------- */
async function unlock() {
  const code = /unlock=([\w-]+)/.exec(location.hash)?.[1];
  if (code) {
    history.replaceState(null, '', location.pathname);
    try { localStorage.setItem('swarm-owner', (await post('/api/unlock', {code})).token); } catch (e) { toast(e.message, 'err'); }
  }
  await post('/api/workspace/preferences', {}).catch(() => {}); // harmless check that this window may act
}
document.addEventListener('DOMContentLoaded', async () => {
  await unlock();
  const prefs = await api('/api/workspace/preferences').catch(() => ({}));
  for (const kind of ['theme', 'density']) if (prefs[kind] && !localStorage.getItem('swarm-' + kind)) applyLook(kind, prefs[kind], false); // a choice made in this browser wins
  openPage();
  await readSetup(true);
  if (settingUp()) readPrograms(true).then(() => { if (S.view === 'chat') PAGES.chat.draw(); });
  await Promise.all([refreshProjects(), refreshState()]);
  if (localStorage.getItem('swarm-terminal') && !small.matches) showTerminal(true, false);
  addEventListener('storage', e => { if (e.key === 'swarm-owner' && e.newValue && !$('lockNotice').hidden) location.reload(); }); // unlocked in another tab
  const loop = async () => { if ($('lockNotice').hidden) await refreshState(); if (S.termRunning) await pollTerminal(); setTimeout(loop, 2500); };
  setTimeout(loop, 2500);
});
