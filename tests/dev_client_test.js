'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const Lite3DevClient = require('../src/web/dev_client.js');

function reply(body, status = 200, protocol = '3') {
  return {ok: status < 400, status, headers: {get: () => protocol}, json: async () => body};
}

function browser_page(name, api = {}) {
  const elements = new Map();
  const document = {
    hidden: true,
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, {
        textContent: '', value: id === 'dog-action-name' ? 'forward' : '', hidden: false,
        listeners: {}, addEventListener(event, handler) { this.listeners[event] = handler; },
        reportValidity() { return true; }, replaceChildren() {}, add() {}, removeAttribute() {}
      });
      return elements.get(id);
    },
    querySelector(selector) { return this.getElementById(selector); },
    querySelectorAll: () => [],
    addEventListener() {}
  };
  const context = vm.createContext({
    Lite3DevClient: function () { return {status: () => new Promise(() => {}), ...api}; },
    document, window: {addEventListener() {}}, setTimeout() {}, clearTimeout() {},
    AbortController, fetch: () => new Promise(() => {}), Option: function () {}
  });
  const html = fs.readFileSync(path.join(__dirname, '../src/web/' + name + '.html'), 'utf8');
  vm.runInContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], context);
  return {context, document, elements};
}

async function check_console_response_shapes() {
  const status = {mode: 'hardware', environment: 'dist', lease_active: true,
    dog: {phase: 'disarmed', motion_enabled: true, simulated: false}, arm: {simulated: false}};
  const {context, document} = browser_page('control', {acquire: async () => ({lease: 'owned', status})});
  context.update_state({status});
  assert.equal(vm.runInContext('state', context), null, 'status updates require the current unwrapped shape');
  context.update_state({...status, lease_active: false});
  document.hidden = false;
  await context.acquire();
  assert.equal(vm.runInContext('state', context), status, 'acquire reads its explicit status member');

  const arm = {observed: true, simulated: false, position_deg: {b: 12.5, s: 0, e: 0, w: 0, h: -44.3}};
  for (const [body, expected] of [[arm, '12.5'], [{arm}, '未知']]) {
    const page = browser_page('control', {arm_state: async () => body});
    await page.context.read_arm('arm_state');
    assert.equal(page.elements.get('joint-b').textContent, expected,
      'arm observations use the endpoint response directly');
    if (body === arm) assert.equal(page.elements.get('joint-h').textContent, '-44.3');
  }
  let finish_reconnect, finish_old_status;
  const reconnect_reply = new Promise(resolve => { finish_reconnect = resolve; });
  const old_status = new Promise(resolve => { finish_old_status = resolve; });
  const reconnect = browser_page('control', {arm_reconnect: () => reconnect_reply, status: () => old_status});
  reconnect.context.update_state({mode: 'hardware', environment: 'dist', lease_active: false,
    dog: {phase: 'disarmed', motion_enabled: true},
    arm: {simulated: false, motion_enabled: true, targets_initialized: true,
      hardware_capabilities: {joints: ['b', 's', 'e', 'w', 'h']}}});
  vm.runInContext("lease = 'owned'; render()", reconnect.context);
  const reconnecting = reconnect.context.read_arm('arm_reconnect');
  assert.equal(reconnect.elements.get('arm-action-start').disabled, true,
    'arm actions stay disabled while reconnect is pending');
  finish_reconnect({connected: false});
  await reconnecting;
  finish_old_status({mode: 'hardware', environment: 'dist', lease_active: true,
    dog: {phase: 'disarmed', motion_enabled: true},
    arm: {simulated: false, motion_enabled: true, targets_initialized: true,
      hardware_capabilities: {joints: ['b', 's', 'e', 'w', 'h']}}});
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(vm.runInContext('state.arm.targets_initialized', reconnect.context), false,
    'reconnect clears target history even when an earlier status arrives late');
}

async function check_camera_catalog_shape() {
  const {context} = browser_page('camera');
  const catalog = require('./fixtures/protocol_contract.json').camera_catalog;
  const source = catalog.sources[0];
  assert.equal(await context.read_catalog(reply(catalog)), catalog);
  for (const field of ['available', 'error']) {
    const incomplete = {...source};
    delete incomplete[field];
    await assert.rejects(context.read_catalog(reply({sources: [incomplete], selected: null})), /catalog/i);
  }
}

async function check_gear_controls() {
  let state = {mode: 'hardware', environment: 'dev', lease_active: true, estop: false,
    dog: {phase: 'disarmed', motion_enabled: true, simulated: false, speed_level: 'low',
      actions_enabled: false, capabilities: {speed_levels: {low: .5, medium: 1.3, high: 2.5}}},
    arm: {simulated: false}};
  const calls = [];
  const page = browser_page('control', {
    acquire: async () => ({lease: 'owned', status: state}),
    set_speed: async (lease, seq, level) => {
      calls.push({lease, seq, level});
      state = {...state, dog: {...state.dog, speed_level: level}};
      return state;
    }
  });
  page.context.update_state({...state, lease_active: false});
  page.document.hidden = false;
  await page.context.acquire();
  assert.equal(page.document.getElementById('dog-action-speed-field').hidden, true,
    'translations hide the numeric speed field');
  assert.equal(page.elements.get('dog-set-speed').disabled, false,
    'an idle lease can select a gear before stand preparation');
  page.elements.get('dog-speed-level').value = 'high';
  await page.elements.get('dog-set-speed').listeners.click();
  assert.deepEqual(calls, [{lease: 'owned', seq: 1, level: 'high'}]);
  assert.match(page.elements.get('dog-speed-status').textContent, /high.*2.5/);
  page.elements.get('dog-action-name').value = 'turn_left';
  page.elements.get('dog-action-name').listeners.change();
  assert.equal(page.elements.get('dog-action-speed-field').hidden, false,
    'turns retain their numeric rad/s field');
  assert.equal(page.elements.get('dog-action-speed').value, '0.2');
  page.context.update_state({...state, dog: {...state.dog, phase: 'ready', actions_enabled: true,
    capabilities: {}}});
  page.elements.get('dog-action-name').value = 'forward';
  page.elements.get('dog-action-name').listeners.change();
  assert.equal(page.elements.get('dog-set-speed').disabled, true,
    'missing gear capability blocks setter submission');
  assert.equal(page.elements.get('dog-action-start').disabled, true,
    'missing gear capability blocks timed translations');
}

async function check_arm_units() {
  const state = {mode: 'hardware', environment: 'dev', lease_active: true, estop: false,
    dog: {phase: 'disarmed', simulated: false}, arm: {simulated: false, motion_enabled: true,
      targets_initialized: true, hardware_capabilities: {joints: ['b', 's', 'e', 'w', 'h']}}};
  const calls = [];
  const page = browser_page('control', {arm_action: async (lease, seq, values) => {
    calls.push({lease, seq, values}); return state;
  }});
  page.context.update_state(state);
  vm.runInContext("lease = 'owned'; render()", page.context);
  assert.equal(page.elements.get('arm-action-start').disabled, true, 'unit must be chosen before motion');
  const unit = page.elements.get('arm-unit');
  unit.value = 'rad'; unit.listeners.change();
  const target = page.elements.get('arm-target-b');
  target.value = String(Math.PI / 2);
  page.document.getElementById('arm-duration').value = '1';
  page.elements.get('arm-action-speed').value = String(Math.PI);
  page.elements.get('arm-acceleration').value = String(Math.PI / 2);
  page.elements.get('arm-action-start').listeners.click();
  await Promise.resolve();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].values.targets.b, 90);
  assert.equal(calls[0].values.speed, 180);
  assert.equal(calls[0].values.acceleration, 90);
  unit.value = 'deg'; unit.listeners.change();
  assert.equal(target.value, '', 'changing units clears previous target values');
  assert.equal(page.elements.get('arm-action-speed').value, '', 'changing units clears angular speeds');
  assert.equal(page.elements.get('arm-acceleration').value, '', 'changing units clears acceleration');
  target.value = '0'; target.listeners.input();
  assert.match(page.elements.get('arm-unit-warning').textContent, /单位/);
  target.value = String(Math.PI / 4); target.listeners.input();
  assert.equal(page.elements.get('arm-unit-warning').textContent, '');
  unit.value = 'rad'; unit.listeners.change();
  target.value = String(4 * Math.PI); target.listeners.input();
  assert.equal(page.elements.get('arm-unit-warning').textContent, '');
  target.value = String(-4 * Math.PI - 0.01); target.listeners.input();
  assert.match(page.elements.get('arm-unit-warning').textContent, /单位/);
}

async function main() {
  const calls = [];
  const client = new Lite3DevClient(async (url, options) => {
    calls.push({url, ...options, body: options.body && JSON.parse(options.body)});
    return reply({mode: 'hardware', environment: 'dev', lease: 'owned'});
  });
  await client.status();
  assert.equal(calls[0].url, '/api/status');
  assert.equal(calls[0].method, 'GET');
  assert.equal(calls[0].body, undefined);
  await client.acquire('browser-console');
  assert.deepEqual(calls.at(-1).body, {owner: 'browser-console'});
  const protocol_contract = require('./fixtures/protocol_contract.json');
  for (const action of protocol_contract.dog_actions) {
    await client.dog_action('owned', 10, action.wire);
    assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 10, ...action.wire});
  }
  await client.stand('owned', 5);
  assert.equal(calls.at(-1).url, '/api/dog/stand-up', 'legacy alias must fail closed on old voice-based servers');
  for (const [method, route] of [['stand_up', 'stand-up'], ['stand_up_if_not', 'stand-up-if-not'],
                                ['lie_down', 'lie-down'], ['lie_down_if_not', 'lie-down-if-not']]) {
    await client[method]('owned', 6);
    assert.equal(calls.at(-1).url, '/api/dog/' + route);
    assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 6});
  }
  await client.velocity('owned', 7, {vx: 0.1, ttl: 0.4});
  assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 7, vx: 0.1, vy: 0, yaw: 0, ttl: 0.4});
  await client.arm_jog('owned', 8, {joint: 'e', delta: 1, speed: 2});
  assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 8, joint: 'e', delta: 1, speed: 2});
  await client.arm_action('owned', 9, {targets: {h: 45, s: 20}, duration: 2, speed: 12, acceleration: 8});
  assert.equal(calls.at(-1).url, '/api/arm/action');
  assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 9, targets: {h: 45, s: 20}, duration: 2, speed: 12, acceleration: 8});
  for (const [level, args] of [['low', []], ['medium', ['medium']], ['high', ['high']]]) {
    await client.set_speed('owned', 9, ...args);
    assert.equal(calls.at(-1).url, '/api/dog/set-speed');
    assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 9, level});
  }
  assert.equal(client.setSpeed, undefined);
  assert.equal(globalThis.Lite3DevClient, Lite3DevClient);
  assert.equal(globalThis.lite3DevClient, undefined);
  for (const name of ['forward', 'backward', 'turn_left', 'turn_right']) {
    const values = {name, duration: 1};
    if (name.startsWith('turn_')) values.speed = .2;
    await client.dog_action('owned', 10, values);
    assert.equal(calls.at(-1).url, '/api/dog/action');
    assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 10, ...values});
  }
  const before_invalid = calls.length;
  for (const level of [0.5, null, 'LOW', 'fast']) {
    await assert.rejects(async () => client.set_speed('owned', 11, level), /level/i);
  }
  for (const name of ['forward', 'backward']) {
    await assert.rejects(async () => client.dog_action('owned', 11, {name, speed: .1, duration: 1}), /speed/i);
  }
  assert.equal(calls.length, before_invalid, 'invalid gear and numeric translation fail before fetch');
  await client.stop(null, {keepalive: true});
  assert.equal(calls.at(-1).url, '/api/dog/stop');
  assert.deepEqual(calls.at(-1).body, {});
  assert.equal(calls.at(-1).keepalive, true);
  await client.reset('revision-1');
  assert.deepEqual(calls.at(-1).body, {revision: 'revision-1'});
  await client.arm_state();
  assert.deepEqual(calls.at(-1).body, {});
  assert.equal(calls.at(-1).url, '/api/arm/state');
  for (const call of calls) {
    assert.equal(call.redirect, 'error');
    assert.equal(call.cache, 'no-store');
    assert.ok(call.signal instanceof AbortSignal);
    assert.equal(call.headers.Accept, 'application/json');
    if (call.method === 'POST') assert.equal(call.headers['Content-Type'], 'application/json');
  }

  const current = new Lite3DevClient(async () => reply({mode: 'disabled', future: true}));
  assert.equal((await current.status()).future, true);
  for (const protocol of [null, '1', '2', '3, 3', '', ' 3', '3 ']) {
    const incompatible = new Lite3DevClient(async () => reply({}, 200, protocol));
    await assert.rejects(incompatible.status(), /protocol/i);
  }
  for (const body of [null, [], 3]) {
    await assert.rejects(new Lite3DevClient(async () => reply(body)).status(), /object/i);
  }
  let attempts = 0;
  const rejected = new Lite3DevClient(async () => {
    attempts++;
    return reply({error: 'Lease expired', code: 'conflict'}, 409);
  });
  await assert.rejects(rejected.stand('stale', 1), error => error.status === 409 && error.message === 'Lease expired');
  assert.equal(attempts, 1, 'commands must never retry automatically');
  const timed_out = new Lite3DevClient((url, options) => new Promise((resolve, reject) => {
    options.signal.addEventListener('abort', () => reject(new Error('aborted')));
  }));
  await assert.rejects(timed_out.request('status', undefined, {timeout: 5}), /aborted/);
  await check_console_response_shapes();
  await check_camera_catalog_shape();
  await check_gear_controls();
  await check_arm_units();
  console.log('PASS: browser client requests, protocol validation, response shapes, errors and timeout');
}

main().catch(error => { console.error(error); process.exitCode = 1; });
