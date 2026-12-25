from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    lc = LaunchConfiguration
    return LaunchDescription([
        DeclareLaunchArgument('port', default_value='8080', description='HTTP dashboard port'),
        DeclareLaunchArgument('map_name', default_value='room', description='Active map name for places'),
        DeclareLaunchArgument('maps_dir', default_value='~/maps', description='Directory holding maps and places'),
        DeclareLaunchArgument('max_manual_speed', default_value='0.22', description='Max manual linear speed (m/s)'),
        DeclareLaunchArgument('max_manual_yaw', default_value='0.7', description='Max manual angular speed (rad/s)'),
        Node(
            package='amr_base_v1_2',
            executable='dashboard_node_v1_2',
            name='dashboard_node_v1_2',
            output='screen',
            parameters=[{
                'port': ParameterValue(lc('port'), value_type=int),
                'map_name': lc('map_name'),
                'maps_dir': lc('maps_dir'),
                'max_manual_speed': ParameterValue(lc('max_manual_speed'), value_type=float),
                'max_manual_yaw': ParameterValue(lc('max_manual_yaw'), value_type=float),
            }],
        ),
    ])
