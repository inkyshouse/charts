"""Other Planetary Computer imagery for the Delta Series: Sentinel-2 (optical, 10 m), Sentinel-1 radar
(RTC backscatter, sees through cloud) and JRC Global Surface Water (how often water, 1984-2021).

Each returns arrays on a sheet's own grid (crs, ext, shape), like landsat.mosaic.
"""
from __future__ import annotations

import json
import warnings

import numpy as np

from .landsat import CACHE, STAC, _warp

TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/{}"
_tokens = {}


def token(collection):
    """SAS token for a collection's blobs, renewed every 20 minutes (they expire within the hour)."""
    import time
    import requests
    tok, t0 = _tokens.get(collection, (None, 0))
    if tok is None or time.time() - t0 > 1200:
        r = requests.get(TOKEN.format(collection), timeout=60)
        r.raise_for_status()
        tok = r.json()["token"]
        _tokens[collection] = (tok, time.time())
    return tok


def search(collection, bbox, dates, months=None, query=None, sortkey=None, limit=400):
    import requests
    tag = json.dumps([collection, [round(v, 2) for v in bbox], dates, months, query], sort_keys=True)
    import hashlib
    cache = CACHE / f"stac_{hashlib.md5(tag.encode()).hexdigest()[:16]}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    items, body = [], {"collections": [collection], "bbox": list(bbox), "limit": 100, "datetime": dates}
    if query:
        body["query"] = query
    url = STAC
    while url and len(items) < limit:
        r = requests.post(url, json=body, timeout=120)
        r.raise_for_status()
        js = r.json()
        items += [f for f in js["features"]
                  if months is None or int(f["properties"]["datetime"][5:7]) in months]
        nxt = [lk for lk in js.get("links", []) if lk.get("rel") == "next"]
        url, body = (nxt[0]["href"], nxt[0].get("body", body)) if nxt else (None, None)
    if sortkey:
        items.sort(key=sortkey)
    slim = [{"id": f["id"], "date": f["properties"]["datetime"][:10], "bbox": f["bbox"],
             "cloud": f["properties"].get("eo:cloud_cover", 0),
             "assets": {k: v["href"] for k, v in f["assets"].items() if v["href"].lower().endswith((".tif", ".tiff"))
                        or ".tif?" in v["href"]}} for f in items]
    CACHE.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(slim))
    return slim


def _composite(items, collection, crs, ext, shape, bands, mask_band, bad_fn, scale_fn, keep=5, workers=4,
               log=print):
    """Median of the first `keep` good observations per pixel (items in preference order)."""
    from concurrent.futures import ThreadPoolExecutor
    from rasterio.enums import Resampling
    from rasterio.transform import from_bounds
    xmin, xmax, ymin, ymax = ext
    h, w = shape
    tf = from_bounds(xmin, ymin, xmax, ymax, w, h)
    dst = crs.to_wkt()
    obs = np.full((keep, h, w, len(bands)), np.nan, np.float16)
    n = np.zeros((h, w), np.uint8)

    def one(it):
        try:
            if mask_band:
                tok = token(collection)
                m = _warp(it["assets"][mask_band], tok, dst, tf, shape, Resampling.nearest)
                bad = bad_fn(m)
                if bad.all():
                    return it, None, None
            else:
                bad, tok = None, token(collection)
            arr = [_warp(it["assets"][b], tok, dst, tf, shape, Resampling.average) for b in bands]
            return it, bad, arr
        except Exception as e:                       # a missing or unreadable file: skip that scene
            log(f"    skip {it['id']}: {e}")
            return it, None, None

    with ThreadPoolExecutor(workers) as ex:
        for it, bad, arr in ex.map(one, items):
            if arr is None:
                continue
            ok = (arr[0] > 0) & (n < keep)
            if bad is not None:
                ok &= ~bad
            if not ok.any():
                continue
            r, c = np.nonzero(ok)
            slot = n[r, c]
            for k, b in enumerate(arr):
                obs[slot, r, c, k] = scale_fn(b[r, c].astype(np.float32)).astype(np.float16)
            n[r, c] += 1
            if (n >= keep).all():
                break
    med = np.empty((h, w, len(bands)), np.float32)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for r0 in range(0, h, 512):
            med[r0:r0 + 512] = np.nanmedian(obs[:, r0:r0 + 512].astype(np.float32), axis=0)
    return med, n


def pick(items, bbox, per_cell=4, cell=0.25):
    from .landsat import pick as lpick
    return lpick(items, bbox, per_cell, cell)


# ---- Sentinel-2 L2A: B04 B03 B02 (natural) + B08 (NIR) + B11 (SWIR); SCL scene classification mask
S2_BAD = np.array([0, 1, 3, 8, 9, 10], np.uint8)     # nodata, saturated, cloud shadow, cloud med/high, cirrus


def sentinel2(bbox, crs, ext, shape, months, years=(2022, 2025), max_cloud=20, log=print):
    # processing baseline 04.00+ (all 2022+ data) stores reflectance with a +1000 offset
    items = search("sentinel-2-l2a", bbox, f"{years[0]}-01-01/{years[1]}-12-31", months,
                   {"eo:cloud_cover": {"lt": max_cloud}}, sortkey=lambda f: f["properties"]["eo:cloud_cover"])
    use = pick(items, bbox)
    log(f"  Sentinel-2: {len(items)} scenes found, {len(use)} used")
    return _composite(use, "sentinel-2-l2a", crs, ext, shape, ("B04", "B03", "B02", "B08", "B11"), "SCL",
                      lambda m: np.isin(m, S2_BAD), lambda v: (v - 1000) / 10000, log=log) + (use,)


def sentinel1(bbox, crs, ext, shape, months, years=(2023, 2025), log=print):
    """Median VV and VH backscatter (linear gamma-nought) over the season."""
    items = search("sentinel-1-rtc", bbox, f"{years[0]}-01-01/{years[1]}-12-31", months,
                   sortkey=lambda f: f["properties"]["datetime"])[::-1]
    items = [i for i in items if "vv" in i["assets"] and "vh" in i["assets"]]
    use = pick(items, bbox, per_cell=7)
    log(f"  Sentinel-1: {len(items)} scenes found, {len(use)} used")
    return _composite(use, "sentinel-1-rtc", crs, ext, shape, ("vv", "vh"), None, None, lambda v: v, keep=7,
                      log=log) + (use,)


def jrc_occurrence(bbox, crs, ext, shape, log=print):
    """Percent of valid observations 1984-2021 in which each pixel was water (0-100; NaN = never)."""
    from rasterio.enums import Resampling
    from rasterio.transform import from_bounds
    items = search("jrc-gsw", bbox, "2020-01-01/2022-12-31")
    xmin, xmax, ymin, ymax = ext
    tf = from_bounds(xmin, ymin, xmax, ymax, shape[1], shape[0])
    tok = token("jrc-gsw")
    out = np.zeros(shape, np.float32)
    for it in items:
        a = _warp(it["assets"]["occurrence"], tok, crs.to_wkt(), tf, shape, Resampling.average).astype(np.float32)
        a[a > 100] = 0
        out = np.maximum(out, a)
    log(f"  JRC Global Surface Water: {len(items)} tile(s)")
    return out


def sentinel2_greenest(bbox, crs, ext, shape, months=(4, 5, 6, 7, 8, 9), years=(2023, 2025), max_cloud=25,
                       per_cell=10, workers=4, log=print):
    """Peak-of-season NDVI: for every pixel, the highest clear-sky NDVI seen across the growing season.

    A median of summer scenes mixes fields harvested on different dates, which shows up as tile
    seams; the greenest observation is the same idea as "how much leaf can this ground carry" and
    is seam-free. Returns (ndvi, n_clear, items)."""
    from concurrent.futures import ThreadPoolExecutor
    from rasterio.enums import Resampling
    from rasterio.transform import from_bounds
    items = search("sentinel-2-l2a", bbox, f"{years[0]}-01-01/{years[1]}-12-31", months,
                   {"eo:cloud_cover": {"lt": max_cloud}}, sortkey=lambda f: f["properties"]["eo:cloud_cover"])
    use = pick(items, bbox, per_cell=per_cell)
    log(f"  Sentinel-2 greenest pixel: {len(items)} scenes found, {len(use)} used")
    xmin, xmax, ymin, ymax = ext
    h, w = shape
    tf = from_bounds(xmin, ymin, xmax, ymax, w, h)
    dst = crs.to_wkt()
    best = np.full((h, w), -1.0, np.float32)
    n = np.zeros((h, w), np.uint16)

    def one(it):
        try:
            tok = token("sentinel-2-l2a")
            m = _warp(it["assets"]["SCL"], tok, dst, tf, shape, Resampling.nearest)
            bad = np.isin(m, S2_BAD) | (m == 0)
            if bad.all():
                return None
            r = _warp(it["assets"]["B04"], tok, dst, tf, shape, Resampling.average).astype(np.float32)
            nir = _warp(it["assets"]["B08"], tok, dst, tf, shape, Resampling.average).astype(np.float32)
            ok = ~bad & (r > 0) & (nir > 0)
            r, nir = (r - 1000) / 10000, (nir - 1000) / 10000
            nd = np.where(ok, (nir - r) / np.maximum(nir + r, 1e-4), np.nan)
            return nd
        except Exception as e:
            log(f"    skip {it['id']}: {e}")
            return None

    with ThreadPoolExecutor(workers) as ex:
        for nd in ex.map(one, use):
            if nd is None:
                continue
            ok = np.isfinite(nd)
            n += ok
            np.fmax(best, np.where(ok, nd, -1.0), out=best)
    best[n == 0] = np.nan
    return best, n, use
