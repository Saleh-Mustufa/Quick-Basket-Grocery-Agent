"""Demo staff/admin accounts for the local staff desk (D2, D7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_ACCOUNTS_PATH = "data/demo_accounts.json"


def load_demo_accounts(path: str = DEFAULT_ACCOUNTS_PATH) -> dict[str, list[dict[str, Any]]]:
    """Load the fake demo staff and admin accounts (D2, D7).

    Raises RuntimeError when the file is missing or malformed so login never
    pretends to succeed.
    """
    file_path = Path(path)
    if not file_path.exists():
        raise RuntimeError(
            f"Demo accounts file not found: {file_path}. Create data/demo_accounts.json."
        )
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Demo accounts file is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Demo accounts file must contain a JSON object.")
    accounts: dict[str, list[dict[str, Any]]] = {"staff": [], "admins": []}
    for group, role in (("staff", "staff"), ("admins", "admin")):
        entries = data.get(group, [])
        if not isinstance(entries, list):
            raise RuntimeError(f"Demo accounts '{group}' must be a list.")
        for entry in entries:
            if not isinstance(entry, dict):
                raise RuntimeError(f"Each demo account in '{group}' must be an object.")
            username = str(entry.get("username", "")).strip()
            password = str(entry.get("password", ""))
            if not username or not password:
                raise RuntimeError(
                    f"Each demo account in '{group}' needs a username and password."
                )
            accounts[group].append(
                {
                    "username": username,
                    "password": password,
                    "name": str(entry.get("name", username)).strip() or username,
                    "role": str(entry.get("role", role)),
                }
            )
    return accounts


def check_staff_login(
    accounts: dict[str, list[dict[str, Any]]], username: str, password: str
) -> dict[str, Any] | None:
    """Return {username, name, role} when a demo staff/admin matches (D2)."""
    if not isinstance(accounts, dict):
        return None
    candidate_user = str(username or "").strip()
    candidate_password = str(password or "")
    if not candidate_user:
        return None
    for group in ("staff", "admins"):
        for entry in accounts.get(group, []) or []:
            if (
                str(entry.get("username", "")) == candidate_user
                and str(entry.get("password", "")) == candidate_password
            ):
                return {
                    "username": candidate_user,
                    "name": str(entry.get("name", candidate_user)),
                    "role": str(entry.get("role", "staff" if group == "staff" else "admin")),
                }
    return None
