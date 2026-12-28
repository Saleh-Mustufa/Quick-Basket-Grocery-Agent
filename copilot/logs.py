"""JSON Lines logging and summaries (L1-L8)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from copilot.safety import mask_pii

SECRET_KEY_NAMES = ("api_key", "apikey", "secret", "password", "token")
SECRET_PATTERNS = (
    re.compile("s" + r"k-[A-Za-z0-9_-]{8,}"),
    re.compile("AI" + r"za[0-9A-Za-z_-]{8,}"),
    re.compile("lsv" + r"2_[A-Za-z0-9_-]{8,}"),
    # Qdrant Cloud keys are JSON Web Tokens.
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}"),
)
SUMMARY_ZERO = {
    "messages_in": 0,
    "messages_out": 0,
    "tool_calls": 0,
    "tool_errors": 0,
    "blocked": 0,
    "refunds_approved": 0,
    "refunds_rejected": 0,
    "errors": 0,
}


def _is_secret_key(key: Any) -> bool:
    name = str(key).lower()
    return any(part in name for part in SECRET_KEY_NAMES)


def _redact_secrets(text: str) -> str:
    for name in (
        "OPENAI_API_KEY",
        "GOOGLE_API_KEY",
        "LANGSMITH_API_KEY",
        "QDRANT_API_KEY",
        "PINECONE_API_KEY",
    ):
        value = (os.getenv(name) or "").strip()
        if value:
            text = text.replace(value, "[REDACTED]")
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


def _sanitize(value: Any) -> Any:
    if isinstance(value, str):
        return _redact_secrets(mask_pii(value))
    if isinstance(value, dict):
        return {
            key: _sanitize(val)
            for key, val in value.items()
            if not _is_secret_key(key)
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    return value


def log_event(
    path: str | os.PathLike[str], event: str, level: str = "INFO", **fields: Any
) -> dict[str, Any]:
    """Write one sanitized JSON line to the log file and return it as a dict."""
    log_path = Path(path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "level": level,
        "event": event,
    }
    for key, value in fields.items():
        if _is_secret_key(key):
            continue
        if key == "thread_id" and value is None:
            continue
        record[key] = _sanitize(value)
    if "text" in record and isinstance(record["text"], str):
        limit = 200 if event == "guardrail_blocked" else 500
        record["text"] = record["text"][:limit]
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def read_logs(
    path: str | os.PathLike[str], last: int | None = None
) -> list[dict[str, Any]]:
    """Read log lines as dicts, optionally only the last N, ignoring malformed lines."""
    log_path = Path(path)
    if not log_path.exists():
        return []
    entries: list[dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            entries.append(record)
    if last is not None:
        if last <= 0:
            return []
        return entries[-last:]
    return entries


def summarize_logs(path: str | os.PathLike[str]) -> dict[str, int]:
    """Count the eight summary figures from the log file (all zeros if missing)."""
    summary = dict(SUMMARY_ZERO)
    log_path = Path(path)
    if not log_path.exists():
        return summary
    for record in read_logs(log_path):
        event = record.get("event")
        level = record.get("level")
        if event == "message_in":
            summary["messages_in"] += 1
        elif event == "message_out":
            summary["messages_out"] += 1
        elif event == "tool_call":
            summary["tool_calls"] += 1
            if record.get("ok") is False:
                summary["tool_errors"] += 1
        elif event in ("guardrail_blocked", "prompt_leak_blocked"):
            summary["blocked"] += 1
        elif event == "approval":
            tool = record.get("tool")
            decision = record.get("decision")
            if tool == "issue_refund":
                if decision in ("approve", "auto"):
                    summary["refunds_approved"] += 1
                elif decision == "reject":
                    summary["refunds_rejected"] += 1
        if level == "ERROR":
            summary["errors"] += 1
    return summary
