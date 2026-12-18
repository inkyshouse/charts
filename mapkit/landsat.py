"""Landsat false-colour (colour-infrared) mosaics from Landsat Collection 2 Level-2.

Scenes come from Microsoft Planetary Computer (free, anonymous: a short-lived SAS token
signs the blob URLs). Bands 5-4-3 (NIR, red, green) of Landsat 8/9 are shown as red,
green and blue, the classic colour-infrared look: healthy vegetation red, water black or
deep blue (sediment-laden water lighter blue), bare ground and towns cyan-grey to tan.

The mosaic is built on the sheet's own grid: scenes are warped (GDAL picks a suitable
overview for the target resolution), clouds, shadows and fill are masked from QA_PIXEL,
and each pixel takes the per-band median of the clear observations.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "landsat"
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/landsateuwest/landsat-c2"
ATTRIBUTION = ("Imagery: Landsat 8–9 Collection 2 Level-2 surface reflectance, courtesy of the U.S. "
               "Geological Survey, via Microsoft Planetary Computer")
BANDS = ("nir08", "red", "green")          # shown as R, G, B
SCALE, OFFSET = 0.0000275, -0.2            # Collection 2 L2 surface reflectance
ST_SCALE, ST_OFFSET = 0.00341802, 149.0     # Collection 2 L2 surface temperature (lwir11), kelvin


def surface_temp_c(refl_scaled):
    """mosaic() scales every band as reflectance; undo that for lwir11 and return degrees Celsius."""
    dn = (np.asarray(refl_scaled, np.float32) - OFFSET) / SCALE
    return dn * ST_SCALE + ST_OFFSET - 273.15


def surface_temp_anomaly_c(anom_scaled):
    """mosaic(anomaly=True) output for lwir11, as degrees Celsius above or below the scene median."""
    return np.asarray(anom_scaled, np.float32) / SCALE * ST_SCALE


def search(bbox, months, years=(2019, 2025), max_cloud=15, limit=200):
    """Landsat 8/9 L2 items over a lon/lat bbox in the given months, least cloudy first."""
    import requests
    cache = CACHE / f"search3_{'_'.join(f'{v:.2f}' for v in bbox)}_{'-'.join(map(str, months))}_{max_cloud}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    items, body = [], {
        "collections": ["landsat-c2-l2"], "bbox": list(bbox), "limit": 100,
        "datetime": f"{years[0]}-01-01T00:00:00Z/{years[1]}-12-31T23:59:59Z",
        "query": {"eo:cloud_cover": {"lt": max_cloud}, "platform": {"in": ["landsat-8", "landsat-9"]}},
    }
    url = STAC
    while url and len(items) < limit:
        r = requests.post(url, json=body, timeout=120)
        r.raise_for_status()
        js = r.json()
        items += [f for f in js["features"] if int(f["properties"]["datetime"][5:7]) in months]
        nxt = [lk for lk in js.get("links", []) if lk.get("rel") == "next"]
        url, body = (nxt[0]["href"], nxt[0].get("body", body)) if nxt else (None, None)
    items.sort(key=lambda f: f["properties"]["eo:cloud_cover"])
    slim = [{"id": f["id"], "date": f["properties"]["datetime"][:10], "cloud": f["properties"]["eo:cloud_cover"],
             "path_row": f"{f['properties'].get('landsat:wrs_path')}/{f['properties'].get('landsat:wrs_row')}",
             "bbox": f["bbox"], "assets": {k: f["assets"][k]["href"] for k in ("nir08", "red", "green", "blue", "swir16", "swir22", "lwir11", "qa_pixel") if k in f["assets"]}}
            for f in items]
    CACHE.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(slim))
    return slim


def _token():
    import requests
    return requests.get(TOKEN, timeout=60).json()["token"]


def pick(items, bbox, per_cell=5, cell=0.25):
    """Choose scenes so every part of the bbox is seen `per_cell` times by the clearest scenes."""
    lon0, lat0, lon1, lat1 = bbox
    gx = np.arange(lon0, lon1, cell) + cell / 2
    gy = np.arange(lat0, lat1, cell) + cell / 2
    need = {(x, y): per_cell for x in gx for y in gy}
    out = []
    for it in items:                                  # least cloudy first
        b = it["bbox"]
        hit = [k for k in need if need[k] > 0 and b[0] <= k[0] <= b[2] and b[1] <= k[1] <= b[3]]
        if hit:
            out.append(it)
            for k in hit:
                need[k] -= 1
        if not any(v > 0 for v in need.values()):
            break
    return out


def _warp(href, token, dst_crs, transform, shape, resampling):
    import rasterio
    from rasterio.vrt import WarpedVRT
    env = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="2",
               CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff", VSI_CACHE="TRUE")
    with rasterio.Env(**env), rasterio.open(f"{href}?{token}") as src, \
            WarpedVRT(src, crs=dst_crs, transform=transform, width=shape[1], height=shape[0],
                      resampling=resampling, nodata=0) as v:
        return v.read(1)


def mosaic(items, crs, ext, shape, keep=5, workers=4, bands=BANDS, log=print, anomaly=False):
    """Median colour-infrared reflectance (h, w, 3) on the sheet grid and the clear-observation count.

    Scenes are taken least-cloudy first; each pixel keeps its first `keep` clear observations
    (bounded memory), and the result is their per-band median, which hides scene seams.
    With anomaly=True each scene is first offset by its own clear-sky median, so the result shows
    how a pixel compares with its surroundings on the same day (used for surface temperature,
    where day-to-day weather would otherwise leave seams between scenes)."""
    from concurrent.futures import ThreadPoolExecutor
    from rasterio.enums import Resampling
    from rasterio.transform import from_bounds
    xmin, xmax, ymin, ymax = ext
    h, w = shape
    tf = from_bounds(xmin, ymin, xmax, ymax, w, h)
    dst = crs.to_wkt()
    token = _token()
    obs = np.full((keep, h, w, len(bands)), np.nan, np.float16)
    n = np.zeros((h, w), np.uint8)

    def one(it):
        qa = _warp(it["assets"]["qa_pixel"], token, dst, tf, shape, Resampling.nearest)
        # QA_PIXEL bits: 0 fill, 1 dilated cloud, 2 cirrus, 3 cloud, 4 cloud shadow
        bad = (qa == 0) | ((qa & 0b11111) != 0)
        del qa
        if bad.all():
            return it, None, None
        arr = [_warp(it["assets"][b], token, dst, tf, shape, Resampling.average) for b in bands]
        return it, bad, arr

    with ThreadPoolExecutor(workers) as ex:
        for it, bad, arr in ex.map(one, items):
            if bad is None:
                continue
            ok = ~bad & (arr[0] > 0) & (n < keep)
            log(f"    {it['id']}  {it['date']}  cloud {it['cloud']:.1f}%  used {100 * ok.mean():.0f}% of frame")
            r, c = np.nonzero(ok)
            slot = n[r, c]
            for k, b in enumerate(arr):
                v = b.astype(np.float32) * SCALE + OFFSET
                if anomaly:
                    v -= np.median(v[~bad & (b > 0)])
                obs[slot, r, c, k] = v[r, c].astype(np.float16)
            n[r, c] += 1
            if (n >= keep).all():
                break
    import warnings
    med = np.empty((h, w, len(bands)), np.float32)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for r0 in range(0, h, 512):
            med[r0:r0 + 512] = np.nanmedian(obs[:, r0:r0 + 512].astype(np.float32), axis=0)
    return med, n


def cir_rgb(refl, lo=(0.03, 0.02, 0.03), hi=(0.55, 0.38, 0.32), gamma=0.8, knee=0.65):
    """Reflectance (NIR, red, green) -> display RGB 0..1: a fixed stretch shared by every sheet, with a
    soft shoulder so bright desert and ice keep their texture instead of clipping to white."""
    lo, hi = np.asarray(lo, np.float32), np.asarray(hi, np.float32)
    x = np.clip((refl - lo) / (hi - lo), 0, None)
    x = np.where(x > knee, knee + (1 - knee) * (1 - np.exp(-(x - knee) / (1 - knee))), x)
    return np.nan_to_num(np.clip(x, 0, 1) ** gamma).astype(np.float32)


# typical surface reflectances (NIR, red, green), for the legend's "how to read" swatches
KEY = [("Crops, forest, marsh", (0.40, 0.05, 0.08)), ("Sparse or dry vegetation", (0.28, 0.14, 0.12)),
       ("Towns, roads", (0.20, 0.16, 0.14)), ("Desert, bare sand", (0.42, 0.34, 0.25)),
       ("Silty water", (0.06, 0.09, 0.10)), ("Clear, deep water", (0.01, 0.02, 0.04)),
       ("Snow, ice", (0.65, 0.75, 0.75))]


def calm_water(rgb, water, sigma_px):
    """Open water away from the shore is blended toward a heavily smoothed copy of itself: scene seams
    and odd haze over the sea (water changes between dates) fade into gradients, while plumes and
    channels near land keep full detail."""
    from scipy.ndimage import distance_transform_edt, gaussian_filter
    d = distance_transform_edt(water)
    wgt = np.clip((d - 0.5 * sigma_px) / (1.5 * sigma_px), 0, 1)[..., None] * 0.85
    sm = np.stack([gaussian_filter(rgb[..., k], sigma_px) for k in range(rgb.shape[-1])], -1)
    return (rgb * (1 - wgt) + sm * wgt).astype(np.float32)


def swir_rgb(refl, hi=(0.40, 0.40, 0.20), gamma=0.85):
    """Reflectance (SWIR 1.6 um, NIR, red) -> display RGB: Landsat bands 6-5-4. Wet vegetation green,
    open water black-blue, dry sand pink."""
    x = np.clip(refl / np.asarray(hi, np.float32), 0, 1)
    return np.nan_to_num(x ** gamma).astype(np.float32)


# typical reflectances (SWIR1, NIR, red) for the 6-5-4 key
KEY_SWIR = [("Papyrus and reed swamp", (0.11, 0.36, 0.04)), ("Flooded grassland", (0.19, 0.28, 0.07)),
            ("Open water, channels", (0.02, 0.03, 0.03)), ("Mopane woodland", (0.27, 0.27, 0.09)),
            ("Dry Kalahari sand", (0.42, 0.36, 0.17)), ("Burnt ground", (0.13, 0.11, 0.06)),
            ("Salt pan, bare soil", (0.48, 0.44, 0.30))]
