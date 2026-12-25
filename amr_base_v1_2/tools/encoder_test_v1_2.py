#!/usr/bin/env python3
"""AMRIL V1.2 - Check encoders and measure ticks-per-wheel-revolution.
No ROS required (only Python + pyserial). Supports handshake-safe --port auto discovery.
Run:
    python3 tools/encoder_test_v1_2.py --port auto --revs 10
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
        sys.exit(f'Error: Cannot open serial port {port_arg}: {e}')


def main():
    ap = argparse.ArgumentParser(description='AMRIL V1.2 Encoder Direction & Resolution Test')
    ap.add_argument('--port', default='auto', help='Serial port for ESP32 (default: auto)')
    ap.add_argument('--baud', type=int, default=115200, help='Baud rate (default: 115200)')
    ap.add_argument('--revs', type=int, default=10, help='Number of full revolutions to turn by hand')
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
    t0 = time.time()
    while state['last'] is None:
        if time.time() - t0 > 6.0:
            sys.exit('Timeout: No encoder messages (E,...) received.\n'
                     'Check: Is esp32_l298n_enc_v1_2 flashed? Is the USB cable connected to the ESP32?')
        time.sleep(0.1)

    print(f'ESP32 telemetry connected on {port}!\n')
    results = {}
    try:
        for wheel, idx in [('LEFT', 1), ('RIGHT', 2)]:
            input(f'>>> {wheel} wheel: Mark tyre at the floor, then press Enter...')
            t0_count = state['last'][idx]

            input(f'    Turn {wheel} wheel exactly {args.revs} full revolutions FORWARD by hand, then press Enter...')
            t1_count = state['last'][idx]

            delta = t1_count - t0_count
            sign = 1 if delta >= 0 else -1
            tpr = abs(delta) / float(args.revs)
            results[wheel] = {'delta': delta, 'sign': sign, 'tpr': tpr}
            print(f'    Raw delta: {delta:+d} counts over {args.revs} revs')
            print(f'    Ticks Per Revolution (TPR): {tpr:.2f}')
            print(f'    Sign recommendation: enc_sign_{wheel.lower()}: {sign}\n')
    finally:
        try:
            ser.close()
        except Exception:
            pass

    print('=' * 60)
    print('SUMMARY FOR config/base_v1_2.yaml:')
    avg_tpr = (results['LEFT']['tpr'] + results['RIGHT']['tpr']) / 2.0
    print(f'ticks_per_rev: {avg_tpr:.1f}')
    print(f'enc_sign_left: {results["LEFT"]["sign"]}')
    print(f'enc_sign_right: {results["RIGHT"]["sign"]}')
    print('=' * 60)


if __name__ == '__main__':
    main()
