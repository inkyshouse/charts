#!/usr/bin/python3.12
"""Render a styled map with QGIS (PyQGIS, headless) from a mapkit palette.

Run with the system Python that has PyQGIS:

    QT_QPA_PLATFORM=offscreen /usr/bin/python3.12 qgis/render_qgis.py \
        --palette atlas --region world --title "The World" -o out/world-qgis.png

Outputs the image (PNG, or PDF/SVG by extension) and, next to it, a QGIS
project (.qgz) you can open in QGIS Desktop to keep editing.

Needs data/basemap.gpkg: build it once with `python -m mapkit prep`.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# QGIS tries to embed georeferencing in PNGs, which GDAL's PNG driver can't do; silence that notice
os.environ.setdefault("CPL_LOG", os.devnull)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from mapkit.catalog import (PROJECTIONS, REGIONS, LAYER_FILES, BASEMAP_GPKG,  # noqa: E402
                            US_TERRITORIES, US_TERRITORY_FIPS)

from qgis.core import (  # noqa: E402
    QgsApplication, QgsProject, QgsVectorLayer, QgsFeature, QgsGeometry, QgsPointXY,
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsRectangle, QgsField,
    QgsFillSymbol, QgsLineSymbol, QgsSingleSymbolRenderer, QgsGraduatedSymbolRenderer,
    QgsCategorizedSymbolRenderer, QgsRendererCategory, QgsGradientColorRamp, QgsGradientStop,
    QgsClassificationJenks, QgsClassificationQuantile, QgsClassificationEqualInterval,
    QgsEffectStack, QgsDrawSourceEffect, QgsDropShadowEffect, QgsOuterGlowEffect,
    QgsInnerGlowEffect, QgsPrintLayout, QgsLayoutItemMap, QgsLayoutItemLabel,
    QgsLayoutItemLegend, QgsLayoutPoint, QgsLayoutSize, QgsUnitTypes, QgsLayoutExporter,
    QgsTextFormat, QgsLegendStyle,
)
from qgis.PyQt.QtCore import QVariant  # noqa: E402
from qgis.PyQt.QtGui import QColor, QFont  # noqa: E402

GPKG = ROOT / "data" / BASEMAP_GPKG


def qcolor(hex_, alpha=None):
    c = QColor(hex_[:7])
    if len(hex_) == 9:
        c.setAlpha(int(hex_[7:9], 16))
    if alpha is not None:
        c.setAlphaF(alpha)
    return c


def crs_for(name, lon0, lat0):
    tmpl, label = PROJECTIONS.get(name, (name, name))
    s = tmpl.format(lon0=lon0, lat0=lat0)
    crs = QgsCoordinateReferenceSystem(s) if s.startswith("EPSG:") else QgsCoordinateReferenceSystem.fromProj(s)
    if not crs.isValid():
        sys.exit(f"invalid projection: {s}")
    return crs, label


def open_layer(source, name):
    if source in LAYER_FILES:
        lyr = QgsVectorLayer(f"{GPKG}|layername={source}", name, "ogr")
    else:
        path, _, sub = source.partition("|")
        uri = f"{path}|layername={sub}" if sub else path
        lyr = QgsVectorLayer(uri, name, "ogr")
    if not lyr.isValid():
        sys.exit(f"could not open layer {source!r}")
    return lyr


def _ang_dist(lon1, lat1, lon2, lat2):
    import math
    p1, p2 = math.radians(lat1), math.radians(lat2)
    c = math.sin(p1) * math.sin(p2) + math.cos(p1) * math.cos(p2) * math.cos(math.radians(lon2 - lon1))
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def near_parts(g, center, max_deg=100):
    """Keep only the parts of a lon/lat geometry within max_deg of center (lon, lat)."""
    parts = g.asGeometryCollection() if g.isMultipart() else [g]
    keep = []
    for part in parts:
        pt = part.pointOnSurface().asPoint()
        if _ang_dist(center[0], center[1], pt.x(), pt.y()) <= max_deg:
            keep.append(part)
    if not keep:
        return QgsGeometry()
    return QgsGeometry.collectGeometry(keep)


def proj_center(crs):
    """(lon_0, lat_0) of a projected CRS, from its PROJ string."""
    vals = {}
    for tok in crs.toProj().split():
        if tok.startswith(("+lon_0=", "+lat_0=")):
            k, v = tok[1:].split("=")
            vals[k] = float(v)
    return vals.get("lon_0", 0.0), vals.get("lat_0", 0.0)


def memory_copy(src, name, keep=None, extra_field=None, values=None, key="name", clip_geom=None, center=None):
    """Copy features into a memory layer, optionally filtering, clipping and adding a value field."""
    gtype = "MultiPolygon" if src.geometryType() == 2 else "MultiLineString"
    mem = QgsVectorLayer(f"{gtype}?crs={src.crs().authid() or 'EPSG:4326'}", name, "memory")
    pr = mem.dataProvider()
    fields = src.fields().toList()
    if extra_field:
        fields.append(QgsField(extra_field, QVariant.Double))
    pr.addAttributes(fields)
    mem.updateFields()
    feats = []
    for f in src.getFeatures():
        if keep and not keep(f):
            continue
        g = f.geometry()
        if center is not None:
            g = near_parts(g, center)
            if g.isEmpty():
                continue
        if clip_geom is not None:
            g = g.intersection(clip_geom)
            if g.isEmpty():
                continue
        nf = QgsFeature(mem.fields())
        attrs = list(f.attributes())
        if extra_field:
            v = values.get(str(f[key]).lower()) if values else None
            attrs.append(v)
        nf.setAttributes(attrs)
        nf.setGeometry(g)
        feats.append(nf)
    pr.addFeatures(feats)
    mem.updateExtents()
    return mem


def sphere_layer(lon0, n=361):
    lo, hi = lon0 - 180 + 1e-6, lon0 + 180 - 1e-6
    pts = ([QgsPointXY(lo, -90 + 180 * i / n) for i in range(n + 1)]
           + [QgsPointXY(lo + (hi - lo) * i / n, 90) for i in range(n + 1)]
           + [QgsPointXY(hi, 90 - 180 * i / n) for i in range(n + 1)]
           + [QgsPointXY(hi - (hi - lo) * i / n, -90) for i in range(n + 1)])
    lyr = QgsVectorLayer("Polygon?crs=EPSG:4326", "sphere", "memory")
    f = QgsFeature()
    f.setGeometry(QgsGeometry.fromPolygonXY([pts]))
    lyr.dataProvider().addFeatures([f])
    lyr.updateExtents()
    return lyr


def graticule_layer(step, lon0, bbox=None):
    x0, y0, x1, y1 = bbox or (-180, -90, 180, 90)
    lyr = QgsVectorLayer("LineString?crs=EPSG:4326", "graticule", "memory")
    feats = []
    cut = ((lon0 + 360) % 360) - 180 if lon0 else None
    for lon in range(-180, 181, step):
        if x0 <= lon <= x1 and (cut is None or abs(lon - cut) > 0.01):
            f = QgsFeature()
            f.setGeometry(QgsGeometry.fromPolylineXY(
                [QgsPointXY(lon, max(y0, -85) + i * (min(y1, 85) - max(y0, -85)) / 100) for i in range(101)]))
            feats.append(f)
    for lat in range(-90 + step, 90, step):
        if y0 <= lat <= y1:
            f = QgsFeature()
            f.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(x0 + i * (x1 - x0) / 360, lat) for i in range(361)]))
            feats.append(f)
    lyr.dataProvider().addFeatures(feats)
    lyr.updateExtents()
    return lyr


def keep_geometry(lon0):
    """Everything except a thin sliver at the antimeridian of lon0 (avoids smears)."""
    if not lon0:
        return None
    m = ((lon0 + 180 + 180) % 360) - 180
    a = QgsGeometry.fromRect(QgsRectangle(-180, -90, m - 0.01, 90))
    b = QgsGeometry.fromRect(QgsRectangle(m + 0.01, -90, 180, 90))
    return a.combine(b)


def effects(fx, pal):
    stack = QgsEffectStack()
    if fx.get("shadow"):
        sh = QgsDropShadowEffect()
        sh.setColor(qcolor(fx.get("shadow_color", "#00000055")))
        sh.setOffsetDistance(fx.get("shadow_mm", 0.6))
        sh.setBlurLevel(2)
        stack.appendEffect(sh)
    if fx.get("water_lines") or fx.get("glow"):
        # soft coastal halo bleeding into the water: QGIS's answer to vintage water lines
        og = QgsOuterGlowEffect()
        og.setColor(qcolor(pal.get("coast", pal["text"])))
        og.setSpread(fx.get("halo_mm", 2.5))
        og.setBlurLevel(3)
        og.setOpacity(fx.get("halo_opacity", 0.45))
        stack.appendEffect(og)
    stack.appendEffect(QgsDrawSourceEffect())
    if fx.get("inner_glow"):
        ig = QgsInnerGlowEffect()
        ig.setColor(qcolor(fx["inner_glow"]))
        ig.setSpread(1.5)
        ig.setBlurLevel(3)
        stack.appendEffect(ig)
    return stack


def ramp_from(colors):
    n = len(colors)
    stops = [QgsGradientStop(i / (n - 1), qcolor(c)) for i, c in enumerate(colors[1:-1], start=1)]
    return QgsGradientColorRamp(qcolor(colors[0]), qcolor(colors[-1]), False, stops)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--palette", default="atlas")
    ap.add_argument("--region", default="world", choices=list(REGIONS) + ["fit"])
    ap.add_argument("--projection")
    ap.add_argument("--lon0", type=float, default=0)
    ap.add_argument("--lat0", type=float, default=20)
    ap.add_argument("--layer")
    ap.add_argument("--key", default="name")
    ap.add_argument("--title")
    ap.add_argument("--subtitle")
    ap.add_argument("--highlight", nargs="*", default=[])
    ap.add_argument("--data", help="CSV: key,value")
    ap.add_argument("--data-label", default="")
    ap.add_argument("--classes", type=int, default=5)
    ap.add_argument("--scheme", default="jenks", choices=["jenks", "quantile", "equal"])
    ap.add_argument("--graticule", type=int, default=None)
    ap.add_argument("--width-mm", type=float, default=300)
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("-o", "--out", default=str(ROOT / "out" / "map-qgis.png"))
    a = ap.parse_args()

    if not GPKG.exists():
        sys.exit("data/basemap.gpkg missing: run `python -m mapkit prep` first")
    pal_path = Path(a.palette) if a.palette.endswith(".json") else ROOT / "palettes" / f"{a.palette}.json"
    pal = json.loads(pal_path.read_text())
    fx = pal.get("effects", {})
    if a.graticule is None:
        a.graticule = int(fx.get("graticule_step", 30))

    qgs = QgsApplication([], False)
    qgs.initQgis()
    project = QgsProject.instance()

    clip, default_proj, default_layer = REGIONS.get(a.region, (None, "equal-earth", "countries"))
    layer_src = a.layer or default_layer
    feats_src = open_layer(layer_src, "features")
    if a.region == "fit":
        e = QgsCoordinateTransform(feats_src.crs(), QgsCoordinateReferenceSystem("EPSG:4326"),
                                   project).transformBoundingBox(feats_src.extent())
        clip = (e.xMinimum(), e.yMinimum(), e.xMaximum(), e.yMaximum())
        default_proj = f"+proj=laea +lat_0={e.center().y():.4f} +lon_0={e.center().x():.4f}"
    crs, proj_label = crs_for(a.projection or default_proj, a.lon0, a.lat0)
    project.setCrs(crs)

    center = None
    if clip is None:
        keep_geom = keep_geometry(a.lon0)
    else:
        center = proj_center(crs)
        keep_geom = keep_geometry(center[0])

    # ---- data join
    values = None
    if a.data:
        with open(a.data, newline="") as fh:
            rows = list(csv.reader(fh))
        hdr, rows = rows[0], rows[1:]
        try:
            values = {r[0].lower(): float(r[1]) for r in rows if len(r) > 1 and r[1] != ""}
        except ValueError:
            sys.exit(f"second column of {a.data} must be numeric (header {hdr})")

    def keep_feature(f):
        if layer_src == "states":
            return f["name"] not in US_TERRITORIES
        if layer_src == "counties":
            return str(f["id"])[:2] not in US_TERRITORY_FIPS
        return True

    feats = memory_copy(feats_src, "features", keep=keep_feature, extra_field="value" if values else None,
                        values=values, key=a.key, clip_geom=keep_geom, center=center)
    land = memory_copy(open_layer("land", "land"), "land", clip_geom=keep_geom, center=center)
    land.setName("land")

    layers = []  # bottom -> top
    lw = str(fx.get("border_width_mm", 0.15))

    sphere = None
    if clip is None:
        sphere = sphere_layer(a.lon0)
        sym = QgsFillSymbol.createSimple({"color": pal["water"], "outline_color": pal.get("coast", pal["text"]),
                                          "outline_width": "0.35"})
        if fx.get("glow"):
            st = QgsEffectStack()
            og = QgsOuterGlowEffect()
            og.setColor(qcolor(pal["water"]))
            og.setSpread(4)
            og.setBlurLevel(5)
            og.setOpacity(0.6)
            st.appendEffect(og)
            st.appendEffect(QgsDrawSourceEffect())
            sym.symbolLayer(0).setPaintEffect(st)
        sphere.setRenderer(QgsSingleSymbolRenderer(sym))
        layers.append(sphere)

    if a.graticule:
        bbox = None
        if clip is not None:
            pad = max(clip[2] - clip[0], clip[3] - clip[1])
            bbox = (max(clip[0] - pad, -180), max(clip[1] - pad, -90), min(clip[2] + pad, 180), min(clip[3] + pad, 90))
        grat = graticule_layer(a.graticule, a.lon0, bbox)
        gsym = QgsLineSymbol.createSimple({"color": pal.get("graticule", pal["border"]), "width": "0.12"})
        gsym.setOpacity(fx.get("graticule_alpha", 0.8))
        grat.setRenderer(QgsSingleSymbolRenderer(gsym))
        layers.append(grat)

    # land: context + coast halo + shadow
    ctx = pal.get("context")
    if not ctx:
        lc, wc = QColor(pal["land"]), QColor(pal["water"])
        t = fx.get("context_mix", 0.55) if clip is not None else 0
        ctx = QColor(int(lc.red() * (1 - t) + wc.red() * t), int(lc.green() * (1 - t) + wc.green() * t),
                     int(lc.blue() * (1 - t) + wc.blue() * t)).name()
    lsym = QgsFillSymbol.createSimple({"color": ctx, "outline_color": pal.get("coast", pal["text"]),
                                       "outline_width": str(fx.get("coast_width_mm", 0.2))})
    lsym.symbolLayer(0).setPaintEffect(effects(fx, pal))
    land.setRenderer(QgsSingleSymbolRenderer(lsym))
    layers.append(land)

    # features
    base = {"color": pal["land"], "outline_color": pal["border"], "outline_width": lw}
    if values:
        method = {"jenks": QgsClassificationJenks, "quantile": QgsClassificationQuantile,
                  "equal": QgsClassificationEqualInterval}[a.scheme]()
        method.setLabelFormat("%1 – %2")
        r = QgsGraduatedSymbolRenderer("value")
        r.setClassificationMethod(method)
        r.setSourceSymbol(QgsFillSymbol.createSimple(base))
        r.setSourceColorRamp(ramp_from(pal["ramp"]))
        r.updateClasses(feats, a.classes)
        r.updateColorRamp(ramp_from(pal["ramp"]))
        feats.setRenderer(r)
        nod = memory_copy(feats, "No data", keep=lambda f: f["value"] is None or f["value"] == QVariant())
        nod.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
            {**base, "color": pal.get("nodata", "#d4d4d4")})))
        layers.append(nod)
        feats.setName(a.data_label or "value")
    elif a.highlight:
        cats = pal.get("categorical") or pal["ramp"]
        want = {h.lower(): i for i, h in enumerate(a.highlight)}
        fld = "_hl"
        hl = memory_copy(feats, "features", extra_field=fld,
                         values={k: float(i) for k, i in want.items()}, key=a.key)
        categories = [QgsRendererCategory(float(i), QgsFillSymbol.createSimple({**base, "color": cats[i % len(cats)]}),
                                          a.highlight[i]) for i in want.values()]
        r = QgsCategorizedSymbolRenderer(fld, categories)
        r.setSourceSymbol(QgsFillSymbol.createSimple(base))
        r.addCategory(QgsRendererCategory(None, QgsFillSymbol.createSimple(base), "other"))
        hl.setRenderer(r)
        feats = hl
    else:
        feats.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(base)))
    layers.append(feats)

    for lyr in layers:
        project.addMapLayer(lyr, False)
        project.layerTreeRoot().insertLayer(0, lyr)

    # ---- extent in map units
    to_map = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), crs, project)
    if sphere is not None:
        ext = to_map.transformBoundingBox(sphere.extent())
        ext.grow(0.025 * ext.width())  # room for the globe glow
    elif layer_src in ("states", "counties"):
        ext = QgsCoordinateTransform(feats.crs(), crs, project).transformBoundingBox(feats.extent())
        ext.grow(0.04 * max(ext.width(), ext.height()))
    else:
        ext = to_map.transformBoundingBox(QgsRectangle(*clip))
        if a.region == "fit":
            ext.grow(0.04 * max(ext.width(), ext.height()))

    # ---- layout
    W = a.width_mm
    margin = 8
    head = (16 if a.title else 4) + (8 if a.subtitle else 0)
    map_w = W - 2 * margin
    map_h = map_w * ext.height() / ext.width()
    H = head + map_h + 12
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    page = layout.pageCollection().page(0)
    page.setPageSize(QgsLayoutSize(W, H, QgsUnitTypes.LayoutMillimeters))
    page_sym = QgsFillSymbol.createSimple({"color": pal["background"], "outline_style": "no"})
    layout.pageCollection().setPageStyleSymbol(page_sym)

    m = QgsLayoutItemMap(layout)
    m.attemptMove(QgsLayoutPoint(margin, head, QgsUnitTypes.LayoutMillimeters))
    m.attemptResize(QgsLayoutSize(map_w, map_h, QgsUnitTypes.LayoutMillimeters))
    m.setCrs(crs)
    m.setExtent(ext)
    m.setBackgroundColor(qcolor(pal["background"] if sphere is not None else pal["water"]))
    m.setFrameEnabled(False)
    m.setLayers(list(reversed(layers)))
    layout.addLayoutItem(m)

    def label(text, y, size, bold=False, align_right=False, opacity=1.0, x=margin, w=None):
        it = QgsLayoutItemLabel(layout)
        it.setText(text)
        tf = QgsTextFormat()
        f = QFont(fx.get("font", "DejaVu Sans"))
        f.setBold(bold)
        tf.setFont(f)
        tf.setSize(size)
        tf.setColor(qcolor(pal["text"], opacity))
        it.setTextFormat(tf)
        if align_right:
            from qgis.PyQt.QtCore import Qt
            it.setHAlign(Qt.AlignRight)
        it.attemptMove(QgsLayoutPoint(x, y, QgsUnitTypes.LayoutMillimeters))
        it.attemptResize(QgsLayoutSize(w or (W - 2 * margin), size * 0.5, QgsUnitTypes.LayoutMillimeters))
        layout.addLayoutItem(it)

    if a.title:
        label(a.title, 4, 20, bold=True)
    if a.subtitle:
        label(a.subtitle, 15, 11, opacity=0.8)
    label(f"Projection: {proj_label}  ·  Data: Natural Earth (world-atlas / us-atlas)",
          H - 8, 6.5, align_right=True, opacity=0.7)

    if values:
        leg = QgsLayoutItemLegend(layout)
        leg.setLinkedMap(m)
        leg.setAutoUpdateModel(False)
        root = leg.model().rootGroup()
        root.removeAllChildren()
        root.addLayer(feats)
        root.addLayer(layers[-2])  # no-data layer
        leg.setTitle("")
        leg.setBackgroundEnabled(False)
        for st in (QgsLegendStyle.Title, QgsLegendStyle.SymbolLabel, QgsLegendStyle.Subgroup):
            style = leg.rstyle(st)
            tf = QgsTextFormat(style.textFormat())
            tf.setColor(qcolor(pal["text"]))
            style.setTextFormat(tf)
        leg.attemptMove(QgsLayoutPoint(margin + 3, head + map_h * 0.62, QgsUnitTypes.LayoutMillimeters))
        layout.addLayoutItem(leg)

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    exp = QgsLayoutExporter(layout)
    if out.suffix.lower() == ".pdf":
        res = exp.exportToPdf(str(out), QgsLayoutExporter.PdfExportSettings())
    elif out.suffix.lower() == ".svg":
        res = exp.exportToSvg(str(out), QgsLayoutExporter.SvgExportSettings())
    else:
        s = QgsLayoutExporter.ImageExportSettings()
        s.dpi = a.dpi
        s.exportMetadata = False
        res = exp.exportToImage(str(out), s)
    if res != QgsLayoutExporter.Success:
        sys.exit(f"export failed: {res}")

    # save an editable project; memory layers are embedded so it opens standalone
    layout.setName("map")
    project.layoutManager().addLayout(layout)
    qgz = out.with_suffix(".qgz")
    _persist_memory_layers(project, qgz.with_suffix(".gpkg"))
    project.write(str(qgz))
    print(out)
    print(qgz)
    qgs.exitQgis()


def _persist_memory_layers(project, gpkg_path):
    """Write memory layers to a GeoPackage next to the project and repoint them,
    so the .qgz opens in QGIS Desktop with all data."""
    from qgis.core import QgsVectorFileWriter, QgsCoordinateTransformContext
    if gpkg_path.exists():
        gpkg_path.unlink()
    first = True
    for lyr in list(project.mapLayers().values()):
        if lyr.providerType() != "memory":
            continue
        name = f"{lyr.name()}_{lyr.id()[-6:]}".replace(" ", "_")
        opts = QgsVectorFileWriter.SaveVectorOptions()
        opts.driverName = "GPKG"
        opts.layerName = name
        opts.actionOnExistingFile = (QgsVectorFileWriter.CreateOrOverwriteFile if first
                                     else QgsVectorFileWriter.CreateOrOverwriteLayer)
        err = QgsVectorFileWriter.writeAsVectorFormatV3(lyr, str(gpkg_path), QgsCoordinateTransformContext(), opts)
        if err[0] != QgsVectorFileWriter.NoError:
            print(f"warning: could not save layer {lyr.name()}: {err}", file=sys.stderr)
            continue
        first = False
        lyr.setDataSource(f"./{gpkg_path.name}|layername={name}", lyr.name(), "ogr")


if __name__ == "__main__":
    main()
