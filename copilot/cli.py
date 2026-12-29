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
from copilot.config import (
    db_path,
    get_embeddings,
    get_model,
    get_vector_client,
    pinecone_index,
    pinecone_namespace,
)
from copilot.knowledge import build_index
from copilot.logs import read_logs, summarize_logs
from copilot.safety import mask_pii
from copilot.store import Store
from copilot.tickets import (
    TicketDesk,
    approve_refund_ticket,
    reject_refund_ticket,
)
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


def rebuild_index(
    vector_client: Any = None,
    embeddings: Any = None,
    index_name: str | None = None,
    namespace: str | None = None,
    folder: str = "data/help",
    output_func: Callable[[str], Any] | None = None,
    collection: str | None = None,
) -> int:
    """Rebuild the help center index and print the page and chunk counts (K5)."""
    if output_func is None:
        output_func = print
    try:
        client = vector_client if vector_client is not None else get_vector_client()
        embedder = embeddings if embeddings is not None else get_embeddings()
        name = index_name or collection or pinecone_index()
        ns = namespace or pinecone_namespace()
        counts = build_index(
            client, embedder, index_name=name, namespace=ns, folder=folder
        )
    except Exception as exc:  # noqa: BLE001
        output_func(f"Could not rebuild the help index: {exc}")
        return 1
    output_func(f"Pages: {counts['pages']}")
    output_func(f"Chunks: {counts['chunks']}")
    return 0


def _open_staff_desk(log_path: str = DEFAULT_LOG_PATH) -> TicketDesk:
    return TicketDesk(db_path(), log_path=log_path)


def staff_list_tickets(
    desk: TicketDesk, output_func: Callable[[str], Any] | None = None
) -> int:
    """List open tickets, urgent first, then oldest first (T11)."""
    if output_func is None:
        output_func = print
    tickets = desk.open_tickets()
    if not tickets:
        output_func("No open tickets.")
        return 0
    for ticket in tickets:
        output_func(
            f"{ticket['ticket_id']} | {ticket['priority']} | {ticket['status']} | "
            f"{ticket['customer_id']} | {ticket['reason']} | {ticket['summary']}"
        )
    return 0


def staff_show_ticket(
    desk: TicketDesk,
    ticket_id: str,
    output_func: Callable[[str], Any] | None = None,
) -> int:
    """Print one ticket with all its details (T11)."""
    if output_func is None:
        output_func = print
    ticket = desk.get(ticket_id)
    if ticket is None:
        output_func(f"Ticket {ticket_id} not found.")
        return 1
    output_func(json.dumps(ticket, ensure_ascii=False, indent=2))
    return 0


def staff_reply(
    desk: TicketDesk,
    ticket_id: str,
    text: str,
    output_func: Callable[[str], Any] | None = None,
) -> int:
    """Save a staff reply; status becomes waiting_on_customer (T11)."""
    if output_func is None:
        output_func = print
    result = desk.reply(ticket_id, text)
    if not result.get("ok"):
        output_func(f"Could not reply: {result.get('error')}")
        return 1
    output_func(f"Replied to {ticket_id}. Status: waiting_on_customer.")
    return 0


def staff_status(
    desk: TicketDesk,
    ticket_id: str,
    status: str,
    output_func: Callable[[str], Any] | None = None,
) -> int:
    """Change a ticket's status when T3 allows it (T11)."""
    if output_func is None:
        output_func = print
    result = desk.set_status(ticket_id, status)
    if not result.get("ok"):
        output_func(f"Could not change status: {result.get('error')}")
        return 1
    output_func(f"Ticket {ticket_id} is now {status}.")
    return 0


def staff_approve(
    desk: TicketDesk,
    store: Store,
    ticket_id: str,
    output_func: Callable[[str], Any] | None = None,
) -> int:
    """Approve a refund ticket after re-checking every refund rule (T11)."""
    if output_func is None:
        output_func = print
    result = approve_refund_ticket(desk, store, ticket_id)
    if not result.get("ok"):
        output_func(f"Could not approve refund: {result.get('error')}")
        return 1
    output_func(
        f"Refund {result['refund_id']} approved for Rs {result['amount']}. "
        f"Ticket {ticket_id} resolved."
    )
    return 0


def staff_reject(
    desk: TicketDesk,
    ticket_id: str,
    reason: str,
    output_func: Callable[[str], Any] | None = None,
) -> int:
    """Reject a refund ticket with a reason; the ticket is resolved (T11)."""
    if output_func is None:
        output_func = print
    result = reject_refund_ticket(desk, ticket_id, reason)
    if not result.get("ok"):
        output_func(f"Could not reject refund: {result.get('error')}")
        return 1
    output_func(f"Ticket {ticket_id} resolved: {reason}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="copilot", description="QuickBasket Support Copilot CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("chat", help="start the staff support chat")
    logs_parser = subparsers.add_parser("logs", help="show the log summary or recent lines")
    logs_parser.add_argument("--last", type=int, default=None, help="show the last N log lines")
    triage_parser = subparsers.add_parser("triage", help="classify one customer message")
    triage_parser.add_argument("message", help="customer message to triage")
    subparsers.add_parser("rebuild-index", help="rebuild the help center index")
    staff_parser = subparsers.add_parser("staff", help="staff ticket desk commands")
    staff_sub = staff_parser.add_subparsers(dest="staff_command", required=True)
    staff_sub.add_parser("tickets", help="list open tickets, urgent first")
    ticket_parser = staff_sub.add_parser("ticket", help="show one ticket")
    ticket_parser.add_argument("ticket_id")
    reply_parser = staff_sub.add_parser("reply", help="reply to a ticket")
    reply_parser.add_argument("ticket_id")
    reply_parser.add_argument("text")
    status_parser = staff_sub.add_parser("status", help="change a ticket status")
    status_parser.add_argument("ticket_id")
    status_parser.add_argument("status")
    approve_parser = staff_sub.add_parser("approve", help="approve a refund ticket")
    approve_parser.add_argument("ticket_id")
    reject_parser = staff_sub.add_parser("reject", help="reject a refund ticket")
    reject_parser.add_argument("ticket_id")
    reject_parser.add_argument("reason")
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
    if args.command == "rebuild-index":
        return rebuild_index()
    if args.command == "staff":
        desk = _open_staff_desk()
        if args.staff_command == "tickets":
            return staff_list_tickets(desk)
        if args.staff_command == "ticket":
            return staff_show_ticket(desk, args.ticket_id)
        if args.staff_command == "reply":
            return staff_reply(desk, args.ticket_id, args.text)
        if args.staff_command == "status":
            return staff_status(desk, args.ticket_id, args.status)
        if args.staff_command == "approve":
            store = Store(db_path=db_path())
            return staff_approve(desk, store, args.ticket_id)
        if args.staff_command == "reject":
            return staff_reject(desk, args.ticket_id, args.reason)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
