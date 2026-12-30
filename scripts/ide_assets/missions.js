/* SWARM missions: starting one, the overview, the list, one mission with its parts, and the activity log.
   Everything comes from recorded state. Nothing is estimated and nothing moves only to look busy. */

/* ---------- Records ----------
   Finished work does not change, so its record is read once. */
const REC = new Map();
async function record(run) {
  const key = `${run.status}:${run.finished_at}`, hit = REC.get(run.id);
  if (hit?.key === key) return hit.d;
  if (S.live?.id === run.id) return S.live;
  const d = await api(run.kind === 'mission' ? '/api/missions/' + run.id : '/api/runs/' + encodeURIComponent(run.id));
  if (run.finished_at) REC.set(run.id, {key, d});
  return d;
}
const known = run => (S.live?.id === run.id ? S.live : REC.get(run.id)?.d);
async function learn(runs, then) { // reads what is missing, a few at a time, and draws again when something was
  const missing = runs.filter(r => r.finished_at && REC.get(r.id)?.key !== `${r.status}:${r.finished_at}`);
  for (let i = 0; i < missing.length; i += 5) {
    await Promise.all(missing.slice(i, i + 5).map(r => record(r).catch(() => REC.set(r.id, {key: `${r.status}:${r.finished_at}`, d: null}))));
    then();
  }
}
const isMission = d => d.kind === 'mission' || !!d.plan_detail;
const projectOf = d => base(d.workspace);

/* Where a mission stands, read from its record: plan, build, check, review, deliver.
   Every step before the current one is finished. Nothing after it is claimed. */
function missionSteps(d) {
  const tasks = d.tasks || [], done = tasks.filter(t => t.status === 'done').length, v = d.validation, t = d.final_test, rv = d.review;
  const fixes = (d.repairs || []).length, repaired = fixes ? `, ${plural(fixes, 'repair')}` : '', quick = !isMission(d);
  const tested = quick ? t && t.exit_code !== undefined && {passed: t.exit_code === 0} : v;
  const steps = [
    ...(quick ? [] : [{name: 'Plan', ok: !!d.plan_detail, text: d.plan_detail ? plural(tasks.length, 'task') : ''}]),
    {name: 'Build', p: tasks.length ? done / tasks.length : 0, ok: quick ? !!d.files_written?.length : tasks.length > 0 && done === tasks.length, text: quick ? (d.files_written?.length ? plural(d.files_written.length, 'file') : '') : tasks.length ? `${done} of ${tasks.length} done` : ''},
    {name: 'Check', ok: !!tested?.passed, text: tested ? (tested.passed ? (t?.total ? `${t.passed} of ${t.total} tests passed` : 'Passed') : 'Failed, needs repair') + repaired : ''},
    {name: 'Review', ok: !!rv && !(d.open_issues || []).length && rv.verdict !== 'needs_fix', text: rv ? (rv.verdict === 'needs_fix' ? 'Found problems' : rv.verdict === 'pass' ? (rv.independent ? 'Passed by another model' : 'Passed') : rv.verdict === 'skipped' ? 'Not reviewed' : say(rv.verdict)) : ''},
    {name: 'Deliver', ok: d.status === 'succeeded', text: d.status === 'succeeded' ? 'Delivered' : ''}];
  const at = d.status === 'succeeded' ? steps.length : steps.findIndex(s => !s.ok), live = d.live && d.status !== 'queued';
  return steps.map((s, i) => ({...s, state: i < at ? 'done' : i > at || d.status === 'queued' ? 'later' : live ? (d.paused ? 'held' : 'now') : 'stuck',
    text: i < at ? s.text : i > at || d.status === 'queued' ? 'Not started' : s.text || (live ? (d.paused ? 'Paused' : 'In progress') : 'Stopped here')}));
}
/* An AI on this PC can answer, but it is no account. */
const works = a => ['ready', 'working'].includes(a.state);
const hasAccount = () => Object.entries(S.providers).some(([k, on]) => on && !['local', 'ollama'].includes(k)) || !!AI.list?.some(a => a.place === 'cloud' && works(a));
const hasAI = () => Object.values(S.providers).some(Boolean) || !!AI.list?.some(works);
const accountStep = plain => [hasAccount(), 'Connect an AI account', !hasAccount() && hasAI() ? 'The AI on this PC answers small messages. For bigger work, connect a free account too.' : plain];
/* ---------- New mission ---------- */
DO['new-mission'] = () => {
  if ($('newMission').open) return;
  drawer(false);
  document.querySelectorAll('dialog[open]').forEach(d => d.close());
  showWorkspace();
  paint($('goalSetup'), S.state && !hasAI() ? `<div class="callout warn"><div><strong>Connect a free AI account first</strong><p>A mission needs at least one model.</p></div><button type="button" class="btn secondary sm" data-do="add-account">Connect an account</button></div>`
    : !S.projects.length ? '<div class="callout warn"><div><strong>Create a project first</strong><p>A mission writes its files in a project.</p></div><button type="button" class="btn secondary sm" data-do="new-project">New project</button></div>' : '');
  $('goalExamples').open = !S.runs.length && !$('goalInput').value;
  drawStart();
  $('newMission').showModal();
  $('goalInput').focus();
};
function drawStart() {
  const quick = $('runMode').value === 'quick';
  $('quickOptions').hidden = !quick;
  $('btnStartTask').textContent = quick ? 'Run task' : S.running ? 'Queue mission' : 'Start mission';
  $('btnStartTask').disabled = quick && S.running;
  $('goalWhere').textContent = quick && S.running ? 'A quick task can start when the current work ends.' : S.running ? 'It starts when the current mission ends.' : 'You can pause, guide or stop it at any time.';
}
$('runMode').onchange = drawStart;
$('goalInput').addEventListener('keydown', e => { if (e.ctrlKey && e.key === 'Enter') $('btnStartTask').click(); });
DO.example = el => { $('goalInput').value = el.dataset.example; $('goalInput').dispatchEvent(new Event('input', {bubbles: true})); $('goalInput').focus(); };
$('goalForm').onsubmit = async e => {
  e.preventDefault();
  const goal = $('goalInput').value.trim(), workspace = $('goalProject').value, preferred_model = $('preferredModel').value || null;
  if (!goal) return invalid($('goalInput'), 'Describe what you want first.');
  if (!workspace) return invalid($('goalProject'), 'Choose or create a project first.');
  const quick = $('runMode').value === 'quick';
  const r = await act(() => (quick ? post('/api/run', {goal, workspace, max_attempts: Number($('maxAttempts').value || 6), preferred_model, enable_review: $('enableReview').checked})
    : post('/api/missions/run', {goal, workspace, preferred_model})));
  if (!r) return;
  $('goalInput').value = '';
  $('newMission').close();
  toast(r.status === 'queued' ? `Queued at position ${r.position}` : quick ? 'Task started' : 'Mission started', 'ok');
  await switchWorkspace(workspace);
  await refreshState();
  go(quick ? `mission/${r.run_id || 'current'}` : 'chat');
};

/* ---------- Overview ---------- */
/* Which providers can take work now, from the same list the router uses. */
function fleet() {
  const by = {};
  for (const m of S.models) { const p = by[m.provider] ??= {ready: 0, resting: 0}; if (m.cooldown_s > 0) p.resting++; else if (canWork(m)) p.ready++; }
  return Object.entries(S.providers).filter(([k, on]) => on || by[k]).map(([k, on]) => {
    const p = by[k] || {ready: 0, resting: 0};
    return {name: brandOf(k), kind: !on ? '' : p.ready ? 'ok' : 'warn', text: !on ? 'Not connected' : [p.ready && `${p.ready} available`, p.resting && `${p.resting} resting`].filter(Boolean).join(', ') || 'No models found yet'};
  });
}
const approvalCall = n => `<div class="callout warn" data-k="approval"><div><strong>${n === 1 ? 'A computer action needs' : `${n} computer actions need`} your approval</strong><p>Nothing runs until you decide. Requests expire on their own.</p></div><a class="btn sm" href="#approvals">Review</a></div>`;
const workers = d => Object.values(d?.agents || {}).filter(a => a.status === 'working');
function needsYou() {
  const out = [], d = S.live, finds = settingUp() ? [] : openFinds();
  if (finds.length) out.push(`<div class="callout" data-k="found"><div><strong>Found on this PC: ${esc(finds.map(f => f.name).join(', '))}</strong><p>SWARM uses nothing of it before you say yes.</p></div><a class="btn sm" href="#accounts">Decide</a></div>`);
  if (S.approvals) out.push(approvalCall(S.approvals));
  if (S.state?.operator_paused) out.push('<div class="callout" data-k="oppause"><div><strong>Computer actions are paused</strong><p>Tests that a mission needs to run on this PC are refused too.</p></div><a class="btn secondary sm" href="#approvals">Open Approvals</a></div>');
  if (d) out.push(...missionAlerts(d, true));
  const hidden = S.runs.filter(GROUPS[L.show][1]).slice(7).filter(r => ['blocked', 'interrupted', 'failed'].includes(r.status) && !never(r)); // the others are capsules on this page
  if (hidden.length) out.push(`<div class="callout" data-k="older"><div><strong>${plural(hidden.length, 'older mission')} did not finish</strong><p>Finished work is kept, and each can be resumed.</p></div><button class="btn secondary sm" data-do="mission-open-ones">Show them</button></div>`);
  return out;
}
DO['mission-open-ones'] = () => { L.show = 'attention'; go('missions'); };
/* The first start: four things worth doing once. It goes when they are done, or when it is hidden. */
const ST = {hidden: localStorage.getItem('swarm-start') === 'hidden', rules: localStorage.getItem('swarm-rules') === 'read'};
function startList() {
  if (ST.hidden || !AI.list || !S.state) return '';
  const asked = S.projects.length || S.runs.length || C.talk?.length, steps = [
    [hasAI(), 'Connect an AI', '<button class="btn ghost sm" data-do="add-account">Connect</button>'],
    [asked, 'Ask something or have something made', '<a class="btn ghost sm" href="#chat">Open the chat</a>'],
    [ST.rules, 'See what SWARM may do on this PC', '<button class="btn ghost sm" data-do="start-rules">Read the rules</button>']];
  if (steps.every(s => s[0])) return '';
  return `<section class="start" data-k="start" aria-label="First steps"><div class="panel-head"><h3>First steps</h3><span class="muted">${steps.filter(s => s[0]).length} of ${steps.length} done</span><button class="btn ghost sm" data-do="start-hide">Hide</button></div><ul>${steps.map(([ok, text, button]) => `<li class="${ok ? 'ok' : ''}">${ok ? icon('check') : '<i></i>'}<span>${text}</span>${ok ? '<span class="sr">Done</span>' : button}</li>`).join('')}</ul></section>`;
}
const redrawStart = () => { if (S.view === 'chat') PAGES.chat.draw(); else if (S.view === 'overview') drawOverview(); };
DO['start-hide'] = () => { ST.hidden = true; localStorage.setItem('swarm-start', 'hidden'); redrawStart(); toast('Hidden. Help keeps the same steps.'); };
DO['start-rules'] = () => { ST.rules = true; localStorage.setItem('swarm-rules', 'read'); go('settings/privacy'); };
function firstSteps() {
  if (settingUp()) return `<section class="panel"><h2>Finish the setup</h2><p>Add an AI, then start.</p><div class="row"><a class="btn sm" href="#chat">Continue</a></div></section>`;
  const step = (ok, title, text, button) => `<li class="${ok ? 'ok' : ''}">${ok ? icon('check') : '<i></i>'}<div><strong>${title}</strong><p>${text}</p></div>${ok ? '<span class="muted">Done</span>' : button}</li>`;
  return `<section class="panel"><h2>Get started</h2><ol class="setup">
    ${step(...accountStep('OpenRouter, Google Gemini, Groq and FreeLLMAPI have free options.'), '<button class="btn secondary sm" data-do="add-account">Connect an account</button>')}
    ${step(S.projects.length > 0, 'Create a project', 'A folder where missions write their files.', '<button class="btn secondary sm" data-do="new-project">New project</button>')}
    ${step(false, 'Start your first mission', 'Describe a result, or use one of the examples.', '<button class="btn secondary sm" data-do="new-mission">New mission</button>')}</ol></section>`;
}
/* ---------- Missions as capsules ----------
   One mission is one capsule: who works on it, what happened last, how far it came. Overview and Missions share them. */
const GROUPS = {'': ['All', () => true], open: ['Running', r => r.status === 'running'], attention: ['Idle', r => !['running', 'succeeded'].includes(r.status)], done: ['Completed', r => r.status === 'succeeded']};
const chips = (runs, what) => `<span class="seg" role="group" aria-label="Which missions to show">${Object.entries(GROUPS).map(([k, [name, is]]) => `<button data-do="${what}" data-show="${k}" aria-pressed="${L.show === k}">${name} <small>${runs.filter(is).length}</small></button>`).join('')}</span>`;
const quiet = e => /model_request_started|model_response_received/.test(e.type);
function lastWord(r, d) {
  if (r.status === 'queued') return 'Waiting for its turn.';
  if (r.status === 'succeeded') return brief(d?.summary || '') || 'Done.';
  if (r.status === 'running') return d ? nowOf(d) : '';
  return ENDED[r.status] || (r.status === 'cancelled' ? 'You stopped it before it began.' : d === undefined ? '' : 'No steps were recorded.');
}
function capsule(r, page) {
  const d = known(r), team = d ? teamOf(d) : [], live = r.status === 'running';
  const took = r.status === 'queued' ? 0 : secs(r.started_at, live ? null : r.finished_at || r.started_at);
  return `<article class="capsule${live ? ' live' : ''}${S.arg[0] === r.id ? ' chosen' : ''}" data-k="${esc(r.id)}">
    <span class="faces" aria-hidden="true">${(team.length ? team : [{seat: 'lead'}]).map(x => aiFace(aiName(x.name), x.seat)).join('')}</span>
    <div class="cap-main"><h2><a href="#${page}/${esc(r.id)}" title="${esc(r.goal)}">${esc(r.goal)}</a></h2>
      <p class="bubble">${esc(lastWord(r, d))}</p></div>
    <div class="cap-side">${status(r.status)}<span class="num muted">${took ? fmtDuration(took) : ''}</span><span class="muted">${esc(base(r.workspace))}</span></div>
    <button class="btn ghost icon sm" data-do="run-menu" data-menu="end" data-id="${esc(r.id)}" aria-haspopup="menu" aria-expanded="false" aria-label="Actions for ${esc(r.goal.slice(0, 60))}">${icon('more')}</button>
    <svg class="cap-go" aria-hidden="true"><use href="#i-chevron"/></svg></article>`;
}
const stream = (runs, page) => `<div class="stream">${runs.map(r => capsule(r, page)).join('')}</div>`;
const L = {q: '', show: ''};

/* ---------- One mission beside the list ----------
   #overview/<id> and #missions/<id> open it, so Back closes it. */
let peekFor = null;
const closePeek = () => { if (peekFor) go(S.view); };
DO['peek-close'] = closePeek;
function drawPeek() {
  const el = $('peek'), id = ['overview', 'missions'].includes(S.view) ? S.arg[0] : null, r = id && S.runs.find(x => x.id === id);
  if (!r) {
    if (!peekFor || id && !S.state) return;
    const back = document.querySelector(`.view.on .capsule[data-k="${CSS.escape(peekFor)}"] h2 a`), inside = el.contains(document.activeElement);
    peekFor = null;
    const hide = () => { if (!peekFor) { el.hidden = true; el._html = null; el.textContent = ''; } };
    if (calm.matches || el.hidden) hide(); else el.animate({opacity: 0, translate: '24px 0'}, {duration: 180, easing: 'ease-in'}).finished.finally(hide);
    if (inside) back?.focus();
    return;
  }
  const first = peekFor !== id, d = known(r);
  if (first) { el._html = null; el.textContent = ''; }
  if (!d && r.finished_at) learn([r], drawPeek);
  const live = r.status === 'running', queued = r.status === 'queued', can = !live && !['succeeded', 'queued'].includes(r.status) && r.resumable !== false;
  const box = el.querySelector('.thread'), low = !box || box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  paint(el, `<header><div class="peek-top">${status(r.status, d?.paused ? 'Paused' : say(r.status), d?.paused ? 'warn' : tone(r.status))}<span class="grow"></span>
      ${live && d ? `<label class="peek-run"><span>${d.paused ? 'Paused' : 'Working'}</span><input class="switch" type="checkbox" role="switch" data-do="peek-pause" aria-label="Mission works" ${d.paused ? '' : 'checked'}></label>` : ''}
      <button class="btn ghost icon sm" data-do="peek-close" aria-label="Close"><svg><use href="#i-close"/></svg></button></div>
    <h2 title="${esc(r.goal)}">${esc(r.goal)}</h2>
    <p class="meta"><span>${esc(base(r.workspace))}</span><span>${ago(r.started_at)}</span></p></header>
    <div class="thread">${threadTalk(r, false)}</div>
    <footer>${live && d ? '<form class="peek-say" data-send="peek-say"><input id="peekText" class="field grow" placeholder="Say something about this mission" aria-label="Message about this mission" autocomplete="off"><button class="btn">Send</button></form>' : ''}
      <div class="row"><a class="btn secondary grow" href="#mission/${esc(id)}">Open mission</a>${can ? `<button class="btn" data-do="peek-resume">Resume</button>` : ''}${queued ? `<button class="btn secondary" data-do="unqueue" data-id="${esc(id)}">Remove from the queue</button>` : ''}</div></footer>`);
  el.hidden = false;
  const thread = el.querySelector('.thread');
  if (thread.scrollHeight > thread.clientHeight) thread.tabIndex = 0; else thread.removeAttribute('tabindex');
  if (first || low) thread.scrollTop = thread.scrollHeight;
  if (!first) return;
  const opened = !peekFor;
  peekFor = id;
  el.classList.add('opening');
  setTimeout(() => el.classList.remove('opening'), 800);
  if (opened && !calm.matches) el.animate([{opacity: 0, translate: '32px 0'}, {}], {duration: 320, easing: 'cubic-bezier(.22, 1, .36, 1)'});
  el.querySelector('[data-do="peek-close"]').focus({preventScroll: true});
}
DO['peek-pause'] = async el => { await act(() => post('/api/missions/pause', {run_id: peekFor, paused: !el.checked}), el.checked ? 'The mission continues' : 'Paused. Work that started will finish.'); await refreshState(); };
DO['peek-say'] = async () => {
  const text = $('peekText').value.trim();
  if (!text) return $('peekText').focus();
  if (await act(() => post('/api/missions/guide', {run_id: peekFor, text}))) { $('peekText').value = ''; await refreshState(); const t = $('peek').querySelector('.thread'); t.scrollTo({top: t.scrollHeight, behavior: calm.matches ? 'auto' : 'smooth'}); }
};
DO['peek-resume'] = () => resume(peekFor);

/* ---------- Rhythm ----------
   How many steps the missions recorded in each stretch of time. One line, read by pointing at it. */
const SPANS = {'1H': [3600e3, 20], '24H': [864e5, 24], '7D': [6048e5, 28]};
const RH = {span: localStorage.getItem('swarm-span') || '24H', points: []};
if (!SPANS[RH.span]) RH.span = '24H';
function rhythm() {
  const [length, n] = SPANS[RH.span], step = length / n, end = Math.ceil(Date.now() / step) * step, from = end - length, counts = Array(n).fill(0);
  let total = 0;
  for (const r of S.runs) for (const e of (S.active?.id === r.id ? S.active.events : known(r)?.events) || []) { const i = Math.floor((Date.parse(e.at) - from) / step); if (i >= 0 && i < n) { counts[i]++; total++; } }
  const top = Math.max(...counts, 1), W = 320, H = 110, x = i => i * W / (n - 1), y = v => H - 6 - v / top * (H - 22), day = RH.span === '7D';
  RH.points = counts.map((v, i) => { const t = new Date(from + i * step), hm = d => d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'}); return {x: x(i) / W, y: y(v) / H, text: `${day ? t.toLocaleDateString([], {weekday: 'short'}) + ' ' : ''}${hm(t)} to ${hm(new Date(+t + step))}`, v}; });
  /* A monotone curve: smooth, and never above or below what was counted. */
  const slope = counts.map((v, i) => { const a = i ? y(v) - y(counts[i - 1]) : 0, b = i < n - 1 ? y(counts[i + 1]) - y(v) : 0; return a * b <= 0 ? 0 : 2 * a * b / (a + b); });
  const w = W / (n - 1) / 3, f = v => v.toFixed(1);
  const line = counts.map((v, i) => (i ? `C${f(x(i - 1) + w)} ${f(y(counts[i - 1]) + slope[i - 1] / 3)} ${f(x(i) - w)} ${f(y(v) - slope[i] / 3)} ${f(x(i))} ${f(y(v))}` : `M0 ${f(y(v))}`)).join('');
  return `<section class="panel" data-k="rhythm"><div class="panel-head"><h2>Rhythm</h2><span class="seg small" role="group" aria-label="Time shown">${Object.keys(SPANS).map(k => `<button data-do="span" data-span="${k}" aria-pressed="${RH.span === k}">${k}</button>`).join('')}</span></div>
    <p class="muted"><span class="num">${total}</span> recorded ${total === 1 ? 'step' : 'steps'}, <span class="num">${Math.max(...counts)}</span> at the busiest</p>
    <div class="spline" id="spline" tabindex="0" role="slider" aria-label="Recorded steps over time" aria-valuemin="0" aria-valuemax="${n - 1}" aria-valuenow="${n - 1}" aria-valuetext="${esc(RH.points.at(-1).text)}: ${counts.at(-1)}"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"><defs><linearGradient id="fade" x1="0" y1="0" x2="0" y2="1"><stop offset="0" class="f0"/><stop offset="1" class="f1"/></linearGradient></defs><path class="area" d="${line}V${H}H0Z"/><path class="line" d="${line}"/></svg></div>
    <div class="ends"><time>${day ? new Date(from).toLocaleDateString([], {weekday: 'short', day: 'numeric'}) : time(new Date(from)).slice(0, 5)}</time><time>Now</time></div></section>`;
}
DO.span = el => { RH.span = el.dataset.span; localStorage.setItem('swarm-span', RH.span); drawOverview(); };
function scrub(i) {
  const box = $('spline'), p = RH.points[i], at = $('scrub');
  if (!box || !p) return;
  at.hidden = false;
  const r = box.getBoundingClientRect();
  at.style.cssText = `left:${r.left + p.x * r.width}px;top:${r.top}px;height:${r.height}px;--y:${p.y * r.height}px;--shift:${Math.round(-12 - p.x * 76)}%`;
  at.lastElementChild.innerHTML = `<b>${p.v}</b> ${esc(p.text)}`;
  box.setAttribute('aria-valuenow', i); box.setAttribute('aria-valuetext', `${p.text}: ${p.v}`);
}
document.addEventListener('pointermove', e => {
  const box = e.target.closest?.('#spline');
  if (!box) { if (document.activeElement?.id !== 'spline') $('scrub').hidden = true; return; }
  const r = box.getBoundingClientRect();
  scrub(Math.round(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * (RH.points.length - 1)));
}, {passive: true});
document.addEventListener('keydown', e => {
  if (e.target.id !== 'spline') return;
  const last = RH.points.length - 1, now = +e.target.getAttribute('aria-valuenow'), to = {ArrowLeft: now - 1, ArrowRight: now + 1, Home: 0, End: last}[e.key];
  if (to !== undefined) { e.preventDefault(); scrub(Math.max(0, Math.min(last, to))); }
});
document.addEventListener('focusin', e => { if (e.target.id === 'spline' && e.target.matches(':focus-visible')) scrub(+e.target.getAttribute('aria-valuenow')); });
document.addEventListener('focusout', e => { if (e.target.id === 'spline') $('scrub').hidden = true; });
addEventListener('scroll', () => { $('scrub').hidden = true; }, true);

/* ---------- Controls that work at once ---------- */
function controls() {
  const p = O.data?.policy, d = S.live, last = S.runs.find(r => r.kind === 'mission' && !never(r));
  const one = (k, name, note, on, off = false) => `<label class="setting" data-k="${k}"><span><b>${name}</b><p>${note}</p></span><input class="switch" type="checkbox" role="switch" data-do="${k}" ${on ? 'checked' : ''} ${off ? 'disabled' : ''}></label>`;
  return `<section class="panel" data-k="controls"><h2>Quick controls</h2>
    ${d ? one('now-pause', 'Current mission', d.paused ? 'Paused. No new task begins.' : 'Working. Turn off to pause it.', !d.paused) : ''}
    ${one('allow-computer', 'Computer actions', p?.paused ? 'All refused, tests of missions too.' : 'Allowed inside your rules.', p && !p.paused, !p)}
    ${one('op-cloud', 'Cloud help for computer actions', 'A free cloud model may read window text while no local model runs.', p?.cloud_planner, !p)}
    <div class="row pills"><button class="btn secondary sm" data-do="sync-models">Find free models</button>${last ? `<button class="btn secondary sm" data-do="save-handoff" data-id="${esc(last.id)}">Save the last mission's notes</button>` : ''}</div></section>`;
}
const did = el => { el.classList.add('did'); setTimeout(() => el.classList.remove('did'), 1500); };
DO['now-pause'] = async el => { if (!await act(() => post('/api/missions/pause', {run_id: S.live.id, paused: !el.checked}))) el.checked = !el.checked; await refreshState(); };
DO['allow-computer'] = async el => { await keepSwitch(el, policy({paused: !el.checked}, el.checked ? 'Computer actions are allowed again' : 'Computer actions are paused')); drawOverview(); };
DO['sync-models'] = async el => { await DO['find-models'](); did(el); };
DO['save-handoff'] = async el => { await handoff(el.dataset.id); did(el); };

function drawOverview() {
  if (S.view !== 'overview') return;
  if (!S.state) return paint($('view-overview'), skeleton(6));
  const needs = needsYou(), rows = S.runs.filter(GROUPS[L.show][1]).sort((a, b) => (b.status === 'running') - (a.status === 'running'));
  const few = (AI.list?.length ?? 9) < 4; // a short list has room for the rhythm below it, so that both sides end together
  paint($('view-overview'), `${needs.length ? `<section class="stack" data-k="needs" aria-label="Needs you">${needs.join('')}</section>` : ''}
    <div class="split-page even" data-k="now"><div>${aiPanel()}${few ? rhythm() : ''}</div><div>${few ? '' : rhythm()}${controls()}</div></div>
    ${S.runs.length ? `<div class="stream-head" data-k="head">${chips(S.runs, 'mission-show')}<span class="grow"></span><a class="link" href="#missions">All missions</a></div>${rows.length ? stream(rows.slice(0, 7), 'overview') : empty('Nothing here', 'Choose All to see every mission.')}` : firstSteps()}`);
}
PAGES.overview = {title: 'Overview', note: 'Which AIs can work now, what is running, and what needs you.',
  open() { drawOverview(); this.tick(); }, tick() { drawOverview(); readAis().then(drawOverview); readOperator().then(drawOverview); learn(S.runs, drawOverview); }, escape: closePeek};

/* ---------- Mission list ---------- */
function drawMissions() {
  if (!S.state) return paint($('view-missions'), skeleton(8));
  if (!S.runs.length) return paint($('view-missions'), empty('No missions yet', 'Say in the chat what you want built. The lead begins a mission for bigger work, or start one yourself.', '<button class="btn" data-do="new-mission">New mission</button>'));
  const q = L.q.trim().toLowerCase(), found = S.runs.filter(r => !q || `${r.goal} ${r.workspace} ${r.id}`.toLowerCase().includes(q)), rows = found.filter(GROUPS[L.show][1]);
  paint($('view-missions'), `<div class="filters"><input class="field" id="missionSearch" data-type="mission-search" placeholder="Search goals and projects" aria-label="Search missions">
      ${chips(found, 'mission-show')}</div>
    ${rows.length ? stream(rows, 'missions') : empty('Nothing matches', 'Try other words or choose All.')}<p class="fine">SWARM lists the latest 40. Older records stay on this PC.</p>`);
}
DO['mission-search'] = el => { L.q = el.value; drawMissions(); };
DO['mission-show'] = el => { L.show = el.dataset.show; if (S.view === 'overview') drawOverview(); else drawMissions(); };
DO.unqueue = async el => { await act(() => post('/api/missions/unqueue', {run_id: el.dataset.id}), 'Removed from the queue'); refreshState(); };
DO['run-menu'] = el => {
  const r = S.runs.find(x => x.id === el.dataset.id), queued = S.state.queue.some(q => q.id === r.id);
  menu(el, [{label: 'Open', href: 'mission/' + r.id}, {label: 'View changes', href: `mission/${r.id}/changes`}, queued && {label: 'Remove from the queue', run: () => DO.unqueue(el)},
    !queued && ['blocked', 'interrupted', 'failed', 'cancelled'].includes(r.status) && {label: 'Resume', run: () => resume(r.id)}, r.kind === 'mission' && !queued && {label: 'Save its notes', run: () => handoff(r.id)}]);
};
PAGES.missions = {title: 'Missions', note: 'Every goal you gave SWARM, and how far it came.', open() { drawMissions(); this.tick(); }, tick() { drawMissions(); learn(S.runs, drawMissions); }, escape: closePeek};

/* ---------- One mission ---------- */
const M = {id: null, data: null, agent: null, detail: null, error: null, diffs: null, only: '', q: ''};
const never = r => r.status === 'queued' || r.stage === 'cancelled' && !r.attempts; // taken from the queue before it began
const latestMission = () => (S.running ? S.active.id || 'current' : (S.runs.find(r => !never(r)) || S.runs[0])?.id);
const partOf = () => S.arg[1] || (!M.data ? '' : M.data.live && isMission(M.data) ? 'work' : 'summary');
PAGES.mission = {
  crumb: ['missions', 'Missions'],
  title: () => M.data?.goal || (M.error ? 'Mission not found' : M.id || !S.state ? 'Loading' : 'Mission'),
  note() {
    const d = M.data;
    if (!d) return '';
    const live = d.live && d.status !== 'queued';
    return `<span class="meta">${status(live ? (d.paused ? 'waiting' : 'running') : d.status, live ? (d.paused ? 'Paused' : 'Running') : undefined, live ? (d.paused ? 'warn' : 'run') : undefined)}<span>${esc(projectOf(d))}</span>${d.status === 'queued' || !d.started_at ? '' : `<span>${fmtDuration(secs(d.started_at, live ? null : d.finished_at || d.started_at))}</span>`}
      ${d.calls ? `<span>${plural(d.calls.count, 'model request')}${d.calls.left != null ? `, ${d.calls.left} left` : ''}</span>` : ''}</span>`;
  },
  actions() {
    const d = M.data;
    if (!d) return '';
    const live = d.live, can = !live && !['succeeded', 'queued', 'running'].includes(d.status) && d.id;
    return `${live && isMission(d) ? `<button class="btn secondary" data-do="mission-pause">${d.paused ? 'Continue' : 'Pause'}</button>` : ''}${live ? '<button class="btn danger" data-do="mission-stop">Stop</button>' : ''}${can ? '<button class="btn" data-do="mission-resume">Resume</button>' : ''}
      ${isMission(d) && d.id && d.status !== 'queued' ? `<button class="btn secondary icon" data-do="mission-menu" data-menu="end" aria-haspopup="menu" aria-expanded="false" aria-label="More actions">${icon('more')}</button>` : ''}`;
  },
  tab: () => `mission/${S.arg[0]}/${partOf()}`,
  tabs() {
    const d = M.data;
    if (!d) return [];
    const at = p => `mission/${S.arg[0]}/${p}`, wrong = (d.open_issues || []).length + (d.validation?.problems || []).length;
    return [[at('summary'), 'Summary'], ...(isMission(d) ? [[at('plan'), 'Plan'], [at('work'), 'Work', d.tasks?.length]] : []), [at('checks'), 'Checks', wrong], [at('changes'), 'Changes', d.files_written?.length], [at('activity'), 'Activity']];
  },
  open(id = 'latest') {
    if (id === 'latest') { id = latestMission(); if (id) { history.replaceState(null, '', `#mission/${id}${S.arg[1] ? '/' + S.arg[1] : ''}`); S.arg[0] = id; } }
    if (id !== M.id) Object.assign(M, {id, data: null, agent: null, detail: null, error: null, diffs: null, only: '', q: ''});
    if (!id && S.state) drawHead();
    if (!id) return S.state ? paint($('view-mission'), empty('No missions yet', 'Start one, and its plan, team and checks appear here.', '<button class="btn" data-do="new-mission">New mission</button>')) : paint($('view-mission'), skeleton(8));
    drawMission();
    readMission();
  },
  tick() { if (!M.id && S.arg[0] !== undefined || M.id === undefined) return this.open(...S.arg); if (M.data?.live !== false || S.active?.id === M.id) readMission(); },
  escape() { if (M.agent) DO['agent-close'](); },
};
async function readMission() {
  const id = M.id;
  try {
    let d;
    if (id === 'current') { // a quick task gets its number only when it ends
      const a = S.active;
      if (!a) throw new Error('Nothing is running.');
      if (a.id && !a.running) { history.replaceState(null, '', `#mission/${a.id}`); S.arg = [a.id]; return PAGES.mission.open(a.id); }
      d = {...a, live: a.running, tasks: [], files_written: [], finished_at: null, started_at: a.events[0]?.at};
    } else {
      const run = S.runs.find(r => r.id === id);
      d = S.live?.id === id ? S.live : run?.kind === 'quick' ? await api('/api/runs/' + encodeURIComponent(id)) : await api('/api/missions/' + id).catch(e => { if (run) throw e; return api('/api/runs/' + encodeURIComponent(id)); });
      if (d.live === undefined) d.live = S.running && S.active.id === id;
      if (run && d.status === 'running' && !d.live) d.status = run.status;
    }
    if (id !== M.id) return;
    const part = partOf();
    M.data = d;
    M.error = null;
    if (M.agent && part !== 'summary') M.detail = await api(`/api/missions/${id}/agents/${encodeURIComponent(M.agent)}`).catch(() => null);
    if (partOf() === 'changes') await readDiffs();
  } catch (e) { if (id === M.id && !M.data) M.error = e; }
  if (id === M.id && S.view === 'mission') drawMission();
}
async function readDiffs() {
  if (M.id === 'current' || M.diffs && !M.data.live) return;
  M.diffs = M.data.diffs || (await api('/api/runs/' + encodeURIComponent(M.id)).catch(() => ({}))).diffs || {};
}
function drawMission() {
  drawHead();
  const el = $('view-mission'), d = M.data, part = partOf();
  if (!d) return M.error ? paint(el, empty('This mission could not be opened', esc(M.error.message), '<a class="btn secondary sm" href="#missions">All missions</a>')) : paint(el, skeleton(8));
  if (el.dataset.part !== part) { el.dataset.part = part; el._html = null; el.textContent = ''; }
  const body = {summary: summaryPart, plan: planPart, work: workPart, checks: checksPart, changes: changesPart, activity: activityPart}[part] || summaryPart;
  paint(el, `${body(d)}${d.live && isMission(d) ? '<form class="guide" data-send="guide"><input id="guideText" class="field grow" placeholder="Tell the team something. Every agent sees it from its next step." aria-label="Guidance for the team"><button class="btn secondary">Send</button></form>' : ''}`);
}

/* What needs the owner, with the action beside it. */
function missionAlerts(d, away = false) {
  const out = [], last = (d.events || []).at(-1), open = away ? `<a class="btn secondary sm" href="#mission/${esc(d.id)}">Open</a>` : '';
  if (d.live && S.approvals && !away) out.push(approvalCall(S.approvals));
  if (d.live && d.paused) out.push(`<div class="callout warn" data-k="paused"><div><strong>The mission is paused</strong><p>Work that already started will finish. No new task begins until you continue.</p></div>${open}</div>`);
  else if (d.live && last?.type === 'waiting_for_quota') out.push(`<div class="callout warn" data-k="quota"><div><strong>Waiting for a free model</strong><p>${esc(last.message)} The mission goes on by itself.</p></div><a class="btn secondary sm" href="#models">See models</a></div>`);
  return out;
}
const kv = (name, value) => (value === '' || value == null ? '' : `<div class="kv"><span>${name}</span><span>${value}</span></div>`);

function summaryPart(d) {
  const x = d.delivery, q = d.status === 'queued', bad = !d.live && !['succeeded', 'queued'].includes(d.status);
  const lead = {cancelled: 'You stopped this mission', interrupted: 'This mission was interrupted', failed: 'This mission failed', blocked: 'This mission is blocked'}[d.status];
  const cost = d.cost_complete === undefined ? '' : d.cost_complete === false || (d.attempts || []).some(a => String(a.model_key).startsWith('gemini:')) ? 'Partly unknown' : `$${Number(d.reported_cost || 0).toFixed(2)} reported`;
  return `<div class="scroll-area"><div class="split-page"><div>
      ${missionAlerts(d).length ? `<div class="stack">${missionAlerts(d).join('')}</div>` : ''}
      ${bad ? `<div class="callout ${d.status === 'failed' ? 'err' : 'warn'}"><div><strong>${lead || esc(say(d.status))}</strong><p>${d.status === 'cancelled' ? '' : esc(d.blocked?.why || d.summary || '')} Finished work is kept${d.blocked?.retry === false ? '.' : ', and Resume continues from there.'}</p>${d.blocked?.steps?.length ? `<h3>What you can do</h3><ol class="todo">${d.blocked.steps.map(s => `<li>${esc(s.text)}${/^[a-z]+(\/[\w-]+)*$/.test(s.to || '') ? ` <a href="#${esc(s.to)}">Open</a>` : ''}</li>`).join('')}</ol>` : ''}</div></div>` : ''}
      ${q ? '<div class="callout"><div><strong>Waiting for its turn</strong><p>It starts when the current mission ends.</p></div></div>' : ''}
      ${d.status === 'succeeded' ? `<section class="panel"><h2>Result</h2><p class="pre">${esc((d.summary || '') + notReviewed(d))}</p>${x?.how_to_run ? `<h3>How to run it</h3><pre class="log">${esc(x.how_to_run)}</pre>` : ''}${x?.limitations?.length ? `<h3>Limits</h3>${list(x.limitations)}` : ''}${x?.next_steps?.length ? `<h3>Next steps</h3>${list(x.next_steps)}` : ''}</section>` : ''}
      ${d.open_issues?.length && d.status !== 'succeeded' ? `<section class="panel"><h2>Still to fix</h2>${list(d.open_issues)}</section>` : ''}
      <section class="panel"><h2>Goal</h2><p class="pre">${esc(d.goal)}</p></section>
      ${d.files_written?.length ? `<section class="panel"><div class="panel-head"><h2>Files changed</h2><a class="link" href="#mission/${esc(M.id)}/changes">View changes</a></div>${list(d.files_written, f => `<span class="mono">${esc(f)}</span>`)}</section>` : ''}
    </div><div>
      <section class="panel"><h2>Details</h2>
        ${kv('Project', esc(projectOf(d)))}${kv('Started', d.started_at && !q ? esc(new Date(d.started_at).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'})) : '')}${kv('Finished', d.finished_at ? esc(new Date(d.finished_at).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'})) : '')}
        ${d.lead ? '' : kv('Lead model', d.mainlead_model ? `<span class="mono">${esc(d.mainlead_model)}</span>` : '')}${kv('Coder model', !isMission(d) && d.selected_model ? `<span class="mono">${esc(d.selected_model)}</span>` : '')}${kv('Reviewer model', d.review?.reviewer_model ? `<span class="mono">${esc(d.review.reviewer_model)}</span>` : '')}
        ${kv('Attempts', d.attempts?.length)}${kv('Model changes', d.switches?.length)}${kv('Repairs', d.repairs?.length)}${kv('Cost', cost)}${kv('Checkpoint', d.checkpoint ? esc(say(d.checkpoint.stage)) : '')}${kv('ID', d.id ? `<span class="mono">${esc(d.id)}</span>` : '')}</section>
      ${leadPanel(d)}${recovery(d)}${d.git_checkpoints?.length ? `<section class="panel"><div class="panel-head"><h2>Git checkpoints</h2><a class="link" href="#git/checkpoints">Go back to one</a></div>${d.git_checkpoints.map(c => kv(esc(c.title), time(c.at))).join('')}</section>` : ''}</div></div></div>`;
}
/* Who leads, why, and why Claude does not when it does not. */
function leadPanel(d) {
  const l = d.lead, before = (d.leads || []).slice(0, -1);
  if (!l) return '';
  return `<section class="panel"><h2>Lead</h2><p class="mono">${esc(l.model)}</p><p>${esc(l.why)}.</p>${l.claude ? `<p class="muted">Why Claude does not lead now: ${esc(l.claude)}</p>` : ''}
    ${kv('Account', esc(d.account_names?.[l.account_id] || ''))}${kv('Leads since', time(l.at))}${before.length ? `<h3>Led before</h3>${list(before, x => `<span class="mono">${esc(x.model)}</span>, from ${time(x.at)}`)}` : ''}</section>`;
}
/* What went wrong with models and what SWARM did about it. */
function recovery(d) {
  const sw = d.switches || [], who = id => d.agents?.[id]?.title || id || 'Coder';
  return sw.length ? `<section class="panel"><h2>Model changes</h2>${list(sw, s => s.why ? `<b>${esc(who(s.agent))}.</b> ${esc(s.why)}` : s.detail ? `<b>${esc(who(s.agent))}.</b> ${esc(s.detail)}` : `<b>${esc(who(s.agent))}</b> ${why(s.reason).toLowerCase()}: <span class="mono">${esc(s.from)}</span> ${s.to ? `replaced by <span class="mono">${esc(s.to)}</span>` : 'dropped, with no replacement'}`)}</section>` : '';
}

function planPart(d) {
  const p = d.plan_detail;
  if (!p) return `<div class="scroll-area">${d.live ? empty('The lead is planning', 'It reads the project, writes the requirements and splits the work. The plan appears here.') : empty('There is no plan', 'This mission ended before the Mainlead wrote one.')}</div>`;
  const decisions = (d.events || []).filter(e => ['mainlead_decision', 'final_verification'].includes(e.type));
  const made = (d.tasks || []).flatMap(t => (t.result?.handoff?.decisions || []).map(x => [t, x]));
  return `<div class="scroll-area"><div class="split-page"><div>
      <section class="panel"><h2>How the lead understood the goal</h2><p>${esc(p.understanding)}</p></section>
      <section class="panel"><h2>Requirements</h2><p class="muted">The review compares the result with each of these.</p><div class="table-wrap"><table><thead><tr><th>Result</th><th>Requirement</th><th>Evidence</th></tr></thead><tbody>${(p.requirements || []).map(q => {
    const r = d.review?.requirements?.find(x => x.id === q.id);
    return `<tr data-k="${esc(q.id)}"><td>${r ? status(r.met ? 'met' : 'unmet', r.met ? 'Met' : 'Not met', r.met ? 'ok' : 'err') : status('open', d.live ? 'Not reviewed yet' : 'Not reviewed')}</td><td>${esc(q.text)}</td><td class="muted">${esc(r?.evidence || '')}</td></tr>`; }).join('')}</tbody></table></div></section>
      ${p.design ? `<section class="panel"><h2>Shared design</h2><pre class="log">${esc(p.design)}</pre></section>` : ''}
    </div><div>
      ${p.assumptions?.length ? `<section class="panel"><h2>Assumptions</h2>${list(p.assumptions)}</section>` : ''}
      ${p.risks?.length ? `<section class="panel"><h2>Risks</h2>${list(p.risks)}</section>` : ''}
      ${decisions.length ? `<section class="panel"><h2>Decisions by the lead</h2>${list(decisions, e => esc(e.message.replace(/^Mainlead:? ?/, '').replace(/^./, c => c.toUpperCase())))}</section>` : ''}
      ${made.length ? `<section class="panel"><h2>Decisions by specialists</h2>${list(made, ([t, x]) => `${esc(x)} <span class="muted">${esc(t.id)}</span>`)}</section>` : ''}
      ${d.guidance?.length ? `<section class="panel"><h2>Your guidance</h2>${list(d.guidance, g => `${esc(g.text)} <span class="muted">${time(g.at)}</span>`)}</section>` : ''}
      ${d.memory_used?.length ? `<section class="panel"><h2>Memory</h2><p>Agents received ${plural(d.memory_used.length, 'note')} from this project's <a href="#memory">memory</a>.</p></section>` : ''}
    </div></div></div>`;
}

/* A repair can make its change and still leave a problem for the next one. That is not a failed agent. */
const unfinished = (d, id) => d?.agents?.[id]?.status === 'failed' && (d.repairs || []).some(r => `repair-${r.n}` === id);
/* The work as a map: the lead on top, each task below what it waits for, then SWARM's checks and the review. */
function workMap(d) {
  const agents = d.agents || {}, tasks = d.tasks || [], depth = {};
  const deep = t => depth[t.id] ??= 1 + Math.max(0, ...(t.depends_on || []).map(id => tasks.find(x => x.id === id)).filter(Boolean).map(deep));
  tasks.forEach(deep);
  const per = small.matches ? 2 : 4, ended = !d.live, rows = [{label: 'Lead', note: 'decides', nodes: [{id: 'mainlead', role: 'mainlead', title: d.plan_detail ? 'Plan and final decision' : 'Plan the work'}]}];
  for (let n = 1; n <= Math.max(0, ...Object.values(depth)); n++) {
    const at = tasks.filter(t => depth[t.id] === n);
    for (let i = 0; i < at.length; i += per) rows.push({label: i ? '' : `Step ${n}`, note: i ? '' : at.length > 1 ? 'side by side' : '', nodes: at.slice(i, i + per)});
  }
  const extra = p => Object.keys(agents).filter(k => k.startsWith(p)).map(id => ({id, role: agents[id].role, title: agents[id].title.replace(/^Independent r/, 'R')}));
  rows.push({label: 'Checks', note: 'SWARM runs them', nodes: [{id: 'validation', role: 'orchestrator', title: 'Tests and checks'}]});
  const repairs = extra('repair-'), reviews = extra('review-');
  for (let i = 0; i < repairs.length; i += per) rows.push({label: i ? '' : 'Repairs', note: '', nodes: repairs.slice(i, i + per)});
  const shown = reviews.length ? reviews : [{id: 'review', role: 'reviewer', title: 'Review'}];
  for (let i = 0; i < shown.length; i += per) rows.push({label: i ? '' : 'Review', note: !i && d.review?.independent ? 'another model' : '', nodes: shown.slice(i, i + per)});
  const H = 64, GAP = 30, at = {};
  rows.forEach((r, y) => r.nodes.forEach((n, x) => { at[n.id] = {x: (x + .5) / r.nodes.length * 100, y: y * (H + GAP)}; }));
  const waits = new Set(tasks.flatMap(t => t.depends_on || [])), edges = [];
  for (const t of tasks) { if (t.depends_on?.length) t.depends_on.forEach(p => edges.push([p, t.id])); else edges.push(['mainlead', t.id]); if (!waits.has(t.id)) edges.push([t.id, 'validation']); }
  if (!tasks.length) edges.push(['mainlead', 'validation']);
  repairs.forEach(r => edges.push(['validation', r.id]));
  shown.forEach(r => edges.push([repairs.length ? repairs.at(-1).id : 'validation', r.id]));
  const stateOf = n => unfinished(d, n.id) ? 'more' : agents[n.id]?.status || (n.status === 'pending' || !n.status ? 'waiting' : n.status);
  const line = ([a, b]) => { const p = at[a], q = at[b]; if (!p || !q) return ''; const y1 = p.y + H, y2 = q.y, m = (y1 + y2) / 2; return `<path class="${stateOf(b === 'validation' || !tasks.some(t => t.id === a) ? {id: a} : tasks.find(t => t.id === a)) === 'done' ? 'done' : ''}" data-k="${esc(a)}-${esc(b)}" d="M${p.x} ${y1}C${p.x} ${m} ${q.x} ${m} ${q.x} ${y2}" vector-effect="non-scaling-stroke"/>`; };
  const total = rows.length * (H + GAP) - GAP;
  return `<div class="map" style="height:${total}px"><div class="map-labels" aria-hidden="true">${rows.map((r, y) => `<div style="top:${y * (H + GAP)}px"><b>${r.label}</b><span>${r.note}</span></div>`).join('')}</div>
    <div class="map-area"><svg viewBox="0 0 100 ${total}" preserveAspectRatio="none" aria-hidden="true">${edges.map(line).join('')}</svg>
    <ol>${rows.flatMap(r => r.nodes.map(n => {
    const a = agents[n.id], st = stateOf(n), wait = (n.depends_on || []).filter(id => tasks.find(t => t.id === id)?.status !== 'done');
    const sub = st === 'working' ? (a.live_chars ? `receiving, ${fmtNum(a.live_chars)} characters` : 'waiting for the model') : st === 'waiting' ? (ended ? 'Not reached' : wait.length ? `Waiting for ${wait.join(' and ')}` : 'Not started') : a?.started_at ? `${roleOf(n.role)}, ${fmtDuration(secs(a.started_at, a.finished_at))}${a.failed_calls ? `, ${plural(a.failed_calls, 'failed request')}` : ''}` : roleOf(n.role);
    return `<li data-k="n-${esc(n.id)}" style="left:${at[n.id].x}%;top:${at[n.id].y}px;--n:${r.nodes.length}"><button class="node ${st}" data-do="agent" data-id="${esc(n.id)}" aria-pressed="${M.agent === n.id}" ${a ? '' : 'disabled'} title="${esc(n.title)}">
      <span class="node-title">${tasks.includes(n) ? `<i>${esc(n.id)}</i>` : ''}${esc(n.title)}</span><span class="node-sub">${status(st, st === 'waiting' ? sub : `${say(st)}`)}${st === 'waiting' ? '' : `<small>${esc(sub)}</small>`}</span></button></li>`; })).join('')}</ol></div></div>`;
}
function workPart(d) {
  const alerts = missionAlerts(d), busy = workers(d);
  return `<div class="split-pane-page ${M.agent ? 'has-agent' : ''}"><div class="scroll-area">${alerts.length ? `<div class="stack">${alerts.join('')}</div>` : ''}
      ${d.status === 'queued' ? empty('Waiting for its turn', 'The lead starts planning when the current mission ends.') : workMap(d)}</div>
    <aside class="inspector" aria-label="${M.agent ? 'Agent details' : 'Team'}" tabindex="0">${M.agent ? agentPanel() : `
      <section class="panel"><h2>${d.live ? 'Working now' : 'Team'}</h2>${d.live ? (busy.length ? `<ul class="team">${busy.map(w => `<li data-k="${esc(w.id)}"><b>${esc(roleOf(w.role))}</b><span>${esc(jobOf(w))}</span><small class="mono">${esc(w.actual_model || w.model || 'choosing a model')}</small></li>`).join('')}</ul>` : '<p class="muted">No one at this moment.</p>') : teamTable(d)}
        <p class="fine">Select a step to read its assignment, answer, files and model requests.</p></section>
      ${recovery(d)}
      ${d.live ? `<section class="panel"><div class="panel-head"><h2>Models for the next step</h2><a class="link" href="#models">All models</a></div>${fleet().map(p => `<div class="kv"><span>${esc(p.name)}</span>${status(p.kind || 'off', p.text, p.kind)}</div>`).join('') || '<p class="muted">No provider is connected.</p>'}</section>` : ''}`}</aside></div>`;
}
const teamTable = d => `<div class="kvs">${Object.values(d.agents || {}).filter(a => a.call_count).map(a => `<div class="kv" data-k="${esc(a.id)}"><span>${esc(roleOf(a.role))}<small>${esc(a.title)}</small></span><span class="mono">${esc(a.actual_model || a.model || '')}<small>${fmtNum(a.tokens)} tokens</small></span></div>`).join('') || '<p class="muted">No model was used.</p>'}</div>`;
function agentPanel() {
  const x = M.detail, close = `<button class="btn ghost icon sm" data-do="agent-close" aria-label="Close agent details">${icon('close')}</button>`;
  if (!x) return `<div class="panel-head"><h2>Loading</h2>${close}</div>${skeleton(4)}`;
  const a = x.agent, out = a.output || {};
  return `<div class="panel-head sticky"><h2>${a.id && x.task ? `<span class="mono muted">${esc(a.id)}</span> ` : ''}${esc(a.title)}</h2>${close}</div>
    <div class="kvs">${kv('Role', esc(roleOf(a.role)))}${kv('State', status(unfinished(M.data, a.id) ? 'more' : a.status))}${kv('Model', `<span class="mono">${esc(a.actual_model || a.model || 'none, SWARM does this itself')}</span>`)}${kv('Time', a.started_at ? fmtDuration(secs(a.started_at, a.finished_at)) : '')}</div>
    ${x.task ? `<h3>Assignment</h3><p>${esc(x.task.instructions)}</p>${x.task.acceptance?.length ? `<h3>Done when</h3>${list(x.task.acceptance)}` : ''}${x.task.files?.length ? `<h3>Files it may change</h3>${list(x.task.files, f => `<span class="mono">${esc(f)}</span>`)}` : ''}` : ''}
    ${unfinished(M.data, a.id) ? '<p class="muted">It made its change, but the checks SWARM ran afterwards still found a problem.</p>' : ''}
    ${out.summary ? `<h3>Result</h3><p>${esc(out.summary)}</p>` : ''}
    ${out.findings?.length ? `<h3>Findings</h3>${list(out.findings, f => `<b>${esc(f.severity)}</b> ${esc(f.file)} ${esc(f.issue)}`)}` : ''}
    ${out.handoff?.interfaces?.length ? `<h3>Handed on</h3>${list(out.handoff.interfaces, i => `<span class="mono">${esc(i)}</span>`)}` : ''}
    ${Object.keys(x.diffs).length ? `<h3>Changes</h3>${Object.entries(x.diffs).map(([f, t]) => `<details data-k="d-${esc(f)}"><summary class="mono">${esc(f)}</summary><pre class="log">${esc(t)}</pre></details>`).join('')}` : ''}
    ${x.tools.length ? `<h3>Tool use</h3>${list(x.tools, t => `<b>${esc(t.kind)}</b> ${esc(t.preview || '')} <span class="muted">${esc(t.event || t.status || '')}</span>`)}` : ''}
    ${a.calls.length ? `<h3>Model requests</h3>${a.calls.map((c, i) => `<details data-k="c-${i}"><summary>${status(c.ok ? 'used' : 'unused', c.ok ? 'Used' : 'Not used', c.ok ? 'ok' : 'err')} <span class="mono">${esc(c.actual_model || c.model)}</span> ${c.latency_ms ? `${(c.latency_ms / 1000).toFixed(1)}s` : ''}</summary>
      ${c.error ? `<p>${esc(c.error)}</p>` : ''}<h4>Sent</h4><pre class="log">${esc(c.prompt)}</pre>${c.response ? `<h4>Received</h4><pre class="log">${esc(c.response)}</pre>` : ''}</details>`).join('')}` : ''}`;
}
DO.agent = el => { const id = el.dataset.id; Object.assign(M, {agent: M.agent === id ? null : id, detail: null}); drawMission(); if (M.agent) { document.querySelector('.inspector').scrollTop = 0; readMission(); } };
DO['agent-close'] = () => { const was = M.agent; Object.assign(M, {agent: null, detail: null}); drawMission(); document.querySelector(`[data-do="agent"][data-id="${CSS.escape(was)}"]`)?.focus(); };

function checksPart(d) {
  const v = d.validation, t = d.final_test, rv = d.review, fails = (d.attempts || []).filter(a => a.error), out = t && [t.stdout ?? t.output, t.stderr].filter(Boolean).join('\n');
  if (!v && !t && !rv && !fails.length) return `<div class="scroll-area">${empty('Nothing has been checked yet', 'SWARM runs the tests itself once the files are written. The lead may read the result over, and SWARM says here who did.')}</div>`;
  return `<div class="scroll-area"><div class="split-page"><div>
      ${v || t ? `<section class="panel"><div class="panel-head"><h2>Latest check run</h2>${v || t.exit_code !== undefined ? status('check', (v ? v.passed : t.exit_code === 0) ? 'Passed' : 'Failed', (v ? v.passed : t.exit_code === 0) ? 'ok' : 'err') : ''}</div>
        <div class="table-wrap"><table><thead><tr><th>Command</th><th>Result</th></tr></thead><tbody>${t?.argv ? `<tr><td class="mono">${esc(t.argv.join(' '))}</td><td>${t.total ? `${t.passed} of ${t.total} tests passed, ` : ''}exit ${t.exit_code}</td></tr>` : ''}${(v?.checks || []).map(c => `<tr><td class="mono">${esc(c.argv.join(' '))}</td><td>exit ${esc(c.exit_code ?? c.status)}</td></tr>`).join('')}</tbody></table></div>
        ${v?.problems?.length ? `<h3>Problems</h3><pre class="log">${esc(v.problems.join('\n\n'))}</pre>` : ''}
        ${out ? `<details data-k="out"><summary>Test output</summary><pre class="log">${esc(out)}</pre></details>` : ''}</section>` : ''}
      ${rv ? `<section class="panel"><div class="panel-head"><h2>Review</h2>${['skipped', 'same_ai'].includes(rv.state) ? status('review', rv.state === 'skipped' ? 'Not reviewed' : 'Same AI', 'warn') : status(rv.verdict)}</div><p>${esc(rv.summary || rv.why || '')}</p>${rv.critical_issues?.length ? `<h3>Must be fixed</h3>${list(rv.critical_issues)}` : ''}${rv.suggestions?.length ? `<h3>Suggestions</h3>${list(rv.suggestions)}` : ''}</section>` : ''}
      ${fails.length ? `<section class="panel"><h2>Attempts that failed</h2>${list(fails, a => `<span class="mono">${esc(a.model_key)}</span> ${esc(a.error)}`)}</section>` : ''}
    </div><div>
      ${rv && rv.state !== 'skipped' ? `<section class="panel"><h2>Reviewer</h2>${kv('Model', `<span class="mono">${esc(rv.reviewer_model || rv.by || 'none')}</span>`)}${rv.independent === undefined ? '' : kv('Different model from the authors', rv.independent ? 'Yes' : 'No')}</section>` : ''}
      ${d.repairs?.length ? `<section class="panel"><h2>Repairs</h2>${list(d.repairs, r => esc(r.fix || r.problem?.split('\n')[0] || 'Repaired'))}</section>` : ''}
      ${isMission(d) && d.plan_detail?.tests?.length ? `<section class="panel"><h2>Tests in the plan</h2><p class="mono">${esc(d.plan_detail.tests.join(' '))}</p></section>` : ''}
    </div></div></div>`;
}

const countLines = t => { let add = 0, del = 0; for (const l of t.split('\n')) { if (l.startsWith('+') && !l.startsWith('+++')) add++; else if (l.startsWith('-') && !l.startsWith('---')) del++; } return [add, del]; };
function changesPart(d) {
  const all = M.diffs;
  if (!all && M.id !== 'current') { readMission(); return `<div class="scroll-area">${skeleton(6)}</div>`; }
  const files = Object.keys(all || {});
  if (!files.length) return `<div class="scroll-area">${empty('No changes recorded', d.live ? 'Files appear here when a specialist has written them.' : 'This run did not change any files.')}</div>`;
  const line = l => `<span class="${l.startsWith('+') && !l.startsWith('+++') ? 'add' : l.startsWith('-') && !l.startsWith('---') ? 'del' : /^(@@|---|\+\+\+)/.test(l) ? 'hdr' : ''}">${esc(l)}</span>`;
  return `<div class="diff-page"><nav class="diff-files" aria-label="Changed files">${files.map((f, i) => { const [a, b] = countLines(all[f]); return `<button data-do="diff-jump" data-i="${i}"><span class="mono">${esc(f)}</span><small><b class="plus">+${a}</b> <b class="minus">-${b}</b></small></button>`; }).join('')}</nav>
    <div class="scroll-area">${files.map((f, i) => `<section class="diff" id="diff-${i}"><h2 class="mono">${esc(f)}</h2><pre tabindex="0">${all[f].split('\n').map(line).join('')}</pre></section>`).join('')}</div></div>`;
}
DO['diff-jump'] = el => $('diff-' + el.dataset.i).scrollIntoView({block: 'start', behavior: calm.matches ? 'auto' : 'smooth'});

/* ---------- Mission controls ---------- */
DO['mission-pause'] = async () => { await act(() => post('/api/missions/pause', {run_id: M.data.id, paused: !M.data.paused})); await refreshState(); };
DO['mission-stop'] = () => act(() => post('/api/cancel'), 'Stopping. Finished work is kept.').then(refreshState);
const resume = async id => { if (await act(() => post('/api/resume', {run_id: id, extra_attempts: 3}), 'Resuming')) { REC.delete(id); await refreshState(); if (M.id === id) readMission(); } };
DO['mission-resume'] = () => resume(M.data.id);
async function handoff(id) {
  const r = await act(() => api(`/api/missions/${id}/handoff`), 'Notes saved to your downloads');
  if (!r) return;
  const a = Object.assign(document.createElement('a'), {href: URL.createObjectURL(new Blob([r.handoff], {type: 'text/markdown'})), download: `mission-notes-${id}.md`});
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}
async function undo(d) {
  if (!await ask({title: 'Undo this mission\'s file changes?', text: `${plural(d.files_written.length, 'file')} will go back to how they were before it started. Files you edited since are left alone.`, action: 'Undo file changes', danger: true})) return;
  const r = await act(() => post('/api/missions/revert', {run_id: d.id}));
  if (!r) return;
  toast(`${r.restored.length} restored, ${r.set_aside.length} set aside, ${r.skipped.length} left alone`, 'ok');
  REC.delete(d.id);
  readMission();
}
DO['mission-menu'] = el => {
  const d = M.data, project = S.projects.find(p => p.path === d.workspace);
  menu(el, [d.plan_detail && {label: 'Save its notes', hint: 'for a person or another AI', run: () => handoff(d.id)}, project && {label: 'Open its files', run: async () => { if (await switchWorkspace(project.path)) go('files'); }},
    {label: 'Copy the goal', run: () => navigator.clipboard.writeText(d.goal).then(() => toast('Goal copied', 'ok'), () => toast('The browser did not allow copying.', 'err'))},
    ...(!d.live && d.files_written.length && !d.reverted ? ['-', {label: 'Undo file changes', danger: true, run: () => undo(d)}] : [])]);
};
DO.guide = async () => {
  const text = $('guideText').value.trim();
  if (!text) return $('guideText').focus();
  if (await act(() => post('/api/missions/guide', {run_id: M.id, text}), 'Sent to the team')) { $('guideText').value = ''; refreshState(); }
};

/* ---------- Activity ----------
   One reading of every recorded event: missions, computer actions, and problems in this window. */
const LEVELS = {ok: 'Success', warn: 'Warning', err: 'Failure', wait: 'Waiting', '': 'Information'};
function levelOf(e) {
  const t = e.type, m = e.message || '';
  if (/failed|^error/.test(t) || (t === 'test_result' && /failed/i.test(m)) || (t === 'review_result' && /needs_fix/.test(m))) return 'err';
  if (/blocked|cancelled|repair_started|paused|checkpoint_warning/.test(t) && t !== 'unpaused') return 'warn';
  if (t === 'waiting_for_quota') return 'wait';
  if (/completed|plan_ready|files_written|test_result|review_result|final_verification/.test(t)) return 'ok';
  return '';
}
const AUDIT = {approval_requested: ['wait', 'Asked for approval'], approved: ['ok', 'Approved'], denied: ['warn', 'Denied'], expired: ['warn', 'Expired'], allowed: ['', 'Allowed by the rules'], blocked: ['err', 'Refused'], invalid: ['err', 'Not valid'], finished: ['ok', 'Finished']};
const missionEvents = d => (d?.events || []).map(e => ({at: e.at, level: levelOf(e), source: 'mission', who: roleOf(e.role), text: e.message, run: d.id, goal: d.goal}));
const auditEvents = () => (O.data?.audit || []).map(a => { const [level, word] = AUDIT[a.event] || ['', say(a.event || a.status)]; return {at: a.at, level: a.event === 'finished' && a.error ? 'err' : level, source: 'computer', who: roleOf(a.requester?.role), text: `${word}: ${say(a.kind)}. ${a.preview || ''}${a.error ? ` ${a.error}` : ''}`, run: a.requester?.run_id}; });
const FILTERS = {};
function eventView(key, events, sources) {
  const f = FILTERS[key] ??= {q: '', level: 'all', source: 'all', max: 50}, q = f.q.trim().toLowerCase();
  const found = events.filter(e => (f.level === 'all' || e.level === f.level) && (f.source === 'all' || e.source === f.source) && (!q || `${e.who} ${e.text} ${e.goal || ''}`.toLowerCase().includes(q))).sort((a, b) => (a.at < b.at ? 1 : -1));
  let day = '';
  const rows = found.slice(0, f.max).map(e => {
    const name = dayName(e.at), head = name === day ? '' : `<tr class="day"><th colspan="${sources ? 5 : 4}" scope="rowgroup">${esc(name)}</th></tr>`;
    day = name;
    return `${head}<tr><td class="num muted"><time datetime="${esc(e.at)}">${time(e.at)}</time></td><td>${status('level', LEVELS[e.level], e.level === 'wait' ? 'warn' : e.level)}</td><td>${esc(e.who)}</td><td class="wrap">${esc(e.text)}</td>${sources ? `<td class="from">${e.goal ? `<a href="#mission/${esc(e.run)}" title="${esc(e.goal)}">${esc(e.goal)}</a>` : {computer: 'Computer action', window: 'This window'}[e.source] || ''}</td>` : ''}</tr>`;
  }).join('');
  const pick = (name, label, options) => `<select class="field" data-do="event-filter" data-key="${key}" data-f="${name}" aria-label="${label}">${options.map(([v, t]) => `<option value="${v}" ${f[name] === v ? 'selected' : ''}>${t}</option>`).join('')}</select>`;
  return `<div class="filters"><input class="field" id="ev-${key}" data-type="event-search" data-key="${key}" placeholder="Search events" aria-label="Search events">
      ${pick('level', 'Level', [['all', 'Every level'], ...Object.entries(LEVELS)])}${sources ? pick('source', 'Source', [['all', 'Every source'], ['mission', 'Missions'], ['computer', 'Computer actions'], ['window', 'This window']]) : ''}<span class="muted" role="status">${plural(found.length, 'event')}</span></div>
    ${rows ? `<div class="table-wrap"><table class="events"><thead><tr><th>Time</th><th>Level</th><th>Who</th><th>What happened</th>${sources ? '<th>Where</th>' : ''}</tr></thead><tbody>${rows}</tbody></table></div>` : empty(events.length ? 'Nothing matches' : 'Nothing has happened yet', events.length ? 'Try other words or another level.' : 'Events appear here as work goes on.')}
    ${found.length > f.max ? `<button class="btn secondary sm" data-do="event-more" data-key="${key}">Show 50 more</button>` : ''}`;
}
const redrawEvents = key => (key === 'all' ? drawActivity() : drawMission());
DO['event-search'] = el => { Object.assign(FILTERS[el.dataset.key], {q: el.value, max: 50}); redrawEvents(el.dataset.key); };
DO['event-filter'] = el => { Object.assign(FILTERS[el.dataset.key], {[el.dataset.f]: el.value, max: 50}); redrawEvents(el.dataset.key); };
DO['event-more'] = el => { FILTERS[el.dataset.key].max += 50; redrawEvents(el.dataset.key); };
const activityPart = d => `<div class="scroll-area">${eventView('one', missionEvents(d), false)}</div>`;
const RECENT = 15;
function drawActivity() {
  if (!S.state) return paint($('view-activity'), skeleton(10));
  const events = [...S.runs.slice(0, RECENT).flatMap(r => missionEvents(known(r))), ...auditEvents(), ...S.log.map(l => ({at: l.at, level: 'err', source: 'window', who: 'SWARM', text: l.message}))];
  paint($('view-activity'), `${eventView('all', events, true)}<p class="fine">From the latest ${RECENT} missions and the latest 80 computer actions. A mission's own Activity tab shows its latest 120 events.</p>`);
}
PAGES.activity = {title: 'Activity', note: 'What SWARM did, step by step.', open() { drawActivity(); this.tick(); }, tick() { drawActivity(); readOperator().then(drawActivity); learn(S.runs.slice(0, RECENT), drawActivity); }};
