"""CASH-04A: what the shares hold, told from the book and from what is on record elsewhere - before anything is started.

Issue #1, comment 8153211340. Nothing here starts a run, measures one, or writes to a book.

The 24 processor hours are three shares that do not lend to each other (`t0_entry.SHARES`: speed 2, cash 12, mtt
10). A share is used by the runs in the book - their trials, and what they cost outside them - and by whatever was
run before there was a book, or beside it: an `Earlier` record, taken from the project's own notes. `audit` puts
the two together:

  - a run that failed is counted like one that did not;
  - a record given twice, word for word, is counted once; a record of a run that is in the book is the book's
    run - it must say what the book says of it (task, full version, dependencies, inputs, kind), and adds nothing;
  - two records of one run that differ, a record that contradicts the book, a run left in the book that was never
    cleared, a note of a meter that went back, a book that does not tell one story: `stops`, and no share has a
    balance - nothing may be started on this book until it has been looked into;
  - a record whose use is only partly known - one process's own time, with the children's or the whole not read -
    leaves its share's balance unknown (`left_ms[kind] is None`), and the least that is known is still counted. It
    is not made good by an empty book, nor by running the thing again.

`entry_error` is the check before an entry: the plan's own (`t0_entry.precheck`), then that the plan's run is not
one already on record, that the book is not stopped, and that its share is known to hold the budget asked for.
"""

import json
import sqlite3
from dataclasses import dataclass

from .t0_entry import _SHA, SHARES, _contradiction, _runs, _tails, _used, precheck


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


@dataclass(frozen=True)
class Audit:
    used_ms: dict  # kind -> the least known to be used
    left_ms: dict  # kind -> what is left of its share, or None when that is not known
    stops: tuple  # (code, what) - why nothing may be started on this book at all
    unknown: dict  # kind -> the runs whose use is only partly known


def _bad(one):
    if type(one) is not Earlier or type(one.kind) is not str or one.kind not in SHARES:
        return True
    texts = (one.task, one.run_id, one.source, *(() if type(one.depends_on) is not tuple else one.depends_on),
             *(() if type(one.inputs) is not tuple else one.inputs))
    return (type(one.depends_on) is not tuple or type(one.inputs) is not tuple or any(type(x) is not str for x in texts)
            or not one.task or not one.run_id or type(one.version) is not str or not _SHA.fullmatch(one.version)
            or any(not _SHA.fullmatch(x) for x in one.depends_on) or type(one.cpu_ms) is not int or one.cpu_ms < 0
            or type(one.complete) is not bool or type(one.failed) is not bool)


def _bound(one):
    return (one.task, one.version, one.kind, one.depends_on, one.inputs)


def audit(book, history=()) -> Audit:
    """The shares as the book at hand and the records in `history` leave them. Reads only."""
    stops, used, unknown = [], dict.fromkeys(SHARES, 0), {kind: [] for kind in SHARES}
    try:
        history = tuple(history)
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
        else:
            records[one.run_id] = one
    db = book._db
    try:
        tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        notes = db.execute("SELECT count(*) FROM anomaly").fetchall()[0][0] if "anomaly" in tables else 0
        waiting = db.execute("SELECT count(*) FROM unconfirmed").fetchall()[0][0] if "unconfirmed" in tables else 0
    except sqlite3.Error:
        tables, notes, waiting = None, 0, 0
    runs = [] if tables is not None and "run" not in tables else None if tables is None else _runs(db)
    tails = {} if tables is not None and "tail" not in tables else None if tables is None else _tails(db)
    if runs is None or tails is None:
        stops.append(("book_unverifiable", ""))
        runs, tails = [], {}
    else:
        if runs and (code := _contradiction(book, runs)):
            stops.append((code, ""))
        if not runs and tables is not None and "trial" in tables and book.trials():
            stops.append(("book_inconsistent", ""))  # trials of no run: whose share they took is not told
        for run in runs:
            if run[8] != "cleared" and not (run[8] == "ended" and tails.get(run[0], (0, 0))[1] == 2):
                stops.append(("run_left", run[0]))  # registered, or ended and its account never settled
        if notes:
            stops.append(("meter_went_back", ""))
        if waiting:
            stops.append(("settle_unconfirmed", ""))
    in_book = {run[0]: run for run in runs}
    for one in records.values():
        run = in_book.get(one.run_id)
        if run is None:
            used[one.kind] += one.cpu_ms
            if not one.complete:
                unknown[one.kind].append(one.run_id)
            continue
        try:
            theirs = (run[1], run[2], run[3], tuple(json.loads(run[5])), tuple(json.loads(run[6])))
        except (ValueError, TypeError):
            theirs = None
        if theirs != _bound(one):
            stops.append(("history_conflict", one.run_id))  # the book's run, said to be another
    for kind in SHARES:
        if runs:
            booked = _used(book, kind)
            if booked is None:
                unknown[kind].append("")  # the book cannot say what this kind's runs used
            else:
                used[kind] += booked[0]
    left = {kind: None if stops or unknown[kind] else SHARES[kind] * 1000 - used[kind] for kind in SHARES}
    return Audit(used, left, tuple(dict.fromkeys(stops)), {kind: tuple(runs_) for kind, runs_ in unknown.items()})


def entry_error(plan, book, name, budget, supervisor, history=()):
    """Why this run may not be started as the book and the records stand, or None. Reads only; starts nothing."""
    if code := precheck(plan, book, name, budget, supervisor):
        return code
    found = audit(book, history)
    if found.stops:
        return "halted:" + found.stops[0][0]
    try:
        if any(one.run_id == plan.run_id for one in history):
            return "run_on_record"  # a run is run once: under this name one already was
    except Exception:  # noqa: BLE001
        return "halted:bad_history"
    left = found.left_ms[plan.kind]
    if left is None:
        return "balance_unknown"
    return "share_exhausted" if left < budget.cpu_seconds * 1000 else None


# What the project's own records show was run before the book, with what they do not show. Read off Issue #1 only;
# nothing was run again to fill a gap.
#   8129000724 / progress note 8127284703: one scratch script on 2026-12-27 timed `settle_run` against
#   `settle_rebuy_session` in the #50 working tree. Eight differences of `time.process_time()` sum to 64.82 s: this
#   process's own time inside the timed calls only. Dealing, imports and making the databases were outside them;
#   the script's whole processor time, its wall clock and any children's time were never read; no run id, and
#   whether the tree was byte for byte the commit named is not recorded. It measured speed, so it is the speed
#   share's - and that share's balance is therefore not known.
ON_RECORD = (
    Earlier("speed", "settle_run against settle_rebuy_session, 2 to 16 hands", "05cf056f2cfe91f653e41173b50eae326d501ca6",
            "scratch-2026-12-27T18:52Z", 64820, False, source="Issue #1, comments 8129000724 and 8127284703"),
)
