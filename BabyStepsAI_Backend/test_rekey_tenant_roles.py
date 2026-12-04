"""Opt-in integration tests for the tenant credential rekey utility.

Uses a disposable local PostgreSQL database only. Set BABYSTEPS_RUN_REKEY_TESTS=1
and BABYSTEPS_REKEY_TEST_ADMIN_URL to enable; never point this test at Supabase.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import unittest
import uuid

import psycopg
from psycopg import sql

from rekey_tenant_roles import rekey_registered_tenants


ENABLED = (os.environ.get("BABYSTEPS_RUN_REKEY_TESTS") == "1"
           and os.environ.get("BABYSTEPS_REKEY_TEST_ADMIN_URL", "").startswith("postgresql://"))


@unittest.skipUnless(ENABLED, "requires explicit disposable local PostgreSQL test URL")
class TenantRekeyIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.url = os.environ["BABYSTEPS_REKEY_TEST_ADMIN_URL"]
        self.users = ["synthetic-rekey-" + uuid.uuid4().hex for _ in range(2)]
        self.roles = ["bsa_t_" + hashlib.sha256(user.encode()).hexdigest()[:48] for user in self.users]
        self.schemas = ["tenant_" + hashlib.sha256(user.encode()).hexdigest()[:48] for user in self.users]
        self.old_secret = "old-synthetic-secret-value-0123456789"
        self.new_secret = "new-synthetic-secret-value-9876543210"
        with psycopg.connect(self.url, autocommit=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS public.bsa_tenant_registry(user_id text primary key, schema_name text unique not null)")
            for user, role, schema in zip(self.users, self.roles, self.schemas):
                old_password = hmac.new(self.old_secret.encode(), user.encode(), hashlib.sha256).hexdigest()
                db.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD {}").format(sql.Identifier(role), sql.Literal(old_password)))
                db.execute("INSERT INTO public.bsa_tenant_registry(user_id,schema_name) VALUES(%s,%s)", (user, schema))

    def tearDown(self):
        with psycopg.connect(self.url, autocommit=True) as db:
            for role in self.roles:
                db.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
            db.execute("DELETE FROM public.bsa_tenant_registry WHERE user_id = ANY(%s)", (self.users,))

    def test_rekeys_all_tenants_and_new_credentials_authenticate(self):
        with psycopg.connect(self.url) as db:
            with db.transaction():
                changed = rekey_registered_tenants(db, self.new_secret)
        self.assertEqual(changed, 2)
        for user, role in zip(self.users, self.roles):
            password = hmac.new(self.new_secret.encode(), user.encode(), hashlib.sha256).hexdigest()
            with psycopg.connect(self.url, user=role, password=password) as tenant_db:
                self.assertEqual(tenant_db.execute("SELECT 1").fetchone()[0], 1)

    def test_invalid_registered_role_aborts_without_partial_rekey(self):
        with psycopg.connect(self.url, autocommit=True) as db:
            db.execute(sql.SQL("ALTER ROLE {} WITH SUPERUSER").format(sql.Identifier(self.roles[1])))
        with psycopg.connect(self.url) as db:
            with self.assertRaises(RuntimeError):
                with db.transaction():
                    rekey_registered_tenants(db, self.new_secret)
        with psycopg.connect(self.url) as db:
            attrs = db.execute("SELECT rolsuper FROM pg_roles WHERE rolname=%s", (self.roles[1],)).fetchone()
            self.assertTrue(attrs[0])
            db.execute(sql.SQL("ALTER ROLE {} WITH NOSUPERUSER").format(sql.Identifier(self.roles[1])))

    def test_invalid_registry_mapping_aborts(self):
        with psycopg.connect(self.url, autocommit=True) as db:
            db.execute("UPDATE public.bsa_tenant_registry SET schema_name='tenant_invalid' WHERE user_id=%s", (self.users[1],))
        with psycopg.connect(self.url) as db:
            with self.assertRaises(RuntimeError):
                with db.transaction():
                    rekey_registered_tenants(db, self.new_secret)


if __name__ == "__main__":
    unittest.main()
