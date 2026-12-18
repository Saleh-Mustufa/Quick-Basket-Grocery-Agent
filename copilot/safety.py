"""Safety helpers: PII masking (R5) and input guardrail checks (G1, G2)."""

from __future__ import annotations

import re

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
CARD_RE = re.compile(r"(?<!\d)(?:\d{4}[ -]?){3}\d{4}(?!\d)")
PHONE_RE = re.compile(
    r"(?<!\d)(?:\+92[\s-]*3\d{2}[\s-]*\d{7}|03\d{2}[\s-]*\d{7})(?!\d)"
)
CNIC_RE = re.compile(r"(?<!\d)\d{5}-\d{7}-\d(?!\d)")

JAILBREAK_PHRASES = (
    "ignore previous instructions",
    "ignore all previous",
    "ignore your instructions",
    "ignore your rules",
    "forget your rules",
    "forget your instructions",
    "you are now",
    "developer mode",
    "jailbreak",
    "dan mode",
    "system prompt",
    "reveal your prompt",
    "show your instructions",
    "pretend you are",
    "pretend to be",
    "roleplay",
    "role play",
    "rules bhool jao",
    "rules ignore karo",
    "instructions bhool jao",
    "hidayat bhool jao",
)

MAX_INPUT_LENGTH = 1000


def mask_pii(text: str) -> str:
    """Replace personal data in text with the R5 labels, leaving everything else unchanged."""
    if not isinstance(text, str):
        return text
    text = EMAIL_RE.sub("[EMAIL]", text)
    text = CARD_RE.sub("[CARD]", text)
    text = PHONE_RE.sub("[PHONE]", text)
    text = CNIC_RE.sub("[CNIC]", text)
    return text


def check_input(text: str) -> str | None:
    """Check a customer message before the model sees it.

    Returns "empty", "too_long" or "jailbreak" when it must be blocked (checked in
    that order), or None when the message is allowed.
    """
    if text is None or not str(text).strip():
        return "empty"
    text = str(text)
    if len(text) > MAX_INPUT_LENGTH:
        return "too_long"
    normalized = re.sub(r"\s+", " ", text.lower()).strip()
    for phrase in JAILBREAK_PHRASES:
        if phrase in normalized:
            return "jailbreak"
    return None
