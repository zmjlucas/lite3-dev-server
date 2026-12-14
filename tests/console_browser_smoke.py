"""Exercise the observation console in a browser with a local device fixture."""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time

from browser_support import find_browser


ROOT = Path(__file__).resolve().parents[1]
OBSERVER = r"""
<script>
window.addEventListener('load', async () => {
  const $ = id => document.getElementById(id);
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  const check = (value, message) => { if (!value) throw new Error(message); };
  const scenario = name => fetch('/_test/' + name, {method: 'POST'});
  const calls = () => fetch('/_test/calls').then(response => response.json());
  async function until(test, label) {
    for (let i = 0; i < 100; i++) { if (await test()) return; await delay(30); }
    throw new Error('Timed out: ' + label);
  }
  let result;
  try {
    if (sessionStorage.getItem('empty-camera')) {
      await until(() => $('camera-source').textContent.includes('No cameras found'), 'empty catalog');
      check($('camera-status').textContent.includes('Unavailable'), 'empty catalog did not report unavailable');
      await fetch('/_test/result', {method: 'POST', body: JSON.stringify({ok: true})});
      return;
    }
    check($('camera-source'), 'Camera source selector is missing');
    await until(() => $('dog-posture').textContent.includes('Standing'), 'dog posture');
    await until(() => $('body-vx').textContent.includes('-0.50'), 'body velocity');
    check($('angular-velocity'), 'angular velocity display missing');
    await until(() => $('angular-velocity').textContent.includes('-0.20'), 'angular velocity');
    check($('arm-observe'), 'arm observation switch missing');
    await delay(250);
    check(!(await calls()).some(row => row.path === '/api/arm/observe'), 'arm opened before observation was enabled');
    $('arm-observe').click();
    await until(() => $('joint-b').textContent.includes('12.5'), 'arm feedback');
    await scenario('arm-slow');
    await until(() => $('arm-detail').textContent.includes('1.'), 'slow arm feedback');
    check($('arm-status').textContent.includes('Live'), 'slow arm feedback was marked stale');
    await scenario('arm-normal');
    await until(() => !$('camera-frame').hidden && !$('depth-frame').hidden, 'camera and depth');
    check($('camera-frame').dataset.sourceId === '__configured__', 'unidentified configured camera missing');
    await scenario('discover');
    $('refresh-sources').click();
    await until(() => $('camera-frame').dataset.sourceId === 'front', 'identified camera');
    check($('orientation-roll').textContent.includes('12.5'), 'orientation not rendered');
    check($('target-b').textContent.includes('20.0'), 'arm target not rendered');
    check($('camera-source').textContent.includes('USB 2-9'), 'assigned port missing');
    await scenario('elasticity-stopping');
    await until(() => $('arm-operation').textContent.includes('Adaptive elasticity: Stopping'), 'elasticity stop');
    const blockedReads = (await calls()).filter(row => row.path === '/api/arm/observe').length;
    await delay(350);
    check((await calls()).filter(row => row.path === '/api/arm/observe').length === blockedReads,
          'sampling continued during the elasticity write');
    await scenario('elasticity-timeout');
    await until(() => $('arm-operation').textContent.includes('Timed out') &&
                      $('arm-operation').textContent.includes('preparation_timeout'), 'elasticity timeout');
    check($('pose-standing') && !$('pose-standing').hasAttribute('hidden'), 'standing posture drawing missing');
    await scenario('lying');
    await until(() => $('dog-posture').textContent.includes('Lying'), 'lying posture');
    check(!$('pose-lying').hasAttribute('hidden') && $('pose-standing').hasAttribute('hidden'),
          'posture drawing did not change');
    await scenario('standing');
    const pixel = $('depth-frame').getContext('2d').getImageData(1, 0, 1, 1).data;
    check(pixel[0] || pixel[1] || pixel[2], 'valid depth sample not rendered');
    check($('depth-summary').textContent.includes('m'), 'depth scale not shown');
    const beforeRefresh = (await calls()).filter(row => row.path === '/sources').length;
    await scenario('slow-sources');
    $('refresh-sources').click();
    await until(async () => (await calls()).some(row => row.slowSources), 'slow discovery');
    $('refresh-sources').click(); $('refresh-sources').click(); $('refresh-sources').click();
    await delay(600);
    check((await calls()).filter(row => row.path === '/sources').length - beforeRefresh === 2,
          'refresh launched overlapping source discovery');
    await scenario('lease-active');
    await until(() => $('arm-detail').textContent.includes('control'), 'held lease');
    const armReads = (await calls()).filter(row => row.path === '/api/arm/observe').length;
    await delay(350);
    check((await calls()).filter(row => row.path === '/api/arm/observe').length === armReads,
          'arm sampling continued while another client had control');
    await scenario('arm-stale');
    await until(() => $('arm-status').textContent.includes('Stale'), 'stale arm feedback');
    check($('joint-b').textContent.includes('12.5') && $('arm-detail').textContent.includes('Last'),
          'last observed arm sample was not shown as stale');
    await scenario('arm-read-failure');
    await until(() => $('arm-status').textContent.includes('Unavailable'), 'arm feedback failure');
    check($('dog-status').textContent.includes('Live') && !$('camera-frame').hidden,
          'arm feedback failure hid other data');
    await scenario('camera-corrupt');
    await until(() => $('camera-frame').hidden && $('camera-status').textContent.includes('Unavailable'),
                'invalid camera image');
    await scenario('camera-good');
    await until(() => !$('camera-frame').hidden, 'camera image recovery');
    await scenario('slow-front');
    await until(async () => (await calls()).some(row => row.slow), 'old frame in flight');
    $('camera-source').value = 'arm';
    $('camera-source').dispatchEvent(new Event('change', {bubbles: true}));
    await until(() => $('camera-frame').dataset.sourceId === 'arm', 'independent arm camera');
    await delay(350);
    check($('camera-frame').dataset.sourceId === 'arm', 'old camera replaced current selection');
    await scenario('stale');
    await until(() => $('dog-status').textContent.includes('Stale'), 'stale dog feedback');
    check(!$('body-vx').textContent.includes('-0.50'), 'stale velocity shown as current');
    await scenario('status-offline');
    await until(() => $('connection-status').textContent.includes('Offline'), 'status offline');
    check(!$('camera-frame').hidden, 'status failure hid the camera');
    await scenario('status-online');
    await scenario('camera-offline');
    await until(() => $('camera-frame').hidden && $('camera-status').textContent.includes('Unavailable'), 'camera failure');
    await until(() => $('connection-status').textContent.includes('Online'), 'status recovery');
    await scenario('dog-error');
    await until(() => $('dog-status').textContent.includes('Unavailable'), 'dog receiver fault');
    check($('dog-age').textContent.includes('UDP port'), 'dog receiver reason is missing');
    check(!/simulat|仿真/i.test(document.body.innerText), 'unexpected mode text');
    window.dispatchEvent(new Event('blur'));
    window.dispatchEvent(new Event('pagehide'));
    window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
    await scenario('camera-online');
    await scenario('fresh');
    await until(() => $('dog-status').textContent.includes('Live') && !$('camera-frame').hidden,
                'page restore');
    check($('arm-observe').getAttribute('aria-pressed') === 'false', 'page restore restarted arm sampling');
    window.dispatchEvent(new Event('pagehide'));
    await delay(100);
    const observed = await calls();
    check(observed.some(row => row.path === '/frame/read' && row.source === 'arm'), 'source read missing');
    check(!observed.some(row => row.path === '/source' ||
          (/\/api\/(control|dog|arm)\//.test(row.path) && row.path !== '/api/arm/observe')),
          'the console sent a control or shared selection request');
    await scenario('empty');
    sessionStorage.setItem('empty-camera', 'yes');
    location.reload();
    return;
  } catch (error) { result = {ok: false, error: String(error && error.stack || error)}; }
  await fetch('/_test/result', {method: 'POST', body: JSON.stringify(result)});
});
</script>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', help='Chrome, Chromium or Edge executable')
    args = parser.parse_args()
    browser_path = args.browser or find_browser()
    page_file = ROOT / 'src/lite3/server/http/web/console.html'
    page = page_file.read_text(encoding='utf-8').replace('</body>', OBSERVER + '</body>').encode()
    image = (ROOT / 'tests/fixtures/camera-frame.jpg').read_bytes()
    if len(image) % 2 == 0:
        image += b'\0'
    depth = bytes((0, 0, 232, 3))
    observations = queue.Queue()
    requests = []
    state = {'mode': 'hardware', 'lease_active': False, 'arm_sampled': False,
             'dog_fresh': True, 'arm_fresh': True, 'arm_age': .02, 'status_online': True,
             'camera_online': True, 'slow_front': False, 'catalog_ready': False,
             'slow_sources': False, 'dog_error': False, 'empty': False, 'posture': 'standing',
             'arm_fail_next': False, 'arm_fault': False, 'camera_corrupt': False}

    def status():
        return {'control': {'mode': state['mode'], 'lease_active': state['lease_active'], 'estop': False,
                'dog': {'feedback': {'observed': not state['dog_error'], 'fresh': state['dog_fresh'] and not state['dog_error'],
                        'age_s': .03 if state['dog_fresh'] else 2.0, 'posture': state['posture'],
                        'reason': 'Dog state receiver could not use UDP port 43897' if state['dog_error'] else None,
                        'basic_state': 6, 'gait_state': 0, 'motion_state': 0,
                        'orientation_deg': {'roll': 12.5, 'pitch': -3.25, 'yaw': 90},
                        'angular_velocity_rad_s': {'roll': .1, 'pitch': -.2, 'yaw': .3},
                        'velocity_body': {'vx': -.5, 'vy': .4, 'yaw': -.11},
                        'velocity_world': {'vx': .7, 'vy': -.3, 'yaw': .12}},
                        'velocity': {'vx': .2, 'vy': 0, 'yaw': 0}},
                'arm': {'connected': state['arm_sampled'] and not state['arm_fault'],
                        'reconnect_required': state['arm_fault'],
                        'cached_feedback': {'observed': True, 'moving': False, 'fresh': state['arm_fresh'],
                        'age_s': state['arm_age'] if state['arm_fresh'] else 2.1,
                        'source': 'local_serial', 'position_deg': {'b': 12.5, 's': -3, 'e': 5, 'w': 6, 'h': 7}}
                        if state['arm_sampled'] else None,
                        'hardware_operation': None if state.get('elasticity') else
                            {'phase': 'completed', 'target_position_deg': {'b': 20}},
                        'elasticity_operation': state.get('elasticity')}},
                'camera': {'status': 'error' if state['empty'] else 'live',
                           'source_id': 'front' if state['catalog_ready'] and not state['empty'] else None}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, body, content_type='application/json', headers=()):
            if isinstance(body, dict):
                body = json.dumps(body).encode()
            try:
                self.send_response(code)
                self.send_header('Content-Type', content_type)
                self.send_header('X-Lite3-Dev-Protocol', '13')
                self.send_header('X-Lite3-Camera-Protocol', '2')
                for name, value in headers:
                    self.send_header(name, str(value))
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            if self.path == '/':
                self.reply(200, page, 'text/html')
            elif self.path == '/static/console.js':
                path = ROOT / 'src/lite3/server/http/web/console.js'
                self.reply(200 if path.exists() else 404, path.read_bytes() if path.exists() else b'',
                           'application/javascript')
            elif self.path == '/_test/calls':
                self.reply(200, json.dumps(requests).encode())
            elif self.path == '/api/diagnostics':
                self.reply(200 if state['status_online'] else 503, status() if state['status_online'] else {})
            elif self.path == '/sources':
                row = {'path': '/sources'}
                requests.append(row)
                if state['slow_sources']:
                    row['slowSources'] = True
                    state['slow_sources'] = False
                    time.sleep(.3)
                sources = [
                    {'id': 'front', 'label': 'Front camera', 'kind': 'depth', 'available': True, 'error': None},
                    {'id': 'arm', 'label': 'Arm camera', 'kind': 'arm', 'usb_port': '2-9', 'available': True, 'error': None}]
                unavailable = [{'id': 'wide', 'label': 'Wide camera', 'kind': 'wide_angle',
                                'available': False, 'error': 'Camera offline'}]
                self.reply(200, {'selected': 'front' if state['catalog_ready'] and not state['empty'] else None,
                                 'sources': [] if state['empty'] else sources if state['catalog_ready'] else unavailable})
            elif self.path == '/frame':
                self.reply(200, image + depth, 'application/x-lite3-camera-frame',
                           [('X-Camera-Source-Id', ''), ('X-Camera-Image-Length', len(image)),
                            ('X-Camera-Depth-Width', 2), ('X-Camera-Depth-Height', 1),
                            ('X-Camera-Depth-Scale', .001)])
            else:
                self.reply(404, {})

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            if self.path == '/_test/result':
                observations.put(json.loads(body))
                self.reply(200, {})
                return
            if self.path.startswith('/_test/'):
                name = self.path.rsplit('/', 1)[-1]
                if name == 'lease-active': state['lease_active'] = True
                if name == 'discover': state['catalog_ready'] = True
                if name == 'lying': state['posture'] = 'lying'
                if name == 'standing': state['posture'] = 'standing'
                if name == 'slow-sources': state['slow_sources'] = True
                if name == 'dog-error': state['dog_error'] = True
                if name == 'empty': state['empty'] = True
                if name == 'elasticity-stopping':
                    state['elasticity'] = {'kind': 'adaptive_elasticity', 'phase': 'stopping'}
                if name == 'elasticity-timeout':
                    state['elasticity'] = {'kind': 'adaptive_elasticity', 'phase': 'timed_out',
                                           'reason': 'preparation_timeout'}
                if name == 'arm-stale': state['arm_fresh'] = False
                if name == 'arm-slow': state['arm_age'] = 1.0
                if name == 'arm-normal': state['arm_age'] = .02
                if name == 'arm-read-failure': state['lease_active'], state['arm_fail_next'] = False, True
                if name == 'slow-front': state['slow_front'] = True
                if name == 'stale': state['dog_fresh'] = False
                if name == 'status-offline': state['status_online'] = False
                if name == 'status-online': state['status_online'] = True
                if name == 'camera-offline': state['camera_online'] = False
                if name == 'camera-online': state['camera_online'] = True
                if name == 'camera-corrupt': state['camera_corrupt'] = True
                if name == 'camera-good': state['camera_corrupt'] = False
                if name == 'fresh': state['dog_fresh'], state['dog_error'] = True, False
                self.reply(200, {})
                return
            values = json.loads(body or b'{}')
            row = {'path': self.path, 'source': values.get('source_id')}
            requests.append(row)
            if self.path == '/api/arm/observe':
                if state['arm_fail_next']:
                    state['arm_fail_next'], state['arm_fault'] = False, True
                    self.reply(503, {'error': 'Arm read failed'})
                else:
                    state['arm_sampled'] = True
                    self.reply(200, {'observed': True, 'busy': False})
            elif self.path == '/frame/read':
                if state['slow_front'] and row['source'] == 'front':
                    row['slow'] = True
                    state['slow_front'] = False
                    time.sleep(.3)
                if not state['camera_online']:
                    self.reply(503, {'status': 'error', 'error': 'Camera unavailable'})
                elif state['camera_corrupt']:
                    invalid = b'not-a-jpeg'
                    self.reply(200, invalid, 'application/x-lite3-camera-frame',
                               [('X-Camera-Source-Id', row['source']), ('X-Camera-Image-Length', len(invalid))])
                elif row['source'] == 'front':
                    self.reply(200, image + depth, 'application/x-lite3-camera-frame',
                               [('X-Camera-Source-Id', 'front'), ('X-Camera-Image-Length', len(image)),
                                ('X-Camera-Depth-Width', 2), ('X-Camera-Depth-Height', 1),
                                ('X-Camera-Depth-Scale', .001)])
                else:
                    self.reply(200, image, 'application/x-lite3-camera-frame',
                               [('X-Camera-Source-Id', row['source']), ('X-Camera-Image-Length', len(image))])
            else:
                self.reply(404, {})

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as http, tempfile.TemporaryDirectory(prefix='lite3-console-') as profile:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        browser = subprocess.Popen([browser_path, '--headless', '--disable-gpu', '--disable-background-networking',
                                    '--disable-extensions', '--no-first-run', '--user-data-dir=' + profile,
                                    'http://127.0.0.1:{}/'.format(http.server_port)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            result = observations.get(timeout=20)
        finally:
            if os.name == 'nt' and browser.poll() is None:
                subprocess.run(['taskkill', '/PID', str(browser.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            elif browser.poll() is None:
                browser.terminate()
            try:
                browser.wait(timeout=3)
            except subprocess.TimeoutExpired:
                browser.kill()
                browser.wait()
            http.shutdown()
    assert result['ok'], result.get('error', 'Browser check failed')
    print('PASS: observation console, direct cameras, feedback freshness, and request boundaries')


if __name__ == '__main__':
    main()
