"""Read-only look at a target cash ledger file before a session is fed into it.

The cash ledger has no public way to read back a table's registration or a
trajectory's big blind, and a hand submitted to it carries no big blind at
all: scores are converted with the value given at OPEN. So a feed cannot leave
these to be refused hand by hand. This adapter opens the same file a second
time, read-only, and answers with parameterised queries. It never writes and
never probes by trying a write. A file that is not a cash ledger of the
expected schema is refused, not guessed at.

Schema: application id 0x44303142, version 2 (the ledger accepted in PR #4).
"""

import sqlite3
from contextlib import closing
from pathlib import Path

APPLICATION_ID = 0x44303142
SCHEMA_VERSION = 2


def check_target(path: str, plan) -> tuple[str, str] | None:
    """(code, place) of the first way the ledger at `path` does not fit `plan`, else None."""
    try:
        db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    except sqlite3.Error:
        return "target_unverifiable", "target"
    with closing(db):
        try:
            return _check(db, plan)
        except sqlite3.Error:
            return "target_unverifiable", "target"


def _check(db, plan) -> tuple[str, str] | None:
    db.execute("BEGIN")
    app = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if (app, version) != (APPLICATION_ID, SCHEMA_VERSION):
        return "target_unverifiable", "target"
    rules = dict(plan.rules)

    table = db.execute(
        "SELECT rake_bps, rake_cap_cents FROM tables WHERE table_id = ?", (plan.table_id,)
    ).fetchone()
    if table is None:
        return "unknown_table", "table"

    # the whole roster, not only the seats the plan names
    roster = dict(db.execute(
        "SELECT seat, trajectory_id FROM table_seats WHERE table_id = ?", (plan.table_id,)))
    for i, (seat, owner) in enumerate(plan.seats):
        if seat not in roster or roster[seat] != owner:
            return "seat_mapping_mismatch", f"plan.seats[{i}]"
    if len(roster) != len(plan.seats):
        return "seat_mapping_mismatch", f"plan.seats[{len(plan.seats)}]"

    for i, (_, owner) in enumerate(plan.seats):
        row = db.execute(
            "SELECT planned_hands, big_blind_cents, status, suspended, fault FROM trajectories"
            " WHERE trajectory_id = ?", (owner,),
        ).fetchone()
        place = f"plan.seats[{i}]"
        if row is None:
            return "unknown_trajectory", place
        if row[0] != plan.planned_hands:
            return "planned_hands_mismatch", place
        if row[1] != rules["bb"]:
            return "big_blind_mismatch", place
        if row[2] != "open" or row[3] or row[4]:
            return "target_not_open", place

    overrides = {
        hand_no: (bps, cap) for hand_no, bps, cap in db.execute(
            "SELECT hand_no, rake_bps, rake_cap_cents FROM table_rake WHERE table_id = ?",
            (plan.table_id,))}
    for hand_no in range(1, plan.planned_hands + 1):
        if tuple(overrides.get(hand_no, table)) != (rules["rake_bps"], rules["cap"]):
            return "rake_config_mismatch", f"hand[{hand_no}]"
    return None
