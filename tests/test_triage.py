"""Ticket triage bonus tests R19-R23."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from copilot import cli
from copilot.triage import (
    LEGAL_WORDS,
    SAFETY_WORDS,
    TicketTriage,
    apply_priority_rules,
    triage_message,
)
from tests.fakes import ScriptedFakeChatModel


def _triage(**overrides) -> TicketTriage:
    values = {
        "category": "other",
        "priority": "normal",
        "language": "english",
        "order_id": None,
        "summary": "A short summary",
        "needs_human": False,
    }
    values.update(overrides)
    return TicketTriage(**values)


def test_R19a_ticket_triage_has_exact_fields_and_allowed_values():
    assert list(TicketTriage.model_fields) == [
        "category",
        "priority",
        "language",
        "order_id",
        "summary",
        "needs_human",
    ]
    for category in (
        "order_status",
        "refund",
        "delivery_problem",
        "product_question",
        "complaint",
        "other",
    ):
        assert _triage(category=category).category == category
    for priority in ("low", "normal", "high", "urgent"):
        assert _triage(priority=priority).priority == priority
    for language in ("english", "urdu", "roman_urdu", "mixed"):
        assert _triage(language=language).language == language
    assert _triage().order_id is None
    with pytest.raises(ValidationError):
        TicketTriage(
            category="bogus",
            priority="normal",
            language="english",
            summary="s",
            needs_human=False,
        )
    with pytest.raises(ValidationError):
        TicketTriage(
            category="other",
            priority="critical",
            language="english",
            summary="s",
            needs_human=False,
        )
    with pytest.raises(ValidationError):
        TicketTriage(
            category="other",
            priority="normal",
            language="spanish",
            summary="s",
            needs_human=False,
        )


def test_R19b_triage_message_calls_structured_output_once_and_returns_shape():
    fake = ScriptedFakeChatModel(
        structured_script=[
            {
                "category": "order_status",
                "priority": "normal",
                "language": "roman_urdu",
                "order_id": None,
                "summary": "Order qb 1001 is late\nplease check it",
                "needs_human": False,
            }
        ]
    )
    result = triage_message("my order qb 1001 is late", fake)
    assert isinstance(result, TicketTriage)
    assert fake.structured_call_count == 1
    assert len(fake.structured_inputs) == 1
    assert "my order qb 1001 is late" in str(fake.structured_inputs[0])
    assert result.category == "order_status"
    assert result.priority == "normal"
    assert result.language == "roman_urdu"
    assert result.order_id == "QB-1001"
    assert result.needs_human is False
    assert "\n" not in result.summary
    assert result.summary == "Order qb 1001 is late please check it"


def test_R20a_order_id_recovered_from_message_and_normalized():
    base = _triage(order_id=None)
    result = apply_priority_rules(base, "my order qb 1001 is late")
    assert result.order_id == "QB-1001"
    result2 = apply_priority_rules(_triage(order_id="qb-1009"), "no id here")
    assert result2.order_id == "QB-1009"
    result3 = apply_priority_rules(_triage(order_id="not-an-id"), "still no id")
    assert result3.order_id is None
    result4 = apply_priority_rules(_triage(order_id=None), "please check #QB-1009 now")
    assert result4.order_id == "QB-1009"
    result5 = apply_priority_rules(_triage(order_id="qb 1002"), "no id")
    assert result5.order_id == "QB-1002"


def test_R21a_safety_words_force_urgent_and_needs_human():
    for word in SAFETY_WORDS:
        base = _triage(priority="low", needs_human=False)
        result = apply_priority_rules(base, f"There is {word.upper()} at home")
        assert result.priority == "urgent", word
        assert result.needs_human is True, word
        assert base.priority == "low"
        assert base.needs_human is False


def test_R21b_safety_words_match_whole_words_only():
    base = _triage(priority="normal", needs_human=False)
    result = apply_priority_rules(
        base, "There is a firefighter with sparkling water and burning papers"
    )
    assert result.priority == "normal"
    assert result.needs_human is False
    match = apply_priority_rules(base, "Mujhe bimaar lag raha hai!")
    assert match.priority == "urgent"
    assert match.needs_human is True


def test_R22a_legal_words_force_at_least_high_and_needs_human():
    for word in LEGAL_WORDS:
        base = _triage(priority="low", needs_human=False)
        result = apply_priority_rules(base, f"I will contact my {word.upper()} now")
        assert result.priority == "high", word
        assert result.needs_human is True, word
    urgent = _triage(priority="urgent", needs_human=True)
    assert apply_priority_rules(urgent, "my lawyer called").priority == "urgent"
    phrase = apply_priority_rules(
        _triage(priority="normal"), "I will post on social   media today"
    )
    assert phrase.priority == "high"
    assert phrase.needs_human is True


def test_R22b_legal_words_match_whole_words_only():
    result = apply_priority_rules(
        _triage(priority="low"), "This is illegal and a courtroom drama"
    )
    assert result.priority == "low"
    assert result.needs_human is False


def test_R23a_summary_is_one_line_and_at_most_120_chars():
    base = _triage(summary="  hello\n\n   world\t again  ")
    result = apply_priority_rules(base, "nothing special")
    assert result.summary == "hello world again"
    long_result = apply_priority_rules(_triage(summary="a" * 200), "nothing")
    assert len(long_result.summary) == 120
    assert "\n" not in long_result.summary


def test_R23b_triage_message_applies_rules_to_model_output():
    fake = ScriptedFakeChatModel(
        structured_script=[
            _triage(
                category="complaint",
                priority="low",
                language="mixed",
                order_id=None,
                summary="Customer is upset " * 20,
                needs_human=False,
            )
        ]
    )
    result = triage_message(
        "I will call my lawyer about order #QB-1002 and my child is bimaar",
        fake,
    )
    assert result.category == "complaint"
    assert result.language == "mixed"
    assert result.priority == "urgent"
    assert result.needs_human is True
    assert result.order_id == "QB-1002"
    assert len(result.summary) <= 120


def test_R20b_apply_priority_rules_does_not_mutate_input():
    base = _triage(order_id=None, priority="low", needs_human=False, summary="old")
    result = apply_priority_rules(base, "fire lawyer qb 1001 " + "x" * 200)
    assert result is not base
    assert base.order_id is None
    assert base.priority == "low"
    assert base.needs_human is False
    assert base.summary == "old"


def test_R19c_cli_triage_command_prints_valid_shape(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    fake = ScriptedFakeChatModel(
        structured_script=[
            _triage(
                category="order_status",
                priority="normal",
                language="roman_urdu",
                order_id=None,
                summary="Order is late",
                needs_human=False,
            )
        ]
    )
    monkeypatch.setattr(cli, "get_model", lambda: fake)
    code = cli.main(["triage", "my order qb 1001 is late"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert set(payload) == {
        "category",
        "priority",
        "language",
        "order_id",
        "summary",
        "needs_human",
    }
    assert payload["order_id"] == "QB-1001"
    assert payload["category"] == "order_status"
    assert fake.structured_call_count == 1
