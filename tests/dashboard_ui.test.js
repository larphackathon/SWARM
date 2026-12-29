const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class Element {
  constructor(tag = '') {
    this.tag = tag; this.children = []; this.events = {}; this.attributes = {};
    this.classList = {toggle: value => { this.toggled = value; }};
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, callback) { this.events[key] = callback; }
}

test('dashboard renders evidence, switches history period and reports failures', async () => {
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, new Element(id));
    return elements.get(id);
  };
  get('period').value = 'daily';
  const snapshot = {
    schema_version: 1, updated_at: 'now', resources: {cpu_percent: null, qwen: 'offline'},
    qwen_qualification: {configured_model: 'Qwen3.5-9B', python_eligible: false,
      history: [{at: 'today', response_model: 'Qwen3.5-9B', elapsed_ms: 42,
        score: {passed: 28, total: 38}, benchmark_passed: false}],
      development_history: [{at: 'today', prompt_profile: 'single', elapsed_ms: 25, score: {passed: 14, total: 20}}]},
    providers: [{id: 'test', model: 'auto', verified: false, recorded_requests: 0, quota: {},
      health: {state: 'unknown'}, quota_schedule: 'unknown'}],
    specialist_routes: [{role: 'python', eligible: []}],
    accounts: [], tasks: [{objective: 'Inspect', status: 'interrupted', owner: 'local', id: 'id',
      action_progress: {confirmed_prefix: 1, planned: 2, binding: 'attempt-bound',
        reconciliation_reason: 'inspect partial effects'}, recovery: {outcome: 'unknown', next_step: 'Inspect effects'},
      dependencies: ['parent'], next_action: 'Inspect'}],
    handoffs: [], history: {daily: [{period: 'day', provider: 'test', requests: 2, errors: 1}], weekly: [], monthly: []}
  };
  let fail = false;
  const context = vm.createContext({
    document: {getElementById: get, createElement: tag => new Element(tag), body: new Element('body')},
    fetch: async () => ({ok: !fail, json: async () => snapshot}), setInterval: () => {}
  });
  const source = fs.readFileSync(path.join(__dirname, '../scripts/swarm_core/dashboard_assets/app.js'), 'utf8');
  vm.runInContext(source, context);
  await new Promise(resolve => setImmediate(resolve));
  assert.match(get('status').textContent, /Read-only/);
  assert.equal(get('tasks').children[0].children[0].textContent, 'Inspect');
  assert.match(get('tasks').children[0].children[1].textContent, /1\/2 actions/);
  assert.match(get('tasks').children[0].children[1].textContent, /inspect partial effects/);
  assert.match(get('tasks').children[0].children[1].textContent, /outcome unknown/);
  assert.match(get('providers').children[0].children[1].textContent, /local health unknown/);
  assert.equal(get('routing').children[0].children[1].textContent, 'No qualified route');
  assert.match(get('qwen-qualification').children[1].children[1].textContent, /28\/38/);
  assert.match(get('qwen-qualification').children[2].children[1].textContent, /14\/20/);
  assert.equal(get('history').children[0].children[2].tag, 'progress');
  get('period').value = 'weekly'; get('period').events.change();
  assert.equal(get('history').children[0].children[0].textContent, 'No records');
  get('theme').events.click();
  assert.equal(context.document.body.toggled, 'light');
  fail = true; await vm.runInContext('refresh()', context);
  assert.match(get('status').textContent, /Refresh failed/);
});

test('console navigation, task filters and evidence details use snapshot data', async () => {
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, new Element(id));
    return elements.get(id);
  };
  get('period').value = 'daily';
  const snapshot = {
    schema_version: 1, updated_at: 'now', resources: {qwen: 'available'}, providers: [], accounts: [],
    handoffs: [{id: 7, task_id: 'one', revision: 2, at: 'now'}],
    specialist_routes: [], history: {daily: []}, tasks: [
      {id: 'one', objective: 'Write report', status: 'running', owner: 'local', record_version: 3,
        evidence: [{type: 'write', path: 'report.txt', after_sha256: 'abc'}]},
      {id: 'two', objective: 'Review report', status: 'awaiting_approval', owner: 'lead'}
    ]
  };
  const events = {};
  const window = {location: {hash: '#tasks'}, addEventListener: (key, fn) => { events[key] = fn; }};
  const context = vm.createContext({window, document: {getElementById: get,
    createElement: tag => new Element(tag), body: new Element('body')},
    fetch: async url => ({ok: true, json: async () => url === '/api/handoffs/7' ? {body: 'Recorded brief'} : snapshot}), setInterval: () => {}});
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../scripts/swarm_core/dashboard_assets/app.js'), 'utf8'), context);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(get('view-tasks').hidden, false);
  assert.equal(get('view-overview').hidden, true);
  assert.equal(get('nav-tasks').attributes['aria-current'], 'page');
  get('task-filter').value = 'active'; get('task-filter').events.change();
  assert.equal(get('tasks').children.length, 1);
  assert.equal(get('tasks').children[0].children[2].href, '#tasks/one');
  window.location.hash = '#tasks/one'; events.hashchange();
  assert.equal(get('task-detail').hidden, false);
  assert.match(get('task-detail-content').children[0].children[1].textContent, /version 3/);
  get('task-search').value = 'missing'; get('task-search').events.input();
  assert.equal(get('tasks').children[0].children[0].textContent, 'No records');
  window.location.hash = '#providers'; events.hashchange();
  assert.equal(get('view-providers').hidden, false);
  assert.equal(get('view-tasks').hidden, true);
  assert.equal(get('handoffs').children[0].children[2].href, '#handoffs/7');
  window.location.hash = '#handoffs/7'; events.hashchange();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(get('handoff-body').textContent, 'Recorded brief');
});

test('unsupported snapshots and individual panel errors are reported separately', async () => {
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, new Element(id));
    return elements.get(id);
  };
  get('period').value = 'daily';
  let snapshot = {schema_version: 2};
  const context = vm.createContext({document: {getElementById: get,
    createElement: tag => new Element(tag), body: new Element('body')},
    fetch: async () => ({ok: true, json: async () => snapshot}), setInterval: () => {}});
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../scripts/swarm_core/dashboard_assets/app.js'), 'utf8'), context);
  await new Promise(resolve => setImmediate(resolve));
  assert.match(get('status').textContent, /Unsupported snapshot/);
  snapshot = {schema_version: 1, updated_at: 'now', providers: [{id: 'bad', observed_models: 42}]};
  await vm.runInContext('refresh()', context);
  assert.match(get('status').textContent, /Panels unavailable: providers/);
  assert.match(get('status').textContent, /Read-only/);
  assert.equal(get('settings-info').children.length, 6);
});

test('direct entity links, missing targets and history restore focus', async () => {
  const elements = new Map();
  const document = {body: new Element('body'), createElement: tag => new Element(tag)};
  const get = id => {
    if (!elements.has(id)) {
      const element = new Element(id); element.id = id;
      element.focus = () => { document.activeElement = element; };
      elements.set(id, element);
    }
    return elements.get(id);
  };
  document.getElementById = get;
  get('period').value = 'daily';
  const events = {};
  const window = {location: {hash: '#providers/local'}, addEventListener: (key, fn) => { events[key] = fn; }};
  const snapshot = {schema_version: 1, updated_at: 'now', tasks: [{id:'one', objective:'Test', status:'running'}],
    providers: [{id:'local', model:'example'}], handoffs: [{id:7, revision:2}],
    specialist_routes: [{role:'python', eligible:[]}], qwen_qualification:{holdouts:[{id:'abc', status:'finished'}]}};
  let snapshots = 0, handoffs = 0, handoffAvailable = true;
  const context = vm.createContext({window, document, setInterval: () => {},
    fetch: async url => {
      if (url === '/api/snapshot') { snapshots++; return {ok:true, json:async () => snapshot}; }
      handoffs++; return {ok:handoffAvailable, json:async () => ({body:'Brief'})};
    }});
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../scripts/swarm_core/dashboard_assets/app.js'), 'utf8'), context);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(get('provider-detail').hidden, false);
  assert.equal(document.activeElement.id, 'provider-heading');
  get('link-providers-local').focus();
  window.location.hash = '#tasks/one'; events.hashchange();
  assert.equal(document.activeElement.id, 'task-heading');
  assert.equal(get('task-detail').hidden, false);
  window.location.hash = '#providers/local'; events.hashchange();
  assert.equal(document.activeElement.id, 'link-providers-local');
  window.location.hash = '#tasks/missing'; events.hashchange();
  assert.match(get('route-notice').textContent, /unavailable/);
  window.location.hash = '#tasks/%E0%A4%A'; events.hashchange();
  assert.match(get('route-notice').textContent, /invalid/);
  window.location.hash = '#handoffs/7'; events.hashchange();
  await Promise.all([vm.runInContext('refresh()', context), vm.runInContext('refresh()', context)]);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(get('handoff-body').textContent, 'Brief');
  assert.equal(snapshots, 2);
  assert.equal(handoffs, 1);
  handoffAvailable = false;
  window.location.hash = '#handoffs/8'; events.hashchange();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(get('route-notice').textContent, /handoff is unavailable/);
  assert.equal(document.activeElement.id, 'route-notice');
  window.location.hash = '#overview/python'; events.hashchange();
  assert.equal(get('routing-detail').hidden, false);
  window.location.hash = '#qwen/abc'; events.hashchange();
  assert.equal(get('holdout-detail').hidden, false);
});
