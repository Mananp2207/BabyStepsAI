"""Coordinated rekeying of registered tenant PostgreSQL logins.

Run only from an operator environment with BABYSTEPS_ADMIN_DATABASE_URL and
BABYSTEPS_TENANT_DB_SECRET_NEW set. The script changes role passwords only; it
does not update tenant tables or alter role privileges. Keep the new secret in
the deployment secret store and set the hosted BABYSTEPS_TENANT_DB_SECRET to the
same value during the planned cutover.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

_SCHEMA = re.compile(r"^tenant_[a-f0-9]{48}$")
_ROLE = re.compile(r"^bsa_t_[a-f0-9]{48}$")


def _validated_secret(value: str) -> str:
    if len(value) < 32:
        raise RuntimeError("The replacement tenant secret must contain at least 32 characters.")
    return value


def rekey_registered_tenants(connection, new_secret: str) -> int:
    """Atomically update passwords for all validated registry tenant roles."""
    secret = _validated_secret(new_secret)
    authority = connection.execute(
        "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user"
    ).fetchone()
    if not authority or not authority[0]:
        raise RuntimeError(
            "The connected database role must have SUPERUSER or BYPASSRLS to enumerate "
            "the tenant registry; no roles were changed. Configure an authorized "
            "BABYSTEPS_ADMIN_DATABASE_URL."
        )
    # Prevent a tenant registry insert from racing this inventory pass. The
    # operator should still keep tenant provisioning paused until cutover ends.
    connection.execute("LOCK TABLE public.bsa_tenant_registry IN SHARE ROW EXCLUSIVE MODE")
    rows = connection.execute(
        "SELECT user_id, schema_name FROM public.bsa_tenant_registry ORDER BY schema_name"
    ).fetchall()
    planned: list[tuple[str, str, str]] = []
    for user_id, schema in rows:
        if not isinstance(user_id, str) or not user_id or len(user_id) > 200:
            raise RuntimeError("Tenant registry contains an invalid user identity; no roles changed.")
        expected_schema = "tenant_" + hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:48]
        role = "bsa_t_" + expected_schema.removeprefix("tenant_")
        if schema != expected_schema or not _SCHEMA.fullmatch(schema) or not _ROLE.fullmatch(role):
            raise RuntimeError("Tenant registry schema does not match its user identity; no roles changed.")
        planned.append((user_id, schema, role))

    # Validate the complete set before issuing any ALTER ROLE. Caller must run
    # this function inside a transaction; PostgreSQL role DDL is transactional.
    for _, _, role in planned:
        attrs = connection.execute(
            "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolbypassrls "
            "FROM pg_roles WHERE rolname=%s", (role,)
        ).fetchone()
        if attrs is None or tuple(attrs) != (True, False, False, False, False):
            raise RuntimeError("A registered tenant login is missing or has unexpected privileges; no roles changed.")

    for user_id, _, role in planned:
        password = hmac.new(secret.encode("utf-8"), user_id.encode("utf-8"), hashlib.sha256).hexdigest()
        connection.execute(
            sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(sql.Identifier(role), sql.Literal(password))
        )
    return len(planned)


def _operator_connection_url() -> str:
    url = os.environ.get("BABYSTEPS_ADMIN_DATABASE_URL", "").strip()
    secret = os.environ.get("BABYSTEPS_TENANT_DB_SECRET_NEW", "")
    _validated_secret(secret)
    if not url:
        raise RuntimeError(
            "BABYSTEPS_ADMIN_DATABASE_URL is required in the operator environment "
            "to read the RLS-protected tenant registry."
        )
    options = conninfo_to_dict(url)
    if (not options.get("host", "").endswith(".pooler.supabase.com")
            or options.get("port") != "5432"
            or options.get("sslmode", "").casefold() not in {"require", "verify-ca", "verify-full"}
            or not options.get("user", "").startswith("postgres.")):
        raise RuntimeError(
            "Refusing rekey: BABYSTEPS_ADMIN_DATABASE_URL must use the TLS Supabase "
            "Session Pooler and the authorized postgres project login."
        )
    return url


def main() -> None:
    url = _operator_connection_url()
    secret = os.environ["BABYSTEPS_TENANT_DB_SECRET_NEW"]
    try:
        connection = psycopg.connect(url, connect_timeout=15)
    except psycopg.Error:
        raise RuntimeError(
            "Could not establish the authorized PostgreSQL connection from "
            "BABYSTEPS_ADMIN_DATABASE_URL. Verify that operator credential and access."
        ) from None
    with connection:
        with connection.transaction():
            count = rekey_registered_tenants(connection, secret)
    print(f"Rekey completed for {count} registered tenant role(s). No tenant data was changed.")


if __name__ == "__main__":
    main()
