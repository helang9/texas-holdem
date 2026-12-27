"""Audit records of hands in SQLite: write, resend, and check on reopening.

One session is bound to one table. Hands are keyed by (session, hand number)
and numbered from 1 without gaps. A new hand must first pass the replay check
of `hand_record.verify`; it is then stored in one transaction, both as rows
(opening inputs, deck, forced bets and actions in order, per-seat results) and
as the canonical record text. The session row keeps the number of the last
committed hand, written in the same transaction and independent of the hand
rows, so a hand that disappears later is noticed. A key that is already stored is compared with
what is stored: the same content is ignored, different content is a conflict
and never overwrites.

On opening, every session that has any row is read back in order, from hand 1
to the committed last number. Each hand is rebuilt from its rows (whose
indices must run from 0 without gaps), compared with the stored text on the
canonical text of both, so that types count, and replayed. The first hand that
is missing or does not check out blocks every further write to that session,
as does a failed `audit` call later on; nothing is repaired, re-dealt or
filled in. Schema version 2; files of version 1 are refused.

The store holds seeds and hidden cards and is for the offline referee only.
Results and errors carry a code and a place, never a value.

Single table per session, single writer.
"""

import itertools
import re
import sqlite3
from dataclasses import dataclass

from .hand_record import _STEP_FIELDS, _TOP_FIELDS, dumps, loads, verify

APPLICATION_ID = 0x44303242
SCHEMA_VERSION = 2
_INT64 = 2**63 - 1

ACCEPTED = "accepted"
DUPLICATE = "duplicate_ignored"
REJECTED = "rejected"
CONFLICT = "conflict"

_TABLES = ("sessions", "hands", "hand_cards", "hand_steps", "hand_seats")
# every column of every table, in the order the schema declares them; the session comes first
_COLUMNS = {
    "sessions": ("session_id", "table_id", "last_hand_no"),
    "hands": ("session_id", "hand_no", "format", "engine", "evaluator", "button", "sb", "bb", "ante",
              "rake_bps", "cap", "seed", "rake", "record"),
    "hand_cards": ("session_id", "hand_no", "pile", "idx", "card"),
    "hand_steps": ("session_id", "hand_no", "kind", "idx", "street", "seat", "action", "target", "amount",
                   "street_total", "pot"),
    "hand_seats": ("session_id", "hand_no", "seat", "stack_before", "contributed", "refunded", "won",
                   "stack_after"),
}
_RULES = ("sb", "bb", "ante", "rake_bps", "cap")
_SEAT = ("contributed", "refunded", "won", "stack_after")

SCHEMA = """
CREATE TABLE sessions (
    session_id   TEXT PRIMARY KEY,
    table_id     TEXT NOT NULL,
    last_hand_no INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE hands (
    session_id TEXT NOT NULL REFERENCES sessions,
    hand_no    INTEGER NOT NULL,
    format     INTEGER NOT NULL,
    engine     TEXT NOT NULL,
    evaluator  TEXT NOT NULL,
    button     INTEGER NOT NULL,
    sb INTEGER NOT NULL, bb INTEGER NOT NULL, ante INTEGER NOT NULL,
    rake_bps INTEGER NOT NULL, cap INTEGER NOT NULL,
    seed       TEXT NOT NULL,
    rake       INTEGER NOT NULL,
    record     TEXT NOT NULL,
    PRIMARY KEY (session_id, hand_no)
) WITHOUT ROWID;
CREATE TABLE hand_cards (
    session_id TEXT NOT NULL, hand_no INTEGER NOT NULL,
    pile TEXT NOT NULL CHECK (pile IN ('deck', 'board')),
    idx INTEGER NOT NULL, card TEXT NOT NULL,
    PRIMARY KEY (session_id, hand_no, pile, idx),
    FOREIGN KEY (session_id, hand_no) REFERENCES hands
) WITHOUT ROWID;
CREATE TABLE hand_steps (
    session_id TEXT NOT NULL, hand_no INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('forced', 'actions')),
    idx INTEGER NOT NULL,
    street INTEGER NOT NULL, seat INTEGER NOT NULL, action TEXT NOT NULL,
    target INTEGER, amount INTEGER NOT NULL, street_total INTEGER NOT NULL, pot INTEGER NOT NULL,
    PRIMARY KEY (session_id, hand_no, kind, idx),
    FOREIGN KEY (session_id, hand_no) REFERENCES hands
) WITHOUT ROWID;
CREATE TABLE hand_seats (
    session_id TEXT NOT NULL, hand_no INTEGER NOT NULL, seat INTEGER NOT NULL,
    stack_before INTEGER NOT NULL, contributed INTEGER NOT NULL, refunded INTEGER NOT NULL,
    won INTEGER NOT NULL, stack_after INTEGER NOT NULL,
    PRIMARY KEY (session_id, hand_no, seat),
    FOREIGN KEY (session_id, hand_no) REFERENCES hands
) WITHOUT ROWID
"""


_DECIMAL = re.compile(r"0|-?[1-9][0-9]*")


class _Undecodable:
    """Stands in for stored text that is not valid UTF-8. Carries none of it."""

    def __repr__(self):
        return "<undecodable text>"


_UNDECODABLE = _Undecodable()


def _strict_text(raw: bytes):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return _UNDECODABLE


def _seed(stored):
    """The seed column as an integer if it is the canonical decimal text of one."""
    if type(stored) is str and _DECIMAL.fullmatch(stored):
        try:
            return int(stored)
        except ValueError:  # more digits than this Python converts
            pass
    return None


class IncompatibleStore(Exception):
    pass


@dataclass(frozen=True)
class Result:
    status: str
    code: str
    path: str = ""


@dataclass(frozen=True)
class Audit:
    """`hands` is how many hands checked out, in order, before the first bad one."""

    ok: bool
    hands: int
    code: str = "ok"
    path: str = ""


def _is_number(value) -> bool:
    return type(value) in (int, float)


def _storage_order(value):
    """The order the database itself sorts stored values in: nothing, numbers, text, the rest."""
    if value is None:
        return (0, 0)
    if _is_number(value):
        return (1, value)
    if type(value) is str:
        return (2, value)
    return (3, 0)


def _text(value) -> str | None:
    try:
        return dumps(value)
    except (TypeError, ValueError):
        return None


def _first_difference(a: dict, b: dict) -> str:
    """Place of the first field that differs, in the order a record is written.

    Values are compared on their canonical text, so 0, false and 0.0 differ.
    """
    for name in _TOP_FIELDS:
        x, y = a.get(name), b.get(name)
        if name in a and name in b and _text(x) == _text(y) is not None:
            continue
        if type(x) is list and type(y) is list:
            for i in range(max(len(x), len(y))):
                if i >= len(x) or i >= len(y) or _text(x[i]) != _text(y[i]):
                    return f"{name}[{i}]"
        return name
    return ""


def _out_of_range(record: dict) -> str:
    """Place of the first integer SQLite cannot hold. The seed is stored as text."""

    def walk(value, path):
        if type(value) is int:
            return path if abs(value) > _INT64 else ""
        if type(value) is dict:
            value = [(f"{path}.{k}", v) for k, v in value.items()]
        elif type(value) is list:
            value = [(f"{path}[{i}]", v) for i, v in enumerate(value)]
        else:
            return ""
        return next((found for found in (walk(v, p) for p, v in value) if found), "")

    for name in _TOP_FIELDS:
        if name != "seed" and (found := walk(record.get(name), name)):
            return found
    return ""


class SourceUnanswered(sqlite3.Error):
    """A read of the store came back without having been run, or outside a transaction that held.

    It says nothing about the session: neither that it is sound nor that it is damaged. It is a
    database error, so that whoever already answers for a failing read answers for this one too.
    """


_CALL = itertools.count(1)


class _Bad(Exception):
    def __init__(self, code, path=""):
        super().__init__(code)
        self.code, self.path = code, path


class HandStore:
    def __init__(self, path: str):
        self._db = sqlite3.connect(path, isolation_level=None)
        # Decode stored text here, strictly, so a damaged value becomes a
        # located finding instead of a driver error that quotes the content.
        self._db.text_factory = _strict_text
        self.hooks = {}  # test seams: "partial", "before_commit", "after_commit"
        try:
            self._prepare()
            self._blocked = {}
            # every session that has a row anywhere, with or without a session row
            names = set()
            for table in _TABLES:
                names.update(n for (n,) in self._db.execute(
                    f"SELECT DISTINCT session_id FROM main.{table} WHERE typeof(session_id) = 'text'"
                ) if type(n) is str)
            for session_id in sorted(names):
                self.audit(session_id)
        except BaseException:
            self._db.close()
            raise

    def close(self):
        self._db.close()

    def _prepare(self):
        db = self._db
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        try:
            app = db.execute("PRAGMA application_id").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            objects = db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
            if (app, version, objects) == (0, 0, 0):
                for statement in SCHEMA.split(";"):
                    db.execute(statement)
                db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif (app, version) != (APPLICATION_ID, SCHEMA_VERSION):
                raise IncompatibleStore("not a hand store of this schema version")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise

    def _hook(self, name):
        if name in self.hooks:
            self.hooks[name]()

    # ------------------------------------------------------------------ write

    def submit(self, session_id: str, record) -> Result:
        """Store one hand. `record` is a record dict or its JSON text."""
        if type(session_id) is not str or not session_id:
            return Result(REJECTED, "bad_session")
        if session_id in self._blocked:
            return Result(REJECTED, "session_blocked", self._blocked[session_id].path)
        if type(record) is str:
            try:
                record = loads(record)
            except ValueError:
                return Result(REJECTED, "bad_text")
        if type(record) is not dict:
            return Result(REJECTED, "bad_type")
        try:
            text = dumps(record)
        except (TypeError, ValueError):
            text = None
        hand_no = record.get("hand_no")
        if type(hand_no) is int and abs(hand_no) > _INT64:
            return Result(REJECTED, "out_of_range", "hand_no")

        db = self._db
        if db.in_transaction:
            # the caller's transaction, or one of this store's that could not be ended: it is not
            # taken over, committed or rolled back here, and nothing is read or written inside it
            return Result(REJECTED, "source_unverifiable", "transaction")
        db.execute(f"BEGIN IMMEDIATE /* {next(_CALL)} */")
        if not db.in_transaction:  # it did not begin: nothing may be read or written without it
            return Result(REJECTED, "source_unverifiable", "source")
        try:
            result = self._submit(session_id, record, text, hand_no)
            if result.status == ACCEPTED:
                self._hook("before_commit")
            db.execute(f"COMMIT /* {next(_CALL)} */")
            if db.in_transaction:  # not committed: the hand is not stored, whatever was written
                raise SourceUnanswered
        except SourceUnanswered:  # a read or a write was not made: nothing is decided or stored
            return Result(REJECTED, "source_unverifiable", "source" if self._undone() else "transaction")
        except BaseException:
            self._undone()
            raise
        if result.status == ACCEPTED:
            self._hook("after_commit")
        elif result.code == "session_blocked" and session_id not in self._blocked:
            self.audit(session_id)  # the quick check saw damage: find and keep the place
            if session_id not in self._blocked:
                # the full check does not confirm it: the two did not read the same thing, so
                # nothing is known, the session is not blocked and nothing is stored
                return Result(REJECTED, "source_unverifiable", "source")
            result = Result(REJECTED, "session_blocked", self._blocked[session_id].path)
        return result

    def _undone(self) -> bool:
        """Roll this store's transaction back; False if it is still open afterwards.

        In that case the written rows are still on the connection, uncommitted. That is reported as
        `source_unverifiable / transaction`, and every later submit, audit and read on the connection
        is refused the same way until whoever holds the connection has rolled it back.
        """
        self._db.execute(f"ROLLBACK /* {next(_CALL)} */")
        return not self._db.in_transaction

    def _submit(self, session_id, record, text, hand_no) -> Result:
        # 0. the committed last number must agree with the hand rows that exist
        # Both tables are read whole, every column under its own name, and the session's rows are
        # picked out here: that a key is absent is never concluded from a condition inside a statement.
        sessions = self._table("sessions", session_id)
        bound = sessions[0] if sessions else None
        last = bound[1] if bound else 0
        numbers = self._hand_numbers(session_id)
        total = len(numbers)
        in_range = sum(1 for n in numbers if type(n) is int and type(last) is int and 1 <= n <= last)
        if type(last) is not int or total != last or in_range != last:
            return Result(REJECTED, "session_blocked")
        # 1. a stored key is answered from what is stored
        if type(hand_no) is int and hand_no in numbers:
            # the stored hand must itself check out before it can settle
            # anything; if it does not, the session is blocked instead
            rows = self._session(session_id)
            stored = [row[-1] for row in rows["hands"].get(hand_no, [])]
            if not stored:  # the two reads of the same table do not agree
                raise SourceUnanswered
            try:
                self._check(rows, hand_no, bound[0] if bound else None)
            except _Bad:
                return Result(REJECTED, "session_blocked")
            if text == stored[0]:
                return Result(DUPLICATE, DUPLICATE)
            try:
                path = _first_difference(record, loads(stored[0]))
            except ValueError:
                path = ""
            return Result(CONFLICT, "hand_conflict", path)
        # 2. a new hand must replay
        verdict = verify(record)
        if not verdict.ok:
            return Result(REJECTED, verdict.code, verdict.path)
        if not record["table"]:
            return Result(REJECTED, "bad_table", "table")
        if bound and bound[0] != record["table"]:
            return Result(REJECTED, "table_mismatch", "table")
        if hand_no != last + 1:
            return Result(REJECTED, "hand_number_gap", "hand_no")
        if place := _out_of_range(record):
            return Result(REJECTED, "out_of_range", place)
        # 3. one transaction for the whole hand, with the new last number
        self._store(session_id, record, text, hand_no, bool(bound))
        # 4. the hand is accepted only if the file now holds it: read back, it must be this text again
        #    under the new last number. Otherwise the caller rolls the whole hand back.
        if self._written(session_id, hand_no) != ((record["table"], hand_no), text):
            raise SourceUnanswered
        return Result(ACCEPTED, ACCEPTED)

    def _store(self, session_id, record, text, hand_no, bound: bool) -> None:
        """Write one hand's rows and the new last number; every write names the file itself, as the reads do."""
        db = self._db

        def write(sql, rows):
            # One statement per row, and each must change exactly one row of the file. A statement
            # the connection left unrun changes none; it is not an error of the driver's to pass on.
            for row in rows:
                before = db.total_changes
                try:
                    db.execute(f"{sql} /* {next(_CALL)} */", row)
                except sqlite3.IntegrityError:
                    # the reads above found the key free and the session sound; a write that then
                    # collides contradicts them, so one of the two did not see the file
                    raise SourceUnanswered from None
                if db.total_changes - before != 1:
                    raise SourceUnanswered

        if bound:  # the session row is there, from an earlier hand or from this batch
            write("UPDATE main.sessions SET last_hand_no = ? WHERE session_id = ?", [(hand_no, session_id)])
        else:
            write("INSERT INTO main.sessions VALUES (?, ?, ?)", [(session_id, record["table"], hand_no)])
        key = (session_id, hand_no)
        write(
            "INSERT INTO main.hands VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(*key, record["format"], record["engine"], record["evaluator"], record["button"],
              *(record["rules"][k] for k in _RULES), str(record["seed"]), record["rake"], text)],
        )
        for pile in ("deck", "board"):
            write("INSERT INTO main.hand_cards VALUES (?, ?, ?, ?, ?)",
                  [(*key, pile, i, card) for i, card in enumerate(record[pile])])
        for kind in ("forced", "actions"):
            for i, step in enumerate(record[kind]):
                write("INSERT INTO main.hand_steps VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      [(*key, kind, i, *(step[k] for k in _STEP_FIELDS))])
                if kind == "actions" and i == 0:
                    self._hook("partial")
        write("INSERT INTO main.hand_seats VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
              [(*key, row["seat"], stack, *(row[k] for k in _SEAT))
               for row, stack in zip(record["seats"], record["stacks"])])

    # ------------------------------------------------------------ write: a run

    def submit_many(self, session_id: str, records) -> Result:
        """Store the session's next hands, in order, in one transaction: all of them, or none.

        For the one writer that has a whole run in hand (CASH-01 step 4, Issue #1 comment 8128229048).
        `submit` reads the session's hand numbers again for every hand, which over a run of N hands is
        N(N-1)/2 numbers read. Here the session row and the numbers are read once before the first
        hand, and the session's rows once after the last. In between each hand is checked exactly as
        `submit` checks a new one - it must replay, belong to the session's table, carry the next
        number and fit the columns - and is written by the same statements, row by row.

        Then every hand written must be read back as the text that was handed in, under a session
        row that names the last of them; only then is the transaction committed. A hand that fails a
        check, or a read or write that was not made, leaves nothing of the batch behind. A place
        is `hands[i]`, counted from 0 in what was handed in, followed by the place inside the hand.

        This entry stores new hands only. A hand whose number is already stored is a gap here
        (`hand_number_gap`): what a session already holds is `submit`'s to answer, hand by hand.
        """
        if type(session_id) is not str or not session_id:
            return Result(REJECTED, "bad_session")
        if session_id in self._blocked:
            return Result(REJECTED, "session_blocked", self._blocked[session_id].path)
        if type(records) not in (list, tuple) or not records:
            return Result(REJECTED, "bad_batch")
        hands = []
        for i, record in enumerate(records):
            if type(record) is str:
                try:
                    record = loads(record)
                except ValueError:
                    return Result(REJECTED, "bad_text", f"hands[{i}]")
            if type(record) is not dict:
                return Result(REJECTED, "bad_type", f"hands[{i}]")
            try:
                text = dumps(record)
            except (TypeError, ValueError):
                text = None
            hand_no = record.get("hand_no")
            if type(hand_no) is int and abs(hand_no) > _INT64:
                return Result(REJECTED, "out_of_range", f"hands[{i}].hand_no")
            hands.append((record, text, hand_no))

        db = self._db
        if db.in_transaction:  # as in `submit`: the caller's transaction is not taken over
            return Result(REJECTED, "source_unverifiable", "transaction")
        db.execute(f"BEGIN IMMEDIATE /* {next(_CALL)} */")
        if not db.in_transaction:
            return Result(REJECTED, "source_unverifiable", "source")
        try:
            result = self._submit_many(session_id, hands)
            if result.status == ACCEPTED:
                self._hook("before_commit")
                db.execute(f"COMMIT /* {next(_CALL)} */")
                if db.in_transaction:  # not committed: no hand is stored, whatever was written
                    raise SourceUnanswered
            elif not self._undone():  # a refused batch may have written its first hands: they go
                return Result(REJECTED, "source_unverifiable", "transaction")
        except SourceUnanswered:
            return Result(REJECTED, "source_unverifiable", "source" if self._undone() else "transaction")
        except BaseException:
            self._undone()
            raise
        if result.status == ACCEPTED:
            self._hook("after_commit")
        elif result.code == "session_blocked" and session_id not in self._blocked:
            self.audit(session_id)  # as in `submit`: the quick check saw damage, the full one must confirm it
            if session_id not in self._blocked:
                return Result(REJECTED, "source_unverifiable", "source")
            result = Result(REJECTED, "session_blocked", self._blocked[session_id].path)
        return result

    def _submit_many(self, session_id, hands) -> Result:
        # 0. once: the committed last number must agree with the hand rows that exist
        sessions = self._table("sessions", session_id)
        bound = sessions[0] if sessions else None
        last = bound[1] if bound else 0
        numbers = self._hand_numbers(session_id)
        in_range = sum(1 for n in numbers if type(n) is int and type(last) is int and 1 <= n <= last)
        if type(last) is not int or len(numbers) != last or in_range != last:
            return Result(REJECTED, "session_blocked")
        table_id = bound[0] if bound else None
        # 1. hand by hand: the checks of a new hand, then its rows
        for i, (record, text, hand_no) in enumerate(hands):
            def refused(code, path, i=i):
                return Result(REJECTED, code, f"hands[{i}]" + ("." + path if path else ""))

            verdict = verify(record)
            if not verdict.ok:
                return refused(verdict.code, verdict.path)
            if not record["table"]:
                return refused("bad_table", "table")
            if table_id is not None and table_id != record["table"]:
                return refused("table_mismatch", "table")
            if hand_no != last + 1 + i:
                return refused("hand_number_gap", "hand_no")
            if place := _out_of_range(record):
                return refused("out_of_range", place)
            self._store(session_id, record, text, hand_no, table_id is not None)
            table_id = record["table"]
        # 2. once: the file must now hold every one of them, as the text handed in, under the new last number
        rows = self._session(session_id)
        if rows["sessions"] != [(table_id, last + len(hands))]:
            raise SourceUnanswered
        for record, text, hand_no in hands:
            try:
                stored = self._check(rows, hand_no, table_id)
            except _Bad:
                raise SourceUnanswered from None
            if _text(stored) != text or len(rows["hands"].get(hand_no, [])) != 1:
                raise SourceUnanswered
        return Result(ACCEPTED, ACCEPTED)

    # ------------------------------------------------------------------- read

    def _answered(self, sql, args, names):
        """A read of the file's own tables that is known to have been made, column by column.

        Every read names `main`, so a temporary table of the same name on the connection does not
        stand in for the file's. A statement the connection left unrun has no column description.
        A column it was told to blank out is no longer a column: selected as `h.name`, it comes
        back under that spelling instead of the bare name. Either way nothing was read, and that
        is said, not passed off as an empty or a null value. The text is new each time, because the
        driver keeps compiled statements by text and one compiled under such an order can outlast it.
        """
        cursor = self._db.execute(f"{sql} /* {next(_CALL)} */", args)
        if cursor.description is None or tuple(d[0] for d in cursor.description) != tuple(names):
            raise SourceUnanswered
        return cursor

    def _table(self, table, session_id):
        """The session's rows of one table, without the session column.

        The whole table is read and the session picked out here: a condition inside the statement
        would be one more place where a blanked column could silently change which rows come back.
        """
        names = _COLUMNS[table]
        cursor = self._answered(
            f"SELECT {', '.join('h.' + name for name in names)} FROM main.{table} AS h", (), names)
        return [row[1:] for row in cursor if type(row[0]) is str and row[0] == session_id]

    def _hand_numbers(self, session_id) -> list:
        """The hand numbers stored for the session, whatever they look like."""
        cursor = self._answered("SELECT h.session_id, h.hand_no FROM main.hands AS h", (), ("session_id", "hand_no"))
        return [n for owner, n in cursor if type(owner) is str and owner == session_id]

    def _session(self, session_id) -> dict:
        """Everything stored for the session: the session row, then each table's rows by hand number.

        Rows whose hand number is not a number are kept under `None`; they belong to no hand.
        """
        found = {"sessions": self._table("sessions", session_id)}
        for table in _TABLES[1:]:
            by_hand = {}
            for row in self._table(table, session_id):
                by_hand.setdefault(row[0] if _is_number(row[0]) else None, []).append(row[1:])
            found[table] = by_hand
        return found

    def _written(self, session_id, hand_no):
        """What the file holds for one hand just written: (session row, record text), or None.

        These reads are narrowed inside the statement. A blanked column in such a condition can only
        make rows go missing, and anything missing here means the hand is not accepted.
        """
        rows = {}
        for table in _TABLES:
            names = _COLUMNS[table]
            narrowed = "h.session_id = ?" + ("" if table == "sessions" else " AND h.hand_no = ?")
            cursor = self._answered(
                f"SELECT {', '.join('h.' + name for name in names)} FROM main.{table} AS h WHERE {narrowed}",
                (session_id,) if table == "sessions" else (session_id, hand_no), names)
            found = [row[1:] for row in cursor]
            rows[table] = found if table == "sessions" else {hand_no: [row[1:] for row in found]}
        if len(rows["sessions"]) != 1 or len(rows["hands"][hand_no]) != 1:
            return None
        table_id = rows["sessions"][0][0]
        try:
            record = self._check(rows, hand_no, table_id)
        except _Bad:
            return None
        return rows["sessions"][0], _text(record)

    @staticmethod
    def _ordered(rows, name):
        """Rows whose first column is an index that must run 0, 1, 2, ... without gaps."""
        out = []
        for i, row in enumerate(sorted(rows, key=lambda row: _storage_order(row[0]))):
            if type(row[0]) is not int or row[0] != i:
                raise _Bad("row_index_gap", f"{name}[{i}]")
            out.append(row[1:])
        return out

    def _from_rows(self, rows, hand_no, table_id):
        """Rebuild a record from its rows alone, and return it with the stored text."""
        def of_hand(table):
            return rows[table].get(hand_no, [])

        heads = of_hand("hands")
        if not heads:
            raise _Bad("missing_hand")
        head = heads[0]
        cards, moves = of_hand("hand_cards"), of_hand("hand_steps")
        piles = {}
        for pile in ("deck", "board"):
            piles[pile] = [c for (c,) in self._ordered(
                [row[1:] for row in cards if type(row[0]) is str and row[0] == pile], pile)]
        steps = {}
        for kind in ("forced", "actions"):
            steps[kind] = [dict(zip(_STEP_FIELDS, row)) for row in self._ordered(
                [row[1:] for row in moves if type(row[0]) is str and row[0] == kind], kind)]
        seats = self._ordered([(row[0], *row) for row in of_hand("hand_seats")], "seats")
        record = {
            "format": head[0], "engine": head[1], "evaluator": head[2],
            "table": table_id, "hand_no": hand_no,
            "stacks": [s[1] for s in seats], "button": head[3],
            "rules": dict(zip(_RULES, head[4:9])),
            "seed": _seed(head[9]), "deck": piles["deck"],
            "forced": steps["forced"], "actions": steps["actions"], "board": piles["board"],
            "seats": [dict(zip(("seat", *_SEAT), (s[0], *s[2:]))) for s in seats],
            "rake": head[10],
        }
        return record, head[11]

    def _check(self, rows, hand_no, table_id) -> dict:
        record, text = self._from_rows(rows, hand_no, table_id)
        if type(text) is not str:
            raise _Bad("text_unreadable", "record")
        try:
            stored = loads(text)
        except ValueError:
            raise _Bad("text_unreadable", "record") from None
        if _text(stored) != text:
            raise _Bad("text_not_canonical", "record")
        if _text(record) != text:  # on the canonical text: 0, false and 0.0 are different
            raise _Bad("rows_differ_from_text", _first_difference(record, stored))
        verdict = verify(record)
        if not verdict.ok:
            raise _Bad(verdict.code, verdict.path)
        return record

    def _walk(self, session_id):
        """Yield (hand_no, record or None, code, path) in order; stops at the first bad hand."""
        rows = self._session(session_id)
        if not rows["sessions"]:
            if any(rows[table] for table in _TABLES[1:]):
                yield 1, None, "session_missing", ""
            return
        table_id, last = rows["sessions"][0]
        if type(table_id) is not str or not table_id or type(last) is not int or not 1 <= last <= _INT64:
            yield 1, None, "session_row_invalid", ""
            return
        for hand_no in range(1, last + 1):
            try:
                yield hand_no, self._check(rows, hand_no, table_id), "ok", ""
            except _Bad as bad:
                yield hand_no, None, bad.code, bad.path
                return
        # nothing may exist beyond the committed hands, whatever its number looks like
        for table in _TABLES[1:]:
            if any(type(n) is not int or not 1 <= n <= last for n in rows[table]):
                yield last + 1, None, "uncommitted_rows", ""
                return

    def _read(self, session_id):
        """The walk inside one read transaction that really began and really ended.

        A connection already inside a transaction is the caller's: it is not read and not ended.
        """
        db = self._db
        if db.in_transaction:
            raise SourceUnanswered
        db.execute(f"BEGIN /* {next(_CALL)} */")
        if not db.in_transaction:
            raise SourceUnanswered
        try:
            found = list(self._walk(session_id))
        finally:
            db.execute(f"ROLLBACK /* {next(_CALL)} */")
        if db.in_transaction:  # it stays open, with nothing written in it, until the caller rolls back
            raise SourceUnanswered
        return found

    def _audited(self, session_id):
        """The verdict and the walk it was reached on: one read for both."""
        good = 0
        walked = self._read(session_id)
        for hand_no, _, code, path in walked:
            if code != "ok":
                place = f"hand[{hand_no}]" + ("." + path if path else "")
                found = Audit(False, good, code, place)
                self._blocked[session_id] = found  # a failed check stops all further writes
                return found, walked
            good += 1
        return self._blocked.get(session_id) or Audit(True, good), walked

    def audit(self, session_id: str) -> Audit:
        """Replay the session from the stored rows, in order. Read only."""
        try:
            return self._audited(session_id)[0]
        except SourceUnanswered:
            # not a finding about the session: it is not blocked for this, and a block it has stays
            return Audit(False, 0, "source_unverifiable", "source")

    def count(self, session_id: str) -> int:
        return len(self._table("hands", session_id))

    def table_of(self, session_id: str):
        rows = self._table("sessions", session_id)
        return rows[0][0] if rows else None

    def records(self, session_id: str) -> list[dict]:
        """Offline audit read: the checked records, in order. Contains hidden cards and seeds.

        The records are those of the very read that was checked, never of a second one.
        """
        found, walked = self._audited(session_id)
        if not found.ok:
            raise ValueError(f"session does not check out at {found.path.split('.')[0]}")
        return [record for _, record, _, _ in walked]
