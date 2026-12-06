import csv
import io
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from flask import Flask, request, Response, render_template_string

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024

USER_AGENT = os.getenv(
    "OSM_USER_AGENT",
    "LeadPilot/1.0 (business directory search; configure OSM_USER_AGENT)"
)

# Public Overpass instances. They are community-run services and can be busy.
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]

CATEGORY_TAGS = {
    "dentist": [("amenity", "dentist"), ("healthcare", "dentist")],
    "doctor": [("amenity", "doctors"), ("healthcare", "doctor")],
    "clinic": [("amenity", "clinic"), ("healthcare", "clinic")],
    "hospital": [("amenity", "hospital"), ("healthcare", "hospital")],
    "pharmacy": [("amenity", "pharmacy"), ("healthcare", "pharmacy")],
    "cafe": [("amenity", "cafe")],
    "restaurant": [("amenity", "restaurant")],
    "hotel": [("tourism", "hotel")],
    "school": [("amenity", "school")],
    "gym": [("leisure", "fitness_centre")],
    "fitness centre": [("leisure", "fitness_centre")],
    "supermarket": [("shop", "supermarket")],
    "grocery": [("shop", "supermarket"), ("shop", "convenience")],
    "salon": [("shop", "beauty"), ("shop", "hairdresser")],
    "beauty salon": [("shop", "beauty")],
    "hair salon": [("shop", "hairdresser")],
    "plumber": [("craft", "plumber")],
    "car repair": [("shop", "car_repair"), ("craft", "car_repair")],
    "veterinary": [("amenity", "veterinary"), ("healthcare", "veterinary")],
    "vet": [("amenity", "veterinary"), ("healthcare", "veterinary")],
}


def fetch(url, data=None, timeout=12):
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded" if data else "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read().decode("utf-8", errors="replace")
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"HTTP {response.status}")
        return raw


def city_bbox(city):
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({
        "q": city,
        "format": "json",
        "limit": 1,
    })
    result = json.loads(fetch(url, timeout=12))
    if not result:
        raise RuntimeError(f'City "{city}" was not found. Try adding the country name.')
    bbox = result[0].get("boundingbox")
    if not bbox or len(bbox) != 4:
        raise RuntimeError("The location service did not return a usable city boundary.")
    return [float(value) for value in bbox]


def make_query(keyword, bbox):
    south, north, west, east = bbox
    area = f"({south},{west},{north},{east})"
    tags = CATEGORY_TAGS.get(keyword.lower().strip())

    if tags:
        clauses = "\n".join(
            f'  nwr["{key}"="{value}"]{area};'
            for key, value in tags
        )
    else:
        safe_keyword = keyword.replace("\\", "\\\\").replace('"', '\\"')
        clauses = f'  nwr["name"~"{safe_keyword}",i]{area};'

    return (
        "[out:json][timeout:18];\n"
        "(\n"
        f"{clauses}\n"
        ");\n"
        "out center tags 100;"
    )


def osm_search(keyword, bbox):
    payload = urllib.parse.urlencode({"data": make_query(keyword, bbox)}).encode("utf-8")
    errors = []

    # Try each independent public instance. Short bounded retries prevent one
    # overloaded provider from blocking the entire search for too long.
    for endpoint in OVERPASS_ENDPOINTS:
        for attempt in range(2):
            try:
                raw = fetch(endpoint, payload, timeout=15)
                data = json.loads(raw)
                elements = data.get("elements", [])
                leads = []
                seen = set()

                for element in elements:
                    tags = element.get("tags") or {}
                    name = tags.get("name") or tags.get("brand") or tags.get("operator")
                    if not name:
                        continue

                    osm_type = element.get("type", "")
                    osm_id = str(element.get("id", ""))
                    identity = (osm_type, osm_id)
                    if not osm_type or not osm_id or identity in seen:
                        continue
                    seen.add(identity)

                    address_parts = [
                        tags.get("addr:housenumber"),
                        tags.get("addr:street"),
                        tags.get("addr:suburb"),
                        tags.get("addr:city"),
                        tags.get("addr:postcode"),
                    ]
                    address = ", ".join(part for part in address_parts if part)

                    center = element.get("center") or {}
                    leads.append({
                        "business_name": name,
                        "phone": tags.get("phone") or tags.get("contact:phone", ""),
                        "address": address,
                        "website": tags.get("website") or tags.get("contact:website", ""),
                        "city": "",
                        "keyword": keyword,
                        "source": "OpenStreetMap",
                        "osm_type": osm_type,
                        "osm_id": osm_id,
                        "lat": element.get("lat") or center.get("lat"),
                        "lon": element.get("lon") or center.get("lon"),
                    })

                return leads

            except Exception as error:
                errors.append(f"{endpoint} (attempt {attempt + 1}): {str(error)[:180]}")
                if attempt == 0:
                    time.sleep(0.6)

    raise RuntimeError(
        "OpenStreetMap search providers are temporarily unavailable. "
        "Please retry in a minute. Provider details: " + " | ".join(errors)
    )


def supabase_request(method, path, payload=None, prefer=None):
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")

    if not url or not key:
        raise RuntimeError(
            "Database is not connected. Add SUPABASE_URL and "
            "SUPABASE_SERVICE_ROLE_KEY in Vercel Environment Variables."
        )

    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer

    req = urllib.request.Request(
        url + "/rest/v1/" + path,
        data=body,
        headers=headers,
        method=method,
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else []
    except Exception as error:
        detail = ""
        if hasattr(error, "read"):
            try:
                detail = error.read().decode("utf-8")[:500]
            except Exception:
                pass
        raise RuntimeError(f"Database request failed: {error} {detail}")


def esc(value):
    import html
    return html.escape(str(value or ""))


def layout(title, body, active="search"):
    return render_template_string(
        PAGE,
        title=title,
        body=body,
        active=active,
        db_configured=bool(
            os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        ),
    )


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#101827">
<title>{{ title }} · LeadPilot</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700;800&family=Manrope:wght@500;600;700;800&display=swap" rel="stylesheet">
<style>
:root{--bg:#f4f7fb;--ink:#172033;--muted:#718096;--line:#e5eaf1;--blue:#4568f5;--navy:#101827;--teal:#18b89a;--white:#fff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:"DM Sans",Arial,sans-serif}
a{color:inherit;text-decoration:none}
.shell{max-width:1180px;margin:auto;padding:0 26px}
.nav{height:78px;background:rgba(255,255,255,.92);border-bottom:1px solid var(--line);display:flex;align-items:center;position:sticky;top:0;z-index:10;backdrop-filter:blur(12px)}
.nav-inner{display:flex;align-items:center;justify-content:space-between;width:100%}
.brand{display:flex;align-items:center;gap:12px}
.brand-mark{height:42px;width:42px;border-radius:13px;background:linear-gradient(140deg,#5878ff,#18b89a);display:grid;place-items:center;color:white;font:800 21px Manrope;box-shadow:0 8px 18px #4568f533}
.brand-name{font:800 19px Manrope;letter-spacing:-.5px}
.brand-sub{font-size:11px;color:var(--muted);margin-top:2px;letter-spacing:1.2px;text-transform:uppercase}
.nav-links{display:flex;gap:8px;align-items:center}
.nav-link{padding:10px 14px;border-radius:10px;color:#667085;font-size:13px;font-weight:700}
.nav-link:hover,.nav-link.active{background:#eef2ff;color:#3658e8}
.nav-status{font-size:11px;color:#087b61;background:#e8fbf5;border:1px solid #c8f2e5;border-radius:30px;padding:7px 11px;font-weight:800;letter-spacing:.6px}
main{padding:42px 0 70px}
.hero{background:linear-gradient(115deg,#111c31 0%,#1c3154 62%,#174e58 100%);border-radius:25px;padding:42px 44px;color:white;position:relative;overflow:hidden;box-shadow:0 18px 50px #17203320}
.hero:after{content:"";position:absolute;width:340px;height:340px;border-radius:50%;border:1px solid #ffffff18;right:-90px;top:-160px;box-shadow:0 0 0 35px #ffffff08,0 0 0 70px #ffffff05}
.eyebrow{font-size:11px;letter-spacing:1.8px;text-transform:uppercase;color:#8ee6d3;font-weight:800}
.hero h1{font:800 clamp(30px,4vw,43px)/1.13 Manrope;margin:14px 0 12px;max-width:650px;letter-spacing:-1.4px}
.hero p{color:#c3cede;line-height:1.7;max-width:620px;margin:0;font-size:15px}
.search-card{background:white;border:1px solid var(--line);border-radius:19px;padding:25px;margin-top:-1px;box-shadow:0 12px 35px #1720330b}
.search-title{font:800 17px Manrope;margin:0 0 5px}
.search-hint{font-size:13px;color:var(--muted);margin:0 0 19px}
.form-grid{display:grid;grid-template-columns:1fr 1fr auto;gap:13px;align-items:end}
.field label{display:block;font-size:12px;font-weight:800;color:#344054;margin-bottom:8px}
.field input{width:100%;height:48px;border:1px solid #dce3ed;border-radius:11px;padding:0 14px;font:500 14px "DM Sans";outline:none;background:#fbfcfe}
.field input:focus{border-color:#7890ff;box-shadow:0 0 0 3px #4568f51a;background:white}
.btn{height:48px;padding:0 19px;border:0;border-radius:11px;display:inline-flex;align-items:center;justify-content:center;gap:8px;font:800 13px "DM Sans";cursor:pointer;transition:.18s}
.btn-primary{background:var(--blue);color:white;box-shadow:0 7px 15px #4568f52e}
.btn-primary:hover{background:#3455e5;transform:translateY(-1px)}
.btn-soft{background:#f0f3f8;color:#344054}
.btn-soft:hover{background:#e6ebf3}
.btn-green{background:#e7faf4;color:#087b61}
.quick-row{display:flex;gap:9px;align-items:center;flex-wrap:wrap;margin-top:16px}
.quick-label{font-size:11px;color:#98a2b3;font-weight:700;margin-right:2px}
.chip{font-size:11px;font-weight:700;color:#56647a;background:#f4f6fa;border:1px solid #e8edf4;padding:7px 10px;border-radius:30px}
.chip:hover{border-color:#b7c4ff;color:#3658e8}
.section-head{display:flex;align-items:end;justify-content:space-between;margin:30px 0 14px}
.section-head h2{font:800 18px Manrope;margin:0}
.section-head p{margin:4px 0 0;color:var(--muted);font-size:12px}
.info-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.info-card{background:white;border:1px solid var(--line);border-radius:16px;padding:19px}
.info-icon{height:35px;width:35px;border-radius:10px;background:#eef2ff;color:#4568f5;display:grid;place-items:center;font-size:16px;margin-bottom:13px}
.info-card h3{font:800 13px Manrope;margin:0 0 6px}
.info-card p{font-size:12px;color:var(--muted);line-height:1.6;margin:0}
.panel{background:white;border:1px solid var(--line);border-radius:18px;padding:25px;box-shadow:0 8px 25px #17203308}
.panel h1,.panel h2{font:800 22px Manrope;margin:0 0 7px;letter-spacing:-.5px}
.muted{color:var(--muted)}
.small{font-size:12px}
.notice{padding:14px 16px;border-radius:12px;margin:17px 0;font-size:13px;line-height:1.55}
.error{background:#fff1f2;color:#a51d3d;border:1px solid #ffd5dc}
.success{background:#eafaf4;color:#087b61;border:1px solid #c9f0e2}
.blue-note{background:#eff4ff;color:#3658c9;border:1px solid #dce5ff}
.result-top{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap}
.count{font:800 27px Manrope;color:#172033}
.lead-list{margin-top:12px}
.lead{display:flex;justify-content:space-between;gap:18px;padding:17px 0;border-bottom:1px solid #edf0f5}
.lead:last-child{border-bottom:0}
.lead strong{display:block;font-size:14px;margin-bottom:6px}
.lead-meta{font-size:12px;color:#7b8798;line-height:1.7}
.tag{font-size:10px;font-weight:800;letter-spacing:.7px;color:#087b61;background:#e8faf4;border-radius:30px;padding:6px 9px;height:max-content}
.actions{display:flex;gap:9px;flex-wrap:wrap;margin-top:20px}
.table-wrap{overflow:auto;margin-top:16px}
table{width:100%;border-collapse:collapse;min-width:650px;font-size:13px}
th,td{text-align:left;padding:13px 12px;border-bottom:1px solid #edf0f5}
th{font-size:10px;text-transform:uppercase;letter-spacing:.8px;color:#8994a5}
td{color:#475467}
.empty{padding:32px 15px;text-align:center;color:#8994a5;font-size:13px}
.footer{padding:25px 0 0;text-align:center;color:#98a2b3;font-size:11px}
.footer strong{color:#64748b}
@media(max-width:760px){.shell{padding:0 15px}.nav{height:68px}.nav-status{display:none}.nav-link{padding:9px}.hero{padding:30px 23px;border-radius:19px}.hero h1{font-size:31px}.form-grid{grid-template-columns:1fr}.form-grid .btn{width:100%}.search-card{padding:20px}.info-grid{grid-template-columns:1fr}.section-head{align-items:flex-start;flex-direction:column;gap:5px}.panel{padding:19px}.lead{gap:10px}.brand-name{font-size:17px}}
</style>
</head>
<body>
<header class="nav"><div class="shell nav-inner">
<a class="brand" href="/"><div class="brand-mark">L</div><div><div class="brand-name">LeadPilot</div><div class="brand-sub">Business intelligence</div></div></a>
<nav class="nav-links">
<a class="nav-link {% if active == 'search' %}active{% endif %}" href="/">Search</a>
<a class="nav-link {% if active == 'history' %}active{% endif %}" href="/history">Saved leads</a>
<a class="nav-link" href="/export">Export CSV</a>
</nav>
<span class="nav-status">● OPEN DATA · OSM</span>
</div></header>
<main class="shell">{{ body|safe }}</main>
<footer class="shell footer">Powered by <strong>OpenStreetMap</strong> · Data may be incomplete and is not independently verified.</footer>
</body></html>"""


@app.get("/")
def home():
    body = r"""
<section class="hero">
  <div class="eyebrow">Discover · Connect · Grow</div>
  <h1>Find your next customer.<br>One search at a time.</h1>
  <p>Discover real businesses from public OpenStreetMap listings. Search by category and city, review available details, and save your prospects in one place.</p>
</section>
<section class="search-card">
  <h2 class="search-title">Start your business search</h2>
  <p class="search-hint">Choose a business category and location to discover public listings.</p>
  <form method="post" action="/search">
    <div class="form-grid">
      <div class="field"><label for="keyword">BUSINESS CATEGORY</label><input id="keyword" name="keyword" placeholder="e.g. dentist, cafe, plumber" required maxlength="50"></div>
      <div class="field"><label for="city">CITY / LOCATION</label><input id="city" name="city" placeholder="e.g. Mumbai, India" required maxlength="50"></div>
      <button class="btn btn-primary" type="submit">Search businesses <span>→</span></button>
    </div>
  </form>
  <div class="quick-row"><span class="quick-label">POPULAR:</span>
    <a class="chip" href="#" onclick="fillSearch('dentist');return false">Dentists</a>
    <a class="chip" href="#" onclick="fillSearch('restaurant');return false">Restaurants</a>
    <a class="chip" href="#" onclick="fillSearch('cafe');return false">Cafes</a>
    <a class="chip" href="#" onclick="fillSearch('pharmacy');return false">Pharmacies</a>
    <a class="chip" href="#" onclick="fillSearch('salon');return false">Salons</a>
  </div>
</section>
<div class="section-head"><div><h2>A simple prospecting workflow</h2><p>Public data, organized for your next step.</p></div></div>
<section class="info-grid">
  <article class="info-card"><div class="info-icon">⌕</div><h3>Discover businesses</h3><p>Search public map listings by category and city. Try a specific category for more relevant results.</p></article>
  <article class="info-card"><div class="info-icon">▤</div><h3>Save your leads</h3><p>Store available business details in your connected database and revisit them later.</p></article>
  <article class="info-card"><div class="info-icon">↗</div><h3>Export your data</h3><p>Download saved records as a CSV file for your own workflow and follow-up process.</p></article>
</section>
<script>
function fillSearch(value){
  const field=document.getElementById('keyword');
  field.value=value;
  field.focus();
}
</script>
"""
    return layout("Business search", body, "search")


@app.post("/search")
def search():
    keyword = (request.form.get("keyword") or "").strip()
    city = (request.form.get("city") or "").strip()

    valid_keyword = re.fullmatch(r"[a-zA-Z0-9\s\-&.,'()]+", keyword)
    valid_city = re.fullmatch(r"[a-zA-Z0-9\s\-.,'()]+", city)
    if (
        not keyword or not city or len(keyword) > 50 or len(city) > 50
        or not valid_keyword or not valid_city
    ):
        body = """
        <section class="panel"><h1>Check your search details</h1>
        <div class="notice error">Enter a valid business category and city using ordinary letters and numbers.</div>
        <a class="btn btn-soft" href="/">Back to search</a></section>
        """
        return layout("Invalid search", body), 400

    try:
        bbox = city_bbox(city)
        leads = osm_search(keyword, bbox)
        for lead in leads:
            lead["city"] = city

        saved = 0
        db_note = ""
        if leads:
            try:
                result = supabase_request(
                    "POST",
                    "leads?on_conflict=osm_type,osm_id",
                    leads,
                    "resolution=ignore-duplicates,return=representation",
                )
                saved = len(result)
            except Exception as error:
                db_note = str(error)

        if leads:
            cards = []
            for lead in leads:
                website = lead.get("website", "")
                website_html = (
                    f'<a href="{esc(website)}" target="_blank" rel="noopener noreferrer">Visit website ↗</a>'
                    if website.startswith(("https://", "http://"))
                    else '<span class="muted">No website listed</span>'
                )
                cards.append(
                    '<article class="lead"><div>'
                    f'<strong>{esc(lead["business_name"])}</strong>'
                    f'<div class="lead-meta">{esc(lead.get("phone") or "Phone not listed")}<br>'
                    f'{esc(lead.get("address") or "Address not listed")}<br>{website_html}</div>'
                    '</div><span class="tag">OSM LISTING</span></article>'
                )
            results_html = "".join(cards)
            alert = (
                f'<div class="notice success">Search complete. {len(leads)} businesses found; '
                f'{saved} new records saved to your database.</div>'
                if not db_note else
                f'<div class="notice error">Found {len(leads)} businesses, but saving failed: {esc(db_note)}</div>'
            )
        else:
            results_html = '<div class="empty">No matching mapped businesses were found. Try a broader category or a nearby city.</div>'
            alert = '<div class="notice blue-note">Search completed successfully. No matching records were returned by OpenStreetMap.</div>'

        body = (
            '<section class="panel">'
            '<div class="result-top"><div><h1>Search results</h1>'
            f'<p class="muted small">{esc(keyword.title())} in {esc(city)} · Source: OpenStreetMap</p></div>'
            f'<div class="count">{len(leads)}<div class="muted small">businesses found</div></div></div>'
            f'{alert}<div class="lead-list">{results_html}</div>'
            '<div class="actions"><a class="btn btn-primary" href="/">New search →</a>'
            '<a class="btn btn-soft" href="/history">View saved leads</a>'
            '<a class="btn btn-green" href="/export">Export CSV</a></div></section>'
        )
        return layout("Search results", body, "search")

    except Exception as error:
        body = (
            '<section class="panel"><h1>Search temporarily unavailable</h1>'
            '<p class="muted">We could not retrieve valid results from the public map provider.</p>'
            f'<div class="notice error">{esc(error)}</div>'
            '<p class="muted small">No leads were saved from this failed search. Please wait briefly and try again.</p>'
            '<div class="actions"><a class="btn btn-primary" href="/">Try again</a>'
            '<a class="btn btn-soft" href="/history">Saved leads</a></div></section>'
        )
        return layout("Search unavailable", body, "search"), 502


@app.get("/history")
def history():
    try:
        rows = supabase_request(
            "GET",
            "leads?select=*&order=created_at.desc&limit=500",
        )
        table_rows = "".join(
            "<tr>"
            f"<td><strong>{esc(row.get('business_name') or row.get('name'))}</strong></td>"
            f"<td>{esc(row.get('phone') or '—')}</td>"
            f"<td>{esc(row.get('address') or '—')}</td>"
            f"<td>{esc(row.get('city') or '—')}</td>"
            f"<td>{esc(row.get('website') or '—')}</td>"
            "</tr>"
            for row in rows
        )
        if not table_rows:
            table_rows = '<tr><td colspan="5" class="empty">No saved leads yet. Run a search to get started.</td></tr>'

        body = (
            '<section class="panel"><div class="result-top"><div><h1>Saved leads</h1>'
            '<p class="muted small">Your latest saved business records</p></div>'
            f'<div class="count">{len(rows)}<div class="muted small">records loaded</div></div></div>'
            '<div class="table-wrap"><table><thead><tr><th>Business</th><th>Phone</th>'
            '<th>Address</th><th>City</th><th>Website</th></tr></thead>'
            f'<tbody>{table_rows}</tbody></table></div>'
            '<div class="actions"><a class="btn btn-primary" href="/">New search</a>'
            '<a class="btn btn-green" href="/export">Download CSV</a></div></section>'
        )
    except Exception as error:
        body = (
            '<section class="panel"><h1>Saved leads unavailable</h1>'
            f'<div class="notice error">{esc(error)}</div>'
            '<a class="btn btn-soft" href="/">Back to search</a></section>'
        )
    return layout("Saved leads", body, "history")


@app.get("/export")
def export():
    try:
        rows = supabase_request(
            "GET",
            "leads?select=*&order=created_at.desc&limit=5000",
        )
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([
            "Business", "Phone", "Address", "Website", "City", "Category",
            "Source", "OSM Type", "OSM ID", "Latitude", "Longitude", "Created At",
        ])
        for row in rows:
            writer.writerow([
                row.get("business_name") or row.get("name") or "",
                row.get("phone") or "",
                row.get("address") or "",
                row.get("website") or "",
                row.get("city") or "",
                row.get("keyword") or "",
                row.get("source") or "",
                row.get("osm_type") or "",
                row.get("osm_id") or "",
                row.get("lat") or "",
                row.get("lon") or "",
                row.get("created_at") or "",
            ])
        return Response(
            "\ufeff" + output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=leadpilot_leads.csv"},
        )
    except Exception as error:
        body = (
            '<section class="panel"><h1>Export unavailable</h1>'
            f'<div class="notice error">{esc(error)}</div>'
            '<a class="btn btn-soft" href="/history">Back to saved leads</a></section>'
        )
        return layout("Export unavailable", body, "history"), 503


@app.get("/health")
def health():
    return {
        "status": "ok",
        "app": "LeadPilot",
        "database_configured": bool(
            os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        ),
    }
