import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _resolve_lidar_port(requested):
    if requested and requested.lower() != 'auto':
        return requested
    fallbacks = [
        '/dev/amril_lidar',
        '/dev/serial/by-path/platform-fd500000.pcie-pci-0000:01:00.0-usb-0:1.1:1.0-port0',
        '/dev/ttyUSB0',
    ]
    for path in fallbacks:
        if os.path.exists(path):
            return path
    return '/dev/amril_lidar'


def _setup(context):
    cfg = os.path.join(get_package_share_directory('amr_base_v1_2'), 'config', 'ydlidar_x2_v1_2.yaml')
    arg = lambda n: LaunchConfiguration(n).perform(context)
    resolved_port = _resolve_lidar_port(arg('lidar_port'))
    return [
        Node(
            package='ydlidar_ros2_driver',
            executable='ydlidar_ros2_driver_node',
            name='ydlidar_ros2_driver_node',
            output='screen',
            emulate_tty=True,
            parameters=[cfg, {'port': resolved_port}],
        ),
        Node(
            package='tf2_ros',
            executable='static_transform_publisher',
            name='base_to_laser',
            arguments=[
                '--x', arg('lidar_x'),
                '--y', arg('lidar_y'),
                '--z', arg('lidar_z'),
                '--yaw', arg('lidar_yaw'),
                '--pitch', '0.0',
                '--roll', '0.0',
                '--frame-id', 'base_link',
                '--child-frame-id', 'laser_frame',
            ],
        ),
    ]


def generate_launch_description():
    return LaunchDescription([
        # Position of LiDAR relative to base_link: metres (x, y, z) and yaw (radians)
        # yaw 0.0 = LiDAR front matches robot front; 3.14159 = mounted backwards
        DeclareLaunchArgument('lidar_port', default_value='auto',
                              description='LiDAR serial port ("auto" tries /dev/amril_lidar, by-path, /dev/ttyUSB0)'),
        DeclareLaunchArgument('lidar_x', default_value='0.0'),
        DeclareLaunchArgument('lidar_y', default_value='0.0'),
        DeclareLaunchArgument('lidar_z', default_value='0.15'),
        DeclareLaunchArgument('lidar_yaw', default_value='0.0'),
        OpaqueFunction(function=_setup),
    ])
