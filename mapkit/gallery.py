"""A single self-contained HTML gallery of the finished sheets (images embedded, no network needed).

    python -m mapkit.gallery            # writes out/gallery.html from the PNGs in out/
"""
from __future__ import annotations

import base64
import html
import io
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"

# Each series: a cover sheet for the home page, a longer description, its finished sheets and the
# sheets still planned (shown as placeholders so the shape of the series is visible).
SERIES = [
    dict(id="island-series", name="Island Series", cover="chart-iceland.png",
         lede="Nautical relief charts of islands at the edge of the sea.",
         about=["Each sheet treats an island the way a sea chart would: muted height tints and depth tints "
                "under a soft hillshade, brown contours every 100 m, blue depth contours and scattered "
                "soundings, a black-and-white degree border and a locator globe.",
                "Every sheet uses a Lambert conformal conic projection fitted to its own island, so shapes "
                "are true and the scale bars hold across the whole sheet. The legend, page and type are "
                "identical across the series, so the islands can be compared side by side."],
         specs=[("Projection", "Lambert conformal conic, fitted per island"),
                ("Relief", "Terrain Tiles elevation and bathymetry, hillshade, contours"),
                ("Names", "GeoNames, in the local language"),
                ("Print", "20 × 20 in, archival matte")],
         sheets=[
            dict(file="chart-nova-scotia.png", title="Nova Scotia", sub="with Cape Breton Island",
                 tag="Sheet 1 of 3", facts=["Standard parallels 43°54′N and 46°30′N",
                 "100-series highways and three ferries"]),
            dict(file="chart-iceland.png", title="Iceland", sub="Ísland", tag="Sheet 2 of 3",
                 facts=["Standard parallels 64°15′N and 65°45′N", "Ring Road, ice caps, Icelandic names"]),
            dict(file="chart-kerguelen.png", title="Kerguelen Islands", sub="Îles Kerguelen", tag="Sheet 3 of 3",
                 facts=["Standard parallels 49°47′S and 48°45′S", "Cook ice cap, French names"]),
         ]),
    dict(id="coastal-charts", name="Coastal Charts", cover="chart-powell-river.png",
         lede="The island style taken in close, on the projection sea charts use.",
         about=["Tighter sheets of working coastlines in the same relief style as the Island Series, but "
                "on the Mercator projection, as real sea charts are. They add lakes from the satellite "
                "water record, streams traced from the elevation, and ferry routes worked out through open "
                "water with sea room off every shore."],
         specs=[("Projection", "Mercator, true scale at the sheet's centre"),
                ("Water", "JRC Global Surface Water lakes, streams traced from elevation"),
                ("Routes", "Roads fitted to terrain, ferries routed through open water"),
                ("Print", "20 × 24 in")],
         sheets=[
            dict(file="chart-powell-river.png", title="Powell River", sub="Malaspina Strait, with Texada and Savary",
                 tag="Sheet 1", facts=["Highway 101 from Lund to Saltery Bay",
                 "BC Ferries routes and the Savary water taxi"]),
         ]),
    dict(id="delta-series", name="Delta Series", cover="delta-okavango-delta.png",
         lede="Where rivers spread out, end and meet the sea, seen from orbit.",
         about=["Close satellite views of deltas, estuaries and marshlands. Each sheet uses the imagery and "
                "band combination that best shows that place: a shortwave-infrared mosaic for the "
                "Okavango's hidden swamp, colour infrared for the Yukon's channels, and a single 10 m "
                "Sentinel-2 scene caught at low water for the Thames marshes.",
                "The Okavango is the odd one out: it never reaches the sea, ending instead in the Kalahari "
                "sand."],
         specs=[("Imagery", "Landsat 8–9 and Sentinel-2 via Microsoft Planetary Computer"),
                ("Detail", "10–30 m per pixel"),
                ("Lettering", "Channel names set along their courses"),
                ("Scale", "Statute miles and kilometres")],
         sheets=[
            dict(file="delta-okavango-delta.png", title="Okavango Delta", sub="Botswana", tag="Sheet 1",
                 facts=["Landsat shortwave infrared, flood peak 2025", "Watershed 231,000 km², 1,440 km to Maun"]),
            dict(file="marsh-thames-marshes.png", title="Thames Marshes", sub="Gravesend to the sea, at low water",
                 tag="Sheet 2", facts=["One Sentinel-2 scene at 10 m, 7 July 2023",
                                       "Hoo Peninsula, Medway saltings, Canvey and Sheppey"]),
            dict(file="delta-yukon-delta.png", title="Yukon Delta", sub="Alaska", tag="Draft",
                 facts=["Landsat colour infrared, summers 2019–2025", "Band style still to be chosen"]),
            dict(planned=True, title="Duwamish", sub="Seattle, before the Ballard Locks", tag="Planned",
                 facts=["Reconstructed from historical aerial photos and plats"]),
         ]),
    dict(id="watershed-series", name="Watershed Series", cover="watershed-thames.png",
         lede="Whole river basins, from the farthest source to the sea.",
         about=["Each sheet shows an entire watershed, traced from elevation, with every stream draining more "
                "than 30 km² drawn wider as it gathers water. The ground is shaded in seven moss tones by how "
                "much leaf it carries at the peak of the growing season, from Sentinel-2 infrared, so towns "
                "read pale and woods dark. Outside the divide the land fades to paper, so the basin stands "
                "as one shape.",
                "Each basin runs through its estuary to the sea, and under the map is the main river's long "
                "profile with the tidal reach marked."],
         specs=[("Shading", "Peak-season NDVI, Sentinel-2, Apr–Sep 2023–2025"),
                ("Palette", "Seven moss tones with fixed class edges across the series"),
                ("Watersheds", "Traced from elevation with the main rivers burned in"),
                ("Projection", "Each country's national grid")],
         sheets=[
            dict(file="watershed-thames.png", title="Thames", sub="England", tag="Sheet 1",
                 facts=["15,247 km² including the estuary and the Medway",
                        "307 km from Thames Head to the sea"]),
            dict(file="watershed-seine.png", title="Seine", sub="France", tag="Sheet 2",
                 facts=["76,293 km² to Le Havre, with the Risle", "678 km from Source-Seine to the sea"]),
         ]),
]

CSS = """
:root { --paper:#f3efe6; --card:#fbf9f4; --ink:#22303a; --soft:#5d6a72; --rule:#d9d2c3; --accent:#2f5f78; }
* { box-sizing:border-box; }
html,body { margin:0; background:var(--paper); color:var(--ink);
  font-family:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,"Liberation Serif",serif; }
header { max-width:1240px; margin:0 auto; padding:56px 28px 8px; }
header h1 { font-size:clamp(30px,4.4vw,50px); letter-spacing:.06em; margin:0 0 6px; font-weight:700; }
header p { margin:0; color:var(--soft); font-style:italic; font-size:17px; max-width:62ch; line-height:1.5; }
section { max-width:1240px; margin:0 auto; padding:34px 28px 8px; }
section > h2 { font-size:13px; letter-spacing:.22em; text-transform:uppercase; margin:0 0 6px; font-weight:700;
  border-top:1px solid var(--rule); padding-top:20px; }
section > p { margin:0 0 22px; color:var(--soft); max-width:78ch; line-height:1.55; font-size:15.5px; }
.grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(340px,1fr)); gap:26px; }
.card { background:var(--card); border:1px solid var(--rule); padding:14px 14px 16px; cursor:zoom-in;
  transition:transform .18s ease, box-shadow .18s ease; display:flex; flex-direction:column; }
.card:hover, .card:focus-visible { transform:translateY(-3px); box-shadow:0 10px 28px rgba(34,48,58,.13); outline:none; }
.card img { width:100%; height:auto; display:block; border:1px solid var(--rule); background:#fff; }
.tag { font-size:11px; letter-spacing:.16em; text-transform:uppercase; color:var(--accent); margin:14px 0 4px; }
.card h3 { margin:0; font-size:22px; letter-spacing:.02em; }
.sub { margin:2px 0 10px; color:var(--soft); font-style:italic; font-size:15px; }
.card ul { margin:0; padding:0; list-style:none; font-size:13.5px; line-height:1.5; color:var(--ink); }
.card li { padding-left:14px; position:relative; }
.card li::before { content:""; position:absolute; left:2px; top:.62em; width:5px; height:1px; background:var(--soft); }
footer { max-width:1240px; margin:40px auto 0; padding:22px 28px 48px; color:var(--soft); font-size:13px;
  border-top:1px solid var(--rule); line-height:1.6; }
/* viewer */
#viewer { position:fixed; inset:0; background:rgba(20,26,30,.94); display:none; z-index:10; }
#viewer.open { display:block; }
#stage { position:absolute; inset:0 0 64px 0; overflow:auto; display:flex; }
#stage img { margin:auto; max-width:100%; max-height:100%; object-fit:contain; cursor:zoom-in; }
#stage.full img { max-width:none; max-height:none; cursor:zoom-out; }
#bar { position:absolute; left:0; right:0; bottom:0; height:64px; display:flex; align-items:center;
  justify-content:space-between; padding:0 18px; color:#e9e4d8; gap:12px; }
#bar .t { font-size:17px; letter-spacing:.03em; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
#bar .t span { color:#b9b2a3; font-style:italic; margin-left:8px; font-size:14px; }
#bar button { background:none; border:1px solid #6f7a80; color:#e9e4d8; font:inherit; font-size:14px;
  padding:7px 13px; cursor:pointer; border-radius:2px; }
#bar button:hover { border-color:#e9e4d8; }
.btns { display:flex; gap:8px; flex-shrink:0; }
/* home: one cover per series */
.series { display:grid; grid-template-columns:minmax(0,1.05fr) minmax(0,1fr); gap:34px; align-items:start;
  border-top:1px solid var(--rule); padding:34px 0 8px; }
.series .cover { display:block; border:1px solid var(--rule); background:#fff; padding:10px;
  transition:transform .18s ease, box-shadow .18s ease; }
.series .cover:hover, .series .cover:focus-visible { transform:translateY(-3px); box-shadow:0 10px 28px rgba(34,48,58,.13); outline:none; }
.series .cover img { width:100%; height:auto; display:block; }
.series h2 { font-size:clamp(26px,3vw,36px); margin:0 0 4px; letter-spacing:.03em; }
.lede { font-style:italic; color:var(--soft); font-size:17px; margin:0 0 16px; }
.series p.about { margin:0 0 12px; line-height:1.6; font-size:15.5px; max-width:60ch; }
dl.specs { display:grid; grid-template-columns:max-content 1fr; gap:6px 16px; margin:18px 0; font-size:14px; }
dl.specs dt { font-size:11px; letter-spacing:.16em; text-transform:uppercase; color:var(--accent); padding-top:3px; }
dl.specs dd { margin:0; }
.count { font-size:14px; color:var(--soft); margin:0 0 14px; }
a.go { display:inline-block; font-size:14px; letter-spacing:.08em; text-transform:uppercase; color:var(--ink);
  text-decoration:none; border:1px solid var(--ink); padding:9px 16px; }
a.go:hover, a.go:focus-visible { background:var(--ink); color:var(--paper); }
/* series page */
.back { font-size:13px; letter-spacing:.14em; text-transform:uppercase; color:var(--accent); text-decoration:none; }
.back:hover { text-decoration:underline; }
.page-head { max-width:1240px; margin:0 auto; padding:40px 28px 4px; }
.page-head h1 { font-size:clamp(30px,4vw,46px); margin:10px 0 4px; letter-spacing:.04em; }
.page-head .about { max-width:78ch; line-height:1.6; }
.card.planned { cursor:default; border-style:dashed; background:transparent; }
.card.planned:hover { transform:none; box-shadow:none; }
.ph { aspect-ratio:1/1; border:1px dashed var(--rule); display:flex; align-items:center; justify-content:center;
  color:var(--soft); font-style:italic; font-size:15px; background:repeating-linear-gradient(135deg,transparent 0 11px,rgba(34,48,58,.04) 11px 12px); }
.view { display:none; } .view.on { display:block; }
@media (max-width:820px) { .series { grid-template-columns:1fr; gap:18px; } }
@media (prefers-reduced-motion: reduce) { .card { transition:none; } }
"""

JS = """
const V=document.getElementById('viewer'), S=document.getElementById('stage'), I=document.getElementById('big'),
      T=document.getElementById('cap');
let cards=[], k=0;
function route(){ const id=location.hash.slice(1); let on=document.getElementById('view-'+id);
  if(!on) on=document.getElementById('view-home');
  document.querySelectorAll('.view').forEach(v=>v.classList.toggle('on', v===on));
  cards=[...on.querySelectorAll('.card[data-full]')];
  document.title = on.dataset.title; window.scrollTo(0,0); }
function show(i){ k=(i+cards.length)%cards.length; const c=cards[k];
  I.src=c.dataset.full; I.alt=c.dataset.title; T.innerHTML=c.dataset.title+'<span>'+c.dataset.tag+'</span>';
  S.classList.remove('full'); V.classList.add('open'); document.body.style.overflow='hidden'; }
function hide(){ V.classList.remove('open'); document.body.style.overflow=''; cards[k].focus(); }
document.querySelectorAll('.card[data-full]').forEach(c=>{
  c.addEventListener('click',()=>show(cards.indexOf(c)));
  c.addEventListener('keydown',e=>{ if(e.key==='Enter'||e.key===' '){ e.preventDefault(); show(cards.indexOf(c));} }); });
I.addEventListener('click',e=>{ const r=I.getBoundingClientRect(), fx=(e.clientX-r.left)/r.width, fy=(e.clientY-r.top)/r.height;
  S.classList.toggle('full');
  if(S.classList.contains('full')){ S.scrollLeft=fx*I.naturalWidth-S.clientWidth/2; S.scrollTop=fy*I.naturalHeight-S.clientHeight/2; } });
document.getElementById('prev').onclick=()=>show(k-1);
document.getElementById('next').onclick=()=>show(k+1);
document.getElementById('close').onclick=hide;
document.addEventListener('keydown',e=>{ if(!V.classList.contains('open')) return;
  if(e.key==='Escape') hide(); else if(e.key==='ArrowRight') show(k+1); else if(e.key==='ArrowLeft') show(k-1); });
window.addEventListener('hashchange',route); route();
"""


def _data_uri(path, width, quality):
    im = Image.open(path).convert("RGB")
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality, optimize=True, progressive=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(), im.size


def build(out=OUT / "gallery.html", full_px=1800, thumb_px=760, cover_px=1100):
    e = html.escape
    homes, pages = [], []
    for sr in SERIES:
        cards, done = [], 0
        for sh in sr["sheets"]:
            facts = "<ul>" + "".join(f"<li>{e(f)}</li>" for f in sh["facts"]) + "</ul>"
            head = (f'<div class="tag">{e(sh["tag"])}</div><h3>{e(sh["title"])}</h3>'
                    f'<div class="sub">{e(sh["sub"])}</div>')
            if sh.get("planned"):
                cards.append(f'<article class="card planned"><div class="ph">{e(sh["tag"])}</div>{head}{facts}</article>')
                continue
            p = OUT / sh["file"]
            if not p.exists():
                print(f"  gallery: skipping {sh['file']} (not rendered)", file=sys.stderr)
                continue
            done += 1
            full, _ = _data_uri(p, full_px, 86)
            thumb, (tw, th) = _data_uri(p, thumb_px, 82)
            tag = f'{sr["name"]} · {sh["tag"]}'
            cards.append(
                f'<article class="card" tabindex="0" role="button" aria-label="Open {e(sh["title"])}" '
                f'data-full="{full}" data-title="{e(sh["title"])}" data-tag="{e(tag)}">'
                f'<img src="{thumb}" width="{tw}" height="{th}" alt="{e(sh["title"])} map sheet" loading="lazy">'
                f'{head}{facts}</article>')
        planned = sum(1 for sh in sr["sheets"] if sh.get("planned"))
        about = "".join(f'<p class="about">{e(t)}</p>' for t in sr["about"])
        specs = '<dl class="specs">' + "".join(f"<dt>{e(k)}</dt><dd>{e(v)}</dd>" for k, v in sr["specs"]) + "</dl>"
        count = f"{done} sheet{'s' if done != 1 else ''}" + (f" · {planned} in progress" if planned else "")
        cover, (cw, ch) = _data_uri(OUT / sr["cover"], cover_px, 84)
        homes.append(
            f'<div class="series"><a class="cover" href="#{sr["id"]}" aria-label="Open the {e(sr["name"])}">'
            f'<img src="{cover}" width="{cw}" height="{ch}" alt="{e(sr["name"])} cover sheet"></a>'
            f'<div><h2>{e(sr["name"])}</h2><p class="lede">{e(sr["lede"])}</p>{about}{specs}'
            f'<p class="count">{count}</p><a class="go" href="#{sr["id"]}">View the series &rarr;</a></div></div>')
        pages.append(
            f'<div class="view" id="view-{sr["id"]}" data-title="{e(sr["name"])} · Map Gallery">'
            f'<div class="page-head"><a class="back" href="#">&larr; All series</a><h1>{e(sr["name"])}</h1>'
            f'<p class="lede">{e(sr["lede"])}</p>{about}{specs}</div>'
            f'<section><div class="grid">{"".join(cards)}</div></section></div>')
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Map Gallery</title>
<meta name="claude:search" content="A map gallery organised by series: an Island Series of nautical relief charts (Nova Scotia, Iceland, Kerguelen), Coastal Charts (Powell River, British Columbia), a Delta Series of satellite views of deltas and marshes (Okavango, Thames Marshes, Yukon; Duwamish planned) and a Watershed Series of whole river basins in moss tones (Thames, Seine). The home page shows one cover sheet per series with its description; each series opens a grid of its sheets, which open large and zoom to full size.">
<style>{CSS}</style></head>
<body>
<div class="view" id="view-home" data-title="Map Gallery">
<header><h1>MAP GALLERY</h1>
<p>Four series of map sheets, each with its own style. Open a series to see its sheets; click any sheet
to view it large, click again for full size, and use the arrow keys to move between sheets.</p></header>
<section>{"".join(homes)}</section></div>
{"".join(pages)}
<footer>Elevation: Terrain Tiles (Mapzen, AWS Open Data) from SRTM, GMTED2010, ETOPO1 and national DEMs.
Place names: GeoNames (CC BY 4.0). Roads and rivers: Natural Earth. Lakes and surface water: JRC Global
Surface Water (EC JRC / Google). Imagery: Landsat 8–9 Collection 2 Level-2, courtesy of the U.S. Geological
Survey, and Copernicus Sentinel data, via Microsoft Planetary Computer. Not for navigation.</footer>
<div id="viewer" role="dialog" aria-modal="true" aria-label="Map viewer">
<div id="stage"><img id="big" alt=""></div>
<div id="bar"><div class="t" id="cap"></div><div class="btns">
<button id="prev" aria-label="Previous sheet">&larr; Prev</button><button id="next" aria-label="Next sheet">Next &rarr;</button>
<button id="close" aria-label="Close viewer">Close</button></div></div></div>
<script>{JS}</script>
</body></html>"""
    Path(out).write_text(doc, encoding="utf-8")
    return out


if __name__ == "__main__":
    o = build()
    print(o, f"{o.stat().st_size / 1e6:.1f} MB")
