"""Phase 2 Feature 5 backend tests (A1-A12, G15-G17, T9/T10, D2-D4)."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from copilot.api import create_app
from copilot.customer_agent import load_customers
from copilot.logs import read_logs
from copilot.middleware import REFUND_LIMIT_REPLY
from tests.fakes import ScriptedFakeChatModel


def _make_app(
    fake,
    store,
    desk,
    log_path,
    search=None,
    max_messages=None,
    frontend_origin="http://localhost:3000",
):
    return create_app(
        model=fake,
        store=store,
        desk=desk,
        search=search,
        customers=load_customers(),
        log_path=str(log_path),
        frontend_origin=frontend_origin,
        max_messages=max_messages,
    )


def _login(client: TestClient, customer_id="C-101", last4="4567") -> str:
    response = client.post(
        "/api/login", json={"customer_id": customer_id, "last4": last4}
    )
    assert response.status_code == 200, response.text
    return response.json()["token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_A8_A2_health_login_logout_chat_tickets_and_token_rules(store, desk, log_path):
    fake = ScriptedFakeChatModel(script=["Hello there!"])
    app = _make_app(fake, store, desk, log_path)
    with TestClient(app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        first = client.post("/api/login", json={"customer_id": "C-101", "last4": "4567"})
        second = client.post("/api/login", json={"customer_id": "C-101", "last4": "4567"})
        assert first.status_code == 200
        assert second.status_code == 200
        data = first.json()
        assert set(data) == {"token", "customer_id", "name"}
        assert data["customer_id"] == "C-101"
        assert data["name"] == "Ayesha Siddiqui"
        assert len(data["token"]) >= 32
        assert data["token"] != second.json()["token"]
        token = data["token"]
        me = client.get("/api/me", headers=_auth(token))
        assert me.status_code == 200
        assert me.json() == {"role": "customer", "id": "C-101", "name": "Ayesha Siddiqui"}
        tickets = client.get("/api/tickets", headers=_auth(token))
        assert tickets.status_code == 200
        assert tickets.json() == {"tickets": []}
        chat = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-1", "message": "hello"},
        )
        assert chat.status_code == 200
        assert chat.json() == {
            "chat_id": "chat-1",
            "reply": "Hello there!",
            "sources": [],
            "ticket": None,
        }
        logout = client.post("/api/logout", headers=_auth(token))
        assert logout.status_code == 200
        assert logout.json() == {"ok": True}
        assert client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-1", "message": "again"},
        ).status_code == 401
        assert client.get("/api/tickets", headers=_auth(token)).status_code == 401


def test_A1_wrong_login_same_message_for_bad_digits_and_unknown_id(store, desk, log_path):
    app = _make_app(ScriptedFakeChatModel(script=[]), store, desk, log_path)
    with TestClient(app) as client:
        wrong_digits = client.post(
            "/api/login", json={"customer_id": "C-101", "last4": "0000"}
        )
        unknown_id = client.post(
            "/api/login", json={"customer_id": "C-999", "last4": "4567"}
        )
        assert wrong_digits.status_code == 401
        assert unknown_id.status_code == 401
        assert wrong_digits.json()["detail"] == "Wrong customer ID or digits."
        assert unknown_id.json()["detail"] == wrong_digits.json()["detail"]
    records = read_logs(log_path)
    failed = [r for r in records if r["event"] == "login"]
    assert len(failed) == 2
    assert all(r["level"] == "WARNING" and r["ok"] is False for r in failed)
    assert {r["customer_id"] for r in failed} == {"C-101", "C-999"}


def test_A10_no_or_bad_token_401_and_cors_origin_policy(store, desk, log_path):
    app = _make_app(ScriptedFakeChatModel(script=[]), store, desk, log_path)
    with TestClient(app) as client:
        for method, path, body in (
            ("post", "/api/chat", {"chat_id": "x", "message": "hi"}),
            ("get", "/api/tickets", None),
            ("post", "/api/logout", None),
            ("get", "/api/me", None),
        ):
            kwargs = {"headers": {}} if body is None else {"headers": {}, "json": body}
            response = getattr(client, method)(path, **kwargs)
            assert response.status_code == 401, path
            bad = getattr(client, method)(
                path,
                headers={"Authorization": "Bearer not-a-real-token"},
                **({"json": body} if body is not None else {}),
            )
            assert bad.status_code == 401, path
        allowed = client.get("/api/health", headers={"Origin": "http://localhost:3000"})
        assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"
        denied = client.get("/api/health", headers={"Origin": "http://evil.example"})
        assert denied.headers.get("access-control-allow-origin") is None


def test_A9_A12_chat_sources_and_logs_have_customer_id_never_token(
    store, desk, log_path, fake_search
):
    fake = ScriptedFakeChatModel(
        script=[
            {"tool": "search_help", "args": {"query": "Can I pay with card?"}},
            "You can pay by card. From: Payment methods › Card on delivery",
        ]
    )
    app = _make_app(fake, store, desk, log_path, search=fake_search)
    with TestClient(app) as client:
        token = _login(client)
        response = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-1", "message": "Can I pay with card?"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["chat_id"] == "chat-1"
        assert "From: Payment methods" in data["reply"]
        assert data["sources"] == ["Payment methods › Card on delivery"]
        assert data["ticket"] is None
        assert client.post("/api/logout", headers=_auth(token)).status_code == 200
    log_text = log_path.read_text(encoding="utf-8")
    assert token not in log_text
    records = read_logs(log_path)
    login_records = [r for r in records if r["event"] == "login"]
    assert login_records and login_records[0]["level"] == "INFO"
    assert login_records[0]["customer_id"] == "C-101"
    assert login_records[0]["ok"] is True
    chat_lines = [r for r in records if r.get("thread_id") == "C-101:chat-1"]
    assert chat_lines
    assert all(r.get("customer_id") == "C-101" for r in chat_lines)
    assert token not in json.dumps(records)


def test_T9_handover_detected_before_agent_suffix_and_reasons(store, desk, log_path):
    fake = ScriptedFakeChatModel(
        script=[
            "Connecting you to a person.",
            "That sounds dangerous, I am alerting our team.",
            "I will pass this to our team.",
        ]
    )
    app = _make_app(fake, store, desk, log_path)
    with TestClient(app) as client:
        token = _login(client)
        person = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-1", "message": "I want to talk to a person"},
        )
        assert person.status_code == 200
        pdata = person.json()
        assert pdata["ticket"] == {"ticket_id": "T-0001", "status": "open"}
        assert "T-0001" in pdata["reply"]
        assert "open" in pdata["reply"]
        assert "Our team replies within 24 hours." in pdata["reply"]
        assert pdata["reply"].rstrip().endswith("Our team replies within 24 hours.")
        assert desk.get("T-0001")["reason"] == "asked_for_human"
        assert desk.get("T-0001")["priority"] == "normal"

        safety = client.post(
            "/api/chat",
            headers=_auth(token),
            json={
                "chat_id": "chat-2",
                "message": "The kettle gave a shock and smoke came out",
            },
        )
        assert safety.json()["ticket"]["ticket_id"] == "T-0002"
        assert desk.get("T-0002")["reason"] == "safety"
        assert desk.get("T-0002")["priority"] == "urgent"

        legal = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-3", "message": "I will complain to a lawyer"},
        )
        assert legal.json()["ticket"]["ticket_id"] == "T-0003"
        assert desk.get("T-0003")["reason"] == "legal"
        assert desk.get("T-0003")["priority"] == "high"
        assert fake.call_count == 3
    events = [r["event"] for r in read_logs(log_path)]
    assert "ticket_created" in events
    assert "escalated" in events


def test_T7_second_talk_to_person_reuses_open_ticket_with_note(store, desk, log_path):
    fake = ScriptedFakeChatModel(script=["Connecting you.", "Still connecting you."])
    app = _make_app(fake, store, desk, log_path)
    with TestClient(app) as client:
        token = _login(client)
        first = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-1", "message": "I want to talk to a person"},
        )
        second = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-2", "message": "Please connect me to a human"},
        )
        assert first.json()["ticket"]["ticket_id"] == "T-0001"
        assert second.json()["ticket"]["ticket_id"] == "T-0001"
        assert len(desk.all_tickets()) == 1
        assert "again" in desk.get("T-0001")["internal_note"].lower()


def test_G15_twenty_messages_allowed_21st_429_and_window_resets(store, desk, log_path):
    fake = ScriptedFakeChatModel(script=["ok"] * 25)
    app = _make_app(fake, store, desk, log_path)
    clock = [1000.0]
    app.state.clock = lambda: clock[0]
    with TestClient(app) as client:
        token = _login(client)
        for index in range(20):
            response = client.post(
                "/api/chat",
                headers=_auth(token),
                json={"chat_id": "chat-rate", "message": f"message {index}"},
            )
            assert response.status_code == 200, index
        blocked = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-rate", "message": "message 21"},
        )
        assert blocked.status_code == 429
        assert "too many messages" in blocked.json()["detail"].lower()
        clock[0] += 601
        allowed_again = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-rate", "message": "after window"},
        )
        assert allowed_again.status_code == 200
        assert client.get("/api/health").status_code == 200
    records = read_logs(log_path)
    limited = [r for r in records if r["event"] == "rate_limited"]
    assert len(limited) == 1
    assert limited[0]["level"] == "WARNING"
    assert limited[0]["customer_id"] == "C-101"


def test_G16_fifth_wrong_login_locks_id_for_10_minutes_then_unlocks(
    store, desk, log_path
):
    app = _make_app(ScriptedFakeChatModel(script=[]), store, desk, log_path)
    clock = [2000.0]
    app.state.clock = lambda: clock[0]
    with TestClient(app) as client:
        for attempt in range(4):
            response = client.post(
                "/api/login", json={"customer_id": "C-101", "last4": "0000"}
            )
            assert response.status_code == 401, attempt
        fifth = client.post(
            "/api/login", json={"customer_id": "C-101", "last4": "0000"}
        )
        assert fifth.status_code == 401
        locked = client.post(
            "/api/login", json={"customer_id": "C-101", "last4": "4567"}
        )
        assert locked.status_code == 429
        other = client.post(
            "/api/login", json={"customer_id": "C-103", "last4": "6789"}
        )
        assert other.status_code == 200
        clock[0] += 601
        unlocked = client.post(
            "/api/login", json={"customer_id": "C-101", "last4": "4567"}
        )
        assert unlocked.status_code == 200
    records = read_logs(log_path)
    lock_attempt = [r for r in records if r["event"] == "login" and r["ok"] is False]
    assert len(lock_attempt) >= 5
    assert all(r["level"] == "WARNING" for r in lock_attempt)


def test_G17_third_request_refund_in_one_chat_is_blocked(store, desk, log_path):
    fake = ScriptedFakeChatModel(
        script=[
            {
                "tool": "request_refund",
                "args": {"order_id": "QB-1001", "sku": "F-102", "reason": "damaged"},
            },
            "Refund RF-0001 paid.",
            {
                "tool": "request_refund",
                "args": {"order_id": "QB-1001", "sku": "G-201", "reason": "changed_mind"},
            },
            "A refund ticket was created.",
            {
                "tool": "request_refund",
                "args": {"order_id": "QB-1001", "sku": "F-102", "reason": "damaged"},
            },
        ]
    )
    app = _make_app(fake, store, desk, log_path)
    with TestClient(app) as client:
        token = _login(client)
        first = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-refunds", "message": "refund my milk"},
        )
        assert first.status_code == 200
        assert len(store.list_refunds()) == 1
        assert store.list_refunds()[0]["amount"] == 520
        second = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-refunds", "message": "refund my rice"},
        )
        assert second.status_code == 200
        assert second.json()["ticket"]["ticket_id"] == "T-0001"
        assert len(store.list_refunds()) == 1
        third = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-refunds", "message": "refund my milk again"},
        )
        assert third.status_code == 200
        assert third.json()["reply"] == REFUND_LIMIT_REPLY
        assert len(store.list_refunds()) == 1
        assert len(desk.all_tickets()) == 1
    tool_calls = [
        r for r in read_logs(log_path)
        if r["event"] == "tool_call" and r.get("tool") == "request_refund"
    ]
    assert len(tool_calls) == 2


def test_A11_agent_failure_returns_apology_ticket_and_never_crashes(
    store, desk, log_path, monkeypatch
):
    import copilot.api as api_module

    def broken_agent(app):
        raise RuntimeError("model is down")

    monkeypatch.setattr(api_module, "_ensure_customer_agent", broken_agent)
    app = _make_app(ScriptedFakeChatModel(script=[]), store, desk, log_path)
    with TestClient(app) as client:
        token = _login(client)
        response = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-err", "message": "hello"},
        )
        assert response.status_code == 200
        data = response.json()
        assert "Sorry" in data["reply"]
        assert "ticket" in data["reply"].lower()
        assert data["ticket"]["ticket_id"] == "T-0001"
        assert desk.get("T-0001")["reason"] == "tool_error"
        assert client.get("/api/health").status_code == 200
    errors = [r for r in read_logs(log_path) if r["event"] == "error"]
    assert errors and errors[0]["level"] == "ERROR"
    assert errors[0]["customer_id"] == "C-101"


def test_A11_tool_error_becomes_apology_not_crash(store, desk, log_path, monkeypatch):
    def broken_get_order(order_id):
        raise RuntimeError("store unavailable")

    monkeypatch.setattr(store, "get_order", broken_get_order)
    fake = ScriptedFakeChatModel(
        script=[
            {"tool": "get_order", "args": {"order_id": "QB-1001"}},
            "Sorry, I could not check that. Should I create a ticket?",
        ]
    )
    app = _make_app(fake, store, desk, log_path)
    with TestClient(app) as client:
        token = _login(client)
        response = client.post(
            "/api/chat",
            headers=_auth(token),
            json={"chat_id": "chat-tool-err", "message": "check QB-1001"},
        )
        assert response.status_code == 200
        data = response.json()
        assert "Sorry" in data["reply"]
        assert "ticket" in data["reply"].lower()
        assert client.get("/api/health").status_code == 200
    errors = [r for r in read_logs(log_path) if r["event"] == "error"]
    assert any(r.get("where") == "tool:get_order" for r in errors)


def test_T10_tickets_endpoint_only_own_safe_fields(store, desk, log_path):
    mine = desk.create("C-101", "not_found", "C-101 question")["ticket_id"]
    desk.add_note(mine, "internal note only staff")
    desk.reply(mine, "Here is the answer.")
    other = desk.create("C-103", "not_found", "C-103 question")["ticket_id"]
    app = _make_app(ScriptedFakeChatModel(script=[]), store, desk, log_path)
    with TestClient(app) as client:
        c101_token = _login(client, "C-101", "4567")
        response = client.get("/api/tickets", headers=_auth(c101_token))
        assert response.status_code == 200
        tickets = response.json()["tickets"]
        assert len(tickets) == 1
        assert tickets[0] == {
            "ticket_id": mine,
            "status": "waiting_on_customer",
            "summary": "C-101 question",
            "order_id": None,
            "staff_reply": "Here is the answer.",
        }
        assert "internal note only staff" not in response.text
        c103_token = _login(client, "C-103", "6789")
        other_list = client.get("/api/tickets", headers=_auth(c103_token)).json()
        assert [t["ticket_id"] for t in other_list["tickets"]] == [other]
        assert mine not in other_list["tickets"]


def test_D2_D3_D4_staff_admin_login_desk_endpoints_and_role_separation(
    store, desk, log_path
):
    desk.create("C-101", "not_found", "Normal ticket")
    urgent_id = desk.create("C-103", "safety", "Urgent shock")["ticket_id"]
    refund_ticket = desk.create(
        "C-103",
        "refund_review",
        "Kettle not working",
        category="refund",
        order_id="QB-1003",
        refund={"sku": "E-401", "amount": 6500, "refund_reason": "not_working"},
    )["ticket_id"]
    reject_ticket = desk.create(
        "C-101",
        "refund_review",
        "Milk refund review",
        category="refund",
        order_id="QB-1001",
        refund={"sku": "F-102", "amount": 520, "refund_reason": "damaged"},
    )["ticket_id"]
    app = _make_app(ScriptedFakeChatModel(script=[]), store, desk, log_path)
    with TestClient(app) as client:
        staff_login = client.post(
            "/api/staff/login", json={"username": "staff1", "password": "staff123"}
        )
        assert staff_login.status_code == 200
        staff_data = staff_login.json()
        assert staff_data["role"] == "staff"
        assert staff_data["username"] == "staff1"
        assert len(staff_data["token"]) >= 32
        staff_headers = _auth(staff_data["token"])

        admin_login = client.post(
            "/api/staff/login", json={"username": "admin", "password": "admin123"}
        )
        assert admin_login.status_code == 200
        assert admin_login.json()["role"] == "admin"
        admin_headers = _auth(admin_login.json()["token"])

        wrong = client.post(
            "/api/staff/login", json={"username": "staff1", "password": "nope"}
        )
        assert wrong.status_code == 401

        customer_token = _login(client)
        assert client.get(
            "/api/staff/tickets", headers=_auth(customer_token)
        ).status_code == 403
        assert client.get("/api/staff/tickets").status_code == 401
        assert client.get(
            "/api/admin/overview", headers=staff_headers
        ).status_code == 403
        assert client.get(
            "/api/admin/overview", headers=_auth(customer_token)
        ).status_code == 403

        listing = client.get("/api/staff/tickets", headers=staff_headers)
        assert listing.status_code == 200
        tickets = listing.json()["tickets"]
        assert tickets[0]["ticket_id"] == urgent_id  # urgent first
        assert all(t["status"] not in ("resolved", "closed") for t in tickets)

        detail = client.get(f"/api/staff/tickets/{urgent_id}", headers=staff_headers)
        assert detail.status_code == 200
        assert detail.json()["ticket_id"] == urgent_id
        assert client.get("/api/staff/tickets/T-9999", headers=staff_headers).status_code == 404

        reply = client.post(
            f"/api/staff/tickets/{urgent_id}/reply",
            headers=staff_headers,
            json={"text": "We are on it"},
        )
        assert reply.status_code == 200
        assert reply.json()["ok"] is True
        assert desk.get(urgent_id)["status"] == "waiting_on_customer"

        status_change = client.post(
            f"/api/staff/tickets/{urgent_id}/status",
            headers=staff_headers,
            json={"status": "in_progress"},
        )
        assert status_change.status_code == 200
        assert status_change.json()["ok"] is True
        bad_change = client.post(
            f"/api/staff/tickets/{urgent_id}/status",
            headers=staff_headers,
            json={"status": "open"},
        )
        assert bad_change.status_code == 200
        assert bad_change.json()["ok"] is False

        approve = client.post(
            f"/api/staff/tickets/{refund_ticket}/approve", headers=staff_headers
        )
        assert approve.status_code == 200
        assert approve.json() == {"ok": True, "refund_id": "RF-0001", "amount": 6500}
        assert desk.get(refund_ticket)["status"] == "resolved"
        assert len(store.list_refunds()) == 1

        reject = client.post(
            f"/api/staff/tickets/{reject_ticket}/reject",
            headers=staff_headers,
            json={"reason": "Already refunded?"},
        )
        assert reject.status_code == 200
        assert reject.json()["ok"] is True
        assert desk.get(reject_ticket)["status"] == "resolved"
        assert desk.get(reject_ticket)["staff_reply"] == "Already refunded?"
        assert len(store.list_refunds()) == 1

        overview = client.get("/api/admin/overview", headers=admin_headers)
        assert overview.status_code == 200
        overview_data = overview.json()
        assert "counts" in overview_data
        assert "tickets" in overview_data
        assert overview_data["accounts"]["staff"]
        assert overview_data["accounts"]["admins"]
        assert "password" not in json.dumps(overview_data).lower()
        assert "staff123" not in json.dumps(overview_data)
        assert "admin123" not in json.dumps(overview_data)
        # Admin can also use staff endpoints.
        assert client.get("/api/staff/tickets", headers=admin_headers).status_code == 200
