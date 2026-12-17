"""A close satellite sheet of an estuary's marshes: one clear Sentinel-2 scene at 10 m, taken near low
water so the mudflats and creeks show.

    python -m mapkit.marsh thames-marshes            # out/marsh-thames-marshes.png
    python -m mapkit.marsh thames-marshes --print    # out/print/marsh-thames-marshes-24in.pdf / .png

The scene is chosen by ranking clear, full-coverage scenes by how little of the frame is water (the
lowest tide); its bands are cached in data/landsat/ the first time.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import patheffects as pe
from matplotlib.patches import Rectangle
from pyproj import CRS, Transformer

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
CACHE = ROOT / "data" / "landsat"
PAPER, INK, SOFT = "#f6f6ef", "#26332a", "#5d6b5f"
FONT = "Liberation Serif"

SHEETS = {
    "thames-marshes": dict(
        title="THE THAMES MARSHES", sub="The estuary from Gravesend to the sea, at low water",
        tag="Delta Series · Estuary", crs=27700, bbox=(0.30, 51.33, 0.98, 51.60),
        scene="S2A_MSIL2A_20230707T105621_R094_T30UYC_20230707T183211", date="7 July 2023",
        basin="thames", proj="British National Grid",
        places=[  # (name, lon, lat, kind)  kind: town, marsh, water, island, port
            ("Gravesend", 0.370, 51.441, "town"), ("Southend-on-Sea", 0.714, 51.540, "town"),
            ("Rochester", 0.504, 51.388, "town"), ("Chatham", 0.529, 51.375, "town"),
            ("Gillingham", 0.548, 51.389, "town"), ("Sheerness", 0.763, 51.440, "town"),
            ("Canvey Island", 0.585, 51.522, "island"), ("Isle of Grain", 0.700, 51.455, "island"),
            ("Isle of Sheppey", 0.860, 51.405, "island"), ("Hoo Peninsula", 0.560, 51.440, "island"),
            ("Cliffe Marshes", 0.470, 51.478, "marsh"), ("Higham Marshes", 0.430, 51.455, "marsh"),
            ("Allhallows Marshes", 0.640, 51.475, "marsh"), ("Elmley Marshes", 0.800, 51.380, "marsh"),
            ("Mucking Flats", 0.445, 51.493, "marsh"), ("Two Tree Island", 0.628, 51.538, "marsh"),
            ("Yantlet Flats", 0.700, 51.490, "marsh"), ("Medway saltings", 0.610, 51.410, "marsh"),
            ("London Gateway", 0.470, 51.505, "port"),
            ("River Thames", 0.535, 51.488, "water"), ("River Medway", 0.660, 51.430, "water"),
            ("The Swale", 0.740, 51.370, "water"), ("Benfleet Creek", 0.560, 51.540, "water"),
            ("Thames Estuary", 0.850, 51.510, "water"),
        ],
        key=[("#5c7a3a", "Grazing marsh and pasture"), ("#7f8f6a", "Salt marsh (saltings)"),
             ("#b49c7c", "Mudflat exposed at low water"), ("#7c9b8a", "Silt-laden tidal water"),
             ("#c9a77a", "Arable after harvest"), ("#c8c6bf", "Docks, towns and industry")],
    ),
}


def _scene(key, sp, ext, shape):
    """Bands of the chosen scene on the sheet grid (cached)."""
    h, w = shape
    f = CACHE / f"marsh_{key}_{w}x{h}.npz"
    if f.exists():
        z = np.load(f)
        return {k: z[k].astype(np.float32) for k in z.files}
    from rasterio.enums import Resampling
    from rasterio.transform import from_bounds
    from .landsat import _warp
    from .sources import search, token
    items = search("sentinel-2-l2a", sp["bbox"], "2019-01-01/2025-12-31", None, {"eo:cloud_cover": {"lt": 3}},
                   sortkey=lambda f: f["properties"]["eo:cloud_cover"])
    it = [i for i in items if i["id"] == sp["scene"]][0]
    x0, x1, y0, y1 = ext
    tf = from_bounds(x0, y0, x1, y1, w, h)
    tok = token("sentinel-2-l2a")
    crs = CRS.from_epsg(sp["crs"]).to_wkt()
    out = {}
    for b in ("B02", "B03", "B04", "B08"):
        a = _warp(it["assets"][b], tok, crs, tf, (h, w), Resampling.bilinear).astype(np.float32)
        out[b] = (a - 1000) / 10000
    CACHE.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(f, **{k: v.astype(np.float16) for k, v in out.items()})
    return out


def _natural(B):
    """Natural colour, stretched gently with a soft shoulder so marsh greens and mud browns separate."""
    def st(a, lo, hi):
        x = np.clip((a - lo) / (hi - lo), 0, None)
        return np.clip(1 - np.exp(-1.9 * x), 0, 1) / (1 - np.exp(-1.9))
    rgb = np.dstack([st(B["B04"], 0.0, 0.17), st(B["B03"], 0.012, 0.16), st(B["B02"], 0.025, 0.15)])
    rgb = np.nan_to_num(rgb)
    g = rgb.mean(axis=2, keepdims=True)
    rgb = g + 0.78 * (rgb - g)                     # ease the saturation: an aerial, not a poster
    rgb[..., 2] += 0.025                           # and the yellow cast of the stretch
    return np.clip(rgb, 0, 1) ** 1.08


def sheet(key, out=None, width_in=24.0, px_per_in=100, dpi=75, formats=("png",)):
    sp = SHEETS[key]
    crs = CRS.from_epsg(sp["crs"])
    fw = Transformer.from_crs(4326, crs, always_xy=True)
    lo0, la0, lo1, la1 = sp["bbox"]
    x0, y0 = fw.transform(lo0, la0)
    x1, y1 = fw.transform(lo1, la1)
    ext = (x0, x1, y0, y1)
    L = R = 0.9
    TOP, BOT = 1.9, 2.6
    mw = width_in - L - R
    mh = mw * (y1 - y0) / (x1 - x0)
    W, H = width_in, TOP + mh + BOT
    gw, gh = int(mw * px_per_in), int(mh * px_per_in)
    B = _scene(key, sp, ext, (gh, gw))
    img = _natural(B)
    s = W / 24.0
    per_in = (x1 - x0) / mw

    fig = plt.figure(figsize=(W, H), dpi=dpi, facecolor=PAPER)
    ax = fig.add_axes([L / W, BOT / H, mw / W, mh / H])
    ax.imshow(img, extent=ext, interpolation="lanczos")
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_axis_off()
    fig.add_artist(Rectangle((L / W, BOT / H), mw / W, mh / H, transform=fig.transFigure, fill=False, ec=INK,
                             lw=1.0 * s))

    # labels: dark halo on the image so they read over mud and marsh alike
    halo = [pe.withStroke(linewidth=2.4 * s, foreground="#1b231d", alpha=0.75)]
    style = dict(town=dict(size=11, color="#fbf7ea", weight="bold", style="normal", dot=True),
                 port=dict(size=9.5, color="#f1ece0", weight="normal", style="normal", dot=False),
                 island=dict(size=12, color="#fbf7ea", weight="normal", style="normal", dot=False, caps=True),
                 marsh=dict(size=10, color="#e9f2cf", weight="normal", style="italic", dot=False),
                 water=dict(size=11, color="#d6eef2", weight="normal", style="italic", dot=False))
    for name, lon, lat, kind in sp["places"]:
        st_ = style[kind]
        x, y = fw.transform(lon, lat)
        if not (x0 < x < x1 and y0 < y < y1):
            continue
        txt = name.upper() if st_.get("caps") else name
        if st_["dot"]:
            ax.plot(x, y, "o", ms=3.2 * s, mfc="#fbf7ea", mec="#1b231d", mew=0.8 * s, zorder=5)
            ax.text(x + 0.06 * per_in, y + 0.04 * per_in, txt, fontsize=st_["size"] * s, family=FONT,
                    color=st_["color"], weight=st_["weight"], zorder=6, path_effects=halo)
        else:
            ax.text(x, y, txt, fontsize=st_["size"] * s, family=FONT, color=st_["color"], style=st_["style"],
                    weight=st_["weight"], ha="center", va="center", zorder=6, path_effects=halo,
                    **({"fontstretch": "expanded"} if st_.get("caps") else {}))

    # title band
    fig.text(L / W, 1 - 0.62 / H, sp["title"], fontsize=38 * s, family=FONT, weight="bold", color=INK, va="top")
    fig.text(L / W, 1 - 1.28 / H, sp["sub"], fontsize=15 * s, family=FONT, style="italic", color=SOFT, va="top")
    fig.text(1 - R / W, 1 - 0.70 / H, sp["tag"].upper(), fontsize=10 * s, family=FONT, color=SOFT, ha="right",
             va="top")
    fig.text(1 - R / W, 1 - 1.05 / H, f"Sentinel-2, {sp['date']}, 10 m", fontsize=14 * s, family=FONT,
             color=INK, ha="right", va="top")

    # key
    top = BOT - 0.45
    fig.text(L / W, top / H, "READING THE COLOURS", fontsize=10 * s, family=FONT, weight="bold", color=INK,
             va="top")
    for i, (c, t) in enumerate(sp["key"]):
        cx, cy = L + (i % 3) * 3.3, top - 0.55 - (i // 3) * 0.42
        fig.add_artist(Rectangle((cx / W, (cy - 0.13) / H), 0.42 / W, 0.26 / H, transform=fig.transFigure,
                                 fc=c, ec=INK, lw=0.4 * s))
        fig.text((cx + 0.55) / W, cy / H, t, fontsize=9 * s, family=FONT, color=INK, va="center")
    fig.text(L / W, (top - 1.45) / H, "Natural colour from one cloud-free scene, chosen from 300 clear scenes "
             "since 2019 as the one with the most mud exposed. Colours are the key's best reading, not a "
             "classification.", fontsize=8 * s, family=FONT, style="italic", color=SOFT, va="top")

    # scale bar: miles over kilometres
    sx = W - R - 9.2
    _scale(fig, W, H, sx, top - 0.55, per_in, s)

    # locator: the whole watershed with this sheet boxed
    if sp.get("basin"):
        _locator(fig, W, H, W - R - 2.6, BOT - 2.35, 2.6, 1.95, sp, ext, crs, s)

    fig.text(L / W, 0.30 / H, f"Projection: {sp['proj']}. Imagery: Copernicus Sentinel-2 L2A (modified "
             "Copernicus Sentinel data) via Microsoft Planetary Computer. Place positions approximate.",
             fontsize=7.4 * s, family=FONT, color=SOFT, va="bottom")
    out = Path(out or OUT / f"marsh-{key}.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    paths = []
    for fmt in formats:
        p = out.with_suffix("." + fmt)
        fig.savefig(p, dpi=dpi, facecolor=PAPER)
        paths.append(p)
    plt.close(fig)
    return paths


def _scale(fig, W, H, x, y, per_in, s):
    for units, metres, ticks, dy in (("miles", 1609.344, (0, 1, 2, 3, 4, 5), 0.0), ("km", 1000.0, (0, 2, 4, 6, 8),
                                                                                     -0.55)):
        span = ticks[-1] * metres / per_in
        for i in range(len(ticks) - 1):
            a = x + ticks[i] * metres / per_in
            b = x + ticks[i + 1] * metres / per_in
            fig.add_artist(Rectangle((a / W, (y + dy - 0.06) / H), (b - a) / W, 0.12 / H, transform=fig.transFigure,
                                     fc=INK if i % 2 == 0 else PAPER, ec=INK, lw=0.5 * s))
        for t in ticks:
            fig.text((x + t * metres / per_in) / W, (y + dy + 0.12) / H, str(t), fontsize=8 * s, family=FONT,
                     color=INK, ha="center", va="bottom")
        fig.text((x + span + 0.15) / W, (y + dy) / H, units, fontsize=8.5 * s, family=FONT, color=SOFT,
                 va="center")


def _locator(fig, W, H, x, y, w, h, sp, ext, crs, s):
    from shapely.geometry import shape
    from shapely.ops import transform as stf
    from .basin import basin
    b = basin(sp["basin"])
    fw = Transformer.from_crs(4326, crs, always_xy=True)
    o = stf(fw.transform, shape(b["outline"]))
    ax = fig.add_axes([x / W, y / H, w / W, h / H])
    for p in getattr(o, "geoms", [o]):
        xs, ys = p.exterior.xy
        ax.fill(xs, ys, fc="#b9cca3", ec="#3a5b3c", lw=0.7 * s)
    for st in b["streams"]:
        ll = np.asarray(st["lonlat"])
        xs, ys = fw.transform(ll[:, 0], ll[:, 1])
        ax.plot(xs, ys, color="#3f6a78", lw=0.25 * s + 1.2 * s * np.sqrt(st["km2"] / b["area_km2"]))
    x0, x1, y0, y1 = ext
    ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, fill=False, ec="#8c3b2e", lw=1.2 * s))
    ax.set_aspect("equal")
    ax.set_axis_off()
    ax.set_title(f"The {b['name']} watershed", fontsize=8.5 * s, family=FONT, style="italic", color=SOFT)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("key", choices=sorted(SHEETS))
    ap.add_argument("--print", action="store_true")
    a = ap.parse_args()
    if a.print:
        print(sheet(a.key, OUT / "print" / f"marsh-{a.key}-24in.png", px_per_in=200, dpi=300,
                    formats=("pdf", "png")))
    else:
        print(sheet(a.key))
