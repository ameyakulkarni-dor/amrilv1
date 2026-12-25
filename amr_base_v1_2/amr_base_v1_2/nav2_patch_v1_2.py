"""nav2_patch_v1_2.py — Merges custom AMRIL V1.2 overrides on top of the installed Nav2 default yaml."""


def set_path(params, dotted, value):
    keys = dotted.split('.')
    cur = params
    for k in keys[:-1]:
        if not isinstance(cur, dict) or k not in cur:
            return False
        cur = cur[k]
    if not isinstance(cur, dict):
        return False
    cur[keys[-1]] = value
    return True


def apply_overrides(params, overrides):
    applied, missing = [], []
    for dotted, value in overrides.items():
        (applied if set_path(params, dotted, value) else missing).append(dotted)
    return applied, missing


def build_params(default_path, overrides_path, out_path):
    import yaml
    with open(default_path, encoding='utf-8') as f:
        params = yaml.safe_load(f)
    with open(overrides_path, encoding='utf-8') as f:
        overrides = (yaml.safe_load(f) or {}).get('overrides', {})
    applied, missing = apply_overrides(params, overrides)
    with open(out_path, 'w', encoding='utf-8') as f:
        yaml.safe_dump(params, f, default_flow_style=False, sort_keys=False)
    return applied, missing
