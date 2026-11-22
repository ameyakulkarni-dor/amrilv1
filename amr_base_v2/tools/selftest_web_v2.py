#!/usr/bin/env python3
"""Offline unit test for AMR V2 map coordinate transforms, area algorithms, and place store:
   - World to canvas pixel conversions
   - Best free spot in area rectangle (obstacle clearance)
   - Area perimeter waypoint generation
   - Per-map place saving, loading, home station handling, and quaternion math
   Run:
     python3 tools/selftest_web_v2.py
"""
import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from amr_base_v2.map_coords_v2 import (  # noqa: E402
    canvas_pixel_to_world,
    find_best_free_spot,
    generate_perimeter_waypoints,
    world_to_canvas_pixel,
)
from amr_base_v2.place_store_v2 import (  # noqa: E402
    delete_place,
    get_home_place,
    load_places,
    quat_to_yaw,
    save_place,
    yaw_to_quat,
)

ok_all = True


def check(name, cond, info=''):
    global ok_all
    ok_all &= bool(cond)
    print(f'[{"PASS" if cond else "FAIL"}] {name} {info}')


# 1. Coordinate conversion round-trip test
meta = {
    'resolution': 0.05,
    'width': 200,
    'height': 200,
    'origin': {'x': -5.0, 'y': -5.0, 'yaw': 0.0}
}

for wx, wy in [(0.0, 0.0), (1.25, -2.5), (-4.8, 3.6), (4.5, -4.5)]:
    u, v = world_to_canvas_pixel(wx, wy, meta)
    rx, ry = canvas_pixel_to_world(u, v, meta)
    check(f'coord round trip ({wx:.2f}, {wy:.2f})',
          abs(rx - wx) < 1e-5 and abs(ry - wy) < 1e-5, f'u={u:.1f}, v={v:.1f} -> ({rx:.3f}, {ry:.3f})')

# 2. Area algorithms: Best free spot
# Synthetic 20x20 grid (resolution 0.1m, origin -1.0, -1.0)
w, h = 20, 20
grid = [0] * (w * h)  # all free initially
# Place an obstacle near the corner (1, 1)
grid[1 * w + 1] = 100
# And an obstacle at (5, 5)
grid[5 * w + 5] = 100

best_x, best_y, clearance = find_best_free_spot(grid, w, h, 0.1, -1.0, -1.0, [0.0, 0.0, 0.8, 0.8])
check('find best free spot inside rect', best_x is not None and best_y is not None,
      f'chosen spot: ({best_x:.2f}, {best_y:.2f}), clearance={clearance:.2f}m')

# 3. Area algorithms: Perimeter waypoints
waypoints = generate_perimeter_waypoints([0.0, 0.0, 2.0, 2.0], clearance_m=0.10)
check('perimeter waypoints generation', len(waypoints) == 4, f'generated {len(waypoints)} points')
for pt in waypoints:
    px, py = pt['x'], pt['y']
    on_boundary = (abs(px - 0.10) < 1e-4 or abs(px - 1.90) < 1e-4 or
                   abs(py - 0.10) < 1e-4 or abs(py - 1.90) < 1e-4)
    check('point is on boundary', on_boundary, f'pt=({px:.2f}, {py:.2f})')

# 4. Place Store & Home Place Tests
with tempfile.TemporaryDirectory() as tmpdir:
    # Initially empty
    places = load_places('room_a', tmpdir)
    check('empty map has no places', places == {})

    # Save Station A (Desk 1)
    save_place('Desk 1', 1.25, 2.50, 0.785, is_home=True, map_name='room_a', base_dir=tmpdir)
    # Save Station B (Desk 2)
    save_place('Desk 2', -1.50, 3.00, -1.57, is_home=False, map_name='room_a', base_dir=tmpdir)

    loaded = load_places('room_a', tmpdir)
    check('saved places loaded', len(loaded) == 2 and 'Desk 1' in loaded and 'Desk 2' in loaded)
    check('is_home flag saved for Desk 1', loaded['Desk 1']['is_home'] is True)
    check('is_home flag false for Desk 2', loaded['Desk 2']['is_home'] is False)

    home_entry = get_home_place('room_a', tmpdir)
    check('get_home_place returns Desk 1', home_entry is not None and home_entry['name'] == 'Desk 1' and home_entry['x'] == 1.25)

    # Overwrite Desk 2 as new home -> Desk 1 should lose is_home
    save_place('Desk 2', -1.50, 3.00, -1.57, is_home=True, map_name='room_a', base_dir=tmpdir)
    loaded2 = load_places('room_a', tmpdir)
    check('only one home per map', loaded2['Desk 2']['is_home'] is True and loaded2['Desk 1']['is_home'] is False)

    # Delete place
    delete_place('Desk 1', map_name='room_a', base_dir=tmpdir)
    loaded3 = load_places('room_a', tmpdir)
    check('delete place works', 'Desk 1' not in loaded3 and 'Desk 2' in loaded3)

# 5. Quaternion math round trips
for yaw in (0.0, 0.5, 1.57, 3.14, -2.2, -0.1):
    qz, qw = yaw_to_quat(yaw)
    rec_yaw = quat_to_yaw(0.0, 0.0, qz, qw)
    check(f'quat round trip for yaw {yaw:.2f}', abs(rec_yaw - yaw) < 1e-4, f'qz={qz:.4f}, qw={qw:.4f}')

print('\nAMR V2 WEB & PLACES SELFTEST:', 'PASSED' if ok_all else 'FAILED')
sys.exit(0 if ok_all else 1)
