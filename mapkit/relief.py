"""Elevation + bathymetry from the AWS Terrain Tiles (Terrarium encoding).

Tiles are Web Mercator PNGs whose RGB encodes metres: (R*256 + G + B/256) - 32768.
They blend SRTM, GMTED2010, ETOPO1 and national DEMs, so they carry both land
heights and sea depths. Tiles are cached under data/tiles/ (not committed).
"""
from __future__ import annotations

import io
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

R = 6378137.0
URL = "https://elevation-tiles-prod.s3.amazonaws.com/terrarium/{z}/{x}/{y}.png"
CACHE = Path(__file__).resolve().parent.parent / "data" / "tiles"
ATTRIBUTION = ("Elevation: Terrain Tiles (Mapzen, AWS Open Data) from SRTM, GMTED2010, "
               "ETOPO1 and national DEMs")


def merc(lon, lat):
    """lon/lat degrees -> Web Mercator metres."""
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    return R * np.radians(lon), R * np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))


def inv_merc(x, y):
    return np.degrees(np.asarray(x) / R), np.degrees(2 * np.arctan(np.exp(np.asarray(y) / R)) - np.pi / 2)


def _tile_xy(lon, lat, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def _fetch(z, x, y):
    import requests
    f = CACHE / str(z) / str(x) / f"{y}.png"
    if not f.exists():
        r = requests.get(URL.format(z=z, x=x, y=y), timeout=60)
        r.raise_for_status()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(r.content)
    a = np.asarray(Image.open(io.BytesIO(f.read_bytes())).convert("RGB"), dtype=np.float32)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768


MAX_ZOOM = 10   # zoom 11+ has no bathymetry (sea reads 0 m), seam artefacts and beaded coasts


def pick_zoom(bbox, target_px=2600, max_tiles=260, max_zoom=MAX_ZOOM):
    lon0, lat0, lon1, lat1 = bbox
    for z in range(4, max_zoom + 1):
        x0, y0 = _tile_xy(lon0, lat1, z)
        x1, y1 = _tile_xy(lon1, lat0, z)
        width = (x1 - x0) * 256
        if width >= target_px:
            if width / 2 >= 0.75 * target_px:      # one level down is close enough: half the pixels x4
                return z - 1
            n = (int(x1) - int(x0) + 1) * (int(y1) - int(y0) + 1)
            return z if n <= max_tiles else z - 1
    return max_zoom


def dem(bbox, z=None, target_px=2600, max_tiles=260, max_zoom=MAX_ZOOM):
    """Return (elevation array, (xmin, xmax, ymin, ymax) in Web Mercator metres, zoom).

    Row 0 is the north edge, as for imshow(origin="upper").
    """
    lon0, lat0, lon1, lat1 = bbox
    z = z or pick_zoom(bbox, target_px, max_tiles, max_zoom)
    fx0, fy0 = _tile_xy(lon0, lat1, z)
    fx1, fy1 = _tile_xy(lon1, lat0, z)
    tx0, ty0, tx1, ty1 = int(fx0), int(fy0), int(fx1), int(fy1)
    jobs = [(z, x, y) for y in range(ty0, ty1 + 1) for x in range(tx0, tx1 + 1)]
    with ThreadPoolExecutor(8) as ex:
        tiles = list(ex.map(lambda j: _fetch(*j), jobs))
    cols = tx1 - tx0 + 1
    rows = [np.hstack(tiles[r * cols:(r + 1) * cols]) for r in range(ty1 - ty0 + 1)]
    a = np.vstack(rows)
    # crop to the bbox
    px0, px1 = int((fx0 - tx0) * 256), int(math.ceil((fx1 - tx0) * 256))
    py0, py1 = int((fy0 - ty0) * 256), int(math.ceil((fy1 - ty0) * 256))
    a = a[py0:py1, px0:px1]
    world = 2 * math.pi * R
    n = 2 ** z * 256
    xmin = (tx0 * 256 + px0) / n * world - world / 2
    xmax = (tx0 * 256 + px1) / n * world - world / 2
    ymax = world / 2 - (ty0 * 256 + py0) / n * world
    ymin = world / 2 - (ty0 * 256 + py1) / n * world
    return despike(a), (xmin, xmax, ymin, ymax), z


def despike(a, size=5, tol=300.0):
    """Replace isolated bad pixels (tile seams, spikes) with the local median."""
    from scipy.ndimage import median_filter
    med = median_filter(a, size=size)
    bad = np.abs(a - med) > tol
    a = a.copy()
    a[bad] = med[bad]
    return a


def hillshade(elev, extent, azimuth=315, altitude=45, z_factor=1.0):
    """Lambertian hillshade on a Web Mercator grid (true ground spacing per row)."""
    xmin, xmax, ymin, ymax = extent
    h, w = elev.shape
    dx_merc = (xmax - xmin) / w
    ys = ymax - (np.arange(h) + 0.5) * (ymax - ymin) / h
    _, lats = inv_merc(0, ys)
    scale = np.cos(np.radians(lats))[:, None]          # Mercator scale factor per row
    gy, gx = np.gradient((elev * z_factor).astype(np.float32))
    gx = gx / (dx_merc * scale)
    gy = -gy / (dx_merc * scale)                        # rows run north -> south
    az, alt = np.radians(azimuth), np.radians(altitude)
    # light vector (east, north, up); surface normal ∝ (-dz/dx, -dz/dy, 1)
    lx, ly, lz = np.sin(az) * np.cos(alt), np.cos(az) * np.cos(alt), np.sin(alt)
    shade = (-gx * lx - gy * ly + lz) / np.sqrt(1 + gx ** 2 + gy ** 2)
    return np.clip(shade, 0, 1)


def dem_filled(bbox, z=None, target_px=2600, coarse_drop=3, max_tiles=260, max_zoom=MAX_ZOOM):
    """dem() with sea gaps repaired from a coarser zoom.

    At high zoom some tiles come from land-only DEMs that store the sea as 0 m
    (no bathymetry), and the odd tile is wrong outright. A coarser zoom (ETOPO-based
    offshore) supplies depths there: flat ~0 m water takes the coarse depth, and
    'land' where the coarse grid is clearly deep sea (< -40 m), or a flat ~1 m
    no-data fill over water deeper than 10 m, is treated as sea.
    """
    from scipy.ndimage import map_coordinates
    hi, ext, z = dem(bbox, z, target_px, max_tiles, max_zoom)
    lo, lext, _ = dem(bbox, max(z - coarse_drop, 3))
    h, w = hi.shape
    xmin, xmax, ymin, ymax = ext
    lxmin, lxmax, lymin, lymax = lext
    xs = xmin + (np.arange(w) + 0.5) * (xmax - xmin) / w
    ys = ymax - (np.arange(h) + 0.5) * (ymax - ymin) / h
    cols = (xs - lxmin) / (lxmax - lxmin) * lo.shape[1] - 0.5
    rows = (lymax - ys) / (lymax - lymin) * lo.shape[0] - 0.5
    rr, cc = np.meshgrid(rows, cols, indexing="ij")
    coarse = map_coordinates(lo, [rr, cc], order=1, mode="nearest")
    out = hi.copy()
    flat_zero = (hi > -1) & (hi <= 0.5)
    out[flat_zero] = np.minimum(coarse[flat_zero], -1)
    # no-data tiles stored as a flat 1 m, sitting on clearly submerged coarse cells
    nodata = (hi > 0.5) & (hi <= 1.5) & (coarse < -10)
    out[nodata] = coarse[nodata]
    bogus = (hi > 0.5) & (coarse < -40)
    out[bogus] = coarse[bogus]
    return out, ext, z


def hillshade_grid(elev, px, azimuth=315, altitude=45, z_factor=1.0):
    """Lambertian hillshade on a conformal grid with square pixels of `px` ground metres."""
    gy, gx = np.gradient((elev * z_factor).astype(np.float32))
    gx = gx / px
    gy = -gy / px                                      # rows run north -> south
    az, alt = np.radians(azimuth), np.radians(altitude)
    lx, ly, lz = np.sin(az) * np.cos(alt), np.cos(az) * np.cos(alt), np.sin(alt)
    shade = (-gx * lx - gy * ly + lz) / np.sqrt(1 + gx ** 2 + gy ** 2)
    return np.clip(shade, 0, 1)


def warp_merc(elev, ext, to_merc, out_ext, px, chunk=512):
    """Resample a Web Mercator grid onto a projected grid (bilinear).

    to_merc: pyproj Transformer from the target CRS to EPSG:3857. out_ext: target
    (xmin, xmax, ymin, ymax) in metres; px: target pixel size in metres.
    """
    from scipy.ndimage import map_coordinates
    xmin, xmax, ymin, ymax = out_ext
    w = int(round((xmax - xmin) / px))
    h = int(round((ymax - ymin) / px))
    mx0, mx1, my0, my1 = ext
    H, W = elev.shape
    xs = xmin + (np.arange(w) + 0.5) * (xmax - xmin) / w
    out = np.empty((h, w), np.float32)
    for r0 in range(0, h, chunk):
        r1 = min(h, r0 + chunk)
        ys = ymax - (np.arange(r0, r1) + 0.5) * (ymax - ymin) / h
        X, Y = np.meshgrid(xs, ys)
        mx, my = to_merc.transform(X, Y)
        cols = (mx - mx0) / (mx1 - mx0) * W - 0.5
        rows = (my1 - my) / (my1 - my0) * H - 0.5
        out[r0:r1] = map_coordinates(elev, [rows, cols], order=1, mode="nearest")
    return out
