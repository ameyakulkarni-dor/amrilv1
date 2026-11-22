#!/usr/bin/env python3
"""AMR Rover V2 - Check encoders and measure ticks-per-wheel-revolution.
No ROS required (only Python + pyserial).
Run:
    python3 tools/encoder_test_v2.py --port /dev/ttyUSB0 --revs 10

Instructions:
For each wheel (Left and Right):
1. Mark tyre at floor with tape or marker.
2. Press Enter.
3. Turn the wheel by hand exactly N revolutions FORWARD (the forward travel direction).
4. Press Enter again.
Script reports counts per revolution and verifies whether direction sign is +1 or -1.
"""
import argparse
import os
import sys
import threading
import time

try:
    import serial
except ImportError:
    sys.exit('pyserial not found. Install via: pip3 install pyserial (or apt install python3-serial)')

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from amr_base_v2.base_core_v2 import parse_line  # noqa: E402

ap = argparse.ArgumentParser(description='AMR V2 Encoder Direction & Resolution Test')
ap.add_argument('--port', default='/dev/ttyUSB1', help='Serial port for ESP32 (default: /dev/ttyUSB1)')
ap.add_argument('--baud', type=int, default=115200, help='Baud rate (default: 115200)')
ap.add_argument('--revs', type=int, default=10, help='Number of full revolutions to turn by hand')
args = ap.parse_args()

try:
    ser = serial.Serial(args.port, args.baud, timeout=0.1)
except serial.SerialException as e:
    sys.exit(f'Error: Cannot open serial port {args.port}: {e}')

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
t0 = time.time()
while state['last'] is None:
    if time.time() - t0 > 6.0:
        sys.exit('Timeout: No encoder messages (E,...) received.\n'
                 'Check: Is esp32_l298n_enc_v2 flashed? Is the USB cable connected to the ESP32?')
    time.sleep(0.1)

print('ESP32 telemetry connected successfully!\n')

results = {}
for wheel, idx in [('LEFT', 1), ('RIGHT', 2)]:
    input(f'>>> {wheel} wheel: Mark tyre at the floor, then press Enter...')
    s0 = state['last']
    t0_count = s0[idx]

    input(f'    Turn {wheel} wheel exactly {args.revs} full revolutions FORWARD by hand, then press Enter...')
    s1 = state['last']
    t1_count = s1[idx]

    delta = t1_count - t0_count
    sign = 1 if delta >= 0 else -1
    tpr = abs(delta) / float(args.revs)

    results[wheel] = {'delta': delta, 'sign': sign, 'tpr': tpr}
    print(f'    Raw delta: {delta:+d} counts over {args.revs} revs')
    print(f'    Ticks Per Revolution (TPR): {tpr:.2f}')
    print(f'    Sign recommendation: enc_sign_{wheel.lower()}: {sign}\n')

print('=' * 60)
print('SUMMARY FOR config/base_v2.yaml:')
avg_tpr = (results['LEFT']['tpr'] + results['RIGHT']['tpr']) / 2.0
print(f'ticks_per_rev: {avg_tpr:.1f}')
print(f'enc_sign_left: {results["LEFT"]["sign"]}')
print(f'enc_sign_right: {results["RIGHT"]["sign"]}')
print('=' * 60)
