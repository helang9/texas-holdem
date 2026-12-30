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
              and the clock and answers False once a limit is reached, or
              would be passed if the next hand cost what the dearest one so
              far did - so a large chunk is stopped inside the call, not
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

import fcntl
import math
import os
import re
import sqlite3
import stat
import struct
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


def _open_files():
    """{descriptor: (device, inode)} of the regular files this process has open, or None where that cannot be listed."""
    found = {}
    try:
        for name in os.listdir("/proc/self/fd"):
            try:
                one = os.stat(f"/proc/self/fd/{name}")
            except OSError:
                continue  # closed since it was listed - the listing's own descriptor is one
            if stat.S_ISREG(one.st_mode):
                found[name] = (one.st_dev, one.st_ino)
    except OSError:
        return None
    return found


_SHARED, _RESERVED = 0x40000002, 0x40000001  # where the library locks a database file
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


def _locks(kind):
    """The files this process holds a lock of `kind` on, by the bytes that say something of a database: {(file, byte)} -
    or None where that cannot be read."""
    spans = _spans(kind)
    return None if spans is None else {(file, byte) for file, _, _ in spans for byte in (_SHARED, _RESERVED, _WRITER, _KEPT) if _covers(spans, file, byte)}


_MAPS = 8  # how often it is let to read through a map, and not
_TURNS = 8  # how often a connection begins to write and lets go of it again, to be told by


def _file_of(db):
    """The file a connection is on - or None: not known, and then no path's.

    The library does not say, and no one sign does: a connection may be made on a descriptor kept from before, a file
    or a descriptor that is new here may be another opening's (reviews 8175893470, 8176299883, 8177017745), and a lock
    that is not seen is not one that is not held (review 8204409884): one line left out of the machine's table, once,
    had a used book taken for the empty one at its path. Nor may a second connection be made to the path to try them
    against each other: what lies beside the path may be another file's log or journal, and is written into the file
    there, or deleted, as it is opened.

    So it is told by what it does. It begins to write, and lets go of it, `_TURNS` times over; nothing is written. Of
    every file open here the system is asked, on the descriptor that is open already, whether this process holds the
    lock to write on it (`_writes`): while it has begun, `_LOOKS` times, and after it has let go, as often. The one
    file - or the one index of a log - that is locked in all of the first, but for one look in each turn at the most,
    and in none of the second is the connection's. Whoever else writes here meanwhile does it in its own time. Two
    such files, or none, and it is not known. In the log's mode that is the index, and which file it reads with it is
    told by its own reading (`_mapped`) and by there being no other in that mode here (`_only_one`); where neither says
    anything, by its own lock on the file (`_held_alone`); where they differ, it is not known. The path is not asked at
    all; a book somebody is writing in is not waited for."""
    try:
        if db.in_transaction:
            return None
        waits = db.execute("PRAGMA busy_timeout").fetchone()[0]
        db.execute("PRAGMA busy_timeout = 0")
        try:
            log = db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
            said = []

            def in_one_look(follow):
                if log and not said and len(follow) == 1:
                    said.extend(filter(None, (_only_one(*follow, _locks("READ")) for _ in range(_LOOKS))))

            first = _follows(_WRITER if log else _RESERVED, lambda: db.execute("BEGIN IMMEDIATE"),
                             lambda: db.execute("ROLLBACK"), in_one_look)
            if first is None or not log:
                return first
            said.extend(filter(None, (_mapped(db),)))
            if not said:
                said.extend(filter(None, (_held_alone(db),)))
            return said[0] if len(set(said)) == 1 else None
        finally:
            db.execute(f"PRAGMA busy_timeout = {int(waits)}")
    except _KeptAlone:
        raise
    except Exception:  # noqa: BLE001 - a book that cannot be begun in, a system that cannot be asked: not known
        return None


def _follows(byte, begin, end, begun=lambda follow: None):
    """The one file open here that this process holds the lock to write on at `byte` while this connection has begun,
    and not after it has ended, in every one of `_TURNS` turns - or None. `begun` is told, in each, what is left."""
    follow = None
    for _ in range(_TURNS):
        try:
            begin()
            looks = [_writes(byte) for _ in range(_LOOKS)]
            seen = {one for one in set().union(*looks) if sum(one in look for look in looks) >= _LOOKS - 1}
            follow = seen if follow is None else follow & seen
            begun(follow)
        finally:
            end()
        follow -= set().union(*(_writes(byte) for _ in range(_LOOKS)))
        if not follow:
            return None
    return next(iter(follow)) if len(follow) == 1 else None


def _held_alone(db):
    """The file of a connection in the log's mode by its own lock on it: told to keep its file to itself, it takes the
    lock to write on the file as it begins, and gives it back at its next reading once it is told not to. (The library
    lets a connection that came into the log's mode sharing go over and back.) Nothing is written. None where anyone
    else has the book open - the lock is refused then, and nobody is waited for or put out - or it was alone before."""
    if db.execute("PRAGMA main.locking_mode").fetchone()[0].lower() != "normal":
        return None

    def begin():
        db.execute("PRAGMA main.locking_mode = exclusive").fetchall()
        db.execute("BEGIN IMMEDIATE")

    def end():
        if db.in_transaction:
            db.execute("ROLLBACK")
        db.execute("PRAGMA main.locking_mode = normal").fetchall()
        db.execute("SELECT count(*) FROM main.sqlite_master").fetchall()

    try:
        return _follows(_SHARED, begin, end)
    except sqlite3.OperationalError:  # somebody else has it open
        return None
    finally:
        _given_back(end)


class _KeptAlone(Exception):
    """A connection that may still keep its file to itself: it is not to be gone on with."""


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
    """The files open here on which this process holds the lock to write at `byte`. Each is asked of the system itself,
    through a descriptor that is open, as one who is not this process would ask (`F_OFD_GETLK`): nothing is opened or
    closed - which would take this process's locks away - or locked, and there is no table to miss a line of."""
    found = set()
    for number, file in (_open_files() or {}).items():
        if file in found:
            continue
        try:
            said = fcntl.fcntl(int(number), fcntl.F_OFD_GETLK, struct.pack(_FLOCK, fcntl.F_WRLCK, os.SEEK_SET, byte, 1, 0))
            there = os.fstat(int(number))
        except OSError:
            continue  # closed since it was listed, or not one that can be asked
        kind, _, _, _, who = struct.unpack(_FLOCK, said)
        if kind == fcntl.F_WRLCK and who == os.getpid() and (there.st_dev, there.st_ino) == file:
            found.add(file)
    return found


_FLOCK = "hhqqi4x"  # `struct flock`: kind, whence, first byte, how many, whose


def _mapped(db):
    """The file a connection reads its pages from, by its own reading: let to, it reads them through a map of the file,
    which the system lists by the file itself (`/proc/self/maps`), whatever that is called by now; not let to, it takes
    the map away. The one file that is mapped once more and once less in turn, `_MAPS` times over and in every look at
    each, and that is a book in the log's mode open here - or None: it read nothing from the file (all may be in its
    log), or it is not the only one. Nothing is written."""
    allowed = db.execute("PRAGMA mmap_size").fetchone()
    if allowed is None:
        return None  # this library makes no maps
    follow = _in_the_log_s_mode()
    try:
        for _ in range(_MAPS):
            db.execute("PRAGMA mmap_size = 0")
            before = [_maps() for _ in range(_LOOKS // 2)]
            db.execute("PRAGMA mmap_size = 1048576")
            db.execute("PRAGMA shrink_memory")  # what it has in memory it would not read again
            db.execute("BEGIN")
            try:
                for table in ("trial", "once", "unconfirmed"):
                    db.execute(f"SELECT count(*) FROM {table}").fetchall()
                found = [_maps() for _ in range(_LOOKS // 2)]
            finally:
                db.execute("ROLLBACK")
            db.execute("PRAGMA mmap_size = 0")
            without = before + [_maps() for _ in range(_LOOKS // 2)]
            follow = {one for one in follow if min(look[one] for look in found) > max(look[one] for look in without)}
            if not follow:
                return None
    finally:
        db.execute(f"PRAGMA mmap_size = {int(allowed[0])}")
    return next(iter(follow)) if len(follow) == 1 else None


def _maps():
    """How often each file is mapped in this process: {(device, inode): times}."""
    found = Counter()
    with open("/proc/self/maps") as said:
        for line in said:
            _, _, _, device, inode, *_ = line.split()
            if inode != "0":
                major, minor = device.split(":")
                found[os.makedev(int(major, 16), int(minor, 16)), int(inode)] += 1
    return found


def _only_one(index, held):
    """The one book open here in the log's mode, if one look shows it kept open, no index but this, and no other such
    book - its locks seen or not: they are dropped without it - or None. By their names alone two files and two
    indexes are not told apart: names are exchanged (review 8204409884)."""
    if held is None or {one for one, byte in held if byte == _KEPT} != {index}:
        return None
    books = _in_the_log_s_mode()
    return next(iter(books)) if len(books) == 1 and (*books, _SHARED) in held else None


def _in_the_log_s_mode():
    """The files open here that say in their header that they are books in the log's mode. (Read on what is open: a file
    opened and closed takes the locks on it away. The library's own descriptor of a book can be read.)"""
    found = set()
    for number, file in (_open_files() or {}).items():
        try:
            head = os.pread(int(number), 20, 0) if file not in found else b""
        except OSError:
            continue
        if head.startswith(b"SQLite format 3\0") and head[18:] == b"\2\2":
            found.add(file)
    return found


class TrialBook:
    """Every trial ever opened, in one SQLite file. One writer."""

    def __init__(self, path):
        self._path = path
        self._db = sqlite3.connect(path, isolation_level=None)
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
        try:
            self._file = _file_of(self._db)
        except BaseException:  # broken off: no connection is left behind that may hold a lock
            self._db.close()
            raise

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

    def settle(self, trial_id, state, code, hands, cpu_ms):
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
            wanted = (trial_id, state, code, *before[0][3:5], hands, cpu_ms)
            done = db.execute("UPDATE trial SET state = ?, code = ?, hands = ?, cpu_ms = ? WHERE trial_id = ? AND state = ?",
                              (state, code, hands, cpu_ms, trial_id, _OPEN)).rowcount
            noted = db.execute("INSERT INTO unconfirmed VALUES (?)", (trial_id,)).rowcount
            after = db.execute("SELECT * FROM trial WHERE trial_id = ?", (trial_id,)).fetchall()
            if (done, noted) != (1, 1) or after != [wanted] or [tuple(map(type, row)) for row in after] != [tuple(map(type, wanted))]:
                return self._undo()
            if self.unconfirmed() != [*listed, trial_id]:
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
        self.worst_cpu = self.worst_wall = 0  # the most one stretch between two readings has cost

    def _raise(self):
        known = _reading(self._seen)
        if known is not None:
            self._pair = (max(self._pair[0], known[0]), max(self._pair[1], known[1]))

    def enter(self):
        """A supervised call begins: the stretch before it is closed, its rise of the children's count charged whole."""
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
            self.worst_cpu, self.cpu = max(self.worst_cpu, cpu - self.cpu), cpu
        if now is not None:
            wall = (now - self._wall0) * 1_000_000
            if not wall <= _MOST:
                self.known = False
            else:
                wall = round(wall)
                self.worst_wall, self.wall, self._now = max(self.worst_wall, wall - self.wall), wall, now
        self.ok = self.ok and pair is not None and now is not None and self.known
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
              chunk=1, cores=bound_cores, once=None, seen=None, held=None) -> Outcome:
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
        bound = cores()
    except Exception:  # noqa: BLE001 - not known is not one
        bound = None
    if not _whole(bound, 1, CORES):
        return Outcome(REFUSED, "cores_unbound")
    watch = _Watch(meter, clock, seen)
    if not watch.ok:
        return Outcome(REFUSED, "quota_unknown")
    if code := book.open(trial_id, budget, allowance, once):
        return Outcome(REFUSED, code)

    cpu_limit, hands = budget.cpu_seconds * 1_000_000, 0

    def loose():
        """Whether what the caller holds this trial to (`held`: a callable that gives None while it stands) no
        longer does - or cannot be asked."""
        if held is None:
            return False
        try:
            return held() is not None
        except Exception:  # noqa: BLE001
            return True
    call = {"granted": 0, "left": 0, "live": None}  # the call in progress; `live` is the one permit that counts

    def closed(state, code, whole=False):
        """Book what is known to be used, rounded up to a millisecond - or, `whole`, the budget if that is more.

        If what was used cannot be told at all the trial is closed as `unknown`, which stops the book.
        """
        cpu_ms, booked = -(-watch.cpu // 1000), hands + call["granted"]
        if whole or not watch.known:
            cpu_ms, booked = max(cpu_ms, budget.cpu_seconds * 1000), max(booked, budget.hands)
        if not watch.known:
            state, code = FAILED, "usage_unknown"
        if not book.settle(trial_id, _UNKNOWN if code in _UNTOLD else state, code, booked, cpu_ms):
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

    def issue():
        """A permit for one call. It answers for that call alone: kept, it is worth nothing in the next."""
        def permit():
            # `held` last (review 8176299883): after the reading this permit takes - what the caller holds the
            # trial to may have changed at it - and before the hand is given leave for.
            if call["live"] is not permit or call["left"] <= 0 or not watch.read() or limit() or loose():
                if call["live"] is permit:
                    call["left"] = 0  # once refused, refused for the rest of the call
                return False
            call["granted"], call["left"] = call["granted"] + 1, call["left"] - 1
            return True

        call["live"] = permit
        return permit

    while True:
        if not watch.read():
            return closed(FAILED, "meter_failed", whole=True)
        if code := over():
            return closed(FAILED, code)
        if code := limit():
            return closed(STOPPED, code)
        if loose():
            return closed(FAILED, "not_held")  # what was used is booked; nothing more is begun
        request = min(chunk, budget.hands - hands)
        call.update(granted=0, left=request)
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
            code = "cpu_limit" if watch.cpu >= cpu_limit else "wall_limit" if watch.wall >= cpu_limit else None
            return closed(STOPPED, code, whole=True) if code else closed(FAILED, "supervisor_stopped", whole=True)
        trained = said.value
        if said.ended == "returned" and (type(trained) is not int or trained != call["granted"]):
            return closed(FAILED, "step_overran" if _whole(trained, call["granted"] + 1) else "bad_step", whole=True)
        done = call["granted"] == 0
        hands += call["granted"]
        call["granted"] = 0
        if code := over():  # on every way out: a trial that is over its time has not succeeded
            return closed(FAILED, code)
        if said.ended == "raised":
            return closed(FAILED, "step_failed")
        if done:
            code = limit()
            return closed(STOPPED, code) if code else closed(COMPLETED, COMPLETED)
