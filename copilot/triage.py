"""Ticket triage bonus (R19-R23)."""

from __future__ import annotations

import re
from typing import Any, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from copilot.store import normalize_order_id

SAFETY_WORDS = (
    "fire",
    "smoke",
    "spark",
    "sparks",
    "shock",
    "burn",
    "burnt",
    "poison",
    "poisoning",
    "vomit",
    "vomiting",
    "sick",
    "hospital",
    "aag",
    "dhuan",
    "dhuaan",
    "bimar",
    "bimaar",
    "ulti",
)
LEGAL_WORDS = (
    "lawyer",
    "wakeel",
    "court",
    "police",
    "legal",
    "viral",
    "social media",
    "facebook",
    "tiktok",
)
PRIORITY_RANK = {"low": 0, "normal": 1, "high": 2, "urgent": 3}
ORDER_ID_IN_TEXT_RE = re.compile(
    r"(?<![A-Za-z0-9])#?\s*[qQ][bB][\s-]*(\d{4})(?!\d)"
)


def _word_regex(word: str) -> re.Pattern[str]:
    parts = word.split()
    return re.compile(
        r"(?<!\w)" + r"\s+".join(re.escape(part) for part in parts) + r"(?!\w)",
        re.IGNORECASE,
    )


_SAFETY_PATTERNS = tuple(_word_regex(word) for word in SAFETY_WORDS)
_LEGAL_PATTERNS = tuple(_word_regex(word) for word in LEGAL_WORDS)

TRIAGE_INSTRUCTIONS = (
    "You classify one customer support message for QuickBasket, an online grocery and "
    "home store in Karachi. Choose exactly one category from order_status, refund, "
    "delivery_problem, product_question, complaint or other; one priority from low, "
    "normal, high or urgent; one language from english, urdu, roman_urdu or mixed; "
    "the QuickBasket order ID if present in the message (otherwise none); a one-line "
    "summary of at most 120 characters; and whether a human agent must handle it."
)


class TicketTriage(BaseModel):
    """Structured ticket triage result with the exact contract fields."""

    category: Literal[
        "order_status",
        "refund",
        "delivery_problem",
        "product_question",
        "complaint",
        "other",
    ]
    priority: Literal["low", "normal", "high", "urgent"]
    language: Literal["english", "urdu", "roman_urdu", "mixed"]
    order_id: str | None = None
    summary: str
    needs_human: bool


def _find_order_id_in_message(text: str) -> str | None:
    match = ORDER_ID_IN_TEXT_RE.search(text or "")
    if not match:
        return None
    return f"QB-{match.group(1)}"


def _matches_any(text: str, patterns: tuple[re.Pattern[str], ...]) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def apply_priority_rules(triage: TicketTriage, text: str) -> TicketTriage:
    """Apply R20-R23 plain-Python corrections and return a new TicketTriage."""
    message_text = text if isinstance(text, str) else ("" if text is None else str(text))

    message_order_id = _find_order_id_in_message(message_text)
    model_order_id = None
    if triage.order_id is not None:
        model_order_id = normalize_order_id(str(triage.order_id).strip())
    resolved_order_id = model_order_id or message_order_id

    priority = triage.priority
    needs_human = triage.needs_human
    if _matches_any(message_text, _SAFETY_PATTERNS):
        priority = "urgent"
        needs_human = True
    if _matches_any(message_text, _LEGAL_PATTERNS):
        if PRIORITY_RANK[priority] < PRIORITY_RANK["high"]:
            priority = "high"
        needs_human = True

    summary = " ".join(str(triage.summary or "").split())[:120]
    return TicketTriage(
        category=triage.category,
        priority=priority,
        language=triage.language,
        order_id=resolved_order_id,
        summary=summary,
        needs_human=needs_human,
    )


def triage_message(text: str, model: Any) -> TicketTriage:
    """Classify one customer message via the model, then apply plain-Python rules."""
    structured = model.with_structured_output(TicketTriage)
    messages = [SystemMessage(content=TRIAGE_INSTRUCTIONS), HumanMessage(content=text)]
    runnable = structured
    if hasattr(runnable, "with_config"):
        try:
            runnable = runnable.with_config(
                run_name="quickbasket-triage", tags=["triage"]
            )
        except Exception:
            runnable = structured
    result = runnable.invoke(messages)
    if not isinstance(result, TicketTriage):
        result = TicketTriage.model_validate(result)
    return apply_priority_rules(result, text)
