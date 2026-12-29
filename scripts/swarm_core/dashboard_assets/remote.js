const el = id => document.getElementById(id);
let token = null;
let permissions = new Set();
async function call(path, body = {}) {
  const headers = {'Content-Type':'application/json'};
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(path, {method:'POST',headers,body:JSON.stringify(body),cache:'no-store'});
  if (!response.ok) throw new Error(`Request denied or unavailable (${response.status})`);
  return response.json();
}
function message(text) { el('status').textContent = text; }
function report(error) { message(error.message); }
function card(root, title, detail) {
  const box = document.createElement('article'), heading = document.createElement('strong'), p = document.createElement('p');
  heading.textContent = title; p.textContent = detail; box.append(heading,p); root.append(box); return box;
}
function button(box, label, action) {
  const b = document.createElement('button'); b.textContent = label;
  b.addEventListener('click', () => action().catch(report)); box.append(b);
}
async function submit(action, task = null) {
  if (!confirm(`Confirm ${action}${task ? ' for ' + task.id + ' with SHA-256 ' + task.sha256 : ''}?`)) return;
  const result = await call('/api/request', {client_id:crypto.randomUUID().replaceAll('-',''), action,
    task_id:task ? task.id : null, sha256:task ? task.sha256 : null});
  message(`Request ${result.id} submitted.`);
  if (permissions.has('view')) {
    const box = card(el('device-list'), 'Request ' + result.id, 'Queued');
    button(box, 'Check request', async () => {
      const state = await call('/api/job', {id:result.id});
      box.querySelector('p').textContent = state.state + (state.result ? ' · ' + state.result : '');
    });
  }
}
async function refresh() {
  if (!token) return;
  if (!permissions.has('view')) return;
  try {
    const s = await call('/api/status');
    if (!s.tasks) { message('Local agent offline or no snapshot yet.'); return; }
    message(`Last local update ${s.updated_at}`);
    el('tasks').replaceChildren(); el('providers').replaceChildren();
    for (const t of s.tasks) {
      const box = card(el('tasks'), t.id, t.status + ' · ' + t.sha256);
      if (permissions.has('request-approval') && t.status === 'awaiting_approval')
        button(box,'Request owner approval',() => submit('request-approval',t));
      if (permissions.has('execute') && t.status === 'approved')
        button(box,'Execute approved task',() => submit('execute',t));
      if (permissions.has('cancel') && ['awaiting_approval','approved'].includes(t.status))
        button(box,'Cancel task',() => submit('cancel',t));
    }
    for (const p of s.providers) card(el('providers'),p.id,`${p.model} · recent success ${p.success_percent ?? 'unavailable'}`);
  } catch (error) { report(error); }
}
el('pair').onclick = async () => { try {
  const r = await call('/pair',{code:el('code').value}); token = r.token; el('code').value = '';
  permissions = new Set(r.scopes);
  el('devices').disabled = el('invite').disabled = !permissions.has('manage');
  el('stop').disabled = !permissions.has('stop');
  for (const box of el('scopes').querySelectorAll('input')) {
    box.disabled = !permissions.has(box.value);
    if (box.disabled) box.checked = false;
  }
  message(`Paired device ${r.device_id}`); await refresh();
} catch (error) { report(error); } };
el('stop').onclick = () => submit('stop').catch(report);
el('devices').onclick = async () => { try {
  const result = await call('/api/devices'); const root = el('device-list'); root.replaceChildren();
  for (const d of result.devices) {
    const box = card(root,d.id,`${d.scopes.join(', ')} · ${d.revoked ? 'revoked' : 'active'}`);
    if (!d.revoked) button(box,'Revoke',async () => { if (confirm(`Revoke device ${d.id}?`)) {
      await call('/api/revoke',{device_id:d.id}); box.remove(); message('Device revoked.');
    }});
  }
} catch (error) { report(error); } };
for (const scope of ['view','execute','cancel','request-approval','stop','manage']) {
  const label = document.createElement('label'), box = document.createElement('input');
  box.type = 'checkbox'; box.value = scope; box.checked = scope === 'view'; label.append(box,scope + ' '); el('scopes').append(label);
}
el('invite').onclick = async () => { try {
  const scopes = [...el('scopes').querySelectorAll('input:checked')].map(x=>x.value);
  if (!confirm('Issue a pairing code with scopes ' + scopes.join(', ') + '?')) return;
  const result = await call('/api/pair',{scopes}); message('One-time code: ' + result.code);
} catch (error) { report(error); } };
setInterval(refresh,60000);
