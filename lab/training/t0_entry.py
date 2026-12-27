"""CASH-02A: the one way a measured run (T0) is started - off by default, on one book, within its own share.

Issue #1, comment 8132134110. NOT RELEASED: `run_t0` refuses unless its plan
says `enabled=True`, and no plan in this repository does. Nothing has been
run through it but made-up groups on made-up clocks.

A `Plan` is fixed before the run: what it is for (`kind`), the task, the full
commit it was reviewed at, the run, the one book it is booked in, and the
names of what it depends on and is given. `run_t0` then

  refuses, before anything is opened, when the plan is off or malformed, the
    book is not the plan's book, the supervisor was made for another task,
    version or run, the book has been halted, or the kind's share is used up;
  measures everything from there to the end as one trial of `run_trial` (or
    `run_first_trial`): this process's own time plus the larger of the
    children's count and what the supervisor's groups used - a parent's
    200 ms and a group's 500 ms that the children's count shows too are
    700 ms, also when the run fails;
  books the run under its kind. The 24 core-hours are three shares that do
    not lend to each other: speed tests 2, cash 12, MTT 10;
  halts the book - durably, for every kind - when the run ends in a way that
    leaves anything not known: a use that is not known, an opening or a
    closing that was not confirmed, a supervisor that failed, a group not
    seen to stop. That includes a closing whose every step succeeded and
    whose last answer was lost: the book may be sound, and it is still for a
    person to say so. A halt is not lifted here and nothing is retried.

Every call returns a `Record`: the plan, how it ended, what it used and what
is left of the kind's share - for a refusal too.

What the real thing still lacks (none of it is here): a host for
`CgroupSystem` (fork into the group, empty environment, no network, one
core, the channel); proof on the machine of those four; removal of a group's
directory; a reading of this module's own time before the trial is opened
(the checks above run before the meter starts).
"""

import os
import re
import sqlite3
from dataclasses import dataclass

from .trial_guard import FAILED, REFUSED, Allowance, Outcome, run_first_trial, run_trial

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


def _plan_error(plan):
    if type(plan) is not Plan:
        return "bad_plan"
    if plan.enabled is not True:
        return "disabled"
    texts = (plan.task, plan.run_id, plan.book_path, *plan.depends_on, *plan.inputs)
    if plan.kind not in SHARES or type(plan.depends_on) is not tuple or type(plan.inputs) is not tuple:
        return "bad_plan"
    if any(type(x) is not str or not x or not x.isprintable() or len(x) > 300 for x in texts):
        return "bad_plan"
    if type(plan.version) is not str or not _SHA.fullmatch(plan.version) or any(not _SHA.fullmatch(x) for x in plan.depends_on):
        return "bad_plan"
    return None if os.path.isabs(plan.book_path) and type(plan.first) is bool else "bad_plan"


def _halts(db):
    """The reasons the book was halted for, or None when that cannot be read."""
    try:
        rows = db.execute("SELECT trial_id, reason FROM halt ORDER BY rowid").fetchall()
        count = db.execute("SELECT count(*) FROM halt").fetchall()
    except sqlite3.Error:
        return None
    return rows if count == [(len(rows),)] and all(type(x) is str for row in rows for x in row) else None


def _used(book, kind):
    """(milliseconds charged to this kind, to all kinds), or None when either is not known."""
    read = book._history()
    if read is None:
        return None
    mine = [row for row in read[0] if row[0].startswith(kind + ":")]
    if any(":" not in row[0] or row[0].split(":", 1)[0] not in SHARES for row in read[0]):
        return None  # a trial of no kind: whose share it took is not known
    own, every = book.charged(mine), book.charged(read[0])
    return None if own is None or every is None else (own[0], every[0], every[1])


def run_t0(plan, book, name, budget, roles, step, *, supervisor=None, **more) -> Record:
    """One measured run of `plan`, booked as `<kind>:<name>` in `book`. See the module."""
    trial_id = f"{getattr(plan, 'kind', '')}:{name}"

    def refused(code, halted=False, left=None):
        return Record(plan, trial_id, Outcome(REFUSED, code), halted, left)

    if code := _plan_error(plan):
        return refused(code)
    if type(name) is not str or not _NAME.fullmatch(name):
        return refused("bad_name")
    if os.path.realpath(getattr(book, "_path", "")) != os.path.realpath(plan.book_path):
        return refused("book_mismatch")
    if tuple(getattr(supervisor, key, None) for key in ("task", "version", "run_id")) != (plan.task, plan.version, plan.run_id):
        return refused("version_mismatch")
    db = book._db
    try:
        db.execute("CREATE TABLE IF NOT EXISTS halt (trial_id TEXT NOT NULL, reason TEXT NOT NULL) STRICT")
    except sqlite3.Error:
        return refused("book_unverifiable", True)
    halts = _halts(db)
    if halts != []:
        return refused("halted" if halts else "book_unverifiable", True)
    used = _used(book, plan.kind)
    if used is None:
        return refused("quota_unknown", True)
    own, every_ms, every_hands = used
    share = SHARES[plan.kind] * 1000
    if own + getattr(budget, "cpu_seconds", share) * 1000 > share:
        return refused("share_exhausted", False, share - own)
    # `run_trial` holds the sum of all trials against one allowance: given what the other kinds have
    # used plus this kind's share, that is this kind's trials against this kind's share - no more, and
    # nothing of another's.
    allowance = Allowance((every_ms - own) // 1000 + 1 + SHARES[plan.kind], every_hands + _HANDS)
    entry = run_first_trial if plan.first else run_trial
    outcome = entry(book, trial_id, budget, roles, allowance, step, supervisor=supervisor, **more)
    halted = outcome.code in _HALTING
    if halted:
        # Written whatever the book says of itself now: the answer is what was not confirmed.
        try:
            done = db.execute("INSERT INTO halt VALUES (?, ?)", (trial_id, outcome.code)).rowcount
            if done != 1 or (trial_id, outcome.code) not in (_halts(db) or []):
                raise sqlite3.Error
        except sqlite3.Error:
            return Record(plan, trial_id, Outcome(FAILED, "halt_unwritten", outcome.hands, outcome.cpu_ms), True, None)
    after = _used(book, plan.kind)
    return Record(plan, trial_id, outcome, halted, None if after is None or halted else share - after[0])
