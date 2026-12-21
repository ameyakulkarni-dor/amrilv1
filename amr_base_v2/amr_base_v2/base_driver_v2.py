"""base_driver_v2.py — ROS 2 hardware interface node for the AMR.
/cmd_vel -> wheel speed targets for the ESP32;
encoder ticks -> /odom and odom->base_link TF;
ToF obstacle sensor telemetry -> /tof_obstacle.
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

from amr_base_v2.base_core_v2 import OdomIntegrator, parse_line, wheel_targets


class BaseDriverV2(Node):
    def __init__(self):
        super().__init__('base_driver_v2')
        d = self.declare_parameter
        d('port', '/dev/ttyUSB0')
        d('baud', 115200)
        # Hardware: 100mm diameter wheels x 40mm wide
        d('wheel_diameter', 0.100)      # m
        d('track', 0.20)                # m, between wheel contact patches
        d('ticks_per_rev', 1000.0)      # encoder counts per wheel revolution (4x)
        d('max_tps', 2000.0)            # ticks/s at 100% duty
        d('min_duty', 0.45)
        d('kp', 0.8)
        d('ki', 2.0)
        d('kd', 0.0)
        d('enc_sign_left', 1)
        d('enc_sign_right', 1)
        d('open_loop', True)
        d('auto_scan_ports', False)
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
        self.odom_frame, self.base_frame = gp('odom_frame'), gp('base_frame')
        self.publish_tf = gp('publish_tf')

        self.port = str(gp('port'))
        self.baud = int(gp('baud'))
        self.ser = None
        self.buf = b''
        self.lin = self.ang = 0.0
        self.cmd_t = None
        self.fault = False
        self.tof_obstacle = False
        self.last_cfg = -1e9

        self.auto_scan_ports = bool(gp('auto_scan_ports'))
        if self.auto_scan_ports:
            candidate_ports = []
            for p in [self.port, '/dev/ttyUSB1', '/dev/ttyUSB0', '/dev/ttyACM0', '/dev/ttyACM1']:
                if p and p not in candidate_ports:
                    candidate_ports.append(p)
        else:
            # Stay strictly on configured port so we never collide with YDLIDAR X2
            candidate_ports = [self.port]
        self.candidate_ports = candidate_ports
        self.candidate_idx = 0

        self.odom_pub = self.create_publisher(Odometry, 'odom', 10)
        self.tof_pub = self.create_publisher(Bool, 'tof_obstacle', 10)
        self.fault_pub = self.create_publisher(Bool, 'fault', 10)
        self.tf_br = TransformBroadcaster(self)

        self.create_subscription(Twist, 'cmd_vel', self.on_cmd, 10)
        self.create_service(Trigger, 'clear_fault', self.on_clear_fault)

        # Connect to serial (non-blocking retry if not ready)
        self.try_connect()

        self.create_timer(0.01, self.read_serial)
        self.create_timer(1.0 / float(gp('send_hz')), self.send_cmd)
        # Dedicated 50 Hz timer: ensures odom->base_link TF is ALWAYS alive from startup
        self.create_timer(0.02, self.publish_odom)
        self.get_logger().info(f"base_driver_v2 initialized for {self.port} @ {self.baud}")

    def try_connect(self):
        target_port = self.candidate_ports[self.candidate_idx]
        try:
            self.ser = serial.Serial(target_port, self.baud, timeout=0)
            self.port = target_port
            self.get_logger().info(f"Connected to ESP32 on {self.port} @ {self.baud}")
            self.write('C\n')  # Clear any latched fault on boot/connect
            return True
        except Exception as e:
            self.get_logger().warn(
                f"Could not open ESP32 port '{target_port}': {e}. Retrying candidate ports in background...",
                throttle_duration_sec=3.0
            )
            self.ser = None
            self._switch_to_next_port()
            return False

    def _switch_to_next_port(self):
        if len(self.candidate_ports) > 1:
            self.candidate_idx = (self.candidate_idx + 1) % len(self.candidate_ports)
            self.port = self.candidate_ports[self.candidate_idx]

    def now(self):
        return self.get_clock().now().nanoseconds * 1e-9

    def write(self, text):
        if self.ser is None:
            return
        try:
            self.ser.write(text.encode())
        except serial.SerialException as e:
            self.get_logger().error(f'serial write failed: {e}', throttle_duration_sec=2.0)
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None

    def on_cmd(self, msg):
        self.lin, self.ang = msg.linear.x, msg.angular.z
        self.cmd_t = self.now()
        # Auto-clear any latched fault if motion is requested
        if self.fault and (abs(self.lin) > 0.01 or abs(self.ang) > 0.01):
            self.write('C\n')
            self.fault = False
            self.get_logger().info('Auto-cleared latched ESP32 fault on incoming cmd_vel')

    def on_clear_fault(self, request, response):
        self.write('C\n')
        self.fault = False
        response.success, response.message = True, 'fault cleared'
        return response

    def _tps_to_duty(self, tps):
        if abs(tps) < 2.0:
            return 0.0
        frac = min(1.0, abs(tps) / self.max_tps)
        duty = self.min_duty + (1.0 - self.min_duty) * frac
        return min(1.0, duty) if tps >= 0 else -min(1.0, duty)

    def send_cmd(self):
        t = self.now()
        if t - self.last_cfg > 2.0:
            self.write(self.cfg)
            self.last_cfg = t
        if self.cmd_t is None or t - self.cmd_t > self.timeout:
            left = right = 0.0
            if self.open_loop:
                self.write('D,0.000,0.000\n')
            else:
                self.write('V,0.0,0.0\n')
        else:
            left, right = wheel_targets(self.lin, self.ang, self.track, self.wd,
                                        self.tpr, self.max_tps)
            if self.open_loop:
                # Direct robust feedforward duty: eliminates PID fighting and stall faults
                duty_l = self._tps_to_duty(left)
                duty_r = self._tps_to_duty(right)
                self.write(f'D,{duty_l:.3f},{duty_r:.3f}\n')
            else:
                self.write(f'V,{left:.1f},{right:.1f}\n')

    def read_serial(self):
        if self.ser is None:
            self.try_connect()
            return
        try:
            n = getattr(self.ser, 'in_waiting', 0)
            if n <= 0:
                return
            data = self.ser.read(min(n, 512))
        except serial.SerialException as e:
            self.get_logger().warn(
                f"serial read failed on {self.port}: {e} (checking alternative ports...)",
                throttle_duration_sec=3.0
            )
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
            self._switch_to_next_port()
            return
        if not data:
            return
        self.buf += data
        *lines, self.buf = self.buf.split(b'\n')
        if len(self.buf) > 400:
            self.buf = b''
        for raw in lines:
            msg = parse_line(raw.decode(errors='ignore'))
            if msg is None:
                continue
            if msg[0] == 'READY':
                self.get_logger().info('ESP32 V2 ready')
                self.odom.rebaseline()
                self.write(self.cfg)
                self.last_cfg = self.now()
            else:
                _, l, r, ms, fault, tof = msg
                if fault and not self.fault:
                    self.get_logger().error('ESP32 FAULT: wheel driven hard but not moving (or wrong way). '
                                            'Call: ros2 service call /clear_fault std_srvs/srv/Trigger')
                if tof and not self.tof_obstacle:
                    self.get_logger().warn('ToF obstacle sensor triggered: motors inhibited on ESP32')
                self.fault = fault
                self.tof_obstacle = tof

                # Publish ToF status & Fault status
                tof_msg = Bool()
                tof_msg.data = bool(tof)
                self.tof_pub.publish(tof_msg)

                fault_msg = Bool()
                fault_msg.data = bool(fault)
                self.fault_pub.publish(fault_msg)

                self.get_logger().info(f'ESP32: L_ticks={l}, R_ticks={r}, fault={fault}', throttle_duration_sec=3.0)

                self.odom.update(l, r, ms)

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
    node = BaseDriverV2()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            node.write('V,0,0\n')
        except Exception:
            pass
        if hasattr(node, 'ser') and node.ser is not None:
            try:
                node.ser.close()
            except Exception:
                pass
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
