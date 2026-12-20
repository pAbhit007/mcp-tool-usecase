"""Reset the database and load synthetic seed data (NFR-05).

Run with:  uv run python -m funding.seed
This is separate from server startup; the server never resets data.
"""

import sys
from pathlib import Path

from funding.db import connect, create_schema, db_path

NONPROFITS = [
    ("np_bridge", "Community Bridge"),
    ("np_harbor", "Harbor Aid"),
]

STAFF = [
    ("cw_ana", "np_bridge", "Ana Case", "case_worker"),
    ("pm_ben", "np_bridge", "Ben Manager", "program_manager"),
    ("fin_cara", "np_bridge", "Cara Finance", "finance"),
    ("cw_dev", "np_harbor", "Dev Case", "case_worker"),
    ("pm_eli", "np_harbor", "Eli Manager", "program_manager"),
    ("fin_fay", "np_harbor", "Fay Finance", "finance"),
]

PARTICIPANTS = [
    ("p_bridge_1", "np_bridge", "Jordan Rivera"),
    ("p_bridge_2", "np_bridge", "Sam Okafor"),
    ("p_harbor_1", "np_harbor", "Lee Chen"),
]

FUNDS = [
    ("f_bridge_rent", "np_bridge", "Rent Relief Grant", 1_000_000),  # $10,000.00
    ("f_bridge_util", "np_bridge", "Utility Assistance Grant", 50_000),  # $500.00
    ("f_harbor_general", "np_harbor", "General Emergency Grant", 500_000),  # $5,000.00
]


def reset(path: Path | None = None) -> Path:
    path = Path(path or db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    conn = connect(path)
    try:
        create_schema(conn)
        conn.execute("BEGIN")
        conn.executemany("INSERT INTO nonprofits VALUES (?, ?)", NONPROFITS)
        conn.executemany("INSERT INTO staff VALUES (?, ?, ?, ?)", STAFF)
        conn.executemany("INSERT INTO participants VALUES (?, ?, ?)", PARTICIPANTS)
        conn.executemany("INSERT INTO funds VALUES (?, ?, ?, ?)", FUNDS)
        conn.execute("COMMIT")
    finally:
        conn.close()
    return path


if __name__ == "__main__":
    print(f"Database reset and seeded: {reset()}", file=sys.stderr)
