"""FastAPI backend: Phase 1 staff console + Phase 2 customer assistant (A8-A12)."""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import BaseModel

from copilot import config as copilot_config
from copilot.accounts import check_staff_login, load_demo_accounts
from copilot.agent import (
    approval_details,
    build_agent,
    extract_interrupt,
    final_reply,
)
from copilot.customer_agent import (
    build_customer_agent,
    chat_once,
    check_login,
    load_customers,
    triage_ticket_fields,
)
from copilot.logs import log_event, read_logs, summarize_logs
from copilot.safety import mask_pii
from copilot.store import Store, normalize_order_id
from copilot.tickets import (
    TicketDesk,
    approve_refund_ticket,
    detect_handover,
    reject_refund_ticket,
)
from copilot.triage import triage_message

DEFAULT_LOG_PATH = os.getenv(
    "LOG_PATH",
    "/tmp/logs/copilot.jsonl" if os.getenv("VERCEL") else "logs/copilot.jsonl",
)
STATIC_DIR = Path(__file__).resolve().parent / "static"
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
LOGIN_WINDOW_SECONDS = 600
MESSAGE_WINDOW_SECONDS = 600
LOCK_SECONDS = 600
WRONG_LOGIN_DETAIL = "Wrong customer ID or digits."
WRONG_STAFF_DETAIL = "Wrong username or password."
LOCKED_DETAIL = "Too many wrong attempts. Please try again in 10 minutes."
RATE_LIMIT_DETAIL = (
    "You have sent too many messages. Please wait a few minutes and try again."
)
ORDER_IN_TEXT_RE = re.compile(r"(?<![A-Za-z0-9])#?\s*[qQ][bB][\s-]*(\d{4})(?!\d)")


class MessageRequest(BaseModel):
    message: str


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str = ""


class TriageRequest(BaseModel):
    message: str


class LoginRequest(BaseModel):
    customer_id: str
    last4: str


class StaffLoginRequest(BaseModel):
    username: str
    password: str


class ChatRequest(BaseModel):
    chat_id: str
    message: str


class StaffReplyRequest(BaseModel):
    text: str


class StaffStatusRequest(BaseModel):
    status: str


class StaffRejectRequest(BaseModel):
    reason: str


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


def _ensure_desk(app: FastAPI) -> TicketDesk:
    if app.state.desk is None:
        with app.state.desk_lock:
            if app.state.desk is None:
                app.state.desk = TicketDesk(
                    copilot_config.db_path(), log_path=app.state.log_path
                )
    return app.state.desk


def _ensure_search(app: FastAPI) -> Any:
    if app.state.search is None:
        with app.state.search_lock:
            if app.state.search is None:
                from copilot.knowledge import HelpSearch

                app.state.search = HelpSearch(
                    copilot_config.get_vector_client(),
                    copilot_config.get_embeddings(),
                    index_name=copilot_config.pinecone_index(),
                    namespace=copilot_config.pinecone_namespace(),
                    min_score=copilot_config.min_score(),
                )
    return app.state.search


def _ensure_customer_agent(app: FastAPI) -> Any:
    if app.state.customer_agent is not None:
        return app.state.customer_agent
    model = app.state.model
    if model is None:
        model = _ensure_model(app)
    with app.state.init_lock:
        if app.state.customer_agent is None:
            desk = _ensure_desk(app)
            search = app.state.search
            if search is None:
                try:
                    search = _ensure_search(app)
                except Exception:  # noqa: BLE001 - K8/A11: help center may be down
                    search = None
            app.state.customer_agent = build_customer_agent(
                model,
                app.state.store,
                desk,
                search,
                app.state.customers,
                checkpointer=app.state.customer_checkpointer,
                log_path=app.state.log_path,
            )
    return app.state.customer_agent


def _clock(app: FastAPI) -> float:
    clock = getattr(app.state, "clock", None)
    if callable(clock):
        return float(clock())
    return time.time()


def _customers_map(customers: Any) -> dict[str, dict[str, Any]]:
    if isinstance(customers, dict):
        return customers
    if isinstance(customers, list):
        return {
            str(item.get("customer_id")): item
            for item in customers
            if isinstance(item, dict) and item.get("customer_id")
        }
    return {}


def _customer_record(app: FastAPI, customer_id: str) -> dict[str, Any]:
    return _customers_map(app.state.customers).get(customer_id) or {}


def _order_for_customer_in_text(
    app: FastAPI, customer_id: str, text: str
) -> str | None:
    match = ORDER_IN_TEXT_RE.search(text or "")
    if not match:
        return None
    normalized = normalize_order_id(f"QB-{match.group(1)}")
    if normalized is None:
        return None
    customer = _customer_record(app, customer_id)
    owned = {
        normalize_order_id(str(value)) or str(value).upper()
        for value in (customer.get("order_ids") or [])
    }
    return normalized if normalized in owned else None


def _auth_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def _require_session(app: FastAPI, authorization: str | None) -> tuple[str, dict[str, Any]]:
    token = _auth_token(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated.")
    with app.state.session_lock:
        session = app.state.sessions.get(token)
    if session is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token.")
    return token, session


def _require_customer(app: FastAPI, authorization: str | None) -> tuple[str, dict[str, Any]]:
    token, session = _require_session(app, authorization)
    if session.get("role") != "customer":
        raise HTTPException(status_code=403, detail="Forbidden.")
    return token, session


def _require_staff(app: FastAPI, authorization: str | None) -> tuple[str, dict[str, Any]]:
    token, session = _require_session(app, authorization)
    if session.get("role") not in ("staff", "admin"):
        raise HTTPException(status_code=403, detail="Forbidden.")
    return token, session


def _require_admin(app: FastAPI, authorization: str | None) -> tuple[str, dict[str, Any]]:
    token, session = _require_session(app, authorization)
    if session.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Forbidden.")
    return token, session


def _is_login_locked(app: FastAPI, key: str, now: float) -> bool:
    with app.state.limits_lock:
        until = app.state.login_locks.get(key)
        if until is None:
            return False
        if now >= until:
            app.state.login_locks.pop(key, None)
            app.state.login_failures.pop(key, None)
            return False
        return True


def _record_failed_login(app: FastAPI, key: str, now: float) -> None:
    with app.state.limits_lock:
        failures = [
            stamp
            for stamp in app.state.login_failures.get(key, [])
            if now - stamp < LOGIN_WINDOW_SECONDS
        ]
        failures.append(now)
        app.state.login_failures[key] = failures
        if len(failures) >= 5:
            app.state.login_locks[key] = now + LOCK_SECONDS
            app.state.login_failures[key] = []


def _clear_login_failures(app: FastAPI, key: str) -> None:
    with app.state.limits_lock:
        app.state.login_failures.pop(key, None)
        app.state.login_locks.pop(key, None)


def _check_message_limit(app: FastAPI, customer_id: str) -> bool:
    limit = app.state.max_messages
    if limit is None:
        limit = copilot_config.max_messages_per_10_min()
    now = _clock(app)
    with app.state.limits_lock:
        stamps = [
            stamp
            for stamp in app.state.message_windows.get(customer_id, [])
            if now - stamp < MESSAGE_WINDOW_SECONDS
        ]
        if len(stamps) >= int(limit):
            app.state.message_windows[customer_id] = stamps
            allowed = False
        else:
            stamps.append(now)
            app.state.message_windows[customer_id] = stamps
            allowed = True
    if not allowed:
        log_event(
            app.state.log_path,
            "rate_limited",
            level="WARNING",
            customer_id=customer_id,
        )
    return allowed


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


def _log_api_error(
    app: FastAPI,
    where: str,
    exc: Exception,
    thread_id: str | None = None,
    customer_id: str | None = None,
) -> None:
    fields: dict[str, Any] = {}
    if customer_id:
        fields["customer_id"] = customer_id
    log_event(
        app.state.log_path,
        "error",
        level="ERROR",
        thread_id=thread_id,
        where=where,
        error=str(exc),
        **fields,
    )


def _handover_ticket(
    app: FastAPI,
    customer_id: str,
    message: str,
    reason: str,
) -> dict[str, str] | None:
    desk = _ensure_desk(app)
    model = app.state.model
    if model is None:
        try:
            model = copilot_config.get_model()
            app.state.model = model
        except Exception:  # noqa: BLE001 - triage fallback keeps defaults
            model = None
    triage = triage_ticket_fields(model, message, customer_id, app.state.customers)
    order_id = triage.get("order_id") or _order_for_customer_in_text(
        app, customer_id, message
    )
    summary = str(triage.get("summary") or "").strip()
    if not summary:
        summary = mask_pii(message).strip()[:200]
    if not summary:
        summary = "Customer asked for help"
    summary = summary[:200]
    result = desk.create(
        customer_id,
        reason,
        summary,
        category=triage.get("category") or "other",
        priority=triage.get("priority"),
        order_id=order_id,
        chat_summary=mask_pii(message)[:500],
        language=triage.get("language"),
        needs_human=triage.get("needs_human"),
    )
    if not result.get("ok"):
        return None
    return {
        "ticket_id": str(result["ticket_id"]),
        "status": str(result.get("status", "open")),
    }


def create_app(
    model: Any = None,
    store: Store | None = None,
    desk: TicketDesk | None = None,
    search: Any = None,
    customers: Any = None,
    log_path: str = DEFAULT_LOG_PATH,
    frontend_origin: str | None = None,
    max_messages: int | None = None,
) -> FastAPI:
    """Create an isolated FastAPI app with its own state (A8)."""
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

    # Phase 2 state
    app.state.desk = desk
    app.state.search = search
    app.state.customers = (
        customers if customers is not None else load_customers()
    )
    app.state.staff_accounts = load_demo_accounts()
    app.state.customer_checkpointer = InMemorySaver()
    app.state.customer_agent = None
    app.state.desk_lock = threading.Lock()
    app.state.search_lock = threading.Lock()
    app.state.sessions = {}
    app.state.session_lock = threading.RLock()
    app.state.login_failures = {}
    app.state.login_locks = {}
    app.state.message_windows = {}
    app.state.limits_lock = threading.RLock()
    app.state.clock = None
    app.state.max_messages = max_messages
    app.state.frontend_origin = (
        frontend_origin
        if frontend_origin is not None
        else copilot_config.frontend_origin()
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[app.state.frontend_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    if WEB_DIR.exists():
        app.mount("/web", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    # ------------------------------------------------------------------ Phase 1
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

    # Phase 1 staff ticket list moved here so GET /api/tickets is the Phase 2
    # customer endpoint (documented in README and specs/phase-2/plan.md).
    @app.get("/api/staff/store-tickets")
    def store_tickets() -> list[dict[str, Any]]:
        return app.state.store.list_tickets()

    @app.get("/api/refunds")
    def refunds() -> list[dict[str, Any]]:
        return app.state.store.list_refunds()

    # ------------------------------------------------------------------ Phase 2
    @app.post("/api/login")
    def login(payload: LoginRequest) -> dict[str, Any]:
        customer_id = str(payload.customer_id or "").strip()
        now = _clock(app)
        if _is_login_locked(app, customer_id, now):
            log_event(
                app.state.log_path,
                "login",
                level="WARNING",
                customer_id=customer_id,
                ok=False,
            )
            raise HTTPException(status_code=429, detail=LOCKED_DETAIL)
        if not check_login(app.state.customers, customer_id, payload.last4):
            _record_failed_login(app, customer_id, now)
            log_event(
                app.state.log_path,
                "login",
                level="WARNING",
                customer_id=customer_id,
                ok=False,
            )
            raise HTTPException(status_code=401, detail=WRONG_LOGIN_DETAIL)
        _clear_login_failures(app, customer_id)
        token = secrets.token_urlsafe(32)
        name = str(_customer_record(app, customer_id).get("name", customer_id))
        with app.state.session_lock:
            app.state.sessions[token] = {
                "role": "customer",
                "customer_id": customer_id,
                "name": name,
                "created_at": now,
            }
        log_event(
            app.state.log_path,
            "login",
            level="INFO",
            customer_id=customer_id,
            ok=True,
        )
        return {"token": token, "customer_id": customer_id, "name": name}

    @app.post("/api/logout")
    def logout(authorization: str | None = Header(default=None)) -> dict[str, bool]:
        token, _session = _require_session(app, authorization)
        with app.state.session_lock:
            app.state.sessions.pop(token, None)
        return {"ok": True}

    @app.post("/api/chat")
    def chat(
        payload: ChatRequest, authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        _token, session = _require_customer(app, authorization)
        customer_id = str(session["customer_id"])
        if not _check_message_limit(app, customer_id):
            raise HTTPException(status_code=429, detail=RATE_LIMIT_DETAIL)
        message = payload.message if isinstance(payload.message, str) else str(payload.message)
        chat_id = str(payload.chat_id or "chat")
        desk = _ensure_desk(app)

        handover_ticket: dict[str, str] | None = None
        handover_reason = detect_handover(message)
        if handover_reason:
            handover_ticket = _handover_ticket(app, customer_id, message, handover_reason)

        sources: list[str] = []
        agent_ticket: dict[str, str] | None = None
        try:
            agent = _ensure_customer_agent(app)
            thread_id = f"{customer_id}:{chat_id}"
            lock = _thread_lock(app, thread_id)
            with lock:
                result = chat_once(agent, customer_id, chat_id, message)
            reply = str(result.get("reply", ""))
            sources = list(result.get("sources") or [])
            agent_ticket = result.get("ticket")
        except Exception as exc:  # noqa: BLE001 - A11: never crash
            _log_api_error(app, "api:customer_chat", exc, customer_id=customer_id)
            failed = desk.create(
                customer_id,
                "tool_error",
                "We could not complete the request.",
                category="other",
                order_id=None,
                chat_summary=mask_pii(message)[:500],
            )
            agent_ticket = (
                {
                    "ticket_id": str(failed["ticket_id"]),
                    "status": str(failed.get("status", "open")),
                }
                if failed.get("ok")
                else None
            )
            reply = (
                "Sorry, something went wrong on our side. I can create a ticket "
                "for our team so they can help you."
            )
            sources = []

        ticket = handover_ticket or agent_ticket
        if ticket:
            suffix = (
                f"Ticket {ticket['ticket_id']} is {ticket['status']}. "
                "Our team replies within 24 hours."
            )
            if suffix not in reply:
                reply = f"{reply.rstrip()}\n\n{suffix}" if reply.strip() else suffix
        return {
            "chat_id": chat_id,
            "reply": reply,
            "sources": sources,
            "ticket": ticket,
        }

    @app.get("/api/tickets")
    def my_tickets(
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _token, session = _require_customer(app, authorization)
        desk = _ensure_desk(app)
        return {"tickets": desk.for_customer(str(session["customer_id"]))}

    @app.get("/api/me")
    def me(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _token, session = _require_session(app, authorization)
        return {
            "role": session.get("role"),
            "id": session.get("customer_id") or session.get("username"),
            "name": session.get("name"),
        }

    # Staff and admin demo endpoints (D2-D4)
    @app.post("/api/staff/login")
    def staff_login(payload: StaffLoginRequest) -> dict[str, Any]:
        username = str(payload.username or "").strip()
        key = f"staff:{username}"
        now = _clock(app)
        if _is_login_locked(app, key, now):
            log_event(
                app.state.log_path,
                "login",
                level="WARNING",
                customer_id=username,
                ok=False,
            )
            raise HTTPException(status_code=429, detail=LOCKED_DETAIL)
        account = check_staff_login(
            app.state.staff_accounts, username, payload.password
        )
        if account is None:
            _record_failed_login(app, key, now)
            log_event(
                app.state.log_path,
                "login",
                level="WARNING",
                customer_id=username,
                ok=False,
            )
            raise HTTPException(status_code=401, detail=WRONG_STAFF_DETAIL)
        _clear_login_failures(app, key)
        token = secrets.token_urlsafe(32)
        with app.state.session_lock:
            app.state.sessions[token] = {
                "role": account["role"],
                "username": account["username"],
                "name": account["name"],
                "created_at": now,
            }
        log_event(
            app.state.log_path,
            "login",
            level="INFO",
            customer_id=username,
            ok=True,
        )
        return {
            "token": token,
            "username": account["username"],
            "name": account["name"],
            "role": account["role"],
        }

    @app.get("/api/staff/tickets")
    def staff_open_tickets(
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_staff(app, authorization)
        return {"tickets": _ensure_desk(app).open_tickets()}

    @app.get("/api/staff/tickets/{ticket_id}")
    def staff_get_ticket(
        ticket_id: str, authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        _require_staff(app, authorization)
        ticket = _ensure_desk(app).get(ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found.")
        return ticket

    @app.post("/api/staff/tickets/{ticket_id}/reply")
    def staff_reply(
        ticket_id: str,
        payload: StaffReplyRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_staff(app, authorization)
        return _ensure_desk(app).reply(ticket_id, payload.text)

    @app.post("/api/staff/tickets/{ticket_id}/status")
    def staff_status(
        ticket_id: str,
        payload: StaffStatusRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_staff(app, authorization)
        return _ensure_desk(app).set_status(ticket_id, payload.status)

    @app.post("/api/staff/tickets/{ticket_id}/approve")
    def staff_approve(
        ticket_id: str, authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        _require_staff(app, authorization)
        return approve_refund_ticket(_ensure_desk(app), app.state.store, ticket_id)

    @app.post("/api/staff/tickets/{ticket_id}/reject")
    def staff_reject(
        ticket_id: str,
        payload: StaffRejectRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_staff(app, authorization)
        return reject_refund_ticket(_ensure_desk(app), ticket_id, payload.reason)

    @app.get("/api/admin/overview")
    def admin_overview(
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_admin(app, authorization)
        desk = _ensure_desk(app)
        tickets = desk.all_tickets()
        open_tickets = [ticket for ticket in tickets if ticket["status"] not in ("resolved", "closed")]
        accounts = app.state.staff_accounts
        public_accounts = {
            group: [
                {
                    "username": entry.get("username"),
                    "name": entry.get("name"),
                    "role": entry.get("role"),
                }
                for entry in entries
            ]
            for group, entries in accounts.items()
        }
        counts = {
            "open": len(open_tickets),
            "open_tickets": len(open_tickets),
            "urgent": sum(1 for ticket in open_tickets if ticket["priority"] == "urgent"),
            "refund_tickets": sum(
                1 for ticket in tickets if ticket["reason"] == "refund_review"
            ),
            "total": len(tickets),
            "customers": len(_customers_map(app.state.customers)),
        }
        return {"counts": counts, "tickets": tickets, "accounts": public_accounts}

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
