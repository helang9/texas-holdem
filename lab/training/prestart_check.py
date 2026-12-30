"""CASH-05D: the check before a start - what a run is, held item by item against the one list it was fixed in.

Issue #1, plan 8162722153 (4). Reads only. It starts nothing, books nothing, runs nothing again, and what it gives
back is not a leave to start: an entry checks its share and its names again, in the transaction that registers the
run (`ledger_audit`). A check that finds nothing in the way says so and no more.

`prestart` takes what one run is said to be from three places - the list it was fixed in (`Listed`), the plan the
entry would be given, and the supervisor made for it - with the book and the records beside the book, and holds
them against each other:

  task, run_id, version   one text in all three; the version a full commit. The run and its trial are names not
                          taken, in the book or on record - and the supervisor's system makes its groups under
                          this run's name (`system.run_id`): another's is a conflict, one that cannot be told a gap.
  depends_on, inputs      the plan's are the list's, each dependency a full commit.
  budget                  the plan's budget is the list's.
  isolation               what the supervisor's system says it lacks (`GroupSupervisor.missing`): process groups
                          of its own, a whole group's processor time, a kill that can be confirmed, one core, no
                          network, no credentials. Lacking any is a gap; so is a supervisor that cannot say.
  records                 the records given are a fixed tuple of well-made `Earlier`, and hold every record the
                          project has on file (`ledger_audit.ON_RECORD`). An empty history does not stand for
                          them: one left out is a gap AND is counted all the same - every sum below is of the
                          records given that are well made together with the file's (review 8172356987). A
                          record that is not well made is a gap, named in the evidence, not dropped in silence.
  share                   `ledger_audit.audit`'s own sums: a record given twice counted once, a run that failed
                          counted like one that did not, a use only partly known leaving its share's balance
                          unknown - a gap, with the least that is known - and the share holding the budget asked.
                          Calls this supervisor has on record are a use: booked only if the book or a record has
                          this very run - its kind, task, version, dependencies and inputs, known to be it - with
                          at least what the calls used. A name alone does not book them. Unbooked, the share's
                          balance is not known - a gap - and what they used at the least is in the evidence,
                          counted nowhere twice - and that share is shown no balance in the evidence either.
                          Records that could not be read to their end leave no share a balance; what was read of
                          them is still counted.
  book                    nothing in the book stops it: no run left, no trial open, no halt, no closing
                          unconfirmed, no two records of one run that differ. The first trial's one start not used.
                          The book is read as it stands committed in the file the plan names, on a connection of
                          this check's own, opened to read only, in one transaction for every item (review
                          8172709248): the caller's connection may hold a view from before another's commit - a
                          cursor not read to its end, a transaction begun - or a file since moved away. That
                          connection is not read from, committed, rolled back or stepped. A gap, each of them
                          (review 8173122495): a caller's book that is not known to be the very file the path
                          names now - the file it opened is held by device and inode from its opening, and a path
                          that has come to name another, either way round, is not it; a caller with a transaction
                          open, or anyone at all with writing in the file not yet finished; a file that has a
                          journal beside it, or a write-ahead log and no index of it - writing that is going on,
                          or that was broken off and would be undone by whoever next opens the file to write:
                          such a file is not opened here at all, by anything, and it and its journal are left
                          byte for byte (review 8173363720). So is a file with a log or an index beside it that
                          this process does not itself keep open (review 8173742649): the last to close such a
                          book writes its log back and clears it, the first to open one makes it a log and an
                          index. What lies beside a file is looked for beside the file the path really names,
                          links followed. A book nobody keeps open is read as a file that does not change - no
                          lock, no log, no index - and must not have changed meanwhile. Only where this process
                          keeps the book open, in the log's mode, is the file's write lock asked for, for an
                          instant, and given straight back with nothing written - a statement that writes and
                          has not been read to its end holds it. A file that cannot be
                          read, or that lacks one of a trial book's own tables or columns: such a file is not an
                          empty book, and no table is made for it.
  reclaimed               every call this supervisor has on record is a whole line as the supervisor writes them -
                          this run's labels, an end that is known, the group's time read and the least known of
                          it the same whole number, the wall time a whole number, the group confirmed gone - and
                          is of a run the book or a record knows. None yet is none against it.
  entry                   `ledger_audit.entry_error`, as the entry itself would be answered before it registers.

Each item is `held`, a `gap` (something is not known, or not there) or a `conflict` (two things that should be one
are two). `clear` is all of them held. `evidence` is what can be checked by someone else: the sums, the balances,
the names taken, what waits, what is lacking.

`made_up=True` is for a book and records that are made up, in tests: the file's records are then neither asked
for nor counted, and the answer says so (`Checked.made_up`) - it is no answer about the project, whatever it holds.
"""

import json
import os
import sqlite3
from dataclasses import dataclass
from urllib.parse import quote

from .group_supervisor import REQUIRED
from .ledger_audit import ON_RECORD, _bad, audit, entry_error
from .t0_entry import _SHA, SHARES, Plan, _runs, _tails
from .trial_guard import _KEPT, _LOOKS, _SHARED, Budget, TrialBook, _covers, _spans

ITEMS = ("task", "run_id", "version", "depends_on", "inputs", "budget", "isolation", "records", "share", "book", "reclaimed",
         "entry")
HELD, GAP, CONFLICT = "held", "gap", "conflict"
_ENDS = ("returned", "raised", "stopped")  # how a call may be known to have ended
# A trial book's own tables (`TrialBook`): (column, type, not null, place in the primary key)
_SHAPE = {
    "trial": [("trial_id", "TEXT", 1, 1), ("state", "TEXT", 1, 0), ("code", "TEXT", 1, 0), ("budget_cpu_seconds", "INTEGER", 1, 0),
              ("budget_hands", "INTEGER", 1, 0), ("hands", "INTEGER", 1, 0), ("cpu_ms", "INTEGER", 1, 0)],
    "once": [("name", "TEXT", 1, 1), ("trial_id", "TEXT", 1, 0), ("task", "TEXT", 1, 0), ("version", "TEXT", 1, 0),
             ("run_id", "TEXT", 1, 0)],
    "unconfirmed": [("trial_id", "TEXT", 1, 1)],
}
_LINE = {"task", "version", "run_id", "ended", "cpu_us", "least_cpu_us", "wall_us", "group_gone"}


@dataclass(frozen=True)
class Listed:
    """One run as the list it was fixed in has it."""

    kind: str
    task: str
    version: str
    run_id: str
    trial: str  # the trial's name in the book: "<kind>:<name>"
    depends_on: tuple = ()
    inputs: tuple = ()
    cpu_seconds: int = 0
    hands: int = 0
    first: bool = False


@dataclass(frozen=True)
class Checked:
    clear: bool  # every item held. Not a leave to start.
    items: tuple  # (item, held | gap | conflict, what) in the order of ITEMS
    gaps: tuple  # the items not held
    evidence: tuple  # (name, value) pairs of plain values
    made_up: bool = False  # the file's records were not held to: an answer about a made-up book, not about the project


def _text(value):
    return type(value) is str and bool(value) and value.isprintable() and len(value) <= 300


def _one(values, full=False):
    """One text said in every place: (state, what)."""
    if any(not _text(value) or (full and not _SHA.fullmatch(value)) for value in values):
        return GAP, "not_said"
    return (HELD, "") if len(set(values)) == 1 else (CONFLICT, "differs")


def _texts(value, full=False):
    return type(value) is tuple and all(_text(one) and (not full or _SHA.fullmatch(one)) for one in value)


def _line_error(line, labels):
    """Why a call's line is not a whole line of a call that ended, measured, with its group gone - or None."""
    if type(line) is not dict or set(line) != _LINE:
        return GAP, "bad_call_record"
    if (line["task"], line["version"], line["run_id"]) != labels:
        return CONFLICT, "another_run_s_call"
    figures = (line["cpu_us"], line["least_cpu_us"], line["wall_us"])
    if line["ended"] not in _ENDS or any(type(x) is not int or x < 0 for x in figures) or line["cpu_us"] != line["least_cpu_us"]:
        return GAP, "bad_call_record"  # an end not known, a reading that is none, a least that is not the reading
    return None if line["group_gone"] is True else (CONFLICT, "group_not_known_gone")


def _kept_open(file, index):
    """Whether a connection of this process keeps the book open in the log's mode: it holds, for as long as it
    does, a shared lock on the file's shared bytes and one on byte 128 of the index. Both must be seen in one look;
    a look that shows fewer is taken again, a few times (review 8204409884), and what no look shows is not known:
    False."""
    def shown(spans):
        return _covers(spans, (index.st_dev, index.st_ino), _KEPT) and _covers(spans, (file.st_dev, file.st_ino), _SHARED, _SHARED + 509)
    return any(shown(_spans("READ") or ()) for _ in range(_LOOKS))


def _opened(plan, book):
    """The plan's book as it stands committed in its file: (a book on a read-only connection of its own, inside one
    read transaction - or None; why what the caller holds cannot be taken for it - or None)."""
    path = plan.book_path
    if type(path) is not str or not os.path.isabs(path) or not os.path.isfile(path):
        return None, "book_unverifiable"
    doubt = None
    try:
        there = os.stat(path)
    except OSError:
        return None, "book_unverifiable"  # which file the path names is not known (review 8173914163)
    try:
        if os.path.realpath(getattr(book, "_path", "")) == os.path.realpath(path) and book._file is None and book._gap:
            doubt = book._gap  # this system cannot say which file it is: known of no other, and of none (review 8208344982)
        elif os.path.realpath(getattr(book, "_path", "")) != os.path.realpath(path) or type(book._file) is not tuple \
                or book._file != (there.st_dev, there.st_ino):
            doubt = "book_mismatch"  # another path, or the path's file is not the one the caller opened
        elif book._db.in_transaction is not False:
            doubt = "book_in_transaction"  # what the caller has begun, and may have written, is not in the file
    except Exception:  # noqa: BLE001
        doubt = "book_mismatch"
    # The file the path really names, links followed, and what lies beside THAT (review 8173742649).
    real = os.path.realpath(path)
    beside = lambda end: os.stat(real + end) if os.path.exists(real + end) else None
    try:
        journal, log, index, was = beside("-journal"), beside("-wal"), beside("-shm"), os.stat(real)
    except OSError:
        return None, "book_unverifiable"
    # A journal: someone is writing, or was and never finished. Whoever opens such a file to write - or only asks
    # for its write lock - plays the journal back, and so changes the file. It is not opened, by anything.
    if journal is not None and journal.st_size > 0:
        return None, "book_being_written"
    # A file with more names than one (review 8173914163): its journal, log and index lie beside whichever name it
    # was opened by, and beside this one there may be nothing - of a book that is used. No balance is told of it.
    if was.st_nlink != 1:
        return None, "book_has_other_names"
    # A log ahead of the file. It can be read without anything being written back or cleared only while someone
    # else keeps the book open: the last to close a book in this mode writes its log into it and takes the log
    # away, and the first to open one makes a log and an index for it. That someone is known here only when it is
    # this process, and by the locks a connection in this mode keeps for as long as it has the book open - a file
    # that is merely open is not a connection (review 8173914163). Otherwise: an index or a log with anything in
    # it is a book that this check cannot read without changing it, and it is left alone.
    live = index is not None and _kept_open(was, index)
    if not live and (index is not None or (log is not None and log.st_size > 0)):
        return None, "book_being_written"
    view = object.__new__(TrialBook)  # no table is made: nothing is written by looking
    view._path, view._file, view._gap, name = path, None, None, f"file:{quote(os.fsencode(real))}"
    try:
        # With nobody keeping it open: read as a file that does not change - no lock taken, no log or index made -
        # and held, below, not to have changed meanwhile.
        view._db = sqlite3.connect(name + ("?mode=ro" if live else "?mode=ro&immutable=1"), uri=True, isolation_level=None, timeout=0)
    except sqlite3.Error:
        return None, "book_unverifiable"
    try:
        view._db.execute("BEGIN")
        view._db.execute("SELECT count(*) FROM sqlite_master").fetchall()  # the one view everything below is read in
        if live:
            # Writing that is not finished - a statement that writes and was not read to its end - holds the write
            # lock and leaves nothing in any file. Asked for only here, where the one who keeps the book open keeps
            # this from being the last connection to close and the view above has read the log already; given
            # back at once; nothing written. (Without a log, such writing has a journal, and was found above.)
            probe = sqlite3.connect(name + "?mode=rw", uri=True, isolation_level=None, timeout=0)
            try:
                probe.execute("BEGIN IMMEDIATE")
                probe.execute("ROLLBACK")
            except sqlite3.Error:
                doubt = doubt or "book_being_written"
            finally:
                probe.close()
        shape = {table: [(row[1], row[2].upper(), row[3], row[5]) for row in view._db.execute(f"PRAGMA table_info({table})")]
                 for table in _SHAPE}
        now = os.stat(real)
        if shape != _SHAPE:
            raise sqlite3.DatabaseError  # not a trial book: not an empty one either
        if (now.st_dev, now.st_ino) != (there.st_dev, there.st_ino):
            doubt = "book_mismatch"  # changed about while it was opened
        if not live and ((now.st_size, now.st_mtime_ns) != (was.st_size, was.st_mtime_ns)
                         or any(os.path.exists(real + end) for end in ("-journal", "-wal", "-shm"))):
            raise sqlite3.DatabaseError  # written to while it was read as a file that does not change
    except (sqlite3.Error, OSError):
        view._db.close()
        return None, "book_unverifiable"
    return view, doubt


def _booked(view, history, plan, run_id):
    """What the book and the records say was used by the run of this name, when it is this plan's run: the most of
    them in milliseconds, or the reason the calls are not booked."""
    mine, found, other = (plan.kind, plan.task, plan.version, plan.depends_on, plan.inputs), [], False
    for one in history:
        if one.run_id == run_id:
            if one.identified and (one.kind, one.task, one.version, one.depends_on, one.inputs) == mine:
                found.append(one.cpu_ms)
            else:
                other = True
    try:
        runs, tails = _runs(view._db), _tails(view._db)
        for run in runs or ():
            if run[0] == run_id:
                if (run[3], run[1], run[2], tuple(json.loads(run[5])), tuple(json.loads(run[6]))) == mine:
                    found.append(json.loads(run[9])[3] + tails[run_id][0])
                else:
                    other = True
    except Exception:  # noqa: BLE001, S110 - no table of runs, or a row that cannot be read: no run of the book's books them
        pass
    if found:
        return max(found), None
    return None, "calls_of_another_run" if other else "calls_unaccounted"


def prestart(listed, plan, book, name, budget, supervisor, history, made_up=False) -> Checked:
    """See the module. Never raises for what it is given; reads the book and asks the supervisor's system what it
    lacks, and nothing else."""
    found, evidence = dict.fromkeys(ITEMS, (GAP, "not_checked")), []
    made_up = made_up is True
    if type(listed) is not Listed or type(plan) is not Plan:
        found = dict.fromkeys(ITEMS, (GAP, "bad_input"))
        return _checked(found, evidence, made_up)

    def said(key):
        try:
            return getattr(supervisor, key, None)
        except Exception:  # noqa: BLE001 - what cannot be read is not said
            return None

    found["task"] = _one((listed.task, plan.task, said("task")))
    found["run_id"] = _one((listed.run_id, plan.run_id, said("run_id")))
    found["version"] = _one((listed.version, plan.version, said("version")), full=True)
    trial = f"{plan.kind}:{name}" if _text(plan.kind) and _text(name) else None
    if found["run_id"][0] == HELD and (listed.kind != plan.kind or listed.trial != trial or listed.first is not plan.first):
        found["run_id"] = (CONFLICT, "another_trial")
    if found["run_id"][0] == HELD:  # the name the groups are really made under
        try:
            under = supervisor.system.run_id
        except Exception:  # noqa: BLE001
            under = None
        if not _text(under):
            found["run_id"] = (GAP, "system_not_told")
        elif under != plan.run_id:
            found["run_id"] = (CONFLICT, "system_of_another_run")
    for key, full in (("depends_on", True), ("inputs", False)):
        mine, theirs = getattr(plan, key), getattr(listed, key)
        found[key] = (GAP, "not_said") if not (_texts(mine, full) and _texts(theirs, full)) else \
            (HELD, "") if mine == theirs else (CONFLICT, "differs")
    whole = lambda value: type(value) is int and value > 0
    if type(budget) is not Budget or not (whole(budget.cpu_seconds) and whole(budget.hands) and whole(listed.cpu_seconds) and whole(listed.hands)):
        found["budget"] = (GAP, "not_said")
    else:
        found["budget"] = (HELD, "") if (budget.cpu_seconds, budget.hands, budget.cores) == (listed.cpu_seconds, listed.hands, 1) \
            else (CONFLICT, "differs")
    # isolation: what the supervisor's own check says is lacking
    try:
        lacking = supervisor.missing()
        if type(lacking) is not tuple or any(type(x) is not str for x in lacking):
            raise TypeError
    except Exception:  # noqa: BLE001 - a supervisor that cannot say what it lacks is not known to lack nothing
        lacking = REQUIRED
    found["isolation"] = (HELD, "") if lacking == () else (GAP, ",".join(lacking))
    evidence.append(("lacking", lacking))
    # the records: fixed, each held to be well made before anything is done with it, none of the file's left out
    given, broken = [], False
    try:
        for one in history:
            given.append(one)  # noqa: PERF402 - one at a time: what was read before a failure is kept
    except Exception:  # noqa: BLE001 - what was read before it failed is kept: the least that is known
        broken = True
    good = tuple(one for one in given if not _bad(one))
    on_file = () if made_up else tuple(ON_RECORD)
    left_out = tuple(one for one in on_file if not any(one == other for other in good))
    if broken or len(good) != len(given):
        found["records"] = (GAP, "bad_history")
    elif left_out:
        found["records"] = (GAP, "records_left_out")
    else:
        found["records"] = (HELD, "")
    history = (*good, *left_out)  # what is counted: what was given that is well made, and the file's whether given or not
    evidence.extend([("records", (len(given), len(good), len(dict.fromkeys(good)))),  # read, well made, each once
                     ("left_out", tuple(one.run_id for one in left_out)), ("records_read_whole", not broken)])
    kind = plan.kind if type(plan.kind) is str and plan.kind in SHARES else None
    view, doubt = _opened(plan, book)
    try:
        return _read(found, evidence, made_up, view, doubt, kind, plan, name, budget, supervisor, said, history, broken, trial)
    finally:
        if view is not None:
            try:
                view._db.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            view._db.close()


def _read(found, evidence, made_up, view, doubt, kind, plan, name, budget, supervisor, said, history, broken, trial):
    try:
        seen = audit(view, history) if view is not None else None
    except Exception:  # noqa: BLE001 - a book that cannot be read is not known to hold anything
        seen = None
    if seen is None or kind is None:
        found["share"] = found["book"] = (GAP, (doubt or "book_unverifiable") if kind else "bad_kind")
    else:
        left_ms = dict.fromkeys(seen.left_ms) if broken else seen.left_ms  # records not read to their end: no balance
        evidence.extend([("used_ms", tuple(sorted(seen.used_ms.items()))), ("left_ms", tuple(sorted(left_ms.items()))),
                         ("unknown", tuple(sorted(seen.unknown.items()))), ("stops", seen.stops), ("waiting", seen.waiting),
                         ("names", seen.names), ("first_taken", seen.first_taken)])
        if seen.stops:
            found["book"] = (CONFLICT, ",".join(dict.fromkeys(code for code, _ in seen.stops)))
        elif plan.first and seen.first_taken:
            found["book"] = (CONFLICT, "started_before")
        elif doubt:
            found["book"] = (GAP, doubt)
        else:
            found["book"] = (HELD, "")
        if found["run_id"][0] == HELD and (plan.run_id in seen.names or trial in seen.names):
            found["run_id"] = (CONFLICT, "run_on_record" if plan.run_id in seen.names else "trial_on_record")
        left = seen.left_ms[kind]
        if seen.unknown[kind]:
            found["share"] = (GAP, "balance_unknown")  # the least known is in the evidence; the rest is not known
        elif left is None:
            found["share"] = (GAP, "balance_not_told")  # the book is stopped: no share has a balance
        elif broken:
            found["share"] = (GAP, "records_not_read")
        elif found["budget"][0] == GAP:
            found["share"] = (GAP, "budget_not_said")
        else:
            found["share"] = (HELD, "") if left >= budget.cpu_seconds * 1000 else (CONFLICT, "share_exhausted")
    # reclaimed: the calls this supervisor has on record
    lines = said("records")
    labels = (said("task"), said("version"), said("run_id"))
    if type(lines) is not list:
        found["reclaimed"] = (GAP, "no_record")
    else:
        errors = [error for error in (_line_error(line, labels) for line in lines) if error]
        least = sum(line["least_cpu_us"] for line in lines
                    if type(line) is dict and type(line.get("least_cpu_us")) is int and line["least_cpu_us"] > 0)
        # booked: this very run, in the book or on record, with at least what its calls used (review 8172709248)
        booked, why = _booked(view, history, plan, labels[2]) if lines and view is not None else (None, "calls_unaccounted")
        if booked is not None and booked * 1000 < least:
            why = "calls_exceed_what_is_booked"
        evidence.append(("calls", (len(lines), len(errors), least, booked)))  # lines, not whole, their least (us), booked (ms)
        unbooked = bool(lines) and (booked is None or booked * 1000 < least)
        if errors:
            found["reclaimed"] = next((error for error in errors if error[0] == CONFLICT), errors[0])
        elif unbooked:
            found["reclaimed"] = (CONFLICT, why)
        else:
            found["reclaimed"] = (HELD, "")
        if unbooked and kind is not None:
            # a use that nobody has booked: not nothing, and not to be put on top of a sum it may be part of - the
            # share it is of has no balance to show (review 8173122495)
            if found["share"][0] != GAP:
                found["share"] = (GAP, "calls_unaccounted")
            evidence[:] = [(key, tuple((share, None if share == kind else left) for share, left in value)) if key == "left_ms"
                           else (key, value) for key, value in evidence]
    try:
        code = "book_unverifiable" if view is None else entry_error(plan, view, name, budget, supervisor, history)
    except Exception:  # noqa: BLE001
        code = "unverifiable"
    found["entry"] = (HELD, "") if code is None else (CONFLICT, code)
    return _checked(found, evidence, made_up)


def _checked(found, evidence, made_up):
    items = tuple((item, *found[item]) for item in ITEMS)
    gaps = tuple(item for item, state, _ in items if state != HELD)
    return Checked(not gaps, items, gaps, tuple(evidence), made_up)
