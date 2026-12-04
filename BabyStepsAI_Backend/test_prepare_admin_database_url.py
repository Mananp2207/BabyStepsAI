"""Regression tests for the hidden-password Session Pooler helper."""
from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch
from urllib.parse import unquote, urlsplit

import prepare_admin_database_url as helper


class PrepareAdminDatabaseURLTests(unittest.TestCase):
    def test_admin_url_uses_confirmed_endpoint_and_encodes_password(self):
        password = "synthetic p@ss:/word"
        result = helper.build_admin_url(password)
        parsed = urlsplit(result)
        self.assertEqual(parsed.hostname, "aws-1-us-west-2.pooler.supabase.com")
        self.assertEqual(parsed.port, 5432)
        self.assertEqual(parsed.username, "postgres.myxtbptevvioebxucnhj")
        self.assertEqual(parsed.path, "/postgres")
        self.assertEqual(parsed.query, "sslmode=require")
        self.assertEqual(unquote(parsed.password or ""), password)

    def test_connect_uses_individual_psycopg_parameters(self):
        mock_connection = MagicMock()
        mock_connection.__enter__.return_value = mock_connection
        mock_connection.execute.return_value.fetchone.return_value = (True, True)
        with patch.object(helper, "check_dns_and_tcp") as dns, \
                patch.object(helper.psycopg, "connect", return_value=mock_connection) as connect:
            helper.verify_admin_connection("synthetic-password")
        dns.assert_called_once_with(helper.DB_HOST, helper.DB_PORT)
        connect.assert_called_once_with(host=helper.DB_HOST, port=5432,
                                        user=helper.DB_USER, dbname="postgres",
                                        password="synthetic-password", sslmode="require",
                                        connect_timeout=12)

    def test_requires_role_management_privileges(self):
        mock_connection = MagicMock()
        mock_connection.__enter__.return_value = mock_connection
        mock_connection.execute.return_value.fetchone.return_value = (False, False)
        with patch.object(helper, "check_dns_and_tcp"), \
                patch.object(helper.psycopg, "connect", return_value=mock_connection):
            with self.assertRaises(helper.StageError) as caught:
                helper.verify_admin_connection("synthetic-password")
        self.assertEqual(caught.exception.stage, "Administrator privileges")
        self.assertNotIn("synthetic-password", str(caught.exception))

    def test_password_prompt_is_the_only_prompt_and_output_omits_password(self):
        password = "synthetic-no-display-password"
        output = io.StringIO()
        with patch.object(helper, "_ensure_private_ignored_env"), \
                patch.object(helper.getpass, "getpass", return_value=password) as prompt, \
                patch.object(helper, "verify_admin_connection") as verify, \
                patch.object(helper, "_write_admin_url") as save, \
                redirect_stdout(output):
            result = helper.main()
        self.assertEqual(result, 0)
        prompt.assert_called_once()
        verify.assert_called_once_with(password)
        save.assert_called_once()
        self.assertNotIn(password, output.getvalue())

    def test_dns_failure_and_psycopg_native_tls_failure_have_distinct_stages(self):
        with patch.object(helper.socket, "getaddrinfo", side_effect=helper.socket.gaierror):
            with self.assertRaises(helper.StageError) as caught:
                helper.check_dns_and_tcp(helper.DB_HOST)
        self.assertEqual(caught.exception.stage, "DNS")

        error = helper.psycopg.OperationalError("SSL handshake failed; synthetic details")
        with patch.object(helper, "check_dns_and_tcp"), \
                patch.object(helper.psycopg, "connect", side_effect=error):
            with self.assertRaises(helper.StageError) as caught:
                helper.verify_admin_connection("synthetic-password")
        self.assertEqual(caught.exception.stage, "TLS")
        self.assertNotIn("synthetic details", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
