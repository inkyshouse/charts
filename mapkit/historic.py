"""Historical sheets: frontiers, inland water and period details that modern data lacks.

Palestine 1943: the Mandate's frontiers were fixed in 1906 (Egypt), 1922 (Transjordan, along
the Jordan, the Dead Sea and the Arava) and 1923 (Lebanon and Syria). Today's Natural Earth
lines follow them closely, so the Mandate is rebuilt as Israel + West Bank + Gaza minus the
Golan Heights and Shebaa Farms (Syrian / Lebanese in 1943), with the whole Sea of Galilee,
which the 1923 line kept inside Palestine.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
NE = ROOT / "data" / "naturalearth"
NE_URL = "https://naciscdn.org/naturalearth/10m/{kind}/{name}.zip"
ATTRIBUTION = "Frontier, lakes and River Jordan: Natural Earth"


def _ne(name, kind="cultural"):
    import geopandas as gpd
    f = NE / f"{name}.zip"
    if not f.exists():
        import requests
        r = requests.get(NE_URL.format(kind=kind, name=name), timeout=300)
        r.raise_for_status()
        NE.mkdir(parents=True, exist_ok=True)
        f.write_bytes(r.content)
    return gpd.read_file(f"zip://{f}")


def palestine_1943():
    """(territory polygon, frontier lines) in lon/lat."""
    from shapely.ops import unary_union
    c = _ne("ne_10m_admin_0_countries")
    d = _ne("ne_10m_admin_0_disputed_areas")
    lakes = _ne("ne_10m_lakes", "physical")
    galilee = unary_union(lakes[lakes.name == "Sea of Galilee"].geometry)
    syrian = unary_union(d[d.NAME.isin(["Golan Heights", "Shebaa Farms", "UNDOF Zone"])].geometry)
    mand = unary_union(c[c.ADMIN.isin(["Israel", "Palestine"])].geometry).buffer(1e-4).buffer(-1e-4)
    mand = mand.difference(syrian).union(galilee).buffer(1e-4).buffer(-1e-4)
    neigh = unary_union(list(c[c.ADMIN.isin(["Lebanon", "Syria", "Jordan", "Egypt"])].geometry) + [syrian])
    frontier = mand.boundary.intersection(neigh.buffer(0.01))
    from shapely.geometry import MultiLineString
    from shapely.ops import linemerge
    parts = [g for g in getattr(frontier, "geoms", [frontier]) if g.geom_type == "LineString"]
    frontier = linemerge(MultiLineString([g for g in parts if g.length > 0.02]))   # drop slivers
    return mand, frontier


def lake_polys(names):
    from shapely.ops import unary_union
    lakes = _ne("ne_10m_lakes", "physical")
    return unary_union(lakes[lakes.name.isin(names)].geometry)


def rivers(names, bbox):
    r = _ne("ne_10m_rivers_lake_centerlines", "physical")
    r = r[r.name.isin(names) & (r.featurecla == "River")]
    return r.cx[bbox[0]:bbox[2], bbox[1]:bbox[3]]


def rasterize(geom, ext, shape, fwd):
    """Boolean mask of `geom` (lon/lat) on the sheet grid (projected `ext`, row 0 at the top)."""
    from matplotlib.path import Path as MPath
    from shapely.geometry import MultiPolygon, Polygon
    xmin, xmax, ymin, ymax = ext
    h, w = shape
    out = np.zeros(shape, bool)
    polys = [geom] if isinstance(geom, Polygon) else list(getattr(geom, "geoms", []))
    for p in polys:
        if not isinstance(p, (Polygon, MultiPolygon)) or p.is_empty:
            continue
        xs, ys = fwd(*np.asarray(p.exterior.coords).T)
        c0 = max(int((min(xs) - xmin) / (xmax - xmin) * w) - 1, 0)
        c1 = min(int((max(xs) - xmin) / (xmax - xmin) * w) + 2, w)
        r0 = max(int((ymax - max(ys)) / (ymax - ymin) * h) - 1, 0)
        r1 = min(int((ymax - min(ys)) / (ymax - ymin) * h) + 2, h)
        if c1 <= c0 or r1 <= r0:
            continue
        X = xmin + (np.arange(c0, c1) + 0.5) * (xmax - xmin) / w
        Y = ymax - (np.arange(r0, r1) + 0.5) * (ymax - ymin) / h
        gx, gy = np.meshgrid(X, Y)
        inside = MPath(np.c_[xs, ys]).contains_points(np.c_[gx.ravel(), gy.ravel()]).reshape(gx.shape)
        for hole in p.interiors:
            hx, hy = fwd(*np.asarray(hole.coords).T)
            inside &= ~MPath(np.c_[hx, hy]).contains_points(np.c_[gx.ravel(), gy.ravel()]).reshape(gx.shape)
        out[r0:r1, c0:c1] |= inside
    return out


def water_mask(elev, ext, fwd, spec):
    """Sea and lakes for sheets whose land dips below sea level.

    sea: cells at or below 0 m connected to the frame edge (so the Jordan valley stays land).
    lakes: ('level', metres, (lon, lat)) floods the DEM up to a historical lake level from a seed;
           ('ellipse', (lon, lat), (length_km, width_km), metres) for a drained lake;
           ('ne', [names]) uses Natural Earth lake outlines.
    Returns (sea, lakes, lake_levels) where lake_levels is a float grid (nan off lakes).
    """
    from scipy.ndimage import binary_opening, label
    h, w = elev.shape
    xmin, xmax, ymin, ymax = ext

    def cell(lon, lat):
        x, y = fwd(lon, lat)
        return (int(np.clip((ymax - y) / (ymax - ymin) * h, 0, h - 1)),
                int(np.clip((x - xmin) / (xmax - xmin) * w, 0, w - 1)))

    lab, _ = label(elev <= 0)
    edge = np.unique(np.r_[lab[0], lab[-1], lab[:, 0], lab[:, -1]])
    sea = np.isin(lab, edge[edge > 0])
    lakes = np.zeros_like(sea)
    level = np.full(elev.shape, np.nan, np.float32)
    for kind, *args in spec.get("lakes", []):
        if kind == "ellipse":                 # a vanished lake of known centre and size
            (lon, lat), (len_km, wid_km), z = args
            from shapely.geometry import Point
            from shapely import affinity
            dlat, dlon = len_km / 2 / 111.0, wid_km / 2 / (111.0 * np.cos(np.radians(lat)))
            m = rasterize(affinity.scale(Point(lon, lat).buffer(1, 64), dlon, dlat), ext, elev.shape, fwd)
        elif kind == "mask":                  # a ready-made lake mask (e.g. JRC surface water), each lake flat
            m = args[0] & ~sea
            lab, n = label(m)
            if n:
                import scipy.ndimage as ndi
                med = np.asarray(ndi.median(elev, lab, index=np.arange(1, n + 1)), np.float32)
                level = np.where(m, np.r_[np.float32(np.nan), med][lab], level)
            lakes |= m
            continue
        elif kind == "level":
            z, seed = args
            lab, _ = label(binary_opening(elev <= z, iterations=1))
            r, c = cell(*seed)
            m = lab == lab[r, c] if lab[r, c] else np.zeros_like(sea)
        else:
            z = args[1] if len(args) > 1 else None
            m = rasterize(lake_polys(args[0]), ext, elev.shape, fwd)
            if z is None:
                z = float(np.median(elev[m])) if m.any() else 0.0
        lakes |= m
        level[m] = z
    return sea & ~lakes, lakes, level


def routed_roads(routes, bbox, max_detour=1.5):
    """Period roads given as waypoint lists, each leg drawn along the shortest present-day
    Natural Earth road between its waypoints (old main roads mostly survive as modern ones).
    Returns (GeoDataFrame of lon/lat lines, list of legs drawn straight because no road fitted)."""
    import geopandas as gpd
    import networkx as nx
    from scipy.spatial import cKDTree
    from shapely.geometry import LineString
    from .roads import NE as NE_ROADS
    lon0, lat0, lon1, lat1 = bbox
    g = gpd.read_file(f"zip://{NE_ROADS}", bbox=(lon0 - 0.3, lat0 - 0.3, lon1 + 0.3, lat1 + 0.3))
    k = np.cos(np.radians((lat0 + lat1) / 2))
    G = nx.Graph()
    for geom in g.geometry:
        for part in getattr(geom, "geoms", [geom]):
            c = [(round(x, 5), round(y, 5)) for x, y in part.coords]
            for a, b in zip(c, c[1:]):
                G.add_edge(a, b, w=np.hypot((a[0] - b[0]) * k, a[1] - b[1]))
    nodes = list(G.nodes)
    tree = cKDTree([(x * k, y) for x, y in nodes])
    # Natural Earth segments do not always share vertices: bridge near-touching ends, at a cost
    for i, j in tree.query_pairs(0.012):
        a, b = nodes[i], nodes[j]
        if not G.has_edge(a, b):
            G.add_edge(a, b, w=3 * np.hypot((a[0] - b[0]) * k, a[1] - b[1]))
    lines, straight = [], []
    for route in routes:
        for (a, b) in zip(route, route[1:]):
            d = np.hypot((a[0] - b[0]) * k, a[1] - b[1])
            na = nodes[tree.query((a[0] * k, a[1]))[1]]
            nb = nodes[tree.query((b[0] * k, b[1]))[1]]
            try:
                path = nx.shortest_path(G, na, nb, weight="w")
                plen = sum(G[u][v]["w"] for u, v in zip(path, path[1:]))
            except nx.NetworkXNoPath:
                path, plen = None, np.inf
            if path is None or len(path) < 2 or plen > max_detour * d + 0.02:
                lines.append(LineString([a, b]))
                straight.append((a, b))
            else:
                lines.append(LineString([a] + path + [b]))
    return gpd.GeoDataFrame(geometry=lines, crs=4326), straight
