import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _setup(context):
    params = os.path.join(get_package_share_directory('amr_base_v2'), 'config', 'base_v2.yaml')
    port = LaunchConfiguration('port').perform(context)
    return [
        Node(
            package='amr_base_v2',
            executable='base_driver_v2',
            name='base_driver_v2',
            output='screen',
            parameters=[params, {'port': str(port)}]
        ),
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('port', default_value='/dev/ttyUSB1',
                              description='Serial port for ESP32 (e.g. /dev/ttyUSB1 or /dev/ttyUSB0)'),
        OpaqueFunction(function=_setup),
    ])
