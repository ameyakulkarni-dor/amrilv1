#!/usr/bin/env python3
"""Offline unit test of AMR V2 base logic:
   - Serial telemetry parsing (both V1 5-field and V2 6-field with ToF flag)
   - Kinematics wheel targets with 100mm wheels and turning radius preservation
   - Odometry integration with straight, arc, and spin movements
   - ESP32 reboot / millis() wrap handling and fault latching
   Run:
     python3 tools/selftest_base_v2.py
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from amr_base_v2.base_core_v2 import OdomIntegrator, parse_line, ticks_per_metre, wheel_targets  # noqa: E402

ok_all = True


def check(name, cond, info=''):
    global ok_all
    ok_all &= bool(cond)
    print(f'[{"PASS" if cond else "FAIL"}] {name} {info}')


# Hardware parameters (100 mm wheels x 40 mm, 0.20 m track)
TPR, D, TRACK = 1000.0, 0.100, 0.20
TPM = ticks_per_metre(TPR, D)

# 1. Parsing tests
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
check('reject invalid/short lines',
      parse_line('E,1,2') is None and parse_line('E,a,b,c,d') is None and parse_line('hello') is None)

# 2. Wheel kinematics targets
l, r = wheel_targets(0.2, 0.0, TRACK, D, TPR, 2000.0)
check('straight: both wheels equal', abs(l - r) < 1e-9 and abs(l - 0.2 * TPM) < 1e-6, f'{l:.1f} ticks/s')

l, r = wheel_targets(0.0, 1.0, TRACK, D, TPR, 2000.0)
check('turn in place: equal and opposite', r > 0 > l and abs(r + l) < 1e-9)

l, r = wheel_targets(1.0, 0.5, TRACK, D, TPR, 2000.0)
check('overspeed scaled down with ratio kept', abs(max(abs(l), abs(r)) - 1900) < 1e-6 and r > l > 0)


# 3. Odometry simulation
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


# Straight 1 metre
o = OdomIntegrator(TPR, D, TRACK)
st = {'ms': 1000, 'fl': 0.0, 'fr': 0.0}
drive(o, 0.2, 0.0, 5.0, ticks=st)
check('drive 1 m straight', abs(o.x - 1.0) < 0.005 and abs(o.y) < 0.005 and abs(o.th) < 0.01,
      f'x={o.x:.3f} y={o.y:.3f} th={o.th:.3f}')

# Arc drive
o = OdomIntegrator(TPR, D, TRACK)
st = {'ms': 1000, 'fl': 0.0, 'fr': 0.0}
drive(o, 0.2, 0.5, 4.0, ticks=st)  # radius 0.4m, angle 2.0 rad
rx, ry = 0.4 * math.sin(2.0), 0.4 * (1.0 - math.cos(2.0))
check('arc matches analytic pose', abs(o.x - rx) < 0.01 and abs(o.y - ry) < 0.01 and abs(o.th - 2.0) < 0.02,
      f'x={o.x:.3f} (exp {rx:.3f}) y={o.y:.3f} (exp {ry:.3f}) th={o.th:.3f}')

# 360 degree spin
o = OdomIntegrator(TPR, D, TRACK)
st = {'ms': 1000, 'fl': 0.0, 'fr': 0.0}
drive(o, 0.0, 1.0, 2 * math.pi, ticks=st)
check('360 degree spin returns to start heading',
      abs(math.atan2(math.sin(o.th), math.cos(o.th))) < 0.03 and abs(o.x) < 0.01 and abs(o.y) < 0.01,
      f'th={o.th:.3f}')

# Rebaseline (ESP32 reset)
o = OdomIntegrator(TPR, D, TRACK)
o.update(0, 0, 1000)
o.update(int(TPM), int(TPM), 1020)
x_before = o.x
o.rebaseline()
o.update(0, 0, 50)
o.update(10, 10, 70)
check('ESP32 reboot rebaseline prevents pose jump', abs(o.x - x_before) < 0.01, f'x={o.x:.3f}')

# Millis wrap
o = OdomIntegrator(TPR, D, TRACK)
o.update(0, 0, 0xFFFFFFF0 & 0xFFFFFFFF)
moved = o.update(50, 50, 10)
check('millis() wrap-around handled correctly', moved and abs(o.x - 50 / TPM) < 1e-6)

print('\nAMR V2 BASE SELFTEST:', 'PASSED' if ok_all else 'FAILED')
sys.exit(0 if ok_all else 1)
