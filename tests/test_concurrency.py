"""AC-16, NFR-02: competing approvals cannot overspend a fund.

Each thread uses its own SQLite connection (like separate server processes would),
and all threads are released at the same instant by a barrier.
"""

import threading

import pytest

from funding import service
from funding.auth import resolve_caller
from funding.db import connect
from funding.errors import FundingError


@pytest.mark.parametrize("attempt", range(20))  # repeat to shake out timing-dependent failures
def test_competing_approvals_never_overspend(db_path, conn, as_, attempt):
    # Ten $100 requests against the $500 utility fund.
    cw = as_("cw_ana")
    ids = [service.create_request(conn, cw, "p_bridge_1", "f_bridge_util", "utilities", 10_000)["request"]["id"]
           for _ in range(10)]

    barrier = threading.Barrier(len(ids))
    results: list[str] = []
    lock = threading.Lock()

    def approve(request_id):
        c = connect(db_path)
        try:
            pm = resolve_caller(c, "pm_ben")
            barrier.wait()
            try:
                service.approve_request(c, pm, request_id)
                outcome = "approved"
            except FundingError as e:
                outcome = e.code
        finally:
            c.close()
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=approve, args=(i,)) for i in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(results) == ["INSUFFICIENT_FUNDS"] * 5 + ["approved"] * 5
    f = service.get_funding_summary(conn, as_("pm_ben"), "f_bridge_util")["funds"][0]
    assert f["committed_cents"] == 50_000
    assert f["available_cents"] == 0


def test_competing_payments_pay_once(db_path, conn, as_):
    req_id = service.create_request(conn, as_("cw_ana"), "p_bridge_1", "f_bridge_rent", "rent", 30_000)["request"]["id"]
    service.approve_request(conn, as_("pm_ben"), req_id)

    barrier = threading.Barrier(5)
    results: list[str] = []
    lock = threading.Lock()

    def pay():
        c = connect(db_path)
        try:
            fin = resolve_caller(c, "fin_cara")
            barrier.wait()
            try:
                service.record_payment(c, fin, req_id)
                outcome = "paid"
            except FundingError as e:
                outcome = e.code
        finally:
            c.close()
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=pay) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(results) == ["INVALID_TRANSITION"] * 4 + ["paid"]
    assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
