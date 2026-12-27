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
  processor   `meter()` gives (this process, its finished children) in
              seconds; the two are added. The wall clock `clock()` is held
              to the same number of seconds. A reading that is not a pair of
              finite, non-negative numbers with a finite sum is not a
              measure, nor is one in which either number, or the clock, is
              lower than the reading before: before the start the trial is
              refused (`quota_unknown`); after it the trial is closed as
              failed and charged its whole budget - or what it is known to
              have used, if that is more.
  hands       the callback is asked for at most `chunk` hands at a time and
              never for more than are left, and is handed `permit`. It must
              call `permit()` before every hand. Each call reads the meter
              and the clock and answers False once a limit is reached, or
              would be passed if the next hand cost what the dearest one so
              far did - so a large chunk is stopped inside the call, not
              after it (review 8128229048). The callback answers how many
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
              whole budget.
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

import math
import os
import sqlite3
import time
from dataclasses import dataclass

CPU_LIMIT_SECONDS = 1800
HAND_LIMIT = 1000
CORES = 1

REFUSED, COMPLETED, STOPPED, FAILED = "refused", "completed", "stopped", "failed"
_OPEN = "open"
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


def _tick(clock, last=None):
    try:
        now = clock()
        if type(now) not in (int, float) or not math.isfinite(now) or (last is not None and now < last):
            return None
        return now
    except Exception:  # noqa: BLE001 - as above
        return None


def _micro(seconds):
    """Whole microseconds: the limits are compared in these, so that 0.1 added nine times is not over 0.9."""
    return round(seconds * 1_000_000)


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


class TrialBook:
    """Every trial ever opened, in one SQLite file. One writer."""

    def __init__(self, path):
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS trial ("
            " trial_id TEXT PRIMARY KEY, state TEXT NOT NULL, code TEXT NOT NULL,"
            " budget_cpu_seconds INTEGER NOT NULL, budget_hands INTEGER NOT NULL,"
            " hands INTEGER NOT NULL, cpu_ms INTEGER NOT NULL) STRICT")

    def close(self):
        self._db.close()

    def trials(self):
        return self._db.execute("SELECT * FROM trial ORDER BY rowid").fetchall()

    def charged(self):
        """(processor milliseconds, hands) taken off the allowance so far: open trials count for their whole budget."""
        cpu = hands = 0
        for _, state, _, budget_cpu, budget_hands, used_hands, used_ms in self.trials():
            cpu += budget_cpu * 1000 if state == _OPEN else used_ms
            hands += budget_hands if state == _OPEN else used_hands
        return cpu, hands

    def open(self, trial_id, budget, allowance):
        """Open the trial if its id is new and its budget fits what is left; the code of the refusal otherwise."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            if self._db.execute("SELECT 1 FROM trial WHERE trial_id = ?", (trial_id,)).fetchone():
                self._db.execute("ROLLBACK")
                return "trial_exists"
            cpu, hands = self.charged()
            if cpu + budget.cpu_seconds * 1000 > allowance.cpu_seconds * 1000 or hands + budget.hands > allowance.hands:
                self._db.execute("ROLLBACK")
                return "allowance_exhausted"
            self._db.execute("INSERT INTO trial VALUES (?, ?, ?, ?, ?, 0, 0)",
                             (trial_id, _OPEN, _OPEN, budget.cpu_seconds, budget.hands))
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise
        return None

    def settle(self, trial_id, state, code, hands, cpu_ms):
        done = self._db.execute("UPDATE trial SET state = ?, code = ?, hands = ?, cpu_ms = ? WHERE trial_id = ? AND state = ?",
                                (state, code, hands, cpu_ms, trial_id, _OPEN))
        if done.rowcount != 1:
            raise RuntimeError("trial not open")


class _Watch:
    """The meter and the clock of one trial, each reading held against the one before."""

    def __init__(self, meter, clock):
        self._meter, self._clock = meter, clock
        self._pair, self._now = _reading(meter), _tick(clock)
        self.ok = self._pair is not None and self._now is not None
        if self.ok:
            self._cpu0, self._wall0 = self._pair[0] + self._pair[1], self._now
        self.cpu = self.wall = 0  # microseconds since the start, as last read
        self.worst_cpu = self.worst_wall = 0  # the most one stretch between two readings has cost

    def read(self):
        """Read both again. False - and never True again - when either gives no measure or has gone backwards."""
        if not self.ok:
            return False
        pair, now = _reading(self._meter, self._pair), _tick(self._clock, self._now)
        if pair is None or now is None:
            self.ok = False
            return False
        cpu, wall = _micro(pair[0] + pair[1] - self._cpu0), _micro(now - self._wall0)
        self.worst_cpu, self.worst_wall = max(self.worst_cpu, cpu - self.cpu), max(self.worst_wall, wall - self.wall)
        self._pair, self._now, self.cpu, self.wall = pair, now, cpu, wall
        return True


def run_trial(book, trial_id, budget, roles, allowance, step, *, meter=process_meter, clock=time.monotonic, chunk=1,
              cores=bound_cores) -> Outcome:
    """Call `step(request, train_seeds, train_opponents, permit)` until a limit, the end, or a failure; all is booked.

    The step must call `permit()` before every hand and train that hand only
    if it answers True. It returns how many hands it trained, which must be
    the number of permits it was given.
    """
    if code := _input_error(trial_id, budget, roles, allowance, chunk):
        return Outcome(REFUSED, code)
    if not callable(step):
        return Outcome(REFUSED, "bad_step")
    try:
        bound = cores()
    except Exception:  # noqa: BLE001 - not known is not one
        bound = None
    if not _whole(bound, 1, CORES):
        return Outcome(REFUSED, "cores_unbound")
    watch = _Watch(meter, clock)
    if not watch.ok:
        return Outcome(REFUSED, "quota_unknown")
    if code := book.open(trial_id, budget, allowance):
        return Outcome(REFUSED, code)

    cpu_limit, hands, granted, left = budget.cpu_seconds * 1_000_000, 0, 0, 0

    def closed(state, code, whole=False):
        """Book what is known to be used, rounded up to a millisecond - or, `whole`, the budget if that is more."""
        cpu_ms, booked = -(-watch.cpu // 1000), hands + granted
        if whole:
            cpu_ms, booked = max(cpu_ms, budget.cpu_seconds * 1000), max(booked, budget.hands)
        book.settle(trial_id, state, code, booked, cpu_ms)
        return Outcome(state, code, hands, cpu_ms)

    def limit():
        """The code of the limit that is reached, or that the dearest stretch seen so far would take the trial over."""
        if watch.cpu >= cpu_limit or watch.cpu + watch.worst_cpu > cpu_limit:
            return "cpu_limit"
        if watch.wall >= cpu_limit or watch.wall + watch.worst_wall > cpu_limit:
            return "wall_limit"
        return "hand_limit" if hands + granted >= budget.hands else None

    def over():
        if watch.cpu > cpu_limit:
            return "cpu_overrun"
        return "wall_overrun" if watch.wall > cpu_limit else None

    def permit():
        nonlocal granted, left
        if left <= 0 or not watch.read() or limit():
            left = 0  # once refused, refused for the rest of this call
            return False
        granted, left = granted + 1, left - 1
        return True

    while True:
        if not watch.read():
            return closed(FAILED, "meter_failed", whole=True)
        if code := over():
            return closed(FAILED, code)
        if code := limit():
            return closed(STOPPED, code)
        granted, left = 0, min(chunk, budget.hands - hands)
        request = left
        try:
            trained = step(request, roles.train_seeds, roles.train_opponents, permit)
            fault = None
        except Exception:  # noqa: BLE001 - its text may quote hands and is not passed on
            trained, fault = None, "step_failed"
        left = 0  # a permit kept after the call is worth nothing
        if not watch.read():
            return closed(FAILED, "meter_failed", whole=True)
        if fault is None and (type(trained) is not int or trained != granted):  # what it really trained is not known
            return closed(FAILED, "step_overran" if _whole(trained, granted + 1) else "bad_step", whole=True)
        hands, done, granted = hands + granted, granted == 0, 0
        if code := over():  # on every way out: a trial that is over its time has not succeeded
            return closed(FAILED, code)
        if fault:
            return closed(FAILED, fault)
        if done:
            code = limit()
            return closed(STOPPED, code) if code else closed(COMPLETED, COMPLETED)
