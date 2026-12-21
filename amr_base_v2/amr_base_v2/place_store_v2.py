"""place_store_v2.py — Per-map named destinations ("places") with Home place support.
Pure Python, zero ROS dependency, works with PyYAML or standard Python fallback.
"""
import math
import os
import re

_SAFE_MAP_NAME_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')


def sanitize_map_name(name):
    """Validate map name to prevent path traversal outside ~/maps.
    Returns the stripped safe name or None if invalid.
    """
    if not isinstance(name, str):
        return None
    cleaned = name.strip()
    if not cleaned or not _SAFE_MAP_NAME_RE.fullmatch(cleaned):
        return None
    return cleaned

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

DEFAULT_MAP_DIR = os.path.expanduser('~/maps')


def yaw_to_quat(yaw):
    """Returns (z, w) of a 2D planar rotation about the vertical Z-axis."""
    return math.sin(yaw / 2.0), math.cos(yaw / 2.0)


def quat_to_yaw(x, y, z, w):
    """Extracts yaw angle (radians) from a quaternion."""
    return math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))


def get_places_path(map_name=None, base_dir=DEFAULT_MAP_DIR):
    base_dir = os.path.expanduser(base_dir)
    os.makedirs(base_dir, exist_ok=True)
    if not map_name or map_name == 'default':
        return os.path.join(base_dir, 'places.yaml')
    clean_map = os.path.splitext(os.path.basename(map_name))[0]
    return os.path.join(base_dir, f'places_{clean_map}.yaml')


def _parse_yaml_fallback(text):
    """Simple parser for places: dictionary."""
    places = {}
    cur_name = None
    cur_dict = {}
    in_places = False

    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        if stripped == 'places:':
            in_places = True
            continue
        if not in_places:
            continue

        indent = len(line) - len(line.lstrip())
        if indent == 2 and stripped.endswith(':'):
            if cur_name is not None:
                places[cur_name] = cur_dict
            cur_name = stripped[:-1].strip().strip('"').strip("'")
            cur_dict = {}
        elif indent >= 4 and ':' in stripped:
            k, v = stripped.split(':', 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if v.lower() == 'true':
                cur_dict[k] = True
            elif v.lower() == 'false':
                cur_dict[k] = False
            else:
                try:
                    cur_dict[k] = float(v)
                except ValueError:
                    cur_dict[k] = v

    if cur_name is not None:
        places[cur_name] = cur_dict
    return {'places': places}


def _dump_yaml_fallback(places):
    lines = ['places:']
    for name, p in places.items():
        lines.append(f'  "{name}":')
        lines.append(f'    x: {p["x"]}')
        lines.append(f'    y: {p["y"]}')
        lines.append(f'    yaw: {p.get("yaw", 0.0)}')
        lines.append(f'    is_home: {"true" if p.get("is_home") else "false"}')
    return '\n'.join(lines) + '\n'


def load_places(map_name=None, base_dir=DEFAULT_MAP_DIR):
    path = get_places_path(map_name, base_dir)
    if not os.path.isfile(path):
        # Fallback to generic places.yaml if per-map file does not exist yet
        fallback = os.path.join(os.path.expanduser(base_dir), 'places.yaml')
        if os.path.isfile(fallback):
            path = fallback
        else:
            return {}

    try:
        with open(path, 'r', encoding='utf-8') as f:
            if HAS_YAML:
                data = yaml.safe_load(f) or {}
            else:
                data = _parse_yaml_fallback(f.read())
    except Exception:
        return {}

    out = {}
    for name, p in (data.get('places') or {}).items():
        out[str(name)] = {
            'x': float(p['x']),
            'y': float(p['y']),
            'yaw': float(p.get('yaw', 0.0)),
            'is_home': bool(p.get('is_home', str(name).lower() == 'home')),
        }
    return out


def _write_places(places, path):
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        if HAS_YAML:
            yaml.safe_dump({'places': places}, f, default_flow_style=False, sort_keys=False)
        else:
            f.write(_dump_yaml_fallback(places))


def save_place(name, x, y, yaw=0.0, is_home=False, map_name=None, base_dir=DEFAULT_MAP_DIR):
    path = get_places_path(map_name, base_dir)
    places = load_places(map_name, base_dir)

    # If this place is set as home, ensure any previous place has is_home=False
    if is_home or name.lower() == 'home':
        is_home = True
        for p in places.values():
            p['is_home'] = False

    places[str(name)] = {
        'x': round(float(x), 3),
        'y': round(float(y), 3),
        'yaw': round(float(yaw), 3),
        'is_home': is_home,
    }
    _write_places(places, path)
    return places


def delete_place(name, map_name=None, base_dir=DEFAULT_MAP_DIR):
    path = get_places_path(map_name, base_dir)
    places = load_places(map_name, base_dir)
    places.pop(str(name), None)
    _write_places(places, path)
    return places


def get_home_place(map_name=None, base_dir=DEFAULT_MAP_DIR):
    """Returns the designated home place dict or None."""
    places = load_places(map_name, base_dir)
    for name, p in places.items():
        if p.get('is_home') or name.lower() == 'home':
            return {'name': name, **p}
    return None
