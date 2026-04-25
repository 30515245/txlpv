#!/usr/bin/env python3
"""
PV1 - 光伏屋顶卫星图识别系统
安装配置脚本
"""

from setuptools import setup, find_packages

with open("README.md", "r", encoding="utf-8") as fh:
    long_description = fh.read()

with open("requirements.txt", "r", encoding="utf-8") as fh:
    requirements = [line.strip() for line in fh if line.strip() and not line.startswith("#")]

setup(
    name="pv1-rooftop-detector",
    version="2.0.0",
    author="PV1 Team",
    description="光伏屋顶卫星图识别系统 - 从高德/百度/天地图获取企业屋顶卫星图",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/yourusername/pv1",
    packages=find_packages(),
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "Topic :: Scientific/Engineering :: GIS",
        "License :: OSI Approved :: MIT License",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
    ],
    python_requires=">=3.8",
    install_requires=requirements,
    entry_points={
        "console_scripts": [
            "pv1-init=src.init_project:main",
            "pv1-download=src.pv:main",
            "pv1-annotate=src.annotator:main",
            "pv1-export=src.export_report:main",
            "pv1-clear=src.clear_data:main",
        ],
    },
)
