"""Leaving the table: CLOSE for every seat of a fully booked fixed-seat cash session, resumable.

A CLOSE resent to the ledger is recognised by a digest of the event alone, so
a posting of a seat that has already left can be altered afterwards without a
resend noticing. Before anything is written here, the whole table is therefore
examined on every call, however the last call ended: the expected books are
rebuilt from the read-only source records (as in `cash_reconcile`), a CLOSE is
added to them for each seat the target already shows as having left, and the
target is compared with them row by row: registration, hands, events with
their details, postings, balances, equity samples, status. Any difference
leaves the target untouched and is located; nothing stored is repeated.

Then, in seat order, each seat still at the table gets one CLOSE through the
ledger's own entry, carrying off the stack the checked records end with. Each
seat is its own submission. A refusal stops at once and keeps what was booked;
an interruption is repaired by calling again. Success is reported only after
every seat has left and the target has been compared once more. A further call
adds nothing.

Nothing is written but through the ledger's `submit`: no table is edited, no
books are repaired, no top-up, rebuy or STOP is produced. One writer is
assumed. `cash_reconcile.reconcile` is unchanged: it stays read-only and
refuses a session of which any seat has left.

The ledger module is handed in as `api`, as for `cash_reconcile`, with
`close_event` in addition.
"""

import sqlite3
from dataclasses import dataclass

from .cash_feed import FeedPlan
from .cash_ledger_view import APPLICATION_ID, SCHEMA_VERSION
from .cash_reconcile import (
    SeatScore,
    _compare,
    _input_error,
    _registration_digest,
    _registration_types,
    _registration_values,
    _replay,
    _score,
    _source_readable,
)
from .hand_store import HandStore

_UNVERIFIABLE = ("target_unverifiable", "target")


@dataclass(frozen=True)
class Leave:
    """`closed` seats left in this call, `already` had left before it; `scores` only when `ok`."""

    ok: bool
    code: str = "ok"
    path: str = ""
    closed: int = 0
    already: int = 0
    scores: tuple[SeatScore, ...] = ()


def _registration(db, plan: FeedPlan):
    """The target's registration against the plan; returns the seats that have left, or (code, place).

    As the feed's check, except that a seat may have left: status completed, one event further on.
    """
    rules = dict(plan.rules)
    table = db.execute(
        "SELECT rake_bps, rake_cap_cents FROM tables WHERE table_id = ?", (plan.table_id,)).fetchone()
    if table is None:
        return "unknown_table", "table"
    roster = dict(db.execute(
        "SELECT seat, trajectory_id FROM table_seats WHERE table_id = ?", (plan.table_id,)))
    for i, (seat, owner) in enumerate(plan.seats):
        if seat not in roster or roster[seat] != owner:
            return "seat_mapping_mismatch", f"plan.seats[{i}]"
    if len(roster) != len(plan.seats):
        return "seat_mapping_mismatch", f"plan.seats[{len(plan.seats)}]"
    left = []
    for i, (seat, owner) in enumerate(plan.seats):
        row = db.execute(
            "SELECT planned_hands, big_blind_cents, status, suspended, fault, next_seq, hands_played"
            " FROM trajectories WHERE trajectory_id = ?", (owner,)).fetchone()
        place = f"plan.seats[{i}]"
        if row is None:
            return "unknown_trajectory", place
        if row[0] != plan.planned_hands:
            return "planned_hands_mismatch", place
        if row[1] != rules["bb"]:
            return "big_blind_mismatch", place
        if row[2] not in ("open", "completed") or row[3] or row[4]:
            return "target_not_open", place
        gone = row[2] == "completed"
        if row[5] != plan.first_hand_seq + row[6] + gone:
            return "sequence_mismatch", place
        if gone:
            left.append(seat)
    overrides = {
        hand_no: (bps, cap) for hand_no, bps, cap in db.execute(
            "SELECT hand_no, rake_bps, rake_cap_cents FROM table_rake WHERE table_id = ?", (plan.table_id,))}
    for hand_no in range(1, plan.planned_hands + 1):
        if tuple(overrides.get(hand_no, table)) != (rules["rake_bps"], rules["cap"]):
            return "rake_config_mismatch", f"hand[{hand_no}]"
    return left


def _read(db, work):
    """Run `work(db)` inside a transaction that is rolled back.

    (code, place) if the target cannot be read or is not a cash ledger of the expected schema.
    """
    try:
        if db.in_transaction:
            return _UNVERIFIABLE
        db.execute("BEGIN")
        try:
            # the same file identity the feed and the reconciliation insist on, on every read
            app = db.execute("PRAGMA application_id").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if (app, version) != (APPLICATION_ID, SCHEMA_VERSION):
                return _UNVERIFIABLE
            return work(db)
        finally:
            db.execute("ROLLBACK")
    except sqlite3.Error:
        return _UNVERIFIABLE


def _refusal(found) -> bool:
    return type(found) is tuple and len(found) == 2 and type(found[0]) is str


def leave_session(store: HandStore, ledger, plan: FeedPlan, funding, api) -> Leave:
    """`funding` gives (starting bankroll, buy-in) in cents for each seat of the plan, in seat order."""
    if found := _input_error(plan, funding):
        return Leave(False, *found)
    if not _source_readable(store):
        return Leave(False, "source_unverifiable", "source")
    db = getattr(ledger, "_db", None)
    if type(db) is not sqlite3.Connection:
        return Leave(False, *_UNVERIFIABLE)
    expected = api.CashLedger(":memory:")
    try:  # the fresh ledger is closed on every way out; the caller's ledger is left open
        try:
            found = _replay(store, expected, plan, funding, api)
            final = None if found else store.records(plan.session_id)[-1]["seats"]
        except sqlite3.Error:
            return Leave(False, "source_unverifiable", "source")
        if found:
            return Leave(False, *found)

        def close_event(seat):
            start, buyin = funding[seat]
            stack = final[seat]["stack_after"]
            return api.close_event(
                plan.seats[seat][1], plan.first_hand_seq + plan.planned_hands, plan.planned_hands + 1,
                stack, start - buyin + stack, stack)

        def expect_left(seat):
            if expected.submit(close_event(seat)).status != "accepted":
                raise AssertionError("the expected books refuse a CLOSE the checked records call for")

        # 1. everything already booked, seats that have left included
        def before(db):
            found = _registration_types(db, plan) or _registration_values(db, plan)
            if found:
                return found
            left = _registration(db, plan)
            if _refusal(left):
                return left
            for seat in left:
                expect_left(seat)
            return _registration_digest(db, plan, api) or _compare(expected._db, db, plan) or left

        left = _read(db, before)
        if _refusal(left):
            return Leave(False, *left)

        # 2. one CLOSE for each seat still at the table, in seat order
        closed = 0
        for seat, _ in plan.seats:
            if seat in left:
                continue
            answer = ledger.submit(close_event(seat))
            if answer.status != "accepted":
                return Leave(False, answer.code, f"plan.seats[{seat}]", closed, len(left))
            expect_left(seat)
            closed += 1

        # 3. the whole table once more, now that everyone has left
        def after(db):
            found = _registration_types(db, plan) or _registration_values(db, plan)
            if found:
                return found
            gone = _registration(db, plan)
            if _refusal(gone):
                return gone
            if len(gone) != len(plan.seats):
                return "target_not_open", f"plan.seats[{min(set(range(len(plan.seats))) - set(gone))}]"
            found = _registration_digest(db, plan, api) or _compare(expected._db, db, plan)
            if found:
                return found
            big_blind = dict(plan.rules)["bb"]
            return [
                _score(seat, owner, db.execute(
                    "SELECT seq, equity_cents FROM equity_samples WHERE trajectory_id = ? ORDER BY seq",
                    (owner,)).fetchall(), big_blind, plan.planned_hands)
                for seat, owner in plan.seats]

        scores = _read(db, after)
        if _refusal(scores):
            return Leave(False, *scores, closed, len(left))
        return Leave(True, "ok", "", closed, len(left), tuple(scores))
    finally:
        expected.close()
