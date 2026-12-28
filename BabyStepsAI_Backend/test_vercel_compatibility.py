from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from pathlib import Path
from unittest.mock import patch


class VercelCompatibilityTests(unittest.TestCase):
    def test_runtime_requirements_are_flat_and_keep_playwright_local_only(self):
        root = Path(__file__).resolve().parents[1]
        runtime = (root / "requirements.txt").read_text().splitlines()
        local = (root / "requirements-local.txt").read_text().splitlines()
        self.assertFalse(any(line.lstrip().startswith(("-r ", "--requirement")) for line in runtime))
        names = [re.split(r"[<=>;\[]", line.strip(), maxsplit=1)[0].casefold()
                 for line in runtime if line.strip() and not line.lstrip().startswith("#")]
        self.assertEqual(len(names), len(set(names)))
        self.assertFalse(any(line.strip().casefold().startswith("playwright") for line in runtime))
        self.assertTrue(any(line.strip().casefold().startswith("playwright") for line in local))

    def test_root_entrypoint_exports_existing_fastapi_app(self):
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ, VERCEL="1", BABYSTEPS_AUTH_MODE="local",
                   BABYSTEPS_DATABASE_URL=("postgresql://bsa_runtime.project:synthetic@"
                   "aws-1-us-west-2.pooler.supabase.com:5432/postgres?sslmode=require"))
        result = subprocess.run(
            [sys.executable, "-c", "import app; from fastapi import FastAPI; assert isinstance(app.app, FastAPI)"],
            cwd=root, env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_vercel_without_postgres_fails_closed_before_sqlite_file_creation(self):
        root = Path(__file__).resolve().parents[1]
        backend = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(prefix="bsa-vercel-readonly-") as temp:
            env = dict(os.environ)
            for key in ("BABYSTEPS_DATABASE_URL", "DATABASE_URL", "BABYSTEPS_DATA_ROOT"):
                env.pop(key, None)
            env.update(VERCEL="1", BABYSTEPS_DEPLOYMENT_MODE="staging", BABYSTEPS_AUTH_MODE="oidc",
                       BABYSTEPS_DATA_ROOT=str(Path(temp) / "tmpdata"))
            result = subprocess.run(
                [sys.executable, "-c", "from database_adapter import connect_database; connect_database('missing.sqlite')"],
                cwd=backend, env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("refusing ephemeral SQLite storage", result.stderr)
            self.assertFalse(list(Path(temp).rglob("*.sqlite*")))
            self.assertFalse((backend / "missing.sqlite").exists())

    def test_serverless_runtime_pool_is_reused_and_capped(self):
        import database_adapter as adapter

        made = []

        class Pool:
            def __init__(self, **options):
                self.options = options
                made.append(self)

            def open(self, **kwargs):
                self.open_options = kwargs

            def close(self):
                pass

        try:
            adapter.close_postgres_pool()
            with patch.dict(os.environ, {
                "VERCEL": "1",
                "BABYSTEPS_DATABASE_URL": "postgresql://bsa_runtime.project:synthetic@aws-1-us-west-2.pooler.supabase.com:5432/postgres?sslmode=require",
                "BABYSTEPS_DB_POOL_SIZE": "99",
            }, clear=False), patch("psycopg_pool.ConnectionPool", Pool):
                with ThreadPoolExecutor(max_workers=12) as callers:
                    pools = list(callers.map(lambda _: adapter._pool(), range(24)))
                first = pools[0]
                self.assertTrue(all(pool is first for pool in pools))
                self.assertEqual(len(made), 1)
                self.assertEqual(first.options["min_size"], 0)
                self.assertEqual(first.options["max_size"], 2)
        finally:
            adapter.close_postgres_pool()

    def test_serverless_tenant_pool_cache_is_bounded_and_reuses_tenant_pools(self):
        import database_adapter as adapter

        made = []

        class Pool:
            def __init__(self, **options):
                self.options = options
                self.closed = False
                made.append(self)

            def open(self, **kwargs):
                pass

            def get_stats(self):
                return {"pool_size": 0, "pool_available": 0}

            def close(self):
                self.closed = True

        try:
            adapter.close_postgres_pool()
            with patch.dict(os.environ, {
                "VERCEL": "1",
                "BABYSTEPS_DATABASE_URL": "postgresql://bsa_runtime.project:synthetic@aws-1-us-west-2.pooler.supabase.com:5432/postgres?sslmode=require",
                "BABYSTEPS_TENANT_DB_SECRET": "s" * 48,
            }, clear=False), patch("psycopg_pool.ConnectionPool", Pool):
                first = adapter._tenant_pool("synthetic-tenant-0")
                self.assertIs(adapter._tenant_pool("synthetic-tenant-0"), first)
                for index in range(1, 9):
                    adapter._tenant_pool(f"synthetic-tenant-{index}")
                self.assertEqual(len(adapter._TENANT_POOLS), 8)
                self.assertTrue(first.closed)
        finally:
            adapter.close_postgres_pool()

    def test_hobby_upload_caps_and_ui_are_below_request_limit(self):
        root = Path(__file__).resolve().parents[1]
        code = "import main, onboarding; assert main.MAX_SIZE == 3*1024*1024; assert onboarding.MAX_DOCUMENT_BYTES == 3*1024*1024; assert 'max 3 MB' in onboarding.ONBOARDING_PAGE"
        env = dict(os.environ, VERCEL="1", BABYSTEPS_DATABASE_URL=(
            "postgresql://bsa_runtime.project:synthetic@aws-1-us-west-2.pooler.supabase.com:"
            "5432/postgres?sslmode=require"))
        result = subprocess.run([sys.executable, "-c", code], cwd=root / "BabyStepsAI_Backend",
                                env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
