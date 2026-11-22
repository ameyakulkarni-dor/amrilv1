import os
from glob import glob
from setuptools import setup

package_name = 'amr_base_v2'

setup(
    name=package_name,
    version='0.4.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        (os.path.join('share', package_name, 'config'), glob('config/*.yaml')),
        (os.path.join('share', package_name, 'launch'), glob('launch/*.py')),
        (os.path.join('share', package_name, 'web'), glob('web/*')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    entry_points={'console_scripts': [
        'base_driver_v2 = amr_base_v2.base_driver_v2:main',
        'dashboard_node_v2 = amr_base_v2.dashboard_node_v2:main',
    ]},
)
