"""Dog state packets, clock and UDP capture for control tests."""
import struct
import threading
from pathlib import Path

from lite3.server.control import service as control
from lite3.server.dog.state import DogStateReceiver
from lite3.server.dog.state_capture import decode_udp_packet


def captured_startup():
    path = Path(__file__).with_name('dog-state-sz0udr-ipv4.hex')
    payload, _ = decode_udp_packet(bytes.fromhex(path.read_text()), '192.168.1.120', 43897)
    return payload


def state_packet(basic=6, motion=0, need_move=0):
    # Offsets derived independently from the vendor C++ header's native struct.
    payload = bytearray(208)
    struct.pack_into('<iii', payload, 0, basic, 0, 0)
    struct.pack_into('<18d', payload, 16, *([0.0] * 18))
    struct.pack_into('<i', payload, 172, motion)
    struct.pack_into('<d', payload, 176, 0.75)
    payload[188] = need_move
    struct.pack_into('<2d', payload, 192, 1.0, 2.0)
    return struct.pack('<III', 0x0901, 208, 1) + payload


def legacy_state_packet(basic=6, motion=0, need_move=0):
    # Vendor installed on sz0udr: pack(4), no policy field, 200-byte body.
    payload = bytearray(200)
    struct.pack_into('<ii', payload, 0, basic, 0)
    struct.pack_into('<18d', payload, 8, *([1.25] * 18))
    struct.pack_into('<i', payload, 164, motion)
    struct.pack_into('<d', payload, 168, 64.0)
    payload[180] = need_move
    struct.pack_into('<2d', payload, 184, 2.5, 0.45)
    return struct.pack('<III', 0x0901, 200, 1) + payload


class ManualClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class DatagramSink:
    def __init__(self):
        self.packets = []
        self.timeout = None
        self.fail_codes = set()
        self.after_send = None
        self.threads = set()

    def settimeout(self, timeout):
        self.timeout = timeout

    def sendto(self, packet, target):
        self.threads.add(threading.get_ident())
        code, value, flag = struct.unpack('<III', packet[:12])
        amount = struct.unpack('<d', packet[12:])[0] if len(packet) == 20 else value
        self.packets.append((code, amount, flag, target))
        if self.after_send:
            self.after_send(code, amount)
        if code in self.fail_codes:
            raise OSError('injected transport failure')
        return len(packet)

    def close(self):
        pass


def prepare_dog(service, clock, lease):
    if service._dog_state is not None:
        service._dog_state._accept_datagram(state_packet(basic=1), ('127.0.0.1', 50000))
    service.dispatch('dog/stand-up-if-not', {'lease': lease, 'seq': 1})
    service._tick()
    for elapsed in (1.5, 1.5, 1.5, .5, .21, .21, .21):
        clock.advance(elapsed)
        if service._dog_state is not None:
            service._dog_state._accept_datagram(state_packet(), ('127.0.0.1', 50000))
        service.dispatch('control/heartbeat', {'lease': lease})
        service._tick()


def hardware_service(clock, arm_gateway=None):
    receiver = DogStateReceiver('127.0.0.1', clock=clock)
    return control.ControlService(clock=clock, dog_host='127.0.0.1',
                                  dog_state=receiver, arm_gateway=arm_gateway)


def finish_stop(service, clock):
    while service._stop_remaining:
        service._tick()
        clock.advance(.051)
