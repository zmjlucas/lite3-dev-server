"""R5 transport fixtures used at the gateway and SDK boundaries."""
import json
import threading
import time
from unittest.mock import patch

from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.arm.worker import SerialSession


class FakeTransport:
    def __init__(self):
        self.position = {'b': 10., 's': 20., 'e': 30., 'w': 40., 'h': 0.}
        self.targets = []
        self.read_entered = threading.Event()
        self.read_release = None

    def read_state(self):
        self.read_entered.set()
        if self.read_release:
            self.read_release.wait(2)
        return {'position_deg': dict(self.position), 'moving': False,
                'observed': True, 'motion_enabled': True, 'reason': None}

    def write_targets(self, targets, speed, acceleration=10):
        self.targets.append((dict(targets), speed, acceleration))
        self.position.update(targets)

    def status(self):
        return {'connected': True, 'reconnect_required': False, 'cached_feedback': None}

    def close(self):
        pass


def finish(gateway, operation, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = gateway.operation(operation['operation_id'])
        if result['phase'] in ('completed', 'commanded_unverified', 'failed', 'timed_out', 'fault', 'cancelled'):
            return result
        time.sleep(.005)
    raise AssertionError('operation did not finish')


def initialized_gateway():
    transport = FakeTransport()
    transport.position = dict.fromkeys('bsewh', 0.)
    gateway = ArmMotionGateway('/dev/testR5', transport=transport)
    with patch('lite3.server.arm.motion.VERIFY_INTERVAL', .001):
        initial = gateway.action(dict.fromkeys('bsewh', 0.), time.monotonic() + 2)
        if finish(gateway, initial)['phase'] != 'completed':
            gateway.close()
            raise AssertionError('Initial arm target was not acknowledged')
    return gateway, transport


class Port:
    def __init__(self):
        self.writes = []

    def write(self, payload):
        self.writes.append(json.loads(payload))
        return len(payload)

    def close(self):
        pass


class ElasticTransport(FakeTransport):
    def __init__(self):
        super().__init__()
        self.port = Port()
        self.session = SerialSession('/dev/testR5')
        self.session._port = self.port

    def set_adaptive_elasticity(self, enabled):
        self.session.set_adaptive_elasticity(enabled)

    def close(self):
        self.session.close()
