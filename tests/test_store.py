"""Tests for store rules R1-R18 and safety masking R5."""

from __future__ import annotations

import pytest

from copilot.safety import mask_pii
from copilot.store import Store, normalize_order_id

TODAY = "2026-12-21"


@pytest.fixture()
def store() -> Store:
    return Store(data_dir="data", today=TODAY)


def test_R1a_normalizes_order_id_forms():
    assert normalize_order_id("qb1001") == "QB-1001"
    assert normalize_order_id("QB 1001") == "QB-1001"
    assert normalize_order_id("#qb-1001") == "QB-1001"
    assert normalize_order_id("QB-1001") == "QB-1001"
    assert normalize_order_id("  qb 1001  ") == "QB-1001"


def test_R1b_rejects_invalid_order_ids():
    for value in ("QB-100", "1001", "QB-10011", "XX-1001", "hello", ""):
        assert normalize_order_id(value) is None


def test_R2a_get_order_includes_all_fields_and_line_totals(store: Store):
    order = store.get_order("QB-1001")
    assert order is not None
    assert order["order_id"] == "QB-1001"
    assert order["customer_name"] == "Ayesha Siddiqui"
    assert order["area"] == "Gulshan-e-Iqbal"
    assert order["status"] == "delivered"
    assert order["placed_on"] == "2026-12-19"
    assert order["delivered_on"] == "2026-12-20"
    assert order["delivery_fee"] == 150
    assert order["total"] == 3020
    assert len(order["items"]) == 2
    first = order["items"][0]
    assert first == {
        "sku": "F-102",
        "name": "Fresh milk (1 litre)",
        "category": "fresh",
        "qty": 2,
        "price": 260,
        "line_total": 520,
    }
    assert order["items"][1]["line_total"] == 2350


def test_R2b_unknown_order_returns_none(store: Store):
    assert store.get_order("QB-9999") is None
    assert store.get_order("not-an-order") is None


def test_R3a_phone_is_masked(store: Store):
    order = store.get_order("QB-1001")
    assert order is not None
    assert order["phone"] == "0300-*****67"
    assert "1234567" not in order["phone"]


def test_R4a_note_pii_is_masked(store: Store):
    order = store.get_order("QB-1018")
    assert order is not None
    assert "[PHONE]" in order["note"]
    assert "0333-7654321" not in order["note"]
    assert order["note"].startswith("If I am not home, call my brother on ")
    order_email = store.get_order("QB-1025")
    assert order_email is not None
    assert "tooba.r@example.com" not in order_email["note"]
    assert "[EMAIL]" in order_email["note"]


def test_R5a_masks_all_pii_types_and_keeps_non_pii():
    text = (
        "Order QB-1001 costs Rs 3020. Call 0300-1234567, CNIC 12345-1234567-1, "
        "email name@example.com, card 1234 5678 9012 3456."
    )
    masked = mask_pii(text)
    assert masked == (
        "Order QB-1001 costs Rs 3020. Call [PHONE], CNIC [CNIC], "
        "email [EMAIL], card [CARD]."
    )


def test_R5b_masks_phone_and_card_variants():
    assert mask_pii("03001234567") == "[PHONE]"
    assert mask_pii("0300 1234567") == "[PHONE]"
    assert mask_pii("+92 300 1234567") == "[PHONE]"
    assert mask_pii("+923001234567") == "[PHONE]"
    assert mask_pii("1234-5678-9012-3456") == "[CARD]"
    assert mask_pii("1234567890123456") == "[CARD]"


def test_R6a_search_by_name_case_insensitive(store: Store):
    results = store.find_products("milk")
    assert results
    assert any(r["sku"] == "F-102" for r in results)
    assert set(results[0]) == {"sku", "name", "category", "price", "in_stock"}
    assert store.find_products("mLK") == store.find_products("milk")


def test_R6b_search_by_sku_partial(store: Store):
    results = store.find_products("e-40")
    assert results
    assert {r["sku"] for r in results} <= {"E-401", "E-402", "E-403", "E-404", "E-405"}


def test_R6c_empty_query_returns_empty_list(store: Store):
    assert store.find_products("") == []
    assert store.find_products("   ") == []


def test_R6d_at_most_five_results(store: Store):
    results = store.find_products("a")
    assert len(results) == 5


def test_R7a_undelivered_order_not_eligible(store: Store):
    result = store.check_refund("QB-1005", "G-202", "damaged")
    assert result["eligible"] is False
    assert result["amount"] == 0
    assert store.check_refund("QB-1007", "G-204", "damaged")["eligible"] is False


def test_R8a_sku_missing_and_case_insensitive(store: Store):
    missing = store.check_refund("QB-1001", "E-401", "damaged")
    assert missing["eligible"] is False
    assert missing["amount"] == 0
    lower = store.check_refund("QB-1001", "f-102", "damaged")
    assert lower["eligible"] is True


def test_R9a_reason_normalization(store: Store):
    for reason in ("Wrong item", "wrong-item", "WRONG_ITEM"):
        result = store.check_refund("QB-1001", "F-102", reason)
        assert result["eligible"] is True, reason


def test_R9b_unknown_reason_refused(store: Store):
    result = store.check_refund("QB-1001", "F-102", "stolen")
    assert result["eligible"] is False
    assert result["amount"] == 0


def test_R10a_expired_category_rules(store: Store):
    assert store.check_refund("QB-1014", "F-103", "expired")["eligible"] is True
    assert store.check_refund("QB-1001", "G-201", "expired")["eligible"] is True
    assert store.check_refund("QB-1014", "H-302", "expired")["eligible"] is False
    assert store.check_refund("QB-1008", "E-403", "expired")["eligible"] is False


def test_R10b_not_working_rules(store: Store):
    assert store.check_refund("QB-1001", "F-102", "not_working")["eligible"] is False
    assert store.check_refund("QB-1001", "G-201", "not_working")["eligible"] is False
    assert store.check_refund("QB-1014", "H-302", "not_working")["eligible"] is False
    assert store.check_refund("QB-1008", "E-403", "not_working")["eligible"] is True


def test_R10c_changed_mind_rules(store: Store):
    assert store.check_refund("QB-1001", "F-102", "changed_mind")["eligible"] is False
    assert store.check_refund("QB-1001", "G-201", "changed_mind")["eligible"] is True
    assert store.check_refund("QB-1014", "H-302", "changed_mind")["eligible"] is True
    assert store.check_refund("QB-1008", "E-403", "changed_mind")["eligible"] is False


def test_R11a_fresh_day_1_is_eligible(store: Store):
    result = store.check_refund("QB-1001", "F-102", "damaged")
    assert result["eligible"] is True


def test_R11b_fresh_day_2_is_too_late():
    store = Store(data_dir="data", today="2026-12-22")
    result = store.check_refund("QB-1001", "F-102", "damaged")
    assert result["eligible"] is False
    assert result["amount"] == 0


def test_R11c_non_fresh_day_7_and_day_8():
    day_7 = Store(data_dir="data", today="2026-12-21")
    assert day_7.check_refund("QB-1003", "E-401", "damaged")["eligible"] is True
    day_8 = Store(data_dir="data", today="2026-12-22")
    result = day_8.check_refund("QB-1003", "E-401", "damaged")
    assert result["eligible"] is False


def test_R12a_amount_qty_times_price_excludes_delivery_fee(store: Store):
    check = store.check_refund("QB-1001", "F-102", "damaged")
    assert check["amount"] == 520
    issued = store.issue_refund("QB-1001", "F-102", "damaged")
    assert issued == {"ok": True, "refund_id": "RF-0001", "amount": 520}


def test_R13a_line_can_only_be_refunded_once(store: Store):
    assert store.issue_refund("QB-1001", "F-102", "damaged")["ok"] is True
    again = store.check_refund("QB-1001", "F-102", "damaged")
    assert again["eligible"] is False
    assert store.issue_refund("QB-1001", "F-102", "damaged")["ok"] is False


def test_R14a_issue_refund_sequential_ids(store: Store):
    first = store.issue_refund("QB-1001", "F-102", "damaged")
    second = store.issue_refund("QB-1001", "G-201", "changed_mind")
    assert first["refund_id"] == "RF-0001"
    assert second["refund_id"] == "RF-0002"
    refunds = store.list_refunds()
    assert len(refunds) == 2
    assert refunds[0] == {
        "refund_id": "RF-0001",
        "order_id": "QB-1001",
        "sku": "F-102",
        "reason": "damaged",
        "amount": 520,
    }


def test_R14b_refused_issue_does_not_consume_number(store: Store):
    refused = store.issue_refund("QB-1001", "E-401", "damaged")
    assert refused["ok"] is False and "error" in refused
    issued = store.issue_refund("QB-1001", "F-102", "damaged")
    assert issued["ok"] is True
    assert issued["refund_id"] == "RF-0001"


def test_G10a_issue_refund_rechecks_rules(store: Store):
    refused = store.issue_refund("QB-1001", "F-102", "stolen")
    assert refused["ok"] is False
    assert store.list_refunds() == []


def test_R15a_ticket_summary_length_validation(store: Store):
    assert store.create_ticket("", "other", "normal")["ok"] is False
    assert store.create_ticket("x" * 201, "other", "normal")["ok"] is False
    assert store.create_ticket("x" * 200, "other", "normal")["ok"] is True
    assert store.create_ticket("Phone issue", "other", "normal")["ok"] is True


def test_R15b_ticket_order_id_validation(store: Store):
    bad = store.create_ticket("Missing order", "order_status", "normal", "QB-9999")
    assert bad["ok"] is False
    assert store.create_ticket("No order", "other", "low")["ok"] is True
    good = store.create_ticket("Order issue", "order_status", "normal", "qb 1001")
    assert good["ok"] is True
    assert store.list_tickets()[1]["order_id"] == "QB-1001"


def test_R16a_ticket_category_priority_validation(store: Store):
    assert store.create_ticket("Bad cat", "bogus", "normal")["ok"] is False
    assert store.create_ticket("Bad pri", "other", "critical")["ok"] is False


def test_R17a_ticket_ids_sequential(store: Store):
    first = store.create_ticket("First", "other", "low")
    store.create_ticket("", "other", "low")
    second = store.create_ticket("Second", "complaint", "high")
    assert first["ticket_id"] == "T-0001"
    assert second["ticket_id"] == "T-0002"
    tickets = store.list_tickets()
    assert [t["ticket_id"] for t in tickets] == ["T-0001", "T-0002"]
    assert set(tickets[0]) == {
        "ticket_id",
        "summary",
        "category",
        "priority",
        "order_id",
    }


def test_R18a_stores_are_isolated():
    first = Store(data_dir="data", today=TODAY)
    second = Store(data_dir="data", today=TODAY)
    first.create_ticket("First ticket", "other", "low")
    first.issue_refund("QB-1001", "F-102", "damaged")
    assert second.list_tickets() == []
    assert second.list_refunds() == []
    second_ticket = second.create_ticket("Second ticket", "other", "low")
    second_refund = second.issue_refund("QB-1001", "F-102", "damaged")
    assert second_ticket["ticket_id"] == "T-0001"
    assert second_refund["refund_id"] == "RF-0001"
    assert len(first.list_tickets()) == 1
