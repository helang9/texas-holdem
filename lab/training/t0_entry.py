"""CASH-02A: the one way a measured run (T0) is started - off by default, on one book, within its own share.

Issue #1, comment 8132134110. NOT RELEASED: `run_t0` refuses unless its plan
says `enabled=True`, and no plan in this repository does. Nothing has been
run through it but made-up groups on made-up clocks.

A `Plan` is fixed before the run: what it is for (`kind`), the task, the full
commit it was reviewed at, the run, the one book it is booked in, and the
names of what it depends on and is given. `run_t0` then

  refuses, before anything is opened, when the plan is off or malformed
    (the first small trial is a cash run and no other kind), the book is not
    the plan's book, the supervisor was made for another task, version or
    run, a run of this run id was registered before - under any name, kind or
    flag - an earlier run is not cleared, or the kind's share is used up;
  registers the run in the book before it starts, in the one write
    transaction in which the book was last looked at and the remainder
    worked out, so that no other connection can change what it rests on: task, version, run id,
    kind, first, what it depends on and is given, its trial - state
    "pending". A registration a second connection cannot find starts nothing;
  measures everything from there to the end as one trial of `run_trial` (or
    `run_first_trial`): this process's own time plus the larger of the
    children's count and what the supervisor's groups used - a parent's
    200 ms and a group's 500 ms that the children's count shows too are
    700 ms, also when the run fails;
  books the run under its kind. The 24 core-hours are three shares that do
    not lend to each other: speed tests 2, cash 12, MTT 10;
  clears the run only when the end, the use and what is left are all known:
    the outcome is none that leaves something not known, the book's row of
    the trial says what the outcome says, no closing is unconfirmed, the
    shares can be read, and the end - state "ended", with how it ended - has
    been found in the file by a second connection that also finds the trials
    as they are here. Only after that is the state set to "cleared". Before
    anything, the runs, the trials and the mark of the first small trial must
    tell one story: a trial without its run, a run whose end, kind or hands
    are not its trial's, a first run without the mark or a mark without its
    first run, or a halt left by the first version of this entry stops every
    kind. Short of that the run
    stays pending, and a pending run stops every kind, across reopening:
    also when the entry was left by an exception, when the last answer of a
    sound closing was lost, or when the last reading failed. Nothing is
    retried and no record is removed; a person clears it.

Every call returns a `Record`: the plan, how it ended, what it used and what
is left of the kind's share - for a refusal too.

The whole run is measured. The trial's meter and clock start from readings
taken when the entry is entered, so the checks before the trial are charged
with it; a first reading that fails or says nothing starts nothing. What this
process spends after the trial's last reading - settling, reading back,
writing the end and having it confirmed - is read just before the clearing
and written with it (table `tail`), and comes off the kind's share like the
trial; a run whose trial was refused is charged all it spent since the door.
Only this process's own time is taken there: a child that is reaped that late
belongs to a group whose use was read from the group.

Room is kept for that: the trial is given the budget less `RESERVE_SECONDS`,
so permits stop that much before the run's limit. The run as a whole -
trial and what follows - is then held to the whole budget, by the processor
and by the wall clock, and to what the kind had left. A run that goes over
is cleared with its use in full and marked `over` in the book and in the
`Record`: it is charged, it keeps its first-trial mark, and nothing may be
built on it.

A process cannot write down what its own last write cost, and a
correction written after a release comes too late for whoever read the
book in between. So a run does not release itself (review 8135500423).
All that is left of its budget is held against it; then the measure is
written, with the run still held, and meter and clock are read again: if
the writing itself cost something, that is written too, and read again,
until the book holds what the meter shows - or, after `_ROUNDS` readings,
never: then the holding stands and the book is stopped. With the last
reading in the book the run is marked settled, the reading itself (the
meter's own two numbers) beside it, and that is all the run does. It
stays held.

The next entry takes it over. Its own measuring starts not at its door
but at the reading the settled run left: whatever was spent since - the
marking, the return, the taking over itself - is inside the next run's
measure, once, against the next run's budget and its kind's share (a
next run of another kind starts at its own door, and what lies before it
is added to the settled run's own cost: no kind pays for another). The
taking over and the next run's registration are one transaction; a next
run that is refused leaves the settled run as it was, for whoever comes
after. A meter that reads less than the reading left is not that meter:
what was spent in between cannot be measured, and the book stops. A run
that was held and never marked settled - interrupted, failed - stops the
book. A last run with nobody after it stays held. `over` is judged by
what was measured, in the run where the time fell.

One book is therefore one meter, cumulative over all its runs. A run the
entry refuses before it is registered is measured by whoever is
registered next.

What the real thing still lacks (none of it is here): a host for
`CgroupSystem` (fork into the group, empty environment, no network, one
core, the channel); proof on the machine of those four; removal of a group's
directory, which the entries of two runs ask for once both are booked
(`copy_evidence.Beside.retire`, on the accounts `Accounts` holds the book to) of
whatever makes the groups and can.
"""

import contextlib
import json
import math
import os
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass, field, replace
from urllib.parse import quote

from .trial_guard import (
    _UNKNOWN,
    COMPLETED,
    CORES,
    CPU_LIMIT_SECONDS,
    FIRST_TRIAL,
    HAND_LIMIT,
    REFUSED,
    STOPPED,
    Allowance,
    Budget,
    Outcome,
    _reading,
    _tick,
    call_lines,
    process_meter,
    run_first_trial,
    run_trial,
)

SHARES = {"speed": 2 * 3600, "cash": 12 * 3600, "mtt": 10 * 3600}  # processor seconds of one core; 24 hours in all
_HALTING = ("usage_unknown", "supervisor_failed", "group_not_stopped", "settle_unconfirmed", "open_unconfirmed",
            "book_unverifiable", "meter_failed")
_NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
_SHA = re.compile(r"[0-9a-f]{40}")
_HANDS = 2**62  # hands are bounded by each trial's own budget, not by the share


@dataclass(frozen=True)
class Plan:
    kind: str  # speed | cash | mtt
    task: str
    version: str  # the full commit the run was reviewed at
    run_id: str
    book_path: str  # the one book
    depends_on: tuple[str, ...] = ()  # full commits of what is added to the checkout for the run
    inputs: tuple[str, ...] = ()  # names of what the run is given: seeds, fixtures
    first: bool = False  # the first small trial: started once
    enabled: bool = False


@dataclass(frozen=True)
class Account:
    """What the book has of one run, each of these the rows of one table with every column (CASH-10C, review of
    ce6713f) - as it is found there (`_standing`), or as this process wrote it (`Accounts`), to be held to each other."""

    run: tuple
    trial: tuple
    tail: tuple  # (milliseconds, over, held)
    left: tuple  # (own, children, limit) while the run waits to be taken over
    begun: tuple  # (own, children) it started at, when it took a run of its kind over
    once: tuple
    calls: tuple = ()  # (number, trial, the text of the line)
    before_ms: int | None = None  # what its kind had used when it was registered, and ...
    top: tuple | None = None  # ... the highest the book's meter had shown when it was settled: told, not found


@dataclass(frozen=True)
class Record:
    plan: Plan
    trial_id: str
    outcome: Outcome
    halted: bool  # the book takes no further run of any kind
    kind_left_ms: int | None  # what is left of the kind's share after this call; None when not known
    outside_ms: int | None = None  # what this process was measured to spend on the run outside its trial, once cleared
    over: bool | None = None  # the run as a whole, as measured, went over its budget or its kind's share: no success
    # With `halted`: True when the stop is known to be in the book. None when only this call could not confirm what
    # it wrote - then the book may be whole all the same, and the next entry decides on what it reads there.
    stopped: bool | None = None
    # The rows this call wrote of the run, as it left them: settled and waiting. None when it did not come to that.
    account: Account | None = field(default=None, compare=False, repr=False)


def _plan_error(plan):
    if type(plan) is not Plan:
        return "bad_plan"
    if plan.enabled is not True:
        return "disabled"
    if type(plan.kind) is not str or plan.kind not in SHARES or type(plan.depends_on) is not tuple or type(plan.inputs) is not tuple:
        return "bad_plan"
    texts = (plan.task, plan.run_id, plan.book_path, *plan.depends_on, *plan.inputs)
    if any(type(x) is not str or not x or not x.isprintable() or len(x) > 300 for x in texts):
        return "bad_plan"
    if type(plan.version) is not str or not _SHA.fullmatch(plan.version) or any(not _SHA.fullmatch(x) for x in plan.depends_on):
        return "bad_plan"
    if not os.path.isabs(plan.book_path) or type(plan.first) is not bool:
        return "bad_plan"
    return "first_not_cash" if plan.first and plan.kind != "cash" else None


_RUN = ("CREATE TABLE IF NOT EXISTS run (run_id TEXT PRIMARY KEY, task TEXT NOT NULL, version TEXT NOT NULL, kind TEXT NOT NULL,"
        " first INTEGER NOT NULL, depends_on TEXT NOT NULL, inputs TEXT NOT NULL, trial_id TEXT NOT NULL, state TEXT NOT NULL,"
        " ended TEXT NOT NULL) STRICT")
_PENDING, _ENDED, _CLEARED = "pending", "ended", "cleared"


def _runs(db):
    """The registered runs, or None when they cannot be read."""
    try:
        rows = db.execute("SELECT * FROM run ORDER BY rowid").fetchall()
        count = db.execute("SELECT count(*), count(DISTINCT run_id) FROM run").fetchall()
    except sqlite3.Error:
        return None
    if count != [(len(rows), len(rows))]:
        return None
    for row in rows:
        if len(row) != 10 or type(row[4]) is not int or any(type(x) is not str for x in (*row[:4], *row[5:])):
            return None
        if row[8] not in (_PENDING, _ENDED, _CLEARED):
            return None
    return rows


_TAIL = ("CREATE TABLE IF NOT EXISTS tail (run_id TEXT PRIMARY KEY, ms INTEGER NOT NULL, over INTEGER NOT NULL, "
         "held INTEGER NOT NULL)")
_OVER = ("CREATE TABLE IF NOT EXISTS handover (run_id TEXT PRIMARY KEY, own REAL NOT NULL, children REAL NOT NULL, "
         "limit_ms INTEGER NOT NULL)")
_ODD = ("CREATE TABLE IF NOT EXISTS anomaly (seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, own REAL NOT NULL, "
        "children REAL NOT NULL)")  # a meter that went back: the highest it had shown. While one is here, nothing starts.
# The highest reading the book's meter is known to have shown, each of its two numbers for itself: kept also when
# the entry that read it was refused and left nothing else (review 8137033977). No reading under the lock may be behind it.
_TOP = "CREATE TABLE IF NOT EXISTS highest (one INTEGER PRIMARY KEY CHECK (one = 1), own REAL NOT NULL, children REAL NOT NULL)"
_STOP = "stop"  # in `_change`: what follows is asked whether this transaction may be committed
_RAISE = ("INSERT INTO highest VALUES (1, ?, ?) ON CONFLICT (one) DO UPDATE SET own = max(own, excluded.own), "
          "children = max(children, excluded.children)")
_HELD, _SETTLED = 1, 2


def _top(db):
    """The highest reading kept in the book - (0, 0) when none is - or None when it cannot be read."""
    try:
        rows = db.execute("SELECT own, children FROM highest").fetchall()
    except sqlite3.Error:
        return None
    if len(rows) > 1 or any(_reading(lambda pair=tuple(row): pair) is None for row in rows):
        return None
    return tuple(rows[0]) if rows else (0.0, 0.0)


def _raised(db, pair):
    """Raise the highest reading kept to `pair`, each count for itself, in the transaction that is open: whether it is known
    to be there (review 8272) - one row changed, and what is then read is the greater of what was there and of what was
    shown. One that changed no row, or had another put in its place, is no raising, though nothing failed."""
    was = _top(db)
    return db.execute(_RAISE, pair).rowcount == 1 and was is not None and _top(db) == tuple(max(one, other) for one, other in zip(was, pair))


def _raised_or_as_it_was(db, pair):
    """`_raised`, where the transaction goes on without it: what was done to the highest by a raising that is none is taken
    back, and that alone (review 8280583570). A row it lost would leave a book that has lost its highest, and nothing to say
    below what; as it was, it stands below what the run that is charged has left, and that is turned away."""
    db.execute("SAVEPOINT raising")
    try:
        good = _raised(db, pair)
    except sqlite3.Error:
        good = False
    if db.in_transaction:  # (what ended it ended that too: the caller asks)
        if not good:
            db.execute("ROLLBACK TO raising")
        db.execute("RELEASE raising")
    return good


def _noted(db, run_id, pair):
    """One note a run of a meter that went back, with the highest of each count, in the transaction that is open: whether
    it is there, and says so."""
    kept = lambda: db.execute("SELECT own, children FROM anomaly WHERE run_id = ?", (run_id,)).fetchall()
    was = kept()
    wrote = db.execute("UPDATE anomaly SET own = max(own, ?), children = max(children, ?) WHERE run_id = ?", (*pair, run_id)).rowcount \
        or db.execute("INSERT INTO anomaly (run_id, own, children) VALUES (?, ?, ?)", (run_id, *pair)).rowcount
    return wrote == 1 and kept() == [tuple(max(counts) for counts in zip(pair, *was))]


_HALT = "CREATE TABLE IF NOT EXISTS halt (trial_id TEXT NOT NULL, reason TEXT NOT NULL) STRICT"


_UNDER_WAY = '["charge_open"'  # how the text of an `_Open` begins


def _stands_still(db, run_id):
    """Whether the book is stopped by what stands in it now, whoever comes (review 8281168983): a note, a halt, or `run_id`
    held and not settled. That a charge is under way (`_Open`) is not meant: it does not say what that came to."""
    try:
        there = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        return any(name in there and db.execute(f"SELECT count(*) FROM {name} WHERE substr({said}, 1, ?) <> ?", (len(_UNDER_WAY), _UNDER_WAY)).fetchall() != [(0,)]
                   for name, said in (("anomaly", "run_id"), ("halt", "reason"))) or (
            "tail" in there and db.execute("SELECT held FROM tail WHERE run_id = ?", (run_id,)).fetchall() == [(_HELD,)])
    except sqlite3.Error:
        return False


def _halted(db, run_id, said):
    """A halt of `run_id` that says `said`, in the transaction that is open: whether it is there, once. A book of these entries
    has no such table before one is needed, and nothing in it waits for that."""
    db.execute(_HALT)
    if db.execute("SELECT count(*) FROM halt WHERE trial_id = ? AND reason = ?", (run_id, said)).fetchall() == [(0,)]:
        db.execute("INSERT INTO halt VALUES (?, ?)", (run_id, said))
    return db.execute("SELECT count(*) FROM halt WHERE trial_id = ? AND reason = ?", (run_id, said)).fetchall() == [(1,)]


def _held_again(db, run_id):
    """`run_id` held and not settled, its cost with it, in the transaction that is open: whether it is."""
    db.execute("UPDATE tail SET held = ? WHERE run_id = ? AND held = ?", (_HELD, run_id, _SETTLED))
    return db.execute("SELECT held FROM tail WHERE run_id = ?", (run_id,)).fetchall() == [(_HELD,)]


_WAYS = ("note", "halt", "hold")


def _stilled(db, run_id, pair, said, was=None, ways=_WAYS):
    """Stop the book in the transaction that is open, so that what is charged and what stops it are committed together or not at
    all (review 8281168983), for a book that takes no mark: by a note of `pair` under `run_id`; else by a halt that says
    `said`; else by the run held again. And at last the highest as it `was`, where that is below what the run has left. Each is
    taken back where it did not come to that. Whether the book is stopped by one."""
    def below():
        db.execute("DELETE FROM highest")
        db.execute("INSERT INTO highest VALUES (1, ?, ?)", was)
        left = _left(db)
        return bool(left) and _top(db) == was and _above(left, was)

    def marked():
        db.execute("INSERT OR IGNORE INTO unconfirmed VALUES (?)", (said,))
        return db.execute("SELECT count(*) FROM unconfirmed WHERE trial_id = ?", (said,)).fetchall() == [(1,)]

    made = {"mark": marked, "note": lambda: (db.execute(_ODD), _noted(db, run_id, pair))[1], "halt": lambda: _halted(db, run_id, said), "hold": lambda: _held_again(db, run_id)}
    for way in (*(made[name] for name in ways), *[below][:was is not None]):
        if not db.in_transaction:  # (what was refused took the whole of it back)
            return False
        db.execute("SAVEPOINT stilling")
        good = False
        with contextlib.suppress(sqlite3.Error, TypeError, ValueError, OverflowError):
            good = way()
        if not db.in_transaction:
            return False
        if not good:
            db.execute("ROLLBACK TO stilling")
        db.execute("RELEASE stilling")
        if good:
            return True
    return False


def _locked(error):
    """Whether this says only that somebody else has the book just now, and nothing of what it takes."""
    return isinstance(error, sqlite3.Error) and (getattr(error, "sqlite_errorcode", None) or 0) & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _twice(do):
    """`do`, and once more where the book failed it or it was broken off: what is over a moment later is not to cost the book what is
    known. An interruption is passed on after that."""
    broken = None
    for _ in range(2):
        try:
            do()
            break
        except sqlite3.Error:
            pass
        except BaseException as error:  # noqa: BLE001
            broken = error
    if broken is not None:
        raise broken


def _undone(db):
    """What the connection has open is taken back, if it can be."""
    _twice(lambda: db.in_transaction and db.execute("ROLLBACK"))


def _each_alone(db, tries):
    """The first of `tries` that is well, each in a transaction of its own and seen again after its commit: one that takes all
    of its transaction back takes none of the others with it (review 8282097902). Its number, or None. One that was committed and
    cannot be read just then is there. A book that somebody else has is no book that does not take it: that is said by the error."""
    for number, (one, there) in enumerate(tries):
        db.execute("BEGIN IMMEDIATE")
        kept = None
        try:
            if one() and db.in_transaction:
                db.execute("COMMIT")
                try:
                    seen = there()
                except sqlite3.Error:
                    seen = True
                if seen:
                    return number
        except (sqlite3.Error, TypeError, ValueError, OverflowError) as error:
            kept = error if _locked(error) else None
        except BaseException:  # (broken off: what was not committed is not there, and nobody is to take it for that by this connection)
            _undone(db)
            raise
        _undone(db)
        if kept is not None:
            raise kept
    return None


def _stilled_alone(db, run_id, pair, said):
    """`_stilled`, for a charge that was taken back: nothing of it is in the book, and what it came to is said by the note, the halt or a mark."""
    there = {"mark": lambda: db.execute("SELECT count(*) FROM unconfirmed WHERE trial_id = ?", (said,)).fetchall() == [(1,)]}
    return _each_alone(db, [(lambda way=way: _stilled(db, run_id, pair, said, ways=(way,)), there.get(way, lambda: _stands_still(db, run_id)))
                            for way in ("note", "halt", "mark", "hold")]) is not None


def _taken_back(db, run_id, pair=None):
    """What a charge has open is taken back, and `pair`, what it came to, is said in the book."""
    def said():
        _undone(db)
        if pair is not None:
            _stilled_alone(db, run_id, pair, _unbooked(run_id, pair))
    _twice(said)


_SAYS = {"mark": ("settle_unconfirmed",), "halt": ("halted",), "note": ("meter_went_back",), "hold": ("run_left", "book_inconsistent", "halted")}


_UNASKED = object()


class _Open:
    """That a charge to `run_id` is under way, put into the book by a commit of its own before anything is charged, and taken out
    in the one transaction that charges it (review 8282097902) - as the guard does with a closing. So whatever takes that
    transaction back, or breaks it off, leaves a book nobody starts on, and it does not rest on a write after that. By a
    mark among the closings that wait; by a halt, by a note or by the run held, where the book does not take that.
    `_SAYS`: what the project's audit has to say of it. Each has a text of its own, and is taken out by nobody else: one that
    was left by a process that is gone stays for a person, and so does that of another that charges now. None is needed beside a
    mark that waits for a person, as long as that is there when the charge begins (`relied`); what else stops the book may be
    another entry's or another charge's, and gone by then.

    What is written for it is counted, row by row (`strayed`): a book that changes anything else with it is not as it was."""

    def __init__(self, db, run_id):
        self.db, self.run_id, self.said, self.way = db, run_id, json.dumps(["charge_open", run_id, secrets.token_hex(8)]), None
        self.relied, self._rows, self._made, self._was = False, 0, 0, _own(db)

    def _write(self, sql, *given):
        rows = self.db.execute(sql, *given).rowcount
        self._rows += max(rows, 0)
        return rows

    def _table(self, sql):
        (was,), = self.db.execute("PRAGMA schema_version").fetchall()
        self.db.execute(sql)
        (now,), = self.db.execute("PRAGMA schema_version").fetchall()
        return now - was

    def strayed(self):
        """Whether the connection has changed more than what was written here, or the book's tables are others, since this was made.
        Asked before anything else is written."""
        rows, tables = self._was
        return _own(self.db) != (rows + self._rows, tables + self._made)

    def _count(self, table, name):
        return self.db.execute(f"SELECT count(*) FROM {table} WHERE {name} = ?", (self.said,)).fetchall()[0][0]

    def _there(self, way):
        if way == "hold":
            return self.db.execute("SELECT held FROM tail WHERE run_id = ?", (self.run_id,)).fetchall() == [(_HELD,)]
        return self._count(*{"mark": ("unconfirmed", "trial_id"), "halt": ("halt", "reason"), "note": ("anomaly", "run_id")}[way]) == 1

    def _put(self, way):
        made = 0
        if way == "mark":
            made = self._table("CREATE TABLE IF NOT EXISTS unconfirmed (trial_id TEXT PRIMARY KEY) STRICT")
            self._write("INSERT INTO unconfirmed VALUES (?)", (self.said,))
        elif way == "halt":
            made = self._table(_HALT)
            self._write("INSERT INTO halt VALUES (?, ?)", (self.run_id, self.said))
        elif way == "note":
            made = self._table(_ODD)
            self._write("INSERT INTO anomaly (run_id, own, children) VALUES (?, 0, 0)", (self.said,))
        elif self._write("UPDATE tail SET held = ? WHERE run_id = ? AND held = ?", (_HELD, self.run_id, _SETTLED)) != 1:
            return False  # held by somebody else
        there = self._there(way)
        self._made = made if there else 0  # (what is taken back is made by nobody)
        return there

    def _another(self):
        """Whether a mark waits for a person that is not one of these."""
        try:
            return self.db.execute("SELECT count(*) FROM unconfirmed WHERE substr(trial_id, 1, ?) <> ?", (len(_UNDER_WAY), _UNDER_WAY)).fetchall() != [(0,)]
        except sqlite3.Error:
            return False

    def put(self, whatever=False):
        """There by now, or the book takes none of these, or - unless it is to be put there `whatever` - a person is waited for.
        A book that somebody else has is said by the error."""
        self.relied = not whatever and self._another()
        if self.relied:
            return
        ways = tuple(_SAYS)
        number = _each_alone(self.db, [(lambda way=way: self._put(way), lambda way=way: self._there(way)) for way in ways])
        self.way = None if number is None else ways[number]
        if number is None:
            self._made = 0

    def guards(self):
        """Whether the book is stopped by this, or by what was relied on."""
        return self.way is not None or self.relied

    def withdrawn(self, unmoved=lambda: True):
        """Taken out by itself, of a charge that came to nothing before anything was learned - if nothing else was changed with it, and by nobody
        else before it (`unmoved`, asked under the lock): the book is let go of by this."""
        return _each_alone(self.db, [(lambda: self.out() and not self.strayed() and unmoved(), lambda: True)]) is not None

    def begin(self):
        """`BEGIN IMMEDIATE`, with this there, or what was relied on: nobody can take that away from here on."""
        self.db.execute("BEGIN IMMEDIATE")
        if self.relied and not self._another():
            self.db.execute("ROLLBACK")
            self.put(True)
            self.db.execute("BEGIN IMMEDIATE")

    def late(self):
        """Whether it stays in the book until the meter has been read: nothing is written before that, for a book that is moved away
        meanwhile would leave its journal to the one that is put there. A run that is held is not charged as one: that is undone first."""
        return self.way not in (None, "hold")

    def only(self, db):
        """Whether, by the connection `db`, nothing but this stands where it does: what the audit says of it is then said of it alone."""
        if not self.late():
            return True
        table, name = {"mark": ("unconfirmed", "trial_id"), "halt": ("halt", "reason"), "note": ("anomaly", "run_id")}[self.way]
        return db.execute(f"SELECT {name} FROM {table}").fetchall() == [(self.said,)]

    def out(self):
        """Taken out in the transaction that is open: whether it was there and is gone. Taken back with that, it is there again."""
        if self.way is None:
            return True
        if not self.db.in_transaction:
            return False
        if self.way == "hold":
            gone = self._write("UPDATE tail SET held = ? WHERE run_id = ? AND held = ?", (_SETTLED, self.run_id, _HELD))
            return gone == 1 and self.db.execute("SELECT held FROM tail WHERE run_id = ?", (self.run_id,)).fetchall() == [(_SETTLED,)]
        table, name = {"mark": ("unconfirmed", "trial_id"), "halt": ("halt", "reason"), "note": ("anomaly", "run_id")}[self.way]
        return self._write(f"DELETE FROM {table} WHERE {name} = ?", (self.said,)) == 1 and self._count(table, name) == 0


def _storable(pair):
    """Whether a reading can be written into the book as it is: two numbers a REAL column holds exactly."""
    try:
        return all(float(x) == x and x < 2**62 for x in pair)
    except (OverflowError, TypeError, ValueError):
        return False  # of a tail: held and not known; held, its last reading in the book, waiting to be taken over
RESERVE_SECONDS = 1  # of every run's budget, kept back from the trial for what the run costs after it


def _tails(db):
    """{run id: (milliseconds this process spent on the run outside its trial, whether that is still only held)},
    or None when it cannot be read whole."""
    try:
        rows = db.execute("SELECT run_id, ms, over, held FROM tail").fetchall()
    except sqlite3.Error:
        return None
    if any(type(run) is not str or type(ms) is not int or not 0 <= ms < 2**62 or type(over) is not int or over not in (0, 1)
           or type(held) is not int or held not in (0, _HELD, _SETTLED) for run, ms, over, held in rows):
        return None
    return {run: (ms, held) for run, ms, _, held in rows}


_ROUNDS = 4  # readings of the meter after a writing of it, before it is given up


def _left(db):
    """{run id: (the meter's reading a settled run left, the run's budget in milliseconds)}, or None when it cannot
    be read whole."""
    try:
        rows = db.execute("SELECT run_id, own, children, limit_ms FROM handover").fetchall()
    except sqlite3.Error:
        return None
    if any(type(run) is not str or _reading(lambda pair=(own, children): pair) is None or type(limit) is not int or limit < 1
           for run, own, children, limit in rows):
        return None
    return {run: ((own, children), limit) for run, own, children, limit in rows}


def _keep_highest(db):
    """The table of the highest reading, in a book that has none. One from before it was kept has its highest in what its run left, and it
    is put there with the table, in one: a table without it, beside what was left, is a book that has lost it (`book_judgment`, CASH-11A)."""
    there = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    if "highest" in there:
        return
    left = _left(db)
    if left is None:
        raise sqlite3.OperationalError("what was left cannot be read")
    db.execute("BEGIN IMMEDIATE")
    db.execute(_TOP)
    if left and "begun" not in there:
        db.execute(_RAISE, tuple(max(counts) for counts in zip(*(pair for pair, _ in left.values()))))
    db.execute("COMMIT")


def _shown_by(db, left):
    """The highest the book's meter is known to have shown, where settled runs `left` what they did: the highest kept - and in a
    book with none in it, from before it was kept, what they left. None when it cannot be read."""
    top = _top(db)
    if top is None or db.execute("SELECT count(*) FROM highest").fetchall() != [(0,)]:
        return top
    return None if left is None else tuple(max(counts) for counts in zip(top, *(pair for pair, _ in left.values())))


def _above(left, top):
    """Whether a settled run has `left` more, of either count, than the highest there is. One is written with the other: where it
    says so, what that meter has shown is not known from this book, whatever it shows now (review 8272)."""
    return any(was > most for pair, _ in left.values() for was, most in zip(pair, top))


def _stands_below(db, top):
    """`_above`, of the highest as the book has it: one that is there. Also where it is not known, for one of them cannot be read: that
    is not that there is none (review 8289946553), and what may be all that stops the book is not taken from it."""
    left = _left(db)
    return top is None or left is None or db.execute("SELECT count(*) FROM highest").fetchall() != [(0,)] and _above(left, top)


def _released(book):
    """(runs, tails, readings left) as one other connection finds them, in one reading; all None when any cannot be read."""
    try:
        other = sqlite3.connect(book._path, isolation_level=None)
    except sqlite3.Error:
        return None, None, None
    try:
        other.execute("BEGIN")
        found = _runs(other), _tails(other), _left(other)
        return (None, None, None) if None in found else found
    except sqlite3.Error:
        return None, None, None
    finally:
        other.close()


def note_back(book, run_id, high):
    """Write into the book that the meter went back while `run_id` was this process's run, with the highest of each
    count it had shown (review 8159595669) - for a caller that saw the step back in readings of its own, between
    the entry's: a count that shows less once and more again at the next reading leaves `charge_after` nothing to
    see. One note a run. While it is there no entry of any kind starts anything on this book, and what is left of
    any share is not known. False when it could not be written. One that is broken off is written once more first: nobody else may know of it."""
    try:
        return _note_back(book, run_id, high)
    except BaseException:
        _note_back(book, run_id, high)
        raise


def _note_back(book, run_id, high):
    db = book._db
    try:
        own, children = (float(x) for x in high)
        if db.in_transaction or not _storable((own, children)):
            return False
        db.execute(_ODD)
        db.execute("BEGIN IMMEDIATE")
        wrote = _noted(db, run_id, (own, children))
        if db.execute("SELECT count(*) FROM anomaly").fetchall() == [(0,)]:  # (none there: what was changed with the try is not to stay)
            db.execute("ROLLBACK")
            return False
        db.execute("COMMIT")  # (one that says something else stops the book all the same)
        # ... and read again (review 8160068315): a write that was let pass and left nothing is no note
        return wrote and db.execute("SELECT count(*) FROM anomaly WHERE run_id = ?", (run_id,)).fetchall() == [(1,)]
    except (sqlite3.Error, TypeError, ValueError, OverflowError):
        _undone(db)
        return False
    except BaseException:
        _undone(db)
        raise


def _marked(book, change, trial_id, then):
    """One change of the marks and the reading of them again, in one transaction (review 8160330965): what is
    answered is what is in the book. The marks are read before the change is committed; if they are not `then`,
    or anything fails, the change is taken back - a mark that could not be seen gone is still there. A commit that
    fails leaves it for the rollback, and False."""
    db = book._db
    try:
        if db.in_transaction:
            return False
        db.execute("BEGIN IMMEDIATE")
        was = db.total_changes
        if db.execute(change, (trial_id,)).rowcount == 1 and db.total_changes == was + 1 and book.unconfirmed(db) == then:
            db.execute("COMMIT")
            return True
        db.execute("ROLLBACK")
    except Exception:  # noqa: BLE001
        _undone(db)
    except BaseException:
        _undone(db)
        raise
    return False


def _whole(plan):
    """What a plan is, beside its name: as its run is registered (review 8162225121)."""
    return [plan.task, plan.version, plan.kind, int(plan.first), json.dumps(plan.depends_on), json.dumps(plan.inputs)]


def pair_mark(book, run_id, trial_id, plan, next_trial):
    """The mark by which the settled run `run_id` is handed to one run and no other (review 8161661525): both runs'
    names and trials, the plan of the run that is to take over - task, version, kind, what it depends on and is
    given (review 8162225121) - and the reading the settled run has left as it stands now. None when that cannot
    be read."""
    try:
        left = _left(book._db)
        if not left or run_id not in left:
            return None
        return json.dumps([trial_id, run_id, plan.run_id, next_trial, _whole(plan), *left[run_id][0]])
    except Exception:  # noqa: BLE001
        return None


def _paired(mark, plan, trial_id, waiting, left):
    """Whether `mark` is `pair_mark`'s for exactly this take-over: the run that waits, as it was left, to this run."""
    try:
        a_trial, a_run, b_run, b_trial, whole, own, children = json.loads(mark)
        return (len(waiting) == 1 and (waiting[0][0], waiting[0][7], waiting[0][3]) == (a_run, a_trial, plan.kind)
                and (b_run, b_trial) == (plan.run_id, trial_id) and whole == _whole(plan) and left[a_run][0] == (own, children))
    except Exception:  # noqa: BLE001
        return False


_BEGUN = "CREATE TABLE IF NOT EXISTS begun (run_id TEXT PRIMARY KEY, own REAL NOT NULL, children REAL NOT NULL) STRICT"


def _begun_unsettled(db, runs, opened):
    """{kind: milliseconds} known to be used by runs that took a settled run of their kind over, were registered,
    and have no trial in the book (review 8161661525): from the reading they start at to the highest the book has
    been shown, each count for itself. Cut off there, that much is known of them and no more. None: not readable."""
    try:
        if db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'begun'").fetchall() == [(0,)]:
            return {}
        rows, top = {row[0]: row[1:] for row in db.execute("SELECT run_id, own, children FROM begun").fetchall()}, _top(db)
    except sqlite3.Error:
        return None
    if top is None:
        return None
    found = {}
    for run in runs:
        if run[8] == _PENDING and run[0] in rows and run[7] not in opened:
            if _reading(lambda pair=tuple(rows[run[0]]): pair) is None:
                return None
            found[run[3]] = found.get(run[3], 0) + sum(_ms(max(high, was), was) for high, was in zip(top, rows[run[0]]))
    return found


def hold_open(book, trial_id):
    """Mark `trial_id`'s closing as not confirmed, before a step whose failing must leave the book stopped (review
    8160068315): a stop that is only written once something has gone wrong is not written when that write is what
    goes wrong. While the mark is there no entry starts anything on this book; `let_go` takes it away when the
    step has gone well. True when the mark is there, read again."""
    return _marked(book, "INSERT INTO unconfirmed VALUES (?)", trial_id, [trial_id])


def let_go(book, trial_id):
    """Take `hold_open`'s mark away. True when it is gone, read again; else the book stays stopped."""
    return _marked(book, "DELETE FROM unconfirmed WHERE trial_id = ?", trial_id, [])


def _change(book, *statements):
    """Statements that each change one row - or, a SELECT, find one: what those before it were to write (review 8272: one row
    changed is not yet the right one) - in one transaction of their own. False when any did not, or it is not known."""
    db = book._db

    def made(sql, args):
        if sql is _RAISE:
            return _raised(db, args)
        if sql is _STOP:
            return args(db) and db.in_transaction
        done = db.execute(sql, args)
        return len(done.fetchall()) == 1 if sql.startswith("SELECT") else done.rowcount == 1

    try:
        if db.in_transaction:
            return False
        db.execute("BEGIN IMMEDIATE")
        if not db.in_transaction or not all(made(sql, args) for sql, args in statements):
            if db.in_transaction:
                db.execute("ROLLBACK")
            return False
        db.execute("COMMIT")
    except sqlite3.Error:
        try:
            if db.in_transaction:
                db.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False
    return not db.in_transaction


def _finite(x):
    """Whether `x` is a number that is one: an int too large for a float is none (review 8151776750)."""
    try:
        return type(x) in (int, float) and math.isfinite(x)
    except OverflowError:
        return False


def _ms(later, earlier):
    return -(-round((later - earlier) * 1_000_000) // 1000)


_MOST_AFTER = 366 * 24 * 3600.0  # seconds: a count that rose by more since a run's last reading is no reading of it


def _told(now, since):
    """(whether each count of the meter's word can be told, the highest of each that can), or (None, None): it is no reading."""
    if type(now) is not tuple or len(now) != 2:
        return None, None
    sound = tuple(_finite(x) and _storable((x,)) and x >= was and x - was <= _MOST_AFTER for x, was in zip(now, since))
    return sound, tuple(float(x) if ok else was for x, was, ok in zip(now, since, sound))


def _learned(now, since):
    """What is known by the meter's word `now` of a use from `since` on: each count for itself (review 8287718664) - one that cannot be
    told takes nothing of the other with it, and is as it was. None when neither can."""
    sound, high = _told(now, since)
    return high if sound is not None and any(sound) else None


def _unbooked(run_id, pair):
    """What a halt says of a reading that is charged to nobody, or was where the book lost something else."""
    return json.dumps(["account_differs", run_id, None, None, None, pair])


def charge_after(book, run_id, meter, over=False, also=0, accounts=None, whole=False, opened=None):
    """Book to a settled run, now, what this process has spent since the reading it left - with no other run
    starting (review 8145994092): what is done with a run's results after its last reading is the run's cost, and
    is not left for a next entry that may never come. In one transaction the reading left is moved on to this one,
    so whoever takes the account over later measures from here: nothing twice, nothing missed. A second call books
    only what was spent since the first.

    What is booked is this process's own time and its children's since that reading: outside a supervised call no
    group's reading says whose the children's time was, so none of it is taken to be counted elsewhere (review
    8147002392). `over` marks the run over whatever the sum - for a limit the meter does not show, the wall clock's; one
    that can be called is asked once, right after the meter: what a clock has to say is said of all that is done here.
    `also` is milliseconds booked to another run that count against this one's limit too: judged with, not added.

    With `accounts` (`Accounts`) the run's own rows are held to what this process wrote and confirmed of them first, in
    this same transaction, in which nobody else can write: from a base that is another nothing is charged, and it is
    left as it was found. A row that cannot be read is another. If they stand the run is charged by them, once,
    whatever the rest of the book is. A book that is altered, there or anywhere, that cannot be read or that does not take
    what is charged - for once, whoever finds it well later - is marked and stopped, and `accounts.wrong` says of whom.
    What is charged is read again before the commit.

    With `whole` as well - something is to be built on this: the next run, a result - it is not the rows alone: the whole
    look at the book is done here, by both connections, before the meter is read (review of 717257a). It takes as long as
    the book is long, and is so inside what is charged, by the meter and by the clock. After the reading there is what
    does not grow: this run's few rows written and read again, the commit - and `Accounts.last`, by which it is found
    whether the commit is there and nobody has written since.

    (milliseconds added, whether the run is over its budget with them) - or None when it cannot be told or booked:
    no settled run waiting under that name, a meter that fails. A meter of which one count shows less than was
    left is booked by the other, over, with a note that stops the book. The run is then
    marked over where that can be written: a use that cannot be verified is not within a limit.

    That a charge is under way is in the book before it begins, and out of it by the commit that charges it (`_Open`, review
    8282097902): one that was taken back or never ended is not known to have cost nothing, and nobody starts on it. Nor on one that
    was broken off once the meter had come back (review 8283595865).
    It is there before the meter is asked, or the meter is not (review 8285079439): a book that takes none of it is charged nothing.
    `opened`: it is there already, for a reading that was taken then (`Accounts.past`).
    A meter that says nothing at all is no such charge: the run is marked over, in the one transaction - and noted in it with `accounts`; else
    the caller notes it."""
    db, found, own, high, undo = book._db, None, accounts is None, None, lambda: None
    top = was_top = None
    strayed, since, given, ending = False, None, opened is not None, False
    now = heard = _UNASKED  # (until the meter has come back, whatever with)
    whole = whole and accounts is not None
    other = accounts.beside() if whole else None
    looked = not whole
    try:
        if db.in_transaction:
            return None
        before = None if accounts is None else accounts.changes()
        if opened is None:
            opened = _Open(db, run_id)
            opened.put()
        opened.begin()
        if not opened.guards():
            raise ValueError("nothing would stop the book if this came to nothing")
        if accounts is not None:
            accounts.opening(opened)
        if not opened.late() and not opened.out():
            raise ValueError("the book does not let go of it")
        strayed = opened.strayed()
        if accounts is not None:
            accounts.opened(before, opened)
            if strayed:
                accounts.doubt(run_id, "account_differs")
            own = accounts.base(db, run_id, other, whole)
            looked = True
            if not db.in_transaction:  # what failed in the look has ended it: a write now would stand on its own
                raise sqlite3.OperationalError("no transaction")
            if not own and accounts.wrong is not None:
                if not opened.out() or not accounts.mark(db, run_id, meter):
                    raise ValueError("the book is not stopped")
                db.execute("COMMIT")
                return None
            if accounts.passed_on(run_id):  # taken over, by this entry's next run or in it: closed, and nothing here is its
                before = accounts.changes()
                if not opened.out() or opened.strayed():
                    raise ValueError("the book does not let go of it")
                db.execute("COMMIT")
                accounts.opened(before, None)
                return None
        waits = _waiting(db, run_id) if accounts is None else accounts.waiting(run_id) if own else None
        if waits is not None:
            since, limit, trial_ms, (ms, was_over) = waits
            heard = None if accounts is None else accounts.answered()
            try:
                now = meter()
            except Exception:  # noqa: BLE001
                now = None
            sound, high = _told(now, since)
            try:
                over = over() if callable(over) else over
            except Exception:  # noqa: BLE001 - a limit that cannot be asked after is not known to be kept
                over = True
            if high is not None:
                # Each count for itself (reviews 8150191362, 8151154716): one that shows less than was left, or is
                # no number, or one no run could have reached, does not take the other's rise with it. What rose
                # is booked as the least that was used, the reading left is moved to the highest of each that can
                # be told, and the count that cannot is noted in the book: over, and no entry until it has been
                # looked into.
                back = not all(sound)
                stepped = accounts is not None and accounts.behind() is not None  # (one of the entry's readers saw it, though this word is a sound one)
                gap = _ms(high[0], since[0]) + _ms(high[1], since[1])
                # ... and it is the highest the meter has shown (review of c274492): a meter that shows less at the next
                # entry's door has gone back, whoever comes. Where the book does not take that (review 8272) it is stopped, as for
                # a count that went back or, with accounts, by their mark; what the run used is booked to it all the same.
                raised = False
                with contextlib.suppress(sqlite3.Error):
                    if accounts is None:
                        db.execute(_TOP)  # (a book from before it was kept)
                    was_top = _top(db)
                at = _own(db)
                if opened.late() and not opened.out():  # (what that costs the book is found by what stood there before it)
                    raise ValueError("the book does not let go of it")
                strayed = strayed or _own(db) != (at[0] + opened.late(), at[1])
                with contextlib.suppress(sqlite3.Error):  # (a highest that stands below what was left stops the book for what an earlier charge came to: it stays)
                    raised = not _stands_below(db, was_top) and _raised_or_as_it_was(db, high)
                if not db.in_transaction:
                    raise sqlite3.OperationalError("no transaction")
                top = None if was_top is None else tuple(max(one, other) for one, other in zip(was_top, high))
                if accounts is None:
                    back = back or not raised
                    at = at[0] + opened.late() + 3, at[1]  # the highest, the cost and the reading left: one row each
                elif not raised:
                    accounts.doubt(run_id, "account_differs")
                over = over is True or back or stepped or bool(was_over) or trial_ms + ms + gap + also > limit
                wrote = (db.execute("UPDATE tail SET ms = ms + ?, over = ? WHERE run_id = ? AND held = ?",
                                    (gap, int(over), run_id, _SETTLED)).rowcount,
                         db.execute("UPDATE handover SET own = ?, children = ? WHERE run_id = ?", (*high, run_id)).rowcount,
                         1)
                noted = accounts is not None and back and _stilled(db, run_id, high, "", ways=("note",))  # one note a run, with the highest of each count
                if not db.in_transaction:
                    raise sqlite3.OperationalError("no transaction")
                rows = 3 + noted
                if accounts is not None and back and not noted:  # what was shown is said and not charged, where the book takes that; else it is charged
                    if _stilled(db, run_id, high, _unbooked(run_id, high), ways=("mark", "halt")):
                        raise ValueError("the book takes no note of it")
                    accounts.doubt(run_id, "account_differs")
                elif stepped and not noted:
                    rows += accounts.stepped(db, run_id)
                if wrote != (1, 1, 1) or accounts is None and _waiting(db, run_id) != (high, limit, trial_ms, (ms + gap, int(over))):
                    raise ValueError("the book does not hold what was written into it")
                if accounts is None and (back or strayed or _own(db) != at or _top(db) != top):  # (what was written after it may have cost the book that row)
                    over = True
                    db.execute("UPDATE tail SET over = 1 WHERE run_id = ?", (run_id,))
                    if not (_noted(db, run_id, high) if not all(sound) else _stilled(db, run_id, high, _unbooked(run_id, high), was_top)):
                        raise ValueError("the book is not stopped")
                    if (db.execute("SELECT ms, over FROM tail WHERE run_id = ?", (run_id,)).fetchall() != [(ms + gap, 1)]
                            or (_left(db) or {}).get(run_id) != (high, limit)):
                        raise ValueError("the book does not hold what was written into it")
                found = (gap, over)
        if found is None:
            at = _own(db)
            if opened.late() and not opened.out():
                raise ValueError("the book does not let go of it")
            rows = db.execute("UPDATE tail SET over = 1 WHERE run_id = ?", (run_id,)).rowcount
            if accounts is not None and (waits is not None or accounts.behind() is not None):  # a meter that said nothing: that stops the book with this
                rows += accounts.stepped(db, run_id)
            if accounts is None and (strayed or _own(db) != (at[0] + opened.late() + rows, at[1])):
                raise ValueError("more was changed than was written")  # (and nothing else would say so: it stays stopped)
        if accounts is not None:
            undo = accounts.charged(run_id, found, high)
            accounts.counted(rows + opened.late())
            if not accounts.stands(db, run_id):
                raise ValueError("the book does not hold what was written into it")
            if found is not None:
                accounts.topped(db, run_id)
            # Something else in it: this one is charged what it cost, and the book is stopped - not the one without the other.
            if accounts.wrong is not None and not (accounts.mark(db, run_id, was=was_top) and accounts.stands(db, run_id, True)):
                raise ValueError("the book is not stopped with what was charged")
        ending = True
        db.execute("COMMIT")
    except (sqlite3.Error, ValueError, TypeError, IndexError, OverflowError):
        try:
            found = None
            undo()
            if accounts is not None:
                accounts.showed(None if now is _UNASKED else now, since)  # (first, for `end`: wherever this is broken off)
            try:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                if accounts is not None:  # nothing is charged, and what is known of it is in the mark
                    accounts.stop(run_id, meter if opened is not None and opened.guards() else None, None if looked else "line_lost")
                elif opened is not None:
                    there = opened.guards()
                    if high is None and opened.way is None:  # (somebody else had the book)
                        opened.put(True)
                    if there or opened.guards():  # (else the book is as it was, and nothing is written that nothing would stop: review 8287718664)
                        db.execute("BEGIN IMMEDIATE")
                        _Exact(db).execute("UPDATE tail SET over = 1 WHERE run_id = ?", (run_id,))  # not known to be within a limit
                        db.execute("COMMIT")
            except sqlite3.Error:
                _undone(db)
            _taken_back(db, run_id, high if accounts is None else None)  # what it came to is not in the book: it is said there, by what stops it
        except BaseException:  # broken off there: it is said all the same, as below
            undo()
            if accounts is not None:
                accounts.showed(None if now is _UNASKED else now, since)
            _taken_back(db, run_id, high if accounts is None else None)
            raise
    except BaseException:  # broken off: nothing is charged. Once the meter has come back, that it was under way stays there and what was shown is said
        if ending and not db.in_transaction:  # ... as the commit came back: it is there, and is not to be said as charged to nobody too
            if accounts is not None and found is not None:
                accounts.ended(opened)
            raise
        undo()
        if accounts is not None and heard is not _UNASKED and now is _UNASKED and accounts.answered() is not heard:
            now, = accounts.answered()  # (the meter itself had; it was broken off in what this entry reads it by)
        told = given or now is not _UNASKED
        high = high if high is not None or since is None or now is _UNASKED else _learned(now, since)
        known = accounts is not None and (told or accounts.wrong is not None or accounts.more())
        if known:  # (first, for `end`: wherever this is broken off)
            accounts.showed(None if now is _UNASKED else now, since)
        _taken_back(db, run_id, high if accounts is None else None)
        if known:
            accounts.stop(run_id)
        elif not told and not strayed and opened is not None:  # ... before that nothing was learned that could be lost: the book is as it was
            with contextlib.suppress(sqlite3.Error):
                opened.withdrawn(*(() if accounts is None else (accounts.may_let_go,)))
        raise
    finally:
        if accounts is not None:
            if ending and found is not None and not db.in_transaction:
                accounts.ended(opened)
            accounts.opened(None, None)
        if other is not None:
            other.close()
        if not looked:
            accounts.doubt(run_id, "line_lost")  # (it could not even be begun)
    return found


def _waiting(db, run_id):
    """(the reading left, the limit, its trial's milliseconds, (those beside it, over)) of a settled run that waits, by
    the book as it stands - or None: there is none, or a table of it cannot be read whole."""
    left, runs = _left(db), _runs(db)
    row = next((run for run in runs or () if run[0] == run_id and run[8] == _ENDED), None)
    tail = db.execute("SELECT ms, over FROM tail WHERE run_id = ? AND held = ?", (run_id, _SETTLED)).fetchall()
    return (*left[run_id], json.loads(row[9])[3], tail[0]) if left and row is not None and run_id in left and len(tail) == 1 else None


def _elsewhere(book):
    """(runs, trials and marks) as a connection of its own finds them in the file; either is None when it cannot be read."""
    try:
        other = sqlite3.connect(book._path, isolation_level=None)
    except sqlite3.Error:
        return None, None
    try:
        return _runs(other), book._history(other)
    finally:
        other.close()


def run_in_progress(book_path, run_id, trial_id):
    """Whether `run_id` is registered in the book at `book_path` for the trial `trial_id` and has not ended, no other
    run stands unfinished beside it, no note stands, and that trial is open - not closed, whatever became of the
    run's own row (review 8139590773). Read by a connection of its own; anything unreadable is a no."""
    try:
        other = sqlite3.connect(f"file:{book_path}?mode=ro", uri=True, isolation_level=None)
    except (sqlite3.Error, TypeError, ValueError):
        return False
    try:
        runs = _runs(other)
        if not runs or [(row[0], row[7]) for row in runs if row[8] == _PENDING] != [(run_id, trial_id)]:
            return False
        if any(row[8] not in (_PENDING, _CLEARED) for row in runs) or other.execute("SELECT count(*) FROM anomaly").fetchall() != [(0,)]:
            return False
        return other.execute("SELECT state, code FROM trial WHERE trial_id = ?", (trial_id,)).fetchall() == [("open", "open")]
    except sqlite3.Error:
        return False
    finally:
        other.close()


def _write(book, sql, args, wanted, confirm=True, also=None):
    """One change of the run table - and, in the same transaction, `also`. With `confirm`, it is taken as made only when a second connection finds `wanted`
    and finds the trials as this connection has them."""
    db = book._db
    try:
        if db.in_transaction:
            return False
        db.execute("BEGIN IMMEDIATE")
        done = db.in_transaction and db.execute(sql, args).rowcount == 1 and wanted in (_runs(db) or [])
        done = done and (also is None or db.execute(*also).rowcount == 1)
        if not done:
            if db.in_transaction:
                db.execute("ROLLBACK")
            return False
        db.execute("COMMIT")
    except sqlite3.Error:
        try:
            if db.in_transaction:
                db.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False
    if db.in_transaction:
        return False
    if not confirm:
        return True
    runs, history = _elsewhere(book)
    return runs is not None and wanted in runs and history is not None and history == book._history()


def _calls_amiss(db, runs, trials):
    """Why the lines of the calls (CASH-10C) are not those of the book's own runs and trials, or None - as for a book
    that has none. Each is of a run that is there and of that run's own trial, says of itself what it is written
    under, and the lines of a trial say no more used than the trial was charged. (A trial closed as `unknown` was
    charged what could be told, and its book is stopped by that.) `trials`: {trial id: its row}.

    What this can NOT say: that a line is missing. A trial whose supervisor hands nothing out has none, and nothing in
    the book says how many one had: lines taken out of it later, or the whole table, look like that. Whoever has the
    records can say it (`Accounts`), and it is asked when the groups are gone, before there is a result."""
    lines = call_lines(db)
    if lines is None:
        return "book_unverifiable"
    of, used = {run[0]: run[7] for run in runs}, {}
    for run_id, chunk, trial_id, line in lines:
        try:
            said = json.loads(line)
            if of.get(run_id) != trial_id or trial_id not in trials or said["run_id"] != run_id or type(said["chunk"]) is not int \
                    or said["chunk"] != chunk or not (said["cpu_us"] is None or (type(said["cpu_us"]) is int and said["cpu_us"] >= 0)):
                return "book_inconsistent"
        except (ValueError, TypeError, KeyError, RecursionError):
            return "book_inconsistent"
        used[trial_id] = used.get(trial_id, 0) + (said["cpu_us"] or 0)
    return "book_inconsistent" if any(us > trials[one][6] * 1000 and trials[one][1] != _UNKNOWN for one, us in used.items()) else None


def told_by(audit):
    """What stops a book by an `audit` of it - and that it could not say of a kind what the book's own runs of it have used,
    which that leaves among what is not known of the shares: a balance that is not there for that is no small balance."""
    return (*audit.stops, *((("book_unverifiable", kind),) if (kind := next((one for one, whose in audit.unknown.items() if "" in whose), None)) else ()))


class _Found:
    """A book as another connection finds it: what reads a book (`ledger_audit.audit`) reads by that one."""

    def __init__(self, book, db):
        self._book, self._db = book, db

    def _history(self, db=None):
        return self._book._history(db or self._db)

    def charged(self, trials):
        return self._book.charged(trials)


def _ended_whole(outcome):
    """Whether a trial ended by itself, or at its limit of hands and at nothing else."""
    return outcome.status == COMPLETED or (outcome.status, outcome.code) == (STOPPED, "hand_limit")


_HAS = {  # what the book has of a run: the table, its columns by their names, and which rows of it are the run's
    "run": ("run", "run_id, task, version, kind, first, depends_on, inputs, trial_id, state, ended", "run_id = :run"),
    "trial": ("trial", "trial_id, state, code, budget_cpu_seconds, budget_hands, hands, cpu_ms", "trial_id = :trial"),
    "tail": ("tail", "ms, over, held", "run_id = :run"),
    "left": ("handover", "own, children, limit_ms", "run_id = :run"),
    "begun": ("begun", "own, children", "run_id = :run"),
    "once": ("once", "name, trial_id, task, version, run_id", "trial_id = :trial OR run_id = :run"),
    "calls": ("call", "chunk, trial_id, line", "run_id = :run ORDER BY chunk"),
}


def _standing(db, run_id, trial_id, names=tuple(_HAS)):
    """What the book has of one run and its trial, by the connection `db`: every row, and every column of it by its name.
    None in the place of rows that cannot be read - a value that is no text, a column or a table that is another: no
    account has that, and the others are told all the same. With `names`, of these alone; the rest is left empty."""

    def rows(table, what, where):
        try:
            if db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchall() == [(0,)]:
                return ()
            return tuple(db.execute(f"SELECT {what} FROM {table} WHERE {where}", {"run": run_id, "trial": trial_id}).fetchall())
        except sqlite3.Error:
            return None

    return Account(**{name: rows(*_HAS[name]) if name in names else () for name in _HAS})


def _beside(db, run_id=""):
    """Every row there is of runs, trials, costs and calls that is not of the run `run_id` or its trial, as one text - all
    there are, of no run. A table that is not there yet has none."""
    tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    return repr([db.execute(f"SELECT rowid, * FROM {table} WHERE {name} IS NOT {own} ORDER BY rowid", (run_id,)).fetchall() if table in tables else []
                 for table, name, own in (("run", "run_id", "?"), ("tail", "run_id", "?"), ("begun", "run_id", "?"), ("call", "run_id", "?"),
                                          ("trial", "trial_id", "(SELECT trial_id FROM run WHERE run_id = ?)" if "run" in tables else "?"))])


class _Heard:
    """A connection to the book, or what a statement on it gave, as the entry goes on with it from when its first run is
    settled: one that fails is `told`, and then fails as it did. Who asked may take that for an answer - for a sum that is
    not known, a share that is not left - and may be answered well the next time: it is a doubt all the same, the first
    time (review of the repair of 717257a). An interruption is none."""

    def __init__(self, inner, told):
        self._inner, self._told = inner, told

    def __getattr__(self, name):
        real = getattr(self._inner, name)
        if name not in ("execute", "fetchall", "fetchone"):
            return real

        def asked(*given):
            try:
                found = real(*given)
            except sqlite3.Error:
                self._told()
                raise
            return _Heard(found, self._told) if name == "execute" else found

        return asked


class _Exact:
    """The book's connection for as long as one entry runs (`run_t0`): a statement that changes more rows than its own - by what
    was put into the book to follow it - is refused and taken back, and fails as one the book does not take. What it is after
    and what comes of that is each writer's, here and in the guard, as for any other failure. What was changed along with the
    entry's own rows, of another run's, was in nobody's figure, and is what every later look would have been held to."""

    def __init__(self, inner):
        self._inner, self.strayed = inner, False

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def execute(self, sql, *given):
        db = self._inner
        if sql.lstrip()[:6].upper() not in ("INSERT", "UPDATE", "DELETE"):
            return db.execute(sql, *given)
        alone = not db.in_transaction
        if alone:
            db.execute("BEGIN IMMEDIATE")
        try:
            was = db.total_changes
            found = db.execute(sql, *given)
            if db.total_changes - was != max(found.rowcount, 0):
                self.strayed = True
                raise sqlite3.IntegrityError("more was changed than was written")
            if alone:
                db.execute("COMMIT")
        except BaseException:
            if alone and db.in_transaction:
                db.execute("ROLLBACK")
            raise
        return found


def _version(db):
    """SQLite's own word of whether anybody else has committed anything to the book (`PRAGMA data_version`): as long as
    one connection is given the same number, nobody has by another - not in either journal, nor put back since. What the
    connection commits itself does not move it, nor does a reader or a writer that gave up; another's truncating of the
    log moves it all the same. One reading of a header, however long the book is."""
    (number,), = db.execute("PRAGMA data_version").fetchall()
    return number


def _own(db):
    """(how many rows this connection has changed, the number of the book's tables as they are): what `_version` does not say,
    of a write that was this connection's. A table made or taken away is no row. One more reading of the same header."""
    (tables,), = db.execute("PRAGMA schema_version").fetchall()
    return db.total_changes, tables


_BASE = ("run", "trial", "tail", "left")  # what a run is charged by
_ROWS = (*_BASE, "begun", "once")


def _same(one, other, names):
    """Whether two accounts have the same rows under these names - the same values, of the same types."""
    return all(repr(getattr(one, name)) == repr(getattr(other, name)) for name in names)


def _taken_over(account):
    """The account of a settled run once a later run of its kind has taken it over: cleared, with nothing added (what was
    spent since is in the later one's own measure), and no reading left."""
    (ms, over, _), = account.tail
    return replace(account, run=((*account.run[0][:8], _CLEARED, account.run[0][9]),), tail=((ms, over, 0),), left=())


class Accounts:
    """What this process wrote and confirmed of the runs of one entry, run after run, and whether the book holds exactly
    that (CASH-10C, review of ce6713f). A book can stand by every rule there is and not say what was written in it:
    somebody else with a connection of his own may have altered it. What is expected is therefore kept here, and what is
    there is read from the book each time (`amiss`): both runs' rows with every column (`Account`), the lines of
    their calls, all of them and to the letter, the highest reading, and that the kind has used what it had used before
    and these runs' cost, no more and no less.

    It changes by what this entry does itself and by nothing else, as it does it: a run is settled (`keep`), charged
    (`charge_after`), taken over by the entry's next one (`base`, `keep`). So these are told from a change from
    outside. Another process that takes the last run over meanwhile is one, however properly it does.

    There are two looks (review of 717257a). The whole one takes as long as the book is long, and is at every row in it:
    these runs' as they were written, and all others as they were when the last of these was registered. It is done where it is
    counted to a run, and always under the lock under which something is then begun or booked: before a run is registered
    (`rests`), as a run is charged and something is to be built on that (`base`), and round the taking away of the groups
    (`amiss`). The short one is as long for any book: that nobody has committed anything since (`unmoved`). It is asked
    before every permit, and it is what is left to do when the last charge has been made (`last`), and when the clock has been read once more
    after that (`rested`). Which of the two is
    asked is said here once: where the whole is read again it is what it says that counts; where it is not, any commit of
    anybody's is a change. While a run is on, nobody else has anything to write: an entry that comes then is turned away
    before it has written. When the last run is settled another may come, and take it over as it should: if it gets in
    between the last charge and `last`, there is no result, and the book is marked - under that other run - for it is not
    known here, without reading all of it again, what was written. So it is with whoever cuts off the log of a book in WAL.

    What it does NOT say: anything of what is written once it has been asked.

    `wrong` is (which run, the code) from the first look on that did not come out well - the book was another, or it could
    not be looked at, be it for a moment and whoever asked (`_Heard`). It stays so, whatever is read later (review of 717257a): `stopping` is called,
    and a mark is put among the closings that wait - at once where the look holds the book's lock, else at the next
    charge, and at the very end if there is still none (`end`). Not every no is one: a call's record that is another in
    this process's memory, a group that stays for a reason of the machine's, a meter, a clock - of those the book is not
    at fault, it holds what was used, and what is wrong is found where it is by whoever comes next."""

    def __init__(self, book, path, stopping=lambda: None):
        self._book, self._path, self._runs, self._stopping = book, path, [], stopping  # [record, account] of each
        self._entered = False  # whether another run may have begun since the last was settled
        self.wrong = None
        self._marks, self._unbooked = [], None  # the marks written; what a meter showed of a use that nobody was charged
        self._at = None  # `_version` as it was when the book was last looked at whole and was well
        self._shown = None  # what the meter showed at the last reading (`past`), as it was given
        self._brief = False  # whether that is being booked: then it is asked whether anybody wrote to the book, and not all of it read
        self.most = lambda: None  # the most of each count that the entry's readers were shown, or None for one: set by the entry
        self.answers = lambda: None  # the meter's very last word, in a list of its own each time, before anything is made of it: set by the entry
        self.behind = lambda: None  # the highest of each count where a reader was seen to go back, or to fail, or None: set by the entry
        self._last_open = None  # ... and the one the last reading was taken under, until that is booked (`past`)
        self._open = None  # the charge that is under way (`opened`)
        self._changed = None  # what the entry's own connection had changed by the last charge, that one's with it (`_own`)
        self._wrote = None  # ... as it was when `last` found the book well
        self._others = None  # what the book had beside the run registered last, as that was - or in all, before the first
        self._heard = None  # the book's own connection as the entry goes on with it from the first settled run on

    def entered(self):
        """The next run is about to be begun: until it is settled, only what is known of the last one is asked for - its
        entry raises the highest reading, also when it turns the run away, and what it has used is not known yet."""
        self._entered = True

    def rest_on(self):
        """What is read of the book from now on is what the entry's first run will be begun on: nothing of anybody's may be
        another by then (`rests`). Asked before that is read."""
        self._others = _beside(self._book._db)

    def _hear(self):
        if self._heard is None:
            self._heard = self._book._db = _Heard(self._book._db, lambda: self.doubt(0, "line_lost"))

    def doubt(self, of, code):
        """A look that did not come out well, of the run called `of` or of that number: the first is kept, and stays."""
        if self.wrong is None:
            number = self._of(of) if type(of) is str else of
            self.wrong = (max(number or 0, 0), code)
            self._stopping()

    def keep(self, record, supervisor):
        """The run of `record` is settled, with the lines of what `supervisor` handed out. It took over the one before:
        from where that was left, and with its kind's use as that left it, or the two are not one account. A run
        that did not come to be settled is not kept, and nothing rests on it."""
        account = record.account
        if account is None:
            return
        handed, number = getattr(supervisor, "handed", None), len(self._runs)
        try:
            # (a call no group was made for has a record and no line, for it has no number: `trial_guard._Calls.lines`)
            calls = () if handed is None else tuple(sorted((one.chunk, record.trial_id, one.text()) for one in handed.records
                                                           if type(one.chunk) is int and one.chunk >= 1))
        except Exception:  # noqa: BLE001 - what was handed out cannot be said: no line is known to be a call's
            calls = ()
            self.doubt(number, "line_lost")
        self._hear()
        if self._runs:
            before = self._runs[-1][1]
            if account.begun != tuple(row[:2] for row in before.left) or account.before_ms != before.before_ms + self.cost_ms(number - 1):
                self.doubt(number - 1, "account_differs")
            self._runs[-1][1] = _taken_over(before) if before.left else before
        self._runs.append([record, replace(account, calls=calls)])
        self._entered = False
        if account.trial and self.brought(number, record) != record:  # what it says is left was reckoned from a book that said otherwise
            self.doubt(number, "account_differs")

    def _of(self, run_id):
        return next((number for number, (record, _) in enumerate(self._runs) if record.plan.run_id == run_id), None)

    def _last_id(self):
        return self._runs[-1][0].plan.run_id if self._runs else None

    def waits(self, run_id):
        """Whether this run is the one that was settled last: it waits to be taken over, unless the run begun since did that
        - which the book says, and if it cannot be read, it is to be asked under its lock (`base`)."""
        return self._of(run_id) == len(self._runs) - 1

    def passed_on(self, run_id):
        """Whether this run was settled and then taken over by the entry's next one, as far as it is known here (`base`)."""
        return (number := self._of(run_id)) is not None and not self._runs[number][1].left

    def cost_ms(self, number):
        """What a run has cost, its trial and all that is booked beside it."""
        account = self._runs[number][1]
        return sum(row[6] for row in account.trial) + account.tail[0][0]

    def brought(self, number, record):
        """`record` with what the book has of its run by now: what was charged after it was made, and what that leaves."""
        (ms, over, _), = self._runs[number][1].tail
        left = SHARES[record.plan.kind] * 1000 - self._runs[number][1].before_ms - self.cost_ms(number)
        return replace(record, outside_ms=ms, over=bool(over), kind_left_ms=left)

    def lines(self, number):
        """The texts of a run's lines, by the numbers of its calls."""
        return tuple(text for _, _, text in self._runs[number][1].calls)

    # The whole look:

    def _differs(self, db, entered=False, raised=False, held=None):
        """(which run, the code) of the first thing the book has otherwise by the connection `db`, or cannot say; or None.
        `entered`: whether the entry's next run may have been begun by now, and its own rows alone are asked for.
        `raised`: whether the highest reading may be more than it was left: another's entry that was turned away puts it
        there, and by the book nobody can say that it was not one. `held`: the run that is held while it is charged (`_Open`)."""
        found = [_standing(db, record.plan.run_id, record.trial_id) for record, _ in self._runs]
        for names, code in ((_ROWS, "account_differs"), (("calls",), "line_lost")):
            for number, (record, account) in enumerate(self._runs):
                if held == record.plan.run_id:
                    account = replace(account, tail=tuple((ms, over, _HELD) for ms, over, _ in account.tail))
                if not _same(found[number], account, names):
                    return number, code
        if entered or not self._runs:
            return None
        top, left = _top(db), self._runs[-1][1].top
        kept = repr(top) == repr(left) or (raised and top is not None and all(now >= was for now, was in zip(top, left)))
        # Every other row of the book, the first run of these among them: with these it is what the kind has used, and what
        # every other kind has.
        return None if kept and _beside(db, self._last_id()) == self._others else (len(self._runs) - 1, "account_differs")

    def changes(self):
        """What this connection has changed by now, where that is what it had when `last` found the book well; or None."""
        try:
            now = _own(self._book._db)
        except Exception:  # noqa: BLE001 - it cannot be asked
            return None
        return now if now == self._wrote else None

    def opening(self, opened):
        """A mark that says more is put in its place, as in that of any other of this entry's (`mark`)."""
        if opened.way == "mark" and opened.said not in self._marks:
            self._marks.append(opened.said)

    def opened(self, before, opened):
        """A charge is under way (`_Open`), and that it is has been put into the book: what was written for that is this entry's. Whether
        it was that alone is asked of itself (`strayed`, review 8283595865)."""
        self._open = opened
        if before is not None and before == self._wrote:
            self._wrote = _own(self._book._db)

    def _seen(self, db, ours=(), raised=False, held=None):
        """Why what stands by the connection `db` is not to be gone by, or None: `_differs`, and before it the project's
        own audit of the book - nothing stops it: no halt, no note of a meter, no closing that waits, no trial open or
        of no run, no account missing, the lines the runs' and trials' own. `ours`: what an entry has put there itself."""
        from .ledger_audit import audit

        if not self._runs or any(code not in ours for code, _ in told_by(audit(_Found(self._book, db), (), whole=False))):
            return 0, "line_lost"
        return self._differs(db, raised=raised, held=held)

    def beside(self):
        """A connection of its own that can only read, on the file at the plan's path - opened before the book's lock is
        taken - or None when there is none to be had: that is a look that did not come out well."""
        try:
            db = sqlite3.connect(f"file:{quote(self._path)}?mode=ro", uri=True, isolation_level=None)
        except Exception:  # noqa: BLE001
            return None
        return _Heard(db, lambda: self.doubt(0, "line_lost"))

    def _same_file(self):
        """Whether the path names the file this process wrote the runs into."""
        there = os.stat(self._path)
        return type(self._book._file) is tuple and self._book._file == (there.st_dev, there.st_ino)

    def _look(self, db, other):
        """`wrong` once the whole book has been read, by `other` and by the connection this process wrote the runs with -
        which holds the lock to write, so nobody commits anything between the two, or between one side's rows and the
        other's, in either journal: there is one moment at which all of it stood. And the path names the file of the
        second: what stood there only while the first was opened says nothing. `other` is let go of before anything is
        committed; its reading would be waited for."""
        if self.wrong is None:
            found = 0, "line_lost"
            with contextlib.suppress(Exception):  # not known to stand
                try:
                    other.execute("BEGIN")
                    way = self._open.way if self._open is not None and db.in_transaction else None  # (by this one it is there until the commit)
                    said = self._seen(other, _SAYS.get(way, ()), held=self._open.run_id if way == "hold" else None)
                    if way is not None and not self._open.only(other):
                        said = said or (0, "line_lost")
                finally:
                    other.close()
                said = said or self._seen(db, _SAYS[way] if way not in (None, "hold") else ())
                if way is not None and not self._open.only(db):
                    said = said or (0, "line_lost")
                at = _version(db)
                found = said if said is not None or self._same_file() else found
            if found is None:
                self._at = at
            else:
                self.doubt(*found)
        return self.wrong

    def amiss(self):
        """None when the book holds exactly these accounts, in one committed state of it (`_look`) - or (which run, the
        code): `account_differs`, or `line_lost` for a line, and for a book that is stopped or does not say. Then it is
        marked here and now, if it takes a mark. It writes nothing else.

        A trial that did not end whole is said to be no ground for anything too, and is nobody's change."""
        db, other, done = self._book._db, self.beside(), False
        try:
            with contextlib.suppress(Exception):  # not known to stand
                if not db.in_transaction:  # (in the midst of something of its own it says nothing here)
                    db.execute("BEGIN IMMEDIATE")  # (a book that is locked is waited for once)
                    try:
                        if self._look(db, other) is not None and self.mark(db, self._last_id()):
                            db.execute("COMMIT")
                    finally:
                        if db.in_transaction:
                            db.execute("ROLLBACK")
                    done = True
        finally:
            if other is not None:
                other.close()
        if not done:
            self.doubt(0, "line_lost")
        short = next((number for number, (record, _) in enumerate(self._runs) if not _ended_whole(record.outcome)), None)
        return self.wrong or (None if short is None else (short, "line_lost"))

    def line(self, call):
        """The text of `call`'s line, while the book holds these accounts (`amiss`) and it is one of theirs; or None. It is
        what a group is taken away on."""
        try:
            number = self._of(call.run_id)
            plan = self._runs[number][0].plan
            if (call.task, call.version) != (plan.task, plan.version) or type(call.chunk) is not int or self.amiss() is not None:
                return None
            return next((text for chunk, _, text in self._runs[number][1].calls if chunk == call.chunk), None)
        except Exception:  # noqa: BLE001 - a call of no run of these
            return None

    # The short one:

    def unmoved(self):
        """Whether nobody else has committed anything to the book since it was last looked at whole, and it is the file at
        the path. The same work for any book. One that has been written to is another, whatever was written: there is no
        reading it here to find that out."""
        try:
            good = self._at is not None and _version(self._book._db) == self._at and self._same_file()
        except Exception:  # noqa: BLE001 - it cannot be asked
            good = False
        if not good:
            self.doubt(0, "account_differs")
        return self.wrong is None

    def may_let_go(self):
        """`unmoved`, for a book that has been looked at whole: before that there is nothing it was found to be."""
        return self._at is None or self.unmoved()

    def last(self):
        """What is left to be asked of the book when the last run has been charged on a whole look at it (`charge_after`),
        before anything is built on that - the next run, a result. It is after the reading, and counted to nobody, so it
        is no more than has to be, and the same for any book: the rows that were written last are there, by a connection
        of its own and by the one that wrote them, the highest reading with them - the commit did what it said - nothing is left
        open, nobody else has committed anything since the look (`unmoved`), and the entry's own connection has changed the rows of the charge and
        no more (`counted`). (which run, the code), or None. A book that is not so is stopped for a person to look at, if
        that can be written."""
        if self.wrong is None:
            good, other = False, self.beside()
            with contextlib.suppress(Exception):
                record, account = self._runs[-1]
                good = not self._book._db.in_transaction and all(
                    _same(_standing(db, record.plan.run_id, record.trial_id, _BASE), account, _BASE) and repr(_top(db)) == repr(account.top)
                    for db in (other, self._book._db))  # (the highest reading too: that one row may be what was not written, review 8272)
            if other is not None:
                other.close()
            if not good:
                self.doubt(len(self._runs) - 1, "account_differs")
            elif self.unmoved() and self._alone(self._changed):
                self._wrote = self._changed
                return None
        self.stop(self._last_id())
        return self.wrong

    def rested(self):
        """Whether the book is as `last` found it: nobody has committed anything since, by another connection or by this one,
        and it is the file at the path. For after the very last reading, whose time is in nobody's figure: no connection is
        opened and no row read, whatever the book."""
        try:
            open_yet = self._book._db.in_transaction
        except Exception:  # noqa: BLE001 - it cannot be asked
            open_yet = True
        if open_yet:
            self.doubt(len(self._runs) - 1, "account_differs")
        return self._alone(self._wrote) and self.unmoved()

    def _alone(self, wrote):
        """Whether the entry's own connection has changed no row and no table since it had changed `wrote`: by SQLite's own
        counts, which go up by what is taken back too. What it commits itself moves nothing in `unmoved` (review of c274492)."""
        try:
            good = wrote is not None and _own(self._book._db) == wrote
        except Exception:  # noqa: BLE001 - it cannot be asked
            good = False
        if not good:
            self.doubt(len(self._runs) - 1, "account_differs")
        return good

    def counted(self, rows):
        """A charge has changed `rows` rows since `base` looked, by its own statements' word: that many and no more, or
        somebody else had the entry's connection in between - at the reading of the meter, say - and the book is another."""
        self._changed = self._changed[0] + rows, self._changed[1]
        self._alone(self._changed)

    # In the transaction that registers a run of this entry's:

    def rests(self):
        """For the registration of the entry's next run, under its lock and before anything is changed there: None while the
        book is as it was confirmed, whole - the use of the kind before this entry and the runs of this entry, no more
        and no less, the reading and the limit the last one left - or the code the run is turned away with. Beside the
        entry's own note and the mark the book is held open by, which it has looked at itself; and the highest reading may
        be more than it was: the run is begun by a meter that is not behind that, or not at all.

        Before the first run there is no account yet to hold the book to. It is what it was when the entry began to read
        it (`rest_on`), or that run is turned away: with nothing of this entry's in the book, and nothing amiss with it.
        An entry that asked for nothing of the kind has judged for itself what that is begun on."""
        db = self._book._db
        if not db.in_transaction:
            return "base_unknown"
        if not self._runs:
            if self._others not in (None, _beside(db)):
                return "base_moved"
            self._at = _version(db)
            return None
        if self.wrong is None:
            found = 0, "line_lost"
            with contextlib.suppress(Exception):
                found = self._seen(db, ("meter_went_back", "settle_unconfirmed"), raised=True)
                at = _version(db)
                found = found if found is not None or self._same_file() else (0, "line_lost")
            if found is None:
                self._at = at
                return None
            self.doubt(*found)
        return self.wrong[1]

    def taken_over(self, run_id):
        """... and last, when the registration of `run_id` has been written: None, or the code it is turned away with - the
        last run's rows are not as the taking over leaves them, or it is begun from elsewhere.

        The guard asks it too, of what is asked before every permit. Nobody else has anything to write in the book then:
        whatever was written, of this run or any, it is not gone on with (`unmoved`)."""
        db = self._book._db
        if not db.in_transaction:
            return None if self.unmoved() else self.wrong[1]
        good = False
        with contextlib.suppress(Exception):
            if self._runs:
                record, account = self._runs[-1]
                found = _standing(db, record.plan.run_id, record.trial_id)
                begun = db.execute("SELECT own, children FROM begun WHERE run_id = ?", (run_id,)).fetchall()
                good = _same(found, _taken_over(account), (*_ROWS, "calls")) and repr(begun) == repr([row[:2] for row in account.left])
            else:
                good = True
            self._others = _beside(db, run_id)
        if not good or self._others is None:
            self.doubt(len(self._runs) - 1, "account_differs")
            return "account_differs"
        return None

    # In the transaction `charge_after` has open:

    def base(self, db, run_id, other=None, whole=False):
        """Whether the rows `run_id` is charged by are the ones confirmed - these alone. `wrong`, when these or any others
        are not, or cannot be read: with `whole`, by the whole look."""
        self._changed = _own(db)  # from here on this transaction's own rows are counted (`counted`)
        number = self._of(run_id)
        if number is None:
            return False  # never confirmed as settled: nothing is charged to it
        record, account = self._runs[number]
        found = _standing(db, run_id, record.trial_id)  # (rows that cannot be read are a doubt already: `_Heard`)
        if self._entered and account.left and _same(found, _taken_over(account), _BASE):
            self._runs[number][1] = _taken_over(account)  # by the run this entry began next: nothing waits to be charged
            return False
        if self.wrong is None:  # (first, for it says of what)
            amiss = 0, "line_lost"
            with contextlib.suppress(Exception):  # rows of others' that cannot be read keep nothing from being charged to this one
                amiss = (None if self._alone(self._wrote) and self.unmoved() else self.wrong) if self._brief else self._differs(db, self._entered)
            if amiss is not None:
                self.doubt(*amiss)
        if whole:
            self._look(db, other)
        return _same(found, account, _BASE)

    def waiting(self, run_id):
        """`_waiting`, of the rows confirmed: once the book has them (`base`), nobody else's need to be read to charge it."""
        account = self._runs[self._of(run_id)][1]
        if not account.left or account.tail[0][2] != _SETTLED:
            return None
        (own, children, limit), = account.left
        return (own, children), limit, json.loads(account.run[0][9])[3], account.tail[0][:2]

    def past(self, meter, late, also=0):
        """Whether the run charged last has gone over its limit since, with what was looked at after that charge (review of
        f0d9629): that is as long as there may be calls, is booked to nobody, and must not be where an overrun is out of
        sight. By the meter, from the reading that was left, and by `late()`, the caller's clock. A meter that says nothing,
        or less, is over too. What the reading showed is kept, for `booked`. `also` as in `charge_after`.

        That a charge is under way is in the book before the meter is asked, until that is booked (review 8285079439): what is known
        to be used and was booked to nobody stops the book, wherever this is broken off. If it cannot be put there the meter is
        not asked. Nothing else is written."""
        self._shown = None
        run_id, db = self._last_id(), self._book._db
        try:
            since, limit, trial_ms, (ms, over) = self.waiting(run_id)
            before = self.changes()
            opened = _Open(db, run_id)
            opened.put()
            self.opening(opened)
            self.opened(before, None)
            if opened.strayed() or not opened.guards():
                self.doubt(run_id, "account_differs")
            if not opened.guards():
                return True
        except Exception:  # noqa: BLE001 - it is not known to be there
            self.doubt(run_id, "line_lost")
            return True
        self._last_open, heard = opened, self.answered()
        try:
            self._shown = meter()
        except Exception:  # noqa: BLE001
            self._shown = None
        except BaseException:
            if self.answered() is not heard:  # (by the meter itself: `end` says it)
                self._shown, = self.answered()
                raise
            # nothing was learned
            self._last_open = None
            if self.wrong is None:
                with contextlib.suppress(sqlite3.Error):
                    opened.withdrawn(self.may_let_go)
            raise
        try:
            now = _reading(lambda: self._shown)
            return bool(late() or over or now is None or now[0] < since[0] or now[1] < since[1]
                        or trial_ms + ms + _ms(now[0], since[0]) + _ms(now[1], since[1]) + also > limit)
        except Exception:  # noqa: BLE001 - not known to be within it
            return True

    def booked(self, over=False, also=0):
        """What the last reading (`past`) showed used since the charge before it, booked now to the run charged last, once
        (review of c274492): to its cost, and the reading it leaves is moved on to that one. (milliseconds, whether over);
        (0, False) where it showed nothing more; None when it could not be booked. Either way the record it was taken under is taken out with it.

        The meter is not asked again: what is used from there on, this writing too, is in nobody's figure, and there is a
        most to it - the run's own rows, and the book's word that nobody has written since, by another connection (`unmoved`)
        or by this one (`_alone`), in the transaction it is written in, and `last` once more, by which it is known to be there.
        A book somebody did write to, or left something open in, is marked, and the run is charged all the same if its rows
        stand; if they do not, or it cannot be booked, what the reading showed is in the mark. A reading that failed, or
        showed less, books what it showed and stops the book by a note: what was used is not known by that meter."""
        run_id, now = self._last_id(), self._shown
        since = self._runs[-1][1].left[0][:2]
        good = _reading(lambda: now, since) is not None
        db = self._book._db
        if db.in_transaction:  # nothing of this entry's: begun at that reading, and ended here as it was found, not taken in
            self.doubt(len(self._runs) - 1, "account_differs")
            with contextlib.suppress(sqlite3.Error):
                db.execute("ROLLBACK")
        self._brief = True
        try:
            found = charge_after(self._book, run_id, lambda: now, over=over, also=also, accounts=self, opened=self._last_open)
            self._last_open = None
        finally:
            self._brief = False
        if not good:
            noted = False
            try:
                noted = note_back(self._book, run_id, self._runs[-1][1].left[0][:2])
            finally:
                if not noted:
                    self.stop(run_id)  # the other mark, then (review 8272)
        elif found is not None and not over:
            self.last()
        return found

    def stands(self, db, run_id, stopped=False):
        """Whether the rows `run_id` is charged by are what is expected of them now that they are written - and, in a book that is
        `stopped`, the run may be held again for it."""
        number = self._of(run_id)
        if number is None:
            return True
        found, account = _standing(db, run_id, self._runs[number][0].trial_id, _BASE), self._runs[number][1]
        if stopped and account.tail and found.tail == ((*account.tail[0][:2], _HELD),):
            account = replace(account, tail=((*account.tail[0][:2], _HELD),))
        return _same(found, account, _BASE)

    def topped(self, db, run_id):
        """The highest reading is asked for again once all is written: what was written after it may have cost it."""
        if repr(_top(db)) != repr(self._runs[-1][1].top):
            self.doubt(run_id, "account_differs")

    def charged(self, run_id, found, high):
        """`run_id` is charged `found` (milliseconds, over) and its reading left moved to `high` - or, with None, marked
        over. What is given back takes that back here, for a transaction that was not committed."""
        number = self._of(run_id)
        if number is None:
            return lambda: None
        was, unbooked, last, top = self._runs[number][1], self._unbooked, self._runs[-1], self._runs[-1][1].top
        account, ((ms, _, held),) = was, was.tail
        if found is None:
            account = replace(account, tail=((ms, 1, held),))
        else:
            account = replace(account, tail=((ms + found[0], int(found[1]), held),), left=((*high, account.left[0][2]),))
            if self._unbooked is not None and all(one >= known for one, known in zip(high, self._unbooked)):
                self._unbooked = None  # (what was shown once and is more than that stays said)
        self._runs[number][1] = account
        if found is not None and top is not None:
            last[1] = replace(last[1], top=tuple(max(one, other) for one, other in zip(top, high)))

        def undo():
            last[1] = replace(last[1], top=top)
            self._runs[number][1], self._unbooked = was, unbooked

        return undo

    # The mark:

    def _said(self, run_id):
        number = self._of(run_id)
        if number is None:
            return json.dumps(["account_differs", run_id, None, None, None, self._unbooked])
        account = self._runs[number][1]
        return json.dumps(["account_differs", run_id, account.tail[0][0], *(account.left[0][:2] if account.left else (None, None)), self._unbooked])

    def _known(self):
        """The highest the meter is known to have shown the last run: what it left, or what was shown and charged to nobody."""
        account = self._runs[-1][1] if self._runs else None
        known = account.left[0][:2] if account is not None and account.left else (0.0, 0.0)
        return tuple(map(max, known, self._unbooked)) if self._unbooked is not None and _storable(self._unbooked) else known

    def stepped(self, db, run_id):
        """That the meter went back, or said nothing, stops the book in the transaction that charges what is known, and not from a note on
        that comes after it (review 8293711602): by that note; where the book does not take it, by what stops it already, or a mark or a halt. How
        many rows that took."""
        pair = tuple(float(x) for x in self.behind() or self._known())
        for ways in ("note",), ("mark", "halt"):
            if _stilled(db, run_id, pair, _unbooked(run_id, pair), ways=ways):
                return 1
            if not db.in_transaction:
                raise sqlite3.OperationalError("no transaction")
            if self.stopped():
                return 0
        self.doubt(run_id, "account_differs")
        return 0

    def mark(self, db, run_id, meter=None, was=None):
        """Stop the book with a mark among the closings that wait, for a person: that the account differs, and what is
        known all the same - what was confirmed of `run_id` (its cost beside its trial, the reading it left) and, of a
        run that is not charged for it, what `meter` shows now. The rows stay as they were found. There is one: another,
        that says what is known by now, is put in its place once it is seen to be there. A book that takes none is stopped
        another way, in the same transaction (`_stilled`). Whether it is stopped."""
        if meter is not None:
            heard = self.answered()
            try:
                with contextlib.suppress(Exception):  # it says nothing
                    self.showed(meter())
            except BaseException:
                if self.answered() is not heard:
                    self.showed(*self.answered())
                raise
        said = self._said(run_id)
        try:
            db.execute("CREATE TABLE IF NOT EXISTS unconfirmed (trial_id TEXT PRIMARY KEY) STRICT")  # (as a book is made with)
            db.execute("INSERT OR IGNORE INTO unconfirmed VALUES (?)", (said,))
            there = lambda: db.execute("SELECT count(*) FROM unconfirmed WHERE trial_id = ?", (said,)).fetchall() == [(1,)]
            if there():
                for one in self._marks:
                    if one != said:
                        db.execute("DELETE FROM unconfirmed WHERE trial_id = ?", (one,))
                if there():
                    self._marks.append(said)
                    return True
        except sqlite3.Error:
            pass
        try:
            return db.in_transaction and _stilled(db, self._last_id() or str(run_id), self._known(), said, was)
        except sqlite3.Error:
            return False

    def settled(self, db, run_id):
        """In the transaction that settles the entry's run `run_id`: whether that may be committed. What was found of the book while the run was on
        stops the book with that very commit - until then the run holds it - and not from the charge on that comes after it. It is asked here once
        more, under the lock, whether anybody has committed anything since (`unmoved`): after the last permit, and until the lock was had, he
        could (review 8295017023). A book that takes no stop has the run stay held."""
        return self.unmoved() or self.mark(db, self._last_id() or run_id)

    def stop(self, run_id, meter=None, code=None):
        """`mark`, in a transaction of its own, for a book that did not hold these accounts or did not take what was charged
        to `run_id`. What this entry has begun there and could not end is ended first: nothing of it is to stay. One that
        takes nothing of what `mark` tries, together or each by itself, is stopped by nothing that is written here: `wrong` says it.
        What fails, or finds somebody else in the book for longer than the connection waits, is tried once more."""
        db = self._book._db
        self.doubt(run_id, code or "account_differs")
        for _ in range(2):
            with contextlib.suppress(sqlite3.Error):
                if db.in_transaction:
                    db.execute("ROLLBACK")
                if _each_alone(db, [(lambda: self.mark(db, run_id, meter), lambda: True)]) is None:
                    _stilled_alone(db, self._last_id() or str(run_id), self._known(), self._said(run_id))
                return

    def answered(self):
        """`answers`, by which it is known of a reading that was broken off whether the meter had come back (review 8285079439)."""
        return self.answers()

    def instead(self, mark):
        """In the place of the mark the book was held open by for a run that was not begun: the record of the charge that is made then.
        The book is stopped by the one or the other. None when there is no such mark, or it cannot be put there."""
        db = self._book._db
        try:
            if mark is None or (mark,) not in db.execute("SELECT trial_id FROM unconfirmed").fetchall():
                return None
            opened = _Open(db, self._last_id())
            opened.put(True)
            if opened.way is not None and _each_alone(db, [(lambda: opened._write("DELETE FROM unconfirmed WHERE trial_id = ?", (mark,)) == 1, lambda: True)]) is not None:
                return opened
        except sqlite3.Error:
            pass
        return None

    def ended(self, opened):
        """What was charged under this record is in the book."""
        if self._last_open is opened:
            self._last_open = None

    def showed(self, now, since=None):
        """The meter's word of a use that is charged to nobody, from `since` on, or from what the last run left: each count by itself is the
        most that was shown, whatever it or the other says later (reviews 8285079439, 8287718664)."""
        account = self._runs[-1][1] if self._runs else None
        if since is None:
            since = (0.0, 0.0) if account is None else account.left[0][:2] if account.left else account.top or (0.0, 0.0)
        for pair in (_learned(now, since), self.more()):
            if pair is not None:
                self._unbooked = pair if self._unbooked is None else tuple(map(max, self._unbooked, pair))

    def since(self):
        """Where a use would be charged from, as the book stands: the reading the run settled last left, moved on by each charge. None before there
        is one, or once it was taken over. What a reader takes for no reading of a run's is reckoned from here (review 8298778576)."""
        account = self._runs[-1][1] if self._runs else None
        return account.left[0][:2] if account is not None and account.left else None

    def more(self):
        """What the entry's readers were shown beyond what the last run left, whoever asked them and whatever they showed since - each count by
        itself; None where that is nothing."""
        account = self._runs[-1][1] if self._runs else None
        if account is None or not account.left:
            return None
        pair = _learned(self.most(), account.left[0][:2])
        return pair if pair != account.left[0][:2] else None

    def _marked(self):
        """Whether a stop of this entry's is in the book: one that is committed, and not what this connection alone finds there."""
        db = self._book._db
        try:
            return not db.in_transaction and (any((said,) in db.execute("SELECT trial_id FROM unconfirmed").fetchall() for said in self._marks if not said.startswith(_UNDER_WAY)) or _stands_still(db, self._last_id()))
        except sqlite3.Error:
            return False

    def stopped(self):
        """Whether the book is known to be stopped by what is in it, whoever wrote that; a charge that is under way is not meant."""
        return any(not one.startswith(_UNDER_WAY) for one in self._book.unconfirmed() or ()) or _stands_still(self._book._db, self._last_id())

    def end(self):
        """The entry is over, however it ended. What was found amiss on the way and is not in the book yet - it was locked, or
        nothing was charged since - is put there now, if it takes it by now (`mark`: in any of the ways there are). And a book that
        another file stands in the place of is one that was found amiss. Its connection is its own again. So it is with a meter that was seen
        to go back, where the closing that was to note it was broken off before it did.

        What was broken off may be open yet: it is taken back first, for a mark that only this connection finds is none. And what
        is broken off here is done once more, and then passed on."""
        try:
            self._ended()
        except BaseException:
            self._ended()
            raise
        finally:
            _undone(self._book._db)
            if self._heard is not None and self._book._db is self._heard:
                self._book._db = self._heard._inner

    def _ended(self):
        back = self.behind() if self._runs else None
        if self.wrong is not None or self._unbooked is not None or self._last_open is not None or back is not None:
            _undone(self._book._db)
        if self.wrong is None and self._runs:
            with contextlib.suppress(Exception):
                if not self._same_file():
                    self.doubt(len(self._runs) - 1, "account_differs")
        if self._last_open is not None:  # the last reading was taken, and it never came to its being booked
            self.showed(self._shown)
            self.stop(self._last_id())
            self._last_open = None
        if (self.wrong is not None or self._unbooked is not None) and not self._marked():
            self.stop(self._last_id())
        if back is not None and not self.stopped() and not note_back(self._book, self._last_id(), back):
            self.stop(self._last_id())


def _contradiction(book, runs, waiting=None):
    """Why the runs and the trials of the book do not tell one story, or None when they do.

    `waiting`: a run whose account is settled and waits to be taken over by the next entry - told apart, by who
    only reads the book, from one that was never settled (review 8153667372). The entry itself passes none.

    Every trial is the trial of exactly one cleared run that ended as the trial's row says, a run that
    was refused has no trial, and a halt left by the first version of this entry still stands.
    """
    db = book._db
    try:
        there = db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'halt'").fetchall() != [(0,)]
        if there and db.execute("SELECT count(*) FROM halt").fetchall() != [(0,)]:
            return "halted"
    except sqlite3.Error:
        return "book_unverifiable"
    read = book._history()
    if read is None:
        return "book_unverifiable"
    trials = {row[0]: row for row in read[0]}
    owned, firsts = set(), []
    for run in runs:
        try:
            ended = json.loads(run[9])
        except (ValueError, RecursionError):
            return "book_inconsistent"
        if type(ended) is not list or len(ended) != 5 or run[7] in owned or run[7].split(":", 1)[0] != run[3] or run[4] not in (0, 1):
            return "book_inconsistent"  # also a run of one kind whose trial is booked under another
        owned.add(run[7])
        row = trials.get(run[7])
        if ended[0] == REFUSED:
            if row is not None or ended[2:] != [0, 0, 0]:
                return "book_inconsistent"
            continue  # refused with no trial: it took nothing, and not the first start either
        # state, reason and use as the trial's row has them; the hands booked as the row has them; the hands done
        # no more than those booked (a trial stopped before its first hand is booked its budget: 0 done, 3 booked)
        # and, for a trial stopped at its hand limit, exactly its budget of hands.
        if row is None or [row[1], row[2], row[6], row[5]] != [ended[0], ended[1], ended[3], ended[4]]:
            return "book_inconsistent"
        if type(ended[2]) is not int or not 0 <= ended[2] <= row[5] or (ended[1] == "hand_limit" and ended[2] != row[4]):
            return "book_inconsistent"
        if run[4]:
            firsts.append((FIRST_TRIAL, run[7], run[1], run[2], run[0]))
    if set(trials) - owned:
        return "book_inconsistent"
    tails = _tails(db)  # what each cleared run cost outside its trial: one number a run, and none for a run that is none
    if tails is None or set(tails) != {run[0] for run in runs}:
        return "book_inconsistent"
    if any(held and not (run == waiting and held == _SETTLED) for run, (_, held) in tails.items()):
        return "halted"  # a run whose cost after its trial was held and never settled: what it used is not known
    # The first small trial, both ways: every first run that was opened has the one mark, and the mark is of such a run.
    if len(firsts) > 1 or [tuple(mark) for mark in read[1]] != firsts:
        return "book_inconsistent"
    return _calls_amiss(db, runs, trials)


def _used(book, kind):
    """(milliseconds charged to this kind, by the other kinds' trials, hands of all, this kind's outside its trials),
    or None when any is not known. What a kind is charged is its trials and what its runs cost outside them."""
    read = book._history()
    if read is None:
        return None
    mine = [row for row in read[0] if row[0].startswith(kind + ":")]
    if any(":" not in row[0] or row[0].split(":", 1)[0] not in SHARES for row in read[0]):
        return None  # a trial of no kind: whose share it took is not known
    own, every = book.charged(mine), book.charged(read[0])
    runs, tails = _runs(book._db), _tails(book._db)
    if own is None or every is None or runs is None or tails is None:
        return None
    begun = _begun_unsettled(book._db, runs, {row[0] for row in read[0]})
    if begun is None:
        return None
    outside = sum(tails.get(run[0], (0, 0))[0] for run in runs if run[3] == kind) + begun.get(kind, 0)
    return own[0] + outside, every[0] - own[0], every[1], outside


class _Kept:
    """A reader whose first reading was taken, and judged, at the door. That one is given out once; after it the
    reader reads afresh. The last pair of numbers it gave is kept, so that what comes after the trial can be measured.

    Where the cost starts and what has been seen are two things (review 8136035430): `high` is the highest
    reading the meter has shown this entry, whoever asked. A meter that then shows less, in either of its two
    numbers, has gone back. That reading is still passed on as it is - whoever measures by it can then keep what
    the other number shows (review 8136256436) - but the meter is `broken`: after it there is no reading at all,
    also when it comes back up, and the entry writes the fact into the book."""

    def __init__(self, read, first, shown=None):
        self._raw, self._first, self.last = read, [first], first
        self.high, self.broken, self.floor = (first if type(first) is tuple else None), False, None
        self.since = self.high  # where a rise is reckoned from: the first reading, or what a settled run left
        self.shown = shown  # a clock: the latest it has shown, which is not where the time starts

    def _read(self):
        if self.broken:
            raise OSError("the meter went back")
        if self.floor is not None and self.high is not None:
            # What the book says by now counts as seen (review 8137424150): a stop noted there by anyone, or a
            # higher reading kept there, is this meter's step back as well. The book is asked first and the
            # meter after it (review 8137667827): what was kept there had been read before this reading is taken.
            kept = self.floor()
            if kept is None:
                self.broken = True
                raise OSError("the book is stopped, or cannot say what its meter has shown")
            self.high = (max(kept[0], self.high[0]), max(kept[1], self.high[1]))
        got = self._raw()
        if self.shown is not None and _finite(got):
            if got < self.shown:
                self.broken = True
                raise OSError("the clock went back")
            self.shown = got
        if self.high is not None and type(got) is tuple and len(got) == 2:
            # Each count for itself (review 8160918635): one that is no number, or one no book could hold, is
            # not the highest shown - and does not take the other's rise with it, nor what was shown before.
            # Nor is one that rose by more than a run can be charged (review 8161661525): what `charge_after` would
            # not book must not stand here in place of what it would.
            # - reckoned from where it would be charged from, not from the highest so far (review 8162225121).
            sound = tuple(_finite(x) and _storable((x,)) and x - since <= _MOST_AFTER for x, since in zip(got, self.since))
            self.broken = self.broken or any(ok and x < high for x, high, ok in zip(got, self.high, sound))
            self.high = tuple(max(x, high) if ok else high for x, high, ok in zip(got, self.high, sound))
        return got

    def __call__(self):
        if self._first:
            return self._first.pop()
        got = self._read()
        if type(got) is type(self.last):
            self.last = got
        return got


def taken(book, plan, name):
    """Whether the book already has a run of this plan's id or a trial of this name: the code the entry would
    refuse with, or None. It reads and writes nothing else; the entry looks again, under its lock, when it starts."""
    try:
        book._db.execute(_RUN)
        runs = _runs(book._db)
        trials = book._history()
    except sqlite3.Error:
        return "book_unverifiable"
    if runs is None or trials is None:
        return "book_unverifiable"
    trial_id = f"{plan.kind}:{name}"
    if any(row[0] == plan.run_id for row in runs):
        return "run_started_before"
    if any(row[7] == trial_id for row in runs) or any(line[0] == trial_id for line in trials[0]):
        return "trial_exists"
    return None


def precheck(plan, book, name, budget, supervisor):
    """Why this run cannot be started whatever the book holds, or None: the plan, the name, the book's file, the
    supervisor's labels and the budget as it was asked. Nothing is read from the book and nothing is written."""
    if code := _plan_error(plan):
        return code
    if type(name) is not str or not _NAME.fullmatch(name):
        return "bad_name"
    if os.path.realpath(getattr(book, "_path", "")) != os.path.realpath(plan.book_path):
        return "book_mismatch"
    if tuple(getattr(supervisor, key, None) for key in ("task", "version", "run_id")) != (plan.task, plan.version, plan.run_id):
        return "version_mismatch"
    if type(budget) is not Budget or any(type(x) is not int or x < 1 for x in (budget.cpu_seconds, budget.hands)):
        return "bad_budget"
    if budget.cpu_seconds <= RESERVE_SECONDS:
        return "bad_budget"  # nothing would be left for the trial once the end of the run is provided for
    if budget.cpu_seconds > CPU_LIMIT_SECONDS or budget.hands > HAND_LIMIT or budget.cores != CORES or type(budget.cores) is not int:
        return "over_limit"  # the limits hold for the run as it was asked, not for what is left after the reserve
    return None


def run_t0(plan, book, name, budget, roles, step, *, supervisor=None, with_free=(), **more) -> Record:
    """One measured run of `plan`, booked as `<kind>:<name>` in `book`. See the module."""
    seen, real = {}, getattr(book, "_db", None)
    exact = _Exact(real) if real is not None else None
    try:
        if exact is not None:
            book._db = exact
        found = _run_t0(plan, book, name, budget, roles, step, seen, supervisor, with_free, more)
    finally:
        # A meter that went back is written into the book, with the highest reading it had shown, whatever became
        # of the run: until someone has settled what that means, no entry of any kind starts anything on this book.
        meter = seen.get("meter")
        noted = None
        if meter is not None and meter.broken and not seen.get("noted"):
            try:
                book._db.execute(_ODD)
                noted = _change(book, ("INSERT INTO anomaly (run_id, own, children) VALUES (?, ?, ?)",
                                       (str(getattr(plan, "run_id", "")), float(meter.high[0]), float(meter.high[1]))),
                                ("SELECT 1 FROM anomaly LIMIT 1", ()))
            except (sqlite3.Error, TypeError, ValueError, AttributeError):
                noted = False
        if exact is not None and book._db is exact:
            book._db = real
    if noted is not None:
        return replace(found, halted=True, kind_left_ms=None, stopped=True if noted else found.stopped)
    return found


_GUARD_KEYWORDS = ("meter", "clock", "cores", "chunk")  # what a caller may set of the guard's; the rest the entry sets


def _run_t0(plan, book, name, budget, roles, step, seen, supervisor, with_free, more) -> Record:
    from .book_judgment import stops

    trial_id = f"{getattr(plan, 'kind', '')}:{name}"
    more = dict(more)

    def refused(code, halted=False, left=None):
        return Record(plan, trial_id, Outcome(REFUSED, code), halted, left)

    # The outer start (ruling 8139008778): before anything else - the checks, the lock, the look at the book -
    # this process notes where its own processor count and the clock stand, by readings of its own that are not
    # the book's ordered meter (`outer_meter`, `outer_clock`). They say only from where this run is charged and
    # timed; they are held against nothing, written nowhere, and dropped when the entry is turned away.
    # A caller that gives its own `meter` gives the outer one of the same source with it; without one the start
    # cannot be told and the run is refused (reviews 8139405389, 8140177142): no run is charged from its first
    # reading under the lock. The clock given is also the outer clock unless another is.
    # A caller that has looked at the book before it came here - a rehearsal that asks first whether its runs can
    # be - took the two readings before that look and hands them over as `outer_start`: they are taken once
    # (review 8139980842), and judged here like readings of this entry's own. Either the readers or the readings:
    # an entry given neither a valid start nor a way to one starts nothing.
    outer_meter = more.pop("outer_meter", None if "meter" in more else process_meter)
    outer_clock = more.pop("outer_clock", more.get("clock", time.monotonic))
    handed = more.pop("outer_start", None)
    # CASH-04C: the records of use beside the book (`ledger_audit.Earlier`), fixed here once. With them, the
    # registration below holds the book against them in its own transaction. None: no records are bound - a
    # made-up book that is known to have none.
    # They are read once, and after the outer start is taken (review 8155651642): what reading them costs is
    # this run's, like every other question asked before its first permit.
    history = more.pop("history", None)
    shown = more.pop("outer_seen", None)
    # A caller that stopped the book with a mark of its own (`hold_open`) between two runs of one measurement
    # names it here (review 8160918635): the mark is taken away by this entry, in the transaction that takes the
    # waiting run over and registers this one - gone with the registration, or there. No moment between the two
    # in which the book is open to another run.
    releasing = more.pop("releasing", None)
    if releasing is not None and (type(releasing) is not str or not releasing):
        return refused("bad_keyword")
    reserve = more.pop("with_reserve_ms", 0)  # CASH-06: judged below, with `with_free`
    # CASH-06 (review 8175893470): what the caller holds this run to, asked once more under the registration's own
    # lock - a callable that gives None, or the code this run is refused with: nothing registered, nothing started.
    held = more.pop("with_held", None)
    # Review of c274492: what must stand at the very moment a hand is let go - a callable like that one, which the guard, and
    # whoever really lets it go, asks after the last look at a clock. It looks at nothing but what is in memory.
    bound = more.pop("with_bound", None)
    # CASH-10C (review of 717257a): what the caller rests this run on, asked under the same lock before anything of the
    # book is changed - a callable like that one.
    base = more.pop("with_base", None)
    # `with_settled` (CASH-10C, review 8293711602) is asked last in the transaction that settles the run, and may write there what stops the book:
    # what the caller found while the run was on is in the book with the run's own end. Not true: the run stays held.
    settled = more.pop("with_settled", None)
    # What is left is the guard's, and only what a caller may set of it: a keyword that is none of these - one
    # misspelt, or one the entry sets itself - is known now, before anything is claimed or registered, and not
    # when the guard is called under a run that is already in the book (review 8141967673).
    if any(type(key) is not str or key not in _GUARD_KEYWORDS for key in more):
        return refused("bad_keyword")
    if not callable(outer_meter) or not callable(outer_clock):
        return refused("quota_unknown")
    if handed is None:
        outer = _reading(outer_meter), _tick(outer_clock)
    elif type(handed) is tuple and len(handed) == 2:
        outer = _reading(lambda: handed[0]), _tick(lambda: handed[1])
    else:
        return refused("quota_unknown")
    if history is not None:
        try:
            history = tuple(history)
        except Exception:  # noqa: BLE001 - records that cannot be read through are none
            return refused("bad_history")
    # A caller that hands over a start it reckoned back from later readings hands those over too, as they were
    # read (`outer_seen`, review 8141967673): the start says from where the run is charged; what was seen since is
    # a floor the first readings under the lock are held against, each of processor, children and clock for
    # itself - a reckoned start must not hide a meter or a clock that has gone back since it was read.
    floor = None
    if shown is not None:
        if handed is None or type(shown) is not tuple or len(shown) != 2:
            return refused("quota_unknown")
        floor = _reading(lambda: shown[0]), _tick(lambda: shown[1])
        if None in floor or None in outer or not _storable(floor[0]) or outer[1] > floor[1] or outer[0][0] > floor[0][0] or outer[0][1] > floor[0][1]:
            return refused("quota_unknown")
    if code := _plan_error(plan):
        return refused(code)
    if None in outer:
        return refused("quota_unknown")  # before the checks, the claim and the first start: nothing is read of the book's meter
    if not callable(step):  # known before anything is claimed or registered: a step that cannot be called runs nothing
        return refused("bad_step")
    # What is to stay free is fixed and judged before the lock is taken (review 8135500423).
    if type(with_free) not in (tuple, list) or any(
            type(pair) not in (tuple, list) or len(pair) != 2 or any(type(x) is not str for x in pair) for pair in with_free):
        return refused("bad_with_free")
    with_free = tuple(tuple(pair) for pair in with_free)
    # CASH-06 (review 8174635870): what the runs that are to follow are to have left of this run's share once this
    # one has its own - their frozen limits, in milliseconds. Held under the lock, with their names.
    if type(reserve) is not int or reserve < 0 or (reserve and not with_free):
        return refused("bad_with_reserve")
    if held is not None and not callable(held):
        return refused("bad_with_held")
    if base is not None and not callable(base):
        return refused("bad_with_base")
    if settled is not None and not callable(settled):
        return refused("bad_with_settled")
    if bound is not None and not callable(bound):
        return refused("bad_with_bound")
    if code := precheck(plan, book, name, budget, supervisor):
        return refused(code)
    note = {"seq": None, "held": False, "above": False, "sound": False}

    def amiss():
        """Whether the rows are not what the guard and the entry leave (CASH-11A), where that was not asked yet. Some of it is told by the
        highest reading alone: raised over it, by a refusal, it would be out of sight and the next entry would be let by. So it is not
        raised: the note stands, with what the meter has shown, until somebody has looked into it."""
        return not note["sound"] and bool(stops(book))

    def back(code, halted=False, left=None):
        try:
            if db.in_transaction:
                db.execute("ROLLBACK")
        except sqlite3.Error:
            halted = True
        # The rolling back has brought this entry's note back. Unless the reading under the lock failed or went
        # back, or a run has left more than the highest there is, the note has done its work and is taken out again - whatever else the refusal is about; if it
        # cannot be, it stands.
        # What the meter has shown this entry is not lost with the refusal: it goes into the book as the note
        # goes out, in one transaction, and whoever comes next is held against it.
        try:
            odd = note["held"] and amiss()
            if odd:
                _change(book, ("UPDATE anomaly SET own = max(own, ?), children = max(children, ?) WHERE seq = ?", (*(float(x) for x in meter.high), note["seq"])))
            kept = note["held"] and not odd and not note["above"] and not db.strayed and _change(book, ("DELETE FROM anomaly WHERE seq = ?", (note["seq"],)),
                                            (_RAISE, tuple(float(x) for x in meter.high)))
        except (sqlite3.Error, OverflowError, TypeError, ValueError):
            kept = False
        if note["held"] and not kept:
            halted = True
        return refused(code, halted, left)

    db = book._db
    # The claim and the first reading are two steps (ruling 8139405389, after reviews 8136641248, 8138015175,
    # 8138399911, 8138646088, 8139008778).
    #
    # 1. The claim. Under the book's write lock the entry looks whether a run there has not settled or a note
    #    stands - then it is turned away, having read neither meter nor clock and written nothing. Else it puts
    #    its note into the book, with the highest reading the book has, and commits. The note is found again
    #    before anything is read. If it is not there, the entry is refused: no reading, no group, nothing begun.
    #    From here on the note is in the book, and whoever comes sees it and is turned away without a reading.
    #    Nothing that fails or is interrupted after this takes it out: it goes only in a transaction that has
    #    also put into the book what the meter has shown - the registration of the run, or a refusal that is
    #    sure of its readings.
    # 2. The first reading, again under the write lock: the note must still be this entry's and alone; the
    #    reading is held against the highest in the book, each number for itself. Behind it, the meter has gone
    #    back: the note says so, with the highest of both, and stays. Then the clock; if that fails, the reading
    #    goes into the book as its highest and the note out, together or not at all.
    # Every reading that is written into a book is so taken under its lock: they are in one order, and each is
    # held against all before it. The first reading stands as it was - one that failed or said nothing is not
    # made good by asking again (review 8133670177).
    def free():
        try:
            if db.in_transaction:
                db.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return not db.in_transaction

    def placed():
        try:
            return db.execute("SELECT seq, run_id FROM anomaly").fetchall() == [(note["seq"], plan.run_id)]
        except sqlite3.Error:
            return False

    def sealed(code):
        """Refused with the note left where it is: the book takes no entry until it has been looked into."""
        free()
        return refused(code, True)

    def settle(pair):
        """In the transaction that is open: `pair` as the book's highest and the note out - both seen there before
        the commit, and after it. True when so; else nothing of it is done and the note stands."""
        pair = (float(pair[0]), float(pair[1]))
        try:
            raised = not note["above"] and not amiss() and _raised(db, pair)
            db.execute("DELETE FROM anomaly WHERE seq = ?", (note["seq"],))
            top = _top(db)  # (again: what put the note out may have cost it)
            if not raised or top is None or top[0] < pair[0] or top[1] < pair[1] or db.execute("SELECT count(*) FROM anomaly").fetchall() != [(0,)]:
                raise sqlite3.Error
            db.execute("COMMIT")
        except sqlite3.Error:
            free()
            try:  # the note stands; if it can be said there, it says what was read
                db.execute("UPDATE anomaly SET own = max(own, ?), children = max(children, ?) WHERE seq = ?", (*pair, note["seq"]))
            except sqlite3.Error:
                pass
            free()
            return False
        try:
            got = _top(db)
            return (not db.in_transaction and got is not None and got[0] >= pair[0] and got[1] >= pair[1]
                    and db.execute("SELECT count(*) FROM anomaly").fetchall() == [(0,)])
        except sqlite3.Error:
            return False

    try:
        for table in (_RUN, _TAIL, _OVER, _ODD):
            db.execute(table)
        _keep_highest(db)
        if db.in_transaction:
            return refused("book_unverifiable", True)
        db.execute("BEGIN IMMEDIATE")
        runs, tails = _runs(db), _tails(db)
        if runs is None or tails is None:
            return back("book_unverifiable", True)
        if any(run[8] != _CLEARED and not (run[8] == _ENDED and tails.get(run[0], (0, 0))[1] == _SETTLED) for run in runs):
            return back("halted", True)  # told as a stop; nothing of this refusal is in the book
        if db.execute("SELECT count(*) FROM anomaly").fetchall() != [(0,)]:
            return back("halted", True)  # a meter went back on this book, or an entry never finished its check
        top = _top(db)
        if top is None:
            return back("book_unverifiable", True)
        made = db.execute("INSERT INTO anomaly (run_id, own, children) VALUES (?, ?, ?)", (plan.run_id, *top))
        if made.rowcount != 1:
            return back("book_unverifiable", True)
        note["seq"] = made.lastrowid
        db.execute("COMMIT")
    except sqlite3.Error:
        return back("book_unverifiable", True)  # the claim is not in the book: nothing was read
    except BaseException:
        free()
        raise
    if db.in_transaction or not placed():
        free()
        return refused("book_unverifiable", True)  # as above
    try:
        db.execute("BEGIN IMMEDIATE")
        left = _left(db)
        top = _shown_by(db, left)
        if not placed() or top is None:
            return sealed("book_unverifiable")
        if left is None:  # not known to be within the highest: nothing is read, so that nothing is lost with the note, nor raised
            free()
            _change(book, ("DELETE FROM anomaly WHERE seq = ?", (note["seq"],)))
            return refused("book_unverifiable", True)
        # Known from here on: whatever this entry is turned away for, its note stays, and the highest is not put over what was left.
        note["above"] = _above(left, top)
        first = _reading(more.get("meter", process_meter))
        if first is None or not _storable(first):
            # Nothing is known of the meter by this: the note goes out as it came in, or stays.
            return refused("quota_unknown", not settle(top))  # no group, no permit, no trial opened, the first start not taken
        low = top if floor is None else (max(top[0], float(floor[0][0])), max(top[1], float(floor[0][1])))
        # And behind this entry's own outer reading of the same meter (review 8149406490): a step back like any
        # other - the note stands with the highest of each count, and the book takes no entry until it is looked into.
        low = (max(low[0], float(outer[0][0])), max(low[1], float(outer[0][1])))
        if first[0] < low[0] or first[1] < low[1]:  # behind the book, or behind what the caller saw of this meter
            try:
                db.execute("UPDATE anomaly SET own = ?, children = ? WHERE seq = ?",
                           (max(float(first[0]), low[0]), max(float(first[1]), low[1]), note["seq"]))
                db.execute("COMMIT")
            except sqlite3.Error:
                pass  # then the note stands as it was put: with the highest the book had
            free()
            return Record(plan, trial_id, Outcome(REFUSED, "meter_went_back"), True, None, stopped=True if placed() else None)
        try:
            ticked = _tick(more.get("clock", time.monotonic))
        except BaseException:
            settle(first)
            raise
        # Where the run is charged and timed from: the outer start, which must lie before the first readings - a
        # start that cannot be so placed is none, and nothing begins (the reading taken is kept all the same).
        if ticked is None or outer[1] > ticked or outer[0][0] > first[0] or outer[0][1] > first[1] \
                or (floor is not None and floor[1] > ticked):  # the clock behind what the caller saw of it
            return refused("quota_unknown", not settle(first))
        started = outer
        if db.execute("UPDATE anomaly SET own = ?, children = ? WHERE seq = ?",
                      (float(first[0]), float(first[1]), note["seq"])).rowcount != 1:
            return sealed("book_unverifiable")
        db.execute("COMMIT")
        if db.in_transaction or not placed():
            return sealed("book_unverifiable")
    except sqlite3.Error:
        return sealed("book_unverifiable")
    except BaseException:
        free()  # the lock is let go; the note is committed and stands
        raise
    meter = more["meter"] = _Kept(more.get("meter", process_meter), first)
    # The clock is timed from the outer start and held against what it has shown since (review 8139405389): one
    # that then shows less has gone back, and there is no time by it any more.
    clock = more["clock"] = _Kept(more.get("clock", time.monotonic), started[1], ticked)
    seen["meter"] = meter
    note["held"] = True

    # The last look at the book, the search for an earlier run or trial of these names, the kind's remainder and
    # the registration are one write transaction: what the registration rests on cannot change under it
    # (review 8133289675 - another connection that gets in first is seen here, whole).
    try:
        db.execute(_RUN)
        db.execute(_TAIL)
        db.execute(_OVER)
        db.execute(_ODD)
        if db.in_transaction:
            return refused("book_unverifiable", True)
        db.execute("BEGIN IMMEDIATE")
        if not db.in_transaction:
            return refused("book_unverifiable", True)
        runs, tails, left = _runs(db), _tails(db), _left(db)
        if runs is None or tails is None or left is None:
            return back("book_unverifiable", True)
        # A closing that is not confirmed stops the book here, under the lock, before the run that waits is taken
        # over and before this one is registered (review 8160330965) - with or without records bound: found only
        # when the trial is opened, it had cleared the one and left the other pending.
        if book.unconfirmed(db) != ([] if releasing is None else [releasing]):
            return back("settle_unconfirmed", True)
        # A run that settled and stayed held is taken over here, under the lock and together with this run's
        # registration: at most one, whole and consistent - ended, held as settled, its last reading beside it -
        # and by a the meter that left that reading. From that reading on, this run measures.
        waiting = [run for run in runs if run[8] == _ENDED and tails.get(run[0], (0, 0))[1] == _SETTLED]
        if set(left) != {run[0] for run in waiting} or len(waiting) > 1:
            return back("halted", True)
        # Only the run registered last may wait (review 8155651642): one that waits behind a later run was passed
        # over, and what the later one measured from is not known. Seen here, before anything of the hand-over is
        # changed - the book is left as it is, for whoever settles it, and takes no run.
        if waiting and waiting[0][0] != runs[-1][0]:
            return back(_contradiction(book, runs, waiting[0][0]) or "halted", True)
        # The mark is taken away only by the run it names, for the run it names, left as it names it (review
        # 8161661525): a text that matches is no leave to clear another run's unconfirmed closing.
        if releasing is not None and not _paired(releasing, plan, trial_id, waiting, left):
            return back("settle_unconfirmed", True)
        # The whole of what the caller has confirmed of this book, while nobody else can write and nothing of it has been
        # taken over yet (review of 717257a): the sum of the kind, the reading and the limit that are taken away below.
        if base is not None:
            try:
                why = base()
            except Exception:  # noqa: BLE001 - what cannot be asked is not known to stand
                why = "base_unknown"
            if why is not None:
                return back(why if type(why) is str and why else "base_unknown")
        # Every row and every line of a call there is, held to what the guard and the entry leave (CASH-11A): with or without records
        # bound, here where nobody else can write, before the meter is read for it or anything is taken over. Once a run, and never in
        # one. A book that is torn is told by its own word first; one left above its highest is turned away below, and its note stands.
        if not (note["above"] or _above(left, _shown_by(db, left) or (0.0, 0.0))):
            if found := stops(book):
                return back(_contradiction(book, runs, waiting[0][0] if waiting else None) or found[0][0], True)
            note["sound"] = True
        # The meter is read here, under the lock, and must be behind neither this entry's reading at the door nor
        # the reading a settled run left - each of its two numbers for itself. What it shows here is kept: no
        # later reading may be behind it either.
        door = first
        if waiting and meter.since is not None:
            meter.since = tuple(min(mine, theirs) for mine, theirs in zip(meter.since, left[waiting[0][0]][0]))
        if db.execute("SELECT seq FROM anomaly").fetchall() != [(note["seq"],)]:
            return back("halted", True)
        note["held"] = False  # from here until the reading has held, the note stands whatever happens
        locked = _reading(meter._read, door)
        top = _shown_by(db, left)
        if locked is not None and (top is None or not _storable(locked)):
            return back("quota_unknown", True)  # the note stands: the book cannot say, or cannot hold, what was shown
        behind = locked is not None and (locked[0] < top[0] or locked[1] < top[1])  # behind what an earlier entry was shown
        above = note["above"] or top is not None and _above(left, top)  # (the run that waits may have been charged since the door)
        if locked is None or behind or above:
            if not (meter.broken or behind or above):
                return back("quota_unknown", True)  # what the meter shows is not known
            seen["noted"] = True  # it is in the book already; what follows only adds the reading to it
            try:
                high = tuple(max(float(one) for one in counts) for counts in zip(meter.high, top or (0.0, 0.0), *(left[run[0]][0] for run in waiting)))
                db.execute("UPDATE anomaly SET own = ?, children = ? WHERE seq = ?", (*high, note["seq"]))
                db.execute("COMMIT")
            except (sqlite3.Error, OverflowError, TypeError, ValueError):
                pass
            back("meter_went_back", True)
            return Record(plan, trial_id, Outcome(REFUSED, "meter_went_back" if meter.broken or behind else "book_inconsistent"), True, None,
                          stopped=True if placed() else None)
        if not _raised(db, (float(locked[0]), float(locked[1]))):
            return back("book_unverifiable", True)
        if db.execute("DELETE FROM anomaly WHERE seq = ?", (note["seq"],)).rowcount != 1:
            return back("book_unverifiable", True)
        note["held"] = True
        began_at, passed = (), []  # where this run begins, if at one's reading; each run taken over, with its rows as they are to be by then
        for run in waiting:
            run_id, (theirs, their_limit) = run[0], left[run[0]]
            if locked[0] < theirs[0] or locked[1] < theirs[1]:
                return back("handover_unmeasured", True)  # another meter: what was spent in between is not known
            # What was spent between that reading and this entry's door is measured once. A run of the same kind
            # takes it into its own measure - its budget, the kind's share - by starting at the reading left.
            # (This entry's door may be the older of the two - the other run may have come and gone since - and
            # then, too, this run measures from where that one stopped, not twice over its time.)
            # A run of another kind may not: that would move a cost from one kind's share to another's. It is
            # added to the settled run's own cost, and this run starts at its own door; and the settled run is
            # judged again, with that, against its own budget and its own kind's share.
            same = run[3] == plan.kind
            begin = theirs if same else tuple(max(mine, other) for mine, other in zip(started[0], theirs))
            gap = _ms(begin[0], theirs[0]) + _ms(begin[1], theirs[1])  # the children's time too (review 8148416051)
            rows = _standing(db, run_id, run[7], _BASE)
            if None in (rows.run, rows.trial, rows.tail, rows.left) or (len(rows.run), len(rows.tail)) != (1, 1):
                return back("book_unverifiable", True)
            taken_over = (db.execute("UPDATE tail SET ms = ms + ?, held = 0 WHERE run_id = ? AND held = ?", (gap, run_id, _SETTLED)).rowcount,
                          db.execute("UPDATE run SET state = ? WHERE run_id = ? AND state = ?", (_CLEARED, run_id, _ENDED)).rowcount,
                          db.execute("DELETE FROM handover WHERE run_id = ?", (run_id,)).rowcount)
            if taken_over != (1, 1, 1):
                return back("halted", True)
            if same:
                # Where this run starts is written down with its registration: cut off before its trial is in
                # the book, what the meter was shown to have reached since is known to be its kind's.
                db.execute(_BEGUN)
                began_at = ((float(begin[0]), float(begin[1])),)
                if db.execute("INSERT INTO begun VALUES (?, ?, ?)", (plan.run_id, float(begin[0]), float(begin[1]))).rowcount != 1:
                    return back("halted", True)
            gone_over = False
            if gap:
                theirs_used = _used(book, run[3])
                if theirs_used is None:
                    return back("quota_unknown", True)
                gone_over = json.loads(run[9])[3] + tails[run_id][0] + gap > their_limit or theirs_used[0] > SHARES[run[3]] * 1000
                if gone_over and db.execute("UPDATE tail SET over = 1 WHERE run_id = ?", (run_id,)).rowcount != 1:
                    return back("halted", True)
            (ms, over, _), = rows.tail
            passed.append((run_id, run[7], replace(_taken_over(rows), tail=((ms + gap, int(over or gone_over), 0),))))
            started = (begin, started[1])
        under_lock = locked
        runs = _runs(db)
        if runs is None:
            return back("book_unverifiable", True)
        if any(row[8] != _CLEARED for row in runs):
            return back("halted", True)
        if code := _contradiction(book, runs):
            return back(code, True)  # not a balance to start anything on
        if any(row[0] == plan.run_id for row in runs):
            return back("run_started_before")  # whatever its name, kind or flag: a run is started once
        if any(row[7] == trial_id for row in runs):
            return back("trial_exists")  # known before anything is registered or opened; other runs are not touched
        # Runs that are to follow this one (`with_free`: their run ids and trial ids) must be free now, under the
        # same lock, or this one does not start: what is known to be refused later is not begun.
        # Nor may any of their names be one of this run's or of each other's (review 8157444699): this run, once
        # registered, would have taken it.
        names = [plan.run_id, trial_id, *(one for pair in with_free for one in pair)]
        if len(set(names)) != len(names):
            return back("later_names_cross")
        if with_free:
            # The first of runs that go together (review 8174635870): the book this connection is on is the file the
            # plan's path names now - the one the runs to follow will be registered in.
            try:
                there = os.stat(plan.book_path)
                same_file = type(book._file) is tuple and book._file == (there.st_dev, there.st_ino)
            except Exception:  # noqa: BLE001
                same_file = False
            if not same_file:
                return back("book_mismatch")
        for later_run, later_trial in with_free:
            if any(row[0] == later_run for row in runs):
                return back("later_run_started_before")
            if any(row[7] == later_trial for row in runs) or book.trials() is None or any(
                    line[0] == later_trial for line in book.trials()):
                return back("later_trial_exists")
        used = _used(book, plan.kind)
        if used is None:
            return back("quota_unknown", True)
        own, others_ms, every_hands, outside = used
        share = SHARES[plan.kind] * 1000
        if own + budget.cpu_seconds * 1000 > share:
            return back("share_exhausted", False, share - own)
        if own + budget.cpu_seconds * 1000 + reserve > share:
            return back("later_share_short", False, share - own)  # this run could go; those to follow it could not
        if releasing is not None and (db.execute("DELETE FROM unconfirmed WHERE trial_id = ?", (releasing,)).rowcount != 1
                                      or book.unconfirmed(db) != []):
            return back("settle_unconfirmed", True)  # rolled back: the mark is there
        if history is not None:
            # Once more, here: the book as it stands under this lock against the records - the order of its
            # runs, what each is, the names that are taken, the first start, and what is left of this kind's
            # share with what was used beside the book (review 8153982617). The look before the entry was no
            # leave to start.
            from .ledger_audit import registration_error

            if found := registration_error(plan, book, name, budget, history, with_free, reserve):
                return back(*found)
        row = (plan.run_id, plan.task, plan.version, plan.kind, int(plan.first), json.dumps(plan.depends_on),
               json.dumps(plan.inputs), trial_id, _PENDING, "")
        if db.execute("INSERT INTO run VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row).rowcount != 1 or row not in (_runs(db) or []):
            return back("run_unregistered", True)
        # ... and with it all that was written under this lock, as it was meant (review 8272): one row changed each time is not that.
        if _top(db) != tuple(max(float(one), other) for one, other in zip(locked, top)) or any(
                not _same(_standing(db, run_id, trial, _BASE), rows, _BASE) for run_id, trial, rows in passed) or (
                began_at and repr(_standing(db, plan.run_id, trial_id, ("begun",)).begun) != repr(began_at)):
            return back("book_unverifiable", True)
        # Last before the row stands (reviews 8176299883, 8212551610): after every reading taken and every record
        # read under this lock, the row's own too - what the caller holds this run to may have changed at any of
        # them. The run is registered by the next line, and by nothing before it: refused here, no row was there.
        if held is not None:
            try:
                why = held()
            except Exception:  # noqa: BLE001 - what cannot be asked is not known to hold
                why = "held_unknown"
            if why is not None:
                return back(why if type(why) is str and why else "held_unknown")
        db.execute("COMMIT")
    except sqlite3.Error:
        return back("run_unregistered", True)  # nothing starts; if the row is there after all, it stops what follows
    except BaseException:
        back("interrupted")  # the transaction this entry opened is not left open
        raise
    note["held"] = False  # registered: the note went out with the registration

    def floor():
        try:
            if db.execute("SELECT count(*) FROM anomaly").fetchall() != [(0,)]:
                return None
        except sqlite3.Error:
            return None
        return _top(db)

    # From here to the settling, every reading of the meter is held against the book as it then is as well.
    meter.floor = floor
    if db.in_transaction:
        return back("run_unregistered", True)
    if row not in (_elsewhere(book)[0] or []):
        return refused("run_unregistered", True)
    # `run_trial` holds the sum of all trials against one allowance: given what the other kinds have
    # used plus this kind's share, that is this kind's trials against this kind's share - no more, and
    # nothing of another's.
    # What this kind's runs cost outside their trials comes off its share before the guard sees it.
    allowance = Allowance(others_ms // 1000 + 1 + SHARES[plan.kind] - -(-outside // 1000), every_hands + _HANDS)
    entry = run_first_trial if plan.first else run_trial
    # The trial is given the budget less the reserve: permits stop that much before the run's limit, so that the
    # settling and the clearing that follow have room inside it. The run as a whole is held to the whole budget.
    within = replace(budget, cpu_seconds=budget.cpu_seconds - RESERVE_SECONDS)
    # Once more before anything is opened: the meter must not be behind what it showed under the lock. A run that
    # is registered and finds it so stays as it is - registered, not begun - and the book takes no more.
    check = _reading(meter._read, under_lock)
    if check is None:
        return Record(plan, trial_id, Outcome(REFUSED, "meter_went_back" if meter.broken else "quota_unknown"), True, None, stopped=True)
    # The guard is given where the cost starts, and after that reads for itself: what `cores` and the opening of
    # the trial cost is in its first own reading, before any group (review 8136438798).
    # What the meter has shown since - under the lock, and just now - goes with it as `seen`: a first reading
    # behind that is a step back at once, and what lay before it is kept (review 8136641248).
    meter._first, meter.last = [started[0]], started[0]
    more["seen"] = lambda: meter.high
    if held is not None:
        more["held"] = held  # ... and after every reading the guard takes for a hand (review 8176299883)
    if bound is not None:
        more["bound"] = bound
    outcome = entry(book, trial_id, within, roles, allowance, step, supervisor=supervisor, **more)  # an exception leaves it pending
    after = _used(book, plan.kind)
    read = book._history()  # one reading: the trial's row, and the hands booked, are taken from it or from nothing
    rows = None if read is None else [line for line in read[0] if line[0] == trial_id]
    if rows is None:
        known = False
    elif outcome.status == REFUSED:
        known = rows == []  # refused before anything was opened: there is nothing of it in the book
    else:
        known = len(rows) == 1 and (rows[0][1], rows[0][2], rows[0][6]) == (outcome.status, outcome.code, outcome.cpu_ms)
    if not known or after is None or outcome.code in _HALTING or book.unconfirmed() != []:
        return Record(plan, trial_id, outcome, True, None)  # pending as it is: nothing is written that was not read
    ended = json.dumps([outcome.status, outcome.code, outcome.hands, outcome.cpu_ms, rows[0][5] if rows else 0])
    # First the end is written and read back by a second connection, with the trials as they are here.
    # Only then is the run cleared. A clearing whose answer is lost clears a run that was read back whole.
    if not _write(book, "UPDATE run SET state = ?, ended = ? WHERE run_id = ? AND state = ?",
                  (_ENDED, ended, plan.run_id, _PENDING), (*row[:8], _ENDED, ended)):
        return Record(plan, trial_id, outcome, True, None)
    # What this process spent after the trial's last reading - the settling, the reading back, the writing of the
    # end and its confirmation, and the writing of this very measure - is charged to the run. A trial that was
    # refused had no reading of its own: all of the run since the door is outside it.
    #
    # The run does not release itself (see the module): it holds what is left of its budget, writes its measure
    # until a reading after the writing shows no more, marks itself settled with that reading beside it, and
    # stays held for the next entry to take over. Whatever cannot be read, written or read back on the way
    # leaves the run held and not settled: the book is stopped.
    since = started[0] if outcome.status == REFUSED else meter.last
    limit = budget.cpu_seconds * 1000

    def stop():
        # Held, or ended and not held: never settled. What is held is no less than what the meter is known to
        # have shown since the trial - also when it then went back, or could not be read again.
        known = max(limit - outcome.cpu_ms, _ms(meter.high[0], since[0]) + _ms(max(meter.high[1], since[1]), since[1]), 0)
        if not _change(book, ("INSERT INTO tail VALUES (?, ?, 0, 1)", (plan.run_id, known))):
            _change(book, ("UPDATE tail SET ms = max(ms, ?) WHERE run_id = ? AND held = 1", (known, plan.run_id)))
        return Record(plan, trial_id, outcome, True, None, stopped=True)
    now, wall = _reading(meter._read, since), _tick(clock._read, clock.last)
    if now is None or wall is None:
        return stop()
    # Own time and the children's (review 8148416051): no group's reading covers what a child used after the
    # trial's last reading, so none of it is taken to be counted elsewhere.
    held = max(limit - outcome.cpu_ms, _ms(now[0], since[0]) + _ms(now[1], since[1]), 0)
    if not _change(book, ("INSERT INTO tail VALUES (?, ?, 0, 1)", (plan.run_id, held))):
        return stop()

    def over_at(used, wall):
        # the whole run as measured against the whole budget, by processor and by clock, and against the kind's share
        return outcome.cpu_ms + used > limit or (wall - started[1]) * 1000 > limit or after[0] + used > share

    written = None
    for _ in range(_ROUNDS):
        now, wall = _reading(meter._read, now), _tick(clock._read, wall)
        if now is None or wall is None:
            return stop()
        tail = _ms(now[0], since[0]) + _ms(now[1], since[1])
        over = over_at(tail, wall)
        if (tail, over) == written:
            break  # read after the writing, and nothing has moved: the book holds the last reading
        if not _change(book, ("UPDATE tail SET ms = ?, over = ? WHERE run_id = ? AND held = 1", (tail, int(over), plan.run_id))):
            return stop()
        written = (tail, over)
    else:
        return stop()  # every writing cost more again: no last reading was ever in the book
    left = (float(now[0]), float(now[1]))
    done = _change(book, ("UPDATE tail SET held = ? WHERE run_id = ? AND held = ? AND ms = ?", (_SETTLED, plan.run_id, _HELD, tail)),
                   ("INSERT INTO handover VALUES (?, ?, ?, ?)", (plan.run_id, *left, limit)), (_RAISE, left),
                   ("SELECT 1 FROM tail JOIN handover USING (run_id) WHERE run_id = ? AND (ms, over, held, own, children, limit_ms) = (?, ?, ?, ?, ?, ?)",
                    (plan.run_id, tail, int(over), _SETTLED, *left, limit)), *(() if settled is None else ((_STOP, lambda db: settled(db, plan.run_id)),)))
    if not done:  # perhaps it was made and the answer lost: one look, by another connection, at all three together
        runs, tails, readings = _released(book)
        if None in (runs, tails, readings) or (*row[:8], _ENDED, ended) not in runs or tails.get(plan.run_id) != (
                tail, _SETTLED) or readings.get(plan.run_id) != (now, limit):
            # Told as a stop, it must be one in the book too: the mark is taken back, if that can be written.
            # If that cannot be written either, this call has confirmed nothing - and says so: the book may hold the
            # run settled, whole, and then the next entry, which checks all of it and the meter, may take it over.
            back_out = _change(book, ("UPDATE tail SET held = ? WHERE run_id = ? AND held = ?", (_HELD, plan.run_id, _SETTLED)),
                               ("DELETE FROM handover WHERE run_id = ?", (plan.run_id,)))
            return replace(stop(), stopped=True if back_out else None)
    # The rows as this call wrote them, for whoever is to hold the book to them later (`Accounts`). Of a trial that
    # ended by itself or at its limit the hands are the ones that were done, whatever the reading above found.
    trial = () if outcome.status == REFUSED else (
        (trial_id, outcome.status, outcome.code, within.cpu_seconds, within.hands, outcome.hands if _ended_whole(outcome) else rows[0][5], outcome.cpu_ms),)
    account = Account(((*row[:8], _ENDED, ended),), trial, ((tail, int(over), _SETTLED),), ((*left, limit),), began_at,
                      ((FIRST_TRIAL, trial_id, plan.task, plan.version, plan.run_id),) if plan.first and trial else (), (), own, left)
    return Record(plan, trial_id, outcome, False, share - after[0] - tail, tail, over, account=account)
