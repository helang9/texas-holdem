"""D02-02K: how far has a ledger kept for one session got through that session's events?

Scope (Issue #1, comment 8016351692): offline virtual chips, one writer, read
only. `check_progress` has `rebuy_events` (D02-02J) verify the whole stored
session and list its steps: the table registration, each OPEN, each BUYIN and
each hand for the whole table count one step each. It then reads the target
ledger, which must be kept for this session alone, and says whether its ten
tables are exactly what the first k steps leave behind.

The target is read through its own connection in one read-only transaction:
application id and schema version first, business rows after, from the file
itself (`main`) whatever temporary tables the connection has. The transaction
must really have begun before anything is read and really have ended before
an answer is given, and every query must really have been run. A target that
is closed, inside the caller's transaction, marked as something else, or that
fails while being read is `target_unverifiable`; the caller's transaction is
left alone. Nothing is ever submitted to the target, repaired or closed, and
the connection's authorizer is not touched. If the connection will not let
the read transaction be rolled back, that empty transaction stays open until
the caller rolls back; the answer is then `target_unverifiable`.

k is proposed from the target's row counts and then tested: the first k steps
are replayed on a fresh ledger in memory, and every row of the ten tables is
compared by primary key, value and kind. Only if all are equal is k given,
with the total and the place of the next step. Otherwise the answer is the
first difference (`missing_row`, `extra_row` or `value_mismatch`) and no k:
a ledger that differs must not be continued. Places are built from table and
column names, whole-number keys and the session's own key texts (its table,
its seats' names, the four account names); a key
found only in the target is named by its column, never quoted.

Sending everything again is no substitute: the ledger ignores a delivery it
has already booked without looking at what its tables now hold.

What is judged is the state of the tables, not the order in which they were
written.
"""

import itertools
import sqlite3
from dataclasses import dataclass

from .cash_feed import FeedPlan
from .cash_ledger_view import APPLICATION_ID, SCHEMA_VERSION
from .cash_rebuy_events import rebuy_events
from .db_identity import identity_is
from .hand_store import HandStore


@dataclass(frozen=True)
class Progress:
    """With `ok` false there is no count and no next step."""

    ok: bool
    code: str = "ok"
    path: str = ""
    done: int | None = None  # steps the target holds, exactly
    total: int | None = None
    next: str | None = None  # the place of step done + 1; "" when complete
    complete: bool | None = None


# table, primary key, other columns; the registration first
_TABLES = (
    ("tables", ("table_id",), ("rake_bps", "rake_cap_cents", "spec_hash")),
    ("table_seats", ("table_id", "seat"), ("trajectory_id",)),
    ("table_rake", ("table_id", "hand_no"), ("rake_bps", "rake_cap_cents")),
    ("trajectories", ("trajectory_id",), (
        "planned_hands", "big_blind_cents", "buyin_cents", "allow_topup", "start_cents", "status", "suspended",
        "fault", "next_seq", "hands_played")),
    ("events", ("trajectory_id", "seq"), (
        "unit_index", "type", "bank_after_cents", "table_after_cents", "detail_json", "content_hash")),
    ("postings", ("trajectory_id", "seq", "line_no"), ("payer", "payee", "amount_cents")),
    ("balances", ("trajectory_id", "account"), ("cents",)),
    ("equity_samples", ("trajectory_id", "seq"), ("equity_cents",)),
    ("hands", ("table_id", "hand_no"), ("hand_hash",)),
    ("fault_audit", ("id",), (
        "trajectory_id", "kind", "unit_index", "type", "seq", "bound_seq", "offending_hash", "booked_hash")),
)


_CALL = itertools.count(1)


def _fresh(sql: str) -> str:
    """The statement under a text not used before.

    The driver keeps compiled statements by their text, and one compiled while the connection was
    told to leave it unrun can stay unrun after that has ended. A text of its own is compiled now.
    """
    return f"{sql} /* {next(_CALL)} */"


class _Unanswered(Exception):
    """A query came back without being run: no rows from it mean nothing."""


def _tables(db):
    """Every row of the ten tables of the file itself, as stored, in the order the table keeps them.

    `main.` keeps a temporary table of the same name on the connection from standing in for the file's.
    A query that was not run has no column description; an empty table still has one.
    """
    out = {}
    for table, keys, values in _TABLES:
        cursor = db.execute(_fresh(f"SELECT {', '.join(keys + values)} FROM main.{table} ORDER BY rowid"))
        if cursor.description is None or tuple(d[0] for d in cursor.description) != keys + values:
            raise _Unanswered
        out[table] = cursor.fetchall()
    return out


def _kinds(values):
    """1, 1.0 and '1' are different stored values."""
    return tuple((type(v), v) for v in values)


def _place(table, keys, key, known):
    """Built from fixed names, whole-number keys and texts the expected rows use; nothing else is quoted."""
    parts = []
    for name, part in zip(keys, key):
        if type(part) is int or (type(part) is str and part in known):
            parts.append(f"{name}={part}")
        else:
            return f"{table}[{','.join(parts)}].{name}" if parts else f"{table}.{name}"
    return f"{table}[{','.join(parts)}]"


def _first_difference(want, have, known):
    """`known`: the key texts of the session itself, the only ones a place may quote."""
    for table, keys, values in _TABLES:
        n = len(keys)
        expected = {_kinds(row[:n]): row for row in want[table]}
        seen = set()
        for row in have[table]:
            key = _kinds(row[:n])
            place = _place(table, keys, row[:n], known)
            if key not in expected:
                return "extra_row", place
            seen.add(key)
            for name, a, b in zip(values, _kinds(expected[key][n:]), _kinds(row[n:])):
                if a != b:
                    return "value_mismatch", f"{place}.{name}"
        for row in want[table]:
            if _kinds(row[:n]) not in seen:
                return "missing_row", _place(table, keys, row[:n], known)
    return None


def _read_target(ledger):
    """The target's ten tables, or None when it cannot be vouched for. Its file is not written."""
    db = getattr(ledger, "_db", None)
    if type(db) is not sqlite3.Connection:
        return None
    try:
        if db.in_transaction:  # the caller's; left exactly as it is
            return None
        db.execute(_fresh("BEGIN"))
        if not db.in_transaction:  # the command came back but nothing began: no reading outside a transaction
            return None
        try:
            found = _tables(db) if identity_is(db, APPLICATION_ID, SCHEMA_VERSION) else None
        except _Unanswered:
            found = None
        finally:
            db.execute(_fresh("ROLLBACK"))
        if db.in_transaction:
            # the read transaction could not be ended. It stays open on the caller's connection until
            # the caller can roll back; nothing was written in it, and no answer is built on it.
            return None
        return found
    except sqlite3.Error:  # what the driver said is not passed on
        return None


def _is_hand(step) -> bool:
    return hasattr(step, "hand_no")


def _is_table(step) -> bool:
    return hasattr(step, "rake_by_hand")


def _places(steps, plan):
    seat_of = {owner: seat for seat, owner in plan.seats}
    out = []
    for step in steps:
        if _is_table(step):
            out.append("table")
        elif _is_hand(step):
            out.append(f"hand[{step.hand_no}]")
        elif step.type == "OPEN":
            out.append(f"seats[{seat_of[step.trajectory_id]}].open")
        elif step.seq == 1:
            out.append(f"seats[{seat_of[step.trajectory_id]}].buyin")
        else:
            out.append(f"hand[{step.unit_index}].stacks[{seat_of[step.trajectory_id]}]")
    return out


def _candidate(steps, have):
    """The number of steps whose registration and event rows are as many as the target's, or the most that fit."""
    registered, events = len(have["tables"]), len(have["events"])
    count, best = [0, 0], 0
    for k, step in enumerate(steps, 1):
        if _is_table(step):
            count[0] += 1
        else:
            count[1] += len(step.seats) if _is_hand(step) else 1
        if count[0] <= registered and count[1] <= events:
            best = k
    return best


def _replayed(steps, api):
    """The ten tables of a fresh ledger that has taken these steps; it is closed on every way out."""
    ledger = api.CashLedger(":memory:")
    try:
        for step in steps:
            if _is_table(step):
                answer = ledger.register_table(step)
            elif _is_hand(step):
                answer = ledger.submit_hand(step)
            else:
                answer = ledger.submit(step)
            if answer.code != "accepted":
                return None
        return _tables(ledger._db)
    except (sqlite3.Error, _Unanswered):
        return None
    finally:
        ledger.close()


def check_progress(store: HandStore, ledger, plan: FeedPlan, funding, api) -> Progress:
    """`ledger` is the open target kept for this session; `api` is its module, used for in-memory ledgers only."""
    events = rebuy_events(store, plan, funding, api)
    if not events.ok:
        return Progress(False, events.code, events.path)
    have = _read_target(ledger)
    if have is None:
        return Progress(False, "target_unverifiable", "target")
    steps = events.steps
    k = _candidate(steps, have)
    want = _replayed(steps[:k], api)
    if want is None:
        return Progress(False, "trial_unverifiable", "trial")
    known = {plan.table_id, "SEED", "BANK", "TABLE", "OTHERS"} | {owner for _, owner in plan.seats}
    if found := _first_difference(want, have, known):
        return Progress(False, *found)
    places = _places(steps, plan)
    return Progress(True, "ok", "", k, len(steps), places[k] if k < len(steps) else "", k == len(steps))
