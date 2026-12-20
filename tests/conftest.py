import pytest

from funding import service
from funding.auth import resolve_caller
from funding.db import connect
from funding.seed import reset


@pytest.fixture
def db_path(tmp_path):
    return reset(tmp_path / "test.db")


@pytest.fixture
def conn(db_path):
    c = connect(db_path)
    yield c
    c.close()


@pytest.fixture
def as_(conn):
    """as_('cw_ana') -> Caller resolved from the seeded staff table."""
    return lambda staff_id: resolve_caller(conn, staff_id)


@pytest.fixture
def new_request(conn, as_):
    """Create a pending request as a case worker and return its id."""
    def make(amount_cents=30_000, fund_id="f_bridge_rent", staff="cw_ana", participant="p_bridge_1"):
        out = service.create_request(conn, as_(staff), participant, fund_id, "rent", amount_cents)
        return out["request"]["id"]
    return make


def fund(conn, caller, fund_id):
    return service.get_funding_summary(conn, caller, fund_id)["funds"][0]


def snapshot(conn):
    """Full business state, used to prove a failed call changed nothing (NFR-03)."""
    return (
        conn.execute("SELECT * FROM requests ORDER BY id").fetchall(),
        conn.execute("SELECT * FROM payments ORDER BY id").fetchall(),
    )
