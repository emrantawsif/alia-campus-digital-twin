"""Minimal MQTT 3.1.1 bridge (standard library only): the twin on an industrial message bus.

The original *alia delivery* project opened its smart door over MQTT. The twin keeps that link and
widens it: when ``ALIA_MQTT=host[:port]`` is set, twin_core publishes the campus state, rooms,
robots, doors and events, and takes commands back (see ``docs/API.md``, section MQTT).

Only what the twin needs is implemented: CONNECT, PUBLISH and SUBSCRIBE at QoS 0, PINGREQ and
DISCONNECT. The socket lives in a background thread: ``publish`` only queues (and drops the oldest
message when the broker is slow), so the simulation step never waits for the network. The thread
reconnects with a back-off when the broker goes away.
"""

import collections
import json
import os
import queue
import select
import socket
import struct
import threading
import time

CONNECT, CONNACK, PUBLISH, SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 1, 2, 3, 8, 9, 12, 13, 14


def _varlen(n):
    out = bytearray()
    while True:
        b = n % 128
        n //= 128
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _str(s):
    b = s.encode('utf-8')
    return struct.pack('!H', len(b)) + b


def packet(kind, flags=0, body=b''):
    return bytes([(kind << 4) | flags]) + _varlen(len(body)) + body


def connect_packet(client_id, keepalive=30):
    return packet(CONNECT, 0, _str('MQTT') + bytes([4, 0x02]) + struct.pack('!H', keepalive) + _str(client_id))


def publish_packet(topic, payload, retain=False):
    if isinstance(payload, str):
        payload = payload.encode('utf-8')
    return packet(PUBLISH, 0x01 if retain else 0, _str(topic) + payload)


def subscribe_packet(packet_id, topics):
    return packet(SUBSCRIBE, 0x02, struct.pack('!H', packet_id) + b''.join(_str(t) + b'\x00' for t in topics))


def read_packet(sock_file):
    """(type, flags, body) of the next packet; raises EOFError when the connection closed."""
    head = sock_file.read(1)
    if not head:
        raise EOFError('broker closed the connection')
    n, mult = 0, 1
    while True:
        b = sock_file.read(1)
        if not b:
            raise EOFError('broker closed the connection')
        n += (b[0] & 0x7F) * mult
        if not b[0] & 0x80:
            break
        mult *= 128
    body = sock_file.read(n) if n else b''
    if len(body) < n:
        raise EOFError('short packet')
    return head[0] >> 4, head[0] & 0x0F, body


def take_packet(buf):
    """Cut the first complete packet off the bytearray ``buf``: (type, flags, body), or None while it is incomplete."""
    n, mult, i = 0, 1, 1
    while True:
        if i >= len(buf):
            return None
        b = buf[i]
        n += (b & 0x7F) * mult
        i += 1
        if not b & 0x80:
            break
        mult *= 128
        if i > 4:
            raise ValueError('malformed packet length')
    if len(buf) < i + n:
        return None
    head, body = buf[0], bytes(buf[i:i + n])
    del buf[:i + n]
    return head >> 4, head & 0x0F, body


def parse_publish(flags, body):
    tlen = struct.unpack('!H', body[:2])[0]
    topic = body[2:2 + tlen].decode('utf-8', 'replace')
    rest = body[2 + tlen:]
    if (flags >> 1) & 0x03:          # QoS 1/2 carry a packet id
        rest = rest[2:]
    return topic, rest


class MqttBridge:
    """Background MQTT client: ``publish(topic, obj)`` from the simulation, ``incoming()`` to drain
    the messages received on the subscribed topics."""

    def __init__(self, host, port=1883, client_id='alia-twin', subscribe=(), keepalive=30, max_queue=2000):
        self.host, self.port, self.client_id = host, int(port), client_id
        self.topics = list(subscribe)
        self.keepalive = keepalive
        self.out = collections.deque(maxlen=max_queue)
        self.inq = queue.Queue()
        self.connected = False
        self.sessions = 0             # +1 per accepted connection: the broker may have lost retained messages
        self.sent = 0
        self.error = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.thread = threading.Thread(target=self._run, name='mqtt', daemon=True)
        self.thread.start()

    @classmethod
    def from_env(cls, var='ALIA_MQTT', **kw):
        spec = os.environ.get(var, '').strip()
        if not spec:
            return None
        host, _, port = spec.partition(':')
        return cls(host or '127.0.0.1', int(port or 1883), **kw)

    # ---------------------------------------------------------------- simulation side
    def publish(self, topic, payload, retain=False):
        if not isinstance(payload, (str, bytes)):
            payload = json.dumps(payload, separators=(',', ':'), default=str)
        self.out.append(publish_packet(topic, payload, retain))
        self._wake.set()

    def incoming(self):
        while True:
            try:
                yield self.inq.get_nowait()
            except queue.Empty:
                return

    def stop(self):
        self._stop.set()
        self._wake.set()

    # ---------------------------------------------------------------- network thread
    def _run(self):
        backoff = 1.0
        while not self._stop.is_set():
            try:
                self._session()
                backoff = 1.0
            except (OSError, EOFError, ValueError) as e:
                self.error = str(e)
            self.connected = False
            if self._stop.wait(backoff):
                break
            backoff = min(30.0, backoff * 2)

    @staticmethod
    def _recv(sock, buf):
        data = sock.recv(65536)
        if not data:
            raise EOFError('broker closed the connection')
        buf += data

    def _dispatch(self, buf):
        """Hand on every complete packet in ``buf`` (a partial one stays for the next read)."""
        while True:
            p = take_packet(buf)
            if p is None:
                return
            kind, flags, body = p
            if kind == PUBLISH:
                topic, payload = parse_publish(flags, body)
                self.inq.put((topic, payload.decode('utf-8', 'replace')))

    def _session(self):
        sock = socket.create_connection((self.host, self.port), timeout=5)
        try:
            sock.settimeout(5)
            # One explicit receive buffer, parsed down to the last complete packet after every read: select()
            # only sees the socket, so packets left in a read-ahead buffer (a retained message that came with
            # the SUBACK, two commands in one segment) would wait there until the next bytes arrive.
            buf = bytearray()
            sock.sendall(connect_packet(self.client_id, self.keepalive))
            p = take_packet(buf)
            while p is None:
                self._recv(sock, buf)          # the 5 s socket timeout ends a silent broker
                p = take_packet(buf)
            kind, _, body = p
            if kind != CONNACK or len(body) < 2 or body[1] != 0:
                raise ValueError('connection refused by the broker (%r)' % body)
            if self.topics:
                sock.sendall(subscribe_packet(1, self.topics))
            self.connected = True
            self.sessions += 1
            self.error = None
            self._dispatch(buf)
            last_tx = time.monotonic()
            while not self._stop.is_set():
                while self.out:
                    sock.sendall(self.out.popleft())
                    self.sent += 1
                    last_tx = time.monotonic()
                if time.monotonic() - last_tx > self.keepalive / 2:
                    sock.sendall(packet(PINGREQ))
                    last_tx = time.monotonic()
                readable, _, _ = select.select([sock], [], [], 0.05)
                if readable:
                    self._recv(sock, buf)
                    self._dispatch(buf)
                self._wake.wait(0.05)
                self._wake.clear()
            sock.sendall(packet(DISCONNECT))
        finally:
            sock.close()
