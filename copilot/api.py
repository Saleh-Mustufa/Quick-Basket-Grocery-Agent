"""FastAPI backend for the QuickBasket staff console (bonus API)."""

from __future__ import annotations

import os
import threading
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import BaseModel

from copilot import config as copilot_config
from copilot.agent import (
    approval_details,
    build_agent,
    extract_interrupt,
    final_reply,
)
from copilot.logs import log_event, read_logs, summarize_logs
from copilot.store import Store
from copilot.triage import triage_message

DEFAULT_LOG_PATH = os.getenv(
    "LOG_PATH",
    "/tmp/logs/copilot.jsonl" if os.getenv("VERCEL") else "logs/copilot.jsonl",
)
STATIC_DIR = Path(__file__).resolve().parent / "static"


class MessageRequest(BaseModel):
    message: str


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str = ""


class TriageRequest(BaseModel):
    message: str


def _ensure_model(app: FastAPI) -> Any:
    if app.state.model is None:
        with app.state.init_lock:
            if app.state.model is None:
                app.state.model = copilot_config.get_model()
    return app.state.model


def _ensure_agent(app: FastAPI) -> Any:
    if app.state.agent is None:
        with app.state.init_lock:
            if app.state.agent is None:
                model = app.state.model
                if model is None:
                    model = copilot_config.get_model()
                    app.state.model = model
                app.state.agent = build_agent(
                    model,
                    app.state.store,
                    checkpointer=app.state.checkpointer,
                    log_path=app.state.log_path,
                )
    return app.state.agent


def _thread_lock(app: FastAPI, thread_id: str) -> threading.Lock:
    with app.state.state_lock:
        lock = app.state.locks.get(thread_id)
        if lock is None:
            lock = threading.Lock()
            app.state.locks[thread_id] = lock
        return lock


def _is_known_chat(app: FastAPI, thread_id: str) -> bool:
    with app.state.state_lock:
        return thread_id in app.state.chats


def _invoke_config(thread_id: str, reason: str | None = None) -> dict[str, Any]:
    configurable: dict[str, Any] = {"thread_id": thread_id}
    if reason is not None:
        configurable["approval_reason"] = reason
    return {
        "configurable": configurable,
        "run_name": "quickbasket-chat",
        "tags": ["chat"],
        "metadata": {"thread_id": thread_id},
    }


def _new_tool_steps(
    app: FastAPI, thread_id: str, start_index: int
) -> tuple[list[dict[str, Any]], bool]:
    new_records = read_logs(app.state.log_path)[start_index:]
    steps: list[dict[str, Any]] = []
    blocked = False
    for record in new_records:
        if record.get("thread_id") != thread_id:
            continue
        if record.get("event") == "tool_call":
            steps.append(
                {
                    "tool": record.get("tool"),
                    "args": record.get("args"),
                    "ok": record.get("ok"),
                    "ms": record.get("ms"),
                }
            )
        elif record.get("event") in ("guardrail_blocked", "prompt_leak_blocked"):
            blocked = True
    return steps, blocked


def _shape_result(
    app: FastAPI, thread_id: str, result: Any, start_index: int
) -> dict[str, Any]:
    steps, blocked = _new_tool_steps(app, thread_id, start_index)
    interrupt = extract_interrupt(result)
    if interrupt is not None:
        details = approval_details(app.state.store, interrupt)
        app.state.pending[thread_id] = {
            "details": details,
            "count": len(interrupt.get("action_requests") or []),
        }
        return {
            "status": "approval_required",
            "approval": details,
            "tool_steps": steps,
        }
    return {
        "status": "reply",
        "reply": final_reply(result),
        "tool_steps": steps,
        "blocked": blocked,
    }


def _log_api_error(app: FastAPI, where: str, exc: Exception, thread_id: str | None = None) -> None:
    log_event(
        app.state.log_path,
        "error",
        level="ERROR",
        thread_id=thread_id,
        where=where,
        error=str(exc),
    )


def create_app(
    model: Any = None,
    store: Store | None = None,
    log_path: str = DEFAULT_LOG_PATH,
) -> FastAPI:
    """Create an isolated FastAPI app with its own store, checkpointer and agent."""
    app = FastAPI(title="QuickBasket Support Copilot")
    app.state.model = model
    app.state.store = store if store is not None else Store()
    app.state.log_path = log_path
    app.state.checkpointer = InMemorySaver()
    app.state.agent = None
    app.state.chats = set()
    app.state.pending = {}
    app.state.locks = {}
    app.state.state_lock = threading.Lock()
    app.state.init_lock = threading.Lock()

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/chats")
    def create_chat() -> dict[str, str]:
        thread_id = str(uuid.uuid4())
        with app.state.state_lock:
            app.state.chats.add(thread_id)
        return {"thread_id": thread_id}

    @app.post("/api/chats/{thread_id}/messages")
    def send_message(thread_id: str, payload: MessageRequest) -> dict[str, Any]:
        if not _is_known_chat(app, thread_id):
            raise HTTPException(status_code=404, detail="Unknown chat thread.")
        lock = _thread_lock(app, thread_id)
        with lock:
            agent = _ensure_agent(app)
            start_index = len(read_logs(app.state.log_path))
            try:
                result = agent.invoke(
                    {"messages": [HumanMessage(content=payload.message)]},
                    config=_invoke_config(thread_id),
                )
            except Exception as exc:  # noqa: BLE001
                _log_api_error(app, "api:message", exc, thread_id)
                raise HTTPException(
                    status_code=500, detail="Internal server error."
                ) from exc
            return _shape_result(app, thread_id, result, start_index)

    @app.post("/api/chats/{thread_id}/approval")
    def decide_approval(thread_id: str, payload: ApprovalRequest) -> dict[str, Any]:
        if not _is_known_chat(app, thread_id):
            raise HTTPException(status_code=404, detail="Unknown chat thread.")
        if payload.decision == "reject" and not payload.reason.strip():
            raise HTTPException(
                status_code=400, detail="A reason is required to reject a refund."
            )
        lock = _thread_lock(app, thread_id)
        with lock:
            pending = app.state.pending.pop(thread_id, None)
            if pending is None:
                raise HTTPException(
                    status_code=400, detail="No pending approval for this chat."
                )
            agent = _ensure_agent(app)
            count = max(1, int(pending.get("count") or 1))
            if payload.decision == "approve":
                decisions = [{"type": "approve"} for _ in range(count)]
            else:
                reason = payload.reason.strip()
                decisions = [
                    {"type": "reject", "message": reason} for _ in range(count)
                ]
            start_index = len(read_logs(app.state.log_path))
            try:
                result = agent.invoke(
                    Command(resume={"decisions": decisions}),
                    config=_invoke_config(
                        thread_id,
                        reason=payload.reason if payload.decision == "approve" else None,
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                app.state.pending[thread_id] = pending
                _log_api_error(app, "api:approval", exc, thread_id)
                raise HTTPException(
                    status_code=500, detail="Internal server error."
                ) from exc
            return _shape_result(app, thread_id, result, start_index)

    @app.get("/api/logs/summary")
    def logs_summary() -> dict[str, int]:
        return summarize_logs(app.state.log_path)

    @app.get("/api/logs")
    def logs_recent(last: int = 20) -> list[dict[str, Any]]:
        return read_logs(app.state.log_path, last=last)

    @app.post("/api/triage")
    def triage(payload: TriageRequest) -> dict[str, Any]:
        model_obj = _ensure_model(app)
        try:
            result = triage_message(payload.message, model_obj)
        except Exception as exc:  # noqa: BLE001
            _log_api_error(app, "api:triage", exc)
            raise HTTPException(
                status_code=500, detail="Triage failed."
            ) from exc
        return result.model_dump()

    @app.get("/api/tickets")
    def tickets() -> list[dict[str, Any]]:
        return app.state.store.list_tickets()

    @app.get("/api/refunds")
    def refunds() -> list[dict[str, Any]]:
        return app.state.store.list_refunds()

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
