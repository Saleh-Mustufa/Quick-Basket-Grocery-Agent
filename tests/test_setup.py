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
