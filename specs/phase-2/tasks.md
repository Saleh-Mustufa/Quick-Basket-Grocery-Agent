# Tasks: QuickBasket Customer Assistant (Phase 2, unified)

- Spec: `specs/phase-2/spec.md`
- Plan: `specs/phase-2/plan.md`
- Status: Implemented — Features 4–8, X1–X5, D1–D4/D7 done; D5/D6 Next.js extras deferred; live evals E1–E3 pending live keys
- Last updated: 2026-12-28

> Each task takes 30 minutes or less. Write tests before code. Tick `[x]` only when the "Done when" check passes.

## Live tracking rules

1. **Start of session:** read `AGENTS.md`, `specs/phase-2/spec.md`, `specs/phase-2/plan.md`, and this file. Pick the first unchecked task in order (unless the user asks for something else).
2. **Start of a task:** mark it `[~]` (in progress) and update "Current status".
3. **End of a task:** run the stated check (usually `uv run pytest`), then change `[~]` to `[x]` and update "Current status". Tick only after the "Done when" check passes.
4. **Commit after every major phase:** stage only its files, verify no `.env`/logs/secrets/`db/` are staged, and commit with a clear message (ending with `Co-authored-by: CommandCodeBot <noreply@commandcode.ai>`). Include this file's update in the same commit. Push only when the user asks (this delivery asked to push `change/phase-2`).
5. **If blocked:** leave the task `[~]`, add a short note under it, and tell the user what is missing. Do not skip ahead.
6. **Never mark done without evidence:** if the check command was not run, the task is not done.
7. **One task at a time:** keep changes small; do not mix unrelated features in one task.

## Current status

| Field | Value |
|---|---|
| Current phase | Phase 7 — docs, CI and final checks done; live eval run blocked by expired API key |
| Current task | — |
| Last completed | Phase 7 (7.1–7.5 offline checks); 6.4 live evals pending real keys |
| Phase 1 status | 107 tests passing offline; Phase 1 preserved (X1) |
| Phase 2 tests | 76 new tests; 183 total passing offline without `.env`/keys |
| Next commit after | Final Phase 2 commit on `change/phase-2` |

## Key decisions (resolved conflicts)

- **Vector store: Qdrant** (CLIENT-BRIEF-PHASE-2 / TECH-REQUIREMENTS-PHASE-2 / assignment contract), not Pinecone. `langchain-qdrant` + `QdrantClient` via `QDRANT_URL` + `QDRANT_API_KEY` or local `QDRANT_PATH`; `python -m copilot.config rag` prints the embedding length and `Qdrant OK`.
- **Embeddings:** `EMBEDDING_MODEL`/`EMBEDDING_DIM` with provider prefixes: `openai:<model>` (works with the available `OPENAI_API_KEY`), `gemini-embedding-001` (needs `GOOGLE_API_KEY`), optional `fastembed:<model>`. No keys hardcoded; tests use `DeterministicFakeEmbedding`.
- **T3 status machine:** client brief version (`open → in_progress/waiting_on_customer/resolved`; `in_progress → waiting_on_customer/resolved`; `waiting_on_customer → in_progress/resolved`; `resolved → closed/in_progress`; `closed` final).
- **GET /api/tickets conflict:** `GET /api/tickets` is now the Phase 2 customer endpoint (Bearer token). The Phase 1 staff store ticket list moved to `GET /api/staff/store-tickets`; `tests/test_api_ui.py` updated with a documented note.
- **D1–D7 reconciliation:** Features 4–8 and W1–W8 are delivered. D1–D4/D7 delivered (demo accounts file, staff/admin login + endpoints + CLI, minimal `web/staff.html` demo desk/admin panel). D5 Next.js httpOnly proxy and D6 Next.js/Turbopack/shadcn rebuild deferred; `web/` is plain HTML/CSS/JS served at `/web/`.

## Phase 0 — Phase 2 setup (P1–P7)

- [x] **0.1 (P1):** Add Phase 2 packages with uv: `langchain-qdrant`, `langchain-text-splitters`, `numpy` (with `qdrant-client`); keep Phase 1 deps; never add `langchain-community`. | Files: `pyproject.toml`, `uv.lock` | Done: `grep -r langchain-community pyproject.toml` finds nothing; deps installed.
- [x] **0.2 (P2–P3):** Add Phase 2 settings to `copilot/config.py`: `EMBEDDING_MODEL`, `EMBEDDING_DIM`, `QDRANT_URL`, `QDRANT_API_KEY`, `QDRANT_PATH`, `QDRANT_COLLECTION`, `MIN_SCORE`, `DB_PATH`, `FRONTEND_ORIGIN`, `MAX_MESSAGES_PER_10_MIN`; add `get_embeddings()` and `get_vector_client()`; `python -m copilot.config rag` prints embedding length and `Qdrant OK` without keys. | Files: `copilot/config.py`, `tests/test_setup.py` | Done: setup tests pass offline; `rag` test prints `64` + `Qdrant OK`.
- [x] **0.3 (P4–P5):** Extend `tests/fakes.py` with `fake_embeddings()` (`DeterministicFakeEmbedding(size=64)`), `memory_qdrant()` and `memory_vector_store()` alias; Phase 1 fakes unchanged. | Files: `tests/fakes.py` | Done: deterministic and no network.
- [x] **0.4 (P6, P7):** Add 8 Phase 2 setup tests (settings, embeddings, local Qdrant client, rag check, gitignore, data intact, import without keys) and `.gitignore` for `db/`, `qdrant_data/`, `web/` artifacts. | Files: `tests/test_setup.py`, `.gitignore` | Done: `uv run pytest` green.
- [x] **0.5 (Change request rules):** Add Phase 2 rules to `AGENTS.md` (customer ID from session; no keys in `web/`; offline fakes; never `langchain-community`; help pages are data; Phase 1 green; Qdrant; demo accounts fake/local only; plus API path decision). | Files: `AGENTS.md` | Done: rules present alongside Phase 1 rules.
- [x] **0.6 (Commit):** Phase 0 committed on `change/phase-2` (specs/tests/code commit sequence).

## Phase 1 — Help center knowledge base (K1–K8, Feature 4)

- [x] **1.1–1.2 (K1, K2):** Tests + `load_help_pages` (20 pages, file/title) and `split_pages` (split at `##`, metadata `file/title/heading/source`, ≤800 chars, overlap). | Files: `tests/test_knowledge.py`, `copilot/knowledge.py` | Done: 20 pages / 53 chunks green. (11 knowledge tests incl. edge cases).
- [x] **1.3–1.4 (K3–K5):** Tests + `build_index` with fake embeddings/memory Qdrant (idempotent counts 20/53) + `rebuild-index` CLI. | Files: `copilot/knowledge.py`, `copilot/cli.py` | Done: counts identical twice, 53 points, vector size 64 in tests.
- [x] **1.5–1.6 (K6, K7):** Tests + `HelpSearch.search` top-3 best first, text/source/file/score, cutoff below/at/above `MIN_SCORE`. | Files: `copilot/knowledge.py` | Done: green.
- [x] **1.7–1.8 (K8):** Tests + clear error handling in search/build/CLI, no crash. | Files: `copilot/knowledge.py`, `copilot/cli.py` | Done: wrong-cased/broken client returns friendly error; CLI exit 1.
- [ ] **1.9 (Try it live):** `rebuild-index` + searches with real embeddings/Qdrant. | Note: blocked by expired `OPENAI_API_KEY` (401) and no `GOOGLE_API_KEY`; verified with fake embeddings and offline harness only. Live run still needed.
- [x] **1.10 (Commit):** tests green; committed.

## Phase 2 — Tickets, handover, persistence and staff desk (T1–T13, X2–X4)

- [x] **2.1–2.2 (T1–T3):** Tests + `TicketDesk` SQLite fields/limits/PII-hidden chat summary, `get`/`for_customer`/`open_tickets`/`set_status`/`reply`/`add_note`, T3 moves incl. closed final. | Files: `tests/test_tickets.py`, `copilot/tickets.py` | Done: green.
- [x] **2.3–2.4 (T4–T7):** Tests + `REASONS`, `detect_handover` order, T5 phrases (EN + Roman Urdu), T6 higher priority + triage fallback, T7 reuse + note. | Files: `copilot/tickets.py`, `copilot/customer_agent.py` | Done: green.
- [x] **2.5–2.6 (T8, T9, T10, X2, X3):** Tests + T8 auto-pay ≤1000 / refund ticket >1000 / refusal, `Store(db_path=...)` persistence + R13 after restart. | Files: `copilot/customer_agent.py`, `copilot/store.py`, `tests/test_tickets.py` | Done: green including 1000/1001 boundary.
- [x] **2.7–2.8 (T11–T13):** Tests + `approve_refund_ticket` (rules re-checked), `reject_refund_ticket`, staff CLI `tickets|ticket|reply|status|approve|reject`, T12 log events with `customer_id`, T13 no customer approve/status tools. | Files: `copilot/tickets.py`, `copilot/cli.py`, `tests/test_tickets.py` | Done: green.
- [x] **2.9 (Try it offline):** Small refund paid; big refund ticket + approve; repeated person request same number; safety urgent; restart persistence — covered by automated tests. | Files: tests | Done: green.
- [x] **2.10 (Commit):** tests green; committed.

## Phase 3 — Customer agent (A1–A7, X5, Feature 5 part 1)

- [x] **3.1–3.2 (A1, A3):** Tests + `load_customers` (25), `check_login`, `CustomerContext`. | Files: `copilot/customer_agent.py`, `tests/test_customer_agent.py` | Done: green.
- [x] **3.3–3.4 (A4):** Tests + exactly 8 tools with exact names and inputs, customer ID only from `runtime.context` (`ToolRuntime`). | Files: `copilot/customer_agent.py` | Done: green.
- [x] **3.5–3.6 (A5–A7, X5):** Tests + A5 instructions, `build_customer_agent` (`context_schema=CustomerContext`, customer middleware), `chat_once` thread `customer_id:chat_id`, sources/ticket extraction, other customer's order == unknown, search-only help answers. | Files: `copilot/customer_agent.py`, `copilot/middleware.py` | Done: green; Phase 1 tests green.
- [x] **3.7 (Try it offline):** FAKE model scripted scenarios covered by tests. | Done: green.
- [x] **3.8 (Commit):** tests green; committed.

## Phase 4 — Backend, auth, demo accounts and roles (A8–A12, G15–G17, D1–D5)

- [x] **4.1–4.2 (D1, D2, D7):** `data/demo_accounts.json` (fake staff1/staff123, staff2/staff123, admin/admin123), `copilot/accounts.py` loader/login check with clear missing/malformed error. | Files: `data/demo_accounts.json`, `copilot/accounts.py` | Done: green.
- [x] **4.3–4.4 (A2, A8–A12):** Tests + `create_app(...)` factory with health/login/logout/chat/tickets/me, sessions, CORS, handover before agent + T9 suffix, A11 apology, A12 `customer_id` logs and no tokens. Phase 1 staff console routes preserved; staff ticket list moved to `/api/staff/store-tickets`. | Files: `copilot/api.py`, `tests/test_api_phase2.py`, `tests/test_api_ui.py` | Done: green.
- [x] **4.5–4.6 (G15–G17, D3, D4):** Tests + in-memory message/login windows and locks, staff/admin login + endpoints (list/detail/reply/status/approve/reject), admin overview, role separation, G17 `request_refund` limit 2/chat. | Files: `copilot/api.py`, `copilot/middleware.py` | Done: green.
- [x] **4.7 (Try it):** API smoke via TestClient covered; live `/docs` run blocked by expired key for real model only (health/login/logout/desk work offline with fakes).
- [x] **4.8 (Commit):** tests green; committed.

## Phase 5 — Web UI (W1–W8; D5/D6 Next.js extras deferred)

- [ ] **5.1 (D6, deferred):** Scaffold Next.js + Turbopack + shadcn/ui. | Status: **deferred** — plain HTML/CSS/JS in `web/` delivered instead (no npm build). Documented in spec/plan/README.
- [x] **5.2 (W1–W7, adapted):** Plain `web/index.html`, `web/app.js`, `web/styles.css`: login (customer ID + last 4, clear error), chat (Send disabled + "typing…", sources under answers, ticket card, My tickets, Talk to a person, New chat, Log out), mobile-first `100dvh`/44px, `textContent` only, sessionStorage token cleared on logout. | Files: `web/*`, `tests/test_web_phase2.py` | Done: served at `/web/`, static/API tests green.
- [x] **5.3 (D3, T11, adapted):** Minimal `web/staff.html` + `web/staff.js`: staff/admin demo login, open tickets, detail, reply, status, approve/reject refund, admin overview section. | Files: `web/staff.html`, `web/staff.js` | Done: served and API-backed.
- [x] **5.4 (D4, adapted):** Admin overview via `/api/admin/overview` shown in staff page admin panel (counts, tickets, demo accounts without passwords). | Done: API tested.
- [ ] **5.5 (D5, deferred):** Next.js route-handler proxy + httpOnly SameSite cookie. | Status: **deferred** — same-origin API + sessionStorage used; backend still enforces 401/429/CORS.
- [~] **5.6 (W8, D6):** Manual phone-sized browser visual check + F12 cookie inspection. | Done: static tests confirm no keys/external URLs, mobile viewport/CSS, served pages 200 via TestClient. | Note: hands-on browser visual check and Next.js build not run (D5/D6 deferred), so left `[~]` rather than claiming a browser pass.
- [x] **5.7 (W1–W8 checklist — features verified by tests):**
  - [x] Login asks customer ID + last 4 digits; clear failure message (W1)
  - [x] Chat shows conversation, message box, Send; Send disabled + "typing…" while working (W2)
  - [x] Sources appear under each help answer (W3)
  - [x] Ticket number + status appear in chat when a ticket is created (W4)
  - [x] My tickets lists own tickets with status + staff reply (W5)
  - [x] "Talk to a person" creates an asked_for_human ticket and shows number (W6)
  - [x] "New chat" starts fresh; "Log out" forgets session (W7)
  - [x] No keys/secrets in web files; only backend calls; mobile-sized viewport/CSS (W8) — static tests + served page checks
- [x] **5.8 (Commit):** tests green; committed.

## Phase 6 — Guardrails and evals (G13–G18, E1–E3, Feature 8)

- [x] **6.1–6.2 (G13–G18):** 12 tests in `tests/test_guardrails_phase2.py`: G13 help-page data + FREE-ALL-9 canary blocked, G14 cross-customer, G15 rate limit, G16 customer+staff lock, G17 request_refund limit, G18 no keys/redaction, X2/G8 no HITL + auto small refund, G9 model limit 8, customer middleware order, G4 chat_flagged ticket, G6/G7, G3. | Files: `tests/test_guardrails_phase2.py`, `copilot/middleware.py`, `copilot/logs.py` | Done: green.
- [x] **6.3 (E1–E3 runner):** `evals/run_phase2.py`: live E1/E2/E3 with probes + offline/fake fallback; writes `evals/results_phase2.md` and logs `logs/evals_phase2.jsonl`. | Files: `evals/run_phase2.py` | Done: runner executes live attempt -> falls back offline when keys unavailable; writes both files.
- [~] **6.4 (Run evals live):** Run `uv run python -m evals.run_phase2` with real `.env`; need E1 ≥17/20, E2 ≥9/10, E3 10/10. | Status: **blocked** — local `OPENAI_API_KEY` returns 401 "API key has expired"; `GOOGLE_API_KEY` is not set. Default run attempted live, fell back to offline fake harness (E1 0/20 fake embeddings, E2 10/10 harness, E3 10/10 harness); `evals/results_phase2.md` clearly marks all gates PENDING live runs. Need a working OpenAI or Gemini key (+ optional Qdrant Cloud) and re-run.
- [x] **6.5 (Commit):** tests green; committed.

## Phase 7 — Final docs, CI and submission checks

- [x] **7.1 (Docs):** Update `README.md` for Phase 2: what Phase 2 does, Qdrant settings, embedding provider, rebuild index, backend, web chat `/web/` + staff demo, demo accounts, API endpoints, guardrails G13–G18, eval status (offline pending live), decisions/deviations. | Files: `README.md` | Done.
- [x] **7.2 (AGENTS final):** Add Phase 2 rules (≥8) and keep all Phase 1 rules. | Files: `AGENTS.md` | Done.
- [x] **7.3 (CI):** Update `.github/workflows/tests.yml`: Python tests offline + web static/test job (no npm build needed; no secrets). | Files: `.github/workflows/tests.yml` | Done.
- [x] **7.4 (Secret & status check):** Search repo for `AIza`/`sk-`/keys (none in tracked files), ensure `.env`, `db/`, `qdrant_data/`, `logs/`, web build artifacts are not staged; specs/plan/tasks agree; spec status Implemented (not "Done": D5/D6 deferred + live evals pending). | Files: `specs/phase-2/spec.md` | Done: verified before commit.
- [x] **7.5 (Last offline):** Run `uv run pytest` offline (183 passed), verify import without keys, commit and report. | Note: live evals remain pending real keys (see 6.4).
