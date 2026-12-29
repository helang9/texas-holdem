"""CASH-06A: two runs that go together, checked together before the first of them is registered.

Issue #1, plan 8174207159 (1). The two arms of a timing, or a trial's training and its evaluation, are one
undertaking: the first is not to take its name, its first start or its share of the budget when the second could not
follow. Each is put through `prestart_check.prestart` - on the one book, against the one reading of the records -
and then the two are held against each other:

    one book, one task, one full version, one set of dependencies;
    each with inputs named - what it is really given: schedule, line-up, snapshot, stream - a run of none is not bound;
    one kind, and one of the two pairs there are (review 8174635870): a cash trial's training, the first start,
    and its evaluation, which is none - or a timing's two arms, of the speed share, neither a first start;
    four names - two run ids, two trial names - all different;
    one state of the book under both answers (names, first start, used and left of every share);
    the share each is of with enough left for both budgets together, as frozen, before either is begun.

The two stages are fixed as they are handed in, before anything outside is read or asked (review 8174635870): what
the caller's list, a supervisor or the records' reader does to it afterwards changes nothing of what is checked -
each stage by itself and the two together are the same two. Nothing is raised for it either.

`together(...)` only reads. Its answer is not a leave to start and nothing takes it for one: an entry asks again,
itself, at the time, and registers under the book's lock on what it reads there then. A change of the book between
the answer and the registration - another's first start, a name taken, the share used - is the registration's to
find, and it does.
"""

from dataclasses import dataclass

from .prestart_check import CONFLICT, GAP, HELD, Checked, Listed, prestart
from .t0_entry import Plan
from .trial_guard import Budget

TOGETHER = ("stages", "kind", "book", "task", "version", "depends_on", "inputs", "names", "first", "state", "share")


@dataclass(frozen=True)
class Stage:
    """One of the two runs: as its list has it, as it is planned, its trial's name, its budget, its supervisor."""

    listed: Listed
    plan: Plan
    name: str
    budget: Budget
    supervisor: object


@dataclass(frozen=True)
class Joint:
    clear: bool  # both stages clear and every item of the two together held. Not a leave to start.
    stages: tuple  # each stage's `Checked`, in order; () when the stages themselves could not be taken
    items: tuple  # (item, held | gap | conflict, what) of the two together, in the order of TOGETHER
    gaps: tuple  # where it is not held: (stage number or "together", item, gap | conflict, what)
    made_up: bool = False


def loose(supervisor, plan):
    """Where a supervisor is not its plan's run's (reviews 8175502618, 8175893470): its task, its whole version, its
    run id - and its system's, which really makes the groups. None when it is the plan's in all of them. Asked
    whenever it matters - when the check of both is done, before a run is registered, before a permit, before a
    result is given - for what a supervisor says once it need not say again."""
    try:
        for item, what in (("task", "supervisor_of_another_task"), ("version", "supervisor_of_another_version"),
                           ("run_id", "supervisor_of_another_run")):
            ours, theirs = getattr(plan, item), getattr(supervisor, item)
            if type(ours) is not str or type(theirs) is not str or ours != theirs:
                return item, what
        return None if supervisor.system.run_id == plan.run_id else ("run_id", "system_of_another_run")
    except Exception:  # noqa: BLE001
        return "run_id", "system_of_another_run"


def bound(supervisor, plan):
    return loose(supervisor, plan) is None


class _Read:
    """The records as they were read, once: the same to every stage - and broken off where the reading broke off."""

    def __init__(self, history):
        self.given, self.broken = [], False
        try:
            for one in history:
                self.given.append(one)
        except Exception:  # noqa: BLE001
            self.broken = True

    def __iter__(self):
        yield from self.given
        if self.broken:
            raise ValueError("the records could not be read to their end")


def _joint(stages, items, made_up):
    gaps = [(number, item, state, what) for number, one in enumerate(stages) for item, state, what in one.items if state != HELD]
    gaps += [("together", item, *items[item]) for item in TOGETHER if items[item][0] != HELD]
    clear = len(stages) == 2 and all(type(one) is Checked and one.clear is True for one in stages) and not gaps
    return Joint(clear, tuple(stages), tuple((item, *items[item]) for item in TOGETHER), tuple(gaps), made_up)


_PAIRS = {"cash": [True, False], "speed": [False, False]}  # the kind, and which of the two is a first start


def together(stages, book, history, made_up=False) -> Joint:
    """See the module. Never raises for what it is given."""
    made_up = made_up is True
    items = dict.fromkeys(TOGETHER, (GAP, "not_checked"))
    try:
        # fixed here, first: the two stages, and of each what it is made of - every one a value that does not change
        fixed = tuple(stages) if type(stages) in (tuple, list) else ()
        fixed = tuple(Stage(one.listed, one.plan, one.name, one.budget, one.supervisor) for one in fixed if type(one) is Stage)
        whole = len(fixed) == 2 and type(stages) in (tuple, list) and len(stages) == 2 and all(
            type(one.listed) is Listed and type(one.plan) is Plan and type(one.budget) is Budget for one in fixed)
    except Exception:  # noqa: BLE001
        whole = False
    if not whole:
        items["stages"] = (GAP, "bad_input")
        return _joint((), items, made_up)
    try:
        return _together(fixed, book, history, made_up, items)
    except Exception:  # noqa: BLE001 - whatever went wrong in the asking: not checked is not clear
        items = {item: state if state[0] != HELD else (GAP, "not_checked") for item, state in items.items()}
        items["stages"] = (GAP, "check_failed")
        return _joint((), items, made_up)


def _together(stages, book, history, made_up, items):
    items["stages"] = (HELD, "")
    read = _Read(history)
    found = tuple(prestart(one.listed, one.plan, book, one.name, one.budget, one.supervisor, read, made_up=made_up) for one in stages)
    first, second = (one.plan for one in stages)

    def same(key, what):
        mine, theirs = getattr(first, key), getattr(second, key)
        return (HELD, "") if type(mine) is type(theirs) and mine == theirs else (CONFLICT, what)

    kinds = [one.plan.kind for one in stages]
    items["kind"] = (CONFLICT, "kinds_differ") if kinds[0] != kinds[1] else (HELD, "") if kinds[0] in _PAIRS else (CONFLICT, "not_a_pair")
    items["book"] = same("book_path", "another_book")
    items["task"], items["version"], items["depends_on"] = same("task", "differs"), same("version", "differs"), same("depends_on", "differs")
    given = [one.plan.inputs for one in stages]
    items["inputs"] = (HELD, "") if all(type(x) is tuple and x and all(type(y) is str and y for y in x) for x in given) else (GAP, "not_said")
    try:
        names = [name for one in stages for name in (one.plan.run_id, f"{one.plan.kind}:{one.name}")]
        told = all(type(name) is str and name for one in stages for name in (one.plan.run_id, one.plan.kind, one.name))
        items["names"] = (GAP, "not_said") if not told else (HELD, "") if len(set(names)) == 4 else (CONFLICT, "names_cross")
    except Exception:  # noqa: BLE001
        items["names"] = (GAP, "not_said")
    firsts = [one.plan.first for one in stages]
    items["first"] = (GAP, "not_said") if any(type(x) is not bool for x in firsts) else \
        (CONFLICT, "two_first_starts") if all(firsts) else \
        (HELD, "") if kinds[0] == kinds[1] and firsts == _PAIRS.get(kinds[0]) else (CONFLICT, "not_the_pair_s_first")
    # one state of the book under both answers
    seen = [dict(one.evidence) for one in found]
    keys = ("names", "first_taken", "used_ms", "left_ms")
    if any(key not in one for one in seen for key in keys):
        items["state"] = items["share"] = (GAP, "book_not_read")
    elif any(seen[0][key] != seen[1][key] for key in keys):
        items["state"] = items["share"] = (GAP, "book_changed_between")
    else:
        items["state"] = (HELD, "")
        # both budgets together, as frozen, of the share each is of
        try:
            wanted = {}
            for one in stages:
                if type(one.budget) is not Budget or type(one.budget.cpu_seconds) is not int or one.budget.cpu_seconds < 1:
                    raise TypeError
                wanted[one.plan.kind] = wanted.get(one.plan.kind, 0) + one.budget.cpu_seconds * 1000
            left = dict(seen[0]["left_ms"])
            if any(type(left.get(kind)) is not int for kind in wanted):
                items["share"] = (GAP, "balance_unknown")
            else:
                items["share"] = (HELD, "") if all(left[kind] >= need for kind, need in wanted.items()) else (CONFLICT, "share_short_for_both")
        except Exception:  # noqa: BLE001
            items["share"] = (GAP, "budget_not_said")
    joint = _joint(found, items, made_up)
    # Last (review 8175502618): each stage's supervisor asked once more whose it is, after everything that was
    # asked of either - a supervisor that became another run's while it was asked what it lacks is found here.
    apart = tuple((number, where[0], CONFLICT, where[1]) for number, where in
                  ((number, loose(one.supervisor, one.plan)) for number, one in enumerate(stages))
                  if where is not None and not any(gap[:2] == (number, where[0]) for gap in joint.gaps))
    return joint if not apart else Joint(False, joint.stages, joint.items, (*apart, *joint.gaps), made_up)
