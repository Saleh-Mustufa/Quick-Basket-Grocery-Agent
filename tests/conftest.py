"""Shared pytest fixtures: offline env and injected stores."""

from __future__ import annotations

import os

import pytest

import copilot.config as config_module
from copilot.store import Store

os.environ["LANGSMITH_TRACING"] = "false"
os.environ.pop("LANGSMITH_API_KEY", None)
os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ.pop("LANGCHAIN_API_KEY", None)
os.environ.setdefault("STORE_TODAY", "2026-12-21")
os.environ.setdefault("REQUESTS_PER_MINUTE", "6")
config_module.load_dotenv = lambda *args, **kwargs: False


@pytest.fixture(autouse=True)
def offline_env(monkeypatch: pytest.MonkeyPatch):
    """Force tests offline: no .env loading, tracing off, no LangSmith key."""
    monkeypatch.setattr(config_module, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.delenv("LANGCHAIN_API_KEY", raising=False)
    monkeypatch.setenv("STORE_TODAY", "2026-12-21")
    monkeypatch.setenv("REQUESTS_PER_MINUTE", "6")


@pytest.fixture()
def store() -> Store:
    return Store(data_dir="data", today="2026-12-21")


@pytest.fixture()
def log_path(tmp_path):
    return tmp_path / "logs" / "copilot.jsonl"


@pytest.fixture()
def desk(log_path):
    from copilot.tickets import TicketDesk

    return TicketDesk(":memory:", log_path=str(log_path))


@pytest.fixture()
def fake_search():
    """A tiny deterministic search stub for customer assistant tests."""
    from tests.fakes import FakeSearchResult

    return FakeSearchResult()
