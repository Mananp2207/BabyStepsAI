# Render Free staging

This is a staging configuration for intermittent, supervised use. It is not a
production availability commitment. Render Free sleeps after 15 minutes without
inbound traffic, typically takes about a minute to wake, may restart at any
time, and has an ephemeral filesystem. It provides 0.1 CPU and 512 MB RAM.
There are no free Render worker or cron service types. The app can serve normal
requests without a separate worker; user-started background work is in-process
and may be interrupted by sleep/restart. Do not use this service for unattended
Auto Apply, employer preparation, or submission.

## Create the service

1. Confirm the credentials exposed in the earlier screenshot have been rotated.
   Do not continue until rotation and the security checks in the release checklist
   are complete.
2. In Render, create a Blueprint from this repository and select the
   `feature/phase-11-workflow` branch. The Blueprint sets `plan: free`, uses the
   root Docker context, and disables automatic deploys. Do not add a payment
   method or enable paid features. With no payment method, Render suspends the
   service/builds when included usage is exhausted rather than charging for
   overages.
3. Confirm the service's actual `*.onrender.com` URL. It can differ if the
   service name is unavailable. In Render's private environment settings, set:

   - `BABYSTEPS_PUBLIC_ORIGIN=https://<actual-service>.onrender.com`
   - `BABYSTEPS_OIDC_REDIRECT_URI=https://<actual-service>.onrender.com/auth/callback`
   - `BABYSTEPS_OIDC_CLIENT_ID` and `BABYSTEPS_OIDC_CLIENT_SECRET` from the
     rotated Google Web OAuth client
   - `BABYSTEPS_DATABASE_URL` to the Supabase **Session Pooler**, port 5432,
     using the restricted `bsa_runtime` database role and `sslmode=require`
   - `BABYSTEPS_TENANT_DB_SECRET` from the protected deployment secret store
   - `SUPABASE_URL` and `SUPABASE_SECRET_KEY` for the same project; the key must
     be a server-side `sb_secret_` key

   Never add a Supabase administrator or migrator URL to the web service. Do not
   put secrets in this file, Git, build arguments, or logs. Render's `sync: false`
   values are requested on initial Blueprint creation; add or edit them manually
   in the service environment when syncing an existing Blueprint.
4. In Google Cloud Console, add the exact
   `https://<actual-service>.onrender.com/auth/callback` URI to the OAuth Web
   client. Keep the issuer `https://accounts.google.com`. Google consent-screen
   publishing/testing status may limit who can sign in.
5. Set `BABYSTEPS_STAGING_ALLOWED_EMAILS` to the comma-separated Google account
   emails used only by synthetic testers. Sign-in is rejected unless Google
   reports a verified email and it is on this allowlist. New logins create only
   an authentication identity; they cannot reach tenant data until an operator
   provisions that tenant. To provision one, locate its `user_id` by querying
   `public.auth_users` for the exact synthetic verified email in the Supabase
   dashboard, then run `python migrations.py migrate --tenant-id <user_id>` in
   the operator environment using `BABYSTEPS_MIGRATOR_DATABASE_URL` and the same
   `BABYSTEPS_TENANT_DB_SECRET`. Never place the migrator or administrator URL
   in Render. The command is idempotent and runs schema changes outside the web
   process.
6. Set `SUPABASE_PRIVATE_BUCKET=babystepsai-private` and verify that the bucket is
   private. Use the project's session pooler, not transaction pooler port 6543.
   The application expects schemas and tenant roles to have been provisioned
   separately; this staging service does not run migrations or import local data.
7. Keep Supabase Storage and PostgreSQL secrets only in Render's encrypted
   environment settings. `GROQ_API_KEY` is optional; if used, add it only after
   rotation and only with the applicable applicant consent controls in the app.
   Do not configure local Ollama or point this service at SQLite.
8. Review environment settings and security tests, then manually trigger the
   first deploy. The Blueprint has `autoDeployTrigger: off` to prevent a push
   from deploying automatically. Check `GET /health` and complete synthetic,
   authenticated browser checks before sharing the URL.

## Required Render environment variables

The Blueprint sets non-secret values and marks operator values `sync: false`.
Set these only in Render's private environment settings; do not send their
values in chat or commit them:

- `BABYSTEPS_DEPLOYMENT_MODE=staging`
- `BABYSTEPS_AUTH_MODE=oidc`
- `BABYSTEPS_OIDC_ISSUER=https://accounts.google.com`
- `BABYSTEPS_OIDC_CLIENT_ID`, `BABYSTEPS_OIDC_CLIENT_SECRET`
- `BABYSTEPS_OIDC_REDIRECT_URI=https://<actual-service>.onrender.com/auth/callback`
- `BABYSTEPS_PUBLIC_ORIGIN=https://<actual-service>.onrender.com`
- `BABYSTEPS_COOKIE_SECURE=true`, `BABYSTEPS_SESSION_SECRET` (generated, stable)
- `BABYSTEPS_STAGING_ALLOWED_EMAILS` (synthetic verified Google testers only)
- `BABYSTEPS_DATABASE_URL` (restricted `bsa_runtime` Session Pooler URL, port
  5432, `sslmode=require`)
- `BABYSTEPS_TENANT_DB_SECRET` (same value used for operator provisioning)
- `BABYSTEPS_DB_POOL_SIZE=4`, `BABYSTEPS_DB_POOL_TIMEOUT=10`
- `BABYSTEPS_STORAGE_BACKEND=supabase`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`
  (`sb_secret_` server key), `SUPABASE_PRIVATE_BUCKET=babystepsai-private`
- `BABYSTEPS_DATA_ROOT=/tmp/babystepsai-private`

Do not configure `BABYSTEPS_MIGRATOR_DATABASE_URL`,
`BABYSTEPS_ADMIN_DATABASE_URL`, a local SQLite path, or any real applicant
account in the staging service. The app fails startup if migration credentials
are present or required remote-service settings are missing.

## Staging feature limits

The backend rejects state-changing requests for workflow automation, automatic
matching, browser preparation, employer discovery workers, and any submission
route. OIDC mode does not start the Auto Apply scheduler. Read-only application
review and tracking, manually requested job discovery, onboarding, Sarathi, and
resume-grounded drafts remain available to allowlisted, provisioned synthetic
accounts. These controls are server-side; hidden or direct API calls receive
HTTP 403. Sessions live in PostgreSQL, so a Render restart does not revoke them;
the stable session secret is required to preserve OIDC state-cookie integrity.
Resume/document objects live in private Supabase Storage. Local `/tmp` files are
disposable download/cache copies and are never the durable source of truth.

## Runtime expectations

The Dockerfile starts Uvicorn on `0.0.0.0:$PORT` (Render supplies `PORT`,
defaulting to 10000) and uses `/health` for the service health check. The app's
OIDC mode disables the local Auto Apply scheduler. It still has in-process
executors for some discovery/matching work; a sleeping or restarted Free
instance can interrupt those jobs. The browser automation/Playwright-dependent
employer preparation is not part of the staging service. Keep all final
submission paths disabled.

Render Free has no persistent disk. `BABYSTEPS_DATA_ROOT` is intentionally under
`/tmp`; it is disposable cache only. PostgreSQL and private Supabase Storage must
hold durable account data and uploaded files. The health check is not a database
readiness guarantee. Monitor Render's memory, restart, bandwidth, and build
usage panels; a memory limit of 512 MB is tight for a Python application and
native dependencies, so staging may restart or fail under concurrent/heavy work.

## Free-tier backup and recovery

Supabase Free does not provide downloadable automatic database backups. At a
regular operator-defined interval, use the Supabase CLI to create a logical
database dump and copy it to encrypted storage outside Supabase. Separately
download and checksum private Storage objects; a database dump includes Storage
metadata, not the object contents. Keep the tenant secret and other necessary
recovery keys in a separate encrypted secret backup. Restrict backup access and
retention. Periodically restore the dump and objects into an isolated test
project/local fixture, verify account and object references, then securely
remove the test copy. Do not test restores against the live project. There is no
free automatic recovery-point objective; a missed manual backup can mean data
loss, and a paused Supabase Free project requires operator reactivation.

## Release gate

This configuration is **not authorization to deploy**. Do not deploy until the
operator confirms screenshot-exposed credentials have been rotated, the
Google callback is configured, the restricted runtime database and tenant
roles are verified, the private bucket is verified, and authenticated
two-user/browser security checks pass against synthetic accounts. No local
applicant data should be migrated. Keep public beta NO-GO while any of these
conditions is outstanding.

## PostgreSQL and Storage credential rotation

These utilities rotate credentials only; they do not change applicant
records. Run them from a trusted operator workstation. Never place credential
values in terminal arguments, chat, logs, or this repository.

1. Verify the replacement Supabase server key before revoking the previous key.
   Inject the candidate into the operator process as
   `SUPABASE_CANDIDATE_SECRET_KEY` using the password manager's environment
   integration. Set `SUPABASE_URL` and `SUPABASE_PRIVATE_BUCKET` in that same
   process, then run `python verify_supabase_candidate_key.py`. Success verifies
   that the candidate authenticates and the existing bucket is private with the
   application's file-size and MIME limits. The utility prints only the result;
   it never prints or saves the key. If the candidate exists only in Render and
   is not available to the operator's secret manager, do not revoke the old key
   yet; make the key available securely to this verification process first.
2. An authorized Supabase project administrator must provide a temporary
   PostgreSQL administrator connection for role rotation. In the Supabase
   Dashboard's Connect dialog, choose the Session Pooler (port 5432); use the
   `postgres.<project-ref>` login. The Dashboard does not show the database
   password after project creation. An authorized admin can reset it from the
   Connect dialog or Database Settings; coordinate that reset if other admin
   clients use the old password. From `BabyStepsAI_Backend`, run
   `python prepare_admin_database_url.py`. The helper uses the confirmed
   Session Pooler endpoint and prompts only for the password with hidden
   input. It passes host, port, user, database, password, and SSL mode to
   Psycopg separately, performs read-only connectivity and role checks, then saves
   `BABYSTEPS_ADMIN_DATABASE_URL` to the ignored root `.env` with mode 0600.
   It prints no credential. Only after explicit approval, run
   `python provision_postgres_roles.py`. The script
   rotates both `bsa_runtime` and `bsa_migrator`, reapplies least-privilege
   grants, writes replacement runtime/migrator URLs to the ignored root `.env`,
   and removes the temporary administrator URL from the active file. It keeps
   a mode-restricted recovery copy under `/private/tmp`; transfer that copy to
   encrypted operator storage or securely remove it after verification. Do not
   put the administrator URL in Render.
3. Generate a new tenant secret in the operator secret manager. Supply it to
   the process as `BABYSTEPS_TENANT_DB_SECRET_NEW`, together with an authorized
   `BABYSTEPS_ADMIN_DATABASE_URL` Session Pooler connection, then run
   `python rekey_tenant_roles.py`. The connection must have `SUPERUSER` or
   `BYPASSRLS` so it can enumerate the forced-RLS tenant registry; the script
   fails closed otherwise. It validates the full registry and each tenant
   role's restricted attributes before changing any passwords. It then
   updates every registered tenant login in one PostgreSQL transaction using
   the application's HMAC-SHA256 derivation. Invalid registry or role state
   aborts the transaction without partial rekey. The script prints only the
   tenant count. Keep the new secret in the operator secret manager and use
   that exact value for Render's `BABYSTEPS_TENANT_DB_SECRET`.
4. In Render's private Environment settings, replace `BABYSTEPS_DATABASE_URL`
   with the generated runtime URL and set `BABYSTEPS_TENANT_DB_SECRET` to the
   new tenant secret. The URL format is
   `postgresql://bsa_runtime.<project-ref>:<URL-encoded-password>@<session-pooler-host>:5432/postgres?sslmode=require`.
   Transfer the complete value from the restricted local `.env` using a trusted
   secret-manager workflow or direct secure paste into Render's masked field;
   do not echo it in a terminal. Never transfer the migrator URL to Render.
5. Verify the runtime role restrictions and Session Pooler URL. Use the
   replacement Supabase key in Render and in the operator verification process.
   After the candidate-key check succeeds and the application can read the
   private bucket, revoke the previous key in the Supabase Dashboard. This
   repository cannot revoke project keys.

Treat the tenant rekey as a maintenance-window change. New tenant connections
require the new secret; pause synthetic staging traffic during rekey, update
Render's secret before resuming it, and restart the service only through a
manually approved deploy. Do not run these utilities against a live database
until the operator has approved database credential rotation.

## First Render hostname and Google callback

Render assigns each web service a unique `onrender.com` URL. The initial
Blueprint creation flow can start the first build/deploy while creating the
service; `autoDeployTrigger: off` disables later automatic deployments, not the
initial Blueprint apply. Prepare all required database, tenant, Storage,
allowlist, and OIDC settings before applying the Blueprint. If the hostname is
unknown until service creation, a temporary valid HTTPS origin/callback pair
can satisfy startup validation, but keep sign-in unavailable and do not share
the service until the real callback is configured.

As soon as Render displays the assigned hostname, set:

- `BABYSTEPS_PUBLIC_ORIGIN=https://<actual-service>.onrender.com`
- `BABYSTEPS_OIDC_REDIRECT_URI=https://<actual-service>.onrender.com/auth/callback`

Add the exact callback to the Google Web OAuth client's Authorized redirect
URIs. Save the Render environment changes, then manually trigger a deploy only
after the callback, replacement credentials, and synthetic email allowlist
are verified. Check `/health` and authenticate only with synthetic accounts.
Keep the service on the Free plan; do not enable paid add-ons or a paid
instance.
