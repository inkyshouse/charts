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

SECTIONS = [
    ("Island Series", "Nautical relief charts of three islands, one series style: muted height and depth "
     "tints over hillshade, contours, soundings, a degree border and a locator globe. Each sheet is drawn "
     "in a Lambert conformal conic projection fitted to its island, so the scale bars hold across the sheet.", [
        dict(file="chart-nova-scotia.png", title="Nova Scotia", sub="with Cape Breton Island",
             tag="Island Series · Sheet 1 of 3",
             facts=["Lambert conformal conic, 43°54′N and 46°30′N", "Relief and bathymetry, main roads, ferries",
                    "Print: 20 × 20 in"]),
        dict(file="chart-iceland.png", title="Iceland", sub="Ísland",
             tag="Island Series · Sheet 2 of 3",
             facts=["Lambert conformal conic, 64°15′N and 65°45′N", "Ring Road and route numbers, ice caps",
                    "Print: 20 × 20 in"]),
        dict(file="chart-kerguelen.png", title="Kerguelen Islands", sub="Îles Kerguelen",
             tag="Island Series · Sheet 3 of 3",
             facts=["Lambert conformal conic, 49°47′S and 48°45′S", "French place names, Cook ice cap",
                    "Print: 20 × 20 in"]),
    ]),
    ("Coast of British Columbia", "The same chart style taken in close, on the Mercator projection that "
     "sea charts use: the Malaspina Strait with the mountains above Powell River.", [
        dict(file="chart-powell-river.png", title="Powell River", sub="Malaspina Strait, with Texada and Savary Islands",
             tag="Coast of British Columbia",
             facts=["Mercator, true scale at 49°46′N", "Lakes from JRC Global Surface Water, streams traced "
                    "from elevation", "Highway 101, BC Ferries routes and the Savary water taxi",
                    "Print: 20 × 24 in"]),
    ]),
    ("Delta Series", "Real satellite imagery rather than drawn relief: each sheet is a cloud-free mosaic of "
     "Landsat 8–9 scenes, with the river's channels, a long profile and the whole watershed.", [
        dict(file="delta-okavango-delta.png", title="Okavango Delta", sub="Botswana",
             tag="Delta Series · Sheet 1 of 3",
             facts=["Landsat shortwave infrared (bands 6, 5, 4), 35 scenes, Jul–Sep 2025",
                    "Distributary channels, yearly flood chart", "River profile from the Cubango's source to "
                    "Maun; watershed 231,000 km²"]),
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
@media (prefers-reduced-motion: reduce) { .card { transition:none; } }
"""

JS = """
const cards=[...document.querySelectorAll('.card')], V=document.getElementById('viewer'),
      S=document.getElementById('stage'), I=document.getElementById('big'), T=document.getElementById('cap');
let k=0;
function show(i){ k=(i+cards.length)%cards.length; const c=cards[k];
  I.src=c.dataset.full; I.alt=c.dataset.title; T.innerHTML=c.dataset.title+'<span>'+c.dataset.tag+'</span>';
  S.classList.remove('full'); V.classList.add('open'); document.body.style.overflow='hidden'; }
function hide(){ V.classList.remove('open'); document.body.style.overflow=''; cards[k].focus(); }
cards.forEach((c,i)=>{ c.addEventListener('click',()=>show(i));
  c.addEventListener('keydown',e=>{ if(e.key==='Enter'||e.key===' '){ e.preventDefault(); show(i);} }); });
I.addEventListener('click',e=>{ const r=I.getBoundingClientRect(), fx=(e.clientX-r.left)/r.width, fy=(e.clientY-r.top)/r.height;
  S.classList.toggle('full');
  if(S.classList.contains('full')){ S.scrollLeft=fx*I.naturalWidth-S.clientWidth/2; S.scrollTop=fy*I.naturalHeight-S.clientHeight/2; } });
document.getElementById('prev').onclick=()=>show(k-1);
document.getElementById('next').onclick=()=>show(k+1);
document.getElementById('close').onclick=hide;
document.addEventListener('keydown',e=>{ if(!V.classList.contains('open')) return;
  if(e.key==='Escape') hide(); else if(e.key==='ArrowRight') show(k+1); else if(e.key==='ArrowLeft') show(k-1); });
"""


def _data_uri(path, width, quality):
    im = Image.open(path).convert("RGB")
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality, optimize=True, progressive=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(), im.size


def build(out=OUT / "gallery.html", full_px=1800, thumb_px=760):
    parts = []
    for name, blurb, sheets in SECTIONS:
        cards = []
        for s in sheets:
            p = OUT / s["file"]
            if not p.exists():
                print(f"  gallery: skipping {s['file']} (not rendered)", file=sys.stderr)
                continue
            full, _ = _data_uri(p, full_px, 86)
            thumb, (tw, th) = _data_uri(p, thumb_px, 82)
            e = html.escape
            cards.append(
                f'<article class="card" tabindex="0" role="button" aria-label="Open {e(s["title"])}" '
                f'data-full="{full}" data-title="{e(s["title"])}" data-tag="{e(s["tag"])}">'
                f'<img src="{thumb}" width="{tw}" height="{th}" alt="{e(s["title"])} map sheet" loading="lazy">'
                f'<div class="tag">{e(s["tag"])}</div><h3>{e(s["title"])}</h3><div class="sub">{e(s["sub"])}</div>'
                "<ul>" + "".join(f"<li>{e(f)}</li>" for f in s["facts"]) + "</ul></article>")
        if cards:
            parts.append(f"<section><h2>{html.escape(name)}</h2><p>{html.escape(blurb)}</p>"
                         f'<div class="grid">{"".join(cards)}</div></section>')
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Map Gallery</title>
<meta name="claude:search" content="A gallery of finished map sheets: nautical relief charts of Nova Scotia, Iceland and the Kerguelen Islands, a Mercator chart of the Powell River coast, and a Landsat satellite map of the Okavango Delta. Click a sheet to open it large and zoom to full size; arrow keys move between sheets. Styled like a printed atlas or chart catalogue.">
<style>{CSS}</style></head>
<body>
<header><h1>MAP GALLERY</h1>
<p>Island relief charts, the Powell River coast and the Okavango Delta from Landsat. Click any sheet to open it;
click the open sheet to see it at full size, and use the arrow keys to move between sheets.</p></header>
{"".join(parts)}
<footer>Elevation: Terrain Tiles (Mapzen, AWS Open Data) from SRTM, GMTED2010, ETOPO1 and national DEMs.
Place names: GeoNames (CC BY 4.0). Roads: Natural Earth. Lakes and surface water: JRC Global Surface Water
(EC JRC / Google). Imagery: Landsat 8–9 Collection 2 Level-2, courtesy of the U.S. Geological Survey, via
Microsoft Planetary Computer. Not for navigation.</footer>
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
