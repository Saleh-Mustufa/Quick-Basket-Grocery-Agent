"""Store data tools, refund rules and tickets (Feature 1: R1-R18)."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import date
from pathlib import Path
from typing import Any

from copilot.safety import mask_pii

TICKET_CATEGORIES = (
    "order_status",
    "refund",
    "delivery_problem",
    "product_question",
    "complaint",
    "other",
)
TICKET_PRIORITIES = ("low", "normal", "high", "urgent")

ALL_CATEGORIES = {"fresh", "grocery", "household", "electronics"}
REASON_CATEGORIES: dict[str, set[str]] = {
    "damaged": set(ALL_CATEGORIES),
    "wrong_item": set(ALL_CATEGORIES),
    "missing": set(ALL_CATEGORIES),
    "expired": {"fresh", "grocery"},
    "not_working": {"electronics"},
    "changed_mind": {"grocery", "household"},
}
REFUND_REASONS = set(REASON_CATEGORIES)

ORDER_ID_RE = re.compile(r"^#?\s*[qQ][bB][\s-]*(\d{4})\s*$")


def normalize_order_id(text: str) -> str | None:
    """Turn an order ID typed in any accepted form into `QB-1001`, or return None."""
    if not isinstance(text, str):
        return None
    match = ORDER_ID_RE.fullmatch(text.strip())
    if not match:
        return None
    return f"QB-{match.group(1)}"


def _mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    if len(digits) < 6:
        return "*****"
    stars = "*" * (len(digits) - 6)
    return f"{digits[:4]}-{stars}{digits[-2:]}"


def _normalize_reason(reason: str) -> str:
    if not isinstance(reason, str):
        return ""
    return re.sub(r"[\s_-]+", "_", reason.strip().lower())


class Store:
    """In-memory store with its own orders, products, refunds and tickets (R18)."""

    def __init__(
        self,
        data_dir: str = "data",
        today: str | None = None,
        db_path: str | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        orders_path = self.data_dir / "orders.json"
        products_path = self.data_dir / "products.json"
        self._orders: list[dict[str, Any]] = json.loads(orders_path.read_text(encoding="utf-8"))
        self._products: list[dict[str, Any]] = json.loads(
            products_path.read_text(encoding="utf-8")
        )
        if today is None:
            from copilot.config import store_today

            today = store_today()
        self.today: str = str(today)
        self._products_by_sku = {str(p["sku"]).upper(): p for p in self._products}
        self._orders_by_id = {str(o["order_id"]): o for o in self._orders}
        self._tickets: list[dict[str, Any]] = []
        self._refunds: list[dict[str, Any]] = []
        self._refunded_lines: set[tuple[str, str]] = set()
        self._next_ticket_number = 1
        self._next_refund_number = 1
        self.db_path = str(db_path) if db_path else None
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        if self.db_path:
            if self.db_path != ":memory:":
                Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._init_db()
            self._load_persistence()

    def _init_db(self) -> None:
        assert self._conn is not None
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS store_refunds (
                    refund_id TEXT PRIMARY KEY,
                    order_id TEXT NOT NULL,
                    sku TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    amount INTEGER NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS store_tickets (
                    ticket_id TEXT PRIMARY KEY,
                    summary TEXT NOT NULL,
                    category TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    order_id TEXT
                )
                """
            )
            self._conn.commit()

    def _load_persistence(self) -> None:
        assert self._conn is not None
        with self._lock:
            refund_rows = self._conn.execute(
                "SELECT refund_id, order_id, sku, reason, amount FROM store_refunds ORDER BY refund_id"
            ).fetchall()
            for row in refund_rows:
                refund = {
                    "refund_id": row["refund_id"],
                    "order_id": row["order_id"],
                    "sku": row["sku"],
                    "reason": row["reason"],
                    "amount": int(row["amount"]),
                }
                self._refunds.append(refund)
                self._refunded_lines.add(
                    (row["order_id"], str(row["sku"]).upper())
                )
                match = re.match(r"RF-(\d+)$", str(row["refund_id"]))
                if match:
                    self._next_refund_number = max(
                        self._next_refund_number, int(match.group(1)) + 1
                    )
            ticket_rows = self._conn.execute(
                "SELECT ticket_id, summary, category, priority, order_id FROM store_tickets ORDER BY ticket_id"
            ).fetchall()
            for row in ticket_rows:
                self._tickets.append(
                    {
                        "ticket_id": row["ticket_id"],
                        "summary": row["summary"],
                        "category": row["category"],
                        "priority": row["priority"],
                        "order_id": row["order_id"],
                    }
                )
                match = re.match(r"T-(\d+)$", str(row["ticket_id"]))
                if match:
                    self._next_ticket_number = max(
                        self._next_ticket_number, int(match.group(1)) + 1
                    )

    def close(self) -> None:
        """Close the persistence connection when one is open."""
        if self._conn is not None:
            with self._lock:
                self._conn.close()
                self._conn = None

    def _today_date(self) -> date:
        return date.fromisoformat(self.today)

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        """Look up an order in any accepted ID form (R1-R4)."""
        normalized = normalize_order_id(order_id)
        if normalized is None:
            return None
        order = self._orders_by_id.get(normalized)
        if order is None:
            return None
        items: list[dict[str, Any]] = []
        for item in order.get("items", []):
            sku = item["sku"]
            product = self._products_by_sku.get(str(sku).upper(), {})
            qty = item["qty"]
            price = item["price"]
            items.append(
                {
                    "sku": sku,
                    "name": product.get("name", sku),
                    "category": product.get("category", "other"),
                    "qty": qty,
                    "price": price,
                    "line_total": qty * price,
                }
            )
        return {
            "order_id": order["order_id"],
            "customer_name": order["customer_name"],
            "phone": _mask_phone(order.get("phone", "")),
            "area": order["area"],
            "note": mask_pii(order.get("note", "") or ""),
            "status": order["status"],
            "placed_on": order.get("placed_on"),
            "delivered_on": order.get("delivered_on"),
            "items": items,
            "delivery_fee": order.get("delivery_fee", 0),
            "total": order.get("total", 0),
        }

    def find_products(self, query: str) -> list[dict[str, Any]]:
        """Search products by part of the name or SKU (R6)."""
        if not isinstance(query, str) or not query.strip():
            return []
        needle = query.strip().lower()

        def build_results(match) -> list[dict[str, Any]]:
            results: list[dict[str, Any]] = []
            for product in self._products:
                if match(product):
                    results.append(
                        {
                            "sku": product["sku"],
                            "name": product["name"],
                            "category": product["category"],
                            "price": product["price"],
                            "in_stock": product["in_stock"],
                        }
                    )
                    if len(results) == 5:
                        break
            return results

        substring_results = build_results(
            lambda p: needle in str(p["name"]).lower()
            or needle in str(p["sku"]).lower()
        )
        if substring_results:
            return substring_results
        query_chars = re.sub(r"[^a-z0-9]", "", needle)
        if len(query_chars) < 2:
            return []

        def is_subsequence_in_word(text: str) -> bool:
            for word in re.findall(r"[a-z0-9]+", text.lower()):
                position = 0
                for char in word:
                    if position < len(query_chars) and char == query_chars[position]:
                        position += 1
                if position == len(query_chars):
                    return True
            return False

        return build_results(
            lambda p: is_subsequence_in_word(str(p["name"]))
            or is_subsequence_in_word(str(p["sku"]))
        )

    def _find_order_item(
        self, order: dict[str, Any], sku: str
    ) -> dict[str, Any] | None:
        sku_norm = str(sku or "").strip().upper()
        for item in order.get("items", []):
            if str(item["sku"]).strip().upper() == sku_norm:
                return item
        return None

    def check_refund(self, order_id: str, sku: str, reason: str) -> dict[str, Any]:
        """Check whether an item line can be refunded and for how much (R7-R13)."""

        def ineligible(message: str) -> dict[str, Any]:
            return {"eligible": False, "amount": 0, "message": message}

        normalized = normalize_order_id(order_id)
        order = self._orders_by_id.get(normalized) if normalized else None
        if order is None:
            return ineligible("Order not found.")
        if order.get("status") != "delivered":
            return ineligible("Only delivered orders can be refunded.")
        item = self._find_order_item(order, sku)
        if item is None:
            return ineligible("Item not found in this order.")
        normalized_reason = _normalize_reason(reason)
        if normalized_reason not in REFUND_REASONS:
            return ineligible("This refund reason is not allowed.")
        product = self._products_by_sku.get(str(item["sku"]).upper(), {})
        category = product.get("category", "other")
        if category not in REASON_CATEGORIES[normalized_reason]:
            return ineligible("This reason is not allowed for this item category.")
        delivered_on = order.get("delivered_on")
        if not delivered_on:
            return ineligible("This order has no delivery date.")
        days_since_delivery = (
            self._today_date() - date.fromisoformat(delivered_on)
        ).days
        limit = 1 if category == "fresh" else 7
        if days_since_delivery < 0 or days_since_delivery > limit:
            return ineligible("The refund period has passed.")
        line_key = (normalized, str(item["sku"]).upper())
        if line_key in self._refunded_lines:
            return ineligible("This item has already been refunded.")
        amount = int(item["price"]) * int(item["qty"])
        return {"eligible": True, "amount": amount, "message": "Refund eligible."}

    def issue_refund(self, order_id: str, sku: str, reason: str) -> dict[str, Any]:
        """Pay a refund after re-checking every rule in code (R14, G10)."""
        check = self.check_refund(order_id, sku, reason)
        if not check["eligible"]:
            return {"ok": False, "error": check["message"]}
        normalized = normalize_order_id(order_id)
        order = self._orders_by_id[normalized]  # type: ignore[index]
        item = self._find_order_item(order, sku)
        if item is None:
            return {"ok": False, "error": "Item not found in this order."}
        refund_id = f"RF-{self._next_refund_number:04d}"
        self._next_refund_number += 1
        amount = check["amount"]
        canonical_sku = item["sku"]
        canonical_reason = _normalize_reason(reason)
        self._refunds.append(
            {
                "refund_id": refund_id,
                "order_id": normalized,
                "sku": canonical_sku,
                "reason": canonical_reason,
                "amount": amount,
            }
        )
        self._refunded_lines.add((normalized, str(canonical_sku).upper()))
        if self._conn is not None:
            with self._lock:
                self._conn.execute(
                    """
                    INSERT INTO store_refunds (refund_id, order_id, sku, reason, amount)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (refund_id, normalized, canonical_sku, canonical_reason, amount),
                )
                self._conn.commit()
        return {"ok": True, "refund_id": refund_id, "amount": amount}

    def create_ticket(
        self,
        summary: str,
        category: str,
        priority: str,
        order_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a support ticket after validating its fields (R15-R17)."""
        if not isinstance(summary, str) or not (1 <= len(summary) <= 200):
            return {"ok": False, "error": "Summary must be between 1 and 200 characters."}
        if category not in TICKET_CATEGORIES:
            return {"ok": False, "error": "Unknown ticket category."}
        if priority not in TICKET_PRIORITIES:
            return {"ok": False, "error": "Unknown ticket priority."}
        resolved_order_id: str | None = None
        if order_id is not None and str(order_id).strip() != "":
            resolved_order_id = normalize_order_id(str(order_id))
            if resolved_order_id is None or resolved_order_id not in self._orders_by_id:
                return {"ok": False, "error": "Order not found."}
        ticket_id = f"T-{self._next_ticket_number:04d}"
        self._next_ticket_number += 1
        self._tickets.append(
            {
                "ticket_id": ticket_id,
                "summary": summary,
                "category": category,
                "priority": priority,
                "order_id": resolved_order_id,
            }
        )
        if self._conn is not None:
            with self._lock:
                self._conn.execute(
                    """
                    INSERT INTO store_tickets (ticket_id, summary, category, priority, order_id)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (ticket_id, summary, category, priority, resolved_order_id),
                )
                self._conn.commit()
        return {"ok": True, "ticket_id": ticket_id}

    def list_tickets(self) -> list[dict[str, Any]]:
        """List all tickets created in this store."""
        return [dict(ticket) for ticket in self._tickets]

    def list_refunds(self) -> list[dict[str, Any]]:
        """List all refunds issued by this store."""
        return [dict(refund) for refund in self._refunds]
