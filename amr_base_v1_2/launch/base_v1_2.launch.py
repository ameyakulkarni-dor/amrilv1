import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _setup(context):
    params = os.path.join(get_package_share_directory('amr_base_v1_2'), 'config', 'base_v1_2.yaml')
    port = LaunchConfiguration('port').perform(context)
    auto_scan = LaunchConfiguration('auto_scan_ports').perform(context).lower() in ('true', '1', 'yes')
    return [
        Node(
            package='amr_base_v1_2',
            executable='base_driver_v1_2',
            name='base_driver_v1_2',
            output='screen',
            parameters=[params, {'port': str(port), 'auto_scan_ports': auto_scan}],
        ),
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument(
            'port',
            default_value='/dev/amril_esp32',
            description='Preferred serial port for ESP32 (falls back to safe read-only scan if unavailable)',
        ),
        DeclareLaunchArgument(
            'auto_scan_ports',
            default_value='true',
            description='Enable safe read-only handshake discovery across /dev/ttyUSB* and /dev/ttyACM*',
        ),
        OpaqueFunction(function=_setup),
    ])
