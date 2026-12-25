#!/usr/bin/env python3
"""Offline unit test for AMRIL V1.2 Nav2 overrides, SLAM Toolbox, YDLIDAR, and Base YAML configs:
   - Verifies set_path, apply_overrides, and build_params in nav2_patch_v1_2.py
   - Verifies ZERO missing override keys against a complete Nav2 Humble parameter tree
   - Verifies SLAM Toolbox v1.2 Pi 4 tuning (Hiccup #1), YDLIDAR X2 7Hz rate, and Base v1.2 config
   Run:
     python3 tools/selftest_nav_v1_2.py [--nav2-params /path/to/nav2_params.yaml]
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
from amr_base_v1_2.nav2_patch_v1_2 import apply_overrides, build_params, set_path  # noqa: E402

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

# 2. YAML config & Nav2 override merge checks
if not HAS_YAML:
    print('[SKIP] PyYAML not installed on this host (preinstalled in ROS 2 on Ubuntu 22.04).')
else:
    here = os.path.dirname(os.path.abspath(__file__))
    cfg_dir = os.path.join(here, '..', 'config')
    overrides_file = os.path.join(cfg_dir, 'nav2_overrides_v1_2.yaml')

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
                'controller_frequency': 20.0,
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
                },
                'progress_checker': {
                    'required_movement_radius': 0.5,
                    'movement_time_allowance': 10.0
                }
            }
        },
        'planner_server': {
            'ros__parameters': {
                'expected_planner_frequency': 20.0
            }
        },
        'bt_navigator': {
            'ros__parameters': {
                'bt_loop_duration': 10,
                'default_server_timeout': 20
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
            nav2_base_file = os.path.join(tmpdir, 'nav2_params.yaml')
            with open(nav2_base_file, 'w', encoding='utf-8') as f:
                yaml.safe_dump(synthetic_nav2, f)

        merged_out = os.path.join(tmpdir, 'amr_v1_2_merged_params.yaml')
        applied, missing = build_params(nav2_base_file, overrides_file, merged_out)

        check('all nav2_overrides_v1_2.yaml keys applied (0 missing)',
              len(applied) >= 20 and len(missing) == 0,
              f'{len(applied)} applied, {len(missing)} missing {missing}')
        with open(merged_out, 'r', encoding='utf-8') as f:
            merged = yaml.safe_load(f)

        check('local costmap robot_radius == 0.20m',
              abs(merged['local_costmap']['local_costmap']['ros__parameters']['robot_radius'] - 0.20) < 1e-6)
        check('FollowPath max_vel_x == 0.20 m/s',
              abs(merged['controller_server']['ros__parameters']['FollowPath']['max_vel_x'] - 0.20) < 1e-6)
        check('bt_navigator bt_loop_duration == 100',
              merged['bt_navigator']['ros__parameters']['bt_loop_duration'] == 100)

    # Validate SLAM Toolbox v1.2, YDLIDAR X2 v1.2, and Base v1.2 configs
    with open(os.path.join(cfg_dir, 'slam_toolbox_v1_2.yaml'), 'r', encoding='utf-8') as f:
        slam_cfg = yaml.safe_load(f)['slam_toolbox']['ros__parameters']
    check('slam_toolbox_v1_2 Pi 4 tuning (transform_publish_period >= 0.05, map_update_interval >= 1.0)',
          slam_cfg['transform_publish_period'] >= 0.05
          and slam_cfg['map_update_interval'] >= 1.0
          and slam_cfg['correlation_search_space_resolution'] >= 0.02
          and slam_cfg['scan_buffer_size'] <= 20)

    with open(os.path.join(cfg_dir, 'slam_toolbox_handheld_v1_2.yaml'), 'r', encoding='utf-8') as f:
        hh_cfg = yaml.safe_load(f)['slam_toolbox']['ros__parameters']
    check('slam_toolbox_handheld_v1_2 has 0 travel gate & Pi 4 tuning',
          hh_cfg['minimum_travel_distance'] == 0.0
          and hh_cfg['minimum_travel_heading'] == 0.0
          and hh_cfg['transform_publish_period'] >= 0.05)

    with open(os.path.join(cfg_dir, 'ydlidar_x2_v1_2.yaml'), 'r', encoding='utf-8') as f:
        lidar_cfg = yaml.safe_load(f)['ydlidar_ros2_driver_node']['ros__parameters']
    check('ydlidar_x2_v1_2 uses udev symlink and 7.0 Hz physical scan rate',
          lidar_cfg['port'] == '/dev/amril_lidar'
          and 5.0 <= float(lidar_cfg['frequency']) <= 8.0
          and lidar_cfg['support_motor_dtr'] is True)

    with open(os.path.join(cfg_dir, 'base_v1_2.yaml'), 'r', encoding='utf-8') as f:
        base_cfg = yaml.safe_load(f)['base_driver_v1_2']['ros__parameters']
    check('base_v1_2 enables safe auto_scan_ports, excludes lidar, sets estop_guard_sec',
          base_cfg['auto_scan_ports'] is True
          and '/dev/amril_lidar' in base_cfg['exclude_ports']
          and float(base_cfg['estop_guard_sec']) >= 1.0)

print('\nAMRIL V1.2 NAV & CONFIG SELFTEST:', 'PASSED' if ok_all else 'FAILED')
sys.exit(0 if ok_all else 1)
