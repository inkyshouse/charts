"""Command line: python -m mapkit <command> ...

  extract  IMAGE [--name NAME] [--k 10]     sample image -> palettes/NAME.json + swatch
  swatch   PALETTE                          draw a swatch card for a palette
  render   [options]                        draw a map (see --help)
  list                                      list palettes, projections and regions
  prep                                      write cleaned basemaps to data/basemap.gpkg (for QGIS/OGR)
  render3d [render options] [--tilt ...]    3D render in Blender (raised land, prisms, soft shadows)
  svg      [render options] [--export ...]  layered, labelled SVG for Inkscape (+ PNG/PDF via Inkscape)
"""
import argparse
from pathlib import Path

from .catalog import PROJECTIONS, REGIONS, LAYER_FILES

OUT = Path(__file__).resolve().parent.parent / "out"


def main():
    p = argparse.ArgumentParser(prog="mapkit")
    sub = p.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("extract", help="pull a palette from a sample image")
    e.add_argument("image")
    e.add_argument("--name")
    e.add_argument("--k", type=int, default=10, help="number of colors to find")
    e.add_argument("--balance", action="store_true",
                   help="white-balance first (for phone photos of printed maps)")

    s = sub.add_parser("swatch")
    s.add_argument("palette")

    sub.add_parser("list")
    sub.add_parser("prep", help="write cleaned basemap layers to data/basemap.gpkg")

    r = sub.add_parser("render", help="render a map")
    r3 = sub.add_parser("render3d", help="render a 3D map in Blender")
    rs = sub.add_parser("svg", help="layered, labelled SVG for Inkscape")
    for r in (r, r3, rs):
        r.add_argument("--palette", default="atlas")
        r.add_argument("--region", default="world", choices=list(REGIONS) + ["fit"],
                       help="'fit' frames the extent of --layer")
        r.add_argument("--projection", help="name from `list`, or any PROJ/EPSG string")
        r.add_argument("--lon0", type=float, default=0, help="central meridian")
        r.add_argument("--lat0", type=float, default=20, help="center latitude (orthographic)")
        r.add_argument("--layer", help=f"built-in ({', '.join(LAYER_FILES)}) or a path to any OGR file "
                                       "(shapefile, GeoPackage, GeoJSON...; 'file.gpkg|layer' picks a layer)")
        r.add_argument("--key", default="name", help="feature field for --highlight / --data joins")
        r.add_argument("--title")
        r.add_argument("--subtitle")
        r.add_argument("--highlight", nargs="*", default=[], help="feature names to color")
        r.add_argument("--data", help="CSV with name,value columns for a choropleth")
        r.add_argument("--data-label", default="", help="legend title, include units")
        r.add_argument("--classes", type=int, default=5)
        r.add_argument("--scheme", default="NaturalBreaks", help="mapclassify scheme (NaturalBreaks, Quantiles, EqualInterval...)")
        r.add_argument("--breaks", type=float, nargs="*", help="manual class upper bounds")
        r.add_argument("--graticule", type=int, default=None,
                       help="grid step in degrees, 0 = off (default: palette's graticule_step, else 30)")
        r.add_argument("--width", type=float, default=12)
        r.add_argument("--dpi", type=int, default=200)
        r.add_argument("-o", "--out")
    rs.add_argument("--no-labels", action="store_true", help="skip automatic feature labels")
    rs.add_argument("--export", nargs="*", default=[], metavar="EXT",
                    help="also export with Inkscape: png pdf eps (e.g. --export png pdf)")
    r3.add_argument("--tilt", type=float, default=0, help="camera tilt from straight down, degrees (try 35-55)")
    r3.add_argument("--azimuth", type=float, default=0, help="camera heading, degrees (0 = looking north)")
    r3.add_argument("--land-height", type=float, default=0.06, help="land thickness (map long side = 10)")
    r3.add_argument("--max-height", type=float, default=1.2, help="height of the largest --data value")
    r3.add_argument("--sun", type=float, nargs=2, default=[-45, 50], metavar=("AZIMUTH", "ELEVATION"))
    r3.add_argument("--samples", type=int, default=64)
    r3.add_argument("--keep-scene", action="store_true", help="also save the .blend file")
    c = sub.add_parser("chart", help="nautical relief chart of an island (or the whole series)")
    c.add_argument("islands", nargs="*", help="nova-scotia, iceland, kerguelen (default: the whole series)")
    c.add_argument("--palette", default="nautical")
    c.add_argument("--bbox", type=float, nargs=4, metavar=("LON0", "LAT0", "LON1", "LAT1"),
                   help="custom area (use with one name, which becomes the title)")
    c.add_argument("--width", type=float, default=12)
    c.add_argument("--dpi", type=int, default=250)
    c.add_argument("-o", "--out", help="output file (single island only)")
    c.add_argument("--no-labels", action="store_true", help="omit place names")
    c.add_argument("--no-roads", action="store_true", help="omit roads and ferry routes")
    dl = sub.add_parser("delta", help="Landsat colour-infrared sheet of a river delta (Delta Series)")
    dl.add_argument("deltas", nargs="*", help="nile-delta, mississippi-delta, yukon-delta, lena-delta")
    dl.add_argument("--dpi", type=int, default=150)
    dl.add_argument("--size", help="print page, e.g. 20x20in (writes PDF + PNG at --dpi)")
    dl.add_argument("--no-labels", action="store_true")
    pr = sub.add_parser("print", help="print-ready island sheets at true size (PDF + 300 dpi PNG)")
    pr.add_argument("islands", nargs="*", help="default: the whole series")
    pr.add_argument("--size", default=None,
                    help="page, width x height: 20x20in (islands' default), 20x30in (Palestine's default), 24x24in, "
                         "50x50cm, 18x24in, 24x36in, 50x70cm, A2, A1 or WxH[in|cm|mm]")
    pr.add_argument("--dpi", type=int, default=300, help="print resolution for rasters")
    pr.add_argument("--formats", nargs="+", default=["pdf", "png"], choices=["pdf", "png", "tif"])
    pr.add_argument("--palette", default="nautical")
    pr.add_argument("--no-labels", action="store_true")
    pr.add_argument("--no-roads", action="store_true")
    a = p.parse_args()
    OUT.mkdir(exist_ok=True)
    if a.cmd == "print":
        from .nautical import EXTRA, SERIES, chart, page_size
        names = a.islands or SERIES
        (OUT / "print").mkdir(exist_ok=True)
        for n in names:
            size = a.size or EXTRA.get(n, {}).get("page", "20x20in")
            pg = page_size(size)
            sheet = (SERIES.index(n) + 1, len(SERIES)) if n in SERIES else None
            dem_px = int(min(7000, max(3200, max(pg) * a.dpi * 0.75)))
            print(chart(n, OUT / "print" / f"{n}-{size}", palette=a.palette, sheet=sheet, dpi=a.dpi,
                        page=pg, dem_px=dem_px, formats=a.formats, labels=not a.no_labels,
                        roads_on=not a.no_roads))
        return
    if a.cmd == "delta":
        from .delta import SERIES as DS, delta
        from .nautical import page_size
        for n in a.deltas or DS:
            sheet = (DS.index(n) + 1, len(DS))
            if a.size:
                (OUT / "print").mkdir(parents=True, exist_ok=True)
                print(delta(n, OUT / "print" / f"{n}-{a.size}", sheet=sheet, dpi=a.dpi, page=page_size(a.size),
                            labels=not a.no_labels))
            else:
                print(delta(n, OUT / f"delta-{n}.png", sheet=sheet, dpi=a.dpi, labels=not a.no_labels))
        return
    if a.cmd == "chart":
        from .nautical import SERIES, chart
        names = a.islands or SERIES
        for i, n in enumerate(names, 1):
            out = a.out if a.out and len(names) == 1 else OUT / f"chart-{n}.png"
            sheet = (SERIES.index(n) + 1, len(SERIES)) if n in SERIES and not a.bbox else None
            print(chart(n, out, palette=a.palette, sheet=sheet, width=a.width, dpi=a.dpi,
                        bbox=tuple(a.bbox) if a.bbox else None, labels=not a.no_labels, roads_on=not a.no_roads))
        return
    if a.cmd in ("extract", "swatch", "list"):
        from .palette import extract_palette, save_palette, swatch, load_palette, list_palettes  # noqa: F401
    if a.cmd in ("render", "render3d", "svg"):
        from .render import MapSpec, render
    if a.cmd == "prep":
        from .render import prep_basemap
        print(prep_basemap())
    if a.cmd == "extract":
        pal = extract_palette(a.image, name=a.name, k=a.k, balance=a.balance)
        path = save_palette(pal)
        sw = swatch(pal, OUT / f"swatch-{pal['name']}.png")
        print(f"palette: {path}\nswatch:  {sw}")
    elif a.cmd == "swatch":
        pal = load_palette(a.palette)
        print(swatch(pal, OUT / f"swatch-{pal['name']}.png"))
    elif a.cmd == "list":
        print("palettes:   ", ", ".join(list_palettes()))
        print("projections:", ", ".join(PROJECTIONS))
        print("regions:    ", ", ".join(REGIONS))
    elif a.cmd == "svg":
        from .svg import svg_map, export
        spec = MapSpec(**{k: v for k, v in vars(a).items() if k not in ("cmd", "out", "no_labels", "export")})
        proj = (a.projection or "default").replace("+", "").replace(" ", "_").replace("=", "")[:30]
        name = Path(a.out) if a.out else OUT / f"{a.region}-{proj}-{Path(a.palette).stem}.svg"
        name = name.with_suffix(".svg")
        print(svg_map(spec, name, labels=not a.no_labels, roads_on=not a.no_roads))
        for ext in a.export:
            print(export(name, name.with_suffix("." + ext.lstrip(".")), dpi=a.dpi))
    elif a.cmd == "render3d":
        from .scene import render_3d
        extra = ("tilt", "azimuth", "land_height", "max_height", "sun", "samples", "keep_scene")
        spec = MapSpec(**{k: v for k, v in vars(a).items() if k not in ("cmd", "out") + extra})
        name = a.out or OUT / f"{a.region}-3d-{Path(a.palette).stem}.png"
        print(render_3d(spec, name, tilt=a.tilt, azimuth=a.azimuth, samples=a.samples,
                        width_px=int(a.width * a.dpi), land_height=a.land_height,
                        max_height=a.max_height, sun=tuple(a.sun), keep_scene=a.keep_scene))
    elif a.cmd == "render":
        spec = MapSpec(**{k: v for k, v in vars(a).items() if k not in ("cmd", "out")})
        proj = (a.projection or "default").replace("+", "").replace(" ", "_").replace("=", "")[:30]
        name = a.out or OUT / f"{a.region}-{proj}-{Path(a.palette).stem}.png"
        print(render(spec, name))


if __name__ == "__main__":
    main()
