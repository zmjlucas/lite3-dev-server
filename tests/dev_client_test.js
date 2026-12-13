'use strict';
const assert = require('node:assert/strict');
const Lite3DevClient = require('../src/lite3/server/http/web/dev_client.js');

function reply(body, status = 200, protocol = '12') {
  return {ok: status < 400, status, headers: {get: () => protocol}, json: async () => body};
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
  await client.arm_jog('owned', 8, {joint: 'e', delta: 1, speed: 2, completion_frequency: 15, timeout: 3.5});
  assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 8, joint: 'e', delta: 1, speed: 2, completion_frequency: 15, timeout: 3.5});
  await client.arm_action('owned', 9, {targets: {h: 45, s: 20}, speed: 12, acceleration: 8, interpolation: 'quintic', completion_frequency: 10, timeout: 6});
  assert.equal(calls.at(-1).url, '/api/arm/action');
  assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 9, targets: {h: 45, s: 20}, speed: 12, acceleration: 8, interpolation: 'quintic', completion_frequency: 10, timeout: 6});
  const beforeInvalidArmAction = calls.length;
  assert.throws(() => client.arm_action('owned', 9, {targets: {h: 45}, speeed: 12}), /unexpected/i);
  assert.equal(calls.length, beforeInvalidArmAction);
  assert.equal(globalThis.Lite3DevClient, Lite3DevClient);
  assert.equal(globalThis.lite3DevClient, undefined);
  for (const name of ['forward', 'backward', 'turn_left', 'turn_right']) {
    const values = {name, duration: 1};
    values.speed = name.startsWith('turn_') ? .2 : .75;
    await client.dog_action('owned', 10, values);
    assert.equal(calls.at(-1).url, '/api/dog/action');
    assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 10, ...values});
  }
  await client.dog_action('owned', 11, {name: 'forward', duration: 1});
  assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 11, name: 'forward', duration: 1});
  for (const motion of [{name: 'forward', duration: 5}, {name: 'backward', speed: .3, duration: 5}]) {
    for (const budgets of [{timeout: .2}, {preparation_timeout: .5}, {timeout: .2, preparation_timeout: .5}]) {
      await client.dog_action('owned', 12, {...motion, ...budgets});
      assert.deepEqual(calls.at(-1).body, {lease: 'owned', seq: 12, ...motion, ...budgets});
    }
  }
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
  for (const protocol of [null, '1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12, 12', '', ' 12', '12 ']) {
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
  console.log('PASS: browser client requests, protocol validation, response shapes, errors and timeout');
}

main().catch(error => { console.error(error); process.exitCode = 1; });
