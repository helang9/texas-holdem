"""CASH-11A: the one book's rows as they stand, and what a run is asked to be: what whoever writes the book and whoever judges it go by alike.

Issue #1, review 8306994050. `t0_entry` writes the rows and asks `book_judgment` of them under its lock; the judgment reads the same rows. What both
need stands here, under the two: neither the judgment nor this imports an entry, so that either can be loaded first. Nothing here writes."""

import os
import re
import sqlite3
from dataclasses import dataclass

from .trial_guard import _reading

SHARES = {"speed": 2 * 3600, "cash": 12 * 3600, "mtt": 10 * 3600}  # processor seconds of one core; 24 hours in all
_HALTING = ("usage_unknown", "supervisor_failed", "group_not_stopped", "settle_unconfirmed", "open_unconfirmed",
            "book_unverifiable", "meter_failed")
_NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
_SHA = re.compile(r"[0-9a-f]{40}")
_PENDING, _ENDED, _CLEARED = "pending", "ended", "cleared"
_HELD, _SETTLED = 1, 2  # of a tail's last column: what was left of the limit, for what nobody has measured yet; and what was
RESERVE_SECONDS = 1  # of every run's budget, kept back from the trial for what the run costs after it

# every table of a book, by what it is made with: its columns in their order, and which of them, together, no two rows have alike
# (`t0_entry`, `trial_guard`; `test_book_judgment` holds this to a book they made)
_TABLES = {
    "trial": ("trial_id state code budget_cpu_seconds budget_hands hands cpu_ms", "trial_id"),
    "once": ("name trial_id task version run_id", "name"),
    "unconfirmed": ("trial_id", "trial_id"),
    "call": ("run_id chunk trial_id line", "run_id chunk"),
    "run": ("run_id task version kind first depends_on inputs trial_id state ended", "run_id"),
    "tail": ("run_id ms over held", "run_id"),
    "handover": ("run_id own children limit_ms", "run_id"),
    "begun": ("run_id own children", "run_id"),
    "highest": ("one own children", "one"),
    "anomaly": ("seq run_id own children", "seq"),
    "halt": ("trial_id reason", ""),
}


def _as_made(db):
    """Whether each table that is there has the columns it is made with. One with no row in it says nothing of that by being read: it
    was taken for one that holds nothing, a run was registered, and only then could nothing be written (review 8306994050)."""
    for table, (columns, key) in _TABLES.items():
        there = db.execute("SELECT name, pk FROM pragma_table_info(?) ORDER BY cid", (table,)).fetchall()
        if there and ([name for name, _ in there] != columns.split() or [name for name, pk in sorted(there, key=lambda one: one[1]) if pk] != key.split()):
            return False
    return True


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


def _tails(db):
    """{run id: (milliseconds this process spent on the run outside its trial, whether that is still only held)},
    or None when it cannot be read whole."""
    try:
        rows = db.execute("SELECT run_id, ms, over, held FROM tail").fetchall()
    except sqlite3.Error:
        return None
    if any(type(run) is not str or type(ms) is not int or not 0 <= ms < 2**62 or type(over) is not int or over not in (0, 1)
           or type(held) is not int or held not in (0, _HELD, _SETTLED) for run, ms, over, held in rows) or len({row[0] for row in rows}) != len(rows):
        return None
    return {run: (ms, held) for run, ms, _, held in rows}


def _left(db):
    """{run id: (the meter's reading a settled run left, the run's budget in milliseconds)}, or None when it cannot
    be read whole."""
    try:
        rows = db.execute("SELECT run_id, own, children, limit_ms FROM handover").fetchall()
    except sqlite3.Error:
        return None
    if any(type(run) is not str or _reading(lambda pair=(own, children): pair) is None or type(limit) is not int or limit < 1
           for run, own, children, limit in rows) or len({row[0] for row in rows}) != len(rows):
        return None
    return {run: ((own, children), limit) for run, own, children, limit in rows}


def _top(db):
    """The highest reading kept in the book - (0, 0) when none is - or None when it cannot be read."""
    try:
        rows = db.execute("SELECT own, children FROM highest").fetchall()
    except sqlite3.Error:
        return None
    if len(rows) > 1 or any(_reading(lambda pair=tuple(row): pair) is None for row in rows):
        return None
    return tuple(rows[0]) if rows else (0.0, 0.0)
