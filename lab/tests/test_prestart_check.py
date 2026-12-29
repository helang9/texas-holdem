"""CASH-05D: the check before a start, on made-up records, a made-up host and temporary books.

Issue #1, plan 8162722153 (4). Nothing is started, measured or booked by what is tested here.
"""

import sqlite3
from dataclasses import replace

import pytest

from training.cgroup_system import CgroupSystem
from training.group_supervisor import REQUIRED, GroupSupervisor
from training.ledger_audit import ON_RECORD, Earlier, entry_error
from training.prestart_check import (
    CONFLICT,
    GAP,
    HELD,
    ITEMS,
    Checked,
    Listed,
    prestart,
)
from training.t0_entry import Plan
from training.trial_guard import Budget, TrialBook

from .test_cgroup_system import ROOT, Host
from .test_metering_gaps import FAILING, HAND, Day

SHA, DEP = "d" * 40, "c" * 40
CASH = 43_200_000
TEN = Budget(10, 2)
TASK = "CASH-04 metering"  # the task of test_metering_gaps.Day, whose runs fill the books here


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "t0.db")


def listed(**change):
    return replace(Listed("cash", TASK, SHA, "run-2", "cash:b", (DEP,), ("seeds-1",), 10, 2), **change)


def asked(path, host=None, history=(), on_record=(), name="b", budget=TEN, lines=None, **change):
    """The check of run-2, as the list has it, but for `change` - of the plan, or under `listed=` of the list."""
    wanted = change.pop("listed", listed())
    plan = Plan(**{"kind": "cash", "task": TASK, "version": SHA, "run_id": "run-2", "book_path": path, "depends_on": (DEP,),
                   "inputs": ("seeds-1",), "enabled": True, **change})
    host = host or Host()
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id=plan.run_id, enabled=True), plan.task, plan.version, plan.run_id)
    if lines is not None:
        watcher.records = lines
    book = TrialBook(path)
    try:
        return prestart(wanted, plan, book, name, budget, watcher, history, on_record=on_record), host, watcher
    finally:
        book.close()


def states(found):
    return {item: (state, what) for item, state, what in found.items if state != HELD}


def of(found, name):
    return dict(found.evidence)[name]


def content(path):
    db = sqlite3.connect(path)
    try:
        return db.serialize()
    finally:
        db.close()


def earlier(run_id="old", cpu_ms=1000, complete=True, **more):
    return Earlier("cash", "earlier", SHA, run_id, cpu_ms, complete, **more)


# ------------------------------------------------------------------------------------------------- complete records


def test_complete_records_and_a_run_that_is_what_its_list_says_give_a_result_and_nothing_else(path):
    """Everything held: `clear`, every item held - and that is all. No group is made, no worker started, nothing is
    written to the book, no run is registered; asked again, the same answer."""
    history = (earlier("old-1", 1000), earlier("old-2", 2500, failed=True))
    TrialBook(path).close()
    before = content(path)
    found, host, watcher = asked(path, history=history, on_record=history)
    assert type(found) is Checked and found.clear is True and found.gaps == () and [item for item, _, _ in found.items] == list(ITEMS)
    assert all(state == HELD for _, state, _ in found.items)
    assert content(path) == before and watcher.records == [] and not [call for call in host.calls if call[0] != "read"]
    assert of(found, "used_ms") == (("cash", 3500), ("mtt", 0), ("speed", 0)) and dict(of(found, "left_ms"))["cash"] == CASH - 3500
    assert of(found, "names") == ("old-1", "old-2") and of(found, "first_taken") is False and of(found, "lacking") == ()
    assert asked(path, history=history, on_record=history)[0] == found
    book = TrialBook(path)
    assert book.trials() == []
    book.close()


def test_a_record_given_twice_is_counted_once_and_a_run_that_failed_is_counted(path):
    one, failed = earlier("old-1", 1000), earlier("old-2", 2500, failed=True)
    found, _, _ = asked(path, history=(one, failed, one, failed, one), on_record=(one, failed))
    assert found.clear is True and of(found, "records") == (5, 2) and dict(of(found, "used_ms"))["cash"] == 3500


# ------------------------------------------------------------------------------------------------- gaps and conflicts


@pytest.mark.parametrize("change, item, state, what", [
    ({"task": "another task"}, "task", CONFLICT, "differs"),
    ({"version": "e" * 40}, "version", CONFLICT, "differs"),
    ({"version": "d" * 7}, "version", GAP, "not_said"),
    ({"run_id": "run-3"}, "run_id", CONFLICT, "differs"),
    ({"depends_on": ()}, "depends_on", CONFLICT, "differs"),
    ({"depends_on": ("c" * 7,)}, "depends_on", GAP, "not_said"),
    ({"depends_on": [DEP]}, "depends_on", GAP, "not_said"),
    ({"inputs": ("seeds-2",)}, "inputs", CONFLICT, "differs"),
    ({"inputs": None}, "inputs", GAP, "not_said"),
    ({"kind": "mtt"}, "run_id", CONFLICT, "another_trial"),
    ({"first": True}, "run_id", CONFLICT, "another_trial"),
], ids=lambda value: str(value)[:40])
@pytest.mark.parametrize("where", ["the plan", "the list"])
def test_one_thing_said_otherwise_by_the_plan_or_by_the_list_is_named_and_nothing_is_clear(path, change, item, state, what, where):
    found, host, watcher = asked(path, **(change if where == "the plan" else {"listed": listed(**change)}))
    assert found.clear is False and item in found.gaps and states(found)[item] == (state, what)
    assert watcher.records == [] and not [call for call in host.calls if call[0] != "read"]


def test_another_name_another_budget_or_a_budget_not_said(path):
    assert states(asked(path, name="c")[0])["run_id"] == (CONFLICT, "another_trial")
    assert states(asked(path, budget=Budget(11, 2))[0])["budget"] == (CONFLICT, "differs")
    assert states(asked(path, budget=Budget(10, 3))[0])["budget"] == (CONFLICT, "differs")
    found = asked(path, budget=None)[0]
    assert states(found)["budget"] == (GAP, "not_said") and states(found)["share"] == (GAP, "budget_not_said")
    assert states(asked(path, listed=listed(cpu_seconds=0))[0])["budget"] == (GAP, "not_said")


@pytest.mark.parametrize("how, lacking", [
    (lambda host: setattr(host, "cores", (0, 1)), ("one_core",)),
    (lambda host: setattr(host, "online", True), ("no_network",)),
    (lambda host: setattr(host, "names", ("PATH", "API_TOKEN")), ("no_credentials",)),
    (lambda host: host.files.pop(ROOT + "/cgroup.kill"), ("confirmed_kill",)),
    (lambda host: host.files.__setitem__(ROOT + "/cpu.stat", "nothing\n"), ("group_cpu",)),
    (lambda host: host.files.__setitem__(ROOT + "/cgroup.procs", "77\n"), ("process_groups",)),
], ids=["two cores", "a network", "a credential", "no kill", "no reading", "someone in the root"])
def test_what_the_system_lacks_is_a_gap_by_name(path, how, lacking):
    host = Host()
    how(host)
    found, _, watcher = asked(path, host=host)
    assert found.clear is False and states(found)["isolation"] == (GAP, ",".join(lacking)) and of(found, "lacking") == lacking
    # #60's check before an entry does not ask the system what it lacks - the guard does, when a trial is begun
    # (`supervisor_missing`) - so this item is the one that tells it here, beforehand
    assert "entry" not in states(found) and found.gaps == ("isolation",)
    assert watcher.records == []


def test_a_supervisor_with_no_system_or_none_at_all_lacks_everything(path):
    book = TrialBook(path)
    plan = Plan("cash", TASK, SHA, "run-2", path, (DEP,), ("seeds-1",), enabled=True)
    try:
        none = prestart(listed(), plan, book, "b", TEN, None, (), on_record=())
        bare = prestart(listed(), plan, book, "b", TEN, GroupSupervisor(None, TASK, SHA, "run-2"), (), on_record=())
    finally:
        book.close()
    assert states(none)["isolation"] == (GAP, ",".join(REQUIRED)) and states(none)["task"] == (GAP, "not_said")
    assert states(none)["reclaimed"] == (GAP, "no_record") and none.clear is False
    assert states(bare)["isolation"] == (GAP, "system") and bare.clear is False


@pytest.mark.parametrize("history, on_record, item, state, what", [
    ((), (earlier(),), "records", GAP, "records_left_out"),
    (None, (), "records", GAP, "bad_history"),
    (("old",), (), "records", GAP, "bad_history"),
    ((earlier(complete=False),), (), "share", GAP, "balance_unknown"),
    ((earlier(cpu_ms=1000), earlier(cpu_ms=2000)), (), "book", CONFLICT, "history_conflict"),
    ((earlier(cpu_ms=CASH - 9_999),), (), "share", CONFLICT, "share_exhausted"),
    ((earlier("run-2"),), (), "run_id", CONFLICT, "run_on_record"),
    ((earlier("cash:b"),), (), "run_id", CONFLICT, "trial_on_record"),
], ids=["a record on file left out", "no records", "a record that is none", "a use not known whole", "two records of one run",
        "the share used up", "the run on record", "the trial's name on record"])
def test_records_missing_partly_known_or_at_odds_are_named_and_nothing_is_clear(path, history, on_record, item, state, what):
    found, host, watcher = asked(path, history=history, on_record=on_record)
    assert found.clear is False and states(found)[item] == (state, what)
    assert watcher.records == [] and not [call for call in host.calls if call[0] != "read"]
    if what == "balance_unknown":  # the least that is known is still told
        assert dict(of(found, "used_ms"))["cash"] == 1000 and dict(of(found, "left_ms"))["cash"] is None
        assert dict(of(found, "unknown"))["cash"] == ("old",)
    if what == "history_conflict":  # and the more that was said is the least that is counted
        assert dict(of(found, "used_ms"))["cash"] == 2000 and states(found)["share"] == (GAP, "balance_not_told")


def test_the_record_on_file_is_at_least_64820_ms_of_the_speed_share_and_an_empty_history_is_not_it(path):
    """The one real record: 64820 ms at the least, the whole not known. Given, it leaves the speed share's balance
    unknown - a gap, whatever is asked of that share; left out, the records are not the project's."""
    assert [(one.kind, one.cpu_ms, one.complete, one.identified) for one in ON_RECORD] == [("speed", 64820, False, False)]
    speed = {"kind": "speed", "listed": listed(kind="speed", trial="speed:b")}
    given, _, _ = asked(path, history=ON_RECORD, on_record=ON_RECORD, **speed)
    assert given.clear is False and states(given)["share"] == (GAP, "balance_unknown") and states(given)["entry"] == (CONFLICT, "balance_unknown")
    assert dict(of(given, "used_ms"))["speed"] == 64820 and dict(of(given, "left_ms"))["speed"] is None
    assert dict(of(given, "unknown"))["speed"] == (ON_RECORD[0].run_id,)
    left_out, _, _ = asked(path, history=(), on_record=ON_RECORD, **speed)
    assert left_out.clear is False and states(left_out)["records"] == (GAP, "records_left_out")
    book, plan = TrialBook(path), Plan("speed", TASK, SHA, "run-2", path, (DEP,), ("seeds-1",), enabled=True)
    try:  # the default is the file's: nothing has to be passed for it to be held to
        assert states(prestart(speed["listed"], plan, book, "b", TEN, None, ()))["records"] == (GAP, "records_left_out")
    finally:
        book.close()
    # the cash share is another share: its balance is the book's and the cash records' own
    cash, _, _ = asked(path, history=ON_RECORD, on_record=ON_RECORD)
    assert "share" not in states(cash) and dict(of(cash, "left_ms"))["cash"] == CASH and dict(of(cash, "left_ms"))["speed"] is None


# ------------------------------------------------------------------------------------------------- calls on record


LINE = {"task": TASK, "version": SHA, "run_id": "run-2", "ended": "returned", "cpu_us": 500_000, "least_cpu_us": 500_000,
        "wall_us": 500_000, "group_gone": True}


@pytest.mark.parametrize("lines, state", [
    ([LINE], HELD), ([LINE, {**LINE, "ended": "raised"}, {**LINE, "ended": "stopped"}], HELD),
    ([{**LINE, "group_gone": False}], CONFLICT), ([{**LINE, "group_gone": None}], CONFLICT), ([{**LINE, "ended": "not_started"}], CONFLICT),
    ([{**LINE, "cpu_us": None}], CONFLICT), ([{**LINE, "run_id": "run-1"}], CONFLICT), ([{"task": TASK}], CONFLICT), ([None], CONFLICT),
    ((), GAP),
], ids=["gone", "three ends, all gone", "not gone", "not known gone", "never started", "no reading", "another run's", "half a line",
        "no line", "no list"])
def test_calls_on_the_supervisor_s_record_are_held_to_have_left_their_groups_gone(path, lines, state):
    found, _, _ = asked(path, lines=lines)
    assert states(found).get("reclaimed", (HELD, ""))[0] == state and found.clear is (state == HELD)


# ------------------------------------------------------------------------------------------------- a book that holds runs


@pytest.mark.parametrize("script, failed", [(HAND, False), (FAILING, True)], ids=["a run that completed", "a run that failed"])
def test_a_run_in_the_book_is_counted_failed_or_not_and_its_names_are_taken(path, script, failed):
    """run-1 used 700 ms and waits, settled, for the next entry: counted, its names taken - and a record of it that
    says what the book says adds nothing."""
    day = Day(script, [("return", 0)])
    ran, _ = day.enter(path)
    assert ran.outcome.cpu_ms == 700 and (ran.outcome.status == "failed") is failed
    before = content(path)
    same = Earlier("cash", TASK, SHA, "run-1", 700, True, failed=failed)
    for history in ((), (same,), (same, same)):
        found, _, _ = asked(path, history=history, on_record=history)
        assert found.clear is True and dict(of(found, "used_ms"))["cash"] == 700 and of(found, "waiting") == "run-1"
        assert set(of(found, "names")) == {"run-1", "cash:a"} and dict(of(found, "left_ms"))["cash"] == CASH - 700
    assert states(asked(path, run_id="run-1", listed=listed(run_id="run-1"))[0])["run_id"] == (CONFLICT, "run_on_record")
    assert states(asked(path, name="a", listed=listed(trial="cash:a"))[0])["run_id"] == (CONFLICT, "trial_on_record")
    more = asked(path, history=(replace(same, cpu_ms=900),))[0]  # a record that says more than the book: a conflict, and counted
    assert states(more)["book"] == (CONFLICT, "history_conflict") and dict(of(more, "used_ms"))["cash"] == 900
    other = asked(path, history=(replace(same, failed=not failed),))[0]
    assert states(other)["book"] == (CONFLICT, "history_conflict")
    assert content(path) == before


def test_the_first_trial_s_one_start_that_is_used_is_a_conflict(path):
    day = Day(HAND, [("return", 0)])
    day.enter(path, first=True)
    first = {"first": True, "listed": listed(first=True)}
    found, _, _ = asked(path, **first)
    assert states(found)["book"] == (CONFLICT, "started_before") and states(found)["entry"] == (CONFLICT, "started_before")
    assert of(found, "first_taken") is True


def test_what_is_given_that_is_no_list_or_no_plan_is_a_gap_in_every_item(path):
    book = TrialBook(path)
    try:
        found = prestart(None, None, book, "b", TEN, None, ())
        assert found.clear is False and found.gaps == ITEMS and all(what == "bad_input" for _, _, what in found.items)
    finally:
        book.close()


def test_the_check_agrees_with_the_entry_s_own_where_the_entry_has_a_say(path):
    """`entry` is #60's answer, word for word: where it refuses, nothing is clear."""
    history = (earlier(complete=False),)
    plan = Plan("cash", TASK, SHA, "run-2", path, (DEP,), ("seeds-1",), enabled=True)
    book = TrialBook(path)
    try:
        watcher = GroupSupervisor(CgroupSystem(Host(), root=ROOT, run_id="run-2", enabled=True), TASK, SHA, "run-2")
        code = entry_error(plan, book, "b", TEN, watcher, history)
        found = prestart(listed(), plan, book, "b", TEN, watcher, history, on_record=())
    finally:
        book.close()
    assert code == "balance_unknown" and states(found)["entry"] == (CONFLICT, code) and found.clear is False
