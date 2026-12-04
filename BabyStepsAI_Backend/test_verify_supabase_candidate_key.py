"""Unit tests ensure candidate-key verification never returns a credential."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import verify_supabase_candidate_key as verifier


class SupabaseCandidateKeyTests(unittest.TestCase):
    def test_candidate_key_is_passed_only_to_read_only_bucket_verifier(self):
        key = "sb_secret_synthetic_candidate"
        expected = {"bucket_private": True, "bucket_ready": True, "file_size_limit": 100}
        with patch.dict(os.environ, {"SUPABASE_URL": "https://fixture.supabase.co",
                                     "SUPABASE_CANDIDATE_SECRET_KEY": key,
                                     "SUPABASE_PRIVATE_BUCKET": "babystepsai-private"}, clear=True), \
                patch.object(verifier, "verify_private_bucket", return_value=expected) as check:
            result = verifier.verify_candidate_key()
        self.assertEqual(result, expected)
        self.assertEqual(check.call_args.kwargs["config"]["key"], key)
        self.assertNotIn(key, repr(result))

    def test_refuses_publishable_or_legacy_candidate_key(self):
        with patch.dict(os.environ, {"SUPABASE_URL": "https://fixture.supabase.co",
                                     "SUPABASE_CANDIDATE_SECRET_KEY": "sb_publishable_synthetic"}, clear=True):
            with self.assertRaises(RuntimeError):
                verifier.verify_candidate_key()


if __name__ == "__main__":
    unittest.main()
