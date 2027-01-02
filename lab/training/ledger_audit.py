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
from .book_rows import _ENDED, _HELD, _PENDING, _SETTLED, _SHA, _top
from .t0_entry import (
    SHARES,
    Plan,
    _contradiction,
    _left,
    _ms,
    _plan_error,
    _runs,
    _tails,
    _used,
    precheck,
)
from .trial_guard import _OPEN, _UNKNOWN, _UNTOLD, COMPLETED, FAILED, STOPPED, _reading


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


def _share(trial):
    return trial.split(":", 1)[0]


def _each(db, table, columns):
    """The rows of a table, each for itself: one that cannot be read does not take the others with it, nor one value of it the rest - that is None."""
    try:
        numbers = [number for number, in db.execute(f"SELECT rowid FROM {table}").fetchall()]
    except sqlite3.Error:
        return
    for number in numbers:
        try:
            yield from db.execute(f"SELECT {', '.join(columns)} FROM {table} WHERE rowid = ?", (number,)).fetchall()
        except sqlite3.Error:
            yield tuple(_value(db, table, column, number) for column in columns)


def _value(db, table, column, number):
    try:
        return db.execute(f"SELECT {column} FROM {table} WHERE rowid = ?", (number,)).fetchall()[0][0]
    except (sqlite3.Error, IndexError):
        return None


# what reckoning with a value that is none of its kind, or a row that is not there, can raise
_AMISS = (sqlite3.Error, TypeError, ValueError, ArithmeticError, LookupError, RecursionError)


class _Certain:
    """What is certain to have been used by the runs of a book that is not to be gone by, whatever of it cannot be read (review
    8306994050): each row for itself, and each use once, though up to four say it - the trial's row, the run's, the lines of its calls
    and a record. So the trials are first given to the runs, one to one (`_paired`), and of each run that is taken which two of them say. Where
    the trial's row and the run's say two sums, it is the one that the meter's readings and the lines bear out (`_borne_out`), and where they bear
    out neither, or both, no more than the less of the two is certain (review 8310543213).

    Of a trial that was closed with a use its row says that use. Of any other it says what the guard measured: that books the whole budget
    for one it does not know to be over where it measured less (`trial_guard`, `closed`), so a sum that is that budget may be what was
    kept for it and is taken for no measure, and one past it is one - as is any that is no whole seconds, which every budget is. Where the row is not there, or says nothing, the run's own
    says what it was closed with. Nothing that is only held, or kept, is counted."""

    def __init__(self, book):
        db, counted, closed = book._db, book_judgment.counted, (COMPLETED, STOPPED, FAILED)
        self.rows, self.runs, self.ended, said_of, self.lines, self.named, self.tails, begun, booked, self.left = {}, {}, {}, {}, {}, {}, {}, {}, {}, set()
        good, shut, opened, clear = set(), set(), set(), True  # the trials whose row says how they stand and what was used; and whether every row says what it is to say
        for trial, state, code, budget, ms, hands in _each(db, "trial", ("trial_id", "state", "code", "budget_cpu_seconds", "cpu_ms", "hands")):
            if type(trial) is str:
                told = counted(ms) and (code not in _UNTOLD or (ms != budget * 1000 if counted(budget) else ms % 1000 > 0))  # (what is kept for one not known to be over is its budget)
                known = counted(ms) and (state in closed and told or counted(budget) and ms > budget * 1000 or ms % 1000 > 0)
                self.rows[trial] = max(self.rows.get(trial, 0), ms if known else 0)
                booked.setdefault(trial, set()).add(ms if told else None)
                good |= {trial} if state in (*closed, _OPEN, _UNKNOWN) and counted(ms) else set()
                shut |= {trial} if state in closed else set()
                clear = clear and counted(ms) and counted(hands) and type(state) is type(code) is str and (state in closed) <= (code not in _UNTOLD)
                opened |= {trial} if state == _OPEN else set()
        for run, kind, trial, state, ended in _each(db, "run", ("run_id", "kind", "trial_id", "state", "ended")):
            if type(run) is str and type(trial) is str:
                self.runs[run] = (run, None, None, kind, None, None, None, trial, state)
                try:
                    said = json.loads(ended)
                    if said[0] in closed and counted(said[3]) and (said[1] not in _UNTOLD or said[3] % 1000 > 0):
                        self.ended[run], said_of[run] = said[3], said
                except (ValueError, TypeError, IndexError, KeyError, RecursionError):
                    pass
        calls = {}
        for run, chunk, trial, line in _each(db, "call", ("run_id", "chunk", "trial_id", "line")):
            said = book_judgment.line_of(run, chunk, line) if type(line) is str else None
            clear = clear and said is not None and (said["run_id"], said["chunk"]) == (run, chunk)
            if type(run) is str and type(trial) is str:
                # a line says itself which call of which run it is: written under another, or twice, it is still that one
                run, chunk = _whose(said, run, chunk, self.runs)
                self.named.setdefault(run, []).append(trial)
                if said is not None and counted(said["cpu_us"]):
                    calls[run, chunk] = max(calls.get((run, chunk), 0), said["cpu_us"])
        for (run, _), us in calls.items():
            self.lines[run] = self.lines.get(run, 0) + us
        for run, ms, held in _each(db, "tail", ("run_id", "ms", "held")):
            self.left |= {run} if type(run) is str else set()
            # (any other mark does not say that it was spent; nor is this one of a run nobody has cleared: it is another's, under its name)
            if type(run) is str and counted(ms) and (held == _SETTLED or held == 0 and self.runs.get(run, ("",))[-1] not in (_PENDING, _ENDED)):
                self.tails[run] = max(self.tails.get(run, 0), ms)
        for run, own, children in _each(db, "begun", ("run_id", "own", "children")):
            if type(run) is str and _reading(lambda pair=(own, children): pair) is not None:
                begun[run] = tuple(map(max, begun.get(run, (0, 0)), (own, children)))
        (seen, spans), agreed = _by_the_meter(book), {}
        of = self._paired(booked)
        # a run whose own row is not there, and whose calls are of a trial that is another's: that one's row was given another name
        owner = {trial: run for run, (trial, _) in of.items()}
        self.same = {run: owner[trial] for run, trials in self.named.items() if run not in self.runs and run not in of for trial in trials[:1] if trial in owner}
        # ... or one that left no more than what it cost after its trial, where there is one run of which that is not there
        strays, without = self.left - set(self.runs) - set(self.named), {run for run, row in self.runs.items() if run not in self.left and row[8] != _PENDING}
        if len(strays) == len(without) == 1:
            self.same |= dict(zip(strays, without))
        self.kinds, self.uses, self.after, top, self.lone = {}, {}, {}, _top(db), {*self.runs, *self.named} - set(of) - set(self.same)
        for run in {*self.runs, *self.named} - set(self.same):
            trial, by_name = of.get(run, (None, False))
            row = self.runs.get(run)
            words = [*([_share(trial)] if by_name else []), *map(_share, self.named.get(run, ())), *([row[3], _share(row[7])] if row else [])]
            self.kinds[run] = next((word for word in words if type(word) is str and word in SHARES), None)
            mine = [run, *(other for other, its in self.same.items() if its == run)]
            said = [self.rows.get(trial, 0), sum(self.lines.get(one, 0) for one in mine) // 1000]
            # (not what another's trial came to)
            if run in self.ended and (trial is not None or row[7] not in self.rows):
                told = booked.get(trial, {None}) - {None}
                if not told:
                    said.append(self.ended[run])
                else:
                    clear = clear and told == {self.ended[run]}
                    if told != {self.ended[run]}:
                        told = self._borne_out(run, trial, said_of[run], {*told, self.ended[run]}, seen, spans) or {min(*told, self.ended[run])}
                    else:
                        said = []  # the two say the same, and a line that says more is not one that is borne out
                    said = [*said[1:], min(told)]
                    if trial in shut:
                        agreed[run] = min(told)
            if trial is None and row and row[8] == _PENDING and run in begun and top is not None:  # cut off: from where it began to the highest there was
                said.append(_since(begun[run], top))
            self.after[run] = sum(self.tails.get(one, 0) for one in mine)
            self.uses[run] = max(said)
        for run, most in _rests(seen, agreed).items():
            clear = clear and self.after[run] <= most
            self.after[run] = min(self.after[run], most)
        self.uses = {run: ms + self.after[run] for run, ms in self.uses.items()}
        self.orphans = {trial: ms for trial, ms in self.rows.items() if trial not in owner}
        # whether every row can be gone by, and all that names a run, a trial and a share names the same: only then is what the book is charged, a sum by names, of each use once
        # - and no more than was kept for a trial that is not over: not of one that its run says was closed
        self.agreed = clear and all(run in of and of[run][0] in shut for run in self.ended) and not any(row[8] != _PENDING and row[7] in opened for row in self.runs.values()) and not self.orphans and not strays and not without and set(self.named) <= set(self.runs) and all(
            row[3] == _share(row[7]) and set(self.named.get(run, ())) <= {row[7]} and of.get(run, (None if row[7] in self.rows else row[7], True)) == (row[7], True) for run, row in self.runs.items())

    def _borne_out(self, run, trial, said, sums, seen, spans):
        """The one of these sums that the run's readings, its lines and how it ended can all be of, or none."""
        row = None if seen is None else seen.trials.get(trial)
        if row is None or run not in seen.runs or run not in spans:
            return None
        lines = {chunk: line for chunk, (_, line, why) in seen.calls.get(run, {}).items() if line is not None and why is None}
        if sorted(lines) != list(range(1, len(seen.calls.get(run, {})) + 1)):
            return None
        try:
            found = {ms for ms in sums if not book_judgment._closing((trial, said[0], said[1], *row[3:6], ms), said[2], lines, spans[run])}
        except _AMISS:  # of a row that is amiss in more than this nothing more is asked
            return None
        return found if len(found) == 1 else None

    def _paired(self, booked):
        """{run: (its trial, whether either names the other)}: where what was written of them does not agree, by how much of it does - the run's row
        names the trial, its calls do, the two say the same use - then by what speaks against it, and at the last by the use alone. A trial is of one run, and a run has one."""
        pairs, by_use = [], {}
        for trial, all_said in booked.items():
            for ms in all_said:
                by_use.setdefault(ms, []).append(trial)
        for run in {**self.runs, **self.named}:
            row, calls = self.runs.get(run), self.named.get(run, ())
            for trial in dict.fromkeys([*([row[7]] if row else []), *calls, *(by_use.get(self.ended[run], ()) if self.ended.get(run) else ())]):
                if trial in self.rows:
                    told = (bool(row) and row[7] == trial, trial in calls)
                    alike = run in self.ended and self.ended[run] in booked[trial]
                    pairs.append((any(told), sum(told) + alike, alike or run not in self.ended, run in self.left, told[0], run, trial))
        found, taken = {}, set()
        for named, *_, run, trial in sorted(pairs, key=lambda one: one[:5], reverse=True):
            if run not in found and trial not in taken:
                found[run] = trial, named
                taken.add(trial)
        return found

    def used(self, kind, history):
        """... with what is on record: of a run of the book the more of the two, of another its own. A trial of which no run is known may be of a run of
        the book of which no trial is there, whatever share its name says, or of one on record: of it only what is more than all of that is certain."""
        uses, beside, others = dict(self.uses), 0, 0
        for name, said in _by_run(history).items():
            most, run = max(said, key=lambda one: one.cpu_ms), self.same.get(name, name)
            if most.kind == kind and not most.identified:
                beside += most.cpu_ms  # not known to be the book's: its own use
            elif most.kind == kind and run not in uses:
                others += most.cpu_ms  # the more that was said is still counted
            if run in uses:
                uses[run] = max([uses[run], *(one.cpu_ms for one in said if one.identified and one.kind == self.kinds[run])])
        lone = sum(uses[run] - self.after[run] for run in self.lone)
        orphans = sum(ms for trial, ms in self.orphans.items() if _share(trial) == kind)
        return sum(ms for run, ms in uses.items() if self.kinds[run] == kind) + beside + others + max(orphans - lone - others, 0)


def _by_the_meter(book):
    """(the book's rows as `book_judgment` has them, {run: (the least, the most) microseconds its trial used by the meter}, where the two readings it
    stands between are of it alone) - of a book that can be read; nothing of any other."""
    try:
        seen = book_judgment.read(book)
        if seen is None:
            return None, {}
        each, _, together = book_judgment._metered(seen, set(seen.runs), {})
        return seen, {**{runs[0]: (0, left) for runs, left in together if len(runs) == 1}, **each}
    except _AMISS:
        return None, {}


def _rests(seen, used):
    """{run: no more milliseconds than this are certain after its trial}, of the runs between two readings that leave no room for all that is
    booked after them: which of the sums is wrong is not known, so of each only what the others leave. `used`: {run: milliseconds of its trial}, where
    that is known; how often was booked is not written, and a microsecond each time is enough (`book_judgment._afterwards`)."""
    found = {}
    try:
        if seen is None or {word for *_, word in book_judgment.doubts(seen)} - {"more_than_measured", "over_not_marked"}:
            return {}  # (something else of it is amiss: a line, a reading)
        for runs, _, counts in book_judgment._stretches(seen):
            groups = [book_judgment._groups(run, seen)[1] for run in runs]
            if None in groups or any(run not in used or run not in seen.tails or seen.tails[run][2] == _HELD or book_judgment._kept_as_held(seen, run) for run in runs):
                continue
            tails, room = {run: seen.tails[run][0] for run in runs}, sum(counts) + sum(groups) - 1000 * sum(used[run] for run in runs)
            # (each trial's use was rounded up; and where there is no room for the trials alone, it is a reading or a line that is amiss)
            if room > -1000 * len(runs) and sum(tails.values()) >= room + 1000 * len(runs):
                left = max(-(-room // 1000), 0)
                found |= {run: max(left - sum(tails.values()) + tails[run], 0) for run in runs}
    except _AMISS:
        return {}
    return found


def _whose(said, run, chunk, runs):
    if said is None or type(said["run_id"]) is not str or (said["run_id"] not in runs and run in runs):
        return run, chunk
    return said["run_id"], said["chunk"] if book_judgment.counted(said["chunk"]) else chunk


def _since(began, top):
    try:
        return sum(_ms(max(high, was), was) for high, was in zip(top, began))
    except OverflowError:  # a number, and no reading of any meter
        return 0


def _by_run(history):
    found = {}
    for one in history:
        found.setdefault(one.run_id, []).append(one)
    return found


def audit(book, history, whole=True) -> Audit:
    """The shares as the book at hand and the records in `history` leave them. Reads only. `whole`: every row and every line of a call
    is held to what the guard and the entry leave too (`book_judgment`, CASH-11A) - where a run may be begun. Not where an entry asks in the
    midst of its own run: what it wrote it holds to that itself, row for row (`t0_entry.Accounts`), and that look is part of its cost."""
    stops, unknown = [], {kind: [] for kind in SHARES}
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
    db, waiting, trials, first_taken, torn, before = book._db, None, [], True, False, bool(stops)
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
        runs, torn = [], True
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
        if whole:  # (whatever tables it has: one that holds no run may hold what belongs to one, or one that cannot be read)
            stops.extend(book_judgment.stops(book))
    in_book = {run[0]: run for run in runs}
    booked = {kind: None if torn else _used(book, kind) if runs or trials else (0,) for kind in SHARES}
    beyond = False  # whether a record of a run of the book says another thing than the book
    for one in records.values():
        run = in_book.get(one.run_id)
        if run is None or not one.identified:
            if not one.complete:
                unknown[one.kind].append(one.run_id)
            continue
        try:
            ended = json.loads(run[9])
            total, failed = ended[3] + tails[run[0]][0], ended[0] == FAILED
        except (ValueError, TypeError, IndexError, KeyError, RecursionError):
            total, failed = None, None
        same = total is not None and bound.get(run[0]) == (one.task, one.version, one.kind, one.depends_on, one.inputs) \
            and failed is one.failed and (one.cpu_ms == total if one.complete else one.cpu_ms <= total)
        if not same:  # the book's run, said to be another, to have used another sum, or at least more than the book has
            stops.append(("history_conflict", one.run_id))
            beyond = True
        if not one.complete:
            unknown[one.kind].append(one.run_id)  # a name in the book does not make the rest of it known
    for kind in SHARES:
        if runs and booked[kind] is None:
            unknown[kind].append("")  # the book cannot say what this kind's runs used ...
            # ... which is no record that is short of it: this book is not to be gone by, for any share. Either its rows
            # are there, and one of them says that it is not known, or it cannot be read.
            stops.append(("use_in_doubt" if _readable(book) else "book_unverifiable", kind))
    # What is known to be used: what the book is charged, and the records that are of no run of it. Where something is amiss - then no run
    # may begin, and nothing waits for this look - what is certain is gone through row by row, and it is the more of the two,
    # if the first can be said and its names agree.
    beside = [one for one in records.values() if not (one.run_id in in_book and one.identified)]
    used = {kind: booked[kind][0] + sum(one.cpu_ms for one in beside if one.kind == kind) if booked[kind] is not None else 0 for kind in SHARES}
    if None in booked.values() or beyond or before or (whole and stops):
        certain = _Certain(book)
        used = {kind: max(certain.used(kind, history), used[kind] if certain.agreed else 0) for kind in SHARES}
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
