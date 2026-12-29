const el = id => document.getElementById(id);
function cards(id, rows) {
  const root = el(id); root.replaceChildren();
  for (const [title, detail] of rows.length ? rows : [['No records', 'No local evidence available.']]) {
    const card = document.createElement('article');
    const heading = document.createElement('strong'); heading.textContent = title;
    const text = document.createElement('div'); text.textContent = detail;
    card.append(heading, text); root.append(card);
  }
}
const metric = (value, unit) => value == null ? 'Unavailable' : `${value}${unit}`;
let lastSnapshot;
let selectedTask;
let selectedHandoff;
const views = ['overview', 'tasks', 'providers', 'qwen', 'handoffs', 'resources', 'settings'];
const entityViews = ['overview', 'tasks', 'providers', 'qwen', 'handoffs'];
let currentRoute;
let snapshotRequest;
let initialDetailFocus = false;
const focusHistory = new Map();
const handoffCache = new Map();
const handoffRequests = new Map();
function parseRoute(hash) {
  const parts = (hash || '').replace(/^#/, '').split('/');
  if (!parts[0] && parts.length === 1) return {view:'overview', id:null, key:'overview'};
  if (parts.length > 2 || !views.includes(parts[0])) return null;
  let id = null;
  if (parts.length === 2) {
    try { id = decodeURIComponent(parts[1]); } catch (_) { return null; }
    if (!entityViews.includes(parts[0]) || !/^[A-Za-z0-9_-]{1,128}$/.test(id)) return null;
    if (parts[0] === 'handoffs' && !/^[1-9][0-9]{0,15}$/.test(id)) return null;
  }
  return {view:parts[0], id, key:parts[0] + (id ? '/' + id : '')};
}
function routeLink(card, view, id, label) {
  if (!card || id == null || !parseRoute('#' + view + '/' + encodeURIComponent(String(id)))) return;
  const link = document.createElement('a');
  link.id = 'link-' + view + '-' + id;
  link.href = '#' + view + '/' + encodeURIComponent(String(id));
  link.textContent = label;
  link.setAttribute('aria-label', label + ' ' + id);
  card.append(link);
}
function focusElement(id, preventScroll = false) {
  if (id) el(id)?.focus?.({preventScroll});
}
function navigate() {
  const hash = typeof window !== 'undefined' ? window.location.hash : '';
  const parsed = parseRoute(hash);
  const previous = currentRoute;
  if (previous && document.activeElement?.id) focusHistory.set(previous.key, document.activeElement.id);
  currentRoute = parsed || {view:'overview', id:null, key:'invalid'};
  if (currentRoute.id && !lastSnapshot) initialDetailFocus = true;
  showView(currentRoute.view);
  selectedTask = currentRoute.view === 'tasks' ? currentRoute.id : null;
  selectedHandoff = currentRoute.view === 'handoffs' ? currentRoute.id : null;
  el('route-notice').hidden = !!parsed;
  el('route-notice').textContent = parsed ? '' : 'This dashboard link is invalid.';
  const found = renderRoute();
  if (previous) {
    const target = focusHistory.get(currentRoute.key) ||
      (currentRoute.id && found ? detailHeading(currentRoute.view) : 'heading-' + currentRoute.view);
    focusElement(target);
  }
}
function detailHeading(view) {
  return ({overview:'routing-heading', tasks:'task-heading', providers:'provider-heading',
    qwen:'holdout-heading', handoffs:'handoff-heading'})[view];
}
function renderRoute() {
  if (!currentRoute) return;
  const {view, id} = currentRoute;
  const detailIds = {overview:'routing-detail', tasks:'task-detail', providers:'provider-detail',
    qwen:'holdout-detail', handoffs:'handoff-detail'};
  for (const name of Object.values(detailIds)) if (!id || name !== detailIds[view]) el(name).hidden = true;
  if (!id || !lastSnapshot) return;
  let found = false;
  if (view === 'tasks') {
    found = lastSnapshot.tasks.some(t => String(t.id) === id);
    if (found) renderTaskDetail();
  } else if (view === 'providers') {
    const p = lastSnapshot.providers.find(p => String(p.id) === id);
    found = !!p;
    if (p) {
      el('provider-detail').hidden = false;
      cards('provider-detail-content', [['Provider', p.id], ['Requested model', p.model || 'Unknown'],
        ['Observed models', (p.observed_models || []).join(', ') || 'Unknown'],
        ['Health', p.health?.state || 'Unknown'], ['Quota schedule', p.quota_schedule || 'Unknown'],
        ['Eligible roles', (p.eligible_roles || []).join(', ') || 'None recorded']]);
    }
  } else if (view === 'overview') {
    const r = lastSnapshot.specialist_routes.find(r => String(r.role) === id);
    found = !!r;
    if (r) {
      el('routing-detail').hidden = false;
      cards('routing-detail-content', [['Role', r.role], ['Eligible routes', (r.eligible || []).join(' → ') || 'None recorded']]);
    }
  } else if (view === 'qwen') {
    const h = lastSnapshot.qwen_qualification?.holdouts?.find(h => String(h.id) === id);
    found = !!h;
    if (h) {
      el('holdout-detail').hidden = false;
      cards('holdout-detail-content', [['Dataset', h.dataset_version || 'Unknown'],
        ['Status', h.status || 'Unknown'], ['Observed models', (h.observed_models || []).join(', ') || 'Unknown'],
        ['Score', h.summary?.complete ? h.summary.passed + '/' + h.summary.total : 'Incomplete'],
        ['Elapsed', metric(h.elapsed_ms,' ms')]]);
    }
  } else if (view === 'handoffs') {
    found = true;
    readHandoff(id).then(available => {
      if (currentRoute?.view !== 'handoffs' || currentRoute.id !== id || available) return;
      el('route-notice').hidden = false;
      el('route-notice').textContent = 'This handoff is unavailable in the current workspace view.';
      focusElement('route-notice');
    });
  }
  el('route-notice').hidden = found;
  el('route-notice').textContent = found ? '' : 'This item is unavailable in the current workspace view.';
  if (!found && detailIds[view]) el(detailIds[view]).hidden = true;
  if (initialDetailFocus) {
    initialDetailFocus = false;
    focusElement(found ? detailHeading(view) : 'heading-' + view);
  }
  return found;
}
function showView(name) {
  const active = views.includes(name) ? name : 'overview';
  for (const view of views) {
    el(`view-${view}`).hidden = view !== active;
    if (view === active) el(`nav-${view}`).setAttribute('aria-current', 'page');
    else el(`nav-${view}`).setAttribute('aria-current', 'false');
  }
}
function taskGroup(status) {
  if (status === 'running') return 'active';
  if (['awaiting_approval', 'approved'].includes(status)) return 'pending';
  if (['succeeded', 'reviewed'].includes(status)) return 'completed';
  if (['failed', 'interrupted', 'correction_requested'].includes(status)) return 'failed';
  return status;
}
function renderTasks() {
  if (!lastSnapshot) return;
  const filter = el('task-filter').value || 'all';
  const query = (el('task-search').value || '').trim().toLowerCase();
  const tasks = lastSnapshot.tasks.filter(t => (filter === 'all' || taskGroup(t.status) === filter)
    && `${t.objective || ''} ${t.id || ''}`.toLowerCase().includes(query));
  cards('tasks', tasks.map(t => {
    const p = t.action_progress;
    const progress = p ? `${p.confirmed_prefix}/${p.planned} actions recorded as complete · ${p.binding || 'legacy evidence'}${p.reconciliation_reason ? ` · ${p.reconciliation_reason}` : ''}` : 'Progress unavailable';
    const deps = (t.dependencies || []).join(', ') || 'none';
    const recovery = t.recovery ? ` · outcome ${t.recovery.outcome} · ${t.recovery.next_step}` : '';
    return [t.objective, `${t.status} · ${t.owner} · ${t.id} · ${progress} · dependencies ${deps}${recovery} · next ${t.next_action || 'unknown'}`];
  }));
  [...el('tasks').children].forEach((card, i) => {
    if (!tasks[i]) return;
    routeLink(card, 'tasks', tasks[i].id, 'View task evidence');
  });
  renderTaskDetail();
}
function renderTaskDetail() {
  const task = lastSnapshot?.tasks.find(t => t.id === selectedTask);
  el('task-detail').hidden = !task;
  if (!task) return;
  const evidence = (task.evidence || []).map((e, i) => [`Action ${i + 1} · ${e.type || 'unknown'}`,
    [e.path, e.argv?.join(' '), e.exit_code == null ? null : `Exit ${e.exit_code}`, e.after_sha256 || e.sha256].filter(Boolean).join(' · ') || 'No additional evidence']);
  cards('task-detail-content', [['Task', `${task.id} · version ${task.record_version ?? 'unknown'} · ${task.owner}`],
    ['Dependencies', (task.dependencies || []).join(', ') || 'None'],
    ['Outstanding', (task.outstanding || []).join(', ') || 'None recorded'],
    ['Review', task.review?.decision || 'Not recorded'], ...evidence]);
}
function renderOverview(s) {
  const tasks = s.tasks || [], providers = s.providers || [];
  const count = group => tasks.filter(t => taskGroup(t.status) === group).length;
  const warnings = providers.filter(p => p.health?.state === 'degraded').length;
  cards('overview-cards', [['Active tasks', count('active')], ['Pending tasks', count('pending')],
    ['Completed tasks', count('completed')], ['Failed or interrupted', count('failed')],
    ['Local Qwen', s.resources?.qwen || 'Unavailable'], ['Lead model', s.lead_model || 'Unavailable'],
    ['Provider warnings', warnings ? `${warnings} degraded` : 'No degraded observations recorded']]);
}
let lightTheme = false;
function toggleTheme() {
  lightTheme = !lightTheme;
  document.body.classList.toggle('light');
  try { if (typeof localStorage !== 'undefined') localStorage.setItem('swarm-theme', lightTheme ? 'light' : 'dark'); } catch (_) {}
}
try {
  if (typeof localStorage !== 'undefined' && localStorage.getItem('swarm-theme') === 'light') {
    lightTheme = true; document.body.classList.toggle('light');
  }
} catch (_) {}
function renderHandoffs(rows) {
  cards('handoffs', rows.map(h => [`Revision ${h.revision}`, `${h.task_id} · ${h.at}`]));
  [...el('handoffs').children].forEach((card, i) => {
    if (!rows[i]) return;
    routeLink(card, 'handoffs', rows[i].id, 'Read handoff');
  });
}
async function readHandoff(id) {
  selectedHandoff = id;
  el('handoff-detail').hidden = false;
  if (handoffCache.has(id)) {
    el('handoff-body').textContent = handoffCache.get(id);
    return true;
  }
  el('handoff-body').textContent = 'Loading recorded handoff…';
  try {
    if (!handoffRequests.has(id)) {
      const request = (async () => {
        const response = await fetch(`/api/handoffs/${encodeURIComponent(id)}`, {cache:'no-store'});
        if (!response.ok) throw new Error('Handoff unavailable');
        const detail = await response.json();
        if (typeof detail.body !== 'string') throw new Error('Invalid handoff');
        handoffCache.set(id, detail.body);
        return detail.body;
      })().finally(() => handoffRequests.delete(id));
      handoffRequests.set(id, request);
    }
    const body = await handoffRequests.get(id);
    if (selectedHandoff === id) el('handoff-body').textContent = body;
    return true;
  } catch (_) {
    if (selectedHandoff === id) el('handoff-body').textContent = 'Unable to load this handoff.';
    return false;
  }
}
function renderHistory() {
  if (!lastSnapshot) return;
  const rows = lastSnapshot.history[el('period').value].slice(-24).reverse();
  cards('history', rows.map(r => [`${r.period} · ${r.provider}`, `${r.requests} requests · ${r.errors} errors · estimated cost ${metric(r.estimated_cost_usd,' USD')}`]));
  const max = Math.max(1, ...rows.map(r => r.requests));
  [...el('history').children].forEach((card, i) => {
    if (!rows[i]) return;
    const bar = document.createElement('progress'); bar.max = max; bar.value = rows[i].requests;
    bar.setAttribute('aria-label', 'Request count relative to the largest displayed period');
    card.append(bar);
  });
}
async function refresh() {
  if (snapshotRequest) return snapshotRequest;
  snapshotRequest = refreshSnapshot().finally(() => { snapshotRequest = null; });
  return snapshotRequest;
}
async function refreshSnapshot() {
  let s;
  try {
    const response = await fetch('/api/snapshot', {cache:'no-store'});
    if (!response.ok) throw new Error('Local data unavailable');
    s = await response.json();
  } catch (_) {
    el('status').textContent = 'Refresh failed. Displayed data may be stale.';
    return;
  }
  if (!s || s.schema_version !== 1) {
    el('status').textContent = 'Unsupported snapshot version. Displayed data may be stale.';
    return;
  }
  const focusedId = document.activeElement?.id;
  const list = value => Array.isArray(value) ? value : [];
  s = {...s, tasks: list(s.tasks), providers: list(s.providers), accounts: list(s.accounts),
    handoffs: list(s.handoffs), specialist_routes: list(s.specialist_routes),
    resources: s.resources || {}, history: {...s.history, daily: list(s.history?.daily),
      weekly: list(s.history?.weekly), monthly: list(s.history?.monthly)}};
  lastSnapshot = s;
  const errors = [];
  const panel = (name, render) => {
    try { render(); } catch (_) { errors.push(name); }
  };
  panel('history', renderHistory);
  panel('overview', () => {
    renderOverview(s);
  });
  panel('settings', () => {
    cards('settings-info', [['Console refresh', 'Every 60 seconds'],
      ['Provider configuration', 'Managed in the existing workspace configuration'],
      ['Routing', 'Eligibility is calculated from recorded qualification evidence'],
      ['Handoffs', 'Context budgets are selected by the existing CLI workflow'],
      ['Retention', 'No retention policy reported by this API'],
      ['Remote access', 'Configuration unavailable in this local console']]);
  });
  panel('resources', () => {
    const r = s.resources;
    cards('resources', [['CPU',metric(r.cpu_percent,'%')],['Memory',metric(r.ram_percent,'%')],
      ['GPU',metric(r.gpu_percent,'%')],['VRAM',metric(r.vram_used_mb,' MB')],['Qwen',r.qwen]]);
  });
  panel('providers', () => {
    cards('providers', s.providers.map(p => [p.id, `Requested ${p.model || 'unknown'} · observed models ${(p.observed_models || []).join(', ') || 'unknown'} · authentication ${p.authentication || 'unknown'} · ${p.verified ? 'stored verification' : 'unverified'} · local health ${p.health?.state || 'unknown'} · runtime ${p.runtime_status?.health || 'not applicable'} · model identity ${p.runtime_status?.identity_verified === true ? 'verified' : 'unverified'} · qualification ${p.runtime_status?.qualification || 'see specialist evidence'} · last request ${p.health?.last_request_at || 'unknown'} · latency ${metric(p.health?.average_latency_ms,' ms')} · ${metric(p.recorded_requests,'')} recorded requests · recent success ${metric(p.success_percent,'%')} · eligible roles ${(p.eligible_roles || []).join(', ') || 'none recorded'} · scheduling quota ${p.quota_schedule || 'unknown'} · ${Object.values(p.quota || {}).map(w=>`${w.window}: ${w.state} (${w.source}, ${w.confidence}), observed ${w.observed_at}, reset ${w.reset_at || 'unknown'}`).join('; ') || 'no quota evidence'}`]));
    [...el('providers').children].forEach((card, i) => routeLink(card, 'providers', s.providers[i]?.id, 'Provider details'));
  });
  panel('Qwen', () => {
    const q = s.qwen_qualification;
    if (q) {
      cards('qwen-qualification', [['Runtime', `${s.resources.qwen || 'unknown'} · configured ${q.configured_model} · observed ${(s.resources.qwen_models || []).join(', ') || 'unknown'} · Python routing ${q.python_eligible ? 'eligible' : 'ineligible'}`],
        ...(q.history || []).map(h => [`Benchmark ${h.at}`, `${h.response_model || 'unknown model'} · ${h.prompt_profile || 'unknown profile'} · ${h.score ? `${h.score.passed}/${h.score.total}` : 'score unknown'} · ${metric(h.elapsed_ms,' ms')} · fingerprint ${h.benchmark_sha256?.slice(0, 12) || 'unknown'} · ${h.benchmark_passed ? 'passed' : h.blocker || 'not qualified'}`]),
        ...(q.development_history || []).map(h => [`Practice ${h.prompt_profile || 'unknown'} · ${h.at}`, `${h.score ? `${h.score.passed}/${h.score.total}` : 'score unknown'} · ${metric(h.elapsed_ms,' ms')} · development only`]),
        ...(q.holdouts || []).map(h => [`Holdout ${h.dataset_version || ''} · ${h.at}`, `${(h.observed_models || []).join(', ') || 'Unknown model'} · ${h.status === 'blocked' ? 'Blocked before completion' : h.summary ? `${h.summary.passed}/${h.summary.total}` : 'score unknown'} · ${metric(h.elapsed_ms,' ms')} · evaluation only`])]);
      const offset = 1 + (q.history || []).length + (q.development_history || []).length;
      (q.holdouts || []).forEach((h, i) => routeLink(el('qwen-qualification').children[offset + i], 'qwen', h.id, 'Holdout details'));
    } else cards('qwen-qualification', []);
  });
  panel('accounts', () => cards('accounts', s.accounts.map(a => [a.alias, `${a.provider} · adapter ${a.adapter_configured ? 'configured' : 'unconfigured'} · availability ${a.available ?? 'unknown'}`])));
  panel('tasks', renderTasks);
  panel('routing', () => {
    cards('routing', s.specialist_routes.map(r => [r.role, (r.eligible || []).join(' → ') || 'No qualified route']));
    [...el('routing').children].forEach((card, i) => routeLink(card, 'overview', s.specialist_routes[i]?.role, 'Routing details'));
  });
  panel('handoffs', () => renderHandoffs(s.handoffs));
  panel('navigation', renderRoute);
  el('status').textContent = `Read-only · Updated ${s.updated_at || 'unknown'}${errors.length ? ` · Panels unavailable: ${errors.join(', ')}` : ''}`;
  if (focusedId && document.activeElement?.id !== focusedId) focusElement(focusedId, true);
}
el('theme').addEventListener('click', toggleTheme);
el('skip-content').addEventListener('click', event => { event.preventDefault(); focusElement('main-content'); });
el('settings-theme').addEventListener('click', toggleTheme);
el('period').addEventListener('change', renderHistory);
el('task-filter').addEventListener('change', renderTasks);
el('task-search').addEventListener('input', renderTasks);
navigate();
if (typeof window !== 'undefined') window.addEventListener('hashchange', navigate);
refresh(); setInterval(refresh, 60000);
