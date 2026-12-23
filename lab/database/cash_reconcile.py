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

The stored registration must also agree with itself: the digest kept with the
table is recomputed, with the ledger's own function, from the stored defaults,
the complete roster and every per-hand override. Rake terms are compared with
the plan by their effect on the planned hands, so an override that repeats the
table's terms, or lies beyond the planned hands, is no difference.

The first difference is reported as a code and a place naming the table of the
ledger file, the seat and the sequence or other key. A place is built only
from fixed names, known seats, integer keys and account names the expected
books also have; a stored key of the wrong kind or an unknown name is located
by its column and never repeated. Stored values are checked for their kind
before anything is sorted, added or compared. No scores are given
unless everything agrees. When it does, net result, bb/100 over the planned
hands and maximum drawdown are computed here from the equity samples in
sequence order, not taken from the ledger's summary. Values, cards, seeds and
record text never appear in a result.

The ledger module is not imported: it is handed in as `api` (`CashLedger`,
`TableSpec`, `spec_hash`, `open_event`, `buyin_event`, `TableHand`, `SeatResult`).
"""

import sqlite3
from dataclasses import dataclass
from fractions import Fraction

from .cash_feed import FeedPlan, _plan_error, feed_session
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


_TEXT = frozenset({"status", "type", "detail_json", "content_hash", "payer", "payee", "account", "hand_hash",
                   "spec_hash"})
_INT64 = 2**63 - 1

# table, key columns, compared columns; every column is an integer unless named in _TEXT
_PER_TRAJECTORY = (
    ("trajectories", (), ("planned_hands", "big_blind_cents", "buyin_cents", "allow_topup", "start_cents",
                          "status", "suspended", "fault", "next_seq", "hands_played")),
    ("events", ("seq",), ("unit_index", "type", "bank_after_cents", "table_after_cents", "detail_json",
                          "content_hash")),
    ("postings", ("seq", "line_no"), ("payer", "payee", "amount_cents")),
    ("balances", ("account",), ("cents",)),
    ("equity_samples", ("seq",), ("equity_cents",)),
)


def _typed(name, value) -> bool:
    return type(value) is (str if name in _TEXT else int)


def _label(table, seat, keys, key, known):
    """A place built only from fixed names, the seat, integer keys and key texts found in `known`."""
    parts = [] if seat is None else [f"seat={seat}"]
    for name, part in zip(keys, key):
        if type(part) is int or (part,) in known or key in known:
            parts.append(f"{name}={part}")
        else:
            return f"{table}[{','.join(parts)}].{name}" if parts else f"{table}.{name}"
    return f"{table}[{','.join(parts)}]" if parts else table


def _rows(db, table, keys, values, column, value, seat=None, known=()):
    """Rows by key, or (code, place) for the first stored value of the wrong kind.

    Nothing is sorted, added or put into a place before its type is known.
    """
    names = ", ".join(keys + values)
    found = {}
    for row in db.execute(f"SELECT {names} FROM {table} WHERE {column} = ?", (value,)):
        key = row[:len(keys)]
        for n, name in enumerate(keys):
            if not _typed(name, key[n]):
                head = _label(table, seat, keys[:n], key[:n], known)
                return "value_mismatch", f"{head}.{name}"
        for name, part in zip(values, row[len(keys):]):
            if not _typed(name, part):
                return "value_mismatch", f"{_label(table, seat, keys, key, known)}.{name}"
        found[key] = row[len(keys):]
    return found


def _first_difference(want_db, have_db, table, keys, values, column, value, seat=None):
    want = _rows(want_db, table, keys, values, column, value)
    have = _rows(have_db, table, keys, values, column, value, seat, want)
    if isinstance(have, tuple):
        return have
    for key in sorted(set(want) | set(have)):
        place = _label(table, seat, keys, key, want)
        if key not in have:
            return "missing_row", place
        if key not in want:
            return "extra_row", place
        for name, a, b in zip(values, want[key], have[key]):
            if a != b:
                return "value_mismatch", f"{place}.{name}"
    return None


def _registration_types(db, plan: FeedPlan):
    """The stored kinds of everything the registration check is about to add up and compare."""
    for row in db.execute("SELECT rake_bps, rake_cap_cents, spec_hash FROM tables WHERE table_id = ?",
                          (plan.table_id,)):
        for name, part in zip(("rake_bps", "rake_cap_cents", "spec_hash"), row):
            if not _typed(name, part):
                return "value_mismatch", f"tables.{name}"
    for seat, owner in db.execute("SELECT seat, trajectory_id FROM table_seats WHERE table_id = ?",
                                  (plan.table_id,)):
        if type(seat) is not int:
            return "value_mismatch", "table_seats.seat"
        if owner is not None and type(owner) is not str:
            return "value_mismatch", "table_seats.trajectory_id"
    for row in db.execute("SELECT hand_no, rake_bps, rake_cap_cents FROM table_rake WHERE table_id = ?",
                          (plan.table_id,)):
        for name, part in zip(("hand_no", "rake_bps", "rake_cap_cents"), row):
            if type(part) is not int:
                return "value_mismatch", f"table_rake.{name}"
    table, keys, values = _PER_TRAJECTORY[0]
    for seat, owner in plan.seats:
        found = _rows(db, table, keys, values, "trajectory_id", owner, seat)
        if isinstance(found, tuple):
            return found
    return None


def _rake_terms(place, bps, cap):
    """The ledger's own limits for a registration: 0..10000 basis points, a rate needs a cap."""
    if not 0 <= bps <= 10000:
        return "value_mismatch", f"{place}.rake_bps"
    if cap < 0 or (bps > 0 and cap == 0):
        return "value_mismatch", f"{place}.rake_cap_cents"
    return None


def _registration_values(db, plan: FeedPlan):
    """A registration the ledger would never have accepted, whatever its digest says.

    Every override is checked, also beyond the planned hands; kinds were checked before.
    """
    for bps, cap in db.execute("SELECT rake_bps, rake_cap_cents FROM tables WHERE table_id = ?",
                               (plan.table_id,)):
        if found := _rake_terms("tables", bps, cap):
            return found
    for hand_no, bps, cap in sorted(db.execute(
            "SELECT hand_no, rake_bps, rake_cap_cents FROM table_rake WHERE table_id = ?", (plan.table_id,))):
        if hand_no < 1:
            return "value_mismatch", "table_rake.hand_no"
        if found := _rake_terms(f"table_rake[hand_no={hand_no}]", bps, cap):
            return found
    return None


def _registration_digest(db, plan: FeedPlan, api):
    """The stored digest must be the one the ledger computes from the stored registration itself."""
    bps, cap, stored = db.execute(
        "SELECT rake_bps, rake_cap_cents, spec_hash FROM tables WHERE table_id = ?", (plan.table_id,)).fetchone()
    seats = tuple(sorted(db.execute(
        "SELECT seat, trajectory_id FROM table_seats WHERE table_id = ?", (plan.table_id,)).fetchall()))
    by_hand = tuple(sorted(db.execute(
        "SELECT hand_no, rake_bps, rake_cap_cents FROM table_rake WHERE table_id = ?", (plan.table_id,)).fetchall()))
    if api.spec_hash(api.TableSpec(plan.table_id, seats, bps, cap, by_hand)) != stored:
        return "value_mismatch", "tables.spec_hash"
    return None


def _compare(want_db, have_db, plan: FeedPlan):
    hands = _first_difference(want_db, have_db, "hands", ("hand_no",), ("hand_hash",), "table_id", plan.table_id)
    if hands:
        if hands[0] == "missing_row":
            return "session_incomplete", hands[1]
        return hands
    for table, keys, values in _PER_TRAJECTORY:
        for seat, owner in plan.seats:
            found = _first_difference(want_db, have_db, table, keys, values, "trajectory_id", owner, seat)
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


def _input_error(plan: FeedPlan, funding):
    """(code, place) for a plan or funding that cannot be replayed at all."""
    if place := _plan_error(plan):
        return "bad_plan", place
    if plan.planned_hands > _INT64:
        return "bad_plan", "plan.planned_hands"
    if plan.first_hand_seq + plan.planned_hands > _INT64:
        return "bad_plan", "plan.first_hand_seq"
    for name, value in plan.rules:
        if value > _INT64 or (name == "bb" and value < 1):
            return "bad_plan", f"plan.rules.{name}"
    if type(funding) is not tuple or len(funding) != len(plan.seats):
        return "bad_funding", "funding"
    for i, pair in enumerate(funding):
        if (type(pair) is not tuple or len(pair) != 2 or any(type(x) is not int for x in pair)
                or not 0 < pair[1] <= pair[0] <= _INT64):
            return "bad_funding", f"funding[{i}]"
    return None


class _OutOfRange(Exception):
    pass


class _Ranged(LedgerTarget):
    """The fresh ledger, refusing a hand whose equity it could not store as a 64-bit integer.

    Hands arrive here only after the source has been checked, so the amounts are the verified ones.
    """

    def __init__(self, ledger, api, funding):
        super().__init__(ledger, api)
        self._funding = funding

    def submit_hand(self, hand):
        for row in hand.seats:
            start, buyin = self._funding[row.seat]
            if start - buyin + row.stack_after_cents > _INT64:
                raise _OutOfRange(f"hand[{hand.hand_no}].seats[{row.seat}]")
        return super().submit_hand(hand)


def _source_readable(store) -> bool:
    """The store's connection is open and not in the middle of the caller's transaction."""
    db = getattr(store, "_db", None)
    if type(db) is not sqlite3.Connection:
        return False
    try:
        if db.in_transaction:
            return False
        db.execute("SELECT 1").fetchone()
    except sqlite3.Error:
        return False
    return True


def _replay(store, ledger, plan, funding, api):
    """Fill the fresh ledger with the expected books; (code, place) if that cannot be done."""
    rules = dict(plan.rules)
    spec = api.TableSpec(plan.table_id, plan.seats, rules["rake_bps"], rules["cap"])
    if ledger.register_table(spec).status != "accepted":
        return "bad_plan", "plan"
    for i, ((_, owner), (start, buyin)) in enumerate(zip(plan.seats, funding)):
        opened = ledger.submit(api.open_event(owner, start, plan.planned_hands, rules["bb"], buyin))
        bought = ledger.submit(api.buyin_event(owner, 1, 1, buyin, start - buyin, buyin))
        if (opened.status, bought.status) != ("accepted", "accepted"):
            return "bad_funding", f"funding[{i}]"
    try:
        fed = feed_session(store, _Ranged(ledger, api, funding), plan)
    except _OutOfRange as stop:
        return "equity_out_of_range", stop.args[0]
    if fed.ok:
        return None
    if (fed.code, fed.path) == ("stack_mismatch", "hand[1]"):
        # the source was sound; the buy-in given is not the stack the first hand started with
        stacks = store.records(plan.session_id)[0]["stacks"]
        for i, (_, buyin) in enumerate(funding):
            if stacks[i] != buyin:
                return "bad_funding", f"funding[{i}]"
    return fed.code, fed.path


def _examine(expected_db, db, plan, api):
    """(code, place) of the first difference, or the scores."""
    found = (_registration_types(db, plan) or _registration_values(db, plan) or _check(db, plan)
             or _registration_digest(db, plan, api)
             or _compare(expected_db, db, plan))
    if found:
        return found
    big_blind = dict(plan.rules)["bb"]
    return tuple(
        _score(seat, owner, db.execute(
            "SELECT seq, equity_cents FROM equity_samples WHERE trajectory_id = ? ORDER BY seq",
            (owner,)).fetchall(), big_blind, plan.planned_hands)
        for seat, owner in plan.seats)


def reconcile(store: HandStore, ledger, plan: FeedPlan, funding, api) -> Reconciliation:
    """`funding` gives (starting bankroll, buy-in) in cents for each seat of the plan, in seat order."""
    if found := _input_error(plan, funding):
        return Reconciliation(False, *found)
    if not _source_readable(store):  # nothing of the caller's is begun, rolled back or closed
        return Reconciliation(False, "source_unverifiable", "source")
    expected = api.CashLedger(":memory:")
    try:  # the fresh ledger is closed on every way out; the caller's ledger is left open
        try:
            found = _replay(store, expected, plan, funding, api)
        except sqlite3.Error:
            return Reconciliation(False, "source_unverifiable", "source")
        if found:
            return Reconciliation(False, *found)
        db = getattr(ledger, "_db", None)
        if type(db) is not sqlite3.Connection:
            return Reconciliation(False, "target_unverifiable", "target")
        try:
            if db.in_transaction:
                return Reconciliation(False, "target_unverifiable", "target")
            db.execute("BEGIN")
            try:
                found = _examine(expected._db, db, plan, api)
            finally:
                db.execute("ROLLBACK")
        except sqlite3.Error:
            return Reconciliation(False, "target_unverifiable", "target")
        if found and type(found[0]) is str:
            return Reconciliation(False, *found)
        return Reconciliation(True, "ok", "", found)
    finally:
        expected.close()
