# Vercel Hobby synthetic staging

Vercel Hobby is permitted only for personal or non-commercial use under the
current Vercel Terms. Do not use this project for a commercial BabyStepsAI
service or make it available as a third-party service on Hobby. The current
Hobby terms also say Vercel may use submitted content for AI/model training and
share it with third-party AI providers; the terms describe an opt-out in Team
settings. Keep all data synthetic until the operator has reviewed the current
terms, privacy notice, settings, account eligibility, and security requirements.

## Project setup

1. Import this repository into a Vercel **Hobby** account only if the proposed
   use is eligible. Do not add billing details, enable a trial, or enable paid
   products. Set the project root to the repository root. Select Python/FastAPI
   if asked; the root `app.py` exports the existing FastAPI `app`. The included
   `vercel.json` sets a 60-second function duration and excludes tests. No
   frontend rewrite or custom build command is needed.
   The root `requirements.txt` contains only runtime packages. Playwright is
   kept in `requirements-local.txt` for local browser automation; hosted staging
   blocks those browser-preparation routes.
2. Set the production branch to `feature/phase-11-workflow`. The committed
   `git.deploymentEnabled: false` disables automatic Git deployments. For an
   explicitly approved manual deployment, use Deployments → Create Deployment
   and enter this branch. Keep Preview
   environment variables unset so preview builds fail closed without database
   credentials. Deploy manually only after the operator has completed the
   checklist below.
3. Use the Vercel assigned production HTTPS hostname. Set the exact callback
   `https://babystepsai-staging.vercel.app/auth/callback` as the Google OAuth Web client
   Authorized redirect URI. Set the issuer to `https://accounts.google.com`.
4. Configure the environment variables below for **Production only**. Generate
   a fresh, stable `BABYSTEPS_SESSION_SECRET`. Use only rotated and verified
   credentials. Never copy the administrator or migrator URL into Vercel.
5. Confirm synthetic allowlisted accounts only, then manually build/deploy from
   the Vercel dashboard. Check `/health`, Google sign-in, cross-account denial,
   resume/document ownership, and private Storage access.

## Production environment variables

Set values in Vercel's encrypted Environment Variables UI. The names below are
the complete required staging set; secret values must come from the operator's
secret manager and must not be put in Git, build settings, or logs.

| Name | Value or source |
| --- | --- |
| `BABYSTEPS_DEPLOYMENT_MODE` | `staging` |
| `BABYSTEPS_AUTH_MODE` | `oidc` |
| `BABYSTEPS_OIDC_ISSUER` | `https://accounts.google.com` |
| `BABYSTEPS_OIDC_CLIENT_ID` | Rotated Google OAuth Web client ID |
| `BABYSTEPS_OIDC_CLIENT_SECRET` | Rotated Google OAuth Web client secret |
| `BABYSTEPS_OIDC_REDIRECT_URI` | `https://babystepsai-staging.vercel.app/auth/callback` |
| `BABYSTEPS_PUBLIC_ORIGIN` | `https://babystepsai-staging.vercel.app` |
| `BABYSTEPS_COOKIE_SECURE` | `true` |
| `BABYSTEPS_SESSION_SECRET` | New random secret, at least 32 characters, stable across invocations |
| `BABYSTEPS_STAGING_ALLOWED_EMAILS` | Comma-separated synthetic, Google-verified tester addresses only |
| `BABYSTEPS_DATABASE_URL` | Rotated `bsa_runtime.<project-ref>` Supabase Session Pooler URL, port 5432, `sslmode=require` |
| `BABYSTEPS_TENANT_DB_SECRET` | Verified current tenant-role derivation secret |
| `BABYSTEPS_DB_POOL_SIZE` | `2` (serverless code caps the shared pool at 2) |
| `BABYSTEPS_DB_POOL_TIMEOUT` | `5` |
| `BABYSTEPS_STORAGE_BACKEND` | `supabase` |
| `SUPABASE_URL` | HTTPS URL for the same Supabase project |
| `SUPABASE_SECRET_KEY` | Rotated server-side `sb_secret_` key |
| `SUPABASE_PRIVATE_BUCKET` | `babystepsai-private` |
| `GROQ_API_KEY` | Groq API key for consented Sarathi requests |
| `BABYSTEPS_DATA_ROOT` | `/tmp/babystepsai-private` (disposable cache only) |

Do not set `DATABASE_URL`, `BABYSTEPS_ADMIN_DATABASE_URL`,
`BABYSTEPS_MIGRATOR_DATABASE_URL`, or a legacy storage key in Vercel.

## Runtime limits and supported behavior

Vercel Hobby's current request-body cap is 4.5 MB for the complete request.
Resume and document uploads are limited to 3 MB to leave room for multipart
framing. Durable file objects remain in the private Supabase bucket; `/tmp` is
only a disposable cache. Larger uploads are rejected with HTTP 413. Do not
enable the Pro-only 20 MiB body setting or add Vercel Blob.

PostgreSQL, authentication sessions, tenant records, and Supabase Storage are
durable. Each warm Python instance reuses a small pool: at most two shared
runtime connections and one connection in each of at most eight cached tenant
pools. Serverless instances scale independently, so monitor the Supabase
Session Pooler ceiling and usage. Runtime startup refuses local SQLite fallback.
All schema and role changes remain operator-run migrations; no schema bootstrap
runs in Vercel.

Sarathi calls execute within their HTTP request and retain the existing explicit
Groq consent/model checks. Resume parsing runs in the upload request. Job
discovery, background matching, workflow schedulers, browser preparation, and
employer submission are unavailable in hosted staging. Local Auto Apply and
browser automation remain local-development features. Do not represent those
hosted workflows as operational.

## Operator gates

- Verify the Supabase project is active and the free-tier usage remains $0.
- Establish that screenshot-exposed credentials were rotated and the new
  runtime database URL and storage key were independently verified. Revoke old
  credentials only through the authorized provider workflow.
- Confirm PostgreSQL control schema/migrations and synthetic tenant provisioning
  are complete. The web runtime cannot provision tenants or run migrations.
- Confirm the storage bucket is private and existing synthetic object ownership
  checks pass. Do not use local applicant records or import them.
- Review the current Vercel Terms, Privacy Notice, data preferences, and any
  required data-processing agreement for the operator's jurisdiction and use.
- Keep free-tier usage within included allowances; Vercel may pause Hobby
  projects after limits. Do not opt into any usage-based billing.

The credential utilities remain in `BabyStepsAI_Backend/`. Run them only from
the trusted operator workstation and only for an approved rotation. Never run
them against applicant data without a maintenance plan. Migration and admin
credentials stay outside Vercel.
