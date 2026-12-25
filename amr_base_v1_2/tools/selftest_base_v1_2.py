#!/usr/bin/env python3
"""Offline unit test of AMRIL V1.2 base logic & hardware driver:
   - Serial telemetry parsing (5-field V1, 6-field V2/V1.2 with ToF flag, READY)
   - Kinematics wheel targets with 100mm wheels and turning radius preservation
   - Odometry integration (straight, arc, 360 spin, rebaseline, dt>0.5 zeroing, millis wrap)
   - Handshake-safe read-only ESP32 port discovery (Hiccup #3: writes ZERO bytes during probe)
   - Real BaseDriverV1_2 state machine (DISCONNECTED->PROBING->CONNECTED, telemetry timeout)
   - Real BaseDriverV1_2 E-STOP contract (Hiccup #4: /emergency_stop topic+service, S\\n + D,0,0, guard latch)
   Run:
     python3 tools/selftest_base_v1_2.py
"""
import math
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from amr_base_v1_2.base_core_v1_2 import (  # noqa: E402
    OdomIntegrator,
    candidate_esp32_ports,
    is_esp32_signature,
    parse_line,
    probe_esp32_port,
    ticks_per_metre,
    wheel_targets,
)

ok_all = True


def check(name, cond, info=''):
    global ok_all
    ok_all &= bool(cond)
    print(f'[{"PASS" if cond else "FAIL"}] {name} {info}')


# Hardware parameters (100 mm wheels x 40 mm, 0.20 m track)
TPR, D, TRACK = 1000.0, 0.100, 0.20
TPM = ticks_per_metre(TPR, D)

# 1. Parsing & signature tests
check('parse 5-field E line (V1 backward compatibility)',
      parse_line('E,120,-45,5000,0\n') == ('E', 120, -45, 5000, False, False))
check('parse 6-field E line with ToF clear',
      parse_line('E,120,-45,5000,0,0\n') == ('E', 120, -45, 5000, False, False))
check('parse 6-field E line with ToF triggered',
      parse_line('E,120,-45,5000,0,1\n') == ('E', 120, -45, 5000, False, True))
check('parse fault flag',
      parse_line('E,1,2,3,1,0') == ('E', 1, 2, 3, True, False))
check('parse READY line',
      parse_line('READY\r\n') == ('READY',))
check('is_esp32_signature accepts READY and E, rejects garbage',
      is_esp32_signature('READY\n') and is_esp32_signature('E,0,0,100,0,0\n')
      and not is_esp32_signature('\xaa\x55\x00\xff') and not is_esp32_signature('hello'))
check('reject invalid/short lines',
      parse_line('E,1,2') is None and parse_line('E,a,b,c,d') is None and parse_line('hello') is None)

# 2. Wheel kinematics targets
l, r = wheel_targets(0.2, 0.0, TRACK, D, TPR, 2000.0)
check('straight: both wheels equal', abs(l - r) < 1e-9 and abs(l - 0.2 * TPM) < 1e-6, f'{l:.1f} ticks/s')

l, r = wheel_targets(0.0, 1.0, TRACK, D, TPR, 2000.0)
check('turn in place: equal and opposite', r > 0 > l and abs(r + l) < 1e-9)

l, r = wheel_targets(1.0, 0.5, TRACK, D, TPR, 2000.0)
check('overspeed scaled down with ratio kept', abs(max(abs(l), abs(r)) - 1900) < 1e-6 and r > l > 0)


# 3. Odometry simulation & velocity zeroing (Hiccup #1 fix)
def drive(odom, lin, ang, seconds, hz=50, ticks=None):
    tl_s, tr_s = wheel_targets(lin, ang, TRACK, D, TPR, 1e9)
    ms = ticks['ms']
    fl, fr = ticks['fl'], ticks['fr']
    for _ in range(int(seconds * hz)):
        ms += int(1000 / hz)
        fl += tl_s / hz
        fr += tr_s / hz
        odom.update(int(round(fl)), int(round(fr)), ms)
    ticks.update(ms=ms, fl=fl, fr=fr)


o = OdomIntegrator(TPR, D, TRACK)
st = {'ms': 1000, 'fl': 0.0, 'fr': 0.0}
drive(o, 0.2, 0.0, 5.0, ticks=st)
check('drive 1 m straight', abs(o.x - 1.0) < 0.005 and abs(o.y) < 0.005 and abs(o.th) < 0.01,
      f'x={o.x:.3f} y={o.y:.3f} th={o.th:.3f}')

# Gap dt > 0.5s must zero v and w (no phantom velocity!)
moved_gap = o.update(int(st['fl']) + 50, int(st['fr']) + 50, st['ms'] + 800)
check('dt > 0.5s zeroes phantom velocity', (not moved_gap) and o.v == 0.0 and o.w == 0.0,
      f'v={o.v}, w={o.w}')

o = OdomIntegrator(TPR, D, TRACK)
st = {'ms': 1000, 'fl': 0.0, 'fr': 0.0}
drive(o, 0.2, 0.5, 4.0, ticks=st)
rx, ry = 0.4 * math.sin(2.0), 0.4 * (1.0 - math.cos(2.0))
check('arc matches analytic pose', abs(o.x - rx) < 0.01 and abs(o.y - ry) < 0.01 and abs(o.th - 2.0) < 0.02,
      f'x={o.x:.3f} (exp {rx:.3f}) y={o.y:.3f} (exp {ry:.3f}) th={o.th:.3f}')

o = OdomIntegrator(TPR, D, TRACK)
st = {'ms': 1000, 'fl': 0.0, 'fr': 0.0}
drive(o, 0.0, 1.0, 2 * math.pi, ticks=st)
check('360 degree spin returns to start heading',
      abs(math.atan2(math.sin(o.th), math.cos(o.th))) < 0.03 and abs(o.x) < 0.01 and abs(o.y) < 0.01,
      f'th={o.th:.3f}')

o = OdomIntegrator(TPR, D, TRACK)
o.update(0, 0, 1000)
o.update(int(TPM), int(TPM), 1020)
x_before = o.x
o.rebaseline()
check('rebaseline zeroes velocity', o.v == 0.0 and o.w == 0.0)
o.update(0, 0, 50)
o.update(10, 10, 70)
check('ESP32 reboot rebaseline prevents pose jump', abs(o.x - x_before) < 0.01, f'x={o.x:.3f}')

o = OdomIntegrator(TPR, D, TRACK)
o.update(0, 0, 0xFFFFFFF0 & 0xFFFFFFFF)
moved = o.update(50, 50, 10)
check('millis() wrap-around handled correctly', moved and abs(o.x - 50 / TPM) < 1e-6)


# 4. Handshake-safe read-only serial port discovery (Hiccup #3)
fake_realpaths = {
    '/dev/amril_lidar': '/dev/ttyUSB0',
    '/dev/amril_esp32': '/dev/ttyUSB1',
    '/dev/ttyUSB0': '/dev/ttyUSB0',
    '/dev/ttyUSB1': '/dev/ttyUSB1',
    '/dev/ttyACM0': '/dev/ttyACM0',
}


def _fake_glob(pattern):
    if 'ttyUSB' in pattern:
        return ['/dev/ttyUSB0', '/dev/ttyUSB1']
    if 'ttyACM' in pattern:
        return ['/dev/ttyACM0']
    return []


cands = candidate_esp32_ports(
    '/dev/amril_esp32',
    auto_scan=True,
    exclude_ports=['/dev/amril_lidar'],
    glob_fn=_fake_glob,
    realpath_fn=lambda p: fake_realpaths.get(p, p),
)
check('candidate_esp32_ports skips LiDAR by symlink & realpath',
      '/dev/ttyUSB0' not in cands and '/dev/amril_lidar' not in cands, f'cands={cands}')
check('candidate_esp32_ports deduplicates symlink & realpath',
      cands == ['/dev/amril_esp32', '/dev/ttyACM0'], f'cands={cands}')


class _FakeSerial:
    def __init__(self, port, baud, rx_chunks=None):
        self.port = port
        self.baud = baud
        self._chunks = list(rx_chunks or [])
        self.written = []
        self.closed = False

    @property
    def in_waiting(self):
        return len(self._chunks[0]) if self._chunks else 0

    def read(self, n):
        if not self._chunks:
            return b''
        chunk = self._chunks.pop(0)
        if len(chunk) > n:
            self._chunks.insert(0, chunk[n:])
            return chunk[:n]
        return chunk

    def write(self, data):
        self.written.append(data)
        return len(data)

    def close(self):
        self.closed = True


# Virtual clock for instant deterministic probe tests
vclock = [0.0]


def _clock():
    return vclock[0]


def _sleep(dt):
    vclock[0] += dt


# Case 4a: YDLIDAR binary stream -> must reject, close, and write ZERO bytes
lidar_ser_holder = []


def _mk_lidar(port, baud, timeout=0):
    s = _FakeSerial(port, baud, rx_chunks=[b'\xaa\x55\x00\x28\x11\x22\n', b'\xaa\x55\x01\x02\n'])
    lidar_ser_holder.append(s)
    return s


ok_p, ser_p, _, msgs_p = probe_esp32_port('/dev/ttyUSB0', 115200, 0.3,
                                          serial_factory=_mk_lidar, clock=_clock, sleep_fn=_sleep)
check('probe_esp32_port rejects YDLIDAR binary garbage with 0 bytes written',
      (not ok_p) and ser_p is None and lidar_ser_holder[0].closed and len(lidar_ser_holder[0].written) == 0)

# Case 4b: Silent port -> must reject, close, and write ZERO bytes
silent_holder = []


def _mk_silent(port, baud, timeout=0):
    s = _FakeSerial(port, baud, rx_chunks=[])
    silent_holder.append(s)
    return s


ok_p, ser_p, _, _ = probe_esp32_port('/dev/ttyUSB2', 115200, 0.2,
                                     serial_factory=_mk_silent, clock=_clock, sleep_fn=_sleep)
check('probe_esp32_port rejects silent port with 0 bytes written',
      (not ok_p) and ser_p is None and silent_holder[0].closed and len(silent_holder[0].written) == 0)

# Case 4c: Valid ESP32 telemetry -> must accept, keep open, and write ZERO bytes during probe
esp_holder = []


def _mk_esp(port, baud, timeout=0):
    s = _FakeSerial(port, baud, rx_chunks=[b'E,10,20,1000,0,0\n'])
    esp_holder.append(s)
    return s


ok_p, ser_p, _, msgs_p = probe_esp32_port('/dev/ttyUSB1', 115200, 0.5,
                                          serial_factory=_mk_esp, clock=_clock, sleep_fn=_sleep)
check('probe_esp32_port verifies ESP32 E-line in read-only mode',
      ok_p and ser_p is esp_holder[0] and (not ser_p.closed)
      and len(ser_p.written) == 0 and len(msgs_p) == 1 and msgs_p[0][0] == 'E')


# 5. Real BaseDriverV1_2 node tests (ROS + pyserial stubbed offline)
class _FakeSerialException(Exception):
    pass


fake_clock_ns = [1_000_000_000]  # 1.0 s
opened_serials = {}
port_streams = {
    '/dev/ttyUSB0': [b'\xaa\x55\x00\x28\n'],       # YDLIDAR garbage
    '/dev/ttyUSB1': [b'READY\n', b'E,0,0,100,0,0\n'],  # Real ESP32
}


def _fake_serial_ctor(port, baud, timeout=0):
    if port not in port_streams:
        raise _FakeSerialException(f'No such port {port}')
    s = _FakeSerial(port, baud, rx_chunks=port_streams[port])
    opened_serials[port] = s
    return s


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

    class _FakeNode:
        def __init__(self, name):
            self._params = {}
        def declare_parameter(self, k, v):
            self._params[k] = v
        def get_parameter(self, k):
            return _FakeParam(self._params[k])
        def create_subscription(self, *a, **k): pass
        def create_publisher(self, *a, **k): return _FakePub()
        def create_service(self, *a, **k): pass
        def create_timer(self, *a, **k): pass
        def get_logger(self): return _FakeLogger()
        def get_clock(self):
            return types.SimpleNamespace(
                now=lambda: types.SimpleNamespace(nanoseconds=fake_clock_ns[0], to_msg=lambda: 0)
            )

    class _Twist:
        def __init__(self, lx=0.0, az=0.0):
            self.linear = types.SimpleNamespace(x=lx, y=0.0, z=0.0)
            self.angular = types.SimpleNamespace(x=0.0, y=0.0, z=az)

    class _Bool:
        def __init__(self, data=False):
            self.data = data

    class _Odom:
        def __init__(self):
            self.header = types.SimpleNamespace(stamp=0, frame_id='')
            self.child_frame_id = ''
            self.pose = types.SimpleNamespace(
                pose=types.SimpleNamespace(position=types.SimpleNamespace(x=0.0, y=0.0, z=0.0), orientation=None),
                covariance=[],
            )
            self.twist = types.SimpleNamespace(
                twist=types.SimpleNamespace(linear=types.SimpleNamespace(x=0.0), angular=types.SimpleNamespace(z=0.0)),
                covariance=[],
            )

    class _TF:
        def __init__(self):
            self.header = types.SimpleNamespace(stamp=0, frame_id='')
            self.child_frame_id = ''
            self.transform = types.SimpleNamespace(
                translation=types.SimpleNamespace(x=0.0, y=0.0, z=0.0), rotation=None
            )

    _mod('rclpy')
    _mod('rclpy.node', Node=_FakeNode)
    _mod('geometry_msgs')
    _mod('geometry_msgs.msg',
         Quaternion=lambda **kw: types.SimpleNamespace(**kw),
         TransformStamped=_TF,
         Twist=_Twist)
    _mod('nav_msgs')
    _mod('nav_msgs.msg', Odometry=_Odom)
    _mod('std_msgs')
    _mod('std_msgs.msg', Bool=_Bool)
    _mod('std_srvs')
    _mod('std_srvs.srv', Trigger=types.SimpleNamespace(Response=lambda: types.SimpleNamespace(success=False, message='')))
    _mod('tf2_ros', TransformBroadcaster=lambda node: types.SimpleNamespace(sendTransform=lambda tf: None))

# Stub serial module for BaseDriverV1_2 offline test
_serial_mod = types.ModuleType('serial')
_serial_mod.Serial = _fake_serial_ctor
_serial_mod.SerialException = _FakeSerialException
sys.modules['serial'] = _serial_mod

import amr_base_v1_2.base_driver_v1_2 as bd_mod  # noqa: E402
from std_msgs.msg import Bool as _RosBool  # noqa: E402
from geometry_msgs.msg import Twist as _RosTwist  # noqa: E402

# Patch candidate_esp32_ports inside base_driver_v1_2 to return our simulated ports
bd_mod.candidate_esp32_ports = lambda *a, **k: ['/dev/ttyUSB0', '/dev/ttyUSB1']


class _TestBaseDriver(bd_mod.BaseDriverV1_2):
    def declare_parameter(self, k, v):
        if k == 'probe_duration_sec':
            v = 0.5
        elif k == 'estop_guard_sec':
            v = 1.5
        elif k == 'telemetry_timeout_sec':
            v = 2.0
        super().declare_parameter(k, v)


drv = _TestBaseDriver()

# Should start probing /dev/ttyUSB0 (YDLIDAR garbage)
check('BaseDriverV1_2 starts probing first candidate',
      drv.conn_state == drv.STATE_PROBING and drv.probe_port == '/dev/ttyUSB0')

# Read YDLIDAR garbage -> must NOT promote and must NOT write anything
drv.read_serial()
fake_clock_ns[0] += 600_000_000  # +0.6s -> probe timeout
drv.read_serial()
check('BaseDriverV1_2 skips YDLIDAR port with ZERO bytes written',
      drv.conn_state == drv.STATE_DISCONNECTED and len(opened_serials['/dev/ttyUSB0'].written) == 0
      and opened_serials['/dev/ttyUSB0'].closed)

# Next tick probes /dev/ttyUSB1 (ESP32) and promotes on READY
drv.read_serial()
check('BaseDriverV1_2 moves to probing /dev/ttyUSB1',
      drv.conn_state == drv.STATE_PROBING and drv.probe_port == '/dev/ttyUSB1')
drv.read_serial()
check('BaseDriverV1_2 promotes verified ESP32 port and sends C + P cfg',
      drv.conn_state == drv.STATE_CONNECTED and drv.port == '/dev/ttyUSB1'
      and b'C\n' in opened_serials['/dev/ttyUSB1'].written
      and any(w.startswith(b'P,') for w in opened_serials['/dev/ttyUSB1'].written))

# Test E-STOP via /emergency_stop topic
esp_ser = opened_serials['/dev/ttyUSB1']
esp_ser.written.clear()
drv.on_estop_msg(_RosBool(data=True))
check('E-STOP topic immediately sends S\\n and D,0.000,0.000\\n',
      b'S\n' in esp_ser.written and b'D,0.000,0.000\n' in esp_ser.written and drv.estop_active)

# Stale /cmd_vel during estop_guard_sec MUST be ignored and send_cmd must emit S\n
esp_ser.written.clear()
drv.on_cmd(_RosTwist(lx=0.2, az=0.5))
drv.send_cmd()
check('E-STOP guard latches zero & ignores stale /cmd_vel',
      drv.lin == 0.0 and drv.ang == 0.0 and esp_ser.written == [b'S\n'])

# Explicit Bool(False) releases E-STOP immediately
drv.on_estop_msg(_RosBool(data=False))
check('E-STOP releases immediately on Bool(False)', not drv.estop_active)

# Fresh cmd_vel now drives motors again
esp_ser.written.clear()
drv.on_cmd(_RosTwist(lx=0.2, az=0.0))
drv.send_cmd()
check('cmd_vel resumes after E-STOP release',
      any(w.startswith(b'D,') and w != b'D,0.000,0.000\n' for w in esp_ser.written))

# Test E-STOP via /emergency_stop Trigger service + guard expiry
esp_ser.written.clear()
resp = types.SimpleNamespace(success=False, message='')
drv.on_estop_srv(None, resp)
check('E-STOP service engages latch and returns success',
      resp.success and drv.estop_active and b'S\n' in esp_ser.written)
fake_clock_ns[0] += 1_600_000_000  # +1.6s > 1.5s guard
drv.on_cmd(_RosTwist(lx=0.15, az=0.0))
check('E-STOP guard auto-clears after estop_guard_sec on fresh cmd',
      (not drv.estop_active) and abs(drv.lin - 0.15) < 1e-6)

# Drain remaining queued telemetry chunk so port is truly silent, then test telemetry timeout
drv.read_serial()
drv.odom.v = 0.25
drv.odom.w = 0.4
fake_clock_ns[0] += 3_000_000_000  # +3.0s > 2.0s telemetry_timeout_sec
drv.read_serial()
check('Telemetry timeout disconnects, zeroes odom velocity, and schedules rescan',
      drv.conn_state == drv.STATE_DISCONNECTED and drv.odom.v == 0.0 and drv.odom.w == 0.0)

print('\nAMRIL V1.2 BASE SELFTEST:', 'PASSED' if ok_all else 'FAILED')
sys.exit(0 if ok_all else 1)
