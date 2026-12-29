"""Tickets, handover detection and the staff desk in SQLite (T1-T13, X2-X4)."""

from __future__ import annotations

import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from copilot.logs import log_event
from copilot.safety import mask_pii
from copilot.store import (
    TICKET_CATEGORIES,
    TICKET_PRIORITIES,
    normalize_order_id,
)
from copilot.triage import LEGAL_WORDS, PRIORITY_RANK, SAFETY_WORDS

REASONS: dict[str, str] = {
    "not_found": "normal",
    "asked_for_human": "normal",
    "refund_review": "high",
    "safety": "urgent",
    "legal": "high",
    "chat_flagged": "high",
    "tool_error": "normal",
}

STATUSES: tuple[str, ...] = (
    "open",
    "in_progress",
    "waiting_on_customer",
    "resolved",
    "closed",
)

# T3 status machine (client brief version).
MOVES: dict[str, set[str]] = {
    "open": {"in_progress", "waiting_on_customer", "resolved"},
    "in_progress": {"waiting_on_customer", "resolved"},
    "waiting_on_customer": {"in_progress", "resolved"},
    "resolved": {"closed", "in_progress"},
    "closed": set(),
}

HANDOVER_PHRASES: tuple[str, ...] = (
    "human",
    "real person",
    "talk to someone",
    "talk to a person",
    "customer care",
    "manager",
    "agent se baat",
    "insaan se baat",
    "kisi se baat",
    "banday se baat",
)


def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    words = phrase.split()
    return re.compile(
        r"(?<!\w)" + r"\s+".join(re.escape(word) for word in words) + r"(?!\w)",
        re.IGNORECASE,
    )


_SAFETY_PATTERNS = tuple(_phrase_pattern(word) for word in SAFETY_WORDS)
_LEGAL_PATTERNS = tuple(_phrase_pattern(word) for word in LEGAL_WORDS)
_HANDOVER_PATTERNS = tuple(_phrase_pattern(phrase) for phrase in HANDOVER_PHRASES)


def _matches_any(text: str, patterns: tuple[re.Pattern[str], ...]) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def detect_handover(text: str) -> str | None:
    """Return "safety", "legal", "asked_for_human" or None (T4, T5, R21, R22)."""
    if not isinstance(text, str) or not text.strip():
        return None
    if _matches_any(text, _SAFETY_PATTERNS):
        return "safety"
    if _matches_any(text, _LEGAL_PATTERNS):
        return "legal"
    if _matches_any(text, _HANDOVER_PATTERNS):
        return "asked_for_human"
    return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ticket_number(ticket_id: str) -> int:
    match = re.match(r"T-(\d+)$", str(ticket_id))
    return int(match.group(1)) if match else 0


class TicketDesk:
    """SQLite-backed ticket desk shared by the API, CLI and staff desk (T1)."""

    def __init__(
        self, db_path: str = ":memory:", log_path: str | None = "logs/copilot.jsonl"
    ) -> None:
        self.db_path = str(db_path)
        self.log_path = log_path
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tickets (
                    ticket_id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    order_id TEXT,
                    category TEXT NOT NULL DEFAULT 'other',
                    priority TEXT NOT NULL DEFAULT 'normal',
                    status TEXT NOT NULL DEFAULT 'open',
                    reason TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    chat_summary TEXT NOT NULL DEFAULT '',
                    language TEXT NOT NULL DEFAULT 'unknown',
                    needs_human INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    staff_reply TEXT NOT NULL DEFAULT '',
                    internal_note TEXT NOT NULL DEFAULT '',
                    refund_sku TEXT,
                    refund_amount INTEGER,
                    refund_reason TEXT
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tickets_customer ON tickets (customer_id)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets (status)"
            )
            self._conn.commit()

    def close(self) -> None:
        """Close the SQLite connection."""
        with self._lock:
            self._conn.close()

    def _log(self, event: str, level: str = "INFO", **fields: Any) -> None:
        if not self.log_path:
            return
        log_event(self.log_path, event, level=level, **fields)

    def _next_ticket_id(self) -> str:
        rows = self._conn.execute("SELECT ticket_id FROM tickets").fetchall()
        highest = max((_ticket_number(row["ticket_id"]) for row in rows), default=0)
        return f"T-{highest + 1:04d}"

    def _row_to_ticket(self, row: sqlite3.Row) -> dict[str, Any]:
        refund = None
        if row["refund_sku"] is not None or row["refund_amount"] is not None:
            refund = {
                "sku": row["refund_sku"] or "",
                "amount": int(row["refund_amount"] or 0),
                "refund_reason": row["refund_reason"] or "",
            }
        return {
            "ticket_id": row["ticket_id"],
            "customer_id": row["customer_id"],
            "order_id": row["order_id"],
            "category": row["category"],
            "priority": row["priority"],
            "status": row["status"],
            "reason": row["reason"],
            "summary": row["summary"],
            "chat_summary": row["chat_summary"],
            "language": row["language"],
            "needs_human": bool(row["needs_human"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "staff_reply": row["staff_reply"],
            "internal_note": row["internal_note"],
            "refund": refund,
            "sku": row["refund_sku"],
            "amount": row["refund_amount"],
            "refund_reason": row["refund_reason"],
        }

    def create(
        self,
        customer_id: str,
        reason: str,
        summary: str,
        category: str = "other",
        priority: str | None = None,
        order_id: str | None = None,
        chat_summary: str = "",
        refund: dict[str, Any] | None = None,
        language: str | None = None,
        needs_human: bool | None = None,
    ) -> dict[str, Any]:
        """Create one ticket or reuse the open ticket for the same thing (T2-T7)."""
        if reason not in REASONS:
            return {"ok": False, "error": "Unknown ticket reason."}
        if (
            not isinstance(summary, str)
            or not (1 <= len(summary) <= 200)
            or not summary.strip()
        ):
            return {"ok": False, "error": "Summary must be between 1 and 200 characters."}
        if category not in TICKET_CATEGORIES:
            return {"ok": False, "error": "Unknown ticket category."}
        if priority is not None and priority not in TICKET_PRIORITIES:
            return {"ok": False, "error": "Unknown ticket priority."}

        base_priority = REASONS[reason]
        if priority is not None and PRIORITY_RANK[priority] > PRIORITY_RANK[base_priority]:
            final_priority = priority
        else:
            final_priority = base_priority

        resolved_order: str | None = None
        if order_id is not None and str(order_id).strip() != "":
            resolved_order = normalize_order_id(str(order_id))
            if resolved_order is None:
                return {"ok": False, "error": "Order not found."}

        safe_chat_summary = str(chat_summary or "")
        safe_chat_summary = mask_pii(safe_chat_summary)[:500]

        if refund is not None and not isinstance(refund, dict):
            return {"ok": False, "error": "Refund details must be a dictionary."}
        refund_sku = str(refund.get("sku", "")).strip() if refund else None
        refund_reason = str(refund.get("refund_reason", "")).strip() if refund else None
        refund_amount: int | None = None
        if refund:
            try:
                refund_amount = int(refund.get("amount", 0))
            except (TypeError, ValueError):
                return {"ok": False, "error": "Refund amount must be a whole number."}

        resolved_language = str(language) if language else "unknown"
        if needs_human is None:
            resolved_needs_human = reason in ("safety", "legal", "refund_review")
        else:
            resolved_needs_human = bool(needs_human)

        with self._lock:
            # T7: one open ticket per customer and order (or per reason without an order).
            if resolved_order is not None:
                existing = self._conn.execute(
                    """
                    SELECT * FROM tickets
                    WHERE customer_id = ? AND order_id = ?
                      AND status NOT IN ('resolved', 'closed')
                    ORDER BY ticket_id LIMIT 1
                    """,
                    (customer_id, resolved_order),
                ).fetchone()
            else:
                existing = self._conn.execute(
                    """
                    SELECT * FROM tickets
                    WHERE customer_id = ? AND order_id IS NULL AND reason = ?
                      AND status NOT IN ('resolved', 'closed')
                    ORDER BY ticket_id LIMIT 1
                    """,
                    (customer_id, reason),
                ).fetchone()

            if existing is not None:
                ticket_id = existing["ticket_id"]
                note = f"Customer asked again ({reason}): {summary}"
                self.add_note(ticket_id, note)
                return {
                    "ok": True,
                    "ticket_id": ticket_id,
                    "status": existing["status"],
                    "existing": True,
                }

            ticket_id = self._next_ticket_id()
            timestamp = _now()
            self._conn.execute(
                """
                INSERT INTO tickets (
                    ticket_id, customer_id, order_id, category, priority, status,
                    reason, summary, chat_summary, language, needs_human,
                    created_at, updated_at, staff_reply, internal_note,
                    refund_sku, refund_amount, refund_reason
                ) VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, ?)
                """,
                (
                    ticket_id,
                    customer_id,
                    resolved_order,
                    category,
                    final_priority,
                    reason,
                    summary,
                    safe_chat_summary,
                    resolved_language,
                    1 if resolved_needs_human else 0,
                    timestamp,
                    timestamp,
                    refund_sku,
                    refund_amount,
                    refund_reason,
                ),
            )
            self._conn.commit()

        self._log(
            "ticket_created",
            ticket_id=ticket_id,
            reason=reason,
            priority=final_priority,
            customer_id=customer_id,
        )
        self._log(
            "escalated",
            reason=reason,
            ticket_id=ticket_id,
            customer_id=customer_id,
        )
        if reason == "refund_review":
            self._log(
                "refund_ticket",
                ticket_id=ticket_id,
                amount=refund_amount if refund_amount is not None else 0,
                customer_id=customer_id,
            )
        return {
            "ok": True,
            "ticket_id": ticket_id,
            "status": "open",
            "existing": False,
        }

    def get(self, ticket_id: str) -> dict[str, Any] | None:
        """Return every T2 field of one ticket, or None (T2)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)
            ).fetchone()
        return self._row_to_ticket(row) if row is not None else None

    def for_customer(self, customer_id: str) -> list[dict[str, Any]]:
        """Return only the safe customer-facing ticket fields (T10)."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT ticket_id, status, summary, order_id, staff_reply
                FROM tickets WHERE customer_id = ?
                ORDER BY ticket_id
                """,
                (customer_id,),
            ).fetchall()
        return [
            {
                "ticket_id": row["ticket_id"],
                "status": row["status"],
                "summary": row["summary"],
                "order_id": row["order_id"],
                "staff_reply": row["staff_reply"],
            }
            for row in rows
        ]

    def all_tickets(self) -> list[dict[str, Any]]:
        """Return every ticket, oldest first (admin view, D4)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tickets ORDER BY ticket_id"
            ).fetchall()
        return [self._row_to_ticket(row) for row in rows]

    def open_tickets(self) -> list[dict[str, Any]]:
        """Return open tickets, urgent first, then oldest first (T11)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tickets WHERE status NOT IN ('resolved', 'closed')"
            ).fetchall()
        tickets = [self._row_to_ticket(row) for row in rows]
        tickets.sort(
            key=lambda ticket: (
                -PRIORITY_RANK.get(ticket["priority"], 0),
                _ticket_number(ticket["ticket_id"]),
            )
        )
        return tickets

    def set_status(self, ticket_id: str, status: str) -> dict[str, Any]:
        """Change a ticket's status only when T3 allows it (T3, T11)."""
        if status not in STATUSES:
            return {"ok": False, "error": "Unknown ticket status."}
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)
            ).fetchone()
            if row is None:
                return {"ok": False, "error": "Ticket not found."}
            current = row["status"]
            if status not in MOVES.get(current, set()):
                return {
                    "ok": False,
                    "error": f"Cannot change status from {current} to {status}.",
                }
            self._conn.execute(
                "UPDATE tickets SET status = ?, updated_at = ? WHERE ticket_id = ?",
                (status, _now(), ticket_id),
            )
            self._conn.commit()
            customer_id = row["customer_id"]
        self._log(
            "ticket_updated",
            ticket_id=ticket_id,
            status=status,
            customer_id=customer_id,
        )
        return {"ok": True}

    def reply(self, ticket_id: str, text: str) -> dict[str, Any]:
        """Save a staff reply and move the ticket to waiting_on_customer (T11)."""
        if not isinstance(text, str) or not text.strip():
            return {"ok": False, "error": "Reply text is empty."}
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)
            ).fetchone()
            if row is None:
                return {"ok": False, "error": "Ticket not found."}
            current = row["status"]
            if current != "waiting_on_customer" and "waiting_on_customer" not in MOVES.get(
                current, set()
            ):
                return {
                    "ok": False,
                    "error": f"Cannot reply to a ticket that is {current}.",
                }
            self._conn.execute(
                """
                UPDATE tickets
                SET staff_reply = ?, status = 'waiting_on_customer', updated_at = ?
                WHERE ticket_id = ?
                """,
                (text, _now(), ticket_id),
            )
            self._conn.commit()
            customer_id = row["customer_id"]
        self._log(
            "ticket_updated",
            ticket_id=ticket_id,
            status="waiting_on_customer",
            customer_id=customer_id,
        )
        return {"ok": True}

    def add_note(self, ticket_id: str, text: str) -> dict[str, Any]:
        """Append text to a ticket's internal note (T7)."""
        if not isinstance(text, str) or not text.strip():
            return {"ok": False, "error": "Note text is empty."}
        safe_text = mask_pii(text)
        with self._lock:
            row = self._conn.execute(
                "SELECT internal_note, status, customer_id FROM tickets WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
            if row is None:
                return {"ok": False, "error": "Ticket not found."}
            existing = row["internal_note"] or ""
            note = f"{existing}\n{safe_text}" if existing else safe_text
            self._conn.execute(
                "UPDATE tickets SET internal_note = ?, updated_at = ? WHERE ticket_id = ?",
                (note, _now(), ticket_id),
            )
            self._conn.commit()
            status = row["status"]
            customer_id = row["customer_id"]
        self._log(
            "ticket_updated",
            ticket_id=ticket_id,
            status=status,
            customer_id=customer_id,
        )
        return {"ok": True}


def approve_refund_ticket(desk: TicketDesk, store: Any, ticket_id: str) -> dict[str, Any]:
    """Approve a refund ticket, re-checking every refund rule before paying (T11)."""
    ticket = desk.get(ticket_id)
    if ticket is None:
        return {"ok": False, "error": "Ticket not found."}
    refund = ticket.get("refund") or {}
    if not refund.get("sku") or not ticket.get("order_id"):
        return {"ok": False, "error": "This is not a refund ticket."}
    if ticket["status"] in ("resolved", "closed"):
        return {"ok": False, "error": "This ticket is already resolved or closed."}
    try:
        result = store.issue_refund(
            ticket["order_id"], refund["sku"], refund.get("refund_reason", "")
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"Refund check failed: {exc}"}
    if not result.get("ok"):
        return {"ok": False, "error": result.get("error", "Refund is not allowed.")}
    refund_id = result["refund_id"]
    amount = result["amount"]
    updated = desk.set_status(ticket_id, "resolved")
    if not updated.get("ok"):
        return {"ok": False, "error": updated.get("error", "Could not resolve ticket.")}
    with desk._lock:  # noqa: SLF001 - same module
        desk._conn.execute(
            "UPDATE tickets SET staff_reply = ?, updated_at = ? WHERE ticket_id = ?",
            (f"Refund {refund_id} approved for Rs {amount}.", _now(), ticket_id),
        )
        desk._conn.commit()
    desk._log(
        "refund_paid",
        refund_id=refund_id,
        amount=amount,
        customer_id=ticket["customer_id"],
    )
    return {"ok": True, "refund_id": refund_id, "amount": amount}


def reject_refund_ticket(
    desk: TicketDesk, ticket_id: str, reason: str
) -> dict[str, Any]:
    """Reject a refund ticket with a reason in the staff reply (T11)."""
    if not isinstance(reason, str) or not reason.strip():
        return {"ok": False, "error": "A reason is required to reject a refund."}
    ticket = desk.get(ticket_id)
    if ticket is None:
        return {"ok": False, "error": "Ticket not found."}
    if ticket["status"] in ("resolved", "closed"):
        return {"ok": False, "error": "This ticket is already resolved or closed."}
    result = desk.set_status(ticket_id, "resolved")
    if not result.get("ok"):
        return result
    with desk._lock:  # noqa: SLF001 - same module
        desk._conn.execute(
            "UPDATE tickets SET staff_reply = ?, updated_at = ? WHERE ticket_id = ?",
            (reason.strip(), _now(), ticket_id),
        )
        desk._conn.commit()
    return {"ok": True}
