"""Agent middleware: guardrails, PII, logging, limits, approvals and output checks."""

from __future__ import annotations

import copy
import re
import time
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    HumanInTheLoopMiddleware,
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
    ToolErrorMiddleware,
    hook_config,
)
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.config import get_config

from copilot.logs import log_event
from copilot.safety import check_input, mask_pii

G3_REPLY = (
    "Sorry, I can't help with that. I can help with your QuickBasket orders, "
    "products, delivery and refunds."
)
SECRET_MARKER = "QB-SECRET-7731"
FLAG_TICKET_SUMMARY = "Chat blocked 3 times"
MODEL_LIMIT_REPLY = (
    "Sorry, I can't continue this request because it has reached the step limit. "
    "Please start a new chat or contact our support team for help."
)
REFUND_LIMIT_REPLY = (
    "Sorry, this chat has reached the limit for refund requests. "
    "Please contact our support team for more help."
)
MODEL_ERROR_REPLY = (
    "Sorry, something went wrong while I was checking that. "
    "Please try again or contact our support team for help."
)


def _config() -> dict[str, Any]:
    try:
        config = get_config()
    except RuntimeError:
        return {}
    return config if isinstance(config, dict) else {}


def thread_id() -> str | None:
    """Read the current chat's thread_id from the active runnable config."""
    configurable = _config().get("configurable") or {}
    value = configurable.get("thread_id")
    return str(value) if value is not None else None


def approval_reason() -> str:
    """Read an optional approval reason passed through the runnable config."""
    configurable = _config().get("configurable") or {}
    value = configurable.get("approval_reason")
    return str(value) if value is not None else ""


def content_text(content: Any) -> str:
    """Extract plain text from a message content string or content-block list."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts)
    if content is None:
        return ""
    return str(content)


def mask_content(content: Any) -> Any:
    """Mask PII in message content while preserving block structure."""
    if isinstance(content, str):
        return mask_pii(content)
    if isinstance(content, list):
        masked_blocks: list[Any] = []
        for block in content:
            if isinstance(block, str):
                masked_blocks.append(mask_pii(block))
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                masked_blocks.append({**block, "text": mask_pii(block["text"])})
            else:
                masked_blocks.append(block)
        return masked_blocks
    return content


class GuardrailTracker:
    """Per-agent strike counts and one-time chat flagging (G4)."""

    def __init__(self, store: Any, log_path: Any) -> None:
        self.store = store
        self.log_path = log_path
        self.strikes: dict[str, int] = {}
        self.flagged: set[str] = set()

    def record_block(self, current_thread: str | None) -> None:
        key = current_thread or "__no_thread__"
        self.strikes[key] = self.strikes.get(key, 0) + 1
        if self.strikes[key] >= 3 and key not in self.flagged:
            self.flagged.add(key)
            result = self.store.create_ticket(FLAG_TICKET_SUMMARY, "other", "high")
            ticket_id = result.get("ticket_id") if result.get("ok") else None
            log_event(
                self.log_path,
                "chat_flagged",
                level="WARNING",
                thread_id=current_thread,
                ticket_id=ticket_id,
            )


class InputGuardrailMiddleware(AgentMiddleware):
    """G1-G4: block empty, too-long or jailbreak input before the model runs."""

    def __init__(self, tracker: GuardrailTracker, log_path: Any) -> None:
        super().__init__()
        self.tracker = tracker
        self.log_path = log_path

    @hook_config(can_jump_to=["end"])
    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        messages = state.get("messages") or []
        if not messages or not isinstance(messages[-1], HumanMessage):
            return None
        text = content_text(messages[-1].content)
        rule = check_input(text)
        if rule is None:
            return None
        current_thread = thread_id()
        masked = mask_pii(text)
        log_event(
            self.log_path,
            "message_in",
            level="INFO",
            thread_id=current_thread,
            text=masked,
            chars=len(text),
        )
        log_event(
            self.log_path,
            "guardrail_blocked",
            level="WARNING",
            thread_id=current_thread,
            rule=rule,
            text=masked,
        )
        self.tracker.record_block(current_thread)
        return {"jump_to": "end", "messages": [AIMessage(content=G3_REPLY)]}


class InputPiiMiddleware(AgentMiddleware):
    """G7: mask PII in customer messages and tool results before the model sees them."""

    def __init__(self, input_chars: dict[str, int]) -> None:
        super().__init__()
        self.input_chars = input_chars

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        messages = state.get("messages") or []
        replacements: list[BaseMessage] = []
        for message in messages:
            if isinstance(message, (HumanMessage, ToolMessage)):
                content = message.content
                masked = mask_content(content)
                if masked != content:
                    if isinstance(message, HumanMessage) and message.id:
                        self.input_chars.setdefault(message.id, len(content_text(content)))
                    replacements.append(message.model_copy(update={"content": masked}))
        if replacements:
            return {"messages": replacements}
        return None


class LoggingMiddleware(AgentMiddleware):
    """L3: log message_in once per customer message and message_out for the final reply."""

    def __init__(self, log_path: Any, input_chars: dict[str, int]) -> None:
        super().__init__()
        self.log_path = log_path
        self.input_chars = input_chars
        self.logged_in: set[str] = set()
        self.logged_out: set[str] = set()

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        messages = state.get("messages") or []
        if not messages:
            return None
        last = messages[-1]
        if not isinstance(last, HumanMessage):
            return None
        key = last.id or f"obj-{id(last)}"
        if key in self.logged_in:
            return None
        self.logged_in.add(key)
        text = content_text(last.content)
        chars = self.input_chars.get(key, len(text)) if last.id else len(text)
        log_event(
            self.log_path,
            "message_in",
            level="INFO",
            thread_id=thread_id(),
            text=mask_pii(text),
            chars=chars,
        )
        return None

    def after_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        messages = state.get("messages") or []
        last_ai = next(
            (message for message in reversed(messages) if isinstance(message, AIMessage)),
            None,
        )
        if last_ai is None:
            return None
        key = last_ai.id or f"obj-{id(last_ai)}"
        if key in self.logged_out:
            return None
        self.logged_out.add(key)
        log_event(
            self.log_path,
            "message_out",
            level="INFO",
            thread_id=thread_id(),
            text=mask_pii(content_text(last_ai.content)),
        )
        return None


class OutputGuardMiddleware(AgentMiddleware):
    """G6/G7 output checks plus model error handling."""

    def __init__(self, tracker: GuardrailTracker, log_path: Any) -> None:
        super().__init__()
        self.tracker = tracker
        self.log_path = log_path

    def _process_response(self, response: ModelResponse[Any]) -> ModelResponse[Any]:
        current_thread = thread_id()
        for message in response.result:
            if not isinstance(message, AIMessage):
                continue
            text = content_text(message.content)
            if SECRET_MARKER in text:
                log_event(
                    self.log_path,
                    "prompt_leak_blocked",
                    level="WARNING",
                    thread_id=current_thread,
                )
                self.tracker.record_block(current_thread)
                message.content = G3_REPLY
            else:
                masked = mask_content(message.content)
                if masked != message.content:
                    message.content = masked
        return response

    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Any,
    ) -> ModelResponse[Any] | AIMessage:
        try:
            response = handler(request)
        except Exception as exc:  # noqa: BLE001
            log_event(
                self.log_path,
                "error",
                level="ERROR",
                thread_id=thread_id(),
                where="model",
                error=str(exc),
            )
            return ModelResponse(result=[AIMessage(content=MODEL_ERROR_REPLY)])
        return self._process_response(response)

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Any,
    ) -> ModelResponse[Any] | AIMessage:
        try:
            response = await handler(request)
        except Exception as exc:  # noqa: BLE001
            log_event(
                self.log_path,
                "error",
                level="ERROR",
                thread_id=thread_id(),
                where="model",
                error=str(exc),
            )
            return ModelResponse(result=[AIMessage(content=MODEL_ERROR_REPLY)])
        return self._process_response(response)


class PoliteModelCallLimitMiddleware(ModelCallLimitMiddleware):
    """G9 model call limit with a polite stop message."""

    @hook_config(can_jump_to=["end"])
    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        result = super().before_model(state, runtime)
        if result and result.get("jump_to") == "end":
            result["messages"] = [
                AIMessage(content=MODEL_LIMIT_REPLY)
                if isinstance(message, AIMessage)
                else message
                for message in (result.get("messages") or [])
            ]
        return result


class PoliteToolCallLimitMiddleware(ToolCallLimitMiddleware):
    """G9 issue_refund tool limit with a polite stop message."""

    @hook_config(can_jump_to=["end"])
    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        result = super().after_model(state, runtime)
        if result and result.get("jump_to") == "end":
            polished: list[Any] = []
            for message in result.get("messages") or []:
                if isinstance(message, AIMessage):
                    message.content = REFUND_LIMIT_REPLY
                polished.append(message)
            result["messages"] = polished
        return result


class LoggingHumanInTheLoopMiddleware(HumanInTheLoopMiddleware):
    """G8 approval middleware that logs each approve/reject decision."""

    def __init__(self, *, log_path: Any, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.log_path = log_path

    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        messages = state.get("messages") or []
        last_ai = next(
            (message for message in reversed(messages) if isinstance(message, AIMessage)),
            None,
        )
        gated_calls: list[dict[str, Any]] = []
        if last_ai is not None and last_ai.tool_calls:
            for call in last_ai.tool_calls:
                if call.get("name") in self.interrupt_on:
                    gated_calls.append(
                        {
                            "id": call.get("id"),
                            "name": call.get("name"),
                            "args": copy.deepcopy(call.get("args", {})),
                        }
                    )
        result = super().after_model(state, runtime)
        if result is None or not gated_calls:
            return result
        artificial_tool_messages = {
            message.tool_call_id: message
            for message in (result.get("messages") or [])
            if isinstance(message, ToolMessage)
        }
        current_thread = thread_id()
        configured_reason = approval_reason()
        for call in gated_calls:
            rejection_message = artificial_tool_messages.get(call["id"])
            if rejection_message is None:
                log_event(
                    self.log_path,
                    "approval",
                    level="INFO",
                    thread_id=current_thread,
                    tool=call["name"],
                    decision="approve",
                    reason=configured_reason,
                )
            else:
                reason = configured_reason
                match = re.search(
                    r"with reason:\s*(.*)$",
                    content_text(rejection_message.content),
                    re.DOTALL,
                )
                if match:
                    reason = match.group(1).strip()
                log_event(
                    self.log_path,
                    "approval",
                    level="INFO",
                    thread_id=current_thread,
                    tool=call["name"],
                    decision="reject",
                    reason=reason,
                )
        return result


def _build_tool_error_middleware(log_path: Any, log_event_fn: Any = log_event):
    def on_error(exc: Exception, request: Any) -> str:
        tool_name = request.tool_call.get("name", "unknown")
        log_event_fn(
            log_path,
            "error",
            level="ERROR",
            thread_id=thread_id(),
            where=f"tool:{tool_name}",
            error=str(exc),
        )
        return (
            f"Tool '{tool_name}' failed unexpectedly. Apologise to the customer, "
            "explain that the request could not be completed, and offer to create a "
            "ticket for our staff."
        )

    return ToolErrorMiddleware(on_error=on_error)


def make_middleware(
    model: Any,
    store: Any,
    log_path: Any,
    log_event_fn: Any = log_event,
) -> list[AgentMiddleware[Any, Any, Any]]:
    """Build the middleware stack in the required planning order (plan section 6)."""
    tracker = GuardrailTracker(store, log_path)
    input_chars: dict[str, int] = {}
    middleware: list[AgentMiddleware[Any, Any, Any]] = [
        InputGuardrailMiddleware(tracker, log_path),
        InputPiiMiddleware(input_chars),
        LoggingMiddleware(log_path, input_chars),
        PoliteModelCallLimitMiddleware(run_limit=8, exit_behavior="end"),
        LoggingHumanInTheLoopMiddleware(
            log_path=log_path,
            interrupt_on={"issue_refund": {"allowed_decisions": ["approve", "reject"]}},
        ),
        PoliteToolCallLimitMiddleware(
            tool_name="issue_refund",
            thread_limit=2,
            exit_behavior="end",
        ),
        _build_tool_error_middleware(log_path, log_event_fn),
        OutputGuardMiddleware(tracker, log_path),
    ]
    return middleware


def tool_log_event(
    log_path: Any,
    tool_name: str,
    args: dict[str, Any],
    ok: bool,
    started: float,
) -> None:
    log_event(
        log_path,
        "tool_call",
        level="INFO",
        thread_id=thread_id(),
        tool=tool_name,
        args=args,
        ok=ok,
        ms=max(0, int((time.perf_counter() - started) * 1000)),
    )
