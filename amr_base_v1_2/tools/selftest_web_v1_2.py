#!/usr/bin/env python3
"""Offline unit & live HTTP integration test for AMRIL V1.2 Web Dashboard:
   - Map coordinate transforms & area algorithms
   - Per-map place store, home station, quaternion math, path-traversal blocking
   - Hiccup #1: /map TRANSIENT_LOCAL+RELIABLE QoS, map_version, ?since= dedup, Cache-Control: no-store
   - Hiccup #2: Saved maps listing (GET /api/maps), disk preview (GET /api/maps/preview for P5/P2 PGM),
                and loading (POST /api/maps/load + map_server/load_map call)
   - Hiccup #4: Multi-layer E-STOP (/api/stop unauthenticated, /emergency_stop Bool(True) + Trigger,
                zero Twist pulsing, goal & delivery cancellation, release on drive/clear_fault)
   - V1.1/V1.2 security & frontend hygiene (AMRIL_PIN, path traversal 400, no innerHTML in app.js)
   Run:
     python3 tools/selftest_web_v1_2.py
"""
import http.client
import json
import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from amr_base_v1_2.map_coords_v1_2 import (  # noqa: E402
    canvas_pixel_to_world,
    find_best_free_spot,
    generate_perimeter_waypoints,
    world_to_canvas_pixel,
)
from amr_base_v1_2.place_store_v1_2 import (  # noqa: E402
    delete_place,
    get_home_place,
    list_saved_maps,
    load_places,
    load_saved_map_preview,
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
          abs(rx - wx) < 1e-5 and abs(ry - wy) < 1e-5)

# 2. Area algorithms
w, h = 20, 20
grid = [0] * (w * h)
grid[1 * w + 1] = 100
grid[5 * w + 5] = 100
best_x, best_y, clearance = find_best_free_spot(grid, w, h, 0.1, -1.0, -1.0, [0.0, 0.0, 0.8, 0.8])
check('find best free spot inside rect', best_x is not None and best_y is not None,
      f'spot=({best_x:.2f}, {best_y:.2f}), clearance={clearance:.2f}m')

waypoints = generate_perimeter_waypoints([0.0, 0.0, 2.0, 2.0], clearance_m=0.10)
check('perimeter waypoints generation', len(waypoints) == 4)

# 3. Place Store & Saved Maps Disk Discovery/Preview (Hiccup #2)
with tempfile.TemporaryDirectory() as tmpdir:
    check('empty map has no places', load_places('room_a', tmpdir) == {})
    save_place('Desk 1', 1.25, 2.50, 0.785, is_home=True, map_name='room_a', base_dir=tmpdir)
    save_place('Desk 2', -1.50, 3.00, -1.57, is_home=False, map_name='room_a', base_dir=tmpdir)
    loaded = load_places('room_a', tmpdir)
    check('saved places loaded', len(loaded) == 2 and loaded['Desk 1']['is_home'] and not loaded['Desk 2']['is_home'])
    home_entry = get_home_place('room_a', tmpdir)
    check('get_home_place returns Desk 1', home_entry is not None and home_entry['name'] == 'Desk 1')
    save_place('Desk 2', -1.50, 3.00, -1.57, is_home=True, map_name='room_a', base_dir=tmpdir)
    loaded2 = load_places('room_a', tmpdir)
    check('only one home per map', loaded2['Desk 2']['is_home'] and not loaded2['Desk 1']['is_home'])
    delete_place('Desk 1', map_name='room_a', base_dir=tmpdir)
    check('delete place works', 'Desk 1' not in load_places('room_a', tmpdir))

    # Create synthetic P5 binary PGM + YAML map (room_a)
    with open(os.path.join(tmpdir, 'room_a.pgm'), 'wb') as f:
        f.write(b'P5\n4 3\n255\n' + bytes([254, 254, 0, 205] * 3))
    with open(os.path.join(tmpdir, 'room_a.yaml'), 'w', encoding='utf-8') as f:
        f.write('image: room_a.pgm\nresolution: 0.05\norigin: [-2.0, -1.5, 0.0]\n')

    # Create synthetic P2 ASCII PGM + YAML map (corridor_b)
    with open(os.path.join(tmpdir, 'corridor_b.pgm'), 'w', encoding='ascii') as f:
        f.write('P2\n# comment\n2 2\n255\n254 0\n205 254\n')
    with open(os.path.join(tmpdir, 'corridor_b.yaml'), 'w', encoding='utf-8') as f:
        f.write('image: /old/host/path/corridor_b.pgm\nresolution: 0.1\norigin: [0.0, 0.0, 0.0]\n')

    maps = list_saved_maps(tmpdir)
    map_names = {m['name'] for m in maps}
    check('list_saved_maps discovers P5 and P2 maps & ignores places_*.yaml',
          map_names == {'room_a', 'corridor_b'}, f'found={map_names}')
    room_a_entry = next(m for m in maps if m['name'] == 'room_a')
    check('list_saved_maps reports has_places accurately',
          room_a_entry['has_places'] is True and room_a_entry['places_count'] == 1)

    m_a, img_a = load_saved_map_preview('room_a', tmpdir)
    check('load_saved_map_preview renders P5 PGM',
          m_a is not None and m_a['width'] == 4 and m_a['height'] == 3
          and abs(m_a['origin_x'] - (-2.0)) < 1e-6
          and isinstance(img_a, str) and img_a.startswith('data:image/'))

    m_b, img_b = load_saved_map_preview('corridor_b', tmpdir)
    check('load_saved_map_preview renders P2 PGM (with basename fallback)',
          m_b is not None and m_b['width'] == 2 and m_b['height'] == 2
          and isinstance(img_b, str) and img_b.startswith('data:image/'))

    m_bad, img_bad = load_saved_map_preview('../etc/passwd', tmpdir)
    check('load_saved_map_preview blocks path traversal', m_bad is None and img_bad is None)

# 4. Quaternion math & map name sanitization
for yaw in (0.0, 0.5, 1.57, 3.14, -2.2, -0.1):
    qz, qw = yaw_to_quat(yaw)
    check(f'quat round trip for yaw {yaw:.2f}', abs(quat_to_yaw(0.0, 0.0, qz, qw) - yaw) < 1e-4)

for good in ('room', 'staffroom_1', 'floor-2A'):
    check(f'sanitize_map_name allows {good}', sanitize_map_name(good) == good)
for bad in ('../etc/passwd', '/tmp/hack', 'a/b', 'a\\b', 'room 1', '', '   ', '..'):
    check(f'sanitize_map_name rejects {bad!r}', sanitize_map_name(bad) is None)

# 5. Real DashboardNodeV12 + live HTTP handler tests (ROS stubbed offline)
recorded_subs = []

if 'rclpy' not in sys.modules:
    def _mod(name, **attrs):
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        sys.modules[name] = m
        return m

    class _FakeParam:
        def __init__(self, v):
            self.value = v

    class _FakeLogger:
        def info(self, *a, **k): pass
        def warn(self, *a, **k): pass
        def error(self, *a, **k): pass

    class _FakePub:
        def __init__(self):
            self.msgs = []
        def publish(self, m):
            self.msgs.append(m)

    class _FakeClient:
        def __init__(self, ready=True):
            self.ready = ready
            self.calls = []
        def service_is_ready(self):
            return self.ready
        def call_async(self, req):
            self.calls.append(req)

    class _FakeNode:
        def __init__(self, name):
            self._params = {}
        def declare_parameter(self, k, v):
            self._params[k] = v
        def get_parameter(self, k):
            return _FakeParam(self._params[k])
        def create_subscription(self, msg_type, topic, cb, qos):
            recorded_subs.append((topic, qos))
        def create_publisher(self, *a, **k): return _FakePub()
        def create_client(self, srv_type, name): return _FakeClient(ready=True)
        def create_timer(self, *a, **k): pass
        def get_logger(self): return _FakeLogger()
        def get_clock(self):
            return types.SimpleNamespace(now=lambda: types.SimpleNamespace(to_msg=lambda: 0))

    class _FakeGoalHandle:
        def __init__(self, accepted=True):
            self.accepted = accepted
            self.canceled = False
            self._result_cbs = []
        def cancel_goal_async(self):
            self.canceled = True
        def get_result_async(self):
            gh = self
            class _RFut:
                def add_done_callback(self, cb):
                    gh._result_cbs.append(cb)
            return _RFut()
        def complete(self, status):
            fut = types.SimpleNamespace(result=lambda: types.SimpleNamespace(status=status))
            for cb in list(self._result_cbs):
                cb(fut)

    class _FakeSendFuture:
        def __init__(self):
            self._cbs = []
        def add_done_callback(self, cb):
            self._cbs.append(cb)
        def resolve(self, gh):
            fut = types.SimpleNamespace(result=lambda: gh)
            for cb in list(self._cbs):
                cb(fut)

    class _FakeActionClient:
        def __init__(self, node, action_type, name):
            self.sent = []
        def wait_for_server(self, timeout_sec=1.0):
            return True
        def server_is_ready(self):
            return True
        def send_goal_async(self, goal_msg, feedback_callback=None):
            sf = _FakeSendFuture()
            self.sent.append((goal_msg, feedback_callback, sf))
            return sf

    class _GoalStatus:
        STATUS_SUCCEEDED = 4
        STATUS_CANCELED = 5
        STATUS_ABORTED = 6

    class _Pose:
        def __init__(self):
            self.position = types.SimpleNamespace(x=0.0, y=0.0, z=0.0)
            self.orientation = types.SimpleNamespace(x=0.0, y=0.0, z=0.0, w=1.0)

    class _PoseStamped:
        def __init__(self):
            self.header = types.SimpleNamespace(frame_id='', stamp=0)
            self.pose = _Pose()

    class _NavGoal:
        def __init__(self):
            self.pose = _PoseStamped()

    class _Twist:
        def __init__(self):
            self.linear = types.SimpleNamespace(x=0.0, y=0.0, z=0.0)
            self.angular = types.SimpleNamespace(x=0.0, y=0.0, z=0.0)

    class _Bool:
        def __init__(self, data=False):
            self.data = data

    class _QoSProfile:
        def __init__(self, depth=1, durability=None, reliability=None):
            self.depth = depth
            self.durability = durability
            self.reliability = reliability

    class _LoadMapReq:
        def __init__(self):
            self.map_url = ''

    _mod('rclpy')
    _mod('rclpy.node', Node=_FakeNode)
    _mod('rclpy.action', ActionClient=_FakeActionClient)
    _mod('rclpy.time', Time=lambda: types.SimpleNamespace(to_msg=lambda: 0))
    _mod('rclpy.qos',
         QoSProfile=_QoSProfile,
         QoSDurabilityPolicy=types.SimpleNamespace(TRANSIENT_LOCAL='TRANSIENT_LOCAL', VOLATILE='VOLATILE'),
         QoSReliabilityPolicy=types.SimpleNamespace(RELIABLE='RELIABLE'))
    _mod('action_msgs')
    _mod('action_msgs.msg', GoalStatus=_GoalStatus)
    _mod('ament_index_python')
    _mod('ament_index_python.packages',
         get_package_share_directory=lambda pkg: os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
    _mod('geometry_msgs')
    _mod('geometry_msgs.msg', PoseStamped=_PoseStamped, PoseWithCovarianceStamped=_PoseStamped,
         Quaternion=object, Twist=_Twist)
    _mod('nav_msgs')
    _mod('nav_msgs.msg', OccupancyGrid=object, Odometry=object, Path=object)
    _mod('nav2_msgs')
    _mod('nav2_msgs.action', NavigateToPose=types.SimpleNamespace(Goal=_NavGoal))
    _mod('nav2_msgs.srv', LoadMap=types.SimpleNamespace(Request=_LoadMapReq))
    _mod('std_msgs')
    _mod('std_msgs.msg', Bool=_Bool)
    _mod('std_srvs')
    _mod('std_srvs.srv', Trigger=types.SimpleNamespace(Request=lambda: object()))

from amr_base_v1_2.dashboard_node_v1_2 import DashboardNodeV12  # noqa: E402
from action_msgs.msg import GoalStatus  # noqa: E402

with tempfile.TemporaryDirectory() as tmp_maps:
    # Seed saved maps on disk
    with open(os.path.join(tmp_maps, 'staffroom.pgm'), 'wb') as f:
        f.write(b'P5\n4 4\n255\n' + bytes([254] * 16))
    with open(os.path.join(tmp_maps, 'staffroom.yaml'), 'w', encoding='utf-8') as f:
        f.write('image: staffroom.pgm\nresolution: 0.05\norigin: [-1.0, -1.0, 0.0]\n')
    save_place('Principal Desk', 0.5, 0.5, 0.0, is_home=True, map_name='staffroom', base_dir=tmp_maps)

    os.environ['AMRIL_PIN'] = '4321'

    class _TestDashboard(DashboardNodeV12):
        def declare_parameter(self, k, v):
            if k == 'port':
                v = 0
            elif k == 'maps_dir':
                v = tmp_maps
            super().declare_parameter(k, v)

    node = _TestDashboard()
    try:
        # Check Hiccup #1 QoS: /map subscribed with TRANSIENT_LOCAL + RELIABLE
        map_subs = [q for t, q in recorded_subs if t == '/map']
        check('/map subscribed with TRANSIENT_LOCAL + RELIABLE QoS',
              any(getattr(q, 'durability', None) == 'TRANSIENT_LOCAL'
                  and getattr(q, 'reliability', None) == 'RELIABLE' for q in map_subs))

        def _get(path):
            conn = http.client.HTTPConnection('127.0.0.1', node.web_port, timeout=3)
            conn.request('GET', path)
            resp = conn.getresponse()
            hdrs = dict(resp.getheaders())
            raw = resp.read().decode()
            conn.close()
            return resp.status, hdrs, json.loads(raw)

        def _post(path, body, pin=None):
            headers = {'Content-Type': 'application/json'}
            if pin:
                headers['X-AMRIL-Pin'] = pin
            conn = http.client.HTTPConnection('127.0.0.1', node.web_port, timeout=3)
            conn.request('POST', path, body=json.dumps(body).encode(), headers=headers)
            resp = conn.getresponse()
            hdrs = dict(resp.getheaders())
            raw = resp.read().decode()
            conn.close()
            return resp.status, hdrs, json.loads(raw)

        # Hiccup #1: Live on_map -> map_version, deduplication, Cache-Control: no-store, ?since=
        fake_grid = types.SimpleNamespace(
            header=types.SimpleNamespace(stamp=types.SimpleNamespace(sec=10, nanosec=500)),
            info=types.SimpleNamespace(
                width=4, height=4, resolution=0.05,
                origin=types.SimpleNamespace(position=types.SimpleNamespace(x=-1.0, y=-1.0)),
            ),
            data=[0] * 16,
        )
        node.on_map(fake_grid)
        v1 = node.map_version
        node.on_map(fake_grid)  # exact duplicate stamp -> should be deduplicated
        check('on_map increments map_version and deduplicates identical stamps', v1 == 1 and node.map_version == 1)

        code_m, hdrs_m, res_m = _get('/api/map')
        check('GET /api/map returns image, version, and Cache-Control: no-store',
              code_m == 200 and res_m.get('version') == 1 and res_m.get('unchanged') is False
              and 'no-store' in hdrs_m.get('Cache-Control', '').lower()
              and bool(res_m.get('image')))

        code_m2, _, res_m2 = _get('/api/map?since=1')
        check('GET /api/map?since=1 returns unchanged=true without resending image',
              code_m2 == 200 and res_m2.get('unchanged') is True and 'image' not in res_m2)

        # Hiccup #2: Saved maps HTTP endpoints
        code_maps, _, res_maps = _get('/api/maps')
        check('GET /api/maps lists saved maps',
              code_maps == 200 and len(res_maps.get('maps', [])) == 1
              and res_maps['maps'][0]['name'] == 'staffroom'
              and res_maps['maps'][0]['has_places'] is True)

        code_prev, _, res_prev = _get('/api/maps/preview?name=staffroom')
        check('GET /api/maps/preview returns meta, image, and places',
              code_prev == 200 and res_prev.get('success') is True
              and res_prev['meta']['width'] == 4 and 'Principal Desk' in res_prev.get('places', {}))

        code_prev_bad, _, _ = _get('/api/maps/preview?name=../../etc/passwd')
        check('GET /api/maps/preview blocks path traversal (400)', code_prev_bad == 400)

        code_prev_404, _, _ = _get('/api/maps/preview?name=nonexistent_map')
        check('GET /api/maps/preview returns 404 for missing map', code_prev_404 == 404)

        code_load, _, res_load = _post('/api/maps/load', {'name': 'staffroom'}, pin='4321')
        check('POST /api/maps/load switches current_map, loads places, calls Nav2 LoadMap',
              code_load == 200 and res_load.get('success') is True
              and node.current_map_name == 'staffroom'
              and res_load.get('nav2_loaded') is True
              and len(node.load_map_client.calls) == 1
              and node.load_map_client.calls[0].map_url.endswith('staffroom.yaml'))

        code_load_bad, _, _ = _post('/api/maps/load', {'name': '../hack'}, pin='4321')
        check('POST /api/maps/load blocks path traversal (400)', code_load_bad == 400)

        # Hiccup #4: E-STOP reliability + goal/delivery cancellation
        ok, _ = node.navigate_to(1.0, 2.0, 0.0, label='Goal1')
        check('real DashboardNodeV12 navigate_to sent goal', ok and len(node.nav_client.sent) == 1)

        node.estop_pub.msgs.clear()
        node.estop_client.calls.clear()
        node.cmd_vel_pub.msgs.clear()
        code_stop, _, res_stop = _post('/api/stop', {})  # NO PIN required!
        check('HTTP /api/stop succeeds without PIN (200)', code_stop == 200 and res_stop.get('success'))
        check('stop_all publishes Bool(True) on /emergency_stop + calls Trigger service',
              any(getattr(m, 'data', False) is True for m in node.estop_pub.msgs)
              and len(node.estop_client.calls) >= 1)
        check('stop_all pulses zero Twist >= 3 times immediately',
              len(node.cmd_vel_pub.msgs) >= 3
              and all(m.linear.x == 0.0 and m.angular.z == 0.0 for m in node.cmd_vel_pub.msgs))

        # Watchdog tick continues pulsing zero Twist
        prev_cnt = len(node.cmd_vel_pub.msgs)
        node.manual_drive_watchdog_tick()
        check('manual_drive_watchdog_tick continues E-STOP zero pulses',
              len(node.cmd_vel_pub.msgs) == prev_cnt + 1)

        # Late accepted goal after STOP is canceled immediately
        gh1 = _FakeGoalHandle(accepted=True)
        node.nav_client.sent[-1][2].resolve(gh1)
        check('STOP before accept cancels late handle', gh1.canceled and node.current_goal_handle is None)

        # Explicit clear_fault releases E-STOP latch
        node.estop_pub.msgs.clear()
        code_cf, _, _ = _post('/api/clear_fault', {}, pin='4321')
        check('/api/clear_fault releases E-STOP latch with Bool(False)',
              code_cf == 200 and any(getattr(m, 'data', True) is False for m in node.estop_pub.msgs))

        # PIN auth & path traversal on /api/save_map
        code_unauth, _, _ = _post('/api/mode', {'mode': 'mapping'})
        check('HTTP /api/mode rejects missing PIN (401)', code_unauth == 401)
        code_mode, _, res_mode = _post('/api/mode', {'mode': 'mapping'}, pin='4321')
        check('HTTP /api/mode accepts valid PIN (200)', code_mode == 200 and res_mode.get('mode') == 'mapping')
        code_trav, _, _ = _post('/api/save_map', {'name': '../../etc/x'}, pin='4321')
        check('HTTP /api/save_map blocks path traversal (400)', code_trav == 400)
    finally:
        node.httpd.shutdown()
        node.httpd.server_close()
        os.environ.pop('AMRIL_PIN', None)

# 6. Static frontend hygiene & v1.2 feature checks
web_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'web'))
with open(os.path.join(web_dir, 'app.js'), 'r', encoding='utf-8') as f:
    js_src = f.read()
with open(os.path.join(web_dir, 'index.html'), 'r', encoding='utf-8') as f:
    html_src = f.read()

check('web/app.js has zero innerHTML usage', 'innerHTML' not in js_src)
check('web/app.js has emergency stop retry & manualDriveTimer guard',
      'triggerEmergencyStop' in js_src and 'manualDriveTimer' in js_src and '/api/maps' in js_src)
check('web/index.html branded as AMRIL V1.2 and includes Saved Maps UI',
      'V1.2' in html_src and 'saved-maps' in html_src.lower())

print('\nAMRIL V1.2 WEB, SAVED MAPS & E-STOP SELFTEST:', 'PASSED' if ok_all else 'FAILED')
sys.exit(0 if ok_all else 1)
