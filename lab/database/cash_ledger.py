"""Offline virtual-chip cash-game ledger on SQLite (D02-01B).

Scope: synthetic hands only. No engine, no strategy, no real money. Every
amount is an integer number of cents (1 virtual unit = 100 cents); names carry
a ``_cents`` suffix. Ratios are ``fractions.Fraction`` and are never rounded.

Each trajectory (one seat of one version in one run) owns four accounts:
``SEED`` (negative), ``BANK`` (off-table), ``TABLE`` (chips in play) and
``OTHERS`` (the rest of the table, as seen from this seat). Equity is
BANK + TABLE; buy-ins, top-ups and leaving the table move chips between the
two and are never income.

A business event is identified by (trajectory, planned unit index, type).
Posting order and line numbers carry no meaning; accounts, each amount, the
number of postings and the declared balances do.

Account events (OPEN, BUYIN, TOPUP, STOP, CLOSE) go through ``submit``.
A hand goes through ``submit_hand`` as one table-wide record: every seat's
chips before and after, the rake, and an independently produced expected
stack per seat. All tracked seats of a hand are booked in one transaction or
not at all.

Decision order:

1. booked business key: identical content -> ``duplicate_ignored``;
   different content -> ``key_conflict`` (fault);
2. new key on a suspended trajectory -> ``suspended``;
3. new key after STOP / CLOSE -> ``after_stop`` / ``after_close``;
4. new key on a sequence number bound to another event -> ``seq_conflict``
   (fault); a gap -> ``out_of_order``;
5. value rules; for hands also the table arithmetic and, last, the per-seat
   comparison with the independent expectation (``seat_mismatch``, fault).

A fault writes one audit row per independent fault and trajectory and sets a
persistent flag. An open trajectory is suspended; a finished one keeps its
status and events. Faults never touch events, postings or balances, and the
ledger never reruns anything.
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
SCHEMA_VERSION = 1
APPLICATION_ID = 0x44303142  # "D01B"

SEED, BANK, TABLE, OTHERS = "SEED", "BANK", "TABLE", "OTHERS"
ACCOUNTS = (SEED, BANK, TABLE, OTHERS)

OPEN, BUYIN, TOPUP, HAND_RESULT, STOP, CLOSE = "OPEN", "BUYIN", "TOPUP", "HAND_RESULT", "STOP", "CLOSE"
ACCOUNT_EVENT_TYPES = (OPEN, BUYIN, TOPUP, STOP, CLOSE)

ACCEPTED = "accepted"
DUPLICATE = "duplicate_ignored"
REJECTED = "rejected"
FAULT = "fault"

SCHEMA = """
CREATE TABLE trajectories (
    trajectory_id   TEXT PRIMARY KEY,
    planned_hands   INTEGER NOT NULL,
    big_blind_cents INTEGER NOT NULL,
    buyin_cents     INTEGER NOT NULL,
    allow_topup     INTEGER NOT NULL,
    start_cents     INTEGER NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('open','stopped','completed')),
    suspended       INTEGER NOT NULL DEFAULT 0,
    fault           INTEGER NOT NULL DEFAULT 0,
    next_seq        INTEGER NOT NULL,
    hands_played    INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE events (
    trajectory_id     TEXT NOT NULL REFERENCES trajectories(trajectory_id),
    seq               INTEGER NOT NULL,
    unit_index        INTEGER NOT NULL,
    type              TEXT NOT NULL,
    bank_after_cents  INTEGER NOT NULL,
    table_after_cents INTEGER NOT NULL,
    detail_json       TEXT NOT NULL,  -- HAND_RESULT: the seat's hand record
    content_hash      TEXT NOT NULL,
    PRIMARY KEY (trajectory_id, seq),
    UNIQUE (trajectory_id, unit_index, type)
);
CREATE TABLE postings (
    trajectory_id TEXT NOT NULL,
    seq           INTEGER NOT NULL,
    line_no       INTEGER NOT NULL,
    payer         TEXT NOT NULL,
    payee         TEXT NOT NULL,
    amount_cents  INTEGER NOT NULL CHECK (amount_cents > 0),
    PRIMARY KEY (trajectory_id, seq, line_no),
    FOREIGN KEY (trajectory_id, seq) REFERENCES events(trajectory_id, seq)
);
CREATE TABLE balances (
    trajectory_id TEXT NOT NULL REFERENCES trajectories(trajectory_id),
    account       TEXT NOT NULL,
    cents         INTEGER NOT NULL,
    PRIMARY KEY (trajectory_id, account)
);
CREATE TABLE equity_samples (
    trajectory_id TEXT NOT NULL,
    seq           INTEGER NOT NULL,
    equity_cents  INTEGER NOT NULL,
    PRIMARY KEY (trajectory_id, seq)
);
CREATE TABLE fault_audit (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    trajectory_id  TEXT NOT NULL,
    kind           TEXT NOT NULL,
    unit_index     INTEGER NOT NULL,
    type           TEXT NOT NULL,
    seq            INTEGER NOT NULL,  -- sequence number of the first delivery
    bound_seq      INTEGER NOT NULL,  -- seq_conflict: the occupied number, else -1
    offending_hash TEXT NOT NULL,
    booked_hash    TEXT NOT NULL,
    UNIQUE (trajectory_id, kind, unit_index, type, bound_seq, offending_hash)
);
"""


class IncompatibleLedger(Exception):
    """The file was written by another schema version or is not a cash ledger."""


@dataclass(frozen=True)
class Posting:
    payer: str
    payee: str
    amount_cents: int
    line_no: int = 0  # presentation only; not part of the business content


@dataclass(frozen=True)
class Event:
    """OPEN, BUYIN, TOPUP, STOP or CLOSE for one trajectory."""

    trajectory_id: str
    seq: int
    unit_index: int
    type: str
    bank_after_cents: int
    table_after_cents: int
    postings: tuple[Posting, ...] = ()
    # STOP / CLOSE: the seat's stack as reported by the engine, checked
    # against the ledger before anything else about the event
    engine_stack_cents: int | None = None
    # OPEN only
    planned_hands: int | None = None
    big_blind_cents: int | None = None
    buyin_cents: int | None = None
    allow_topup: bool | None = None


@dataclass(frozen=True)
class SeatResult:
    """One seat's part of a hand. ``trajectory_id`` is None for seats whose
    account is not kept in this ledger; they still take part in every check."""

    seat: int
    stack_before_cents: int
    contributed_cents: int
    refunded_uncalled_cents: int
    won_net_of_rake_cents: int
    stack_after_cents: int
    trajectory_id: str | None = None
    seq: int | None = None
    unit_index: int | None = None


@dataclass(frozen=True)
class TableHand:
    hand_id: str
    seats: tuple[SeatResult, ...]
    saw_flop: bool
    rake_cents: int
    # stack after the hand per seat, from an evaluator that does not share
    # the settlement code that produced ``seats``
    expected_after_cents: tuple[tuple[int, int], ...]
    rake_bps: int = 0
    rake_cap_cents: int = 0


@dataclass(frozen=True)
class Result:
    status: str
    code: str


@dataclass(frozen=True)
class Summary:
    trajectory_id: str
    status: str  # open | stopped | completed
    suspended: bool
    fault: bool
    event_count: int
    audit_count: int
    bank_cents: int
    table_cents: int
    equity_cents: int
    net_cents: int
    planned_hands: int
    hands_played: int
    completion: Fraction
    bb_per_100_planned: Fraction  # the main score: net over *planned* hands
    bb_per_100_played: Fraction | None
    max_drawdown: Fraction  # share of the running equity peak, after OPEN and each hand


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def cents_to_units(cents) -> Fraction:
    """Exact conversion; 1 cent is 1/100 unit, never 1 unit."""
    return Fraction(cents) / CENTS_PER_UNIT


def bb_per_100(net_cents: int, big_blind_cents: int, hands: int) -> Fraction:
    """Net result in big blinds per 100 hands, exact."""
    if not (_is_int(net_cents) and _is_int(big_blind_cents) and _is_int(hands)):
        raise ValueError("integers required")
    if big_blind_cents <= 0 or hands <= 0:
        raise ValueError("big blind and hand count must be positive")
    return Fraction(net_cents * 100, big_blind_cents * hands)


def effective_pots(contributed_cents) -> tuple[list[int], list[int]]:
    """Split per-seat contributions into (uncalled refund per seat, pot layers).

    The part of the largest contribution that nobody matched goes back to its
    owner and is in no pot. Layers come main pot first.
    """
    amounts = list(contributed_cents)
    refunds = [0] * len(amounts)
    if len(amounts) >= 2:
        top, second = sorted(amounts, reverse=True)[:2]
        if top > second:
            i = amounts.index(top)
            refunds[i] = top - second
            amounts[i] = second
    layers, floor = [], 0
    for level in sorted({a for a in amounts if a > 0}):
        layers.append((level - floor) * sum(1 for a in amounts if a >= level))
        floor = level
    return refunds, layers


def rake_by_layer(pot_layers_cents, saw_flop: bool, rake_bps: int, rake_cap_cents: int) -> list[int]:
    """Rake per pot layer: no flop, no rake; otherwise the rate applies to the
    cumulative effective pot of the hand, rounded down once, under one shared
    cap, and each layer is charged only the increase."""
    out, pot, charged = [], 0, 0
    for layer in pot_layers_cents:
        pot += layer
        due = min(rake_cap_cents, pot * rake_bps // BPS) if saw_flop else 0
        out.append(due - charged)
        charged = due
    return out


def _digest(body) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def event_hash(e: Event) -> str:
    """Business content: everything except seq and posting order/line numbers."""
    return _digest({
        "trajectory_id": e.trajectory_id,
        "unit_index": e.unit_index,
        "type": e.type,
        "bank_after_cents": e.bank_after_cents,
        "table_after_cents": e.table_after_cents,
        "postings": sorted([p.payer, p.payee, p.amount_cents] for p in e.postings),
        "engine_stack_cents": e.engine_stack_cents,
        "open": [e.planned_hands, e.big_blind_cents, e.buyin_cents, e.allow_topup],
    })


def _seat_detail(hand: TableHand, s: SeatResult) -> dict:
    return {
        "hand_id": hand.hand_id,
        "seat": s.seat,
        "stack_before_cents": s.stack_before_cents,
        "contributed_cents": s.contributed_cents,
        "refunded_uncalled_cents": s.refunded_uncalled_cents,
        "won_net_of_rake_cents": s.won_net_of_rake_cents,
        "stack_after_cents": s.stack_after_cents,
        "rake_info_cents": hand.rake_cents,  # for the table check only, never posted
    }


def seat_hash(hand: TableHand, s: SeatResult) -> str:
    return _digest({"trajectory_id": s.trajectory_id, "unit_index": s.unit_index,
                    "type": HAND_RESULT, **_seat_detail(hand, s)})


def hand_hash(hand: TableHand) -> str:
    return _digest({
        "hand_id": hand.hand_id,
        "saw_flop": hand.saw_flop,
        "rake": [hand.rake_cents, hand.rake_bps, hand.rake_cap_cents],
        "seats": sorted(
            [s.seat, s.trajectory_id, s.unit_index, s.stack_before_cents, s.contributed_cents,
             s.refunded_uncalled_cents, s.won_net_of_rake_cents, s.stack_after_cents]
            for s in hand.seats
        ),
        "expected": sorted(list(x) for x in hand.expected_after_cents),
    })


class CashLedger:
    """One SQLite file, any number of isolated trajectories."""

    def __init__(self, path: str):
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA synchronous = FULL")
        self._init_schema()
        # Test seams for crash simulation. ``before_commit`` and
        # ``after_commit`` get the submitted Event or TableHand;
        # ``after_seat_booked`` fires inside a hand after each seat is written.
        self.before_commit = None
        self.after_commit = None
        self.after_seat_booked = None

    def _init_schema(self) -> None:
        db = self._db
        db.execute("BEGIN IMMEDIATE")
        try:
            app = db.execute("PRAGMA application_id").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            tables = db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
            if (app, version, tables) == (0, 0, 0):
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif (app, version) != (APPLICATION_ID, SCHEMA_VERSION):
                raise IncompatibleLedger(
                    f"application_id {app:#x}, schema version {version}; this code writes"
                    f" {APPLICATION_ID:#x} version {SCHEMA_VERSION} and will not touch the file"
                )
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            db.close()
            raise

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _write(self, subject):
        db = self._db
        db.execute("BEGIN IMMEDIATE")
        outcome = []
        try:
            yield outcome
            if outcome and outcome[0].status == ACCEPTED and self.before_commit:
                self.before_commit(subject)
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        if outcome and outcome[0].status == ACCEPTED and self.after_commit:
            self.after_commit(subject)

    @contextmanager
    def _snapshot(self):
        """One read transaction, so a report never mixes two commits."""
        self._db.execute("BEGIN")
        try:
            yield
        finally:
            self._db.execute("COMMIT")

    # ------------------------------------------------------- shared helpers

    def _traj(self, trajectory_id: str):
        return self._db.execute(
            "SELECT planned_hands, big_blind_cents, buyin_cents, allow_topup, status, suspended,"
            " next_seq, hands_played FROM trajectories WHERE trajectory_id = ?",
            (trajectory_id,),
        ).fetchone()

    def _booked(self, trajectory_id: str, unit_index: int, typ: str):
        return self._db.execute(
            "SELECT content_hash FROM events WHERE trajectory_id = ? AND unit_index = ? AND type = ?",
            (trajectory_id, unit_index, typ),
        ).fetchone()

    def _admit_new(self, trajectory_id: str, seq: int, traj) -> tuple[str, str] | None:
        """Steps 2-4 for a new key. Returns (status, code) or None to go on.
        For seq_conflict the code is followed by the booked hash."""
        _, _, _, _, status, suspended, next_seq, _ = traj
        if suspended:
            return REJECTED, "suspended"
        if status == "stopped":
            return REJECTED, "after_stop"
        if status == "completed":
            return REJECTED, "after_close"
        if seq < next_seq:
            other = self._db.execute(
                "SELECT content_hash FROM events WHERE trajectory_id = ? AND seq = ?",
                (trajectory_id, seq),
            ).fetchone()
            if other:
                return FAULT, other[0]
        if seq != next_seq:
            return REJECTED, "out_of_order"
        return None

    def _balances(self, trajectory_id: str) -> dict[str, int]:
        return dict(
            self._db.execute(
                "SELECT account, cents FROM balances WHERE trajectory_id = ?", (trajectory_id,)
            ).fetchall()
        )

    def _book(self, trajectory_id, seq, unit_index, typ, bank_after, table_after, detail, digest,
              moves, sample: bool) -> None:
        db = self._db
        db.execute(
            "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (trajectory_id, seq, unit_index, typ, bank_after, table_after,
             json.dumps(detail, sort_keys=True), digest),
        )
        # stored in canonical order so equal business content gives equal rows
        rows = sorted(moves)
        db.executemany(
            "INSERT INTO postings VALUES (?, ?, ?, ?, ?, ?)",
            [(trajectory_id, seq, i, *row) for i, row in enumerate(rows)],
        )
        for payer, payee, amount in rows:
            db.execute(
                "UPDATE balances SET cents = cents - ? WHERE trajectory_id = ? AND account = ?",
                (amount, trajectory_id, payer),
            )
            db.execute(
                "UPDATE balances SET cents = cents + ? WHERE trajectory_id = ? AND account = ?",
                (amount, trajectory_id, payee),
            )
        cents = self._balances(trajectory_id)
        if (sum(cents.values()) != 0 or cents[BANK] != bank_after or cents[TABLE] != table_after
                or bank_after < 0 or table_after < 0):
            raise AssertionError(f"ledger invariant broken for {trajectory_id}: {cents}")
        db.execute(
            "UPDATE trajectories SET next_seq = ? WHERE trajectory_id = ?", (seq + 1, trajectory_id)
        )
        if sample:
            db.execute(
                "INSERT INTO equity_samples VALUES (?, ?, ?)",
                (trajectory_id, seq, bank_after + table_after),
            )

    def _fault(self, trajectory_id, kind, unit_index, typ, seq, digest, booked_hash) -> Result:
        db = self._db
        db.execute(
            "INSERT OR IGNORE INTO fault_audit"
            " (trajectory_id, kind, unit_index, type, seq, bound_seq, offending_hash, booked_hash)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (trajectory_id, kind, unit_index, typ, seq,
             seq if kind == "seq_conflict" else -1, digest, booked_hash),
        )
        db.execute(
            "UPDATE trajectories SET fault = 1,"
            " suspended = CASE WHEN status = 'open' THEN 1 ELSE suspended END"
            " WHERE trajectory_id = ?",
            (trajectory_id,),
        )
        return Result(FAULT, kind)

    # ------------------------------------------------------- account events

    def submit(self, event: Event) -> Result:
        shape = self._event_shape_error(event)
        if shape:
            return Result(REJECTED, shape)
        with self._write(event) as outcome:
            outcome.append(self._decide_event(event))
        return outcome[0]

    @staticmethod
    def _event_shape_error(e: Event) -> str | None:
        """Only what cannot be hashed or keyed safely; value rules come later."""
        if not isinstance(e.trajectory_id, str) or not e.trajectory_id:
            return "bad_event"
        if e.type not in ACCOUNT_EVENT_TYPES or not _is_int(e.seq) or not _is_int(e.unit_index):
            return "bad_event"
        if not _is_int(e.bank_after_cents) or not _is_int(e.table_after_cents):
            return "bad_amount"
        if e.engine_stack_cents is not None and not _is_int(e.engine_stack_cents):
            return "bad_amount"
        for p in e.postings:
            if not _is_int(p.amount_cents):
                return "bad_amount"
            if p.payer not in ACCOUNTS or p.payee not in ACCOUNTS:
                return "bad_account"
        for x in (e.planned_hands, e.big_blind_cents, e.buyin_cents):
            if x is not None and not _is_int(x):
                return "bad_amount"
        if e.allow_topup is not None and not isinstance(e.allow_topup, bool):
            return "bad_event"
        return None

    def _decide_event(self, e: Event) -> Result:
        digest = event_hash(e)
        booked = self._booked(e.trajectory_id, e.unit_index, e.type)
        if booked:
            if booked[0] == digest:
                return Result(DUPLICATE, DUPLICATE)
            return self._fault(e.trajectory_id, "key_conflict", e.unit_index, e.type, e.seq,
                               digest, booked[0])
        traj = self._traj(e.trajectory_id)
        if traj is None:
            return self._open(e, digest) if e.type == OPEN else Result(REJECTED, "unknown_trajectory")
        admit = self._admit_new(e.trajectory_id, e.seq, traj)
        if admit:
            if admit[0] == FAULT:
                return self._fault(e.trajectory_id, "seq_conflict", e.unit_index, e.type, e.seq,
                                   digest, admit[1])
            return Result(*admit)

        planned, _, buyin, allow_topup, _, _, _, played = traj
        if e.type == OPEN:
            return Result(REJECTED, "bad_event")
        if (e.planned_hands, e.big_blind_cents, e.buyin_cents, e.allow_topup) != (None,) * 4:
            return Result(REJECTED, "config_on_non_open")
        if any(p.amount_cents <= 0 for p in e.postings):
            return Result(REJECTED, "bad_amount")
        cents = self._balances(e.trajectory_id)
        bank, table = cents[BANK], cents[TABLE]
        moves = [(p.payer, p.payee, p.amount_cents) for p in e.postings]
        nxt = played + 1  # the next hand to play
        new_status = None

        if e.type in (STOP, CLOSE):
            # the engine's view of the seat is compared first: a disagreement
            # means neither side may decide whether the run can end
            if e.engine_stack_cents is None:
                return Result(REJECTED, "engine_stack_missing")
            if e.engine_stack_cents != table:
                kind = "stop_mismatch" if e.type == STOP else "close_mismatch"
                return self._fault(e.trajectory_id, kind, e.unit_index, e.type, e.seq, digest, "")
        elif e.engine_stack_cents is not None:
            return Result(REJECTED, "bad_event")

        if e.type in (BUYIN, TOPUP):
            if nxt > planned:
                return Result(REJECTED, "nothing_left_to_play")
            if e.unit_index != nxt:
                return Result(REJECTED, "bad_unit_index")
            if len(moves) != 1 or moves[0][:2] != (BANK, TABLE):
                return Result(REJECTED, "bad_posting")
            amount = moves[0][2]
            if e.type == BUYIN:
                if table > 0:
                    return Result(REJECTED, "buyin_with_chips")
                if amount < buyin:
                    return Result(REJECTED, "short_buyin")
                if amount > buyin:
                    return Result(REJECTED, "buyin_mismatch")
            else:
                if not allow_topup:
                    return Result(REJECTED, "topup_disabled")
                if table == 0:
                    return Result(REJECTED, "topup_without_chips")
                if table + amount > buyin:
                    return Result(REJECTED, "topup_above_buyin")
            if bank < amount:
                return Result(REJECTED, "insufficient_bankroll")
        elif e.type == STOP:
            if moves:
                return Result(REJECTED, "bad_posting")
            if nxt > planned:
                return Result(REJECTED, "nothing_left_to_play")
            if e.unit_index != nxt:
                return Result(REJECTED, "bad_unit_index")
            if table > 0:
                return Result(REJECTED, "premature_stop")
            if bank >= buyin:
                return Result(REJECTED, "can_rebuy")
            new_status = "stopped"
        else:  # CLOSE
            if played != planned:
                return Result(REJECTED, "premature_close")
            if e.unit_index != planned + 1:
                return Result(REJECTED, "bad_unit_index")
            want = [(TABLE, BANK, table)] if table else []
            if moves != want:
                return Result(REJECTED, "bad_posting")
            new_status = "completed"

        delta = {a: 0 for a in ACCOUNTS}
        for payer, payee, amount in moves:
            delta[payer] -= amount
            delta[payee] += amount
        if (bank + delta[BANK], table + delta[TABLE]) != (e.bank_after_cents, e.table_after_cents):
            return Result(REJECTED, "balance_mismatch")
        detail = {} if e.engine_stack_cents is None else {"engine_stack_cents": e.engine_stack_cents}
        self._book(e.trajectory_id, e.seq, e.unit_index, e.type, e.bank_after_cents,
                   e.table_after_cents, detail, digest, moves, sample=False)
        if new_status:
            self._db.execute(
                "UPDATE trajectories SET status = ? WHERE trajectory_id = ?",
                (new_status, e.trajectory_id),
            )
        return Result(ACCEPTED, ACCEPTED)

    def _open(self, e: Event, digest: str) -> Result:
        if e.seq != 0 or e.unit_index != 0 or e.engine_stack_cents is not None:
            return Result(REJECTED, "bad_event")
        config = (e.planned_hands, e.big_blind_cents, e.buyin_cents)
        if any(x is None or x <= 0 for x in config) or e.allow_topup is None:
            return Result(REJECTED, "bad_config")
        if len(e.postings) != 1 or (e.postings[0].payer, e.postings[0].payee) != (SEED, BANK):
            return Result(REJECTED, "bad_posting")
        start = e.postings[0].amount_cents
        if start <= 0:
            return Result(REJECTED, "bad_amount")
        if (e.bank_after_cents, e.table_after_cents) != (start, 0):
            return Result(REJECTED, "balance_mismatch")
        db = self._db
        db.execute(
            "INSERT INTO trajectories (trajectory_id, planned_hands, big_blind_cents, buyin_cents,"
            " allow_topup, start_cents, status, next_seq) VALUES (?, ?, ?, ?, ?, ?, 'open', 0)",
            (e.trajectory_id, *config, int(e.allow_topup), start),
        )
        db.executemany(
            "INSERT INTO balances VALUES (?, ?, 0)", [(e.trajectory_id, a) for a in ACCOUNTS]
        )
        self._book(e.trajectory_id, 0, 0, OPEN, start, 0, {}, digest, [(SEED, BANK, start)],
                   sample=True)
        return Result(ACCEPTED, ACCEPTED)

    # ---------------------------------------------------------------- hands

    def submit_hand(self, hand: TableHand) -> Result:
        shape = self._hand_shape_error(hand)
        if shape:
            return Result(REJECTED, shape)
        with self._write(hand) as outcome:
            outcome.append(self._decide_hand(hand))
        return outcome[0]

    @staticmethod
    def _hand_shape_error(h: TableHand) -> str | None:
        if not isinstance(h.hand_id, str) or not h.hand_id or not isinstance(h.saw_flop, bool):
            return "bad_event"
        if not h.seats or len({s.seat for s in h.seats}) != len(h.seats):
            return "bad_event"
        if not all(_is_int(x) for x in (h.rake_cents, h.rake_bps, h.rake_cap_cents)):
            return "bad_amount"
        tracked = [s for s in h.seats if s.trajectory_id is not None]
        if not tracked or len({s.trajectory_id for s in tracked}) != len(tracked):
            return "bad_event"
        for s in h.seats:
            if not _is_int(s.seat):
                return "bad_event"
            amounts = (s.stack_before_cents, s.contributed_cents, s.refunded_uncalled_cents,
                       s.won_net_of_rake_cents, s.stack_after_cents)
            if not all(_is_int(x) for x in amounts):
                return "bad_amount"
            if s.trajectory_id is not None:
                if not isinstance(s.trajectory_id, str) or not s.trajectory_id:
                    return "bad_event"
                if not _is_int(s.seq) or not _is_int(s.unit_index):
                    return "bad_event"
        try:
            expected = dict(h.expected_after_cents)
        except (TypeError, ValueError):
            return "bad_event"
        if len(expected) != len(h.expected_after_cents) or set(expected) != {s.seat for s in h.seats}:
            return "bad_event"
        if not all(_is_int(v) for v in expected.values()):
            return "bad_amount"
        return None

    def _decide_hand(self, h: TableHand) -> Result:
        tracked = sorted((s for s in h.seats if s.trajectory_id is not None), key=lambda s: s.seat)
        whole = hand_hash(h)
        digests = {s.seat: seat_hash(h, s) for s in tracked}

        # 1. booked keys first
        booked = {s.seat: self._booked(s.trajectory_id, s.unit_index, HAND_RESULT) for s in tracked}
        conflicts = [s for s in tracked if booked[s.seat] and booked[s.seat][0] != digests[s.seat]]
        if conflicts:
            for s in conflicts:
                self._fault(s.trajectory_id, "key_conflict", s.unit_index, HAND_RESULT, s.seq,
                            digests[s.seat], booked[s.seat][0])
            return Result(FAULT, "key_conflict")
        if all(booked.values()):
            return Result(DUPLICATE, DUPLICATE)
        if any(booked.values()):
            return Result(REJECTED, "partial_hand")  # booked for some seats only

        # 2-4. every tracked seat must be able to take a new event
        trajs = {}
        for s in tracked:
            traj = self._traj(s.trajectory_id)
            if traj is None:
                return Result(REJECTED, "unknown_trajectory")
            trajs[s.seat] = traj
        for s in tracked:
            admit = self._admit_new(s.trajectory_id, s.seq, trajs[s.seat])
            if admit:
                if admit[0] == FAULT:
                    return self._fault(s.trajectory_id, "seq_conflict", s.unit_index, HAND_RESULT,
                                       s.seq, digests[s.seat], admit[1])
                return Result(*admit)

        # 5a. each seat on its own
        if h.rake_cents < 0 or h.rake_bps < 0 or h.rake_cap_cents < 0:
            return Result(REJECTED, "bad_amount")
        for s in h.seats:
            if min(s.stack_before_cents, s.contributed_cents, s.refunded_uncalled_cents,
                   s.won_net_of_rake_cents, s.stack_after_cents) < 0:
                return Result(REJECTED, "bad_amount")
            if s.contributed_cents > s.stack_before_cents:
                return Result(REJECTED, "over_contribution")
            if s.stack_after_cents != (s.stack_before_cents - s.contributed_cents
                                       + s.refunded_uncalled_cents + s.won_net_of_rake_cents):
                return Result(REJECTED, "stack_arithmetic")
        for s in tracked:
            played = trajs[s.seat][7]
            if s.unit_index != played + 1:
                return Result(REJECTED, "bad_unit_index")
            if played + 1 > trajs[s.seat][0]:
                return Result(REJECTED, "nothing_left_to_play")
            table = self._balances(s.trajectory_id)[TABLE]
            if s.stack_before_cents != table:
                return Result(REJECTED, "stack_mismatch")
            if table == 0:
                return Result(REJECTED, "no_chips")

        # 5b. the table: refunds and rake recomputed from the contributions
        ordered = sorted(h.seats, key=lambda s: s.seat)
        refunds, layers = effective_pots([s.contributed_cents for s in ordered])
        if refunds != [s.refunded_uncalled_cents for s in ordered]:
            return Result(REJECTED, "refund_mismatch")
        if h.rake_cents != sum(rake_by_layer(layers, h.saw_flop, h.rake_bps, h.rake_cap_cents)):
            return Result(REJECTED, "rake_mismatch")
        net_sum = sum(s.stack_after_cents - s.stack_before_cents for s in ordered)
        if net_sum + h.rake_cents != 0:
            # chips left the table or appeared on it: every seat is suspect
            for s in tracked:
                self._fault(s.trajectory_id, "table_imbalance", s.unit_index, HAND_RESULT, s.seq,
                            whole, "")
            return Result(FAULT, "table_imbalance")

        # 5c. seat by seat against the independent expectation
        expected = dict(h.expected_after_cents)
        if any(s.stack_after_cents != expected[s.seat] for s in ordered):
            for s in tracked:
                self._fault(s.trajectory_id, "seat_mismatch", s.unit_index, HAND_RESULT, s.seq,
                            whole, "")
            return Result(FAULT, "seat_mismatch")

        for s in tracked:
            net = s.stack_after_cents - s.stack_before_cents
            moves = [(OTHERS, TABLE, net)] if net > 0 else [(TABLE, OTHERS, -net)] if net < 0 else []
            bank = self._balances(s.trajectory_id)[BANK]
            self._book(s.trajectory_id, s.seq, s.unit_index, HAND_RESULT, bank, s.stack_after_cents,
                       _seat_detail(h, s), digests[s.seat], moves, sample=True)
            self._db.execute(
                "UPDATE trajectories SET hands_played = hands_played + 1 WHERE trajectory_id = ?",
                (s.trajectory_id,),
            )
            if self.after_seat_booked:
                self.after_seat_booked(s)
        return Result(ACCEPTED, ACCEPTED)

    # ----------------------------------------------------------------- read

    def balances(self, trajectory_id: str) -> dict[str, int]:
        return self._balances(trajectory_id)

    def journal(self, trajectory_id: str) -> list[tuple]:
        """(seq, unit_index, type, bank_after, table_after, detail, postings) by seq."""
        with self._snapshot():
            db = self._db
            out = []
            for seq, unit, typ, bank_after, table_after, detail in db.execute(
                "SELECT seq, unit_index, type, bank_after_cents, table_after_cents, detail_json"
                " FROM events WHERE trajectory_id = ? ORDER BY seq",
                (trajectory_id,),
            ).fetchall():
                lines = tuple(
                    db.execute(
                        "SELECT payer, payee, amount_cents FROM postings"
                        " WHERE trajectory_id = ? AND seq = ? ORDER BY line_no",
                        (trajectory_id, seq),
                    ).fetchall()
                )
                out.append((seq, unit, typ, bank_after, table_after, json.loads(detail), lines))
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
            "SELECT planned_hands, big_blind_cents, start_cents, status, suspended, fault,"
            " hands_played FROM trajectories WHERE trajectory_id = ?",
            (trajectory_id,),
        ).fetchone()
        if row is None:
            raise KeyError(trajectory_id)
        planned, big_blind, start, status, suspended, fault, played = row
        cents = self._balances(trajectory_id)
        equity = cents[BANK] + cents[TABLE]
        net = equity - start

        peak, drawdown = 0, Fraction(0)
        for (sample,) in db.execute(
            "SELECT equity_cents FROM equity_samples WHERE trajectory_id = ? ORDER BY seq",
            (trajectory_id,),
        ).fetchall():
            peak = max(peak, sample)
            drawdown = max(drawdown, Fraction(peak - sample, peak))

        def one(sql: str) -> int:
            return db.execute(sql, (trajectory_id,)).fetchone()[0]

        return Summary(
            trajectory_id=trajectory_id,
            status=status,
            suspended=bool(suspended),
            fault=bool(fault),
            event_count=one("SELECT COUNT(*) FROM events WHERE trajectory_id = ?"),
            audit_count=one("SELECT COUNT(*) FROM fault_audit WHERE trajectory_id = ?"),
            bank_cents=cents[BANK],
            table_cents=cents[TABLE],
            equity_cents=equity,
            net_cents=net,
            planned_hands=planned,
            hands_played=played,
            completion=Fraction(played, planned),
            bb_per_100_planned=bb_per_100(net, big_blind, planned),
            bb_per_100_played=bb_per_100(net, big_blind, played) if played else None,
            max_drawdown=drawdown,
        )


# ------------------------------------------------------------ event builders


def open_event(trajectory_id, start_cents, planned_hands, big_blind_cents, buyin_cents,
               allow_topup=False) -> Event:
    return Event(
        trajectory_id, 0, 0, OPEN, start_cents, 0, (Posting(SEED, BANK, start_cents),),
        planned_hands=planned_hands, big_blind_cents=big_blind_cents, buyin_cents=buyin_cents,
        allow_topup=allow_topup,
    )


def buyin_event(trajectory_id, seq, unit_index, amount_cents, bank_after_cents, table_after_cents):
    return Event(trajectory_id, seq, unit_index, BUYIN, bank_after_cents, table_after_cents,
                 (Posting(BANK, TABLE, amount_cents),))


def topup_event(trajectory_id, seq, unit_index, amount_cents, bank_after_cents, table_after_cents):
    return Event(trajectory_id, seq, unit_index, TOPUP, bank_after_cents, table_after_cents,
                 (Posting(BANK, TABLE, amount_cents),))


def stop_event(trajectory_id, seq, unit_index, bank_after_cents, engine_stack_cents) -> Event:
    return Event(trajectory_id, seq, unit_index, STOP, bank_after_cents, 0,
                 engine_stack_cents=engine_stack_cents)


def close_event(trajectory_id, seq, unit_index, leaving_cents, bank_after_cents,
                engine_stack_cents) -> Event:
    """Only the integer 0 means "nothing to carry off the table"."""
    nothing = _is_int(leaving_cents) and leaving_cents == 0
    lines = () if nothing else (Posting(TABLE, BANK, leaving_cents),)
    return Event(trajectory_id, seq, unit_index, CLOSE, bank_after_cents, 0, lines,
                 engine_stack_cents=engine_stack_cents)
