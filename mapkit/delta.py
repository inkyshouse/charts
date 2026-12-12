"""Delta Series: Landsat colour-infrared sheets of great river deltas.

Shares the Island Series frame (Lambert conformal conic fitted to each area, degree-bar
border, locator globe, scale bars), with a cloud-free Landsat 8-9 mosaic as the map face.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Rectangle
from scipy.ndimage import binary_opening, gaussian_filter

from . import landsat as LS
from .nautical import (DESIGN_W, FRAME_ASPECT, MARGINS, Sheet, _border, _export, _frange, _globe, _scale,
                       _ticks)
from .palette import load_palette

# name -> title, subtitle, lon/lat bbox, months searched, max scene cloud %
DELTAS = {
    "nile-delta": ("Nile Delta", "Egypt", (29.7, 29.85, 32.5, 31.65), [1, 2, 3, 4, 11, 12], 10),
    "mississippi-delta": ("Mississippi Delta", "Louisiana, United States", (-90.6, 28.85, -88.75, 30.15),
                          [3, 4, 5, 9, 10, 11], 15),
    "yukon-delta": ("Yukon Delta", "Alaska, United States", (-165.45, 62.2, -162.85, 63.4), [6, 7, 8, 9], 30),
    "lena-delta": ("Lena Delta", "Sakha Republic, Russia", (122.3, 71.95, 130.2, 73.95), [7, 8], 20),
}
SERIES = list(DELTAS)
IMG_INK, IMG_HALO = "#f4f1ea", "#121417"          # labels on the imagery: light text, dark halo
IMG_WATER, IMG_GRID = "#a9d8e6", "#d9eef3"


def delta(name, out_path, sheet=None, palette="nautical", width=DESIGN_W, dpi=150, page=None, formats=None,
          labels=True, log=print):
    pal = load_palette(palette)
    rel = pal.get("relief", {})
    from .nautical import DEFAULT_RELIEF
    rel = {**DEFAULT_RELIEF, **rel}
    font = pal.get("effects", {}).get("font", "Liberation Serif")
    ink, paper = pal["text"], pal["background"]
    title, subtitle, box, months, max_cloud = DELTAS[name]
    L, Rm, T, B = MARGINS
    B = 2.25
    H_page = None
    if page:
        H_page = DESIGN_W * page[1] / page[0]
        aspect = (H_page - T - B) / (width - L - Rm)
    else:
        aspect = FRAME_ASPECT
    geo = Sheet(box, aspect)
    xmin, xmax, ymin, ymax = ext = geo.ext
    mw = width - L - Rm
    mh = mw * (ymax - ymin) / (xmax - xmin)
    H = H_page or mh + T + B
    B = H - T - mh
    s = page[0] / DESIGN_W if page else 1.0
    out_px = int(round(mw * dpi * s))                 # map pixels at output resolution (capped at ~30 m)
    native = int((xmax - xmin) / 30.0)
    w_px = min(out_px, native)
    h_px = int(round(w_px * (ymax - ymin) / (xmax - xmin)))

    # ---- imagery
    items = LS.search(geo.ll, months, max_cloud=max_cloud)
    use = LS.pick(items, geo.ll)
    log(f"  {name}: {len(items)} scenes found, {len(use)} chosen, mosaic {w_px} x {h_px} px")
    refl, nobs = LS.mosaic(use, geo.crs, ext, (h_px, w_px), log=log)
    gaps = float(np.mean(nobs == 0))
    if gaps > 0.001:
        log(f"  {name}: {100 * gaps:.2f}% of the frame has no clear observation")
    rgb = LS.cir_rgb(refl)
    nir, grn = refl[..., 0], refl[..., 2]
    with np.errstate(invalid="ignore", divide="ignore"):
        ndwi = (grn - nir) / (grn + nir)
    water = np.nan_to_num(ndwi, nan=1.0) > 0.0
    water = binary_opening(water, iterations=2)
    land = ~water
    rgb = LS.calm_water(rgb, water, max(4.0, w_px / 60))
    del refl, ndwi

    fig = plt.figure(figsize=(width, H), facecolor=paper, dpi=dpi)
    ax = fig.add_axes([L / width, B / H, mw / width, mh / H])
    ax.set_axis_off()
    ax.imshow(np.where((nobs == 0)[..., None], np.array([0.11, 0.12, 0.13], np.float32), rgb), extent=ext,
              origin="upper", interpolation="lanczos" if w_px < out_px else "bilinear", zorder=0)
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    per_in = (xmax - xmin) / mw

    # ---- graticule, fine and light so the imagery stays in front
    lon0, lat0, lon1, lat1 = geo.ll
    maj_lon, min_lon = _ticks(lon0, lon1)
    maj_lat, min_lat = _ticks(lat0, lat1)
    major = max(maj_lon, maj_lat)
    for _, lo in _frange(lon0 - 1, lon1 + 1, major):
        x, y = geo.fwd(np.full(200, lo), np.linspace(lat0 - 1, lat1 + 1, 200))
        ax.plot(x, y, color=IMG_GRID, lw=0.3, alpha=0.4, zorder=5)
    for _, la in _frange(lat0 - 1, lat1 + 1, major):
        x, y = geo.fwd(np.linspace(lon0 - 1, lon1 + 1, 400), np.full(400, la))
        ax.plot(x, y, color=IMG_GRID, lw=0.3, alpha=0.4, zorder=5)

    # ---- locator globe
    gr = 0.85
    rcx, rcy = xmax - (gr + 0.28) * per_in, ymin + (gr + 0.28) * per_in
    _globe(ax, rcx, rcy, gr * per_in, geo, pal, rel, ink, paper)

    # ---- names
    missing = []
    if labels:
        from matplotlib.transforms import Bbox
        from .places import draw_places, resolve
        places, missing = resolve(name, geo.ll)
        rr = (gr * 1.08 + 0.06) * per_in
        (a0, b0), (a1, b1) = ax.transData.transform([(rcx - rr, rcy - rr), (rcx + rr, rcy + rr)])
        land_s = gaussian_filter(land.astype(np.float32), 2) > 0.5
        draw_places(fig, ax, places, land_s, ext, geo.fwd, [Bbox([[a0, b0], [a1, b1]])], font, IMG_INK,
                    IMG_HALO, IMG_WATER, IMG_WATER)
        if missing:
            log(f"  {name}: not found in GeoNames: {', '.join(missing)}")

    _border(ax, geo, per_in, ink, paper, font, maj_lon, min_lon, maj_lat, min_lat)

    # ---- title block
    fig.text(L / width, 1 - 0.55 / H, title.upper(), fontsize=24, family=font, color=ink, va="center",
             fontweight="bold")
    fig.text(L / width, 1 - 0.95 / H, f"{subtitle}  ·  Landsat Colour Infrared", fontsize=11, family=font,
             style="italic", color=ink, va="center", alpha=0.85)
    fig.text(1 - Rm / width, 1 - 0.55 / H, "DELTA SERIES", fontsize=9, family=font, color=ink, ha="right",
             va="center")
    if sheet:
        fig.text(1 - Rm / width, 1 - 0.85 / H, f"Sheet {sheet[0]} of {sheet[1]}", fontsize=9, family=font,
                 color=ink, ha="right", va="center", style="italic")

    # ---- legend: how to read the colours (swatches pushed through the same stretch)
    y0 = 1.35
    fig.text(L / width, (y0 + 0.36) / H, "READING THE COLOURS", fontsize=7.5, family=font, color=ink,
             fontweight="bold")
    fig.text(L / width, (y0 + 0.2) / H, "Near-infrared, red and green light shown as red, green and blue "
             "(Landsat bands 5, 4, 3): healthy plants reflect near-infrared strongly and appear red.",
             fontsize=6.5, family=font, color=ink, style="italic", alpha=0.85)
    sw, gap, x = 0.28, 0.1, L
    for i, (label, r) in enumerate(LS.KEY):
        col = LS.cir_rgb(np.array([[r]], np.float32))[0, 0]
        cx_ = L + (i % 4) * 1.9
        cy_ = y0 - 0.1 - (i // 4) * 0.36
        fig.add_artist(Rectangle((cx_ / width, cy_ / H), sw / width, 0.2 / H, transform=fig.transFigure,
                                 fc=col, ec=ink, lw=0.4))
        fig.text((cx_ + sw + gap) / width, (cy_ + 0.1) / H, label, fontsize=7, family=font, color=ink,
                 va="center")
    _scale(fig, width, H, Rm, per_in, ink, paper, font)

    dates = sorted(it["date"] for it in use)
    yrs = sorted({d[:4] for d in dates})
    mon = ", ".join(__import__("calendar").month_abbr[m] for m in months)
    kmin, kmax = geo.scale_range()
    p = geo.params
    from .nautical import _dm
    note = (f"Lambert conformal conic projection, standard parallels {_dm(p['lat_1'], 'N', 'S', 1)} and "
            f"{_dm(p['lat_2'], 'N', 'S', 1)}, WGS 84; scale within {100 * max(kmax - 1, 1 - kmin):.2f}% of the "
            f"bars. Mosaic of {len(use)} Landsat 8-9 scenes ({mon}, {yrs[0]}-{yrs[-1]}): each pixel is the "
            "median of its cloud-free observations, so no single date is shown.")
    import textwrap
    fig.text(L / width, 0.32 / H, "\n".join(textwrap.wrap(note, 250)), fontsize=6.5, family=font, color=ink,
             alpha=0.8, va="bottom", linespacing=1.5)
    from .places import ATTRIBUTION as PLACE_ATTR
    fig.text(L / width, 0.17 / H, LS.ATTRIBUTION + ".  " + (PLACE_ATTR + "." if labels else ""), fontsize=6.5,
             family=font, color=ink, alpha=0.8)
    if not page:
        fig.savefig(out_path, dpi=dpi, facecolor=paper)
        plt.close(fig)
        return out_path
    outs = _export(fig, Path(out_path), page, dpi, formats or ["pdf", "png"], paper)
    plt.close(fig)
    return ", ".join(str(o) for o in outs)
