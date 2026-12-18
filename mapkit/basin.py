"""River basins traced from elevation: catchment outline, main-stem profile, area and length.

The elevation tiles are routed with D8 flow directions (pysheds). Across flat country such as the
Kalahari or the Langres plateau a plain DEM routes rivers into the wrong valleys, so the main rivers
of Natural Earth are burned into the surface first, each along a bed that only falls downstream (deep
at the head, easing to the true surface at the mouth). The catchment is everything that drains to the
outlet; the profile follows the flow path from the named source (or the farthest one) to it.
Results are cached under data/basin/ (not committed) and recomputed when a basin's settings change.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import numpy as np

from . import relief

CACHE = Path(__file__).resolve().parent.parent / "data" / "basin"
NE_RIVERS = Path(__file__).resolve().parent.parent / "data" / "naturalearth" / "ne_10m_rivers_lake_centerlines.zip"
VERSION = 5          # bump when the routing method changes, so cached basins are recomputed
LAND = Path(__file__).resolve().parent.parent / "data" / "land-50m.geojson"   # Natural Earth land, 1:50m
D8 = {64: (-1, 0), 128: (-1, 1), 1: (0, 1), 2: (1, 1), 4: (1, 0), 8: (1, -1), 16: (0, -1), 32: (-1, -1)}

BASINS = {
    "thames": dict(
        name="Thames",
        bbox=(-2.4, 50.95, 1.15, 52.35),
        stream_km2=30.0, burn=["Thames", "Severn"],
        main="Thames",                       # outlet: down the Thames to the coast (head of the estuary)
        # ...then on through the estuary to the sea: everything draining into the tidal water between
        # Dagenham and the Shoeburyness-Sheerness line (the Medway, Darent and the marshes) is counted
        # the Medway is missing from Natural Earth: its course from the Weald to its own estuary
        burn_lines=[("Medway", [(0.06, 51.13), (0.27, 51.195), (0.43, 51.225), (0.52, 51.27), (0.48, 51.31),
                                (0.50, 51.385), (0.56, 51.41), (0.66, 51.43), (0.74, 51.445)])],
        estuary=dict(poly=[(0.10, 51.53), (0.45, 51.535), (0.62, 51.55), (0.80, 51.545), (0.80, 51.42),
                           (0.66, 51.37), (0.47, 51.35), (0.30, 51.42), (0.10, 51.44)]),
        onward=[(0.137, 51.50), (0.20, 51.48), (0.37, 51.45), (0.48, 51.47), (0.60, 51.50), (0.79, 51.49)],
        outlet_name="Thames Estuary",
        source_near=(-2.030, 51.694),        # Thames Head, the official source near Kemble
        end_name="the sea",
        marks=[("Oxford", -1.257, 51.75), ("Reading", -0.97, 51.46), ("Teddington", -0.325, 51.425),
               ("London Bridge", -0.088, 51.508), ("Gravesend", 0.37, 51.443), ("Southend", 0.71, 51.535)],
        rivers=[("Thames", -1.55, 51.66), ("Kennet", -1.35, 51.42), ("Cherwell", -1.30, 52.02),
                ("Lea", -0.02, 51.80), ("Medway", 0.45, 51.20)],
        countries=[("ENGLAND", -1.9, 52.15), ("WALES", -2.3, 51.9)],
    ),
    "seine": dict(
        name="Seine",
        bbox=(-0.3, 46.6, 6.8, 50.9),
        stream_km2=30.0, burn=["Seine", "Marne", "Yonne", "Loire", "Maas", "Schelde", "Sane", "Doubs", "Vienne"],
        main="Seine",                        # outlet: down the Seine to the coast (head of the estuary)
        estuary=dict(poly=[(0.10, 49.50), (0.30, 49.50), (0.50, 49.52), (0.75, 49.565), (0.95, 49.47),
                           (0.80, 49.40), (0.45, 49.41), (0.25, 49.40), (0.10, 49.42)]),   # to Le Havre, with the Risle
        onward=[(0.872, 49.44), (0.80, 49.50), (0.73, 49.53), (0.60, 49.49), (0.47, 49.47), (0.30, 49.45),
                (0.14, 49.46)],
        outlet_name="Seine Estuary",
        source_near=(4.716, 47.487),         # Source-Seine, the official source on the Langres plateau
        end_name="the sea",
        marks=[("Troyes", 4.07, 48.30), ("Montereau", 2.95, 48.385), ("Paris", 2.35, 48.857),
               ("Rouen", 1.09, 49.443), ("Le Havre", 0.107, 49.494)],
        rivers=[("Seine", 3.9, 48.6), ("Marne", 3.6, 49.0), ("Oise", 2.7, 49.45), ("Yonne", 3.45, 47.75),
                ("Aube", 4.55, 48.45), ("Eure", 1.30, 48.75)],
        countries=[("FRANCE", 1.3, 47.4), ("BELGIUM", 4.8, 50.25)],
    ),
    "okavango-delta": dict(
        name="Okavango",
        bbox=(14.0, -21.5, 24.5, -11.5),
        burn=["Okavango", "Cubango", "Cuito", "Cuando", "Linyanti", "Chobe", "Zambezi", "Cunene", "Kabompo",
              "Lungwebungu"],
        outlet=(21.78, -18.27),                # Mohembo, where the river enters the Panhandle
        outlet_name="Mohembo",
        # beyond the outlet the water spreads through the delta: the profile follows the Okavango,
        # Jao and Boro channels to the Thamalakane at Maun
        onward=[(21.80, -18.27), (21.84, -18.37), (22.05, -18.55), (22.25, -18.72), (22.42, -18.84),
                (22.56, -18.95), (22.68, -19.10), (22.85, -19.30), (23.05, -19.50), (23.25, -19.70),
                (23.42, -19.88), (23.42, -19.99)],
        end_name="Maun",
        # a dry tributary shown apart from the active catchment: (name, a point on its lower course)
        dry=("Omatako", (19.70, -18.8)),
        marks=[("Rundu", 19.77, -17.92), ("Cuito confluence", 20.77, -17.97), ("Mohembo", 21.78, -18.27),
               ("Maun", 23.42, -19.99)],
        rivers=[("Cubango", 15.75, -14.6), ("Cuito", 20.1, -15.1), ("Okavango", 20.2, -18.3),
                ("Omatako", 18.0, -19.3)],
        countries=[("ANGOLA", 20.6, -12.3), ("NAMIBIA", 16.2, -19.4), ("BOTSWANA", 21.3, -20.9),
                   ("ZAMBIA", 23.2, -15.2)],
    ),
}


def _geod():
    from pyproj import Geod
    return Geod(ellps="WGS84")


def _route(e, ext, burn_names, depth=40.0, extra_lines=()):
    import rasterio
    import geopandas as gpd
    from rasterio.features import rasterize
    from rasterio.transform import from_bounds
    if not hasattr(np, "in1d"):          # pysheds 0.5 still calls np.in1d, removed in NumPy 2.4
        np.in1d = lambda a, b, **k: np.isin(a, b, **k).ravel()
    from pysheds.grid import Grid
    xmin, xmax, ymin, ymax = ext
    hh, ww = e.shape
    tf = from_bounds(xmin, ymin, xmax, ymax, ww, hh)
    rv = gpd.read_file(f"zip://{NE_RIVERS}")
    rv = rv[rv.name.isin(burn_names)].to_crs(3857)
    if extra_lines:          # rivers Natural Earth leaves out, given as lon/lat lines source -> mouth
        from shapely.geometry import LineString
        add = gpd.GeoSeries([LineString(l) for l in extra_lines], crs=4326).to_crs(3857)
        rv = gpd.GeoDataFrame(geometry=list(rv.geometry) + list(add), crs=3857)
    burn = rasterize(((g, 1) for g in rv.geometry), out_shape=(hh, ww), transform=tf,
                     all_touched=True).astype(bool)
    # burn each river so its bed only ever falls downstream: a generalised line that strays over a
    # rise would otherwise dam its own trench and spill the water into the next valley
    from scipy.ndimage import minimum_filter
    emin = minimum_filter(e, 3)
    bed = np.full(e.shape, np.inf)
    cell = (xmax - xmin) / ww
    for g in rv.geometry:
        for part in getattr(g, "geoms", [g]):
            n = max(2, int(part.length / (cell * 0.5)))
            pts = np.array([part.interpolate(t, normalized=True).coords[0] for t in np.linspace(0, 1, n)])
            c = np.clip(((pts[:, 0] - xmin) / cell).astype(int), 0, ww - 1)
            r = np.clip(((ymax - pts[:, 1]) / ((ymax - ymin) / hh)).astype(int), 0, hh - 1)
            z = emin[r, c]
            if z[0] < z[-1]:                     # orient source -> mouth
                r, c, z = r[::-1], c[::-1], z[::-1]
            # deep at the head, easing to the true surface at the mouth so the trench never ends in a pit
            z = np.minimum.accumulate(np.minimum.accumulate(z) - depth * np.linspace(1, 0, len(z)))
            np.minimum.at(bed, (r, c), z)
    e2 = np.where(np.isfinite(bed), np.minimum(e, bed), e).astype(np.float64)
    with tempfile.NamedTemporaryFile(suffix=".tif") as tmp:
        with rasterio.open(tmp.name, "w", driver="GTiff", width=ww, height=hh, count=1, dtype="float64",
                           transform=tf, crs="EPSG:3857") as dst:
            dst.write(e2, 1)
        grid = Grid.from_raster(tmp.name)
        dem = grid.read_raster(tmp.name)
    dem = grid.resolve_flats(grid.fill_depressions(grid.fill_pits(dem)))
    fdir = np.asarray(grid.flowdir(dem)).astype(np.int32)
    acc = np.asarray(grid.accumulation(grid.flowdir(dem))).astype(np.float64)
    return fdir, acc, burn, tf


def _downstream(fdir):
    hh, ww = fdir.shape
    tr = np.full(hh * ww, -1, np.int64)
    R, C = np.indices(fdir.shape)
    for k, (dr, dc) in D8.items():
        m = fdir == k
        rr, cc = R[m] + dr, C[m] + dc
        ok = (rr >= 0) & (rr < hh) & (cc >= 0) & (cc < ww)
        tr[np.flatnonzero(m)[ok]] = rr[ok] * ww + cc[ok]
    return tr


def _upstream(tr, start):
    src = np.flatnonzero(tr >= 0)
    dst = tr[src]
    o = np.argsort(dst, kind="stable")
    src, dst = src[o], dst[o]
    n = tr.size
    lo = np.searchsorted(dst, np.arange(n))
    hi = np.searchsorted(dst, np.arange(n), side="right")
    seen = np.zeros(n, bool)
    stack = [int(v) for v in np.atleast_1d(start)]
    seen[stack] = True
    while stack:
        k = stack.pop()
        for u in src[lo[k]:hi[k]]:
            if not seen[u]:
                seen[u] = True
                stack.append(u)
    return seen


def _snap(acc, mask, tf, lon, lat, w=12):
    mx, my = relief.merc(lon, lat)
    c, r = ~tf * (float(mx), float(my))
    r, c = int(r), int(c)
    hh, ww = acc.shape
    if not (0 <= r < hh and 0 <= c < ww):
        raise ValueError(f"point {lon}, {lat} lies outside the basin's elevation grid")
    r0, c0 = max(0, r - w), max(0, c - w)
    sub = np.where(mask[r0:r + w + 1, c0:c + w + 1], acc[r0:r + w + 1, c0:c + w + 1], 0)
    if sub.max() <= 0:
        sub = acc[r0:r + w + 1, c0:c + w + 1]
    i, j = np.unravel_index(int(np.argmax(sub)), sub.shape)
    return r0 + i, c0 + j


def basin(key, log=print):
    """-> dict with outline (lon/lat rings), dry part, streams, profile and stats. Cached as JSON."""
    import hashlib
    spec = BASINS[key]
    labels = dict(rivers=spec.get("rivers", []), countries=spec.get("countries", []))
    route_spec = {k: v for k, v in spec.items() if k not in ("rivers", "countries")}
    stamp = hashlib.md5(json.dumps([route_spec, VERSION], sort_keys=True).encode()).hexdigest()[:12]
    CACHE.mkdir(parents=True, exist_ok=True)
    cf = CACHE / f"{key}.json"
    if cf.exists():
        out = json.loads(cf.read_text())
        if out.get("stamp") == stamp:
            out["labels"] = labels           # labels are display only: never stale
            return out
    e, ext, _ = relief.dem(spec["bbox"], target_px=2200, max_tiles=400)
    e = e.astype(np.float64)
    xmin, xmax, ymin, ymax = ext
    hh, ww = e.shape
    fdir, acc, burn, tf = _route(e, ext, spec["burn"], spec.get("burn_depth", 40.0),
                                 [l for _, l in spec.get("burn_lines", [])])
    tr = _downstream(fdir)
    if spec.get("main"):     # outlet: the cell on the main river's own line that drains the most
        import geopandas as gpd
        from rasterio.features import rasterize
        rv = gpd.read_file(f"zip://{NE_RIVERS}")
        rv = rv[rv.name == spec["main"]].to_crs(3857)
        on = rasterize(((g_, 1) for g_ in rv.geometry), out_shape=(hh, ww), transform=tf,
                       all_touched=True).astype(bool)
        from scipy.ndimage import binary_dilation
        on = binary_dilation(on, iterations=2)
        k_ = int(np.argmax(np.where(on, acc, -1)))
        # the generalised line strays from the channel near its end: carry on down the flow path to
        # the sea (or the grid edge) so the whole estuary's catchment is counted
        land = rasterize(((g_, 1) for g_ in gpd.read_file(LAND).to_crs(3857).geometry),
                         out_shape=(hh, ww), transform=tf).astype(bool).ravel()
        steps = 0
        while tr[k_] >= 0 and land[tr[k_]]:
            k_ = int(tr[k_])
            steps += 1
        log(f"  {key}: outlet followed {steps} cells down to the coast")
        r0, c0 = divmod(k_, ww)
    else:
        r0, c0 = _snap(acc, burn, tf, *spec["outlet"], w=spec.get("snap", 12))
    catch = _upstream(tr, r0 * ww + c0).reshape(hh, ww)
    sea = None
    if spec.get("estuary"):
        import geopandas as gpd
        from rasterio.features import rasterize
        land2 = rasterize(((g_, 1) for g_ in gpd.read_file(LAND).to_crs(3857).geometry),
                          out_shape=(hh, ww), transform=tf).astype(bool)
        from shapely.geometry import Polygon
        ring = np.asarray(spec["estuary"]["poly"], float)
        ex, ey = relief.merc(ring[:, 0], ring[:, 1])
        inpoly = rasterize([(Polygon(np.column_stack([ex, ey])), 1)], out_shape=(hh, ww),
                           transform=tf).astype(bool)
        # tidal water: at or below sea level in the elevation data, inside the estuary outline
        tidal = inpoly & (e <= 0.5)
        extra = _upstream(tr, np.flatnonzero(tidal.ravel())).reshape(hh, ww) & (land2 | tidal)
        before = int(catch.sum())
        catch = catch | extra
        sea = tidal | ~land2
        log(f"  {key}: estuary adds {int(catch.sum()) - before} cells")
    # land wholly enclosed by the catchment drains into it (an enclosed gap is a pit in the elevation)
    from scipy.ndimage import binary_fill_holes
    catch = binary_fill_holes(catch)
    # true cell areas and step lengths (the grid is Web Mercator)
    rows = np.arange(hh)
    _, lat_r = relief.inv_merc(np.zeros(hh), ymax - (rows + 0.5) * (ymax - ymin) / hh)
    k = np.cos(np.radians(lat_r))
    cw, chh = (xmax - xmin) / ww, (ymax - ymin) / hh
    cell_km2 = (cw * chh * k ** 2 / 1e6)[:, None] * np.ones((1, ww))
    area = float((((catch & ~sea) if sea is not None else catch) * cell_km2).sum())
    dry_area, dry = 0.0, np.zeros_like(catch)
    if spec.get("dry"):
        rd, cd = _snap(acc, catch, tf, *spec["dry"][1], w=25)
        dry = _upstream(tr, rd * ww + cd).reshape(hh, ww)
        dry_area = float((dry * cell_km2).sum())
    # distance to the outlet along the flow path, downstream cells first (they drain more)
    idx = np.flatnonzero(catch.ravel())
    idx = idx[np.argsort(-acc.ravel()[idx], kind="stable")]
    R, C = np.divmod(np.arange(hh * ww), ww)
    dist = np.zeros(hh * ww)
    for n in idx:
        t = tr[n]
        if n == r0 * ww + c0 or t < 0:
            continue
        diag = R[n] != R[t] and C[n] != C[t]
        step = (np.hypot(cw, chh) if diag else (cw if R[n] == R[t] else chh)) * k[R[n]] / 1000.0
        dist[n] = dist[t] + step
    act = catch & ~dry
    longest = int(np.argmax(np.where(act.ravel(), dist, -1)))
    longest_km = float(dist[longest])
    src = longest
    if spec.get("source_near"):     # the named source: farthest cell within ~6 km of it
        sx, sy = relief.merc(*spec["source_near"])
        sc, sr = ~tf * (float(sx), float(sy))
        near = np.zeros_like(catch)
        rr_ = int(6000 / (chh * k[int(sr)]))
        near[max(0, int(sr) - rr_):int(sr) + rr_ + 1, max(0, int(sc) - rr_):int(sc) + rr_ + 1] = True
        if (act & near).any():
            src = int(np.argmax(np.where((act & near).ravel(), dist, -1)))
        else:
            log(f"  {key}: no catchment cell within 6 km of the named source; using the farthest source")
    path = [src]
    while path[-1] != r0 * ww + c0 and tr[path[-1]] >= 0 and len(path) < hh * ww:
        path.append(int(tr[path[-1]]))
    pr, pc = np.divmod(np.array(path), ww)
    px, py = tf * (pc + 0.5, pr + 0.5)
    plon, plat = relief.inv_merc(px, py)
    # river profile: the raw surface along the path, smoothed, then never rising downstream
    from scipy.ndimage import gaussian_filter, uniform_filter1d
    es = gaussian_filter(e, 1.0)
    pe = uniform_filter1d(es[pr, pc], 5, mode="nearest")
    g = _geod()
    seg = g.inv(plon[:-1], plat[:-1], plon[1:], plat[1:])[2] / 1000.0
    pd = np.r_[0, np.cumsum(seg)]
    # onward through the delta along the listed channels
    ow = np.asarray(spec.get("onward", []), float)
    if len(ow):
        dense = []
        for (a0, b0), (a1, b1) in zip(ow[:-1], ow[1:]):
            n = max(2, int(g.inv(a0, b0, a1, b1)[2] / 1500))
            dense += [(a0 + (a1 - a0) * t, b0 + (b1 - b0) * t) for t in np.linspace(0, 1, n, endpoint=False)]
        dense.append(tuple(ow[-1]))
        dl, db = np.array(dense).T
        mx, my = relief.merc(dl, db)
        cc, rr = ~tf * (mx, my)
        rr = np.clip(rr.astype(int), 0, hh - 1)
        cc = np.clip(cc.astype(int), 0, ww - 1)
        oe = uniform_filter1d(es[rr, cc], 7, mode="nearest")
        if spec.get("estuary"):
            oe = np.maximum(oe, 0.0)             # tidal water: sea level, not the channel bed
        od = pd[-1] + np.r_[0, np.cumsum(g.inv(dl[:-1], db[:-1], dl[1:], db[1:])[2] / 1000.0)]
        plon, plat = np.r_[plon, dl], np.r_[plat, db]
        pe, pd = np.r_[pe, oe], np.r_[pd, od]
    pe = np.minimum.accumulate(pe)
    outlet_km = float(pd[len(path) - 1])
    # marks along the profile: nearest path point to each named place
    marks = []
    for nm, lo, la in spec.get("marks", []):
        dd = g.inv(np.full(len(plon), lo), np.full(len(plat), la), plon, plat)[2]
        i = int(np.argmin(dd))
        if dd[i] < 25000:
            marks.append((nm, float(pd[i]), float(pe[i])))
    # outline polygons
    from rasterio.features import shapes
    from shapely.geometry import shape, mapping
    from shapely.ops import unary_union, transform as stf

    def poly(mask):
        gs = [shape(s) for s, v in shapes(mask.astype(np.uint8), mask=mask, transform=tf) if v == 1]
        u = unary_union(gs).buffer(0)
        u = stf(lambda x, y: relief.inv_merc(np.asarray(x), np.asarray(y)), u).simplify(0.01)
        return mapping(u)

    # streams for the overview map: every cell draining more than ~2,500 km², traced downstream
    thresh = float(spec.get("stream_km2", 2500.0))
    up_km2 = acc * cell_km2      # approximate: cells of similar size across the basin
    big = catch & (up_km2 >= thresh)
    if sea is not None:
        big &= ~sea                  # no traced "streams" across open tidal water
    heads = np.flatnonzero(big.ravel())
    lines = []
    used = np.zeros(hh * ww, bool)
    for h in heads[np.argsort(acc.ravel()[heads])]:
        if used[h]:
            continue
        p = [h]
        used[h] = True
        while True:
            t = tr[p[-1]]
            if t < 0 or not catch.ravel()[t] or (sea is not None and sea.ravel()[t]):
                break
            p.append(int(t))
            if used[t]:
                break
            used[t] = True
        if len(p) < 3:
            continue
        rr, cc = np.divmod(np.array(p), ww)
        x, y = tf * (cc + 0.5, rr + 0.5)
        lo, la = relief.inv_merc(x, y)
        lines.append(dict(lonlat=np.round(np.column_stack([lo, la]), 4).tolist(),
                          km2=float(up_km2.ravel()[p[-1]]), dry=bool(dry.ravel()[p[0]]),
                          a=np.round(up_km2.ravel()[p], 1).tolist()))
    out = dict(
        name=spec["name"], area_km2=area, dry_area_km2=dry_area, dry_name=(spec.get("dry") or [None])[0],
        outlet_name=spec["outlet_name"], end_name=spec.get("end_name"), outlet_km=outlet_km,
        length_km=float(pd[-1]), source=[float(plon[0]), float(plat[0])], source_m=float(pe[0]),
        end_m=float(pe[-1]), longest_km=longest_km,
        longest_source=[float(v) for v in relief.inv_merc(*(tf * (longest % ww + 0.5, longest // ww + 0.5)))],
        outline=poly(catch), dry_outline=poly(dry) if dry.any() else None,
        profile=dict(km=np.round(pd, 2).tolist(), m=np.round(pe, 1).tolist(),
                     lonlat=np.round(np.column_stack([plon, plat]), 4).tolist()),
        marks=marks, streams=lines,
        labels=labels, stamp=stamp,
    )
    cf.write_text(json.dumps(out))
    log(f"  {key}: catchment {area:,.0f} km2 ({dry_area:,.0f} km2 {out['dry_name']}), "
        f"main stem {pd[-1]:,.0f} km")
    return out
