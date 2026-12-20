# AI-assisted workflow

**Tool:** Claude Code (Claude Opus) in VS Code, used as a pair programmer. I reviewed and approved each step (spec → setup → service → server → docs) before the next one started. Every claim below was checked against something independent of the AI's own statement: a test run, the installed library source, or a deliberately broken version of the code.

## 1. Requirements analysis and specification
- **Prompt:** I pasted the full take-home brief and asked: *"check the engineering task and let me know what needs to be done … keep the code minimal and easy to understand, and make the folder design"*, then *"draft the SPEC.md"*.
- **AI output:** a list of deliverables, a folder layout, and then the spec. It turned each brief bullet into IDs (FR/NFR/SEC/A), wrote 19 acceptance criteria against named seed records, and listed the decisions it had made for me to review instead of burying them: integer cents vs a decimal string, `INVALID_TRANSITION` vs silent success on retry, `NOT_FOUND` vs `FORBIDDEN` for other nonprofits, and adding `client_request_id`.
- **How I checked it:** I compared the brief's "must" statements and test categories line by line against the requirement and AC tables. Each one maps to at least one AC; the result is now [TRACEABILITY.md](TRACEABILITY.md). I accepted the four highlighted decisions as written.
- **Correction:** the first summary said "Tools (9)" but listed 10. It was caught when the spec was drafted, and the spec says 10. The e2e test now checks the exact set of 10 tool names.

## 2. Implementation planning and coding
- **Context:** `uv add mcp` resolved **mcp 2.4.0**, a newer major version than the 1.x `FastMCP` API the assistant knew. *AI:* "I'll read the installed source before writing `server.py`, rather than assume the old API."
- **What it found in `.venv/…/mcp/`:**
  - `mcp/server/fastmcp.py` now raises `ModuleNotFoundError`, which points to `MCPServer`, so 1.x code would not have started.
  - `func_metadata.convert_result` skips output-schema checks for `CallToolResult(is_error=True)`, which is how structured error bodies get through.
  - `ArgModelBase` validates arguments before the tool runs and ignores unknown fields.
- **Resulting change:** `server.py` was written against `MCPServer`. Two spec changes were logged instead of quietly accepting different behavior: **C-01** (schema errors use the SDK's message format) and **C-02** (unknown arguments are ignored).
- **How I checked it:**
  - Listing the tools in-process showed all 10 with input and output schemas, and `amount_cents` as a strict integer from 1 to 100,000,000.
  - The C-02 claim came from reading source, so a test was added for it: an e2e call with injected `role`/`staff_id` arguments must return `FORBIDDEN`. It does.

## 3. Debugging and verification
- **Context:** all 66 service, permission and concurrency tests passed on the first run. A passing concurrency test doesn't prove much unless it would fail when the protection is gone.
- **AI suggestion:** a mutation check, kept out of the repo in a scratch pytest plugin. It replaces `service._write_tx` with a no-op and adds a 10 ms sleep after the balance read to widen the race:
  ```python
  service._write_tx = lambda conn: contextlib.nullcontext()
  ```
- **Evidence:** `PYTHONPATH=<scratch> uv run pytest -p nolock_plugin tests/test_concurrency.py` → **21 failed**.
  - All 10 approvals succeeded against the $500 fund (`'approved' != 'INSUFFICIENT_FUNDS'`), so the fund was overspent.
  - The simultaneous payments were stopped only by `UNIQUE constraint failed: payments.request_id`, which showed up as a raw `IntegrityError`.
  - So `BEGIN IMMEDIATE` is what actually prevents overspending, and the unique constraint works as a second guard. Without the plugin, the suite is back to green.
- **Correction:** the first version of `approve_request` used `assert cur.rowcount == 1` as its guard. Python removes `assert` statements under `-O`, so it was replaced with an explicit `FundingError`.
