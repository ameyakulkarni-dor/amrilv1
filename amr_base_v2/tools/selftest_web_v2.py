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

# 7 & 8. Real DashboardNodeV2 tests (ROS stubbed if absent -> tests REAL class & REAL HTTP handler!)
import http.client
import json
import types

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
        def service_is_ready(self):
            return False
        def call_async(self, req):
            pass

    class _FakeNode:
        def __init__(self, name):
            self._params = {}
        def declare_parameter(self, k, v):
            self._params[k] = v
        def get_parameter(self, k):
            return _FakeParam(self._params[k])
        def create_subscription(self, *a, **k): pass
        def create_publisher(self, *a, **k): return _FakePub()
        def create_client(self, *a, **k): return _FakeClient()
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

    _mod('rclpy')
    _mod('rclpy.node', Node=_FakeNode)
    _mod('rclpy.action', ActionClient=_FakeActionClient)
    _mod('rclpy.time', Time=lambda: types.SimpleNamespace(to_msg=lambda: 0))
    _mod('action_msgs')
    _mod('action_msgs.msg', GoalStatus=_GoalStatus)
    _mod('ament_index_python')
    _mod('ament_index_python.packages', get_package_share_directory=lambda pkg: os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
    _mod('geometry_msgs')
    _mod('geometry_msgs.msg', PoseStamped=_PoseStamped, PoseWithCovarianceStamped=_PoseStamped, Quaternion=object, Twist=_Twist)
    _mod('nav_msgs')
    _mod('nav_msgs.msg', OccupancyGrid=object, Odometry=object, Path=object)
    _mod('nav2_msgs')
    _mod('nav2_msgs.action', NavigateToPose=types.SimpleNamespace(Goal=_NavGoal))
    _mod('std_msgs')
    _mod('std_msgs.msg', Bool=object)
    _mod('std_srvs')
    _mod('std_srvs.srv', Trigger=types.SimpleNamespace(Request=lambda: None))

from amr_base_v2.dashboard_node_v2 import DashboardNodeV2  # noqa: E402
from action_msgs.msg import GoalStatus  # noqa: E402

with tempfile.TemporaryDirectory() as tmp_maps:
    os.environ['AMRIL_PIN'] = '4321'
    # Patch port=0 and maps_dir=tmp_maps via subclass only for test config
    class _TestDashboard(DashboardNodeV2):
        def declare_parameter(self, k, v):
            if k == 'port':
                v = 0
            elif k == 'maps_dir':
                v = tmp_maps
            super().declare_parameter(k, v)

    node = _TestDashboard()
    try:
        # Case A: STOP pressed BEFORE Nav2 accepts -> late accepted handle is canceled immediately
        ok, _ = node.navigate_to(1.0, 2.0, 0.0, label='Goal1')
        check('real DashboardNodeV2 navigate_to sent goal', ok and len(node.nav_client.sent) == 1)
        node.stop_all()
        gh1 = _FakeGoalHandle(accepted=True)
        node.nav_client.sent[-1][2].resolve(gh1)
        check('real STOP before accept cancels late handle', gh1.canceled and node.current_goal_handle is None)

        # Case B: Switching Goal A -> Goal B: stale Goal A result must NOT erase Goal B handle
        node.navigate_to(1.0, 0.0, 0.0, label='GoalA')
        gh_a = _FakeGoalHandle(accepted=True)
        node.nav_client.sent[-1][2].resolve(gh_a)
        node.navigate_to(2.0, 0.0, 0.0, label='GoalB')
        gh_b = _FakeGoalHandle(accepted=True)
        node.nav_client.sent[-1][2].resolve(gh_b)
        gh_a.complete(GoalStatus.STATUS_CANCELED)
        check('real stale result preserves new GoalB handle', gh_a.canceled and node.current_goal_handle is gh_b)

        # Case C: Real delivery state machine + manual override MUST cancel delivery
        save_place('Desk 1', 1.0, 1.0, 0.0, is_home=True, map_name=node.current_map_name, base_dir=tmp_maps)
        save_place('Desk 2', 2.0, 2.0, 0.0, is_home=False, map_name=node.current_map_name, base_dir=tmp_maps)
        save_place('Desk 3', 3.0, 0.0, 0.0, is_home=False, map_name=node.current_map_name, base_dir=tmp_maps)

        ok_d, _ = node.start_delivery('Desk 1', 'Desk 2')
        check('real start_delivery enters GOING_A', ok_d and node.delivery_state['step'] == 'GOING_A')
        # User interrupts with a manual Go to Desk 3 -> delivery must cancel so arrival at Desk 3 does NOT advance delivery!
        node.navigate_to(3.0, 0.0, 0.0, label='Desk 3')
        gh_manual = _FakeGoalHandle(accepted=True)
        node.nav_client.sent[-1][2].resolve(gh_manual)
        gh_manual.complete(GoalStatus.STATUS_SUCCEEDED)
        check('manual Go cancels active delivery (no false Station A arrival)',
              node.delivery_state['active'] is False and node.delivery_state['step'] == 'IDLE')

        # Normal full delivery: GOING_A -> WAITING_A -> GOING_B -> COMPLETE
        node.start_delivery('Desk 1', 'Desk 2')
        gh_a2 = _FakeGoalHandle(accepted=True)
        node.nav_client.sent[-1][2].resolve(gh_a2)
        gh_a2.complete(GoalStatus.STATUS_SUCCEEDED)
        check('real delivery transitions GOING_A -> WAITING_A', node.delivery_state['step'] == 'WAITING_A')
        ok_c, _ = node.confirm_delivery_pickup()
        check('real confirm_delivery_pickup enters GOING_B', ok_c and node.delivery_state['step'] == 'GOING_B')
        gh_b2 = _FakeGoalHandle(accepted=True)
        node.nav_client.sent[-1][2].resolve(gh_b2)
        gh_b2.complete(GoalStatus.STATUS_SUCCEEDED)
        check('real delivery transitions GOING_B -> COMPLETE', node.delivery_state['step'] == 'COMPLETE')

        # Case D: Real HTTP requests against DashboardNodeV2's live DashboardHandler
        def _post(path, body, pin=None):
            headers = {'Content-Type': 'application/json'}
            if pin:
                headers['X-AMRIL-Pin'] = pin
            conn = http.client.HTTPConnection('127.0.0.1', node.web_port, timeout=3)
            conn.request('POST', path, body=json.dumps(body).encode(), headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode()
            conn.close()
            return resp.status, json.loads(raw)

        code_stop, _ = _post('/api/stop', {})
        check('real HTTP /api/stop allowed without PIN (200)', code_stop == 200)
        code_unauth, _ = _post('/api/mode', {'mode': 'mapping'})
        check('real HTTP /api/mode rejects missing PIN (401)', code_unauth == 401)
        code_mode, res_mode = _post('/api/mode', {'mode': 'mapping'}, pin='4321')
        check('real HTTP /api/mode accepts valid PIN (200)', code_mode == 200 and res_mode.get('mode') == 'mapping')
        code_trav, _ = _post('/api/save_map', {'name': '../../etc/x'}, pin='4321')
        check('real HTTP /api/save_map blocks path traversal (400)', code_trav == 400)
    finally:
        node.httpd.shutdown()
        node.httpd.server_close()
        os.environ.pop('AMRIL_PIN', None)

print('\nAMRIL V1.1 WEB, SAFETY & PLACES SELFTEST:', 'PASSED' if ok_all else 'FAILED')
sys.exit(0 if ok_all else 1)
