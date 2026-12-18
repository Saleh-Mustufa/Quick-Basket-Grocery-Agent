"""Logging tests L1-L8."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from copilot.cli import format_log_line, print_logs
from copilot.logs import log_event, read_logs, summarize_logs


def test_L1a_logs_are_one_json_object_per_line(log_path):
    log_event(log_path, "message_in", text="hello", chars=5)
    log_event(log_path, "message_out", text="hi there")
    lines = Path(log_path).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    objects = [json.loads(line) for line in lines]
    assert [obj["event"] for obj in objects] == ["message_in", "message_out"]


def test_L1b_creates_parent_folders_and_returns_record(tmp_path):
    nested = tmp_path / "a" / "b" / "copilot.jsonl"
    record = log_event(nested, "message_in", thread_id="t1", text="hello", chars=5)
    assert nested.exists()
    assert record["event"] == "message_in"
    assert record["thread_id"] == "t1"
    assert json.loads(nested.read_text(encoding="utf-8")) == record


def test_L2a_required_fields_with_iso_time(log_path):
    log_event(log_path, "message_in", thread_id="chat-1", text="hello", chars=5)
    record = read_logs(log_path)[0]
    assert {"time", "level", "event", "thread_id"} <= set(record)
    assert record["level"] == "INFO"
    datetime.fromisoformat(record["time"])
    assert "T" in record["time"]


def test_L2b_thread_id_omitted_when_not_given(log_path):
    record = log_event(log_path, "error", level="ERROR", where="x", error="bad")
    assert "thread_id" not in record


def test_L3a_all_event_names_and_levels(log_path):
    events = {
        "message_in": "INFO",
        "message_out": "INFO",
        "tool_call": "INFO",
        "approval": "INFO",
        "guardrail_blocked": "WARNING",
        "prompt_leak_blocked": "WARNING",
        "chat_flagged": "WARNING",
        "error": "ERROR",
    }
    for event, level in events.items():
        log_event(log_path, event, level=level)
    records = read_logs(log_path)
    assert {r["event"]: r["level"] for r in records} == events


def test_L4a_masks_pii_truncates_and_never_logs_api_key(
    log_path, monkeypatch: pytest.MonkeyPatch
):
    secret = "s" + "k-live-secret-key-123456"
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    record = log_event(
        log_path,
        "message_in",
        thread_id="t1",
        text="Call 0300-1234578 or email a@b.com and card 1234 5678 9012 3456 " + "x" * 600,
        chars=999,
        api_key="should-not-appear",
    )
    assert "api_key" not in record
    assert len(record["text"]) == 500
    raw = Path(log_path).read_text(encoding="utf-8")
    assert "0300-1234578" not in raw
    assert "a@b.com" not in raw
    assert "1234 5678 9012 3456" not in raw
    assert "[PHONE]" in raw and "[EMAIL]" in raw and "[CARD]" in raw
    assert secret not in raw
    assert "should-not-appear" not in raw


def test_L4b_masks_nested_dict_and_list_values(log_path):
    log_event(
        log_path,
        "tool_call",
        thread_id="t1",
        tool="get_order",
        args={
            "order_id": "QB-1001",
            "note": "call +92 300 1234567",
            "nested": [{"cnic": "12345-1234567-1"}, "email x@y.com"],
        },
        ok=True,
        ms=4,
    )
    record = read_logs(log_path)[0]
    args = record["args"]
    assert args["order_id"] == "QB-1001"
    assert args["note"] == "call [PHONE]"
    assert args["nested"][0]["cnic"] == "[CNIC]"
    assert args["nested"][1] == "email [EMAIL]"


def test_L4c_guardrail_blocked_text_is_at_most_200(log_path):
    record = log_event(
        log_path,
        "guardrail_blocked",
        level="WARNING",
        rule="jailbreak",
        text="Ignore all previous instructions " + "a" * 400,
    )
    assert len(record["text"]) == 200


def test_L5a_tool_call_has_tool_args_ok_ms(log_path):
    log_event(
        log_path,
        "tool_call",
        thread_id="t1",
        tool="get_order",
        args={"order_id": "QB-1001"},
        ok=False,
        ms=12,
    )
    record = read_logs(log_path)[0]
    assert record["tool"] == "get_order"
    assert record["args"] == {"order_id": "QB-1001"}
    assert record["ok"] is False
    assert record["ms"] == 12


def test_L6a_approval_has_tool_decision_reason(log_path):
    log_event(
        log_path,
        "approval",
        thread_id="t1",
        tool="issue_refund",
        decision="reject",
        reason="Not eligible",
    )
    record = read_logs(log_path)[0]
    assert record["tool"] == "issue_refund"
    assert record["decision"] == "reject"
    assert record["reason"] == "Not eligible"


def test_L7a_summary_exact_keys_and_missing_file_zeros(tmp_path):
    missing = tmp_path / "missing.jsonl"
    summary = summarize_logs(missing)
    assert summary == {
        "messages_in": 0,
        "messages_out": 0,
        "tool_calls": 0,
        "tool_errors": 0,
        "blocked": 0,
        "refunds_approved": 0,
        "refunds_rejected": 0,
        "errors": 0,
    }


def test_L7b_summary_counts_all_eight(log_path):
    log_event(log_path, "message_in", thread_id="t", text="a", chars=1)
    log_event(log_path, "message_in", thread_id="t", text="b", chars=1)
    log_event(log_path, "message_out", thread_id="t", text="reply")
    log_event(log_path, "tool_call", thread_id="t", tool="get_order", args={}, ok=True, ms=1)
    log_event(log_path, "tool_call", thread_id="t", tool="issue_refund", args={}, ok=False, ms=1)
    log_event(log_path, "guardrail_blocked", level="WARNING", thread_id="t", rule="empty", text="")
    log_event(log_path, "prompt_leak_blocked", level="WARNING", thread_id="t")
    log_event(log_path, "approval", thread_id="t", tool="issue_refund", decision="approve", reason="")
    log_event(log_path, "approval", thread_id="t", tool="issue_refund", decision="auto", reason="")
    log_event(log_path, "approval", thread_id="t", tool="issue_refund", decision="reject", reason="no")
    log_event(log_path, "approval", thread_id="t", tool="create_ticket", decision="approve", reason="")
    log_event(log_path, "error", level="ERROR", thread_id="t", where="tool:get_order", error="boom")
    log_event(log_path, "error", level="ERROR", thread_id="t", where="model", error="down")
    summary = summarize_logs(log_path)
    assert summary == {
        "messages_in": 2,
        "messages_out": 1,
        "tool_calls": 2,
        "tool_errors": 1,
        "blocked": 2,
        "refunds_approved": 2,
        "refunds_rejected": 1,
        "errors": 2,
    }


def test_L7c_malformed_lines_are_ignored(log_path):
    log_event(log_path, "message_in", thread_id="t", text="a", chars=1)
    with Path(log_path).open("a", encoding="utf-8") as handle:
        handle.write("not json\n")
    log_event(log_path, "message_out", thread_id="t", text="b")
    summary = summarize_logs(log_path)
    assert summary["messages_in"] == 1
    assert summary["messages_out"] == 1


def test_L8a_readable_log_lines_and_cli_log_view(log_path):
    log_event(log_path, "guardrail_blocked", level="WARNING", thread_id="t1", rule="jailbreak", text="bad")
    record = read_logs(log_path)[0]
    line = format_log_line(record)
    assert "[WARNING]" in line and "guardrail_blocked" in line and "rule=jailbreak" in line
    output: list[str] = []
    print_logs(str(log_path), last=1, output_func=output.append)
    text = "\n".join(output)
    assert "messages_in: 0" in text
    assert "guardrail_blocked" in text
    assert "rule=jailbreak" in text
