"""Offline scripted fake chat model and Phase 2 fakes for tests (S6, P4)."""

from __future__ import annotations

import copy
import math
from typing import Any

from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field


def fake_embeddings(size: int = 64) -> DeterministicFakeEmbedding:
    """Return LangChain's deterministic fake embeddings (P4, K3)."""
    return DeterministicFakeEmbedding(size=size)


def _cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


class FakePineconeIndex:
    """Tiny in-memory stand-in for one Pinecone index used by offline tests."""

    def __init__(self) -> None:
        self.namespaces: dict[str, dict[str, dict[str, Any]]] = {}
        self.dimension: int | None = None

    def delete(self, delete_all: bool = False, namespace: str = "", **_: Any) -> dict[str, Any]:
        if delete_all:
            self.namespaces.pop(namespace, None)
        return {}

    def upsert(self, vectors: list[dict[str, Any]], namespace: str = "", **_: Any) -> dict[str, Any]:
        bucket = self.namespaces.setdefault(namespace, {})
        for record in vectors:
            values = [float(value) for value in record["values"]]
            if self.dimension is None:
                self.dimension = len(values)
            bucket[str(record["id"])] = {
                "values": values,
                "metadata": copy.deepcopy(record.get("metadata") or {}),
            }
        return {"upserted_count": len(vectors)}

    def query(
        self,
        vector: list[float],
        top_k: int = 3,
        include_metadata: bool = True,
        namespace: str = "",
        **_: Any,
    ) -> dict[str, Any]:
        bucket = self.namespaces.get(namespace, {})
        scored = [
            {
                "id": key,
                "score": _cosine([float(value) for value in vector], record["values"]),
                "metadata": copy.deepcopy(record["metadata"]) if include_metadata else {},
            }
            for key, record in bucket.items()
        ]
        scored.sort(key=lambda item: item["score"], reverse=True)
        return {"matches": scored[:top_k]}

    def describe_index_stats(self) -> dict[str, Any]:
        return {
            "dimension": self.dimension,
            "namespaces": {
                name: {"vector_count": len(records)}
                for name, records in self.namespaces.items()
            },
        }


class FakePineconeClient:
    """In-memory Pinecone client so tests never touch the network (P4)."""

    def __init__(self) -> None:
        self.indexes: dict[str, FakePineconeIndex] = {}

    def has_index(self, name: str, **_: Any) -> bool:
        return name in self.indexes

    def create_index(self, name: str, dimension: int, **_: Any) -> None:
        index = FakePineconeIndex()
        index.dimension = dimension
        self.indexes[name] = index

    def Index(self, name: str) -> FakePineconeIndex:  # noqa: N802 - matches the SDK
        if name not in self.indexes:
            raise RuntimeError(f"Pinecone index '{name}' does not exist")
        return self.indexes[name]


def memory_pinecone() -> FakePineconeClient:
    """Return an in-memory Pinecone client so tests never touch the network (P4)."""
    return FakePineconeClient()


def memory_vector_store() -> FakePineconeClient:
    """Alias kept for readability in vector-store tests (P4)."""
    return memory_pinecone()


class FakeSearchResult:
    """Search stub returning a preset result dict and recording queries."""

    def __init__(self, result: dict[str, Any] | None = None) -> None:
        self.queries: list[str] = []
        self.result = result or {
            "found": True,
            "results": [
                {
                    "text": "Card on delivery works for Karachi orders.",
                    "source": "Payment methods › Card on delivery",
                    "file": "06-payment-methods.md",
                    "score": 0.92,
                }
            ],
            "error": None,
        }

    def search(self, query: str) -> dict[str, Any]:
        self.queries.append(query)
        return self.result


def _normalize_action(action: Any, tool_call_counter: list[int]) -> Any:
    if isinstance(action, Exception):
        return action
    if callable(action) and not isinstance(action, type):
        return action
    if isinstance(action, BaseMessage):
        message = action.model_copy(deep=True)
        for call in getattr(message, "tool_calls", None) or []:
            if not call.get("id"):
                call["id"] = f"call_{tool_call_counter[0]}"
                tool_call_counter[0] += 1
        return message
    if isinstance(action, str):
        return AIMessage(content=action)
    if isinstance(action, dict):
        if "tool_calls" in action:
            tool_calls = []
            for call in action["tool_calls"]:
                tool_calls.append(
                    {
                        "name": call["name"],
                        "args": call.get("args", {}),
                        "id": call.get("id") or f"call_{tool_call_counter[0]}",
                    }
                )
                tool_call_counter[0] += 1
            return AIMessage(content=action.get("content", ""), tool_calls=tool_calls)
        if "tool" in action or "name" in action:
            name = action.get("tool", action.get("name"))
            call_id = action.get("id") or f"call_{tool_call_counter[0]}"
            tool_call_counter[0] += 1
            return AIMessage(
                content=action.get("content", ""),
                tool_calls=[
                    {"name": name, "args": action.get("args", {}), "id": call_id}
                ],
            )
        if "content" in action:
            return AIMessage(content=action["content"])
    raise TypeError(f"Unsupported scripted action: {action!r}")


class _ScriptedStructuredRunnable:
    """Runnable returned by `with_structured_output` for scripted triage tests."""

    def __init__(self, model: "ScriptedFakeChatModel", schema: Any) -> None:
        self.model = model
        self.schema = schema

    def invoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        self.model.structured_inputs.append(input)
        self.model.structured_call_count += 1
        if self.model.structured_script:
            item = self.model.structured_script.pop(0)
        else:
            item = self.model.structured_response
        if isinstance(item, Exception):
            raise item
        if item is None:
            raise RuntimeError("No scripted structured response was provided.")
        if isinstance(item, BaseMessage):
            text = item.content if isinstance(item.content, str) else str(item.content)
            return self.schema.model_validate_json(text)
        if isinstance(item, dict):
            if isinstance(self.schema, type):
                return self.schema(**item)
            return item
        return item

    async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        return self.invoke(input, config, **kwargs)


class ScriptedFakeChatModel(BaseChatModel):
    """A deterministic, offline chat model that follows a script of replies."""

    script: list[Any] = Field(default_factory=list)
    structured_script: list[Any] = Field(default_factory=list)
    structured_response: Any = None
    structured_inputs: list[Any] = Field(default_factory=list)
    structured_call_count: int = 0
    received_messages: list[list[Any]] = Field(default_factory=list)
    bound_tools: list[Any] = Field(default_factory=list)
    bound_tool_names: list[str] = Field(default_factory=list)
    call_count: int = 0
    _tool_call_counter: list[int] = [0]

    def __init__(self, script: list[Any] | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        if script is not None:
            self.script = list(script)

    @property
    def _llm_type(self) -> str:
        return "scripted-fake"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedFakeChatModel":
        """Accept tool definitions and return self for `create_agent`."""
        self.bound_tools = list(tools)
        names = []
        for tool in tools:
            if isinstance(tool, dict):
                names.append(str(tool.get("name", "")))
            else:
                names.append(str(getattr(tool, "name", getattr(tool, "__name__", ""))))
        self.bound_tool_names = names
        return self

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
        """Return a scripted structured-output runnable."""
        return _ScriptedStructuredRunnable(self, schema)

    def _record_and_pick(self, messages: list[BaseMessage]) -> Any:
        self.received_messages.append(list(messages))
        self.call_count += 1
        if not self.script:
            return AIMessage(content="No further scripted reply.")
        action = self.script.pop(0)
        if isinstance(action, Exception):
            raise action
        if callable(action) and not isinstance(action, type):
            action = action(messages)
            if isinstance(action, Exception):
                raise action
        return _normalize_action(copy.deepcopy(action), self._tool_call_counter)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        action = self._record_and_pick(messages)
        if isinstance(action, BaseMessage):
            message = action
        else:
            message = AIMessage(content=str(action))
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def text_reply(text: str) -> str:
    """Small helper for readable scripts."""
    return text


def tool_call(name: str, **args: Any) -> dict[str, Any]:
    """Small helper to script one tool call."""
    return {"tool": name, "args": args}


def human(text: str) -> HumanMessage:
    """Create a human message for invoking an agent."""
    return HumanMessage(content=text)
