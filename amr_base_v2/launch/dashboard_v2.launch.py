import os

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    lc = LaunchConfiguration
    return LaunchDescription([
        DeclareLaunchArgument('port', default_value='8080', description='HTTP dashboard port'),
        DeclareLaunchArgument('map_name', default_value='room', description='Active map name for places'),
        DeclareLaunchArgument('maps_dir', default_value='~/maps', description='Directory holding maps and places'),
        DeclareLaunchArgument('max_manual_speed', default_value='0.15', description='Max linear speed in mapping'),
        DeclareLaunchArgument('max_manual_yaw', default_value='0.6', description='Max angular speed in mapping'),
        Node(
            package='amr_base_v2',
            executable='dashboard_node_v2',
            name='dashboard_node_v2',
            output='screen',
            parameters=[{
                'port': lc('port'),
                'map_name': lc('map_name'),
                'maps_dir': lc('maps_dir'),
                'max_manual_speed': lc('max_manual_speed'),
                'max_manual_yaw': lc('max_manual_yaw'),
            }]
        )
    ])
