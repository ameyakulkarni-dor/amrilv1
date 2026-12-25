#!/usr/bin/env python3
"""AMRIL V1.2 - Motor Calibration (max_tps and min_duty measurement).
Tests motor response across duty cycles and recommends values for config/base_v1_2.yaml.
Supports handshake-safe --port auto discovery and uses hardware 'S\\n' E-STOP on exit.
WARNING: Robot will move back and forth! Place on floor with 1m clearance or on a stand.
Run:
    python3 tools/calibrate_motors_v1_2.py --port auto
"""
import argparse
import os
import sys
import threading
import time

try:
    import serial
except ImportError:
    sys.exit('pyserial not found. Install via: pip3 install pyserial')

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from amr_base_v1_2.base_core_v1_2 import (  # noqa: E402
    candidate_esp32_ports,
    parse_line,
    probe_esp32_port,
)


def _open_esp32(port_arg, baud):
    if port_arg.lower() == 'auto':
        cands = candidate_esp32_ports('/dev/amril_esp32', auto_scan=True, exclude_ports=['/dev/amril_lidar'])
        for p in cands:
            print(f'Probing {p} (read-only)...')
            ok, ser, _, _ = probe_esp32_port(p, baud=baud, probe_duration=0.6)
            if ok and ser is not None:
                ser.timeout = 0.1
                return p, ser
        sys.exit('Error: Could not auto-detect ESP32 on any candidate port.')
    try:
        return port_arg, serial.Serial(port_arg, baud, timeout=0.1)
    except serial.SerialException as e:
        sys.exit(f'Error opening serial port {port_arg}: {e}')


def main():
    ap = argparse.ArgumentParser(description='AMRIL V1.2 Motor Calibration Tool')
    ap.add_argument('--port', default='auto', help='Serial port for ESP32 (default: auto)')
    ap.add_argument('--baud', type=int, default=115200, help='Baud rate')
    args = ap.parse_args()

    port, ser = _open_esp32(args.port, args.baud)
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

    threading.Thread(target=serial_reader, daemon=True).start()

    print(f'Waiting for ESP32 on {port}...')
    time.sleep(2.0)
    if state['last'] is None:
        sys.exit('No encoder messages received. Check connection and port.')

    print(f'ESP32 connected on {port}.')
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
            ser.write(b'D,0.000,0.000\n')
            time.sleep(0.25)

            # Compute speed from last 0.6 seconds of the step
            if samples:
                recent = [s for s in samples if s[2] > samples[-1][2] - 600]
                if len(recent) >= 5:
                    dt_s = (recent[-1][2] - recent[0][2]) / 1000.0
                    if dt_s > 0.3:
                        rate_l = abs(recent[-1][0] - recent[0][0]) / dt_s
                        rate_r = abs(recent[-1][1] - recent[0][1]) / dt_s
                        rows.append((duty, rate_l, rate_r))
                        print(f'Duty: {duty:.2f} -> Left: {rate_l:6.1f} tps, Right: {rate_r:6.1f} tps')
    finally:
        try:
            ser.write(b'S\n')
            ser.write(b'D,0.000,0.000\n')
            ser.close()
        except Exception:
            pass

    if not rows:
        sys.exit('No data collected.')

    moving_rows = [r for r in rows if r[1] > 100.0 and r[2] > 100.0]
    min_duty = moving_rows[0][0] if moving_rows else 0.30
    top_row = rows[-1]
    max_tps = max(top_row[1], top_row[2])

    print('\n' + '=' * 60)
    print('RECOMMENDED VALUES FOR config/base_v1_2.yaml:')
    print(f'min_duty: {min_duty:.2f}')
    print(f'max_tps: {max_tps:.1f}')
    print('=' * 60)


if __name__ == '__main__':
    main()
