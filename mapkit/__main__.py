"""Command line: python -m mapkit <command> ...

  extract  IMAGE [--name NAME] [--k 10]     sample image -> palettes/NAME.json + swatch
  swatch   PALETTE                          draw a swatch card for a palette
  render   [options]                        draw a map (see --help)
  list                                      list palettes, projections and regions
  prep                                      write cleaned basemaps to data/basemap.gpkg (for QGIS/OGR)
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

    s = sub.add_parser("swatch")
    s.add_argument("palette")

    sub.add_parser("list")
    sub.add_parser("prep", help="write cleaned basemap layers to data/basemap.gpkg")

    r = sub.add_parser("render", help="render a map")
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
    r.add_argument("--graticule", type=int, default=30, help="grid step in degrees, 0 = off")
    r.add_argument("--width", type=float, default=12)
    r.add_argument("--dpi", type=int, default=200)
    r.add_argument("-o", "--out")

    a = p.parse_args()
    OUT.mkdir(exist_ok=True)
    if a.cmd in ("extract", "swatch", "list"):
        from .palette import extract_palette, save_palette, swatch, load_palette, list_palettes  # noqa: F401
    if a.cmd == "render":
        from .render import MapSpec, render
    if a.cmd == "prep":
        from .render import prep_basemap
        print(prep_basemap())
    if a.cmd == "extract":
        pal = extract_palette(a.image, name=a.name, k=a.k)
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
    elif a.cmd == "render":
        spec = MapSpec(**{k: v for k, v in vars(a).items() if k not in ("cmd", "out")})
        proj = (a.projection or "default").replace("+", "").replace(" ", "_").replace("=", "")[:30]
        name = a.out or OUT / f"{a.region}-{proj}-{Path(a.palette).stem}.png"
        print(render(spec, name))


if __name__ == "__main__":
    main()
