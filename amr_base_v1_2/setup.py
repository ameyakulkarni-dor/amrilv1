import os
from glob import glob
from setuptools import setup

package_name = 'amr_base_v1_2'

setup(
    name=package_name,
    version='1.2.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        (os.path.join('share', package_name, 'config'), glob('config/*.yaml') + glob('config/*.rules')),
        (os.path.join('share', package_name, 'launch'), glob('launch/*.py')),
        (os.path.join('share', package_name, 'web'),
         glob('web/*.html') + glob('web/*.css') + glob('web/*.js') + glob('web/*.json')),
        (os.path.join('share', package_name, 'web', 'icons'), glob('web/icons/*.png')),
        (os.path.join('share', package_name, 'setup_pi'), glob('setup_pi/*')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    entry_points={'console_scripts': [
        'base_driver_v1_2 = amr_base_v1_2.base_driver_v1_2:main',
        'dashboard_node_v1_2 = amr_base_v1_2.dashboard_node_v1_2:main',
    ]},
)
