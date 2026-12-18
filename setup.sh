#!/usr/bin/env bash
# Install everything mapkit needs on Ubuntu 24.04 (run as root).
set -euo pipefail
cd "$(dirname "$0")"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
  gdal-bin python3-gdal qgis python3-qgis qgis-providers inkscape fonts-hosny-amiri
pip install -q -r requirements.txt
# Blender: the official build from PyPI (bpy) includes the denoiser; it needs Python 3.11
python3.11 -m venv /opt/bpy-venv
/opt/bpy-venv/bin/pip install -q "bpy==4.2.*" numpy
python -W ignore -m mapkit prep   # builds data/basemap.gpkg (needed by QGIS renderer)
