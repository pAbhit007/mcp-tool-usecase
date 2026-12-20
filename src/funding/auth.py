"""Caller identity and role checks (SEC-01, SEC-02, SEC-04).

Identity comes only from trusted configuration (env FUNDING_STAFF_ID), never from
tool arguments. Role and nonprofit are always looked up from the staff table.
"""

import sqlite3
from dataclasses import dataclass

from funding.errors import FORBIDDEN, UNAUTHENTICATED, FundingError

CASE_WORKER = "case_worker"
PROGRAM_MANAGER = "program_manager"
FINANCE = "finance"


@dataclass(frozen=True)
class Caller:
    staff_id: str
    name: str
    role: str
    nonprofit_id: str
    nonprofit_name: str


def resolve_caller(conn: sqlite3.Connection, staff_id: str | None) -> Caller:
    if not staff_id:
        raise FundingError(UNAUTHENTICATED, "No staff identity configured (set FUNDING_STAFF_ID)")
    row = conn.execute(
        """SELECT s.id, s.name, s.role, s.nonprofit_id, n.name AS nonprofit_name
           FROM staff s JOIN nonprofits n ON n.id = s.nonprofit_id
           WHERE s.id = ?""",
        (staff_id,),
    ).fetchone()
    if row is None:
        raise FundingError(UNAUTHENTICATED, f"Unknown staff identity: {staff_id}")
    return Caller(row["id"], row["name"], row["role"], row["nonprofit_id"], row["nonprofit_name"])


def require_role(caller: Caller, *allowed: str) -> None:
    if caller.role not in allowed:
        raise FundingError(
            FORBIDDEN,
            f"Role '{caller.role}' cannot perform this action",
            {"role": caller.role, "allowed_roles": list(allowed)},
        )
