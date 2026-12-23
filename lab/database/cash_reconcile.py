"""Read-only reconciliation of a fully booked cash session, before anyone leaves the table.

The ledger's resend check only compares a stored digest of each hand; its
drawdown is read from separate equity samples. A sample lost or altered after
booking is therefore not noticed by a resend, nor by CLOSE. This module looks
at everything that was booked.

Inputs: the source hand store and the plan used for the feed, the bankroll and
buy-in each seat started with, and the ledger to examine. From the source
records (checked, and settled independently) and those inputs, the expected
books are rebuilt by replaying the session into a fresh ledger in memory.
Then, seat by seat, the examined ledger is compared with it: registration and
opening terms, whole hands, events with their details, postings, account
balances, every equity sample, and the absence of faults.

Only a session that is completely booked and still at the table is examined:
every trajectory open, not suspended, without fault. The source store and the
examined ledger are only read: nothing is written, repaired, resent or closed.
The examined ledger is read through its own connection, inside a transaction
that is rolled back.

The first difference is reported as a code and a place naming the table of the
ledger file, the seat and the sequence or other key. No scores are given
unless everything agrees. When it does, net result, bb/100 over the planned
hands and maximum drawdown are computed here from the equity samples in
sequence order, not taken from the ledger's summary. Values, cards, seeds and
record text never appear in a result.

The ledger module is not imported: it is handed in as `api` (`CashLedger`,
`TableSpec`, `open_event`, `buyin_event`, `TableHand`, `SeatResult`).
"""

import sqlite3
from dataclasses import dataclass
from fractions import Fraction

from .cash_feed import FeedPlan, feed_session
from .cash_ledger_view import LedgerTarget, _check
from .hand_store import HandStore


@dataclass(frozen=True)
class SeatScore:
    seat: int
    trajectory_id: str
    equity_cents: tuple[tuple[int, int], ...]  # (sequence number, equity)
    net_cents: int
    bb_per_100_planned: Fraction
    max_drawdown: Fraction


@dataclass(frozen=True)
class Reconciliation:
    """`scores` is empty unless `ok`."""

    ok: bool
    code: str = "ok"
    path: str = ""
    scores: tuple[SeatScore, ...] = ()


# table, key columns, compared columns, the column that selects this session's rows
_PER_TRAJECTORY = (
    ("trajectories", (), ("planned_hands", "big_blind_cents", "buyin_cents", "allow_topup", "start_cents",
                          "status", "suspended", "fault", "next_seq", "hands_played")),
    ("events", ("seq",), ("unit_index", "type", "bank_after_cents", "table_after_cents", "detail_json",
                          "content_hash")),
    ("postings", ("seq", "line_no"), ("payer", "payee", "amount_cents")),
    ("balances", ("account",), ("cents",)),
    ("equity_samples", ("seq",), ("equity_cents",)),
)


def _rows(db, table, keys, values, column, value):
    names = ", ".join(keys + values)
    order = f" ORDER BY {', '.join(keys)}" if keys else ""
    found = {}
    for row in db.execute(f"SELECT {names} FROM {table} WHERE {column} = ?{order}", (value,)):
        found[row[:len(keys)]] = row[len(keys):]
    return found


def _first_difference(want, have, values, label):
    """Walk both in key order; `label(key)` names the row."""
    for key in sorted(set(want) | set(have)):
        if key not in have:
            return "missing_row", label(key)
        if key not in want:
            return "extra_row", label(key)
        for name, a, b in zip(values, want[key], have[key]):
            if a != b or type(a) is not type(b):
                return "value_mismatch", f"{label(key)}.{name}"
    return None


def _compare(want_db, have_db, plan: FeedPlan):
    hands = _first_difference(
        _rows(want_db, "hands", ("hand_no",), ("hand_hash",), "table_id", plan.table_id),
        _rows(have_db, "hands", ("hand_no",), ("hand_hash",), "table_id", plan.table_id),
        ("hand_hash",), lambda key: f"hands[hand_no={key[0]}]")
    if hands:
        if hands[0] == "missing_row":
            return "session_incomplete", hands[1]
        return hands
    for table, keys, values in _PER_TRAJECTORY:
        for seat, owner in plan.seats:
            def label(key, table=table, keys=keys, seat=seat):
                parts = [f"seat={seat}"] + [f"{name}={part}" for name, part in zip(keys, key)]
                return f"{table}[{','.join(parts)}]"

            found = _first_difference(
                _rows(want_db, table, keys, values, "trajectory_id", owner),
                _rows(have_db, table, keys, values, "trajectory_id", owner), values, label)
            if found:
                return found
    for seat, owner in plan.seats:
        if have_db.execute("SELECT 1 FROM fault_audit WHERE trajectory_id = ? LIMIT 1", (owner,)).fetchone():
            return "extra_row", f"fault_audit[seat={seat}]"
    return None


def _score(seat, owner, samples, big_blind, planned_hands) -> SeatScore:
    """From the first equity on, in sequence order."""
    first = peak = samples[0][1]
    drawdown = Fraction(0)
    for _, equity in samples:
        peak = max(peak, equity)
        if peak > 0:
            drawdown = max(drawdown, Fraction(peak - equity, peak))
    net = samples[-1][1] - first
    return SeatScore(seat, owner, tuple(samples), net, Fraction(net * 100, big_blind * planned_hands), drawdown)


def _expected(store, plan, funding, api):
    """The session replayed into a fresh ledger in memory, or a refusal."""
    if type(funding) is not tuple or len(funding) != len(plan.seats):
        return Reconciliation(False, "bad_funding", "funding")
    rules = dict(plan.rules)
    ledger = api.CashLedger(":memory:")
    try:
        spec = api.TableSpec(plan.table_id, plan.seats, rules["rake_bps"], rules["cap"])
        if ledger.register_table(spec).status != "accepted":
            return Reconciliation(False, "bad_plan", "plan")
        for i, ((_, owner), pair) in enumerate(zip(plan.seats, funding)):
            if (type(pair) is not tuple or len(pair) != 2
                    or any(type(x) is not int or x <= 0 for x in pair) or pair[1] > pair[0]):
                return Reconciliation(False, "bad_funding", f"funding[{i}]")
            start, buyin = pair
            opened = ledger.submit(api.open_event(owner, start, plan.planned_hands, rules["bb"], buyin))
            bought = ledger.submit(api.buyin_event(owner, 1, 1, buyin, start - buyin, buyin))
            if (opened.status, bought.status) != ("accepted", "accepted"):
                return Reconciliation(False, "bad_funding", f"funding[{i}]")
        fed = feed_session(store, LedgerTarget(ledger, api), plan)
        if not fed.ok:
            if (fed.code, fed.path) == ("stack_mismatch", "hand[1]"):
                # the source was sound; the buy-in given is not the stack the first hand started with
                stacks = store.records(plan.session_id)[0]["stacks"]
                for i, (_, buyin) in enumerate(funding):
                    if stacks[i] != buyin:
                        return Reconciliation(False, "bad_funding", f"funding[{i}]")
            return Reconciliation(False, fed.code, fed.path)
    except BaseException:
        ledger.close()
        raise
    return ledger


def reconcile(store: HandStore, ledger, plan: FeedPlan, funding, api) -> Reconciliation:
    """`funding` gives (starting bankroll, buy-in) in cents for each seat of the plan, in seat order."""
    expected = _expected(store, plan, funding, api)
    if isinstance(expected, Reconciliation):
        return expected
    try:
        db = getattr(ledger, "_db", None)
        if type(db) is not sqlite3.Connection:
            return Reconciliation(False, "target_unverifiable", "target")
        try:
            if db.in_transaction:
                return Reconciliation(False, "target_unverifiable", "target")
            db.execute("BEGIN")
            try:
                found = _check(db, plan) or _compare(expected._db, db, plan)
                if found:
                    return Reconciliation(False, *found)
                big_blind = dict(plan.rules)["bb"]
                scores = tuple(
                    _score(seat, owner, db.execute(
                        "SELECT seq, equity_cents FROM equity_samples WHERE trajectory_id = ? ORDER BY seq",
                        (owner,)).fetchall(), big_blind, plan.planned_hands)
                    for seat, owner in plan.seats)
                return Reconciliation(True, "ok", "", scores)
            finally:
                db.execute("ROLLBACK")
        except sqlite3.Error:
            return Reconciliation(False, "target_unverifiable", "target")
    finally:
        expected.close()
