"""Rivers and streams traced from the elevation grid (D8 flow routing with pysheds).

Small coastal rivers are missing from Natural Earth, so the drainage network is derived
from the sheet's own DEM: depressions are filled, flats resolved, flow directions and
accumulation computed, and every cell draining more than `min_km2` becomes a stream.
Line width follows Strahler order.
"""
from __future__ import annotations

import numpy as np


def _chaikin(xy, n=2):
    for _ in range(n):
        if len(xy) < 3:
            return xy
        q = 0.75 * xy[:-1] + 0.25 * xy[1:]
        r = 0.25 * xy[:-1] + 0.75 * xy[1:]
        xy = np.vstack([xy[:1], np.column_stack([q, r]).reshape(-1, 2), xy[-1:]])
    return xy


def streams(elev, ext, water, min_km2=4.0, max_px=1800):
    """-> list of (xy array in map units, strahler order) for streams on land."""
    import rasterio
    from rasterio.transform import from_bounds
    import tempfile
    if not hasattr(np, "in1d"):          # pysheds 0.5 still calls np.in1d, removed in NumPy 2.4
        np.in1d = lambda a, b, **k: np.isin(a, b, **k).ravel()
    from pysheds.grid import Grid
    h, w = elev.shape
    f = max(1, int(np.ceil(max(h, w) / max_px)))
    e = elev[::f, ::f].astype(np.float64)
    wat = water[::f, ::f]
    hh, ww = e.shape
    xmin, xmax, ymin, ymax = ext
    tf = from_bounds(xmin, ymin, xmax, ymax, ww, hh)
    cell = (xmax - xmin) / ww
    # water cells: keep lakes flat at their level; sea drops away so rivers end at the shore
    e = np.where(wat & (e <= 0), -50.0, e)
    with tempfile.NamedTemporaryFile(suffix=".tif") as tmp:
        with rasterio.open(tmp.name, "w", driver="GTiff", width=ww, height=hh, count=1, dtype="float64",
                           transform=tf, crs="EPSG:3857") as dst:
            dst.write(e, 1)
        grid = Grid.from_raster(tmp.name)
        dem = grid.read_raster(tmp.name)
    dem = grid.fill_depressions(grid.fill_pits(dem))
    dem = grid.resolve_flats(dem)
    fdir = grid.flowdir(dem)
    acc = grid.accumulation(fdir)
    mask = acc >= min_km2 * 1e6 / (cell * cell)         # a pysheds Raster
    order = np.asarray(grid.stream_order(fdir, mask))
    net = grid.extract_river_network(fdir, mask)
    out = []
    inv = ~tf
    for feat in net["features"]:
        xy = np.asarray(feat["geometry"]["coordinates"], float)
        if len(xy) < 2:
            continue
        c, r = inv * (xy[:, 0], xy[:, 1])
        r = np.clip(np.round(r).astype(int), 0, hh - 1)
        c = np.clip(np.round(c).astype(int), 0, ww - 1)
        dry = ~wat[r, c]
        o = int(order[r[len(r) // 2], c[len(c) // 2]])
        # split where the line enters lakes or the sea
        start = None
        for i, d in enumerate(np.r_[dry, False]):
            if d and start is None:
                start = i
            elif not d and start is not None:
                seg = xy[max(start - 1, 0):min(i + 1, len(xy))]
                if len(seg) >= 2:
                    out.append((_chaikin(seg), max(o, 1)))
                start = None
    return out
