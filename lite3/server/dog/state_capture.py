"""Passive Linux IPv4/UDP copies, leaving the normal UDP owner undisturbed.

AF_PACKET SOCK_DGRAM removes the link header. A socket filter limits capture
to the robot's unfragmented state uploads before any packets are queued.
The adapter only receives; it never binds a UDP port or changes an interface.
"""
import ctypes
import errno
import re
import socket
import struct


ETH_P_IP = 0x0800
SO_ATTACH_FILTER = 26
SO_LOCK_FILTER = 44
IGNORED_PACKET = (b'', ('0.0.0.0', 0))


def validate_interface(value):
    if not isinstance(value, str) or re.fullmatch(r'[A-Za-z0-9_.:-]{1,15}', value) is None:
        raise ValueError('Dog state interface must be a Linux network interface name (1-15 characters)')
    return value


def _checksum(data):
    if len(data) % 2:
        data = data + b'\0'
    total = sum(struct.unpack('!{}H'.format(len(data) // 2), data))
    total = (total & 0xffff) + (total >> 16)
    total = (total & 0xffff) + (total >> 16)
    return (~total) & 0xffff


def decode_udp_packet(packet, host, port):
    """Return a validated UDP payload/source, or None for untrusted input.

    Packet sockets precede the kernel's IPv4/UDP validation, so both checksums
    and declared lengths are checked here. IPv4 UDP permits a zero checksum.
    Fragment reassembly is deliberately left to the regular network stack.
    """
    if len(packet) < 20 or packet[0] >> 4 != 4:
        return None
    header_size = (packet[0] & 15) * 4
    if header_size < 20 or len(packet) < header_size + 8 or packet[9] != 17:
        return None
    total_size = struct.unpack_from('!H', packet, 2)[0]
    fragments = struct.unpack_from('!H', packet, 6)[0]
    if (total_size < header_size + 8 or total_size > len(packet)
            or fragments & 0xbfff or _checksum(packet[:header_size]) != 0):
        return None
    if socket.inet_ntoa(packet[12:16]) != host:
        return None
    source_port, target_port, udp_size, check = struct.unpack_from('!HHHH', packet, header_size)
    if target_port != port or udp_size < 8 or udp_size != total_size - header_size:
        return None
    datagram = packet[header_size:total_size]
    if check:
        pseudo_header = packet[12:20] + b'\0\x11' + struct.pack('!H', udp_size)
        if _checksum(pseudo_header + datagram) != 0:
            return None
    return datagram[8:], (host, source_port)


def _filter(candidate, host, port):
    """Install classic BPF on IP packets, with offsets relative to the IP header.

    See https://docs.kernel.org/networking/filter.html for sock_fprog ABI.
    Jump offsets below target the final reject instruction (index 13).
    """
    class BpfInstruction(ctypes.Structure):
        _fields_ = [('code', ctypes.c_ushort), ('jt', ctypes.c_ubyte),
                    ('jf', ctypes.c_ubyte), ('k', ctypes.c_uint32)]

    class BpfProgram(ctypes.Structure):
        _fields_ = [('length', ctypes.c_ushort), ('instructions', ctypes.POINTER(BpfInstruction))]

    source = struct.unpack('!I', socket.inet_aton(host))[0]
    instructions = (
        (0x30, 0, 0, 9),           # ld byte IP protocol
        (0x15, 0, 11, 17),         # UDP
        (0x20, 0, 0, 12),          # ld word source address
        (0x15, 0, 9, source),
        (0x28, 0, 0, 6),           # ld half fragment flags/offset
        (0x45, 7, 0, 0xbfff),      # reject reserved/MF/offset; permit DF
        (0xb1, 0, 0, 0),           # X = 4 * IP header length
        (0x48, 0, 0, 2),           # ld half [X + UDP destination port]
        (0x15, 0, 4, port),
        (0x40, 0, 0, 8),           # ld word [X + UDP payload code]
        (0x15, 1, 0, 0x01090000),   # little-endian vendor 0x0901
        (0x15, 0, 1, 0x080f0511),   # little-endian vendor 0x11050f08
        (0x06, 0, 0, 0xffff),      # accept
        (0x06, 0, 0, 0),           # reject
    )
    array = (BpfInstruction * len(instructions))(*(BpfInstruction(*item) for item in instructions))
    program = BpfProgram(len(instructions), array)
    candidate.setsockopt(socket.SOL_SOCKET, SO_ATTACH_FILTER, bytes(program))
    candidate.setsockopt(socket.SOL_SOCKET, SO_LOCK_FILTER, 1)


def _interface_addresses(interface):
    """Snapshot this interface's IPv4 addresses, including secondary addresses.

    Linux getifaddrs supplies every address, unlike SIOCGIFADDR's primary-only
    result. Refresh on each socket open so reconnects follow address changes.
    """
    class SocketAddress(ctypes.Structure):
        _fields_ = [('family', ctypes.c_ushort), ('data', ctypes.c_ubyte * 14)]

    class NetworkInterface(ctypes.Structure):
        pass

    NetworkInterface._fields_ = [
        ('next', ctypes.POINTER(NetworkInterface)), ('name', ctypes.c_char_p),
        ('flags', ctypes.c_uint), ('address', ctypes.POINTER(SocketAddress)),
        ('netmask', ctypes.POINTER(SocketAddress)), ('broadcast', ctypes.POINTER(SocketAddress)),
        ('data', ctypes.c_void_p),
    ]
    libc = ctypes.CDLL(None, use_errno=True)
    libc.getifaddrs.argtypes = [ctypes.POINTER(ctypes.POINTER(NetworkInterface))]
    libc.getifaddrs.restype = ctypes.c_int
    libc.freeifaddrs.argtypes = [ctypes.POINTER(NetworkInterface)]
    libc.freeifaddrs.restype = None
    head = ctypes.POINTER(NetworkInterface)()
    if libc.getifaddrs(ctypes.byref(head)) != 0:
        raise OSError(ctypes.get_errno(), 'Could not inspect capture interface addresses')
    addresses = set()
    found = False
    try:
        current = head
        while current:
            entry = current.contents
            name = entry.name.decode('ascii', errors='replace')
            if name == interface or name.startswith(interface + ':'):
                found = True
                if entry.address and entry.address.contents.family == socket.AF_INET:
                    addresses.add(bytes(entry.address.contents.data[2:6]))
            current = entry.next
    finally:
        libc.freeifaddrs(head)
    if not addresses:
        raise OSError(errno.EADDRNOTAVAIL if found else errno.ENODEV,
                      'Capture interface has no local IPv4 address: ' + interface)
    return addresses


class PacketSocket:
    """Socket-shaped source for DogStateReceiver's existing bounded drain loop."""

    def __init__(self, host, port, interface):
        validate_interface(interface)
        if not hasattr(socket, 'AF_PACKET'):
            raise OSError(errno.EAFNOSUPPORT, 'Passive dog state capture requires Linux AF_PACKET')
        self._host = host
        self._port = port
        self._local_addresses = _interface_addresses(interface)
        # Protocol zero queues nothing until the filter is installed and bind succeeds.
        self._socket = socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, 0)
        try:
            _filter(self._socket, host, port)
            self._socket.bind((interface, ETH_P_IP))
        except BaseException:
            self._socket.close()
            raise

    def settimeout(self, timeout):
        self._socket.settimeout(timeout)

    def recvfrom(self, size):
        # Read the entire IP packet for checksum validation, then preserve UDP
        # recvfrom truncation semantics so malformed oversized uploads invalidate
        # an earlier ready sample in DogStateReceiver immediately.
        packet, address = self._socket.recvfrom(65535)
        # PACKET_HOST (0) is an incoming unicast copy for this machine. Ignore
        # outgoing, broadcast, multicast and packets destined for another host.
        if address[2] != 0 or packet[16:20] not in self._local_addresses:
            return IGNORED_PACKET
        decoded = decode_udp_packet(packet, self._host, self._port)
        if decoded is None:
            return IGNORED_PACKET
        return decoded[0][:size], decoded[1]

    def close(self):
        self._socket.close()
