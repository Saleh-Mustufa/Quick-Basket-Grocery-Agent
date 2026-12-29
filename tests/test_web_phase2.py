"""Phase 2 Feature 7 customer web chat checks (W1-W8 static and served)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from copilot.api import create_app
from copilot.customer_agent import load_customers
from copilot.store import Store
from copilot.tickets import TicketDesk
from tests.fakes import ScriptedFakeChatModel


def _web_text(suffix: str) -> str:
    return (Path("web") / suffix).read_text(encoding="utf-8")


def test_W1_W2_W3_W4_W5_W6_W7_ui_markup_has_all_required_controls():
    html = _web_text("index.html")
    js = _web_text("app.js")
    assert 'id="login-form"' in html
    assert 'id="customer-id"' in html
    assert 'id="last4"' in html
    assert 'id="login-error"' in html
    assert "Wrong customer ID or digits" in js or "login-error" in js
    assert 'id="chat-form"' in html
    assert 'id="message-input"' in html
    assert 'id="send-btn"' in html
    assert "Send" in html
    assert 'id="typing"' in html
    assert "typing…" in html
    assert 'id="messages"' in html
    assert 'id="my-tickets-btn"' in html
    assert "My tickets" in html
    assert 'id="tickets-list"' in html
    assert "staff_reply" in js
    assert "sources" in js
    assert "source-chip" in js
    assert "ticket-card" in js
    assert "ticket_id" in js
    assert 'id="talk-person-btn"' in html
    assert "Talk to a person" in html
    assert 'id="new-chat-btn"' in html
    assert "New chat" in html
    assert 'id="logout-btn"' in html
    assert "Log out" in html
    assert 'name="viewport"' in html
    assert "width=device-width" in html
    # Safe DOM APIs only.
    assert "innerHTML" not in js
    assert "textContent" in js


def test_W8_web_files_have_no_secrets_external_urls_and_only_call_backend():
    files = [
        Path("web") / name
        for name in ("index.html", "app.js", "styles.css", "staff.html", "staff.js")
    ]
    for path in files:
        text = path.read_text(encoding="utf-8")
        for forbidden in (
            "AIza",
            "sk-",
            "eyJ",
            "API_KEY",
            "api_key",
            "QDRANT",
            "PINECONE",
            "GOOGLE_API_KEY",
            "OPENAI_API_KEY",
            "https://",
            "http://",
        ):
            assert forbidden not in text, f"{forbidden} in {path.name}"
        assert "innerHTML" not in text
    js = _web_text("app.js")
    assert 'fetch("/api/" + path' in js
    assert "/web/app.js" in _web_text("index.html")
    assert "/web/styles.css" in _web_text("index.html")
    assert "viewport" in _web_text("index.html")


def test_web_chat_is_served_by_the_backend_and_works_mobile(store, desk, log_path):
    fake = ScriptedFakeChatModel(script=["Hello from web backend."])
    app = create_app(
        model=fake,
        store=store,
        desk=desk,
        search=None,
        customers=load_customers(),
        log_path=str(log_path),
    )
    with TestClient(app) as client:
        index = client.get("/web/")
        assert index.status_code == 200
        assert "text/html" in index.headers["content-type"]
        assert "QuickBasket Chat" in index.text
        assert 'id="login-form"' in index.text
        app_js = client.get("/web/app.js")
        assert app_js.status_code == 200
        assert 'fetch("/api/" + path' in app_js.text
        styles = client.get("/web/styles.css")
        assert styles.status_code == 200
        assert "100dvh" in styles.text
        staff_page = client.get("/web/staff.html")
        assert staff_page.status_code == 200
        assert "Staff desk" in staff_page.text
        # The existing Phase 1 staff console is still served at /.
        console = client.get("/")
        assert console.status_code == 200
        assert "QuickBasket Support Copilot" in console.text


def test_web_login_and_chat_flow_through_api(store, desk, log_path):
    fake = ScriptedFakeChatModel(
        script=[
            "I could not find that answer. I can create a ticket for our team.",
            "Connecting you to a person.",
        ]
    )
    app = create_app(
        model=fake,
        store=store,
        desk=desk,
        search=None,
        customers=load_customers(),
        log_path=str(log_path),
    )
    with TestClient(app) as client:
        wrong = client.post("/api/login", json={"customer_id": "C-101", "last4": "0000"})
        assert wrong.status_code == 401
        assert wrong.json()["detail"] == "Wrong customer ID or digits."
        login = client.post(
            "/api/login", json={"customer_id": "C-101", "last4": "4567"}
        )
        assert login.status_code == 200
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        answer = client.post(
            "/api/chat",
            headers=headers,
            json={"chat_id": "web-chat-1", "message": "Do you have a shop in Lahore?"},
        )
        assert answer.status_code == 200
        assert "not find" in answer.json()["reply"].lower()
        person = client.post(
            "/api/chat",
            headers=headers,
            json={"chat_id": "web-chat-1", "message": "I want to talk to a person"},
        )
        assert person.status_code == 200
        ticket = person.json()["ticket"]
        assert ticket["ticket_id"] == "T-0001"
        my_tickets = client.get("/api/tickets", headers=headers)
        assert my_tickets.status_code == 200
        assert my_tickets.json()["tickets"][0]["ticket_id"] == "T-0001"
        assert desk.get("T-0001")["reason"] == "asked_for_human"
        assert client.post("/api/logout", headers=headers).json() == {"ok": True}
