"""CASH-01 step 4: book a whole stored session with rebuys in one call, reading each file a fixed number of times.

Scope (Issue #1, comments 8126962273 and 8128229048): offline virtual chips,
one writer, one fixed session with fixed seats, a target ledger kept for that
session alone with its original schema, on a plain connection of its own.

`resume_one` (D02-02P) sends the target one thing per call and verifies the
whole source and the whole target before and after it. For a session of N
hands that is some 2N things sent and so some N * N hands read again. It
stays as it is and remains the way to go on after an interruption, one step
at a time.

`book_all` is for the writer that has the whole session in hand. In one call:

1. `rebuy_events` (D02-02J) verifies the whole stored session, once, and
   lists its steps. If it does not, the target is not looked at.
2. The target's ten tables are read once and must be exactly what a run of
   the first k steps leaves, or all steps and the departures of some seats,
   as `reconcile_left` (D02-02O) judges it: replayed on a ledger in memory
   and compared row by row. A target that is anything else is sent nothing.
3. Everything still missing goes to the ledger's own public entries, in
   order, one at a time: the steps from k on, then one CLOSE for each seat
   that has not left, lowest seat first. Both parts of every receipt must be
   exactly `accepted`; the first that is not stops the call
   (`step_not_accepted`, `step_outcome_unknown`) with the place of that
   entry, and nothing after it is sent. Before the next entry the rows
   this one writes or changes - found by their keys, not by a scan - are
   read from the file and must be those of a ledger in memory that has
   taken the same entries; if not, `step_unconfirmed`, and the call stops
   with everything before that entry in place (review 8129000724: an
   `accepted` for a buy-in that was not written must not be built on).
4. `reconcile_left` then reads both files again, sending nothing, and alone
   gives the figures. If it does not bear the bookings out the answer is
   `batch_unconfirmed` with its place, and no figure.

The source is thus verified twice and the target read twice however many
hands there are, and the hands replayed in memory a fixed number of times;
what was N * N becomes a multiple of N. What is given up against
`resume_one` is the comparison of all ten tables after every single entry:
here an entry is confirmed by its receipt and by its own rows when it is
made, and all ten tables are compared at the end, before any figure is given. An interruption
leaves the target at some entry between; `book_all` and `resume_one` both go
on from there.

Results carry codes, places built as in D02-02J/K/N and counts; no cards,
seeds, stored text or driver messages.
"""

import sqlite3
from dataclasses import dataclass

from .cash_feed import FeedPlan
from .cash_ledger_view import APPLICATION_ID, SCHEMA_VERSION
from .cash_rebuy_events import rebuy_events
from .cash_rebuy_leave import _closes, _left
from .cash_rebuy_progress import (
    _TABLES,
    _candidate,
    _first_difference,
    _fresh,
    _is_hand,
    _is_table,
    _kinds,
    _places,
    _read_target,
    _tables,
    _Unanswered,
)
from .cash_rebuy_reconcile import reconcile_left
from .cash_rebuy_step import _receipt, _send
from .cash_reconcile import SeatScore
from .db_identity import identity_is
from .hand_store import HandStore


@dataclass(frozen=True)
class BatchBooked:
    """`scores` and `rake_cents` come from the last, read-only check alone; without `ok` there are none."""

    ok: bool
    code: str  # complete | a refusal
    path: str = ""
    sent: int = 0  # entries of the target called in this call
    scores: tuple[SeatScore, ...] = ()
    rake_cents: int | None = None


_COLUMNS = {table: keys + values for table, keys, values in _TABLES}
_KEYED = {table: len(keys) for table, keys, _ in _TABLES}  # how many leading columns are the row's own key
_BY_EVENT = ("events", "postings", "equity_samples")  # rows of one event: trajectory and sequence number
_BY_OWNER = ("trajectories", "balances")  # rows of one trajectory, changed by each of its events


def _keys(entry):
    """Where this one entry leaves its mark: (table, key columns, key) for every row it writes or changes."""
    if _is_table(entry):
        return [(table, ("table_id",), (entry.table_id,)) for table in ("tables", "table_seats", "table_rake")]
    if _is_hand(entry):
        out = [("hands", ("table_id", "hand_no"), (entry.table_id, entry.hand_no))]
        events = [(row.trajectory_id, row.seq) for row in entry.seats if row.trajectory_id is not None]
    else:
        out, events = [], [(entry.trajectory_id, entry.seq)]
    for owner, seq in events:
        out += [(table, ("trajectory_id", "seq"), (owner, seq)) for table in _BY_EVENT]
        out += [(table, ("trajectory_id",), (owner,)) for table in _BY_OWNER]
    return out


def _rows(db, keys):
    """The rows under these keys in the file itself, each under its own full key, as stored.

    Where a row lies in the file is no part of the books (comment 8016351692): rows are held
    against each other by key, value for value and type for type, never by the order they come in.
    A query that was not run answers nothing.
    """
    out = []
    for table, columns, key in keys:
        names = _COLUMNS[table]
        where = " AND ".join(f"{column} = ?" for column in columns)
        cursor = db.execute(_fresh(f"SELECT {', '.join(names)} FROM main.{table} WHERE {where} ORDER BY rowid"), key)
        if cursor.description is None or tuple(d[0] for d in cursor.description) != names:
            raise _Unanswered
        found, n = {}, _KEYED[table]
        for row in cursor.fetchall():
            key = _kinds(row[:n])
            if key in found:  # two rows under one key: not a ledger's table
                raise _Unanswered
            found[key] = _kinds(row[n:])
        out.append(found)
    return out


def _entry_rows(ledger, keys):
    """As `_rows`, read from a ledger's file in a read transaction of its own; None when it cannot be vouched for."""
    db = getattr(ledger, "_db", None)
    if type(db) is not sqlite3.Connection:
        return None
    try:
        if db.in_transaction:
            return None
        db.execute(_fresh("BEGIN"))
        if not db.in_transaction:
            return None
        try:
            found = _rows(db, keys) if identity_is(db, APPLICATION_ID, SCHEMA_VERSION) else None
        except _Unanswered:
            found = None
        finally:
            db.execute(_fresh("ROLLBACK"))
        return None if db.in_transaction else found
    except sqlite3.Error:  # what the driver said is not passed on
        return None


def _take(shadow, entry) -> bool:
    return _send(shadow, entry).code == "accepted"


def book_all(store: HandStore, ledger, plan: FeedPlan, funding, api) -> BatchBooked:
    """`ledger` is the open target; `api` is its module, used for in-memory ledgers only."""
    # Before anything is sent. A database error that comes out here is from a trial ledger in
    # memory; what it said is not passed on.
    holder = []  # the ledger in memory that every entry is also given to
    try:
        return _book(store, ledger, plan, funding, api, holder)
    finally:
        for made in holder:
            try:
                made.close()
            except sqlite3.Error:
                pass


def _book(store, ledger, plan, funding, api, holder) -> BatchBooked:
    try:
        events = rebuy_events(store, plan, funding, api)
        if not events.ok:
            return BatchBooked(False, events.code, events.path)
        known = {plan.table_id, "SEED", "BANK", "TABLE", "OTHERS"} | {owner for _, owner in plan.seats}
        have = _read_target(ledger)
        if have is None:
            return BatchBooked(False, "target_unverifiable", "target")
        steps = list(events.steps)
        closes = _closes(steps, plan, events, api)
        left = _left(have, plan)
        k = len(steps) if left else _candidate(steps, have)
        shadow = api.CashLedger(":memory:")
        holder.append(shadow)
        try:
            want = _tables(shadow._db) if all(_take(shadow, e) for e in steps[:k] + [closes[s] for s in left]) else None
        except _Unanswered:
            want = None
    except sqlite3.Error:
        return BatchBooked(False, "trial_unverifiable", "trial")
    if want is None:
        return BatchBooked(False, "trial_unverifiable", "trial")
    if found := _first_difference(want, have, known):
        return BatchBooked(False, *found)

    places = _places(steps, plan)
    todo = [(places[i], steps[i]) for i in range(k, len(steps))]
    todo += [(f"seats[{seat}].close", closes[seat]) for seat in range(len(plan.seats)) if seat not in left]
    sent = 0
    for place, entry in todo:
        sent += 1
        try:
            said = _receipt(_send(ledger, entry))  # sending and reading the answer: one guarded place
        # whatever was raised, by the ledger or by its receipt, is not passed on; whether the entry
        # is in the file is not known
        except Exception:  # noqa: BLE001
            return BatchBooked(False, "step_outcome_unknown", place, sent)
        if said != "accepted":
            return BatchBooked(False, "step_outcome_unknown" if said == "unknown" else "step_not_accepted", place, sent)
        # Before the next entry: the rows this one writes or changes must be in the file as a ledger
        # that really took it has them. An `accepted` that the file does not bear out stops here.
        try:
            keys = _keys(entry)
            sound = _take(shadow, entry) and (rows := _entry_rows(ledger, keys)) is not None and rows == _rows(shadow._db, keys)
        except (sqlite3.Error, _Unanswered):
            sound = False
        if not sound:
            return BatchBooked(False, "step_unconfirmed", place, sent)

    # The figures are those of a reading that sends nothing, made after the last entry.
    read = reconcile_left(store, ledger, plan, funding, api)
    if not read.ok:
        return BatchBooked(False, "batch_unconfirmed" if sent else read.code, read.path, sent)
    return BatchBooked(True, "complete", "", sent, read.scores, read.rake_cents)
