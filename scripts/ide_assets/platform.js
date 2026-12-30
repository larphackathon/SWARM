/* SWARM pages around the missions: approvals, specialists, models, AI accounts, memory, outputs, settings and help. */

/* ---------- Approvals and computer control ---------- */
const O = {data: null, seen: new Set(), reading: null};
/* One reading serves the approvals page, the overview and the activity log. */
function readOperator() {
  return O.reading ??= api('/api/operator').then(d => {
    O.data = d;
    for (const p of d.pending) if (!O.seen.has(p.id) && !['overview', 'approvals', 'mission'].includes(S.view)) toast(`Approval needed: ${p.kind === 'app_action' ? p.preview.split('\n')[0] : p.preview}`, 'warn');
    O.seen = new Set(d.pending.map(p => p.id));
    return d;
  }).catch(e => { if (S.view === 'approvals' && !O.data) failed($('view-approvals'), e, () => PAGES.approvals.open(...S.arg)); return null; }).finally(() => { O.reading = null; });
}
const RISK = {1: ['Low', ''], 2: ['Medium', 'warn'], 3: ['High', 'err']};
const risk = level => (level ? status('risk', RISK[level][0], RISK[level][1]) : '');
const short = (s, n = 60) => (s.length > n ? s.slice(0, n).trimEnd() + '...' : s);
const missionName = id => S.runs.find(r => r.id === id)?.goal;
function askedBy(r = {}) {
  const goal = missionName(r.run_id);
  return `${esc(roleOf(r.role))}${r.subtask ? `, task ${esc(r.subtask)}` : ''}${r.run_id ? `, in <a href="#mission/${esc(r.run_id)}">${esc(short(goal || r.run_id))}</a>` : ''}`;
}
PAGES.approvals = {
  title: 'Approvals', note: 'Computer actions that need your decision, and the rules for all others.',
  actions: () => (O.data ? `${O.data.running.length || O.data.pending.length ? '<button class="btn danger" data-do="op-stop">Stop everything</button>' : ''}<button class="btn ${O.data.policy.paused ? '' : 'secondary'}" data-do="op-pause">${O.data.policy.paused ? 'Allow computer actions' : 'Pause computer actions'}</button>` : ''),
  tabs: () => [['approvals', 'Waiting', S.approvals], ['approvals/rules', 'Rules'], ['approvals/log', 'Log'], ['approvals/muse', 'Computer goal']],
  open() { if (O.data) drawApprovals(); else paint($('view-approvals'), skeleton()); this.tick(); },
  tick() { readOperator().then(d => { if (d && S.view === 'approvals') { drawHead(); drawApprovals(); } }); },
};
function drawApprovals() {
  const d = O.data, el = $('view-approvals'), part = S.arg[0] || 'waiting';
  if (el.dataset.part !== part) { el.dataset.part = part; el._html = null; el.textContent = ''; }
  paint(el, {waiting: waitingPart, rules: rulesPart, log: logPart, muse: musePart}[part]?.(d) || waitingPart(d));
}
/* One action that waits, with exactly what will run. The chat shows the same card. */
const approvalCard = p => `<article class="approval l${p.level}" data-k="${esc(p.id)}">
      <div class="approval-head"><h2>${esc(say(p.kind))}</h2>${status('risk', `${RISK[p.level][0]} risk`, RISK[p.level][1])}<span class="muted">Expires at ${time(p.expires_at).slice(0, 5)}</span></div>
      <p class="muted">Asked by ${askedBy(p.requester)}</p>
      <pre class="log" tabindex="0" aria-label="What will run">${esc(p.preview)}</pre>
      <p>${esc(p.reason)}.</p>
      <form class="approval-foot" data-send="op-allow" data-id="${esc(p.id)}">${p.confirm ? `<label>Type <b class="mono">${esc(p.confirm)}</b> to allow this <input class="field mono" id="confirm-${esc(p.id)}" autocomplete="off" spellcheck="false"></label>` : ''}<span class="grow"></span>
        <button type="button" class="btn secondary" data-do="op-deny" data-id="${esc(p.id)}">Deny</button><button class="btn">Allow once</button></form></article>`;
function waitingPart(d) {
  return `${d.policy.paused ? '<div class="callout warn"><div><strong>Computer actions are paused</strong><p>New actions are refused, including tests that a mission runs on this PC. Requests that already wait can still be answered.</p></div></div>' : ''}
    ${d.running.length ? `<section class="panel"><h2>Running on this PC</h2>${list(d.running, r => `${esc(say(r.kind))}: <span class="mono">${esc(r.preview || '')}</span>`)}</section>` : ''}
    ${d.pending.length ? d.pending.map(approvalCard).join('')
    : empty('Nothing needs a decision', 'When an agent asks for something outside your rules, the exact action waits here until you allow it, deny it, or it expires.', '<a class="btn secondary sm" href="#approvals/rules">See the rules</a>')}`;
}
/* What happens without a question, what asks, and what is always refused: the levels in auto_swarm_operator.py. */
function rulesPart(d) {
  const p = d.policy;
  return `<div class="split-page"><div>
    <section class="panel"><h2>Who decides</h2><div class="table-wrap"><table class="rules"><tbody>
      <tr><td>${status('allowed', 'Runs directly', 'ok')}</td><td>Reading in the apps you connect, reading and writing inside project folders, tests and project scripts, reading window titles and process names, and using the apps listed here.</td></tr>
      <tr><td>${status('asks', 'Asks you', 'warn')}</td><td>Changes in the apps you connect, other folders, other programs, whole-desktop pictures and free commands.</td></tr>
      <tr><td>${status('code', 'Asks for a typed code', 'err')}</td><td>Deleting, sending, stopping programs, services and installing software.</td></tr>
      <tr><td>${status('never', 'Always refused', '')}</td><td>Passwords and key files, sign-in windows, administrator rights, system folders, and SWARM's own rules and protected files.</td></tr></tbody></table></div>
      <p class="fine">Models cannot read a way around these rules or change them.</p></section>
    <section class="panel"><h2>Allow without asking</h2><p class="muted">These medium-risk actions normally ask. Turn one on, and it runs directly from then on. High-risk actions always ask.</p>
      <div class="checks">${d.preauthorizable.map(k => `<label class="check" data-k="${k}"><input type="checkbox" data-do="op-pre" data-kind="${k}" ${p.preauthorized.includes(k) ? 'checked' : ''}> ${esc(say(k))}</label>`).join('')}</div></section>
  </div><div>
    <section class="panel"><h2>Extra folders</h2><p class="muted">Agents may work with files here as they do in projects.</p>
      ${p.approved_folders.map(f => `<div class="kv" data-k="${esc(f)}"><span class="mono">${esc(f)}</span><button class="btn ghost sm" data-do="op-rmfolder" data-path="${esc(f)}">Remove</button></div>`).join('') || '<p class="muted">None.</p>'}
      <form class="row" data-send="op-folder"><input class="field grow mono" id="folderPath" placeholder="C:\\Users\\you\\Documents\\Notes" aria-label="Folder path"><button class="btn secondary">Add folder</button></form></section>
    <section class="panel"><h2>Apps that may open directly</h2>${Object.entries(p.approved_apps).map(([n, x]) => kv(esc(say(n)), `<span class="mono muted">${esc(x)}</span>`)).join('')}</section>
    <section class="panel"><h2>Planning without a local model</h2><label class="check"><input type="checkbox" data-do="op-cloud" ${p.cloud_planner ? 'checked' : ''}> A free cloud model may plan desktop steps while no local model runs</label><p class="fine">The window text it reads is then sent to that provider.</p></section>
  </div></div>`;
}
function logPart(d) {
  if (!d.audit.length) return empty('No computer actions yet', 'Every request is recorded here, with who asked and what you decided.');
  let day = '';
  return `<div class="table-wrap"><table class="events"><thead><tr><th>Time</th><th>Decision</th><th>Risk</th><th>Action</th><th>Asked by</th></tr></thead><tbody>${d.audit.map(a => {
    const [level, word] = AUDIT[a.event] || ['', say(a.event || a.status)], name = dayName(a.at), head = name === day ? '' : `<tr class="day"><th colspan="5" scope="rowgroup">${esc(name)}</th></tr>`;
    day = name;
    return `${head}<tr data-k="${esc(a.at + a.event)}"><td class="num muted"><time datetime="${esc(a.at)}">${time(a.at)}</time></td><td>${status('audit', word, a.error ? 'err' : level === 'wait' ? 'warn' : level)}</td><td>${risk(a.level)}</td><td class="wrap">${esc(say(a.kind))}<small class="mono">${esc(a.preview || a.reason || '')}</small>${a.error ? `<small>${esc(a.error)}</small>` : ''}</td><td class="wrap">${askedBy(a.requester)}</td></tr>`; }).join('')}</tbody></table></div>
    <p class="fine">The latest 80 entries. The whole log stays on this PC.</p>`;
}
/* Who plans desktop steps. An older engine knows only Muse and sends no planner. */
const plannerOf = d => (d.planner !== undefined ? d.planner : d.muse?.identity_verified ? {id: 'muse', name: 'Muse'} : null);
function musePart(d) {
  const p = plannerOf(d);
  return `<section class="panel"><div class="panel-head"><h2>Give the operator a desktop goal</h2>${status('operator', p ? p.name : 'Offline', p ? 'ok' : '')}</div>
      <p class="muted">The operator uses apps on this PC for you, inside the rules.${p ? '' : ' It needs a local model. Start one under <a href="#resources/pc">AI accounts, This PC</a>.'}</p>
      <form class="row" data-send="muse-goal"><input class="field grow" id="museGoal" placeholder="Open Notepad and write today's date" ${p ? '' : 'disabled'} aria-label="Goal for the operator"><button class="btn" ${p ? '' : 'disabled'}>Start</button></form></section>
    ${d.job ? `<section class="panel"><div class="panel-head"><h2>${esc(d.job.goal)}</h2>${status(d.job.status)}</div>${d.job.model ? `<p class="muted">Planned by ${esc(d.job.model)}</p>` : ''}${d.job.summary ? `<p>${esc(d.job.summary)}</p>` : ''}${list(d.job.steps, s => `<b>${esc(say(s.action))}</b> ${esc(say(s.status))} ${esc(s.error || '')}`)}</section>` : ''}`;
}
const afterOp = async (fn, done) => { const r = await act(fn, done); await readOperator(); if (S.view === 'approvals') drawApprovals(); drawHead(); refreshState(); return r; };
const policy = (u, done = 'Rules saved') => afterOp(() => post('/api/operator/policy', u), done);
DO['op-pause'] = () => policy({paused: !O.data.policy.paused}, O.data.policy.paused ? 'Computer actions are allowed again' : 'Computer actions are paused');
DO['op-stop'] = () => afterOp(() => post('/api/operator/cancel'), 'Stopped');
DO['op-allow'] = async form => {
  const p = O.data.pending.find(x => x.id === form.dataset.id), input = form.querySelector('input'), confirm = input?.value.trim();
  if (p?.confirm && confirm.toUpperCase() !== p.confirm) return invalid(input, `Type ${p.confirm} to allow this action.`);
  afterOp(() => post('/api/operator/decide', {id: form.dataset.id, approve: true, confirm}), 'Allowed once');
};
DO['op-deny'] = el => afterOp(() => post('/api/operator/decide', {id: el.dataset.id, approve: false}), 'Denied');
const keepSwitch = async (el, work) => { if (!await work) el.checked = !el.checked; }; // a refused change must not look saved
DO['op-pre'] = el => keepSwitch(el, policy({preauthorized: flip(O.data.policy.preauthorized, el.dataset.kind)}));
DO['op-cloud'] = el => keepSwitch(el, policy({cloud_planner: el.checked}));
DO['op-rmfolder'] = el => policy({approved_folders: O.data.policy.approved_folders.filter(f => f !== el.dataset.path)});
DO['op-folder'] = async () => {
  const f = $('folderPath').value.trim();
  if (!f) return invalid($('folderPath'), 'Enter the full path of a folder.');
  if (await policy({approved_folders: [...O.data.policy.approved_folders, f]})) $('folderPath').value = '';
};
DO['muse-goal'] = async () => {
  const goal = $('museGoal').value.trim();
  if (!goal) return invalid($('museGoal'), 'Describe what the operator should do.');
  if (await afterOp(() => post('/api/operator/goal', {goal}), 'The operator started')) $('museGoal').value = '';
};

/* ---------- Models and specialists share one list and one set of preferences ---------- */
const MD = {data: null, stats: null, usage: null, q: '', state: 'usable', all: false, usageAll: false};
const seconds = ms => (ms == null ? '' : (ms / 1000).toFixed(1) + ' s');
const pct = x => Math.round(x * 100) + '%';
async function readModels(el, again) {
  try { MD.data = await api('/api/models'); return true; } catch (e) { if (!MD.data) failed(el, e, again); else toast(e.message, 'err'); return false; }
}
async function saveRouting(change, done = 'Saved') { const r = await act(() => post('/api/routing', change), done); if (r) { await readModels(); PAGES[S.view]?.draw?.(); refreshState(); } return r; }
/* What is known about a model from real requests. A model that was never asked is never called working. */
function modelState(m) {
  if (m.cooldown_s > 0) return status('cooldown', `Resting ${fmtDuration(m.cooldown_s)}`, 'warn');
  if (m.status === 'excluded') return status('excluded', 'Excluded by you');
  if (!m.rank) return status('unavailable', m.status === 'ready' ? 'Not in use' : say(m.status));
  if (!m.calls) return status('untested', 'Not tested yet');
  if (!m.call_ok) return status('failed', 'Never answered', 'err');
  return status('works', 'Answered', 'ok');
}
const proof = (passed, attempts) => (!attempts ? '<span class="muted">No tasks yet</span>' : `${passed} of ${attempts}${attempts < (MD.stats?.min_sample || 3) ? '<small>Too few to judge</small>' : ''}`);

/* What each specialist does and may change, as in the roles of auto_swarm_mission.py. */
const TEAM = {
  mainlead: ['Reads the goal, plans the work, decides on repairs and gives the final decision.', 'Plans only'],
  architect: ['Decides structure, module boundaries and the interfaces that others follow.', 'Advises only'],
  backend: ['Writes server, command line and library code.', 'Any file in its task'],
  frontend: ['Writes pages, styles and browser scripts.', 'Web files'],
  database: ['Designs tables, queries and data access.', 'Any file in its task'],
  uiux: ['Improves layout, accessibility, keyboard use and empty states.', 'Web files'],
  debugging: ['Finds the root cause of a failure and makes the smallest fix.', 'Any file in its task'],
  testing: ['Writes tests for the requirements, edge cases and failures.', 'Test files'],
  security: ['Looks for real weaknesses in the code.', 'Advises only'],
  documentation: ['Writes documentation from the code that exists.', 'Documents'],
  research: ['Answers technical questions, with up to 3 public pages.', 'Advises only'],
  performance: ['Removes real bottlenecks without changing behaviour.', 'Any file in its task'],
  reviewer: ['Checks the finished work against every requirement, on a different model when one is free.', 'Advises only'],
  operator: ['Carries out desktop steps with a local model, inside your rules.', 'Through Approvals'],
};
const SEATS = {lead: ['Answers you, does small jobs itself and decides when bigger work needs a team.', 'Nothing right now'], builder: ['Writes and changes the files, and fixes what does not work.', 'Waits for the lead'], specialist: ['Joins for one thing the others are weaker at, such as research or design.', 'Waits for the lead']};
function seatCards() {
  const team = S.live ? teamOf(S.live) : [];
  return `<div class="seats">${Object.entries(SEATS).map(([seat, [text, idle]]) => {
    const now = team.find(t => t.seat === seat), a = (AI.list || []).find(x => x.seat === seat), on = now?.state === 'working' || a?.state === 'working';
    const name = aiName(a?.name || now?.name || '');
    return `<section class="panel" data-k="${seat}"><div class="panel-head">${aiFace(name, seat)}<div><h2>${SEAT[seat]}</h2><small class="muted">${esc(name) || 'Chosen when needed'}</small></div>${status(on ? 'working' : 'free', on ? 'Working' : 'Free')}</div><p>${text}</p><p class="muted">${on ? esc(now?.doing || a?.doing || 'Working on a mission') : idle}</p></section>`; }).join('')}</div>`;
}
PAGES.specialists = {title: 'Agents', note: 'One lead answers you. For bigger work it brings in a builder, and one specialist when needed.',
  async open() { if (MD.data) this.draw(); else paint($('view-specialists'), skeleton(12)); const [ok, stats] = await Promise.all([readModels($('view-specialists'), () => this.open()), api('/api/analytics').catch(() => null)]); MD.stats = stats || MD.stats; if (ok) this.draw(); },
  tick() { readAis().then(() => { if (MD.data) this.draw(); }); },
  draw() {
    if (S.view !== 'specialists' || !MD.data) return;
    const d = MD.data, busy = workers(S.live), fixed = d.routing.role_models, use = Object.fromEntries((MD.stats?.by_role || []).map(r => [r.name, r]));
    const results = Object.fromEntries(d.roles.map(r => [r, (MD.stats?.leaderboard || []).reduce((a, m) => [a[0] + (m.roles[r]?.passed || 0), a[1] + (m.roles[r]?.attempts || 0)], [0, 0])]));
    paint($('view-specialists'), `${seatCards()}<details class="skills"><summary>Skills, results and fixed models</summary><p class="muted">The builder and the specialist work with one of these skills at a time.</p><div class="table-wrap"><table class="team-table records"><thead><tr><th>Skill</th><th>State</th><th>May change</th><th>Tasks passed</th><th>Requests answered</th><th>Model</th></tr></thead><tbody>${d.roles.map(r => {
      const now = busy.filter(w => w.role === r), t = TEAM[r] || ['', ''], u = use[r];
      return `<tr data-k="${r}"><td class="wrap main"><div class="agent">${face(r, results[r]?.[1] ? ` style="--share:${(results[r][0] / results[r][1]).toFixed(2)}"` : '')}<div><b>${esc(roleOf(r))}</b><small>${t[0]}</small></div></div></td>
        <td class="wrap" data-l="State">${now.length ? `${status('working')}<small>${now.map(w => esc(jobOf(w))).join(', ')}</small>` : status('free', 'Free')}</td><td data-l="May change">${t[1]}</td>
        <td class="num" data-l="Tasks passed">${proof(...results[r])}</td><td class="num" data-l="Requests">${u ? `${u.ok} of ${u.requests}` : '<span class="muted">None yet</span>'}</td>
        <td data-l="Model">${r === 'operator' ? `<span class="muted">${esc((O.data && plannerOf(O.data)?.name) || 'A local model')}</span>` : `<select class="field" data-do="role-model" data-role="${r}" aria-label="Model for ${esc(roleOf(r))}"><option value="">Choose automatically</option>${d.models.filter(m => m.key === fixed[r] || MD.pick === r && m.rank).map(m => `<option value="${esc(m.key)}" ${m.key === fixed[r] ? 'selected' : ''}>${esc(m.key)}</option>`).join('')}</select>`}</td></tr>`; }).join('')}</tbody></table></div>
      <p class="fine">With a fixed model, SWARM tries that model first for the role. It still moves to another one when that model fails or rests.</p></details>`);
  }};
for (const type of ['focusin', 'pointerdown']) document.addEventListener(type, e => { const el = e.target.closest?.('[data-do="role-model"]'); if (el && MD.pick !== el.dataset.role) { MD.pick = el.dataset.role; PAGES.specialists.draw(); } }); // fills the list just before it opens
DO['role-model'] = async el => { const rm = {...MD.data.routing.role_models}; if (el.value) rm[el.dataset.role] = el.value; else delete rm[el.dataset.role]; if (!await saveRouting({role_models: rm})) el.value = MD.data.routing.role_models[el.dataset.role] || ''; };

PAGES.models = {title: 'Models', note: 'Every free model SWARM can reach, and what each one has shown here.',
  actions: '<button class="btn secondary" data-do="find-models">Find free models</button>',
  tabs: [['models', 'Catalog'], ['models/usage', 'Usage'], ['models/performance', 'Performance']],
  async open(part) {
    const el = $('view-models');
    if (el.dataset.part !== (part || '')) { el.dataset.part = part || ''; el._html = null; el.textContent = ''; }
    if (part ? {usage: MD.usage, performance: MD.stats}[part] : MD.data) this.draw(); else paint(el, skeleton(10));
    try {
      if (part === 'usage') MD.usage = await api('/api/usage');
      else if (part === 'performance') MD.stats = await api('/api/analytics');
      else if (!await readModels(el, () => this.open())) return;
      this.draw();
    } catch (e) { failed(el, e, () => this.open(part)); }
  },
  draw() {
    const part = S.arg[0], ready = {usage: [MD.usage, usagePart], performance: [MD.stats, performancePart]}[part] || [MD.data, catalogPart];
    if (S.view === 'models' && ready[0]) paint($('view-models'), ready[1]());
  }};
function catalogPart() {
  const d = MD.data, r = d.routing, q = MD.q.trim().toLowerCase(), hit = m => !q || m.key.toLowerCase().includes(q);
  const KINDS = {usable: ['Ready to use', m => m.rank && !m.cooldown_s], used: ['Used before', m => m.calls], all: ['All', () => true]};
  const found = d.models.filter(m => hit(m) && KINDS[MD.state][1](m)), rows = MD.all ? found : found.slice(0, 50);
  if (!d.models.length) return empty('No models yet', 'Connect an account, then SWARM looks for its free models.', '<button class="btn" data-do="add-account">Connect an account</button>');
  return `<div class="filters"><input class="field" id="modelSearch" data-type="model-search" placeholder="Search models" aria-label="Search models">
      <span class="seg" role="group" aria-label="Which models to show">${Object.entries(KINDS).map(([k, [name, is]]) => `<button data-do="model-show" data-show="${k}" aria-pressed="${MD.state === k}">${name} <small>${d.models.filter(m => hit(m) && is(m)).length}</small></button>`).join('')}</span><span class="grow"></span>
      <button class="btn secondary" data-do="provider-menu" data-menu="end" aria-haspopup="menu" aria-expanded="false">Providers${r.disabled_providers.length ? `: ${d.providers.length - r.disabled_providers.length} of ${d.providers.length}` : ''}${icon('chevron')}</button></div>
    ${rows.length ? `<div class="table-wrap"><table class="records"><thead><tr><th title="The order in which SWARM tries models">Order</th><th>Model</th><th>Provider</th><th>State</th><th>Tasks passed</th><th>Requests answered</th><th>Typical time</th><th>Can do</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${rows.map(m => `<tr data-k="${esc(m.key)}"><td class="num muted" data-l="Order">${m.rank ?? ''}</td>
      <td class="wrap main"><span class="mono strong">${esc(m.model || m.key)}</span>${r.preferred_models.includes(m.key) ? ' <span class="tag">Preferred</span>' : ''}<small>${esc(m.reason || '')}</small></td><td data-l="Provider">${esc(brandOf(m.provider))}</td>
      <td class="wrap" data-l="State">${modelState(m)}${m.last_error ? `<small>Last error: ${esc(say(m.last_error).toLowerCase())}</small>` : ''}</td><td class="num" data-l="Tasks passed">${proof(m.task_passed, m.task_attempts)}</td><td class="num" data-l="Requests">${m.calls ? `${m.call_ok} of ${m.calls}` : ''}</td><td class="num" data-l="Typical time">${seconds(m.avg_latency_ms)}</td>
      <td data-l="Can do">${m.context_length ? `${fmtNum(m.context_length)} context` : '<span class="muted">Context unknown</span>'}<small>${[m.supports_tools && 'tools', m.supports_vision && 'images'].filter(Boolean).join(', ')}</small></td>
      <td class="cell-actions"><button class="btn ghost sm" data-do="model-test" data-key="${esc(m.key)}">Test</button><button class="btn ghost icon sm" data-do="model-menu" data-menu="end" data-key="${esc(m.key)}" aria-haspopup="menu" aria-expanded="false" aria-label="Actions for ${esc(m.key)}">${icon('more')}</button></td></tr>`).join('')}</tbody></table></div>
      ${found.length > rows.length ? `<button class="btn secondary sm" data-do="model-all">Show all ${found.length}</button>` : ''}` : empty('No models match', 'Try another word or choose All.')}`;
}
const drawModels = () => PAGES.models.draw();
DO['model-search'] = el => { MD.q = el.value; MD.all = false; drawModels(); };
DO['model-show'] = el => { MD.state = el.dataset.show; MD.all = false; drawModels(); };
DO['model-all'] = () => { MD.all = true; drawModels(); };
DO['provider-menu'] = el => { const r = MD.data.routing; menu(el, ['Use models from', ...MD.data.providers.map(p => ({label: brandOf(p), on: !r.disabled_providers.includes(p), run: () => saveRouting({disabled_providers: flip(r.disabled_providers, p)}, r.disabled_providers.includes(p) ? `${brandOf(p)} is used again` : `${brandOf(p)} is not used any more`)}))]); };
DO['model-menu'] = el => {
  const key = el.dataset.key, r = MD.data.routing, liked = r.preferred_models.includes(key), out = r.excluded_models.includes(key);
  menu(el, [{label: liked ? 'Stop preferring' : 'Prefer this model', run: () => saveRouting({preferred_models: flip(r.preferred_models, key)})}, {label: out ? 'Allow this model' : 'Exclude this model', run: () => saveRouting({excluded_models: flip(r.excluded_models, key)})},
    {label: 'Copy its name', run: () => navigator.clipboard.writeText(key).then(() => toast('Name copied', 'ok'), () => toast('The browser did not allow copying.', 'err'))}]);
};
DO['model-test'] = async el => {
  const x = await act(() => post('/api/models/try', {key: el.dataset.key}));
  if (x) toast(x.ok ? `${x.routed_via || x.model} answered in ${seconds(x.latency_ms)}` : x.error, x.ok ? 'ok' : 'err');
  if (S.view === 'models') PAGES.models.open(...S.arg);
};
DO['find-models'] = async () => { const x = await act(() => post('/api/discover')); if (!x) return; toast(`${plural(x.discovered, 'free model')} found`, 'ok'); await refreshState(); if (['models', 'accounts', 'specialists'].includes(S.view)) PAGES[S.view].open(...S.arg); };

const metrics = rows => `<dl class="metrics">${rows.map(([name, value, sub]) => `<div><dt>${name}</dt><dd>${value}</dd><dd>${sub || ''}</dd></div>`).join('')}</dl>`;
function usagePart() {
  const t = MD.usage.totals, left = r => (r.cooldown_until ? Math.max(0, Math.floor((Date.parse(r.cooldown_until) - Date.now()) / 1000)) : r.cooldown_s || 0);
  const all = MD.usage.models || [], used = all.filter(r => r.calls || left(r)), rows = MD.usageAll ? all : used;
  return `${metrics([['Tokens', fmtNum(t.total_tokens), `${fmtNum(t.prompt_tokens)} in, ${fmtNum(t.completion_tokens)} out`], ['Requests', t.total_calls, `in ${plural(t.runs_scanned, 'run')}`], ['Resting models', t.cooling_down, `of ${t.models_tracked} known`],
    ['Reported cost', `$${Number(t.reported_cost || 0).toFixed(2)}`, t.calls_without_price ? `${plural(t.calls_without_price, 'answer')} came without a price` : 'every answer had a price']])}
    ${rows.length ? `<div class="table-wrap"><table><thead><tr><th>Model</th><th>Provider</th><th>Requests</th><th>Tokens</th><th>In</th><th>Out</th><th>Cost</th><th>Limit</th></tr></thead><tbody>${rows.map(r => `<tr data-k="${esc(r.key)}"><td class="mono">${esc(r.model)}</td><td>${esc(brandOf(r.provider))}</td><td class="num">${r.calls}</td><td class="num">${fmtNum(r.total_tokens)}</td><td class="num">${fmtNum(r.prompt_tokens)}</td><td class="num">${fmtNum(r.completion_tokens)}</td><td class="num">${r.cost == null ? 'Not reported' : '$' + Number(r.cost).toFixed(4)}</td>
      <td>${left(r) ? `${status('cooldown', `Resting ${fmtDuration(left(r))}`)}<small>${esc(say(r.cooldown_reason || 'limit').toLowerCase())}</small>` : ''}</td></tr>`).join('')}</tbody></table></div>` : empty('No requests yet', 'Use appears here after the first mission.')}
    ${used.length < all.length ? `<button class="btn secondary sm" data-do="usage-all">${MD.usageAll ? 'Show only models in use' : `Show all ${all.length} models`}</button>` : ''}
    <p class="fine">Resting times come from the limits that providers reported. They do not say how much of a free plan is left.</p>`;
}
DO['usage-all'] = () => { MD.usageAll = !MD.usageAll; drawModels(); };
function performancePart() {
  const d = MD.stats, t = d.totals, done = Object.values(d.runs).reduce((a, b) => a + b, 0);
  const cost = g => (g.reported_cost == null ? 'Not reported' : `$${g.reported_cost.toFixed(4)}${g.cost_unreported ? ` and ${g.cost_unreported} unknown` : ''}`);
  const table = (title, first, rows, name = x => x) => (rows.length ? `<section class="panel"><h2>${title}</h2><div class="table-wrap"><table><thead><tr><th>${first}</th><th>Requests</th><th>Answered</th><th>Typical time</th><th>Slowest 5%</th><th>Tokens</th><th>Cost</th></tr></thead><tbody>
    ${rows.map(g => `<tr><td>${esc(name(g.name))}</td><td class="num">${g.requests}</td><td class="num">${pct(g.success_rate)}</td><td class="num">${seconds(g.p50_ms)}</td><td class="num">${seconds(g.p95_ms)}</td><td class="num">${fmtNum(g.tokens)}</td><td class="num">${cost(g)}</td></tr>`).join('')}</tbody></table></div></section>` : '');
  const pairs = (title, rows) => (rows.length ? `<section class="panel"><h2>${title}</h2>${rows.map(([k, n]) => kv(esc(say(k)), n)).join('')}</section>` : '');
  return `${metrics([['Missions done', `${d.runs.succeeded || 0} of ${done}`, plural(d.repairs, 'repair')], ...(t ? [['Requests answered', pct(t.success_rate), `${t.ok} of ${t.requests}`], ['Typical answer time', seconds(t.p50_ms), `slowest 5%: ${seconds(t.p95_ms)}`], ['Reported cost', t.reported_cost == null ? 'None' : `$${t.reported_cost.toFixed(2)}`, `${t.cost_unreported} without a figure`]] : [])])}
    ${d.leaderboard.length ? `<section class="panel"><h2>Proven models</h2><p class="muted">In order of tasks that passed their checks. SWARM chooses by the same results. A model with fewer than ${d.min_sample} tasks is listed after the others.</p><div class="table-wrap"><table><thead><tr><th>Model</th><th>Tasks passed</th><th>Requests answered</th><th>Typical time</th><th>By specialist</th></tr></thead><tbody>
      ${d.leaderboard.map(m => `<tr data-k="${esc(m.key)}"><td class="mono">${esc(m.key)}</td><td class="num">${m.attempts ? `${m.passed} of ${m.attempts}` : '<span class="muted">No tasks yet</span>'}${m.attempts && !m.enough_data ? '<small>Too few to judge</small>' : ''}</td><td class="num">${pct(m.call_success)}</td><td class="num">${seconds(m.avg_latency_ms)}</td><td class="wrap">${Object.entries(m.roles).map(([k, v]) => `${esc(roleOf(k))} ${v.passed} of ${v.attempts}`).join(', ')}</td></tr>`).join('')}</tbody></table></div></section>` : empty('No results yet', 'Models are measured from the work they do in missions.')}
    ${table('By model that answered', 'Model', d.by_model)}${table('By specialist', 'Specialist', d.by_role, roleOf)}${table('By provider', 'Provider', d.by_provider, brandOf)}${table('By account', 'Account', d.by_account)}
    <div class="columns">${pairs('Failed requests', d.errors)}${pairs('Test failures by cause', Object.entries(d.test_failures))}</div>
    ${d.days.length ? `<section class="panel"><h2>By day</h2><div class="table-wrap"><table><thead><tr><th>Day</th><th>Requests</th><th>Failed</th><th>Tokens</th></tr></thead><tbody>${d.days.slice().reverse().map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${v.requests}</td><td class="num">${v.failed}</td><td class="num">${fmtNum(v.tokens)}</td></tr>`).join('')}</tbody></table></div></section>` : ''}`;
}

/* ---------- AI accounts ---------- */
const AC = {list: null};
const known3 = ['openrouter', 'freellmapi']; // SWARM can check that these are free, so nobody has to confirm it
const needsFree = a => !['paid', 'plan'].includes(a.cost) && a.source === 'vault' && !a.free_plan && !known3.includes(a.provider);
/* What the add form needs to know about each provider. The engine says so; an older one leaves these four. */
const PROVIDERS = {
  gemini: {key_url: 'https://aistudio.google.com/apikey', free: 'A free tier, counted per project.', note: 'Google may use free content to improve its products.', needs_free_plan: true},
  openrouter: {key_url: 'https://openrouter.ai/settings/keys', free: 'Many free models, 50 free requests a day.'},
  groq: {key_url: 'https://console.groq.com/keys', free: 'A free plan with very fast answers.', needs_free_plan: true},
  freellmapi: {free: 'A gateway on this PC that joins many free providers.', second_account: 'backup_only'}};
const providersNow = () => { const own = Object.entries(AC.providers || {}).filter(([, p]) => p.connectable); return (own.length ? own : Object.entries(PROVIDERS)).sort(([a], [b]) => (b === GATE) - (a === GATE)); };
const GATE = 'freellmapi', GATE_APP = 'https://github.com/tashfeenahmed/freellmapi'; // someone else's open source app, the recommended free way in
const providerInfo = p => AC.providers?.[p]?.connectable !== undefined ? AC.providers[p] : PROVIDERS[p] || {};
/* Free, part of a plan you pay for, or paid for each use. Only the last can cost more by itself. */
const COST = {free: 'Free', plan: 'Your plan', paid: 'Costs money'};
/* On each card: whether using this account can cost money. */
const moneyOf = a => (a.cost === 'paid' ? ['paid', 'Costs money', a.auto_paid ? 'SWARM may spend here by itself' : 'Only when you pick it'] : a.cost === 'plan' || a.provider === 'claude' ? ['plan', 'Your plan', 'No extra keys or purchases by SWARM'] : needsFree(a) ? ['plan', 'Not confirmed', 'SWARM uses it after you confirm the free plan'] : ['free', 'Free', 'SWARM asks free models only']);
const costOf = p => p.cost || 'free';
const shortBrand = p => ({gemini: 'Gemini', cloudflare: 'Cloudflare', zai: 'Z.ai', nvidia: 'NVIDIA'}[p] || BRAND[p] || AC.providers?.[p]?.label || p);
async function readAccounts() { const [r] = await Promise.all([api('/api/accounts'), readLocal(), readSetup(true)]); readPrograms().then(() => { if (S.view === 'accounts' && AC.list) PAGES.accounts.draw(); }); AC.list = r.accounts || []; AC.providers = r.providers || null; }
PAGES.accounts = {title: 'AI accounts', tabs: () => RES_TABS, note: 'SWARM uses the free plans you connect. When one runs out, the next takes over and you are told.',
  actions: '<button class="btn" data-do="add-account">Add an account</button>',
  async open() {
    if (AC.list) this.draw(); else paint($('view-accounts'), skeleton());
    try { await readAccounts(); this.draw(); } catch (e) { failed($('view-accounts'), e, () => this.open()); }
  },
  tick() { if (!document.hidden) this.open(); },
  draw() {
    if (S.view !== 'accounts') return;
    const cloud = AC.list.filter(a => a.source !== 'local' || oneSignIn(a.provider)), pc = AC.list.filter(a => !cloud.includes(a)), well = cloud.filter(a => ['ok', 'run'].includes(accountState(a)[1]));
    const more = providersNow().filter(([p]) => !cloud.some(a => a.provider === p));
    paint($('view-accounts'), `${cloud.length ? `<div class="acc-sum" data-k="sum">${AI.list ? ticks(AI.list) : ''}<b>${well.length} of ${cloud.length}</b><span class="muted">accounts connected and not resting</span></div><div class="acc-cols" data-k="grid"><div class="acc-groups">${groupsOf(cloud).map(accountGroup).join('')}</div></div>` : ''}
      ${programsPanel()}${more.length ? `<section class="panel" data-k="add"><h2>${cloud.length ? 'Add another provider' : 'Connect your first account'}</h2><p class="muted">Each provider adds its own free plan. At a limit, SWARM goes on with another provider by itself, and comes back after the reset.</p><div class="acc-add">${more.map(([p, x]) => `<button class="${p === GATE ? 'wide' : ''}" data-do="add-account" data-provider="${esc(p)}" data-k="${esc(p)}">${aiFace(shortBrand(p))}<span><b>${esc(shortBrand(p))}</b><span class="tag ${costOf(x)}">${COST[costOf(x)]}</span>${p === GATE ? '<span class="tag now">Recommended</span>' : ''}<small>${p === GATE && gateHere() ? 'FreeLLMAPI is on this PC. Paste its unified key.' : p === GATE ? 'A free, open source app by someone else. It joins many providers on this PC, with one account at each, and gives SWARM one key.' : esc(x.free || x.how || '')}</small></span>${icon('plus')}</button>`).join('')}</div></section>` : ''}
      ${otherPanel()}${localPanel()}${changesPanel()}${pc.length && !LO.data?.models?.length ? `<section class="panel" data-k="pc"><div class="panel-head"><h2>On this PC</h2><a class="link" href="#resources/pc">Start or stop</a></div><ul class="acc-pc">${pc.map(a => { const [word, kind] = accountState(a); return `<li data-k="${esc(a.id)}">${aiFace(aiName(a.name.replace(' (Local)', '')))}<b>${esc(a.name.replace(' (Local)', ''))}</b>${status(a.status, word, kind)}</li>`; }).join('')}</ul></section>` : ''}
      <p class="fine">Keys are encrypted for your Windows account and go only to their provider. Bars show what a provider reports, and SWARM never guesses.</p>`);
  }};
const ACC_SAY = {untested: ['Not tested yet', ''], connected: ['Connected', 'ok'], ok: ['Connected', 'ok'], valid: ['Connected', 'ok'], ready: ['Connected', 'ok'], disabled: ['Turned off', ''], offline: ['Not running', ''], cooldown: ['Resting', 'warn'], resting: ['Resting', 'warn'], signed_out: ['Not signed in', 'warn']};
const accountState = a => (!a.enabled && a.source !== 'local' ? ACC_SAY.disabled : a.cooldown_s > 0 ? [`Resting ${fmtDuration(a.cooldown_s)}`, 'warn'] : a.unreachable_s > 0 ? ['Cannot be reached', 'err'] : ACC_SAY[a.status] || [say(a.status), a.last_error ? 'err' : tone(a.status)]);
/* The accounts of one provider, in the order SWARM takes them. "same" means that they share one limit, so none can take over at it. */
const more2 = p => { const k = providerInfo(p).second_account || AC.providers?.[p]?.second_account || (p === 'claude' ? '' : 'backup_only'); return k === 'allowed' ? 'backup_only' : k; }; // by_hand, backup_only or one_only: nobody takes over at a limit within one provider
const sharesLimit = p => ['backup_only', 'one_only'].includes(more2(p));
const oneSignIn = p => ['claude', 'codex', 'antigravity', 'copilot'].includes(p) || providerInfo(p).connect === 'login';
const canTurn = a => a.enabled && !(a.cooldown_s > 0) && !(a.unreachable_s > 0) && !a.limit_reached && accountState(a)[1] !== 'err' && !['signed_out', 'offline'].includes(a.status);
const groupsOf = list => [...new Set(list.map(a => a.provider))].map(p => {
  const all = list.filter(a => a.provider === p).sort((a, b) => (a.turn ?? 99) - (b.turn ?? 99) || !!b.is_default - !!a.is_default || (b.source === 'vault') - (a.source === 'vault') || String(a.created_at || '').localeCompare(String(b.created_at || '')));
  const rest = all.filter(a => a.cooldown_s > 0 || a.limit_reached), same = a => rest.some(r => r !== a && (sharesLimit(p) || r.limit_group && r.limit_group === a.limit_group));
  const able = all.filter(a => canTurn(a) && !same(a));
  const now = all.find(a => a.active) || able[0];
  return {p, all, same, now, next: more2(p) === 'by_hand' ? null : able.find(a => a !== now)};
}).sort((a, b) => (b.all.length > 1) - (a.all.length > 1));
function accountGroup(g) {
  const x = providerInfo(g.p), brand = shortBrand(g.p), n = g.all.length, login = oneSignIn(g.p), kind = more2(g.p), why = AC.providers?.[g.p]?.rules, rule = /^https:\/\//.test(why?.url || '') ? ` <a href="${esc(why.url)}" target="_blank" rel="noopener noreferrer">Its rules</a>` : '';
  const line = g.p === 'freellmapi' ? 'Joins many providers through one gateway on this PC. Add one account of each provider there.' : ['antigravity', 'copilot'].includes(g.p) ? 'Answers only when you pick it or ask it by name.' : kind === 'by_hand' ? 'You can add several and change by hand. SWARM does not change between them at a limit.' : login ? 'Uses the one sign-in on this PC.' : kind === 'one_only' ? 'One account only. A second key of the same account is a backup for a refused key.' : kind === 'backup_only' ? 'A second account is only a backup for a refused key, not more use.' : '';
  const add = kind === 'by_hand' ? ['claude-add', 'Add another account'] : login ? null : ['add-account', kind === 'one_only' || g.p === GATE ? 'Add a backup key' : 'Add another account'];
  return `<section class="acc-group ${n > 2 ? 'many many3' : n > 1 ? 'many' : ''}" data-k="g-${esc(g.p)}"><header><h2>${esc(login && g.p === 'claude' ? 'Claude' : brand)}</h2>${add ? `<button class="btn secondary sm" data-do="${add[0]}" data-provider="${esc(g.p)}" aria-label="${add[1]} at ${esc(brand)}">${icon('plus')}${add[1]}</button>` : ''}</header><p>${line}${why?.text ? ` ${esc(why.text)}` : ''}${rule}</p>
    <div class="acc-grid">${g.all.map(a => accountCard(a, g)).join('')}</div></section>`;
}
/* What the gateway can use now. Its counts are of models. */
function behindPart(b) {
  if (!b) return '';
  const names = (b.shared || []).map(x => esc(x.label || shortBrand(x.provider))), said = names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)} are` : `${names[0]} is`;
  const counts = [b.ready != null && `${plural(b.ready, 'model')} ready`, b.exhausted && `${b.exhausted} at a limit`, b.needs_key && `${b.needs_key} without a key`].filter(Boolean).join(', ');
  return `${b.at_limit ? '<p><b>Everything behind FreeLLMAPI is at its limit.</b> SWARM uses your other accounts until it has room again.</p>' : ''}${counts ? `<p${b.checked_at ? ` title="Checked ${esc(ago(b.checked_at))}"` : ''}>${counts}</p>` : ''}${names.length ? `<p>${said} connected here and in FreeLLMAPI. If it is the same account, both share one limit.</p>` : ''}`;
}
/* One account: its state, a bar for each limit it reports, and what can be done with it. */
function accountCard(a, g) {
  const many = g.all.length > 1, turn = !many ? '' : a === g.now ? 'In use now' : a === g.next ? 'Backup' : g.same(a) && canTurn(a) ? 'Same limit' : '', swap = many && (a.removable || more2(a.provider) === 'by_hand') && canTurn(a) && a !== g.now && !g.same(a);
  const [word, kind] = accountState(a), claude = a.provider === 'claude', brand = shortBrand(a.provider), models = AI.list?.find(x => x.id === a.id)?.models || [], id = `data-id="${esc(a.id)}"`;
  const facts = [a.requests_today && `${a.requests_today} today`, a.failures && `${a.failures} failed`, a.last_ok ? `last answer ${ago(a.last_ok)}` : 'no answer yet'].filter(Boolean).join(', ');
  return `<article class="panel acc" data-k="${esc(a.id)}"><header><span class="marked">${aiFace(claude ? 'Claude' : brand)}<span class="st ${kind}"></span></span><div><h2>${esc(a.name)}</h2><small>${esc(claude ? 'On this PC' : shortBrand(a.provider))}</small></div>${turn ? `<span class="tag ${a === g.now ? 'now' : ''}" ${turn === 'Same limit' ? 'title="It shares its limit with the account that rests now"' : ''}>${turn}</span>` : ''}
      ${a.removable || a.base_url && !claude ? `<button class="btn ghost icon sm" data-do="account-menu" data-menu="end" ${id} aria-haspopup="menu" aria-expanded="false" aria-label="Actions for ${esc(a.name)}">${icon('more')}</button>` : ''}</header>
    <p class="money"><span class="tag ${moneyOf(a)[0]}">${moneyOf(a)[1]}</span> ${moneyOf(a)[2]}</p><div class="acc-state">${status(a.status, word, kind)}${a.last_error && kind !== 'ok' ? `<p class="${claude ? '' : 'bad'}">${esc(a.last_error)}</p>` : ''}${behindPart(a.behind)}</div>
    <div class="acc-use">${(a.limits || []).length || a.credit ? allowance(a) : `<span class="limit"><b>Use</b><i class="use none"></i><span>${claude ? 'Known after its next answer' : 'Limit not reported'}</span></span>`}
      ${models.length ? `<details class="acc-models"><summary>${models.filter(m => m.state === 'ready').length} of ${models.length} models can work</summary><ul>${models.map(m => `<li data-k="${esc(m.id)}" title="${esc([m.id, m.why].filter(Boolean).join('. '))}"><span class="st ${AI_SAY[m.state]?.[1] || ''}"><span class="sr">${esc(AI_SAY[m.state]?.[0] || say(m.state))}</span></span><span>${esc(m.name || nameOf(m.id))}</span><small>${m.today?.requests ? `${m.today.requests} today` : ''}</small></li>`).join('')}</ul></details>` : ''}</div>
    ${a.cost === 'paid' ? `<label class="setting"><span><b>Use it automatically</b><p>${a.auto_paid ? 'SWARM may spend money here by itself.' : 'Off. SWARM uses it only when you pick it.'}</p></span><input class="switch" type="checkbox" role="switch" data-do="account-paid" ${id} ${a.auto_paid ? 'checked' : ''}></label>${a.paid_a_day ? `<label class="setting"><span><b>Most requests a day</b><p>SWARM stops here, also when you pick it.</p></span><input class="field num" type="number" min="1" max="5000" step="1" inputmode="numeric" data-do="account-ceiling" ${id} value="${esc(a.paid_a_day)}"></label>` : ''}` : ''}
    <footer><small>${facts}<br>${claude ? 'Your own sign-in' : /^no key/.test(a.masked_key) ? esc(a.masked_key.replace(/^n/, 'N')) : `Key <span class="mono">${esc(a.masked_key || 'missing')}</span>`}${a.auth_expires_at ? `<br>Key ends ${esc(new Date(a.auth_expires_at).toLocaleDateString())}` : ''}</small>
      <span class="acc-do">${swap ? `<button class="btn sm" data-do="account-use" ${id} aria-label="Use now: ${esc(a.name)}">Use now</button>` : ''}${needsFree(a) ? `<button class="btn sm" data-do="account-free" ${id}>Confirm free plan</button>` : a.id === 'local:claude' ? '<a class="btn secondary sm" href="#resources">Claude settings</a>' : `<button class="btn secondary sm" data-do="account-test" ${id}>Test</button>`}</span></footer></article>`;
}
const account = el => AC.list.find(a => a.id === el.dataset.id);
const changeAccount = async (url, body, done) => { const r = await act(() => post('/api/accounts/' + url, body), done); if (S.view === 'accounts') PAGES.accounts.open(); refreshState(); return r; };
DO['account-test'] = async el => { const r = await act(() => post('/api/accounts/test', {id: el.dataset.id})); if (r) toast(r.message || 'The account works', 'ok'); if (S.view === 'accounts') PAGES.accounts.open(); refreshState(); };
DO['account-use'] = async el => {
  const a = account(el), done = () => toast(`${a.name} is used from now on`, 'ok');
  try { await post('/api/accounts/use', {id: a.id}); done(); }
  catch (e) { if (e.status !== 404) toast(e.message, 'err'); else if (await act(() => post('/api/accounts/update', {id: a.id, is_default: true}))) done(); } // an older engine
  if (S.view === 'accounts') PAGES.accounts.open();
  AI.at = 0; refreshState();
};
/* Another Claude sign-in: the owner signs in themselves, in their own terminal. SWARM never sees it. */
DO['claude-add'] = async () => {
  const name = await ask({title: 'Add another Claude account', text: 'Give it a name. SWARM then shows a command for your own terminal, where you sign in yourself.', action: 'Continue', value: 'Claude 2'});
  const r = name && await act(() => post('/api/accounts/claude/add', {name}));
  if (!r) return;
  if (S.view === 'accounts') PAGES.accounts.open();
  if (await ask({title: 'Sign in in your terminal', text: 'Run this command there and sign in. Then come back and press Test on its card.', value: r.command, action: 'Copy command'})) navigator.clipboard.writeText(r.command).then(() => toast('Command copied', 'ok'), () => toast('The browser did not allow copying.', 'err'));
};
DO['account-paid'] = async el => {
  const a = account(el), on = el.checked;
  if (on && !await ask({title: `Let SWARM spend money on ${a.name}?`, text: 'It may then switch to this account by itself when others run out. The provider bills you for each use. Set a spending limit at the provider first.', action: 'Allow paid use', danger: true})) { el.checked = false; return; }
  if (!await changeAccount('update', {id: a.id, auto_paid: on}, on ? 'Paid use is allowed for this account' : 'SWARM no longer uses it by itself')) el.checked = !on;
};
DO['account-ceiling'] = async el => {
  const a = account(el), n = Number(el.value);
  if (!Number.isInteger(n) || n < 1 || n > 5000) { el.value = a.paid_a_day; return toast('Enter a whole number from 1 to 5000.', 'err'); }
  if (n !== a.paid_a_day && !await changeAccount('update', {id: a.id, paid_a_day: n}, `At most ${plural(n, 'request')} a day`)) el.value = a.paid_a_day;
};
DO['account-free'] = async el => { const a = account(el); if (await ask({title: 'Is this account on a free plan?', text: 'Confirm only if it has no billing attached. SWARM cannot check this itself, and a billed account could charge you.', action: 'Yes, it is free'})) changeAccount('update', {id: a.id, free_plan: true}, 'Confirmed'); };
DO['account-menu'] = el => {
  const a = account(el);
  menu(el, [needsFree(a) && {label: 'Confirm free plan', run: () => DO['account-free'](el)}, a.removable && !a.is_default && sameKind(a.provider) > 1 && !(sharesLimit(a.provider) && AC.list.some(x => x.provider === a.provider && (x.cooldown_s > 0 || x.limit_reached))) && {label: `Use first for ${brandOf(a.provider)}`, run: () => changeAccount('update', {id: a.id, is_default: true}, 'This account is now used first')},
    a.removable && {label: 'Replace key', run: () => accountForm(a)}, a.base_url && {label: 'Change address', run: async () => { const u = await ask({title: 'Gateway address', action: 'Save address', value: a.base_url}); if (u) changeAccount('update', {id: a.id, base_url: u}, 'Address saved'); }},
    a.removable && {label: a.enabled ? 'Turn off' : 'Turn on', run: () => changeAccount('update', {id: a.id, enabled: !a.enabled}, a.enabled ? 'Turned off' : 'Turned on')},
    ...(a.removable ? ['-', {label: 'Disconnect', danger: true, run: async () => { if (await ask({title: `Disconnect ${a.name}?`, text: 'Its key is deleted from this PC. This does not revoke the key at the provider.', action: 'Disconnect', danger: true})) changeAccount('disconnect', {id: a.id}, 'Account disconnected'); }}] : [])]);
};
/* One form connects a new account, or gives an existing one a new key. */
let replacing = null;
const provider = () => document.querySelector('[name="accProvider"]:checked')?.value || 'gemini';
const drawProviders = () => { const now = document.querySelector('[name="accProvider"]:checked')?.value || GATE; paint($('accProviders'), `<legend>Provider</legend>${providersNow().map(([p]) => `<label data-k="${esc(p)}"><input type="radio" name="accProvider" value="${esc(p)}" ${p === now ? 'checked' : ''}>${aiFace(shortBrand(p))}<span>${esc(shortBrand(p))}</span></label>`).join('')}`); };
drawProviders();
const sameKind = p => (AC.list || []).filter(a => a.provider === p && a.source !== 'local').length;
const freeName = p => { const n = shortBrand(p), used = new Set((AC.list || []).map(a => a.name)); let i = 1; while (used.has(i > 1 ? `${n} ${i}` : n)) i++; return i > 1 ? `${n} ${i}` : n; };
/* FreeLLMAPI on this PC, as the engine sees it. SWARM never downloads or installs it. */
const gateHere = () => { const g = SU.data?.gateway; return g && !g.connected && (g.installed || g.running) ? g : null; };
const gateLinks = () => { const get = (SU.data?.gateway?.get || AC.providers?.[GATE]?.get || []).filter(x => /^https:\/\//.test(x.url)); return (get.length ? get : [{label: 'GitHub', url: GATE_APP}]).map(x => `<a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${esc(x.label)}</a>`).join(' or '); };
function accountForm(a = null, which = '') {
  if (!a && gateHere()?.address) $('accBaseUrl').value = gateHere().address;
  drawProviders();
  $('accKey').value = '';
  $('accFree').checked = $('accDefault').checked = false;
  replacing = a;
  which ||= !a && providersNow().find(([p]) => !sameKind(p))?.[0] || '';
  if (which) document.querySelector(`[name="accProvider"][value="${which}"]`).checked = true;
  $('accountTitle').textContent = a ? `Replace the key of ${a.name}` : 'Add an account';
  $('btnConnectAccount').textContent = a ? 'Replace key' : 'Save account';
  for (const el of [$('accProviders'), $('btnConnectMore'), $('accName').closest('label'), $('accDefault').closest('label')]) el.hidden = !!a;
  accountRows();
  document.querySelectorAll('dialog[open]').forEach(d => d.close());
  $('accountDialog').showModal();
  (a || which ? ($('accKey').closest('label').hidden ? $('accName') : $('accKey')) : document.querySelector('[name="accProvider"]:checked')).focus();
}
function accountRows() {
  const p = replacing?.provider || provider(), x = providerInfo(p), n = replacing ? 0 : sameKind(p), url = /^https:\/\//.test(x.key_url || '') && x.key_url;
  const login = !replacing && x.connect === 'login', paid = costOf(x) === 'paid';
  $('accKey').closest('label').hidden = login;
  $('accSafe').textContent = login ? 'It signs in by itself. SWARM never sees your password or its sign-in.' : 'The key is encrypted for your Windows account. SWARM never shows it again.';
  $('accGatewayRow').hidden = !!replacing || p !== 'freellmapi';
  $('accFreeRow').hidden = !!replacing || !x.needs_free_plan;
  $('accRefRow').hidden = !!replacing || !x.needs_account_ref;
  $('accRefName').textContent = x.needs_account_ref || '';
  const page = login ? /^https:\/\//.test(x.install_url || '') && x.install_url : url;
  const gate = p === GATE && !replacing;
  paint($('accAbout'), gate && gateHere() ? `<p><b>FreeLLMAPI is on this PC. Paste its unified key.</b> ${gateHere().running ? 'You find it on the app\'s Keys page.' : 'Start the app first. The key is on its Keys page.'} Add one account of each provider there.</p>` : gate ? `<p>FreeLLMAPI is a separate, open source app by someone else. It joins many providers, and SWARM needs only its one key. Its author means it for personal use.</p><ol class="steps"><li>Get the app from ${gateLinks()} and start it.</li><li>Add your keys there, one account at each provider.</li><li>Copy its unified key and paste it below.</li></ol>` : `<p><span class="tag ${costOf(x)}">${COST[costOf(x)]}</span> ${esc(login ? x.how || x.free || '' : x.free || '')}${x.note ? ` ${esc(x.note)}` : ''}</p>${page ? `<a class="btn secondary sm" href="${esc(page)}" target="_blank" rel="noopener noreferrer">${login ? 'How to install it' : paid ? 'Get a key' : 'Get a free key'}</a>` : ''}
    ${paid ? '<p class="wide"><b>This costs money.</b> You set the daily limit on its card.</p>' : ''}
    ${n && more2(p) !== 'allowed' ? `<p class="wide">You already have one here. ${more2(p) === 'one_only' ? `${esc(shortBrand(p))} allows one account. A second key of the same account` : `A second account at ${esc(shortBrand(p))}`} is only a backup when the first key fails. It adds no ${costOf(x) === 'free' ? 'free ' : 'extra '}use.${/^https:\/\//.test(x.rules?.url || '') ? ` <a href="${esc(x.rules.url)}" target="_blank" rel="noopener noreferrer">Its rule</a>` : ''}</p>` : ''}`);
  if (!replacing) $('accName').value = freeName(p);
}
$('accProviders').onchange = accountRows;
DO['add-account'] = async el => {
  accountForm(null, el?.dataset?.provider);
  if (!AC.list) { try { await readAccounts(); drawProviders(); accountRows(); } catch (e) { note('The accounts could not be read: ' + e.message); } } // to offer a name that is free
};
$('accountDialog').addEventListener('close', () => { $('accKey').value = $('accRef').value = ''; }); // a key never stays in the page
$('addAccountPanel').onsubmit = async e => {
  e.preventDefault();
  const name = $('accName').value.trim(), p = replacing?.provider || provider(), login = !replacing && providerInfo(p).connect === 'login', api_key = $('accKey').value.trim(), more = e.submitter?.value === 'more';
  if (!replacing && !name) return invalid($('accName'), 'Give this account a name, so you can tell your accounts apart.');
  if (!login && api_key.length < 8) return invalid($('accKey'), api_key ? 'This key looks too short. Copy the whole key.' : 'Paste the API key from the provider.');
  const ref = $('accRef').value.trim();
  if (!$('accRefRow').hidden && !ref) return invalid($('accRef'), `Copy the ${$('accRefName').textContent} from the provider.`);
  const was = replacing, r = await act(() => (was ? post('/api/accounts/replace', {id: was.id, api_key})
    : post('/api/accounts/connect', {name, provider: p, ...(login ? {} : {api_key}), is_default: $('accDefault').checked, free_plan: $('accFree').checked, ...(ref && !$('accRefRow').hidden ? {account_ref: ref} : {}), base_url: p === 'freellmapi' ? $('accBaseUrl').value.trim() : undefined})));
  if (!r) return;
  $('accKey').value = $('accRef').value = '';
  $('accountDialog').close();
  if (r.check && !r.check.ok) toast(`Saved ${name}, but its check failed. ${r.check.message || ''}`, 'err'); else toast(was ? 'Key replaced' : `${name} is ${r.check ? 'connected' : 'saved'}. Looking for its models.`, 'ok');
  try { await readAccounts(); } catch (e) { note('The accounts could not be read: ' + e.message); }
  if (more) accountForm(null, providersNow().map(([x]) => x).find(x => !sameKind(x)) || p);
  if (S.view === 'accounts') PAGES.accounts.draw();
  await act(() => post('/api/discover'));
  await refreshState();
  if (S.view === 'accounts') PAGES.accounts.open();
};

/* ---------- Memory ---------- */
const MM = {data: null, of: ''};
PAGES.memory = {title: 'Memory', note: () => (S.workspace ? `What agents know about ${esc(base(S.workspace))}. Each one gets only the few notes that match its task.` : 'Choose a project first.'),
  async open() {
    const el = $('view-memory'), of = S.workspace;
    if (!of) return paint(el, S.projects.length || !S.state ? skeleton() : empty('No project yet', 'Memory belongs to a project.', '<button class="btn" data-do="new-project">New project</button>'));
    if (MM.of !== of) { MM.data = null; paint(el, skeleton()); }
    MM.of = of;
    try { const d = await api('/api/memory?workspace=' + encodeURIComponent(of)); if (MM.of === of) { MM.data = d; drawMemory(); } } catch (e) { failed(el, e, () => this.open()); }
  },
  tick() { if (!MM.data && S.workspace && MM.of !== S.workspace) this.open(); }};
function drawMemory() {
  const d = MM.data, kind = k => say(k), on = d.entries.filter(e => e.status === 'active'), old = d.entries.filter(e => e.status !== 'active');
  const table = rows => `<div class="table-wrap"><table class="records"><thead><tr><th>Kind</th><th>Note</th><th>From</th><th>Used</th><th>Changed</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${rows.map(e => `<tr data-k="${e.id}"><td data-l="Kind">${esc(kind(e.kind))}</td><td class="wrap text main">${esc(e.text)}</td>
    <td data-l="From">${e.source.by === 'owner' ? 'You' : e.source.run_id ? `<a href="#mission/${esc(e.source.run_id)}">${esc(roleOf(e.source.agent || 'mainlead'))}</a>` : esc(roleOf(e.source.agent))}</td><td class="num" data-l="Used">${e.uses ? (e.uses === 1 ? 'Once' : `${e.uses} times`) : 'Not yet'}</td><td data-l="Changed">${ago(e.updated_at)}</td>
    <td class="cell-actions"><button class="btn ghost sm" data-do="memory-edit" data-id="${e.id}">Edit</button><button class="btn ghost sm" data-do="memory-retire" data-id="${e.id}">${e.status === 'active' ? 'Retire' : 'Restore'}</button></td></tr>`).join('')}</tbody></table></div>`;
  paint($('view-memory'), `<form class="filters" data-send="memory-add"><select class="field" id="memKind" aria-label="Kind of note">${d.kinds.map(k => `<option ${k === 'preference' ? 'selected' : ''} value="${k}">${esc(kind(k))}</option>`).join('')}</select>
      <input class="field grow" id="memText" placeholder="Always use British spelling in user-facing text" aria-label="Note"><button class="btn secondary">Add note</button></form>
    ${on.length ? table(on) : empty('Nothing remembered yet', 'Missions add decisions, commands and fixes here. You can add your own preferences above.')}
    ${old.length ? `<details data-k="old"><summary>Retired notes (${old.length})</summary>${table(old)}</details>` : ''}`);
}
const saveMemory = async (body, done) => { const r = await act(() => post('/api/memory', {workspace: S.workspace, ...body}), done); if (r) await PAGES.memory.open(); return r; };
DO['memory-add'] = async () => {
  if (!$('memText').value.trim()) return invalid($('memText'), 'Write the note first.');
  if (await saveMemory({kind: $('memKind').value, text: $('memText').value}, 'Note added')) $('memText').value = '';
};
/* The plus in the sidebar works from every page: it opens Memory and puts the cursor in the note. */
DO['memory-new'] = async () => {
  go('memory');
  for (let i = 0; i < 60 && !(S.view === 'memory' && $('memText')); i++) await new Promise(r => setTimeout(r, 50));
  $('memText')?.focus();
};
DO['memory-retire'] = el => { const e = MM.data.entries.find(x => x.id === el.dataset.id); saveMemory({id: e.id, retired: e.status === 'active'}, e.status === 'active' ? 'Retired. Agents no longer get it.' : 'Restored'); };
DO['memory-edit'] = async el => { const t = await ask({title: 'Edit note', action: 'Save note', value: MM.data.entries.find(e => e.id === el.dataset.id).text}); if (t) saveMemory({id: el.dataset.id, text: t}, 'Saved'); };

/* ---------- Outputs ---------- */
const AR = {items: [], open: null};
PAGES.outputs = {title: 'Outputs', note: 'Files that missions made, from every project.',
  async open() { try { AR.items = (await api('/api/artifacts')).artifacts || []; drawArtifacts(); } catch (e) { failed($('artList'), e, () => this.open()); } }};
const sameFile = (a, b) => a?.path === b?.path && a?.workspace === b?.workspace;
function drawArtifacts() {
  const q = $('artSearch').value.trim().toLowerCase();
  const rows = AR.items.filter(a => !q || `${a.project} ${a.path} ${a.kind} ${(a.history || []).map(h => h.goal).join(' ')}`.toLowerCase().includes(q));
  AR.rows = rows;
  let project = '';
  paint($('artList'), rows.map((a, i) => `${a.project === project ? '' : `<h2>${esc(project = a.project)}</h2>`}<button class="art-item" data-do="art-open" data-i="${i}" ${sameFile(a, AR.open) ? 'aria-current="true"' : ''}><span title="${esc(a.path)}">${esc(a.path)}</span><small>${fmtNum(a.size)}B</small></button>`).join('')
    || `<div class="empty">${q ? 'Nothing matches.' : 'Files made by missions appear here.'}</div>`);
}
$('artSearch').oninput = drawArtifacts;
DO['art-open'] = el => openArtifact(AR.rows[+el.dataset.i]);
DO['art-full'] = () => { const on = $('artViewer').classList.toggle('full'); document.querySelector('[data-do="art-full"]')?.replaceChildren(on ? 'Exit full screen' : 'Full screen'); };
DO['art-size'] = el => { $('artViewBody').firstChild.className = 'preview-frame ' + el.dataset.size; el.parentElement.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', b === el)); };
DO['art-back'] = () => { AR.open = null; $('view-outputs').classList.remove('opened'); drawArtifacts(); };
DO['art-menu'] = el => {
  const a = AR.open, history = a.history || [];
  menu(el, [{label: 'Reload', run: () => openArtifact(a)}, {label: 'Open in Files', run: async () => { if (await switchWorkspace(a.workspace)) openFile(a.path); }}, {label: 'Show in folder', run: () => showInFolder(a.workspace, a.path)}, ...(history.length ? ['-', 'Changed by', ...history.slice(0, 8).map(h => ({label: h.goal.slice(0, 60), hint: ago(h.at), href: `mission/${h.run_id}/changes`}))] : [])]);
};
async function openArtifact(a) {
  AR.open = a;
  $('view-outputs').classList.add('opened');
  drawArtifacts();
  $('artViewMeta').textContent = `${a.project} / ${a.path}`;
  $('artViewActions').innerHTML = `${a.kind === 'html' ? `<span class="seg wide-only" role="group" aria-label="Preview size">${[['', 'Desktop'], ['tablet', 'Tablet'], ['mobile', 'Phone']].map(([v, t]) => `<button data-do="art-size" data-size="${v}" aria-pressed="${!v}">${t}</button>`).join('')}</span>` : ''}
    <button class="btn secondary sm wide-only" data-do="art-full">Full screen</button><a class="btn secondary sm" href="${rawOf(a)}&download=1" download>Download</a><button class="btn secondary icon sm" data-do="art-menu" data-menu="end" aria-haspopup="menu" aria-expanded="false" aria-label="More for this file">${icon('more')}</button>`;
  fillFile(a, $('artViewBody'), () => AR.open === a);
}
const rawOf = a => `/api/artifacts/raw?workspace=${encodeURIComponent(a.workspace)}&path=${encodeURIComponent(a.path)}&ticket=${a.ticket || ''}`;
/* A file of a project that is no output of a mission. What a browser cannot show safely is shown as text. */
const PLAIN = /\.(txt|log|md|markdown|csv|json|py|js|mjs|ts|jsx|tsx|css|html?|cmd|bat|ps1|sh|xml|svg|ya?ml|toml|ini|cfg|sql|java|c|h|cpp|cs|go|rs|rb|php|vue|svelte|lua|r|gitignore)$|(^|\/)[^./]+$/i;
const plainFile = (workspace, path) => ({workspace, path, name: base(path), project: base(workspace), kind: 'text', plain: true});
/* The folder opens in Windows with the file selected. Nothing is run: that stays the owner's own double-click. */
async function showInFolder(workspace, path = '') {
  const r = await act(() => post('/api/workspace/reveal', {workspace, ...(path ? {path} : {})}));
  if (r) toast(`Opened in Windows: ${r.folder || base(workspace)}`, 'ok');
}
DO.reveal = el => showInFolder(el.dataset.of || S.workspace, el.dataset.path);
/* Shows one output in a box, unless another one was chosen in the meantime. */
async function fillFile(a, body, still) {
  if (a.plain) {
    if (!PLAIN.test(a.path)) { body.innerHTML = empty('SWARM cannot show this kind of file', 'Open it in its folder with the program you use for it.', `<button class="btn secondary sm" data-do="reveal" data-of="${esc(a.workspace)}" data-path="${esc(a.path)}">${icon('projects')}Show in folder</button>`); return; }
    body.innerHTML = skeleton();
    const r = await api(`/api/workspace/file?workspace=${encodeURIComponent(a.workspace)}&path=${encodeURIComponent(a.path)}`).catch(e => ({error: e.message}));
    if (still()) body.innerHTML = r.error ? empty('This file could not be opened', esc(r.error)) : `<pre class="log tall" tabindex="0">${esc(r.content) || 'This file is empty.'}</pre>`;
    return;
  }
  const raw = rawOf(a);
  const page = `/preview/${a.ticket ? `~${a.ticket}/` : ''}${encodeURIComponent(a.workspace)}/${a.path.split('/').map(encodeURIComponent).join('/')}`;
  if (a.kind === 'html' || a.kind === 'pdf') { // a page made by a model runs without access to SWARM
    body.innerHTML = `<iframe class="preview-frame" title="${esc(a.name)}" ${a.kind === 'html' ? 'sandbox="allow-scripts allow-forms allow-modals"' : ''} src="${a.kind === 'html' ? page : raw}"></iframe>`;
    return;
  }
  if (a.kind === 'image') { body.innerHTML = `<div class="img-stage"><img src="${raw}&t=${Date.now()}" alt="${esc(a.name)}"></div>`; return; }
  body.innerHTML = skeleton();
  const res = await fetch(raw).catch(() => null);
  if (!still()) return;
  if (!res?.ok) { body.innerHTML = empty('This file could not be opened', 'It may have been moved or deleted since the list was made.'); return; }
  const text = await res.text();
  if (!still()) return;
  if (a.kind === 'markdown') body.innerHTML = renderMarkdown(text);
  else if (a.kind === 'csv') body.innerHTML = `<div class="table-wrap"><table>${csvRows(text).slice(0, 200).map((r, i) => `<tr>${r.map(c => (i ? `<td>${esc(c)}</td>` : `<th>${esc(c)}</th>`)).join('')}</tr>`).join('')}</table></div>`;
  else { let t = text; if (a.kind === 'json') try { t = JSON.stringify(JSON.parse(text), null, 2); } catch {} body.innerHTML = `<pre class="log tall" tabindex="0">${esc(t)}</pre>`; }
}
function renderMarkdown(md) {
  let s = esc(md);
  s = s.replace(/```[\s\S]*?```/g, m => `<pre><code>${m.replace(/^```[^\n]*\n?/, '').replace(/```$/, '')}</code></pre>`);
  s = s.replace(/^### (.+)$/gm, '<h3>$1</h3>').replace(/^## (.+)$/gm, '<h2>$1</h2>').replace(/^# (.+)$/gm, '<h1>$1</h1>');
  s = s.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/`([^`]+)`/g, '<code>$1</code>');
  s = s.replace(/^[-*] (.+)$/gm, '&bull; $1').replace(/<\/h([123])>\n+/g, '</h$1>');
  return `<div class="md-body">${s.replace(/\n/g, '<br>')}</div>`;
}
function csvRows(text) {
  const rows = [[]]; let cell = '', quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) { if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') quoted = false; else cell += c; }
    else if (c === '"') quoted = true;
    else if (c === ',') { rows.at(-1).push(cell); cell = ''; }
    else if (c === '\n') { rows.at(-1).push(cell.replace(/\r$/, '')); cell = ''; rows.push([]); }
    else cell += c;
  }
  if (cell || rows.at(-1).length) rows.at(-1).push(cell); else rows.pop();
  return rows;
}

/* ---------- Settings and help ---------- */
const pickLook = (kind, name, note, options) => `<div class="setting"><div><b>${name}</b><p>${note}</p></div><span class="seg" role="group" aria-label="${name}">${options.map(([v, t]) => `<button data-do="look" data-kind="${kind}" data-value="${v}" aria-pressed="${LOOK[kind] === v}">${t}</button>`).join('')}</span></div>`;
const flick = (kind, name, note, on, off, is) => `<label class="setting"><span><b>${name}</b><p>${note}</p></span><input class="switch" type="checkbox" role="switch" data-do="look" data-kind="${kind}" data-on="${on}" data-off="${off}" ${is ? 'checked' : ''}></label>`;
const jump = (name, note, to) => `<div class="setting"><div><b>${name}</b><p>${note}</p></div><a class="btn secondary sm" href="#${to}">Open</a></div>`;
/* What SWARM may do without asking, for every mission or for one. */
const MODE = {auto: 'On its own', ask: 'Ask me', off: 'Off'};
async function openAutonomy(el, of) {
  if (el.dataset.of !== of + 'autonomy') { el.dataset.of = of + 'autonomy'; paint(el, skeleton(10)); }
  try { drawAutonomy(el, of, await api('/api/autonomy' + (of ? '?mission=' + encodeURIComponent(of) : ''))); } catch (e) { failed(el, e, () => openAutonomy(el, of)); }
}
function drawAutonomy(el, of, d) {
  if (S.view !== 'settings' || S.arg[0] !== 'autonomy' || (S.arg[1] || '') !== of) return;
  const groups = [...new Set(d.features.filter(f => !f.locked).map(f => f.group))], run = S.runs.find(r => r.id === of);
  const row = f => `<div class="setting" data-k="${f.id}"><div><b>${esc(f.label)}</b><p>${esc(f.detail)}</p>${of && f.from_mission ? '<p>Chosen for this mission.</p>' : ''}</div>${f.locked ? `<span class="tag">${f.mode === 'ask' ? 'Always asks' : 'Never'}</span>` : `<span class="seg" role="group" aria-label="${esc(f.label)}">${f.modes.map(m => `<button data-do="autonomy" data-id="${f.id}" data-mode="${m}" data-of="${esc(of)}" aria-pressed="${f.mode === m}">${MODE[m]}</button>`).join('')}</span>`}</div>`;
  paint(el, `<div class="narrow-page">${of ? `<div class="callout"><div><strong>Only for one mission</strong><p>${esc(run?.goal || of)}</p></div><a class="btn secondary sm" href="#mission/${esc(of)}">Back to it</a></div>` : ''}${groups.map(g => `<section class="panel"><h2>${esc(g)}</h2>${d.features.filter(f => f.group === g && !f.locked).map(row).join('')}</section>`).join('')}
    <section class="panel"><h2>Always decided for you</h2>${d.features.filter(f => f.locked).map(row).join('')}</section></div>`);
}
DO.autonomy = async el => { const {id, mode, of} = el.dataset, r = await act(() => post('/api/autonomy', {modes: {[id]: mode}, ...(of ? {mission: of} : {})})); if (r) openAutonomy($('view-settings'), of); };
/* The local model that SWARM may start when it opens. Shown only when the engine can do it. */
const LAUNCH = {read: false, d: null};
const redraw = () => { if (S.view === 'settings' && !S.arg[0]) PAGES.settings.open(); };
const readLaunch = () => { LAUNCH.read = true; return api('/api/autonomy').then(d => { LAUNCH.d = d.launch || null; redraw(); }, e => { LAUNCH.read = false; note('The start settings could not be read: ' + e.message); }); };
function launchPart() {
  const l = LAUNCH.d;
  if (!l) return '';
  const [word, kind] = l.state ? RUNS[l.state] || AI_SAY[l.state] || [say(l.state), ''] : ['', ''];
  return `<section class="panel" data-k="launch"><div class="panel-head"><h2>When SWARM opens</h2>${l.on && word ? status(l.state, word, kind) : ''}</div>
      <label class="setting"><span><b>Start my local model</b><p>It runs on this PC, costs nothing and keeps small questions here. It needs free memory, and SWARM opens without it when there is too little.</p></span><input class="switch" type="checkbox" role="switch" data-do="launch-on" ${l.on ? 'checked' : ''} ${l.choices?.length ? '' : 'disabled'}></label>
      ${l.choices?.length ? `<label class="setting"><span><b>Which one</b></span><select class="field" data-do="launch-model">${l.choices.map(c => `<option value="${esc(c.id)}" ${c.id === l.model ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select></label>` : l.found?.length ? `<p class="muted">Found, but not turned on yet: ${esc(l.found.map(f => f.name).join(', '))}. <a href="#accounts">Decide in AI accounts</a></p>` : '<p class="muted">No local model was found on this PC.</p>'}${l.on && l.why ? `<p class="bad">${esc(l.why)}</p>` : ''}</section>`;
}
async function setLaunch(change, done) {
  const r = await act(() => post('/api/autonomy', {launch: {on: LAUNCH.d.on, model: LAUNCH.d.model, ...change}}), done);
  if (r?.launch) { LAUNCH.d = r.launch; redraw(); } else await readLaunch();
}
DO['launch-on'] = el => setLaunch({on: el.checked}, el.checked ? 'It starts with SWARM from now on' : 'It no longer starts by itself');
DO['launch-model'] = el => setLaunch({model: el.value}, 'Chosen');
/* A newer version: what it brings, and one button. Nothing is downloaded before that. */
const UP = {d: null, old: false, at: 0};
const UP_SAY = {checking: 'Looking for a new version', downloading: 'Downloading', testing: 'Checking the download', installing: 'Replacing the files', restarting: 'Starting again. SWARM opens in a new tab'};
async function readUpdate(now = false) {
  if (UP.old || !now && Date.now() - UP.at < 60000) return;
  UP.at = Date.now();
  try { UP.d = await api('/api/update'); } catch (e) { if (e.status === 404) UP.old = true; return; }
  redraw();
  drawUpdate();
  if (UP.d.state !== 'idle') setTimeout(() => readUpdate(true), 1000);
}
function updatePart() {
  const u = UP.d;
  if (!u) return '';
  const n = u.newer, busy = u.state !== 'idle';
  return `<section class="panel" data-k="update"><div class="panel-head"><h2>Updates</h2>${n ? '' : `<button class="btn secondary sm" data-do="update-check" ${busy ? 'disabled' : ''}>Check for updates</button>`}</div>
    <p>${u.version ? `This is SWARM ${esc(u.version)}.` : 'This copy does not say which version it is.'} ${busy ? '' : n ? `<b>SWARM ${esc(n.version)} is ready.</b>` : u.checked_at ? `It is the newest one. Checked ${esc(dayName(u.checked_at).replace(/^(Today|Yesterday)$/, d => d.toLowerCase()))} at ${time(u.checked_at).slice(0, 5)}.` : ''} <a href="${esc(u.page)}" target="_blank" rel="noopener noreferrer">All releases</a></p>
    ${busy ? `<div role="status">${busyLine(UP_SAY[u.state] || say(u.state))}</div>` : ''}${u.error && !busy ? `<p class="bad" role="alert">${esc(u.error)}</p>` : ''}
    ${n && !busy ? `<h3>${esc(n.title)}</h3><ul class="plain">${n.changes.map(c => `<li>${esc(c)}</li>`).join('')}</ul><p class="muted">Your accounts, chats and projects stay. SWARM closes for a moment and opens again.</p>
      ${u.can_install ? `<div class="row"><button class="btn" data-do="update-install">Update to ${esc(n.version)}</button><span class="muted">${sizeOf(n.size)}</span></div>` : `<p class="bad">${esc(u.why_not)}</p>`}` : ''}
    <label class="setting"><span><b>Look for updates once a day</b><p>SWARM asks its own website for the list of releases, and sends nothing about you. It never installs one by itself.</p></span><input class="switch" type="checkbox" role="switch" data-do="update-auto" ${u.auto ? 'checked' : ''}></label></section>`;
}
DO['update-check'] = async () => { if (UP.d) { UP.d.state = 'checking'; redraw(); } const r = await act(() => post('/api/update/check')); if (r) { UP.d = r; redraw(); drawUpdate(); } else readUpdate(true); };
DO['update-install'] = async () => { const r = await act(() => post('/api/update/install', {version: UP.d.newer.version})); if (r) { UP.d = r; redraw(); } readUpdate(true); };
DO['update-auto'] = async el => { const r = await act(() => post('/api/update/auto', {on: el.checked}), el.checked ? 'SWARM looks once a day' : 'SWARM no longer looks by itself'); if (r) UP.d = r; redraw(); };
/* The one hint outside Settings: a small line in the sidebar. */
const drawUpdate = () => paint($('updateHint'), UP.d?.newer ? `<a class="btn secondary sm" href="#settings">Update to ${esc(UP.d.newer.version)}</a>` : '');

/* A copy of projects, chats and missions, and a report to send to whoever helps. Neither holds a key, and nothing is sent. */
const BK = {d: null, report: null, busy: false, said: []}, ISSUES = 'https://github.com/larphackathon/SWARM/issues/new';
async function openBackup(el) {
  drawBackup(el);
  try { BK.d = await api('/api/backup'); } catch (e) { BK.d = {error: e.status === 404 ? 'This copy of SWARM cannot make backups yet.' : e.message}; }
  drawBackup(el);
}
function drawBackup(el = $('view-settings')) {
  if (S.view !== 'settings' || S.arg[0] !== 'backup') return;
  const d = BK.d;
  paint(el, `<div class="narrow-page"><section class="panel" data-k="backup"><div class="panel-head"><h2>Backup</h2>${d?.items ? `<button class="btn sm" data-do="backup-make" ${BK.busy ? 'disabled' : ''}>Make a backup</button>` : ''}</div>
      <p>One ZIP with your projects, chats, missions and memory. Your keys and accounts are not in it, so connect them again on another PC. Files you attached to messages and the Git history of projects are left out too.</p>${BK.busy ? `<div role="status">${busyLine('Working on it')}</div>` : ''}
      ${!d ? skeleton(3) : d.error ? `<p class="muted">${esc(d.error)}</p>` : `${d.items.length ? `<ul class="removed">${d.items.map(b => `<li data-k="${esc(b.id)}"><span>${esc(new Date(b.at).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'}))}</span><small>${[b.projects != null && plural(b.projects, 'project'), sizeOf(b.size), b.version && `SWARM ${esc(b.version)}`].filter(Boolean).join(', ')}</small><button class="btn secondary sm" data-do="backup-restore" data-id="${esc(b.id)}" ${BK.busy ? 'disabled' : ''}>Restore</button></li>`).join('')}</ul>` : '<p class="muted">No backup yet.</p>'}
      <p class="muted">To move to another PC, copy the ZIP from this folder to the same folder there, then press Restore.</p>${BK.said.length ? `<div class="callout"><div><strong>${BK.made ? 'Not in this backup' : 'Good to know'}</strong>${list(BK.said)}</div></div>` : ''}<div class="row"><button class="btn secondary sm" data-do="backup-folder">${icon('projects')}Open the folder</button></div>`}</section>
    <section class="panel" data-k="report"><h2>Report a problem</h2><p>A short text about this copy of SWARM and its last errors. It holds no keys, messages or files, and nothing is sent: read it, copy it, and paste it where you ask for help.</p>
      ${BK.report ? `<pre class="log" tabindex="0" aria-label="The report">${esc(BK.report)}</pre>` : ''}<div class="row">${BK.report ? '<button class="btn sm" data-do="report-copy">Copy</button>' : '<button class="btn secondary sm" data-do="report-show">Show the report</button>'}<a class="btn ghost sm" href="${ISSUES}" target="_blank" rel="noopener noreferrer">Write to the makers on GitHub</a></div><p class="fine">Everyone can read what you write on GitHub.</p></section></div>`);
}
async function backupJob(url, body, done) {
  BK.busy = true; drawBackup();
  const r = await act(() => post(url, body), done);
  BK.busy = false;
  BK.said = r?.left_out || r?.notes || []; BK.made = !!r?.left_out;
  if (S.arg[0] === 'backup') await openBackup($('view-settings'));
  return r;
}
DO['backup-make'] = () => backupJob('/api/backup', {}, 'The backup is ready');
DO['backup-restore'] = async el => { if (await ask({title: 'Restore this backup?', text: 'Its projects and chats are added to what you have. Nothing is replaced: a name that is taken gets a number.', action: 'Restore'}) && await backupJob('/api/backup/restore', {id: el.dataset.id}, 'Restored')) refreshProjects(); };
DO['backup-folder'] = () => act(() => post('/api/backup/reveal'));
DO['report-show'] = async () => { const r = await act(() => api('/api/report')); if (r?.text) { BK.report = r.text; drawBackup(); } };
DO['report-copy'] = () => navigator.clipboard.writeText(BK.report).then(() => toast('Copied', 'ok'), () => toast('The browser did not allow copying. Select the text instead.', 'err'));
PAGES.settings = {title: 'Settings', note: 'How SWARM looks and behaves on this PC.',
  tab: () => (S.arg[0] === 'autonomy' ? 'settings/autonomy' : ''), tabs: [['settings', 'General'], ['settings/autonomy', 'On its own'], ['settings/privacy', 'Privacy and safety'], ['settings/shortcuts', 'Shortcuts'], ['settings/backup', 'Backup and report']],
  open(part = '', of = '') {
    const el = $('view-settings');
    if (part === 'autonomy') return openAutonomy(el, of);
    if (part === 'backup') return openBackup(el);
    if (!part && !LAUNCH.read) readLaunch();
    if (!part) readUpdate();
    paint(el, `<div class="narrow-page">${part === 'privacy' ? `<section class="panel"><h2>What SWARM always does</h2><ul class="plain">
        <li>It listens only on this PC, and this page works only with the key from your unlock link.</li><li>By itself it uses free models and plans you already have. OpenRouter requests carry a price limit of zero.</li>
        <li>It starts a local model only when you press Start or allow it in Settings, and stops only what it started.</li><li>It spends money only on a pay-per-use account that you connect and pick, or that you allow it to use by itself.</li><li>A saved key is never shown again. Remove an account from its menu, and its key is deleted from this PC.</li><li>Models cannot change the rules for computer actions.</li><li>Once a day it asks SWARM's own website for the list of releases, without anything about you. You can turn that off in Settings.</li></ul></section>
      <section class="panel"><h2>What leaves this PC</h2><p>Your goal and the project files that a task needs go to the providers you connect, and to Claude when it leads. What an AI reads in an app you connect goes to the company of that AI too. Google may use free Gemini content to improve its products, so keep private material out of those missions.</p></section>
      ${jump('Rules for computer actions', 'Folders, apps and actions that may run without asking.', 'approvals/rules')}${jump('Accounts and keys', 'Test, replace or disconnect a provider account.', 'accounts')}${jump('Connected apps', 'What SWARM may do in GitHub and your other apps.', 'apps')}${jump('Log of computer actions', 'What was asked, allowed and refused.', 'approvals/log')}`
      : part === 'shortcuts' ? `<section class="panel"><dl class="keys">${KEYS.map(([name, keys]) => `<dt>${name}</dt><dd>${keys.split(' ').map(k => `<kbd>${k}</kbd>`).join(' ')}</dd>`).join('')}</dl></section>`
      : `${UP.d?.newer ? updatePart() : ''}<section class="panel"><h2>Appearance</h2>${pickLook('theme', 'Theme', 'Dark, light, or whichever Windows uses.', THEMES)}${pickLook('glow', 'Glow', 'The violet light behind the glass.', [['off', 'Off'], ['soft', 'Soft'], ['full', 'Full']])}${flick('density', 'Compact', 'Fits more rows on a small screen.', 'compact', 'comfortable', LOOK.density === 'compact')}${flick('motion', 'Reduce motion', still.matches ? 'Windows already asks for less motion.' : 'Turns off sliding, breathing and fading.', 'reduced', 'system', calm.matches)}</section>
      ${launchPart()}<section class="panel"><h2>Where the rest is</h2>${jump('Models for each specialist', 'Fix a model for a role, or let SWARM choose.', 'specialists')}${jump('Providers and models', 'Which providers are used, and preferred or excluded models.', 'models')}${jump('Apps', 'Connect GitHub, Notion and others.', 'apps')}${jump('Project folders', 'Create or change the active project.', 'projects')}</section>${UP.d?.newer ? '' : updatePart()}`}</div>`);
  }};
PAGES.help = {title: 'Help', note: 'How SWARM answers and builds, and what to know before you start.',
  open() {
    paint($('view-help'), `<div class="narrow-page prose"><h2>How it works</h2><ol class="steps">
      <li><b>You write in the chat.</b> One AI, the lead, answers you. It does small jobs by itself.</li><li><b>Bigger work becomes a mission.</b> The lead brings in a builder, and one specialist when needed. You see how far it is in the chat.</li>
      <li><b>You look at the result.</b> The finished page or file opens beside the chat.</li></ol>
    <h2>First steps</h2><ul><li>Connect a free account under <a href="#accounts">AI accounts</a>.</li><li>Create a project under <a href="#projects">Projects</a>.</li><li>Open <a href="#chat">Chat</a> and write what you want.</li></ul>
    <h2>If something is wrong</h2><p>Open <a href="#settings/backup">Backup and report</a> to copy a short report without your keys or messages, and to make a backup.</p>
    <h2>Good to know</h2><ul><li><a href="#overview">Overview</a> shows which AIs can work now, and what is wrong with the others.</li><li>Free models can be slow or busy. SWARM changes to another one by itself, and a mission can take from minutes to an hour.</li><li>Pause lets started work finish and begins nothing new. Stop ends the mission and keeps finished work, and you can continue it later.</li>
      <li>Undo file changes puts the project back as it was, and leaves files alone that you edited since.</li><li>Every technical step is under <b>Technical details</b> in a mission's chat, and in <a href="#activity">Activity</a>.</li></ul>
    <p><a href="#settings/privacy">Privacy and safety</a> and <a href="#settings/shortcuts">keyboard shortcuts</a> are in Settings.</p></div>`);
  }};
