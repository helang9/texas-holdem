"""CASH-06A: two runs that go together, checked together before the first of them is registered.

Issue #1, plan 8174207159 (1). The two arms of a timing, or a trial's training and its evaluation, are one
undertaking: the first is not to take its name, its first start or its share of the budget when the second could not
follow. Each is put through `prestart_check.prestart` - on the one book, against the one reading of the records -
and then the two are held against each other:

    one book, one task, one full version, one set of dependencies;
    each with inputs named - what it is really given: schedule, line-up, snapshot, stream - a run of none is not bound;
    four names - two run ids, two trial names - all different, and at most one first start;
    one state of the book under both answers (names, first start, used and left of every share);
    the share each is of with enough left for both budgets together, as frozen, before either is begun.

`together(...)` only reads. Its answer is not a leave to start and nothing takes it for one: an entry asks again,
itself, at the time, and registers under the book's lock on what it reads there then. A change of the book between
the answer and the registration - another's first start, a name taken, the share used - is the registration's to
find, and it does.
"""

from dataclasses import dataclass

from .prestart_check import CONFLICT, GAP, HELD, Checked, Listed, prestart
from .t0_entry import Plan
from .trial_guard import Budget

TOGETHER = ("stages", "book", "task", "version", "depends_on", "inputs", "names", "first", "state", "share")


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


def together(stages, book, history, made_up=False) -> Joint:
    """See the module. Never raises for what it is given."""
    made_up = made_up is True
    items = dict.fromkeys(TOGETHER, (GAP, "not_checked"))
    if type(stages) not in (tuple, list) or len(stages) != 2 or any(type(one) is not Stage for one in stages) \
            or any(type(one.listed) is not Listed or type(one.plan) is not Plan for one in stages):
        items["stages"] = (GAP, "bad_input")
        return _joint((), items, made_up)
    items["stages"] = (HELD, "")
    read = _Read(history)
    found = tuple(prestart(one.listed, one.plan, book, one.name, one.budget, one.supervisor, read, made_up=made_up) for one in stages)
    first, second = (one.plan for one in stages)

    def same(key, what):
        mine, theirs = getattr(first, key), getattr(second, key)
        return (HELD, "") if type(mine) is type(theirs) and mine == theirs else (CONFLICT, what)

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
        (CONFLICT, "two_first_starts") if all(firsts) else (HELD, "")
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
    return _joint(found, items, made_up)
