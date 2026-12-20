# Emergency Assistance Funding — MCP Server

A headless MCP server (stdio) that lets nonprofit staff submit, approve, reject and pay emergency assistance requests against grant funds. It enforces overspending protection, role permissions and nonprofit boundaries.

| Document | Contents |
|---|---|
| [docs/SPEC.md](docs/SPEC.md) | Specification: requirements, states, data model, tools, permissions, acceptance criteria, plan, production security, open questions |
| [docs/SPEC_CHANGES.md](docs/SPEC_CHANGES.md) | Changes made after the baseline, and why |
| [docs/TRACEABILITY.md](docs/TRACEABILITY.md) | Requirement → code → test |
| [docs/AI_WORKFLOW.md](docs/AI_WORKFLOW.md) | How AI was used, and how its output was checked |

## Setup
Requires [uv](https://docs.astral.sh/uv/). Python 3.12 is pinned in `.python-version`, and uv installs it if it is missing.
```bash
uv sync                              # installs pinned deps from uv.lock (mcp==2.4.0, pytest==9.2.0)
uv run python -m funding.seed        # reset + seed data/funding.db (repeat any time to reset)
```
Seed data: two nonprofits, each with 3 staff (one per role), participants and funds. See SPEC §3.

| Staff id | Role | Nonprofit |
|---|---|---|
| `cw_ana` / `pm_ben` / `fin_cara` | case worker / program manager / finance | Community Bridge (`f_bridge_rent` $10,000, `f_bridge_util` $500) |
| `cw_dev` / `pm_eli` / `fin_fay` | case worker / program manager / finance | Harbor Aid (`f_harbor_general` $5,000) |

## Run
Each server process acts as one staff identity, taken from `FUNDING_STAFF_ID`. Startup never resets data.
```bash
FUNDING_STAFF_ID=cw_ana uv run funding-server      # stdio; logs go to stderr
```
Optional: `FUNDING_DB=/path/to.db` (default `data/funding.db`). The server exits with code 2 if the identity is missing or unknown, or if the database does not exist.

**MCP client config** (e.g. Claude Desktop `claude_desktop_config.json`), one entry per identity:
```json
{
  "mcpServers": {
    "funding-case-worker": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/mcp-tool-usecase", "funding-server"],
      "env": { "FUNDING_STAFF_ID": "cw_ana" }
    }
  }
}
```

**Demo** (no language model): lists the tools, then cw_ana creates a $300 request → pm_ben approves → fin_cara pays → final summary. It uses `data/demo.db`, which it resets on every run.
```bash
uv run python scripts/demo_client.py
# ... Rent fund: allocation $10,000.00, committed $0.00, paid $300.00, available $9,700.00
```

## Test
```bash
uv run pytest -q
```
**Latest result (2026-12-20): `68 passed in 6.41s`.** No tests were skipped or left unrun.

| File | Tests | Covers |
|---|---|---|
| `test_service.py` | 25 | State changes, fund math, not enough money, retries, input validation, `client_request_id` replay |
| `test_permissions.py` | 20 | Missing or unknown identity, role limits, access to another nonprofit, text in a note trying to grant a role |
| `test_concurrency.py` | 21 | Competing approvals (repeated 20×), competing payments |
| `test_e2e_mcp.py` | 2 | Full workflow through a real stdio subprocess; refusal to start |

## Key design decisions
- **Layers:** `server.py` (MCP schemas, ~250 lines) → `service.py` (business rules, independent of MCP) → SQLite. `auth.py` looks up the caller; `errors.py` holds the one error type.
- **Money:** whole USD cents (`INTEGER`) everywhere. Inputs are strict integers from 1 to 100,000,000 (A-01). Display strings are built only when output is returned.
- **Committed, paid and available are calculated from the requests** each time, never stored as totals, so they can't fall out of step with the requests.
- **Competing approvals:** approval runs in `BEGIN IMMEDIATE`, which takes SQLite's single write lock *before* the balance is read. Competing approvals therefore run one after another, and each sees the reservations already made. The status change is a guarded `UPDATE … WHERE status='pending'`. Payment uses the same pattern, and a `UNIQUE(request_id)` constraint on `payments` is a second guard against paying twice.
  *How this was verified:* 10 threads, each with its own connection and released together by a barrier, approve $100 requests on a $500 fund. Exactly 5 succeed in each of 20 repetitions. With the lock removed as a deliberate test, all 21 concurrency tests failed (all 10 requests were approved, overspending the fund), so the test does catch the race.
- **Identity:** comes only from trusted environment config and is looked up again on every call. No tool takes an identity, role or nonprofit argument. A request from another nonprofit returns `NOT_FOUND`, so the server doesn't reveal that it exists.
- **Retries:** repeating approve, reject or pay returns `INVALID_TRANSITION` with `current_status`, and nothing changes. A create call can safely be retried with `client_request_id`.

## Time spent
**Actual active time: 1 hour** (specification, implementation, tests and documentation, with AI assistance).

## Known limitations
- Arguments that break the input schema return the SDK's error message, not our `VALIDATION_ERROR` code, and unknown argument names are ignored (C-01, C-02).
- Each server process has one fixed identity. There is no real authentication (out of scope; see SPEC §8).
- No audit table: only who decided or paid, and when, is stored (Q6).
- SQLite allows one writer at a time. That's correct and fast enough here, but a multi-instance HTTP deployment would need Postgres with row locks or a conditional `UPDATE`.
- Fixed open-question assumptions (SPEC §9): no limits per request or per participant, and no grant periods.

## Next priorities
1. Answer the open questions with the business (Q1–Q8), especially audit history (Q6) and limits per request (Q2).
2. An append-only `request_events` audit table.
3. Return schema-validation failures in our own `VALIDATION_ERROR` format, and reject unknown arguments.
4. HTTP transport with OAuth token checks and a memberships table (SPEC §8), and move to Postgres.
