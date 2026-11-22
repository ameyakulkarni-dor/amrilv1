"""base_core_v2.py — Pure logic (no ROS): serial parsing, wheel targets, odometry.
Preserves all V1 kinematics and extends telemetry parsing for V2 ToF obstacle sensor.
"""
import math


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

    def rebaseline(self):
        """Call after an ESP32 reset: counters restart from zero."""
        self.prev = None

    def update(self, l_raw, r_raw, ms):
        """Feed one E message. Returns True when the pose was advanced."""
        l, r = l_raw * self.sign_l, r_raw * self.sign_r
        if self.prev is None:
            self.prev = (l, r, ms)
            return False
        pl, pr, pms = self.prev
        self.prev = (l, r, ms)
        dt = ((ms - pms) & 0xFFFFFFFF) / 1000.0
        if dt <= 0.0 or dt > 0.5:
            return False
        dl, dr = (l - pl) / self.tpm, (r - pr) / self.tpm
        d = (dl + dr) / 2.0
        dth = (dr - dl) / self.track
        self.x += d * math.cos(self.th + dth / 2.0)
        self.y += d * math.sin(self.th + dth / 2.0)
        self.th = math.atan2(math.sin(self.th + dth), math.cos(self.th + dth))
        self.v, self.w = d / dt, dth / dt
        return True
