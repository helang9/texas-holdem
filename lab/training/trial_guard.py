"""CASH-01 step 4: what stands between a training step and the processor - limits, a book of trials, separate roles.

Issue #1, comment 8126962273. Nothing here trains. `run_trial` is given a
callback that would train a few hands and calls it under these rules; in the
tests the callback does nothing and the clocks are made up. No trial is
started by this module on its own, and none has been.

A trial is one core for at most 1800 seconds or 1000 training hands,
whichever comes first (`CPU_LIMIT_SECONDS`, `HAND_LIMIT`, one core). A budget
may ask for less, never for more.

  one core    `cores()` must say this process is bound to one core, or the
              trial is refused (`cores_unbound`). Children inherit the
              binding, so the whole process tree cannot use more processor
              time than the wall clock shows - which is how children still
              running, whose time the meter does not show, are held too.
              So is what this process uses itself while a call runs: the
              supervisor stops the group at what was left as the call
              began, the guard sees its own use at every permit, and their
              sum is held to the limit as the call comes back - until then
              by the wall clock, which is held to the same number.
  supervisor  the hard stop is not this process's to give: it cannot stop
              itself in the middle of a hand, and `os.times()` does not show
              children that still run. `run_trial` hands every call of the
              step to `supervisor.call(step, args, cpu_left, wall_left)`
              (microseconds), which must stop the step and every process it
              started when either runs out, and say so: a `Supervised` with
              how the call ended (returned, raised, stopped), what it
              returned, and whether the whole group is known to have exited.
              No supervisor, or one whose `ready()` is not True, and the
              trial is refused before it is opened (`supervisor_missing`).
              A call that was stopped ends the trial: no further hand is
              asked for and it is not completed. An answer that is not one,
              or a group not known to be gone, fails the trial, charges its
              whole budget and closes it as `unknown`, after which this book
              opens no trial at all (`quota_unknown`) - as it does when what
              a trial used cannot be written as a number (`usage_unknown`).
              No supervisor of real processes is part of this module yet:
              until there is one, nothing can be started through it.
  processor   `meter()` gives (this process, its finished children) in
              seconds; the two are added. The wall clock `clock()` is held
              to the same number of seconds. A reading that is not a pair of
              finite, non-negative numbers with a finite sum is not a
              measure, nor is one in which either number, or the clock, is
              lower than the reading before: before the start the trial is
              refused (`quota_unknown`); after it the trial is closed as
              failed and charged its whole budget - or what it is known to
              have used, if that is more. The meter and the clock are kept
              apart, so that a clock that fails does not lose what the meter
              had just shown.
  hands       the callback is asked for at most `chunk` hands at a time and
              never for more than are left, and is handed `permit`. It must
              call `permit()` before every hand. Each call reads the meter
              and the clock, asks what the caller holds the trial to, looks
              at the clock again, and then at what the caller has in memory
              (`bound`); it answers False once a limit is reached, or
              would be passed if the next hand cost what the dearest one so
              far did (what went by before the first call was no hand: it is
              off what is left, and off nothing twice) - so a large chunk is stopped inside the call, not
              after it (review 8128229048). A permit is good for the call
              it was issued for and no other. The callback answers how many
              hands it trained, which must be the permits it was given: 0
              for "done"; more is a failure charged in full, and so is less.
  over        every way out reads both again. A trial found over its
              processor or wall time is closed as failed (`cpu_overrun`,
              `wall_overrun`) and charged what it used, never as completed.
  the book    `TrialBook` (one SQLite file) holds every trial ever opened. An
              id is opened once: a second start is refused whatever became
              of the first, so a result cannot be picked from several tries.
              The opening is committed before the callback is first called.
              A trial left open by a crash stays open and is charged its
              whole budget; while it is open no other trial is opened in
              this book (`trial_open`), whatever the allowance: whether its
              processes have stopped is not known.
  calls       what the supervisor hands out of each call (`handed`, CASH-10B)
              is written with the closing, in its transaction, one line a
              call under its run and number, and never a second under the
              same (CASH-10C). It is what a group is taken away on later,
              and no account: nothing is charged by it. A trial whose
              records are not its calls has not ended well.
  allowance   the processor seconds and hands this book may spend in all,
              given by the caller. None, or anything that is not two whole
              numbers, is refused (`quota_unknown`). What every trial used -
              failed ones included, open ones in full - is taken off first;
              a budget larger than the rest is refused (`allowance_exhausted`)
              and not opened.
  roles       deal seeds and opponents for training and for the independent
              evaluation. Each of the four lists must be non-empty and
              without repeats, and no seed and no opponent may be in both a
              training and an evaluation list. Only the training lists are
              handed to the callback.

The answer is a status, a fixed code and what was used. An error of the
callback is not passed on: its text may quote hands.
"""

import contextlib
import math
import os
import re
import sqlite3
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass

CPU_LIMIT_SECONDS = 1800
HAND_LIMIT = 1000
CORES = 1

REFUSED, COMPLETED, STOPPED, FAILED = "refused", "completed", "stopped", "failed"
_OPEN = "open"
_UNKNOWN = "unknown"  # closed, and what it used is not a number that can be booked
_STATES = (_OPEN, _UNKNOWN, COMPLETED, STOPPED, FAILED)
_UNTOLD = ("usage_unknown", "supervisor_failed", "group_not_stopped")  # after these the book takes no new trial
_MOST = 10**15  # microseconds: some thirty years; a reading past this is no measure of a trial
_INT64 = 2**63 - 1


@dataclass(frozen=True)
class Budget:
    cpu_seconds: int
    hands: int
    cores: int = 1


@dataclass(frozen=True)
class Allowance:
    cpu_seconds: int
    hands: int


@dataclass(frozen=True)
class Roles:
    train_seeds: tuple[int, ...]
    eval_seeds: tuple[int, ...]
    train_opponents: tuple[str, ...]
    eval_opponents: tuple[str, ...]


@dataclass(frozen=True)
class Outcome:
    """`hands` trained and `cpu_ms` used by this trial; both 0 in a refusal, which opened nothing."""

    status: str  # refused | completed | stopped | failed
    code: str
    hands: int = 0
    cpu_ms: int = 0


def process_meter():
    """Processor seconds of this process and of its children that have finished and been waited for."""
    t = os.times()
    return t.user + t.system, t.children_user + t.children_system


def bound_cores():
    """How many cores this process may run on."""
    return len(os.sched_getaffinity(0))


def _whole(value, low=0, high=_INT64):
    return type(value) is int and low <= value <= high


def _reading(meter, last=None):
    """(own, children) in processor seconds, or None: no pair of finite numbers with a finite sum, or one gone down."""
    try:
        pair = meter()
        if type(pair) is not tuple or len(pair) != 2:
            return None
        if any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in pair) or not math.isfinite(pair[0] + pair[1]):
            return None
        if last is not None and (pair[0] < last[0] or pair[1] < last[1]):  # each for itself: (5,2) -> (4,4) is no measure
            return None
        return pair
    except Exception:  # noqa: BLE001 - a meter that fails measures nothing
        return None


def _parts(meter):
    """(own, children) with None for a count that is no finite number of seconds; None if the meter gave no pair at all."""
    try:
        pair = meter()
    except Exception:  # noqa: BLE001 - a meter that fails measures nothing
        return None
    if type(pair) is not tuple or len(pair) != 2:
        return None
    parts = tuple(x if _seconds(x) else None for x in pair)
    return None if parts == (None, None) else parts


def _seconds(x):
    """A finite number of seconds that is not negative. A whole number too large to be one is none."""
    try:
        return type(x) in (int, float) and math.isfinite(x) and 0 <= x <= _INT64
    except OverflowError:
        return False


def _tick(clock, last=None):
    try:
        now = clock()
        if type(now) not in (int, float) or not math.isfinite(now) or (last is not None and now < last):
            return None
        return now
    except Exception:  # noqa: BLE001 - as above
        return None


def _names(value, kind):
    if type(value) is not tuple or not value:
        return False
    if not all(_whole(x) if kind is int else (type(x) is str and x != "") for x in value):
        return False  # asked before the set is made: a list in there cannot be hashed
    return len(set(value)) == len(value)


def _input_error(trial_id, budget, roles, allowance, chunk):
    if type(trial_id) is not str or not trial_id or len(trial_id) > 200 or not trial_id.isprintable():
        return "bad_trial_id"
    if type(allowance) is not Allowance or not (_whole(allowance.cpu_seconds) and _whole(allowance.hands)):
        return "quota_unknown"
    if type(budget) is not Budget or not (_whole(budget.cpu_seconds, 1) and _whole(budget.hands, 1) and _whole(budget.cores, 1)):
        return "quota_unknown"
    if budget.cpu_seconds > CPU_LIMIT_SECONDS or budget.hands > HAND_LIMIT or budget.cores != CORES:
        return "over_limit"
    if not _whole(chunk, 1):
        return "bad_chunk"
    if type(roles) is not Roles or not (_names(roles.train_seeds, int) and _names(roles.eval_seeds, int)
                                        and _names(roles.train_opponents, str) and _names(roles.eval_opponents, str)):
        return "bad_roles"
    if set(roles.train_seeds) & set(roles.eval_seeds):
        return "seeds_shared"
    if set(roles.train_opponents) & set(roles.eval_opponents):
        return "opponents_shared"
    return None


_SHARED = 0x40000002  # where the library locks a database file
_WRITER, _KEPT = 120, 128  # ... and the index of its log: the one writer, and every process that has it open


_LOOKS = 8  # how many times the same state is read again before what is not seen in it is not known


def _spans(kind):
    """The locks of `kind` this process holds: {(file, first byte, last byte)} - or None where they cannot be read.

    Asked of each open descriptor (`/proc/self/fdinfo`), which lists the locks of its own file taken through it, all
    at one moment. The machine's whole table (`/proc/locks`) is gone through piece by piece while others take and
    leave locks, and a line of this process's may be left out of it (review 8204409884). A lock goes with the
    descriptor it was taken through, so none this process holds is on a descriptor that is not there."""
    found = set()
    try:
        for name in os.listdir("/proc/self/fdinfo"):
            try:
                with open(f"/proc/self/fdinfo/{name}") as said:
                    lines = [line.split() for line in said if line.startswith("lock:")]
            except FileNotFoundError:
                continue  # closed since it was listed - the listing's own descriptor is one
            for line in lines:
                if line[2:5] == ["POSIX", "ADVISORY", kind] and line[5] == str(os.getpid()):
                    major, minor, inode = line[6].split(":")
                    found.add(((os.makedev(int(major, 16), int(minor, 16)), int(inode)), int(line[7]), line[8]))
        return found
    except (OSError, ValueError, IndexError):
        return None


def _covers(spans, file, *asked):
    """Whether each byte asked for of a file is inside one of the locks: neighbours are given as one."""
    return all(any(one == file and first <= byte and (last == "EOF" or byte <= int(last)) for one, first, last in spans) for byte in asked)


_TURNS = 8  # how often a connection takes a lock and lets go of it again, to be told by
_TELLING = threading.RLock()  # one connection of this process at a time is asked which file it is on


class _Untold(Exception):
    """This system does not show what a connection holds: which file it is on cannot be asked here."""


class _KeptAlone(Exception):
    """A connection that may still keep its file to itself: it is not to be gone on with."""


def _file_of(db):
    """The file a connection is on - or None: not known, and then no path's. `_Untold` where the system has no means
    of saying it.

    The library does not say, and no one sign does: a connection may be made on a descriptor kept from before, a file
    or a descriptor that is new here may be another opening's (reviews 8175893470, 8176299883, 8177017745), a lock or a
    file that is not seen or read is not one that is not there (reviews 8204409884, 8208344982), and that there is no
    other is no proof that it is this one. Nor may a second connection be made to the path to try them against each
    other: what lies beside the path may be another file's log or journal, and is written into the file there, or
    deleted, as it is opened. And what appears in this process as this connection does something may be another's doing
    (review 8210249786). So it is told by what the library says this connection has got hold of at that very moment -
    a page of its file (`_mapped`), or, where all it reads is in its log, its file to itself (`_held_alone`) - and only
    where one file alone can be the one. No other file is read, and the path is not asked at all.

    This is for a connection that is opened to write, as it is opened. It is not for a check that only reads."""
    if db.in_transaction or _TELLING._is_owned():
        return None  # (or it is asked in the midst of another's being asked, by a signal's handler: neither waits)
    outside = sys.exception()
    with _TELLING:
        try:
            if db.execute("SELECT file <> '' FROM pragma_database_list WHERE name = 'main'").fetchone() != (1,):
                return None  # on no file at all
            waits = db.execute("PRAGMA busy_timeout").fetchone()[0]
            try:
                db.execute("PRAGMA busy_timeout = 0")
                try:
                    db.execute("BEGIN IMMEDIATE")  # one somebody is writing in is not waited for, and not known
                finally:
                    _over(db)
                log = db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
                try:
                    file = _mapped(db)
                except _Untold:
                    if not log:
                        raise
                    file = None
                return _held_alone(db) if file is None and log else file
            finally:
                _put_back(db, "busy_timeout", waits)
        except sqlite3.Error as why:  # a book that cannot be read or begun in now: not known
            _passed_on(why, outside)
            return None


def _over(db):
    """Whatever this connection has begun is taken back. The library may break that off too (review 8210249786): it is
    tried again, and a connection that cannot be brought to let go is not gone on with."""
    for _ in range(_LOOKS):
        if not db.in_transaction:
            return
        with contextlib.suppress(sqlite3.Error):
            db.execute("ROLLBACK")
    if db.in_transaction:
        raise _KeptAlone


def _put_back(db, what, was):
    """A setting of this connection's as it was, or the connection is not gone on with."""
    for _ in range(_LOOKS):
        with contextlib.suppress(sqlite3.Error):
            db.execute(f"PRAGMA {what} = {int(was)}").fetchall()
            if db.execute(f"PRAGMA {what}").fetchone() == (was,):
                return
    raise _KeptAlone


def _passed_on(why, outside):
    """What the library says is an answer. What broke in from elsewhere - an interrupt, a caller's own time being up -
    is not, though the library said something more as things were put back: it goes on to whom it is for."""
    while why is not None and why is not outside:
        if not isinstance(why, sqlite3.Error):
            raise why
        why = why.__context__


def _mapped(db):
    """The file a connection has a page of in use, by a map of it - or None.

    Let to, the library reads a page through a map of the file, which the system lists by the file itself
    (`/proc/self/maps`), whatever that is called by now. While a statement of a connection's is on such a page, the
    library will not change how much of its file that connection may map, and says what it was instead of what it was
    told to be. That is its own word that THIS connection has a map of its file at this moment, and no other's doing
    can bring it about (review 8210249786). Without it - all it reads is in its log - nothing is told here, whatever
    else is mapped meanwhile.

    With it, before the looks and after them, its file is among those that have a map no longer than it was let to
    make. When that is one file alone, it is this connection's. When it is more, it is not known which: none is left
    out for having been there before, or for staying after - that may be somebody taking turns with this one - or for
    being too short for the page asked for: it may be on another page of its file just now, and that one in its log. Nothing is written, and the one page asked for is this connection's own."""
    allowed = db.execute("PRAGMA mmap_size").fetchone()
    if allowed is None:
        raise _Untold  # this library makes no maps
    log = db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    page, unit = db.execute("PRAGMA page_size").fetchone()[0], os.sysconf("SC_PAGE_SIZE")
    limited = lambda much: db.execute(f"PRAGMA mmap_size = {much}").fetchone() == (much,)
    try:
        for table in ("trial", "once", "unconfirmed"):  # any one of them may be in the log, and the others not
            root = db.execute("SELECT rootpage FROM main.sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
            if root is None:
                continue
            much = -(-(root[0] + 1) * page // unit) * unit
            if not (limited(0) and limited(much + unit) and limited(0) and limited(much)):
                break  # it does not do as it is told: what it says later is no sign
            db.execute("PRAGMA shrink_memory").fetchall()  # what it has in memory it would not read again
            on = db.execute(f"SELECT x.rowid FROM main.sqlite_master LEFT JOIN main.{table} AS x NOT INDEXED")
            try:
                if db.execute(f"PRAGMA mmap_size = {much + unit}").fetchone() != (much,):
                    continue  # it could be changed, or there was no answer: it is not known to have such a page
                looks = [_maps(much) for _ in range(_LOOKS)]
                if db.execute(f"PRAGMA mmap_size = {much + unit}").fetchone() != (much,):
                    return None
            finally:
                on.close()
            if not limited(0):
                return None  # (it is let go of, and may be told again)
            after = [_maps(much) for _ in range(_LOOKS)]
            if not any(looks):
                raise _Untold  # there is such a map, and the system does not show it
            files = {file for look in looks if look for file in look}
            if len(files) != 1:
                return None
            file, = files
            here = [look[file] for look in looks if look is not None]
            gone = [look[file] for look in after if look is not None]
            if sum(there > 0 for there in here) < _LOOKS - 1 or len(gone) < _LOOKS - 1 or max(gone) >= max(here):
                return None  # not seen as steadily as it was there, or no less of it once this one had let go
            return file
    finally:
        _put_back(db, "mmap_size", allowed[0])
    if not log:
        raise _Untold  # it reads its file, and no way was found to be told of it
    return None


def _maps(much):
    """How often each file that may be the one with a page in use is mapped in this process: from its start and to be
    shared, over no more than `much` bytes - {(device, inode): times}, or None where that cannot be read. The library maps a database so. (A program's own parts are mapped to be private.) What cannot be
    told from it so is a doubt and stays one, whatever its length or use (review 8211730934: a book with a byte
    more at its end was left out for that, and another's file taken for it). No path is asked after."""
    found = Counter()
    try:
        with open("/proc/self/maps", "rb") as said:  # (names are any bytes at all, and are not looked at)
            for line in said:
                there, how, start, device, inode, *_ = line.split(None, 5)
                (first, last), (major, minor) = there.split(b"-"), device.split(b":")
                if inode != b"0" and how[3:4] == b"s" and int(start, 16) == 0 and int(last, 16) - int(first, 16) <= much:
                    found[os.makedev(int(major, 16), int(minor, 16)), int(inode)] += 1
    except (OSError, ValueError):
        return None
    return found


def _follows(byte, begin, begun, end):
    """The one file on which this process holds the lock to write at `byte` while this connection has begun, and not
    after it has ended, in every one of `_TURNS` turns - or None. It has such a lock while it has begun: where one file
    alone is so locked, in all the looks together, it is that one. A second, whenever and whosever, and it is not known
    which is this connection's - also one that was locked before, or stays so."""
    follow = None
    for _ in range(_TURNS):
        try:
            begin()
            if not begun():
                return None
            held = [_writes(byte) for _ in range(_LOOKS)]
            if not begun():
                return None
        finally:
            end()
        ended = [_writes(byte) for _ in range(_LOOKS)]
        if not any(held) or sum(look is not None for look in ended) < _LOOKS - 1:
            raise _Untold  # it has begun: there is such a lock, and the system does not show it
        now = set().union(*(look for look in held if look))
        if len(now) != 1 or sum(look == now for look in held) < _LOOKS - 1 or any(look and now & look for look in ended) or follow not in (None, now):
            return None
        follow = now
    return next(iter(follow))


def _held_alone(db):
    """The file of a connection in the log's mode by its own lock on it: told to keep its file to itself, it takes the
    lock to write on the file as it begins, and gives it back at its next reading once it is told not to. (The library
    lets a connection that came into the log's mode sharing go over and back.) Nothing is written. None where anyone
    else has the book open - the lock is refused then, and nobody is waited for or put out - or it was alone before.

    Only as a book is opened to be written in, of that book alone, and tried on books of a test's own (review
    8208344982): it is no leave for a machine others use, and no part of a check that only reads. Nobody else in this
    process may open and close the book's file meanwhile: the system then drops the lock, and the library is not told."""
    if db.execute("PRAGMA main.locking_mode").fetchone()[0].lower() != "normal":
        return None

    def begun():
        """That this connection has its file to itself and has begun: by what it does now, not by what it was told (review
        8212551610). A lock that is seen where it has none is another's. A file it may only read it "begins" on as well,
        and locks nothing: so it must be able to write - the number of the file's version, to another and back, seen to
        be each time what it was made. That is in its memory alone: nothing of it is kept when it ends."""
        mode = db.execute("PRAGMA main.locking_mode").fetchone()
        if not db.in_transaction or mode is None or str(mode[0]).lower() != "exclusive":
            return False
        was = db.execute("PRAGMA main.user_version").fetchone()
        if was is None:
            return False
        for number in (was[0] ^ 1, was[0]):
            try:
                db.execute(f"PRAGMA main.user_version = {number}")
            except sqlite3.OperationalError:
                return False
            if db.execute("PRAGMA main.user_version").fetchone() != (number,):
                return False
        return db.in_transaction

    def begin():
        db.execute("PRAGMA main.locking_mode = exclusive").fetchall()
        db.execute("BEGIN IMMEDIATE")

    def end():
        # The library may pass a request over and say nothing (review 8211730934). So what it does now is asked, and
        # the lock is given back by a reading made after that: one that finds what is in the book, and no less. (Each
        # try in words of its own: a statement that was passed over is kept, and would be again.)
        for number in range(_LOOKS):
            _over(db)
            own = f" -- {number}" if number else ""
            db.execute("PRAGMA main.locking_mode = normal" + own).fetchall()
            mode = db.execute("PRAGMA main.locking_mode" + own).fetchone()
            there = db.execute("SELECT count(*) FROM main.sqlite_master" + own).fetchone()
            if mode is not None and str(mode[0]).lower() == "normal" and there is not None and there[0]:
                return
        raise _KeptAlone

    outside = sys.exception()
    try:
        return _follows(_SHARED, begin, begun, end)
    except sqlite3.OperationalError as why:  # somebody else has it open
        _passed_on(why, outside)
        return None
    finally:
        _given_back(end)


def _given_back(end):
    """The end once more, whatever broke off the one before: it does nothing where there is nothing to give back. Broken
    off itself it is done again; what broke it off is passed on afterwards."""
    broken = None
    for _ in range(_LOOKS):
        try:
            end()
            break
        except BaseException as why:  # noqa: BLE001 - also an interrupt: the file is given back first
            broken = why
    else:
        raise _KeptAlone from broken
    if broken is not None:
        raise broken


def _writes(byte):
    """The files on which this process holds the lock to write at `byte`, or None where that cannot be read: by what
    the system lists of each descriptor (`_spans`). It is asked for nothing a build of the interpreter may be without
    (review 8208344982), and nothing is opened of a file, closed, read or locked."""
    spans = _spans("WRITE")
    return None if spans is None else {file for file, _, _ in spans if _covers(spans, file, byte)}


# CASH-10C: what the supervisor handed out of each call (`call_record.CallRecord.text`, to the letter), written as the
# trial is closed and in no other way. A run is supervised once, so a call's number in it is written once: a second
# line under it is refused, also one of the same text. The lines are no account - nothing is charged by them.
_CALLS = ("CREATE TABLE IF NOT EXISTS call (run_id TEXT NOT NULL, chunk INTEGER NOT NULL, trial_id TEXT NOT NULL, line TEXT NOT NULL,"
          " PRIMARY KEY (run_id, chunk)) STRICT")


def call_lines(db):
    """[(run_id, chunk, trial_id, line), ...] as they were written, or None when they cannot all be read. A book that
    never had one - kept before there were any, or by supervisors that hand nothing out - has no such table: none
    is made by looking, and nothing is known of its calls."""
    try:
        if db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'call'").fetchall() == [(0,)]:
            return []
        rows = db.execute("SELECT run_id, chunk, trial_id, line FROM call ORDER BY rowid").fetchall()
        count = db.execute("SELECT count(*) FROM call").fetchall()
    except sqlite3.Error:
        return None
    if count != [(len(rows),)] or len({row[:2] for row in rows}) != len(rows):
        return None
    return rows if all(tuple(map(type, row)) == (str, int, str, str) for row in rows) else None


class _OnRecord(Exception):
    """A line stands already under the run and number of one of a trial's calls: nothing of its closing was written."""


class _Calls:
    """The records a supervisor hands out of one trial's calls (`GroupSupervisor.handed`, CASH-10B) - those since the
    trial began, held to what the guard was told of each call. A supervisor without any - a stand-in, or one from
    before there were records - has no lines, and that is not held against it here: what its groups were is then in
    no book, and nobody can take one away on it."""

    def __init__(self, supervisor):
        self._handed = getattr(supervisor, "handed", None)
        self.told = []  # of each call, what the guard was told its group used: what the trial was charged by
        try:
            self._had = 0 if self._handed is None else len(self._handed.records)
        except Exception:  # noqa: BLE001 - records that cannot be read are not known to be these calls'
            self._had = None

    def lines(self):
        """([(run_id, chunk, text), ...], whether they are all of the trial's calls and say what the guard was told).
        A record nothing can be made of is a line all the same, for a person to read; one that was altered since it
        was handed out, or that names no call of the run's, is none."""
        if self._handed is None:
            return [], True
        try:
            new = self._handed.records[self._had:]
            own = [one for one in new if self._handed.amiss(one) != "not_handed_out"]
            sound = len(own) == len(new) == len(self.told) and all(one.cpu_us == used for one, used in zip(own, self.told, strict=True))
            return [(one.run_id, one.chunk, one.text()) for one in own if _whole(one.chunk, 1)], sound
        except Exception:  # noqa: BLE001
            return [], False


class TrialBook:
    """Every trial ever opened, in one SQLite file. One writer."""

    def __init__(self, path):
        self._path = path
        self._db = sqlite3.connect(path, isolation_level=None)
        try:
            self._made()
        except BaseException:  # broken off: no connection is left behind that may hold a lock
            self._db.close()
            raise

    def _made(self):
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS trial ("
            " trial_id TEXT PRIMARY KEY, state TEXT NOT NULL, code TEXT NOT NULL,"
            " budget_cpu_seconds INTEGER NOT NULL, budget_hands INTEGER NOT NULL,"
            " hands INTEGER NOT NULL, cpu_ms INTEGER NOT NULL) STRICT")
        # What may be started once only, ever: its fixed name, and what it was started as.
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS once ("
            " name TEXT PRIMARY KEY, trial_id TEXT NOT NULL, task TEXT NOT NULL, version TEXT NOT NULL,"
            " run_id TEXT NOT NULL) STRICT")
        # Trials whose closing was committed and has not yet been found in the file by a second connection.
        self._db.execute("CREATE TABLE IF NOT EXISTS unconfirmed (trial_id TEXT PRIMARY KEY) STRICT")
        # Which file this connection is on (CASH-05D; reviews 8173122495, 8173363720, 8175893470, 8176299883): a
        # path may come to name another file while the connection goes on with the one it opened - also between
        # the opening and any look at the path afterwards. None when it is not known, and then nothing takes this
        # book for the file of any path.
        self._gap = None  # why it could not even be asked: that is no sign of another file
        try:
            self._file = _file_of(self._db)
        except _Untold:
            self._file, self._gap = None, "book_file_untold"

    def close(self):
        self._db.close()

    def trials(self):
        return self._db.execute("SELECT * FROM trial ORDER BY rowid").fetchall()

    def _history(self, db=None):
        """(trial rows, once rows) if every row is there and can be read as what this book writes, else None.

        A row is counted apart from being read, so a reading that comes back short - or empty - is
        seen; a state, a code or a number that is not there is not taken for a trial that is closed.
        """
        db = db or self._db
        try:
            trials = db.execute("SELECT * FROM trial ORDER BY rowid").fetchall()
            once = db.execute("SELECT * FROM once ORDER BY rowid").fetchall()
            counts = [db.execute(f"SELECT count(*), count(DISTINCT {key}) FROM {table}").fetchall()
                      for table, key in (("trial", "trial_id"), ("once", "name"))]
        except sqlite3.Error:
            return None
        if counts != [[(len(trials), len(trials))], [(len(once), len(once))]]:
            return None
        for row in trials:
            if len(row) != 7 or type(row[0]) is not str or row[1] not in _STATES or type(row[2]) is not str:
                return None
        if any(len(row) != 5 or any(type(x) is not str for x in row) for row in once):
            return None
        return trials, once

    def unconfirmed(self, db=None):
        """The trials whose closing is still to be confirmed, or None when that cannot be read."""
        db = db or self._db
        try:
            rows = db.execute("SELECT trial_id FROM unconfirmed ORDER BY rowid").fetchall()
            count = db.execute("SELECT count(*), count(DISTINCT trial_id) FROM unconfirmed").fetchall()
        except sqlite3.Error:
            return None
        if count != [(len(rows), len(rows))] or any(type(row[0]) is not str for row in rows):
            return None
        return [row[0] for row in rows]

    def charged(self, trials=None):
        """(processor milliseconds, hands) taken off the allowance so far, or None when that is not known.

        An open trial counts for its whole budget, and so does a closed one booked without a measure
        (a negative number, as this book was first kept). A trial closed as `unknown` - its use could
        not be written as a number, or its processes are not known to have stopped - leaves no sum.
        Nor does a book whose rows cannot all be read.
        """
        if trials is None:
            read = self._history()
            if read is None:
                return None
            trials = read[0]
        cpu = hands = 0
        for _, state, _, budget_cpu, budget_hands, used_hands, used_ms in trials:
            if state == _UNKNOWN or not all(_whole(x) for x in (budget_cpu, budget_hands)):
                return None
            whole = state == _OPEN or not _whole(used_ms) or not _whole(used_hands)
            cpu += max(budget_cpu * 1000, used_ms if _whole(used_ms) else 0) if whole else used_ms
            hands += max(budget_hands, used_hands if _whole(used_hands) else 0) if whole else used_hands
        return cpu, hands

    def started_once(self):
        return self._db.execute("SELECT * FROM once ORDER BY rowid").fetchall()

    def open(self, trial_id, budget, allowance, once=None):
        """Open the trial if its id is new and its budget fits what is left; the code of the refusal otherwise.

        `once`: (name, task, version, run_id) of a start that may happen a single time. The name is
        written with the trial, in the one transaction: if it is there already nothing is opened,
        whatever the trial is called now and whatever it is started as.

        None is returned only when the trial - and the name - are known to be in the file (review
        8131422690): the transaction was seen to begin; every earlier row was there and readable;
        each row written was read back as written, alone under its key; the transaction was seen
        to end; and a second connection, opened for nothing else, finds the same rows. Short of
        that nothing may be started. Where nothing can have been committed the transaction is
        rolled back and the book is as it was (`book_unverifiable`). Where the commit was asked
        for and its outcome cannot be told (`open_unconfirmed`) the book is left for a person to
        look at; it is not tried again here.
        """
        db = self._db
        row = (trial_id, _OPEN, _OPEN, budget.cpu_seconds, budget.hands, 0, 0)
        mark = None if once is None else (once[0], trial_id, *once[1:])

        def back(code):
            """Nothing of this call stays: rolled back, and seen to be."""
            try:
                if db.in_transaction:
                    db.execute("ROLLBACK")
            except sqlite3.Error:
                return "open_unconfirmed"
            return "open_unconfirmed" if db.in_transaction else code

        try:
            if db.in_transaction:  # someone else's: not ours to end
                return "book_unverifiable"
            db.execute("BEGIN IMMEDIATE")
            if not db.in_transaction:  # nothing began: a write now would stand on its own
                return "book_unverifiable"
            read = self._history()
            if read is None:
                return back("book_unverifiable")
            trials, marks = read
            if mark is not None and any(kept[0] == mark[0] for kept in marks):
                return back("started_before")
            if self.unconfirmed() != []:  # a closing that was never confirmed, or a list of them that cannot be read
                return back("settle_unconfirmed")
            if any(kept[0] == trial_id for kept in trials):
                return back("trial_exists")
            if any(kept[1] == _OPEN for kept in trials):
                # a trial that was never closed: whether its processes have stopped is not known, and no
                # other may start beside it (review 8129000724)
                return back("trial_open")
            used = self.charged(trials)
            if used is None:  # what is left is not known: nothing starts
                return back("quota_unknown")
            cpu, hands = used
            if cpu + budget.cpu_seconds * 1000 > allowance.cpu_seconds * 1000 or hands + budget.hands > allowance.hands:
                return back("allowance_exhausted")
            done = [db.execute("INSERT INTO trial VALUES (?, ?, ?, ?, ?, ?, ?)", row).rowcount]
            if mark is not None:
                done.append(db.execute("INSERT INTO once VALUES (?, ?, ?, ?, ?)", mark).rowcount)
            wanted = (trials + [row], marks + ([mark] if mark else []))
            if any(n != 1 for n in done) or self._history() != wanted or not db.in_transaction:
                return back("book_unverifiable")
        except sqlite3.Error:
            return back("book_unverifiable")
        except BaseException:
            back(None)
            raise
        try:
            db.execute("COMMIT")
        except sqlite3.Error:
            return back("book_unverifiable") if db.in_transaction else "open_unconfirmed"
        if db.in_transaction:  # the command came back and nothing ended: not committed
            return back("book_unverifiable")
        return None if self._elsewhere() == wanted else "open_unconfirmed"

    def _elsewhere(self):
        """The rows as a connection of its own finds them in the file, or None."""
        try:
            other = sqlite3.connect(self._path, isolation_level=None)
        except sqlite3.Error:
            return None
        try:
            return self._history(other) if other is not self._db else None
        finally:
            other.close()

    def called(self, calls):
        """Whether a line stands already under the run and number of any of `calls`, or two of them have the same. None where the
        lines cannot be read: that is not that there are none (CASH-11A)."""
        rows, keys = call_lines(self._db), [call[:2] for call in calls]
        if rows is None:
            return None
        there = {row[:2] for row in rows}
        return len(set(keys)) != len(keys) or any(key in there for key in keys)

    def _note(self, trial_id, calls):
        """The lines of the trial's calls, in the transaction that is open: whether each is there as it was given,
        under its own key, and all that was there before."""
        there, new = call_lines(self._db), [(run_id, chunk, trial_id, line) for run_id, chunk, line in calls]
        if there is None:
            return False
        self._db.execute(_CALLS)
        for row in new:
            self._db.execute("INSERT INTO call VALUES (?, ?, ?, ?)", row)  # a second under one key breaks off here
        return call_lines(self._db) == there + new

    def settle(self, trial_id, state, code, hands, cpu_ms, calls=()):
        """Close the open trial with what it used. True only when the closed row is known to be in the file.

        Reviews 8131790934, 8131947869. A row count of one says a row was touched, not what was
        written. The row is read back inside the transaction, column for column. In that same
        transaction the trial is put on the list of closings not yet confirmed; after the commit a
        second connection must find the closed row, and only then is the trial taken off the list
        again. So:

          not committed      rolled back; the trial stays open - charged in whole, nothing else starts
          committed, not     the closed row keeps what the trial used, and the list keeps the trial:
          confirmed          nothing starts through either entry until a person has looked
          confirmed          off the list; the book goes on

        False is returned for the first two. Nothing is tried again.

        `calls` ((run id, number, text) each, CASH-10C): what the supervisor handed out of the trial's calls, one
        line a call. They are written in the same transaction and found by the same second connection: a line
        stands where the trial's use is booked, and nowhere else, and neither is there without the other. Whether
        a line stands already under one of their names is asked in that transaction too, where nobody else can
        write one: then nothing is written, `_OnRecord` is raised, and the trial can be closed without them.
        """
        db = self._db
        try:
            if db.in_transaction:
                return False
            db.execute("BEGIN IMMEDIATE")
            if not db.in_transaction:
                return False
            before = db.execute("SELECT * FROM trial WHERE trial_id = ?", (trial_id,)).fetchall()
            listed = self.unconfirmed()
            if len(before) != 1 or before[0][:3] != (trial_id, _OPEN, _OPEN) or listed is None or trial_id in listed:
                return self._undo()
            if calls and (there := self.called(calls)) is not False:
                if there is None:
                    return self._undo()  # not known: nothing is written, and the trial stays open
                raise _OnRecord
            wanted = (trial_id, state, code, *before[0][3:5], hands, cpu_ms)
            done = db.execute("UPDATE trial SET state = ?, code = ?, hands = ?, cpu_ms = ? WHERE trial_id = ? AND state = ?",
                              (state, code, hands, cpu_ms, trial_id, _OPEN)).rowcount
            noted = db.execute("INSERT INTO unconfirmed VALUES (?)", (trial_id,)).rowcount
            after = db.execute("SELECT * FROM trial WHERE trial_id = ?", (trial_id,)).fetchall()
            if (done, noted) != (1, 1) or after != [wanted] or [tuple(map(type, row)) for row in after] != [tuple(map(type, wanted))]:
                return self._undo()
            if self.unconfirmed() != [*listed, trial_id] or (calls and not self._note(trial_id, calls)):
                return self._undo()
            db.execute("COMMIT")
        except sqlite3.Error:
            return self._undo()
        except BaseException:
            self._undo()
            raise
        if db.in_transaction:
            return self._undo()
        # Committed. From here on nothing can be taken back: the trial is on the list until it is confirmed.
        try:
            other = sqlite3.connect(self._path, isolation_level=None)
        except sqlite3.Error:
            return False
        try:
            found = self._history(other)
            if found is None or wanted not in found[0] or self.unconfirmed(other) != [*listed, trial_id]:
                return False
            if calls and [(run_id, chunk, line) for run_id, chunk, of, line in call_lines(other) or () if of == trial_id] != list(calls):
                return False
        finally:
            other.close()
        try:
            db.execute("BEGIN IMMEDIATE")
            if not db.in_transaction:
                return False
            gone = db.execute("DELETE FROM unconfirmed WHERE trial_id = ?", (trial_id,)).rowcount
            if gone != 1 or self.unconfirmed() != listed:
                return self._undo()
            db.execute("COMMIT")
        except sqlite3.Error:
            return self._undo()
        return not db.in_transaction or self._undo()

    def _undo(self):
        try:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False


@dataclass(frozen=True)
class Supervised:
    """What a supervisor says of one call of the step."""

    ended: str  # returned | raised | stopped
    value: object = None  # what the step returned, if it returned
    group_gone: bool = False  # every process the call started is known to have exited
    # Processor time, in microseconds, of everything the call started outside this process, as the
    # supervisor read it last. The guard's own meter may not show it (a child not waited for, a group
    # read elsewhere); the trial is charged whichever of the two is more, never both.
    cpu_us: int = 0
    # CASH-04C: how much of `cpu_us` is known to be in this process's children's count as well - the time of the
    # processes of the call that the supervisor itself waited for, as the wait gave it. That much of the two
    # counts is one time and is charged once; the rest of each is charged for itself. None: the supervisor
    # does not say - and then, when both counts rose, whose time the children's count shows is not known.
    # Anything else is a count that was said: it is held against both counts it is a part of (review
    # 8154846407), and one that is no count, or more than either, contradicts them.
    # "not_yet" is no count either (review 8204409884): the group is empty and the wait for its worker has not been
    # answered - what it used is not in the children's count, and will come into it later.
    waited_us: int | str | None = None


class _Watch:
    """The meter and the clock of one trial, each reading held against the one before.

    The two are kept apart: a clock that fails does not take a good reading of the meter with it.
    `ok` is False - for good - once either gave no measure or went backwards; `known` is False once
    a reading was a number too large to be a trial's.
    """

    def __init__(self, meter, clock, seen=None):
        self._meter, self._clock = meter, clock
        self._pair, self._now = _reading(meter), _tick(clock)
        self.ok = self.started = self._pair is not None and self._now is not None
        self.known = True
        if self.ok:
            self._own0, self._kids0, self._wall0 = self._pair[0], self._pair[1], self._now
            # Where the cost starts and what the meter has already shown are two things: `seen`, a reading the
            # caller took after the first one, is held against every later reading like one of the trial's own.
            # It may be a function that gives the highest reading known to the caller by now: then it is asked
            # again at each reading, after the meter.
            self._seen = seen if callable(seen) else (lambda: seen)
            self._raise()
        self.group = 0  # what supervisors said their groups used, summed over the calls
        # The children's count, stretch by stretch (review 8148416051). A group's time may be in the children's
        # count too - but only in what that count rose by during the group's own call. What it rose by outside
        # any call is nobody's group: it is charged for itself, and a later group's time is not set against it.
        self._settled = 0.0  # microseconds charged for the children's count and the groups over the stretches closed
        self._base = self._kids0 if self.ok else 0.0  # the children's count where the open stretch began
        self.cpu = self.wall = 0  # microseconds since the start, as last read
        self.worst_cpu = self.worst_wall = 0  # the most one stretch between two readings has cost, from the first call on
        self._called, self._from = False, 0  # `_from`: the wall time at the last whole reading, where the next stretch began

    def _raise(self):
        known = _reading(self._seen)
        if known is not None:
            self._pair = (max(self._pair[0], known[0]), max(self._pair[1], known[1]))

    def enter(self):
        """A supervised call begins: the stretch before it is closed, its rise of the children's count charged whole."""
        self._called, self._from = True, self.wall
        if self.started:
            self._settled += max(self._pair[1] - self._base, 0.0) * 1_000_000
            self._base = max(self._pair[1], self._base)

    def read(self, group=0, ended=False, waited=None, said=True):
        """Read both again and keep whichever answered. False when either did not - now or at any earlier reading.

        `ended`: this is the reading after a supervised call. The call's stretch is closed with it. `waited` is
        how much of the group's time the supervisor knows to be in the children's count too (review 8153211340):
        that much is one time, charged once, and the rest of each count is charged for itself - a child of this
        process that is not the group's, before the group started or after it was gone, is not hidden behind the
        group. What was waited for is a part of both counts: said to be more than the group used, or more than
        the children's count rose by - also when that is nothing - it contradicts them (review 8154846407). Not
        said at all, it leaves the two unexplained when both rose. Either way the larger of the two is the least
        the call can have used, and what it did use is not known (`known` is False): the trial is stopped on it.

        A reading that failed is not forgotten, and it does not stop the other from being read: on
        the way out the trial is charged what the meter shows then, not what it showed before. The
        meter's two counts are kept apart in the same way: one that went down does not take the
        other's rise with it. What went down cannot be told any more (`known` is False); what rose
        stays as the least the trial has used.

        `group`: what a supervisor says the call just ended used outside this process. It is in the
        children's count if they were waited for and missing from it if not, so the trial's time is
        this process's own plus the larger of the two.
        """
        if not self.started:
            return False
        self.group += group
        parts, now = _parts(self._meter), _tick(self._clock, self._now)
        self._raise()
        pair = None
        if parts is None:  # no count at all, once the trial is open: what it used is not known (review 8130388448)
            self.known = False
        else:
            # Each count for itself: one that is there and has not gone down is kept though the other
            # is missing or lower. With either missing or lower, how much the trial used is not known.
            kept = tuple(old if new is None else max(old, new) for old, new in zip(self._pair, parts))
            if any(new is None or new < old for old, new in zip(self._pair, parts)):
                self.known = False
            else:
                pair = kept
            self._pair = kept
        # Three counts, each judged for itself: this process's own time, the children's count, and what the
        # supervisors said their groups used. The last two overlap - a group that was waited for is in the
        # children's count too - so of those that are sound only the larger is taken, and the own time is
        # added to it. One too large to be a trial's makes the whole not known, and takes none of the
        # others with it (reviews 8130576141, 8130765399).
        own, kids = (self._pair[0] - self._own0) * 1_000_000, (self._pair[1] - self._kids0) * 1_000_000
        sound = [part for part in (kids, self.group) if part <= _MOST]
        rise = max(self._pair[1] - self._base, 0.0) * 1_000_000  # of the children's count, in the open stretch
        told = True
        if ended:
            mine = group if group <= _MOST else 0
            # (the half is the rounding of a count kept in seconds)
            if type(waited) is int and 0 <= waited <= rise + 0.5 and waited <= mine and group <= _MOST:
                self._settled += mine + rise - waited
            else:
                self._settled += max(rise, mine)
                # Not said: both rose, and how much of one is the other is not known. Said, and not a part of
                # both counts: the three contradict each other. (`said` False: the supervisor gave no answer
                # at all - the guard fails the trial on that, by its own name for it.)
                told = not said or (waited is None and not (rise > 0 and mine > 0))
            self._base, rise = max(self._pair[1], self._base), 0.0
        charged = self._settled + rise
        least = (own if own <= _MOST else 0) + (charged if len(sound) == 2 else max(sound, default=0))
        if own > _MOST or len(sound) < 2 or least > _MOST or not told:
            self.known = False
            least = min(least, _MOST)
            self.cpu = max(self.cpu, round(least))
        else:
            cpu = round(least)
            # (Before the first call no hand was dealt: what it took to come here - the wait for the run before, the
            # book, the registration - is not what the next hand is expected to take. It is off what is left all the same.)
            self.worst_cpu, self.cpu = max(self.worst_cpu, cpu - self.cpu) if self._called else 0, cpu
        self._passed(now)
        self.worst_wall, self._from = max(self.worst_wall, self.wall - self._from) if self._called else 0, self.wall
        self.ok = self.ok and pair is not None and now is not None and self.known
        return self.ok

    def _passed(self, now):
        if now is None:
            return
        wall = (now - self._wall0) * 1_000_000
        if not wall <= _MOST:
            self.known = False
        else:
            self.wall, self._now = round(wall), now

    def tick(self):
        """Read the clock alone once more, within a stretch. False as `read` is."""
        now = _tick(self._clock, self._now)
        self._passed(now)
        self.ok = self.ok and now is not None and self.known
        return self.ok


FIRST_TRIAL = "CASH-01 first small trial"  # the one name it is written under, whatever it is called or started as
_SHA = re.compile(r"[0-9a-f]{40}")


def run_first_trial(book, trial_id, budget, roles, allowance, step, *, supervisor=None, **more) -> Outcome:
    """`run_trial`, for the first small trial: it is started once, and the book remembers across reopening.

    Issue #1, comment 8131011964. Before the first callback, and in the transaction that opens the
    trial, `FIRST_TRIAL` is written with the task, the full version and the run the supervisor was
    made for. Once it is there this entry opens nothing - not under another trial id, not for another
    run, not at another version, not after a crash - and what the first start used stays as booked.
    A start that is refused before anything is opened (no supervisor, cores, quota, allowance) writes
    nothing and may be tried again. Other trials go through `run_trial` as before.

    The memory is the book's: this holds for one book file, which is why a trial has one.
    """
    labels = tuple(getattr(supervisor, name, None) for name in ("task", "version", "run_id"))
    if not all(type(x) is str and 0 < len(x) <= 200 and x.isprintable() for x in labels) or not _SHA.fullmatch(labels[1]):
        return Outcome(REFUSED, "unlabelled")
    return run_trial(book, trial_id, budget, roles, allowance, step, supervisor=supervisor, once=(FIRST_TRIAL, *labels), **more)


def run_trial(book, trial_id, budget, roles, allowance, step, *, supervisor=None, meter=process_meter, clock=time.monotonic,
              chunk=1, cores=bound_cores, once=None, seen=None, held=None, bound=None) -> Outcome:
    """Have `supervisor` call `step(request, train_seeds, train_opponents, permit)` until a limit, the end, or a failure.

    The step must call `permit()` before every hand and train that hand only
    if it answers True. It returns how many hands it trained, which must be
    the number of permits it was given. Every trial is booked.
    """
    if code := _input_error(trial_id, budget, roles, allowance, chunk):
        return Outcome(REFUSED, code)
    if not callable(step):
        return Outcome(REFUSED, "bad_step")
    try:  # a hard stop cannot be promised from inside the process that is to be stopped
        able = supervisor is not None and callable(supervisor.call) and supervisor.ready() is True
    except Exception:  # noqa: BLE001 - not known to be able is not able
        able = False
    if not able:
        return Outcome(REFUSED, "supervisor_missing")
    try:
        on = cores()
    except Exception:  # noqa: BLE001 - not known is not one
        on = None
    if not _whole(on, 1, CORES):
        return Outcome(REFUSED, "cores_unbound")
    watch = _Watch(meter, clock, seen)
    if not watch.ok:
        return Outcome(REFUSED, "quota_unknown")
    if code := book.open(trial_id, budget, allowance, once):
        return Outcome(REFUSED, code)

    cpu_limit, hands = budget.cpu_seconds * 1_000_000, 0
    calls = _Calls(supervisor)

    def loose():
        """Whether what the caller holds this trial to (`held`: a callable that gives None while it stands) no
        longer does - or cannot be asked."""
        if held is None:
            return False
        try:
            return held() is not None
        except Exception:  # noqa: BLE001
            return True

    def tied():
        """Whether what must stand at the very moment something is let go does, by `bound`: a callable that gives None while
        it does. It is asked after a clock was read, here and by whoever lets it go, so it is the caller's to see to that it
        only looks at what is in memory, a fixed number of things. Once it did not stand it does not any more."""
        if bound is not None and not call["void"]:
            try:
                call["void"] = bound() is not None
            except Exception:  # noqa: BLE001 - what cannot be asked is not known to stand
                call["void"] = True
        return not call["void"]
    # the call in progress; `live` is the one permit that counts, `slack` what the clock went on by while two clocks were set
    # against each other, `void` whether `tied` ever said no
    call = {"granted": 0, "left": 0, "live": None, "barred": None, "slack": 0, "void": False}

    def closed(state, code, whole=False):
        """Book what is known to be used, rounded up to a millisecond - or, `whole`, the budget if that is more.

        If what was used cannot be told at all the trial is closed as `unknown`, which stops the book.

        With it go the lines of the trial's calls (CASH-10C). A trial that would have ended well and whose records
        are not its calls - one missing, altered, or of another use than the guard was told - or stand in the book
        already has not: `call_unrecorded`, `call_on_record`. What it used is booked as measured; one that failed
        keeps its own reason.
        """
        cpu_ms, booked = -(-watch.cpu // 1000), hands + call["granted"]
        if whole or not watch.known:
            cpu_ms, booked = max(cpu_ms, budget.cpu_seconds * 1000), max(booked, budget.hands)
        if not watch.known:
            state, code = FAILED, "usage_unknown"
        lines, sound = calls.lines()
        if not sound and state != FAILED:
            state, code = FAILED, "call_unrecorded"
        try:
            done = book.settle(trial_id, _UNKNOWN if code in _UNTOLD else state, code, booked, cpu_ms, *((lines,) if lines else ()))
        except _OnRecord:  # another call's: not written a second time, and nothing is made of these. What was used is booked
            if state != FAILED:
                state, code = FAILED, "call_on_record"
            done = book.settle(trial_id, _UNKNOWN if code in _UNTOLD else state, code, booked, cpu_ms)
        if not done:
            # The book does not say how this trial ended. What is returned is what was measured; what the
            # book holds may be the trial still open. Either way nothing is to start before it is looked at.
            return Outcome(FAILED, "settle_unconfirmed", hands, cpu_ms)
        return Outcome(state, code, hands, cpu_ms)

    def limit():
        """The code of the limit that is reached, or that the dearest stretch seen so far would take the trial over."""
        if watch.cpu >= cpu_limit or watch.cpu + watch.worst_cpu > cpu_limit:
            return "cpu_limit"
        if watch.wall >= cpu_limit or watch.wall + watch.worst_wall > cpu_limit:
            return "wall_limit"
        return "hand_limit" if hands + call["granted"] >= budget.hands else None

    def over():
        if watch.cpu > cpu_limit:
            return "cpu_overrun"
        return "wall_overrun" if watch.wall > cpu_limit else None

    def barred(also=None):
        """Why nothing more may be begun or given leave for now, as `closed` takes it, or None.

        What the caller holds the trial to is asked after a reading: it may have changed at that (review 8176299883).
        But asking takes time, the accounts and the files (review of f0d9629), and nothing is begun in time that is gone
        by then: so the clock comes last, read alone, and after it nothing is asked of anybody but `tied`, which is in memory
        and has a fixed most to it: what became another at that very look is seen (review of c274492). `also`: something more
        of the caller's, asked with what it holds the trial to.

        The meter is not read again after the asking. On the one core all of this is bound to nothing uses the processor
        for longer than the clock shows, and the limit is the same number for both."""
        if not watch.read():
            return FAILED, "meter_failed", True
        if why := reached():
            return why
        if loose() or (also is not None and also() is not True):
            return FAILED, "not_held"  # what was used is booked; nothing more is begun
        return None if held is None and also is None and bound is None else at_last()

    def at_last():
        """The clock, alone, and then only what is in memory."""
        if not watch.tick():
            return FAILED, "meter_failed", True
        return reached() or (None if tied() else (FAILED, "not_held"))

    def reached():
        if code := over():
            return FAILED, code
        return (STOPPED, code) if (code := limit()) else None

    def issue():
        """A permit for one call. It answers for that call alone: kept, it is worth nothing in the next.

        `also`, for whoever hands the call on: what it holds the hand to itself, asked where `held` is, before the clock.
        `permit.left()`, for the same: the microseconds of (processor, clock) that are left as it is asked - what it
        did since it was called is off them - or None when nothing is to be begun any more. `mark`, given with it, is called
        right before the last look at the clock, for who goes by a clock of its own: from what that showed then, no more is
        left than is said here.

        And for whoever lets the hand go: `permit.stands()`, `tied` as of now, to be asked when it has read its own clock for
        the last time. A yes that was said and not let go stays counted. `permit.unbegun(late)`: no group was made for this call, as its time was gone or (not `late`) it stood no more;
        `line`: whether the supervisor has a record of it all the same."""
        def permit(*, also=None):
            if call["live"] is not permit or call["left"] <= 0 or barred(also) is not None:
                if call["live"] is permit:
                    call["left"] = 0  # once refused, refused for the rest of the call
                return False
            call["granted"], call["left"] = call["granted"] + 1, call["left"] - 1
            return True

        def left(mark=None):
            if call["live"] is not permit:
                return None
            call["barred"] = barred()
            if call["barred"] is None and mark is not None:
                before = watch.wall
                mark()
                call["barred"], call["slack"] = at_last(), watch.wall - before
            return None if call["barred"] else (cpu_limit - watch.cpu, cpu_limit - watch.wall)

        def unbegun(late, line=True):
            if call["live"] is permit and not call["granted"] and not call["barred"]:
                call["left"], call["unmade"] = 0, line
                call["barred"] = (reached() or (STOPPED, "wall_limit")) if late and tied() else (FAILED, "not_held")

        permit.left, permit.stands, permit.unbegun = left, tied, unbegun
        call["live"] = permit
        return permit

    while True:
        if why := barred():
            return closed(*why)
        request = min(chunk, budget.hands - hands)
        call.update(granted=0, left=request, barred=None, slack=0, unmade=False)
        args = (request, roles.train_seeds, roles.train_opponents, issue())
        try:  # the hard limits are the supervisor's: what is left of each, in microseconds
            watch.enter()
            said = supervisor.call(step, args, cpu_limit - watch.cpu, cpu_limit - watch.wall)
            told = (type(said) is Supervised and said.ended in ("returned", "raised", "stopped")
                    and type(said.group_gone) is bool and _whole(said.cpu_us))
            least, waited = (said.cpu_us, said.waited_us) if told else (0, None)
        except Exception as failed:  # noqa: BLE001 - its text may quote hands and is not passed on
            told, least, waited = False, getattr(failed, "least_cpu_us", 0), None  # what its group is known to have used, at least
            least = least if _whole(least) else 0
        call.update(left=0, live=None)  # no permit of this call is good any longer
        if not call["barred"] or call["unmade"]:  # (told that nothing is left, whoever hands calls on made none: there is no
            calls.told.append(least if told and not call["unmade"] else None)  # record of it. One without a group has no figure)
        waiting = told and waited == "not_yet"
        measured = watch.read(least, True, 0 if waiting else waited, told)
        if not told:  # whether the step ran, runs still or was stopped is not known
            return closed(FAILED, "supervisor_failed", whole=True)
        if not said.group_gone:  # something it started may still be using the processor
            return closed(FAILED, "group_not_stopped", whole=True)
        if waiting:
            # Its time would be counted again when the wait is answered, in whatever is measured then (review
            # 8204409884). The trial ends here, with no less than its budget taken, and the book takes no new one.
            watch.known = False
            return closed(FAILED, "usage_unknown", whole=True)
        if not measured:
            return closed(FAILED, "meter_failed", whole=True)
        if said.ended == "stopped":  # at a hard limit: nothing more is asked of the step, and nothing is completed
            if code := over():  # stopped, but late: past the limit is a failure, whoever says it was a stop
                return closed(FAILED, code, whole=True)
            code = "cpu_limit" if watch.cpu >= cpu_limit else "wall_limit" if watch.wall + call["slack"] >= cpu_limit else None
            return closed(STOPPED, code, whole=True) if code else closed(FAILED, "supervisor_stopped", whole=True)
        trained = said.value
        if said.ended == "returned" and (type(trained) is not int or trained != call["granted"]):
            return closed(FAILED, "step_overran" if _whole(trained, call["granted"] + 1) else "bad_step", whole=True)
        done = call["granted"] == 0
        hands += call["granted"]
        call["granted"] = 0
        if code := over():  # on every way out: a trial that is over its time has not succeeded
            return closed(FAILED, code)
        if call["void"] and not call["barred"]:
            return closed(FAILED, "not_held")  # nothing was let go on it, and nothing is built on the rest
        if said.ended == "raised":
            # (Not begun, for the reason that was given when what is left was asked: that is why it ends, and no step failed.)
            return closed(*call["barred"]) if done and call["barred"] else closed(FAILED, "step_failed")
        if done:
            code = limit()
            return closed(STOPPED, code) if code else closed(COMPLETED, COMPLETED)
