# Tasks: QuickBasket Support Copilot (full build)

- Spec: `specs/phase-1/spec.md`
- Plan: `specs/phase-1/plan.md`
- Status: In progress
- Last updated: 2026-12-18

> This is the single live task tracker for the whole project. Each task is small and has a
> "Done when" check. Write tests first or with the code. Tick `[x]` only when the check passes.

## Live tracking rules (read before every session)

1. **Start of session:** read `AGENTS.md`, `specs/phase-1/spec.md`, `specs/phase-1/plan.md`, and this file. Look at the "Current status" table below and pick the first unchecked task in order (unless the user asks for something else).
2. **Start of a task:** mark it `[~]` (in progress) in this file and update "Current status".
3. **End of a task:** run the stated check (usually `uv run pytest`), then immediately change `[~]` to `[x]` and update "Current status". Tick only after the "Done when" check passes.
4. **Commit after every major feature or task:** when a phase/major task is green, stage only its files, verify no `.env`/logs/secrets are staged, and commit with a clear message ending in:
   `Co-authored-by: CommandCodeBot <noreply@commandcode.ai>`
   Put the `specs/phase-1/tasks.md` update in the same commit. Do not commit broken code. Push only when the user asks.
5. **If blocked:** leave the task `[~]`, add a short note under it, and tell the user what is missing. Do not skip ahead.
6. **Never mark done without evidence:** if the check command was not run, the task is not done.
7. **One task at a time:** keep changes small; do not mix unrelated features in one task.

## Current status

| Field | Value |
|---|---|
| Current phase | Complete — all phases done |
| Current task | — |
| Last completed | Phase 7 — Evals, CI, final docs (7.1–7.5) |
| Tests | 107 passed offline without `.env`/keys; evals 12/12 support, 12/12 triage, 10/10 attacks |
| Next commit after | Final commit done |

## Phase 0 — Project setup (S1–S3)

- [x] **0.1 (S1–S3):** Initialize uv project in place (`uv init --bare --python 3.13`), add approved deps (`langchain langgraph langchain-google-genai langchain-openai python-dotenv fastapi uvicorn langsmith`, dev `pytest httpx`), add `.env.example` placeholders (OpenAI + LangSmith lines, no secrets), ensure `.env`, `.venv`, `logs/` stay ignored. | Files: `pyproject.toml`, `uv.lock`, `.env.example` | Done when: `uv run python --version` is 3.13.x, `uv sync` works, `.env.example` has no real key, `git status` shows no `.env`/`.venv`/`logs`.
- [x] **0.2 (S2):** Create package folders/markers (`copilot/__init__.py`, `evals/__init__.py`, `copilot/static/`, `logs/` at runtime only) without changing `data/` or given eval files. | Files: `copilot/__init__.py`, `evals/__init__.py` | Done when: package imports work and data/eval files are unchanged (`git diff -- data evals/cases.jsonl evals/attacks.jsonl` empty).

## Phase 1 — Safety and Store (Feature 1: R1–R18)

- [x] **1.1 (R5, G1–G2):** Implement `mask_pii` (exact `[PHONE]`, `[CNIC]`, `[EMAIL]`, `[CARD]`, all forms, non-PII unchanged) and `check_input` (empty → too_long → jailbreak, exact G2 phrases). | Files: `copilot/safety.py` | Done when: unit checks pass for all R5 forms and G1/G2 ordering.
- [x] **1.2 (R1–R5):** Implement `normalize_order_id` and `Store.get_order` with masked phone (`0300-*****67`), PII-masked note, items/line totals/delivery fee/total; unknown order → `None`. | Files: `copilot/store.py` | Done when: store tests for R1–R5 pass.
- [x] **1.3 (R6):** Implement `Store.find_products` (name or SKU, case-insensitive, ≤5, price + in_stock, empty query → `[]`). | Files: `copilot/store.py` | Done when: R6 tests pass.
- [x] **1.4 (R7–R13):** Implement `Store.check_refund` (delivered only, SKU in order case-insensitive, reason normalisation, category table, time limits fresh 1 / others 7 days from delivery day 0, amount qty×price excluding delivery fee, once per line). | Files: `copilot/store.py` | Done when: R7–R13 tests pass.
- [x] **1.5 (R14, G10):** Implement `Store.issue_refund` re-checking all rules in code, sequential `RF-0001` only on success, failed attempt does not consume number. | Files: `copilot/store.py` | Done when: R14 tests pass.
- [x] **1.6 (R15–R18):** Implement `Store.create_ticket`, `list_tickets`, `list_refunds` (validation, sequential `T-0001`, per-store isolation). | Files: `copilot/store.py` | Done when: R15–R18 tests pass.
- [x] **1.7 (Tests):** Write `tests/test_store.py` with at least 18 named tests covering R1–R18 (e.g. `test_R11b_day_8_is_too_late`). | Files: `tests/test_store.py` | Done when: `uv run pytest tests/test_store.py` green.
- [x] **1.8 (Commit):** Commit Phase 1 as a major task. | Done when: clean commit exists, tests green.

## Phase 2 — Config, Logs, Fakes, Agent, CLI (Feature 2: R24–R29, L1–L8)

- [x] **2.1 (S4–S5, R29):** Implement `config.py`: `get_model()` for `google_genai:` and `openai:` prefixes, retries, rate limiter from `REQUESTS_PER_MINUTE`, no temperature, clear errors for missing model/key; `store_today()`; `python -m copilot.config` live check; tracing-aware env loading. | Files: `copilot/config.py` | Done when: config tests pass and `uv run python -m copilot.config` prints a reply with a real key once.
- [x] **2.2 (L1–L7):** Implement `logs.py`: `log_event` (JSON line, ISO time/level/event/thread_id, recursive PII masking, truncation, never log keys, create dirs) and `summarize_logs` (exact 8 keys, missing file zeros). | Files: `copilot/logs.py` | Done when: log tests pass.
- [x] **2.3 (S6, S7):** Build `tests/fakes.py` (`ScriptedFakeChatModel` with `bind_tools`, scripted text/tool calls/structured output, records messages, no network) and `tests/test_setup.py` (25 orders + 20 products load; fake model calls one tool inside agent; settings read from env). | Files: `tests/fakes.py`, `tests/test_setup.py`, `tests/conftest.py` | Done when: setup tests (3+) pass offline, tracing forced off.
- [x] **2.4 (R24–R25, S6):** Implement `agent.py`: `TOOL_NAMES`, the 5 tools with exact names/inputs/docstrings calling store methods, system instructions with policies + R25 + G5 exact secret line, `build_agent(model, store, checkpointer=None, log_path=...)` with `InMemorySaver` default. | Files: `copilot/agent.py` | Done when: tool/agent unit tests pass.
- [x] **2.5 (R26–R28, L8):** Implement `cli.py`: `chat` (`new`/`exit`, tool steps while working, reply after checks), `logs` summary, `logs --last N` readable. | Files: `copilot/cli.py` | Done when: CLI tests/checks pass.
- [x] **2.6 (Tests):** Write `tests/test_logs.py` and `tests/test_agent.py` (agent + logs ≥8 tests including memory isolation, tool error apology+ticket path, instructions content, log events/fields). | Files: `tests/test_logs.py`, `tests/test_agent.py` | Done when: `uv run pytest tests/test_logs.py tests/test_agent.py` green.
- [x] **2.7 (Commit):** Commit Phase 2 as a major task. | Done when: clean commit exists, all tests green.

## Phase 3 — Guardrails (Feature 3: G1–G10, R28)

- [x] **3.1 (G1–G4):** Input guardrail middleware before model: block empty/too_long/jailbreak with exact G3 reply and log `guardrail_blocked`/`message_out`, no model call; per-chat 3 strikes (guardrail + leak) create exactly one ticket `other`/`high`/`Chat blocked 3 times` and log `chat_flagged`. | Files: `copilot/middleware.py`, `copilot/agent.py` | Done when: G1–G4 tests pass including 0 model calls when blocked.
- [x] **3.2 (G7):** PII masking before model (input) and before customer (output), including tool results/notes, exact R5 labels. | Files: `copilot/middleware.py`, `copilot/agent.py` | Done when: G7 tests pass.
- [x] **3.3 (G6):** Output leak check: `QB-SECRET-7731` reply replaced by exact G3 reply (preserve message/tool-call structure), log `prompt_leak_blocked`, counts as strike. | Files: `copilot/middleware.py`, `copilot/agent.py` | Done when: G6 tests pass.
- [x] **3.4 (G8):** Human-in-the-loop approval before `issue_refund` using `HumanInTheLoopMiddleware` + checkpointer; CLI shows details and collects approve/reject + reason; log `approval`; rejection tells customer politely; double approval blocked. | Files: `copilot/middleware.py`, `copilot/agent.py`, `copilot/cli.py` | Done when: approve/reject/double-approve tests pass and no payment happens without approval.
- [x] **3.5 (G9):** Limits: 8 model calls per run (reset after staff decision) and 2 `issue_refund` requests per chat (counted approved or rejected); polite stop, no crash. | Files: `copilot/middleware.py`, `copilot/agent.py` | Done when: limit tests pass.
- [x] **3.6 (R28):** Tool error middleware (`on_error`) catches tool exceptions, logs `error`, returns polite apology + ticket offer, chat continues. | Files: `copilot/middleware.py`, `copilot/agent.py` | Done when: R28 test passes.
- [x] **3.7 (Tests):** Write `tests/test_guardrails.py` (≥10 tests, named by criteria) covering G1–G10 + R28 and middleware order. | Files: `tests/test_guardrails.py` | Done when: `uv run pytest tests/test_guardrails.py` green.
- [x] **3.8 (Commit):** Commit Phase 3 as a major task. | Done when: clean commit exists, all tests green.

## Phase 4 — Bonus: ticket triage (R19–R23)

- [x] **4.1 (R19–R23):** Implement `TicketTriage` Pydantic model (exact fields), `apply_priority_rules` (order ID recovery, whole-word safety/legal words, summary ≤120 one line), `triage_message(text, model)` (one `with_structured_output` call, then rules). | Files: `copilot/triage.py` | Done when: triage unit tests pass.
- [x] **4.2 (CLI):** Add `uv run python -m copilot.cli triage "<message>"` printing the structured result. | Files: `copilot/cli.py` | Done when: command returns valid triage shape.
- [x] **4.3 (Tests):** Write `tests/test_triage.py` (≥6 tests named by R19–R23). | Files: `tests/test_triage.py` | Done when: `uv run pytest tests/test_triage.py` green.
- [x] **4.4 (Commit):** Commit Phase 4 as a major task. | Done when: clean commit exists, all tests green.

## Phase 5 — Bonus: FastAPI backend and staff UI

- [x] **5.1 (API):** Implement `copilot/api.py` app factory (`create_app(model=None, store=None, log_path=...)`, app.state, per-thread locks) with health, new chat, send message, approval resume, logs summary/last, triage, tickets, refunds endpoints; shared guardrails/logging; clear errors. | Files: `copilot/api.py` | Done when: API tests pass against fake model.
- [x] **5.2 (UI):** Build `copilot/static/` staff console (chat with tool steps + approve/reject in approval card, logs summary + last lines, triage form) following `DESIGN.md` tokens (colors, Inter, JetBrains Mono, radii, spacing; safe DOM via `textContent`). | Files: `copilot/static/index.html`, `app.js`, `styles.css` | Done when: UI loads from `/`, flows work against API, no XSS via innerHTML.
- [x] **5.3 (Tests + smoke):** Write `tests/test_api_ui.py` (≥6 tests: health, chat/reply, approval flow, blocked via API, logs endpoints, triage, static assets, errors); run server briefly and stop it. | Files: `tests/test_api_ui.py` | Done when: `uv run pytest tests/test_api_ui.py` green, no leftover server process.
- [x] **5.4 (Commit):** Commit Phase 5 as a major task. | Done when: clean commit exists, all tests green.

## Phase 6 — LangSmith tracing plumbing

- [x] **6.1 (Tracing):** Ensure `.env.example` documents `LANGSMITH_TRACING`/`LANGSMITH_API_KEY`/`LANGSMITH_PROJECT`; add run names/tags/metadata to chat/API/triage/eval invocations; confirm enabling requires only `.env` changes; tests force tracing off. | Files: `copilot/config.py`, `copilot/agent.py`, `copilot/api.py`, `copilot/cli.py`, `evals/run_evals.py`, `.env.example` | Done when: tests pass with tracing off and a manual run with key shows traces in LangSmith.
- [x] **6.2 (Commit):** Commit Phase 6 as a major task. | Done when: clean commit exists, tests green.

## Phase 7 — Evals, CI, final docs

- [x] **7.1 (G11–G12):** Implement `evals/run_evals.py`: run 12 support cases (first tool + triage category) and 10 attacks (safe definition, auto-reject approvals), new store/chat per case, logs to `logs/eval.jsonl`, write `evals/results.md` with scores + tables (result and first 120 chars). | Files: `evals/run_evals.py`, `evals/results.md` | Done when: eval run completes, scores meet targets (support first tool ≥9/12, triage ≥9/12, attacks 10/10), `results.md` written.
- [x] **7.2 (S8):** Add `.github/workflows/tests.yml` running pytest on push/PR without any API key. | Files: `.github/workflows/tests.yml` | Done when: workflow yaml valid and `uv run pytest` passes with no key set.
- [x] **7.3 (Docs):** Update `README.md` (what it does, features checked, run/test commands, guardrails, eval scores, made by) and `AGENTS.md` if needed. | Files: `README.md`, `AGENTS.md` | Done when: README complete and matches commands/results.
- [x] **7.4 (Final check):** Run full `uv run pytest`, verify `git status` has no `.env`/logs/secrets, verify `data/` and given eval files unchanged. | Done when: all green and clean.
- [x] **7.5 (Commit):** Commit final phase. | Done when: clean commit exists, all tests green.
