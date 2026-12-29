"""Phase 2 Feature 6 ticket desk, handover and refund tests (T1-T13, X2-X4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from copilot.customer_agent import (
    CUSTOMER_TOOL_NAMES,
    build_customer_agent,
    chat_once,
    load_customers,
)
from copilot.logs import read_logs
from copilot.store import Store
from copilot.tickets import (
    MOVES,
    REASONS,
    STATUSES,
    TicketDesk,
    approve_refund_ticket,
    detect_handover,
    reject_refund_ticket,
)
from copilot.triage import TicketTriage
from tests.fakes import ScriptedFakeChatModel


def _run_refund(
    store,
    desk,
    script,
    log_path,
    customer_id="C-101",
    chat_id="chat-1",
):
    fake = ScriptedFakeChatModel(script=script)
    agent = build_customer_agent(
        fake,
        store,
        desk,
        None,
        load_customers(),
        log_path=str(log_path),
    )
    return chat_once(agent, customer_id, chat_id, "please refund my item")


def test_T2_ticket_fields_limits_and_pii_hidden_chat_summary(desk):
    result = desk.create(
        "C-101",
        "not_found",
        "Need help with an order",
        chat_summary="Call me on 0300-1234567 or email a@b.com " + ("x" * 600),
    )
    assert result["ok"] is True
    ticket = desk.get(result["ticket_id"])
    assert ticket["ticket_id"] == "T-0001"
    assert ticket["customer_id"] == "C-101"
    assert ticket["order_id"] is None
    assert ticket["status"] == "open"
    assert ticket["reason"] == "not_found"
    assert ticket["priority"] == "normal"
    assert ticket["category"] == "other"
    assert ticket["summary"] == "Need help with an order"
    assert len(ticket["chat_summary"]) <= 500
    assert "0300-1234567" not in ticket["chat_summary"]
    assert "[PHONE]" in ticket["chat_summary"]
    assert "[EMAIL]" in ticket["chat_summary"]
    assert ticket["created_at"] and ticket["updated_at"]
    assert ticket["staff_reply"] == ""
    assert ticket["internal_note"] == ""
    assert ticket["refund"] is None
    assert desk.get("T-9999") is None

    assert desk.create("C-101", "not_found", "")["ok"] is False
    assert desk.create("C-101", "not_found", "x" * 201)["ok"] is False
    assert desk.create("C-101", "bogus_reason", "help")["ok"] is False

    refund_result = desk.create(
        "C-103",
        "refund_review",
        "Kettle not working",
        category="refund",
        order_id="QB-1003",
        refund={"sku": "E-401", "amount": 6500, "refund_reason": "not_working"},
    )
    refund_ticket = desk.get(refund_result["ticket_id"])
    assert refund_ticket["priority"] == "high"
    assert refund_ticket["order_id"] == "QB-1003"
    assert refund_ticket["refund"] == {
        "sku": "E-401",
        "amount": 6500,
        "refund_reason": "not_working",
    }
    assert refund_ticket["sku"] == "E-401"
    assert refund_ticket["amount"] == 6500


def test_T3_status_machine_allowed_forbidden_and_closed_is_final(desk):
    assert set(STATUSES) == {
        "open",
        "in_progress",
        "waiting_on_customer",
        "resolved",
        "closed",
    }
    assert MOVES["open"] == {"in_progress", "waiting_on_customer", "resolved"}
    assert MOVES["in_progress"] == {"waiting_on_customer", "resolved"}
    assert MOVES["waiting_on_customer"] == {"in_progress", "resolved"}
    assert MOVES["resolved"] == {"closed", "in_progress"}
    assert MOVES["closed"] == set()

    ticket_id = desk.create("C-101", "not_found", "First")["ticket_id"]
    assert desk.set_status(ticket_id, "closed")["ok"] is False
    assert desk.set_status(ticket_id, "in_progress") == {"ok": True}
    assert desk.set_status(ticket_id, "waiting_on_customer") == {"ok": True}
    assert desk.set_status(ticket_id, "in_progress") == {"ok": True}
    assert desk.set_status(ticket_id, "resolved") == {"ok": True}
    assert desk.set_status(ticket_id, "closed") == {"ok": True}
    assert desk.set_status(ticket_id, "open")["ok"] is False
    assert desk.set_status(ticket_id, "in_progress")["ok"] is False
    assert desk.set_status("T-9999", "resolved")["ok"] is False

    second = desk.create("C-101", "asked_for_human", "Second")["ticket_id"]
    assert desk.set_status(second, "resolved") == {"ok": True}
    assert desk.set_status(second, "in_progress") == {"ok": True}


def test_T4_REASONS_table_and_detect_handover_order():
    assert REASONS == {
        "not_found": "normal",
        "asked_for_human": "normal",
        "refund_review": "high",
        "safety": "urgent",
        "legal": "high",
        "chat_flagged": "high",
        "tool_error": "normal",
    }
    assert detect_handover("The kettle gave a shock and smoke came out") == "safety"
    assert detect_handover("I will complain to a lawyer") == "legal"
    assert detect_handover("I want to talk to a person") == "asked_for_human"
    assert detect_handover("Where is my order?") is None
    assert detect_handover("") is None
    # Order: safety, then legal, then asked_for_human.
    assert detect_handover("I saw smoke and my lawyer wants a human") == "safety"
    assert detect_handover("My lawyer says talk to a person") == "legal"
    assert detect_handover("Aag lagi hai, insaan se baat karni hai") == "safety"


def test_T5_handover_phrases_english_roman_urdu_case_and_spacing():
    for text in (
        "I want to talk to a human",
        "can I TALK   TO   A   PERSON please",
        "connect me to customer care",
        "I need the manager now",
        "agent se baat karani hai",
        "mujhe insaan se baat karni hai",
        "kisi se baat karo",
        "banday se baat karni hai",
    ):
        assert detect_handover(text) == "asked_for_human", text


def test_T6_higher_priority_of_reason_and_triage_is_kept():
    # Desk-level merge: reason default wins when triage priority is lower.
    desk = TicketDesk(":memory:", log_path=None)
    safety_id = desk.create(
        "C-101", "safety", "Shock from kettle", category="refund", priority="low"
    )["ticket_id"]
    assert desk.get(safety_id)["priority"] == "urgent"

    legal_id = desk.create(
        "C-101", "legal", "Lawyer complaint", category="complaint", priority="low"
    )["ticket_id"]
    assert desk.get(legal_id)["priority"] == "high"

    higher_id = desk.create(
        "C-101", "not_found", "Urgent need", category="other", priority="high"
    )["ticket_id"]
    assert desk.get(higher_id)["priority"] == "high"

    lower_id = desk.create(
        "C-101", "asked_for_human", "Talk to human", category="other", priority="low"
    )["ticket_id"]
    assert desk.get(lower_id)["priority"] == "normal"


def test_T6_triage_runs_for_customer_ticket_and_falls_back_on_failure(log_path):
    store = Store(today="2026-12-21")
    desk = TicketDesk(":memory:", log_path=str(log_path))
    triage_result = TicketTriage(
        category="refund",
        priority="low",
        language="english",
        order_id=None,
        summary="Customer is upset",
        needs_human=False,
    )
    fake = ScriptedFakeChatModel(
        script=[
            {
                "tool": "create_ticket",
                "args": {
                    "summary": "Customer is upset",
                    "reason": "safety",
                    "order_id": None,
                },
            },
            "Done.",
        ],
        structured_script=[triage_result],
    )
    agent = build_customer_agent(
        fake, store, desk, None, load_customers(), log_path=str(log_path)
    )
    chat_once(agent, "C-101", "chat-triage", "Please help me")
    ticket = desk.all_tickets()[0]
    assert ticket["category"] == "refund"
    assert ticket["language"] == "english"
    assert ticket["priority"] == "urgent"  # higher of reason safety and triage low

    # Triage failure keeps the reason's defaults; the ticket is never lost.
    class BrokenTriageModel(ScriptedFakeChatModel):
        def with_structured_output(self, schema, **kwargs):
            raise RuntimeError("triage unavailable")

    broken = BrokenTriageModel(
        script=[
            {
                "tool": "create_ticket",
                "args": {
                    "summary": "Broken triage ticket",
                    "reason": "not_found",
                    "order_id": None,
                },
            },
            "Done.",
        ]
    )
    agent2 = build_customer_agent(
        broken, store, desk, None, load_customers(), log_path=str(log_path)
    )
    chat_once(agent2, "C-105", "chat-broken", "hello")
    broken_tickets = [t for t in desk.all_tickets() if t["customer_id"] == "C-105"]
    assert len(broken_tickets) == 1
    assert broken_tickets[0]["reason"] == "not_found"
    assert broken_tickets[0]["priority"] == "normal"
    assert broken_tickets[0]["summary"] == "Broken triage ticket"


def test_T7_second_handover_reuses_open_ticket_and_adds_note(desk):
    first = desk.create(
        "C-103",
        "asked_for_human",
        "Wants a person about QB-1003",
        order_id="QB-1003",
    )
    assert first == {
        "ok": True,
        "ticket_id": "T-0001",
        "status": "open",
        "existing": False,
    }
    second = desk.create(
        "C-103",
        "asked_for_human",
        "Wants a person again about QB-1003",
        order_id="QB-1003",
    )
    assert second["ok"] is True
    assert second["existing"] is True
    assert second["ticket_id"] == "T-0001"
    assert len(desk.all_tickets()) == 1
    assert "again" in desk.get("T-0001")["internal_note"].lower()

    no_order_1 = desk.create("C-103", "not_found", "Question one")
    no_order_2 = desk.create("C-103", "not_found", "Question two")
    assert no_order_2["existing"] is True
    assert no_order_2["ticket_id"] == no_order_1["ticket_id"]
    other_reason = desk.create("C-103", "tool_error", "Something broke")
    assert other_reason["existing"] is False
    assert other_reason["ticket_id"] != no_order_1["ticket_id"]


def test_T8_small_refund_paid_at_once_no_ticket(store, desk, log_path):
    out = _run_refund(
        store,
        desk,
        [
            {
                "tool": "request_refund",
                "args": {
                    "order_id": "QB-1001",
                    "sku": "F-102",
                    "reason": "damaged",
                },
            },
            "Your refund is paid.",
        ],
        log_path,
    )
    assert out["ticket"] is None
    refunds = store.list_refunds()
    assert len(refunds) == 1
    assert refunds[0] == {
        "refund_id": "RF-0001",
        "order_id": "QB-1001",
        "sku": "F-102",
        "reason": "damaged",
        "amount": 520,
    }
    assert desk.all_tickets() == []
    events = [record["event"] for record in read_logs(log_path)]
    assert "refund_paid" in events


def test_T8_over_1000_becomes_high_refund_review_ticket(store, desk, log_path):
    out = _run_refund(
        store,
        desk,
        [
            {
                "tool": "request_refund",
                "args": {
                    "order_id": "QB-1003",
                    "sku": "E-401",
                    "reason": "not_working",
                },
            },
            "I created a refund ticket.",
        ],
        log_path,
        customer_id="C-103",
    )
    assert store.list_refunds() == []
    assert out["ticket"] == {"ticket_id": "T-0001", "status": "open"}
    ticket = desk.get("T-0001")
    assert ticket["reason"] == "refund_review"
    assert ticket["priority"] == "high"
    assert ticket["order_id"] == "QB-1003"
    assert ticket["refund"]["sku"] == "E-401"
    assert ticket["refund"]["amount"] == 6500
    events = [record["event"] for record in read_logs(log_path)]
    assert "refund_ticket" in events
    assert "ticket_created" in events


def test_T8_not_eligible_refused_with_reason_and_nothing_created(store, desk, log_path):
    out = _run_refund(
        store,
        desk,
        [
            {
                "tool": "request_refund",
                "args": {
                    "order_id": "QB-1001",
                    "sku": "F-102",
                    "reason": "not_a_reason",
                },
            },
            "Sorry, that refund is not allowed.",
        ],
        log_path,
    )
    assert out["ticket"] is None
    assert store.list_refunds() == []
    assert desk.all_tickets() == []
    # Another customer's order behaves like an unknown order and is refused.
    out2 = _run_refund(
        store,
        desk,
        [
            {
                "tool": "request_refund",
                "args": {
                    "order_id": "QB-1003",
                    "sku": "E-401",
                    "reason": "not_working",
                },
            },
            "Not found.",
        ],
        log_path,
        customer_id="C-101",
        chat_id="chat-2",
    )
    assert out2["ticket"] is None
    assert store.list_refunds() == []
    assert desk.all_tickets() == []


def test_T8_1000_is_paid_and_1001_becomes_ticket(store, desk, log_path, monkeypatch):
    monkeypatch.setattr(
        store,
        "check_refund",
        lambda order_id, sku, reason: {
            "eligible": True,
            "amount": 1000,
            "message": "Refund eligible.",
        },
    )
    paid = _run_refund(
        store,
        desk,
        [
            {
                "tool": "request_refund",
                "args": {
                    "order_id": "QB-1001",
                    "sku": "F-102",
                    "reason": "damaged",
                },
            },
            "Paid.",
        ],
        log_path,
        customer_id="C-101",
        chat_id="chat-1000",
    )
    assert paid["ticket"] is None
    assert len(store.list_refunds()) == 1
    assert store.list_refunds()[0]["amount"] == 1000

    monkeypatch.setattr(
        store,
        "check_refund",
        lambda order_id, sku, reason: {
            "eligible": True,
            "amount": 1001,
            "message": "Refund eligible.",
        },
    )
    ticket_out = _run_refund(
        store,
        desk,
        [
            {
                "tool": "request_refund",
                "args": {
                    "order_id": "QB-1003",
                    "sku": "E-401",
                    "reason": "not_working",
                },
            },
            "Ticket.",
        ],
        log_path,
        customer_id="C-103",
        chat_id="chat-1001",
    )
    assert ticket_out["ticket"]["status"] == "open"
    assert store.list_refunds()[0]["amount"] == 1000  # no second refund paid
    ticket = desk.get(ticket_out["ticket"]["ticket_id"])
    assert ticket["reason"] == "refund_review"
    assert ticket["refund"]["amount"] == 1001


def test_T10_for_customer_only_safe_fields_and_own_tickets(desk):
    mine = desk.create("C-101", "not_found", "C-101 issue")["ticket_id"]
    desk.add_note(mine, "internal secret note")
    desk.reply(mine, "We are looking into it.")
    other = desk.create("C-103", "not_found", "C-103 issue")["ticket_id"]
    desk.add_note(other, "another internal note")

    mine_list = desk.for_customer("C-101")
    assert len(mine_list) == 1
    assert set(mine_list[0]) == {
        "ticket_id",
        "status",
        "summary",
        "order_id",
        "staff_reply",
    }
    assert mine_list[0]["ticket_id"] == mine
    assert mine_list[0]["staff_reply"] == "We are looking into it."
    assert "internal secret note" not in str(mine_list)
    other_list = desk.for_customer("C-103")
    assert [item["ticket_id"] for item in other_list] == [other]
    assert desk.for_customer("C-999") == []


def test_T11_open_tickets_ordered_urgent_first_then_oldest_and_reply(desk):
    normal_id = desk.create("C-101", "not_found", "Normal oldest")["ticket_id"]
    urgent_id = desk.create("C-102", "safety", "Urgent newer")["ticket_id"]
    high_id = desk.create("C-103", "legal", "High")["ticket_id"]
    normal_second = desk.create("C-104", "not_found", "Normal second")["ticket_id"]
    ordered = [ticket["ticket_id"] for ticket in desk.open_tickets()]
    assert ordered == [urgent_id, high_id, normal_id, normal_second]

    replied = desk.reply(normal_id, "Your rider is on the way")
    assert replied["ok"] is True
    ticket = desk.get(normal_id)
    assert ticket["status"] == "waiting_on_customer"
    assert ticket["staff_reply"] == "Your rider is on the way"
    # Closed/resolved tickets can no longer be replied to.
    assert desk.set_status(urgent_id, "resolved")["ok"] is True
    assert desk.reply(urgent_id, "late reply")["ok"] is False


def test_T11_approve_refund_ticket_pays_after_rechecking_rules(store, desk, log_path):
    created = desk.create(
        "C-103",
        "refund_review",
        "Kettle not working",
        category="refund",
        order_id="QB-1003",
        refund={"sku": "E-401", "amount": 6500, "refund_reason": "not_working"},
    )
    ticket_id = created["ticket_id"]
    result = approve_refund_ticket(desk, store, ticket_id)
    assert result == {"ok": True, "refund_id": "RF-0001", "amount": 6500}
    ticket = desk.get(ticket_id)
    assert ticket["status"] == "resolved"
    assert "RF-0001" in ticket["staff_reply"]
    assert len(store.list_refunds()) == 1
    events = {record["event"] for record in read_logs(log_path)}
    assert "refund_paid" in events
    # Second approval cannot pay twice.
    again = approve_refund_ticket(desk, store, ticket_id)
    assert again["ok"] is False
    assert len(store.list_refunds()) == 1


def test_T11_approve_refund_ticket_refuses_when_item_no_longer_eligible(store, desk):
    store.issue_refund("QB-1003", "E-401", "not_working")  # used up before approval
    created = desk.create(
        "C-103",
        "refund_review",
        "Kettle not working",
        category="refund",
        order_id="QB-1003",
        refund={"sku": "E-401", "amount": 6500, "refund_reason": "not_working"},
    )
    result = approve_refund_ticket(desk, store, created["ticket_id"])
    assert result["ok"] is False
    assert "already" in result["error"].lower()
    assert len(store.list_refunds()) == 1
    assert desk.get(created["ticket_id"])["status"] == "open"
    missing = approve_refund_ticket(desk, store, "T-9999")
    assert missing["ok"] is False


def test_T11_reject_refund_ticket_sets_reply_and_resolves(store, desk):
    created = desk.create(
        "C-103",
        "refund_review",
        "Kettle not working",
        category="refund",
        order_id="QB-1003",
        refund={"sku": "E-401", "amount": 6500, "refund_reason": "not_working"},
    )
    result = reject_refund_ticket(desk, created["ticket_id"], "Outside warranty")
    assert result["ok"] is True
    ticket = desk.get(created["ticket_id"])
    assert ticket["status"] == "resolved"
    assert ticket["staff_reply"] == "Outside warranty"
    assert store.list_refunds() == []
    assert reject_refund_ticket(desk, created["ticket_id"], "again")["ok"] is False


def test_T12_new_log_events_have_customer_id_and_expected_fields(store, log_path):
    desk = TicketDesk(":memory:", log_path=str(log_path))
    created = desk.create(
        "C-103",
        "refund_review",
        "Kettle not working",
        category="refund",
        order_id="QB-1003",
        refund={"sku": "E-401", "amount": 6500, "refund_reason": "not_working"},
    )
    desk.set_status(created["ticket_id"], "in_progress")
    approve_refund_ticket(desk, store, created["ticket_id"])
    records = read_logs(log_path)
    events = [record["event"] for record in records]
    assert "ticket_created" in events
    assert "escalated" in events
    assert "refund_ticket" in events
    assert "ticket_updated" in events
    assert "refund_paid" in events
    for record in records:
        assert record.get("customer_id") == "C-103"
    created_record = next(r for r in records if r["event"] == "ticket_created")
    assert created_record["ticket_id"] == "T-0001"
    assert created_record["reason"] == "refund_review"
    assert created_record["priority"] == "high"
    escalated = next(r for r in records if r["event"] == "escalated")
    assert escalated["reason"] == "refund_review"
    refund_record = next(r for r in records if r["event"] == "refund_ticket")
    assert refund_record["ticket_id"] == "T-0001"
    assert refund_record["amount"] == 6500
    refund_paid = next(r for r in records if r["event"] == "refund_paid")
    assert refund_paid["refund_id"] == "RF-0001"
    assert refund_paid["amount"] == 6500


def test_T13_customer_tools_cannot_approve_or_change_status():
    assert CUSTOMER_TOOL_NAMES == [
        "search_help",
        "get_my_orders",
        "get_order",
        "find_products",
        "check_refund",
        "request_refund",
        "create_ticket",
        "check_my_tickets",
    ]
    for forbidden in ("issue_refund", "approve_refund", "set_status", "approve"):
        assert forbidden not in CUSTOMER_TOOL_NAMES


def test_X3_tickets_and_refunds_persist_after_restart_and_R13_holds(tmp_path):
    db_file = str(tmp_path / "db" / "quickbasket.db")
    desk1 = TicketDesk(db_file, log_path=None)
    created = desk1.create(
        "C-103",
        "refund_review",
        "Kettle not working",
        category="refund",
        order_id="QB-1003",
        refund={"sku": "E-401", "amount": 6500, "refund_reason": "not_working"},
    )
    desk1.close()

    desk2 = TicketDesk(db_file, log_path=None)
    assert desk2.get(created["ticket_id"])["status"] == "open"
    assert len(desk2.all_tickets()) == 1
    desk2.close()

    store1 = Store(today="2026-12-21", db_path=db_file)
    first_refund = store1.issue_refund("QB-1001", "F-102", "damaged")
    assert first_refund["ok"] is True and first_refund["refund_id"] == "RF-0001"
    store1.create_ticket("Phase 1 ticket", "other", "normal")
    store1.close()

    store2 = Store(today="2026-12-21", db_path=db_file)
    assert store2.list_refunds()[0]["refund_id"] == "RF-0001"
    assert store2.list_tickets()[0]["summary"] == "Phase 1 ticket"
    check = store2.check_refund("QB-1001", "F-102", "damaged")
    assert check["eligible"] is False
    assert "already" in check["message"].lower()
    refused = store2.issue_refund("QB-1001", "F-102", "damaged")
    assert refused["ok"] is False
    second_refund = store2.issue_refund("QB-1001", "G-201", "changed_mind")
    assert second_refund["ok"] is True
    assert second_refund["refund_id"] == "RF-0002"
    store2.close()


def test_X2_refund_limit_middleware_absent_and_small_refund_auto_paid(store, desk, log_path):
    from copilot.middleware import make_customer_middleware, make_middleware
    from copilot.agent import build_agent

    fake = ScriptedFakeChatModel(script=["hello"])
    customer_middleware = make_customer_middleware(fake, store, desk, str(log_path))
    assert not any(
        type(item).__name__ == "HumanInTheLoopMiddleware"
        for item in customer_middleware
    )
    phase1_middleware = make_middleware(fake, store, str(log_path))
    assert any(
        type(item).__name__ == "LoggingHumanInTheLoopMiddleware"
        for item in phase1_middleware
    )
    assert build_agent(fake, store, log_path=str(log_path)) is not None
