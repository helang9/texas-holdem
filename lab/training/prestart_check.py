"""CASH-05D: the check before a start - what a run is, held item by item against the one list it was fixed in.

Issue #1, plan 8162722153 (4). Reads only. It starts nothing, books nothing, runs nothing again, and what it gives
back is not a leave to start: an entry checks its share and its names again, in the transaction that registers the
run (`ledger_audit`). A check that finds nothing in the way says so and no more.

`prestart` takes what one run is said to be from three places - the list it was fixed in (`Listed`), the plan the
entry would be given, and the supervisor made for it - with the book and the records beside the book, and holds
them against each other:

  task, run_id, version   one text in all three; the version a full commit. The run and its trial are names not
                          taken, in the book or on record.
  depends_on, inputs      the plan's are the list's, each dependency a full commit.
  budget                  the plan's budget is the list's.
  isolation               what the supervisor's system says it lacks (`GroupSupervisor.missing`): process groups
                          of its own, a whole group's processor time, a kill that can be confirmed, one core, no
                          network, no credentials. Lacking any is a gap; so is a supervisor that cannot say.
  records                 the records given are a fixed tuple of `Earlier`, and hold every record the project has
                          on file (`ledger_audit.ON_RECORD`): an empty history does not stand for them.
  share                   `ledger_audit.audit`'s own sums: a record given twice counted once, a run that failed
                          counted like one that did not, a use only partly known leaving its share's balance
                          unknown - a gap, with the least that is known - and the share holding the budget asked.
  book                    nothing in the book stops it: no run left, no trial open, no halt, no closing
                          unconfirmed, no two records of one run that differ. The first trial's one start not used.
  reclaimed               every call this supervisor has on record ended in a way that is known and left its
                          group confirmed gone, under this run's labels. None yet is none against it.
  entry                   `ledger_audit.entry_error`, as the entry itself would be answered before it registers.

Each item is `held`, a `gap` (something is not known, or not there) or a `conflict` (two things that should be one
are two). `clear` is all of them held. `evidence` is what can be checked by someone else: the sums, the balances,
the names taken, what waits, what is lacking.
"""

from dataclasses import dataclass

from .group_supervisor import REQUIRED
from .ledger_audit import ON_RECORD, Earlier, audit, entry_error
from .t0_entry import _SHA, SHARES, Plan
from .trial_guard import Budget

ITEMS = ("task", "run_id", "version", "depends_on", "inputs", "budget", "isolation", "records", "share", "book", "reclaimed",
         "entry")
HELD, GAP, CONFLICT = "held", "gap", "conflict"
_ENDS = ("returned", "raised", "stopped")  # how a call may be known to have ended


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


def _text(value):
    return type(value) is str and bool(value) and value.isprintable() and len(value) <= 300


def _one(values, full=False):
    """One text said in every place: (state, what)."""
    if any(not _text(value) or (full and not _SHA.fullmatch(value)) for value in values):
        return GAP, "not_said"
    return (HELD, "") if len(set(values)) == 1 else (CONFLICT, "differs")


def _texts(value, full=False):
    return type(value) is tuple and all(_text(one) and (not full or _SHA.fullmatch(one)) for one in value)


def prestart(listed, plan, book, name, budget, supervisor, history, on_record=ON_RECORD) -> Checked:
    """See the module. Never raises for what it is given; reads the book and asks the supervisor's system what it
    lacks, and nothing else."""
    found, evidence = dict.fromkeys(ITEMS, (GAP, "not_checked")), []
    if type(listed) is not Listed or type(plan) is not Plan:
        found = dict.fromkeys(ITEMS, (GAP, "bad_input"))
        return _checked(found, evidence)
    said = lambda key: getattr(supervisor, key, None)
    found["task"] = _one((listed.task, plan.task, said("task")))
    found["run_id"] = _one((listed.run_id, plan.run_id, said("run_id")))
    found["version"] = _one((listed.version, plan.version, said("version")), full=True)
    trial = f"{plan.kind}:{name}" if _text(plan.kind) and _text(name) else None
    if found["run_id"][0] == HELD and (listed.kind != plan.kind or listed.trial != trial or listed.first is not plan.first):
        found["run_id"] = (CONFLICT, "another_trial")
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
    # the records: fixed, well made, and none of the project's own left out
    try:
        history = tuple(history)
    except TypeError:
        history = None
    try:
        on_file = tuple(on_record)
    except TypeError:
        on_file = None
    if history is None or on_file is None or any(type(one) is not Earlier for one in (*history, *on_file)):
        found["records"] = (GAP, "bad_history")
    elif any(one not in history for one in on_file):
        found["records"] = (GAP, "records_left_out")
    else:
        found["records"] = (HELD, "")
    evidence.append(("records", (len(history or ()), len(dict.fromkeys(history or ())))))  # given, and when each is counted once
    kind = plan.kind if type(plan.kind) is str and plan.kind in SHARES else None
    try:
        seen = audit(book, history if history is not None else (None,))
    except Exception:  # noqa: BLE001 - a book that cannot be read is not known to hold anything
        seen = None
    if seen is None or kind is None:
        found["share"] = found["book"] = (GAP, "book_unverifiable" if kind else "bad_kind")
    else:
        evidence.extend([("used_ms", tuple(sorted(seen.used_ms.items()))), ("left_ms", tuple(sorted(seen.left_ms.items()))),
                         ("unknown", tuple(sorted(seen.unknown.items()))), ("stops", seen.stops), ("waiting", seen.waiting),
                         ("names", seen.names), ("first_taken", seen.first_taken)])
        if seen.stops:
            found["book"] = (CONFLICT, ",".join(dict.fromkeys(code for code, _ in seen.stops)))
        elif plan.first and seen.first_taken:
            found["book"] = (CONFLICT, "started_before")
        else:
            found["book"] = (HELD, "")
        if found["run_id"][0] == HELD and (plan.run_id in seen.names or trial in seen.names):
            found["run_id"] = (CONFLICT, "run_on_record" if plan.run_id in seen.names else "trial_on_record")
        left = seen.left_ms[kind]
        if seen.unknown[kind]:
            found["share"] = (GAP, "balance_unknown")  # the least known is in the evidence; the rest is not known
        elif left is None:
            found["share"] = (GAP, "balance_not_told")  # the book is stopped: no share has a balance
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
        try:
            bad = [line for line in lines if (line["task"], line["version"], line["run_id"]) != labels
                   or line["ended"] not in _ENDS or line["group_gone"] is not True or type(line["cpu_us"]) is not int]
        except Exception:  # noqa: BLE001
            bad = [None]
        found["reclaimed"] = (HELD, "") if not bad else (CONFLICT, "group_not_known_gone")
        evidence.append(("calls", (len(lines), len(bad))))
    try:
        code = entry_error(plan, book, name, budget, supervisor, history if history is not None else (None,))
    except Exception:  # noqa: BLE001
        code = "unverifiable"
    found["entry"] = (HELD, "") if code is None else (CONFLICT, code)
    return _checked(found, evidence)


def _checked(found, evidence):
    items = tuple((item, *found[item]) for item in ITEMS)
    gaps = tuple(item for item, state, _ in items if state != HELD)
    return Checked(not gaps, items, gaps, tuple(evidence))
