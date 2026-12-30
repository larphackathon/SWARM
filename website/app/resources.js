/* Resources: which accounts and models can work, who uses them, what is resting, and every switch between models.
   Everything here comes from the accounts, the use counts and the mission records. What nobody reports is said to be unknown. */
const RS = {accounts: null, usage: null, claude: null, pcs: null, hand: null, q: '', kind: ''};
const RES_TABS = [['accounts', 'Accounts'], ['resources', 'Use now'], ['resources/pc', 'This PC'], ['resources/switches', 'Switches']];
const WHY = {rate_limited: 'Reached its limit', 'answer rejected': 'Answer did not pass', network: 'Could not be reached', auth_failed: 'Key was refused', auth_missing: 'No key', timeout: 'Took too long', empty_response: 'Sent no answer', reasoning_only: 'Sent no answer', paid_blocked: 'Would cost money', not_allowed: 'Not used for this kind of work', model_unavailable: 'Is not available now', malformed_json: 'Answer could not be read'};
const why = r => esc(WHY[r] || say(r || 'Not recorded'));
const nameOf = key => String(key || '').split(':').slice(1).join(':') || key;
const modelTag = key => (key ? `<span class="mono">${esc(nameOf(key))}</span><small>${esc(brandOf(key.split(':')[0]))}</small>` : '');
const restLeft = r => (r.cooldown_until ? Math.max(0, Math.floor((Date.parse(r.cooldown_until) - Date.now()) / 1000)) : r.cooldown_s || 0);
/* The account is certain only when a provider has a single one turned on. */
const accountsOf = p => (RS.accounts || []).filter(a => a.provider === p && a.enabled && a.source !== 'local');
/* What a provider reports about one limit. Without a report there is no number. */
const amount = (n, unit) => (unit === 'percent' ? `${Math.round(n)}%` : `${fmtNum(n)}${unit ? ` ${esc(unit)}` : ''}`);
const limitLine = l => `<span class="limit"><b>${esc(l.name)}</b>${usedOf(l) != null ? bar(usedOf(l), `${l.name}, used`) : ''}<span>${guessed(l) ? 'About ' : ''}${l.remaining != null ? `${amount(l.remaining, l.unit)} left${l.limit != null && l.unit !== 'percent' ? ` of ${fmtNum(l.limit)}` : ''}` : l.used != null ? `${amount(l.used, l.unit)} used` : l.limit != null ? `at most ${amount(l.limit, l.unit)}` : 'not reported'}${l.resets_at && Date.parse(l.resets_at) > Date.now() ? `, renews in ${fmtDuration((Date.parse(l.resets_at) - Date.now()) / 1000)}` : ''}${l.source === 'counted' ? ' <small>Counted by SWARM</small>' : guessed(l) ? ' <small>Estimate</small>' : ''}</span></span>`;
const creditLine = c => (c && (c.remaining ?? c.used) != null ? `<span class="limit"><b>Credit</b> ${c.remaining != null ? `${c.remaining} ${esc(c.currency || '')} left` : `${c.used} ${esc(c.currency || '')} used`}</span>` : '');
const allowance = a => [...(a.limits || []).map(limitLine), creditLine(a.credit)].filter(Boolean).join('') || '<span class="muted">Not reported</span>';
const switchesOf = d => (d?.switches || []).map((s, i) => ({...s, n: i, run: d.id, goal: d.goal, who: d.agents?.[s.agent]}));
const allSwitches = () => S.runs.flatMap(r => switchesOf(known(r))).sort((a, b) => (b.at || '').localeCompare(a.at || ''));

PAGES.resources = {title: 'AI accounts', note: 'Who can work, how much is used, and every switch from one to another.',
  tabs: RES_TABS, actions: '<button class="btn secondary" data-do="add-account">Connect an account</button>',
  open() { this.draw(); this.read(); }, tick() { this.draw(); this.read(); },
  async read() {
    if (RS.reading) return;
    RS.reading = true;
    try {
      if (S.arg[0] === 'pc') [RS.pcs] = await Promise.all([api('/api/runtime'), readLocal()]);
      else if (S.arg[0] === 'switches') await readHandoffs();
      else {
        const [a, u, c] = await Promise.all([api('/api/accounts'), api('/api/usage'), api('/api/claude'), learn(S.runs, () => this.draw())]);
        RS.accounts = AC.list = a.accounts || []; RS.usage = u; RS.claude = c;
      }
      RS.error = null;
    } catch (e) { RS.error = e; }
    RS.reading = false;
    this.draw();
  },
  draw() {
    if (S.view !== 'resources') return;
    const el = $('view-resources');
    const part = {pc: [RS.pcs, pcPart], switches: [RS.hand, switchPart]}[S.arg[0]] || [S.state && RS.accounts && RS.usage && RS.claude, capacityPart];
    if (el.dataset.part !== (S.arg[0] || '')) { el.dataset.part = S.arg[0] || ''; el._html = null; el.textContent = ''; }
    if (!part[0]) return RS.error ? failed(el, RS.error, () => this.read()) : paint(el, skeleton(8));
    paint(el, part[1]());
  }};

const switchFeed = rows => `<ol class="feed">${rows.map(s => `<li class="handoff" data-k="${esc(s.run)}-${s.n}"><time datetime="${esc(s.at)}">${time(s.at)}</time><div><b>${esc(roleOf(s.who?.role))}</b> ${s.to ? `moved to <span class="mono">${esc(nameOf(s.to))}</span>` : `left <span class="mono">${esc(nameOf(s.from))}</span>`}<small>${why(s.reason)}</small></div></li>`).join('')}</ol>`;
function capacityPart() {
  const names = [...new Set([...RS.accounts.filter(a => a.source !== 'local').map(a => a.provider), ...S.models.filter(m => m.provider !== 'ollama').map(m => m.provider)])];
  if (!names.length) return empty('No accounts yet', 'Connect a free account, so SWARM has models to work with.', '<button class="btn" data-do="add-account">Connect an account</button>');
  const team = workers(S.live), rows = RS.usage.models || [], sum = (p, k) => rows.filter(r => r.provider === p).reduce((n, r) => n + (r[k] || 0), 0);
  const resting = rows.filter(r => restLeft(r) > 0).sort((a, b) => restLeft(a) - restLeft(b));
  const line = p => {
    const mine = accountsOf(p), ready = S.models.filter(m => m.provider === p && canWork(m)).length, off = S.providers[p] === false, busy = team.filter(w => String(w.model || '').startsWith(p + ':')).length;
    const back = resting.find(r => r.provider === p), bad = mine.find(a => a.last_error && a.status !== 'connected'), calls = sum(p, 'calls');
    const [word, kind] = off || !mine.length ? ['Not connected', ''] : busy ? [`${plural(busy, 'agent')} working`, 'run'] : ready ? ['Ready', 'ok'] : back ? [`Resting ${fmtDuration(restLeft(back))}`, 'warn'] : bad ? ['Needs attention', 'err'] : ['No free model found', 'warn'];
    return `<tr data-k="${esc(p)}"><td class="wrap main"><b>${esc(brandOf(p))}</b><small>${mine.map(a => esc(a.name)).join(', ') || 'No account'}</small></td><td class="wrap" data-l="State">${status(kind || 'off', word, kind)}${bad ? `<small class="bad">${esc(bad.last_error)}</small>` : ''}</td>
      <td class="num" data-l="Models ready">${ready}</td><td class="num" data-l="Resting">${resting.filter(r => r.provider === p).length || ''}</td><td class="num" data-l="Answered">${calls ? `${sum(p, 'call_ok')} of ${calls}` : '<span class="muted">None yet</span>'}</td><td class="num" data-l="Tokens used">${fmtNum(sum(p, 'total_tokens'))}</td>
      <td class="wrap" data-l="Allowance left">${mine.length === 1 ? allowance(mine[0]) : mine.map(a => `<small>${esc(a.name)}</small>${allowance(a)}`).join('') || '<span class="muted">Not reported</span>'}</td></tr>`;
  };
  return `<section class="panel"><h2>Capacity</h2><div class="table-wrap"><table class="records"><thead><tr><th>Provider</th><th>State</th><th>Models ready</th><th>Resting</th><th>Requests answered</th><th>Tokens used</th><th>Allowance left</th></tr></thead><tbody>${names.map(line).join('')}</tbody></table></div>
      <p class="fine">Requests and tokens are what SWARM counted on this PC. What is left comes from the provider. SWARM never guesses it.</p></section>
    <div class="split-page"><div>
      <section class="panel"><h2>At work</h2>${team.length ? `<div class="table-wrap"><table class="records"><thead><tr><th>Specialist</th><th>Model</th><th>Account</th><th>For</th></tr></thead><tbody>${team.map(w => {
        const key = w.model || '', mine = RS.accounts.filter(a => a.provider === key.split(':')[0] && a.enabled), id = w.account_id || w.calls?.at(-1)?.account_id, name = RS.accounts.find(a => a.id === id)?.name || (mine.length === 1 ? mine[0].name : '');
        return `<tr data-k="${esc(w.id)}"><td class="wrap main"><b>${esc(roleOf(w.role))}</b><small>${esc(jobOf(w))}</small></td><td class="wrap" data-l="Model">${modelTag(key) || '<span class="muted">Choosing a model</span>'}</td><td class="wrap" data-l="Account">${esc(name) || '<span class="muted">Not known yet</span>'}</td><td class="num" data-l="For">${w.started_at ? fmtDuration(secs(w.started_at)) : ''}</td></tr>`; }).join('')}</tbody></table></div>
        <p class="meta"><a class="link" href="#mission/${esc(S.active.id || 'current')}/work">Open the mission</a></p>` : '<p class="muted">No agent is working.</p>'}</section>
      <section class="panel"><h2>Resting</h2>${resting.length ? `<div class="table-wrap"><table class="records"><thead><tr><th>Model</th><th>Why</th><th>Back in</th></tr></thead><tbody>${resting.map(r => `<tr data-k="${esc(r.key)}"><td class="wrap main">${modelTag(r.key)}</td><td class="wrap" data-l="Why">${why(r.cooldown_reason)}</td><td class="num" data-l="Back in">${fmtDuration(restLeft(r))}</td></tr>`).join('')}</tbody></table></div>` : '<p class="muted">No model is resting. SWARM rests a model when its provider reports a limit or a fault.</p>'}</section>
    </div><div>
      ${claudePanel(RS.claude)}
    </div></div>`;
}

/* ---------- Claude as the lead ---------- */
const CLAUDE = {ready: ['Ready to lead', 'ok'], resting: ['Resting', 'warn'], off: ['Turned off', ''], signed_out: ['Not signed in', 'warn'], not_installed: ['Not installed', ''], blocked: ['Not used', 'warn']};
function claudePanel(c) {
  const [word, kind] = CLAUDE[c.status] || [say(c.status), ''], rest = c.resting_until ? restLeft({cooldown_until: c.resting_until}) : 0;
  return `<section class="panel"><div class="panel-head"><h2>Claude as the lead</h2>${status(c.status, rest ? `${word}, ${fmtDuration(rest)}` : word, kind)}</div>
      ${c.why && c.status !== 'off' ? `<p>${esc(c.why)}</p>` : ''}
      <label class="setting"><span><b>Lead with Claude</b><p>Claude Opus leads, then Claude Sonnet. This uses your own Claude plan, at most ${c.per_mission} requests in a mission.</p></span><input class="switch" type="checkbox" role="switch" data-do="claude-lead" ${c.enabled ? 'checked' : ''}></label>
      ${c.plan ? `<div class="kv"><span>Plan</span><span>${esc(c.plan)}</span></div>` : ''}${c.limits.length ? `<div class="limits">${c.limits.map(limitLine).join('')}</div>` : c.signed_in ? '<p class="fine">Claude reports its limits when it answers. It has not reported any yet.</p>' : ''}
      <div class="row"><button class="btn secondary sm" data-do="claude-check">Check again</button>${c.last_checked ? `<span class="muted">Checked ${ago(c.last_checked)}</span>` : ''}</div>
      <p class="fine">SWARM starts your own Claude Code and never reads its sign-in. When Claude cannot lead, another AI does. Overview shows which one, and why.</p></section>`;
}
DO['claude-lead'] = async el => { if (!await act(() => post('/api/autonomy', {modes: {claude_lead: el.checked ? 'auto' : 'off'}}), el.checked ? 'Claude leads when it is available' : 'Claude no longer leads')) el.checked = !el.checked; PAGES.resources.read(); };
DO['claude-check'] = async () => { const c = await act(() => post('/api/claude/check')); if (c) { RS.claude = c; PAGES.resources.draw(); } };

/* ---------- Models on this PC ---------- */
const gib = n => (n == null ? 'Unknown' : `${(n / 1073741824).toFixed(1)} GiB`);
const RUNS = {ready: ['Running', 'ok'], busy: ['Working', 'run'], starting: ['Starting', 'run'], stopped: ['Not running', ''], failed: ['Did not start', 'err'], not_installed: ['Not on this PC', '']};
function pcPart() {
  const p = RS.pcs, r = p.resources, gate = (name, free, total, need) => `<div><dt>${name}</dt><dd>${gib(free)}</dd><dd>${free == null ? 'Could not be measured' : `free of ${gib(total)}`}. ${free != null && free < need ? 'Too little to start a model.' : `A model needs ${gib(need)}.`}</dd></div>`;
  return `${localPanel(m => m.added_by !== 'swarm')}<dl class="metrics">${gate('Memory', r.ram_free, r.ram_total, p.minimum.ram)}${gate('Graphics memory', r.vram_free, r.vram_total, p.minimum.vram)}</dl>
    <div class="table-wrap"><table class="records"><thead><tr><th>Model</th><th>State</th><th>Started by</th><th>Last check</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${p.runtimes.map(x => {
      const [word, kind] = RUNS[x.state] || [say(x.state), ''], up = ['ready', 'busy'].includes(x.state), own = x.id !== 'ollama', c = x.last_check, id = `data-id="${esc(x.id)}"`;
      return `<tr data-k="${esc(x.id)}"><td class="wrap main"><b>${esc(x.name)}</b><small>${esc(x.use)}</small>${x.id === 'ollama' && x.models.length ? `<small class="mono">${x.models.slice(0, 6).map(esc).join(', ')}${x.models.length > 6 ? ` and ${x.models.length - 6} more` : ''}</small>` : ''}</td>
        <td class="wrap" data-l="State">${status(x.state, word, kind)}${x.error ? `<small class="bad">${esc(x.error)}</small>` : ''}${!up && x.state !== 'starting' && x.why_not ? `<small>${esc(x.why_not)}</small>` : ''}</td>
        <td data-l="Started by">${x.started_by === 'swarm' ? 'SWARM' : x.started_by === 'you' ? 'You' : '<span class="muted">Nobody</span>'}</td>
        <td class="wrap" data-l="Last check">${c ? `${c.ok ? 'Answered' : 'No answer'} in ${c.seconds}s<small>${c.ok ? ago(c.at) : esc(c.error || '')}</small>` : '<span class="muted">Not yet</span>'}</td>
        <td class="cell-actions">${own && !up && x.state !== 'starting' && x.state !== 'not_installed' ? `<button class="btn sm" data-do="pc-start" ${id} ${x.can_start ? '' : 'disabled'}>Start</button>` : ''}${own && up ? `<button class="btn secondary sm" data-do="pc-check" ${id}>Test</button>` : ''}${x.can_stop ? `<button class="btn ghost sm" data-do="pc-restart" ${id}>Restart</button><button class="btn danger sm" data-do="pc-stop" ${id}>Stop</button>` : ''}</td></tr>`; }).join('')}</tbody></table></div>
    <p class="fine">${p.launch?.on ? 'SWARM starts one by itself when it opens. ' : ''}SWARM uses a local model while it runs, and stops only one that it started. Choose what starts by itself in <a href="#settings">Settings</a>.</p>`;
}
const pcStep = (step, done) => async el => { const r = await act(() => post(`/api/runtime/${step}`, {id: el.dataset.id})); if (r) toast(step === 'check' ? (r.ok ? `It answered in ${r.seconds}s` : `It did not answer. ${r.error || ''}`) : done, step === 'check' && !r.ok ? 'err' : 'ok'); PAGES.resources.read(); };
DO['pc-start'] = pcStep('start', 'Starting. It is ready after its first answer.');
DO['pc-stop'] = pcStep('stop', 'Stopped');
DO['pc-restart'] = pcStep('restart', 'Restarting');
DO['pc-check'] = pcStep('check');

/* ---------- Handoffs ----------
   Read in parts, because there can be thousands. */
const KINDS = {account: 'Another account', model: 'Another model', provider: 'Another provider', location: 'This PC or the cloud', specialist: 'Another specialist'};
const PART = 50;
async function readHandoffs(more = false) {
  const q = RS.q, kind = RS.kind, had = more ? RS.hand.items : [], limit = more ? PART : Math.min(200, Math.max(PART, RS.hand?.items.length || 0));
  if (!more && RS.hand?.items.length > 200) return; // the live refresh would drop what was loaded
  const r = await api('/api/handoffs?' + new URLSearchParams({q, kind, offset: had.length, limit}));
  if (q !== RS.q || kind !== RS.kind) return;
  const seen = new Set(had.map(h => h.id + h.mission_id));
  RS.hand = {total: r.total, items: [...had, ...r.items.filter(h => !seen.has(h.id + h.mission_id))]};
}
const carried = c => (c ? [c.criteria && plural(c.criteria, 'requirement'), c.files && plural(c.files, 'file'), c.attempts && plural(c.attempts, 'earlier attempt'), c.remaining && plural(c.remaining, 'open task')].filter(Boolean).join(', ') : '');
function switchPart() {
  const h = RS.hand, any = RS.q || RS.kind;
  if (!h.total && !any) return empty('No changes yet', 'When a model reaches its limit or gives a poor answer, another one continues the task. Each change appears here with its reason.');
  return `<div class="filters"><input class="field" id="switchSearch" data-type="switch-search" placeholder="Search models, missions and reasons" aria-label="Search changes of model"><select class="field" data-do="switch-kind" aria-label="Kind of change"><option value="">Every kind</option>${Object.entries(KINDS).map(([k, t]) => `<option value="${k}" ${RS.kind === k ? 'selected' : ''}>${t}</option>`).join('')}</select><span class="muted" role="status">${plural(h.total, 'change')}</span></div>
    ${h.items.length ? `<div class="table-wrap"><table class="records"><thead><tr><th>Task</th><th>What happened</th><th>Kind</th><th>Went along</th><th>When</th></tr></thead><tbody>${h.items.map(s => `<tr class="handoff" data-k="${esc(s.mission_id)}-${esc(s.id)}"><td class="wrap main"><b>${esc(roleOf(s.role))}</b><small><a href="#mission/${esc(s.mission_id)}/work" title="${esc(s.goal)}">${esc(cut(s.goal))}</a></small></td>
      <td class="wrap" data-l="What happened">${esc(s.detail)}</td><td data-l="Kind">${esc(KINDS[s.kind] || say(s.kind))}</td><td class="wrap" data-l="Went along">${carried(s.carried) || '<span class="muted">Not recorded</span>'}</td><td class="num" data-l="When" title="${esc(new Date(s.at).toLocaleString())}">${ago(s.at)}</td></tr>`).join('')}</tbody></table></div>${h.items.length < h.total ? `<button class="btn secondary sm" data-do="switch-more">Show ${Math.min(PART, h.total - h.items.length)} more</button>` : ''}` : empty('Nothing matches', 'Try another word or kind.')}`;
}
let typing;
const findHandoffs = () => { RS.hand.items = []; act(() => readHandoffs()).then(() => PAGES.resources.draw()); };
DO['switch-search'] = el => { RS.q = el.value; clearTimeout(typing); typing = setTimeout(findHandoffs, 200); };
DO['switch-kind'] = el => { RS.kind = el.value; findHandoffs(); };
DO['switch-more'] = async () => { await act(() => readHandoffs(true)); PAGES.resources.draw(); };
