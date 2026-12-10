"""3D map scenes for Blender.

`export_scene` projects the map exactly like the 2D renderer, triangulates every
polygon (earcut, holes supported), extrudes it, and writes one .npz the Blender
script (blender/render_scene.py) turns into meshes. `render_3d` runs the whole
pipeline and adds the title, legend and credit around the rendered image.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import numpy as np
import mapbox_earcut as earcut

from .render import MapSpec, prepare, _mix, _fmt

ROOT = Path(__file__).resolve().parent.parent
BLENDER_PY = os.environ.get("MAPKIT_BLENDER_PYTHON", "/opt/bpy-venv/bin/python")
SCENE_SIZE = 10.0  # longest side of the map in Blender units


class MeshBuilder:
    """Accumulates extruded polygons into one mesh with per-face materials."""

    def __init__(self):
        self.verts, self.faces, self.face_mat = [], [], []
        self.n = 0

    def add_polygon(self, poly, z0, z1, mat, walls=True):
        rings = [np.asarray(poly.exterior.coords)[:-1, :2]] + \
                [np.asarray(r.coords)[:-1, :2] for r in poly.interiors]
        rings = [r for r in rings if len(r) >= 3]
        if not rings:
            return
        pts = np.vstack(rings)
        ends = np.cumsum([len(r) for r in rings]).astype(np.uint32)
        tris = earcut.triangulate_float64(pts.astype(np.float64), ends).reshape(-1, 3)
        if not len(tris):
            return
        # make every top triangle face up (+z)
        a, b, c = pts[tris[:, 0]], pts[tris[:, 1]], pts[tris[:, 2]]
        cross = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
        tris[cross < 0] = tris[cross < 0][:, ::-1]
        m = len(pts)
        top = np.column_stack([pts, np.full(m, z1)])
        base = self.n
        if walls and z1 > z0:
            bot = np.column_stack([pts, np.full(m, z0)])
            self.verts += [top, bot]
            self.faces.append(tris + base)
            self.faces.append(tris[:, ::-1] + base + m)
            start = 0
            for end in ends:
                idx = np.arange(start, end)
                nxt = np.roll(idx, -1)
                # quads split into two triangles; Blender recalculates normals
                q1 = np.column_stack([idx, nxt, nxt + m])
                q2 = np.column_stack([idx, nxt + m, idx + m])
                self.faces += [q1 + base, q2 + base]
                start = end
            nf = 2 * len(tris) + 2 * m
            self.n += 2 * m
        else:
            self.verts.append(top)
            self.faces.append(tris + base)
            nf = len(tris)
            self.n += m
        self.face_mat.append(np.full(nf, mat, dtype=np.int32))

    def add_geometry(self, geom, z0, z1, mat, walls=True):
        if geom is None or geom.is_empty:
            return
        if geom.geom_type == "Polygon":
            self.add_polygon(geom, z0, z1, mat, walls)
        elif hasattr(geom, "geoms"):
            for g in geom.geoms:
                self.add_geometry(g, z0, z1, mat, walls)

    def arrays(self):
        if not self.verts:
            return np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros(0, np.int32)
        return (np.vstack(self.verts).astype(np.float32), np.vstack(self.faces).astype(np.int64),
                np.concatenate(self.face_mat))


def export_scene(spec: MapSpec, out_npz, land_height=0.06, max_height=1.2, simplify=0.0004, gap=0.0007):
    """Write the 3D scene. Heights are in scene units (map's long side = 10).

    With --data, feature height is proportional to the value (zero at the base),
    so taller always means more; colors follow the same classes as the 2D map.
    """
    P = prepare(spec)
    pal, fx = P["pal"], P["fx"]
    minx, miny, maxx, maxy = P["bounds"]
    cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
    scale = SCENE_SIZE / max(maxx - minx, maxy - miny)
    tol = P["span"] * simplify

    def norm(g):
        from shapely.affinity import affine_transform
        return affine_transform(g, [scale, 0, 0, scale, -cx * scale, -cy * scale])

    frame = P["sphere"].iloc[0] if P["sphere"] is not None else P["view"]
    frame_n = norm(frame)

    materials, legend = [], []

    def mat(color):
        if color not in materials:
            materials.append(color)
        return materials.index(color)

    # water + (world maps) paper around the globe
    water = MeshBuilder()
    water.add_geometry(frame_n, 0, 0, mat(pal["water"]), walls=False)

    # context land (regional maps): neighbours, slightly lower than the features
    land = MeshBuilder()
    feats = P["feats_p"].copy()
    # shrink each feature a hair so borders read as grooves between pieces
    feats["geometry"] = feats.geometry.simplify(tol).buffer(-P["span"] * gap).intersection(frame)
    feats = feats[~feats.geometry.is_empty]
    if P["clip"] is not None:
        ctx_color = pal.get("context") or _mix(pal["land"], pal["water"], fx.get("context_mix", 0.55))
        ctx = P["land_p"].geometry.buffer(0).union_all().simplify(tol).intersection(frame)
        ctx = ctx.difference(feats.geometry.union_all().buffer(tol))
        land.add_geometry(norm(ctx), 0, land_height * 0.6, mat(ctx_color))

    # features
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
        nb = len(cls.bins)
        ramp = pal["ramp"]
        colors = [ramp[i] for i in np.linspace(0, len(ramp) - 1, nb).round().astype(int)]
        vmax = float(vals[has].max())
        for (_, row), k in zip(feats[has].iterrows(), cls.yb):
            h = land_height + max_height * float(row["_value"]) / vmax
            land.add_geometry(norm(row.geometry), 0, h, mat(colors[k]))
        nod = pal.get("nodata", "#d4d4d4")
        for g in feats[~has].geometry:
            land.add_geometry(norm(g), 0, land_height, mat(nod))
        lows = [vals[has].min()] + list(cls.bins[:-1])
        legend = [(c, f"{_fmt(lo)} – {_fmt(hi)}") for c, lo, hi in zip(colors, lows, cls.bins)]
        if (~has).any():
            legend.append((nod, "No data"))
    else:
        cats = pal.get("categorical") or pal["ramp"]
        want = {h.lower(): i for i, h in enumerate(spec.highlight)}
        for _, row in feats.iterrows():
            i = want.get(str(row[P["key_field"]]).lower())
            if i is None:
                land.add_geometry(norm(row.geometry), 0, land_height, mat(pal["land"]))
            else:
                land.add_geometry(norm(row.geometry), 0, land_height * 1.8, mat(cats[i % len(cats)]))
                entry = (cats[i % len(cats)], spec.highlight[i])
                if entry not in legend:
                    legend.append(entry)

    if spec.highlight and not spec.data:
        legend.sort(key=lambda e: spec.highlight.index(e[1]))
    wv, wf, wm = water.arrays()
    lv, lf, lm = land.arrays()
    w, h = (maxx - minx) * scale, (maxy - miny) * scale
    meta = {
        "materials": materials,
        "background": pal["background"],
        "border": pal["border"],
        "extent": [w, h],
        "is_world": P["sphere"] is not None,
        "legend": legend,
        "projection": P["label"],
        "effects": fx,
    }
    np.savez_compressed(out_npz, water_v=wv, water_f=wf, water_m=wm, land_v=lv, land_f=lf, land_m=lm,
                        meta=np.array(json.dumps(meta)))
    return out_npz, meta


def render_3d(spec: MapSpec, out_path, tilt=0.0, azimuth=0.0, samples=64, width_px=2400,
              land_height=0.06, max_height=1.2, sun=(-45, 50), keep_scene=False):
    """Export the scene, render it in Blender, then add title/legend/credit."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    npz = out_path.with_suffix(".scene.npz")
    raw = out_path.with_suffix(".raw.png")
    _, meta = export_scene(spec, npz, land_height=land_height, max_height=max_height)
    cmd = [BLENDER_PY, str(ROOT / "blender" / "render_scene.py"), str(npz), str(raw),
           "--tilt", str(tilt), "--azimuth", str(azimuth), "--samples", str(samples),
           "--width", str(width_px), "--sun-azimuth", str(sun[0]), "--sun-elevation", str(sun[1])]
    if keep_scene:
        cmd += ["--blend", str(out_path.with_suffix(".blend"))]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not raw.exists():
        raise RuntimeError(f"Blender failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
    _compose(raw, out_path, meta, spec, tilt)
    raw.unlink()
    if not keep_scene:
        npz.unlink()
    return out_path


def _compose(raw, out_path, meta, spec, tilt=0.0):
    """Put the render on a page with title, legend and credit (matplotlib, same look as 2D)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    from .palette import load_palette

    pal = load_palette(spec.palette)
    font = pal.get("effects", {}).get("font", "DejaVu Sans")
    img = plt.imread(raw)
    ih, iw = img.shape[:2]
    # use the render's own page colour so the image edge is invisible
    from matplotlib.colors import to_hex
    page = to_hex(img[2, 2, :3])
    W = spec.width
    top = (0.55 if spec.title else 0.2) + (0.35 if spec.subtitle else 0)
    H = W * ih / iw + top + 0.45
    fig = plt.figure(figsize=(W, H), facecolor=page)
    ax = fig.add_axes([0, 0.4 / H, 1, (W * ih / iw) / H])
    ax.imshow(img)
    ax.set_axis_off()
    if spec.title:
        fig.text(0.03, 1 - 0.38 / H, spec.title, color=pal["text"], fontsize=20, fontweight="bold",
                 va="center", family=font)
    if spec.subtitle:
        fig.text(0.03, 1 - 0.72 / H, spec.subtitle, color=pal["text"], fontsize=11, va="center",
                 alpha=0.8, family=font)
    if meta["legend"]:
        handles = [Patch(color=c, label=l) for c, l in meta["legend"]]
        title = spec.data_label + ("\nheight ∝ value" if spec.data else "")
        leg = ax.legend(handles=handles, title=title or None, loc="upper left" if tilt > 15 else "lower left",
                        frameon=True, fontsize=8, title_fontsize=9, labelcolor=pal["text"], facecolor=page,
                        edgecolor="none", framealpha=0.85)
        if leg.get_title():
            leg.get_title().set_color(pal["text"])
    fig.text(0.98, 0.12 / H, f"Projection: {meta['projection']}  ·  Data: Natural Earth (world-atlas / us-atlas)"
             "  ·  Rendered in Blender", color=pal["text"], fontsize=7, ha="right", va="bottom", alpha=0.7,
             family=font)
    fig.savefig(out_path, dpi=iw / W, facecolor=page)
    plt.close(fig)
