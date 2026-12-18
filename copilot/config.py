"""Settings and model configuration (S3, S4, S5, R29)."""

from __future__ import annotations

import os

from dotenv import load_dotenv


def store_today() -> str:
    """Return the STORE_TODAY date as text, like "2026-12-21"."""
    load_dotenv()
    return os.getenv("STORE_TODAY") or "2026-12-21"
