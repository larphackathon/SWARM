/* Every AI SWARM can use, and how it is right now: at work, ready, or what is wrong with it.
   The engine says so (GET /api/ais). An older engine does not, so the same is read from its accounts, Claude and local models. */
const AI = {list: null, old: false, at: 0, reading: null, error: null};
const AI_SAY = {untested: ['Not tested yet', ''], working: ['Working', 'run'], ready: ['Ready', 'ok'], starting: ['Starting', 'run'], resting: ['Resting', 'warn'], problem: ['Not working', 'err'], offline: ['Not running', ''], off: ['Turned off', '']};
const stateOf = a => (a.limit_reached ? ['Limit reached', 'warn'] : AI_SAY[a.state] || [say(a.state), '']);
const AI_ORDER = ['working', 'ready', 'starting', 'problem', 'resting', 'offline', 'off'];

function readAis() {
  const every = AI.old ? 10000 : ['chat', 'overview', 'specialists', 'accounts'].includes(S.view) ? 2000 : 10000;
  if (AI.reading || Date.now() - AI.at < every) return AI.reading || Promise.resolve();
  return AI.reading = (AI.old ? derive() : api('/api/ais').then(r => { AI.changes = r.changes; return r.ais; }).catch(e => { if (e.status !== 404) throw e; AI.old = true; return derive(); }))
    .then(withUse).then(list => { noticeChanges(list); AI.list = list; AI.error = null; }, e => { AI.error = e; })
    .finally(() => { AI.reading = null; AI.at = Date.now(); drawStatus(); });
}
async function derive() {
  const [a, c, pc] = await Promise.all([api('/api/accounts'), api('/api/claude').catch(() => null), api('/api/runtime').catch(() => null)]);
  const busy = p => workers(S.live).find(w => String(w.model || '').startsWith(p + ':')), out = [];
  const add = (id, name, place, state, why = '', more = {}) => out.push({id, name, place, seat: null, state, why, until: null, doing: '', fix: null, ...more});
  if (c?.installed) {
    const w = busy('claude'), st = !c.enabled ? 'off' : w ? 'working' : {ready: 'ready', resting: 'resting'}[c.status] || 'problem';
    add('claude', 'Claude', 'cloud', st, ['working', 'ready', 'off'].includes(st) ? '' : c.why, {until: c.resting_until, seat: ['working', 'ready'].includes(st) ? 'lead' : null, fix: {label: st === 'off' ? 'Turn on' : 'Look', to: 'resources'}});
  }
  for (const r of pc?.runtimes || []) {
    if (r.state === 'not_installed') continue;
    const st = {ready: 'ready', busy: 'working', starting: 'starting', failed: 'problem'}[r.state] || 'offline';
    add(r.id, r.name, 'pc', st, r.error || (st === 'offline' ? r.why_not || 'Nobody has started it.' : ''), {fix: {label: st === 'offline' && r.can_start ? 'Start it' : 'Look', to: 'resources/pc'}});
  }
  for (const x of a.accounts || []) {
    if (x.source === 'local') continue;
    const w = busy(x.provider), rest = x.cooldown_s > 0, bad = x.last_error && x.status !== 'connected';
    add(x.id, brandOf(x.provider), 'cloud', !x.enabled ? 'off' : rest ? 'resting' : bad ? 'problem' : w ? 'working' : 'ready', rest ? x.cooldown_reason || 'It reached a limit.' : bad ? x.last_error : '', {until: x.cooldown_until, doing: w ? jobOf(w) : '', fix: {label: bad ? 'Fix it' : 'Look', to: 'accounts'}});
  }
  return out;
}
/* ---------- How much is used ----------
   A bar appears only where a provider reports a limit, or SWARM counted against a known one. Everything else is said to be unknown.
   An engine that does not send the numbers with each AI has them in its accounts. */
const USE = {accounts: [], at: 0};
async function withUse(list) {
  if (!list || list.every(a => a.limits)) return list;
  if (Date.now() - USE.at > 15000) {
    USE.at = Date.now();
    try { USE.accounts = (await api('/api/accounts')).accounts || []; } catch (e) { note('The use of the accounts could not be read: ' + e.message); }
  }
  return list.map(a => { const x = USE.accounts.find(x => x.id === a.id); return a.limits || !x ? a : {...a, limits: x.limits || [], today: {requests: x.requests_today || 0}}; });
}
/* The used part of one limit, from 0 to 1, or null when it is not known. A period that has ended says nothing about now. */
const usedOf = l => { const n = l.resets_at && Date.parse(l.resets_at) < Date.now() ? null : l.unit === 'percent' ? l.used ?? (l.remaining == null ? null : 100 - l.remaining) : !(l.limit > 0) ? null : l.used ?? (l.remaining == null ? null : l.limit - l.remaining), of = l.unit === 'percent' ? 100 : l.limit; return n == null ? null : Math.max(0, Math.min(1, n / of)); };
/* The limit that ends first decides. */
const tightest = a => (a.limits || []).map(l => ({l, used: usedOf(l)})).filter(x => x.used != null).sort((x, y) => y.used - x.used)[0] || null;
const guessed = l => l.source === 'estimated';
const pctUsed = (l, used) => `${guessed(l) ? 'About ' : ''}${Math.round(used * 100)}% used`;
const bar = (used, label) => `<progress class="use ${used >= .9 ? 'full' : used >= .7 ? 'high' : ''}" max="100" value="${Math.round(used * 100)}" aria-label="${esc(label)}"></progress>`;
/* A small bar for lists and buttons. */
function meter(a) {
  if (a.place === 'pc') return '';
  const x = tightest(a);
  return x ? `<span class="meter" title="${esc(`${x.l.name}: ${pctUsed(x.l, x.used)}`)}">${bar(x.used, `${x.l.name}, used`)}<small>${guessed(x.l) ? '~' : ''}${Math.round(x.used * 100)}%</small></span>`
    : '<span class="meter" title="The provider does not report how much is used"><i class="use none"></i><small>Unknown</small></span>';
}
const todayOf = a => (a.today?.requests ? `${plural(a.today.requests, 'request')} today` : '');
/* The mark of an AI, with the mark of its state on it: disc ready, beating disc working, half disc resting, diamond not working, ring off. */
/* An account that carries a name of its own keeps the mark of its provider. */
const markName = a => { const name = aiName(a.name), of = /^([a-z]+)-/.exec(a.id || '')?.[1]; return FAMILY.some(([is]) => is.test(name)) || !(BRAND[of] || AC.providers?.[of]) ? name : shortBrand(of); };
const aiMarked = (a, seat = '') => { const [word, kind] = stateOf(a); return `<span class="marked">${aiFace(markName(a), seat)}<span class="st ${kind}" data-state="${esc(a.state)}"><span class="sr">${esc(word)}</span></span></span>`; };
/* All AIs at a glance: one mark for each. */
const ticks = all => `<span class="ticks" aria-hidden="true">${[...all].sort((a, b) => AI_ORDER.indexOf(a.state) - AI_ORDER.indexOf(b.state)).slice(0, 12).map(a => `<i class="st ${stateOf(a)[1]}" title="${esc(aiName(a.name))}: ${esc(stateOf(a)[0])}"></i>`).join('')}</span>`;

/* ---------- When one runs out ----------
   The engine lists every change to another account. An older one does not, so SWARM's window notices the change of state itself. */
const TOLD = {ids: new Set(JSON.parse(localStorage.getItem('swarm-told') || '[]')), own: []};
const canDo = a => a.can_answer ?? ['ready', 'working'].includes(a.state);
function noticeChanges(list) {
  const gone = !AI.changes && AI.list && list?.find(a => a.state === 'resting' && ['ready', 'working'].includes(AI.list.find(b => b.id === a.id)?.state));
  if (gone) { const at = new Date().toISOString(); TOLD.own = [{id: gone.id + at, at, from: gone, reason: 'it reached a limit', until: gone.until, warn: true, left: list.filter(canDo).length}]; }
  setTimeout(drawTakeover);
}
/* Only what still matters: a limit that has not come back, or a change of the last hour. */
const toTell = () => (AI.changes || TOLD.own).filter(c => c.warn && !TOLD.ids.has(c.id) && (c.until ? Date.parse(c.until) > Date.now() : Date.now() - Date.parse(c.at) < 3600000));
const whoOf = (x, y) => esc(aiName(x.name)) + (x.account && x.account !== x.name && (y?.name === x.name || !y) ? ` (${esc(x.account)})` : ''); // two accounts of one AI need their own names
const changeText = c => c.kind === 'low' ? `<b>${whoOf(c.from, c.to)}</b> has less than 10% left. ${c.to ? `<b>${whoOf(c.to, c.from)}</b> is getting ready to take over.` : 'SWARM prepares the work for another AI.'}` : `<b>${whoOf(c.from, c.to)}</b>: ${esc(c.reason || 'it stopped')}. ${c.to ? `<b>${whoOf(c.to, c.from)}</b> took over.` : c.left ? `${plural(c.left, 'other AI', 'other AIs')} can go on.` : (AI.list || []).some(canDo) ? 'Another AI takes over at your next message.' : 'No other AI can take over now.'}`;
function drawTakeover() {
  const all = toTell(), c = all[0], left = c?.until ? (Date.parse(c.until) - Date.now()) / 1000 : 0, stuck = c && !c.to && !(AI.list || []).some(canDo);
  paint($('takeover'), !c ? '' : `<div class="callout ${stuck ? 'err' : 'warn'}">${aiFace(markName(c.from))}${c.to ? `${icon('chevron')}${aiFace(markName(c.to))}` : ''}<div><p>${changeText(c)}</p>
    <small>${[left > 0 && `${c.kind === 'low' ? 'Renews' : `${esc(aiName(c.from.name))} is back`} in ${fmtDuration(left)}, at ${dayName(c.until) === 'Today' ? '' : `${dayName(c.until)} `}${time(c.until).slice(0, 5)}`, all.length > 1 && `${all.length - 1} more`].filter(Boolean).join(', ')}</small></div>
    ${stuck ? '<button class="btn sm" data-do="add-account">Add an account</button>' : '<a class="btn secondary sm" href="#accounts">See use</a>'}<button class="btn ghost icon sm" data-do="takeover-ok" aria-label="Dismiss">${icon('close')}</button></div>`);
}
DO['takeover-ok'] = () => { for (const c of toTell()) TOLD.ids.add(c.id); localStorage.setItem('swarm-told', JSON.stringify([...TOLD.ids].slice(-60))); drawTakeover(); };
/* When the other one is back, in a few words. */
const backAt = c => (c.until && c.kind !== 'low' && Date.parse(c.until) > Date.now() ? ` Back ${dayName(c.until) === 'Today' ? '' : `${dayName(c.until)} `}at ${time(c.until).slice(0, 5)}.` : '');
/* Every change, also the quiet ones. */
const changesPanel = () => (AI.changes?.length ? `<section class="panel" data-k="changes"><div class="panel-head"><h2>Recent switches</h2><a class="link" href="#resources/switches">In missions</a></div><ul class="changes">${AI.changes.slice(0, 6).map(c => `<li data-k="${esc(c.id)}"><span class="st ${c.warn ? 'warn' : ''}"></span><span>${changeText(c)}${backAt(c)}</span><time>${ago(c.at)}</time></li>`).join('')}</ul></section>` : '');

/* One line for each AI: who it is, how much is used, and the reason when it cannot work. */
function aiRow(a) {
  const [word, kind] = stateOf(a), left = a.until ? (Date.parse(a.until) - Date.now()) / 1000 : 0, well = ['working', 'ready', 'starting'].includes(a.state);
  const text = a.state === 'working' ? a.doing : [!well && left > 0 && `Back in ${fmtDuration(left)}.`, a.why].filter(Boolean).join(' ');
  return `<li class="ai ${esc(a.state)}" data-k="${esc(a.id)}">${aiMarked(a, a.seat || '')}<div><b>${esc(aiName(a.name))}</b>${a.seat ? `<span class="tag">${esc(SEAT[a.seat] || say(a.seat))}</span>` : ''}<small>${a.place === 'pc' ? 'On this PC' : a.model ? esc(aiName(a.model)) : 'Cloud'}</small></div>
    <div>${a.place === 'pc' ? '<small>No limit</small>' : meter(a)}${todayOf(a) ? `<small>${todayOf(a)}</small>` : ''}</div>
    <div>${status(a.state, word, kind)}${text ? `<p class="${a.state === 'problem' ? 'bad' : ''}" title="${esc(text)}">${esc(text)}</p>` : ''}</div>${a.fix && !well ? `<a class="btn secondary sm" href="#${esc(a.fix.to)}">${esc(a.fix.label)}</a>` : '<span></span>'}</li>`;
}
const sortedAis = () => [...AI.list].sort((a, b) => !a.seat - !b.seat || Object.keys(SEAT).indexOf(a.seat) - Object.keys(SEAT).indexOf(b.seat) || AI_ORDER.indexOf(a.state) - AI_ORDER.indexOf(b.state));
function aiPanel() {
  const all = AI.list && sortedAis(), ok = (AI.list || []).filter(a => ['working', 'ready'].includes(a.state)).length;
  return `<section class="panel ais" data-k="ais"><div class="panel-head"><h2>Your AIs</h2>${all ? `${ticks(all)}<span class="muted">${ok} of ${all.length} can work now</span>` : ''}</div>
    ${!all ? (AI.error ? `<p class="bad">${esc(AI.error.message)}</p>` : skeleton(3)) : all.length ? `<ul>${all.map(aiRow).join('')}</ul>` : '<p class="muted">No AI is connected yet.</p><div class="row"><button class="btn sm" data-do="add-account">Connect an account</button></div>'}</section>`;
}
