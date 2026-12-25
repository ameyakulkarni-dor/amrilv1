import os
import tempfile
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration

from amr_base_v1_2.nav2_patch_v1_2 import build_params


def _setup(context):
    share = get_package_share_directory('amr_base_v1_2')
    nav2 = get_package_share_directory('nav2_bringup')
    arg = lambda n: LaunchConfiguration(n).perform(context)
    src = lambda pkg, *p: PythonLaunchDescriptionSource(
        os.path.join(get_package_share_directory(pkg), *p))

    # Resolve map path from map or map_name argument
    raw_map = arg('map')
    map_name = arg('map_name')
    if map_name and map_name != 'default':
        candidate = os.path.expanduser(f'~/maps/{map_name}.yaml')
        if os.path.isfile(candidate):
            map_path = candidate
        else:
            map_path = os.path.expanduser(raw_map)
    else:
        map_path = os.path.expanduser(raw_map)

    if not os.path.isfile(map_path):
        raise RuntimeError(
            f'Map file not found: {map_path}\n'
            'Create one first (via mapping_v1_2.launch.py and Save Map) '
            'or pass map_name:=<name> / map:=/full/path/to/map.yaml'
        )

    map_stem = Path(map_path).stem
    maps_dir = os.path.dirname(os.path.abspath(map_path))

    out = os.path.join(tempfile.gettempdir(), 'amr_v1_2_nav2_params.yaml')
    applied, missing = build_params(
        os.path.join(nav2, 'params', 'nav2_params.yaml'),
        os.path.join(share, 'config', 'nav2_overrides_v1_2.yaml'),
        out,
    )
    print(f'[amr_base_v1_2] Nav2 overrides: {len(applied)} applied, {len(missing)} not found {missing}')

    return [
        IncludeLaunchDescription(
            src('amr_base_v1_2', 'launch', 'base_v1_2.launch.py'),
            launch_arguments={'port': arg('esp_port')}.items(),
        ),
        IncludeLaunchDescription(
            src('amr_base_v1_2', 'launch', 'lidar_v1_2.launch.py'),
            launch_arguments={
                'lidar_port': arg('lidar_port'),
                'lidar_x': arg('lidar_x'),
                'lidar_y': arg('lidar_y'),
                'lidar_z': arg('lidar_z'),
                'lidar_yaw': arg('lidar_yaw'),
            }.items(),
        ),
        IncludeLaunchDescription(
            src('nav2_bringup', 'launch', 'bringup_launch.py'),
            launch_arguments={
                'map': map_path,
                'params_file': out,
                'slam': 'False',
                'use_sim_time': 'false',
                'autostart': 'true',
            }.items(),
        ),
        IncludeLaunchDescription(
            src('amr_base_v1_2', 'launch', 'dashboard_v1_2.launch.py'),
            launch_arguments={'port': arg('port'), 'map_name': map_stem, 'maps_dir': maps_dir}.items(),
        ),
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('map', default_value='~/maps/room.yaml', description='Full path to map YAML'),
        DeclareLaunchArgument('map_name', default_value='default', description='Map name in ~/maps/ (e.g. staffroom)'),
        DeclareLaunchArgument('esp_port', default_value='/dev/amril_esp32',
                              description='Preferred ESP32 serial port (safe read-only auto-scan enabled)'),
        DeclareLaunchArgument('lidar_port', default_value='auto',
                              description='LiDAR serial port ("auto" tries /dev/amril_lidar, by-path, /dev/ttyUSB0)'),
        DeclareLaunchArgument('port', default_value='8080', description='Web dashboard HTTP port'),
        DeclareLaunchArgument('lidar_x', default_value='0.0'),
        DeclareLaunchArgument('lidar_y', default_value='0.0'),
        DeclareLaunchArgument('lidar_z', default_value='0.15'),
        DeclareLaunchArgument('lidar_yaw', default_value='0.0'),
        OpaqueFunction(function=_setup),
    ])
