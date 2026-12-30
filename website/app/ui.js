/* SWARM interface parts used by every page: formatting, live drawing, status words, menus, dialogs, tips, messages and requests.
   Loaded first. app.js holds the shell and the project tools, missions.js the missions, platform.js the other pages. */
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const base = p => String(p || '').split(/[\\/]/).pop();
const icon = name => `<svg aria-hidden="true"><use href="#i-${name}"/></svg>`;
const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;
const list = (items, fn = esc) => (items?.length ? `<ul class="plain">${items.map(i => `<li>${fn(i)}</li>`).join('')}</ul>` : '');
const flip = (arr, k) => (arr.includes(k) ? arr.filter(x => x !== k) : [...arr, k]);

/* ---------- Numbers and times ---------- */
function fmtNum(n) {
  n = Number(n || 0);
  if (n >= 1000000) return (n / 1000000).toFixed(2) + 'M';
  if (n >= 1000) return (n / 1000).toFixed(1) + 'k';
  return String(n);
}
function fmtDuration(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
  return h ? `${h}h ${m}m` : m ? `${m}m ${s}s` : `${s}s`;
}
const secs = (a, b) => (a ? Math.max(0, Math.round(((b ? Date.parse(b) : Date.now()) - Date.parse(a)) / 1000)) : 0);
const time = iso => (iso ? new Date(iso).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'}) : '');
function dayName(iso) {
  const d = new Date(iso), days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 86400000);
  return days === 0 ? 'Today' : days === 1 ? 'Yesterday' : d.toLocaleDateString([], {weekday: 'long', day: 'numeric', month: 'long'});
}
function ago(iso) {
  const m = Math.round((Date.now() - Date.parse(iso)) / 60000);
  if (!Number.isFinite(m)) return '';
  if (m < 1) return 'just now';
  if (m < 60) return `${m} min ago`;
  if (m < 1440) return `${Math.floor(m / 60)} h ago`;
  return new Date(iso).toLocaleDateString([], {day: 'numeric', month: 'short'});
}

/* ---------- Words and status ---------- */
const SAY = {succeeded: 'Done', done: 'Done', failed: 'Failed', more: 'More to fix', running: 'Running', working: 'Working', cancelled: 'Stopped', stopped: 'Stopped', interrupted: 'Interrupted', blocked: 'Blocked', queued: 'Queued', waiting: 'Waiting', pending: 'Waiting', pass: 'Passed', needs_fix: 'Needs fixes', skipped: 'Skipped', cooldown: 'Resting', powershell: 'PowerShell', open_url: 'Open web address', app_action: 'Use a connected app'};
const say = st => SAY[st] || String(st ?? '').replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
const TONES = {succeeded: 'ok', done: 'ok', pass: 'ok', running: 'run', working: 'run', failed: 'err', cancelled: 'warn', stopped: 'warn', interrupted: 'warn', blocked: 'warn', needs_fix: 'warn', more: 'warn', cooldown: 'warn'};
const tone = st => TONES[st] || '';
/* A colored dot and a word, so color is never the only signal. */
const status = (st, text = say(st), kind = tone(st)) => `<span class="st ${kind}" data-state="${esc(st)}">${esc(text)}</span>`;
const BRAND = {freellmapi: 'FreeLLMAPI', openrouter: 'OpenRouter', gemini: 'Google Gemini', groq: 'Groq', ollama: 'Ollama', muse: 'Muse', local: 'On this PC', claude: 'Claude Code', nvidia: 'NVIDIA', cloudflare: 'Cloudflare Workers AI', zai: 'Z.ai'};
const brandOf = p => BRAND[p] || p;
const ROLE = {mainlead: 'Lead', lead: 'Lead', builder: 'Builder', specialist: 'Specialist', architect: 'Architect', backend: 'Backend', frontend: 'Frontend', database: 'Database', uiux: 'UI/UX', debugging: 'Debugging', testing: 'Testing', security: 'Security', documentation: 'Documentation', research: 'Research', performance: 'Performance', reviewer: 'Reviewer', operator: 'Operator', orchestrator: 'SWARM', owner: 'You', window: 'This window'};
const roleOf = r => ROLE[r] || say(r || 'SWARM');

/* SWARM sends the first 120 letters of a goal. Say so when there was more. */
const cut = goal => (goal?.length >= 120 ? goal.replace(/\s+\S*$/, '') + '\u2026' : goal);
/* A mark for each role, drawn for SWARM: the lead flies ahead of the others, the builder lays blocks, a specialist is a cut stone.
   With passed and tried tasks, a ring shows the share that passed. */
const MARKS = new Set(['lead', 'builder', 'specialist', 'architect', 'backend', 'frontend', 'database', 'uiux', 'debugging', 'testing', 'security', 'documentation', 'research', 'performance', 'reviewer', 'operator', 'orchestrator']);
const face = (role, ring = '', name = roleOf(role)) => { const mark = role === 'mainlead' ? 'lead' : MARKS.has(role) ? role : 'specialist'; return `<i class="face ${mark}" title="${esc(name)}"${ring}><svg aria-hidden="true"><use href="#r-${mark}"/></svg></i>`; };
/* ---------- Marks for the AIs ----------
   Each AI has its own mark, plain enough to tell apart at a glance. Most companies allow their logo only with written
   permission, so these are SWARM's own shapes, not imitations, and the name stands beside them. */
const FAMILY = [
  [/claude|opus|sonnet|haiku/i, 'Claude', '<path d="M4 17.5a8 8 0 0 1 16 0M8.7 17.5a3.3 3.3 0 0 1 6.6 0"/>'],
  [/gemini/i, 'Gemini', '<circle class="full" cx="9" cy="12" r="5.5"/><circle cx="15" cy="12" r="5.5"/>'],
  [/gemma/i, 'Gemma', '<path d="m12 3.5 8.5 8.5-8.5 8.5L3.5 12z"/><circle class="full" cx="12" cy="12" r="2.5"/>'],
  [/qwen/i, 'Qwen', '<rect class="full" x="4" y="4" width="7" height="7" rx="1.5"/><rect class="full" x="13" y="13" width="7" height="7" rx="1.5"/><circle cx="16.5" cy="7.5" r="2.8"/><circle cx="7.5" cy="16.5" r="2.8"/>'],
  [/nemotron|nvidia/i, 'Nemotron', '<path d="m5 12 7-7 7 7M5 19l7-7 7 7"/>'],
  [/gpt|openai|codex/i, 'GPT', '<path d="M11 5a7.5 7.5 0 1 0 8 8"/><circle class="full" cx="17" cy="7" r="3"/>'],
  [/llama(?!pi)/i, 'Llama', '<path d="M6.5 5v8a5.5 5.5 0 0 0 11 0V5"/>'],
  [/mistral|mixtral|codestral|devstral/i, 'Mistral', '<path d="M4 7.5q4-3 8 0t8 0M4 12.5q4-3 8 0t8 0M4 17.5q4-3 8 0t8 0"/>'],
  [/deepseek/i, 'DeepSeek', '<circle cx="12" cy="12" r="8"/><circle class="full" cx="12" cy="12" r="3.2"/>'],
  [/kimi/i, 'Kimi', '<circle class="full" cx="12" cy="12" r="4"/><ellipse cx="12" cy="12" rx="9.5" ry="3.8" transform="rotate(-35 12 12)"/>'],
  [/glm/i, 'GLM', '<path d="M6 5h12L6 19h12z"/>'],
  [/muse/i, 'Muse', '<path class="full" d="M15.5 4.5a8 8 0 1 0 4 11.5 7 7 0 0 1-4-11.5z"/>'],
  [/swarm/i, 'SWARM', '<circle cx="12" cy="8.3" r="4.3"/><circle cx="8.3" cy="14.7" r="4.3"/><circle cx="15.7" cy="14.7" r="4.3"/>']];
/* The same for the providers, whose name never stands in for a model's. */
const PLACE = [
  [/openrouter/i, '<circle class="full" cx="5.5" cy="12" r="2.6"/><path d="M8 12h4l5-5.5M12 12l5 5.5"/><circle cx="18.5" cy="5.5" r="2"/><circle cx="18.5" cy="18.5" r="2"/>'],
  [/antigravity/i, '<path d="M12 20V6M6.5 11 12 5.5l5.5 5.5"/><path d="M5 20h14"/>'],
  [/copilot/i, '<path d="M4 13.5a8 8 0 0 1 16 0v2a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3z"/><circle class="full" cx="9.3" cy="14" r="1.5"/><circle class="full" cx="14.7" cy="14" r="1.5"/>'],
  [/groq/i, '<path d="M5 8h9M3 12h12M5 16h9"/><circle class="full" cx="18.5" cy="12" r="2.8"/>'],
  [/freellm|gateway/i, '<path d="M5 20v-8a7 7 0 0 1 14 0v8"/><path d="M12 20v-7"/><circle class="full" cx="12" cy="10.5" r="1.8"/>'],
  [/cloudflare/i, '<path d="M4 9h16M4 15h10"/><circle class="full" cx="18" cy="15" r="2.4"/>'],
  [/z\.ai|zhipu/i, '<path d="M6 5h12L6 19h12z"/>']];
/* A model id becomes the name people know. A name that is already one stays. */
const aiName = model => {
  const text = String(model || '');
  if (!text || !/[/:]|^[a-z0-9]+([-.][a-z0-9.]+)+$/.test(text)) return text;
  return FAMILY.find(([is]) => is.test(text))?.[1] || (/(^|:)(sample-)?auto$/.test(text) ? 'Free model' : '') || text.replace(/^[a-z]+:/, '').replace(/:.*$/, '').split('/').pop().split(/[-_]/).slice(0, 2).join(' ').replace(/^./, c => c.toUpperCase());
};
function aiMark(name) {
  const own = FAMILY.find(([is]) => is.test(name))?.[2] || PLACE.find(([is]) => is.test(name))?.[1];
  return `<svg class="ai-mark" viewBox="0 0 24 24" aria-hidden="true">${own || points(name)}</svg>`;
}
/* An AI without a shape above gets a small swarm of points, drawn from its name. */
function points(name) {
  const few = [];
  for (let m = 1; m < 63; m++) if ([2, 3, 4].includes(m.toString(2).replaceAll('0', '').length)) few.push(m);
  const mask = few[[...String(name).toLowerCase()].reduce((n, c) => (n * 31 + c.charCodeAt(0)) >>> 0, 7) % few.length];
  return [0, 1, 2, 3, 4, 5].map(i => { const a = (i * 60 - 60) * Math.PI / 180, x = (Math.cos(a) * 8 + 12).toFixed(1), y = (Math.sin(a) * 8 + 12).toFixed(1), on = mask >> i & 1; return (on ? `<path d="M12 12 ${x} ${y}"/>` : '') + `<circle class="full" cx="${x}" cy="${y}" r="${on ? 2.5 : 1.1}" ${on ? '' : 'opacity=".45"'}/>`; }).join('') + '<circle class="full" cx="12" cy="12" r="2.9"/>';
}
/* The mark of the AI at work. Its seat is told by the light on the lead's mark and by the word beside it. */
const aiFace = (name, seat = '') => (name ? `<i class="face named ${esc(seat)}" title="${esc(name)}">${aiMark(name)}</i>` : face(seat || 'specialist'));

/* What an agent is doing. The lead's title is only its name, so it is not said twice. */
const jobOf = a => (a.title === roleOf(a.role) || a.title === 'Mainlead' ? 'Planning and deciding' : a.title);

/* ---------- Light ----------
   The pointer carries a small light. Each piece of glass under it learns where it is; style.css draws it. */
const LIT = '.btn, .panel, .capsule, .node, .approval, .side-search, .nav-item, .project-pick, .owner';
let shine = 0;
document.addEventListener('pointermove', e => {
  if (shine || e.pointerType === 'touch') return;
  shine = requestAnimationFrame(() => {
    shine = 0;
    for (let el = e.target.closest?.(LIT); el; el = el.parentElement?.closest(LIT)) {
      const r = el.getBoundingClientRect();
      el.style.setProperty('--mx', Math.round(e.clientX - r.left) + 'px');
      el.style.setProperty('--my', Math.round(e.clientY - r.top) + 'px');
    }
  });
}, {passive: true});

/* ---------- Drawing ----------
   Pages are written as HTML text. paint() changes only what differs, so focus, scrolling, half-typed text and
   opened sections survive live updates, and a status that changes can move smoothly. data-k names an item in a list. */
const OWN = new Set(['aria-busy', 'aria-expanded', 'aria-invalid', 'aria-describedby', 'open', 'tabindex']); // set by a person or a part, not by the drawing
const keyOf = n => (n.nodeType === 1 ? n.dataset.k || n.id || '' : '');
const still = matchMedia('(prefers-reduced-motion: reduce)');
const calm = {get matches() { return still.matches || document.documentElement.dataset.motion === 'reduced'; }}; // Windows or Settings asks for less motion
function morph(a, b) {
  if (a.nodeType !== 1) { if (a.data !== b.data) a.data = b.data; return; }
  for (const {name, value} of b.attributes) {
    if (a.getAttribute(name) === value || OWN.has(name)) continue;
    if (name === 'data-state' && a.hasAttribute(name) && !calm.matches) a.animate([{opacity: .25}, {opacity: 1}], {duration: 420, easing: 'ease-out'});
    a.setAttribute(name, value);
    if (name === 'selected') a.selected = true;
    if (name === 'checked') a.checked = true;
  }
  for (const {name} of [...a.attributes]) if (!b.hasAttribute(name) && !OWN.has(name) && !(name === 'style' && a.matches(LIT))) { a.removeAttribute(name); if (name === 'checked') a.checked = false; }
  morphKids(a, b);
}
/* Something new in a list that is already on the screen. Handoffs get the color of routing for a moment. */
let fresh = false;
const arrive = el => { if (!calm.matches) el.animate([{opacity: 0, ...(el.matches('.handoff') ? {backgroundColor: 'color-mix(in srgb, var(--mind) 22%, transparent)'} : {})}, {opacity: 1, offset: .2}, {}], {duration: el.matches('.handoff') ? 1400 : 220, easing: 'ease-out'}); };
function morphKids(a, b) {
  const known = new Map([...a.children].filter(keyOf).map(n => [keyOf(n), n]));
  let at = a.firstChild;
  for (const want of [...b.childNodes]) {
    const key = keyOf(want), same = key ? known.get(key) : null;
    const have = same || (at && !keyOf(at) && !key ? at : null);
    if (!have) { a.insertBefore(want, at); if (fresh && key) arrive(want); continue; }
    if (have.nodeName !== want.nodeName) { if (have === at) at = at.nextSibling; have.replaceWith(want); continue; }
    if (have === at) at = at.nextSibling; else a.insertBefore(have, at);
    morph(have, want);
  }
  while (at) { const next = at.nextSibling; at.remove(); at = next; }
}
function paint(el, html) {
  if (el._html === html) return false;
  fresh = !!el._html && !el._html.includes('class="skel"');
  el._html = html;
  const t = document.createElement('template');
  t.innerHTML = html;
  morphKids(el, t.content);
  for (const box of el.querySelectorAll('.table-wrap, .scroll-area')) if (box.scrollWidth > box.clientWidth || box.scrollHeight > box.clientHeight) box.tabIndex = 0; // the keyboard can scroll it
  return true;
}
const skeleton = (rows = 5) => `<div class="skel" role="status"><span class="sr">Loading</span>${'<i></i>'.repeat(rows)}</div>`;
const empty = (title, text, action = '') => `<div class="empty"><strong>${title}</strong>${text}${action ? `<div class="row center">${action}</div>` : ''}</div>`;
/* Say what failed and offer to try again, in the place the content would have been. */
const failed = (el, e, again) => { DO.retry = () => { paint(el, skeleton()); again(); }; paint(el, empty('This could not be loaded', esc(e.message), '<button class="btn secondary sm" data-do="retry">Try again</button>')); };

/* ---------- Actions ----------
   A control names what it does: data-do="sidebar". Pages add their actions to DO. */
const DO = {};
let pressed = null;
for (const type of ['click', 'submit']) document.addEventListener(type, e => {
  const b = type === 'submit' ? e.submitter : e.target.closest?.('button');
  if (!b) return;
  if (b.getAttribute('aria-busy') === 'true') { e.preventDefault(); e.stopImmediatePropagation(); return; }
  pressed = b;
  setTimeout(() => { if (pressed === b) pressed = null; });
}, true);
document.addEventListener('click', e => { const el = e.target.closest?.('[data-do]'); if (el && !el.disabled && !el.matches('select, input')) DO[el.dataset.do]?.(el, e); });
document.addEventListener('change', e => { const el = e.target.closest?.('select[data-do], input[data-do]'); if (el) DO[el.dataset.do]?.(el, e); });
document.addEventListener('input', e => { const el = e.target.closest?.('[data-type]'); if (el) DO[el.dataset.type]?.(el, e); });
document.addEventListener('submit', e => { const f = e.target.closest?.('form[data-send]'); if (f) { e.preventDefault(); DO[f.dataset.send]?.(f, e); } });
/* The button that sent a request shows that it is working and ignores a second press until SWARM answers. */
function holdPressed() {
  const b = pressed;
  if (!b) return null;
  b.setAttribute('aria-busy', 'true');
  return () => b.removeAttribute('aria-busy');
}

/* ---------- Requests ---------- */
async function api(url, opts = {}) {
  const key = localStorage.getItem('swarm-owner');
  if (opts.method !== 'POST' && !$('lockNotice').hidden) throw Object.assign(new Error('This window is locked.'), {status: 401}); // nothing is read until it is unlocked
  const free = opts.method === 'POST' ? holdPressed() : null;
  let r;
  try {
    r = await fetch(url, {...opts, headers: {...(opts.headers || {}), ...(key ? {'X-Swarm-Owner': key} : {})}});
  } catch {
    $('offlineNotice').hidden = false;
    throw new Error('SWARM is not responding.');
  } finally { free?.(); }
  $('offlineNotice').hidden = true;
  const data = await r.json().catch(() => ({}));
  if (data.locked) $('lockNotice').hidden = false;
  else if (r.ok && opts.method === 'POST') $('lockNotice').hidden = true;
  if (!r.ok) throw Object.assign(new Error(data.error || `HTTP ${r.status}`), {status: r.status, confirm: data.confirm}); // confirm: what the owner has to type first
  return data;
}
const post = (url, body = {}) => api(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
/* Run a request, say how it went, and return its answer, or null when it failed. */
const act = async (fn, done) => { try { const r = await fn(); if (done) toast(done, 'ok'); return r ?? true; } catch (e) { toast(e.message, 'err'); return null; } };

/* ---------- Messages ---------- */
function toast(msg, kind = '') {
  const el = document.createElement('div');
  el.className = 'toast ' + kind;
  const away = () => { if (calm.matches) return el.remove(); el.classList.add('out'); setTimeout(() => el.remove(), 160); };
  el.append(Object.assign(document.createElement('span'), {textContent: msg}), Object.assign(document.createElement('button'), {type: 'button', ariaLabel: 'Dismiss', textContent: '\u00d7', onclick: () => el.remove()}));
  if (kind === 'err') el.setAttribute('role', 'alert');
  const wrap = $('toastWrap');
  wrap.append(el);
  // Shown again each time, so that it is above a dialog that opened after the last message.
  if (wrap.showPopover) { if (wrap.matches(':popover-open')) wrap.hidePopover(); wrap.showPopover(); }
  while (wrap.children.length > 4) wrap.firstChild.remove();
  // Stays while someone reads or points at it.
  const leave = () => { if (el.matches(':hover, :focus-within')) setTimeout(leave, 1500); else away(); };
  setTimeout(leave, Math.max(kind === 'err' ? 8000 : 3400, String(msg).length * 70));
}
/* Say what is wrong next to the field, and clear it as soon as someone types. */
function invalid(input, message) {
  const id = input.id + 'Error', host = input.closest('label, form, .row') || input.parentElement;
  let note = $(id);
  if (!note) { note = Object.assign(document.createElement('p'), {id, className: 'field-error'}); host.after(note); }
  note.setAttribute('role', 'alert');
  note.textContent = message;
  input.setAttribute('aria-invalid', 'true');
  input.setAttribute('aria-describedby', id);
  input.addEventListener('input', () => { note.remove(); input.removeAttribute('aria-invalid'); input.removeAttribute('aria-describedby'); }, {once: true});
  input.focus();
}

/* ---------- Dialogs ---------- */
DO['close-dialog'] = el => el.closest('dialog').close();
for (const d of document.querySelectorAll('dialog')) d.addEventListener('pointerdown', e => { // a press beside the box closes it
  const r = d.getBoundingClientRect();
  if (e.target === d && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)) d.close();
});
/* Ask in the page instead of a browser popup. Resolves to true or the typed text, or null when cancelled. */
function ask({title, text = '', action = 'OK', value, danger = false}) {
  const box = $('askBox'), input = $('askInput'), typed = value !== undefined;
  $('askTitle').textContent = title;
  $('askText').textContent = text;
  $('askText').hidden = !text;
  input.hidden = !typed;
  input.value = value ?? '';
  $('askYes').textContent = action;
  $('askYes').className = 'btn' + (danger ? ' danger solid' : '');
  box.returnValue = '';
  box.showModal();
  (typed ? input : danger ? $('askNo') : $('askYes')).focus();
  return new Promise(done => {
    $('askNo').onclick = () => box.close('');
    $('askYes').onclick = e => { e.preventDefault(); box.close('yes'); };
    box.onclose = () => done(box.returnValue !== 'yes' ? null : typed ? input.value.trim() || null : true);
  });
}

/* ---------- Menus ----------
   items: {label, hint, icon, on, href, run, danger}, or '-' for a line, or a string for a heading. */
let openMenu = null;
function menu(anchor, items) {
  if (openMenu) { const again = openMenu.anchor === anchor; openMenu.close(); if (again) return; }
  const box = Object.assign(document.createElement('div'), {className: 'menu', popover: 'manual'});
  box.setAttribute('role', 'menu');
  box.setAttribute('aria-label', anchor.getAttribute('aria-label') || anchor.textContent.trim());
  box.innerHTML = items.filter(Boolean).map((it, i) => (it === '-' ? '<hr>' : typeof it === 'string' ? `<p>${esc(it)}</p>`
    : `<button role="${it.on === undefined ? 'menuitem' : 'menuitemradio'}" ${it.on === undefined ? '' : `aria-checked="${!!it.on}"`} tabindex="-1" data-i="${i}" class="${it.danger ? 'danger' : ''}">${it.face || ''}<span>${esc(it.label)}${it.sub ? `<small>${esc(it.sub)}</small>` : ''}</span>${it.side || ''}${it.on ? icon('check') : it.hint ? `<small>${esc(it.hint)}</small>` : ''}</button>`)).join('');
  const used = items.filter(Boolean), close = (back = true) => {
    if (openMenu?.box !== box) return;
    openMenu = null;
    anchor.setAttribute('aria-expanded', 'false');
    if (back && box.contains(document.activeElement)) anchor.focus();
    if (calm.matches) return box.remove();
    box.inert = true;
    box.animate({opacity: 0, translate: `0 ${box.dataset.from === 'bottom' ? 4 : -4}px`}, {duration: 90, easing: 'ease-in', fill: 'forwards'}).finished.finally(() => box.remove());
  };
  (anchor.closest('dialog') || $('main')).append(box);
  box.showPopover();
  const a = anchor.getBoundingClientRect(), m = box.getBoundingClientRect();
  const under = a.bottom + 4 + m.height <= innerHeight - 8 || a.top < m.height + 12;
  box.style.left = Math.max(8, Math.min(anchor.dataset.menu === 'end' ? a.right - m.width : a.left, innerWidth - m.width - 8)) + 'px';
  box.style.top = Math.max(8, under ? Math.min(a.bottom + 4, innerHeight - m.height - 8) : a.top - m.height - 4) + 'px';
  box.dataset.from = under ? 'top' : 'bottom';
  anchor.setAttribute('aria-expanded', 'true');
  openMenu = {anchor, box, close};
  const rows = [...box.querySelectorAll('button')];
  rows.find(r => r.getAttribute('aria-checked') === 'true')?.focus() ?? rows[0]?.focus();
  box.onclick = e => { const b = e.target.closest('button'); if (!b) return; const it = used[+b.dataset.i]; close(); if (it.href) location.hash = it.href; it.run?.(); };
  box.onkeydown = e => {
    const at = rows.indexOf(document.activeElement);
    const to = {ArrowDown: (at + 1) % rows.length, ArrowUp: (at - 1 + rows.length) % rows.length, Home: 0, End: rows.length - 1}[e.key];
    if (to !== undefined) { e.preventDefault(); rows[to].focus(); }
    else if (e.key === 'Escape' || e.key === 'Tab') { e.preventDefault(); e.stopPropagation(); close(); }
    else if (e.key.length === 1) rows.find((r, i) => i !== at && r.textContent.trim().toLowerCase().startsWith(e.key.toLowerCase()))?.focus();
  };
}
document.addEventListener('pointerdown', e => { if (openMenu && !openMenu.box.contains(e.target) && !openMenu.anchor.contains(e.target)) openMenu.close(false); });
addEventListener('resize', () => openMenu?.close(false));

/* ---------- Tips ----------
   Names of icon buttons, on hover and on keyboard focus. In the wide sidebar the names are already visible. */
let tipTimer;
function showTip(el, wait) {
  clearTimeout(tipTimer);
  tipTimer = setTimeout(() => {
    if (!el.isConnected || (el.closest('.sidebar') && !el.matches('.icon') && !$('app').classList.contains('narrow'))) return;
    const tip = $('tip'), r = el.getBoundingClientRect(), side = !!el.closest('.sidebar') && $('app').classList.contains('narrow');
    tip.textContent = el.dataset.tip;
    tip.hidden = false;
    tip.style.setProperty('--from-x', side ? '-4px' : '0px');
    const t = tip.getBoundingClientRect();
    tip.style.left = Math.max(8, Math.min(side ? r.right + 8 : r.left + r.width / 2 - t.width / 2, innerWidth - t.width - 8)) + 'px';
    tip.style.top = (side ? r.top + r.height / 2 - t.height / 2 : r.bottom + 6 + t.height > innerHeight ? r.top - t.height - 6 : r.bottom + 6) + 'px';
  }, wait);
}
const hideTip = () => { clearTimeout(tipTimer); $('tip').hidden = true; };
document.addEventListener('pointerover', e => { if (e.pointerType === 'touch') return; const el = e.target.closest?.('[data-tip]'); if (el) showTip(el, el.closest('.narrow .sidebar') ? 120 : 400); else hideTip(); });
document.addEventListener('focusin', e => { if (e.target.matches?.('[data-tip]:focus-visible')) showTip(e.target, 0); else hideTip(); });
document.addEventListener('pointerdown', hideTip);
