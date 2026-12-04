"""Read-only check for a replacement Supabase Storage server key.

Supply SUPABASE_CANDIDATE_SECRET_KEY through a secret manager's process
environment. The value is never printed or written to disk by this utility.
It checks the existing private bucket and limits before an old key is revoked.
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

from private_storage import verify_private_bucket

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


def verify_candidate_key() -> dict:
    base = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_CANDIDATE_SECRET_KEY", "").strip()
    bucket = os.environ.get("SUPABASE_PRIVATE_BUCKET", "babystepsai-private").strip()
    parsed = urlsplit(base)
    if (parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".supabase.co")
            or parsed.username or parsed.password):
        raise RuntimeError("A valid HTTPS Supabase project URL is required.")
    if not key.startswith("sb_secret_"):
        raise RuntimeError("Candidate must be a server-side sb_secret_ key.")
    if not bucket:
        raise RuntimeError("SUPABASE_PRIVATE_BUCKET is required.")
    return verify_private_bucket(config={"base": base, "key": key, "bucket": bucket,
                                        "legacy_jwt": False})


if __name__ == "__main__":
    result = verify_candidate_key()
    print("Replacement Supabase key authenticated; private bucket and limits verified.")
    print(f"Bucket ready: {result['bucket_ready']}; private: {result['bucket_private']}; "
          f"file-size limit: {result['file_size_limit']} bytes.")
