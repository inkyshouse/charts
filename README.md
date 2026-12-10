# charts — custom styled maps

Pretty maps from custom color palettes, in any projection. Drop a reference image in
`samples/`, pull its colors into a palette, and render maps in that style with either
renderer:

| Renderer | Run with | Good for |
|---|---|---|
| **mapkit** (geopandas + matplotlib) | `python -m mapkit render ...` | fast iteration, vintage water lines, globe views |
| **QGIS** (PyQGIS, headless) | `/usr/bin/python3.12 qgis/render_qgis.py ...` | QGIS paint effects (glows, shadows), PDF/SVG, an editable `.qgz` project |

Both read the same palette files and the same projection/region catalog (`mapkit/catalog.py`).

## Setup

```bash
./setup.sh                 # apt: GDAL/OGR + QGIS 3.34; pip: requirements.txt; builds data/basemap.gpkg
```

PyQGIS is bound to the system Python (`/usr/bin/python3.12`); mapkit runs on whichever
Python has `requirements.txt` installed.

## Workflow: emulate a style from a sample

```bash
# 1. pull a palette from an image (k-means in CIELAB, roles guessed)
python -m mapkit extract samples/my-favourite-map.jpg --name vintage
#    -> palettes/vintage.json + out/swatch-vintage.png  (review it; hand-edit roles freely)

# 2. render
python -m mapkit render --palette vintage --projection robinson --title "The World"
/usr/bin/python3.12 qgis/render_qgis.py --palette vintage --region europe -o out/europe.pdf
```

The extractor guesses which colour is water, land and so on. It's a starting point, so
check the swatch and swap colours in the JSON as needed.

## Palettes (`palettes/*.json`)

Colour roles: `background`, `water`, `land`, `border`, `coast`, `graticule`, `text`,
`nodata`, optional `context` (neighbouring land on regional maps), plus `ramp`
(ordered, light→dark, for data) and `categorical` (for highlights).

`effects` (all optional):

| key | renderer | effect |
|---|---|---|
| `water_lines` (int) | mapkit | concentric coastline ripples (vintage atlas look) |
| `glow` | both | soft halo around the globe |
| `shadow`, `shadow_color` | both | offset drop shadow under land |
| `grain` (0–0.1) | mapkit | paper texture |
| `halo_mm`, `halo_opacity` | QGIS | coastal outer glow |
| `inner_glow` (color) | QGIS | inner glow on land |
| `coast_width`, `border_width`, `graticule_alpha`, `font`, `context_mix` | mapkit/QGIS | line weights, fonts, neighbour tint |

Starters: `atlas` (classic), `midnight` (dark), `risograph` (print inks).

## Projections and regions

`python -m mapkit list` shows them. Named projections: equal-earth, robinson, winkel,
natural-earth, mollweide, eckert4, hammer, plate-carree, mercator, orthographic (globe),
albers-usa, lambert-europe, polar-north, polar-south. `--projection` also takes any PROJ
string or EPSG code, e.g. `--projection "+proj=laea +lat_0=-15 +lon_0=-60"`.
`--lon0` recentres world maps (e.g. `--lon0 150` for a Pacific view); `--lat0` tilts globes.

Regions: world, usa, usa-counties, europe, africa, south-america, asia, arctic, and `fit`
(frames your own layer with an equal-area projection centred on it).

Equal-area projections are the defaults for regional and thematic maps, because colouring by area on
Mercator exaggerates high latitudes.

## Your own data (OGR)

`--layer` takes any vector file GDAL/OGR can read: shapefile, GeoPackage, GeoJSON,
KML, FlatGeobuf, etc. Use `file.gpkg|layername` for multi-layer files, and `--key` for
the field to join on.

```bash
ogrinfo -so mydata.gpkg                                   # inspect layers/fields
ogr2ogr -t_srs EPSG:4326 -makevalid clean.gpkg raw.shp    # reproject + repair
python -m mapkit render --layer clean.gpkg --region fit --key NAME --palette atlas
```

## Choropleths

CSV with a key column and a numeric value column:

```bash
python -m mapkit render --region usa --data examples/us_state_area_km2.csv \
  --data-label "Area (km²)" --scheme Quantiles --classes 5
```

Classification: any mapclassify scheme (`NaturalBreaks`, `Quantiles`, `EqualInterval`, …)
or `--breaks` for fixed breaks. Use fixed breaks when maps must be compared with each other.
QGIS takes `--scheme jenks|quantile|equal`. No-data renders in the palette's `nodata` grey.
Colour by rates or densities, not raw counts.

`examples/` holds country and state areas computed from the basemap geometry (equal-area
projections). They're there to try the pipeline with; swap in your own data.

## Data

`data/` is Natural Earth (public domain) via the `world-atlas` and `us-atlas` packages
(ISC license, see `data/LICENSE-*`). `data/basemap.gpkg` (not committed; generated) is the cleaned copy (polygons
split at the dateline and repaired) built by `python -m mapkit prep`.
