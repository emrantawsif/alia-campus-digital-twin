"""HTTP server of the twin: dashboard files, JSON API and a Server-Sent Events stream.

Runs in daemon threads next to the simulation loop. The loop publishes snapshots with
``api.publish(state)`` and reads commands with ``api.commands()``; it never blocks on the network.

    api = WebAPI(static_dir, campus_json=campus_dict)
    api.start()                     # binds 127.0.0.1:8765 (or the next free port)
    ...
    api.publish(state_dict)          # every few hundred ms of wall-clock time
    for cmd in api.commands(): ...   # every step
    api.stop()

The dashboard is served by this server, so the API answers its own origin only: no CORS headers, a
foreign ``Origin`` or an unknown ``Host`` (DNS rebinding) gets 403, and ``POST /api/command`` needs
``Content-Type: application/json`` (415 otherwise), so another web page cannot drive the twin.
A command is checked (``validate_command``) before it is queued: 400 with the reason when it is not.
"""

import datetime as dt
import json
import math
import mimetypes
import os
import queue
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .weather import CONDITIONS, MODES

mimetypes.add_type('application/javascript', '.js')
mimetypes.add_type('text/css', '.css')
mimetypes.add_type('image/svg+xml', '.svg')

# the commands of docs/API.md (POST /api/command, MQTT <root>/cmd)
COMMANDS = ('time_scale', 'jump_time', 'live', 'weather', 'scenario', 'all_clear', 'acknowledge', 'approve', 'deny',
            'request', 'camera', 'tour', 'cutaway', 'screenshot', 'record', 'door')
SCENARIOS = ('fire_drill', 'fall', 'lunch_rush', 'parcel_van', 'power_outage', 'heatwave', 'visitors', 'night_round')
CAMERA_PRESETS = ('aerial', 'top', 'marktplatz', 'elevator', 'wing', 'entrance', 'pasture', 'park', 'night_aerial',
                  'follow', 'custom')
DOOR_MODES = ('open', 'close', 'auto', 'opened', 'closed', 'shut')
MAX_SCALE = 3600.0     # campus seconds per simulated second (an unbounded scale overflows the clock)


def _num(v, lo, hi):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and lo <= v <= hi


def _flag(v):
    return isinstance(v, bool) or (isinstance(v, (int, float)) and v in (0, 1))


def _xyz(v):
    return isinstance(v, (list, tuple)) and len(v) == 3 and all(_num(a, -1e5, 1e5) for a in v)


def validate_command(c, rooms=None, doors=None):
    """What is wrong with the command ``c``, or None when it is well formed: its name, required fields and their
    types and ranges, checked before anything changes state (not the outcome). ``rooms`` / ``doors``: known ids
    (None: not checked). The HTTP handler answers 400 with the reason; twin_core logs it for MQTT commands."""
    if not isinstance(c, dict):
        return 'expected a JSON object {"cmd": ...}'
    k = c.get('cmd')
    if not isinstance(k, str) or k not in COMMANDS:
        return 'unknown command %r (commands: %s)' % (k, ', '.join(COMMANDS))

    def given(field):              # a field sent as null is checked (and refused) like any other value
        return field in c

    def bad(field, what):
        return '%s: %s must be %s' % (k, field, what)

    if k == 'time_scale':
        if given('value') and not _num(c['value'], 0, MAX_SCALE):
            return bad('value', 'a number from 0 to %g' % MAX_SCALE)
    elif k == 'jump_time':
        if not given('hour') and not given('date'):
            return 'jump_time: give hour (0..24) and/or date (YYYY-MM-DD)'
        if given('hour') and not _num(c['hour'], 0, 24):
            return bad('hour', 'a number from 0 to 24')
        if given('date'):
            try:
                dt.date.fromisoformat(c['date'])
            except (TypeError, ValueError):
                return bad('date', 'a date YYYY-MM-DD')
    elif k in ('live', 'tour'):
        if given('on') and not _flag(c['on']):
            return bad('on', 'true or false')
    elif k == 'weather':
        if given('mode') and c['mode'] not in MODES:
            return bad('mode', 'one of ' + ', '.join(MODES))
        if c.get('condition') is not None and c['condition'] not in CONDITIONS:
            return bad('condition', 'one of ' + ', '.join(CONDITIONS))
    elif k == 'scenario':
        if c.get('name') not in SCENARIOS:
            return bad('name', 'one of ' + ', '.join(SCENARIOS))
    elif k in ('approve', 'deny'):
        v = c.get('task')
        if not ((isinstance(v, (int, float)) and not isinstance(v, bool) and _num(v, 0, 1e12) and float(v).is_integer())
                or (isinstance(v, str) and v.strip().isdigit())):
            return bad('task', 'a task id (an integer)')
    elif k == 'request':
        if not isinstance(c.get('room'), str) or (rooms is not None and c['room'] not in rooms):
            return bad('room', 'the id of a room')
        if given('kind') and not isinstance(c['kind'], str):
            return bad('kind', 'a string (water, meal, linen, ...)')
    elif k == 'camera':
        p = c['preset'] if given('preset') else 'aerial'
        if p not in CAMERA_PRESETS:
            return bad('preset', 'one of ' + ', '.join(CAMERA_PRESETS))
        if p == 'follow' and not (isinstance(c.get('target'), str) and c['target']):
            return bad('target', 'a robot name')
        if p == 'custom' and not (_xyz(c.get('eye')) and _xyz(c.get('look'))):
            return 'camera: custom needs eye and look as [x, y, z]'
        if given('duration') and not _num(c['duration'], 0, 600):
            return bad('duration', 'seconds (0..600)')
    elif k == 'cutaway':
        if given('floor') and not (_num(c['floor'], 0, 3) and float(c['floor']).is_integer()):
            return bad('floor', '0, 1, 2 or 3')
    elif k in ('screenshot', 'record'):
        if given('name') and not isinstance(c['name'], (str, int, float)):
            return bad('name', 'a string')
        if k == 'record':
            if given('on') and not _flag(c['on']):
                return bad('on', 'true or false')
            for f in ('width', 'height'):
                if given(f) and not _num(c[f], 16, 7680):
                    return bad(f, 'pixels (16..7680)')
    elif k == 'door':
        did = c.get('id')
        if not isinstance(did, str) or (doors is not None and did not in doors and did.replace('_', '-') not in doors):
            return bad('id', 'a smart door id (e.g. W1-0, MAIN)')
        if given('mode') and not (isinstance(c['mode'], str) and c['mode'].lower() in DOOR_MODES):
            return bad('mode', 'open, close or auto')
    return None


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False       # never join the endless SSE threads on shutdown (the controller must exit)
    allow_reuse_address = False  # on Windows SO_REUSEADDR lets two servers share a port: avoid it

    def server_bind(self):
        if os.name == 'nt' and hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # skip HTTPServer.server_bind's reverse DNS lookup (socket.getfqdn), it can take seconds
        import socketserver
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port

    def handle_error(self, request, client_address):
        # browsers drop connections all the time (tab closed, SSE reconnect): not worth a traceback
        import sys as _sys
        exc = _sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


class WebAPI:
    def __init__(self, static_dir, campus=None, host='127.0.0.1', port=8765, max_tries=12):
        self.static_dir = os.path.abspath(static_dir)
        self.campus = campus or {}
        self.host = host
        self.port = port
        self.max_tries = max_tries
        self._state_json = b'{}'
        self._state_version = 0
        self._history_json = b'{}'
        self._cond = threading.Condition()
        self._cmds = queue.Queue()
        self._httpd = None
        self._thread = None
        self._campus_json = json.dumps(self.campus, separators=(',', ':')).encode('utf-8')
        self.room_ids = {r.get('id') for r in self.campus.get('rooms', [])} or None
        self.door_ids = {d.get('id') for d in self.campus.get('smart_doors', [])} or None
        self.url = None
        self.clients = 0

    def validate(self, cmd):
        """None, or why ``cmd`` is refused (400)."""
        return validate_command(cmd, self.room_ids, self.door_ids)

    def local_hosts(self):
        """The Host values (and, with http://, the Origin values) of this server's own pages."""
        names = {'127.0.0.1', 'localhost', '[::1]', str(self.host).lower()}
        out = {'%s:%d' % (n, self.port) for n in names}
        if self.port == 80:
            out |= names
        return out

    # ------------------------------------------------------------------ lifecycle
    def start(self):
        api = self
        for k in range(self.max_tries):
            port = self.port + k
            try:
                httpd = _Server((self.host, port), _make_handler(api))
                break
            except OSError:
                continue
        else:
            raise OSError('no free port in %d..%d' % (self.port, self.port + self.max_tries - 1))
        self._httpd = httpd
        self.port = httpd.server_address[1]
        self.url = 'http://%s:%d/' % (self.host, self.port)
        self._thread = threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.25), daemon=True)
        self._thread.start()
        return self.url

    def stop(self):
        if self._httpd:
            with self._cond:
                self._state_version = -1
                self._cond.notify_all()
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None

    # ------------------------------------------------------------------ simulation side
    def publish(self, state):
        data = json.dumps(state, separators=(',', ':'), default=_json_default).encode('utf-8')
        with self._cond:
            self._state_json = data
            self._state_version += 1
            self._cond.notify_all()

    def publish_history(self, history):
        self._history_json = json.dumps(history, separators=(',', ':')).encode('utf-8')

    def commands(self):
        out = []
        while True:
            try:
                out.append(self._cmds.get_nowait())
            except queue.Empty:
                return out

    # ------------------------------------------------------------------ handler side
    def _wait_state(self, last_version, timeout):
        with self._cond:
            if self._state_version == last_version:
                self._cond.wait(timeout)
            return self._state_version, self._state_json


def _json_default(o):
    if hasattr(o, 'isoformat'):
        return o.isoformat()
    if isinstance(o, set):
        return sorted(o)
    return str(o)


def _make_handler(api):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'ALIA-Twin/1.0'
        protocol_version = 'HTTP/1.1'

        def log_message(self, fmt, *args):  # keep the Webots console clean
            pass

        def _send(self, code, body, ctype='application/json', extra=None):
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _fail(self, code, msg):
            return self._send(code, json.dumps({'ok': False, 'msg': msg}).encode('utf-8'))

        def _foreign(self):
            """Why a browser request comes from somewhere else (another site, a DNS-rebinding name), or None.
            Clients without these headers (scripts, curl) are not browsers and pass."""
            hosts = api.local_hosts()
            host = (self.headers.get('Host') or '').strip().lower()
            if host and host not in hosts:
                return 'unknown host %s' % host
            origin = self.headers.get('Origin')
            if origin is not None and origin.strip().lower() not in {'http://' + h for h in hosts}:
                return 'cross-origin request from %s refused' % origin
            return None

        def _drain(self, n):
            # read a body that is not used: answering without reading it makes Windows reset the socket
            while n > 0:
                chunk = self.rfile.read(min(n, 65536))
                if not chunk:
                    break
                n -= len(chunk)

        def do_OPTIONS(self):
            # no CORS: a preflight from another origin is refused, the dashboard never needs one
            self.send_response(403 if self._foreign() else 204)
            self.send_header('Allow', 'GET, POST, OPTIONS')
            self.send_header('Content-Length', '0')
            self.end_headers()

        def do_GET(self):
            why = self._foreign()
            if why:
                return self._fail(403, why)
            u = urlparse(self.path)
            path = u.path
            if path == '/api/state':
                return self._send(200, api._state_json)
            if path == '/api/campus':
                return self._send(200, api._campus_json)
            if path == '/api/history':
                return self._send(200, api._history_json)
            if path == '/api/stream':
                return self._stream(parse_qs(u.query))
            if path == '/':
                path = '/index.html'
            full = os.path.abspath(os.path.join(api.static_dir, path.lstrip('/').replace('/', os.sep)))
            if not full.startswith(api.static_dir) or not os.path.isfile(full):
                return self._send(404, b'{"error":"not found"}')
            with open(full, 'rb') as fh:
                body = fh.read()
            ctype = mimetypes.guess_type(full)[0] or 'application/octet-stream'
            return self._send(200, body, ctype)

        def do_POST(self):
            try:
                n = max(0, int(self.headers.get('Content-Length') or 0))
            except ValueError:
                self.close_connection = True
                return self._fail(400, 'bad Content-Length')
            if urlparse(self.path).path != '/api/command':
                self._drain(n)
                return self._send(404, b'{"error":"not found"}')
            why = self._foreign()
            if why:
                self._drain(n)
                return self._fail(403, why)
            # a cross-site form or a 'simple' fetch cannot send application/json without a (refused) preflight
            if (self.headers.get('Content-Type') or '').split(';')[0].strip().lower() != 'application/json':
                self._drain(n)
                return self._fail(415, 'Content-Type must be application/json')
            if n > 65536:
                self._drain(n)
                return self._fail(413, 'command too large')
            try:
                cmd = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
            except ValueError as e:
                return self._fail(400, 'not JSON (%s)' % e)
            err = api.validate(cmd)
            if err:
                return self._fail(400, err)
            # accepted: the simulation applies it at its next step, the outcome appears as a 'command' event
            api._cmds.put(cmd)
            return self._send(200, b'{"ok":true,"msg":"queued"}')

        def _stream(self, qs):
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'keep-alive')
            self.end_headers()
            min_gap = 0.3
            api.clients += 1
            version = 0
            last = 0.0
            try:
                self.wfile.write(b'retry: 1500\n\n')
                while True:
                    v, data = api._wait_state(version, 15.0)
                    if v == -1:
                        break
                    if v == version:
                        self.wfile.write(b': keep-alive\n\n')
                        self.wfile.flush()
                        continue
                    gap = time.time() - last
                    if gap < min_gap:
                        time.sleep(min_gap - gap)
                        v, data = api._state_version, api._state_json
                    version = v
                    last = time.time()
                    self.wfile.write(b'event: state\ndata: ' + data + b'\n\n')
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout, OSError):
                pass
            finally:
                api.clients -= 1

    return Handler


def campus_for_web(data):
    """The drawing subset of campus.json served at /api/campus."""
    keep_room = ('id', 'floor', 'zone', 'kind', 'name_en', 'name_de', 'poly', 'centroid', 'area', 'wing')
    out = dict(name=data['name'], geo=data['geo'], floors=data['floors'], hub=data['hub'],
               wings=[{k: w[k] for k in ('id', 'name_en', 'name_de', 'angle', 'use', 'number', 'footprints', 'width')}
                      for w in data['wings']],
               rooms=[{k: r.get(k) for k in keep_room} for r in data['rooms']],
               corridors=data.get('corridors', []),
               walls=[w for w in data['walls'] if w['kind'] in ('ext', 'int', 'glass', 'rail')],
               elevators=[{k: e[k] for k in ('id', 'x', 'y', 'angle')} for e in data['elevators']],
               docks=[{k: d[k] for k in ('id', 'x', 'y')} for d in data['docks']],
               smart_doors=[{k: d[k] for k in ('id', 'floor', 'x', 'y', 'angle', 'width')} for d in data['smart_doors']],
               outdoor=data.get('outdoor', {}),
               room_fields=['temp_c', 'rh', 'co2_ppm', 'occupancy', 'lux', 'window_open', 'blinds', 'light', 'heating_w',
                            'smoke'])
    return out
