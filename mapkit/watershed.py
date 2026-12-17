"""Whole-watershed sheets: the entire basin shaded by how much leaf the ground carries.

    python -m mapkit.watershed thames            # out/watershed-thames.png (screen)
    python -m mapkit.watershed thames --print    # out/print/watershed-thames-24in.pdf / .png

Shading is peak-of-season NDVI from Sentinel-2 (the greenest clear observation of each pixel
over the growing season), classed into seven fixed moss tones that are the same on every sheet,
lightly multiplied with a hillshade. Inside the watershed the tones are full strength; outside it
they fade toward the paper, so the basin reads as one shape. Streams are traced from elevation and
drawn thicker as their drainage area grows.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import patheffects as pe
from matplotlib.collections import LineCollection
from matplotlib.patches import Rectangle
from pyproj import CRS, Transformer

from . import relief
from .basin import basin

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
CACHE = ROOT / "data" / "landsat"

MOSS = ["#f1f3e8", "#d9e2c6", "#b9cca3", "#96b383", "#739767", "#557a50", "#3a5b3c"]
# fixed class edges (peak-season NDVI) so every sheet in the series means the same thing by a tone
BREAKS = [0.45, 0.62, 0.72, 0.80, 0.86, 0.90]
CLASS_NAMES = ["Built-up, bare", "Town & road", "Suburb, gardens", "Light grass", "Crops, pasture",
               "Rich pasture", "Woodland"]
PAPER, INK, SOFT = "#f6f6ef", "#26332a", "#5d6b5f"
WATER, WATER_EDGE = "#6f97a3", "#3f6a78"
FONT = "Liberation Serif"

SHEETS = {
    "thames": dict(
        crs=27700, title="THE THAMES", sub="The whole watershed, from Thames Head through the estuary to the sea",
        tag="Delta Series · Watershed", proj="British National Grid (transverse Mercator)",
        towns=[("Maidstone", 0.522, 51.272, 1), ("Southend", 0.714, 51.538, 1), ("Chatham", 0.529, 51.380, 1),
               ("Gravesend", 0.370, 51.443, 1), ("Tonbridge", 0.274, 51.195, 1),
               ("London", -0.118, 51.509, 3), ("Oxford", -1.257, 51.752, 2), ("Reading", -0.973, 51.454, 2),
               ("Swindon", -1.780, 51.560, 2), ("Luton", -0.420, 51.879, 2), ("Guildford", -0.571, 51.236, 1),
               ("High Wycombe", -0.749, 51.629, 1), ("Basingstoke", -1.087, 51.266, 1),
               ("Newbury", -1.323, 51.401, 1), ("Banbury", -1.340, 52.063, 1), ("Cirencester", -1.968, 51.718, 1),
               ("Aylesbury", -0.813, 51.816, 1), ("Watford", -0.396, 51.656, 1), ("Crawley", -0.187, 51.109, 1),
               ("Windsor", -0.604, 51.483, 1), ("Abingdon", -1.283, 51.671, 1), ("Henley", -0.903, 51.536, 1),
               ("Dorking", -0.330, 51.232, 1), ("Hertford", -0.078, 51.796, 1)],
        rivers=[("Medway", 0.40, 51.215), ("Darent", 0.20, 51.36),
                ("Thames", -1.55, 51.68), ("Thames", -0.75, 51.50), ("Kennet", -1.35, 51.42),
                ("Cherwell", -1.30, 52.00), ("Lea", -0.03, 51.72), ("Wey", -0.58, 51.30),
                ("Thame", -0.98, 51.74), ("Windrush", -1.60, 51.82), ("Evenlode", -1.48, 51.88),
                ("Mole", -0.33, 51.30), ("Colne", -0.47, 51.62), ("Ock", -1.45, 51.62)],
    ),
    "seine": dict(
        crs=2154, title="LA SEINE", sub="Le bassin entier, de Source-Seine à l’estuaire du Havre",
        tag="Delta Series · Watershed", proj="Lambert-93 (conformal conic)",
        towns=[("Le Havre", 0.107, 49.494, 2), ("Honfleur", 0.233, 49.419, 1),
               ("Paris", 2.352, 48.857, 3), ("Rouen", 1.099, 49.443, 2), ("Reims", 4.032, 49.258, 2),
               ("Troyes", 4.074, 48.297, 2), ("Amiens", 2.296, 49.894, 2), ("Orléans", 1.909, 47.903, 1),
               ("Chartres", 1.489, 48.446, 1), ("Auxerre", 3.570, 47.798, 1), ("Châlons", 4.363, 48.957, 1),
               ("Compiègne", 2.826, 49.418, 1), ("Évreux", 1.151, 49.024, 1), ("Meaux", 2.878, 48.960, 1),
               ("Saint-Quentin", 3.287, 49.847, 1), ("Sens", 3.283, 48.197, 1), ("Dijon", 5.041, 47.322, 1)],
        rivers=[("Risle", 0.62, 49.15), ("Seine", 3.9, 48.6), ("Seine", 1.6, 49.15), ("Marne", 3.6, 49.0), ("Oise", 2.7, 49.45),
                ("Yonne", 3.45, 47.75), ("Aube", 4.4, 48.4), ("Eure", 1.4, 48.75), ("Aisne", 3.6, 49.4),
                ("Loing", 2.8, 48.1)],
    ),
}


def _greenest(key, crs, ext, shape, bbox):
    from .sources import sentinel2_greenest
    h, w = shape
    f = CACHE / f"green_{key}_{w}x{h}.npz"
    if f.exists():
        z = np.load(f)
        return z["ndvi"], z["n"]
    nd, n, _ = sentinel2_greenest(bbox, crs, ext, shape)
    CACHE.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(f, ndvi=nd.astype(np.float16), n=n)
    return nd, n


def _smooth(xy, sigma):
    from scipy.ndimage import gaussian_filter1d
    if len(xy) < 5:
        return xy
    out = np.column_stack([gaussian_filter1d(xy[:, 0], sigma, mode="nearest"),
                           gaussian_filter1d(xy[:, 1], sigma, mode="nearest")])
    out[0], out[-1] = xy[0], xy[-1]
    return out


def _chaikin_ring(xy, n=3):
    for _ in range(n):
        a, b_ = xy, np.roll(xy, -1, axis=0)
        xy = np.empty((2 * len(a), 2))
        xy[0::2] = 0.75 * a + 0.25 * b_
        xy[1::2] = 0.25 * a + 0.75 * b_
    return xy


def _round(geom):
    """The traced divide is simplified to ~1 km steps; round its corners so it reads as a drawn line."""
    from shapely.geometry import Polygon, MultiPolygon
    polys = []
    for p in getattr(geom, "geoms", [geom]):
        ext = _chaikin_ring(np.asarray(p.exterior.coords)[:-1])
        holes = [_chaikin_ring(np.asarray(h.coords)[:-1]) for h in p.interiors]
        polys.append(Polygon(ext, holes))
    return polys[0] if len(polys) == 1 else MultiPolygon(polys)


def _hex(c):
    c = c.lstrip("#")
    return np.array([int(c[i:i + 2], 16) for i in (0, 2, 4)], np.float32) / 255


def sheet(key, out=None, width_in=24.0, px_per_in=75, dpi=75, formats=("png",)):
    sp = SHEETS[key]
    b = basin(key)
    from shapely.geometry import shape as sshape
    from shapely.ops import transform as stf
    crs = CRS.from_epsg(sp["crs"])
    fw = Transformer.from_crs(4326, crs, always_xy=True)
    bk = Transformer.from_crs(crs, 4326, always_xy=True)
    traced = stf(fw.transform, sshape(b["outline"]))
    outline = _round(traced)
    x0, y0, x1, y1 = traced.bounds              # frame from the traced divide (keeps the imagery cache)
    pad = 0.06 * max(x1 - x0, y1 - y0)
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    ext = (x0, x1, y0, y1)

    # page (inches): margins, title band, map, bottom band
    L = R = 0.9
    TOP, BOT = 1.9, 4.3
    mw = width_in - L - R
    mh = mw * (y1 - y0) / (x1 - x0)
    H = TOP + mh + BOT
    W = width_in
    gw = int(round(mw * px_per_in))
    gh = int(round(mh * px_per_in))
    per_in = (x1 - x0) / mw                       # map metres per page inch

    lo, la = bk.transform([x0, x1, x0, x1], [y0, y0, y1, y1])
    bbox = (min(lo) - 0.05, min(la) - 0.05, max(lo) + 0.05, max(la) + 0.05)

    # ---- leaf: peak-season NDVI, classed into the moss tones
    nd, n = _greenest(key, crs, ext, (gh, gw), bbox)
    nd = nd.astype(np.float32)
    cls = np.digitize(np.nan_to_num(nd, nan=0.0), BREAKS)
    rgb = np.stack([_hex(c) for c in MOSS])[cls]
    water = np.isfinite(nd) & (nd < 0.0)

    # ---- relief: hillshade multiplied in gently
    e, mext, _ = relief.dem(bbox, target_px=max(gw, gh))
    px = (x1 - x0) / gw
    elev = relief.warp_merc(relief.despike(e), mext, Transformer.from_crs(crs, 3857, always_xy=True), ext, px)
    elev = elev[:gh, :gw]
    hs = relief.hillshade_grid(elev, px, z_factor=4.0)
    if hs.shape != (gh, gw):
        hs = np.pad(hs, ((0, gh - hs.shape[0]), (0, gw - hs.shape[1])), mode="edge")
    shade = 0.80 + 0.28 * hs[..., None]

    # ---- inside / outside the watershed
    from rasterio.features import rasterize
    from rasterio.transform import from_bounds
    tf = from_bounds(x0, y0, x1, y1, gw, gh)
    inside = rasterize([(outline, 1)], out_shape=(gh, gw), transform=tf, fill=0).astype(bool)
    from scipy.ndimage import gaussian_filter
    soft_in = gaussian_filter(inside.astype(np.float32), 1.2)[..., None]
    img = np.clip(rgb * shade, 0, 1)
    faded = 0.30 * img + 0.70 * _hex(PAPER) * (0.94 + 0.08 * hs[..., None])
    img = soft_in * img + (1 - soft_in) * faded
    wcol = _hex(WATER)
    img[water] = np.where(inside[water][:, None], wcol, 0.45 * wcol + 0.55 * _hex(PAPER))
    img[~np.isfinite(nd)] = _hex(PAPER)

    # ---- figure
    fig = plt.figure(figsize=(W, H), dpi=dpi, facecolor=PAPER)
    ax = fig.add_axes([L / W, BOT / H, mw / W, mh / H])
    ax.imshow(img, extent=ext, interpolation="lanczos", zorder=1)
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_axis_off()
    s = W / 24.0                                   # type scale

    # streams, thicker downstream
    segs, widths = [], []
    amax = b["area_km2"]
    for st in b["streams"]:
        ll = np.asarray(st["lonlat"])
        xy = np.column_stack(fw.transform(ll[:, 0], ll[:, 1]))
        xy = _smooth(xy, 2.0)
        a = np.asarray(st.get("a") or [st["km2"]] * len(xy))
        for i in range(0, len(xy) - 1, 3):
            j = min(i + 4, len(xy))
            segs.append(xy[i:j])
            widths.append(s * (0.35 + 2.6 * np.sqrt(a[min(j - 1, len(a) - 1)] / amax)))
    ax.add_collection(LineCollection(segs, linewidths=np.array(widths) + 0.9 * s, colors=PAPER, alpha=0.55,
                                     capstyle="round", joinstyle="round", zorder=3))
    ax.add_collection(LineCollection(segs, linewidths=widths, colors=WATER_EDGE, capstyle="round",
                                     joinstyle="round", zorder=4))

    # the watershed line
    for poly in getattr(outline, "geoms", [outline]):
        xs, ys = poly.exterior.xy
        ax.plot(xs, ys, color=PAPER, lw=4.0 * s, alpha=0.9, zorder=5, solid_joinstyle="round")
        ax.plot(xs, ys, color=MOSS[-1], lw=1.5 * s, zorder=6, solid_joinstyle="round")

    # towns
    fig.canvas.draw()
    boxes = []
    halo = [pe.withStroke(linewidth=2.6 * s, foreground=PAPER, alpha=0.9)]
    for name, lon, lat, rank in sp["towns"]:
        x, y = fw.transform(lon, lat)
        if not (x0 < x < x1 and y0 < y < y1):
            continue
        size = {3: 15, 2: 11.5, 1: 9.5}[rank] * s
        ax.plot(x, y, "o", ms=(4.2 if rank == 3 else 3.2 if rank == 2 else 2.4) * s, mfc=INK, mec=PAPER,
                mew=0.8 * s, zorder=8)
        t = ax.text(x + 0.07 * per_in, y + 0.05 * per_in, name.upper() if rank == 3 else name, fontsize=size,
                    family=FONT, color=INK, weight="bold" if rank >= 2 else "normal", zorder=9, path_effects=halo)
        boxes.append(t.get_window_extent(fig.canvas.get_renderer()))

    # river names along their channels
    from .delta import _text_along
    lines = []
    for st in b["streams"]:
        ll = np.asarray(st["lonlat"])
        lines.append(np.column_stack(fw.transform(ll[:, 0], ll[:, 1])))
    for name, lon, lat in sp["rivers"]:
        px_, py_ = fw.transform(lon, lat)
        best, bd = None, 1e18
        for xy in lines:
            d = np.hypot(xy[:, 0] - px_, xy[:, 1] - py_)
            k = int(np.argmin(d))
            if d[k] < bd:
                bd, best = d[k], (xy, k)
        if best is None or bd > 0.5 * per_in:
            continue
        xy, k = best
        win = max(8, int(1.6 * per_in / max(1.0, np.median(np.hypot(*np.diff(xy, axis=0).T)))))
        seg = xy[max(0, k - win):k + win]
        if len(seg) < 6:
            continue
        size = (13 if name in ("Thames", "Seine") else 10) * s
        boxes += _text_along(ax, _smooth(seg, 3.0), name, size, FONT, gap=3.0 * s, where=0.5, avoid=boxes,
                             color=WATER_EDGE, halo_color=PAPER, halo_w=2.6 * s)

    # ---- title band
    fig.text(L / W, 1 - 0.62 / H, sp["title"], fontsize=40 * s, family=FONT, weight="bold", color=INK,
             va="top")
    fig.text(L / W, 1 - 1.30 / H, sp["sub"], fontsize=15 * s, family=FONT, style="italic", color=SOFT, va="top")
    fig.text(1 - R / W, 1 - 0.70 / H, sp["tag"].upper(), fontsize=10 * s, family=FONT, color=SOFT, ha="right",
             va="top")
    fig.text(1 - R / W, 1 - 1.05 / H, f"{b['area_km2']:,.0f} km²  ·  {b['area_km2'] / 2.58999:,.0f} sq mi",
             fontsize=15 * s, family=FONT, color=INK, ha="right", va="top")
    fig.add_artist(Rectangle((L / W, (BOT - 0.0) / H), mw / W, mh / H, transform=fig.transFigure, fill=False,
                             ec=INK, lw=0.9 * s))

    _bottom(fig, W, H, L, R, BOT, b, sp, s, per_in)

    out = Path(out or OUT / f"watershed-{key}.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    paths = []
    for fmt in formats:
        p = out.with_suffix("." + fmt)
        fig.savefig(p, dpi=dpi, facecolor=PAPER)
        paths.append(p)
    plt.close(fig)
    return paths


def _bottom(fig, W, H, L, R, BOT, b, sp, s, per_in):
    """Legend of moss tones, the main river's long profile, and the facts."""
    top = BOT - 0.45
    # legend
    lx, lw_ = L, 5.6
    fig.text(lx / W, top / H, "LEAF AT THE PEAK OF THE SEASON", fontsize=10 * s, family=FONT, weight="bold",
             color=INK, va="top")
    sw = lw_ / len(MOSS)
    yb = top - 0.80
    for i, c in enumerate(MOSS):
        fig.add_artist(Rectangle(((lx + i * sw) / W, yb / H), sw / W, 0.34 / H, transform=fig.transFigure,
                                 fc=c, ec=INK, lw=0.4 * s))
    for i, v in enumerate(BREAKS):
        fig.text((lx + (i + 1) * sw) / W, (yb + 0.40) / H, f"{v:.2f}", fontsize=8 * s, family=FONT, color=SOFT,
                 ha="center", va="bottom")
    for i, nm in enumerate(CLASS_NAMES):
        fig.text((lx + (i + 0.5) * sw) / W, (yb - 0.08) / H, nm.replace(", ", ",\n").replace(" & ", " &\n"),
                 fontsize=7.6 * s, family=FONT, color=INK, ha="center", va="top", linespacing=1.1)
    fig.text(lx / W, (yb - 0.62) / H,
             "Peak-season NDVI: the greenest clear Sentinel-2 view of each spot, April–September 2023–2025.",
             fontsize=8 * s, family=FONT, style="italic", color=SOFT, va="top")
    ly = yb - 1.12
    fig.add_artist(plt.Line2D([lx / W, (lx + 0.5) / W], [ly / H, ly / H], transform=fig.transFigure,
                              color=MOSS[-1], lw=1.5 * s))
    fig.text((lx + 0.62) / W, ly / H, "Watershed divide", fontsize=8.5 * s, family=FONT, color=INK, va="center")
    fig.add_artist(plt.Line2D([(lx + 2.4) / W, (lx + 2.9) / W], [ly / H, ly / H], transform=fig.transFigure,
                              color=WATER_EDGE, lw=2.0 * s))
    fig.text((lx + 3.02) / W, ly / H, "Rivers, wider downstream", fontsize=8.5 * s, family=FONT, color=INK,
             va="center")

    # profile
    px0, px1 = L + 6.6, W - R - 5.4
    ax = fig.add_axes([px0 / W, (BOT - 3.30) / H, (px1 - px0) / W, 2.45 / H])
    km, m = np.asarray(b["profile"]["km"]), np.asarray(b["profile"]["m"])
    ax.fill_between(km, 0, m, color=MOSS[2], lw=0)
    ok = b.get("outlet_km")
    if ok and ok < km[-1] - 1:              # the tidal reach, out to the sea
        top_ = max(m) * 1.25
        ax.axvspan(ok, km[-1], color=WATER, alpha=0.22, lw=0)
        ax.text((ok + km[-1]) / 2, top_ * 0.5, "tidal\nestuary", fontsize=8 * s, family=FONT, style="italic",
                color=WATER_EDGE, ha="center", va="center")
    ax.plot(km, m, color=MOSS[-1], lw=1.2 * s)
    ax.set_xlim(0, km[-1])
    ax.set_ylim(0, max(m) * 1.25)
    for sp_ in ("top", "right"):
        ax.spines[sp_].set_visible(False)
    for sp_ in ("left", "bottom"):
        ax.spines[sp_].set_color(SOFT)
        ax.spines[sp_].set_linewidth(0.6 * s)
    ax.tick_params(colors=SOFT, labelsize=8 * s, width=0.5 * s)
    for lab in ax.get_xticklabels() + ax.get_yticklabels():
        lab.set_family(FONT)
    ax.set_facecolor(PAPER)
    ax.set_xlabel("km from the source", fontsize=8.5 * s, family=FONT, color=SOFT)
    ax.set_ylabel("metres", fontsize=8.5 * s, family=FONT, color=SOFT)
    ax.set_title(f"THE {b['name'].upper()} FROM SOURCE TO THE SEA", fontsize=10 * s, family=FONT,
                 weight="bold", color=INK, loc="left")
    for name, k, *_ in b["marks"]:
        y = float(np.interp(k, km, m))
        ax.plot([k, k], [y, y + max(m) * 0.12], color=SOFT, lw=0.5 * s)
        ax.text(k, y + max(m) * 0.14, name, fontsize=8 * s, family=FONT, color=INK, ha="center", va="bottom",
                rotation=0)
    ax.text(0, m[0] + max(m) * 0.05, f"  source {m[0]:.0f} m", fontsize=8 * s, family=FONT, color=INK,
            va="bottom")

    # facts
    fx = W - R - 4.9
    rows = [("Watershed area", f"{b['area_km2']:,.0f} km²  ({b['area_km2'] / 2.58999:,.0f} sq mi)"),
            ("Main river traced", f"{b['length_km']:,.0f} km  ({b['length_km'] / 1.609:,.0f} mi), source to "
                                  f"{b.get('end_name') or 'outlet'}"),
            ("Farthest source", f"{b['longest_km']:,.0f} km to the head of the estuary"),
            ("Source height", f"{b['source_m']:,.0f} m")]
    fig.text(fx / W, top / H, "THE WATERSHED", fontsize=10 * s, family=FONT, weight="bold", color=INK, va="top")
    y = top - 0.45
    for k_, v in rows:
        fig.text(fx / W, y / H, k_.upper(), fontsize=7.4 * s, family=FONT, color=SOFT, va="top")
        fig.text(fx / W, (y - 0.2) / H, v, fontsize=10 * s, family=FONT, color=INK, va="top")
        y -= 0.62
    fig.text(L / W, 0.30 / H,
             f"Projection: {sp['proj']}. Watershed traced from Terrain Tiles elevation (AWS Open Data) with the "
             "main rivers burned in; lengths follow a ~600 m grid and run short of published figures. Imagery: "
             "Copernicus Sentinel-2 L2A via Microsoft Planetary Computer. Rivers and coast: Natural Earth.",
             fontsize=7.4 * s, family=FONT, color=SOFT, va="bottom", wrap=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("key", choices=sorted(SHEETS))
    ap.add_argument("--print", action="store_true", help="print resolution: PDF + 300 dpi PNG")
    a = ap.parse_args()
    if a.print:
        print(sheet(a.key, OUT / "print" / f"watershed-{a.key}-24in.png", px_per_in=200, dpi=300,
                    formats=("pdf", "png")))
    else:
        print(sheet(a.key))
