"""Nautical-style relief charts: one consistent sheet design for a series of islands.

Lambert conformal conic fitted to each sheet (true shapes, scale true to well under 1%),
muted hypsometric + bathymetric tints over hillshade,
land and depth contours, sampled soundings, a chart border ticked in degrees and
minutes, a locator globe and nautical-mile scale. Every sheet in a series uses the
same tints, contour intervals and legend, so sheets can be compared directly.
"""
from __future__ import annotations

import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
matplotlib.rcParams["pdf.fonttype"] = 42      # TrueType in PDFs (print RIPs dislike Type 3)
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import patheffects as pe
from matplotlib.colors import to_rgb
from matplotlib.patches import Circle, Rectangle
from scipy.ndimage import distance_transform_edt, gaussian_filter

from .palette import load_palette
from .relief import ATTRIBUTION, dem_filled, hillshade_grid, warp_merc

# name -> (title, subtitle, bbox lon0, lat0, lon1, lat1)
ISLANDS = {
    "nova-scotia": ("Nova Scotia", "with Cape Breton Island", (-66.4, 43.25, -59.6, 47.15)),
    "iceland": ("Iceland", "Ísland", (-24.9, 63.1, -12.9, 66.75)),
    "kerguelen": ("Kerguelen Islands", "Îles Kerguelen", (68.55, -50.05, 70.65, -48.5)),
    "palestine": ("Palestine", "under British Mandate, 1943", (34.15, 29.4, 35.95, 33.45)),
    "powell-river": ("Powell River", "Malaspina Strait, with Texada and Savary Islands", (-124.95, 49.45, -124.0, 50.07)),
}
SERIES = ["nova-scotia", "iceland", "kerguelen"]
# projection overrides: Iceland uses its national LCC parallels (ISN93, EPSG:3057)
PROJ = {"iceland": dict(lat_1=64.25, lat_2=65.75, lat_0=65.0, lon_0=-19.0)}
# sheets outside the island series: their own page shape, projection and period details
EXTRA = {
    # a harbour-scale coastal sheet: Mercator like a real chart, true scale at the sheet's centre latitude
    "powell-river": dict(
        page="20x24in", header=("COAST OF BRITISH COLUMBIA", "Strait of Georgia"),
        crs="+proj=merc +lat_ts=49.76 +lon_0=-124.475 +datum=WGS84 +units=m +no_defs",
        projection="Mercator projection, true scale at 49°46′N, WGS 84",
        water=dict(lakes=[("jrc", 60)]), streams=3.0,
        # Highway 101, Texada's main road and the ferries; Natural Earth kept only for Vancouver Island
        keep_ne_roads=(-125.2, 49.3, -124.72, 49.74), route_cc="CA",
        routes=[
            dict(cls="major", ref="101", via=["Lund", "Sliammon", "Wildwood", "Cranberry", "Westview",
                                              "Myrtle Point", "Lang Bay", "Stillwater", (-124.1765, 49.7825)]),
            dict(cls="road", via=[(-124.6185, 49.7965), "Van Anda", "Gillies Bay"]),
            dict(cls="ferry", via=[(-124.5262, 49.8352), (-124.6195, 49.7960)]),     # Powell River - Texada
            dict(cls="ferry", via=[(-124.5262, 49.8352), (-124.9240, 49.7415)]),     # Powell River - Comox
            dict(cls="ferry", via=[(-124.1765, 49.7825), (-124.173, 49.7715), (-124.15, 49.7705),
                                  (-124.12, 49.7765), (-124.09, 49.785), (-124.06, 49.79), (-124.03, 49.792),
                                  (-124.008, 49.789)],
                 # Earls Cove opens to Jervis Inlet just east of the sheet: the last leg runs off the
                 # edge and back in (JRC 30 m water shows no channel inside the frame)
                 tail=[(-123.990, 49.784), (-123.986, 49.765), (-123.995, 49.756), (-124.0084, 49.7545)]),
            # Saltery Bay - Earls Cove: along Nelson Island's north shore, round its NE corner into the cove
            dict(cls="taxi", via=[(-124.7612, 49.9805), (-124.8090, 49.9430)]),      # Lund - Savary Island
        ],
        note=("Lakes from JRC Global Surface Water (water in 60% or more of observations, 1984–2021); "
              "rivers and streams traced from the elevation data (catchments over 3 km²)."),
    ),
    "palestine": dict(
        page="20x30in", roads=False, period_roads=True, railways=True, margin_bottom=2.45, header=("HISTORICAL SHEET", "Palestine, 1943"), title_ar="فلسطين",
        # the Palestine Grid (1923): Cassini-Soldner on Clarke 1880, as used by the Survey of Palestine
        crs="EPSG:28191",
        projection="Cassini–Soldner projection on the Palestine Grid (1923), as used by the Survey of Palestine",
        # Dead Sea at its 1943 level (about -392 m; the elevation data is from 2000, ~20 m lower);
        # Lake Huleh, drained in the 1950s: an ellipse of its recorded size (about 5 x 4 km)
        water=dict(lakes=[("ne", ["Sea of Galilee"], -209.0), ("level", -392.0, (35.50, 31.50)),
                          ("ellipse", (35.617, 33.083), (5.3, 4.0), 70.0)]),
        frontier="palestine_1943", rivers=["Jordan"],
        frontier_label="Frontier of Palestine, 1943",
        districts="places/palestine_districts_1947.geojson",
        district_lines="places/palestine_district_lines_1947.geojson",
        note=("English names as used by the Mandate government, with Arabic. Town sizes from the 1944 estimates. "
              "Dead Sea at its 1943 level (−392 m); Lake Huleh (drained in the 1950s) restored in outline; "
              "contours below sea level dashed."),
    ),
}
FRAME_ASPECT = 0.82            # map height / width, shared by every sheet in the series
NM = 1852.0

DEFAULT_RELIEF = load_palette("nautical")["relief"]


# ---------------------------------------------------------------- helpers
class Sheet:
    """The sheet's map frame in a Lambert conformal conic projection fitted to the area.

    Standard parallels sit at 1/6 and 5/6 of the area's latitude span (the classic rule),
    unless PROJ overrides them. The frame is the area's projected bounds grown to `aspect`.
    """

    def __init__(self, bbox, aspect, params=None):
        from pyproj import CRS, Transformer
        lon0, lat0, lon1, lat1 = bbox
        span = lat1 - lat0
        p = dict(lat_1=lat0 + span / 6, lat_2=lat1 - span / 6, lat_0=(lat0 + lat1) / 2, lon_0=(lon0 + lon1) / 2)
        p.update(params or {})
        self.params = p
        if "crs" in p:
            self.crs = CRS.from_user_input(p["crs"])
        else:
            self.crs = CRS.from_proj4(f"+proj=lcc +lat_1={p['lat_1']} +lat_2={p['lat_2']} +lat_0={p['lat_0']} "
                                      f"+lon_0={p['lon_0']} +ellps=WGS84 +units=m +no_defs")
        self.fwd_t = Transformer.from_crs(4326, self.crs, always_xy=True)
        self.inv_t = Transformer.from_crs(self.crs, 4326, always_xy=True)
        self.to_merc = Transformer.from_crs(self.crs, 3857, always_xy=True)
        ring = self._ll_ring(bbox)
        xs, ys = self.fwd_t.transform(*zip(*ring))
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        w, h = x1 - x0, y1 - y0
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if h / w < aspect:
            h = w * aspect
        else:
            w = h / aspect
        self.ext = (cx - w / 2, cx + w / 2, cy - h / 2, cy + h / 2)
        # lon/lat bounds of the frame (for fetching data), from its densified edge
        lo, la = self.inv_t.transform(*zip(*self.frame_xy(200)))
        self.ll = (min(lo), min(la), max(lo), max(la))
        self.lat_c = self.inv_t.transform(cx, cy)[1]

    @staticmethod
    def _ll_ring(b, n=60):
        lon0, lat0, lon1, lat1 = b
        return ([(x, lat0) for x in np.linspace(lon0, lon1, n)] + [(lon1, y) for y in np.linspace(lat0, lat1, n)]
                + [(x, lat1) for x in np.linspace(lon1, lon0, n)] + [(lon0, y) for y in np.linspace(lat1, lat0, n)])

    def frame_xy(self, n=60):
        x0, x1, y0, y1 = self.ext
        return ([(x, y0) for x in np.linspace(x0, x1, n)] + [(x1, y) for y in np.linspace(y0, y1, n)]
                + [(x, y1) for x in np.linspace(x1, x0, n)] + [(x0, y) for y in np.linspace(y1, y0, n)])

    def frame_ll(self, n=60):
        return list(zip(*self.inv_t.transform(*zip(*self.frame_xy(n)))))

    def fwd(self, lon, lat):
        return self.fwd_t.transform(lon, lat)

    def scale_range(self):
        """Min and max point scale factor over the frame."""
        from pyproj import Proj
        x0, x1, y0, y1 = self.ext
        X, Y = np.meshgrid(np.linspace(x0, x1, 25), np.linspace(y0, y1, 25))
        lo, la = self.inv_t.transform(X, Y)
        f = Proj(self.crs).get_factors(lo.ravel(), la.ravel())
        k = np.r_[f.meridional_scale, f.parallel_scale]
        return float(np.min(k)), float(np.max(k))


def _ramp(values, stops):
    """Piecewise-linear colour ramp; stops = [[value, hex], ...] in any order."""
    stops = sorted(stops, key=lambda s: s[0])
    xs = np.array([s[0] for s in stops], float)
    cs = np.array([to_rgb(s[1]) for s in stops])
    v = np.clip(values, xs[0], xs[-1])
    return np.stack([np.interp(v, xs, cs[:, i]) for i in range(3)], axis=-1)


def _dm(v, pos, neg, step_min):
    a = abs(v)
    d = int(math.floor(a + 1e-9))
    m = round((a - d) * 60)
    if m == 60:
        d, m = d + 1, 0
    hemi = pos if v >= 0 else neg
    if v == 0:
        hemi = ""
    return f"{d}°{m:02d}′{hemi}" if m or step_min < 60 else f"{d}°{hemi}"


def _ticks(lo, hi):
    """Major step (minutes) giving 3-7 labelled ticks, and the minor step for the border bars."""
    span_min = (hi - lo) * 60
    for major, minor in [(5, 1), (10, 2), (15, 5), (30, 5), (60, 10), (120, 20), (300, 60)]:
        if span_min / major <= 7:
            return major, minor
    return 600, 120


def _frange(lo, hi, step_min):
    s = step_min / 60
    k0 = math.ceil(lo / s - 1e-9)
    k1 = math.floor(hi / s + 1e-9)
    return [(k, k * s) for k in range(k0, k1 + 1)]


# ---------------------------------------------------------------- the sheet
PAGE_SIZES = {              # name -> (width, height) in inches
    "20x20in": (20, 20), "24x24in": (24, 24), "16x16in": (16, 16), "50x50cm": (50 / 2.54, 50 / 2.54),
    "18x24in": (18, 24), "24x36in": (24, 36), "16x20in": (16, 20), "50x70cm": (50 / 2.54, 70 / 2.54),
    "20x30in": (20, 30), "24x18in": (24, 18), "36x24in": (36, 24), "20x16in": (20, 16), "70x50cm": (70 / 2.54, 50 / 2.54),
    "A2": (594 / 25.4, 420 / 25.4), "A1": (841 / 25.4, 594 / 25.4), "A3": (420 / 25.4, 297 / 25.4),
}
DESIGN_W = 12.0             # the sheet is laid out at this width, then scaled to the page
MARGINS = (0.85, 0.85, 1.35, 2.0)   # left, right, top, bottom (design inches)


def page_size(spec):
    """'20x20in', '50x70cm', 'A2', '18x24in' ... -> (width, height) inches: W x H as written
    (so 18x24in is portrait, 24x18in landscape); A sizes are landscape."""
    if spec in PAGE_SIZES:
        return PAGE_SIZES[spec]
    import re
    m = re.fullmatch(r"([\d.]+)x([\d.]+)(in|cm|mm)", spec)
    if not m:
        raise ValueError(f"page size {spec!r}: use e.g. 20x20in, 50x70cm or one of {', '.join(PAGE_SIZES)}")
    f = {"in": 1, "cm": 1 / 2.54, "mm": 1 / 25.4}[m.group(3)]
    a, b = float(m.group(1)) * f, float(m.group(2)) * f
    return a, b


def chart(name, out_path, palette="nautical", sheet=None, width=DESIGN_W, dpi=250, bbox=None,
          title=None, subtitle=None, labels=True, roads_on=True, page=None, dem_px=3200, formats=None):
    """Render one sheet. With page=(w, h) inches the layout is fitted to that page shape and
    exported at true size: `formats` from {'pdf', 'png', 'tif'}, `dpi` = print resolution."""
    pal = load_palette(palette)
    rel = {**DEFAULT_RELIEF, **pal.get("relief", {})}
    font = pal.get("effects", {}).get("font", "Liberation Serif")
    ink, paper = pal["text"], pal["background"]
    t, sub, box0 = ISLANDS.get(name, (name.title(), "", None))
    ex = EXTRA.get(name, {}) if not bbox else {}
    title, subtitle = title or t, subtitle if subtitle is not None else sub
    L, Rm, T, B = MARGINS
    B = ex.get("margin_bottom", B)
    H_page = None
    if page:
        width = DESIGN_W
        H_page = DESIGN_W * page[1] / page[0]
        aspect = (H_page - T - B) / (width - L - Rm)
    elif "page" in ex:
        pw, ph = page_size(ex["page"])
        aspect = (DESIGN_W * ph / pw - T - B) / (width - L - Rm)
    else:
        aspect = FRAME_ASPECT
    params = PROJ.get(name) if not bbox else None
    if "crs" in ex:
        params = {"crs": ex["crs"]}
    geo = Sheet(bbox or box0, aspect, params)
    want_roads = roads_on
    if "roads" in ex:
        roads_on = roads_on and ex["roads"]
    bbox = geo.ll                                 # lon/lat bounds of the frame, for data
    lat_c = geo.lat_c

    # elevation: fetch in Web Mercator, warp onto the sheet's Lambert grid at the same resolution
    elev_m, ext_m, zoom = dem_filled(bbox, target_px=dem_px, max_tiles=1200)
    px = (ext_m[1] - ext_m[0]) / elev_m.shape[1] * math.cos(math.radians(lat_c))
    ext = geo.ext
    elev = warp_merc(elev_m, ext_m, geo.to_merc, ext, px)
    del elev_m
    sig = max(1.0, elev.shape[1] / 3000)      # keep smoothing constant in map terms
    xmin, xmax, ymin, ymax = ext
    inland = "water" in ex
    if inland:            # land below sea level: water comes from a mask, not the sign of the height
        from .historic import water_mask
        spec = dict(ex["water"])
        if any(k[0] == "jrc" for k in spec.get("lakes", [])):     # lakes from JRC Global Surface Water
            from .sources import jrc_occurrence
            occ = jrc_occurrence(bbox, geo.crs, ext, elev.shape, log=lambda *a: None)
            from scipy.ndimage import binary_opening as _bo
            spec["lakes"] = [("mask", _bo(occ >= k[1], iterations=1)) if k[0] == "jrc" else k
                             for k in spec["lakes"]]
        sea, lakes, lake_z = water_mask(elev, ext, geo.fwd, spec)
        land = ~(sea | lakes)
        elev = np.where(lakes, lake_z, elev).astype(np.float32)   # flat lake surfaces
    else:
        land = elev > 0
        sea, lakes = ~land, np.zeros_like(land)
    if ex.get("channels"):     # narrow passages the elevation grid has closed: (lon/lat line, width m)
        from rasterio.features import rasterize
        from rasterio.transform import from_bounds
        from shapely.geometry import LineString
        tf_ = from_bounds(xmin, ymin, xmax, ymax, elev.shape[1], elev.shape[0])
        geoms = [LineString(np.column_stack(geo.fwd(*np.asarray(ln, float).T))).buffer(wd / 2)
                 for ln, wd in ex["channels"]]
        chan = rasterize(((g_, 1) for g_ in geoms), out_shape=elev.shape, transform=tf_).astype(bool)
        sea, land, lakes = sea | chan, land & ~chan, lakes & ~chan
        elev = np.where(chan, np.minimum(elev, -8.0), elev).astype(np.float32)

    # ---- relief image: tints x hillshade
    rgb = np.where(land[..., None], _ramp(np.maximum(elev, 0), rel["land_stops"]),
                   _ramp(np.where(lakes, rel.get("lake_depth", -30.0), elev), rel["sea_stops"]))
    flat = math.sin(math.radians(45))
    hs_l = hillshade_grid(elev, px, z_factor=rel["z_land"]) / flat
    hs_s = hillshade_grid(gaussian_filter(elev, 1.5 * sig), px, z_factor=rel["z_sea"]) / flat
    k = np.where(land, rel["hillshade_land"], rel["hillshade_sea"])
    if inland:
        k = np.where(lakes, 0.0, k)
    m = np.where(land, hs_l, hs_s)
    shade = np.maximum(1 + k * (np.clip(m, 0, 1.25) - 1), rel.get("shade_floor", 0.0))
    rgb = np.clip(rgb * shade[..., None], 0, 1).astype(np.float32)
    del hs_l, hs_s, k, m, shade

    # ---- page layout (inches)
    mw = width - L - Rm
    mh = mw * (ymax - ymin) / (xmax - xmin)
    H = H_page or mh + T + B
    B = H - T - mh                               # any rounding slack goes to the bottom margin
    fig = plt.figure(figsize=(width, H), facecolor=paper, dpi=dpi)
    ax = fig.add_axes([L / width, B / H, mw / width, mh / H])
    ax.set_axis_off()
    ax.imshow(rgb, extent=ext, origin="upper", interpolation="bilinear", zorder=0)
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    per_in = (xmax - xmin) / mw              # data units per inch

    # ---- contours (on a lightly smoothed surface; coordinates in projected metres)
    h, w = elev.shape
    X = np.linspace(xmin, xmax, w)
    Y = np.linspace(ymax, ymin, h)
    sm = gaussian_filter(elev, 1.2 * sig)
    step, idx = rel["contour_step"], rel["contour_index"]
    top = float(sm.max())
    lv = np.arange(step, top + step, step)
    if inland:
        sm_land = np.where(land, sm, np.nan)
        below = np.arange(-step, float(np.nanmin(sm_land)) - 1, -step)
        if len(below):
            ax.contour(X, Y, sm_land, levels=sorted(below), colors=rel["contour_color"], linewidths=0.3,
                       linestyles=[(0, (3, 1.6))], alpha=0.8, zorder=3)
        sm_c = sm_land
    else:
        sm_c = sm
    if len(lv) and rel.get("land_contours", True):
        minor = [v for v in lv if v % idx]
        major = [v for v in lv if not v % idx]
        ax.contour(X, Y, sm_c, levels=minor, colors=rel["contour_color"], linewidths=0.25, alpha=0.75, zorder=3)
        if major:
            cs = ax.contour(X, Y, sm_c, levels=major, colors=rel["contour_color"], linewidths=0.6, zorder=3)
            lbl = ax.clabel(cs, fmt=lambda v: f"{v:.0f}", fontsize=5.5, inline=True, inline_spacing=2)
            for tx in lbl:
                tx.set_family(font)
    sm_d = np.where(sea, sm, np.nan) if inland else sm
    deep = float(np.nanmin(sm_d))
    dl = sorted(-d for d in rel["depth_contours"] if -d > deep)
    if dl:
        cs = ax.contour(X, Y, sm_d, levels=dl, colors=rel["depth_color"], linewidths=0.35, alpha=0.85, zorder=3)
        lbl = ax.clabel(cs, fmt=lambda v: f"{-v:.0f}", fontsize=5, inline=True, inline_spacing=2)
        for tx in lbl:
            tx.set_family(font)
            tx.set_style("italic")
            tx.set_color(rel["depth_color"])
    # coastline (and lake shores)
    cw = pal.get("effects", {}).get("coast_width", 0.8)
    if inland:
        ax.contour(X, Y, gaussian_filter(land.astype(np.float32), 0.9 * sig), levels=[0.5], colors=pal["coast"],
                   linewidths=cw, zorder=4)
    else:
        ax.contour(X, Y, gaussian_filter(elev, 0.6 * sig), levels=[0.5], colors=pal["coast"],
                   linewidths=cw, zorder=4)
    if rel.get("water_lines"):          # engraved-chart style: ruled lines following every shore
        dist = distance_transform_edt(sea) * (xmax - xmin) / w
        lvls = [d * (xmax - xmin) / (width - L - Rm) for d in rel["water_lines"]]
        n_l = len(lvls)
        for i, lv_ in enumerate(lvls):
            ax.contour(X, Y, gaussian_filter(dist, 0.8 * sig), levels=[lv_], colors=pal["coast"],
                       linewidths=0.45 - 0.25 * i / n_l, alpha=0.75 - 0.5 * i / n_l, zorder=3.5)
        del dist
    n_streams = 0
    if ex.get("streams") and inland:     # drainage traced from the DEM (small rivers are not in Natural Earth)
        from .streams import streams as dem_streams
        river_c = rel.get("river_color", rel.get("label_water", "#3d6a80"))
        for xy, o in dem_streams(elev, ext, sea | lakes, ex["streams"]):
            ax.plot(xy[:, 0], xy[:, 1], color=river_c, lw=0.22 + 0.22 * (o - 1), alpha=0.9, zorder=3.8,
                    solid_capstyle="round", solid_joinstyle="round")
            n_streams += 1
    if ex.get("rivers"):
        from .historic import rivers as ne_rivers
        for g in ne_rivers(ex["rivers"], bbox).geometry:
            for part in getattr(g, "geoms", [g]):
                rx, ry = geo.fwd(*np.asarray(part.coords).T)
                ax.plot(rx, ry, color=rel.get("label_water", "#3d6a80"), lw=0.7, alpha=0.85, zorder=4,
                        solid_capstyle="round")
    frontier = None
    if ex.get("frontier"):
        from . import historic
        _, frontier = getattr(historic, ex["frontier"])()
        for part in getattr(frontier, "geoms", [frontier]):
            if part.is_empty or part.geom_type != "LineString":
                continue
            fx, fy = geo.fwd(*np.asarray(part.coords).T)
            ax.plot(fx, fy, color=rel.get("frontier_ribbon", "#c9867a"), lw=4.2, alpha=0.45, zorder=4.5,
                    solid_capstyle="round", solid_joinstyle="round")
            ax.plot(fx, fy, color=ink, lw=0.9, linestyle=(0, (7, 2, 1.2, 2)), zorder=4.6)
    if ex.get("districts"):
        # subdistrict boundaries: only the shared edges, not the coast or the frontier
        import geopandas as gpd
        root = Path(__file__).resolve().parent.parent
        dlines = gpd.read_file(root / ex["district_lines"])          # shared edges, traced once for both sides
        for part in dlines.geometry:
            if part.is_empty or part.geom_type != "LineString":
                continue
            fx, fy = geo.fwd(*np.asarray(part.coords).T)
            # a soft violet band with a crisp dashed line on its centre, the usual admin-boundary treatment
            ax.plot(fx, fy, color=DISTRICT_INK, lw=5.0, alpha=0.20, zorder=4.4,
                    solid_capstyle="round", solid_joinstyle="round")
            ax.plot(fx, fy, color=paper, lw=2.2, alpha=0.55, zorder=4.42, solid_capstyle="round")
            ax.plot(fx, fy, color=DISTRICT_INK, lw=1.15, linestyle=(0, (4.5, 1.8)), zorder=4.45,
                    dash_capstyle="round")

    # ---- graticule inside the map
    lon0, lat0, lon1, lat1 = bbox
    maj_lon, min_lon = _ticks(lon0, lon1)
    maj_lat, min_lat = _ticks(lat0, lat1)
    major = max(maj_lon, maj_lat)
    pad = 1.0
    for _, lo in _frange(lon0 - pad, lon1 + pad, major):
        x, y = geo.fwd(np.full(200, lo), np.linspace(lat0 - pad, lat1 + pad, 200))
        ax.plot(x, y, color=ink, lw=0.3, alpha=0.35, zorder=5)
    for _, la in _frange(lat0 - pad, lat1 + pad, major):
        x, y = geo.fwd(np.linspace(lon0 - pad, lon1 + pad, 400), np.full(400, la))
        ax.plot(x, y, color=ink, lw=0.3, alpha=0.35, zorder=5)

    # ---- locator globe, lower-right corner of the map
    globe_r_in = 0.85
    rcx = xmax - (globe_r_in + 0.28) * per_in
    rcy = ymin + (globe_r_in + 0.28) * per_in
    _globe(ax, rcx, rcy, globe_r_in * per_in, geo, pal, rel, ink, paper)
    clear_r = globe_r_in * 1.08 + 0.06              # inches kept free of labels and soundings

    # ---- main roads and ferries (Natural Earth)
    from .roads import draw_roads, load_roads
    road_style = {"road_color": rel.get("road_color", "#8c4b3a"), "ferry_color": rel.get("ferry_color", "#4f7f94")}
    roads = load_roads(bbox, geo.crs) if roads_on else None
    if roads_on and ex.get("routes"):           # hand-listed roads and ferries, fitted to the terrain
        import pandas as pd
        from shapely.geometry import box as sbox
        from .roads import traced_routes
        keep = ex.get("keep_ne_roads")         # lon/lat box where Natural Earth roads are kept
        if keep and roads is not None and len(roads):
            kb = sbox(*geo.fwd(keep[0], keep[1]), *geo.fwd(keep[2], keep[3]))
            roads = roads[(roads.cls != "ferry") & roads.geometry.centroid.within(kb)]
        else:
            roads = None
        tr = traced_routes(ex["routes"], elev, ext, sea | lakes, geo.fwd, geo.crs, ex.get("route_cc"), bbox)
        roads = tr if roads is None or not len(roads) else pd.concat([roads, tr], ignore_index=True)
    draw_roads(ax, roads, road_style, paper)
    has_roads = roads is not None and len(roads) > 0
    period_roads = None
    if ex.get("period_roads") and want_roads:
        from .historic import routed_roads
        from .places import road_routes
        period_roads, straight = routed_roads(road_routes(name), bbox)
        if straight:
            print(f"  {name}: {len(straight)} road leg(s) drawn straight (no matching modern road)")
        pr = period_roads.to_crs(geo.crs).assign(cls="major")
        draw_roads(ax, pr, road_style, paper)
    rails = []
    if ex.get("railways") and want_roads:
        from .places import rail_lines
        for line in rail_lines(name):
            rx, ry = geo.fwd(*np.asarray(line).T)
            rails.append((rx, ry))
            _rail(ax, rx, ry, per_in, ink, paper)

    # ---- place names
    label_boxes, peaks_xy, missing = [], [], []
    if labels:
        from matplotlib.transforms import Bbox
        from .places import draw_places, resolve
        places, missing = resolve(name, bbox)
        rr = clear_r * per_in
        (a0, b0), (a1, b1) = ax.transData.transform([(rcx - rr, rcy - rr), (rcx + rr, rcy + rr)])
        label_boxes, peaks_xy = draw_places(
            fig, ax, places, land, ext, geo.fwd, [Bbox([[a0, b0], [a1, b1]])], font, ink, paper,
            rel.get("label_water", "#3d6a80"), rel.get("label_ice", "#5f8496"))
        if missing:
            print(f"  {name}: not found in GeoNames: {', '.join(missing)}")
    if labels and ex.get("districts"):
        _district_names(fig, ax, geo, ex, land, ext, label_boxes, font, ink, paper)
    if has_roads:
        from matplotlib.transforms import Bbox
        from .places import Placer
        from .roads import draw_shields
        rr = clear_r * per_in
        (a0, b0), (a1, b1) = ax.transData.transform([(rcx - rr, rcy - rr), (rcx + rr, rcy + rr)])
        placer = Placer(fig, ax, land, ext, label_boxes or [Bbox([[a0, b0], [a1, b1]])], font, ink, paper,
                        "", "")
        draw_shields(placer, roads, road_style, per_in)
        label_boxes = placer.boxes

    # ---- soundings: sparse sampled depths, away from the coast and the globe
    dist = distance_transform_edt(sea)                # pixels to nearest land or lake
    px_per_in = w / mw
    rng = np.random.default_rng(7)
    sp = 0.42 * px_per_in
    for gy in np.arange(sp / 2, h, sp):
        for gx in np.arange(sp / 2, w, sp):
            r = int(np.clip(gy + rng.uniform(-0.3, 0.3) * sp, 0, h - 1))
            c = int(np.clip(gx + rng.uniform(-0.3, 0.3) * sp, 0, w - 1))
            if not sea[r, c] or dist[r, c] < 0.09 * px_per_in:
                continue
            if r < 0.06 * h or r > 0.94 * h or c < 0.04 * w or c > 0.96 * w:
                continue
            x, y = X[c], Y[r]
            if math.hypot(x - rcx, y - rcy) < (clear_r + 0.1) * per_in:
                continue
            d = -elev[r, c]
            if d < 2:
                continue
            if label_boxes:
                px, py = ax.transData.transform((x, y))
                if any(b.x0 - 6 < px < b.x1 + 6 and b.y0 - 4 < py < b.y1 + 4 for b in label_boxes):
                    continue
            ax.text(x, y, f"{d:.0f}", fontsize=4.6, color=rel["sounding_color"], style="italic",
                    ha="center", va="center", family=font, alpha=0.9, zorder=2.5)

    # ---- spot height: highest grid cell
    inner = np.full(elev.shape, -1e9)
    mh_, mw_ = int(0.05 * h), int(0.05 * w)
    inner[mh_:h - mh_, mw_:w - mw_] = elev[mh_:h - mh_, mw_:w - mw_]
    r, c = np.unravel_index(np.argmax(inner), elev.shape)
    if not labels:   # labelled sheets mark named peaks (GeoNames heights) instead
        ax.plot(X[c], Y[r], marker="^", ms=4, color=ink, zorder=6)
        ax.text(X[c] + 0.06 * per_in, Y[r], f"{elev[r, c]:.0f}", fontsize=6.5, color=ink, family=font,
                va="center", zorder=6, path_effects=[pe.withStroke(linewidth=1.6, foreground=paper, alpha=0.8)])

    # ---- chart border with degree/minute bars
    _border(ax, geo, per_in, ink, paper, font, maj_lon, min_lon, maj_lat, min_lat)

    # ---- title block
    tt = fig.text(L / width, 1 - 0.55 / H, title.upper(), fontsize=24, family=font, color=ink, va="center",
                  fontweight="bold")
    if ex.get("title_ar"):
        from .places import ARABIC_FONT, arabic
        tb = tt.get_window_extent(fig.canvas.get_renderer())
        fig.text(tb.x1 / fig.dpi / width + 0.3 / width, 1 - 0.55 / H, arabic(ex["title_ar"]), fontsize=24,
                 family=ARABIC_FONT, color=ink, va="center", alpha=0.85)
    fig.text(L / width, 1 - 0.95 / H, f"{subtitle}  ·  Relief and Bathymetry" if subtitle else
             "Relief and Bathymetry", fontsize=11, family=font, style="italic", color=ink, va="center",
             alpha=0.85)
    if "header" in ex:
        fig.text(1 - Rm / width, 1 - 0.55 / H, ex["header"][0], fontsize=9, family=font, color=ink,
                 ha="right", va="center")
        fig.text(1 - Rm / width, 1 - 0.85 / H, ex["header"][1], fontsize=9, family=font,
                 color=ink, ha="right", va="center", style="italic")
    elif sheet:
        fig.text(1 - Rm / width, 1 - 0.55 / H, "ISLAND SERIES", fontsize=9, family=font, color=ink,
                 ha="right", va="center")
        fig.text(1 - Rm / width, 1 - 0.85 / H, f"Sheet {sheet[0]} of {sheet[1]}", fontsize=9, family=font,
                 color=ink, ha="right", va="center", style="italic")

    # ---- legend strip
    _legend(fig, width, H, L, rel, ink, paper, font, labels,
            rel.get("river_color", rel.get("label_water", "#3d6a80")) if n_streams else None)
    if has_roads:
        _road_legend(fig, width, H, L, roads, road_style, ink, paper, font)
    if frontier is not None:
        _frontier_legend(fig, width, H, L, ex, rel, ink, font, road_style if period_roads is not None else None,
                         paper)
    if labels and ex.get("period_roads"):
        _population_legend(fig, width, H, L, ink, paper, font, bool(rails), bool(ex.get("districts")))
    _scale(fig, width, H, Rm, per_in, ink, paper, font)
    kmin, kmax = geo.scale_range()
    p = geo.params
    proj = ex.get("projection") or (
        f"Lambert conformal conic projection, standard parallels {_dm(p['lat_1'], 'N', 'S', 1)} and "
        f"{_dm(p['lat_2'], 'N', 'S', 1)}, WGS 84")
    note = (f"{proj}; scale within {100 * max(kmax - 1, 1 - kmin):.2f}% of the bars everywhere on the sheet. "
            "Heights and depths in metres. " + (f"Contours every {step} m (index {idx} m). "
                                                   if rel.get("land_contours", True) else "") +
            "Soundings sampled from gridded bathymetry: not for navigation.")
    import textwrap
    note = "\n".join(textwrap.wrap(note, 285) + textwrap.wrap(ex.get("note", ""), 285))
    fig.text(L / width, 0.32 / H, note, fontsize=6.5, family=font, color=ink, alpha=0.8, va="bottom",
             linespacing=1.5)
    credit = ATTRIBUTION + f" (zoom {zoom})."
    if labels:
        from .places import ATTRIBUTION as PLACE_ATTR
        credit += "  " + PLACE_ATTR + "."
    if has_roads:
        from .roads import ATTRIBUTION as ROAD_ATTR
        credit += "  " + ROAD_ATTR + "."
    if inland and any(k[0] == "jrc" for k in ex["water"].get("lakes", [])):
        credit += "  Lakes: JRC Global Surface Water (EC JRC / Google)."
    if frontier is not None:
        from .historic import ATTRIBUTION as HIST_ATTR
        credit += "  " + HIST_ATTR + "."
    fig.text(L / width, 0.17 / H, credit, fontsize=6.5, family=font,
             color=ink, alpha=0.8)

    grain = pal.get("effects", {}).get("grain", 0)
    if grain:
        from .render import _add_grain
        _add_grain(fig, grain)
    if not page:
        fig.savefig(out_path, dpi=dpi, facecolor=paper)
        plt.close(fig)
        return out_path
    outs = _export(fig, Path(out_path), page, dpi, formats or ["pdf", "png"], paper)
    plt.close(fig)
    return ", ".join(str(o) for o in outs)


def _globe(ax, cx, cy, R, geo, pal, rel, ink, paper):
    """Orthographic locator globe centred on the sheet, drawn into the map at (cx, cy), radius R."""
    import geopandas as gpd
    from pyproj import Transformer
    from shapely.affinity import affine_transform
    from shapely.geometry import Polygon as SPoly
    from .render import _to_ortho, load_layer

    clon, clat = geo.inv_t.transform((geo.ext[0] + geo.ext[1]) / 2, (geo.ext[2] + geo.ext[3]) / 2)
    RE = 6_371_000.0
    k = R / RE
    fit = [k, 0, 0, k, cx, cy]                       # ortho metres -> map data units
    color = rel.get("locator_color", "#8c3b67")
    z = 7
    ax.add_patch(Circle((cx, cy), R * 1.08, fc=paper, ec=ink, lw=0.6, zorder=z))
    ax.add_patch(Circle((cx, cy), R, fc=rel["sea_stops"][1][1], ec="none", zorder=z))

    land, _ = _to_ortho(load_layer("land"), clon, clat)
    geom = land.geometry.apply(lambda g: affine_transform(g, fit))
    gpd.GeoSeries(geom.values).plot(ax=ax, color=rel["land_stops"][min(3, len(rel["land_stops"]) - 1)][1], edgecolor=pal["coast"], linewidth=0.25,
                               zorder=z + 0.1)

    # graticule every 30 degrees, front hemisphere only
    tr = Transformer.from_crs("EPSG:4326", f"+proj=ortho +R={RE} +lon_0={clon} +lat_0={clat}", always_xy=True)

    def visible(lo, la):
        lo, la, c0, c1 = map(np.radians, (lo, la, clon, clat))
        return np.sin(la) * np.sin(c1) + np.cos(la) * np.cos(c1) * np.cos(lo - c0) > 0.002

    lines = [(np.full(181, lo), np.linspace(-90, 90, 181)) for lo in range(-180, 180, 30)]
    lines += [(np.linspace(-180, 180, 361), np.full(361, la)) for la in range(-60, 90, 30)]
    for lo, la in lines:
        x, y = tr.transform(lo, la)
        x, y = np.where(visible(lo, la), cx + x * k, np.nan), np.where(visible(lo, la), cy + y * k, np.nan)
        ax.plot(x, y, color=ink, lw=0.25, alpha=0.35, zorder=z + 0.2)

    # the sheet's extent
    xs, ys = tr.transform(*zip(*geo.frame_ll(40)))
    poly = affine_transform(SPoly(zip(xs, ys)), fit)
    gpd.GeoSeries([poly]).plot(ax=ax, facecolor=color, alpha=0.3, edgecolor="none", zorder=z + 0.3)
    gpd.GeoSeries([poly.exterior]).plot(ax=ax, color=color, linewidth=1.1, zorder=z + 0.4)
    bx0, by0, bx1, by1 = poly.bounds
    if max(bx1 - bx0, by1 - by0) < 0.22 * R:        # too small to read: ring it as well
        ax.add_patch(Circle(((bx0 + bx1) / 2, (by0 + by1) / 2), 0.13 * R, fill=False, ec=color, lw=1.0,
                            zorder=z + 0.4))
    ax.add_patch(Circle((cx, cy), R, fill=False, ec=ink, lw=0.8, zorder=z + 0.5))


def _border(ax, geo, per_in, ink, paper, font, maj_lon, min_lon, maj_lat, min_lat):
    """Neatline with degree/minute bars: longitude along top and bottom, latitude along the sides,
    at the points where each meridian / parallel actually crosses that edge."""
    xmin, xmax, ymin, ymax = geo.ext
    g0, g1 = 0.05 * per_in, 0.13 * per_in        # bar band, outside the neatline
    kw = dict(clip_on=False, zorder=10)
    ax.add_patch(Rectangle((xmin, ymin), xmax - xmin, ymax - ymin, fill=False, ec=ink, lw=0.8, **kw))
    ax.add_patch(Rectangle((xmin - g1, ymin - g1), xmax - xmin + 2 * g1, ymax - ymin + 2 * g1,
                           fill=False, ec=ink, lw=1.0, **kw))
    ax.add_patch(Rectangle((xmin - g0, ymin - g0), xmax - xmin + 2 * g0, ymax - ymin + 2 * g0,
                           fill=False, ec=ink, lw=0.4, **kw))
    n = 2000
    lab = dict(fontsize=7, color=ink, family=font, clip_on=False, zorder=10)

    def crossings(coord_vals, pos_vals, step):
        """Positions along an edge where the coordinate passes each multiple of `step` minutes."""
        lo, hi = float(np.min(coord_vals)), float(np.max(coord_vals))
        order = np.argsort(coord_vals)
        return [(k, float(np.interp(v, coord_vals[order], pos_vals[order]))) for k, v in _frange(lo, hi, step)]

    def bars(cross, edge_lo, edge_hi, draw):
        pts = [(None, edge_lo)] + cross + [(None, edge_hi)]
        for (k, a), (k2, b) in zip(pts, pts[1:]):
            kk = k if k is not None else (k2 - 1 if k2 is not None else 0)
            if kk % 2 == 0 and b > a:
                draw(a, b)

    xs = np.linspace(xmin, xmax, n)
    for y_edge, y_bar, va, off in ((ymin, ymin - g1, "top", -1), (ymax, ymax + g0, "bottom", 1)):
        lon, _ = geo.inv_t.transform(xs, np.full(n, y_edge))
        bars(crossings(lon, xs, min_lon), xmin - g0, xmax + g0,
             lambda a, b, y=y_bar: ax.add_patch(Rectangle((a, y), b - a, g1 - g0, fc=ink, lw=0, **kw)))
        for k, x in crossings(lon, xs, maj_lon):
            if xmin + 0.2 * per_in < x < xmax - 0.2 * per_in:
                ax.text(x, y_edge + off * (g1 + 0.05 * per_in), _dm(k * maj_lon / 60, "E", "W", maj_lon),
                        ha="center", va=va, **lab)
    ys = np.linspace(ymin, ymax, n)
    for x_edge, x_bar, rot, off in ((xmin, xmin - g1, 90, -1), (xmax, xmax + g0, -90, 1)):
        _, lat = geo.inv_t.transform(np.full(n, x_edge), ys)
        bars(crossings(lat, ys, min_lat), ymin - g0, ymax + g0,
             lambda a, b, x=x_bar: ax.add_patch(Rectangle((x, a), g1 - g0, b - a, fc=ink, lw=0, **kw)))
        for k, y in crossings(lat, ys, maj_lat):
            if ymin + 0.2 * per_in < y < ymax - 0.2 * per_in:
                ax.text(x_edge + off * (g1 + 0.05 * per_in), y, _dm(k * maj_lat / 60, "N", "S", maj_lat),
                        rotation=rot, rotation_mode="anchor", ha="center", va="bottom", **lab)


def _legend(fig, W, H, L, rel, ink, paper, font, labels=False, river=None):
    ticks = rel["legend_ticks"]
    x0, y0, bw, bh = L / W, 1.2 / H, 4.2 / W, 0.14 / H
    if rel.get("hide_legend_tints"):
        return _legend_engraved(fig, W, H, L, rel, ink, font, labels)
    lax = fig.add_axes([x0, y0, bw, bh])
    n = len(ticks) - 1
    u = np.linspace(0, n, 600)
    vals = np.interp(u, np.arange(n + 1), ticks)
    land = _ramp(vals, rel["land_stops"])
    sea = _ramp(vals, rel["sea_stops"])
    img = np.where((vals > 0)[:, None], land, sea)[None, :, :]
    lax.imshow(img, extent=(0, n, 0, 1), aspect="auto")
    lax.set_xticks(range(n + 1))
    lax.set_xticklabels([f"{abs(t):,}" for t in ticks], fontsize=6, family=font, color=ink)
    lax.set_yticks([])
    lax.tick_params(length=2, color=ink, pad=1.5)
    for s in lax.spines.values():
        s.set_color(ink)
        s.set_linewidth(0.5)
    zero = ticks.index(0)
    fig.text(x0, y0 + bh + 0.08 / H, "Depth", fontsize=7, family=font, color=ink, style="italic")
    fig.text(x0 + bw * zero / n, y0 + bh + 0.08 / H, "Height  (metres)", fontsize=7, family=font,
             color=ink, style="italic")
    # line symbols
    lx = (L + 4.7) / W
    items = [(rel["contour_color"], 0.6, f"Index contour, every {rel['contour_index']} m"),
             (rel["contour_color"], 0.25, f"Contour, every {rel['contour_step']} m"),
             (rel["depth_color"], 0.35, "Depth contour, " + ", ".join(str(d) for d in rel["depth_contours"][:6]) + " m …"),
             ]
    if river:
        items.append((river, 0.6, "River or stream"))
    step = 0.8 / (len(items) + 1)
    for i, (c, lw, txt) in enumerate(items):
        yy = (1.5 - i * step) / H
        fig.add_artist(plt.Line2D([lx, lx + 0.35 / W], [yy, yy], color=c, lw=lw * 1.6, transform=fig.transFigure))
        fig.text(lx + 0.45 / W, yy, txt, fontsize=6.5, family=font, color=ink, va="center")
    yy = (1.5 - len(items) * step) / H
    fig.text(lx + 0.17 / W, yy, "37", fontsize=6, family=font, color=rel["sounding_color"], style="italic",
             ha="center", va="center")
    fig.text(lx + 0.45 / W, yy, "Sounding (sampled depth, m)", fontsize=6.5, family=font, color=ink, va="center")
    yy = (1.5 - (len(items) + 1) * step) / H
    fig.text(lx + 0.17 / W, yy, "▲", fontsize=6, color=ink, ha="center", va="center")
    fig.text(lx + 0.45 / W, yy, "Peak, height in metres" if labels else "Highest point of the elevation grid (m)",
             fontsize=6.5, family=font,
             color=ink, va="center")


def _legend_engraved(fig, W, H, L, rel, ink, font, labels):
    """Legend for one-ink sheets: no colour scale, just the line and point symbols."""
    lx = L / W
    items = [(rel["depth_color"], 0.35, "Depth contour, " + ", ".join(str(d) for d in rel["depth_contours"]) + " m"),
             (ink, 0.45, "Water lines, ruled parallel to the shore (decorative)")]
    for i, (c, lw, txt) in enumerate(items):
        yy = (1.5 - i * 0.2) / H
        fig.add_artist(plt.Line2D([lx, lx + 0.35 / W], [yy, yy], color=c, lw=lw * 1.6, transform=fig.transFigure))
        fig.text(lx + 0.45 / W, yy, txt, fontsize=6.5, family=font, color=ink, va="center")
    for i, (sym, txt) in enumerate([("37", "Sounding (sampled depth, m)"),
                                    ("▲", "Peak, height in metres" if labels else "Highest point (m)")]):
        yy = (1.5 - (i + 2) * 0.2) / H
        fig.text(lx + 0.17 / W, yy, sym, fontsize=6, family=font, color=rel["sounding_color"], style="italic",
                 ha="center", va="center")
        fig.text(lx + 0.45 / W, yy, txt, fontsize=6.5, family=font, color=ink, va="center")
    fig.text(lx + 4.7 / W, 1.5 / H, "Hills shaded by oblique light from the north-west; heights and depths in metres.",
             fontsize=6.5, family=font, color=ink, style="italic")


def _road_legend(fig, W, H, L, roads, st, ink, paper, font, extra=()):
    y = 0.7 / H
    x = L / W
    items = [("major", "Main highway", st["road_color"], 0.95, "-"), ("road", "Other main road", st["road_color"], 0.5, "-"),
             ("ferry", "Ferry route", st["ferry_color"], 0.6, (0, (4, 2.5))),
             ("taxi", "Water taxi", st["ferry_color"], 0.7, (0, (0.6, 1.8)))]
    for cls, txt, c, lw, ls in items:
        if not (roads.cls == cls).any():
            continue
        if ls == "-":
            fig.add_artist(plt.Line2D([x, x + 0.35 / W], [y, y], color=paper, lw=(lw + 0.8) * 1.6,
                                      transform=fig.transFigure))
        fig.add_artist(plt.Line2D([x, x + 0.35 / W], [y, y], color=c, lw=lw * 1.6, linestyle=ls,
                                  transform=fig.transFigure))
        t = fig.text(x + 0.45 / W, y, txt, fontsize=6.5, family=font, color=ink, va="center")
        bb = t.get_window_extent(fig.canvas.get_renderer())
        x = (bb.x1 / fig.dpi + 0.3) / W
    for txt, c, lw in extra:
        fig.add_artist(plt.Line2D([x, x + 0.35 / W], [y, y], color=c, lw=lw * 1.6, transform=fig.transFigure))
        t = fig.text(x + 0.45 / W, y, txt, fontsize=6.5, family=font, color=ink, va="center")
        bb = t.get_window_extent(fig.canvas.get_renderer())
        x = (bb.x1 / fig.dpi + 0.3) / W


def _rail_geometry(x, y, per_in, spacing=0.075, half=0.028):
    """Cross-tie railway symbol: the line plus short perpendicular ties every `spacing` inches.
    x, y in data units with `per_in` data units per inch."""
    d = np.r_[0, np.cumsum(np.hypot(np.diff(x), np.diff(y)))]
    if d[-1] <= 0:
        return x, y, []
    at = np.arange(spacing * per_in / 2, d[-1], spacing * per_in)
    px, py = np.interp(at, d, x), np.interp(at, d, y)
    i = np.clip(np.searchsorted(d, at) - 1, 0, len(x) - 2)
    dx, dy = x[i + 1] - x[i], y[i + 1] - y[i]
    n = np.hypot(dx, dy)
    n[n == 0] = 1
    nx, ny = -dy / n * half * per_in, dx / n * half * per_in
    return x, y, [[(a - u, b - v), (a + u, b + v)] for a, b, u, v in zip(px, py, nx, ny)]


def _rail(ax, x, y, per_in, ink, paper):
    from matplotlib.collections import LineCollection
    x, y, ties = _rail_geometry(np.asarray(x, float), np.asarray(y, float), per_in)
    ax.plot(x, y, color=paper, lw=2.4, alpha=0.8, zorder=4.7, solid_joinstyle="round")
    ax.add_collection(LineCollection(ties, colors=paper, linewidths=1.8, alpha=0.8, zorder=4.7))
    ax.plot(x, y, color=ink, lw=0.8, zorder=4.8, solid_joinstyle="round")
    ax.add_collection(LineCollection(ties, colors=ink, linewidths=0.6, zorder=4.8))


DISTRICT_INK = "#6e4a86"      # subdistricts: a muted violet, apart from the roads, contours and frontier


def _district_names(fig, ax, geo, ex, land, ext, label_boxes, font, ink, paper):
    """Subdistrict names in letter-spaced violet capitals, each kept inside its own subdistrict and clear
    of the other labels."""
    import geopandas as gpd
    from matplotlib.path import Path as MPath
    from shapely.geometry import Polygon
    from shapely.ops import polylabel
    from .places import Placer, _spaced
    dg = gpd.read_file(Path(__file__).resolve().parent.parent / ex["districts"])
    P = Placer(fig, ax, land, ext, label_boxes, font, ink, paper, "", "")
    inv = ax.transData.inverted()
    for _, row in dg.sort_values("name", key=lambda c: -dg.geometry.area).iterrows():
        g = max(getattr(row.geometry, "geoms", [row.geometry]), key=lambda q: q.area)
        xs, ys = geo.fwd(*np.asarray(g.exterior.coords).T)
        poly = Polygon(np.c_[xs, ys]).buffer(0)
        path = MPath(np.asarray(poly.exterior.coords) if poly.geom_type == "Polygon"
                     else np.asarray(max(poly.geoms, key=lambda q: q.area).exterior.coords))
        c = polylabel(poly if poly.geom_type == "Polygon" else max(poly.geoms, key=lambda q: q.area), 50)
        big = g.area > 0.5                                  # Beersheba
        inside = lambda bb: all(path.contains_point(inv.transform(pt)) for pt in      # noqa: E731
                                [(bb.x0, bb.y0), (bb.x1, bb.y0), (bb.x0, bb.y1), (bb.x1, bb.y1)])
        offs = [(0, 0, "center", "center")] + [(dx, dy, "center", "center") for k in (8, 16, 24, 32)
                                               for dx, dy in [(0, k), (0, -k), (k, 0), (-k, 0),
                                                              (k, k), (-k, k), (k, -k), (-k, -k)]]
        t = None
        for fs, txt in [(8.0 if big else 6.4, _spaced(str(row["name"]).upper())),
                        (5.4, _spaced(str(row["name"]).upper())), (5.4, str(row["name"]).upper())]:
            t = P.try_text(c.x, c.y, txt, offs, check=inside, fontsize=fs, color=DISTRICT_INK, alpha=0.9,
                           fontweight="bold" if big else "normal")
            if t is not None:
                break
        if t is None:
            print(f"  subdistrict name not placed: {row['name']}")
    label_boxes[:] = P.boxes


def _population_legend(fig, W, H, L, ink, paper, font, rail=False, districts=False):
    from .places import STAR_K, town_radius
    y, x = 1.88 / H, L / W
    t = fig.text(x, y, "Town population, end of 1944" + (" (stars: subdistrict capitals):" if districts else ":"), fontsize=6.5, family=font, color=ink, va="center",
                 style="italic")
    r_ = fig.canvas.get_renderer()
    x = (t.get_window_extent(r_).x1 / fig.dpi + 0.18) / W
    stars = districts
    for pop in (2000, 10000, 50000, 150000):
        r = town_radius(pop)
        fig.add_artist(plt.Line2D([x + r / 72 / W], [y], marker="o", ms=2 * r, mfc=ink, mec=paper, mew=0.6,
                                  transform=fig.transFigure))
        w = 2 * r / 72
        if stars:                                    # the capital's star at the same population, beside it
            rs = r * STAR_K
            fig.add_artist(plt.Line2D([x + (w + 0.04 + rs / 72) / W], [y], marker="*", ms=2 * rs, mfc=ink,
                                      mec=paper, mew=0.6, transform=fig.transFigure))
            w += 0.04 + 2 * rs / 72
        t = fig.text(x + (w + 0.07) / W, y, f"{pop:,}", fontsize=6.5, family=font, color=ink,
                     va="center")
        x = (t.get_window_extent(r_).x1 / fig.dpi + 0.22) / W
    x += 0.15 / W
    fig.add_artist(plt.Line2D([x + 1.7 / 72 / W], [y], marker="o", ms=3.4, mfc=paper, mec=ink, mew=0.7,
                              transform=fig.transFigure))
    t = fig.text(x + 0.1 / W, y, "Town outside Palestine (population not shown)", fontsize=6.5, family=font,
                 color=ink, va="center")
    if rail:
        x0 = t.get_window_extent(r_).x1 / fig.dpi + 0.45
        tx, ty, segs = _rail_geometry(np.array([x0, x0 + 0.5]), np.array([1.88, 1.88]), 1.0)
        from matplotlib.collections import LineCollection
        fig.add_artist(plt.Line2D(tx / W, ty / H, color=ink, lw=0.8, transform=fig.transFigure))
        fig.add_artist(LineCollection([[(a / W, b / H) for a, b in sg] for sg in segs], colors=ink,
                                      linewidths=0.6, transform=fig.transFigure))
        x = (x0 + 0.1) / W
        fig.text(x + 0.6 / W, y, "Railway, 1943 (incl. Hejaz Railway)",
                 fontsize=6.5, family=font, color=ink, va="center")


def _frontier_legend(fig, W, H, L, ex, rel, ink, font, road_style=None, paper=None):
    y, x = 0.7 / H, L / W
    for c, lw, ls, a in [(rel.get("frontier_ribbon", "#c9867a"), 4.2, "-", 0.45), (ink, 0.9, (0, (7, 2, 1.2, 2)), 1)]:
        fig.add_artist(plt.Line2D([x, x + 0.45 / W], [y, y], color=c, lw=lw, linestyle=ls, alpha=a,
                                  transform=fig.transFigure))
    fig.text(x + 0.55 / W, y, ex.get("frontier_label", "Frontier"), fontsize=6.5, family=font, color=ink,
             va="center")
    if ex.get("rivers"):
        x2 = x + 2.6 / W
        fig.add_artist(plt.Line2D([x2, x2 + 0.35 / W], [y, y], color=rel.get("label_water", "#3d6a80"), lw=1.1,
                                  transform=fig.transFigure))
        fig.text(x2 + 0.45 / W, y, "River", fontsize=6.5, family=font, color=ink, va="center")
    if road_style:
        x3 = x + 3.5 / W
        fig.add_artist(plt.Line2D([x3, x3 + 0.35 / W], [y, y], color=paper, lw=1.8 * 1.6,
                                  transform=fig.transFigure))
        fig.add_artist(plt.Line2D([x3, x3 + 0.35 / W], [y, y], color=road_style["road_color"], lw=0.95 * 1.6,
                                  transform=fig.transFigure))
        fig.text(x3 + 0.45 / W, y, "Main road, c. 1943", fontsize=6.5, family=font, color=ink, va="center")
    if ex.get("districts"):
        y2 = y + 0.22 / H                         # above the frontier row, beside the colour bar
        for c, lw, ls, a in [(DISTRICT_INK, 5.0, "-", 0.20), (paper, 2.2, "-", 0.55),
                             (DISTRICT_INK, 1.15, (0, (4.5, 1.8)), 1)]:
            fig.add_artist(plt.Line2D([x, x + 0.45 / W], [y2, y2], color=c, lw=lw, alpha=a, linestyle=ls,
                                      transform=fig.transFigure))
        fig.text(x + 0.55 / W, y2, "Subdistrict and its name, 1947 (approx. ±2 km)", fontsize=6.5, family=font,
                 color=ink, va="center")


def _scale(fig, W, H, Rm, per_in, ink, paper, font, miles="nautical"):
    m_per_in = per_in                               # conformal conic: ~true scale everywhere
    target = 2.2 * m_per_in
    right = 1 - Rm / W
    first = ((NM, [1, 2, 5, 10, 20, 25, 50, 100], "Nautical miles") if miles == "nautical" else
             (1609.344, [1, 2, 5, 10, 20, 25, 50, 100], "Miles"))
    for row, (unit, size, label) in enumerate([first,
                                               (1000, [1, 2, 5, 10, 20, 25, 50, 100, 200], "Kilometres")]):
        n_units = max(s for s in size if s * unit <= target)
        L_in = n_units * unit / m_per_in
        x1 = right
        x0 = right - L_in / W
        y = (1.46 - row * 0.42) / H
        bh = 0.055 / H
        segs = 5 if n_units % 5 == 0 else 4 if n_units % 4 == 0 else 2
        for i in range(segs):
            xa = x0 + (x1 - x0) * i / segs
            fig.add_artist(Rectangle((xa, y), (x1 - x0) / segs, bh, transform=fig.transFigure,
                                     fc=ink if i % 2 == 0 else paper, ec=ink, lw=0.5))
        for i in (0, segs):
            v = n_units * i / segs
            fig.text(x0 + (x1 - x0) * i / segs, y - 0.04 / H, f"{v:g}", fontsize=6, family=font, color=ink,
                     ha="center", va="top")
        fig.text(x0, y + bh + 0.05 / H, label, fontsize=6.5, family=font, color=ink, style="italic")


def _export(fig, out, page, dpi, formats, paper):
    """Write the sheet at true page size: vector PDF (scaled from the design size) and/or rasters."""
    s = page[0] / DESIGN_W
    outs = []
    for fmt in formats:
        f = out.with_suffix("." + fmt)
        if fmt == "pdf":
            tmp = f.with_suffix(".design.pdf")
            fig.savefig(tmp, dpi=dpi * s, facecolor=paper)
            from pypdf import PdfReader, PdfWriter
            r, w = PdfReader(tmp), PdfWriter()
            pg = r.pages[0]
            pg.scale_by(s)
            w.add_page(pg)
            w.add_metadata({"/Title": out.stem})
            with open(f, "wb") as fh:
                w.write(fh)
            tmp.unlink()
        else:
            tmp = f.with_suffix(".tmp.png")
            fig.savefig(tmp, dpi=dpi * s, facecolor=paper)
            from PIL import Image
            Image.MAX_IMAGE_PIXELS = None
            im = Image.open(tmp).convert("RGB")
            if fmt in ("tif", "tiff"):
                im.save(f, dpi=(dpi, dpi), compression="tiff_lzw")
            else:
                im.save(f, dpi=(dpi, dpi), optimize=False)
            tmp.unlink()
        outs.append(f)
    return outs
