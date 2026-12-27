"""CASH-01 step 4: what stands between a training step and the processor - limits, a book of trials, separate roles.

Issue #1, comment 8126962273. Nothing here trains. `run_trial` is given a
callback that would train a few hands and calls it under these rules; in the
tests the callback does nothing and the clocks are made up. No trial is
started by this module on its own, and none has been.

A trial is one core for at most 1800 seconds or 1000 training hands,
whichever comes first (`CPU_LIMIT_SECONDS`, `HAND_LIMIT`, one core). A budget
may ask for less, never for more.

  processor   `meter()` gives (this process, its finished children) in
              seconds; the two are added. The wall clock `clock()` is held
              to the same number of seconds. A reading that is not a pair of
              finite, non-negative numbers, or that runs backwards, is not
              a measure: before the start the trial is refused
              (`quota_unknown`); after it the trial is closed as failed and
              charged its whole budget, as is one whose callback claims
              more hands than it was asked for.
  hands       the callback is asked for at most `chunk` hands at a time and
              never for more than are left. It answers how many it trained:
              0 for "done", more than asked is a failure.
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


def _whole(value, low=0, high=_INT64):
    return type(value) is int and low <= value <= high


def _reading(meter):
    """Total processor seconds, or None when the meter gave no measure."""
    try:
        pair = meter()
        if type(pair) is not tuple or len(pair) != 2:
            return None
        if any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in pair):
            return None
        return pair[0] + pair[1]
    except Exception:  # noqa: BLE001 - a meter that fails measures nothing
        return None


def _tick(clock):
    try:
        now = clock()
        return now if type(now) in (int, float) and math.isfinite(now) else None
    except Exception:  # noqa: BLE001 - as above
        return None


def _names(value, kind):
    return (type(value) is tuple and len(value) > 0 and len(set(value)) == len(value)
            and all(_whole(x) if kind is int else (type(x) is str and x != "") for x in value))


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
            whole = state == _OPEN or used_ms < 0  # never closed, or closed without a measure of what it used
            cpu += budget_cpu * 1000 if whole else used_ms
            hands += budget_hands if whole else used_hands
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


def run_trial(book, trial_id, budget, roles, allowance, step, *, meter=process_meter, clock=time.monotonic, chunk=1) -> Outcome:
    """Call `step(request, train_seeds, train_opponents)` until a limit, the end, or a failure; every trial is booked."""
    if code := _input_error(trial_id, budget, roles, allowance, chunk):
        return Outcome(REFUSED, code)
    if not callable(step):
        return Outcome(REFUSED, "bad_step")
    start, began = _reading(meter), _tick(clock)
    if start is None or began is None:
        return Outcome(REFUSED, "quota_unknown")
    if code := book.open(trial_id, budget, allowance):
        return Outcome(REFUSED, code)

    hands, used, last = 0, 0.0, start

    def closed(state, code, whole=False):
        cpu_ms = -1 if whole else math.ceil(round(used * 1000, 3))  # rounded up to a millisecond
        book.settle(trial_id, state, code, hands, cpu_ms)
        return Outcome(state, code, hands, budget.cpu_seconds * 1000 if whole else cpu_ms)

    while True:
        if used >= budget.cpu_seconds:
            return closed(STOPPED, "cpu_limit")
        now = _tick(clock)
        if now is None or now < began:
            return closed(FAILED, "meter_failed", whole=True)
        if now - began >= budget.cpu_seconds:
            return closed(STOPPED, "wall_limit")
        if hands >= budget.hands:
            return closed(STOPPED, "hand_limit")
        request = min(chunk, budget.hands - hands)
        try:
            trained = step(request, roles.train_seeds, roles.train_opponents)
            fault = None
        except Exception:  # noqa: BLE001 - its text may quote hands and is not passed on
            trained, fault = 0, "step_failed"
        total = _reading(meter)
        if total is None or total < last:
            return closed(FAILED, "meter_failed", whole=True)
        used, last = total - start, total
        if fault:
            return closed(FAILED, fault)
        if not _whole(trained, 0, request):  # how many hands it really trained is not known
            return closed(FAILED, "step_overran" if _whole(trained, request + 1) else "bad_step", whole=True)
        if trained == 0:
            return closed(COMPLETED, COMPLETED)
        hands += trained
