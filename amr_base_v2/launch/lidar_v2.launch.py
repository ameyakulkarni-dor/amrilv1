import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    cfg = os.path.join(get_package_share_directory('amr_base_v2'), 'config', 'ydlidar_x2_v2.yaml')
    lc = LaunchConfiguration
    return LaunchDescription([
        # Position of LiDAR relative to base_link: metres (x, y, z) and yaw (radians)
        # yaw 0.0 = LiDAR front matches robot front; 3.14159 = mounted backwards
        DeclareLaunchArgument('lidar_x', default_value='0.0'),
        DeclareLaunchArgument('lidar_y', default_value='0.0'),
        DeclareLaunchArgument('lidar_z', default_value='0.15'),
        DeclareLaunchArgument('lidar_yaw', default_value='0.0'),
        Node(package='ydlidar_ros2_driver', executable='ydlidar_ros2_driver_node',
             name='ydlidar_ros2_driver_node', output='screen', emulate_tty=True,
             parameters=[cfg]),
        Node(package='tf2_ros', executable='static_transform_publisher', name='base_to_laser',
             arguments=['--x', lc('lidar_x'), '--y', lc('lidar_y'), '--z', lc('lidar_z'),
                        '--yaw', lc('lidar_yaw'), '--pitch', '0.0', '--roll', '0.0',
                        '--frame-id', 'base_link', '--child-frame-id', 'laser_frame']),
    ])
