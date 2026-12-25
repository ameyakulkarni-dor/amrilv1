"""base_core_v1_2.py — Pure logic (no ROS): serial parsing, handshake-safe ESP32
port discovery, wheel targets, and odometry integration.
"""
import glob as _glob
import math
import os
import time


def parse_line(line):
    """Parses serial telemetry line from ESP32:
    - 'READY' -> ('READY',)
    - 'E,l,r,ms,fault' -> ('E', l, r, ms, fault_bool, False)
    - 'E,l,r,ms,fault,tof_stop' -> ('E', l, r, ms, fault_bool, tof_bool)
    - else -> None
    """
    line = line.strip()
    if line == 'READY':
        return ('READY',)
    if line.startswith('E,'):
        parts = line.split(',')
        if len(parts) == 5:
            try:
                return ('E', int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4]) != 0, False)
            except ValueError:
                return None
        elif len(parts) == 6:
            try:
                return ('E', int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4]) != 0, int(parts[5]) != 0)
            except ValueError:
                return None
    return None


def is_esp32_signature(line):
    """Returns True iff line is a verified ESP32 handshake ('READY' or valid 'E,...')."""
    return parse_line(line) is not None


def candidate_esp32_ports(preferred_port, auto_scan=True, exclude_ports=None,
                          glob_fn=None, realpath_fn=None):
    """Builds an ordered, deduplicated list of serial port candidates for ESP32.
    Skips any port matching exclude_ports (by path or resolved realpath, e.g. /dev/amril_lidar)
    so the YDLIDAR X2 port is never opened or touched.
    """
    glob_fn = glob_fn or _glob.glob
    realpath_fn = realpath_fn or os.path.realpath

    excluded_resolved = set()
    for ep in (exclude_ports or []):
        if ep:
            excluded_resolved.add(ep)
            try:
                excluded_resolved.add(realpath_fn(ep))
            except OSError:
                pass

    raw_candidates = []
    if preferred_port:
        raw_candidates.append(preferred_port)
    if auto_scan:
        raw_candidates.append('/dev/amril_esp32')
        raw_candidates.extend(sorted(glob_fn('/dev/ttyUSB*')))
        raw_candidates.extend(sorted(glob_fn('/dev/ttyACM*')))

    result = []
    seen_resolved = set()
    for p in raw_candidates:
        if not p:
            continue
        try:
            rp = realpath_fn(p)
        except OSError:
            rp = p
        if p in excluded_resolved or rp in excluded_resolved:
            continue
        if p in result or rp in seen_resolved:
            continue
        result.append(p)
        seen_resolved.add(rp)
    return result


def probe_esp32_port(port, baud=115200, probe_duration=0.55,
                     serial_factory=None, clock=None, sleep_fn=None):
    """Safely probes a serial port in STRICT READ-ONLY mode (writes ZERO bytes).
    Listens for up to probe_duration seconds for an ESP32 'READY' or 'E,...' line.

    Returns:
        (verified: bool, ser_or_none, remaining_buf: bytes, parsed_messages: list)
    If verified is True, ser_or_none is kept open for immediate use.
    If verified is False, any opened serial port is closed before returning.
    """
    if serial_factory is None:
        import serial
        serial_factory = serial.Serial
    clock = clock or time.monotonic
    sleep_fn = sleep_fn or time.sleep

    ser = None
    try:
        ser = serial_factory(port, baud, timeout=0)
    except Exception:
        return False, None, b'', []

    buf = b''
    parsed = []
    deadline = clock() + float(probe_duration)
    try:
        while clock() < deadline:
            n = getattr(ser, 'in_waiting', 0)
            if n and n > 0:
                data = ser.read(min(int(n), 512))
                if data:
                    buf += data
                    *lines, buf = buf.split(b'\n')
                    if len(buf) > 512:
                        buf = b''
                    for raw in lines:
                        msg = parse_line(raw.decode(errors='ignore'))
                        if msg is not None:
                            parsed.append(msg)
                    if parsed:
                        return True, ser, buf, parsed
            sleep_fn(0.02)
    except Exception:
        pass

    try:
        ser.close()
    except Exception:
        pass
    return False, None, b'', []


def ticks_per_metre(ticks_per_rev, wheel_diameter):
    """Calculates encoder ticks per linear metre of wheel travel."""
    return ticks_per_rev / (math.pi * wheel_diameter)


def wheel_targets(lin, ang, track, wheel_diameter, ticks_per_rev, max_tps):
    """Twist (lin m/s, ang rad/s; +ang = turn left) -> (left, right) targets in ticks/s.
    If a wheel would exceed 95% of max_tps, both are scaled down together so the
    turning radius is strictly preserved.
    """
    tpm = ticks_per_metre(ticks_per_rev, wheel_diameter)
    left = (lin - ang * track / 2.0) * tpm
    right = (lin + ang * track / 2.0) * tpm
    biggest = max(abs(left), abs(right))
    limit = 0.95 * max_tps
    if biggest > limit and biggest > 1e-9:
        scale = limit / biggest
        left, right = left * scale, right * scale
    return left, right


class OdomIntegrator:
    """Differential-drive dead reckoning from raw encoder counters."""

    def __init__(self, ticks_per_rev, wheel_diameter, track, sign_l=1, sign_r=1):
        self.tpm = ticks_per_metre(ticks_per_rev, wheel_diameter)
        self.track = track
        self.sign_l, self.sign_r = sign_l, sign_r
        self.x = self.y = self.th = 0.0
        self.v = self.w = 0.0
        self.prev = None

    def zero_velocity(self):
        """Zeroes instantaneous linear and angular velocities (e.g. on disconnect or gap)."""
        self.v = 0.0
        self.w = 0.0

    def rebaseline(self):
        """Call after an ESP32 reset or reconnect: counters restart from zero."""
        self.prev = None
        self.zero_velocity()

    def update(self, l_raw, r_raw, ms):
        """Feed one E message. Returns True when the pose was advanced."""
        l, r = l_raw * self.sign_l, r_raw * self.sign_r
        if self.prev is None:
            self.prev = (l, r, ms)
            self.zero_velocity()
            return False
        pl, pr, pms = self.prev
        self.prev = (l, r, ms)
        dt = ((ms - pms) & 0xFFFFFFFF) / 1000.0
        if dt <= 0.0 or dt > 0.5:
            self.zero_velocity()
            return False
        dl, dr = (l - pl) / self.tpm, (r - pr) / self.tpm
        d = (dl + dr) / 2.0
        dth = (dr - dl) / self.track
        self.x += d * math.cos(self.th + dth / 2.0)
        self.y += d * math.sin(self.th + dth / 2.0)
        self.th = math.atan2(math.sin(self.th + dth), math.cos(self.th + dth))
        self.v, self.w = d / dt, dth / dt
        return True
