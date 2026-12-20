"""Business rules (spec §2). Transport-independent: the MCP server and the tests both call these.

Every function takes the resolved Caller and scopes all SQL to caller.nonprofit_id (SEC-03).
Writes run in BEGIN IMMEDIATE so they are atomic and serialized (NFR-02, NFR-03).
"""

import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime

from funding.auth import CASE_WORKER, FINANCE, PROGRAM_MANAGER, Caller, require_role
from funding.errors import (
    CONFLICT,
    INSUFFICIENT_FUNDS,
    INVALID_TRANSITION,
    NOT_FOUND,
    VALIDATION_ERROR,
    FundingError,
)

PURPOSES = ("rent", "utilities", "transportation", "other")
STATUSES = ("pending", "approved", "rejected", "paid")
MAX_AMOUNT_CENTS = 100_000_000  # $1,000,000.00 (A-01)
MAX_TEXT = 500
MAX_ID = 64


# ---------- helpers ----------

def format_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100:,}.{cents % 100:02d}"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@contextmanager
def _write_tx(conn: sqlite3.Connection):
    """Take the database write lock before reading, so check-then-update is atomic."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _invalid(field: str, message: str) -> FundingError:
    return FundingError(VALIDATION_ERROR, f"{field}: {message}", {"field": field})


def _check_id(field: str, value) -> None:
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_ID:
        raise _invalid(field, f"must be a string of 1-{MAX_ID} characters")


def _check_text(field: str, value) -> None:
    if value is not None and (not isinstance(value, str) or len(value) > MAX_TEXT):
        raise _invalid(field, f"must be a string of at most {MAX_TEXT} characters")


def _check_amount(value) -> None:
    # bool is a subclass of int in Python, so exclude it explicitly.
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid("amount_cents", "must be an integer number of cents")
    if not 1 <= value <= MAX_AMOUNT_CENTS:
        raise _invalid("amount_cents", f"must be between 1 and {MAX_AMOUNT_CENTS}")


# ---------- row -> dict ----------

_REQUEST_SELECT = """
    SELECT r.*, p.recorded_at AS paid_at
    FROM requests r LEFT JOIN payments p ON p.request_id = r.id
"""


def _request_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "participant_id": row["participant_id"],
        "fund_id": row["fund_id"],
        "purpose": row["purpose"],
        "amount_cents": row["amount_cents"],
        "amount_display": format_cents(row["amount_cents"]),
        "note": row["note"],
        "status": row["status"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "decided_by": row["decided_by"],
        "decided_at": row["decided_at"],
        "decision_reason": row["decision_reason"],
        "paid_at": row["paid_at"],
    }


def _fund_rows(conn: sqlite3.Connection, nonprofit_id: str, fund_id: str | None = None) -> list[dict]:
    """Fund figures are computed from requests, never stored (spec §2.2)."""
    sql = """
        SELECT f.id, f.name, f.allocation_cents,
               COALESCE(SUM(CASE WHEN r.status = 'approved' THEN r.amount_cents END), 0) AS committed,
               COALESCE(SUM(CASE WHEN r.status = 'paid'     THEN r.amount_cents END), 0) AS paid
        FROM funds f LEFT JOIN requests r ON r.fund_id = f.id
        WHERE f.nonprofit_id = ?"""
    params: list = [nonprofit_id]
    if fund_id is not None:
        sql += " AND f.id = ?"
        params.append(fund_id)
    sql += " GROUP BY f.id ORDER BY f.id"
    out = []
    for row in conn.execute(sql, params):
        available = row["allocation_cents"] - row["committed"] - row["paid"]
        out.append({
            "fund_id": row["id"],
            "name": row["name"],
            "allocation_cents": row["allocation_cents"],
            "committed_cents": row["committed"],
            "paid_cents": row["paid"],
            "available_cents": available,
            "allocation_display": format_cents(row["allocation_cents"]),
            "committed_display": format_cents(row["committed"]),
            "paid_display": format_cents(row["paid"]),
            "available_display": format_cents(available),
        })
    return out


def _get_fund(conn, caller: Caller, fund_id: str) -> dict:
    rows = _fund_rows(conn, caller.nonprofit_id, fund_id)
    if not rows:
        raise FundingError(NOT_FOUND, f"Fund not found: {fund_id}")
    return rows[0]


def _load_request(conn, caller: Caller, request_id: str) -> sqlite3.Row:
    row = conn.execute(
        _REQUEST_SELECT + " WHERE r.id = ? AND r.nonprofit_id = ?",
        (request_id, caller.nonprofit_id),
    ).fetchone()
    if row is None:
        raise FundingError(NOT_FOUND, f"Request not found: {request_id}")
    return row


def _require_status(row: sqlite3.Row, expected: str, action: str) -> None:
    if row["status"] != expected:
        raise FundingError(
            INVALID_TRANSITION,
            f"Cannot {action} a request that is '{row['status']}' (must be '{expected}')",
            {"current_status": row["status"]},
        )


# ---------- reads (all roles) ----------

def whoami(caller: Caller) -> dict:
    return {
        "staff_id": caller.staff_id,
        "name": caller.name,
        "role": caller.role,
        "nonprofit_id": caller.nonprofit_id,
        "nonprofit_name": caller.nonprofit_name,
    }


def list_participants(conn, caller: Caller) -> dict:
    rows = conn.execute(
        "SELECT id, name FROM participants WHERE nonprofit_id = ? ORDER BY id",
        (caller.nonprofit_id,),
    )
    return {"participants": [{"id": r["id"], "name": r["name"]} for r in rows]}


def list_funds(conn, caller: Caller) -> dict:
    return {"funds": _fund_rows(conn, caller.nonprofit_id)}


def get_request(conn, caller: Caller, request_id: str) -> dict:
    _check_id("request_id", request_id)
    return {"request": _request_dict(_load_request(conn, caller, request_id))}


def list_requests(conn, caller: Caller, status=None, fund_id=None, participant_id=None) -> dict:
    if status is not None and status not in STATUSES:
        raise _invalid("status", f"must be one of {', '.join(STATUSES)}")
    sql = _REQUEST_SELECT + " WHERE r.nonprofit_id = ?"
    params: list = [caller.nonprofit_id]
    for column, value in (("status", status), ("fund_id", fund_id), ("participant_id", participant_id)):
        if value is not None:
            sql += f" AND r.{column} = ?"
            params.append(value)
    sql += " ORDER BY r.created_at DESC, r.rowid DESC"
    return {"requests": [_request_dict(r) for r in conn.execute(sql, params)]}


def get_funding_summary(conn, caller: Caller, fund_id: str | None = None) -> dict:
    if fund_id is not None:
        _check_id("fund_id", fund_id)
        funds = [_get_fund(conn, caller, fund_id)]
    else:
        funds = _fund_rows(conn, caller.nonprofit_id)
    totals = {
        key: sum(f[key] for f in funds)
        for key in ("allocation_cents", "committed_cents", "paid_cents", "available_cents")
    }
    return {"funds": funds, "totals": totals}


# ---------- writes ----------

def create_request(conn, caller: Caller, participant_id, fund_id, purpose, amount_cents,
                   note=None, client_request_id=None) -> dict:
    """FR-02, FR-03, FR-11. Creating a request never reserves money."""
    _check_id("participant_id", participant_id)
    _check_id("fund_id", fund_id)
    if purpose not in PURPOSES:
        raise _invalid("purpose", f"must be one of {', '.join(PURPOSES)}")
    _check_amount(amount_cents)
    _check_text("note", note)
    if client_request_id is not None:
        _check_id("client_request_id", client_request_id)
    require_role(caller, CASE_WORKER)

    with _write_tx(conn):
        if client_request_id is not None:
            existing = conn.execute(
                _REQUEST_SELECT + " WHERE r.created_by = ? AND r.client_request_id = ?",
                (caller.staff_id, client_request_id),
            ).fetchone()
            if existing is not None:
                same = (existing["participant_id"], existing["fund_id"], existing["purpose"],
                        existing["amount_cents"], existing["note"]) == (
                        participant_id, fund_id, purpose, amount_cents, note)
                if not same:
                    raise FundingError(
                        CONFLICT,
                        "client_request_id was already used with different request details",
                        {"request_id": existing["id"]},
                    )
                return {"request": _request_dict(existing), "replayed": True}

        if conn.execute("SELECT 1 FROM participants WHERE id = ? AND nonprofit_id = ?",
                        (participant_id, caller.nonprofit_id)).fetchone() is None:
            raise FundingError(NOT_FOUND, f"Participant not found: {participant_id}")
        if conn.execute("SELECT 1 FROM funds WHERE id = ? AND nonprofit_id = ?",
                        (fund_id, caller.nonprofit_id)).fetchone() is None:
            raise FundingError(NOT_FOUND, f"Fund not found: {fund_id}")

        request_id = "req_" + uuid.uuid4().hex
        conn.execute(
            """INSERT INTO requests (id, nonprofit_id, participant_id, fund_id, purpose, amount_cents,
                                     note, status, created_by, created_at, client_request_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
            (request_id, caller.nonprofit_id, participant_id, fund_id, purpose, amount_cents,
             note, caller.staff_id, _now(), client_request_id),
        )
        row = _load_request(conn, caller, request_id)
    return {"request": _request_dict(row), "replayed": False}


def approve_request(conn, caller: Caller, request_id) -> dict:
    """FR-04, NFR-02. Check availability and reserve in one locked transaction (spec §2.3)."""
    _check_id("request_id", request_id)
    require_role(caller, PROGRAM_MANAGER)

    with _write_tx(conn):
        row = _load_request(conn, caller, request_id)
        _require_status(row, "pending", "approve")
        fund = _get_fund(conn, caller, row["fund_id"])
        if row["amount_cents"] > fund["available_cents"]:
            raise FundingError(
                INSUFFICIENT_FUNDS,
                f"Fund {fund['fund_id']} has {fund['available_display']} available; "
                f"request needs {format_cents(row['amount_cents'])}",
                {"available_cents": fund["available_cents"], "amount_cents": row["amount_cents"]},
            )
        cur = conn.execute(
            """UPDATE requests SET status = 'approved', decided_by = ?, decided_at = ?
               WHERE id = ? AND status = 'pending'""",
            (caller.staff_id, _now(), request_id),
        )
        if cur.rowcount != 1:  # cannot happen while we hold the write lock; guard anyway
            raise FundingError(INVALID_TRANSITION, "Request changed during approval")
        row = _load_request(conn, caller, request_id)
        fund = _get_fund(conn, caller, row["fund_id"])
    return {"request": _request_dict(row), "fund": fund}


def reject_request(conn, caller: Caller, request_id, reason=None) -> dict:
    """FR-05. Rejection never changes fund figures."""
    _check_id("request_id", request_id)
    _check_text("reason", reason)
    require_role(caller, PROGRAM_MANAGER)

    with _write_tx(conn):
        row = _load_request(conn, caller, request_id)
        _require_status(row, "pending", "reject")
        conn.execute(
            """UPDATE requests SET status = 'rejected', decided_by = ?, decided_at = ?, decision_reason = ?
               WHERE id = ? AND status = 'pending'""",
            (caller.staff_id, _now(), reason, request_id),
        )
        row = _load_request(conn, caller, request_id)
    return {"request": _request_dict(row)}


def record_payment(conn, caller: Caller, request_id) -> dict:
    """FR-06, FR-07. Full amount, once. Moves committed -> paid; available is unchanged."""
    _check_id("request_id", request_id)
    require_role(caller, FINANCE)

    with _write_tx(conn):
        row = _load_request(conn, caller, request_id)
        _require_status(row, "approved", "pay")
        payment = {
            "id": "pay_" + uuid.uuid4().hex,
            "amount_cents": row["amount_cents"],
            "recorded_by": caller.staff_id,
            "recorded_at": _now(),
        }
        conn.execute(
            "INSERT INTO payments (id, request_id, amount_cents, recorded_by, recorded_at) VALUES (?, ?, ?, ?, ?)",
            (payment["id"], request_id, payment["amount_cents"], payment["recorded_by"], payment["recorded_at"]),
        )
        conn.execute("UPDATE requests SET status = 'paid' WHERE id = ? AND status = 'approved'", (request_id,))
        row = _load_request(conn, caller, request_id)
        fund = _get_fund(conn, caller, row["fund_id"])
    return {"request": _request_dict(row), "payment": payment, "fund": fund}
