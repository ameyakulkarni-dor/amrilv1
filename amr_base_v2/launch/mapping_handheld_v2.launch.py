"""Map by carrying/pushing the robot by hand: LiDAR + SLAM only, no motors, no wheel odometry.
    ros2 launch amr_base_v2 mapping_handheld_v2.launch.py
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    share = get_package_share_directory('amr_base_v2')
    lc = LaunchConfiguration
    src = lambda pkg, *p: PythonLaunchDescriptionSource(
        os.path.join(get_package_share_directory(pkg), *p))

    return LaunchDescription([
        DeclareLaunchArgument('lidar_x', default_value='0.0'),
        DeclareLaunchArgument('lidar_y', default_value='0.0'),
        DeclareLaunchArgument('lidar_z', default_value='0.15'),
        DeclareLaunchArgument('lidar_yaw', default_value='0.0'),
        DeclareLaunchArgument('port', default_value='8080'),
        DeclareLaunchArgument('map_name', default_value='room'),

        IncludeLaunchDescription(
            src('amr_base_v2', 'launch', 'lidar_v2.launch.py'),
            launch_arguments={'lidar_x': lc('lidar_x'), 'lidar_y': lc('lidar_y'),
                              'lidar_z': lc('lidar_z'), 'lidar_yaw': lc('lidar_yaw')}.items()),

        # Fake static odom frame for handheld mode
        Node(package='tf2_ros', executable='static_transform_publisher', name='fake_odom',
             arguments=['--x', '0', '--y', '0', '--z', '0',
                        '--yaw', '0', '--pitch', '0', '--roll', '0',
                        '--frame-id', 'odom', '--child-frame-id', 'base_link']),

        # SLAM Toolbox with handheld params (no travel distance gate)
        IncludeLaunchDescription(
            src('slam_toolbox', 'launch', 'online_async_launch.py'),
            launch_arguments={'slam_params_file': os.path.join(share, 'config', 'slam_toolbox_handheld_v2.yaml'),
                              'use_sim_time': 'false'}.items()),

        # Web Dashboard
        IncludeLaunchDescription(
            src('amr_base_v2', 'launch', 'dashboard_v2.launch.py'),
            launch_arguments={'port': lc('port'), 'map_name': lc('map_name')}.items()),
    ])
