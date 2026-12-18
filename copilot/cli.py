"""Staff terminal CLI: chat, logs and triage commands (R27, L7-L8)."""

from __future__ import annotations

import argparse
import json
import uuid
from typing import Any, Callable

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from copilot.agent import (
    approval_details,
    build_agent,
    extract_interrupt,
    final_reply,
)
from copilot.config import get_model
from copilot.logs import read_logs, summarize_logs
from copilot.safety import mask_pii
from copilot.store import Store
from copilot.triage import triage_message

DEFAULT_LOG_PATH = "logs/copilot.jsonl"
SUMMARY_KEYS = (
    "messages_in",
    "messages_out",
    "tool_calls",
    "tool_errors",
    "blocked",
    "refunds_approved",
    "refunds_rejected",
    "errors",
)


class ToolStepCallback(BaseCallbackHandler):
    """Print each tool name while the agent is working."""

    def __init__(self, output_func: Callable[[str], Any]) -> None:
        super().__init__()
        self.output_func = output_func

    def on_tool_start(
        self,
        serialized: dict[str, Any] | None,
        input_str: str,
        **kwargs: Any,
    ) -> Any:
        name = (serialized or {}).get("name") or kwargs.get("name") or "tool"
        safe_args = mask_pii(str(input_str))[:200]
        self.output_func(f"[tool] {name} {safe_args}")


def _prompt_approvals(
    store: Store,
    interrupt_value: dict[str, Any],
    input_func: Callable[[str], str],
    output_func: Callable[[str], Any],
) -> list[dict[str, Any]]:
    details = approval_details(store, interrupt_value)
    decisions: list[dict[str, Any]] = []
    for request in details["requests"]:
        output_func(
            "Refund approval needed: "
            f"order {request['order_id']}, SKU {request['sku']}, "
            f"reason {request['reason']}, amount Rs {request['amount']}."
        )
        answer = ""
        while answer not in ("y", "yes", "n", "no"):
            try:
                answer = input_func("Approve this refund? (y/n): ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = "n"
        if answer in ("y", "yes"):
            decisions.append({"type": "approve"})
        else:
            reason = ""
            while not reason.strip():
                try:
                    reason = input_func("Reason for rejection: ").strip()
                except (EOFError, KeyboardInterrupt):
                    reason = "Rejected by staff"
            decisions.append({"type": "reject", "message": reason})
    return decisions


def run_chat(
    model: Any,
    store: Store | None = None,
    log_path: str = DEFAULT_LOG_PATH,
    input_func: Callable[[str], str] | None = None,
    output_func: Callable[[str], Any] | None = None,
) -> None:
    """Run the interactive staff chat loop (R27, G8)."""
    if input_func is None:
        input_func = input
    if output_func is None:
        output_func = print
    if store is None:
        store = Store()
    agent = build_agent(
        model,
        store,
        checkpointer=InMemorySaver(),
        log_path=log_path,
    )
    thread_id = str(uuid.uuid4())
    output_func("Chat started. Type 'new' for a new chat or 'exit' to quit.")
    while True:
        try:
            line = input_func("You: ")
        except (EOFError, KeyboardInterrupt):
            output_func("")
            break
        command = line.strip().lower()
        if command == "exit":
            break
        if command == "new":
            thread_id = str(uuid.uuid4())
            output_func("Started a new chat.")
            continue
        callback = ToolStepCallback(output_func)
        config = {
            "configurable": {"thread_id": thread_id},
            "callbacks": [callback],
            "run_name": "quickbasket-chat",
            "tags": ["chat"],
            "metadata": {"thread_id": thread_id},
        }
        result = agent.invoke(
            {"messages": [HumanMessage(content=line)]},
            config=config,
        )
        while True:
            interrupt_value = extract_interrupt(result)
            if not interrupt_value:
                break
            decisions = _prompt_approvals(
                store, interrupt_value, input_func, output_func
            )
            if not decisions:
                break
            resume_config = {
                "configurable": {"thread_id": thread_id},
                "callbacks": [callback],
                "run_name": "quickbasket-chat",
                "tags": ["chat"],
                "metadata": {"thread_id": thread_id},
            }
            result = agent.invoke(
                Command(resume={"decisions": decisions}),
                config=resume_config,
            )
        output_func(f"Copilot: {final_reply(result)}")


def format_log_line(record: dict[str, Any]) -> str:
    """Format one log record as an easy-to-read line."""
    parts = [
        f"{record.get('time', '')} [{record.get('level', '')}] "
        f"{record.get('event', '')}"
    ]
    for key, value in record.items():
        if key in ("time", "level", "event"):
            continue
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        parts.append(f"{key}={value}")
    return " | ".join(parts)


def print_logs(
    log_path: str = DEFAULT_LOG_PATH,
    last: int | None = None,
    output_func: Callable[[str], Any] | None = None,
) -> None:
    """Print the log summary and optionally the last N readable log lines."""
    if output_func is None:
        output_func = print
    summary = summarize_logs(log_path)
    output_func("Log summary:")
    for key in SUMMARY_KEYS:
        output_func(f"{key}: {summary[key]}")
    if last is not None:
        records = read_logs(log_path, last=last)
        output_func(f"Last {len(records)} log lines:")
        for record in records:
            output_func(format_log_line(record))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="copilot", description="QuickBasket Support Copilot CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("chat", help="start the staff support chat")
    logs_parser = subparsers.add_parser("logs", help="show the log summary or recent lines")
    logs_parser.add_argument("--last", type=int, default=None, help="show the last N log lines")
    triage_parser = subparsers.add_parser("triage", help="classify one customer message")
    triage_parser.add_argument("message", help="customer message to triage")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "chat":
        try:
            model = get_model()
        except RuntimeError as exc:
            print(f"Configuration error: {exc}")
            return 1
        run_chat(model)
        return 0
    if args.command == "logs":
        print_logs(DEFAULT_LOG_PATH, last=args.last)
        return 0
    if args.command == "triage":
        try:
            model = get_model()
        except RuntimeError as exc:
            print(f"Configuration error: {exc}")
            return 1
        result = triage_message(args.message, model)
        print(json.dumps(result.model_dump(), ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
