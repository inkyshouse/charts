"""Main roads and ferry routes from Natural Earth (public domain), for the nautical charts."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NE = ROOT / "data" / "naturalearth" / "ne_10m_roads.zip"
URL = "https://naciscdn.org/naturalearth/10m/cultural/ne_10m_roads.zip"
ATTRIBUTION = "Roads: Natural Earth"


def load_roads(bbox, crs=3857):
    """Roads inside a lon/lat bbox, projected to `crs`, with a 'cls' of major / road / ferry."""
    import geopandas as gpd
    if not NE.exists():
        import requests
        r = requests.get(URL, timeout=300)
        r.raise_for_status()
        NE.parent.mkdir(parents=True, exist_ok=True)
        NE.write_bytes(r.content)
    g = gpd.read_file(f"zip://{NE}", bbox=tuple(bbox))
    if not len(g):
        return g
    g["cls"] = "road"
    # Natural Earth types Canada's 100-series as Major Highway / expressway, but Iceland's
    # Ring Road only by importance rank, so ranks 3-4 count as main highways too
    g.loc[(g["type"] == "Major Highway") | (g["expressway"] == 1) | (g["scalerank"] <= 4), "cls"] = "major"
    g.loc[g["type"] == "Ferry Route", "cls"] = "ferry"
    g["ref"] = g["name"].fillna(g["label"]).fillna("").astype(str).str.strip()
    g.loc[g["cls"] == "ferry", "ref"] = ""
    return g.to_crs(crs)


def draw_roads(ax, roads, style, paper):
    if roads is None or not len(roads):
        return
    road_c, ferry_c = style["road_color"], style["ferry_color"]
    f = roads[roads.cls == "ferry"]
    if len(f):
        f.plot(ax=ax, color=ferry_c, linewidth=0.6, linestyle=(0, (4, 2.5)), zorder=4.3)
    for cls, core, casing in (("road", 0.5, 1.2), ("major", 0.95, 1.8)):
        s = roads[roads.cls == cls]
        if len(s):
            s.plot(ax=ax, color=paper, linewidth=casing, alpha=0.9, zorder=4.4)
            s.plot(ax=ax, color=road_c, linewidth=core, zorder=4.5)


def draw_shields(placer, roads, style, per_in, max_n=16):
    """One route-number shield per route, on its longest stretch, avoiding other labels."""
    if roads is None or not len(roads):
        return
    s = roads[(roads.cls != "ferry") & (roads.ref != "")]
    if not len(s):
        return
    lines = s.explode(index_parts=False)
    lines["len"] = lines.length
    best = lines.sort_values("len", ascending=False).drop_duplicates("ref")
    best = best[best["len"] > 1.0 * per_in]
    best = best.assign(major=(best.cls == "major")).sort_values(["major", "len"], ascending=False)
    for _, r in best.head(max_n).iterrows():
        for t in (0.5, 0.35, 0.65, 0.2, 0.8):
            p = r.geometry.interpolate(t, normalized=True)
            box = dict(boxstyle="round,pad=0.2", fc=placer.paper, ec=style["road_color"], lw=0.5)
            if placer.try_text(p.x, p.y, r.ref, [(0, 0, "center", "center")], fontsize=4.8,
                               color=style["road_color"], bbox=box, fontweight="bold") is not None:
                break
