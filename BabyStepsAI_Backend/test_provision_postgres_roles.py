"""Tests for safe handling of the one-time administrator URL."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import provision_postgres_roles as provisioner


class ProvisionPostgresRolesTests(unittest.TestCase):
    def test_replacement_removes_temporary_admin_url_and_keeps_role_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("BABYSTEPS_ADMIN_DATABASE_URL=admin-secret\nOTHER=value\n")
            values = {"BABYSTEPS_DATABASE_URL": "runtime-replacement",
                      "BABYSTEPS_MIGRATOR_DATABASE_URL": "migrator-replacement",
                      "BABYSTEPS_RUNTIME_DB_ROLE": "bsa_runtime"}
            with patch.object(provisioner, "ENV_FILE", env_file):
                provisioner._replace_env(values)
            result = env_file.read_text()
            self.assertNotIn("BABYSTEPS_ADMIN_DATABASE_URL", result)
            self.assertNotIn("admin-secret", result)
            self.assertIn("BABYSTEPS_DATABASE_URL=runtime-replacement", result)
            self.assertIn("BABYSTEPS_MIGRATOR_DATABASE_URL=migrator-replacement", result)
            self.assertIn("OTHER=value", result)


if __name__ == "__main__":
    unittest.main()
