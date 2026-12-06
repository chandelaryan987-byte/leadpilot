# LeadPilot — Vercel deployment

A serverless Python/Flask version of the Global Business Lead Finder. Uses OpenStreetMap Nominatim + Overpass for public business listings and Supabase Postgres for persistent saved leads. No fake contact details are generated.

## 1. Create the Supabase database

1. Create a project at https://supabase.com (free tier availability/limits apply).
2. Open **SQL Editor**, paste `supabase_schema.sql`, and run it.
3. Open **Project Settings → API**. Copy the Project URL and the `service_role` secret key. Keep the service-role key private.

## 2. Put this project on GitHub

Upload the contents of this folder to a new GitHub repository. The repository root must contain `vercel.json`, `requirements.txt`, `leadfinder_app.py`, and `api/index.py`.

## 3. Deploy on Vercel

1. In Vercel choose **Add New → Project**, import the GitHub repository.
2. In **Environment Variables**, add:
   - `SUPABASE_URL` = your Supabase Project URL
   - `SUPABASE_SERVICE_ROLE_KEY` = your Supabase service-role secret
   - `OSM_USER_AGENT` = `LeadPilot/1.0 (contact: your-email@example.com)` (replace with a real contact email)
3. Deploy. If environment variables are added after deployment, redeploy.

## 4. Verify

- Open `/health`; it should return `status: ok` and `database_configured: true`.
- Search for `dentist` in `Mumbai, India`.
- Open `/history` and `/export` to verify persistence and CSV export.

## Notes

- Overpass is a community-operated public service. It can rate-limit or return temporary 429/502/504 errors; the app tries two endpoints sequentially and reports failures instead of presenting them as zero results.
- OSM coverage is incomplete. Phone numbers and websites are shown only when mapped in OSM.
- Serverless function duration is limited by the Vercel plan. The function requests up to 60 seconds; the plan's maximum duration still applies.
- The Supabase service-role key bypasses Row Level Security. It is used only server-side via environment variables and must never be placed in browser JavaScript or committed to GitHub.
