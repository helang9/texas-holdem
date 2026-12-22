"""Audit records of hands in SQLite: write, resend, and check on reopening.

One session is bound to one table. Hands are keyed by (session, hand number)
and numbered from 1 without gaps. A new hand must first pass the replay check
of `hand_record.verify`; it is then stored in one transaction, both as rows
(opening inputs, deck, forced bets and actions in order, per-seat results) and
as the canonical record text. A key that is already stored is compared with
what is stored: the same content is ignored, different content is a conflict
and never overwrites.

On opening, every session is read back in order. Each hand is rebuilt from its
rows, compared with the stored text and replayed. The first hand that is
missing or does not check out blocks further writes to that session; nothing
is repaired, re-dealt or filled in.

The store holds seeds and hidden cards and is for the offline referee only.
Results and errors carry a code and a place, never a value.

Single table per session, single writer.
"""

import sqlite3
from dataclasses import dataclass

from .hand_record import _STEP_FIELDS, _TOP_FIELDS, dumps, loads, verify

APPLICATION_ID = 0x44303242
SCHEMA_VERSION = 1

ACCEPTED = "accepted"
DUPLICATE = "duplicate_ignored"
REJECTED = "rejected"
CONFLICT = "conflict"

_RULES = ("sb", "bb", "ante", "rake_bps", "cap")
_SEAT = ("contributed", "refunded", "won", "stack_after")

SCHEMA = """
CREATE TABLE sessions (
    session_id TEXT PRIMARY KEY,
    table_id   TEXT NOT NULL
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


def _first_difference(a: dict, b: dict) -> str:
    """Place of the first field that differs, in the order a record is written."""
    for name in _TOP_FIELDS:
        x, y = a.get(name), b.get(name)
        if x == y:
            continue
        if type(x) is list and type(y) is list:
            for i in range(max(len(x), len(y))):
                if i >= len(x) or i >= len(y) or x[i] != y[i]:
                    return f"{name}[{i}]"
        return name
    return ""


class HandStore:
    def __init__(self, path: str):
        self._db = sqlite3.connect(path, isolation_level=None)
        self.hooks = {}  # test seams: "partial", "before_commit", "after_commit"
        try:
            self._prepare()
            self._blocked = {}
            for (session_id,) in self._db.execute("SELECT session_id FROM sessions").fetchall():
                found = self.audit(session_id)
                if not found.ok:
                    self._blocked[session_id] = found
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
        if type(record) is str:
            try:
                record = loads(record)
            except ValueError:
                return Result(REJECTED, "bad_text")
        if type(record) is not dict:
            return Result(REJECTED, "bad_type")
        if session_id in self._blocked:
            return Result(REJECTED, "session_blocked", self._blocked[session_id].path)
        try:
            text = dumps(record)
        except (TypeError, ValueError):
            text = None
        hand_no = record.get("hand_no")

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
        return result

    def _submit(self, session_id, record, text, hand_no) -> Result:
        db = self._db
        # 1. a stored key is answered from what is stored
        if type(hand_no) is int:
            stored = db.execute(
                "SELECT record FROM hands WHERE session_id = ? AND hand_no = ?", (session_id, hand_no)
            ).fetchone()
            if stored:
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
        bound = db.execute("SELECT table_id FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if bound and bound[0] != record["table"]:
            return Result(REJECTED, "table_mismatch", "table")
        last = db.execute(
            "SELECT COALESCE(MAX(hand_no), 0), COUNT(*) FROM hands WHERE session_id = ?", (session_id,)
        ).fetchone()
        if hand_no != last[0] + 1:
            return Result(REJECTED, "hand_number_gap", "hand_no")
        # 3. one transaction for the whole hand
        if not bound:
            db.execute("INSERT INTO sessions VALUES (?, ?)", (session_id, record["table"]))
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

    def _from_rows(self, session_id, hand_no, table_id):
        """Rebuild a record from its rows alone. None if the hand row is absent."""
        db = self._db
        key = (session_id, hand_no)
        head = db.execute(
            "SELECT format, engine, evaluator, button, sb, bb, ante, rake_bps, cap, seed, rake, record"
            " FROM hands WHERE session_id = ? AND hand_no = ?", key,
        ).fetchone()
        if head is None:
            return None, None
        piles = {}
        for pile in ("deck", "board"):
            piles[pile] = [c for (c,) in db.execute(
                "SELECT card FROM hand_cards WHERE session_id = ? AND hand_no = ? AND pile = ?"
                " ORDER BY idx", (*key, pile))]
        steps = {}
        for kind in ("forced", "actions"):
            steps[kind] = [dict(zip(_STEP_FIELDS, row)) for row in db.execute(
                "SELECT street, seat, action, target, amount, street_total, pot FROM hand_steps"
                " WHERE session_id = ? AND hand_no = ? AND kind = ? ORDER BY idx", (*key, kind))]
        seats = db.execute(
            "SELECT seat, stack_before, contributed, refunded, won, stack_after FROM hand_seats"
            " WHERE session_id = ? AND hand_no = ? ORDER BY seat", key).fetchall()
        try:
            seed = int(head[9])
        except ValueError:
            seed = None
        record = {
            "format": head[0], "engine": head[1], "evaluator": head[2],
            "table": table_id, "hand_no": hand_no,
            "stacks": [s[1] for s in seats], "button": head[3],
            "rules": dict(zip(_RULES, head[4:9])),
            "seed": seed, "deck": piles["deck"],
            "forced": steps["forced"], "actions": steps["actions"], "board": piles["board"],
            "seats": [dict(zip(("seat", *_SEAT), (s[0], *s[2:]))) for s in seats],
            "rake": head[10],
        }
        return record, head[11]

    def _walk(self, session_id):
        """Yield (hand_no, record or None, code, path) in order, inside one read transaction."""
        db = self._db
        bound = db.execute("SELECT table_id FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if bound is None:
            return
        numbers = [n for (n,) in db.execute(
            "SELECT hand_no FROM hands WHERE session_id = ? ORDER BY hand_no", (session_id,))]
        orphans = set()
        for table in ("hand_cards", "hand_steps", "hand_seats"):
            orphans.update(n for (n,) in db.execute(
                f"SELECT DISTINCT hand_no FROM {table} WHERE session_id = ?", (session_id,)))
        last = max([0, *numbers, *orphans])
        for hand_no in range(1, last + 1):
            record, text = self._from_rows(session_id, hand_no, bound[0])
            if record is None:
                yield hand_no, None, "missing_hand", ""
                continue
            try:
                stored = loads(text)
            except ValueError:
                yield hand_no, None, "text_unreadable", ""
                continue
            if dumps(stored) != text:
                yield hand_no, None, "text_not_canonical", ""
            elif record != stored:
                yield hand_no, None, "rows_differ_from_text", _first_difference(record, stored)
            else:
                verdict = verify(record)
                yield hand_no, record, verdict.code, verdict.path

    def _read(self, session_id):
        db = self._db
        db.execute("BEGIN")
        try:
            return list(self._walk(session_id))
        finally:
            db.execute("ROLLBACK")

    def audit(self, session_id: str) -> Audit:
        """Replay the session from the stored rows, in order. Read only."""
        good = 0
        for hand_no, _, code, path in self._read(session_id):
            if code != "ok":
                place = f"hand[{hand_no}]" + ("." + path if path else "")
                return Audit(False, good, code, place)
            good += 1
        return Audit(True, good)

    def count(self, session_id: str) -> int:
        return self._db.execute(
            "SELECT COUNT(*) FROM hands WHERE session_id = ?", (session_id,)).fetchone()[0]

    def table_of(self, session_id: str):
        row = self._db.execute(
            "SELECT table_id FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        return row[0] if row else None

    def records(self, session_id: str) -> list[dict]:
        """Offline audit read: the checked records, in order. Contains hidden cards and seeds."""
        out = []
        for hand_no, record, code, _ in self._read(session_id):
            if code != "ok":
                raise ValueError(f"session does not check out at hand[{hand_no}]")
            out.append(record)
        return out
