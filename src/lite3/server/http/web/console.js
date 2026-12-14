'use strict';

(() => {
  const $ = id => document.getElementById(id);
  const state = {
    status: null, statusStarted: 0, online: false, stopped: false,
    sources: [], selected: '', cameraEpoch: 0, cameraTimer: null,
    cameraAbort: null, cameraUrl: null, cameraExpires: 0, cameraCaptured: 0,
    armError: false, armInFlight: false, armEnabled: false, lifecycle: 0,
    sourceInFlight: false, sourceRefreshQueued: false,
  };
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const number = (value, digits = 2) => finite(value) ? value.toFixed(digits) : '—';
  const set = (id, value) => { $(id).textContent = value; };
  const safeReason = value => typeof value === 'string' && !/simulat|仿真/i.test(value)
    ? value.slice(0, 240) : 'Check the connection and try again.';
  const elapsed = since => Math.max(0, (performance.now() - since) / 1000);

  async function request(url, options = {}, timeout = 2000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    try {
      const response = await fetch(url, {...options, signal: controller.signal, cache: 'no-store'});
      const control = url.startsWith('/api/');
      const header = control ? 'X-Lite3-Dev-Protocol' : 'X-Lite3-Camera-Protocol';
      if (response.headers.get(header) !== (control ? '12' : '2')) {
        throw new Error('Unsupported Lite3 protocol');
      }
      if (!response.ok) {
        let details = {};
        try { details = await response.json(); } catch (_) {}
        throw new Error(typeof details.error === 'string' ? details.error : 'Request failed');
      }
      return await response.json();
    } finally { clearTimeout(timer); }
  }

  function renderStatus() {
    const control = state.status && state.status.control;
    const online = state.online && control && elapsed(state.statusStarted) < 2;
    set('connection-status', online ? 'Online' : 'Offline');
    $('connection-dot').classList.toggle('online', Boolean(online));
    const dog = online ? control.dog || {} : {};
    const feedback = dog.feedback || {};
    const dogObserved = feedback.observed === true;
    const dogAge = dogObserved && finite(feedback.age_s) ? feedback.age_s + elapsed(state.statusStarted) : null;
    const dogFresh = dogObserved && feedback.fresh === true && dogAge !== null && dogAge <= .5;
    const dogReason = feedback.simulated !== true && typeof feedback.reason === 'string' ? feedback.reason : '';
    const dogError = dogReason && !/waiting for dog state feedback|receiver has not started/i.test(dogReason);
    const dogStatus = !online ? 'Unavailable' : dogFresh ? 'Live' : dogObserved ? 'Stale' : dogError ? 'Unavailable' : 'Waiting';
    set('dog-status', dogStatus);
    const postures = {standing: 'Standing', lying: 'Lying', unknown: 'Unknown'};
    set('dog-posture', dogFresh ? postures[feedback.posture] || 'Unknown' : 'Unknown');
    for (const posture of ['standing', 'lying']) {
      $('pose-' + posture).toggleAttribute('hidden', !dogFresh || feedback.posture !== posture);
    }
    set('dog-age', dogAge === null ? (dogError ? safeReason(dogReason) : 'Waiting for robot feedback') :
      `${dogFresh ? 'Controller feedback' : 'Last feedback'} · ${number(dogAge, 1)} s ago`);
    const orientation = dogFresh ? feedback.orientation_deg || {} : {};
    for (const axis of ['roll', 'pitch', 'yaw']) set('orientation-' + axis, number(orientation[axis], 1));
    for (const [id, key] of [['dog-basic', 'basic_state'], ['dog-gait', 'gait_state'], ['dog-motion', 'motion_state']]) {
      set(id, dogFresh && Number.isInteger(feedback[key]) ? String(feedback[key]) : '—');
    }
    set('dog-balance', dogFresh && typeof feedback.balanced === 'boolean' ?
      (feedback.balanced ? 'Balanced' : 'Adjusting') : '—');
    const body = dogFresh ? feedback.velocity_body || {} : {};
    for (const axis of ['vx', 'vy', 'yaw']) set('body-' + axis, number(body[axis]));
    const world = dogFresh ? feedback.velocity_world || {} : {};
    set('world-velocity', finite(world.vx) && finite(world.vy) && finite(world.yaw) ?
      `X ${number(world.vx)} m/s · Y ${number(world.vy)} m/s · yaw ${number(world.yaw)} rad/s` : '—');
    const angular = dogFresh ? feedback.angular_velocity_rad_s || {} : {};
    set('angular-velocity', finite(angular.roll) && finite(angular.pitch) && finite(angular.yaw) ?
      `roll ${number(angular.roll)} · pitch ${number(angular.pitch)} · yaw ${number(angular.yaw)} rad/s` : '—');
    const command = dog.velocity || {};
    set('command-velocity', finite(command.vx) && finite(command.vy) && finite(command.yaw) ?
      `X ${number(command.vx)} m/s · Y ${number(command.vy)} m/s · yaw ${number(command.yaw)} rad/s` : '—');
    set('velocity-note', dogFresh && finite(body.vx) ? 'Reported by the robot in its body coordinate frame.' :
      dogObserved && !dogFresh ? 'The last robot feedback is stale.' : 'Waiting for measured velocity feedback.');

    const arm = online ? control.arm || {} : {};
    const sample = arm.cached_feedback || {};
    const armAge = finite(sample.age_s) ? sample.age_s + elapsed(state.statusStarted) : null;
    const armObserved = sample.observed === true;
    const armFresh = armObserved && sample.fresh === true && armAge !== null && armAge <= 2;
    let armStatus = !online ? 'Unavailable' : armFresh ?
      (state.armEnabled ? 'Live controller' : 'Cached controller') :
      armObserved ? 'Stale controller' : 'Waiting';
    if (online && (arm.reconnect_required || state.armError)) armStatus = 'Unavailable';
    set('arm-status', armStatus);
    const positions = armObserved ? sample.position_deg || {} : {};
    const operation = arm.hardware_operation || arm.elasticity_operation || {};
    const targets = operation.target_position_deg || operation.requested_targets || {};
    for (const axis of ['b', 's', 'e', 'w', 'h']) {
      set('joint-' + axis, finite(positions[axis]) ? number(positions[axis], 1) + '°' : '—');
      set('target-' + axis, finite(targets[axis]) ? number(targets[axis], 1) + '°' : '—');
    }
    let armDetail = 'Waiting for controller feedback. Angles are in degrees.';
    if (!online) armDetail = 'The service is unavailable.';
    else if (arm.reconnect_required || state.armError) armDetail = 'Controller feedback is unavailable. Check the arm connection.';
    else if (state.armEnabled && control.lease_active) armDetail = 'Sampling pauses while another client has control.' +
      (armAge === null ? '' : ` Last controller feedback: ${number(armAge, 1)} s ago.`);
    else if (armAge !== null) armDetail = `${armFresh ? 'Controller feedback' : 'Last controller feedback'} · ${number(armAge, 1)} s ago. Angles are in degrees.`;
    else if (!state.armEnabled) armDetail = 'Start feedback to read the arm controller. Angles are in degrees.';
    set('arm-detail', armDetail);
    const phases = {preflight: 'Preparing', moving: 'Moving', stopping: 'Stopping', completed: 'Completed',
      cancelled: 'Cancelled', fault: 'Fault', commanded_unverified: 'Completion unverified',
      failed: 'Failed', timed_out: 'Timed out'};
    const operationName = operation.kind === 'adaptive_elasticity' ? 'Adaptive elasticity' : 'Last operation';
    const reason = operation.reason ? ' · ' + safeReason(operation.reason) : '';
    set('arm-operation', phases[operation.phase] ?
      operationName + ': ' + phases[operation.phase] + reason : 'No recent arm operation.');
  }

  async function pollStatus(epoch = state.lifecycle) {
    if (state.stopped || epoch !== state.lifecycle) return;
    const started = performance.now();
    try {
      const snapshot = await request('/api/diagnostics', {}, 1500);
      if (state.stopped || epoch !== state.lifecycle) return;
      if (!snapshot || !snapshot.control || !snapshot.control.dog || !snapshot.control.arm) throw new Error('Invalid status');
      state.status = snapshot;
      state.statusStarted = started;
      state.online = true;
      if (!state.selected || (state.selected === '__configured__' && snapshot.camera &&
          state.sources.some(source => source.id === snapshot.camera.source_id))) renderSources();
    } catch (_) { if (epoch === state.lifecycle) state.online = false; }
    if (state.stopped || epoch !== state.lifecycle) return;
    renderStatus();
    state.statusTimer = setTimeout(() => pollStatus(epoch), 200);
  }

  async function pollArm(epoch = state.lifecycle) {
    if (state.stopped || epoch !== state.lifecycle) return;
    const control = state.online && state.status && state.status.control;
    const arm = control && control.arm;
    const phase = (arm?.hardware_operation || arm?.elasticity_operation)?.phase;
    if (state.armEnabled && !state.armInFlight && control && ['readonly', 'hardware'].includes(control.mode) &&
        !control.lease_active && !control.deployment_reserved && arm && !arm.reconnect_required &&
        !['preflight', 'moving', 'stopping'].includes(phase)) {
      state.armInFlight = true;
      try {
        const result = await request('/api/arm/observe', {
          method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}',
        }, 4000);
        if (epoch === state.lifecycle) state.armError = result.observed !== true && result.busy !== true;
      } catch (error) {
        if (epoch === state.lifecycle && !/busy/i.test(error.message)) state.armError = true;
      }
      finally { state.armInFlight = false; }
      if (epoch === state.lifecycle && !state.stopped) renderStatus();
    }
    if (!state.stopped && epoch === state.lifecycle) state.armTimer = setTimeout(() => pollArm(epoch), 250);
  }

  function clearCamera(message, status = 'Unavailable') {
    $('camera-frame').hidden = true;
    $('camera-current').hidden = true;
    $('camera-empty').hidden = false;
    $('depth-section').hidden = true;
    $('depth-frame').hidden = true;
    set('camera-empty', message);
    set('camera-message', message);
    set('camera-status', status);
    set('camera-age', '—');
    state.cameraExpires = 0;
    if (state.cameraUrl) URL.revokeObjectURL(state.cameraUrl);
    state.cameraUrl = null;
    $('camera-frame').removeAttribute('src');
    delete $('camera-frame').dataset.sourceId;
  }

  function selectSource(value) {
    if (value === state.selected) {
      if (!value && $('camera-status').textContent !== 'Unavailable') clearCamera('No camera is available.');
      return;
    }
    state.selected = value;
    state.cameraEpoch += 1;
    if (state.cameraAbort) state.cameraAbort.abort();
    clearTimeout(state.cameraTimer);
    clearCamera(value ? 'Waiting for a camera frame.' : 'No camera is available.', value ? 'Starting' : 'Unavailable');
    if (value) state.cameraTimer = setTimeout(() => pollCamera(state.cameraEpoch), 0);
  }

  function renderSources() {
    const selector = $('camera-source');
    const previous = state.selected;
    const camera = state.status && state.status.camera;
    const fallback = camera && camera.status === 'live' &&
      (!camera.source_id || !state.sources.some(source => source.id === camera.source_id));
    selector.replaceChildren();
    if (fallback) {
      const option = new Option('Configured camera (identity pending)', '__configured__');
      selector.add(option);
    }
    for (const source of state.sources) {
      const label = (typeof source.label === 'string' ? source.label : 'Camera') +
        (source.usb_port ? ' · USB ' + source.usb_port : '');
      const option = new Option(source.available ? label : label + ' — unavailable', source.id);
      option.disabled = !source.available;
      selector.add(option);
    }
    if (!selector.options.length) selector.add(new Option('No cameras found', ''));
    const available = state.sources.filter(source => source.available);
    let selected = available.some(source => source.id === previous) || (fallback && previous === '__configured__')
      ? previous : '';
    if (!selected && fallback) selected = '__configured__';
    if (!selected && camera && available.some(source => source.id === camera.source_id)) selected = camera.source_id;
    if (!selected && available.length) selected = available[0].id;
    selector.value = selected;
    selectSource(selected);
  }

  async function pollSources(epoch = state.lifecycle) {
    if (state.stopped || epoch !== state.lifecycle) return;
    if (state.sourceInFlight) {
      state.sourceRefreshQueued = true;
      return;
    }
    state.sourceInFlight = true;
    try {
      const catalog = await request('/sources', {}, 4000);
      if (state.stopped || epoch !== state.lifecycle) return;
      if (!catalog || !Array.isArray(catalog.sources)) throw new Error('Invalid catalog');
      state.sources = catalog.sources.filter(source => source && typeof source.id === 'string');
      renderSources();
      const unavailable = state.sources.filter(source => !source.available);
      if (!state.selected && unavailable.length) set('camera-message', safeReason(unavailable[0].error));
    } catch (_) {
      if (epoch === state.lifecycle && !state.selected) set('camera-message', 'Camera discovery is unavailable.');
    } finally {
      state.sourceInFlight = false;
      if (!state.stopped) {
        clearTimeout(state.sourceTimer);
        const delay = state.sourceRefreshQueued ? 0 : 8000;
        state.sourceRefreshQueued = false;
        state.sourceTimer = setTimeout(() => pollSources(state.lifecycle), delay);
      }
    }
  }

  function drawDepth(bytes, imageLength, response) {
    const width = Number(response.headers.get('X-Camera-Depth-Width'));
    const height = Number(response.headers.get('X-Camera-Depth-Height'));
    const scale = Number(response.headers.get('X-Camera-Depth-Scale'));
    const canvas = $('depth-frame');
    if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1 ||
        width * height > 4000000 || !finite(scale) || scale <= 0 || bytes.byteLength - imageLength !== width * height * 2) {
      $('depth-section').hidden = true;
      canvas.hidden = true;
      return;
    }
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext('2d');
    const pixels = context.createImageData(width, height);
    const data = new DataView(bytes, imageLength);
    let minimum = Infinity, maximum = 0;
    for (let i = 0; i < width * height; i++) {
      const sample = data.getUint16(i * 2, true);
      const offset = i * 4;
      pixels.data[offset + 3] = 255;
      if (!sample) continue;
      const distance = sample * scale;
      minimum = Math.min(minimum, distance);
      maximum = Math.max(maximum, distance);
      const t = Math.min(distance / 5, 1);
      pixels.data[offset] = Math.round(35 + 200 * t);
      pixels.data[offset + 1] = Math.round(195 - 80 * t);
      pixels.data[offset + 2] = Math.round(175 - 105 * t);
    }
    context.putImageData(pixels, 0, 0);
    set('depth-summary', minimum === Infinity ? `${width} × ${height} · No distance samples` :
      `${width} × ${height} · ${number(minimum)}–${number(maximum)} m · zero means no measurement`);
    canvas.hidden = false;
    $('depth-section').hidden = false;
  }

  async function pollCamera(epoch) {
    if (state.stopped || epoch !== state.cameraEpoch || !state.selected) return;
    const selected = state.selected;
    const controller = new AbortController();
    state.cameraAbort = controller;
    const started = performance.now();
    const timeout = setTimeout(() => controller.abort(), 3500);
    let candidateUrl = null;
    try {
      const configured = selected === '__configured__';
      const response = await fetch(configured ? '/frame' : '/frame/read', configured ?
        {signal: controller.signal, cache: 'no-store'} :
        {method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({source_id: selected, timeout: 2}), signal: controller.signal, cache: 'no-store'});
      if (!response.ok) {
        let details = {};
        try { details = await response.json(); } catch (_) {}
        throw new Error(safeReason(details.error));
      }
      if (response.headers.get('X-Lite3-Camera-Protocol') !== '2') {
        throw new Error('Unsupported Lite3 camera protocol');
      }
      const bytes = await response.arrayBuffer();
      if (epoch !== state.cameraEpoch || state.stopped) return;
      const sourceId = response.headers.get('X-Camera-Source-Id');
      const imageLength = Number(response.headers.get('X-Camera-Image-Length'));
      if ((!configured && sourceId !== selected) || !Number.isInteger(imageLength) ||
          imageLength <= 0 || imageLength > bytes.byteLength) throw new Error('Invalid camera frame.');
      const headerAge = Number(response.headers.get('X-Camera-Frame-Age-S'));
      const headerMaxAge = Number(response.headers.get('X-Camera-Frame-Max-Age-S'));
      const age = finite(headerAge) && headerAge >= 0 ? headerAge : 0;
      const maxAge = finite(headerMaxAge) && headerMaxAge > 0 ? headerMaxAge : 2;
      candidateUrl = URL.createObjectURL(new Blob([bytes.slice(0, imageLength)], {type: 'image/jpeg'}));
      const decoded = new Image();
      decoded.src = candidateUrl;
      try { await decoded.decode(); } catch (_) { throw new Error('The camera image could not be decoded.'); }
      if (epoch !== state.cameraEpoch || state.stopped) return;
      const remaining = maxAge - age - elapsed(started);
      if (remaining <= 0) throw new Error('The camera frame is stale.');
      const oldUrl = state.cameraUrl;
      state.cameraUrl = candidateUrl;
      candidateUrl = null;
      const image = $('camera-frame');
      image.src = state.cameraUrl;
      image.dataset.sourceId = selected;
      image.hidden = false;
      $('camera-empty').hidden = true;
      const source = state.sources.find(item => item.id === selected);
      set('camera-current', source ? source.label : 'Configured camera');
      $('camera-current').hidden = false;
      set('camera-message', 'Frames update independently of robot feedback.');
      set('camera-status', 'Live');
      state.cameraCaptured = performance.now() - (age + elapsed(started)) * 1000;
      state.cameraExpires = performance.now() + remaining * 1000;
      if (oldUrl) URL.revokeObjectURL(oldUrl);
      drawDepth(bytes, imageLength, response);
    } catch (error) {
      if (epoch === state.cameraEpoch && !state.stopped) clearCamera(safeReason(error.message));
    } finally {
      if (candidateUrl) URL.revokeObjectURL(candidateUrl);
      clearTimeout(timeout);
      if (state.cameraAbort === controller) state.cameraAbort = null;
      if (epoch === state.cameraEpoch && !state.stopped) state.cameraTimer = setTimeout(() => pollCamera(epoch), 200);
    }
  }

  $('camera-source').addEventListener('change', event => selectSource(event.target.value));
  $('arm-observe').addEventListener('click', () => {
    state.armEnabled = !state.armEnabled;
    $('arm-observe').setAttribute('aria-pressed', String(state.armEnabled));
    set('arm-observe', state.armEnabled ? 'Pause feedback' : 'Start feedback');
    renderStatus();
  });
  $('refresh-sources').addEventListener('click', () => {
    clearTimeout(state.sourceTimer);
    pollSources();
  });
  let freshnessTimer;
  function start() {
    state.stopped = false;
    state.lifecycle += 1;
    freshnessTimer = setInterval(() => {
    renderStatus();
    if (state.cameraExpires && performance.now() >= state.cameraExpires) clearCamera('The camera frame is stale.');
    else if (state.cameraExpires) set('camera-age', `${number(elapsed(state.cameraCaptured), 1)} s old`);
    }, 150);
    pollStatus();
    pollSources();
    pollArm();
    if (state.selected) state.cameraTimer = setTimeout(() => pollCamera(state.cameraEpoch), 0);
  }
  window.addEventListener('pagehide', () => {
    state.stopped = true;
    state.armEnabled = false;
    $('arm-observe').setAttribute('aria-pressed', 'false');
    set('arm-observe', 'Start feedback');
    state.lifecycle += 1;
    state.cameraEpoch += 1;
    clearTimeout(state.cameraTimer);
    clearTimeout(state.sourceTimer);
    clearTimeout(state.statusTimer);
    clearTimeout(state.armTimer);
    clearInterval(freshnessTimer);
    if (state.cameraAbort) state.cameraAbort.abort();
    clearCamera('Waiting for a camera frame.', 'Waiting');
  });
  window.addEventListener('pageshow', event => { if (event.persisted && state.stopped) start(); });
  start();
})();
