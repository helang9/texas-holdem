"""The target cash ledger as a feed sees it: checked and written through one connection.

The cash ledger has no public way to read back a table's registration or a
trajectory's big blind, and a hand submitted to it carries no big blind at
all: scores are converted with the value given at OPEN. So a feed cannot leave
these to be refused hand by hand.

`LedgerTarget` wraps one ledger instance. `check` reads through that
instance's own connection, the very one `submit_hand` will write through, so
the check and the hands cannot land in different files whatever paths or
working directories are in play. It only runs SELECTs inside a transaction it
rolls back; it never writes and never probes by trying a write. A ledger
whose connection cannot be reached, is closed, is in the middle of something,
or is not of the expected schema is refused, not guessed at.

Schema: application id 0x44303142, version 2 (the ledger accepted in PR #4).
"""

import sqlite3

APPLICATION_ID = 0x44303142
SCHEMA_VERSION = 2
_UNVERIFIABLE = ("target_unverifiable", "target")


class LedgerTarget:
    """`api` supplies the ledger's `TableHand` and `SeatResult` types (its module will do)."""

    def __init__(self, ledger, api):
        self._ledger = ledger
        self.SeatResult, self.TableHand = api.SeatResult, api.TableHand

    def submit_hand(self, hand):
        return self._ledger.submit_hand(hand)

    def check(self, plan) -> tuple[str, str] | None:
        """(code, place) of the first way this ledger does not fit `plan`, else None."""
        db = getattr(self._ledger, "_db", None)
        if type(db) is not sqlite3.Connection:
            return _UNVERIFIABLE
        try:
            if db.in_transaction:
                return _UNVERIFIABLE
            db.execute("BEGIN")
            try:
                return _check(db, plan)
            finally:
                db.execute("ROLLBACK")
        except sqlite3.Error:
            return _UNVERIFIABLE


def _check(db, plan) -> tuple[str, str] | None:
    app = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if (app, version) != (APPLICATION_ID, SCHEMA_VERSION):
        return _UNVERIFIABLE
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
            "SELECT planned_hands, big_blind_cents, status, suspended, fault, next_seq, hands_played"
            " FROM trajectories WHERE trajectory_id = ?", (owner,),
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
        # with nothing but hands after the opening events, hand k sits at first_hand_seq + k - 1
        if row[5] != plan.first_hand_seq + row[6]:
            return "sequence_mismatch", place

    overrides = {
        hand_no: (bps, cap) for hand_no, bps, cap in db.execute(
            "SELECT hand_no, rake_bps, rake_cap_cents FROM table_rake WHERE table_id = ?",
            (plan.table_id,))}
    for hand_no in range(1, plan.planned_hands + 1):
        if tuple(overrides.get(hand_no, table)) != (rules["rake_bps"], rules["cap"]):
            return "rake_config_mismatch", f"hand[{hand_no}]"
    return None
