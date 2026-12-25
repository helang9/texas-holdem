"""Offline virtual-chip MTT ledger on SQLite (D02-01A).

Scope: one account per trajectory, synthetic events only. No engine, no
strategy, no real money. Every amount is an integer number of cents
(1 virtual unit = 100 cents); names carry a ``_cents`` suffix. Ratios are
returned as ``fractions.Fraction`` and are never rounded here.

A business event is identified by (trajectory, planned unit index, type).
Its postings are an unordered multiset of (payer, payee, amount): posting
order and line numbers carry no meaning, but accounts, each amount, the
number of postings, the place and the declared balance do.

Decision order in :meth:`MttLedger.submit`:

1. business key already booked: identical content -> ``duplicate_ignored``;
   different content -> ``key_conflict`` (fault);
2. new key on a suspended trajectory -> ``suspended``;
3. new key after STOP / CLOSE -> ``after_stop`` / ``after_close``;
4. new key on a sequence number bound to another event -> ``seq_conflict``
   (fault); a gap -> ``out_of_order``;
5. type-specific rules, then the declared balance.

A fault writes one audit row per independent fault and sets a persistent
flag. An open trajectory is suspended; a finished one keeps its status and
events. Faults never touch events, postings or balances, and the ledger
never reruns anything.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction

CENTS_PER_UNIT = 100
BPS = 10_000

SEED, BANK, MTT_POOL, MTT_FEE = "SEED", "BANK", "MTT_POOL", "MTT_FEE"
ACCOUNTS = (SEED, BANK, MTT_POOL, MTT_FEE)
NON_NEGATIVE = (BANK, MTT_FEE)  # SEED and the field's pool are external

OPEN, ENTRY, PRIZE, STOP, CLOSE = "OPEN", "ENTRY", "PRIZE", "STOP", "CLOSE"
TYPES = (OPEN, ENTRY, PRIZE, STOP, CLOSE)

ACCEPTED = "accepted"
DUPLICATE = "duplicate_ignored"
REJECTED = "rejected"
FAULT = "fault"

SCHEMA = """
CREATE TABLE IF NOT EXISTS trajectories (
    trajectory_id   TEXT PRIMARY KEY,
    schedule_json   TEXT NOT NULL,
    fee_bps         INTEGER NOT NULL,
    start_cents     INTEGER NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('open','stopped','completed')),
    suspended       INTEGER NOT NULL DEFAULT 0,
    fault           INTEGER NOT NULL DEFAULT 0,
    next_seq        INTEGER NOT NULL,
    settled         INTEGER NOT NULL DEFAULT 0,
    unsettled_event INTEGER
);
CREATE TABLE IF NOT EXISTS events (
    trajectory_id    TEXT NOT NULL REFERENCES trajectories(trajectory_id),
    seq              INTEGER NOT NULL,
    unit_index       INTEGER NOT NULL,
    type             TEXT NOT NULL,
    place            INTEGER,
    bank_after_cents INTEGER NOT NULL,
    content_hash     TEXT NOT NULL,
    PRIMARY KEY (trajectory_id, seq),
    UNIQUE (trajectory_id, unit_index, type)
);
CREATE TABLE IF NOT EXISTS postings (
    trajectory_id TEXT NOT NULL,
    seq           INTEGER NOT NULL,
    line_no       INTEGER NOT NULL,
    payer         TEXT NOT NULL,
    payee         TEXT NOT NULL,
    amount_cents  INTEGER NOT NULL CHECK (amount_cents > 0),
    PRIMARY KEY (trajectory_id, seq, line_no),
    FOREIGN KEY (trajectory_id, seq) REFERENCES events(trajectory_id, seq)
);
CREATE TABLE IF NOT EXISTS balances (
    trajectory_id TEXT NOT NULL REFERENCES trajectories(trajectory_id),
    account       TEXT NOT NULL,
    cents         INTEGER NOT NULL,
    PRIMARY KEY (trajectory_id, account)
);
CREATE TABLE IF NOT EXISTS equity_samples (
    trajectory_id TEXT NOT NULL,
    seq           INTEGER NOT NULL,
    equity_cents  INTEGER NOT NULL,
    PRIMARY KEY (trajectory_id, seq)
);
CREATE TABLE IF NOT EXISTS fault_audit (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    trajectory_id  TEXT NOT NULL,
    kind           TEXT NOT NULL,
    unit_index     INTEGER NOT NULL,
    type           TEXT NOT NULL,
    seq            INTEGER NOT NULL,  -- sequence number of the first delivery
    bound_seq      INTEGER NOT NULL,  -- seq_conflict: the occupied number; else -1
    offending_hash TEXT NOT NULL,
    booked_hash    TEXT NOT NULL,
    UNIQUE (trajectory_id, kind, unit_index, type, bound_seq, offending_hash)
);
"""


@dataclass(frozen=True)
class Posting:
    payer: str
    payee: str
    amount_cents: int
    line_no: int = 0  # presentation only; not part of the business content


@dataclass(frozen=True)
class Event:
    trajectory_id: str
    seq: int
    unit_index: int
    type: str
    bank_after_cents: int
    postings: tuple[Posting, ...] = ()
    place: int | None = None
    # OPEN only: fee-inclusive buy-ins of planned events 1..M, and the fee share
    schedule_cents: tuple[int, ...] | None = None
    fee_bps: int | None = None


@dataclass(frozen=True)
class Result:
    status: str
    code: str

    @property
    def booked(self) -> bool:
        return self.status == ACCEPTED


@dataclass(frozen=True)
class Summary:
    trajectory_id: str
    status: str  # open | stopped | completed
    suspended: bool
    fault: bool
    event_count: int
    audit_count: int
    bank_cents: int
    planned_events: int
    entered_events: int
    settled_events: int
    unsettled_event: int | None
    wins: int
    total_spent_cents: int
    total_prize_cents: int
    net_cents: int
    mean_net_cents_per_planned_event: Fraction
    mean_net_units_per_planned_event: Fraction
    roi: Fraction | None  # net / spent, None when nothing was spent
    max_drawdown: Fraction  # share of the running peak, settled points only


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _is_zero(x) -> bool:
    """Only the integer 0 means "no posting"; None, False, 0.0 and "" do not."""
    return _is_int(x) and x == 0


def cents_to_units(cents) -> Fraction:
    """Exact conversion; 1 cent is 1/100 unit, never 1 unit."""
    return Fraction(cents) / CENTS_PER_UNIT


def mean_net_cents_per_planned_event(net_cents: int, planned_events: int) -> Fraction:
    """Net result divided by the *planned* number of events, in cents per event."""
    if not _is_int(net_cents) or not _is_int(planned_events) or planned_events <= 0:
        raise ValueError("net_cents must be an integer and planned_events a positive integer")
    return Fraction(net_cents, planned_events)


def split_buyin(total_cents: int, fee_bps: int) -> tuple[int, int]:
    """(prize-pool part, fee part) of a fee-inclusive buy-in; must be exact cents."""
    fee, rem = divmod(total_cents * fee_bps, BPS)
    if rem:
        raise ValueError(f"buy-in {total_cents} does not split into whole cents at {fee_bps} bps")
    return total_cents - fee, fee


def content_hash(event: Event) -> str:
    """Hash of the business content: everything except seq and posting order/line numbers."""
    body = {
        "trajectory_id": event.trajectory_id,
        "unit_index": event.unit_index,
        "type": event.type,
        "place": event.place,
        "bank_after_cents": event.bank_after_cents,
        "postings": sorted([p.payer, p.payee, p.amount_cents] for p in event.postings),
        "schedule_cents": None if event.schedule_cents is None else list(event.schedule_cents),
        "fee_bps": event.fee_bps,
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


_COLUMNS = {  # every column of the six tables: what a booking reads, writes or must leave alone
    "trajectories": ("trajectory_id", "schedule_json", "fee_bps", "start_cents", "status", "suspended", "fault",
                     "next_seq", "settled", "unsettled_event"),
    "events": ("trajectory_id", "seq", "unit_index", "type", "place", "bank_after_cents", "content_hash"),
    "postings": ("trajectory_id", "seq", "line_no", "payer", "payee", "amount_cents"),
    "balances": ("trajectory_id", "account", "cents"),
    "equity_samples": ("trajectory_id", "seq", "equity_cents"),
    "fault_audit": ("id", "trajectory_id", "kind", "unit_index", "type", "seq", "bound_seq", "offending_hash",
                    "booked_hash"),
}


def _plain(value):
    """What the database gives back for a value the entry accepts: an IntEnum as its int, a StrEnum as its str.

    The file holds plain integers and strings, and rows are matched in value
    and in kind; an equal value of a subclass must find the same rows.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return int.__int__(value)
    if isinstance(value, str):
        return str.__str__(value)
    return value


class MttLedger:
    """One SQLite file, any number of isolated trajectories."""

    def __init__(self, path: str):
        # No statement is kept prepared: one prepared under a caller's authorizer
        # (or before it was set) would otherwise be used again under other rules.
        self._db = sqlite3.connect(path, isolation_level=None, cached_statements=0)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA synchronous = FULL")
        self._db.executescript(SCHEMA)
        # Test seams for crash simulation: called with the event right before
        # and right after COMMIT. An exception before commit rolls back.
        self.before_commit = None
        self.after_commit = None

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------------ write

    def submit(self, event: Event) -> Result:
        shape = self._shape_error(event)
        if shape:
            return Result(REJECTED, shape)
        db = self._db
        if db.in_transaction:  # the caller's: asked before anything is sent, so it is neither joined nor ended
            raise sqlite3.OperationalError("the connection is in a transaction that is not the ledger's")
        db.execute("BEGIN IMMEDIATE")
        if not db.in_transaction:  # told to ignore it: without a transaction of its own nothing is written
            raise sqlite3.OperationalError("the ledger's transaction did not begin")
        try:
            before = self._tables()
            result = self._decide(event)
            if result.status == ACCEPTED:
                self._confirm(event, before)
            if result.status == ACCEPTED and self.before_commit:
                self.before_commit(event)
            db.execute("COMMIT")
            if db.in_transaction:  # not committed: never reported as accepted, never tried again
                raise sqlite3.OperationalError("the ledger's commit was not carried out")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        if result.status == ACCEPTED and self.after_commit:
            self.after_commit(event)
        return result

    def _whole(self, table: str) -> list[tuple]:
        """Every row of a table of the main database, in all the columns of _COLUMNS.

        No condition is put to the database. A connection told to ignore a
        column gives NULL for it and reports no error, and it is asked about
        every mention of the column separately: ignored in a WHERE only, the
        rows wanted are simply not found and nothing shows it. Read as a
        result the ignored column comes back under another name, which is
        noticed here; the rows wanted are then picked out in Python.
        """
        columns = _COLUMNS[table]
        listed = ", ".join(f"h.{column}" for column in columns)
        cursor = self._db.execute(f"SELECT {listed} FROM main.{table} AS h")
        if cursor.description is None or tuple(d[0] for d in cursor.description) != columns:
            raise sqlite3.OperationalError(f"{table} could not really be read")
        return cursor.fetchall()

    def _read(self, table: str, columns: tuple, **match) -> list[tuple]:
        """The `columns` of the rows whose named columns equal the values given, in value and in kind."""
        names = _COLUMNS[table]
        where = [(names.index(name), _plain(value)) for name, value in match.items()]
        take = [names.index(column) for column in columns]
        return [tuple(row[i] for i in take) for row in self._whole(table)
                if all(type(row[i]) is type(value) and row[i] == value for i, value in where)]

    def _confirm(self, e: Event, before: dict) -> None:
        """Before the commit: the six tables are exactly what they were with this event added, in value and kind.

        For every event that is accepted. A write the connection was told to
        ignore reports no error. The sum of the balances and the number of
        rows affected do not show it; the tables are read again and compared.
        `before` is what `_tables` gave before the rules were applied.
        """
        owner, seq, unit, place, bank_after = (
            _plain(v) for v in (e.trajectory_id, e.seq, e.unit_index, e.place, e.bank_after_cents))
        lines = sorted((_plain(p.payer), _plain(p.payee), _plain(p.amount_cents)) for p in e.postings)
        change = {account: 0 for account in ACCOUNTS}
        for payer, payee, cents in lines:
            change[payer] -= cents
            change[payee] += cents
        mine = [row for row in before["trajectories"] if row[0] == owner]
        held = sorted(row[1] for row in before["balances"] if row[0] == owner)
        wanted = {table: list(rows) for table, rows in before.items()}
        if e.type == OPEN:
            if mine or held:  # an opening adds the account: nothing of it may have been there
                raise sqlite3.IntegrityError(f"the account of {owner} was in the books before it was opened")
            wanted["trajectories"].append((owner, json.dumps([_plain(c) for c in e.schedule_cents]), _plain(e.fee_bps),
                                           bank_after, "open", 0, 0, 1, 0, None))
            wanted["balances"] += [(owner, account, change[account]) for account in ACCOUNTS]
        else:
            if len(mine) != 1 or held != sorted(ACCOUNTS):  # nothing is confirmed against rows that are not there
                raise sqlite3.IntegrityError(f"the account of {owner} is not whole in the books")
            row = mine[0]  # status is column 4; next_seq, settled and unsettled_event are the last three
            if e.type == ENTRY:
                now = (*row[:7], row[7] + 1, row[8], unit)
            elif e.type == PRIZE:
                now = (*row[:7], row[7] + 1, row[8] + 1, None)
            else:  # STOP and CLOSE end the account and leave the tournaments as they are
                now = (*row[:4], "stopped" if e.type == STOP else "completed", *row[5:7], row[7] + 1, *row[8:])
            wanted["trajectories"] = [now if row[0] == owner else row for row in before["trajectories"]]
            wanted["balances"] = [(row[0], row[1], row[2] + change[row[1]]) if row[0] == owner else row
                                  for row in before["balances"]]
        wanted["events"].append((owner, seq, unit, _plain(e.type), place, bank_after, content_hash(e)))
        wanted["postings"] += [(owner, seq, number, *line) for number, line in enumerate(lines)]
        if e.type in (OPEN, PRIZE):  # the equity is sampled when the account opens and when a tournament is settled
            wanted["equity_samples"].append((owner, seq, bank_after))
        after = self._tables()
        if any(sorted(map(repr, after[table])) != sorted(map(repr, wanted[table])) for table in _COLUMNS):
            raise sqlite3.IntegrityError(f"the {e.type} of {owner} seq {e.seq} is not in the books as accepted")

    def _tables(self) -> dict:
        return {table: self._whole(table) for table in _COLUMNS}

    @staticmethod
    def _shape_error(e: Event) -> str | None:
        """Only what cannot be hashed or keyed safely; value rules come later."""
        if not isinstance(e.trajectory_id, str) or not e.trajectory_id or e.type not in TYPES:
            return "bad_event"
        if not _is_int(e.seq) or not _is_int(e.unit_index):
            return "bad_event"
        if e.place is not None and not _is_int(e.place):
            return "bad_event"
        if not _is_int(e.bank_after_cents):
            return "bad_amount"
        for p in e.postings:
            if not _is_int(p.amount_cents):
                return "bad_amount"
            if p.payer not in ACCOUNTS or p.payee not in ACCOUNTS:
                return "bad_account"
        if e.schedule_cents is not None and not all(_is_int(c) for c in e.schedule_cents):
            return "bad_amount"
        if e.fee_bps is not None and not _is_int(e.fee_bps):
            return "bad_event"
        return None

    def _decide(self, e: Event) -> Result:
        db = self._db
        digest = content_hash(e)
        found = self._read("trajectories", ("schedule_json", "fee_bps", "status", "suspended", "next_seq", "settled",
                                            "unsettled_event"), trajectory_id=e.trajectory_id)
        traj = found[0] if found else None

        # 1. booked business key: duplicate or conflict, before anything else
        found = self._read("events", ("seq", "content_hash"), trajectory_id=e.trajectory_id,
                           unit_index=e.unit_index, type=e.type)
        booked = found[0] if found else None
        if booked:
            if booked[1] == digest:
                return Result(DUPLICATE, DUPLICATE)
            return self._fault(e, "key_conflict", digest, booked[1], traj[2])

        if traj is None:
            return self._open(e, digest) if e.type == OPEN else Result(REJECTED, "unknown_trajectory")
        schedule_json, fee_bps, status, suspended, next_seq, settled, unsettled = traj
        schedule = json.loads(schedule_json)
        planned = len(schedule)

        # 2-4. new keys: suspension, terminal state, sequence
        if suspended:
            return Result(REJECTED, "suspended")
        if status == "stopped":
            return Result(REJECTED, "after_stop")
        if status == "completed":
            return Result(REJECTED, "after_close")
        if e.seq < next_seq:
            other = self._read("events", ("content_hash",), trajectory_id=e.trajectory_id, seq=e.seq)
            if other:
                return self._fault(e, "seq_conflict", digest, other[0][0], status)
        if e.seq != next_seq:
            return Result(REJECTED, "out_of_order")
        if e.type == OPEN:
            return Result(REJECTED, "bad_event")  # a second OPEN under another unit index

        # 5. type rules
        if e.schedule_cents is not None or e.fee_bps is not None:
            return Result(REJECTED, "config_on_non_open")
        bank = self._balance(e.trajectory_id, BANK)
        if any(p.amount_cents <= 0 for p in e.postings):
            return Result(REJECTED, "bad_amount")
        nxt = settled + 1  # next planned event when nothing is unsettled
        new_settled, new_unsettled, new_status, sample = settled, unsettled, status, False

        if e.type == ENTRY:
            if unsettled is not None:
                return Result(REJECTED, "event_unsettled")
            if e.unit_index < 1 or e.unit_index > planned:
                return Result(REJECTED, "beyond_schedule")
            if e.unit_index != nxt:
                return Result(REJECTED, "schedule_skip")
            if e.place is not None:
                return Result(REJECTED, "bad_event")
            total = sum(p.amount_cents for p in e.postings)
            if total != schedule[nxt - 1]:
                return Result(REJECTED, "buyin_mismatch")
            pool, fee = split_buyin(total, fee_bps)
            want = sorted([[BANK, MTT_POOL, pool]] + ([[BANK, MTT_FEE, fee]] if fee else []))
            if sorted([p.payer, p.payee, p.amount_cents] for p in e.postings) != want:
                return Result(REJECTED, "fee_split_mismatch")
            if bank < total:
                return Result(REJECTED, "insufficient_bankroll")
            new_unsettled = nxt
        elif e.type == PRIZE:
            if unsettled is None or e.unit_index != unsettled:
                return Result(REJECTED, "no_open_entry")
            if e.place is None or e.place < 1:
                return Result(REJECTED, "bad_place")
            if len(e.postings) > 1 or any((p.payer, p.payee) != (MTT_POOL, BANK) for p in e.postings):
                return Result(REJECTED, "bad_posting")
            new_settled, new_unsettled, sample = settled + 1, None, True
        elif e.type == STOP:
            if unsettled is not None:
                return Result(REJECTED, "event_unsettled")
            if e.postings or e.place is not None:
                return Result(REJECTED, "bad_event")
            if nxt > planned:
                return Result(REJECTED, "nothing_left_to_enter")
            if e.unit_index != nxt:
                return Result(REJECTED, "bad_unit_index")
            if bank >= schedule[nxt - 1]:
                return Result(REJECTED, "can_afford_next")
            new_status = "stopped"
        else:  # CLOSE
            if unsettled is not None:
                return Result(REJECTED, "event_unsettled")
            if e.postings or e.place is not None:
                return Result(REJECTED, "bad_event")
            if settled != planned:
                return Result(REJECTED, "premature_close")
            if e.unit_index != planned + 1:
                return Result(REJECTED, "bad_unit_index")
            new_status = "completed"

        delta = {a: 0 for a in ACCOUNTS}
        for p in e.postings:
            delta[p.payer] -= p.amount_cents
            delta[p.payee] += p.amount_cents
        if bank + delta[BANK] != e.bank_after_cents:
            return Result(REJECTED, "balance_mismatch")

        self._book(e, digest, delta)
        db.execute(
            "UPDATE trajectories SET next_seq = ?, settled = ?, unsettled_event = ?, status = ?"
            " WHERE trajectory_id = ?",
            (next_seq + 1, new_settled, new_unsettled, new_status, e.trajectory_id),
        )
        if sample:
            db.execute(
                "INSERT INTO equity_samples VALUES (?, ?, ?)",
                (e.trajectory_id, e.seq, e.bank_after_cents),
            )
        return Result(ACCEPTED, ACCEPTED)

    def _open(self, e: Event, digest: str) -> Result:
        if e.seq != 0 or e.unit_index != 0 or e.place is not None:
            return Result(REJECTED, "bad_event")
        if not e.schedule_cents or e.fee_bps is None or not 0 <= e.fee_bps < BPS:
            return Result(REJECTED, "bad_schedule")
        if any(c <= 0 for c in e.schedule_cents):
            return Result(REJECTED, "bad_schedule")
        try:
            for c in e.schedule_cents:
                split_buyin(c, e.fee_bps)
        except ValueError:
            return Result(REJECTED, "bad_schedule")
        if len(e.postings) != 1 or (e.postings[0].payer, e.postings[0].payee) != (SEED, BANK):
            return Result(REJECTED, "bad_posting")
        start = e.postings[0].amount_cents
        if start <= 0:
            return Result(REJECTED, "bad_amount")
        if e.bank_after_cents != start:
            return Result(REJECTED, "balance_mismatch")
        db = self._db
        db.execute(
            "INSERT INTO trajectories (trajectory_id, schedule_json, fee_bps, start_cents, status, next_seq)"
            " VALUES (?, ?, ?, ?, 'open', 1)",
            (e.trajectory_id, json.dumps(list(e.schedule_cents)), e.fee_bps, start),
        )
        db.executemany(
            "INSERT INTO balances VALUES (?, ?, 0)", [(e.trajectory_id, a) for a in ACCOUNTS]
        )
        self._book(e, digest, {SEED: -start, BANK: start})
        db.execute("INSERT INTO equity_samples VALUES (?, 0, ?)", (e.trajectory_id, start))
        return Result(ACCEPTED, ACCEPTED)

    def _book(self, e: Event, digest: str, delta: dict[str, int]) -> None:
        db = self._db
        db.execute(
            "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?)",
            (e.trajectory_id, e.seq, e.unit_index, e.type, e.place, e.bank_after_cents, digest),
        )
        # stored in canonical order so equal business content gives equal rows
        rows = sorted((p.payer, p.payee, p.amount_cents) for p in e.postings)
        if rows:  # an event with nothing to post prepares no statement for it
            db.executemany(
                "INSERT INTO postings VALUES (?, ?, ?, ?, ?, ?)",
                [(e.trajectory_id, e.seq, i, *row) for i, row in enumerate(rows)],
            )
        written = sorted(self._read("postings", ("line_no", "payer", "payee", "amount_cents"),
                                    trajectory_id=e.trajectory_id, seq=e.seq))
        if [line[1:] for line in written] != rows:  # a write the connection was told to ignore must not pass for done
            raise sqlite3.IntegrityError(f"postings of {e.trajectory_id} seq {e.seq} were not written")
        for account, d in delta.items():
            if d:
                db.execute(
                    "UPDATE balances SET cents = cents + ? WHERE trajectory_id = ? AND account = ?",
                    (d, e.trajectory_id, account),
                )
        cents = dict(sorted(self._read("balances", ("account", "cents"), trajectory_id=e.trajectory_id), key=repr))
        if sorted(cents) != sorted(ACCOUNTS):
            raise sqlite3.IntegrityError(f"the account of {e.trajectory_id} is not whole in the books")
        if sum(cents.values()) != 0 or any(cents[a] < 0 for a in NON_NEGATIVE):
            raise AssertionError(f"ledger invariant broken for {e.trajectory_id}: {cents}")

    def _fault(self, e: Event, kind: str, digest: str, booked_hash: str, status: str) -> Result:
        db = self._db
        db.execute(
            "INSERT OR IGNORE INTO fault_audit"
            " (trajectory_id, kind, unit_index, type, seq, bound_seq, offending_hash, booked_hash)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                e.trajectory_id, kind, e.unit_index, e.type, e.seq,
                e.seq if kind == "seq_conflict" else -1, digest, booked_hash,
            ),
        )
        db.execute(
            "UPDATE trajectories SET fault = 1, suspended = ? WHERE trajectory_id = ?",
            (1 if status == "open" else 0, e.trajectory_id),
        )
        # An UPDATE whose condition the connection was told to ignore finds no row and reports no error:
        # a fault is only answered once its audit row and its flags are read back.
        bound = e.seq if kind == "seq_conflict" else -1
        noted = self._read("fault_audit", ("id",), trajectory_id=e.trajectory_id, kind=kind, unit_index=e.unit_index,
                           type=e.type, bound_seq=bound, offending_hash=digest)  # the key it is kept once under
        flags = self._read("trajectories", ("fault", "suspended"), trajectory_id=e.trajectory_id)
        if len(noted) != 1 or flags != [(1, 1 if status == "open" else 0)]:
            raise sqlite3.IntegrityError(f"the fault of {e.trajectory_id} seq {e.seq} is not in the books as recorded")
        return Result(FAULT, kind)

    # ------------------------------------------------------------------- read

    @contextmanager
    def _snapshot(self):
        """One read transaction of the ledger's own, so a report never mixes two commits.

        A caller's transaction is neither joined nor ended. Nothing is read
        unless the transaction is seen to have begun, and nothing is given
        back unless it is seen to have ended; only the ledger's own
        transaction is ever rolled back here.
        """
        db = self._db
        if db.in_transaction:  # the caller's: asked before anything is sent
            raise sqlite3.OperationalError("the connection is in a transaction that is not the ledger's")
        db.execute("BEGIN")
        if not db.in_transaction:  # told to ignore it: without a snapshot nothing is read
            raise sqlite3.OperationalError("the ledger's read transaction did not begin")
        try:
            yield
            db.execute("COMMIT")
            if db.in_transaction:  # not ended: what was read is not given out
                raise sqlite3.OperationalError("the ledger's read transaction was not ended")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    def _balance(self, trajectory_id: str, account: str) -> int:
        return self._read("balances", ("cents",), trajectory_id=trajectory_id, account=account)[0][0]

    def balances(self, trajectory_id: str) -> dict[str, int]:
        return dict(
            self._db.execute(
                "SELECT account, cents FROM balances WHERE trajectory_id = ?", (trajectory_id,)
            ).fetchall()
        )

    def journal(self, trajectory_id: str) -> list[tuple]:
        """(seq, unit_index, type, place, bank_after_cents, postings) in sequence order."""
        with self._snapshot():
            return self._journal(trajectory_id)

    def _journal(self, trajectory_id: str) -> list[tuple]:
        db = self._db
        out = []
        for seq, unit, typ, place, bank_after in db.execute(
            "SELECT seq, unit_index, type, place, bank_after_cents FROM events"
            " WHERE trajectory_id = ? ORDER BY seq",
            (trajectory_id,),
        ).fetchall():
            lines = tuple(
                db.execute(
                    "SELECT payer, payee, amount_cents FROM postings"
                    " WHERE trajectory_id = ? AND seq = ? ORDER BY line_no",
                    (trajectory_id, seq),
                ).fetchall()
            )
            out.append((seq, unit, typ, place, bank_after, lines))
        return out

    def audit(self, trajectory_id: str) -> list[tuple]:
        return self._db.execute(
            "SELECT kind, unit_index, type, seq FROM fault_audit WHERE trajectory_id = ? ORDER BY id",
            (trajectory_id,),
        ).fetchall()

    def summary(self, trajectory_id: str) -> Summary:
        with self._snapshot():
            return self._summary(trajectory_id)

    def _summary(self, trajectory_id: str) -> Summary:
        db = self._db
        row = db.execute(
            "SELECT schedule_json, start_cents, status, suspended, fault, settled, unsettled_event"
            " FROM trajectories WHERE trajectory_id = ?",
            (trajectory_id,),
        ).fetchone()
        if row is None:
            raise KeyError(trajectory_id)
        schedule_json, start, status, suspended, fault, settled, unsettled = row
        planned = len(json.loads(schedule_json))

        def one(sql: str) -> int:
            return db.execute(sql, (trajectory_id,)).fetchone()[0]

        spent = one(
            "SELECT COALESCE(SUM(p.amount_cents), 0) FROM postings p JOIN events e"
            " ON e.trajectory_id = p.trajectory_id AND e.seq = p.seq"
            " WHERE p.trajectory_id = ? AND e.type = 'ENTRY'"
        )
        prize = one(
            "SELECT COALESCE(SUM(p.amount_cents), 0) FROM postings p JOIN events e"
            " ON e.trajectory_id = p.trajectory_id AND e.seq = p.seq"
            " WHERE p.trajectory_id = ? AND e.type = 'PRIZE'"
        )
        bank = self._balance(trajectory_id, BANK)
        net = prize - spent
        if bank != start + net:
            raise AssertionError(f"bank {bank} != start {start} + net {net} for {trajectory_id}")

        peak, drawdown = 0, Fraction(0)
        for (equity,) in db.execute(
            "SELECT equity_cents FROM equity_samples WHERE trajectory_id = ? ORDER BY seq",
            (trajectory_id,),
        ).fetchall():
            peak = max(peak, equity)
            drawdown = max(drawdown, Fraction(peak - equity, peak))

        mean = mean_net_cents_per_planned_event(net, planned)
        return Summary(
            trajectory_id=trajectory_id,
            status=status,
            suspended=bool(suspended),
            fault=bool(fault),
            event_count=one("SELECT COUNT(*) FROM events WHERE trajectory_id = ?"),
            audit_count=one("SELECT COUNT(*) FROM fault_audit WHERE trajectory_id = ?"),
            bank_cents=bank,
            planned_events=planned,
            entered_events=one(
                "SELECT COUNT(*) FROM events WHERE trajectory_id = ? AND type = 'ENTRY'"
            ),
            settled_events=settled,
            unsettled_event=unsettled,
            wins=one(
                "SELECT COUNT(*) FROM events WHERE trajectory_id = ? AND type = 'PRIZE' AND place = 1"
            ),
            total_spent_cents=spent,
            total_prize_cents=prize,
            net_cents=net,
            mean_net_cents_per_planned_event=mean,
            mean_net_units_per_planned_event=cents_to_units(mean),
            roi=Fraction(net, spent) if spent else None,
            max_drawdown=drawdown,
        )


# ------------------------------------------------------------ event builders


def open_event(trajectory_id: str, start_cents: int, schedule_cents, fee_bps: int) -> Event:
    return Event(
        trajectory_id, 0, 0, OPEN, start_cents,
        (Posting(SEED, BANK, start_cents),),
        schedule_cents=tuple(schedule_cents), fee_bps=fee_bps,
    )


def entry_event(trajectory_id, seq, unit_index, pool_cents, fee_cents, bank_after_cents) -> Event:
    lines = [Posting(BANK, MTT_POOL, pool_cents, 0)]
    if not _is_zero(fee_cents):
        lines.append(Posting(BANK, MTT_FEE, fee_cents, 1))
    return Event(trajectory_id, seq, unit_index, ENTRY, bank_after_cents, tuple(lines))


def prize_event(trajectory_id, seq, unit_index, place, prize_cents, bank_after_cents) -> Event:
    lines = () if _is_zero(prize_cents) else (Posting(MTT_POOL, BANK, prize_cents),)
    return Event(trajectory_id, seq, unit_index, PRIZE, bank_after_cents, lines, place=place)


def stop_event(trajectory_id, seq, unit_index, bank_after_cents) -> Event:
    return Event(trajectory_id, seq, unit_index, STOP, bank_after_cents)


def close_event(trajectory_id, seq, unit_index, bank_after_cents) -> Event:
    return Event(trajectory_id, seq, unit_index, CLOSE, bank_after_cents)
