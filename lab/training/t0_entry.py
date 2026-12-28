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

A transaction cannot write down its own cost, so the end is booked in two
steps: all that is left of the run's budget is held against the run while
it is not yet cleared (a book left so takes no further run); then the run
is cleared at what was measured, plus the measured cost of the holding put
by for the clearing. Both meter and clock are read again after the
clearing: a clearing that cost more, or a clock gone past the limit, raises
the booking and marks the run; a reading that fails holds the run again and
stops the book. What is still in no book: that last raising, when there is
one, and the return - and a run the entry refuses before it is registered.

What the real thing still lacks (none of it is here): a host for
`CgroupSystem` (fork into the group, empty environment, no network, one
core, the channel); proof on the machine of those four; removal of a group's
directory.
"""

import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass, replace

from .trial_guard import (
    CORES,
    CPU_LIMIT_SECONDS,
    FIRST_TRIAL,
    HAND_LIMIT,
    REFUSED,
    Allowance,
    Budget,
    Outcome,
    _reading,
    _tick,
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
class Record:
    plan: Plan
    trial_id: str
    outcome: Outcome
    halted: bool  # the book takes no further run of any kind
    kind_left_ms: int | None  # what is left of the kind's share after this call; None when not known
    outside_ms: int | None = None  # what this process spent on the run outside its trial, once the run is cleared
    over: bool | None = None  # the run as a whole went over its budget or its kind's share: charged in full, and no success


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
RESERVE_SECONDS = 1  # of every run's budget, kept back from the trial for what the run costs after it


def _tails(db):
    """{run id: (milliseconds this process spent on the run outside its trial, whether that is still only held)},
    or None when it cannot be read whole."""
    try:
        rows = db.execute("SELECT run_id, ms, over, held FROM tail").fetchall()
    except sqlite3.Error:
        return None
    if any(type(run) is not str or type(ms) is not int or not 0 <= ms < 2**62 or type(over) is not int or over not in (0, 1)
           or type(held) is not int or held not in (0, 1) for run, ms, over, held in rows):
        return None
    return {run: (ms, held) for run, ms, _, held in rows}


def _change(book, *statements):
    """Statements that each change one row, in one transaction of their own. False when any did not, or it is not known."""
    db = book._db
    try:
        if db.in_transaction:
            return False
        db.execute("BEGIN IMMEDIATE")
        if not db.in_transaction or any(db.execute(sql, args).rowcount != 1 for sql, args in statements):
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


def _ms(later, earlier):
    return -(-round((later - earlier) * 1_000_000) // 1000)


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


def _contradiction(book, runs):
    """Why the runs and the trials of the book do not tell one story, or None when they do.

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
        except ValueError:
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
    if any(held for _, held in tails.values()):
        return "halted"  # a run whose cost after its trial was held and never settled: what it used is not known
    # The first small trial, both ways: every first run that was opened has the one mark, and the mark is of such a run.
    return None if len(firsts) <= 1 and [tuple(mark) for mark in read[1]] == firsts else "book_inconsistent"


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
    outside = sum(tails.get(run[0], (0, 0))[0] for run in runs if run[3] == kind)
    return own[0] + outside, every[0] - own[0], every[1], outside


class _Kept:
    """A reader whose first reading was taken, and judged, at the door. That one is given out once; after it the
    reader reads afresh. The last pair of numbers it gave is kept, so that what comes after the trial can be measured."""

    def __init__(self, read, first):
        self._read, self._first, self.last = read, [first], first

    def __call__(self):
        if self._first:
            return self._first.pop()
        got = self._read()
        if type(got) is type(self.last):
            self.last = got
        return got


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


def run_t0(plan, book, name, budget, roles, step, *, supervisor=None, **more) -> Record:
    """One measured run of `plan`, booked as `<kind>:<name>` in `book`. See the module."""
    trial_id = f"{getattr(plan, 'kind', '')}:{name}"
    # The checks below are part of the run: the trial's meter and clock start from readings taken here, before
    # any of them, so that what this process spends on them is charged with the rest. A reading that cannot be
    # taken is left to taken is no start at all.
    # The first reading stands as it was: one that failed or said nothing is not made good by asking again - that
    # would move the start past what was spent before it (review 8133670177). Nothing starts on it.
    more = dict(more)
    started = _reading(more.get("meter", process_meter)), _tick(more.get("clock", time.monotonic))
    meter = more["meter"] = _Kept(more.get("meter", process_meter), started[0])
    clock = more["clock"] = _Kept(more.get("clock", time.monotonic), started[1])

    def refused(code, halted=False, left=None):
        return Record(plan, trial_id, Outcome(REFUSED, code), halted, left)

    if code := _plan_error(plan):
        return refused(code)
    if None in started:
        return refused("quota_unknown")  # no group, no permit, no trial opened, and the first start not taken
    if code := precheck(plan, book, name, budget, supervisor):
        return refused(code)
    db = book._db

    def back(code, halted=False, left=None):
        try:
            if db.in_transaction:
                db.execute("ROLLBACK")
        except sqlite3.Error:
            halted = True
        return refused(code, halted, left)

    # The last look at the book, the search for an earlier run or trial of these names, the kind's remainder and
    # the registration are one write transaction: what the registration rests on cannot change under it
    # (review 8133289675 - another connection that gets in first is seen here, whole).
    try:
        db.execute(_RUN)
        db.execute(_TAIL)
        if db.in_transaction:
            return refused("book_unverifiable", True)
        db.execute("BEGIN IMMEDIATE")
        if not db.in_transaction:
            return refused("book_unverifiable", True)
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
        used = _used(book, plan.kind)
        if used is None:
            return back("quota_unknown", True)
        own, others_ms, every_hands, outside = used
        share = SHARES[plan.kind] * 1000
        if own + budget.cpu_seconds * 1000 > share:
            return back("share_exhausted", False, share - own)
        row = (plan.run_id, plan.task, plan.version, plan.kind, int(plan.first), json.dumps(plan.depends_on),
               json.dumps(plan.inputs), trial_id, _PENDING, "")
        if db.execute("INSERT INTO run VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row).rowcount != 1 or row not in (_runs(db) or []):
            return back("run_unregistered", True)
        db.execute("COMMIT")
    except sqlite3.Error:
        return back("run_unregistered", True)  # nothing starts; if the row is there after all, it stops what follows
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
    # end and its confirmation, and the clearing itself - is charged to the run. A trial that was refused had no
    # reading of its own: all of the run since the door is outside it.
    #
    # A transaction cannot hold its own cost. So the end is booked in two steps. First all that is left of the
    # run's budget is held against it - the most a lawful run can still cost - with the run not yet cleared: left
    # like that, by a failure or a lost answer, the book takes no further run. Then, with the cost of that first
    # transaction measured, the run is cleared at what was measured plus that much again for the clearing itself,
    # a like transaction. After it both are read once more: if the clearing cost more than was put by for it, or
    # the clock went past the limit meanwhile, the booking is raised and marked; if that cannot be read, the run
    # is held again, which stops the book. Any reading that fails on the way leaves the run uncleared.
    def stop():
        return Record(plan, trial_id, outcome, True, None)

    since = started[0] if outcome.status == REFUSED else meter.last
    limit = budget.cpu_seconds * 1000
    first, wall0 = _reading(meter._read, since), _tick(clock._read, clock.last)
    if first is None or wall0 is None:
        return stop()
    held = max(limit - outcome.cpu_ms, _ms(first[0], since[0]), 0)
    if not _change(book, ("INSERT INTO tail VALUES (?, ?, 0, 1)", (plan.run_id, held))):
        return stop()
    now, wall = _reading(meter._read, first), _tick(clock._read, wall0)
    if now is None or wall is None:
        return stop()
    put_by = _ms(now[0], first[0])  # what the holding cost, put by for the clearing
    tail = _ms(now[0], since[0]) + put_by

    def over_at(tail, wall):
        # the whole run against the whole budget, by processor and by clock, and against what the kind had left
        return outcome.cpu_ms + tail > limit or (wall - started[1]) * 1000 > limit or after[0] + tail > share

    over = over_at(tail, wall + (wall - wall0))
    if not _change(book, ("UPDATE tail SET ms = ?, over = ?, held = 0 WHERE run_id = ? AND held = 1", (tail, int(over), plan.run_id)),
                   ("UPDATE run SET state = ? WHERE run_id = ? AND state = ?", (_CLEARED, plan.run_id, _ENDED))):
        return stop()
    last, end = _reading(meter._read, now), _tick(clock._read, wall)
    if last is None or end is None:  # what the clearing cost is not known: held again, and the book stops
        _change(book, ("UPDATE tail SET held = 1 WHERE run_id = ?", (plan.run_id,)))
        return stop()
    late = _ms(last[0], now[0])
    if late > put_by or over_at(tail, end) != over:
        tail, over = tail + max(late - put_by, 0), over or over_at(tail + max(late - put_by, 0), end)
        if not _change(book, ("UPDATE tail SET ms = ?, over = ? WHERE run_id = ? AND held = 0", (tail, int(over), plan.run_id))):
            _change(book, ("UPDATE tail SET held = 1 WHERE run_id = ?", (plan.run_id,)))
            return stop()
    return Record(plan, trial_id, outcome, False, share - after[0] - tail, tail, over)
