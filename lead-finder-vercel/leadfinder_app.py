import csv, io, json, os, re, urllib.parse, urllib.request
from datetime import datetime, timezone
from flask import Flask, request, redirect, Response, render_template_string

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 32 * 1024
USER_AGENT = os.getenv('OSM_USER_AGENT', 'GlobalBusinessLeadFinder/3.0 (Vercel hosted app; contact: configure OSM_USER_AGENT)')
OVERPASS_ENDPOINTS = [
    'https://overpass.kumi.systems/api/interpreter',
    'https://overpass-api.de/api/interpreter',
]
CATEGORY_TAGS = {
    'dentist': [('amenity','dentist'),('healthcare','dentist')],
    'doctor': [('amenity','doctors'),('healthcare','doctor')],
    'clinic': [('amenity','clinic'),('healthcare','clinic')],
    'hospital': [('amenity','hospital'),('healthcare','hospital')],
    'pharmacy': [('amenity','pharmacy'),('healthcare','pharmacy')],
    'cafe': [('amenity','cafe')], 'restaurant': [('amenity','restaurant')],
    'hotel': [('tourism','hotel')], 'school': [('amenity','school')],
    'gym': [('leisure','fitness_centre')], 'fitness centre': [('leisure','fitness_centre')],
    'supermarket': [('shop','supermarket')],
    'grocery': [('shop','supermarket'),('shop','convenience')],
    'salon': [('shop','beauty'),('shop','hairdresser')],
    'beauty salon': [('shop','beauty')], 'hair salon': [('shop','hairdresser')],
    'plumber': [('craft','plumber')], 'car repair': [('shop','car_repair'),('craft','car_repair')],
    'veterinary': [('amenity','veterinary'),('healthcare','veterinary')],
    'vet': [('amenity','veterinary'),('healthcare','veterinary')],
}

def fetch(url, data=None, timeout=12):
    req = urllib.request.Request(url, data=data, headers={'User-Agent': USER_AGENT, 'Accept':'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8')

def city_bbox(city):
    url = 'https://nominatim.openstreetmap.org/search?' + urllib.parse.urlencode({'q':city,'format':'json','limit':1})
    result = json.loads(fetch(url, timeout=10))
    if not result: raise RuntimeError(f'City "{city}" was not found by OpenStreetMap.')
    bb = result[0].get('boundingbox')
    if not bb or len(bb) != 4: raise RuntimeError('OpenStreetMap did not return a usable city boundary.')
    return [float(x) for x in bb]

def make_query(keyword, bbox):
    a,b,c,d = bbox; area=f'({a},{c},{b},{d})'; tags=CATEGORY_TAGS.get(keyword.lower().strip())
    if tags: clauses='\n'.join(f'  nwr["{k}"="{v}"]{area};' for k,v in tags)
    else: clauses=f'  nwr["name"~"{re.escape(keyword.strip())}",i]{area};'
    return f'[out:json][timeout:20];\n(\n{clauses}\n);\nout center tags 80;'

def osm_search(keyword, bbox):
    payload=urllib.parse.urlencode({'data':make_query(keyword,bbox)}).encode()
    errors=[]
    for endpoint in OVERPASS_ENDPOINTS:
        try:
            data=json.loads(fetch(endpoint,payload,timeout=18)); leads=[]; seen=set()
            for el in data.get('elements',[]):
                t=el.get('tags',{}); name=t.get('name') or t.get('brand') or t.get('operator')
                if not name: continue
                key=(el.get('type'),el.get('id'))
                if key in seen: continue
                seen.add(key)
                addr=', '.join(x for x in [t.get('addr:housenumber'),t.get('addr:street'),t.get('addr:suburb'),t.get('addr:city'),t.get('addr:postcode')] if x)
                leads.append({'business_name':name,'phone':t.get('phone') or t.get('contact:phone',''),'address':addr,'website':t.get('website') or t.get('contact:website',''),'city':'','keyword':keyword,'source':'OpenStreetMap','osm_type':el.get('type',''),'osm_id':str(el.get('id','')),'lat':el.get('lat') or (el.get('center') or {}).get('lat'),'lon':el.get('lon') or (el.get('center') or {}).get('lon')})
            return leads
        except Exception as e: errors.append(f'{endpoint}: {e}')
    raise RuntimeError('All Overpass servers failed. ' + ' | '.join(errors))

def supabase_request(method, path, payload=None, prefer=None):
    url=os.getenv('SUPABASE_URL','').rstrip('/')
    key=os.getenv('SUPABASE_SERVICE_ROLE_KEY','')
    if not url or not key: raise RuntimeError('Database is not connected yet. Add SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in Vercel Environment Variables.')
    body=json.dumps(payload).encode() if payload is not None else None
    headers={'apikey':key,'Authorization':f'Bearer {key}','Content-Type':'application/json'}
    if prefer: headers['Prefer']=prefer
    req=urllib.request.Request(url+'/rest/v1/'+path,data=body,headers=headers,method=method)
    try:
        with urllib.request.urlopen(req,timeout=12) as r:
            raw=r.read().decode(); return json.loads(raw) if raw else []
    except Exception as e:
        detail=''
        if hasattr(e,'read'):
            try: detail=e.read().decode()[:500]
            except: pass
        raise RuntimeError(f'Supabase database error: {e} {detail}')

BASE='''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{{ title }} · LeadPilot</title><style>
:root{font-family:Inter,system-ui,Arial;color:#172033;background:#f4f7fb}*{box-sizing:border-box}body{margin:0}.wrap{max-width:1120px;margin:auto;padding:34px 22px}.top{display:flex;align-items:center;justify-content:space-between;margin-bottom:28px}.brand{display:flex;gap:13px;align-items:center}.logo{width:46px;height:46px;border-radius:14px;background:linear-gradient(135deg,#2563eb,#0d9488);color:white;display:grid;place-items:center;font-weight:900;font-size:20px}.brand h1{font-size:21px;margin:0}.brand p{margin:3px 0;color:#718096;font-size:13px}.pill{background:#e7f8f1;color:#08764c;padding:7px 11px;border-radius:20px;font-size:12px;font-weight:700}.panel{background:white;border:1px solid #e3e9f1;border-radius:18px;padding:25px;margin-bottom:20px;box-shadow:0 8px 25px #1e293b08}.hero h2{font-size:27px;margin:0 0 8px}.muted{color:#718096}.form{display:grid;grid-template-columns:1fr 1fr auto;gap:14px;align-items:end;margin-top:22px}.field label{display:block;font-size:13px;font-weight:700;margin-bottom:8px}.field input{width:100%;border:1px solid #d8e0eb;border-radius:10px;padding:13px 14px;font-size:15px}.btn{border:0;border-radius:10px;padding:13px 18px;font-weight:700;text-decoration:none;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;font-size:14px}.primary{background:#2563eb;color:#fff}.light{background:#eef2f7;color:#263449}.green{background:#079669;color:white}.actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:18px}.notice{padding:14px 16px;border-radius:11px;margin:16px 0;background:#eff6ff;color:#1d4ed8}.error{background:#fff1f2;color:#be123c}.success{background:#ecfdf5;color:#047857}.lead{padding:17px 0;border-bottom:1px solid #edf1f5;display:flex;justify-content:space-between;gap:16px}.lead:last-child{border:0}.lead strong{display:block;margin-bottom:5px}.tag{font-size:11px;color:#8a5a00;background:#fff4d6;padding:5px 8px;border-radius:20px;height:max-content}.stats{display:flex;gap:12px;margin-top:20px}.stat{background:#f6f8fc;border-radius:12px;padding:15px;flex:1}.stat b{display:block;font-size:23px}.small{font-size:12px;color:#718096}.tablewrap{overflow:auto}table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:12px;border-bottom:1px solid #edf1f5}th{color:#718096;font-size:11px;text-transform:uppercase}@media(max-width:700px){.form{grid-template-columns:1fr}.top{align-items:flex-start}.stats{flex-direction:column}.wrap{padding:20px 14px}.hero h2{font-size:23px}}
</style></head><body><main class="wrap"><header class="top"><div class="brand"><div class="logo">L</div><div><h1>LeadPilot</h1><p>Global Business Lead Finder</p></div></div><span class="pill">OPEN DATA · OSM</span></header>{% block body %}{% endblock %}<p class="small" style="text-align:center;margin-top:28px">Data © OpenStreetMap contributors · ODbL · Contact details may be incomplete.</p></main></body></html>'''

@app.get('/')
def home():
    return render_template_string(BASE.replace('{% block body %}{% endblock %}', '''<section class="panel hero"><h2>Find real businesses. Build your pipeline.</h2><p class="muted">Search public OpenStreetMap business listings by category and city. Only published data is shown — no fabricated contacts.</p><form class="form" method="post" action="/search"><div class="field"><label>Business category</label><input name="keyword" placeholder="e.g. dentist, cafe, plumber" required maxlength="50"></div><div class="field"><label>City</label><input name="city" placeholder="e.g. Mumbai, India" required maxlength="50"></div><button class="btn primary" type="submit">Search businesses →</button></form><div class="actions"><a class="btn light" href="/history">Saved leads</a><a class="btn green" href="/export">Export CSV</a></div></section><section class="panel"><h3 style="margin:0 0 8px">How it works</h3><p class="muted" style="margin:0">1. Enter a business category and city. 2. We query OpenStreetMap public data. 3. Available business details can be saved to your connected database and exported.</p></section>'''), title='Business search')

@app.post('/search')
def search():
    keyword=(request.form.get('keyword') or '').strip(); city=(request.form.get('city') or '').strip()
    if not keyword or not city or len(keyword)>50 or len(city)>50 or not re.fullmatch(r"[a-zA-Z0-9\s\-&.,'()]+",keyword) or not re.fullmatch(r"[a-zA-Z0-9\s\-.,'()]+",city):
        return render_template_string(BASE.replace('{% block body %}{% endblock %}', '<section class="panel"><div class="notice error">Invalid input. Enter a valid business category and city.</div><a class="btn light" href="/">Go back</a></section>'),title='Invalid search'),400
    try:
        bbox=city_bbox(city); leads=osm_search(keyword,bbox)
        for x in leads: x['city']=city
        saved=0; db_note=''
        if leads:
            try:
                # Unique OSM identity avoids duplicate records across repeated searches.
                result=supabase_request('POST','leads?on_conflict=osm_type,osm_id',leads,'resolution=ignore-duplicates,return=representation')
                saved=len(result)
            except Exception as e: db_note=str(e)
        content=''
        if leads:
            for x in leads:
                website=f'<a href="{x["website"]}" target="_blank" rel="noopener noreferrer">Website</a>' if x['website'].startswith(('https://','http://')) else '<span class="small">No website listed</span>'
                content+=f'<article class="lead"><div><strong>{esc(x["business_name"])}</strong><div class="muted small">{esc(x["phone"] or "No phone listed")} · {esc(x["address"] or "No address listed")}</div><div style="margin-top:7px">{website}</div></div><span class="tag">OSM</span></article>'
        else: content='<p class="muted">Provider returned successfully, but no matching mapped businesses were found. Try a broader category or nearby city.</p>'
        alert=f'<div class="notice success">Found {len(leads)} businesses. {saved} new records saved.</div>' if not db_note else f'<div class="notice error">Found {len(leads)} businesses, but saving failed: {esc(db_note)}</div>'
        body=f'<section class="panel"><h2>Results: {esc(keyword)} in {esc(city)}</h2><p class="muted small">Source: OpenStreetMap · Missing fields are not guessed.</p>{alert}<div>{content}</div><div class="actions"><a class="btn light" href="/">New search</a><a class="btn primary" href="/history">Saved leads</a></div></section>'
        return render_template_string(BASE.replace('{% block body %}{% endblock %}',body),title='Search results')
    except Exception as e:
        body=f'<section class="panel"><h2>Search unavailable</h2><div class="notice error">{esc(e)}</div><p class="muted">No leads were saved because the provider did not return a valid result.</p><a class="btn light" href="/">Try again</a></section>'
        return render_template_string(BASE.replace('{% block body %}{% endblock %}',body),title='Search unavailable'),502

def esc(v):
    import html
    return html.escape(str(v or ''))

@app.get('/history')
def history():
    try:
        rows=supabase_request('GET','leads?select=*&order=created_at.desc&limit=500')
        trs=''.join(f'<tr><td>{esc(x.get("business_name"))}</td><td>{esc(x.get("phone") or "-")}</td><td>{esc(x.get("address") or "-")}</td><td>{esc(x.get("city") or "-")}</td><td>{esc(x.get("website") or "-")}</td></tr>' for x in rows)
        body=f'<section class="panel"><h2>Saved leads</h2><p class="muted">{len(rows)} records (latest 500)</p><div class="tablewrap"><table><thead><tr><th>Business</th><th>Phone</th><th>Address</th><th>City</th><th>Website</th></tr></thead><tbody>{trs or "<tr><td colspan=5>No leads saved yet.</td></tr>"}</tbody></table></div><div class="actions"><a class="btn light" href="/">Back</a><a class="btn green" href="/export">Export CSV</a></div></section>'
    except Exception as e: body=f'<section class="panel"><h2>Database not connected</h2><div class="notice error">{esc(e)}</div><a class="btn light" href="/">Back</a></section>'
    return render_template_string(BASE.replace('{% block body %}{% endblock %}',body),title='Saved leads')

@app.get('/export')
def export():
    try:
        rows=supabase_request('GET','leads?select=*&order=created_at.desc&limit=5000')
        out=io.StringIO(); w=csv.writer(out); w.writerow(['Business','Phone','Address','Website','City','Category','Source','OSM Type','OSM ID','Latitude','Longitude','Created At'])
        for x in rows: w.writerow([x.get(k,'') for k in ['business_name','phone','address','website','city','keyword','source','osm_type','osm_id','lat','lon','created_at']])
        return Response('\ufeff'+out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=leadpilot_leads.csv'})
    except Exception as e:
        return render_template_string(BASE.replace('{% block body %}{% endblock %}',f'<section class="panel"><h2>Export unavailable</h2><div class="notice error">{esc(e)}</div><a class="btn light" href="/">Back</a></section>'),title='Export unavailable'),503

@app.get('/health')
def health(): return {'status':'ok','app':'LeadPilot','database_configured':bool(os.getenv('SUPABASE_URL') and os.getenv('SUPABASE_SERVICE_ROLE_KEY'))}
