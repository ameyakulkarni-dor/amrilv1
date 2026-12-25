"""dashboard_node_v1_2.py — Lightweight Web Dashboard and Navigation Backend for AMRIL V1.2.
Single ROS 2 node running on Pi 4 with zero heavy dependencies.
Fixes in V1.2:
  - Hiccup #1: Subscribes to /map with TRANSIENT_LOCAL+RELIABLE QoS (plus VOLATILE fallback),
    encodes map images outside self.lock, tracks map_version, and sends Cache-Control: no-store.
  - Hiccup #2: Exposes GET /api/maps, GET /api/maps/preview?name=..., and POST /api/maps/load
    so saved maps in ~/maps can be listed, previewed offline, and loaded into Nav2 anytime.
  - Hiccup #4: stop_all() increments goal_seq, cancels goals & delivery, publishes
    std_msgs/Bool(True) on /emergency_stop (+ Trigger service if ready), and pulses zero Twist().
  - Preserves all V1.1 security fixes (sanitized map names, optional AMRIL_PIN with
    unauthenticated /api/stop).
"""
import base64
import io
import json
import math
import os
import subprocess
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import rclpy
from action_msgs.msg import GoalStatus
from ament_index_python.packages import get_package_share_directory
from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped, Quaternion, Twist
from nav_msgs.msg import OccupancyGrid, Odometry, Path
from nav2_msgs.action import NavigateToPose
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.time import Time
from std_msgs.msg import Bool
from std_srvs.srv import Trigger

try:
    from rclpy.qos import QoSDurabilityPolicy, QoSProfile, QoSReliabilityPolicy
    HAS_QOS = True
except ImportError:
    HAS_QOS = False

try:
    from nav2_msgs.srv import LoadMap
    HAS_LOAD_MAP_SRV = True
except ImportError:
    LoadMap = None
    HAS_LOAD_MAP_SRV = False

from amr_base_v1_2.map_coords_v1_2 import (
    canvas_pixel_to_world,
    find_best_free_spot,
    generate_perimeter_waypoints,
    world_to_canvas_pixel,
)
from amr_base_v1_2.place_store_v1_2 import (
    DEFAULT_MAP_DIR,
    delete_place,
    get_home_place,
    list_saved_maps,
    load_places,
    load_saved_map_preview,
    sanitize_map_name,
    save_place,
    yaw_to_quat,
)

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

MAX_POST_BODY_BYTES = 1024 * 1024  # 1 MiB safety cap


def create_bmp_from_grid(grid_data, width, height):
    """Fallback pure-Python uncompressed BMP generator (zero dependencies)."""
    # Grid values: -1 = unknown (180 gray), 0 = free (255 white), >50 = obstacle (0 black)
    row_bytes = width
    padding = (4 - (row_bytes % 4)) % 4
    pixel_offset = 54 + 1024
    file_size = pixel_offset + (row_bytes + padding) * height

    header = bytearray([
        0x42, 0x4D,                         # 'BM'
        file_size & 0xFF, (file_size >> 8) & 0xFF, (file_size >> 16) & 0xFF, (file_size >> 24) & 0xFF,
        0, 0, 0, 0,                         # Reserved
        pixel_offset & 0xFF, (pixel_offset >> 8) & 0xFF, (pixel_offset >> 16) & 0xFF, (pixel_offset >> 24) & 0xFF,
        40, 0, 0, 0,                        # Header size
        width & 0xFF, (width >> 8) & 0xFF, (width >> 16) & 0xFF, (width >> 24) & 0xFF,
        height & 0xFF, (height >> 8) & 0xFF, (height >> 16) & 0xFF, (height >> 24) & 0xFF,
        1, 0,                               # Color planes
        8, 0,                               # Bits per pixel (8-bit grayscale)
        0, 0, 0, 0,                         # No compression
        0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    ])

    palette = bytearray()
    for i in range(256):
        palette.extend([i, i, i, 0])

    rows = []
    # BMP is bottom-to-top by default, which matches ROS grid!
    for v in range(height):
        row = bytearray()
        offset = v * width
        for u in range(width):
            val = grid_data[offset + u]
            if val == 0:
                c = 255
            elif val > 50:
                c = 0
            else:
                c = 180
            row.append(c)
        if padding:
            row.extend(b'\x00' * padding)
        rows.append(row)

    return bytes(header) + bytes(palette) + b''.join(rows)


def _make_bool_msg(val):
    try:
        return Bool(data=bool(val))
    except TypeError:
        msg = Bool()
        if hasattr(msg, 'data'):
            msg.data = bool(val)
        return msg


class DashboardNodeV12(Node):
    def __init__(self):
        super().__init__('dashboard_node_v1_2')

        self.declare_parameter('port', 8080)
        self.declare_parameter('map_name', 'room')
        self.declare_parameter('maps_dir', DEFAULT_MAP_DIR)
        self.declare_parameter('max_manual_speed', 0.22)  # m/s safe manual drive speed limit
        self.declare_parameter('max_manual_yaw', 0.7)     # rad/s
        self.declare_parameter('auth_pin', '')            # optional PIN (or AMRIL_PIN env var)

        self.web_port = int(self.get_parameter('port').value)
        self.current_map_name = str(self.get_parameter('map_name').value)
        self.maps_dir = os.path.expanduser(str(self.get_parameter('maps_dir').value))
        self.max_manual_speed = float(self.get_parameter('max_manual_speed').value)
        self.max_manual_yaw = float(self.get_parameter('max_manual_yaw').value)
        self.auth_pin = str(self.get_parameter('auth_pin').value or os.environ.get('AMRIL_PIN', '')).strip()

        os.makedirs(self.maps_dir, exist_ok=True)
        self.lock = threading.Lock()

        # Robot state
        self.mode = 'navigation'      # 'mapping' | 'navigation'
        self.pose = {'x': 0.0, 'y': 0.0, 'yaw': 0.0}
        self.pose_history = []
        self.latest_grid_msg = None
        self.latest_map_meta = None
        self.latest_map_img_b64 = None
        self.map_version = 0
        self.map_source = 'none'      # 'none' | 'live' | 'saved'
        self._last_map_sig = None
        self.latest_plan = []
        self.distance_remaining = 0.0
        self.goal_status_text = 'Ready'
        self.current_goal_handle = None
        self.goal_seq = 0
        self.active_target_name = ''
        self.tof_triggered = False
        self.latched_fault = False

        # Manual drive dead-man watchdog & E-STOP zero-Twist pulse counter
        self.last_drive_cmd_time = 0.0
        self.manual_twist = Twist()
        self._estop_zero_pulses = 0

        # Delivery mode state machine
        self.delivery_state = {
            'active': False,
            'step': 'IDLE',           # 'IDLE' | 'GOING_A' | 'WAITING_A' | 'GOING_B' | 'COMPLETE'
            'station_a': '',
            'station_b': '',
            'message': 'No delivery in progress',
        }

        # Subscribers
        # Hiccup #1: Use TRANSIENT_LOCAL + RELIABLE for latched/static maps from map_server & slam_toolbox,
        # plus a VOLATILE + RELIABLE fallback for volatile publishers.
        if HAS_QOS:
            map_qos_latched = QoSProfile(
                depth=1,
                durability=QoSDurabilityPolicy.TRANSIENT_LOCAL,
                reliability=QoSReliabilityPolicy.RELIABLE,
            )
            map_qos_volatile = QoSProfile(
                depth=1,
                durability=QoSDurabilityPolicy.VOLATILE,
                reliability=QoSReliabilityPolicy.RELIABLE,
            )
            self.create_subscription(OccupancyGrid, '/map', self.on_map, map_qos_latched)
            self.create_subscription(OccupancyGrid, '/map', self.on_map, map_qos_volatile)
        else:
            self.create_subscription(OccupancyGrid, '/map', self.on_map, 1)

        self.create_subscription(Odometry, '/odom', self.on_odom, 10)
        self.create_subscription(PoseWithCovarianceStamped, '/amcl_pose', self.on_amcl_pose, 10)
        self.create_subscription(Path, '/plan', self.on_plan, 5)
        self.create_subscription(Bool, '/tof_obstacle', self.on_tof, 10)
        self.create_subscription(Bool, '/fault', self.on_fault, 10)

        # Publishers & Service Clients
        self.cmd_vel_pub = self.create_publisher(Twist, '/cmd_vel', 10)
        self.init_pose_pub = self.create_publisher(PoseWithCovarianceStamped, '/initialpose', 10)
        self.estop_pub = self.create_publisher(Bool, '/emergency_stop', 10)
        self.estop_client = self.create_client(Trigger, '/emergency_stop')
        self.clear_fault_client = self.create_client(Trigger, '/clear_fault')
        self.load_map_client = (
            self.create_client(LoadMap, 'map_server/load_map')
            if HAS_LOAD_MAP_SRV and LoadMap is not None
            else None
        )

        # Action Client: Nav2
        self.nav_client = ActionClient(self, NavigateToPose, 'navigate_to_pose')

        # Timers
        self.create_timer(0.05, self.manual_drive_watchdog_tick)  # 20 Hz dead-man & E-STOP pulse timer

        self.get_logger().info(f'DashboardNodeV12 starting web server on port {self.web_port}...')
        self.start_web_server()

    # -------------------------------------------------------------
    # ROS Callbacks
    # -------------------------------------------------------------
    def on_map(self, msg: OccupancyGrid):
        width = int(msg.info.width)
        height = int(msg.info.height)
        if width <= 0 or height <= 0:
            return

        res = float(msg.info.resolution)
        ox = float(msg.info.origin.position.x)
        oy = float(msg.info.origin.position.y)

        # Deduplicate if both TRANSIENT_LOCAL and VOLATILE subscriptions receive the exact same stamped frame
        stamp = getattr(getattr(msg, 'header', None), 'stamp', None)
        sec = getattr(stamp, 'sec', 0) if stamp is not None else 0
        nsec = getattr(stamp, 'nanosec', 0) if stamp is not None else 0
        sig = (sec, nsec, width, height, ox, oy) if (sec != 0 or nsec != 0) else None
        if sig is not None:
            with self.lock:
                if self._last_map_sig == sig:
                    return
                self._last_map_sig = sig

        meta = {
            'width': width,
            'height': height,
            'resolution': res,
            'origin_x': ox,
            'origin_y': oy,
            'origin': {'x': ox, 'y': oy},
        }

        # Encode image OUTSIDE self.lock so /api/drive, /api/stop, and /api/status are never blocked!
        if HAS_PIL:
            import numpy as np
            grid = np.array(msg.data, dtype=np.int8).reshape((height, width))
            img_array = np.full((height, width), 180, dtype=np.uint8)
            img_array[grid == 0] = 255     # Free space = white
            img_array[grid > 50] = 0       # Obstacle = black
            # Flip vertically for display where (0,0) is top-left
            img_array = np.flipud(img_array)
            img = Image.fromarray(img_array, mode='L')
            buf = io.BytesIO()
            img.save(buf, format='PNG', compress_level=1)
            img_b64 = 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
        else:
            bmp_bytes = create_bmp_from_grid(msg.data, width, height)
            img_b64 = 'data:image/bmp;base64,' + base64.b64encode(bmp_bytes).decode('ascii')

        with self.lock:
            self.latest_grid_msg = msg
            self.latest_map_meta = meta
            self.latest_map_img_b64 = img_b64
            self.map_source = 'live'
            self.map_version += 1

    def on_odom(self, msg: Odometry):
        # In mapping mode (or before AMCL localizes), use odometry pose
        if self.mode == 'mapping' or not hasattr(self, '_has_amcl'):
            p = msg.pose.pose.position
            q = msg.pose.pose.orientation
            yaw = math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))
            with self.lock:
                self.pose = {'x': round(p.x, 3), 'y': round(p.y, 3), 'yaw': round(yaw, 3)}
                self._record_pose(self.pose)

    def on_amcl_pose(self, msg: PoseWithCovarianceStamped):
        self._has_amcl = True
        p = msg.pose.pose.position
        q = msg.pose.pose.orientation
        yaw = math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))
        with self.lock:
            self.pose = {'x': round(p.x, 3), 'y': round(p.y, 3), 'yaw': round(yaw, 3)}
            self._record_pose(self.pose)

    def on_plan(self, msg: Path):
        with self.lock:
            if not msg.poses:
                self.latest_plan = []
                return
            step = max(1, len(msg.poses) // 60)
            pts = [{'x': round(p.pose.position.x, 3), 'y': round(p.pose.position.y, 3)}
                   for p in msg.poses[::step]]
            last = msg.poses[-1].pose.position
            pts.append({'x': round(last.x, 3), 'y': round(last.y, 3)})
            self.latest_plan = pts

    def on_tof(self, msg: Bool):
        with self.lock:
            self.tof_triggered = bool(msg.data)

    def on_fault(self, msg: Bool):
        with self.lock:
            self.latched_fault = bool(msg.data)

    def _record_pose(self, p):
        self.pose_history.append(dict(p))
        if len(self.pose_history) > 150:
            self.pose_history.pop(0)

    # -------------------------------------------------------------
    # Manual Drive Watchdog (Dead-Man Timeout) & E-STOP Zero Pulses
    # -------------------------------------------------------------
    def manual_drive_watchdog_tick(self):
        now = time.time()
        with self.lock:
            if self._estop_zero_pulses > 0:
                self._estop_zero_pulses -= 1
                self.cmd_vel_pub.publish(Twist())
                return

            if (now - self.last_drive_cmd_time < 0.35):
                # Actively holding deadman joystick
                self.cmd_vel_pub.publish(self.manual_twist)
            elif (self.manual_twist.linear.x != 0.0 or self.manual_twist.angular.z != 0.0):
                # Deadman released -> send zero to halt
                self.manual_twist = Twist()
                self.cmd_vel_pub.publish(self.manual_twist)

    def set_manual_drive(self, lin, ang):
        with self.lock:
            # Explicit new manual command releases pending E-STOP zero pulses
            self._estop_zero_pulses = 0
            # Invalidate any in-flight or active autonomous goal immediately
            self.goal_seq += 1
            if self.current_goal_handle is not None:
                try:
                    self.current_goal_handle.cancel_goal_async()
                except Exception:
                    pass
                self.current_goal_handle = None
                self.latest_plan = []
                self.goal_status_text = 'Manual drive (joystick)'
            if self.delivery_state['active']:
                self.delivery_state['active'] = False
                self.delivery_state['step'] = 'IDLE'
                self.delivery_state['message'] = 'Delivery cancelled by manual drive'

            # Enforce safety speed limits
            lin_clamped = max(-self.max_manual_speed, min(self.max_manual_speed, float(lin)))
            ang_clamped = max(-self.max_manual_yaw, min(self.max_manual_yaw, float(ang)))
            self.manual_twist.linear.x = lin_clamped
            self.manual_twist.angular.z = ang_clamped
            self.last_drive_cmd_time = time.time()
            self.cmd_vel_pub.publish(self.manual_twist)

        try:
            self.estop_pub.publish(_make_bool_msg(False))
        except Exception:
            pass

    def stop_all(self):
        with self.lock:
            # Advance sequence first so any in-flight goal accepted later is auto-cancelled
            self.goal_seq += 1
            self.manual_twist = Twist()
            self.last_drive_cmd_time = 0.0
            self._estop_zero_pulses = 5  # Continue pulsing zero Twist at 20Hz for 250ms
            prev_gh = self.current_goal_handle
            self.current_goal_handle = None
            self.latest_plan = []
            self.distance_remaining = 0.0
            self.goal_status_text = 'Stopped'
            if self.delivery_state['active']:
                self.delivery_state['active'] = False
                self.delivery_state['step'] = 'IDLE'
                self.delivery_state['message'] = 'Delivery cancelled by STOP'

        # Engage hardware/driver E-STOP latch immediately on /emergency_stop
        try:
            self.estop_pub.publish(_make_bool_msg(True))
        except Exception:
            pass
        try:
            if self.estop_client.service_is_ready():
                self.estop_client.call_async(Trigger.Request())
        except Exception:
            pass

        # Cancel active Nav2 goal
        if prev_gh is not None:
            try:
                prev_gh.cancel_goal_async()
            except Exception:
                pass

        # Pulse zero Twist multiple times immediately so Nav2 cannot sneak a stray velocity through
        for _ in range(3):
            try:
                self.cmd_vel_pub.publish(Twist())
            except Exception:
                pass

    # -------------------------------------------------------------
    # Saved Maps Loading (Hiccup #2)
    # -------------------------------------------------------------
    def load_saved_map(self, raw_name):
        name = sanitize_map_name(raw_name)
        if not name:
            return False, 400, {'success': False, 'message': 'Invalid map name (use only letters, numbers, - or _)'}

        meta, image = load_saved_map_preview(name, self.maps_dir)
        if meta is None or image is None:
            return False, 404, {'success': False, 'message': f'Saved map "{name}" not found or unreadable'}

        places = load_places(name, self.maps_dir)
        with self.lock:
            self.current_map_name = name
            self.latest_map_meta = meta
            self.latest_map_img_b64 = image
            self.map_source = 'saved'
            self.map_version += 1
            version = self.map_version
            self.goal_status_text = f'Loaded map: {name}'

        # If Nav2 map_server/load_map service is ready, load the map into Nav2 asynchronously
        nav2_loaded = False
        yaml_url = os.path.join(self.maps_dir, f'{name}.yaml')
        if self.load_map_client is not None and LoadMap is not None:
            try:
                if self.load_map_client.service_is_ready():
                    req = LoadMap.Request()
                    req.map_url = yaml_url
                    self.load_map_client.call_async(req)
                    nav2_loaded = True
            except Exception:
                nav2_loaded = False

        msg = f'Loaded map "{name}"' + (' (sent to Nav2 map_server)' if nav2_loaded else ' (preview & places active)')
        return True, 200, {
            'success': True,
            'name': name,
            'meta': meta,
            'image': image,
            'version': version,
            'source': 'saved',
            'places': places,
            'nav2_loaded': nav2_loaded,
            'message': msg,
        }

    # -------------------------------------------------------------
    # Nav2 Navigation Execution
    # -------------------------------------------------------------
    def navigate_to(self, x, y, yaw=0.0, label='', for_delivery=False):
        # Advance sequence & cancel any previous goal atomically
        with self.lock:
            self._estop_zero_pulses = 0
            self.goal_seq += 1
            seq = self.goal_seq
            prev_gh = self.current_goal_handle
            self.current_goal_handle = None
            if not for_delivery and self.delivery_state['active']:
                self.delivery_state['active'] = False
                self.delivery_state['step'] = 'IDLE'
                self.delivery_state['message'] = 'Delivery cancelled by manual navigation'
        if prev_gh is not None:
            try:
                prev_gh.cancel_goal_async()
            except Exception:
                pass

        if not self.nav_client.wait_for_server(timeout_sec=4.0):
            return False, 'Nav2 navigation server is not ready yet. Ensure launch was run with nav:=true or wait for initialization.'

        # Release E-STOP latch and clear any residual ESP32 safety fault before starting navigation
        try:
            self.estop_pub.publish(_make_bool_msg(False))
        except Exception:
            pass
        try:
            if self.clear_fault_client.service_is_ready():
                self.clear_fault_client.call_async(Trigger.Request())
        except Exception:
            pass

        goal_msg = NavigateToPose.Goal()
        goal_msg.pose.header.frame_id = 'map'
        # Time 0 instructs TF to transform to the latest available transform, eliminating extrapolation errors
        goal_msg.pose.header.stamp = Time().to_msg()
        goal_msg.pose.pose.position.x = float(x)
        goal_msg.pose.pose.position.y = float(y)
        qz, qw = yaw_to_quat(float(yaw))
        goal_msg.pose.pose.orientation.z = qz
        goal_msg.pose.pose.orientation.w = qw

        with self.lock:
            # If STOP or another goal arrived while waiting for server, abort before sending
            if seq != self.goal_seq:
                return False, 'Goal superseded or stopped'
            self.active_target_name = label or f'({x:.2f}, {y:.2f})'
            self.goal_status_text = f'Navigating to {self.active_target_name}...'

        send_future = self.nav_client.send_goal_async(
            goal_msg, feedback_callback=lambda fb, s=seq: self._nav_feedback_cb(fb, s))
        send_future.add_done_callback(lambda fut, s=seq: self._nav_response_cb(fut, s))
        return True, 'Goal sent to Nav2'

    def _nav_feedback_cb(self, fb_msg, seq):
        dist = getattr(fb_msg.feedback, 'distance_remaining', 0.0)
        with self.lock:
            if seq != self.goal_seq:
                return
            self.distance_remaining = round(dist, 2)
            self.goal_status_text = f'Going to {self.active_target_name}: {self.distance_remaining:.1f}m left'

    def _nav_response_cb(self, future, seq):
        gh = future.result()
        if not gh.accepted:
            with self.lock:
                if seq != self.goal_seq:
                    return
                self.goal_status_text = f'Goal to {self.active_target_name} rejected by Nav2 (check obstacle/collision)'
                self.latest_plan = []
            return
        with self.lock:
            if seq != self.goal_seq:
                # STOP or a newer goal happened before Nav2 accepted -> cancel immediately!
                stale = True
            else:
                self.current_goal_handle = gh
                stale = False
        if stale:
            try:
                gh.cancel_goal_async()
            except Exception:
                pass
            return
        gh.get_result_async().add_done_callback(lambda fut, s=seq: self._nav_result_cb(fut, s))

    def _nav_result_cb(self, future, seq):
        status = future.result().status
        with self.lock:
            # Ignore results from cancelled/superseded goals so they never erase a newer handle
            if seq != self.goal_seq:
                return
            self.current_goal_handle = None
            self.latest_plan = []
            if status == GoalStatus.STATUS_SUCCEEDED:
                self.goal_status_text = f'Arrived at {self.active_target_name}'
                # Trigger delivery state transition if active
                if self.delivery_state['active']:
                    self._handle_delivery_arrival()
            elif status == GoalStatus.STATUS_CANCELED:
                self.goal_status_text = 'Navigation cancelled'
            else:
                self.goal_status_text = f'Could not reach {self.active_target_name} (blocked or lost)'

    # -------------------------------------------------------------
    # Delivery Mode State Machine
    # -------------------------------------------------------------
    def start_delivery(self, station_a, station_b):
        places = load_places(self.current_map_name, self.maps_dir)
        if station_a not in places or station_b not in places:
            return False, 'One or both delivery stations not found in saved places'

        with self.lock:
            self.delivery_state = {
                'active': True,
                'step': 'GOING_A',
                'station_a': station_a,
                'station_b': station_b,
                'message': f'Driving to Station A: {station_a}',
            }
        pa = places[station_a]
        ok, msg = self.navigate_to(
            pa['x'], pa['y'], pa.get('yaw', 0.0), label=f'Station A ({station_a})', for_delivery=True
        )
        return ok, msg

    def _handle_delivery_arrival(self):
        step = self.delivery_state['step']
        if step == 'GOING_A':
            self.delivery_state['step'] = 'WAITING_A'
            self.delivery_state['message'] = f"Arrived at Station A ({self.delivery_state['station_a']})! Load payload and tap 'Confirm Pick-up'"
        elif step == 'GOING_B':
            self.delivery_state['step'] = 'COMPLETE'
            self.delivery_state['message'] = f"Arrived at Station B ({self.delivery_state['station_b']})! Please unload payload. Delivery finished."

    def confirm_delivery_pickup(self):
        with self.lock:
            if not self.delivery_state['active'] or self.delivery_state['step'] != 'WAITING_A':
                return False, 'Not currently waiting at Station A'
            st_b = self.delivery_state['station_b']
            self.delivery_state['step'] = 'GOING_B'
            self.delivery_state['message'] = f'Payload confirmed. Delivering to Station B: {st_b}'

        places = load_places(self.current_map_name, self.maps_dir)
        if st_b not in places:
            return False, f'Station B {st_b} not found'
        pb = places[st_b]
        return self.navigate_to(
            pb['x'], pb['y'], pb.get('yaw', 0.0), label=f'Station B ({st_b})', for_delivery=True
        )

    # -------------------------------------------------------------
    # Area Rectangle Navigation
    # -------------------------------------------------------------
    def navigate_area_free_spot(self, rect):
        with self.lock:
            if not self.latest_grid_msg:
                return False, 'No live occupancy map available to evaluate area'
            grid = self.latest_grid_msg.data
            meta = dict(self.latest_map_meta)

        spot = find_best_free_spot(
            grid, meta['width'], meta['height'], meta['resolution'],
            meta['origin_x'], meta['origin_y'], rect
        )
        if not spot:
            return False, 'No free spot found in chosen area'

        bx, by, clearance = spot
        return self.navigate_to(bx, by, 0.0, label=f'Area Free Spot (clearance: {clearance:.2f}m)')

    def navigate_area_perimeter(self, rect):
        waypoints = generate_perimeter_waypoints(rect, clearance_m=0.20)
        if not waypoints:
            return False, 'Could not generate perimeter waypoints'
        w0 = waypoints[0]
        return self.navigate_to(w0['x'], w0['y'], w0['yaw'], label='Area Perimeter Loop')

    # -------------------------------------------------------------
    # Set Start Position (AMCL Initial Pose)
    # -------------------------------------------------------------
    def set_start_position(self, x, y, yaw=0.0):
        msg = PoseWithCovarianceStamped()
        msg.header.frame_id = 'map'
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.pose.pose.position.x = float(x)
        msg.pose.pose.position.y = float(y)
        qz, qw = yaw_to_quat(float(yaw))
        msg.pose.pose.orientation.z = qz
        msg.pose.pose.orientation.w = qw
        cov = [0.0] * 36
        cov[0] = cov[7] = 0.20
        cov[35] = 0.06
        msg.pose.covariance = cov
        for _ in range(3):
            self.init_pose_pub.publish(msg)
        with self.lock:
            self.goal_status_text = f'Start position set to ({x:.2f}, {y:.2f})'
        return True, 'Start position updated for AMCL'

    # -------------------------------------------------------------
    # Web Server Launcher
    # -------------------------------------------------------------
    def start_web_server(self):
        node = self
        web_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'web'))
        if not os.path.exists(web_dir):
            try:
                share_web = os.path.join(get_package_share_directory('amr_base_v1_2'), 'web')
                if os.path.exists(share_web):
                    web_dir = share_web
            except Exception:
                pass
        if not os.path.exists(web_dir):
            web_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), 'web'))
        self.get_logger().info(f'Serving web UI from: {web_dir}')

        class DashboardHandler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=web_dir, **kwargs)

            def log_message(self, format, *args):
                pass  # Suppress console clutter

            def do_GET(self):
                parsed = urlparse(self.path)
                if parsed.path == '/api/status':
                    self.send_json(node.get_full_status())

                elif parsed.path == '/api/map':
                    qs = parse_qs(parsed.query)
                    since_raw = (qs.get('since') or [None])[0]
                    since_ver = None
                    if since_raw is not None:
                        try:
                            since_ver = int(since_raw)
                        except ValueError:
                            since_ver = None
                    with node.lock:
                        ver = node.map_version
                        if since_ver is not None and ver > 0 and since_ver == ver:
                            data = {
                                'unchanged': True,
                                'version': ver,
                                'source': node.map_source,
                                'map_name': node.current_map_name,
                            }
                        else:
                            data = {
                                'unchanged': False,
                                'version': ver,
                                'source': node.map_source,
                                'map_name': node.current_map_name,
                                'meta': node.latest_map_meta,
                                'image': node.latest_map_img_b64,
                            }
                    self.send_json(data)

                elif parsed.path == '/api/maps':
                    maps = list_saved_maps(node.maps_dir)
                    with node.lock:
                        cur = node.current_map_name
                    self.send_json({'maps': maps, 'current_map': cur})

                elif parsed.path == '/api/maps/preview':
                    qs = parse_qs(parsed.query)
                    raw_name = (qs.get('name') or [''])[0]
                    safe_name = sanitize_map_name(raw_name)
                    if not safe_name:
                        self.send_json(
                            {'success': False, 'message': 'Invalid map name (use only letters, numbers, - or _)'},
                            status=400,
                        )
                        return
                    meta, image = load_saved_map_preview(safe_name, node.maps_dir)
                    if meta is None or image is None:
                        self.send_json(
                            {'success': False, 'message': f'Saved map "{safe_name}" not found'},
                            status=404,
                        )
                        return
                    places = load_places(safe_name, node.maps_dir)
                    self.send_json({
                        'success': True,
                        'name': safe_name,
                        'meta': meta,
                        'image': image,
                        'places': places,
                    })

                elif parsed.path == '/api/places':
                    with node.lock:
                        cur = node.current_map_name
                    places = load_places(cur, node.maps_dir)
                    self.send_json({'places': places, 'map_name': cur})

                elif parsed.path == '/manifest.json':
                    self._serve_static_file(os.path.join(web_dir, 'manifest.json'), 'application/manifest+json')

                elif parsed.path == '/sw.js':
                    self._serve_static_file(
                        os.path.join(web_dir, 'sw.js'),
                        'application/javascript; charset=utf-8',
                        extra_headers={'Service-Worker-Allowed': '/'},
                    )

                else:
                    super().do_GET()

            def _serve_static_file(self, filepath, content_type, extra_headers=None):
                if not os.path.isfile(filepath):
                    self.send_error(404, 'File not found')
                    return
                with open(filepath, 'rb') as fh:
                    raw = fh.read()
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(raw)))
                self.send_header('Cache-Control', 'no-cache')
                if extra_headers:
                    for hk, hv in extra_headers.items():
                        self.send_header(hk, hv)
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                parsed = urlparse(self.path)
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                except (ValueError, TypeError):
                    self.send_json({'success': False, 'message': 'Invalid Content-Length header'}, status=400)
                    return
                if length < 0 or length > MAX_POST_BODY_BYTES:
                    self.send_json({'success': False, 'message': 'Invalid request body size'}, status=400)
                    return

                body = self.rfile.read(length).decode('utf-8', errors='replace') if length > 0 else '{}'
                try:
                    data = json.loads(body) if body.strip() else {}
                    if not isinstance(data, dict):
                        data = {}
                except Exception:
                    data = {}

                # Optional PIN check (always allow /api/stop without auth for emergency safety)
                if node.auth_pin and parsed.path != '/api/stop':
                    supplied = str(self.headers.get('X-AMRIL-Pin') or data.get('pin') or '').strip()
                    if supplied != node.auth_pin:
                        self.send_json({'success': False, 'message': 'Unauthorized: valid PIN required'}, status=401)
                        return

                if parsed.path == '/api/mode':
                    new_mode = data.get('mode', 'navigation')
                    with node.lock:
                        node.mode = new_mode
                    self.send_json({'success': True, 'mode': node.mode})

                elif parsed.path == '/api/drive':
                    lin = data.get('linear', 0.0)
                    ang = data.get('angular', 0.0)
                    node.set_manual_drive(lin, ang)
                    self.send_json({'success': True})

                elif parsed.path == '/api/stop':
                    node.stop_all()
                    self.send_json({'success': True, 'message': 'Rover stopped (E-STOP engaged)'})

                elif parsed.path == '/api/clear_fault':
                    if node.clear_fault_client.service_is_ready():
                        node.clear_fault_client.call_async(Trigger.Request())
                    with node.lock:
                        node.latched_fault = False
                        node._estop_zero_pulses = 0
                    try:
                        node.estop_pub.publish(_make_bool_msg(False))
                    except Exception:
                        pass
                    self.send_json({'success': True, 'message': 'Fault & E-STOP latch cleared'})

                elif parsed.path == '/api/maps/load':
                    raw_name = data.get('name', '')
                    _, status, payload = node.load_saved_map(raw_name)
                    self.send_json(payload, status=status)

                elif parsed.path == '/api/navigate':
                    place_name = data.get('place')
                    if place_name:
                        places = load_places(node.current_map_name, node.maps_dir)
                        if place_name in places:
                            p = places[place_name]
                            ok, msg = node.navigate_to(p['x'], p['y'], p.get('yaw', 0.0), label=place_name)
                            self.send_json({'success': ok, 'message': msg})
                        else:
                            self.send_json({'success': False, 'message': f'Place {place_name} not found'})
                    else:
                        x = data.get('x')
                        y = data.get('y')
                        yaw = data.get('yaw', 0.0)
                        if x is not None and y is not None:
                            ok, msg = node.navigate_to(x, y, yaw, label='Target Point')
                            self.send_json({'success': ok, 'message': msg})
                        else:
                            self.send_json({'success': False, 'message': 'Coordinates missing'})

                elif parsed.path == '/api/initialpose':
                    x = data.get('x')
                    y = data.get('y')
                    yaw = data.get('yaw', 0.0)
                    if x is not None and y is not None:
                        ok, msg = node.set_start_position(x, y, yaw)
                        self.send_json({'success': ok, 'message': msg})
                    else:
                        self.send_json({'success': False, 'message': 'Missing coordinates'})

                elif parsed.path == '/api/places/save':
                    name = str(data.get('name', '')).strip()
                    if not name:
                        self.send_json({'success': False, 'message': 'Place name is required'})
                        return
                    with node.lock:
                        x = data.get('x', node.pose['x'])
                        y = data.get('y', node.pose['y'])
                        yaw = data.get('yaw', node.pose['yaw'])
                        cur_map = node.current_map_name
                    is_home = bool(data.get('is_home', False))
                    places = save_place(name, x, y, yaw, is_home, cur_map, node.maps_dir)
                    self.send_json({'success': True, 'places': places})

                elif parsed.path == '/api/places/delete':
                    name = data.get('name')
                    with node.lock:
                        cur_map = node.current_map_name
                    places = delete_place(name, cur_map, node.maps_dir)
                    self.send_json({'success': True, 'places': places})

                elif parsed.path == '/api/area':
                    action = data.get('action', 'free_spot')
                    rect = data.get('rect')  # [min_x, min_y, max_x, max_y]
                    if not rect or len(rect) != 4:
                        self.send_json({'success': False, 'message': 'Invalid rectangle coordinates'})
                        return
                    if action == 'free_spot':
                        ok, msg = node.navigate_area_free_spot(rect)
                    else:
                        ok, msg = node.navigate_area_perimeter(rect)
                    self.send_json({'success': ok, 'message': msg})

                elif parsed.path == '/api/delivery/start':
                    sa = data.get('station_a')
                    sb = data.get('station_b')
                    ok, msg = node.start_delivery(sa, sb)
                    self.send_json({'success': ok, 'message': msg, 'delivery': node.delivery_state})

                elif parsed.path == '/api/delivery/confirm':
                    ok, msg = node.confirm_delivery_pickup()
                    self.send_json({'success': ok, 'message': msg, 'delivery': node.delivery_state})

                elif parsed.path == '/api/save_map':
                    raw_name = data.get('name', 'room')
                    name = sanitize_map_name(raw_name if raw_name else 'room')
                    if name is None:
                        self.send_json(
                            {'success': False, 'message': 'Invalid map name (use only letters, numbers, - or _)'},
                            status=400,
                        )
                        return
                    full_path = os.path.join(node.maps_dir, name)
                    cmd = ['ros2', 'run', 'nav2_map_server', 'map_saver_cli', '-f', full_path]
                    try:
                        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
                        if res.returncode == 0:
                            with node.lock:
                                node.current_map_name = name
                            self.send_json({'success': True, 'message': f'Map saved as {name}', 'name': name})
                        else:
                            self.send_json({'success': False, 'message': res.stderr or 'Map saver failed'})
                    except Exception as e:
                        self.send_json({'success': False, 'message': str(e)})

                else:
                    self.send_error(404, 'Endpoint not found')

            def send_json(self, payload, status=200):
                raw = json.dumps(payload).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
                self.send_header('Pragma', 'no-cache')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(('0.0.0.0', self.web_port), DashboardHandler)
        self.web_port = self.httpd.server_address[1]

        t = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        t.start()

    def get_full_status(self):
        with self.lock:
            home = get_home_place(self.current_map_name, self.maps_dir)
            return {
                'mode': self.mode,
                'pose': dict(self.pose),
                'pose_history': list(self.pose_history),
                'planned_path': list(self.latest_plan),
                'plan': list(self.latest_plan),
                'distance_remaining': self.distance_remaining,
                'goal_status': self.goal_status_text,
                'target_name': self.active_target_name,
                'active_target': self.active_target_name,
                'current_map': self.current_map_name,
                'map_version': self.map_version,
                'map_source': self.map_source,
                'home_place': home,
                'tof_obstacle': self.tof_triggered,
                'fault': getattr(self, 'latched_fault', False),
                'nav_ready': bool(self.nav_client.server_is_ready()),
                'delivery': dict(self.delivery_state),
            }


# Backwards-friendly alias
DashboardNodeV2 = DashboardNodeV12


def main():
    rclpy.init()
    node = DashboardNodeV12()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.stop_all()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
