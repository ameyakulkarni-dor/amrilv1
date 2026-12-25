"""base_driver_v1_2.py — ROS 2 hardware interface node for AMRIL V1.2.
Improvements over V2:
- Handshake-verified, read-only ESP32 port discovery & auto-reconnect (Hiccup #3):
  never writes a single byte until 'READY' or 'E,...' telemetry is verified, so
  YDLIDAR X2 is never corrupted even if USB ports swap or ESP32 replugs.
- Reliable E-STOP (Hiccup #4): subscribes to /emergency_stop (std_msgs/Bool) and
  exposes /emergency_stop service (std_srvs/Trigger), immediately sends 'S\\n' +
  'D,0.000,0.000\\n' and latches zero output for estop_guard_sec ignoring stale /cmd_vel.
- Non-blocking 50 Hz odom/TF publishing with velocity zeroing on disconnect/timeout
  so SLAM Toolbox never suffers TF starvation or phantom velocities (Hiccup #1).
"""
import math
import rclpy
import serial
from geometry_msgs.msg import Quaternion, TransformStamped, Twist
from nav_msgs.msg import Odometry
from rclpy.node import Node
from std_msgs.msg import Bool
from std_srvs.srv import Trigger
from tf2_ros import TransformBroadcaster

from amr_base_v1_2.base_core_v1_2 import (
    OdomIntegrator,
    candidate_esp32_ports,
    parse_line,
    wheel_targets,
)


class BaseDriverV1_2(Node):
    STATE_DISCONNECTED = 'DISCONNECTED'
    STATE_PROBING = 'PROBING'
    STATE_CONNECTED = 'CONNECTED'

    def __init__(self):
        super().__init__('base_driver_v1_2')
        d = self.declare_parameter
        d('port', '/dev/amril_esp32')
        d('baud', 115200)
        # Hardware: 100mm diameter wheels x 40mm wide
        d('wheel_diameter', 0.100)      # m
        d('track', 0.20)                # m, between wheel contact patches
        d('ticks_per_rev', 1000.0)      # encoder counts per wheel revolution (4x)
        d('max_tps', 1600.0)            # ticks/s at 100% duty
        d('min_duty', 0.45)
        d('kp', 0.8)
        d('ki', 2.0)
        d('kd', 0.0)
        d('enc_sign_left', 1)
        d('enc_sign_right', 1)
        d('open_loop', True)
        d('auto_scan_ports', True)
        d('auto_reconnect', True)
        d('exclude_ports', ['/dev/amril_lidar'])
        d('probe_duration_sec', 0.55)
        d('reconnect_interval_sec', 1.5)
        d('telemetry_timeout_sec', 3.0)
        d('estop_guard_sec', 1.5)
        d('cmd_timeout', 0.4)
        d('send_hz', 20.0)
        d('odom_frame', 'odom')
        d('base_frame', 'base_link')
        d('publish_tf', True)

        gp = lambda n: self.get_parameter(n).value

        self.wd, self.track = float(gp('wheel_diameter')), float(gp('track'))
        self.tpr, self.max_tps = float(gp('ticks_per_rev')), float(gp('max_tps'))
        self.min_duty = float(gp('min_duty'))
        self.open_loop = bool(gp('open_loop'))
        self.cfg = 'P,{:.4f},{:.4f},{:.4f},{:.1f},{:.3f},{:d},{:d}\n'.format(
            float(gp('kp')), float(gp('ki')), float(gp('kd')), self.max_tps,
            float(gp('min_duty')), int(gp('enc_sign_left')), int(gp('enc_sign_right')))
        self.odom = OdomIntegrator(self.tpr, self.wd, self.track,
                                   int(gp('enc_sign_left')), int(gp('enc_sign_right')))
        self.timeout = float(gp('cmd_timeout'))
        self.odom_frame, self.base_frame = str(gp('odom_frame')), str(gp('base_frame'))
        self.publish_tf = bool(gp('publish_tf'))

        self.preferred_port = str(gp('port'))
        self.port = self.preferred_port
        self.baud = int(gp('baud'))
        self.auto_scan_ports = bool(gp('auto_scan_ports'))
        self.auto_reconnect = bool(gp('auto_reconnect'))
        raw_exclude = gp('exclude_ports')
        self.exclude_ports = list(raw_exclude) if isinstance(raw_exclude, (list, tuple)) else []
        self.probe_duration_sec = float(gp('probe_duration_sec'))
        self.reconnect_interval_sec = float(gp('reconnect_interval_sec'))
        self.telemetry_timeout_sec = float(gp('telemetry_timeout_sec'))
        self.estop_guard_sec = float(gp('estop_guard_sec'))

        # Serial & discovery state machine (non-blocking)
        self.conn_state = self.STATE_DISCONNECTED
        self.ser = None
        self.buf = b''
        self.probe_ser = None
        self.probe_port = None
        self.probe_buf = b''
        self.probe_start_t = 0.0
        self.last_rx_t = 0.0
        self.next_connect_t = 0.0
        self.candidate_ports = []
        self.candidate_idx = 0

        # Motion & safety state
        self.lin = 0.0
        self.ang = 0.0
        self.cmd_t = None
        self.fault = False
        self.tof_obstacle = False
        self.last_cfg = -1e9
        self.estop_active = False
        self.estop_until = 0.0

        # ROS interfaces
        self.odom_pub = self.create_publisher(Odometry, 'odom', 10)
        self.tof_pub = self.create_publisher(Bool, 'tof_obstacle', 10)
        self.fault_pub = self.create_publisher(Bool, 'fault', 10)
        self.connected_pub = self.create_publisher(Bool, 'esp32_connected', 10)
        self.tf_br = TransformBroadcaster(self)

        self.create_subscription(Twist, 'cmd_vel', self.on_cmd, 10)
        self.create_subscription(Bool, 'emergency_stop', self.on_estop_msg, 10)
        self.create_service(Trigger, 'clear_fault', self.on_clear_fault)
        self.create_service(Trigger, 'emergency_stop', self.on_estop_srv)

        # Kick off first non-blocking read-only probe immediately
        self._start_next_probe()

        self.create_timer(0.01, self.read_serial)
        self.create_timer(1.0 / float(gp('send_hz')), self.send_cmd)
        # Dedicated 50 Hz timer: ensures odom->base_link TF is ALWAYS alive & unblocked
        self.create_timer(0.02, self.publish_odom)
        self.get_logger().info(
            f"base_driver_v1_2 initialized (preferred={self.preferred_port} @ {self.baud}, "
            f"auto_scan={self.auto_scan_ports}, probe={self.probe_duration_sec:.2f}s)"
        )

    def now(self):
        return self.get_clock().now().nanoseconds * 1e-9

    def _publish_connected(self, is_conn):
        msg = Bool()
        msg.data = bool(is_conn)
        self.connected_pub.publish(msg)

    def _refresh_candidates(self):
        self.candidate_ports = candidate_esp32_ports(
            self.preferred_port,
            auto_scan=self.auto_scan_ports,
            exclude_ports=self.exclude_ports,
        )
        self.candidate_idx = 0

    def _close_probe(self):
        if self.probe_ser is not None:
            try:
                self.probe_ser.close()
            except Exception:
                pass
        self.probe_ser = None
        self.probe_port = None
        self.probe_buf = b''

    def _disconnect(self, reason, backoff=None):
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None
        self.buf = b''
        self._close_probe()
        self.conn_state = self.STATE_DISCONNECTED
        self.odom.rebaseline()
        self._publish_connected(False)
        wait_s = self.reconnect_interval_sec if backoff is None else float(backoff)
        self.next_connect_t = self.now() + wait_s
        self.get_logger().warn(reason, throttle_duration_sec=3.0)

    def _start_next_probe(self):
        """Opens the next candidate serial port in STRICT READ-ONLY mode (zero bytes written)."""
        t = self.now()
        if t < self.next_connect_t:
            return
        if not self.candidate_ports or self.candidate_idx >= len(self.candidate_ports):
            self._refresh_candidates()
            if not self.candidate_ports:
                self.next_connect_t = t + self.reconnect_interval_sec
                self.get_logger().warn(
                    f"No candidate ESP32 serial ports found (preferred={self.preferred_port}). "
                    f"Retrying in {self.reconnect_interval_sec:.1f}s...",
                    throttle_duration_sec=5.0,
                )
                return

        target_port = self.candidate_ports[self.candidate_idx]
        self.candidate_idx += 1
        try:
            ser = serial.Serial(target_port, self.baud, timeout=0)
        except Exception as e:
            self.get_logger().warn(
                f"Could not open candidate port '{target_port}': {e}",
                throttle_duration_sec=3.0,
            )
            if self.candidate_idx >= len(self.candidate_ports):
                self.next_connect_t = t + self.reconnect_interval_sec
            return

        # Enter READ-ONLY verification probe; NEVER write before handshake is verified
        self.probe_ser = ser
        self.probe_port = target_port
        self.probe_buf = b''
        self.probe_start_t = t
        self.conn_state = self.STATE_PROBING
        self.get_logger().info(
            f"Probing '{target_port}' in read-only mode for ESP32 telemetry...",
            throttle_duration_sec=3.0,
        )

    def _promote_probed_port(self, verified_msgs):
        """Promotes a handshake-verified probed port to the active ESP32 connection."""
        t = self.now()
        self.ser = self.probe_ser
        self.port = self.probe_port
        self.buf = self.probe_buf
        self.probe_ser = None
        self.probe_port = None
        self.probe_buf = b''
        self.conn_state = self.STATE_CONNECTED
        self.last_rx_t = t
        self.odom.rebaseline()
        self._publish_connected(True)
        self.get_logger().info(f"Verified & connected to ESP32 on {self.port} @ {self.baud}")

        # Now safe to write configuration & clear any stale boot fault
        self.write('C\n')
        self.write(self.cfg)
        self.last_cfg = t

        for msg in verified_msgs:
            self._handle_parsed_msg(msg)

    def write(self, text):
        if self.conn_state != self.STATE_CONNECTED or self.ser is None:
            return
        try:
            self.ser.write(text.encode())
        except serial.SerialException as e:
            self._disconnect(f"Serial write failed on {self.port}: {e}. Reconnecting...", backoff=0.5)

    # ---- E-STOP & Command Handling ----

    def engage_estop(self, source='unknown'):
        t = self.now()
        self.estop_active = True
        self.estop_until = t + self.estop_guard_sec
        self.lin = 0.0
        self.ang = 0.0
        self.cmd_t = None
        # Hardware-level instant stop (bypasses PWM ramp on ESP32 v1.2) + redundant zero duty
        self.write('S\n')
        self.write('D,0.000,0.000\n')
        self.get_logger().warn(
            f"E-STOP engaged ({source}): sent S + D,0,0; latching zero for {self.estop_guard_sec:.2f}s"
        )

    def release_estop(self, source='unknown'):
        if self.estop_active:
            self.estop_active = False
            self.estop_until = 0.0
            self.get_logger().info(f"E-STOP released ({source})")

    def on_estop_msg(self, msg):
        if bool(msg.data):
            self.engage_estop('topic:/emergency_stop')
        else:
            self.release_estop('topic:/emergency_stop')

    def on_estop_srv(self, request, response):
        self.engage_estop('service:/emergency_stop')
        response.success = True
        response.message = 'E-STOP engaged'
        return response

    def on_cmd(self, msg):
        t = self.now()
        if self.estop_active:
            if t < self.estop_until:
                # Ignore stale/in-flight /cmd_vel from Nav2 or D-pad during guard window
                return
            self.release_estop('guard_expired')

        self.lin, self.ang = float(msg.linear.x), float(msg.angular.z)
        self.cmd_t = t
        # Auto-clear any latched fault if motion is requested
        if self.fault and (abs(self.lin) > 0.01 or abs(self.ang) > 0.01):
            self.write('C\n')
            self.fault = False
            self.get_logger().info('Auto-cleared latched ESP32 fault on incoming cmd_vel')

    def on_clear_fault(self, request, response):
        self.release_estop('service:/clear_fault')
        self.write('C\n')
        self.fault = False
        response.success, response.message = True, 'fault and e-stop cleared'
        return response

    def _tps_to_duty(self, tps):
        if abs(tps) < 2.0:
            return 0.0
        frac = min(1.0, abs(tps) / self.max_tps)
        duty = self.min_duty + (1.0 - self.min_duty) * frac
        return min(1.0, duty) if tps >= 0 else -min(1.0, duty)

    def send_cmd(self):
        if self.conn_state != self.STATE_CONNECTED or self.ser is None:
            return
        t = self.now()
        if self.estop_active:
            if t < self.estop_until:
                self.write('S\n')
                return
            self.release_estop('guard_expired')

        if t - self.last_cfg > 2.0:
            self.write(self.cfg)
            self.last_cfg = t

        if self.cmd_t is None or t - self.cmd_t > self.timeout:
            if self.open_loop:
                self.write('D,0.000,0.000\n')
            else:
                self.write('V,0.0,0.0\n')
        else:
            left, right = wheel_targets(self.lin, self.ang, self.track, self.wd,
                                        self.tpr, self.max_tps)
            if self.open_loop:
                duty_l = self._tps_to_duty(left)
                duty_r = self._tps_to_duty(right)
                self.write(f'D,{duty_l:.3f},{duty_r:.3f}\n')
            else:
                self.write(f'V,{left:.1f},{right:.1f}\n')

    # ---- Serial Polling & Handshake Verification ----

    def _handle_parsed_msg(self, msg):
        if msg[0] == 'READY':
            self.get_logger().info('ESP32 V1.2 ready')
            self.odom.rebaseline()
            self.write(self.cfg)
            self.last_cfg = self.now()
            return

        _, l, r, ms, fault, tof = msg
        if fault and not self.fault:
            self.get_logger().error(
                'ESP32 FAULT: wheel driven hard but not moving (or wrong way). '
                'Call: ros2 service call /clear_fault std_srvs/srv/Trigger'
            )
        if tof and not self.tof_obstacle:
            self.get_logger().warn('ToF obstacle sensor triggered: motors inhibited on ESP32')
        self.fault = fault
        self.tof_obstacle = tof

        tof_msg = Bool()
        tof_msg.data = bool(tof)
        self.tof_pub.publish(tof_msg)

        fault_msg = Bool()
        fault_msg.data = bool(fault)
        self.fault_pub.publish(fault_msg)

        self.get_logger().info(f'ESP32: L_ticks={l}, R_ticks={r}, fault={fault}', throttle_duration_sec=3.0)
        self.odom.update(l, r, ms)

    def read_serial(self):
        t = self.now()

        if self.conn_state == self.STATE_DISCONNECTED:
            if self.auto_reconnect:
                self._start_next_probe()
            return

        if self.conn_state == self.STATE_PROBING:
            try:
                n = getattr(self.probe_ser, 'in_waiting', 0)
                if n > 0:
                    data = self.probe_ser.read(min(int(n), 512))
                    if data:
                        self.probe_buf += data
                        *lines, self.probe_buf = self.probe_buf.split(b'\n')
                        if len(self.probe_buf) > 512:
                            self.probe_buf = b''
                        verified = []
                        for raw in lines:
                            msg = parse_line(raw.decode(errors='ignore'))
                            if msg is not None:
                                verified.append(msg)
                        if verified:
                            self._promote_probed_port(verified)
                            return
            except serial.SerialException as e:
                self.get_logger().warn(f"Probe read error on '{self.probe_port}': {e}", throttle_duration_sec=3.0)
                self._close_probe()
                self.conn_state = self.STATE_DISCONNECTED
                if self.candidate_idx >= len(self.candidate_ports):
                    self.next_connect_t = t + self.reconnect_interval_sec
                return

            if t - self.probe_start_t >= self.probe_duration_sec:
                self.get_logger().info(
                    f"Port '{self.probe_port}' did not emit ESP32 telemetry within "
                    f"{self.probe_duration_sec:.2f}s (skipped safely without writing).",
                    throttle_duration_sec=3.0,
                )
                self._close_probe()
                self.conn_state = self.STATE_DISCONNECTED
                if self.candidate_idx >= len(self.candidate_ports):
                    self.next_connect_t = t + self.reconnect_interval_sec
            return

        # STATE_CONNECTED
        try:
            n = getattr(self.ser, 'in_waiting', 0)
            if n <= 0:
                if t - self.last_rx_t > self.telemetry_timeout_sec:
                    self._disconnect(
                        f"ESP32 telemetry timeout on {self.port} (>{self.telemetry_timeout_sec:.1f}s silent). "
                        "Re-scanning ports...",
                        backoff=0.5,
                    )
                return
            data = self.ser.read(min(int(n), 512))
        except serial.SerialException as e:
            self._disconnect(f"Serial read failed on {self.port}: {e}. Re-scanning ports...", backoff=0.5)
            return

        if not data:
            return
        self.buf += data
        *lines, self.buf = self.buf.split(b'\n')
        if len(self.buf) > 512:
            self.buf = b''
        for raw in lines:
            msg = parse_line(raw.decode(errors='ignore'))
            if msg is None:
                continue
            self.last_rx_t = t
            self._handle_parsed_msg(msg)

    def publish_odom(self):
        o = self.odom
        stamp = self.get_clock().now().to_msg()
        q = Quaternion(x=0.0, y=0.0, z=math.sin(o.th / 2.0), w=math.cos(o.th / 2.0))
        msg = Odometry()
        msg.header.stamp = stamp
        msg.header.frame_id = self.odom_frame
        msg.child_frame_id = self.base_frame
        msg.pose.pose.position.x = float(o.x)
        msg.pose.pose.position.y = float(o.y)
        msg.pose.pose.position.z = 0.0
        msg.pose.pose.orientation = q
        msg.twist.twist.linear.x = float(o.v)
        msg.twist.twist.angular.z = float(o.w)
        pc = [0.0] * 36
        pc[0] = pc[7] = 0.02
        pc[14] = pc[21] = pc[28] = 1e6
        pc[35] = 0.05
        tc = [0.0] * 36
        tc[0] = tc[7] = 0.02
        tc[14] = tc[21] = tc[28] = 1e6
        tc[35] = 0.05
        msg.pose.covariance = pc
        msg.twist.covariance = tc
        self.odom_pub.publish(msg)
        if self.publish_tf:
            tf = TransformStamped()
            tf.header.stamp = stamp
            tf.header.frame_id = self.odom_frame
            tf.child_frame_id = self.base_frame
            tf.transform.translation.x = float(o.x)
            tf.transform.translation.y = float(o.y)
            tf.transform.translation.z = 0.0
            tf.transform.rotation = q
            self.tf_br.sendTransform(tf)


def main():
    rclpy.init()
    node = BaseDriverV1_2()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            node.write('S\n')
            node.write('D,0.000,0.000\n')
        except Exception:
            pass
        node._close_probe()
        if hasattr(node, 'ser') and node.ser is not None:
            try:
                node.ser.close()
            except Exception:
                pass
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
