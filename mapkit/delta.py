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
    # an inland delta: shortwave infrared at the flood peak (Jul-Sep, the dry season)
    "okavango-delta": ("Okavango Delta", "Botswana", (21.7, -20.25, 23.95, -18.2), [7, 8, 9], 5),
}
# the series as planned: the Duwamish (reconstructed, before the Ballard Locks) is still to come
SERIES = ["okavango-delta", "yukon-delta", "duwamish"]
STYLE = {"okavango-delta": "swir"}
ROADS = {"okavango-delta": True}
ROAD_STYLE = {"road_color": "#7d7873", "ferry_color": "#2f5f78"}

# distributary branches: name -> waypoints (lon, lat); each leg is routed along the wettest ground
# in the imagery, so the line follows the real channel between these approximate points
BRANCHES = {
    "okavango-delta": [
        ("Okavango River", [(21.80, -18.27), (21.84, -18.37), (22.05, -18.55), (22.25, -18.72), (22.42, -18.84),
                            (22.56, -18.95)], 1.0),
        ("Nqoga", [(22.56, -18.95), (22.80, -19.00), (23.00, -19.08), (23.18, -19.15)], 0.8),
        ("Maunachira", [(23.18, -19.15), (23.40, -19.17), (23.60, -19.15)], 0.7),
        ("Khwai", [(23.60, -19.15), (23.80, -19.15)], 0.6, True),
        ("Jao", [(22.56, -18.95), (22.68, -19.10), (22.85, -19.30)], 0.7),
        ("Boro", [(22.85, -19.30), (23.05, -19.50), (23.25, -19.70), (23.42, -19.88)], 0.7),
        ("Thaoge", [(22.42, -18.84), (22.33, -19.10), (22.28, -19.35), (22.30, -19.65)], 0.5, True),
        ("Santantadibe", [(23.18, -19.32), (23.32, -19.50), (23.44, -19.68)], 0.5, True),
        ("Gomoti", [(23.45, -19.40), (23.58, -19.58), (23.66, -19.76)], 0.45, True),
        ("Selinda Spillway", [(22.75, -18.95), (23.00, -18.78), (23.20, -18.64), (23.34, -18.55)], 0.45, True),
        ("Thamalakane", [(23.75, -19.65), (23.60, -19.80), (23.42, -19.98), (23.38, -20.10)], 0.7),
        ("Boteti", [(23.38, -20.10), (23.55, -20.17), (23.80, -20.22)], 0.6),
    ],
}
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
    style = STYLE.get(name, "cir")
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
    bands = ("swir16", "nir08", "red") if style == "swir" else LS.BANDS
    mc = LS.CACHE / f"mosaic_{name}_{w_px}x{h_px}_{'-'.join(bands)}.npz"
    if mc.exists():                          # re-styling a sheet should not re-download its scenes
        z = np.load(mc)
        refl, nobs = z["refl"].astype(np.float32), z["nobs"]
    else:
        refl, nobs = LS.mosaic(use, geo.crs, ext, (h_px, w_px), bands=bands, log=log)
        np.savez_compressed(mc, refl=refl.astype(np.float16), nobs=nobs)
    gaps = float(np.mean(nobs == 0))
    if gaps > 0.001:
        log(f"  {name}: {100 * gaps:.2f}% of the frame has no clear observation")
    wetness = None
    if style == "swir":                     # inland: no sea; wetness (NDMI) steers the branch lines
        rgb = LS.swir_rgb(refl)
        with np.errstate(invalid="ignore", divide="ignore"):
            wetness = np.nan_to_num((refl[..., 1] - refl[..., 0]) / (refl[..., 1] + refl[..., 0]), nan=-1)
        land = np.ones(rgb.shape[:2], bool)
        del refl
    else:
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

    # ---- distributary branches, traced along the wettest ground
    branch_boxes = []
    if wetness is not None and name in BRANCHES:
        branch_boxes = _branches(ax, BRANCHES[name], wetness, geo, ext, per_in, font)

    # ---- main roads (Natural Earth), dark lines with a pale casing so they read over the imagery
    roads = None
    if ROADS.get(name):
        from .roads import load_roads
        roads = load_roads(geo.ll, geo.crs)
        roads = roads[roads.cls != "ferry"] if roads is not None and len(roads) else None
        if roads is not None and len(roads):   # at this scale every Natural Earth road here is a trunk road
            roads = roads.assign(cls="major")
            roads.plot(ax=ax, color="#f6efe9", linewidth=2.3, alpha=0.7, zorder=4.4)
            roads.plot(ax=ax, color=ROAD_STYLE["road_color"], linewidth=1.1, zorder=4.5)

    # ---- locator globe
    gr = 0.85
    rcx, rcy = xmax - (gr + 0.28) * per_in, ymin + (gr + 0.28) * per_in
    _globe(ax, rcx, rcy, gr * per_in, geo, pal, rel, ink, paper)

    # ---- yearly flood cycle inset (lower left of the map)
    inset_boxes = []
    if name == "okavango-delta":
        inset_boxes = [_flood_cycle(fig, ax, font, ink, paper)]

    # ---- names
    missing = []
    if labels:
        from matplotlib.transforms import Bbox
        from .places import draw_places, resolve
        places, missing = resolve(name, geo.ll)
        rr = (gr * 1.08 + 0.06) * per_in
        (a0, b0), (a1, b1) = ax.transData.transform([(rcx - rr, rcy - rr), (rcx + rr, rcy + rr)])
        land_s = gaussian_filter(land.astype(np.float32), 2) > 0.5
        obst = [Bbox([[a0, b0], [a1, b1]])] + branch_boxes + inset_boxes
        draw_places(fig, ax, places, land_s, ext, geo.fwd, obst, font, IMG_INK,
                    IMG_HALO, IMG_WATER, IMG_WATER)
        if missing:
            log(f"  {name}: not found in GeoNames: {', '.join(missing)}")

    _border(ax, geo, per_in, ink, paper, font, maj_lon, min_lon, maj_lat, min_lat)

    # ---- title block
    fig.text(L / width, 1 - 0.55 / H, title.upper(), fontsize=24, family=font, color=ink, va="center",
             fontweight="bold")
    fig.text(L / width, 1 - 0.95 / H, f"{subtitle}  ·  " + ("Landsat Shortwave Infrared" if style == "swir"
                                                            else "Landsat Colour Infrared"), fontsize=11, family=font,
             style="italic", color=ink, va="center", alpha=0.85)
    fig.text(1 - Rm / width, 1 - 0.55 / H, "DELTA SERIES", fontsize=9, family=font, color=ink, ha="right",
             va="center")
    if sheet is None and name in SERIES:
        sheet = (SERIES.index(name) + 1, len(SERIES))
    if sheet:
        fig.text(1 - Rm / width, 1 - 0.85 / H, f"Sheet {sheet[0]} of {sheet[1]}", fontsize=9, family=font,
                 color=ink, ha="right", va="center", style="italic")

    # ---- legend: how to read the colours (swatches pushed through the same stretch)
    y0 = 1.35
    fig.text(L / width, (y0 + 0.36) / H, "READING THE COLOURS", fontsize=7.5, family=font, color=ink,
             fontweight="bold")
    fig.text(L / width, (y0 + 0.2) / H, ("Shortwave infrared, near-infrared and red light shown as red, green and "
             "blue (Landsat bands 6, 5, 4): wet vegetation is green, water black, dry sand pink."
             if style == "swir" else
             "Near-infrared, red and green light shown as red, green and blue "
             "(Landsat bands 5, 4, 3): healthy plants reflect near-infrared strongly and appear red."),
             fontsize=6.5, family=font, color=ink, style="italic", alpha=0.85)
    sw, gap, x = 0.28, 0.1, L
    key, conv = (LS.KEY_SWIR, LS.swir_rgb) if style == "swir" else (LS.KEY, LS.cir_rgb)
    for i, (label, r) in enumerate(key):
        col = conv(np.array([[r]], np.float32))[0, 0]
        cx_ = L + (i % 4) * 1.9
        cy_ = y0 - 0.1 - (i // 4) * 0.36
        fig.add_artist(Rectangle((cx_ / width, cy_ / H), sw / width, 0.2 / H, transform=fig.transFigure,
                                 fc=col, ec=ink, lw=0.4))
        fig.text((cx_ + sw + gap) / width, (cy_ + 0.1) / H, label, fontsize=7, family=font, color=ink,
                 va="center")
    if roads is not None and len(roads):          # road symbols in the free slots after the colour key
        for j, (cls, txt, lw) in enumerate([("major", "Main road", 0.8)]):
            if not (roads.cls == cls).any():
                continue
            cx_ = L + (len(key) % 4) * 1.9                # the free slot in the key's last row
            cy_ = y0 - 0.1 - 0.36 * (len(key) // 4) + 0.1 + (0.07 - 0.14 * j)
            for c_, w_ in (("#f6efe9", lw + 1.0), (ROAD_STYLE["road_color"], lw)):
                fig.add_artist(plt.Line2D([cx_ / width, (cx_ + sw) / width], [cy_ / H, cy_ / H], color=c_,
                                          lw=w_ * 1.6, transform=fig.transFigure))
            fig.text((cx_ + sw + gap) / width, cy_ / H, txt, fontsize=7, family=font, color=ink, va="center")
    _scale(fig, width, H, Rm, per_in, ink, paper, font, miles="statute")

    dates = sorted(it["date"] for it in use)
    yrs = sorted({d[:4] for d in dates})
    mon = ", ".join(__import__("calendar").month_abbr[m] for m in months)
    kmin, kmax = geo.scale_range()
    p = geo.params
    from .nautical import _dm
    note = (f"Lambert conformal conic projection, standard parallels {_dm(p['lat_1'], 'N', 'S', 1)} and "
            f"{_dm(p['lat_2'], 'N', 'S', 1)}, WGS 84; scale within {100 * max(kmax - 1, 1 - kmin):.2f}% of the "
            f"bars. Mosaic of {len(use)} Landsat 8-9 scenes ({mon}, "
            f"{yrs[0] if yrs[0] == yrs[-1] else yrs[0] + '–' + yrs[-1]}): each pixel is the "
            "median of its cloud-free observations, so no single date is shown.")
    import textwrap
    fig.text(L / width, 0.32 / H, "\n".join(textwrap.wrap(note, 250)), fontsize=6.5, family=font, color=ink,
             alpha=0.8, va="bottom", linespacing=1.5)
    from .places import ATTRIBUTION as PLACE_ATTR
    fig.text(L / width, 0.17 / H, LS.ATTRIBUTION + ".  " + (PLACE_ATTR + ".  " if labels else "")
             + ("Roads: Natural Earth." if roads is not None and len(roads) else ""), fontsize=6.5,
             family=font, color=ink, alpha=0.8)
    if not page:
        fig.savefig(out_path, dpi=dpi, facecolor=paper)
        plt.close(fig)
        return out_path
    outs = _export(fig, Path(out_path), page, dpi, formats or ["pdf", "png"], paper)
    plt.close(fig)
    return ", ".join(str(o) for o in outs)


def _branches(ax, branches, wetness, geo, ext, per_in, font):
    """Route each named branch through its waypoints along the wettest ground; draw it with a taper where it
    dies out in the swamp, and set its name along the curve of the channel."""
    from matplotlib.collections import LineCollection
    from skimage.graph import route_through_array
    from .streams import _chaikin
    h, w = wetness.shape
    f = max(1, int(np.ceil(max(h, w) / 1400)))
    wet = gaussian_filter(wetness[::f, ::f], 1.0)
    hh, ww = wet.shape
    xmin, xmax, ymin, ymax = ext
    cell = (xmax - xmin) / ww
    cost = 1.0 / (0.03 + np.clip(wet + 0.12, 0, 1)) ** 2

    def rc(p):
        x, y = geo.fwd(*p)
        return (int(np.clip((ymax - y) / (ymax - ymin) * hh, 0, hh - 1)),
                int(np.clip((x - xmin) / (xmax - xmin) * ww, 0, ww - 1)))

    boxes = []
    for b in branches:
        nm, pts, wgt = b[:3]
        ends = len(b) > 3 and b[3]
        path = []
        for a, c in zip(pts, pts[1:]):
            seg, _ = route_through_array(cost, rc(a), rc(c), fully_connected=True, geometric=True)
            path += seg if not path else seg[1:]
        r, c = np.asarray(path).T
        xy = _chaikin(np.column_stack([xmin + (c + 0.5) * cell, ymax - (r + 0.5) * cell])[::3], 3)
        # width along the line: full, then for a dying branch a taper over its last 45% to a hairline,
        # fading as it goes (the classic way of showing a channel that loses itself in the swamp)
        u = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]
        u = u / u[-1]
        um = (u[:-1] + u[1:]) / 2
        core = 1.6 * wgt
        if ends:
            t = np.clip((um - 0.55) / 0.45, 0, 1)
            k = (1 - t) ** 1.4
            lw = 0.15 + (core - 0.15) * k
            alpha = 0.35 + 0.65 * (1 - t ** 2)
        else:
            lw, alpha = np.full(len(um), core), np.ones(len(um))
        segs = np.stack([xy[:-1], xy[1:]], axis=1)
        casing = [(0.06, 0.13, 0.17, 0.55 * a_) for a_ in alpha]
        water = [(0.81, 0.94, 1.0, a_) for a_ in alpha]
        ax.add_collection(LineCollection(segs, linewidths=lw + 0.9 * np.sqrt(lw / core), colors=casing,
                                         capstyle="round", joinstyle="round", zorder=4.6))
        ax.add_collection(LineCollection(segs, linewidths=lw, colors=water, capstyle="round", joinstyle="round",
                                         zorder=4.7))
        boxes += _text_along(ax, xy, nm, 7.4 if wgt >= 0.8 else 6.6, font, gap=0.7 * core + 1.2,
                             where=0.4 if ends else 0.5, avoid=boxes)
    return boxes


def _text_along(ax, xy, text, size, font, gap=2.0, where=0.5, spacing=0.6, avoid=()):
    """Set `text` letter by letter along a polyline (data coords), upright for reading and `gap` points off
    the line. The lettering follows a smoothed copy of the channel (a label must not mimic every wiggle)
    and sits on the calmest stretch near fraction `where` of the line. Returns the letters' boxes."""
    from matplotlib import patheffects as pe
    from matplotlib.font_manager import FontProperties
    from scipy.ndimage import gaussian_filter1d
    fig = ax.figure
    r = fig.canvas.get_renderer()
    px = fig.dpi / 72
    fp = FontProperties(family=font, style="italic", size=size)
    widths = np.array([r.get_text_width_height_descent(ch, fp, ismath=False)[0] + spacing * px for ch in text])
    total = widths.sum()
    d = ax.transData.transform(xy)
    s = np.r_[0, np.cumsum(np.hypot(*np.diff(d, axis=0).T))]
    if total > 0.8 * s[-1]:
        return []
    g = np.arange(0, s[-1], 1.0)                              # resample every display pixel
    d = np.column_stack([np.interp(g, s, d[:, 0]), np.interp(g, s, d[:, 1])])
    sig = max(6.0, 0.4 * total)
    d = np.column_stack([gaussian_filter1d(d[:, 0], sig, mode="nearest"),
                         gaussian_filter1d(d[:, 1], sig, mode="nearest")])
    s = np.r_[0, np.cumsum(np.hypot(*np.diff(d, axis=0).T))]
    ang_all = np.unwrap(np.arctan2(np.gradient(d[:, 1]), np.gradient(d[:, 0])))
    # candidate stretches: little turning under the label, close to `where`; best first
    cands = []
    for c in np.linspace(0.12, 0.88, 39) * s[-1]:
        a, b = c - total / 2, c + total / 2
        if a < 0.03 * s[-1] or b > 0.97 * s[-1]:
            continue
        m = (s >= a) & (s <= b)
        turn = np.ptp(ang_all[m]) if m.any() else 9
        if turn < 1.0:
            cands.append((turn + 0.8 * abs(c / s[-1] - where), a))

    def layout(start):
        dd, ss = d, s
        a0, a1 = np.interp([start, start + total], ss, dd[:, 0])
        if a1 < a0:                                           # read left to right
            dd, ss = dd[::-1], ss[-1] - ss[::-1]
            start = ss[-1] - start - total
        out, pos = [], start
        for ch, cw in zip(text, widths):
            x0, y0 = np.interp(pos, ss, dd[:, 0]), np.interp(pos, ss, dd[:, 1])
            x1, y1 = np.interp(pos + cw, ss, dd[:, 0]), np.interp(pos + cw, ss, dd[:, 1])
            ang = np.arctan2(y1 - y0, x1 - x0)
            nx, ny = -np.sin(ang), np.cos(ang)                # left-hand normal: "above" for upright text
            out.append((ch, (x0 + x1) / 2 + nx * gap * px, (y0 + y1) / 2 + ny * gap * px, ang, cw))
            pos += cw
        return out

    hgt = size * px
    for _, start in sorted(cands):
        lay = layout(start)
        if any(b.x0 - 2 < cx < b.x1 + 2 and b.y0 - 2 < cy + hgt * 0.35 < b.y1 + 2
               for _, cx, cy, _, _ in lay for b in avoid):
            continue
        break
    else:
        return []
    inv = ax.transData.inverted()
    boxes = []
    halo = [pe.withStroke(linewidth=2.2, foreground="#10222b", alpha=0.85)]
    for ch, cx, cy, ang, cw in lay:
        if ch != " ":
            t = ax.text(*inv.transform((cx, cy)), ch, fontproperties=fp, color="#e6f7ff",
                        rotation=np.degrees(ang), rotation_mode="anchor", ha="center", va="baseline",
                        zorder=8, path_effects=halo)
            boxes.append(t.get_window_extent(r))
    return boxes


# approximate long-term monthly pattern (fraction of the yearly maximum), water year from October
FLOOD_MONTHS = ["O", "N", "D", "J", "F", "M", "A", "M", "J", "J", "A", "S"]
FLOOD_CYCLE = [
    ("Rain on the Angolan highlands", "#c98b3a", [0.25, 0.70, 0.95, 1.00, 0.92, 0.95, 0.45, 0.05, 0.0, 0.0, 0.0, 0.05]),
    ("River inflow at Mohembo", "#3f8fb5", [0.25, 0.25, 0.30, 0.40, 0.55, 0.80, 1.00, 0.88, 0.62, 0.43, 0.32, 0.27]),
    ("Flood in the lower delta, Maun", "#2f6b3a", [0.30, 0.15, 0.10, 0.10, 0.12, 0.18, 0.35, 0.60, 0.85, 1.00, 0.90, 0.60]),
]


def _flood_cycle(fig, ax, font, ink, paper):
    """Small chart in the map's lower-left corner: how rain in Angola becomes a dry-season flood."""
    from matplotlib.patches import FancyBboxPatch
    (ax0, ay0), (ax1, ay1) = ax.get_position().get_points()
    W, H = fig.get_size_inches()
    bw, bh = 3.15 / W, 1.95 / H
    x0, y0 = ax0 + 0.18 / W, ay0 + 0.18 / H
    fig.add_artist(FancyBboxPatch((x0, y0), bw, bh, boxstyle="square,pad=0", transform=fig.transFigure,
                                  fc=paper, ec=ink, lw=0.6, alpha=0.94, zorder=20))
    fig.text(x0 + 0.12 / W, y0 + bh - 0.2 / H, "THE YEARLY FLOOD", fontsize=7.5, family=font, color=ink,
             fontweight="bold", zorder=21)
    c = fig.add_axes([x0 + 0.32 / W, y0 + 0.55 / H, bw - 0.48 / W, bh - 0.95 / H], zorder=21)
    c.set_facecolor("none")
    xs = np.arange(12)
    for lab, col, v in FLOOD_CYCLE:
        c.plot(xs, v, color=col, lw=1.3)
    c.set_xticks(xs)
    c.set_xticklabels(FLOOD_MONTHS, fontsize=5.5, family=font, color=ink)
    c.set_yticks([])
    c.set_ylim(-0.03, 1.1)
    c.set_xlim(-0.3, 11.3)
    c.tick_params(length=1.5, color=ink, pad=1)
    for k, sp in c.spines.items():
        sp.set_visible(k == "bottom")
        sp.set_color(ink)
        sp.set_linewidth(0.5)
    for i, (lab, col, _) in enumerate(FLOOD_CYCLE):
        yy = y0 + (0.36 - i * 0.12) / H
        fig.add_artist(plt.Line2D([x0 + 0.14 / W, x0 + 0.42 / W], [yy, yy], color=col, lw=1.3,
                                  transform=fig.transFigure, zorder=21))
        fig.text(x0 + 0.5 / W, yy, lab, fontsize=5.8, family=font, color=ink, va="center", zorder=21)
    fig.text(x0 + bw - 0.1 / W, y0 + bh - 0.2 / H, "schematic, Oct–Sep", fontsize=5.5, family=font, color=ink,
             style="italic", ha="right", zorder=21, alpha=0.8)
    r = fig.canvas.get_renderer()
    from matplotlib.transforms import Bbox
    (px0, py0) = fig.transFigure.transform((x0, y0))
    (px1, py1) = fig.transFigure.transform((x0 + bw, y0 + bh))
    del r
    return Bbox([[px0 - 4, py0 - 4], [px1 + 4, py1 + 4]])
