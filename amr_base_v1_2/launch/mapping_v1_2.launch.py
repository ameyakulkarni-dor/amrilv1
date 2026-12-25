import os
import tempfile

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

    out_params = os.path.join(tempfile.gettempdir(), 'amr_v1_2_slam_nav_params.yaml')
    build_params(
        os.path.join(nav2, 'params', 'nav2_params.yaml'),
        os.path.join(share, 'config', 'nav2_overrides_v1_2.yaml'),
        out_params,
    )

    actions = [
        # Base driver (motors, odometry, safe auto-reconnect, hardware E-STOP)
        IncludeLaunchDescription(
            src('amr_base_v1_2', 'launch', 'base_v1_2.launch.py'),
            launch_arguments={'port': arg('esp_port')}.items(),
        ),

        # LiDAR driver & static transform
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

        # SLAM Toolbox asynchronous mapping (Pi 4 tuned 1 Hz updates)
        IncludeLaunchDescription(
            src('slam_toolbox', 'launch', 'online_async_launch.py'),
            launch_arguments={
                'slam_params_file': os.path.join(share, 'config', 'slam_toolbox_v1_2.yaml'),
                'use_sim_time': 'false',
            }.items(),
        ),

        # Web Dashboard V1.2
        IncludeLaunchDescription(
            src('amr_base_v1_2', 'launch', 'dashboard_v1_2.launch.py'),
            launch_arguments={'port': arg('port'), 'map_name': arg('map_name')}.items(),
        ),
    ]

    # Optional Nav2 autonomous navigation on live SLAM map
    if arg('nav').lower() in ('true', '1', 'yes'):
        actions.append(
            IncludeLaunchDescription(
                src('nav2_bringup', 'launch', 'navigation_launch.py'),
                launch_arguments={
                    'params_file': out_params,
                    'use_sim_time': 'false',
                    'autostart': 'true',
                }.items(),
            )
        )

    return actions


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('lidar_port', default_value='auto',
                              description='LiDAR serial port ("auto" tries /dev/amril_lidar, by-path, /dev/ttyUSB0)'),
        DeclareLaunchArgument('lidar_x', default_value='0.0'),
        DeclareLaunchArgument('lidar_y', default_value='0.0'),
        DeclareLaunchArgument('lidar_z', default_value='0.15'),
        DeclareLaunchArgument('lidar_yaw', default_value='0.0'),
        DeclareLaunchArgument('port', default_value='8080'),
        DeclareLaunchArgument('map_name', default_value='room'),
        DeclareLaunchArgument('esp_port', default_value='/dev/amril_esp32',
                              description='Preferred ESP32 serial port (safe read-only auto-scan enabled)'),
        DeclareLaunchArgument('nav', default_value='true',
                              description='Enable Nav2 autonomous navigation while mapping'),
        OpaqueFunction(function=_setup),
    ])
