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
