"""Prompt for the database password and safely store a temporary admin URL.

The confirmed endpoint is fixed in code. Psycopg tests connectivity read-only
before the ignored root .env is atomically updated. No database role is changed.
"""
from __future__ import annotations

import getpass
import os
import socket
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote, urlencode, urlunsplit

import psycopg


ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
DB_HOST = "aws-1-us-west-2.pooler.supabase.com"
DB_PORT = 5432
DB_USER = "postgres.myxtbptevvioebxucnhj"
DB_NAME = "postgres"
DB_SSLMODE = "require"


class StageError(ValueError):
    """A sanitized failure label safe to show without driver error details."""

    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage = stage


def build_admin_url(password: str) -> str:
    """Construct a URL only for private storage after the raw password check."""
    if not password or "\n" in password or "\r" in password:
        raise StageError("Password input", "The separately entered database password is empty or malformed.")
    netloc = quote(DB_USER, safe=".-_~") + ":" + quote(password, safe="") + f"@{DB_HOST}:{DB_PORT}"
    query = urlencode({"sslmode": DB_SSLMODE})
    return urlunsplit(("postgresql", netloc, f"/{DB_NAME}", query, ""))


def check_dns_and_tcp(host: str, port: int = 5432) -> None:
    """Separate DNS and TCP checks so libpq errors are not needed for diagnosis."""
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise StageError("DNS", "DNS lookup failed for the Session Pooler. Check the copied hostname and network DNS.") from None
    failures = []
    for family, socktype, proto, _, address in addresses:
        try:
            with socket.socket(family, socktype, proto) as probe:
                probe.settimeout(8)
                probe.connect(address)
            return
        except OSError as exc:
            failures.append(exc)
    raise StageError("TCP", "TCP connection to the Session Pooler on port 5432 failed. Check firewall and network access.") from None


def verify_admin_connection(password: str) -> None:
    """Confirm TCP, Psycopg-native PostgreSQL TLS, auth, and role-management rights."""
    check_dns_and_tcp(DB_HOST, DB_PORT)
    try:
        with psycopg.connect(host=DB_HOST, port=DB_PORT, user=DB_USER,
                             dbname=DB_NAME, password=password,
                             sslmode=DB_SSLMODE, connect_timeout=12) as connection:
            with connection.transaction():
                connection.execute("SET TRANSACTION READ ONLY")
                row = connection.execute(
                    "SELECT r.rolsuper, r.rolcreaterole FROM pg_roles AS r "
                    "WHERE r.rolname = current_user"
                ).fetchone()
                if row is None or not (row[0] or row[1]):
                    raise StageError("Administrator privileges", "The connected PostgreSQL role lacks SUPERUSER or CREATEROLE authority.")
                connection.execute("SELECT 1").fetchone()
    except StageError:
        raise
    except psycopg.Error as exc:
        state = exc.sqlstate or ""
        if state.startswith("28"):
            raise StageError("PostgreSQL authentication", "PostgreSQL rejected the username or database password (SQLSTATE class 28).") from None
        if state == "42501":
            raise StageError("Administrator privileges", "PostgreSQL authenticated the connection but denied access to the required role metadata.") from None
        if state == "3D000":
            raise StageError("PostgreSQL authentication", "PostgreSQL could not open the requested database (SQLSTATE 3D000).") from None
        # Inspect driver text only to classify the failure; never include it in
        # output because it can contain connection details.
        detail = str(exc).casefold()
        if any(term in detail for term in ("ssl", "tls", "handshake", "certificate")):
            raise StageError("TLS", "Psycopg's native PostgreSQL TLS negotiation failed; SSL remains required.") from None
        if any(term in detail for term in ("could not translate host", "name or service not known", "nodename nor servname")):
            raise StageError("DNS", "The Session Pooler hostname could not be resolved during connection.") from None
        if any(term in detail for term in ("connection refused", "connection timed out", "operation timed out", "no route to host")):
            raise StageError("TCP", "TCP connection to the Session Pooler failed after the preflight check.") from None
        code = f" (SQLSTATE {state})" if len(state) == 5 and state.isalnum() and state.isupper() else ""
        raise StageError("PostgreSQL connection", "The PostgreSQL server rejected the connection" + code + ".") from None


def _ensure_private_ignored_env() -> None:
    if not ENV_FILE.is_file():
        raise RuntimeError("The private root .env file is missing.")
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", ".env"], cwd=ROOT,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    ).returncode == 0
    if not ignored:
        raise RuntimeError("The root .env is not git-ignored; refusing to write credentials.")


def _write_admin_url(url: str) -> None:
    lines = ENV_FILE.read_text().splitlines()
    result = []
    inserted = False
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key == "BABYSTEPS_ADMIN_DATABASE_URL":
                if not inserted:
                    result.append("BABYSTEPS_ADMIN_DATABASE_URL=" + url)
                    inserted = True
                continue
        result.append(line)
    if not inserted:
        result.append("BABYSTEPS_ADMIN_DATABASE_URL=" + url)
    fd, temporary = tempfile.mkstemp(prefix=".env.admin-", dir=ROOT)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write("\n".join(result) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, ENV_FILE)
        os.chmod(ENV_FILE, 0o600)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def main() -> int:
    stage = "Private configuration"
    try:
        _ensure_private_ignored_env()
        stage = "Hidden input"
        database_password = getpass.getpass("Existing database password (hidden): ")
        stage = "Connectivity and privileges"
        verify_admin_connection(database_password)
        stage = "Password encoding"
        admin_url = build_admin_url(database_password)
        stage = "Private .env write"
        _write_admin_url(admin_url)
    except StageError as exc:
        print(f"{exc.stage} check failed: {exc}")
        return 1
    except (OSError, RuntimeError):
        print(f"{stage} check failed. No credential details were displayed; check local file access and retry.")
        return 1
    except Exception:
        # Avoid printing exception text: driver errors can contain connection
        # details, and unexpected errors should not disclose the constructed URL.
        print(f"{stage} check failed unexpectedly. No credential details were displayed.")
        return 1
    print("Read-only connectivity and role-management check passed; admin URL saved to the private root .env.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
