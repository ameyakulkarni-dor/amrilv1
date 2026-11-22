#!/usr/bin/env python3
"""Offline unit test for Nav2 parameters and overrides:
   - Verifies set_path and apply_overrides logic
   - Verifies overrides in nav2_overrides_v2.yaml merge properly into Nav2 configuration
   Run:
     python3 tools/selftest_nav_v2.py [--nav2-params /path/to/nav2_params.yaml]
"""
import argparse
import os
import sys
import tempfile

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from amr_base_v2.nav2_patch_v2 import apply_overrides, build_params, set_path  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('--nav2-params', default=None)
args = ap.parse_args()

ok_all = True


def check(name, cond, info=''):
    global ok_all
    ok_all &= bool(cond)
    print(f'[{"PASS" if cond else "FAIL"}] {name} {info}')


# 1. Pure dictionary set_path and apply_overrides unit test
tree = {
    'controller': {
        'ros__parameters': {
            'max_vel': 0.5,
            'plugins': ['DWB']
        }
    }
}

check('set_path existing key', set_path(tree, 'controller.ros__parameters.max_vel', 0.2))
check('verify updated value', tree['controller']['ros__parameters']['max_vel'] == 0.2)
check('set_path non-existing branch returns False', not set_path(tree, 'invalid.key.path', 1.0))

overrides = {
    'controller.ros__parameters.max_vel': 0.25,
    'missing.node.param': 99.0
}
applied, missing = apply_overrides(tree, overrides)
check('apply_overrides applied list', applied == ['controller.ros__parameters.max_vel'])
check('apply_overrides missing list', missing == ['missing.node.param'])

# 2. File-based test with YAML if available
if not HAS_YAML:
    print('[SKIP] PyYAML not installed on this host (preinstalled in ROS 2 on Ubuntu 22.04).')
else:
    here = os.path.dirname(os.path.abspath(__file__))
    overrides_file = os.path.join(here, '..', 'config', 'nav2_overrides_v2.yaml')

    synthetic_nav2 = {
        'local_costmap': {
            'local_costmap': {
                'ros__parameters': {
                    'robot_radius': 0.15,
                    'robot_base_frame': 'base_link',
                    'inflation_layer': {'inflation_radius': 0.3},
                    'voxel_layer': {'scan': {'obstacle_max_range': 2.5, 'raytrace_max_range': 3.0}}
                }
            }
        },
        'global_costmap': {
            'global_costmap': {
                'ros__parameters': {
                    'robot_radius': 0.15,
                    'robot_base_frame': 'base_link',
                    'inflation_layer': {'inflation_radius': 0.3},
                    'obstacle_layer': {'scan': {'obstacle_max_range': 2.5, 'raytrace_max_range': 3.0}}
                }
            }
        },
        'amcl': {
            'ros__parameters': {
                'base_frame_id': 'base_link',
                'laser_max_range': 10.0,
                'laser_min_range': 0.1,
                'max_beams': 60
            }
        },
        'controller_server': {
            'ros__parameters': {
                'FollowPath': {
                    'max_vel_x': 0.5,
                    'max_speed_xy': 0.5,
                    'max_vel_theta': 1.0,
                    'acc_lim_x': 1.0,
                    'decel_lim_x': -1.0,
                    'acc_lim_theta': 2.0,
                    'decel_lim_theta': -2.0
                },
                'general_goal_checker': {
                    'xy_goal_tolerance': 0.25,
                    'yaw_goal_tolerance': 0.25
                }
            }
        },
        'velocity_smoother': {
            'ros__parameters': {
                'max_velocity': [0.5, 0.0, 1.0],
                'min_velocity': [-0.5, 0.0, -1.0],
                'max_accel': [1.0, 0.0, 2.0],
                'max_decel': [-1.0, 0.0, -2.0]
            }
        }
    }

    cands = [args.nav2_params]
    try:
        from ament_index_python.packages import get_package_share_directory
        cands.append(os.path.join(get_package_share_directory('nav2_bringup'), 'params', 'nav2_params.yaml'))
    except Exception:
        pass

    nav2_base_file = next((c for c in cands if c and os.path.isfile(c)), None)

    with tempfile.TemporaryDirectory() as tmpdir:
        if nav2_base_file is None:
            print('[INFO] Using synthetic Nav2 baseline parameter tree for offline test...')
            nav2_base_file = os.path.join(tmpdir, 'nav2_params.yaml')
            with open(nav2_base_file, 'w') as f:
                yaml.safe_dump(synthetic_nav2, f)
        else:
            print(f'[INFO] Using real Nav2 defaults: {nav2_base_file}')

        merged_out = os.path.join(tmpdir, 'amr_v2_merged_params.yaml')
        applied, missing = build_params(nav2_base_file, overrides_file, merged_out)

        check('overrides applied without syntax error', len(applied) > 0, f'{len(applied)} keys applied')
        with open(merged_out, 'r') as f:
            merged = yaml.safe_load(f)

        local_radius = merged['local_costmap']['local_costmap']['ros__parameters']['robot_radius']
        check('local costmap robot radius is 0.20m', abs(local_radius - 0.20) < 1e-6, f'radius={local_radius}')

        global_radius = merged['global_costmap']['global_costmap']['ros__parameters']['robot_radius']
        check('global costmap robot radius is 0.20m', abs(global_radius - 0.20) < 1e-6, f'radius={global_radius}')

        max_vx = merged['controller_server']['ros__parameters']['FollowPath']['max_vel_x']
        check('FollowPath max linear speed capped at 0.20 m/s', abs(max_vx - 0.20) < 1e-6, f'max_vel_x={max_vx}')

print('\nAMR V2 NAV SELFTEST:', 'PASSED' if ok_all else 'FAILED')
sys.exit(0 if ok_all else 1)
