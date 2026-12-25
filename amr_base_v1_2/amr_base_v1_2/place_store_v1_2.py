"""place_store_v1_2.py — Per-map named destinations ("places"), Home place support,
and saved map discovery & disk preview rendering for AMRIL v1.2.
Pure Python, zero ROS dependency, works with PyYAML/PIL or standard Python fallbacks.
"""
import base64
import io
import math
import os
import re
import struct
import time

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

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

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


def _load_places_file(path):
    if not os.path.isfile(path):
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


def load_places(map_name=None, base_dir=DEFAULT_MAP_DIR):
    path = get_places_path(map_name, base_dir)
    if not os.path.isfile(path):
        # Fallback to generic places.yaml if per-map file does not exist yet
        fallback = os.path.join(os.path.expanduser(base_dir), 'places.yaml')
        if os.path.isfile(fallback):
            path = fallback
        else:
            return {}
    return _load_places_file(path)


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


# -----------------------------------------------------------------
# Saved Map Discovery & Disk Preview Rendering (AMRIL v1.2)
# -----------------------------------------------------------------
def _parse_map_yaml(yaml_path):
    """Parse a Nav2 map_server .yaml metadata file (PyYAML or stdlib fallback)."""
    with open(yaml_path, 'r', encoding='utf-8') as f:
        text = f.read()

    if HAS_YAML:
        data = yaml.safe_load(text) or {}
        if isinstance(data, dict):
            return data

    # Fallback parser for simple key: value map yaml files
    data = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or ':' not in line:
            continue
        k, v = line.split(':', 1)
        k = k.strip()
        v = v.strip()
        if v.startswith('[') and v.endswith(']'):
            items = [s.strip() for s in v[1:-1].split(',') if s.strip()]
            parsed = []
            for item in items:
                try:
                    parsed.append(float(item))
                except ValueError:
                    parsed.append(item)
            data[k] = parsed
        else:
            v_clean = v.strip('"').strip("'")
            try:
                data[k] = float(v_clean)
            except ValueError:
                data[k] = v_clean
    return data


def _resolve_map_image_path(map_name, yaml_data, base_dir):
    """Resolve the image file (.pgm/.png) for a saved map strictly inside base_dir."""
    base_real = os.path.realpath(os.path.expanduser(base_dir))
    candidates = []

    img_field = yaml_data.get('image') if isinstance(yaml_data, dict) else None
    if isinstance(img_field, str) and img_field.strip():
        # Always restrict to basename inside base_dir to prevent path traversal
        candidates.append(os.path.join(base_real, os.path.basename(img_field.strip())))

    # Standard fallbacks if yaml had an old absolute path or missing image key
    candidates.append(os.path.join(base_real, f'{map_name}.pgm'))
    candidates.append(os.path.join(base_real, f'{map_name}.png'))

    for cand in candidates:
        real_cand = os.path.realpath(cand)
        if real_cand.startswith(base_real + os.sep) and os.path.isfile(real_cand):
            return real_cand
    return None


def _read_pgm(raw_bytes):
    """Pure-Python PGM (P5 binary or P2 ASCII) reader.
    Returns (width, height, top_to_bottom_grayscale_bytes).
    """
    idx = 0
    n = len(raw_bytes)

    def _next_token():
        nonlocal idx
        while idx < n:
            b = raw_bytes[idx]
            if b in (9, 10, 13, 32):  # whitespace
                idx += 1
            elif b == 35:  # '#' comment to end of line
                while idx < n and raw_bytes[idx] != 10:
                    idx += 1
            else:
                break
        start = idx
        while idx < n and raw_bytes[idx] not in (9, 10, 13, 32, 35):
            idx += 1
        return raw_bytes[start:idx].decode('ascii')

    magic = _next_token()
    if magic not in ('P5', 'P2'):
        raise ValueError(f'Unsupported PGM format: {magic}')
    width = int(_next_token())
    height = int(_next_token())
    maxval = int(_next_token())
    if width <= 0 or height <= 0 or maxval <= 0:
        raise ValueError('Invalid PGM dimensions')

    if magic == 'P5':
        # Single whitespace byte separates header from binary raster
        if idx < n and raw_bytes[idx] in (9, 10, 13, 32):
            idx += 1
        pixel_count = width * height
        if maxval < 256:
            pixels = raw_bytes[idx:idx + pixel_count]
            if len(pixels) < pixel_count:
                pixels = pixels + bytes([205] * (pixel_count - len(pixels)))
            if maxval != 255:
                pixels = bytes((p * 255) // maxval for p in pixels)
            return width, height, pixels
        else:
            # 16-bit big-endian PGM
            out = bytearray(pixel_count)
            for i in range(pixel_count):
                off = idx + i * 2
                if off + 1 < n:
                    val16 = (raw_bytes[off] << 8) | raw_bytes[off + 1]
                    out[i] = (val16 * 255) // maxval
                else:
                    out[i] = 205
            return width, height, bytes(out)
    else:
        # P2 ASCII
        pixel_count = width * height
        out = bytearray(pixel_count)
        for i in range(pixel_count):
            tok = _next_token()
            if not tok:
                out[i] = 205
            else:
                v = int(tok)
                out[i] = min(255, max(0, (v * 255) // maxval))
        return width, height, bytes(out)


def _grayscale_top_down_to_bmp(width, height, pixels):
    """Encode top-to-bottom 8-bit grayscale bytes as an uncompressed 8-bit BMP."""
    padding = (4 - (width % 4)) % 4
    pixel_data_offset = 54 + 1024
    file_size = pixel_data_offset + (width + padding) * height

    header = bytearray(54)
    header[0:2] = b'BM'
    struct.pack_into('<IHHI', header, 2, file_size, 0, 0, pixel_data_offset)
    struct.pack_into('<IIIHHIIiiII', header, 14, 40, width, height, 1, 8, 0, 0, 0, 0, 256, 0)

    palette = bytearray()
    for i in range(256):
        palette.extend((i, i, i, 0))

    # BMP stores rows bottom-to-top, while input pixels are top-to-bottom
    rows = []
    pad_bytes = b'\x00' * padding
    for r in range(height - 1, -1, -1):
        start = r * width
        row = pixels[start:start + width]
        rows.append(row + pad_bytes if padding else row)

    return bytes(header) + bytes(palette) + b''.join(rows)


def _read_png_dimensions(raw_bytes):
    """Extract (width, height) from a PNG IHDR chunk without external dependencies."""
    if len(raw_bytes) < 24 or raw_bytes[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('Invalid PNG header')
    width, height = struct.unpack('>II', raw_bytes[16:24])
    return width, height


def list_saved_maps(base_dir=DEFAULT_MAP_DIR):
    """Return metadata list for all saved maps (*.yaml + matching .pgm/.png) in base_dir."""
    base_dir = os.path.expanduser(base_dir)
    if not os.path.isdir(base_dir):
        return []

    maps = []
    try:
        entries = os.listdir(base_dir)
    except OSError:
        return []

    for fname in entries:
        if not fname.endswith('.yaml'):
            continue
        if fname == 'places.yaml' or fname.startswith('places_'):
            continue
        stem = fname[:-5]
        safe_name = sanitize_map_name(stem)
        if not safe_name:
            continue

        yaml_path = os.path.join(base_dir, fname)
        if not os.path.isfile(yaml_path):
            continue

        try:
            yaml_data = _parse_map_yaml(yaml_path)
        except Exception:
            continue

        img_path = _resolve_map_image_path(safe_name, yaml_data, base_dir)
        if not img_path:
            continue

        try:
            mtime = max(os.path.getmtime(yaml_path), os.path.getmtime(img_path))
        except OSError:
            mtime = 0.0

        # Check map-specific places file (do not fall back to generic places.yaml)
        places_path = os.path.join(base_dir, f'places_{safe_name}.yaml')
        map_places = _load_places_file(places_path) if os.path.isfile(places_path) else {}

        maps.append({
            'name': safe_name,
            'yaml_file': fname,
            'image_file': os.path.basename(img_path),
            'modified': mtime,
            'modified_str': time.strftime('%Y-%m-%d %H:%M', time.localtime(mtime)) if mtime > 0 else '',
            'has_places': len(map_places) > 0,
            'places_count': len(map_places),
        })

    maps.sort(key=lambda m: (m['modified'], m['name']), reverse=True)
    return maps


def load_saved_map_preview(map_name, base_dir=DEFAULT_MAP_DIR):
    """Load a saved map (.yaml + .pgm/.png) directly from disk and return (meta, data_uri).
    Returns (None, None) if map_name is invalid or files are missing/corrupt.
    """
    safe_name = sanitize_map_name(map_name)
    if not safe_name:
        return None, None

    base_dir = os.path.expanduser(base_dir)
    yaml_path = os.path.join(base_dir, f'{safe_name}.yaml')
    if not os.path.isfile(yaml_path):
        return None, None

    try:
        yaml_data = _parse_map_yaml(yaml_path)
    except Exception:
        return None, None

    img_path = _resolve_map_image_path(safe_name, yaml_data, base_dir)
    if not img_path:
        return None, None

    try:
        res = float(yaml_data.get('resolution', 0.05))
        origin = yaml_data.get('origin', [0.0, 0.0, 0.0])
        if isinstance(origin, (list, tuple)) and len(origin) >= 2:
            ox = float(origin[0])
            oy = float(origin[1])
        else:
            ox, oy = 0.0, 0.0

        ext = os.path.splitext(img_path)[1].lower()
        data_uri = None
        width = height = 0
        if HAS_PIL:
            try:
                with Image.open(img_path) as img:
                    gray = img.convert('L')
                    width, height = gray.size
                    buf = io.BytesIO()
                    gray.save(buf, format='PNG', compress_level=1)
                    data_uri = 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
            except Exception:
                data_uri = None
        if data_uri is None:
            if ext == '.png':
                with open(img_path, 'rb') as f:
                    raw = f.read()
                width, height = _read_png_dimensions(raw)
                data_uri = 'data:image/png;base64,' + base64.b64encode(raw).decode('ascii')
            elif ext == '.pgm':
                with open(img_path, 'rb') as f:
                    raw = f.read()
                width, height, pixels = _read_pgm(raw)
                if HAS_PIL:
                    img = Image.frombytes('L', (width, height), pixels)
                    buf = io.BytesIO()
                    img.save(buf, format='PNG', compress_level=1)
                    data_uri = 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
                else:
                    bmp_bytes = _grayscale_top_down_to_bmp(width, height, pixels)
                    data_uri = 'data:image/bmp;base64,' + base64.b64encode(bmp_bytes).decode('ascii')
            else:
                return None, None

        meta = {
            'width': int(width),
            'height': int(height),
            'resolution': res,
            'origin_x': ox,
            'origin_y': oy,
            'origin': {'x': ox, 'y': oy},
        }
        return meta, data_uri
    except Exception:
        return None, None
