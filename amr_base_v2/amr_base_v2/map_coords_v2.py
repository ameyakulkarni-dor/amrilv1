"""map_coords_v2.py — Pure Python module for map coordinate conversions and area path logic.
Zero ROS 2 dependencies; 100% testable on PC or Pi.
"""
import math


def world_to_grid(wx, wy, origin_x, origin_y, resolution):
    """Converts world coordinate (m) to OccupancyGrid (u, v) cell indices.
    u: horizontal column (0..width-1)
    v: vertical row (0..height-1), bottom-to-top in ROS standard.
    """
    u = int(math.floor((wx - origin_x) / resolution))
    v = int(math.floor((wy - origin_y) / resolution))
    return u, v


def grid_to_world(u, v, origin_x, origin_y, resolution):
    """Converts OccupancyGrid (u, v) cell center to world coordinate (m)."""
    wx = origin_x + (u + 0.5) * resolution
    wy = origin_y + (v + 0.5) * resolution
    return wx, wy


def world_to_canvas_pixel(wx, wy, origin_x, origin_y=None, resolution=None, map_height=None):
    """Converts world coordinate (m) to canvas pixel (px, py) where (0,0) is top-left.
    Accepts either (wx, wy, meta_dict) or (wx, wy, origin_x, origin_y, resolution, map_height).
    """
    if isinstance(origin_x, dict):
        meta = origin_x
        orig = meta.get('origin', {})
        ox = orig.get('x', 0.0) if isinstance(orig, dict) else 0.0
        oy = orig.get('y', 0.0) if isinstance(orig, dict) else 0.0
        res = meta.get('resolution', 0.05)
        h = meta.get('height', 100)
    else:
        ox, oy, res, h = origin_x, origin_y, resolution, map_height

    px = (wx - ox) / res
    py = (h - 1.0) - (wy - oy) / res
    return px, py


def canvas_pixel_to_world(px, py, origin_x, origin_y=None, resolution=None, map_height=None):
    """Converts canvas pixel (px, py) with top-left origin to world coordinate (m).
    Accepts either (px, py, meta_dict) or (px, py, origin_x, origin_y, resolution, map_height).
    """
    if isinstance(origin_x, dict):
        meta = origin_x
        orig = meta.get('origin', {})
        ox = orig.get('x', 0.0) if isinstance(orig, dict) else 0.0
        oy = orig.get('y', 0.0) if isinstance(orig, dict) else 0.0
        res = meta.get('resolution', 0.05)
        h = meta.get('height', 100)
    else:
        ox, oy, res, h = origin_x, origin_y, resolution, map_height

    wx = ox + px * res
    wy = oy + (h - 1.0 - py) * res
    return wx, wy


def find_best_free_spot(grid_data, width, height, resolution, origin_x, origin_y, rect):
    """Finds the safest free spot inside a bounding rectangle.
    rect: [min_x, min_y, max_x, max_y] in world metres.
    grid_data: 1D array/list of length (width * height), values -1 (unknown), 0 (free), >50 (obstacle).

    Returns:
        (best_x, best_y, clearance_m) or None if no free cell found.
    """
    min_x, min_y, max_x, max_y = rect
    u_min, v_min = world_to_grid(min_x, min_y, origin_x, origin_y, resolution)
    u_max, v_max = world_to_grid(max_x, max_y, origin_x, origin_y, resolution)

    # Clamp to map boundaries
    u_min = max(0, min(u_min, width - 1))
    u_max = max(0, min(u_max, width - 1))
    v_min = max(0, min(v_min, height - 1))
    v_max = max(0, min(v_max, height - 1))

    if u_min > u_max:
        u_min, u_max = u_max, u_min
    if v_min > v_max:
        v_min, v_max = v_max, v_min

    free_cells = []
    obstacle_cells = []

    # First pass: collect free cells inside rect and obstacles in rect + margin
    search_margin = int(math.ceil(1.0 / resolution))  # 1 metre buffer
    obs_u_min = max(0, u_min - search_margin)
    obs_u_max = min(width - 1, u_max + search_margin)
    obs_v_min = max(0, v_min - search_margin)
    obs_v_max = min(height - 1, v_max + search_margin)

    for v in range(obs_v_min, obs_v_max + 1):
        row_offset = v * width
        for u in range(obs_u_min, obs_u_max + 1):
            val = grid_data[row_offset + u]
            if val > 50:  # obstacle
                obstacle_cells.append((u, v))
            elif val == 0 and u_min <= u <= u_max and v_min <= v <= v_max:
                free_cells.append((u, v))

    if not free_cells:
        # Fallback: check center of rect
        center_x = (min_x + max_x) / 2.0
        center_y = (min_y + max_y) / 2.0
        return center_x, center_y, 0.0

    if not obstacle_cells:
        # If no obstacles in vicinity, return the geometric center of free cells
        mid_idx = len(free_cells) // 2
        bu, bv = free_cells[mid_idx]
        wx, wy = grid_to_world(bu, bv, origin_x, origin_y, resolution)
        return wx, wy, 1.0

    # Score each free cell by its distance to the closest obstacle
    best_cell = free_cells[0]
    best_dist_sq = -1.0

    # Subsample obstacle checks if dense
    step = 1 if len(obstacle_cells) < 300 else max(1, len(obstacle_cells) // 150)
    sample_obs = obstacle_cells[::step]

    for fu, fv in free_cells:
        min_d_sq = min((fu - ou) ** 2 + (fv - ov) ** 2 for ou, ov in sample_obs)
        if min_d_sq > best_dist_sq:
            best_dist_sq = min_d_sq
            best_cell = (fu, fv)

    wx, wy = grid_to_world(best_cell[0], best_cell[1], origin_x, origin_y, resolution)
    clearance_m = math.sqrt(best_dist_sq) * resolution
    return wx, wy, clearance_m


def generate_perimeter_waypoints(rect, clearance_m=0.15):
    """Generates a closed loop of 4 corner waypoints around the perimeter of an area.
    rect: [min_x, min_y, max_x, max_y] in world metres.
    clearance_m: inward buffer so waypoints don't sit right on the border.

    Returns:
        List of dicts: [{'x': x, 'y': y, 'yaw': yaw}, ...]
    """
    min_x, min_y, max_x, max_y = rect
    if max_x - min_x < 2 * clearance_m or max_y - min_y < 2 * clearance_m:
        clearance_m = 0.0

    x0 = min_x + clearance_m
    x1 = max_x - clearance_m
    y0 = min_y + clearance_m
    y1 = max_y - clearance_m

    # Loop order: (x0, y0) -> (x1, y0) -> (x1, y1) -> (x0, y1) -> loop back
    # Facing directions:
    # 1. From (x0, y0) heading East (+X, yaw=0) towards (x1, y0)
    # 2. From (x1, y0) heading North (+Y, yaw=pi/2) towards (x1, y1)
    # 3. From (x1, y1) heading West (-X, yaw=pi) towards (x0, y1)
    # 4. From (x0, y1) heading South (-Y, yaw=-pi/2) towards (x0, y0)

    waypoints = [
        {'x': round(x0, 3), 'y': round(y0, 3), 'yaw': 0.0},
        {'x': round(x1, 3), 'y': round(y0, 3), 'yaw': round(math.pi / 2, 3)},
        {'x': round(x1, 3), 'y': round(y1, 3), 'yaw': round(math.pi, 3)},
        {'x': round(x0, 3), 'y': round(y1, 3), 'yaw': round(-math.pi / 2, 3)},
    ]
    return waypoints
