"""River basins traced from elevation: catchment outline, main-stem profile, area and length.

The elevation tiles are routed with D8 flow directions (pysheds). Across flat country such as the
Kalahari a plain DEM routes rivers into the wrong valleys, so the main rivers of Natural Earth are
burned 40 m into the surface first. The catchment is everything that drains to the outlet; the
main stem is the longest flow path to it. Results are cached under data/basin/ (not committed).
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import numpy as np

from . import relief

CACHE = Path(__file__).resolve().parent.parent / "data" / "basin"
NE_RIVERS = Path(__file__).resolve().parent.parent / "data" / "naturalearth" / "ne_10m_rivers_lake_centerlines.zip"
D8 = {64: (-1, 0), 128: (-1, 1), 1: (0, 1), 2: (1, 1), 4: (1, 0), 8: (1, -1), 16: (0, -1), 32: (-1, -1)}

BASINS = {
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


def _route(e, ext, burn_names):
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
    burn = rasterize(((g, 1) for g in rv.geometry), out_shape=(hh, ww), transform=tf,
                     all_touched=True).astype(bool)
    e2 = np.where(burn, e - 40.0, e).astype(np.float64)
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
    seen[start] = True
    stack = [start]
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
    sub = np.where(mask[r - w:r + w + 1, c - w:c + w + 1], acc[r - w:r + w + 1, c - w:c + w + 1], 0)
    if sub.max() <= 0:
        sub = acc[r - w:r + w + 1, c - w:c + w + 1]
    i, j = np.unravel_index(int(np.argmax(sub)), sub.shape)
    return r - w + i, c - w + j


def basin(key, log=print):
    """-> dict with outline (lon/lat rings), dry part, streams, profile and stats. Cached as JSON."""
    spec = BASINS[key]
    CACHE.mkdir(parents=True, exist_ok=True)
    cf = CACHE / f"{key}.json"
    if cf.exists():
        return json.loads(cf.read_text())
    e, ext, _ = relief.dem(spec["bbox"], target_px=2200, max_tiles=400)
    e = e.astype(np.float64)
    xmin, xmax, ymin, ymax = ext
    hh, ww = e.shape
    fdir, acc, burn, tf = _route(e, ext, spec["burn"])
    tr = _downstream(fdir)
    r0, c0 = _snap(acc, burn, tf, *spec["outlet"])
    catch = _upstream(tr, r0 * ww + c0).reshape(hh, ww)
    # true cell areas and step lengths (the grid is Web Mercator)
    rows = np.arange(hh)
    _, lat_r = relief.inv_merc(np.zeros(hh), ymax - (rows + 0.5) * (ymax - ymin) / hh)
    k = np.cos(np.radians(lat_r))
    cw, chh = (xmax - xmin) / ww, (ymax - ymin) / hh
    cell_km2 = (cw * chh * k ** 2 / 1e6)[:, None] * np.ones((1, ww))
    area = float((catch * cell_km2).sum())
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
    src = int(np.argmax(np.where(act.ravel(), dist, -1)))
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
    thresh = 2500.0
    up_km2 = acc * cell_km2      # approximate: cells of similar size across the basin
    big = catch & (up_km2 >= thresh)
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
            if t < 0 or not catch.ravel()[t]:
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
                          km2=float(up_km2.ravel()[p[-1]]), dry=bool(dry.ravel()[p[0]])))
    out = dict(
        name=spec["name"], area_km2=area, dry_area_km2=dry_area, dry_name=(spec.get("dry") or [None])[0],
        outlet_name=spec["outlet_name"], end_name=spec.get("end_name"), outlet_km=outlet_km,
        length_km=float(pd[-1]), source=[float(plon[0]), float(plat[0])], source_m=float(pe[0]),
        end_m=float(pe[-1]),
        outline=poly(catch), dry_outline=poly(dry) if dry.any() else None,
        profile=dict(km=np.round(pd, 2).tolist(), m=np.round(pe, 1).tolist(),
                     lonlat=np.round(np.column_stack([plon, plat]), 4).tolist()),
        marks=marks, streams=lines,
        labels=dict(rivers=spec.get("rivers", []), countries=spec.get("countries", [])),
    )
    cf.write_text(json.dumps(out))
    log(f"  {key}: catchment {area:,.0f} km2 ({dry_area:,.0f} km2 {out['dry_name']}), "
        f"main stem {pd[-1]:,.0f} km")
    return out
