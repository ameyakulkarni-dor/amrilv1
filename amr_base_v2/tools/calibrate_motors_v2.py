#!/usr/bin/env python3
"""AMR Rover V2 - Motor Calibration (max_tps and min_duty measurement).
Tests motor response across duty cycles and recommends values for config/base_v2.yaml.
WARNING: Robot will move back and forth! Place on floor with 1m clearance or place on a stand.
Run:
    python3 tools/calibrate_motors_v2.py --port /dev/ttyUSB0
"""
import argparse
import os
import statistics
import sys
import threading
import time

try:
    import serial
except ImportError:
    sys.exit('pyserial not found. Install via: pip3 install pyserial')

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from amr_base_v2.base_core_v2 import parse_line  # noqa: E402

ap = argparse.ArgumentParser(description='AMR V2 Motor Calibration Tool')
ap.add_argument('--port', default='/dev/ttyUSB1', help='Serial port for ESP32 (default: /dev/ttyUSB1)')
ap.add_argument('--baud', type=int, default=115200, help='Baud rate')
args = ap.parse_args()

try:
    ser = serial.Serial(args.port, args.baud, timeout=0.1)
except serial.SerialException as e:
    sys.exit(f'Error opening serial port {args.port}: {e}')

state = {'last': None}


def serial_reader():
    buf = b''
    while True:
        try:
            buf += ser.read(256)
        except Exception:
            return
        *lines, buf = buf.split(b'\n')
        for ln in lines:
            m = parse_line(ln.decode(errors='ignore'))
            if m and m[0] == 'E':
                state['last'] = m


reader_thread = threading.Thread(target=serial_reader, daemon=True)
reader_thread.start()

print(f'Waiting for ESP32 on {args.port}...')
time.sleep(2.0)
if state['last'] is None:
    sys.exit('No encoder messages received. Check connection and port.')

print('ESP32 connected.')
input('Robot will move forward and backward. Keep hands ready. Press Enter to begin calibration...')

rows = []
try:
    for k in range(18):
        duty = round(0.15 + 0.05 * k, 2)
        direction = 1 if (k % 2 == 0) else -1
        t0 = time.time()
        samples = []

        while time.time() - t0 < 1.3:
            ser.write(f'D,{direction * duty:.3f},{direction * duty:.3f}\n'.encode())
            time.sleep(0.05)
            if state['last']:
                samples.append((state['last'][1], state['last'][2], state['last'][3]))

        # Brief pause between steps
        ser.write(b'D,0.0,0.0\n')
        time.sleep(0.2)

        # Compute speed from last 0.6 seconds of the step
        recent = [s for s in samples if s[2] > samples[-1][2] - 600]
        if len(recent) >= 5:
            dt_s = (recent[-1][2] - recent[0][2]) / 1000.0
            if dt_s > 0.3:
                rate_l = abs(recent[-1][0] - recent[0][0]) / dt_s
                rate_r = abs(recent[-1][1] - recent[0][1]) / dt_s
                rows.append((duty, rate_l, rate_r))
                print(f'Duty: {duty:.2f} -> Left: {rate_l:6.1f} tps, Right: {rate_r:6.1f} tps')
finally:
    ser.write(b'D,0.0,0.0\n')
    ser.close()

if not rows:
    sys.exit('No data collected.')

# Analyze min_duty (first duty where both wheels exceed 100 tps)
moving_rows = [r for r in rows if r[1] > 100.0 and r[2] > 100.0]
min_duty = moving_rows[0][0] if moving_rows else 0.30

# Max speed at 100% duty (or highest tested)
top_row = rows[-1]
max_tps = max(top_row[1], top_row[2])

print('\n' + '=' * 60)
print('RECOMMENDED VALUES FOR config/base_v2.yaml:')
print(f'min_duty: {min_duty:.2f}')
print(f'max_tps: {max_tps:.1f}')
print('=' * 60)
