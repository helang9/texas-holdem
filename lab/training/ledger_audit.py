"""CASH-04A: what the shares hold, told from the book and from what is on record elsewhere - before anything is started.

Issue #1, comments 8153211340 and 8153667372. Nothing here starts a run, measures one, or writes to a book - and
nothing here is a leave to start: an entry checks its share and its names again, in the transaction that registers
the run.

The 24 processor hours are three shares that do not lend to each other (`t0_entry.SHARES`: speed 2, cash 12, mtt
10). A share is used by the runs in the book - their trials, and what they cost outside them - and by whatever was
run before there was a book, or beside it: an `Earlier` record, taken from the project's own notes. `audit` puts
the two together, from one fixed reading of the records it is given:

  - a run that failed is counted like one that did not;
  - a record given twice, word for word, is counted once;
  - a record of a run that is in the book is the book's run only if it says what the book says of it: task, full
    version, dependencies, inputs, kind, whether it failed, and - when the record is complete - the same use,
    trial and what came after it together. Then it adds nothing. A record that says more than the book is a
    conflict, and the more is still counted;
  - a record that is not known to be of a named run at a named version (`identified` False: its version and its
    name are leads) is never taken for a run in the book, whatever the book calls one;
  - a record whose use is only partly known - one process's own time, with the children's or the whole not read -
    leaves its share's balance unknown (`left_ms[kind] is None`), and the least that is known is still counted. It
    is not made good by an empty book, by a run of the same name, nor by running the thing again;
  - two records of one run that differ, a record that contradicts the book, a run left in the book - registered
    and never ended, ended and never settled - a trial left open, a mark, a halt, a held account or a reading
    left that belongs to no run, a run whose dependencies or inputs cannot be read, a note of a meter that went
    back, a closing never confirmed, a book that does not tell one story, a row or a line of a call that is not what the
    guard and the entry leave (`calls_in_doubt`), a call whose exit or use is not made out (`use_in_doubt`), what the
    book's own runs of any share used not to be read: `stops`, with or without runs in the book, and no share has a
    balance - nothing may be started on this book until it has been looked into.

One run may wait: the last one, ended, its account settled and its reading left for the next entry to take over
(`waiting`). That is how every run leaves the book. Its balance stands as the book has it for now; the entry that
takes it over judges it again under its lock.

`entry_error` is the check before an entry: the plan's own (`t0_entry.precheck`), then that the plan's run and
its trial are not ones already on record or in the book, that the book is not stopped, and that its share is
known to hold the budget asked for. The records are not optional: an entry of the project is given `ON_RECORD`,
and an empty history is for a made-up book that is known to have none.
"""

import json
import sqlite3
from dataclasses import dataclass

from . import book_judgment
from .t0_entry import (
    _SHA,
    SHARES,
    Plan,
    _contradiction,
    _left,
    _plan_error,
    _runs,
    _tails,
    _used,
    precheck,
)
from .trial_guard import FAILED


@dataclass(frozen=True)
class Earlier:
    """One use of a share that is on record outside the book."""

    kind: str  # speed | cash | mtt
    task: str
    version: str  # the full commit it ran at
    run_id: str
    cpu_ms: int  # the least it is known to have used: every count that was read, summed
    complete: bool  # whether that is all of it: own time, children's and any group's, each read
    depends_on: tuple = ()
    inputs: tuple = ()
    failed: bool = False  # counted all the same
    source: str = ""  # where the record is: a comment, a file
    identified: bool = True  # whether version and run id are known to be this run's; else they are leads to it


@dataclass(frozen=True)
class Audit:
    used_ms: dict  # kind -> the least known to be used
    left_ms: dict  # kind -> what is left of its share, or None when that is not known
    stops: tuple  # (code, what) - why nothing may be started on this book at all
    unknown: dict  # kind -> the runs whose use is only partly known
    waiting: str | None = None  # the settled run the next entry takes over; its account is judged again there
    names: tuple = ()  # the run ids and trial ids that are taken, in the book and on record
    first_taken: bool = True  # the first small trial's one start is used, or cannot be told


def _bad(one):
    if type(one) is not Earlier or type(one.kind) is not str or one.kind not in SHARES:
        return True
    texts = (one.task, one.run_id, one.source, *(() if type(one.depends_on) is not tuple else one.depends_on),
             *(() if type(one.inputs) is not tuple else one.inputs))
    return (type(one.depends_on) is not tuple or type(one.inputs) is not tuple or any(type(x) is not str for x in texts)
            or not one.task or not one.run_id or type(one.version) is not str or not _SHA.fullmatch(one.version)
            or any(not _SHA.fullmatch(x) for x in one.depends_on) or type(one.cpu_ms) is not int or one.cpu_ms < 0
            or type(one.complete) is not bool or type(one.failed) is not bool or type(one.identified) is not bool)


def _readable(book):
    try:
        return book_judgment.read(book) is not None
    except Exception:  # noqa: BLE001
        return False


def _at_least(book, kind):
    """The milliseconds this kind is known to have been charged, where what it used is not known: its trials that say it, and of one that
    does not (`unknown`) what the lines of its calls say; and what its runs cost after them. 0 where the book cannot be read."""
    try:
        seen = book_judgment.read(book)
        least = 0
        for run in seen.runs.values() if seen is not None else ():
            if run[3] == kind:
                charged = book.charged([trial] if (trial := seen.trials.get(run[7])) else [])
                told = sum(said["cpu_us"] for _, said, _ in seen.calls.get(run[0], {}).values() if said is not None and book_judgment.counted(said["cpu_us"])) // 1000
                least += (told if charged is None else charged[0]) + seen.tails.get(run[0], (0,))[0]
        return least
    except Exception:  # noqa: BLE001 - what cannot be read says nothing
        return 0


def audit(book, history, whole=True) -> Audit:
    """The shares as the book at hand and the records in `history` leave them. Reads only. `whole`: every row and every line of a call
    is held to what the guard and the entry leave too (`book_judgment`, CASH-11A) - where a run may be begun. Not where an entry asks in the
    midst of its own run: what it wrote it holds to that itself, row for row (`t0_entry.Accounts`), and that look is part of its cost."""
    stops, used, unknown = [], dict.fromkeys(SHARES, 0), {kind: [] for kind in SHARES}
    try:
        history = tuple(history)  # read once: what is judged is what is counted
    except TypeError:
        history = (None,)
    if any(_bad(one) for one in history):
        stops.append(("bad_history", ""))
        history = tuple(one for one in history if not _bad(one))
    # the same record twice is one record; two that differ are of one run only if they say the same of it
    records = {}
    for one in dict.fromkeys(history):
        if one.run_id in records:
            stops.append(("history_conflict", one.run_id))
            if one.cpu_ms > records[one.run_id].cpu_ms:
                records[one.run_id] = one  # the more that was said is still counted
        else:
            records[one.run_id] = one
    db, waiting, trials, first_taken = book._db, None, [], True
    try:
        tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        notes = db.execute("SELECT count(*) FROM anomaly").fetchall()[0][0] if "anomaly" in tables else 0
        unconfirmed = db.execute("SELECT count(*) FROM unconfirmed").fetchall()[0][0] if "unconfirmed" in tables else 0
        trials = db.execute("SELECT trial_id, state FROM trial").fetchall() if "trial" in tables else []
        runs = _runs(db) if "run" in tables else []
        tails = _tails(db) if "tail" in tables else {}
        left = _left(db) if "handover" in tables else {}
    except sqlite3.Error:
        runs = None
    bound = {}
    if runs is None or tails is None or left is None:
        stops.append(("book_unverifiable", ""))
        runs = []
    else:
        # The one run that may wait: the last one registered, ended, settled, its reading left - and no other run
        # not cleared, no other reading left. A run before the last cannot wait for a run that came after it and
        # is cleared (review 8153982617). Anything else that is not cleared is a run left.
        open_runs = [run for run in runs if run[8] != "cleared"]
        if len(open_runs) == 1 and open_runs[0] is runs[-1] and open_runs[0][8] == "ended" \
                and tails.get(open_runs[0][0], (0, 0))[1] == 2 and set(left) == {open_runs[0][0]}:
            waiting = open_runs[0][0]
        else:
            stops.extend(("run_left", run[0]) for run in open_runs)
            if left:
                stops.append(("book_inconsistent", "handover"))  # a reading left by no run that waits
        if "tail" in tables:
            if code := _contradiction(book, runs, waiting):  # with or without runs: marks, halts, accounts of no run
                stops.append((code, ""))
        else:  # a book no entry has written to: it holds nothing, or it is not such a book
            try:
                marks = sum(db.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]
                            for table in ("once", "halt") if table in tables)
            except sqlite3.Error:
                marks = 1
            if runs or trials or marks:
                stops.append(("book_inconsistent", ""))
        if any(state == "open" for _, state in trials):
            stops.append(("trial_open", ""))
        for run in runs:
            try:
                bound[run[0]] = (run[1], run[2], run[3], book_judgment.texts(run[5]), book_judgment.texts(run[6]))
                # every row is held to what a plan is held to (review 8153982617): a task, a full version, full
                # commits it depended on, inputs that are named - with or without a record of it beside the book
                if _plan_error(Plan(run[3], run[1], run[2], run[0], "/", *bound[run[0]][3:], first=bool(run[4]), enabled=True)):
                    raise ValueError
            except (ValueError, TypeError, RecursionError):
                stops.append(("book_inconsistent", run[0]))  # what it was, depended on, was given: not readable, or not valid
        try:
            first_taken = "once" in tables and db.execute("SELECT count(*) FROM once").fetchall() != [(0,)]
        except sqlite3.Error:
            first_taken = True
        if notes:
            stops.append(("meter_went_back", ""))
        if unconfirmed:
            stops.append(("settle_unconfirmed", ""))
        if whole and not {"run", "call"}.isdisjoint(tables):
            stops.extend(book_judgment.stops(book))
    in_book = {run[0]: run for run in runs}
    for one in records.values():
        run = in_book.get(one.run_id)
        if run is None or not one.identified:
            used[one.kind] += one.cpu_ms  # not a run of the book's, or not known to be: its own use
            if not one.complete:
                unknown[one.kind].append(one.run_id)
            continue
        try:
            ended = json.loads(run[9])
            total, failed = ended[3] + tails[run[0]][0], ended[0] == FAILED
        except (ValueError, TypeError, IndexError, KeyError):
            total, failed = None, None
        same = total is not None and bound.get(run[0]) == (one.task, one.version, one.kind, one.depends_on, one.inputs) \
            and failed is one.failed and (one.cpu_ms == total if one.complete else one.cpu_ms <= total)
        if not same:  # the book's run, said to be another, to have used another sum, or at least more than the book has
            stops.append(("history_conflict", one.run_id))
        if one.kind in SHARES and one.cpu_ms > (total or 0) and (bound.get(run[0]) or (None,) * 3)[2] == one.kind:
            used[one.kind] += one.cpu_ms - (total or 0)  # what the record says beyond the book: the least known
        if not one.complete:
            unknown[one.kind].append(one.run_id)  # a name in the book does not make the rest of it known
    for kind in SHARES:
        if runs:
            booked = _used(book, kind)
            if booked is None:
                unknown[kind].append("")  # the book cannot say what this kind's runs used ...
                # ... which is no record that is short of it: this book is not to be gone by, for any share. Either its rows
                # are there, and one of them says that it is not known, or it cannot be read.
                stops.append(("use_in_doubt" if _readable(book) else "book_unverifiable", kind))
                used[kind] += _at_least(book, kind)
            else:
                used[kind] += booked[0]
    balance = {kind: None if stops or unknown[kind] else SHARES[kind] * 1000 - used[kind] for kind in SHARES}
    # every name that is taken: a run's, a trial's, and the trial a run was registered for - also one that was
    # refused and never opened (review 8153982617)
    names = tuple(dict.fromkeys([*records, *in_book, *(trial for trial, _ in trials), *(run[7] for run in runs)]))
    return Audit(used, balance, tuple(dict.fromkeys(stops)), {kind: tuple(runs_) for kind, runs_ in unknown.items()},
                 waiting, names, first_taken)


def registration_error(plan, book, name, budget, history, with_free=(), reserve_ms=0):
    """For `t0_entry.run_t0`, inside the transaction that registers the run: (code, whether the book is stopped)
    when the book as it stands there and the records do not let this run start, else None. The entry has judged the book whole by
    then, under the same lock, as it was before it took anything over (`book_judgment`): it is half handed over now. By then the entry has
    taken over the run that waited: none may wait still. `with_free`: the (run, trial) names of the runs that are
    to follow this one - held against the same records here, so that a run whose successor cannot be is not begun
    (review 8155651642)."""
    code = _judged(plan, book, name, budget, history, waiting=False, later=with_free, reserve_ms=reserve_ms, whole=False)
    return None if code is None else (code, code.startswith("halted:"))


def entry_error(plan, book, name, budget, supervisor, history):
    """Why this run may not be started as the book and the records stand, or None. Reads only; starts nothing, and
    is no leave to start: the entry checks share and names again as it registers the run."""
    if code := precheck(plan, book, name, budget, supervisor):
        return code
    return _judged(plan, book, name, budget, history, waiting=True)


def names_cross(plan, name, later):
    """Whether the names of a run and of those to follow it are not all different names (review 8157444699): run ids
    and trial names are held in the one set, so a later run called as this run's trial is, or the other way round,
    is a name taken - by this run, once it is registered. Told before it is."""
    names = [plan.run_id, f"{plan.kind}:{name}", *(one for pair in later for one in pair)]
    return len(set(names)) != len(names)


def names_error(plan, book, name, history):
    """Why a run of these names cannot be, by the book and the records, or None: the book stopped, or a name taken.
    Reads only; `history` is a tuple fixed by the caller."""
    found = audit(book, history)
    if found.stops:
        return "halted:" + found.stops[0][0]
    if plan.run_id in found.names:
        return "run_on_record"
    return "trial_on_record" if f"{plan.kind}:{name}" in found.names else None


def _judged(plan, book, name, budget, history, waiting, later=(), reserve_ms=0, whole=True):
    try:
        history = tuple(history)  # once, for the names and for the sums alike
    except TypeError:
        return "halted:bad_history"
    found = audit(book, history, whole)
    if found.waiting is not None and not waiting:
        return "halted:run_left"
    if found.stops:
        return "halted:" + found.stops[0][0]
    if plan.run_id in found.names:
        return "run_on_record"  # a run is run once: under this name one already was, in the book or beside it
    if f"{plan.kind}:{name}" in found.names:
        return "trial_on_record"
    if names_cross(plan, name, later):
        return "later_names_cross"
    for run_id, trial_id in later:
        if run_id in found.names:
            return "later_run_on_record"
        if trial_id in found.names:
            return "later_trial_on_record"
    if plan.first and found.first_taken:
        return "started_before"  # the first small trial is started once
    left = found.left_ms[plan.kind]
    if left is None:
        return "balance_unknown"
    if left < budget.cpu_seconds * 1000:
        return "share_exhausted"
    # CASH-06: the runs to follow this one have their frozen limits left too, by the book and the records beside it
    return "later_share_short" if left < budget.cpu_seconds * 1000 + reserve_ms else None


# What the project's own records show was run before the book, with what they do not show. Read off Issue #1 only;
# nothing was run again to fill a gap.
#   8129000724 / progress note 8127284703: one scratch script on 2026-12-27 timed `settle_run` against
#   `settle_rebuy_session` in the #50 working tree. Eight differences of `time.process_time()` sum to 64.82 s: this
#   process's own time inside the timed calls only. Dealing, imports and making the databases were outside them;
#   the script's whole processor time, its wall clock and any children's time were never read. It had no run id,
#   and whether the tree was byte for byte the commit named is not recorded: the commit and the label below are
#   leads to it, not its identity (review 8153667372) - no run in a book is this one for bearing them. It measured
#   speed, so it is the speed share's - and that share's balance is therefore not known.
ON_RECORD = (
    Earlier("speed", "settle_run against settle_rebuy_session, 2 to 16 hands", "05cf056f2cfe91f653e41173b50eae326d501ca6",
            "scratch-2026-12-27T18:52Z", 64820, False, source="Issue #1, comments 8129000724 and 8127284703", identified=False),
)
