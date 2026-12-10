# charts — custom styled maps

Pretty maps from custom color palettes, in any projection. Drop a reference image in
`samples/`, pull its colors into a palette, and render maps in that style with either
renderer:

| Renderer | Run with | Good for |
|---|---|---|
| **mapkit** (geopandas + matplotlib) | `python -m mapkit render ...` | fast iteration, vintage water lines, globe views |
| **QGIS** (PyQGIS, headless) | `/usr/bin/python3.12 qgis/render_qgis.py ...` | QGIS paint effects (glows, shadows), PDF/SVG, an editable `.qgz` project |
| **Blender** (Cycles) | `python -m mapkit render3d ...` | real light and shadow: paper-cutout land, tilted 3D prism choropleths |
| **Inkscape** (SVG) | `python -m mapkit svg ...` | layered, labelled vector file to hand-finish; PNG/PDF via Inkscape |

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

Phone photos of printed maps usually have a colour cast from room light. Add `--balance`
to white-balance on the brightest pixels before clustering. That fixes the hue, but it also
turns cream paper grey, so for paper-coloured roles trust your eye over the numbers.

## Inkscape: layered SVG for hand finishing

`svg` takes every `render` option and writes an SVG built for Inkscape:

- **Named layers:** Background, Water, Graticule, Water lines, Land (context), Features,
  Coastline, Labels, Frame, Title, Legend, Credit, Texture. Lock, hide or restyle each one
  from Inkscape's Layers panel.
- **One path per feature**, labelled with its name (e.g. `France`), so you can select a
  country directly in the Objects panel. Choropleth paths carry `data-value`.
- **Automatic labels as real text**, placed at each feature's visual centre, sized by
  area, with a halo and a colour picked for contrast (WCAG 4.5:1) against the fill.
  Drag, retype or restyle them freely. `--no-labels` turns them off.
- **Effects as SVG filters** (land shadow, coastal glow, paper grain), adjustable in
  Filters → Filter Editor.

```bash
python -m mapkit svg --palette atlas --region europe --title "Europe" --export png pdf
inkscape out/europe-default-atlas.svg      # open it and finish by hand
```

`--export png pdf eps` renders through the Inkscape CLI. PDFs have text converted to
outlines, so they print the same everywhere. After hand edits, re-export with
`inkscape file.svg --export-type=pdf`.

## 3D renders with Blender

`render3d` takes every `render` option plus camera and light controls. mapkit projects and
triangulates the map, `blender/render_scene.py` builds bevelled meshes, lights them from the
north-west (the cartographic convention) and renders with Cycles plus denoising, and the
title/legend are added around the result.

```bash
# flat paper-cutout look
python -m mapkit render3d --palette risograph --region usa --title "Lower 48"
# 3D prism choropleth: height ∝ value, viewed at an angle
python -m mapkit render3d --region usa --data examples/us_state_area_km2.csv \
  --data-label "Area (km²)" --scheme Quantiles --tilt 50
```

| option | default | |
|---|---|---|
| `--tilt` | 0 | camera tilt from straight down (35–55 for prisms) |
| `--azimuth` | 0 | camera heading (0 = looking north) |
| `--land-height` | 0.06 | land thickness (map's long side = 10) |
| `--max-height` | 1.2 | prism height of the largest `--data` value |
| `--sun AZ EL` | -45 50 | light direction (degrees from north) and elevation |
| `--samples` | 64 | Cycles samples (denoised; 32 is fine for drafts) |
| `--keep-scene` | off | also save a `.blend` to open in Blender |

A 2400 px render takes about 20–40 s on 4 CPU cores. Palette `effects` for 3D: `bevel`,
`roughness`, `ambient` (0–1; lower means darker shadows), `sun_softness` (degrees).
Prism heights are proportional to the value from a zero base, so a prism twice as tall
means twice the value.

Blender runs from `/opt/bpy-venv` (the official `bpy` build from PyPI, which needs Python 3.11;
Ubuntu's own `blender` package has no denoiser). Point `MAPKIT_BLENDER_PYTHON` elsewhere if needed.

## Nautical relief charts: the island series

```bash
python -m mapkit chart                        # all three sheets -> out/chart-<island>.png
python -m mapkit chart iceland                # one sheet
python -m mapkit chart "Faroe Islands" --bbox -7.8 61.3 -6.2 62.45   # any area, same design
```

Sheets: `nova-scotia`, `iceland`, `kerguelen`. Every sheet shares one design so the set reads
as a series: a Lambert conformal conic projection fitted to each sheet (standard parallels
at 1/6 and 5/6 of its latitude span; Iceland uses its national ISN93 parameters), so shapes
are true and the scale bars hold to within 0.1% everywhere on the sheet. Also a common frame
aspect, the same tints, contour intervals and legend. Each sheet has:

- muted height and depth tints under a hillshade (`palettes/nautical.json` → `relief`)
- brown contours every 100 m with labelled 500 m index contours, and blue depth contours
- soundings sampled from the depth grid (italic, as on charts; not for navigation)
- a chart border barred in degrees and minutes, a locator globe in the lower-right corner
  (orthographic, centred on the sheet, its extent outlined in magenta), and nautical-mile
  and kilometre scale bars

Place names: `places/<sheet>.json` lists which features to name (towns, water, capes,
regions, peaks, ice, islands, lakes, plus sea names with an approximate position). GeoNames
(CC BY 4.0, cached in `data/gazetteer/`) supplies each feature's location, type, population
and height. Edit the lists freely: an entry can be a name, `[name, label]`, or
`{"name": ..., "near": [lon, lat]}` to pick between same-named features. Labels follow
chart conventions (italic blue water, letterspaced regions and ice caps, upright towns
with dots sized by population, peaks with GeoNames heights). They are placed by priority
and dropped when they would collide. `--no-labels` gives a plain sheet. Names GeoNames
can't find are printed when the chart renders.

Roads: Natural Earth 10m roads (public domain, cached in `data/naturalearth/`) as main
highways, other main roads and dashed ferry routes, with route-number shields placed
around the place names. They are generalised for small scales, so at sheet scale a road
can sit slightly off the coast. `--no-roads` leaves them out. Kerguelen has none in the
data, which matches reality.

Elevation comes from the AWS Terrain Tiles (Terrarium PNGs; SRTM, GMTED2010, ETOPO1 and
national DEMs), cached in `data/tiles/`. `mapkit/relief.py` repairs their known faults:
zoom 11+ has no depths (capped at 10), seam rows and spikes are median-filtered, and
patches stored as 0 m or 1 m over open water are refilled from a coarser zoom.

### Print-ready sheets

```bash
python -m mapkit print                         # whole series, 20x20 in, PDF + 300 dpi PNG -> out/print/
python -m mapkit print iceland --size 50x70cm --formats pdf tif
```

Sizes are width x height: `20x20in` (the islands' default), `20x30in` (Palestine's default),
`24x24in`, `16x16in`, `50x50cm`, `18x24in`, `24x36in`, `16x20in`, `50x70cm` (portrait;
`24x18in`, `36x24in`, `20x16in`, `70x50cm` for landscape), `A3`, `A2`, `A1` (landscape), or
any `WxH` in `in`/`cm`/`mm`.
The sheet is laid out at 12 in wide and scaled up to the page, so type and line weights grow
with it, and the map frame takes whatever shape the page leaves. The PDF is true size:
text, contours, roads and borders are vectors, with TrueType fonts embedded, and only the
relief is an image at the print resolution. The PNG/TIFF carries 300 dpi metadata. For
print, elevation is fetched at higher zoom (up to 10; 11 gives beaded coastlines).

### Historical sheet: Palestine, 1943

```bash
python -m mapkit chart palestine          # screen version
python -m mapkit print palestine          # 20 x 30 in portrait, PDF + 300 dpi PNG
```

The same style as the island series on a taller page, with period details (`EXTRA` in
`mapkit/nautical.py`, data handling in `mapkit/historic.py`):

- Projection: Cassini–Soldner on the Palestine Grid (1923, EPSG:28191), the Survey of
  Palestine's own grid.
- Frontier of the Mandate rebuilt from Natural Earth: Israel + West Bank + Gaza, minus the
  Golan Heights and Shebaa Farms, plus the whole Sea of Galilee. Today's lines with Egypt,
  Jordan and Lebanon follow the 1906, 1922 and 1923 boundaries. The al-Hamma enclave is not
  shown.
- Inland water from a mask rather than "below 0 m = sea", because the Jordan valley lies
  below sea level: sea is water connected to the frame edge, the Dead Sea is flooded from the
  DEM to its 1943 level (−392 m), the Sea of Galilee comes from Natural Earth, and Lake Huleh
  (drained in the 1950s) is an ellipse of its recorded size. Land below sea level gets the
  lowest tint and dashed contours every 100 m.
- Names in English as the Mandate government used them (Lydda, Beisan, Majdal, Safad,
  Akaba ...) with the Arabic name beneath in Arabic script (`ar` in `places/palestine.json`,
  set in Amiri, `fonts-hosny-amiri`; matplotlib 3.11+ shapes and orders the Arabic itself).
  Town markers are graduated by population at the end of 1944 (`pop1944`, from the
  Government of Palestine's Village Statistics 1945, rounded), with a legend; towns beyond
  Palestine (`outside`) get an open circle. Every marker is drawn, then labels are fitted
  around them (`side` sets a preferred side in crowded places, `priority` overrides the
  order). Free-standing labels for territories, regions and lakes (`labels`).
- Main roads c. 1943 (`roads`, as waypoint lists over `road_points`): each leg is drawn
  along the shortest present-day Natural Earth road between its waypoints (the Mandate's
  main roads mostly survive as modern ones), straight where no road fits within 1.5x the
  direct distance. Post-1948 roads such as the Arava road to Eilat are simply not listed.
- Railways c. 1943 (`railways` over `rail_points`): Palestine Railways (the Haifa - Tulkarm -
  Lydda main line, Jaffa - Jerusalem, Lydda - Gaza - El Arish towards Kantara, the Jezreel
  Valley line Haifa - Beisan - Samakh - Deraa, and the Haifa - Acre - Naqura line of 1942) and
  the Hejaz Railway in Transjordan and Syria, drawn station to station; positions are
  approximate (about 1-2 km), with shore points so lines follow the coast; drawn with the
  cross-tie railway symbol.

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
| `graticule_step` (degrees) | all | default grid spacing; `--graticule N` overrides |

Starters: `atlas` (classic), `midnight` (dark), `risograph` (print inks).

From the samples in `samples/` (each JSON has a `source` note):

| palette | emulates |
|---|---|
| `landsat-cir` | EPA Landsat colour-infrared prints: red vegetation, black water, cyan-white urban |
| `dutch-atlas` | Dutch school atlas: hypsometric green→brown ramp, pale sea, red borders, serif type |
| `industry-map` | two-ink atlas print: black + orange on cream, hatched coastal water |
| `usgs-topo` | USGS topo sheet: sage land, blue water, red 2° grid, brown contour ramp |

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
