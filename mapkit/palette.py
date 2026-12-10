"""Palette extraction and palette files.

A palette file (palettes/<name>.json) gives map *roles* a color:

    {
      "name": "...",
      "background": "#f4efe6",   # page / ocean-outside-globe
      "water":      "#c9dbe0",   # ocean inside the projection outline
      "land":       "#e8dcc4",   # default land fill
      "border":     "#ffffff",   # country / state outlines
      "coast":      "#7a6a55",   # coastline stroke (optional)
      "graticule":  "#d8cfbf",   # lat/lon grid (optional)
      "text":       "#3b3226",
      "ramp":       ["#...", ...],  # ordered colors for data (light -> dark)
      "categorical":["#...", ...],  # unordered colors for categories
      "source":     "where it came from"
    }

`extract_palette` pulls dominant colors from a sample image (k-means in
CIELAB so clusters match how people see color) and guesses roles.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image
from sklearn.cluster import KMeans

ROOT = Path(__file__).resolve().parent.parent
PALETTE_DIR = ROOT / "palettes"


# ---------- color space helpers (sRGB <-> CIELAB, D65) ----------

def _srgb_to_linear(c):
    c = np.asarray(c, dtype=float)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(c):
    c = np.clip(c, 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


_M = np.array([[0.4124564, 0.3575761, 0.1804375],
               [0.2126729, 0.7151522, 0.0721750],
               [0.0193339, 0.1191920, 0.9503041]])
_WHITE = np.array([0.95047, 1.0, 1.08883])


def rgb_to_lab(rgb):
    """rgb: (..., 3) floats in 0..1 -> Lab."""
    xyz = _srgb_to_linear(rgb) @ _M.T / _WHITE
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    L = 116 * f[..., 1] - 16
    a = 500 * (f[..., 0] - f[..., 1])
    b = 200 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def lab_to_rgb(lab):
    lab = np.asarray(lab, dtype=float)
    fy = (lab[..., 0] + 16) / 116
    fx = fy + lab[..., 1] / 500
    fz = fy - lab[..., 2] / 200
    f = np.stack([fx, fy, fz], axis=-1)
    xyz = np.where(f > 6 / 29, f ** 3, 3 * (6 / 29) ** 2 * (f - 4 / 29)) * _WHITE
    return _linear_to_srgb(xyz @ np.linalg.inv(_M).T)


def hex_to_rgb(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)]) / 255.0


def rgb_to_hex(rgb):
    r, g, b = (int(round(float(x) * 255)) for x in np.clip(rgb, 0, 1))
    return f"#{r:02x}{g:02x}{b:02x}"


# ---------- extraction ----------

def white_balance(px, white_pct=99.0, target=0.96):
    """White-patch correction for photographed maps: scale each channel so the
    brightest paper tones become neutral near-white (undoes warm/dim room light)."""
    ref = np.percentile(px, white_pct, axis=0)
    return np.clip(px * (target / np.maximum(ref, 1e-3)), 0, 1)


def dominant_colors(image_path, k=10, sample=60_000, seed=0, balance=False):
    """Return [(hex, share, (L, a, b)), ...] sorted by share, largest first.

    balance=True applies a white-patch correction first (use it for phone photos
    of printed maps; leave it off for scans and screenshots)."""
    from PIL import ImageOps
    img = ImageOps.exif_transpose(Image.open(image_path)).convert("RGB")
    img.thumbnail((600, 600))
    px = np.asarray(img, dtype=float).reshape(-1, 3) / 255.0
    if balance:
        px = white_balance(px)
    rng = np.random.default_rng(seed)
    if len(px) > sample:
        px = px[rng.choice(len(px), sample, replace=False)]
    lab = rgb_to_lab(px)
    km = KMeans(n_clusters=k, n_init=4, random_state=seed).fit(lab)
    counts = np.bincount(km.labels_, minlength=k) / len(lab)
    out = []
    for i in np.argsort(-counts):
        c = km.cluster_centers_[i]
        out.append((rgb_to_hex(lab_to_rgb(c)), float(counts[i]), tuple(map(float, c))))
    return out


def _chroma(lab):
    return float(np.hypot(lab[1], lab[2]))


def _is_blueish(lab):
    # negative b* (blue) or strongly cyan; hue angle between ~180 and ~300 degrees
    hue = np.degrees(np.arctan2(lab[2], lab[1])) % 360
    return _chroma(lab) > 6 and 170 <= hue <= 300


def build_ramp(colors_lab, n=7):
    """Interpolate an ordered (light -> dark) ramp through the given Lab anchors."""
    anchors = sorted(colors_lab, key=lambda c: -c[0])
    if len(anchors) == 1:
        L, a, b = anchors[0]
        anchors = [(min(97, L + 30), a * 0.3, b * 0.3), anchors[0], (max(15, L - 35), a, b)]
    anchors = np.array(anchors)
    t_anchor = np.linspace(0, 1, len(anchors))
    t = np.linspace(0, 1, n)
    lab = np.stack([np.interp(t, t_anchor, anchors[:, j]) for j in range(3)], axis=-1)
    return [rgb_to_hex(lab_to_rgb(c)) for c in lab]


def extract_palette(image_path, name=None, k=10, balance=False):
    """Guess map roles from a sample image. Always review the result by eye."""
    cols = dominant_colors(image_path, k=k, balance=balance)
    labs = [np.array(c[2]) for c in cols]
    hexes = [c[0] for c in cols]
    idx = list(range(len(cols)))

    # background: the most common color among the lightest/darkest third
    bg = max(idx, key=lambda i: cols[i][1])
    rest = [i for i in idx if i != bg]

    # water: most common blue-ish color, else the coolest remaining color
    blues = [i for i in rest if _is_blueish(labs[i])]
    water = blues[0] if blues else min(rest, key=lambda i: labs[i][2])
    rest = [i for i in rest if i != water]

    # land: most common remaining low/mid-chroma color
    land = max(rest, key=lambda i: cols[i][1] / (1 + _chroma(labs[i]) / 40))
    rest = [i for i in rest if i != land]

    bg_L = labs[bg][0]
    # text: highest contrast with background
    text = max(rest, key=lambda i: abs(labs[i][0] - bg_L))
    # border: lightest color if the map is light, else darkest
    border_hex = "#ffffff" if bg_L > 50 else "#1a1a1a"
    # coast: a darker version of water
    coast = rgb_to_hex(lab_to_rgb(labs[water] - np.array([30, 0, 0])))

    # data ramp + categorical: the most saturated colors
    vivid = sorted(rest, key=lambda i: -_chroma(labs[i]))
    ramp_src = [labs[i] for i in vivid[:3]] or [labs[land]]
    # keep the ramp in one hue family: anchor on the most saturated color
    lead = ramp_src[0]
    ramp = build_ramp([lead], n=7)
    categorical = [hexes[i] for i in vivid[:8]]

    return {
        "name": name or Path(image_path).stem,
        "background": hexes[bg],
        "water": hexes[water],
        "land": hexes[land],
        "border": border_hex,
        "coast": coast,
        "graticule": rgb_to_hex(lab_to_rgb(labs[bg] - np.array([8 if bg_L > 50 else -8, 0, 0]))),
        "text": hexes[text],
        "ramp": ramp,
        "categorical": categorical,
        "extracted": [{"hex": h, "share": round(s, 4)} for h, s, _ in cols],
        "source": f"extracted from {Path(image_path).name}",
    }


# ---------- palette files ----------

def load_palette(name_or_path):
    p = Path(name_or_path)
    if not p.suffix:
        p = PALETTE_DIR / f"{name_or_path}.json"
    return json.loads(p.read_text())


def save_palette(pal, path=None):
    path = Path(path or PALETTE_DIR / f"{pal['name']}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pal, indent=2) + "\n")
    return path


def list_palettes():
    return sorted(p.stem for p in PALETTE_DIR.glob("*.json"))


def swatch(pal, out_path):
    """Save a swatch card showing each role and the ramp."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    roles = [r for r in ("background", "water", "land", "border", "coast", "graticule", "text") if r in pal]
    rows = [("roles", [(r, pal[r]) for r in roles]),
            ("ramp", [(str(i), c) for i, c in enumerate(pal.get("ramp", []))]),
            ("categorical", [(str(i), c) for i, c in enumerate(pal.get("categorical", []))])]
    if "extracted" in pal:
        rows.append(("extracted", [(f"{e['share']:.0%}", e["hex"]) for e in pal["extracted"]]))
    rows = [r for r in rows if r[1]]
    width = max(len(r[1]) for r in rows)
    fig, axes = plt.subplots(len(rows), 1, figsize=(1.3 * width, 1.45 * len(rows) + 0.4))
    axes = np.atleast_1d(axes)
    fig.suptitle(pal["name"], x=0.02, ha="left", fontsize=13, fontweight="bold")
    for ax, (label, items) in zip(axes, rows):
        for j, (lab, c) in enumerate(items):
            ax.add_patch(plt.Rectangle((j, 0), 0.92, 1, color=c, ec="#00000022"))
            ax.text(j + 0.46, -0.15, f"{lab}\n{c}", ha="center", va="top", fontsize=7.5)
        ax.set_xlim(-0.05, width)
        ax.set_ylim(-0.75, 1.05)
        ax.set_title(label, loc="left", fontsize=9, color="#555")
        ax.axis("off")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    return out_path
