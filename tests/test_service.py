"""State transitions, funding math, insufficient funds, retries, validation (spec §2, §6)."""

import pytest
from conftest import fund, snapshot

from funding import service
from funding.errors import FundingError


def expect_error(code, fn, *args, **kwargs):
    with pytest.raises(FundingError) as exc:
        fn(*args, **kwargs)
    assert exc.value.code == code, exc.value.message
    return exc.value


# AC-01..03: the business-case example, end to end at the service layer.
def test_full_lifecycle_matches_business_example(conn, as_):
    cw, pm, fin = as_("cw_ana"), as_("pm_ben"), as_("fin_cara")

    created = service.create_request(conn, cw, "p_bridge_1", "f_bridge_rent", "rent", 30_000)
    req_id = created["request"]["id"]
    assert created["request"]["status"] == "pending"
    assert created["replayed"] is False
    f = fund(conn, cw, "f_bridge_rent")  # FR-03: submission reserves nothing
    assert (f["committed_cents"], f["paid_cents"], f["available_cents"]) == (0, 0, 1_000_000)

    approved = service.approve_request(conn, pm, req_id)
    assert approved["request"]["status"] == "approved"
    assert approved["request"]["decided_by"] == "pm_ben"
    f = approved["fund"]
    assert (f["committed_cents"], f["paid_cents"], f["available_cents"]) == (30_000, 0, 970_000)
    assert f["available_display"] == "$9,700.00"

    paid = service.record_payment(conn, fin, req_id)
    assert paid["request"]["status"] == "paid"
    assert paid["request"]["paid_at"] is not None
    assert paid["payment"]["amount_cents"] == 30_000
    f = paid["fund"]
    assert (f["committed_cents"], f["paid_cents"], f["available_cents"]) == (0, 30_000, 970_000)


# AC-04, FR-07
def test_payment_retry_fails_and_does_not_pay_twice(conn, as_, new_request):
    req_id = new_request()
    service.approve_request(conn, as_("pm_ben"), req_id)
    service.record_payment(conn, as_("fin_cara"), req_id)
    before = snapshot(conn)

    err = expect_error("INVALID_TRANSITION", service.record_payment, conn, as_("fin_cara"), req_id)
    assert err.details["current_status"] == "paid"
    assert snapshot(conn) == before
    assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1


# AC-05, A-04
def test_repeated_approval_does_not_double_commit(conn, as_, new_request):
    req_id = new_request()
    service.approve_request(conn, as_("pm_ben"), req_id)
    expect_error("INVALID_TRANSITION", service.approve_request, conn, as_("pm_ben"), req_id)
    assert fund(conn, as_("pm_ben"), "f_bridge_rent")["committed_cents"] == 30_000


# AC-06
def test_approval_over_allocation_is_insufficient(conn, as_, new_request):
    req_id = new_request(60_000, "f_bridge_util")  # $600 against a $500 fund
    err = expect_error("INSUFFICIENT_FUNDS", service.approve_request, conn, as_("pm_ben"), req_id)
    assert err.details == {"available_cents": 50_000, "amount_cents": 60_000}
    assert service.get_request(conn, as_("pm_ben"), req_id)["request"]["status"] == "pending"


# AC-07: committed money counts against availability; exact boundary is allowed.
def test_second_approval_sees_first_reservation(conn, as_, new_request):
    pm = as_("pm_ben")
    first, second, exact = new_request(30_000, "f_bridge_util"), new_request(30_000, "f_bridge_util"), new_request(20_000, "f_bridge_util")
    service.approve_request(conn, pm, first)
    err = expect_error("INSUFFICIENT_FUNDS", service.approve_request, conn, pm, second)
    assert err.details["available_cents"] == 20_000
    service.approve_request(conn, pm, exact)  # exactly the remaining $200
    assert fund(conn, pm, "f_bridge_util")["available_cents"] == 0


def test_paid_money_still_counts_against_availability(conn, as_, new_request):
    pm, fin = as_("pm_ben"), as_("fin_cara")
    first = new_request(40_000, "f_bridge_util")
    service.approve_request(conn, pm, first)
    service.record_payment(conn, fin, first)
    second = new_request(20_000, "f_bridge_util")
    expect_error("INSUFFICIENT_FUNDS", service.approve_request, conn, pm, second)


# AC-08
def test_reject_leaves_funding_unchanged_and_is_final(conn, as_, new_request):
    pm = as_("pm_ben")
    req_id = new_request()
    before = fund(conn, pm, "f_bridge_rent")
    out = service.reject_request(conn, pm, req_id, reason="Duplicate of earlier request")
    assert out["request"]["status"] == "rejected"
    assert out["request"]["decision_reason"] == "Duplicate of earlier request"
    assert fund(conn, pm, "f_bridge_rent") == before
    expect_error("INVALID_TRANSITION", service.approve_request, conn, pm, req_id)
    expect_error("INVALID_TRANSITION", service.reject_request, conn, pm, req_id)
    expect_error("INVALID_TRANSITION", service.record_payment, conn, as_("fin_cara"), req_id)


# AC-09
def test_cannot_pay_pending_request(conn, as_, new_request):
    req_id = new_request()
    err = expect_error("INVALID_TRANSITION", service.record_payment, conn, as_("fin_cara"), req_id)
    assert err.details["current_status"] == "pending"


def test_cannot_reject_approved_request(conn, as_, new_request):
    req_id = new_request()
    service.approve_request(conn, as_("pm_ben"), req_id)
    expect_error("INVALID_TRANSITION", service.reject_request, conn, as_("pm_ben"), req_id)


# AC-14
@pytest.mark.parametrize("field,value", [
    ("amount_cents", 0),
    ("amount_cents", -5),
    ("amount_cents", 12.5),
    ("amount_cents", "300"),
    ("amount_cents", True),
    ("amount_cents", 100_000_001),
    ("purpose", "vacation"),
    ("note", "x" * 501),
    ("participant_id", ""),
    ("fund_id", None),
])
def test_invalid_create_inputs_are_rejected(conn, as_, field, value):
    args = {"participant_id": "p_bridge_1", "fund_id": "f_bridge_rent", "purpose": "rent", "amount_cents": 30_000}
    args[field] = value
    err = expect_error("VALIDATION_ERROR", service.create_request, conn, as_("cw_ana"), **args)
    assert err.details["field"] == field
    assert conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0


def test_max_amount_and_one_cent_are_accepted(conn, as_, new_request):
    new_request(1)
    new_request(100_000_000)


def test_unknown_request_and_fund_are_not_found(conn, as_):
    expect_error("NOT_FOUND", service.get_request, conn, as_("cw_ana"), "req_missing")
    expect_error("NOT_FOUND", service.get_funding_summary, conn, as_("cw_ana"), "f_missing")
    expect_error("NOT_FOUND", service.create_request, conn, as_("cw_ana"), "p_bridge_1", "f_missing", "rent", 100)


def test_invalid_status_filter(conn, as_):
    expect_error("VALIDATION_ERROR", service.list_requests, conn, as_("cw_ana"), status="done")


# AC-17, FR-11
def test_client_request_id_replay_and_conflict(conn, as_):
    cw = as_("cw_ana")
    args = ("p_bridge_1", "f_bridge_rent", "rent", 30_000)
    first = service.create_request(conn, cw, *args, client_request_id="abc-1")
    again = service.create_request(conn, cw, *args, client_request_id="abc-1")
    assert again["replayed"] is True
    assert again["request"]["id"] == first["request"]["id"]
    assert conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 1

    expect_error("CONFLICT", service.create_request, conn, cw,
                 "p_bridge_1", "f_bridge_rent", "rent", 99_999, client_request_id="abc-1")
    assert conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 1


def test_list_requests_filters_and_summary_totals(conn, as_, new_request):
    pm = as_("pm_ben")
    a = new_request(10_000, "f_bridge_rent")
    b = new_request(20_000, "f_bridge_util", participant="p_bridge_2")
    service.approve_request(conn, pm, a)

    assert [r["id"] for r in service.list_requests(conn, pm, status="pending")["requests"]] == [b]
    assert [r["id"] for r in service.list_requests(conn, pm, fund_id="f_bridge_rent")["requests"]] == [a]
    assert [r["id"] for r in service.list_requests(conn, pm, participant_id="p_bridge_2")["requests"]] == [b]
    assert len(service.list_requests(conn, pm)["requests"]) == 2

    summary = service.get_funding_summary(conn, pm)
    assert [f["fund_id"] for f in summary["funds"]] == ["f_bridge_rent", "f_bridge_util"]
    assert summary["totals"] == {
        "allocation_cents": 1_050_000, "committed_cents": 10_000,
        "paid_cents": 0, "available_cents": 1_040_000,
    }


def test_format_cents():
    assert service.format_cents(0) == "$0.00"
    assert service.format_cents(5) == "$0.05"
    assert service.format_cents(1_000_000) == "$10,000.00"
    assert service.format_cents(-12_345) == "-$123.45"
