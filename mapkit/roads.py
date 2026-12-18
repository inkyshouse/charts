"""Main roads and ferry routes from Natural Earth (public domain), for the nautical charts."""
from __future__ import annotations

import numpy as np

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NE = ROOT / "data" / "naturalearth" / "ne_10m_roads.zip"
URL = "https://naciscdn.org/naturalearth/10m/cultural/ne_10m_roads.zip"
ATTRIBUTION = "Roads: Natural Earth"


def load_roads(bbox, crs=3857):
    """Roads inside a lon/lat bbox, projected to `crs`, with a 'cls' of major / road / ferry."""
    import geopandas as gpd
    if not NE.exists():
        import requests
        r = requests.get(URL, timeout=300)
        r.raise_for_status()
        NE.parent.mkdir(parents=True, exist_ok=True)
        NE.write_bytes(r.content)
    g = gpd.read_file(f"zip://{NE}", bbox=tuple(bbox))
    if not len(g):
        return g
    g["cls"] = "road"
    # Natural Earth types Canada's 100-series as Major Highway / expressway, but Iceland's
    # Ring Road only by importance rank, so ranks 3-4 count as main highways too
    g.loc[(g["type"] == "Major Highway") | (g["expressway"] == 1) | (g["scalerank"] <= 4), "cls"] = "major"
    g.loc[g["type"] == "Ferry Route", "cls"] = "ferry"
    g["ref"] = g["name"].fillna(g["label"]).fillna("").astype(str).str.strip()
    g.loc[g["cls"] == "ferry", "ref"] = ""
    return g.to_crs(crs)


def draw_roads(ax, roads, style, paper):
    if roads is None or not len(roads):
        return
    road_c, ferry_c = style["road_color"], style["ferry_color"]
    f = roads[roads.cls == "ferry"]
    if len(f):
        f.plot(ax=ax, color=ferry_c, linewidth=0.6, linestyle=(0, (4, 2.5)), zorder=4.3)
    t = roads[roads.cls == "taxi"]
    if len(t):
        t.plot(ax=ax, color=ferry_c, linewidth=0.7, linestyle=(0, (0.6, 1.8)), zorder=4.3)
    for cls, core, casing in (("road", 0.5, 1.2), ("major", 0.95, 1.8)):
        s = roads[roads.cls == cls]
        if len(s):
            s.plot(ax=ax, color=paper, linewidth=casing, alpha=0.9, zorder=4.4)
            s.plot(ax=ax, color=road_c, linewidth=core, zorder=4.5)


def draw_shields(placer, roads, style, per_in, max_n=16):
    """One route-number shield per route, on its longest stretch, avoiding other labels."""
    if roads is None or not len(roads):
        return
    s = roads[(roads.cls != "ferry") & (roads.ref != "")]
    if not len(s):
        return
    lines = s.explode(index_parts=False)
    lines["len"] = lines.length
    best = lines.sort_values("len", ascending=False).drop_duplicates("ref")
    best = best[best["len"] > 1.0 * per_in]
    best = best.assign(major=(best.cls == "major")).sort_values(["major", "len"], ascending=False)
    for _, r in best.head(max_n).iterrows():
        for t in (0.5, 0.35, 0.65, 0.2, 0.8):
            p = r.geometry.interpolate(t, normalized=True)
            box = dict(boxstyle="round,pad=0.2", fc=placer.paper, ec=style["road_color"], lw=0.5)
            if placer.try_text(p.x, p.y, r.ref, [(0, 0, "center", "center")], fontsize=4.8,
                               color=style["road_color"], bbox=box, fontweight="bold") is not None:
                break


def traced_routes(spec, elev, ext, sea, fwd, crs, gaz_cc, bbox, max_px=1500):
    """Hand-listed roads and ferry routes for a sheet, drawn to fit its own terrain.

    spec: list of dicts {"cls": "major"|"road"|"ferry"|"taxi", "ref": str, "via": [place name or [lon, lat], ...]}.
    Roads follow the least-cost path between waypoints over the DEM (cost rises with slope, water is
    impassable), so they hug coasts and valleys like the real road. Ferry and water-taxi routes are
    steered through open water: land is impassable and the cost rises close to shore, so a route
    leaves its harbour, rounds headlands and islands with sea room, then is straightened into the
    few long legs a vessel actually steers.
    """
    import geopandas as gpd
    from scipy.ndimage import distance_transform_edt
    from shapely.geometry import LineString
    from skimage.graph import route_through_array
    from .places import gazetteer
    from .streams import _chaikin
    h, w = elev.shape
    f = max(1, int(np.ceil(max(h, w) / max_px)))
    e, wat = elev[::f, ::f], sea[::f, ::f]
    hh, ww = e.shape
    xmin, xmax, ymin, ymax = ext
    cell = (xmax - xmin) / ww
    gy, gx = np.gradient(e, cell)
    slope = np.hypot(gx, gy)
    cost = 1 + 60 * slope ** 1.5
    cost[wat] = 1e6
    d = gaz_cc and gazetteer(gaz_cc)
    if d is not None:
        lon0, lat0, lon1, lat1 = bbox
        d = d[(d.lon > lon0) & (d.lon < lon1) & (d.lat > lat0) & (d.lat < lat1) & d.fcode.str.startswith("PPL")]
    _, (ir, ic) = distance_transform_edt(wat, return_indices=True)        # nearest water cell
    dland, (lr, lc) = distance_transform_edt(~wat, return_indices=True)   # nearest land cell
    dland = dland * cell
    # keep ~1 km off the shore where there is room; narrow channels that the elevation grid has pinched shut (under ~1 km
    # across) may be crossed at a high price, anything wider stays impassable
    dwat = distance_transform_edt(~wat) * cell
    sea_cost = np.where(wat, 1 + 12 * np.exp(-dland / 600.0), np.where(dwat < 500, 25.0, 1e6))

    def rc(p):
        if isinstance(p, str):
            m = d[(d.name == p) | (d.ascii == p)]
            if not len(m):
                raise KeyError(f"route waypoint not found: {p}")
            p = (float(m.iloc[0].lon), float(m.iloc[0].lat))
        x, y = fwd(*p)
        return (int(np.clip((ymax - y) / (ymax - ymin) * hh, 0, hh - 1)),
                int(np.clip((x - xmin) / (xmax - xmin) * ww, 0, ww - 1)))

    def xy(r, c):
        return np.column_stack([xmin + (np.asarray(c) + 0.5) * cell, ymax - (np.asarray(r) + 0.5) * cell])

    rows = []
    for s in spec:
        pts = [rc(p) for p in s["via"]]
        if s["cls"] in ("ferry", "taxi"):
            a, b = pts[0], pts[-1]
            pts[0] = (int(ir[a]), int(ic[a])) if not wat[a] else a
            pts[-1] = (int(ir[b]), int(ic[b])) if not wat[b] else b
            pts = [(int(ir[p]), int(ic[p])) if not wat[p] else p for p in pts]
            path = []
            for a, b in zip(pts, pts[1:]):
                seg, _ = route_through_array(sea_cost, a, b, fully_connected=True, geometric=True)
                path += seg if not path else seg[1:]
            line = _sail(xy(*zip(*path)), wat, ext, cell, dland)
            if s.get("tail"):        # fixed points beyond the grid (off the sheet edge), drawn as given
                tl = np.column_stack(fwd(*np.asarray(s["tail"], float).T))
                k = max(2, len(line) // 12)
                line = np.vstack([line[:-k], _chaikin(np.vstack([line[-k:], tl]), 3)])
        else:
            pts = [(int(lr[p]), int(lc[p])) if wat[p] else p for p in pts]
            path = []
            for a, b in zip(pts, pts[1:]):
                seg, _ = route_through_array(cost, a, b, fully_connected=True, geometric=True)
                path += seg if not path else seg[1:]
            line = _chaikin(xy(*zip(*path))[::2], 3)
        rows.append(dict(cls=s["cls"], ref=s.get("ref", ""), geometry=LineString(line)))
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=crs)


def _sail(line, wat, ext, cell, dland=None, room=450.0, harbour=500.0):
    """Straighten a routed water path into a few legs, then round the turns.

    A leg may not cross land (except where the routed path itself crossed a channel the elevation
    grid had pinched shut) and, away from the terminals, keeps `room` metres off the shore.
    """
    from shapely.geometry import LineString
    from scipy.ndimage import binary_dilation
    from .streams import _chaikin
    xmin, xmax, ymin, ymax = ext
    hh, ww = wat.shape

    def cells(ls, step=0.5):
        n = max(2, int(ls.length / (cell * step)))
        u = np.linspace(0, 1, n)
        pts = np.array([ls.interpolate(t, normalized=True).coords[0] for t in u])
        r = np.clip(((ymax - pts[:, 1]) / cell).astype(int), 0, hh - 1)
        c = np.clip(((pts[:, 0] - xmin) / cell).astype(int), 0, ww - 1)
        return u * ls.length, r, c

    ls = LineString(line)
    _, r0, c0 = cells(ls)
    crossed = np.zeros_like(wat)
    crossed[r0[~wat[r0, c0]], c0[~wat[r0, c0]]] = True
    ok_land = binary_dilation(crossed, iterations=3)
    need = np.full(wat.shape, room)
    if dland is not None:          # the routed path's own clearance, spread to its neighbourhood
        from scipy.ndimage import grey_dilation
        own = np.full(wat.shape, room)
        own[r0, c0] = np.minimum(dland[r0, c0] * 0.8, room)
        need = -grey_dilation(-own, size=7)

    def bad(cand):
        along, r, c = cells(cand)
        b = ~wat[r, c] & ~ok_land[r, c]
        if dland is not None:      # in a narrow passage, ask no more room than the routed path had there
            sea_room = (along > harbour) & (along < cand.length - harbour) & wat[r, c]
            b = b | (sea_room & (dland[r, c] < np.minimum(room, need[r, c])))
        return int(b.sum())

    def smooth(cand):
        """ease the bends: resample evenly, then a Gaussian pass that keeps both terminals fixed"""
        from scipy.ndimage import gaussian_filter1d
        n = max(8, int(cand.length / 60.0))
        pts = np.array([cand.interpolate(t, normalized=True).coords[0] for t in np.linspace(0, 1, n)])
        for sig_m in (900, 650, 450, 300, 180):
            sg = sig_m / (cand.length / (n - 1))
            if sg < 1:
                break
            pad = int(3 * sg) + 1
            ext_ = np.vstack([np.repeat(pts[:1], pad, 0), pts, np.repeat(pts[-1:], pad, 0)])
            sm_ = np.column_stack([gaussian_filter1d(ext_[:, k], sg) for k in (0, 1)])[pad:-pad]
            sm_[0], sm_[-1] = pts[0], pts[-1]
            out = LineString(sm_)
            if bad(out) <= 2:
                return out
        return cand

    for tol in (40, 25, 15, 9, 5, 3):
        sm = LineString(_chaikin(np.asarray(ls.simplify(tol * cell).coords), 3))
        if bad(sm) <= 2:
            return np.asarray(smooth(sm).coords)
    return np.asarray(smooth(LineString(_chaikin(np.asarray(ls.simplify(1.5 * cell).coords), 3))).coords)
