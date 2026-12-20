"""End to end through MCP over stdio (AC-13, AC-19). Each identity is a separate server process,
exactly as a real client config would launch it."""

import asyncio
import os
import subprocess
import sys

from mcp import Client, StdioServerParameters


def params(db_path, staff_id=None):
    env = {**os.environ, "FUNDING_DB": str(db_path)}
    env.pop("FUNDING_STAFF_ID", None)
    if staff_id:
        env["FUNDING_STAFF_ID"] = staff_id
    return StdioServerParameters(command=sys.executable, args=["-m", "funding.server"], env=env)


async def call(db_path, staff_id, tool, args=None):
    async with Client(params(db_path, staff_id)) as client:
        return await client.call_tool(tool, args or {})


# AC-19
def test_full_workflow_over_stdio(db_path):
    async def scenario():
        async with Client(params(db_path, "cw_ana")) as cw:
            tools = await cw.list_tools()
            names = {t.name for t in tools.tools}
            assert names == {"whoami", "list_participants", "list_funds", "create_request",
                             "approve_request", "reject_request", "record_payment", "get_request",
                             "list_requests", "get_funding_summary"}
            assert all(t.output_schema for t in tools.tools)

            created = await cw.call_tool("create_request", {
                "participant_id": "p_bridge_1", "fund_id": "f_bridge_rent",
                "purpose": "rent", "amount_cents": 30_000})
            assert not created.is_error
            req_id = created.structured_content["request"]["id"]

            # Wrong role through MCP: structured error, no state change.
            denied = await cw.call_tool("approve_request", {"request_id": req_id})
            assert denied.is_error
            assert denied.structured_content["error"]["code"] == "FORBIDDEN"

            # Schema rejects a non-integer amount before the service runs.
            bad = await cw.call_tool("create_request", {
                "participant_id": "p_bridge_1", "fund_id": "f_bridge_rent",
                "purpose": "rent", "amount_cents": 12.5})
            assert bad.is_error

            # C-02: an injected identity/role argument is ignored and grants nothing.
            sneaky = await cw.call_tool("approve_request", {"request_id": req_id, "role": "program_manager",
                                                            "staff_id": "pm_ben"})
            assert sneaky.structured_content["error"]["code"] == "FORBIDDEN"

        approved = await call(db_path, "pm_ben", "approve_request", {"request_id": req_id})
        assert approved.structured_content["fund"]["available_cents"] == 970_000

        paid = await call(db_path, "fin_cara", "record_payment", {"request_id": req_id})
        assert paid.structured_content["request"]["status"] == "paid"

        retry = await call(db_path, "fin_cara", "record_payment", {"request_id": req_id})
        assert retry.structured_content["error"]["code"] == "INVALID_TRANSITION"

        other = await call(db_path, "pm_eli", "get_request", {"request_id": req_id})
        assert other.structured_content["error"]["code"] == "NOT_FOUND"

        summary = await call(db_path, "fin_cara", "get_funding_summary", {"fund_id": "f_bridge_rent"})
        f = summary.structured_content["funds"][0]
        assert (f["committed_cents"], f["paid_cents"], f["available_cents"]) == (0, 30_000, 970_000)

    asyncio.run(scenario())


# AC-13: the server refuses to start without a valid identity, and says why on stderr.
def test_server_refuses_to_start_without_valid_identity(db_path):
    for staff_id in (None, "nobody"):
        p = params(db_path, staff_id)
        proc = subprocess.run([p.command, *p.args], env=p.env, input="", capture_output=True, check=False,
                              text=True, timeout=30)
        assert proc.returncode == 2
        assert proc.stdout == ""  # nothing leaks onto the protocol channel
        assert "Refusing to start" in proc.stderr
