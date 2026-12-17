"""Place names for the nautical charts: GeoNames gazetteer + a curated list per sheet.

places/<sheet>.json says *which* features to name (a cartographer's choice); GeoNames
supplies *where* they are and what they are. Labels are placed greedily by priority
and dropped when they would collide with each other, the locator globe or the frame.

GeoNames (https://www.geonames.org) data is CC BY 4.0.
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
from matplotlib import patheffects as pe
from matplotlib.transforms import Bbox

ROOT = Path(__file__).resolve().parent.parent
GAZ = ROOT / "data" / "gazetteer"
PLACES = ROOT / "places"
ATTRIBUTION = "Place names: GeoNames (CC BY 4.0)"
COLS = ["id", "name", "ascii", "alt", "lat", "lon", "fclass", "fcode", "cc", "cc2", "a1", "a2", "a3", "a4",
        "pop", "elev", "dem", "tz", "mod"]

CODES = {
    "towns": {"PPL", "PPLA", "PPLA2", "PPLA3", "PPLA4", "PPLC", "PPLL", "LCTY", "STNB", "PPLX"},
    "water": {"BAY", "BAYS", "FJD", "FJDS", "GULF", "SD", "STRT", "INLT", "BGHT", "CHN", "CHNM", "LGN", "HBR", "COVE"},
    "capes": {"CAPE", "PT", "PTS", "HDLD", "CLF"},
    "regions": {"PEN", "ISLT"},
    "peaks": {"MT", "PK", "VLC", "HLL", "MTS", "CLDA", "CRTR"},
    "ice": {"GLCR", "CAPG"},
    "islands": {"ISL", "ISLS"},
    "lakes": {"LK", "LKS", "RSV"},
}
BIG_WATER = {"GULF", "STRT", "SD", "CHN"}
ARABIC_FONT = "Amiri"          # fallback for Arabic script (fonts-hosny-amiri)


def arabic(s):
    """Arabic for matplotlib: 3.11+ shapes and orders right-to-left text itself (checked against
    Pillow/raqm), so the string goes in as written (logical order)."""
    return s or ""


def with_ar(text, p):
    return f"{text}\n{arabic(p['ar'])}" if p.get("ar") else text


def gazetteer(cc):
    f = GAZ / f"{cc}.txt"
    if not f.exists():
        import requests
        r = requests.get(f"https://download.geonames.org/export/dump/{cc}.zip", timeout=300)
        r.raise_for_status()
        GAZ.mkdir(parents=True, exist_ok=True)
        zipfile.ZipFile(io.BytesIO(r.content)).extract(f"{cc}.txt", GAZ)
    return pd.read_csv(f, sep="\t", names=COLS, low_memory=False, quoting=3)


def resolve(sheet, bbox):
    """Curated names -> list of dicts (cat, name, lon, lat, fcode, pop, elev, rank)."""
    f = PLACES / f"{sheet}.json"
    if not f.exists():
        return [], []
    spec = json.loads(f.read_text())
    d = pd.concat([gazetteer(c) for c in spec.get("countries", [])])
    lon0, lat0, lon1, lat1 = bbox
    d = d[(d.lon > lon0) & (d.lon < lon1) & (d.lat > lat0) & (d.lat < lat1)].copy()
    d["nalt"] = d.alt.fillna("").str.count(",") + d.alt.notna()
    d["height"] = d.elev.fillna(d.dem.where(d.dem > -9000))
    out, missing = [], []
    for cat, codes in CODES.items():
        for rank, entry in enumerate(spec.get(cat, [])):
            near = None
            if isinstance(entry, str):
                key = label = entry
            elif isinstance(entry, dict):          # {"name", "label"?, "near": [lon, lat]}
                key, label, near = entry["name"], entry.get("label", entry["name"]), entry.get("near")
            else:                                  # [name, label]
                key, label = entry
            m = d[((d.name == key) | (d.ascii == key)) & d.fcode.isin(codes)]
            if not len(m):
                m = d[d.alt.fillna("").str.split(",").apply(lambda a: key in a) & d.fcode.isin(codes)]
            if not len(m):
                missing.append(f"{cat}:{key}")
                continue
            sort = ["height", "nalt"] if cat == "peaks" else ["nalt", "pop"] if cat == "regions" else ["pop", "nalt"]
            if near is not None:                   # same-named features: take the one nearest the hint
                m = m.assign(_d=(m.lon - near[0]) ** 2 + (m.lat - near[1]) ** 2).sort_values("_d")
                r = m.iloc[0]
            else:
                r = m.sort_values(sort, ascending=False).iloc[0]
            pop = int(r["pop"]) if r["pop"] == r["pop"] else 0
            extra = entry if isinstance(entry, dict) else {}
            if "size" in extra:                       # period sizes: city / town / village
                pop = {"city": 100000, "town": 10000, "village": 1000}[extra["size"]]
            if "pop1944" in extra:                    # a period population figure
                pop = extra["pop1944"]
            out.append(dict(cat=cat, name=label, ar=extra.get("ar"), period_pop=extra.get("pop1944"),
                            priority=extra.get("priority"), side=extra.get("side"),
                            outside=extra.get("outside", False), capital=extra.get("capital", False),
                            lon=float(r.lon), lat=float(r.lat), fcode=r.fcode, pop=pop,
                            elev=float(r.elev) if r.elev == r.elev else None, rank=rank))
    seas = [dict(cat="seas", name=e[0], lon=e[1], lat=e[2], ar=e[3] if len(e) > 3 else None, fcode="SEA",
                 pop=0, elev=None, rank=i) for i, e in enumerate(spec.get("seas", []))]
    # free labels with their own position: territories, regions, lakes, rivers
    free = [dict(cat="label", name=e["text"], ar=e.get("ar"), lon=e["lon"], lat=e["lat"], fcode=e.get("style", "region"),
                 pop=0, elev=None, rank=i) for i, e in enumerate(spec.get("labels", []))]
    return seas + free + out, missing


def _priority(p):
    if p.get("priority") is not None:
        return p["priority"]
    c = p["cat"]
    if c == "seas":
        return 0
    if c == "label":
        return {"territory": 0, "water": 3, "river": 4}.get(p["fcode"], 3)
    if c == "towns" and (p.get("period_pop") or p.get("outside")):
        return 1 if p["pop"] >= 20000 else 2          # period towns before lake and region names
    if c == "towns":
        return 1 if p["pop"] >= 20000 else 5
    if c == "water":
        return 2 if p["fcode"] in BIG_WATER else 4
    if c in ("regions", "ice"):
        return 3
    if c in ("capes", "peaks"):
        return 6
    return 7


def _spaced(s):
    return " ".join(s.upper()).replace("   ", " ")


class Placer:
    """Greedy collision-free label placement in display (pixel) space."""

    def __init__(self, fig, ax, land, ext, obstacles, font, ink, paper, water_ink, ice_ink):
        self.fig, self.ax = fig, ax
        self.r = fig.canvas.get_renderer()
        self.land, self.ext = land, ext
        self.boxes = list(obstacles)
        self.font, self.ink, self.paper = font, ink, paper
        self.water_ink, self.ice_ink = water_ink, ice_ink
        self.frame = ax.get_window_extent(self.r)
        self.dpi = fig.dpi

    def land_frac(self, bb):
        xmin, xmax, ymin, ymax = self.ext
        h, w = self.land.shape
        (x0, y0), (x1, y1) = self.ax.transData.inverted().transform([(bb.x0, bb.y0), (bb.x1, bb.y1)])
        c0, c1 = sorted([int((x0 - xmin) / (xmax - xmin) * w), int((x1 - xmin) / (xmax - xmin) * w)])
        r0, r1 = sorted([int((ymax - y0) / (ymax - ymin) * h), int((ymax - y1) / (ymax - ymin) * h)])
        sub = self.land[max(r0, 0):max(r1, 1), max(c0, 0):max(c1, 1)]
        return float(sub.mean()) if sub.size else 1.0

    def free(self, bb):
        f = self.frame
        if bb.x0 < f.x0 + 2 or bb.x1 > f.x1 - 2 or bb.y0 < f.y0 + 2 or bb.y1 > f.y1 - 2:
            return False
        return not any(bb.overlaps(b) for b in self.boxes)

    def try_text(self, x, y, s, offsets, check=None, marker=None, **kw):
        """Try each (dx, dy, ha, va) offset in points; keep the first that fits."""
        halo = [pe.withStroke(linewidth=2.2, foreground=self.paper, alpha=0.85)]
        mbox = None
        if marker is not None:
            px, py = self.ax.transData.transform((x, y))
            rad = marker * self.dpi / 72
            mbox = Bbox([[px - rad, py - rad], [px + rad, py + rad]])
            if not self.free(mbox):
                return None
        for dx, dy, ha, va in offsets:
            t = self.ax.annotate(s, (x, y), xytext=(dx, dy), textcoords="offset points", ha=ha, va=va,
                                 family=[self.font, ARABIC_FONT] if _has_ar(s) else self.font,
                                 path_effects=halo, zorder=9, annotation_clip=False, **kw)
            bb = t.get_window_extent(self.r).expanded(1.0, 1.0).padded(1.5)
            if self.free(bb) and (check is None or check(bb)):
                self.boxes.append(bb)
                if mbox is not None:
                    self.boxes.append(mbox)
                return t
            t.remove()
        return None


# a five-pointed star of outer radius R covers 5·R·(0.382R)·sin 36° = 1.12 R²; scaling its size by this
# gives it the same area as the circle of the same population, so stars and circles share one scale
STAR_K = (np.pi / 1.1226) ** 0.5


def town_radius(pop):
    """Marker radius (points) for a town of `pop`: grows with the square root, so area tracks population
    above a legible minimum."""
    return 1.0 + 3.6 * (pop / 166000) ** 0.5


def road_routes(sheet):
    """Period roads from places/<sheet>.json: lists of waypoint names -> lists of (lon, lat)."""
    f = PLACES / f"{sheet}.json"
    if not f.exists():
        return []
    spec = json.loads(f.read_text())
    pts = spec.get("road_points", {})
    return [[tuple(pts[n]) for n in r] for r in spec.get("roads", [])]


def rail_lines(sheet):
    """Period railways from places/<sheet>.json: lists of station names -> lists of (lon, lat)."""
    f = PLACES / f"{sheet}.json"
    if not f.exists():
        return []
    spec = json.loads(f.read_text())
    pts = spec.get("rail_points", {})
    return [[tuple(pts[n]) for n in r] for r in spec.get("railways", [])]


def _has_ar(s):
    return any("\u0600" <= ch <= "\u06ff" or "\ufb50" <= ch <= "\ufeff" for ch in s)


AROUND = [(4, 0, "left", "center"), (-4, 0, "right", "center"), (0, 4, "center", "bottom"),
          (0, -4, "center", "top"), (4, 3, "left", "bottom"), (-4, 3, "right", "bottom"),
          (4, -3, "left", "top"), (-4, -3, "right", "top")]


def _shifts(step):
    out = [(0, 0)]
    for k in (1, 2, 3):
        for dx, dy in [(0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (-1, 1), (1, -1), (-1, -1)]:
            out.append((dx * step * k, dy * step * k))
    return [(dx, dy, "center", "center") for dx, dy in out]


def draw_places(fig, ax, places, land, ext, merc, obstacles, font, ink, paper, water_ink, ice_ink):
    """Draw labels; returns the placed bounding boxes (display space)."""
    P = Placer(fig, ax, land, ext, obstacles, font, ink, paper, water_ink, ice_ink)
    placed_peaks = []
    # period towns: every marker is drawn (its size is data), then labels are fitted around them
    for p in places:
        if p["cat"] == "towns" and (p.get("period_pop") or p.get("outside")):
            x, y = (float(v) for v in merc(p["lon"], p["lat"]))
            pop = p.get("period_pop") or 0
            r = town_radius(pop) if pop else 1.7
            if pop and p.get("capital"):           # a subdistrict capital: a star, sized like the circles
                ax.plot(x, y, "*", ms=2 * r * STAR_K, mfc=ink, mec=paper, mew=0.6, zorder=9)
            elif pop:
                ax.plot(x, y, "o", ms=2 * r, mfc=ink, mec=paper, mew=0.6, zorder=9)
            else:
                ax.plot(x, y, "o", ms=2 * r, mfc=paper, mec=ink, mew=0.7, zorder=9)
            px, py = ax.transData.transform((x, y))
            rad = 0.72 * r * fig.dpi / 72
            P.boxes.append(Bbox([[px - rad, py - rad], [px + rad, py + rad]]))
            p["_r"] = r
    for p in sorted(places, key=lambda p: (_priority(p), p["rank"])):
        x, y = (float(v) for v in merc(p["lon"], p["lat"]))
        c, name = p["cat"], p["name"]
        wet = lambda bb, t=0.15: P.land_frac(bb) <= t       # noqa: E731
        dry = lambda bb: P.land_frac(bb) >= 0.6             # noqa: E731
        if c == "seas":
            s = _spaced(name).replace(" OCEAN", "\nOCEAN") if len(name) > 14 else _spaced(name)
            P.try_text(x, y, with_ar(s, p), _shifts(14), check=lambda bb: wet(bb, 0.02), fontsize=9.5, style="italic",
                       color=water_ink, linespacing=1.6, alpha=0.9)
        elif c == "label":
            st = p["fcode"]
            if st == "territory":
                P.try_text(x, y, with_ar(_spaced(name), p), _shifts(8), fontsize=10.5, color=ink, alpha=0.5)
            elif st == "water":
                P.try_text(x, y, with_ar(name, p), _shifts(4), fontsize=7.2, style="italic", color=water_ink)
            elif st == "river":
                P.try_text(x, y, with_ar(name, p), _shifts(3), fontsize=6.0, style="italic", color=water_ink)
            else:
                P.try_text(x, y, with_ar(_spaced(name), p), _shifts(5), check=dry, fontsize=7.0, color=ink, alpha=0.7)
        elif c == "water":
            big = p["fcode"] in BIG_WATER
            P.try_text(x, y, name, _shifts(5), check=lambda bb: wet(bb, 0.35), fontsize=8 if big else 6.4,
                       style="italic", color=water_ink)
        elif c == "lakes":
            P.try_text(x, y, name, _shifts(3), fontsize=5.6, style="italic", color=water_ink)
        elif c == "ice":
            P.try_text(x, y, _spaced(name), _shifts(4), check=dry, fontsize=6.4, style="italic", color=ice_ink)
        elif c == "regions":
            P.try_text(x, y, _spaced(name), _shifts(4), check=dry, fontsize=6.2, color=ink, alpha=0.75)
        elif c == "towns" and (p.get("period_pop") or p.get("outside")):
            pop = p.get("period_pop") or 0
            big, mid = pop >= 50000, pop >= 10000
            k = p["_r"] / 2.0 + 1.0                  # push the label clear of larger markers
            around = AROUND
            if p.get("side"):                         # a preferred side first (crowded towns)
                i = ["right", "left", "above", "below"].index(p["side"])
                around = [AROUND[i]] + [o for j, o in enumerate(AROUND) if j != i]
            offs = [(dx * k, dy * k, ha, va) for dx, dy, ha, va in around]
            offs += [(dx * 2.2 * k, dy * 2.2 * k, ha, va) for dx, dy, ha, va in around]
            P.try_text(x, y, with_ar(name, p), offs, fontsize=7.6 if big else 6.6 if mid else 6.0, color=ink,
                       fontweight="bold" if big else "normal")
        elif c == "towns":
            big, mid = p["pop"] >= 50000, p["pop"] >= 5000
            r = 2.6 if big else 2.0 if mid else 1.6
            t = P.try_text(x, y, with_ar(name, p), AROUND, marker=r + 1.2, fontsize=7.6 if big else 6.6 if mid else 6.0,
                           color=ink, fontweight="bold" if big else "normal")
            if t is not None:
                ax.plot(x, y, "o", ms=r * 1.6, mfc=ink if big else paper, mec=ink, mew=0.7, zorder=9)
        elif c == "capes":
            P.try_text(x, y, with_ar(name, p), AROUND, check=lambda bb: wet(bb, 0.4), fontsize=5.8, color=ink)
        elif c == "islands":
            P.try_text(x, y, name, [(0, 0, "center", "center")] + AROUND, fontsize=6.0, color=ink)
        elif c == "peaks":
            lab = f"{name}\n{p['elev']:.0f}" if p["elev"] else name
            if p.get("ar"):
                lab = with_ar(f"{name} {p['elev']:.0f}" if p["elev"] else name, p)
            t = P.try_text(x, y, lab, AROUND, marker=3.2, fontsize=5.8, color=ink, linespacing=1.0)
            if t is not None:
                ax.plot(x, y, "^", ms=3.6, color=ink, zorder=9)
                placed_peaks.append((x, y))
    return P.boxes, placed_peaks
