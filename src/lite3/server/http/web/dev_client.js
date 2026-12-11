/* HTTP commands for the Lite3 console. Ownership and UI timers belong to the caller. */
(function (root) {
  'use strict';

  class Lite3DevClient {
    constructor(fetch_request = root.fetch.bind(root)) {
      this.fetch_request = fetch_request;
    }

    async request(action, body, options = {}) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), options.timeout || 1500);
      const headers = {Accept: 'application/json'};
      if (body !== undefined) headers['Content-Type'] = 'application/json';
      try {
        const response = await this.fetch_request('/api/' + action, {
          method: body === undefined ? 'GET' : 'POST', headers,
          body: body === undefined ? undefined : JSON.stringify(body),
          cache: 'no-store', redirect: 'error', signal: controller.signal,
          keepalive: Boolean(options.keepalive)
        });
        const protocol = response.headers.get('X-Lite3-Dev-Protocol');
        if (protocol !== '9') throw new Error('Unsupported Lite3 protocol');
        const data = await response.json();
        if (!response.ok) {
          const error = new Error(typeof data?.error === 'string' ? data.error : 'HTTP ' + response.status);
          error.status = response.status;
          throw error;
        }
        if (!data || typeof data !== 'object' || Array.isArray(data)) {
          throw new Error('Server response must be a JSON object');
        }
        return data;
      } finally {
        clearTimeout(timer);
      }
    }

    status() { return this.request('status'); }
    acquire(owner = 'browser-console') { return this.request('control/acquire', {owner}); }
    heartbeat(lease) { return this.request('control/heartbeat', {lease}); }
    release(lease, options) { return this.request('control/release', {lease}, options); }
    estop(options) { return this.request('control/estop', {}, options); }
    reset(revision, options) { return this.request('control/reset', {revision}, options); }
    stand(lease, seq) { return this.stand_up(lease, seq); }
    stand_up(lease, seq) { return this.request('dog/stand-up', {lease, seq}); }
    stand_up_if_not(lease, seq) { return this.request('dog/stand-up-if-not', {lease, seq}); }
    lie_down(lease, seq) { return this.request('dog/lie-down', {lease, seq}); }
    lie_down_if_not(lease, seq) { return this.request('dog/lie-down-if-not', {lease, seq}); }
    velocity(lease, seq, {vx = 0, vy = 0, yaw = 0, ttl = 0.4} = {}) {
      return this.request('dog/velocity', {lease, seq, vx, vy, yaw, ttl});
    }
    dog_action(lease, seq, values) {
      const {name, speed, duration} = values;
      if (speed === undefined) {
        return this.request('dog/action', {lease, seq, name, duration});
      }
      return this.request('dog/action', {lease, seq, name, speed, duration});
    }
    stop(lease, options) { return this.request('dog/stop', lease ? {lease} : {}, options); }
    arm_jog(lease, seq, {joint, delta, speed, acceleration, tolerance, completion_frequency}) {
      return this.request('arm/jog', {lease, seq, joint, delta, speed, acceleration, tolerance, completion_frequency});
    }
    arm_action(lease, seq, values) {
      for (const key of Object.keys(values)) {
        if (!['targets', 'speed', 'acceleration', 'tolerance', 'interpolation', 'completion_frequency'].includes(key)) {
          throw new TypeError('Unexpected arm action parameter: ' + key);
        }
      }
      const {targets, speed, acceleration, tolerance, interpolation, completion_frequency} = values;
      return this.request('arm/action', {lease, seq, targets, speed, acceleration, tolerance, interpolation, completion_frequency});
    }
    arm_state() { return this.request('arm/state', {}, {timeout: 6000}); }
    arm_reconnect() { return this.request('arm/reconnect', {}, {timeout: 6000}); }
    arm_operation(id) { return this.request('arm/operation', {id}); }
    arm_stop(lease, options) { return this.request('arm/stop', lease ? {lease} : {}, options); }
  }

  root.Lite3DevClient = Lite3DevClient;
  if (typeof module !== 'undefined' && module.exports) module.exports = Lite3DevClient;
})(globalThis);
