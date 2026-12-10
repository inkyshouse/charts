#!/usr/bin/env bash
# Install everything mapkit needs on Ubuntu 24.04 (run as root).
set -euo pipefail
cd "$(dirname "$0")"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
  gdal-bin python3-gdal qgis python3-qgis qgis-providers
pip install -q -r requirements.txt
python -W ignore -m mapkit prep   # builds data/basemap.gpkg (needed by QGIS renderer)
