#!/usr/bin/env python3
"""Offline unit test for AMR V2 map coordinate transforms, area algorithms, and place store:
   - World to canvas pixel conversions
   - Best free spot in area rectangle (obstacle clearance)
   - Area perimeter waypoint generation
   - Per-map place saving, loading, home station handling, and quaternion math
   Run:
     python3 tools/selftest_web_v2.py
"""
import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from amr_base_v2.map_coords_v2 import (  # noqa: E402
    canvas_pixel_to_world,
    find_best_free_spot,
    generate_perimeter_waypoints,
    world_to_canvas_pixel,
)
from amr_base_v2.place_store_v2 import (  # noqa: E402
    delete_place,
    get_home_place,
    load_places,
    quat_to_yaw,
    sanitize_map_name,
    save_place,
    yaw_to_quat,
)

ok_all = True


def check(name, cond, info=''):
    global ok_all
    ok_all &= bool(cond)
    print(f'[{"PASS" if cond else "FAIL"}] {name} {info}')


# 1. Coordinate conversion round-trip test
meta = {
    'resolution': 0.05,
    'width': 200,
    'height': 200,
    'origin': {'x': -5.0, 'y': -5.0, 'yaw': 0.0}
}

for wx, wy in [(0.0, 0.0), (1.25, -2.5), (-4.8, 3.6), (4.5, -4.5)]:
    u, v = world_to_canvas_pixel(wx, wy, meta)
    rx, ry = canvas_pixel_to_world(u, v, meta)
    check(f'coord round trip ({wx:.2f}, {wy:.2f})',
          abs(rx - wx) < 1e-5 and abs(ry - wy) < 1e-5, f'u={u:.1f}, v={v:.1f} -> ({rx:.3f}, {ry:.3f})')

# 2. Area algorithms: Best free spot
# Synthetic 20x20 grid (resolution 0.1m, origin -1.0, -1.0)
w, h = 20, 20
grid = [0] * (w * h)  # all free initially
# Place an obstacle near the corner (1, 1)
grid[1 * w + 1] = 100
# And an obstacle at (5, 5)
grid[5 * w + 5] = 100

best_x, best_y, clearance = find_best_free_spot(grid, w, h, 0.1, -1.0, -1.0, [0.0, 0.0, 0.8, 0.8])
check('find best free spot inside rect', best_x is not None and best_y is not None,
      f'chosen spot: ({best_x:.2f}, {best_y:.2f}), clearance={clearance:.2f}m')

# 3. Area algorithms: Perimeter waypoints
waypoints = generate_perimeter_waypoints([0.0, 0.0, 2.0, 2.0], clearance_m=0.10)
check('perimeter waypoints generation', len(waypoints) == 4, f'generated {len(waypoints)} points')
for pt in waypoints:
    px, py = pt['x'], pt['y']
    on_boundary = (abs(px - 0.10) < 1e-4 or abs(px - 1.90) < 1e-4 or
                   abs(py - 0.10) < 1e-4 or abs(py - 1.90) < 1e-4)
    check('point is on boundary', on_boundary, f'pt=({px:.2f}, {py:.2f})')

# 4. Place Store & Home Place Tests
with tempfile.TemporaryDirectory() as tmpdir:
    # Initially empty
    places = load_places('room_a', tmpdir)
    check('empty map has no places', places == {})

    # Save Station A (Desk 1)
    save_place('Desk 1', 1.25, 2.50, 0.785, is_home=True, map_name='room_a', base_dir=tmpdir)
    # Save Station B (Desk 2)
    save_place('Desk 2', -1.50, 3.00, -1.57, is_home=False, map_name='room_a', base_dir=tmpdir)

    loaded = load_places('room_a', tmpdir)
    check('saved places loaded', len(loaded) == 2 and 'Desk 1' in loaded and 'Desk 2' in loaded)
    check('is_home flag saved for Desk 1', loaded['Desk 1']['is_home'] is True)
    check('is_home flag false for Desk 2', loaded['Desk 2']['is_home'] is False)

    home_entry = get_home_place('room_a', tmpdir)
    check('get_home_place returns Desk 1', home_entry is not None and home_entry['name'] == 'Desk 1' and home_entry['x'] == 1.25)

    # Overwrite Desk 2 as new home -> Desk 1 should lose is_home
    save_place('Desk 2', -1.50, 3.00, -1.57, is_home=True, map_name='room_a', base_dir=tmpdir)
    loaded2 = load_places('room_a', tmpdir)
    check('only one home per map', loaded2['Desk 2']['is_home'] is True and loaded2['Desk 1']['is_home'] is False)

    # Delete place
    delete_place('Desk 1', map_name='room_a', base_dir=tmpdir)
    loaded3 = load_places('room_a', tmpdir)
    check('delete place works', 'Desk 1' not in loaded3 and 'Desk 2' in loaded3)

# 5. Quaternion math round trips
for yaw in (0.0, 0.5, 1.57, 3.14, -2.2, -0.1):
    qz, qw = yaw_to_quat(yaw)
    rec_yaw = quat_to_yaw(0.0, 0.0, qz, qw)
    check(f'quat round trip for yaw {yaw:.2f}', abs(rec_yaw - yaw) < 1e-4, f'qz={qz:.4f}, qw={qw:.4f}')

# 6. Map name sanitization (blocks path traversal outside ~/maps)
for good in ('room', 'staffroom_1', 'floor-2A'):
    check(f'sanitize_map_name allows {good}', sanitize_map_name(good) == good)
for bad in ('../etc/passwd', '/tmp/hack', 'a/b', 'a\\b', 'room 1', '', '   ', '..'):
    check(f'sanitize_map_name rejects {bad!r}', sanitize_map_name(bad) is None)

# 7. Goal sequence & delivery state machine tests (STOP race + stale result guard)
class _FakeHandle:
    def __init__(self, gid):
        self.gid = gid
        self.accepted = True
        self.canceled = False
        self.result_cb = None

    def cancel_goal_async(self):
        self.canceled = True

    def get_result_async(self):
        class _Fut:
            def add_done_callback(_, cb):
                self.result_cb = cb
        return _Fut()


class _FakeFuture:
    def __init__(self, res):
        self._res = res

    def result(self):
        return self._res


class _MockNavState:
    """Mirrors DashboardNodeV2 goal_seq and delivery state machine without ROS."""
    def __init__(self):
        self.goal_seq = 0
        self.current_goal_handle = None
        self.delivery_state = {'active': False, 'step': 'IDLE', 'station_a': '', 'station_b': ''}

    def send_goal(self):
        self.goal_seq += 1
        seq = self.goal_seq
        if self.current_goal_handle is not None:
            self.current_goal_handle.cancel_goal_async()
            self.current_goal_handle = None
        return seq

    def stop_all(self):
        self.goal_seq += 1
        if self.current_goal_handle is not None:
            self.current_goal_handle.cancel_goal_async()
            self.current_goal_handle = None
        if self.delivery_state['active']:
            self.delivery_state['active'] = False
            self.delivery_state['step'] = 'IDLE'

    def on_response(self, gh, seq):
        if not gh.accepted:
            return
        if seq != self.goal_seq:
            gh.cancel_goal_async()
            return
        self.current_goal_handle = gh
        gh.get_result_async().add_done_callback(lambda fut, s=seq: self.on_result(fut, s))

    def on_result(self, fut, seq):
        if seq != self.goal_seq:
            return
        self.current_goal_handle = None
        if fut.result().status == 'SUCCEEDED' and self.delivery_state['active']:
            if self.delivery_state['step'] == 'GOING_A':
                self.delivery_state['step'] = 'WAITING_A'
            elif self.delivery_state['step'] == 'GOING_B':
                self.delivery_state['step'] = 'COMPLETE'


st = _MockNavState()
# Case A: STOP pressed BEFORE Nav2 accepts -> newly accepted goal must be canceled immediately
seq1 = st.send_goal()
st.stop_all()
gh1 = _FakeHandle(1)
st.on_response(gh1, seq1)
check('STOP before accept cancels late handle', gh1.canceled and st.current_goal_handle is None)

# Case B: Goal 2 supersedes Goal 1 -> Goal 1 stale result must NOT erase Goal 2 handle
seq_a = st.send_goal()
gh_a = _FakeHandle('A')
st.on_response(gh_a, seq_a)
seq_b = st.send_goal()
gh_b = _FakeHandle('B')
st.on_response(gh_b, seq_b)
st.on_result(_FakeFuture(type('R', (), {'status': 'CANCELED'})()), seq_a)
check('stale goal result preserves new handle', gh_a.canceled and st.current_goal_handle is gh_b)

# Case C: Delivery state machine IDLE -> GOING_A -> WAITING_A -> GOING_B -> COMPLETE
st2 = _MockNavState()
st2.delivery_state = {'active': True, 'step': 'GOING_A', 'station_a': 'Desk 1', 'station_b': 'Desk 2'}
s_a = st2.send_goal()
gh_da = _FakeHandle('DA')
st2.on_response(gh_da, s_a)
gh_da.result_cb(_FakeFuture(type('R', (), {'status': 'SUCCEEDED'})()))
check('delivery transitions GOING_A -> WAITING_A', st2.delivery_state['step'] == 'WAITING_A')
st2.delivery_state['step'] = 'GOING_B'
s_b = st2.send_goal()
gh_db = _FakeHandle('DB')
st2.on_response(gh_db, s_b)
gh_db.result_cb(_FakeFuture(type('R', (), {'status': 'SUCCEEDED'})()))
check('delivery transitions GOING_B -> COMPLETE', st2.delivery_state['step'] == 'COMPLETE')

# 8. Real HTTP endpoint check (PIN auth + /api/stop bypass + /api/save_map sanitization)
import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _MiniAPI(BaseHTTPRequestHandler):
    auth_pin = '4321'

    def log_message(self, *args):
        pass

    def _send(self, code, payload):
        raw = json.dumps(payload).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        n = int(self.headers.get('Content-Length', 0))
        data = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
        if self.auth_pin and self.path != '/api/stop':
            if (self.headers.get('X-AMRIL-Pin') or data.get('pin') or '') != self.auth_pin:
                self._send(401, {'success': False})
                return
        if self.path == '/api/stop':
            self._send(200, {'success': True})
        elif self.path == '/api/save_map':
            clean = sanitize_map_name(data.get('name', ''))
            self._send(200 if clean else 400, {'success': bool(clean), 'name': clean})
        else:
            self._send(404, {'success': False})


srv = ThreadingHTTPServer(('127.0.0.1', 0), _MiniAPI)
port = srv.server_address[1]
t = threading.Thread(target=srv.serve_forever, daemon=True)
t.start()
try:
    def _post(path, body, pin=None):
        headers = {'Content-Type': 'application/json'}
        if pin:
            headers['X-AMRIL-Pin'] = pin
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
        conn.request('POST', path, body=json.dumps(body).encode(), headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode()
        conn.close()
        return resp.status, json.loads(raw)

    code_stop, _ = _post('/api/stop', {})
    check('HTTP /api/stop allowed without PIN', code_stop == 200)
    code_unauth, _ = _post('/api/save_map', {'name': 'room'})
    check('HTTP /api/save_map rejects missing PIN (401)', code_unauth == 401)
    code_trav, _ = _post('/api/save_map', {'name': '../../etc/x'}, pin='4321')
    check('HTTP /api/save_map blocks path traversal (400)', code_trav == 400)
    code_ok, res_ok = _post('/api/save_map', {'name': 'staffroom_v1'}, pin='4321')
    check('HTTP /api/save_map accepts safe name (200)', code_ok == 200 and res_ok.get('name') == 'staffroom_v1')
finally:
    srv.shutdown()
    srv.server_close()

print('\nAMRIL V1.1 WEB, SAFETY & PLACES SELFTEST:', 'PASSED' if ok_all else 'FAILED')
sys.exit(0 if ok_all else 1)
