"""MCP server (stdio). A thin layer: schema -> resolve caller -> service -> structured result.

Run:   FUNDING_STAFF_ID=cw_ana uv run funding-server
Logs go to stderr only; stdout is reserved for the MCP protocol (NFR-06).
"""

import json
import logging
import os
import sys
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from funding import service
from funding.auth import resolve_caller
from funding.db import connect, db_path
from funding.errors import FundingError

log = logging.getLogger("funding")

mcp = MCPServer(
    "emergency-funding",
    instructions=(
        "Emergency assistance funding for one nonprofit. Amounts are integer USD cents "
        "(30000 = $300.00). Requests go pending -> approved -> paid, or pending -> rejected."
    ),
)

READ = ToolAnnotations(readOnlyHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False)

# ---------- input types ----------

Id = Annotated[str, Field(min_length=1, max_length=service.MAX_ID)]
Text = Annotated[str, Field(max_length=service.MAX_TEXT)]
Cents = Annotated[int, Field(strict=True, ge=1, le=service.MAX_AMOUNT_CENTS,
                             description="Amount in USD cents, e.g. 30000 for $300.00")]
Purpose = Literal["rent", "utilities", "transportation", "other"]
Status = Literal["pending", "approved", "rejected", "paid"]

# ---------- output models (become each tool's outputSchema) ----------


class Request(BaseModel):
    id: str
    participant_id: str
    fund_id: str
    purpose: Purpose
    amount_cents: int
    amount_display: str
    note: str | None
    status: Status
    created_by: str
    created_at: str
    decided_by: str | None
    decided_at: str | None
    decision_reason: str | None
    paid_at: str | None


class FundSummary(BaseModel):
    fund_id: str
    name: str
    allocation_cents: int
    committed_cents: int
    paid_cents: int
    available_cents: int
    allocation_display: str
    committed_display: str
    paid_display: str
    available_display: str


class Payment(BaseModel):
    id: str
    amount_cents: int
    recorded_by: str
    recorded_at: str


class Participant(BaseModel):
    id: str
    name: str


class Totals(BaseModel):
    allocation_cents: int
    committed_cents: int
    paid_cents: int
    available_cents: int


class WhoAmI(BaseModel):
    staff_id: str
    name: str
    role: str
    nonprofit_id: str
    nonprofit_name: str


class ParticipantList(BaseModel):
    participants: list[Participant]


class FundList(BaseModel):
    funds: list[FundSummary]


class RequestOut(BaseModel):
    request: Request


class RequestList(BaseModel):
    requests: list[Request]


class CreateOut(BaseModel):
    request: Request
    replayed: bool


class ApproveOut(BaseModel):
    request: Request
    fund: FundSummary


class PaymentOut(BaseModel):
    request: Request
    payment: Payment
    fund: FundSummary


class SummaryOut(BaseModel):
    funds: list[FundSummary]
    totals: Totals


# ---------- the one place that turns a tool call into a service call ----------

def _run(tool: str, fn, *args, **kwargs):
    """Resolve the caller from trusted config on every call, run the service, map errors."""
    conn = connect()
    try:
        caller = resolve_caller(conn, os.environ.get("FUNDING_STAFF_ID"))
        result = fn(conn, caller, *args, **kwargs)
        log.info("tool=%s staff=%s ok", tool, caller.staff_id)
        return result
    except FundingError as e:
        log.info("tool=%s error=%s %s", tool, e.code, e.message)
        body = e.to_dict()
        return CallToolResult(is_error=True, structured_content=body,
                              content=[TextContent(type="text", text=json.dumps(body))])
    finally:
        conn.close()


# ---------- tools ----------

@mcp.tool(annotations=READ)
def whoami() -> WhoAmI:
    """Show the current staff identity, role and nonprofit."""
    return _run("whoami", lambda conn, caller: service.whoami(caller))


@mcp.tool(annotations=READ)
def list_participants() -> ParticipantList:
    """List participants in your nonprofit."""
    return _run("list_participants", service.list_participants)


@mcp.tool(annotations=READ)
def list_funds() -> FundList:
    """List funds in your nonprofit with allocation, committed, paid and available amounts."""
    return _run("list_funds", service.list_funds)


@mcp.tool(annotations=WRITE)
def create_request(participant_id: Id, fund_id: Id, purpose: Purpose, amount_cents: Cents,
                   note: Text | None = None, client_request_id: Id | None = None) -> CreateOut:
    """Submit an assistance request (case workers only). It starts as pending and does not
    reserve funds. Reusing client_request_id with the same details returns the original request."""
    return _run("create_request", service.create_request, participant_id, fund_id, purpose,
                amount_cents, note=note, client_request_id=client_request_id)


@mcp.tool(annotations=WRITE)
def approve_request(request_id: Id) -> ApproveOut:
    """Approve a pending request and reserve its full amount from the fund (program managers only).
    Fails with INSUFFICIENT_FUNDS if the fund's available amount is too low."""
    return _run("approve_request", service.approve_request, request_id)


@mcp.tool(annotations=WRITE)
def reject_request(request_id: Id, reason: Text | None = None) -> RequestOut:
    """Reject a pending request (program managers only). Funding is unchanged."""
    return _run("reject_request", service.reject_request, request_id, reason=reason)


@mcp.tool(annotations=WRITE)
def record_payment(request_id: Id) -> PaymentOut:
    """Record a simulated full payment for an approved request (finance only). Moves the amount
    from committed to paid; available funding does not change. Succeeds once per request."""
    return _run("record_payment", service.record_payment, request_id)


@mcp.tool(annotations=READ)
def get_request(request_id: Id) -> RequestOut:
    """Get one request by id."""
    return _run("get_request", service.get_request, request_id)


@mcp.tool(annotations=READ)
def list_requests(status: Status | None = None, fund_id: Id | None = None,
                  participant_id: Id | None = None) -> RequestList:
    """List requests in your nonprofit, newest first, optionally filtered."""
    return _run("list_requests", service.list_requests, status=status, fund_id=fund_id,
                participant_id=participant_id)


@mcp.tool(annotations=READ)
def get_funding_summary(fund_id: Id | None = None) -> SummaryOut:
    """Get allocation, committed, paid and available amounts for one fund, or all funds if
    fund_id is omitted, with totals."""
    return _run("get_funding_summary", service.get_funding_summary, fund_id)


# ---------- startup ----------

def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    path = db_path()
    if not path.exists():
        log.error("Database not found at %s. Run: uv run python -m funding.seed", path)
        sys.exit(2)
    conn = connect(path)
    try:
        caller = resolve_caller(conn, os.environ.get("FUNDING_STAFF_ID"))  # SEC-01: fail fast
    except FundingError as e:
        log.error("Refusing to start: %s", e.message)
        sys.exit(2)
    finally:
        conn.close()
    log.info("Starting as %s (%s, %s), db=%s", caller.staff_id, caller.role, caller.nonprofit_id, path)
    mcp.run("stdio")


if __name__ == "__main__":
    main()
