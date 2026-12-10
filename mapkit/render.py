"""Render styled maps from a palette + projection + region.

Basemap data: Natural Earth via the world-atlas / us-atlas packages (see data/).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import CRS
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import transform as shp_transform

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import ListedColormap  # noqa: E402

from .palette import load_palette  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

from .catalog import PROJECTIONS, REGIONS, LAYER_FILES, BASEMAP_GPKG, US_TERRITORIES, US_TERRITORY_FIPS  # noqa: E402,F401



def load_layer(layer):
    """A built-in layer name, or a path to any OGR-readable file ("path" or "path|layername")."""
    if layer not in LAYER_FILES:
        path, _, lyr = str(layer).partition("|")
        g = gpd.read_file(path, layer=lyr or None)
        g = g.to_crs(4326) if g.crs else g.set_crs(4326)
        g["geometry"] = g.geometry.make_valid()
        return g
    gpkg = DATA / BASEMAP_GPKG
    if gpkg.exists():
        return gpd.read_file(gpkg, layer=layer)
    return _clean_layer(gpd.read_file(DATA / LAYER_FILES[layer]))


def _valid(geom):
    import shapely
    if geom is None or geom.is_valid:
        return geom
    try:
        return shapely.make_valid(geom, method="structure", keep_collapsed=False)
    except shapely.errors.GEOSException:
        return geom.buffer(0)


def _clean_layer(g):
    g = g.set_crs(4326, allow_override=True)
    g["geometry"] = g.geometry.apply(_split_dateline).apply(_valid)
    g = g.explode(index_parts=False)
    g = g[g.geom_type.isin(["Polygon", "MultiPolygon"])]
    return g.dissolve(by=g.index).reset_index(drop=True) if g.index.duplicated().any() else g


def _close_via_pole(coords, pole):
    """Turn a ring that circles a pole (lon jumps -180<->180) into a planar ring."""
    c = np.asarray(coords)[:-1]
    jump = int(np.argmax(np.abs(np.diff(c[:, 0])))) + 1
    c = np.roll(c, -jump, axis=0)  # now runs from one side of the dateline to the other
    c[0, 0] = np.sign(c[0, 0]) * 180 if abs(c[0, 0]) > 179 else c[0, 0]
    c[-1, 0] = np.sign(c[-1, 0]) * 180 if abs(c[-1, 0]) > 179 else c[-1, 0]
    return np.vstack([c, [[c[-1, 0], pole], [c[0, 0], pole]]])


def _planar_ring(r, Polygon, translate):
    """A lon/lat ring as a planar (Multi)Polygon inside [-180, 180]."""
    d = np.diff(r[:, 0])
    if np.abs(d).max() <= 180:
        return Polygon(r).buffer(0)
    wd = (d + 180) % 360 - 180
    if abs(wd.sum()) > 180:  # longitudes wind all the way round: circles a pole
        pole = -90 if r[:, 1].mean() < 0 else 90
        return Polygon(_close_via_pole(r, pole)).buffer(0)
    # unwrap so the ring is continuous, then fold back into [-180, 180]
    u = r.copy()
    u[1:, 0] = r[0, 0] + np.cumsum(wd)
    up = Polygon(u).buffer(0)
    pieces = up.intersection(box(-180, -90, 180, 90))
    for shift in (-360, 360):
        part = up.intersection(box(-180 - shift, -90, 180 - shift, 90))
        if not part.is_empty:
            pieces = pieces.union(translate(part, shift))
    return pieces


def _split_dateline(geom):
    """Make dateline-crossing polygons planar.

    The source data is spherical: Fiji and Chukotka are single rings with
    vertices on both sides of the dateline, and Antarctica is a ring around
    the pole. Drawn naively they become bands across the whole map.
    """
    from shapely.geometry import MultiPolygon, Polygon
    from shapely.affinity import translate
    if geom is None or geom.is_empty or geom.geom_type not in ("Polygon", "MultiPolygon"):
        return geom
    out = []
    for poly in (geom.geoms if geom.geom_type == "MultiPolygon" else [geom]):
        rings = [np.asarray(poly.exterior.coords)] + [np.asarray(r.coords) for r in poly.interiors]
        if not any(np.abs(np.diff(r[:, 0])).max() > 180 for r in rings):
            out.append(poly)
            continue
        def degenerate(r):
            return r[:, 1].max() - r[:, 1].min() < 0.01 and abs(r[0, 1]) > 89

        rings = [r for r in rings if not degenerate(r)]  # e.g. Antarctica's pole cap
        if not rings:
            continue
        shell = _planar_ring(rings[0], Polygon, translate)
        for hole in rings[1:]:
            shell = shell.difference(_planar_ring(hole, Polygon, translate))
        out.extend(q for q in getattr(shell, "geoms", [shell])
                   if q.geom_type == "Polygon" and not q.is_empty)
    if not out:
        return geom
    return MultiPolygon(out) if len(out) > 1 else out[0]


def _proj(name, lon0=0, lat0=20):
    tmpl, label = PROJECTIONS.get(name, (name, name))
    return CRS.from_user_input(tmpl.format(lon0=lon0, lat0=lat0)), label


def _near(gdf, lon, lat, max_deg=100):
    """Keep feature parts whose representative point is within max_deg of (lon, lat)."""
    gdf = gdf.explode(index_parts=False)
    pts = gdf.geometry.representative_point()
    la1, la2 = np.radians(lat), np.radians(pts.y.values)
    dlon = np.radians(pts.x.values - lon)
    d = np.degrees(np.arccos(np.clip(np.sin(la1) * np.sin(la2) + np.cos(la1) * np.cos(la2) * np.cos(dlon), -1, 1)))
    return gdf[d <= max_deg]


def _cut_antimeridian(gdf, lon0):
    """Remove a sliver at lon0+180 so polygons don't smear across the map."""
    if lon0 == 0:
        return gdf
    m = ((lon0 + 180 + 180) % 360) - 180
    eps = 0.01
    keep = box(-180, -90, m - eps, 90).union(box(m + eps, -90, 180, 90))
    out = gdf.copy()
    out["geometry"] = out.geometry.intersection(keep)
    return out[~out.geometry.is_empty]


def _sphere_outline(crs, lon0, mercator=False, n=721):
    """Projected outline of the whole globe for world (pseudo)cylindrical maps."""
    lo, hi = lon0 - 180 + 1e-6, lon0 + 180 - 1e-6
    lats = np.linspace(-90, 90, n)
    lons = np.linspace(lo, hi, n)
    ring = ([(lo, y) for y in lats] + [(x, 90) for x in lons]
            + [(hi, y) for y in lats[::-1]] + [(x, -90) for x in lons[::-1]])
    if mercator:
        ring = [(x, max(min(y, 85), -85)) for x, y in ring]
    return gpd.GeoSeries([Polygon(ring)], crs=4326).to_crs(crs)


def _graticule(step=30, lon0=0, region_box=None):
    lines = []
    x0, y0, x1, y1 = region_box or (-180, -90, 180, 90)
    for lon in np.arange(-180, 181, step):
        if x0 <= lon <= x1:
            lines.append(LineString([(lon, y) for y in np.linspace(max(y0, -90), min(y1, 90), 200)]))
    for lat in np.arange(-90 + step, 90, step):
        if y0 <= lat <= y1:
            lines.append(LineString([(x, lat) for x in np.linspace(x0, x1, 400)]))
    g = gpd.GeoDataFrame(geometry=lines, crs=4326)
    return _cut_antimeridian(g, lon0)


# ------------------------------------------------------------ orthographic
def _to_ortho(gdf, lon0, lat0):
    """Project to an orthographic globe, keeping only the visible hemisphere.

    Goes through azimuthal equidistant (whole sphere is finite there), clips
    to the 90-degree circle, then maps radius r -> R*sin(r/R).
    """
    R = 6_371_000.0
    aeqd = CRS.from_proj4(f"+proj=aeqd +R={R} +lon_0={lon0} +lat_0={lat0}")
    ortho = CRS.from_proj4(f"+proj=ortho +R={R} +lon_0={lon0} +lat_0={lat0}")
    # Remove a patch around the antipode (always hidden) so no polygon wraps it.
    alon = ((lon0 + 360) % 360) - 180
    alat = -lat0
    hole = box(alon - 3, max(alat - 3, -90), alon + 3, min(alat + 3, 90))
    g = gdf.copy()
    g["geometry"] = g.geometry.difference(hole)
    g = g[~g.geometry.is_empty].to_crs(aeqd)
    horizon = Point(0, 0).buffer(R * np.pi / 2 * 0.999, resolution=128)
    g["geometry"] = g.geometry.buffer(0).intersection(horizon)
    g = g[~g.geometry.is_empty]

    def f(x, y, z=None):
        x, y = np.asarray(x), np.asarray(y)
        r = np.hypot(x, y)
        s = np.where(r > 0, R * np.sin(r / R) / np.where(r > 0, r, 1), 1)
        return x * s, y * s

    g["geometry"] = g.geometry.apply(lambda geom: shp_transform(f, geom))
    return g.set_crs(ortho, allow_override=True), gpd.GeoSeries([Point(0, 0).buffer(R, resolution=256)], crs=ortho)


# ------------------------------------------------------------ main renderer
@dataclass
class MapSpec:
    palette: str = "atlas"
    region: str = "world"
    projection: str | None = None
    lon0: float = 0
    lat0: float = 20
    layer: str | None = None
    title: str | None = None
    subtitle: str | None = None
    highlight: list[str] = field(default_factory=list)  # feature names to color with categorical
    data: str | None = None          # CSV with columns name,value
    key: str = "name"                # feature field used for --highlight and --data joins
    data_label: str = ""             # legend title (include units!)
    classes: int = 5
    scheme: str = "NaturalBreaks"    # any mapclassify scheme, or "manual"
    breaks: list[float] | None = None
    graticule: int | None = None     # degrees; 0 disables; None = palette's graticule_step (default 30)
    width: float = 12                # inches
    dpi: int = 200
    credit: bool = True


def prepare(spec: MapSpec):
    """Load, filter, join and project everything a map needs (shared by all renderers)."""
    pal = load_palette(spec.palette)
    fx = pal.get("effects", {})
    if spec.graticule is None:
        spec.graticule = int(fx.get("graticule_step", 30))
    clip, default_proj, default_layer = REGIONS.get(spec.region, (None, "equal-earth", "countries"))
    proj_name = spec.projection or default_proj
    layer = spec.layer or default_layer
    is_builtin = layer in LAYER_FILES
    is_ortho = proj_name == "orthographic"

    feats = load_layer(layer)
    if spec.region == "fit":
        # frame the layer's own extent with an equal-area projection centred on it
        x0, y0, x1, y1 = feats.total_bounds
        clip = (float(x0), float(y0), float(x1), float(y1))
        if not spec.projection:
            proj_name = f"+proj=laea +lat_0={(y0 + y1) / 2:.4f} +lon_0={(x0 + x1) / 2:.4f}"
    if spec.region.startswith("usa"):
        if layer == "states":
            feats = feats[~feats["name"].isin(US_TERRITORIES)]
        if layer == "counties":
            feats = feats[~feats["id"].str[:2].isin(US_TERRITORY_FIPS)]
    # attach data
    key_field = spec.key
    if spec.data:
        df = pd.read_csv(spec.data, dtype={0: str})
        key = "name" if "name" in df.columns else df.columns[0]
        val = "value" if "value" in df.columns else df.columns[1]
        df = df.rename(columns={key: "_key", val: "_value"})
        feats = feats.merge(df[["_key", "_value"]], left_on=key_field, right_on="_key", how="left")

    # land context layer: neighbours + true coastline for regional maps
    land = load_layer("land")
    cut_lon = spec.lon0
    if clip is not None:
        x0, y0, x1, y1 = clip
        rcrs, _ = _proj(proj_name, spec.lon0, spec.lat0)
        prm = rcrs.to_dict()
        clon = prm.get("lon_0", (x0 + x1) / 2)
        clat = prm.get("lat_0", (y0 + y1) / 2)
        cut_lon = clon
        # keep whole features near the projection centre: no straight clip edges
        land = _near(land, clon, clat)
        if layer.startswith("countries") or (not is_builtin and spec.region != "fit"):
            feats = _near(feats, clon, clat)
        elif is_builtin:
            feats = feats.clip(box(*clip))
    feats = _cut_antimeridian(feats, cut_lon)
    land = _cut_antimeridian(land, cut_lon)

    if is_ortho:
        crs, label = _proj("orthographic", spec.lon0, spec.lat0)
        feats_p, sphere = _to_ortho(feats, spec.lon0, spec.lat0)
        land_p, _ = _to_ortho(land, spec.lon0, spec.lat0)
        grat_p = None
        if spec.graticule:
            grat_p, _ = _to_ortho(_graticule(spec.graticule / 2), spec.lon0, spec.lat0)
    else:
        crs, label = _proj(proj_name, spec.lon0, spec.lat0)
        feats_p = feats.to_crs(crs)
        land_p = land.to_crs(crs)
        sphere = _sphere_outline(crs, spec.lon0, proj_name == "mercator") if clip is None else None
        grat_p = None
        if spec.graticule:
            g = _graticule(spec.graticule, cut_lon)
            if clip is not None:
                g = _near(g, clon, clat, 80)
                g["geometry"] = g.geometry.intersection(box(-180, -85, 180, 85))
            grat_p = g.to_crs(crs)

    # ---- extent
    if sphere is not None:
        minx, miny, maxx, maxy = sphere.total_bounds
    elif (layer.startswith("countries") or not is_builtin) and clip[2] - clip[0] >= 359:
        # polar region: frame the circle of latitude nearest the equator
        y0, y1 = clip[1], clip[3]
        lat = y0 if abs(y0) < abs(y1) else y1
        ring = gpd.GeoSeries([Point(x, lat) for x in np.linspace(-180, 180, 361)], crs=4326).to_crs(crs)
        minx, miny, maxx, maxy = ring.total_bounds
    elif layer.startswith("countries") or (not is_builtin and spec.region != "fit"):
        x0, y0, x1, y1 = clip
        edge_pts = ([(x, y0) for x in np.linspace(x0, x1, 50)] + [(x, y1) for x in np.linspace(x0, x1, 50)]
                    + [(x0, y) for y in np.linspace(y0, y1, 50)] + [(x1, y) for y in np.linspace(y0, y1, 50)])
        pts = gpd.GeoSeries([Point(p) for p in edge_pts], crs=4326).to_crs(crs)
        # inner bounds: the box edges curve in conic/azimuthal projections, so use
        # the middle of each side rather than the corners
        xs, ys = pts.x.values, pts.y.values
        minx, maxx = np.median(xs[100:150]), np.median(xs[150:200])
        miny, maxy = np.median(ys[:50]), np.median(ys[50:100])
    else:
        minx, miny, maxx, maxy = feats_p.total_bounds
        m = 0.04 * max(maxx - minx, maxy - miny)
        minx, miny, maxx, maxy = minx - m, miny - m, maxx + m, maxy + m
    view = box(minx, miny, maxx, maxy)
    span = max(maxx - minx, maxy - miny)

    return dict(pal=pal, fx=fx, clip=clip, layer=layer, crs=crs, label=label, feats_p=feats_p,
                land_p=land_p, sphere=sphere, grat_p=grat_p, view=view, span=span,
                bounds=(minx, miny, maxx, maxy), key_field=key_field)


def render(spec: MapSpec, out_path):
    P = prepare(spec)
    pal, fx, clip, crs, label = P["pal"], P["fx"], P["clip"], P["crs"], P["label"]
    feats_p, land_p, sphere, grat_p, view, span = (P["feats_p"], P["land_p"], P["sphere"], P["grat_p"],
                                                    P["view"], P["span"])
    minx, miny, maxx, maxy = P["bounds"]
    key_field = P["key_field"]

    # ---- figure
    aspect = (maxy - miny) / (maxx - minx)
    top_pad = (0.55 if spec.title else 0.3) + (0.35 if spec.subtitle else 0)
    h = spec.width * aspect + top_pad + 0.5
    fig = plt.figure(figsize=(spec.width, h), facecolor=pal["background"])
    ax = fig.add_axes([0.02, 0.45 / h, 0.96, (spec.width * aspect) / h])
    ax.set_facecolor(pal["background"] if sphere is not None else pal["water"])
    ax.set_axis_off()

    # water
    if sphere is None:
        gpd.GeoSeries([view], crs=crs).plot(ax=ax, color=pal["water"], linewidth=0, zorder=0)
    else:
        if fx.get("glow"):
            for i, a in enumerate(np.linspace(0.10, 0.02, 4)):
                sphere.plot(ax=ax, facecolor="none", edgecolor=pal["water"], linewidth=6 + i * 6, alpha=a, zorder=0)
        sphere.plot(ax=ax, color=pal["water"], zorder=1)
    if grat_p is not None and len(grat_p):
        grat_p.plot(ax=ax, color=pal.get("graticule", pal["border"]), linewidth=0.4, zorder=2,
                    alpha=fx.get("graticule_alpha", 0.8))

    land_u = land_p.geometry.buffer(0).union_all().intersection(view.buffer(span * 0.05))
    edge = sphere.iloc[0].boundary if sphere is not None else view.boundary

    # vintage water lines: rings around coasts
    n_lines = int(fx.get("water_lines", 0))
    for i in range(1, n_lines + 1):
        ring = land_u.buffer(span * 0.0028 * i).boundary.difference(edge.buffer(span * 0.002))
        ring = ring.intersection(sphere.iloc[0] if sphere is not None else view)
        gpd.GeoSeries([ring], crs=crs).plot(ax=ax, color=pal.get("coast", pal["text"]), linewidth=0.5,
                                            alpha=0.45 * (1 - (i - 1) / n_lines), zorder=3)

    # land shadow
    if fx.get("shadow"):
        off = span * 0.0025
        feat_u = feats_p.geometry.buffer(0).union_all()
        gpd.GeoSeries([feat_u], crs=crs).translate(off, -off).plot(
            ax=ax, color=fx.get("shadow_color", "#00000033"), linewidth=0, zorder=4)

    # context land (neighbouring countries on regional maps)
    if clip is not None:
        ctx_color = pal.get("context") or _mix(pal["land"], pal["water"], fx.get("context_mix", 0.55))
        gpd.GeoSeries([land_u], crs=crs).plot(ax=ax, color=ctx_color, linewidth=0, zorder=3.5)

    # feature fill: data > highlights > plain
    legend_handles = None
    lw = fx.get("border_width", 0.35)
    if spec.data:
        legend_handles = _plot_choropleth(ax, feats_p, pal, spec, lw)
    else:
        feats_p.plot(ax=ax, color=pal["land"], edgecolor=pal["border"], linewidth=lw, zorder=5)
        if spec.highlight:
            cats = pal.get("categorical") or pal["ramp"]
            for i, name in enumerate(spec.highlight):
                sel = feats_p[feats_p[key_field].astype(str).str.lower() == name.lower()]
                if len(sel):
                    sel.plot(ax=ax, color=cats[i % len(cats)], edgecolor=pal["border"], linewidth=lw, zorder=6)

    if fx.get("coastline", True) and pal.get("coast"):
        coast = land_u.boundary.difference(edge.buffer(span * 0.002))
        gpd.GeoSeries([coast], crs=crs).plot(ax=ax, color=pal["coast"],
                                             linewidth=fx.get("coast_width", 0.5), zorder=7)

    if sphere is not None:
        sphere.boundary.plot(ax=ax, color=pal.get("coast", pal["text"]), linewidth=0.8, zorder=8)
    ax.set_xlim(minx, maxx)
    ax.set_ylim(miny, maxy)
    ax.set_aspect("equal")

    # ---- text furniture
    font = fx.get("font", "DejaVu Sans")
    if spec.title:
        fig.text(0.03, 1 - 0.38 / h, spec.title, color=pal["text"], fontsize=20, fontweight="bold",
                 va="center", family=font)
    if spec.subtitle:
        fig.text(0.03, 1 - 0.72 / h, spec.subtitle, color=pal["text"], fontsize=11, va="center",
                 alpha=0.8, family=font)
    if legend_handles:
        leg = ax.legend(handles=legend_handles, title=spec.data_label, loc="lower left", frameon=False,
                        fontsize=8, title_fontsize=9, labelcolor=pal["text"])
        leg.get_title().set_color(pal["text"])
    if spec.credit:
        fig.text(0.98, 0.15 / h, f"Projection: {label}  ·  Data: Natural Earth (world-atlas / us-atlas)",
                 color=pal["text"], fontsize=7, ha="right", va="bottom", alpha=0.7, family=font)

    if fx.get("grain"):
        _add_grain(fig, fx["grain"])

    fig.savefig(out_path, dpi=spec.dpi, facecolor=pal["background"])
    plt.close(fig)
    return out_path


def _mix(c1, c2, t):
    from .palette import hex_to_rgb, rgb_to_hex
    return rgb_to_hex(hex_to_rgb(c1) * (1 - t) + hex_to_rgb(c2) * t)


def _fmt(v):
    """Legend number: thousands separators, no scientific notation."""
    v = float(v)
    if abs(v) >= 100:
        return f"{v:,.0f}"
    if abs(v) >= 1:
        return f"{v:,.1f}".rstrip("0").rstrip(".")
    return f"{v:.3g}"


def _plot_choropleth(ax, feats_p, pal, spec, lw):
    import mapclassify
    from matplotlib.patches import Patch

    vals = feats_p["_value"]
    has = vals.notna()
    ramp = pal["ramp"]
    k = spec.classes
    if spec.scheme == "manual" or spec.breaks:
        bins = list(spec.breaks)
        if bins[-1] < vals.max():
            bins.append(float(vals.max()))
        cls = mapclassify.UserDefined(vals[has], bins)
    else:
        cls = getattr(mapclassify, spec.scheme)(vals[has], k=k)
    nb = len(cls.bins)
    idx = np.linspace(0, len(ramp) - 1, nb).round().astype(int)
    colors = [ramp[i] for i in idx]
    feats_p.loc[has, "_cls"] = cls.yb
    nodata = pal.get("nodata", "#d4d4d4")
    feats_p[~has].plot(ax=ax, color=nodata, edgecolor=pal["border"], linewidth=lw, zorder=5)
    feats_p[has].plot(ax=ax, column="_cls", cmap=ListedColormap(colors), vmin=0, vmax=nb - 1,
                      edgecolor=pal["border"], linewidth=lw, zorder=5)
    lows = [vals[has].min()] + list(cls.bins[:-1])
    handles = [Patch(color=c, label=f"{_fmt(lo)} – {_fmt(hi)}") for c, lo, hi in zip(colors, lows, cls.bins)]
    if (~has).any():
        handles.append(Patch(color=nodata, label="No data"))
    return handles


def _add_grain(fig, amount):
    """Subtle paper texture over the whole figure."""
    rng = np.random.default_rng(1)
    noise = rng.normal(0.5, 0.5, (600, 600))
    ax = fig.add_axes([0, 0, 1, 1], zorder=100)
    ax.imshow(noise, cmap="gray", alpha=amount, aspect="auto", interpolation="bilinear")
    ax.set_axis_off()


def prep_basemap():
    """Write every built-in layer, cleaned, to data/basemap.gpkg (one GeoPackage, read by QGIS/OGR)."""
    out = DATA / BASEMAP_GPKG
    if out.exists():
        out.unlink()
    for name, fn in LAYER_FILES.items():
        g = _clean_layer(gpd.read_file(DATA / fn))
        g.to_file(out, layer=name, driver="GPKG")
    return out
