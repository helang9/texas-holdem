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
                    f"SELECT DISTINCT session_id FROM {table} WHERE typeof(session_id) = 'text'"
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
        db.execute("BEGIN IMMEDIATE")
        try:
            result = self._submit(session_id, record, text, hand_no)
            if result.status == ACCEPTED:
                self._hook("before_commit")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        if result.status == ACCEPTED:
            self._hook("after_commit")
        elif result.code == "session_blocked" and session_id not in self._blocked:
            self.audit(session_id)  # the quick check saw damage: find and keep the place
            result = Result(REJECTED, "session_blocked", self._blocked[session_id].path)
        return result

    def _submit(self, session_id, record, text, hand_no) -> Result:
        db = self._db
        # 0. the committed last number must agree with the hand rows that exist
        bound = db.execute(
            "SELECT table_id, last_hand_no FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        last = bound[1] if bound else 0
        total, in_range = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(typeof(hand_no) = 'integer' AND hand_no BETWEEN 1 AND ?), 0)"
            " FROM hands WHERE session_id = ?", (last if type(last) is int else 0, session_id),
        ).fetchone()
        if type(last) is not int or total != last or in_range != last:
            return Result(REJECTED, "session_blocked")
        # 1. a stored key is answered from what is stored
        if type(hand_no) is int:
            stored = db.execute(
                "SELECT record FROM hands WHERE session_id = ? AND hand_no = ?", (session_id, hand_no)
            ).fetchone()
            if stored:
                # the stored hand must itself check out before it can settle
                # anything; if it does not, the session is blocked instead
                try:
                    self._check(session_id, hand_no, bound[0] if bound else None)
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
        if bound:
            db.execute("UPDATE sessions SET last_hand_no = ? WHERE session_id = ?", (hand_no, session_id))
        else:
            db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (session_id, record["table"], hand_no))
        key = (session_id, hand_no)
        db.execute(
            "INSERT INTO hands VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (*key, record["format"], record["engine"], record["evaluator"], record["button"],
             *(record["rules"][k] for k in _RULES), str(record["seed"]), record["rake"], text),
        )
        for pile in ("deck", "board"):
            db.executemany(
                "INSERT INTO hand_cards VALUES (?, ?, ?, ?, ?)",
                [(*key, pile, i, card) for i, card in enumerate(record[pile])],
            )
        for kind in ("forced", "actions"):
            for i, step in enumerate(record[kind]):
                db.execute(
                    "INSERT INTO hand_steps VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (*key, kind, i, *(step[k] for k in _STEP_FIELDS)),
                )
                if kind == "actions" and i == 0:
                    self._hook("partial")
        db.executemany(
            "INSERT INTO hand_seats VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(*key, row["seat"], stack, *(row[k] for k in _SEAT))
             for row, stack in zip(record["seats"], record["stacks"])],
        )
        return Result(ACCEPTED, ACCEPTED)

    # ------------------------------------------------------------------- read

    def _query(self, sql, args=()):
        """A read of the file's own tables that is known to have been run.

        Every read names `main`: a temporary table of the same name on the connection does not
        stand in for the file's. A statement the connection left unrun has no column description,
        and an empty result that was really read still has one. The text is new each time, because
        the driver keeps compiled statements by text and one compiled while it was to be left unrun
        can stay so afterwards.
        """
        cursor = self._db.execute(f"{sql} /* {next(_CALL)} */", args)
        if cursor.description is None:
            raise SourceUnanswered
        return cursor

    def _ordered(self, sql, args, name):
        """Rows whose first column is an index that must run 0, 1, 2, ... without gaps."""
        out = []
        for i, row in enumerate(self._query(sql, args)):
            if type(row[0]) is not int or row[0] != i:
                raise _Bad("row_index_gap", f"{name}[{i}]")
            out.append(row[1:])
        return out

    def _from_rows(self, session_id, hand_no, table_id):
        """Rebuild a record from its rows alone, and return it with the stored text."""
        key = (session_id, hand_no)
        head = self._query(
            "SELECT format, engine, evaluator, button, sb, bb, ante, rake_bps, cap, seed, rake, record"
            " FROM main.hands WHERE session_id = ? AND hand_no = ?", key,
        ).fetchone()
        if head is None:
            raise _Bad("missing_hand")
        piles = {}
        for pile in ("deck", "board"):
            piles[pile] = [c for (c,) in self._ordered(
                "SELECT idx, card FROM main.hand_cards WHERE session_id = ? AND hand_no = ? AND pile = ?"
                " ORDER BY idx", (*key, pile), pile)]
        steps = {}
        for kind in ("forced", "actions"):
            steps[kind] = [dict(zip(_STEP_FIELDS, row)) for row in self._ordered(
                "SELECT idx, street, seat, action, target, amount, street_total, pot FROM main.hand_steps"
                " WHERE session_id = ? AND hand_no = ? AND kind = ? ORDER BY idx", (*key, kind), kind)]
        seats = self._ordered(
            "SELECT seat, seat, stack_before, contributed, refunded, won, stack_after FROM main.hand_seats"
            " WHERE session_id = ? AND hand_no = ? ORDER BY seat", key, "seats")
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

    def _check(self, session_id, hand_no, table_id) -> dict:
        record, text = self._from_rows(session_id, hand_no, table_id)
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
        bound = self._query(
            "SELECT table_id, last_hand_no FROM main.sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if bound is None:
            rows = sum(
                self._counted(f"SELECT COUNT(*) FROM main.{t} WHERE session_id = ?", (session_id,))
                for t in _TABLES[1:])
            if rows:
                yield 1, None, "session_missing", ""
            return
        table_id, last = bound
        if type(table_id) is not str or not table_id or type(last) is not int or not 1 <= last <= _INT64:
            yield 1, None, "session_row_invalid", ""
            return
        for hand_no in range(1, last + 1):
            try:
                yield hand_no, self._check(session_id, hand_no, table_id), "ok", ""
            except _Bad as bad:
                yield hand_no, None, bad.code, bad.path
                return
        # nothing may exist beyond the committed hands, whatever its number looks like
        for table in _TABLES[1:]:
            stray = self._counted(
                f"SELECT COUNT(*) FROM main.{table} WHERE session_id = ?"
                " AND NOT (typeof(hand_no) = 'integer' AND hand_no BETWEEN 1 AND ?)", (session_id, last))
            if stray:
                yield last + 1, None, "uncommitted_rows", ""
                return

    def _counted(self, sql, args) -> int:
        row = self._query(sql, args).fetchone()
        if row is None or type(row[0]) is not int:  # a count is always one whole number
            raise SourceUnanswered
        return row[0]

    def _read(self, session_id):
        """The walk inside one read transaction that really began and really ended."""
        db = self._db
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

    def audit(self, session_id: str) -> Audit:
        """Replay the session from the stored rows, in order. Read only."""
        good = 0
        try:
            walked = self._read(session_id)
        except SourceUnanswered:
            # not a finding about the session: it is not blocked for this, and a block it has stays
            return Audit(False, 0, "source_unverifiable", "source")
        for hand_no, _, code, path in walked:
            if code != "ok":
                place = f"hand[{hand_no}]" + ("." + path if path else "")
                found = Audit(False, good, code, place)
                self._blocked[session_id] = found  # a failed check stops all further writes
                return found
            good += 1
        return self._blocked.get(session_id) or Audit(True, good)

    def count(self, session_id: str) -> int:
        return self._counted("SELECT COUNT(*) FROM main.hands WHERE session_id = ?", (session_id,))

    def table_of(self, session_id: str):
        row = self._query("SELECT table_id FROM main.sessions WHERE session_id = ?", (session_id,)).fetchone()
        return row[0] if row else None

    def records(self, session_id: str) -> list[dict]:
        """Offline audit read: the checked records, in order. Contains hidden cards and seeds."""
        found = self.audit(session_id)
        if (found.code, found.path) == ("source_unverifiable", "source"):
            raise SourceUnanswered
        if not found.ok:
            raise ValueError(f"session does not check out at {found.path.split('.')[0]}")
        return [record for _, record, _, _ in self._read(session_id)]
