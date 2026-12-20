"""Reproducible MCP client demo (no language model involved).

    uv run python scripts/demo_client.py

Uses its own database (data/demo.db), reset on every run, and launches one stdio server
process per fixture identity:
  discover tools -> create (cw_ana) -> approve (pm_ben) -> pay (fin_cara) -> summary (fin_cara)
"""

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

from funding.seed import reset

DB = Path(__file__).resolve().parents[1] / "data" / "demo.db"


def server(staff_id: str) -> StdioServerParameters:
    env = {**os.environ, "FUNDING_DB": str(DB), "FUNDING_STAFF_ID": staff_id}
    return StdioServerParameters(command=sys.executable, args=["-m", "funding.server"], env=env)


async def call(staff_id: str, tool: str, args: dict | None = None) -> dict:
    async with Client(server(staff_id)) as client:
        result = await client.call_tool(tool, args or {})
    if result.is_error:
        raise SystemExit(f"{tool} failed: {result.structured_content or result.content}")
    return result.structured_content


def show(title: str, data) -> None:
    print(f"\n=== {title} ===")
    print(json.dumps(data, indent=2))


async def main() -> None:
    reset(DB)

    async with Client(server("cw_ana")) as client:
        tools = (await client.list_tools()).tools
    show("1. Discovered tools", [t.name for t in tools])

    created = await call("cw_ana", "create_request", {
        "participant_id": "p_bridge_1", "fund_id": "f_bridge_rent",
        "purpose": "rent", "amount_cents": 30_000, "note": "December rent shortfall"})
    req_id = created["request"]["id"]
    show("2. cw_ana creates request", created["request"])

    approved = await call("pm_ben", "approve_request", {"request_id": req_id})
    show("3. pm_ben approves -> fund", approved["fund"])

    paid = await call("fin_cara", "record_payment", {"request_id": req_id})
    show("4. fin_cara records payment", paid["payment"])

    summary = await call("fin_cara", "get_funding_summary", {"fund_id": "f_bridge_rent"})
    show("5. Final funding summary", summary)

    f = summary["funds"][0]
    print(f"\nRent fund: allocation {f['allocation_display']}, committed {f['committed_display']}, "
          f"paid {f['paid_display']}, available {f['available_display']}")


if __name__ == "__main__":
    asyncio.run(main())
