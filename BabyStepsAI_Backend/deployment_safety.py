"""Deployment-mode validation and server-side feature gates.

Hosted staging supports bounded request/response flows. Durable workers and
browser-based employer preparation are disabled.
"""
from __future__ import annotations

import os
import re
from urllib.parse import urlsplit


_STAGING_EMAIL_RE = re.compile(r"^[^\s@,]+@[^\s@,]+\.[^\s@,]+$")


def deployment_mode() -> str:
    mode = os.environ.get("BABYSTEPS_DEPLOYMENT_MODE", "development").strip().casefold()
    if mode not in {"development", "staging", "production"}:
        raise RuntimeError("BABYSTEPS_DEPLOYMENT_MODE must be development, staging, or production.")
    return mode


def staging_enabled() -> bool:
    return deployment_mode() == "staging"


def local_schema_bootstrap_enabled() -> bool:
    """Only development may create SQLite tables implicitly during import."""
    return deployment_mode() == "development"


def staging_allowed_emails() -> frozenset[str]:
    values = os.environ.get("BABYSTEPS_STAGING_ALLOWED_EMAILS", "")
    emails = {item.strip().casefold() for item in values.split(",") if item.strip()}
    if any(not _STAGING_EMAIL_RE.fullmatch(item) for item in emails):
        raise RuntimeError("BABYSTEPS_STAGING_ALLOWED_EMAILS contains an invalid email entry.")
    return frozenset(emails)


def email_allowed_for_login(email: str) -> bool:
    if not staging_enabled():
        return True
    allowlist = staging_allowed_emails()
    return bool(allowlist and str(email or "").strip().casefold() in allowlist)


def validate_staging_environment() -> None:
    """Fail closed unless staging has remote durable services and least-privilege DB access."""
    if not staging_enabled():
        return
    if os.environ.get("VERCEL") and not os.environ.get("BABYSTEPS_DATABASE_URL", "").strip():
        raise RuntimeError("Vercel staging requires remote PostgreSQL; local SQLite fallback is disabled.")
    required = (
        "BABYSTEPS_DATABASE_URL", "BABYSTEPS_TENANT_DB_SECRET", "BABYSTEPS_SESSION_SECRET",
        "BABYSTEPS_OIDC_ISSUER", "BABYSTEPS_OIDC_CLIENT_ID", "BABYSTEPS_OIDC_CLIENT_SECRET",
        "BABYSTEPS_OIDC_REDIRECT_URI", "BABYSTEPS_PUBLIC_ORIGIN", "SUPABASE_URL",
        "SUPABASE_SECRET_KEY", "BABYSTEPS_STAGING_ALLOWED_EMAILS",
    )
    missing = [name for name in required if not os.environ.get(name, "").strip()]
    if missing:
        raise RuntimeError("Hosted staging is missing required environment configuration: " + ", ".join(missing))
    if os.environ.get("BABYSTEPS_AUTH_MODE", "").strip().casefold() != "oidc":
        raise RuntimeError("Hosted staging requires OIDC authentication.")
    if os.environ.get("BABYSTEPS_OIDC_ISSUER", "").strip().rstrip("/") != "https://accounts.google.com":
        raise RuntimeError("Hosted staging requires the configured Google OIDC issuer.")
    if os.environ.get("BABYSTEPS_COOKIE_SECURE", "").strip().casefold() not in {"1", "true", "yes", "on"}:
        raise RuntimeError("Hosted staging requires secure session cookies.")
    if os.environ.get("BABYSTEPS_STORAGE_BACKEND", "").strip().casefold() != "supabase":
        raise RuntimeError("Hosted staging requires private Supabase Storage.")
    if os.environ.get("SUPABASE_PRIVATE_BUCKET", "").strip() != "babystepsai-private":
        raise RuntimeError("Hosted staging requires the configured private applicant-file bucket.")
    if not os.environ.get("SUPABASE_SECRET_KEY", "").strip().startswith("sb_secret_"):
        raise RuntimeError("Hosted staging requires a server-side Supabase secret key.")
    if len(os.environ.get("BABYSTEPS_TENANT_DB_SECRET", "")) < 32:
        raise RuntimeError("Hosted staging tenant credential derivation secret is too short.")
    if (os.environ.get("BABYSTEPS_MIGRATOR_DATABASE_URL", "").strip()
            or os.environ.get("BABYSTEPS_ADMIN_DATABASE_URL", "").strip()
            or os.environ.get("DATABASE_URL", "").strip()):
        raise RuntimeError("Migration and administrator database credentials must not be present in the web service.")

    url = os.environ["BABYSTEPS_DATABASE_URL"]
    try:
        from psycopg.conninfo import conninfo_to_dict
        settings = conninfo_to_dict(url)
    except Exception:
        raise RuntimeError("Hosted staging database URL could not be parsed.") from None
    host = (settings.get("host") or "").casefold()
    username = settings.get("user") or ""
    if (not host.endswith(".pooler.supabase.com") or settings.get("port") != "5432"
            or not username.startswith("bsa_runtime.")
            or settings.get("sslmode", "").casefold() not in {"require", "verify-ca", "verify-full"}):
        raise RuntimeError("Hosted staging requires the restricted Supabase Session Pooler runtime role on port 5432 with TLS.")
    origin = urlsplit(os.environ["BABYSTEPS_PUBLIC_ORIGIN"])
    callback = urlsplit(os.environ["BABYSTEPS_OIDC_REDIRECT_URI"])
    if (origin.scheme != "https" or callback.scheme != "https" or callback.hostname != origin.hostname
            or callback.path != "/auth/callback"):
        raise RuntimeError("Hosted staging requires an HTTPS origin and matching OIDC callback URL.")
    data_root = os.environ.get("BABYSTEPS_DATA_ROOT", "")
    if not data_root.startswith("/tmp/"):
        raise RuntimeError("Hosted staging local cache must be under the ephemeral /tmp filesystem.")
    if not staging_allowed_emails():
        raise RuntimeError("Hosted staging requires an explicit synthetic-account email allowlist.")


def blocked_feature(path: str, method: str) -> str | None:
    """Return a user-safe explanation for staging-disabled state-changing routes."""
    if not staging_enabled():
        return None
    clean = (path or "").split("?", 1)[0].rstrip("/") or "/"
    lower = clean.casefold()
    if "submit" in lower or "submission" in lower or lower.endswith("/finalize"):
        return "Employer submission is disabled."
    if "/verification-session" in lower:
        return "Browser-based employer preparation is disabled in supervised staging."
    if method.upper() not in {"POST", "PUT", "PATCH", "DELETE"}:
        return None
    if lower.startswith("/api/workflows"):
        return "Workflow automation is disabled in supervised staging."
    if lower == "/api/jobs/analyze-matches" or lower.startswith("/api/jobs/matches/"):
        return "Background job matching is disabled in supervised staging."
    if lower in {"/api/employer-discovery/run", "/api/employers/discover-source"}:
        return "Background employer discovery is disabled in supervised staging."
    browser_exact = {
        "/api/applications/queue", "/api/applications/dry-run", "/api/applications/prepare",
        "/api/applications/form-inspections", "/api/applications/form-compatibility-tests",
        "/api/applications/pause", "/api/applications/resume",
    }
    if lower in browser_exact or any(part in lower for part in (
        "/verification-resume", "/preparation-authorization",
    )):
        return "Browser-based employer preparation is disabled in supervised staging."
    if re.fullmatch(r"/api/applications/[^/]+/(?:resume|retry)", lower):
        return "Browser-based employer preparation is disabled in supervised staging."
    return None
