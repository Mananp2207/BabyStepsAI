from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from deployment_safety import blocked_feature, email_allowed_for_login, validate_staging_environment


class DeploymentSafetyTests(unittest.TestCase):
    def test_staging_blocks_browser_workflows_matching_and_submission_server_side(self):
        with patch.dict(os.environ, {"BABYSTEPS_DEPLOYMENT_MODE": "staging"}):
            for path in (
                "/api/applications/queue", "/api/applications/dry-run", "/api/applications/prepare",
                "/api/applications/form-inspections", "/api/applications/7/verification-session/start",
                "/api/applications/saved-jobs/job/preparation-authorization",
            ):
                self.assertIsNotNone(blocked_feature(path, "POST"), path)
            self.assertIsNotNone(blocked_feature("/api/applications/123/verification-session", "GET"))
            self.assertIsNotNone(blocked_feature("/api/applications/123/submit", "GET"))
            for path in (
                "/api/workflows", "/api/workflows/current/resume", "/api/jobs/analyze-matches",
                "/api/jobs/matches/retry-failed", "/api/jobs/matches/abc/recover",
                "/api/employer-discovery/run", "/api/employers/discover-source",
                "/api/applications/123/submit",
            ):
                self.assertIsNotNone(blocked_feature(path, "POST"), path)

    def test_supervised_read_only_routes_and_development_mode_are_not_feature_blocked(self):
        with patch.dict(os.environ, {"BABYSTEPS_DEPLOYMENT_MODE": "staging"}):
            self.assertIsNone(blocked_feature("/api/applications", "GET"))
            self.assertIsNone(blocked_feature("/api/jobs/search", "POST"))
            self.assertIsNone(blocked_feature("/api/application-answers/draft", "POST"))
        with patch.dict(os.environ, {"BABYSTEPS_DEPLOYMENT_MODE": "development"}):
            self.assertIsNone(blocked_feature("/api/applications/prepare", "POST"))

    def test_oidc_staging_never_starts_unattended_auto_apply_scheduler(self):
        import tenant_context
        import workflow_orchestrator
        with patch.object(tenant_context, "AUTH_MODE", "oidc"), \
             patch.object(workflow_orchestrator, "_auto_apply_thread", None):
            workflow_orchestrator.start_auto_apply_scheduler()
            self.assertIsNone(workflow_orchestrator._auto_apply_thread)

    def test_staging_login_requires_verified_google_account_email_allowlist(self):
        with patch.dict(os.environ, {
            "BABYSTEPS_DEPLOYMENT_MODE": "staging",
            "BABYSTEPS_STAGING_ALLOWED_EMAILS": "synthetic-a@example.test, synthetic-b@example.test",
        }):
            self.assertTrue(email_allowed_for_login("Synthetic-A@example.test"))
            self.assertFalse(email_allowed_for_login("unlisted@example.test"))
        with patch.dict(os.environ, {"BABYSTEPS_DEPLOYMENT_MODE": "development"}):
            self.assertTrue(email_allowed_for_login("anyone@example.test"))

    def test_staging_environment_requires_runtime_pooler_and_no_admin_credentials(self):
        base = {
            "BABYSTEPS_DEPLOYMENT_MODE": "staging",
            "BABYSTEPS_AUTH_MODE": "oidc",
            "BABYSTEPS_COOKIE_SECURE": "true",
            "BABYSTEPS_DATABASE_URL": "postgresql://bsa_runtime.projectref:synthetic@aws-1-us-west-2.pooler.supabase.com:5432/postgres?sslmode=require",
            "BABYSTEPS_TENANT_DB_SECRET": "t" * 48,
            "BABYSTEPS_SESSION_SECRET": "s" * 48,
            "BABYSTEPS_OIDC_ISSUER": "https://accounts.google.com",
            "BABYSTEPS_OIDC_CLIENT_ID": "synthetic-client",
            "BABYSTEPS_OIDC_CLIENT_SECRET": "synthetic-secret",
            "BABYSTEPS_OIDC_REDIRECT_URI": "https://staging.example.test/auth/callback",
            "BABYSTEPS_PUBLIC_ORIGIN": "https://staging.example.test",
            "SUPABASE_URL": "https://synthetic.supabase.co",
            "SUPABASE_SECRET_KEY": "sb_secret_synthetic_only",
            "SUPABASE_PRIVATE_BUCKET": "babystepsai-private",
            "BABYSTEPS_STORAGE_BACKEND": "supabase",
            "BABYSTEPS_DATA_ROOT": "/tmp/babystepsai-private",
            "BABYSTEPS_STAGING_ALLOWED_EMAILS": "synthetic-a@example.test",
        }
        with patch.dict(os.environ, base, clear=True):
            validate_staging_environment()
        with patch.dict(os.environ, {**base, "BABYSTEPS_DATABASE_URL": "postgresql://postgres:synthetic@db.example.test:5432/postgres?sslmode=require"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "restricted Supabase Session Pooler"):
                validate_staging_environment()
        with patch.dict(os.environ, {**base, "BABYSTEPS_MIGRATOR_DATABASE_URL": "postgresql://synthetic"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "must not be present"):
                validate_staging_environment()
        with patch.dict(os.environ, {**base, "DATABASE_URL": "postgresql://synthetic"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "must not be present"):
                validate_staging_environment()

    def test_misconfigured_staging_import_fails_before_sqlite_bootstrap(self):
        backend = Path(__file__).resolve().parent
        source_dirs = (backend / "private_resumes", backend / "private_application_artifacts")
        source_dirs_before = tuple(path.exists() for path in source_dirs)
        with tempfile.TemporaryDirectory(prefix="bsa-staging-no-fallback-") as data_root:
            env = dict(os.environ)
            for key in ("BABYSTEPS_DATABASE_URL", "DATABASE_URL", "BABYSTEPS_MIGRATOR_DATABASE_URL",
                        "BABYSTEPS_ADMIN_DATABASE_URL", "BABYSTEPS_SESSION_SECRET", "BABYSTEPS_OIDC_CLIENT_ID",
                        "BABYSTEPS_OIDC_CLIENT_SECRET", "BABYSTEPS_OIDC_REDIRECT_URI", "BABYSTEPS_PUBLIC_ORIGIN",
                        "SUPABASE_URL", "SUPABASE_SECRET_KEY", "BABYSTEPS_STAGING_ALLOWED_EMAILS"):
                env.pop(key, None)
            env.update(BABYSTEPS_DEPLOYMENT_MODE="staging", BABYSTEPS_AUTH_MODE="local",
                       BABYSTEPS_DATA_ROOT=data_root, BABYSTEPS_AUTH_DB=str(Path(data_root)/"auth.sqlite3"))
            result = subprocess.run([sys.executable, "-c", "import main"], cwd=backend, env=env,
                                    capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(list(Path(data_root).rglob("*.sqlite*")))
            self.assertEqual(tuple(path.exists() for path in source_dirs), source_dirs_before)

    def test_unconfigured_test_startup_never_opens_legacy_applicant_database(self):
        backend = Path(__file__).resolve().parent
        legacy_db = backend / "babysteps.db"
        with tempfile.TemporaryDirectory(prefix="bsa-test-data-root-") as configured_root:
            env = dict(os.environ)
            for key in ("BABYSTEPS_DATA_ROOT", "BABYSTEPS_AUTH_DB", "BABYSTEPS_DATABASE_URL",
                        "DATABASE_URL", "BABYSTEPS_MIGRATOR_DATABASE_URL", "BABYSTEPS_ADMIN_DATABASE_URL"):
                env.pop(key, None)
            env.update(BABYSTEPS_DEPLOYMENT_MODE="development", BABYSTEPS_AUTH_MODE="local")
            code = r'''import unittest
from pathlib import Path
import hashlib
import tenant_context
legacy = Path(tenant_context._BACKEND_ROOT) / "babysteps.db"
def digest(path):
    if not path.exists(): return "absent"
    with path.open("rb") as stream: return hashlib.file_digest(stream, "sha256").hexdigest()
before = digest(legacy)
import main
target = tenant_context.database_path(legacy)
after = digest(legacy)
assert before == after, "test import changed the legacy applicant database"
assert target != legacy and str(target).startswith(str(Path(__import__("tempfile").gettempdir()) / "babystepsai-test-data"))
print("isolated-test-startup-ok")'''
            result = subprocess.run([sys.executable, "-c", code], cwd=backend, env=env,
                                    capture_output=True, text=True, timeout=40)
            self.assertEqual(result.returncode, 0, result.stderr[-1200:])
            self.assertIn("isolated-test-startup-ok", result.stdout)

            # An explicit test data root is honored and never resolves to the
            # real shared database, even when the test runner imports modules.
            explicit_env = dict(env, BABYSTEPS_DATA_ROOT=configured_root)
            explicit_code = r'''from pathlib import Path
import tenant_context
legacy = Path(tenant_context._BACKEND_ROOT) / "babysteps.db"
target = tenant_context.database_path(legacy)
assert target != legacy and str(target).startswith(__import__("os").environ["BABYSTEPS_DATA_ROOT"])
print("explicit-test-root-ok")'''
            explicit = subprocess.run([sys.executable, "-c", explicit_code], cwd=backend, env=explicit_env,
                                       capture_output=True, text=True, timeout=20)
            self.assertEqual(explicit.returncode, 0, explicit.stderr[-1200:])
            self.assertIn("explicit-test-root-ok", explicit.stdout)
            self.assertFalse(list(Path(configured_root).rglob("*.sqlite*")))


if __name__ == "__main__":
    unittest.main()
