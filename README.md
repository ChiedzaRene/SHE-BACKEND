# SHE Management System - Backend

FastAPI backend for the Glow Petroleum **Safety, Health & Environment** dashboard: incidents,
corrective actions, audits, inspections, legal compliance, trainings, scorecards and site
performance (TRIR / LTIFR).

## Setup

```bash
python -m venv venv && source venv/bin/activate      # Windows: .\venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env                                  # then fill in the values
uvicorn main:app --reload
```

Required environment variables (see `.env.example`):

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL (or SQLite for local tests) connection string |
| `SECRET_KEY` | JWT signing key, **32+ characters**. The app refuses to start without it. Generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ENABLE_DOCS` | `true` to expose `/docs` and `/redoc` (off by default) |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Token lifetime, default 480 |
| `EXTRA_CORS_ORIGINS` | Extra allowed frontend origins, comma-separated |
| `SENTRY_DSN` | Optional error monitoring (`pip install sentry-sdk`) |

## First user

There are no default accounts and no credentials in the repo. Create the first admin with:

```bash
python create_user.py --email you@example.com --role super_admin --name "Your Name"
```

Roles: `super_admin`, `admin`, `she_team`, `site_manager` (site managers only see their own site).

## Running with Docker

`docker-compose.yml` runs the whole portal in three containers: **db** (PostgreSQL 16),
**backend** (this API) and **frontend** (the React app served by nginx, which also forwards
`/api/*` to the backend, so the browser only talks to one address). Check out the frontend
repository next to this one:

```
SHE-BACKEND/    <- this repo, run the commands here
SHE-FRONTEND/
```

```bash
cp .docker.env.example .docker.env     # fill in POSTGRES_PASSWORD and SECRET_KEY
docker compose --env-file .docker.env up -d --build
docker compose --env-file .docker.env exec backend \
    python create_user.py --email you@example.com --role super_admin --name "Your Name"
# open http://localhost:8080
```

* Tables are created on first start, as on Render. Data lives in the `db-data` volume and uploaded
  files in the `uploads` volume, so both survive `docker compose down` (add `-v` to wipe them).
* Only the frontend port (default 8080, `FRONTEND_PORT`) is published. Uncomment the `ports:` lines in
  `docker-compose.yml` to reach the API on 8000 or the database on 5432 directly.
* `.docker.env` holds secrets and is git-ignored. Never commit it.
* Each repo also builds on its own: `docker build -t she-backend .` here, and
  `docker build --build-arg REACT_APP_API_URL=https://your-api -t she-frontend .` in SHE-FRONTEND
  (the nginx config there expects a backend reachable as `backend:8000`).

## Safety metrics

TRIR and LTIFR are calculated in `services/safety_metrics.py` and nowhere else, per 200,000 hours:

* **Recordable incident** = an incident of type `injury`
* **Lost-time injury** = a recordable incident with `lost_time_days > 0`
* **Hours worked** are entered monthly per site by the SHE team (`PUT /site-hours/`)
* Only months with hours entered count. A site with no hours has a rate of `null` (shown as N/A).

`GET /incidents/metrics/by-site?period=12m|ytd` returns every site's figures in one call.

## Incident investigation workflow

Incident intake is accepted as the `incident_intake` object on `POST /incidents/` and can be
partially updated with `PUT /incidents/{id}`. The response includes `incident_intake` and an
`incident_workflow` object. Workflow updates are also partial:

```json
{
  "incident_workflow": {
    "status": "assigned",
    "investigation_team": "Jane Doe; John Smith",
    "team_details": "SHE officer and operations representative",
    "assignment_date": "2026-10-21T09:00:00"
  }
}
```

Stages must move in order: `reported`, `assigned`, `investigating`, `causes_recorded`, `closed`,
`report_finalised`. SHE users (`she_team`, `admin`, `super_admin`) manage the workflow. Site
managers create and view incidents for their own site. Operations Managers may only add
`operations_manager_comment` to fatal incidents. Moving to `causes_recorded`, `closed`, or
`report_finalised` requires evidence, up to three causes, root cause, corrective action, and
lessons learnt. Finalisation also requires one of `preliminary_investigation`,
`interim_corrective_action`, `full_investigation`, or `full_corrective_action`; fatal incidents
also require Operations Manager comments.

`GET /incidents/{id}/workflow-history` returns the chronological audit records. Each record stores
the acting user, timestamp, previous stage, new stage, and changed fields. Existing incident list,
detail, create, update, site, and metrics endpoints remain compatible.

## Site trainings

`POST /trainings/record` is open to site managers for their own site only. Their trainings count straight away but have
`status = "submitted"` until the SHE team calls `POST /trainings/{id}/review` with `{"decision": "verify"}`, or
`{"decision": "return", "note": "..."}` to send it back. The site then fixes it with `POST /trainings/{id}/resubmit`
(multipart, file optional). Trainings the SHE team records are `verified` at once; sent-back ones are left out of the
training coverage figure. Older trainings are migrated as `verified`.

## Reports

`GET /reports/{kind}` where kind is `performance` (monthly, per site or all sites), `compliance`,
`incidents` (register with date, type and severity filters) or `leaderboard` (site comparison).
Add `format=csv` or `format=pdf` to download; the default `json` powers the on-screen view.
All three come from one builder (`services/reports.py`), so they always agree.

* Site managers are limited to their own site and cannot run the site comparison.
* CSV cells that start with `=`, `+`, `-` or `@` are neutralised so Excel cannot run them as formulas.
* CSV and PDF downloads are recorded in the audit log (`EXPORT_REPORT`); on-screen views are not.

## Settings

* `POST /auth/change-password` and `PATCH /users/me` let any user change their own password and name
  (wrong current password returns 400, never 401, so the frontend does not sign the user out).
* `GET/PUT /settings/safety-targets`: the TRIR/LTIFR warning limits (default 1.5 / 0.5 per 200,000 hours).
  Everyone can read them; admins can change them, and every change is audited. Reports use them too.
* `GET /audit-logs/` (super admin only): newest first, filter by `email` (exactly one person), `user` (part of
  an email), `action`, `resource`, `start`, `end`; page with `limit`/`offset`; total in `X-Total-Count`.
* `GET /audit-logs/person?email=`: one person's trail at a glance (total, first/last activity, last sign-in,
  failed sign-ins, what they did). `GET /audit-logs/facets`: the actions, sections and **every person**
  (accounts, plus removed accounts that still have history) with plain-English names
  (`services/audit_labels.py`; a test fails if a new action is added without a label).
* **What is recorded:** every change to incidents, corrective actions, audits, inspections, legal records and
  scorecards, trainings, sites, hours, users and settings, plus **sign-ins and failed sign-ins** (the typed
  password is never stored). Report downloads are recorded too.

## Deleting users

Admins can delete users (not super admins; only a super admin can). A user who has recorded incidents,
audits, inspections, legal or training records, scorecards or hours can't be deleted: the API answers `409`
with what they recorded and suggests deactivating the account (`is_active: false`), which blocks sign-in but
keeps their records attributed.

## Password security

* **Sign out everywhere:** each user has a `token_version`, bumped whenever their password changes or is
  reset. Tokens carry the version they were issued with, so older sessions stop working. When you change
  your *own* password the response includes a fresh token so that session continues.
* **Forced change:** accounts an admin creates, and accounts whose password an admin resets, are flagged
  `must_change_password`. Until the user picks their own password the API answers `403` with code
  `password_change_required` for everything except `GET/PATCH /users/me` and `POST /auth/change-password`.
  An admin setting their *own* password through the Users page is a normal change (nothing forced).
* **Audit:** admin resets are logged as `RESET_PASSWORD` (never the password).
* The two new columns are added to existing databases automatically at startup (`services/migrations.py`);
  tokens issued before this feature keep working until their normal expiry.

## API notes

* List endpoints accept optional `?limit=&offset=`; with a limit the total is returned in the
  `X-Total-Count` header. Without a limit they return everything, as before.
* Inspection files are served from `/uploads/inspections/{file}` to logged-in users with access
  to that site. Allowed types: JPG, PNG, PDF (10 MB max).
* Uploads are stored on local disk, which is wiped on every Render redeploy. Move them to object
  storage before relying on them.

## Tests and CI

```bash
pytest -q
ruff check . --select E9,F63,F7,F82
```

GitHub Actions runs both on every pull request. `backup.py` writes a JSON backup of the main
tables (password hashes are excluded and the file is created owner-only).

## Housekeeping

- **Audit log retention:** entries older than `AUDIT_RETENTION_DAYS` (default 730, about two years) are deleted when the server starts and then once a day.
- **Garbled text (`&amp;`):** older records saved before the sanitiser fix may show `&amp;`, `&lt;` or `&gt;`. Preview with `python fix_escaped_text.py`, then repair with `python fix_escaped_text.py --apply` (run `python backup.py` first).
- **Sign-in limits:** 8 wrong passwords per account in 5 minutes locks that account briefly; there is also a generous per-IP ceiling (60 sign-ins a minute).
