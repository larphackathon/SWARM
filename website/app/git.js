/* Git for the active project: what changed, history, branches, checkpoints, and sending work to GitHub.
   Looking never changes a project. Steps that replace or send work answer with a text that the owner has to type. */
const G = {of: '', data: null, pick: null, diff: null, merge: null, pull: null};
const CHANGED = {A: 'New', M: 'Changed', D: 'Deleted', R: 'Renamed', C: 'Copied', T: 'Changed', '?': 'New'};
const gitTabs = [['git', 'Changes'], ['git/history', 'History'], ['git/branches', 'Branches'], ['git/checkpoints', 'Checkpoints']];
const gitUrl = (part = '', more = {}) => `/api/git${part}?${new URLSearchParams({workspace: S.workspace, ...more})}`;
const gitCount = d => (d?.is_repo ? new Set([...d.staged, ...d.unstaged, ...d.untracked, ...d.conflicts].map(f => f.path)).size : 0);
PAGES.git = {title: 'Git', note: () => {
  const d = G.data;
  if (!S.workspace) return 'Choose a project first.';
  if (!d?.is_repo) return `Versions of ${esc(base(S.workspace))}.`;
  const far = d.upstream ? [d.ahead && `${d.ahead} to push`, d.behind && `${d.behind} to merge`].filter(Boolean).join(', ') || 'Same as the last fetch' : d.remotes.length ? 'Not pushed yet' : 'Only on this PC';
  return `<span class="meta"><span>${esc(base(S.workspace))}</span><span>Branch <b class="mono">${esc(d.branch || 'none')}</b></span><span>${far}</span></span>`;
},
  tabs: () => (G.data?.is_repo ? gitTabs.map(([to, name], i) => [to, name, i ? 0 : gitCount(G.data)]) : []),
  actions: () => (G.data?.is_repo ? `<button class="btn secondary" data-do="git-checkpoint">Save a checkpoint</button>${G.data.remotes.length ? `<button class="btn secondary" data-do="git-fetch">Fetch</button><button class="btn" data-do="git-push" ${G.data.head ? '' : 'disabled'}>Push</button>` : ''}` : ''),
  open() {
    if (G.of !== S.workspace) Object.assign(G, {of: S.workspace, data: null, pick: null, diff: null, merge: null, pull: null});
    this.draw();
    this.read();
  },
  tick() { if (G.of !== S.workspace) return this.open(); if (S.running || G.error) this.read(); },
  async read() {
    const of = S.workspace;
    if (!of || G.reading) return;
    G.reading = true;
    try { const d = await api(gitUrl()); if (G.of === of) { G.data = d; G.error = null; } } catch (e) { G.error = e; }
    G.reading = false;
    this.draw();
  },
  draw() {
    if (S.view !== 'git') return;
    drawHead();
    const el = $('view-git'), d = G.data, part = S.arg[0] || 'changes';
    if (!S.workspace) return paint(el, S.projects.length || !S.state ? skeleton() : empty('No project yet', 'Git keeps the versions of a project.', '<button class="btn" data-do="new-project">New project</button>'));
    if (!d) return G.error ? failed(el, G.error, () => this.read()) : paint(el, skeleton(8));
    if (!d.is_repo) return paint(el, empty('This project does not use Git yet', 'With Git, SWARM saves a checkpoint before and after each mission, and you can go back to any of them. Nothing leaves this PC.', '<button class="btn" data-do="git-init">Start using Git</button>'));
    if (el.dataset.part !== part) { el.dataset.part = part; el._html = null; el.textContent = ''; }
    paint(el, `${d.in_progress ? `<div class="callout warn"><div><strong>A ${esc(d.in_progress)} is not finished</strong><p>Finish it in your own Git program. Until then, SWARM does not merge or go back.</p></div></div>` : ''}${({changes: gitChanges, history: gitHistory, branches: gitBranches, checkpoints: gitCheckpoints}[part] || gitChanges)(d)}`);
  }};

/* ---------- Drawing ---------- */
const gitLine = l => `<span class="${/^(@@|---|\+\+\+|diff |index |new file|deleted file)/.test(l) ? 'hdr' : l[0] === '+' ? 'add' : l[0] === '-' ? 'del' : ''}">${esc(l)}</span>`;
const gitDiff = () => {
  const p = G.pick, x = G.diff;
  if (!p) return '<p class="muted">Choose a file or a commit to see what changed in it.</p>';
  return `<section class="diff"><h2 class="${p.path ? 'mono' : ''}">${esc(p.path || p.title)}</h2>${x?.error ? `<p class="pad muted">${esc(x.error)}</p>` : !x ? skeleton(4) : x.diff ? `<pre tabindex="0">${x.diff.replace(/\n$/, '').split('\n').map(gitLine).join('')}</pre>${x.cut ? '<p class="pad muted">This is the first part. The rest is too long to show.</p>' : ''}` : '<p class="pad muted">There is no text to compare. The file may be empty, or not a text.</p>'}</section>`;
};
function gitChanges(d) {
  const row = (f, group) => `<div class="git-file" data-k="${group}:${esc(f.path)}"><button class="git-name" data-do="git-show" data-path="${esc(f.path)}" data-staged="${group === 'staged' ? 1 : ''}" ${G.pick?.path === f.path && !!G.pick.staged === (group === 'staged') ? 'aria-current="true"' : ''}><span class="mono">${esc(f.path)}</span><small>${group === 'conflicts' ? 'Both sides changed it' : esc(CHANGED[f.change] || 'Changed')}${f.from ? `, was ${esc(f.from)}` : ''}</small></button>
    ${group === 'conflicts' ? '' : group === 'staged' ? `<button class="btn ghost sm" data-do="git-unstage" data-path="${esc(f.path)}" aria-label="Leave out ${esc(f.path)}">Leave out</button>` : `<button class="btn ghost sm" data-do="git-stage" data-path="${esc(f.path)}" aria-label="Include ${esc(f.path)}">Include</button><button class="btn ghost sm" data-do="git-discard" data-path="${esc(f.path)}" aria-label="Discard changes to ${esc(f.path)}">Discard</button>`}</div>`;
  const group = (name, rows, key, action = '') => (rows.length ? `<section class="git-group" data-k="${key}"><div class="panel-head"><h2>${name} <small class="muted">${rows.length}</small></h2>${action}</div>${rows.slice(0, 300).map(f => row(f, f.group || key)).join('')}${rows.length > 300 ? `<p class="muted">And ${rows.length - 300} more.</p>` : ''}</section>` : '');
  const open = [...d.unstaged, ...d.untracked];
  if (!gitCount(d) && !d.in_progress) return `${empty('Nothing has changed', d.head ? 'Every file is as it was in the last commit.' : 'Add files to the project, then make the first commit.', d.head ? '<a class="btn secondary sm" href="#git/history">See the history</a>' : '')}`;
  return `<div class="git-page"><div class="panel">
      ${group('Solve these first', d.conflicts, 'conflicts')}${group('In the next commit', d.staged, 'staged', '<button class="btn ghost sm" data-do="git-unstage" data-all="1">Leave out all</button>')}${group('Not included', open, 'open', '<button class="btn ghost sm" data-do="git-stage" data-all="1">Include all</button>')}
      <form class="git-commit" data-send="git-commit"><input class="field" id="gitMessage" placeholder="Say what changed" aria-label="Commit message" autocomplete="off" maxlength="300"><button class="btn" ${d.staged.length && !d.conflicts.length ? '' : 'disabled'}>Commit</button></form>
      ${d.hooks_skipped.length ? `<p class="fine">SWARM does not run this project's Git hooks: ${d.hooks_skipped.map(esc).join(', ')}.</p>` : ''}</div>
    <div class="git-diff">${gitDiff()}</div></div>`;
}
function gitHistory(d) {
  if (!d.log.length) return empty('No commits yet', 'Include your files under Changes, then commit them.', '<a class="btn secondary sm" href="#git">Open Changes</a>');
  return `<div class="git-page"><div class="panel"><div class="git-group">${d.log.map(c => `<div class="git-file" data-k="${esc(c.id)}"><button class="git-name" data-do="git-show" data-commit="${esc(c.id)}" data-title="${esc(c.title)}" ${G.pick?.commit === c.id ? 'aria-current="true"' : ''}><span>${esc(c.title)}</span><small>${esc(c.author)}, ${ago(c.at)}, <span class="mono">${esc(c.id.slice(0, 7))}</span></small></button></div>`).join('')}</div>
      <p class="fine">${d.log.length >= 40 ? 'The latest 40 commits of this branch.' : `${plural(d.log.length, 'commit')} on this branch.`}</p></div><div class="git-diff">${gitDiff()}</div></div>`;
}
function gitBranches(d) {
  const m = G.merge, p = G.pull, hub = d.remotes.find(r => r.github);
  return `<div class="split-page"><div><section class="panel"><div class="panel-head"><h2>Branches on this PC</h2><button class="btn secondary sm" data-do="git-branch" ${d.head ? '' : 'disabled'}>New branch</button></div>
      <div class="table-wrap"><table class="records"><thead><tr><th>Branch</th><th>Last commit</th><th>On the server</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${d.branches.map(b => `<tr data-k="${esc(b.name)}"><td class="wrap main"><b class="mono">${esc(b.name)}</b>${b.current ? ' <span class="tag">Current</span>' : ''}</td><td data-l="Last commit">${ago(b.at)}</td><td class="wrap" data-l="On the server">${b.upstream ? `<span class="mono">${esc(b.upstream)}</span>` : '<span class="muted">No</span>'}</td>
        <td class="cell-actions">${b.current ? '' : `<button class="btn ghost sm" data-do="git-switch" data-branch="${esc(b.name)}">Switch</button><button class="btn ghost sm" data-do="git-check" data-branch="${esc(b.name)}">Merge</button>${b.protected ? '' : `<button class="btn ghost sm" data-do="git-delete" data-branch="${esc(b.name)}">Delete</button>`}`}</td></tr>`).join('')}</tbody></table></div></section>
      ${m ? `<section class="panel" data-k="merge"><h2>Merge <span class="mono">${esc(m.branch)}</span> into <span class="mono">${esc(d.branch)}</span></h2>${m.conflicts.length ? `<p>Both branches changed these files, so SWARM cannot merge them:</p>${list(m.conflicts, f => `<span class="mono">${esc(f)}</span>`)}` : m.commits.length ? `<p>${plural(m.commits.length, 'commit')} and no conflicts. Nothing has changed yet.</p>${list(m.commits.slice(0, 20), c => esc(c.title))}` : '<p>There is nothing to merge.</p>'}
        <div class="row">${m.commits.length && !m.conflicts.length ? `<button class="btn" data-do="git-merge" data-branch="${esc(m.branch)}">Merge</button>` : ''}<button class="btn secondary" data-do="git-merge-close">Close</button></div></section>` : ''}
    </div><div><section class="panel"><h2>Connected to</h2>${d.remotes.length ? d.remotes.map(r => `<div class="kv"><span>${esc(r.name)}</span><span class="mono">${esc(r.github || r.url || 'Unknown')}</span></div>`).join('') : '<p class="muted">Nothing. This project exists only on this PC.</p>'}</section>
      ${hub ? `<section class="panel"><h2>Pull request</h2>${p ? `<p><b>${esc(p.title)}</b></p><p class="meta"><span>${plural(p.commits.length, 'commit')}</span><span>${plural(p.files.length, 'file')}</span><span>into <span class="mono">${esc(p.base)}</span></span></p><pre class="log">${esc(p.body)}</pre>${p.url ? `<a class="btn" href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">Open on GitHub</a>${hubReady() ? ' <button class="btn secondary" data-do="git-pull-make">Create it from here</button>' : ''}` : `<p class="muted">${esc(p.note)}</p>`}` : '<p class="muted">SWARM drafts it from your commits. You create it on GitHub.</p><button class="btn secondary" data-do="git-pull">Draft a pull request</button>'}</section>` : ''}</div></div>`;
}
const gitCheckpoints = d => (d.checkpoints.length ? `<div class="table-wrap"><table class="records"><thead><tr><th>Checkpoint</th><th>Saved</th><th>Mission</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${d.checkpoints.map(c => `<tr data-k="${esc(c.ref)}"><td class="wrap main"><b>${esc(c.title)}</b><small class="mono">${esc(c.id.slice(0, 7))}</small></td><td data-l="Saved" title="${esc(new Date(c.at).toLocaleString())}">${ago(c.at)}</td><td data-l="Mission">${c.mission_id ? `<a href="#mission/${esc(c.mission_id)}">Open the mission</a>` : '<span class="muted">Saved by hand</span>'}</td><td class="cell-actions"><button class="btn secondary sm" data-do="git-restore" data-id="${esc(c.id)}">Go back to this</button></td></tr>`).join('')}</tbody></table></div><p class="fine">A checkpoint keeps every file, but no file that may hold secrets, such as .env. Your branch stays as it is.</p>`
  : empty('No checkpoints yet', 'SWARM saves one before and after each mission. You can also save one yourself.', '<button class="btn secondary" data-do="git-checkpoint">Save a checkpoint</button>'));

/* ---------- Actions ---------- */
/* Sends one step. When it needs the owner, SWARM says what will happen, and the owner types the text it asks for. */
async function gitStep(kind, body = {}, done = '', action = 'Continue') {
  const of = S.workspace, send = more => post('/api/git/' + kind, {workspace: of, ...body, ...more});
  let r;
  try { r = await send({}); } catch (e) {
    if (!e.confirm) { toast(e.message, 'err'); return null; }
    const typed = await ask({title: `${action}?`, text: `${e.message} Type "${e.confirm}" to go on.`, action, value: '', danger: true});
    if (typed === null) return null;
    if (typed !== e.confirm) { toast(`Nothing was done. The text was not "${e.confirm}".`, 'warn'); return null; }
    r = await act(() => send({confirm: typed}));
  }
  if (!r) return null;
  if (done) toast(done, 'ok');
  if (G.of === of) { const d = r.overview || r; if (d.is_repo) G.data = d; Object.assign(G, {pick: null, diff: null, merge: null, pull: null}); PAGES.git.draw(); }
  return r;
}
DO['git-show'] = async el => {
  const {path, commit, title, staged} = el.dataset, pick = G.pick = {path, commit, title, staged: !!staged};
  G.diff = null;
  PAGES.git.draw();
  const got = await api(gitUrl('/diff', {...(path ? {path} : {}), ...(commit ? {commit} : {}), ...(staged ? {staged: 1} : {})})).catch(e => ({error: e.message}));
  if (G.pick === pick) { G.diff = got; PAGES.git.draw(); }
};
DO['git-init'] = () => gitStep('init', {}, 'This project now uses Git');
DO['git-stage'] = el => gitStep('stage', {paths: el.dataset.all ? [...G.data.unstaged, ...G.data.untracked].map(f => f.path) : [el.dataset.path]});
DO['git-unstage'] = el => gitStep('unstage', {paths: el.dataset.all ? G.data.staged.map(f => f.path) : [el.dataset.path]});
DO['git-discard'] = el => gitStep('discard', {paths: [el.dataset.path]}, 'Discarded. The old version is under Checkpoints.', 'Discard changes');
DO['git-commit'] = async () => { const box = $('gitMessage'); if (!box.value.trim()) return invalid(box, 'Say what changed.'); if (await gitStep('commit', {message: box.value.trim()}, 'Committed', 'Commit anyway')) { if ($('gitMessage')) $('gitMessage').value = ''; } };
DO['git-checkpoint'] = async () => { const r = await gitStep('checkpoint', {title: 'Saved by hand'}); if (r) toast(r.left_out.length ? `Checkpoint saved without ${r.left_out.join(', ')}, which may hold secrets.` : 'Checkpoint saved', r.left_out.length ? 'warn' : 'ok'); };
DO['git-restore'] = el => gitStep('restore', {commit: el.dataset.id}, 'The files are back as they were. Your last version is a new checkpoint.', 'Go back');
DO['git-branch'] = async () => { const name = await ask({title: 'New branch', text: 'You move to it, with your open changes.', action: 'Create branch', value: ''}); if (name) gitStep('branch', {branch: name}, 'Branch created'); };
DO['git-switch'] = el => gitStep('switch', {branch: el.dataset.branch}, `Now on ${el.dataset.branch}`);
DO['git-delete'] = el => gitStep('delete-branch', {branch: el.dataset.branch}, 'Branch deleted', 'Delete branch');
DO['git-check'] = async el => { const r = await act(() => api(gitUrl('/merge-check', {branch: el.dataset.branch}))); if (r) { G.merge = r; PAGES.git.draw(); } };
DO['git-merge'] = el => gitStep('merge', {branch: el.dataset.branch}, 'Merged', 'Merge');
DO['git-merge-close'] = () => { G.merge = null; PAGES.git.draw(); };
DO['git-fetch'] = () => gitStep('fetch', {}, 'Fetched. Your files are unchanged.');
DO['git-push'] = () => gitStep('push', {}, 'Pushed', 'Push');
DO['git-pull-make'] = async () => { if (await act(() => post('/api/apps/pull-request', {workspace: S.workspace, base: G.pull.base}), 'Look it over and allow it')) { await refreshState(); go('approvals'); } };
DO['git-pull'] = async () => { const [r] = await Promise.all([act(() => api(gitUrl('/pull-request'))), readApps()]); if (r) { G.pull = r; PAGES.git.draw(); } };
