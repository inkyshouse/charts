"""Hand-built, Inkscape-friendly SVG maps.

Everything is real vector and grouped into named Inkscape layers (Background,
Water, Graticule, Water lines, Land, Features, Coastline, Labels, Frame, Title,
Legend, Credit, Texture). Each feature is its own <path> labelled with its name,
labels are editable <text>, and effects are SVG filters you can tweak in
Inkscape's Filter Editor. `export` turns the SVG into PNG/PDF with the
Inkscape CLI.
"""
from __future__ import annotations

import html
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon
from shapely.ops import polylabel

from .render import MapSpec, prepare, _mix, _fmt

INK = "http://www.inkscape.org/namespaces/inkscape"
SODI = "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"


def _esc(s):
    return html.escape(str(s), quote=True)


def _lum(hex_):
    h = hex_.lstrip("#")[:6]
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _contrast(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def label_color(fill, pal):
    """Palette text colour if it reads on this fill (WCAG 4.5:1), else the best of page/black/white."""
    for c in (pal["text"], pal["background"]):
        if _contrast(c, fill) >= 4.5:
            return c
    return max((pal["text"], pal["background"], "#ffffff", "#111111"), key=lambda c: _contrast(c, fill))


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-") or "feature"


class Doc:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.defs, self.layers = [], []

    def layer(self, label, body, attrs=""):
        if body:
            lid = "layer-" + _slug(label)
            self.layers.append(f'<g inkscape:groupmode="layer" inkscape:label="{_esc(label)}" id="{lid}" {attrs}>\n'
                               + "\n".join(body) + "\n</g>")

    def render(self, title):
        return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
                f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="{INK}" xmlns:sodipodi="{SODI}" '
                f'width="{self.w:.0f}px" height="{self.h:.0f}px" viewBox="0 0 {self.w:.1f} {self.h:.1f}">\n'
                f"<title>{_esc(title)}</title>\n"
                f'<sodipodi:namedview inkscape:document-units="px"/>\n'
                "<defs>\n" + "\n".join(self.defs) + "\n</defs>\n" + "\n".join(self.layers) + "\n</svg>\n")


def svg_map(spec: MapSpec, out_path, labels=True, label_min_px=14, simplify_px=0.35):
    """Write an Inkscape-ready SVG of the map. Returns the path."""
    P = prepare(spec)
    pal, fx = P["pal"], P["fx"]
    minx, miny, maxx, maxy = P["bounds"]
    font = fx.get("font", "DejaVu Sans")
    label_font = fx.get("label_font", font)

    W = spec.width * 96.0
    margin = 0.03 * W
    head = (0.07 * W if spec.title else 0.02 * W) + (0.03 * W if spec.subtitle else 0)
    map_w = W - 2 * margin
    s = map_w / (maxx - minx)
    map_h = (maxy - miny) * s
    H = head + map_h + 0.045 * W
    ox, oy = margin, head
    tol = simplify_px / s  # simplify to a fraction of a pixel

    def xy(x, y):
        return ox + (x - minx) * s, oy + (maxy - y) * s

    def ring_d(coords):
        pts = np.asarray(coords)[:, :2]
        if len(pts) < 2:
            return ""
        X = ox + (pts[:, 0] - minx) * s
        Y = oy + (maxy - pts[:, 1]) * s
        return "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in zip(X, Y))

    def path_d(geom):
        if geom is None or geom.is_empty:
            return ""
        geom = geom.simplify(tol)
        t = geom.geom_type
        if t == "Polygon":
            return " ".join(ring_d(r.coords) + "Z" for r in [geom.exterior, *geom.interiors])
        if t in ("LineString", "LinearRing"):
            return ring_d(geom.coords)
        if hasattr(geom, "geoms"):
            return " ".join(path_d(g) for g in geom.geoms)
        return ""

    doc = Doc(W, H)
    frame = P["sphere"].iloc[0] if P["sphere"] is not None else P["view"]
    frame_d = path_d(frame)
    doc.defs.append(f'<clipPath id="map-frame"><path d="{frame_d}"/></clipPath>')

    # ---- filters (Inkscape-compatible primitives)
    shadow_c = fx.get("shadow_color", "#00000055")
    sc, so = shadow_c[:7], (int(shadow_c[7:9], 16) / 255 if len(shadow_c) == 9 else 0.35)
    off = 0.0025 * W
    doc.defs.append(
        f'<filter id="land-shadow" x="-5%" y="-5%" width="110%" height="110%" inkscape:label="Land shadow">'
        f'<feGaussianBlur in="SourceAlpha" stdDeviation="{off * 0.6:.2f}" result="blur"/>'
        f'<feOffset in="blur" dx="{off:.2f}" dy="{off:.2f}" result="offset"/>'
        f'<feFlood flood-color="{sc}" flood-opacity="{so:.2f}"/>'
        f'<feComposite in2="offset" operator="in" result="shadow"/>'
        f'<feMerge><feMergeNode in="shadow"/><feMergeNode in="SourceGraphic"/></feMerge></filter>')
    coast_c = pal.get("coast", pal["text"])
    doc.defs.append(
        f'<filter id="coast-glow" x="-5%" y="-5%" width="110%" height="110%" inkscape:label="Coastal glow">'
        f'<feMorphology in="SourceAlpha" operator="dilate" radius="{0.002 * W:.2f}" result="grow"/>'
        f'<feGaussianBlur in="grow" stdDeviation="{0.004 * W:.2f}" result="blur"/>'
        f'<feFlood flood-color="{coast_c[:7]}" flood-opacity="{fx.get("halo_opacity", 0.35)}"/>'
        f'<feComposite in2="blur" operator="in" result="glow"/>'
        f'<feMerge><feMergeNode in="glow"/><feMergeNode in="SourceGraphic"/></feMerge></filter>')
    doc.defs.append(f'<filter id="soft-blur" x="-10%" y="-10%" width="120%" height="120%" '
                    f'inkscape:label="Soft blur"><feGaussianBlur stdDeviation="{0.006 * W:.2f}"/></filter>')
    doc.defs.append(
        '<filter id="paper-grain" x="0" y="0" width="100%" height="100%" inkscape:label="Paper grain">'
        '<feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="3" seed="3" result="noise"/>'
        '<feColorMatrix in="noise" type="saturate" values="0"/></filter>')

    # ---- background + water
    doc.layer("Background", [f'<rect width="{W:.1f}" height="{H:.1f}" fill="{pal["background"]}"/>'])
    water = []
    if P["sphere"] is not None and fx.get("glow"):
        water.append(f'<path d="{frame_d}" fill="none" stroke="{pal["water"]}" stroke-width="{0.012 * W:.1f}" '
                     f'stroke-opacity="0.35" filter="url(#soft-blur)"/>')
    water.append(f'<path d="{frame_d}" fill="{pal["water"]}"/>')
    doc.layer("Water", water)

    clip = 'clip-path="url(#map-frame)"'
    if P["grat_p"] is not None and len(P["grat_p"]):
        g = P["grat_p"].geometry.union_all().intersection(frame)
        doc.layer("Graticule", [f'<path d="{path_d(g)}" fill="none" stroke="{pal.get("graticule", pal["border"])}" '
                                f'stroke-width="0.6" stroke-opacity="{fx.get("graticule_alpha", 0.8)}"/>'], clip)

    land_u = P["land_p"].geometry.buffer(0).union_all().intersection(P["view"].buffer(P["span"] * 0.05))
    n_lines = int(fx.get("water_lines", 0))
    if n_lines:
        rings = []
        for i in range(1, n_lines + 1):
            r = land_u.buffer(P["span"] * 0.0028 * i).boundary.intersection(frame)
            rings.append(f'<path d="{path_d(r)}" fill="none" stroke="{coast_c}" stroke-width="0.7" '
                         f'stroke-opacity="{0.45 * (1 - (i - 1) / n_lines):.2f}"/>')
        doc.layer("Water lines", rings, clip)

    # ---- land context (neighbours on regional maps)
    filt = ' filter="url(#coast-glow)"' if fx.get("water_lines") or fx.get("glow") or fx.get("halo_opacity") else ""
    if P["clip"] is not None:
        ctx = pal.get("context") or _mix(pal["land"], pal["water"], fx.get("context_mix", 0.55))
        doc.layer("Land (context)", [f'<path d="{path_d(land_u.intersection(frame))}" fill="{ctx}"{filt}/>'], clip)

    # ---- features
    feats = P["feats_p"].copy()
    key = P["key_field"]
    feats["_name"] = feats[key].astype(str)
    feats = feats.dissolve(by="_name", as_index=False, aggfunc="first")
    feats["geometry"] = feats.geometry.intersection(frame)
    feats = feats[~feats.geometry.is_empty]
    colors, legend = {}, []
    if spec.data:
        import mapclassify
        vals = feats["_value"]
        has = vals.notna()
        if spec.breaks:
            bins = list(spec.breaks)
            if bins[-1] < vals.max():
                bins.append(float(vals.max()))
            cls = mapclassify.UserDefined(vals[has], bins)
        else:
            cls = getattr(mapclassify, spec.scheme)(vals[has], k=spec.classes)
        ramp = pal["ramp"]
        cc = [ramp[i] for i in np.linspace(0, len(ramp) - 1, len(cls.bins)).round().astype(int)]
        for name, k in zip(feats.loc[has, "_name"], cls.yb):
            colors[name] = cc[k]
        lows = [vals[has].min()] + list(cls.bins[:-1])
        legend = [(c, f"{_fmt(lo)} – {_fmt(hi)}") for c, lo, hi in zip(cc, lows, cls.bins)]
        if (~has).any():
            legend.append((pal.get("nodata", "#d4d4d4"), "No data"))
        default = pal.get("nodata", "#d4d4d4")
    else:
        cats = pal.get("categorical") or pal["ramp"]
        for i, h in enumerate(spec.highlight):
            colors[h.lower()] = cats[i % len(cats)]
            legend.append((cats[i % len(cats)], h))
        default = pal["land"]

    paths = []
    lw = fx.get("border_width", 0.35) * 1.6
    for _, row in feats.iterrows():
        name = row["_name"]
        fill = colors.get(name, colors.get(name.lower(), default))
        val = f' data-value="{row["_value"]}"' if spec.data and row.get("_value") == row.get("_value") else ""
        paths.append(f'<path id="f-{_slug(name)}" inkscape:label="{_esc(name)}" d="{path_d(row.geometry)}" '
                     f'fill="{fill}"{val}/>')
    feat_filter = ' filter="url(#land-shadow)"' if fx.get("shadow") else (filt if P["clip"] is None else "")
    doc.layer("Features", [f'<g id="features" stroke="{pal["border"]}" stroke-width="{lw:.2f}" '
                           f'stroke-linejoin="round" fill-rule="evenodd"{feat_filter}>'] + paths + ["</g>"], clip)

    if fx.get("coastline", True) and pal.get("coast"):
        coast = land_u.boundary.intersection(frame).difference(frame.boundary.buffer(P["span"] * 0.002))
        doc.layer("Coastline", [f'<path d="{path_d(coast)}" fill="none" stroke="{coast_c}" '
                                f'stroke-width="{fx.get("coast_width", 0.5) * 1.6:.2f}" stroke-linejoin="round"/>'],
                  clip)

    # ---- labels: inside each feature's largest part, sized by area, with a halo
    if labels:
        out = []
        for _, row in feats.iterrows():
            g = row.geometry
            parts = list(g.geoms) if hasattr(g, "geoms") else [g]
            parts = [p for p in parts if isinstance(p, Polygon)]
            if not parts:
                continue
            big = max(parts, key=lambda p: p.area)
            area_px = big.area * s * s
            size = float(np.clip(0.11 * np.sqrt(area_px), 6.5, 22))
            name = row["_name"]
            text_w = 0.56 * size * len(name)
            bx0, by0, bx1, by1 = big.bounds
            if area_px < label_min_px ** 2 * 6:
                continue
            if text_w > (bx1 - bx0) * s * 1.35 or size * 1.1 > (by1 - by0) * s:
                continue
            pt = polylabel(big, tolerance=(bx1 - bx0) / 50)
            x, y = xy(pt.x, pt.y)
            fill = colors.get(name, colors.get(name.lower(), default))
            out.append(f'<text x="{x:.1f}" y="{y + size * 0.35:.1f}" font-size="{size:.1f}" '
                       f'inkscape:label="{_esc(name)} label" fill="{label_color(fill, pal)}" '
                       f'style="paint-order:stroke;stroke:{fill};stroke-width:{size * 0.22:.1f}px;'
                       f'stroke-linejoin:round">{_esc(name)}</text>')
        doc.layer("Labels", [f'<g font-family="{_esc(label_font)}" text-anchor="middle" '
                             f'letter-spacing="0.4">'] + out + ["</g>"], clip)

    if P["sphere"] is not None:
        doc.layer("Frame", [f'<path d="{frame_d}" fill="none" stroke="{coast_c}" stroke-width="1.2"/>'])

    # ---- title, legend, credit
    if spec.title:
        doc.layer("Title", [f'<text x="{margin:.1f}" y="{0.05 * W:.1f}" font-family="{_esc(font)}" '
                            f'font-size="{0.026 * W:.1f}" font-weight="bold" fill="{pal["text"]}">{_esc(spec.title)}</text>']
                  + ([f'<text x="{margin:.1f}" y="{0.083 * W:.1f}" font-family="{_esc(font)}" '
                      f'font-size="{0.0135 * W:.1f}" fill="{pal["text"]}" fill-opacity="0.8">{_esc(spec.subtitle)}</text>']
                     if spec.subtitle else []))
    if legend:
        fs = 0.011 * W
        lx, ly = margin + 0.015 * W, oy + map_h - (len(legend) + (1.6 if spec.data_label else 0.4)) * fs * 1.6
        items = []
        if spec.data_label:
            items.append(f'<text x="{lx:.1f}" y="{ly:.1f}" font-size="{fs * 1.1:.1f}" font-weight="bold">'
                         f'{_esc(spec.data_label)}</text>')
            ly += fs * 0.8
        for i, (c, lab) in enumerate(legend):
            yy = ly + i * fs * 1.6
            items.append(f'<rect x="{lx:.1f}" y="{yy:.1f}" width="{fs * 1.8:.1f}" height="{fs * 1.1:.1f}" '
                         f'fill="{c}" stroke="{pal["border"]}" stroke-width="0.5"/>')
            items.append(f'<text x="{lx + fs * 2.4:.1f}" y="{yy + fs * 0.95:.1f}" font-size="{fs:.1f}">{_esc(lab)}</text>')
        doc.layer("Legend", [f'<g font-family="{_esc(font)}" fill="{pal["text"]}">'] + items + ["</g>"])
    doc.layer("Credit", [f'<text x="{W - margin:.1f}" y="{H - 0.015 * W:.1f}" font-family="{_esc(font)}" '
                         f'font-size="{0.0085 * W:.1f}" fill="{pal["text"]}" fill-opacity="0.7" text-anchor="end">'
                         f'Projection: {_esc(P["label"])}  ·  Data: Natural Earth (world-atlas / us-atlas)</text>'])
    if fx.get("grain"):
        doc.layer("Texture", [f'<rect width="{W:.1f}" height="{H:.1f}" filter="url(#paper-grain)" '
                              f'opacity="{min(1.0, fx["grain"] * 3):.2f}" style="mix-blend-mode:multiply"/>'])

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc.render(spec.title or "map"), encoding="utf-8")
    return out_path


def export(svg_path, out_path, dpi=150):
    """Render an SVG to PNG / PDF / EPS with the Inkscape CLI (filters and text included)."""
    exe = shutil.which("inkscape")
    if not exe:
        raise RuntimeError("inkscape not found: apt-get install inkscape")
    out_path = Path(out_path)
    cmd = [exe, str(svg_path), f"--export-type={out_path.suffix.lstrip('.')}", f"--export-filename={out_path}"]
    if out_path.suffix.lower() == ".png":
        cmd.append(f"--export-dpi={dpi}")
    if out_path.suffix.lower() == ".pdf":
        cmd.append("--export-text-to-path")  # fonts survive on any machine
    r = subprocess.run(cmd, capture_output=True, text=True)
    if not out_path.exists():
        raise RuntimeError(f"inkscape export failed:\n{r.stderr[-2000:]}")
    return out_path
