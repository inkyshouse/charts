"""Projections, regions and basemap layers (no third-party imports, so the
QGIS renderer running under the system Python can share it)."""

# name -> (proj string template, human label). {lon0} / {lat0} are filled in.
PROJECTIONS = {
    "equal-earth":  ("+proj=eqearth +lon_0={lon0}", "Equal Earth (equal-area)"),
    "robinson":     ("+proj=robin +lon_0={lon0}", "Robinson (compromise)"),
    "winkel":       ("+proj=wintri +lon_0={lon0}", "Winkel Tripel (compromise)"),
    "natural-earth": ("+proj=natearth +lon_0={lon0}", "Natural Earth (compromise)"),
    "mollweide":    ("+proj=moll +lon_0={lon0}", "Mollweide (equal-area)"),
    "eckert4":      ("+proj=eck4 +lon_0={lon0}", "Eckert IV (equal-area)"),
    "hammer":       ("+proj=hammer +lon_0={lon0}", "Hammer (equal-area)"),
    "plate-carree": ("+proj=eqc +lon_0={lon0}", "Plate Carrée (equirectangular)"),
    "mercator":     ("+proj=merc +lon_0={lon0}", "Mercator (conformal; distorts area)"),
    "orthographic": ("+proj=ortho +lon_0={lon0} +lat_0={lat0}", "Orthographic (globe view)"),
    "albers-usa":   ("EPSG:5070", "Albers Equal-Area Conic (CONUS)"),
    "lambert-europe": ("EPSG:3035", "Lambert Azimuthal Equal-Area (Europe)"),
    "polar-north":  ("+proj=laea +lat_0=90 +lon_0={lon0}", "Lambert Azimuthal Equal-Area (North Pole)"),
    "polar-south":  ("+proj=laea +lat_0=-90 +lon_0={lon0}", "Lambert Azimuthal Equal-Area (South Pole)"),
}

# region -> (lon/lat clip box or None, default projection, layer)
REGIONS = {
    "world":  (None, "equal-earth", "countries"),
    "usa":    ((-125.5, 24, -66.5, 49.6), "albers-usa", "states"),
    "usa-counties": ((-125.5, 24, -66.5, 49.6), "albers-usa", "counties"),
    "europe": ((-25, 34, 45, 72), "lambert-europe", "countries"),
    "africa": ((-26, -37, 60, 38), "+proj=laea +lat_0=5 +lon_0=17", "countries"),
    "south-america": ((-93, -57, -30, 15), "+proj=laea +lat_0=-20 +lon_0=-60", "countries"),
    "asia":   ((25, -12, 180, 80), "+proj=aea +lat_1=15 +lat_2=65 +lat_0=30 +lon_0=95", "countries"),
    "arctic": ((-180, 45, 180, 90), "polar-north", "countries"),
}

LAYER_FILES = {
    "countries": "countries-50m.geojson",
    "countries-110m": "countries-110m.geojson",
    "land": "land-50m.geojson",
    "states": "us-states-10m.geojson",
    "counties": "us-counties-10m.geojson",
}

# cleaned copies of the layers above (dateline-split, valid), built by `python -m mapkit prep`
BASEMAP_GPKG = "basemap.gpkg"

US_TERRITORIES = ["Alaska", "Hawaii", "Puerto Rico", "United States Virgin Islands", "Guam",
                  "Commonwealth of the Northern Mariana Islands", "American Samoa"]
US_TERRITORY_FIPS = ["02", "15", "72", "78", "66", "69", "60"]
