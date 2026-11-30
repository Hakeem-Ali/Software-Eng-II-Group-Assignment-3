# Postman test suite — COMP 3613 Job Board

This folder contains a stateful Postman v2.1 suite for the job-board JSON API and its server-rendered (SSR) pages. It extends the original two-request `FastStarter.postman_collection.json` (which is left untouched as evidence) rather than editing it.

## Files

| File | Purpose |
| --- | --- |
| `JobBoard.postman_collection.json` | 233 requests in 8 ordered folders. Every request has at least one `pm.test` script. |
| `JobBoard.local.postman_environment.json` | Local environment: `baseUrl`, seeded user ids, seeded credentials and seeded listing ids. |
| `FastStarter.postman_collection.json` | Original health/users collection. Superseded by the new collection. |

## Prerequisites

- Python 3 and the repository dependencies (`pip install -r requirements.txt`).
- The application running locally. `APP_PORT=5000` in `.env.example`; `PORT` in the environment overrides it. The local environment therefore uses `http://127.0.0.1:5000`.
- Postman desktop/web, or Newman. Newman is not part of the Python requirements; `npx newman ...` is used below.
- A **freshly seeded database**. The suite creates listings, applications, history and notifications and assumes clean seed state.

## Start, reset and reseed the database

Run these from the repository root (not from `postman/`):

```text
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS/Linux:
source .venv/bin/activate

pip install -r requirements.txt
Copy-Item .env.example .env        # macOS/Linux: cp .env.example .env
python manage.py init              # drops tables by default, recreates them and seeds
python manage.py run               # starts Uvicorn on the configured port
```

Notes:

- `python manage.py init` drops all tables by default. Use `python manage.py init --no-drop` if you intentionally want to keep existing data.
- `python manage.py seed` is idempotent and does **not** reset (`seed(reset=False)`). Use `python manage.py init` before a full collection run.
- `app/main.py` also calls `seed(reset=False)` on startup, so starting the app will fill missing seed rows but will not clear state created by a previous run.
- The app writes `database.db` at the repository root when using the default SQLite URI. That is normal application behaviour; this suite only writes inside `postman/`.

## Import into Postman

1. Open Postman → **Import**.
2. Import `postman/JobBoard.postman_collection.json`.
3. Import `postman/JobBoard.local.postman_environment.json`.
4. Select **Job Board - Local** as the active environment.
5. Confirm `baseUrl` resolves to `http://127.0.0.1:5000`.

## Run with Collection Runner

1. Select the **COMP 3613 Job Board API** collection → **Run**.
2. Choose the **Job Board - Local** environment.
3. Keep all folders selected and keep them in the order shown below. Do not run folders individually out of order: later requests consume collection variables (for example `platform_listing_id`, `app_hire_id`, `notification_count`) created by earlier requests.
4. Run the whole collection against a freshly seeded database. Re-run `python manage.py init` before repeating the run.

## Run with Newman

Create the report directory first, then run from the `postman/` directory:

```text
# Windows PowerShell
New-Item -ItemType Directory -Force .\reports

npx newman run JobBoard.postman_collection.json `
  -e JobBoard.local.postman_environment.json `
  --reporters cli,htmlextra `
  --reporter-htmlextra-export reports/postman-run.html
```

JSON report variant:

```text
npx newman run JobBoard.postman_collection.json `
  -e JobBoard.local.postman_environment.json `
  --reporters cli,json `
  --reporter-json-export reports/postman-run.json
```

macOS/Linux equivalent for the directory: `mkdir -p reports`.

All report files should be written to `postman/reports/`. `npx` may download Newman if it is not already installed; that is outside this repository and is a user/runtime choice, not a repository change made by this suite.

## Expected run order and counts

The collection folders are already in run order:

| # | Folder | Requests | Assertions |
| --- | --- | ---: | ---: |
| 1 | Health and users | 2 | 12 |
| 2 | Authentication | 8 | 36 |
| 3 | Listings | 22 | 106 |
| 4 | Subscriptions | 7 | 25 |
| 5 | Applications | 23 | 95 |
| 6 | Lifecycle | 115 | 543 |
| 7 | Applicants and export | 26 | 106 |
| 8 | Error handling | 30 | 98 |
| | **Total** | **233** | **1021** |

"Assertions" counts `pm.test(...)` blocks, not individual Chai matchers inside them. Every request asserts the HTTP status and key response fields; failure cases assert the exact `detail` string (or the FastAPI validation array shape).

Important chained variables:

- `platform_listing_id`, `reject_listing_id`, `shortlist_reject_listing_id`, `external_listing_id`, `error_listing_id` are saved from `POST /api/employer/listings`.
- `app_hire_id`, `app_reject_id`, `app_sr_id` are saved from `POST /api/graduates/applications`.
- `notification_count` and the three `history_*_count` variables are advanced only after legal state changes; refused actions assert that they stay unchanged.
- `consistency_*` variables identify the application whose status is cross-checked in detail, my-applications, active, applicants and export responses.
- `seeded_web_listing_id`, `seeded_grad_app_id` and `seeded_nathan_app_id` are read from the seeded `Graduate Web Developer` listing and its two seeded applications.
- `ssr_access_token` (admin), `ssr_grad_token` and `ssr_employer_token` hold the `access_token` cookie captured from the SSR login requests (`POST /login`, form fields `username` and `password`, sent as `application/x-www-form-urlencoded`).

SSR requests in **Applicants and export** run in a fixed order: the graduate and employer SSR checks (403 page, applicant review) run first, then `SSR admin login for export` sets the admin cookie, then all admin SSR requests (dashboard, exports page and filters, pending listings, export review) and the ZIP export run. Do not reorder them.

## Acceptance criteria mapping

| Folder | AC | What is verified |
| --- | --- | --- |
| Health and users | 14 | Service health and public user shape; no password material is returned. |
| Authentication | 14 | JSON login for every seeded account, wrong-password 401 and no password material in responses. |
| Listings | 3, 4, 5, 6, 7, 13 | Admin-only pending queue, publish and notify; pending/expired listings hidden; both apply modes; external-link listings do not collect applications. |
| Subscriptions | 1, 8 | Subscribe/unsubscribe, idempotence and DCIT-only eligibility. |
| Applications | 1, 8, 9, 13 | On-platform apply starts at `submitted`; duplicate, non-DCIT, employer, expired and external-link refusals; own-applications isolation; seeded applications visible to their graduates. |
| Lifecycle | 9, 10, 11, 12 | Every legal transition, every illegal action with exact message, admin reopen exception, owner-only advancement, history/notification accounting and status consistency across five read paths. |
| Applicants and export | 2, 3, 9, 12, 15, 16 | Employer sees applicants only for owned listings; admin export allowed while admin applicant read is denied; non-owners refused; seeded applicants and attachments; ZIP export (JSON API and SSR) with `application/zip`, `Content-Disposition`, `no-store`, `nosniff`, `manifest.json` and embedded attachments; SSR 403 page, admin dashboard summaries, exports page filters (`q`, `status`, `applicant_count`) and confirmation dialogs. |
| Error handling | 3, 8, 10, 12, 14, 15, 16 | Exact 404, 422, 403 and 401 details, plus admin deny/unpublish and validation failures. |

AC references are from [`docs/ACCEPTANCE.md`](../docs/ACCEPTANCE.md).

## Known discrepancies

The suite asserts the **current code behaviour**, not assumptions. Differences from the brief/docs are recorded here:

1. The task brief mentions "five seeded accounts", but `app/seed.py` currently seeds **six** accounts: the five core accounts plus `nathan.gomez@my.uwi.edu` / `grad-dev` / DCIT graduate. The suite logs in all six and labels the sixth "Registered user role".
2. `AC 10` lists `submitted → reviewed → shortlisted → rejected|hired`, but the code also permits `reviewed → rejected`. The suite asserts that legal path.
3. `AC 12` says only the listing employer may advance applications. The code adds an admin-only `POST /applications/{id}/reopen` exception from `rejected` to `reviewed`; the suite asserts the exception.
4. JSON login returns a public user object only — no token or cookie. Every other `/api` request trusts caller-supplied `actor_id`, so actors can be impersonated. The suite supplies `actor_id` explicitly because that is the real contract.
5. `AC 7` implies publishing notifies subscribers. The code only creates subscriber notifications for `on-platform-collect` listings; publishing an `external-link` listing returns `notified: 0, count: 0`.
6. `POST /admin/listings/{id}/notify` is a separate manual step and duplicates notifications for a listing that was already published. The suite asserts the duplicate rather than assuming idempotence.
7. An admin can export applicants but cannot list them: `GET /listings/{id}/applicants` returns 403 `forbidden` for admin because `ListingOwnerPolicy.can_read` requires role `employer`.
8. Denials differ between the SSR pages and the JSON API: the JSON API returns 403 with a JSON `detail` (for example `admin only`), while SSR pages return HTML (a 401 page or the new `403.html` access-denied page, depending on the route). The suite asserts each behaviour separately.
9. The seed now creates two submitted applications on `Graduate Web Developer` (from `grad.dcit@example.com` and `nathan.gomez@my.uwi.edu`) and four seeded PDF attachments. History rows and notifications for lifecycle testing are still created by the suite itself.
10. Admin export is now a ZIP download (`application/zip`, `Content-Disposition: attachment; filename="listing-<id>-applicants.zip"`, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`) containing `manifest.json` and attachment files under `applicants/<application_id>/`, no longer a JSON package. The SSR export route is covered too and depends on the preceding SSR login setting the `access_token` cookie.
11. The config-panel demo seeder (`app/routers/server_config.py`) uses `admin@example.com` / `adminpass` and creates `bob@example.com` / `bobpass` / `regular_user`. The normal `app/seed.py` seeder uses `admin-dev` and does not create `bob`. Use `python manage.py init` to get the credentials in this environment file.
12. The seeded listing set is five, not three: it also includes `Data Analyst` and `Graduate Web Developer`. The suite uses seeded ids only for the pending/expired checks and creates all lifecycle listings itself.
13. `FastStarter.postman_collection.json` asserts that `/health` equals exactly `{"ok":true}`. The current endpoint returns four keys (`ok`, `status`, `scenario`, `version`); the new collection asserts all four.
14. Email notifications are queued (notification and delivery rows), but actually sending them requires the separate `python manage.py deliver-notifications` command; there is no HTTP route for it, so the suite cannot test real delivery. This partly qualifies AC 7.
15. `AC 9` says on-platform apply captures a cover letter and resume. The JSON API still accepts text fields only, while the SSR apply flow (`POST /jobs/{listing_id}/apply`) requires two validated file uploads (PDF, DOC, DOCX or TXT, 5 MiB limit, sanitised filenames). The upload flow is only observable through the seeded attachments and the ZIP export, and should be covered by manual UAT.
16. `AC 16` (treat applicant data carefully): the export ZIP includes full attachment bytes, unencrypted, protected only by the admin-only guard and the `no-store` and `nosniff` headers. The export review page now shows a sensitive-data warning and a confirmation dialog.
17. These SSR features are implemented and tested but are not described in `docs/ACCEPTANCE.md`: the admin dashboard summaries (pending and published counts, Awaiting Review and Recently Published tables), the admin exports page filters (`q`, `status`, `applicant_count`, with 422 details `Invalid listing status filter.` and `Applicant count filter must be a non-negative integer.`), the confirmation dialogs for publish/reject, shortlist/reject and export, and the SSR 403 page.

## Verification status

Both JSON files were parsed, validated against the Postman v2.1 schema and every request test script was syntax-checked at authoring time (233 requests, 1021 `pm.test` assertions, no request without a test).

Live run results: _add the Collection Runner or Newman summary here (requests, assertions passed and failed, duration, date), and save the exported report in `postman/reports/`._
