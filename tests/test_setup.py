"""Setup tests (S7, S4, S5): data loads, fake model in agent, settings from env."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from langchain.agents import create_agent
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from copilot.config import get_model, store_today, tracing_configured
from copilot.store import Store
from tests.fakes import ScriptedFakeChatModel


def test_S7a_data_files_load():
    orders = json.loads(Path("data/orders.json").read_text(encoding="utf-8"))
    products = json.loads(Path("data/products.json").read_text(encoding="utf-8"))
    assert len(orders) == 25
    assert len(products) == 20
    store = Store(data_dir="data", today="2026-12-21")
    assert store.get_order("QB-1001") is not None
    assert store.find_products("milk")


def test_S7b_fake_model_calls_one_tool_inside_agent():
    @tool
    def echo(text: str) -> str:
        """Return the text prefixed with echo."""
        return f"echo:{text}"

    fake = ScriptedFakeChatModel(
        script=[
            {"tool": "echo", "args": {"text": "hello"}},
            "finished",
        ]
    )
    agent = create_agent(
        fake,
        tools=[echo],
        system_prompt="Use tools when asked.",
        checkpointer=InMemorySaver(),
    )
    result = agent.invoke(
        {"messages": [{"role": "user", "content": "say hello"}]},
        config={"configurable": {"thread_id": "setup-test"}},
    )
    assert fake.call_count == 2
    assert fake.bound_tool_names == ["echo"]
    assert fake.received_messages[0][-1].content == "say hello"
    assert any(
        isinstance(message, AIMessage) and message.content == "finished"
        for message in result["messages"]
    )


def test_S7c_settings_read_from_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MODEL", "openai:test-model")
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("REQUESTS_PER_MINUTE", "12")
    model = get_model()
    assert model.model_name == "test-model"
    assert model.max_retries == 3
    assert model.rate_limiter is not None
    monkeypatch.setenv("STORE_TODAY", "2027-01-02")
    assert store_today() == "2027-01-02"


def test_S4a_missing_model_raises(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("MODEL", raising=False)
    with pytest.raises(RuntimeError, match="MODEL"):
        get_model()


def test_S4b_missing_key_raises(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MODEL", "openai:test-model")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        get_model()
    monkeypatch.setenv("MODEL", "google_genai:gemini-test")
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    with pytest.raises(RuntimeError, match="GOOGLE_API_KEY"):
        get_model()


def test_S4c_google_prefix_builds_model(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MODEL", "google_genai:gemini-test")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")
    model = get_model()
    assert model.model == "gemini-test"
    assert model.rate_limiter is not None


def test_S4d_unknown_prefix_raises(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MODEL", "bogus:some-model")
    with pytest.raises(RuntimeError, match="provider"):
        get_model()


def test_S5_store_today_defaults_when_unset(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("STORE_TODAY", raising=False)
    assert store_today() == "2026-12-21"


def test_trace_a_tracing_is_opt_in_from_env_only(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGSMITH_API_KEY", "")
    assert tracing_configured() is False
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    assert tracing_configured() is False
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-langsmith-key")
    assert tracing_configured() is True
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    assert tracing_configured() is False


# ---------------------------------------------------------------- Phase 2 setup (P1-P7)


def test_P2_P3_phase2_settings_load(monkeypatch: pytest.MonkeyPatch, tmp_path):
    from copilot import config as cfg

    monkeypatch.setenv("EMBEDDING_MODEL", "openai:text-embedding-3-small")
    monkeypatch.setenv("EMBEDDING_DIM", "1536")
    monkeypatch.setenv("QDRANT_URL", "")
    monkeypatch.setenv("QDRANT_PATH", str(tmp_path / "qdrant_data"))
    monkeypatch.setenv("QDRANT_COLLECTION", "test_help")
    monkeypatch.setenv("MIN_SCORE", "0.42")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "db" / "qb.db"))
    monkeypatch.setenv("FRONTEND_ORIGIN", "http://localhost:3000")
    monkeypatch.setenv("MAX_MESSAGES_PER_10_MIN", "7")
    assert cfg.embedding_model() == "openai:text-embedding-3-small"
    assert cfg.embedding_dim() == 1536
    assert cfg.qdrant_path() == str(tmp_path / "qdrant_data")
    assert cfg.qdrant_collection() == "test_help"
    assert cfg.min_score() == 0.42
    assert cfg.db_path() == str(tmp_path / "db" / "qb.db")
    assert cfg.frontend_origin() == "http://localhost:3000"
    assert cfg.max_messages_per_10_min() == 7


def test_P4_fake_embeddings_and_memory_qdrant_are_offline():
    from qdrant_client import QdrantClient

    from tests.fakes import fake_embeddings, memory_qdrant, memory_vector_store

    embeddings = fake_embeddings()
    first = embeddings.embed_query("same text")
    second = embeddings.embed_query("same text")
    other = embeddings.embed_query("different text")
    assert len(first) == 64
    assert first == second
    assert first != other
    client = memory_qdrant()
    assert isinstance(client, QdrantClient)
    assert isinstance(memory_vector_store(), QdrantClient)
    assert client.get_collections().collections == []


def test_P3_get_embeddings_selects_provider_from_settings(monkeypatch: pytest.MonkeyPatch):
    from copilot.config import get_embeddings

    monkeypatch.setenv("EMBEDDING_MODEL", "openai:text-embedding-3-small")
    monkeypatch.setenv("EMBEDDING_DIM", "1536")
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    embeddings = get_embeddings()
    assert embeddings.model == "text-embedding-3-small"
    assert embeddings.dimensions == 1536

    monkeypatch.setenv("EMBEDDING_MODEL", "gemini-embedding-001")
    monkeypatch.setenv("EMBEDDING_DIM", "768")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")
    google_embeddings = get_embeddings()
    assert google_embeddings.model == "gemini-embedding-001"
    assert google_embeddings.output_dimensionality == 768

    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GOOGLE_API_KEY"):
        get_embeddings()


def test_P3_get_vector_client_uses_local_folder_when_url_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path
):
    from copilot.config import get_vector_client

    monkeypatch.setenv("QDRANT_URL", "")
    monkeypatch.setenv("QDRANT_PATH", str(tmp_path / "local_qdrant"))
    client = get_vector_client()
    try:
        assert client.get_collections().collections == []
    finally:
        client.close()
    assert (tmp_path / "local_qdrant").exists()


def test_P3_rag_check_prints_dimension_and_qdrant_ok(monkeypatch: pytest.MonkeyPatch, capsys):
    from copilot import config as cfg
    from tests.fakes import fake_embeddings, memory_qdrant

    monkeypatch.setattr(cfg, "get_embeddings", lambda: fake_embeddings())
    monkeypatch.setattr(cfg, "get_vector_client", lambda: memory_qdrant())
    assert cfg.main(["rag"]) == 0
    output = capsys.readouterr().out
    assert "64" in output
    assert "Qdrant OK" in output


def test_P5_gitignore_ignores_db_and_qdrant_and_web_build_artifacts():
    text = Path(".gitignore").read_text(encoding="utf-8")
    for pattern in ("db/", "qdrant_data/", "web/node_modules/", "web/.next/"):
        assert pattern in text, pattern


def test_P7_phase1_data_and_given_phase2_files_are_intact():
    from copilot.knowledge import load_help_pages

    assert len(load_help_pages("data/help")) == 20
    assert len(json.loads(Path("data/customers.json").read_text(encoding="utf-8"))) == 25
    for name in ("help_cases.jsonl", "handover_cases.jsonl", "attacks_phase2.jsonl"):
        assert Path("evals", name).exists()


def test_P6_app_imports_without_keys_db_or_qdrant(monkeypatch: pytest.MonkeyPatch):
    from copilot.api import create_app

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("QDRANT_URL", raising=False)
    monkeypatch.delenv("QDRANT_API_KEY", raising=False)
    app = create_app()
    assert app.state.search is None
    assert app.state.desk is None
    assert app.state.model is None
