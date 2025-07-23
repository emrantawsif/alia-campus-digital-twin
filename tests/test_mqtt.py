"""MQTT bridge against a minimal in-process fake broker (CONNECT/CONNACK, SUBSCRIBE, PUBLISH both ways)."""

import json
import os
import socket
import sys
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))

from aliatwin import mqtt  # noqa: E402


class FakeBroker(threading.Thread):
    """Accepts one client, answers CONNECT and SUBSCRIBE, records PUBLISH packets, can push messages.
    ``after_suback``: bytes sent in the same TCP write as the SUBACK (a broker's retained messages)."""

    def __init__(self, after_suback=b''):
        super().__init__(daemon=True)
        self.after_suback = after_suback
        self.srv = socket.socket()
        self.srv.bind(('127.0.0.1', 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.client_id = None
        self.subscribed = []
        self.published = []
        self.retained = []
        self.conn = None
        self.ready = threading.Event()

    def run(self):
        self.conn, _ = self.srv.accept()
        f = self.conn.makefile('rb')
        while True:
            try:
                kind, flags, body = mqtt.read_packet(f)
            except (EOFError, OSError):
                return
            if kind == mqtt.CONNECT:
                assert body[:6] == b'\x00\x04MQTT' and body[6] == 4
                n = int.from_bytes(body[10:12], 'big')
                self.client_id = body[12:12 + n].decode()
                self.conn.sendall(mqtt.packet(mqtt.CONNACK, 0, b'\x00\x00'))
            elif kind == mqtt.SUBSCRIBE:
                assert flags == 0x02
                rest = body[2:]
                while rest:
                    n = int.from_bytes(rest[:2], 'big')
                    self.subscribed.append(rest[2:2 + n].decode())
                    rest = rest[3 + n:]
                self.conn.sendall(mqtt.packet(mqtt.SUBACK, 0, body[:2] + b'\x00') + self.after_suback)
                self.ready.set()
            elif kind == mqtt.PUBLISH:
                topic, payload = mqtt.parse_publish(flags, body)
                self.published.append((topic, payload.decode()))
                if flags & 0x01:
                    self.retained.append(topic)
            elif kind == mqtt.PINGREQ:
                self.conn.sendall(mqtt.packet(mqtt.PINGRESP))
            elif kind == mqtt.DISCONNECT:
                return


def wait_for(cond, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.02)
    return False


class MqttBridgeTest(unittest.TestCase):
    def test_remaining_length_encoding(self):
        self.assertEqual(mqtt._varlen(0), b'\x00')
        self.assertEqual(mqtt._varlen(127), b'\x7f')
        self.assertEqual(mqtt._varlen(128), b'\x80\x01')
        self.assertEqual(mqtt._varlen(16383), b'\xff\x7f')
        self.assertEqual(mqtt._varlen(2097151), b'\xff\xff\x7f')

    def test_publish_and_receive(self):
        broker = FakeBroker()
        broker.start()
        bridge = mqtt.MqttBridge('127.0.0.1', broker.port, client_id='alia-test', subscribe=['alia/campus/cmd'])
        try:
            self.assertTrue(broker.ready.wait(5), 'no SUBSCRIBE')
            self.assertEqual(broker.client_id, 'alia-test')
            self.assertEqual(broker.subscribed, ['alia/campus/cmd'])
            big = {'rooms': {'W1-0-%02d' % i: [21.5, 800, 45] for i in range(400)}}   # > 16 kB: 3-byte length
            bridge.publish('alia/campus/state', {'clock': '12:00', 'kueche': 'Küche'}, retain=True)
            bridge.publish('alia/campus/rooms', big)
            self.assertTrue(wait_for(lambda: len(broker.published) == 2), broker.published)
            topic, payload = broker.published[0]
            self.assertEqual(topic, 'alia/campus/state')
            self.assertEqual(json.loads(payload)['kueche'], 'Küche')
            self.assertEqual(broker.retained, ['alia/campus/state'])
            self.assertEqual(json.loads(broker.published[1][1]), big)
            # broker -> twin
            broker.conn.sendall(mqtt.publish_packet('alia/campus/cmd', '{"cmd": "door", "id": "W1-0", "mode": "open"}'))
            got = []
            self.assertTrue(wait_for(lambda: got.extend(bridge.incoming()) or got))
            self.assertEqual(got[0][0], 'alia/campus/cmd')
            self.assertEqual(json.loads(got[0][1])['mode'], 'open')
        finally:
            bridge.stop()
            bridge.thread.join(3)
            if broker.conn:
                broker.conn.close()
            broker.srv.close()

    def test_no_broker_configured(self):
        os.environ.pop('ALIA_MQTT_TEST_UNSET', None)
        self.assertIsNone(mqtt.MqttBridge.from_env('ALIA_MQTT_TEST_UNSET'))

    def test_take_packet_keeps_a_partial_tail(self):
        a = mqtt.publish_packet('t/a', 'x' * 300)          # 2-byte remaining length
        b = mqtt.publish_packet('t/b', 'y')
        buf = bytearray(a + b[:3])
        self.assertEqual(mqtt.parse_publish(*mqtt.take_packet(buf)[1:]), ('t/a', b'x' * 300))
        self.assertIsNone(mqtt.take_packet(buf))             # b is incomplete: it stays in the buffer
        buf += b[3:]
        self.assertEqual(mqtt.parse_publish(*mqtt.take_packet(buf)[1:]), ('t/b', b'y'))
        self.assertEqual(buf, bytearray())
        with self.assertRaises(ValueError):
            mqtt.take_packet(bytearray(b'\x30\xff\xff\xff\xff\x01'))

    def test_packets_that_arrive_together_are_all_delivered(self):
        # A broker sends the retained messages right behind the SUBACK, and a script's commands can share a TCP
        # segment. Each must come out at once, not when the next bytes happen to arrive (the twin itself keeps
        # the link busy, so no PINGRESP would ever release them).
        retained = (mqtt.publish_packet('alia/campus/door/W1-0/set', 'open', retain=True) +
                    mqtt.publish_packet('alia/campus/door/W2-0/set', 'close', retain=True))
        broker = FakeBroker(after_suback=retained)
        broker.start()
        bridge = mqtt.MqttBridge('127.0.0.1', broker.port, client_id='alia-burst',
                                 subscribe=['alia/campus/cmd', 'alia/campus/door/+/set'])
        got = []

        def have(n):
            return wait_for(lambda: got.extend(bridge.incoming()) or len(got) >= n, 2.0)
        try:
            self.assertTrue(broker.ready.wait(5), 'no SUBSCRIBE')
            self.assertTrue(have(2), got)
            self.assertEqual(got[:2], [('alia/campus/door/W1-0/set', 'open'), ('alia/campus/door/W2-0/set', 'close')])
            self.assertEqual(bridge.sessions, 1)
            # two commands in one write, the first one larger than a read-ahead buffer
            big = json.dumps({'cmd': 'screenshot', 'name': 'x' * 20000})
            broker.conn.sendall(mqtt.publish_packet('alia/campus/cmd', big) +
                                mqtt.publish_packet('alia/campus/cmd', '{"cmd": "tour"}'))
            self.assertTrue(have(4), [g[1][:40] for g in got])
            self.assertEqual(json.loads(got[2][1])['name'], 'x' * 20000)
            self.assertEqual(json.loads(got[3][1]), {'cmd': 'tour'})
            # a packet split over two writes comes out once it is complete
            p = mqtt.publish_packet('alia/campus/cmd', '{"cmd": "all_clear"}')
            broker.conn.sendall(p[:5])
            time.sleep(0.2)
            self.assertEqual(list(bridge.incoming()), [])
            broker.conn.sendall(p[5:])
            self.assertTrue(have(5), got)
            self.assertEqual(json.loads(got[4][1]), {'cmd': 'all_clear'})
        finally:
            bridge.stop()
            bridge.thread.join(3)
            if broker.conn:
                broker.conn.close()
            broker.srv.close()


if __name__ == '__main__':
    unittest.main()
