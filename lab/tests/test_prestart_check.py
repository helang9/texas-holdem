"""CASH-05D: the check before a start, on made-up records, a made-up host and temporary books.

Issue #1, plan 8162722153 (4). Nothing is started, measured or booked by what is tested here.
"""

import contextlib
import os
import sqlite3
import sys
from collections import Counter
from dataclasses import replace

import pytest

from training import prestart_check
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

pytestmark = pytest.mark.usefixtures("stand_in_calls")

SHA, DEP = "d" * 40, "c" * 40
CASH = 43_200_000
TEN = Budget(10, 2)
TASK = "CASH-04 metering"  # the task of test_metering_gaps.Day, whose runs fill the books here


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "t0.db")


def listed(**change):
    return replace(Listed("cash", TASK, SHA, "run-2", "cash:b", (DEP,), ("seeds-1",), 10, 2), **change)


def asked(path, host=None, history=(), on_record=(), name="b", budget=TEN, lines=None, under=None, made_up=False, **change):
    """The check of run-2, as the list has it, but for `change` - of the plan, or under `listed=` of the list. The
    records on file are `on_record` for the call: made up, like everything here, but held to as the file's are."""
    wanted = change.pop("listed", listed())
    plan = Plan(**{"kind": "cash", "task": TASK, "version": SHA, "run_id": "run-2", "book_path": path, "depends_on": (DEP,),
                   "inputs": ("seeds-1",), "enabled": True, **change})
    host = host or Host()
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id=under or plan.run_id, enabled=True), plan.task, plan.version, plan.run_id)
    if lines is not None:
        watcher.records = lines
    book = TrialBook(path)
    try:
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(prestart_check, "ON_RECORD", on_record)
            return prestart(wanted, plan, book, name, budget, watcher, history, made_up=made_up), host, watcher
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
    assert found.made_up is False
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
    assert found.clear is True and of(found, "records") == (5, 5, 2) and dict(of(found, "used_ms"))["cash"] == 3500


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
        none = prestart(listed(), plan, book, "b", TEN, None, (), made_up=True)
        bare = prestart(listed(), plan, book, "b", TEN, GroupSupervisor(None, TASK, SHA, "run-2"), (), made_up=True)
    finally:
        book.close()
    assert states(none)["isolation"] == (GAP, ",".join(REQUIRED)) and states(none)["task"] == (GAP, "not_said")
    assert states(none)["reclaimed"] == (GAP, "no_record") and none.clear is False
    assert states(bare)["isolation"] == (GAP, "system") and states(bare)["run_id"] == (GAP, "system_not_told") and bare.clear is False


@pytest.mark.parametrize("history, on_record, item, state, what", [
    ((), (earlier(),), "records", GAP, "records_left_out"),
    (None, (), "records", GAP, "bad_history"),
    (("old",), (), "records", GAP, "bad_history"),
    (([],), (), "records", GAP, "bad_history"),
    (({},), (), "records", GAP, "bad_history"),
    ((earlier(inputs=[]),), (), "records", GAP, "bad_history"),
    ((earlier("old-1"), earlier(inputs=[]), {}), (), "records", GAP, "bad_history"),
    ((earlier(complete=False),), (), "share", GAP, "balance_unknown"),
    ((earlier(cpu_ms=1000), earlier(cpu_ms=2000)), (), "book", CONFLICT, "history_conflict"),
    ((earlier(cpu_ms=CASH - 9_999),), (), "share", CONFLICT, "share_exhausted"),
    ((earlier("run-2"),), (), "run_id", CONFLICT, "run_on_record"),
    ((earlier("cash:b"),), (), "run_id", CONFLICT, "trial_on_record"),
], ids=["a record on file left out", "no records", "a record that is none", "a list for a record", "a dictionary for a record",
        "a record whose inputs are a list", "a good record among bad ones", "a use not known whole", "two records of one run",
        "the share used up", "the run on record", "the trial's name on record"])
def test_records_missing_partly_known_or_at_odds_are_named_and_nothing_is_clear(path, history, on_record, item, state, what):
    found, host, watcher = asked(path, history=history, on_record=on_record)
    assert found.clear is False and states(found)[item] == (state, what)
    assert watcher.records == [] and not [call for call in host.calls if call[0] != "read"]
    if what == "records_left_out":  # left out, and counted all the same
        assert dict(of(found, "used_ms"))["cash"] == 1000 and of(found, "left_out") == ("old",)
    if len(history or ()) == 3:  # the one that is well made is counted; the two that are not are told, not dropped
        assert of(found, "records") == (3, 1, 1) and dict(of(found, "used_ms"))["cash"] == 1000
    if what == "balance_unknown":  # the least that is known is still told
        assert dict(of(found, "used_ms"))["cash"] == 1000 and dict(of(found, "left_ms"))["cash"] is None
        assert dict(of(found, "unknown"))["cash"] == ("old",)
    if what == "history_conflict":  # and the more that was said is the least that is counted
        assert dict(of(found, "used_ms"))["cash"] == 2000 and states(found)["share"] == (GAP, "balance_not_told")


SPEED = {"kind": "speed", "listed": listed(kind="speed", trial="speed:b")}


def the_project_s(path, history, made_up=False, lines=None, **change):
    """The check as the project's entry is given it: the file's own records, not a stand-in for them."""
    wanted = change.pop("listed", listed())
    plan = Plan(**{"kind": "cash", "task": TASK, "version": SHA, "run_id": "run-2", "book_path": path, "depends_on": (DEP,),
                   "inputs": ("seeds-1",), "enabled": True, **change})
    host = Host()
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-2", enabled=True), TASK, SHA, "run-2")
    watcher.records = lines or []
    book = TrialBook(path)
    before = content(path)
    try:
        found = prestart(wanted, plan, book, "b", TEN, watcher, history, made_up=made_up)
    finally:
        book.close()
    assert content(path) == before and watcher.records == (lines or []) and not [call for call in host.calls if call[0] != "read"]
    return found


@pytest.mark.parametrize("history, records", [((), (GAP, "records_left_out")), (None, (GAP, "bad_history")), (ON_RECORD, None),
                                              ((*ON_RECORD, *ON_RECORD), None)],
                         ids=["left out", "no history at all", "given", "given twice"])
def test_the_record_on_file_is_at_least_64820_ms_of_the_speed_share_whether_it_is_given_or_not(path, history, records):
    """P1 (review 8172356987): with an empty history the speed share was shown whole - 0 used, 7200000 ms left,
    `share` and `entry` held. The one real record is 64820 ms at the least, the whole not known: given, given
    twice or left out, the speed share has used that at the least and its balance is not known; left out is a
    gap besides."""
    assert [(one.kind, one.cpu_ms, one.complete, one.identified) for one in ON_RECORD] == [("speed", 64820, False, False)]
    found = the_project_s(path, history, **SPEED)
    assert found.clear is False and found.made_up is False and states(found).get("records") == records
    assert states(found)["share"] == (GAP, "balance_unknown") and states(found)["entry"] == (CONFLICT, "balance_unknown")
    assert dict(of(found, "used_ms"))["speed"] == 64820 and dict(of(found, "left_ms"))["speed"] is None
    assert dict(of(found, "unknown"))["speed"] == (ON_RECORD[0].run_id,)
    assert of(found, "left_out") == (() if records is None else (ON_RECORD[0].run_id,))


def test_a_made_up_book_with_no_history_says_that_it_is_made_up_and_the_project_s_never_is_clear_so(path):
    """... and with both emptied - no history, no record on file - it was `clear`. The file's records are not the
    caller's to give: a check that is not held to them has to say `made_up=True`, and its answer says it back."""
    made = the_project_s(path, (), made_up=True, **SPEED)
    assert made.clear is True and made.made_up is True and dict(of(made, "left_ms"))["speed"] == 7_200_000
    real = the_project_s(path, (), **SPEED)
    assert real.clear is False and real.made_up is False
    with pytest.raises(TypeError):
        prestart(SPEED["listed"], None, None, "b", TEN, None, (), on_record=())  # there is no such thing to pass
    # the cash share is another share (8172356987): with the record kept, its balance is its own - and a use of its
    # own that is not known whole stops it
    cash = the_project_s(path, ON_RECORD)
    assert cash.clear is True and dict(of(cash, "left_ms")) == {"cash": CASH, "mtt": 36_000_000, "speed": None}
    unknown = the_project_s(path, (*ON_RECORD, earlier(complete=False)))
    assert states(unknown)["share"] == (GAP, "balance_unknown") and states(unknown)["entry"] == (CONFLICT, "balance_unknown")


# ------------------------------------------------------------------------------------------------- calls on record


LINE = {"task": TASK, "version": SHA, "run_id": "run-2", "ended": "returned", "cpu_us": 500_000, "least_cpu_us": 500_000,
        "wall_us": 500_000, "group_gone": True}


NEARLY_USED = (earlier("old", CASH - 10_000),)  # the cash share with exactly the ten seconds asked for left
UNBOOKED = (GAP, "calls_unaccounted")
BAD = (GAP, "bad_call_record")


@pytest.mark.parametrize("lines, reclaimed, share", [
    ([], None, None),
    ([LINE], (CONFLICT, "calls_unaccounted"), UNBOOKED),
    ([LINE, LINE], (CONFLICT, "calls_unaccounted"), UNBOOKED),
    ([LINE, {**LINE, "ended": "raised"}, {**LINE, "ended": "stopped"}], (CONFLICT, "calls_unaccounted"), UNBOOKED),
    ([{**LINE, "group_gone": False}], (CONFLICT, "group_not_known_gone"), UNBOOKED),
    ([{**LINE, "group_gone": None}], (CONFLICT, "group_not_known_gone"), UNBOOKED),
    ([{**LINE, "ended": "not_started"}], BAD, UNBOOKED),
    ([{**LINE, "ended": "unknown"}], BAD, UNBOOKED),
    ([{**LINE, "cpu_us": None}], BAD, UNBOOKED),
    ([{**LINE, "cpu_us": -1}], BAD, UNBOOKED),
    ([{**LINE, "least_cpu_us": 500_001}], BAD, UNBOOKED),
    ([{**LINE, "cpu_us": True, "least_cpu_us": True}], BAD, UNBOOKED),
    ([{key: value for key, value in LINE.items() if key != "least_cpu_us"}], BAD, UNBOOKED),
    ([{key: value for key, value in LINE.items() if key != "wall_us"}], BAD, UNBOOKED),
    ([{**LINE, "wall_us": True}], BAD, UNBOOKED),
    ([{**LINE, "wall_us": -1}], BAD, UNBOOKED),
    ([{**LINE, "more": 1}], BAD, UNBOOKED),
    ([{**LINE, "run_id": "run-1"}], (CONFLICT, "another_run_s_call"), UNBOOKED),
    ([{"task": TASK}], BAD, UNBOOKED),
    ([None], BAD, UNBOOKED),
    ([LINE, {**LINE, "cpu_us": -1}, {**LINE, "group_gone": False}], (CONFLICT, "group_not_known_gone"), UNBOOKED),
    ((), (GAP, "no_record"), None),
], ids=["no call yet", "a call", "the same call twice", "three ends, all gone", "not gone", "not known gone", "never started",
        "an end not known", "no reading", "a reading below nothing", "a least that is not the reading", "True for a reading",
        "no least", "no wall time", "True for the wall time", "a wall time below nothing", "a word too many", "another run's",
        "half a line", "no line", "one good, one bad, one not gone", "no list"])
def test_calls_on_the_supervisor_s_record_before_a_start_are_a_use_nobody_has_booked(path, lines, reclaimed, share):
    """P1 (review 8172356987): the cash share with ten seconds left and ten asked for; `run-2`, in no book and on no
    record, with a call of 500000 microseconds on its supervisor's record - `clear`, 10000 ms to be had. And so
    with a reading of -1, a least of 500001, no least, no wall time, True for one. A call on record is a use: of
    a run nobody knows, it is booked nowhere - the balance is not known, and it is not put on top of any sum
    either. Only a supervisor that has called nothing has nothing against it."""
    found, host, _ = asked(path, lines=lines, history=NEARLY_USED, on_record=NEARLY_USED)
    assert states(found).get("reclaimed") == reclaimed and states(found).get("share") == share
    assert found.clear is (lines == []) and dict(of(found, "used_ms"))["cash"] == CASH - 10_000  # nothing charged twice
    assert not [call for call in host.calls if call[0] != "read"]
    if type(lines) is list and lines:
        whole = [line for line in lines if type(line) is dict and type(line.get("least_cpu_us")) is int and line["least_cpu_us"] > 0]
        assert of(found, "calls")[0] == len(lines) and of(found, "calls")[2] == sum(line["least_cpu_us"] for line in whole)


def test_calls_of_a_run_that_a_record_knows_are_that_record_s_and_are_not_charged_again(path):
    """The same line, of a run that is on record with what it used: the record's sum stands, once - and the run's
    name is taken, which is the conflict."""
    history = (*NEARLY_USED, same_run(500))
    found, _, _ = asked(path, lines=[LINE], history=history, on_record=history)
    assert "reclaimed" not in states(found) and states(found)["run_id"] == (CONFLICT, "run_on_record")
    assert dict(of(found, "used_ms"))["cash"] == CASH - 10_000 + 500 and states(found)["share"] == (CONFLICT, "share_exhausted")
    assert of(found, "calls") == (1, 0, 500_000, 500)


def same_run(cpu_ms, **change):
    return replace(Earlier("cash", TASK, SHA, "run-2", cpu_ms, True, depends_on=(DEP,), inputs=("seeds-1",)), **change)


@pytest.mark.parametrize("record, reclaimed", [
    (same_run(500), None), (same_run(700), None),
    (same_run(0), (CONFLICT, "calls_exceed_what_is_booked")), (same_run(499), (CONFLICT, "calls_exceed_what_is_booked")),
    (same_run(700, kind="mtt"), (CONFLICT, "calls_of_another_run")), (same_run(700, version="e" * 40), (CONFLICT, "calls_of_another_run")),
    (same_run(700, task="another task"), (CONFLICT, "calls_of_another_run")), (same_run(700, depends_on=()), (CONFLICT, "calls_of_another_run")),
    (same_run(700, inputs=()), (CONFLICT, "calls_of_another_run")), (same_run(700, identified=False), (CONFLICT, "calls_of_another_run")),
], ids=["500 ms", "700 ms", "nothing", "499 ms", "of the mtt share", "another version", "another task", "other dependencies",
        "other inputs", "not known to be this run"])
def test_a_record_of_the_same_name_books_the_calls_only_if_it_is_this_run_with_at_least_what_they_used(path, record, reclaimed):
    """P2 (review 8172709248): a record called `run-2` that had used nothing - or was of the mtt share - made a call
    of 500000 microseconds booked, and the ten seconds still to be had. The name is taken either way; what the
    calls used is booked only by this run's own record, of at least as much, and then not charged again."""
    history = (*ON_RECORD, *NEARLY_USED, record)
    found = the_project_s(path, history, lines=[LINE])
    assert found.clear is False and states(found)["run_id"][0] == CONFLICT and states(found).get("reclaimed") == reclaimed
    used = dict(of(found, "used_ms"))["cash"]
    assert used == CASH - 10_000 + (record.cpu_ms if record.kind == "cash" else 0)  # the record's own sum, and no more
    left = dict(of(found, "left_ms"))
    if reclaimed is None:
        assert states(found)["share"] == (CONFLICT, "share_exhausted") and left["cash"] == 10_000 - record.cpu_ms  # 9500, 9300
    else:  # review 8173122495: not booked, and no balance shown for the share they are of - the others' as they were
        assert states(found)["share"] == (GAP, "calls_unaccounted") and left["cash"] is None
        assert of(found, "calls")[:3] == (1, 0, 500_000)
    assert left["speed"] is None and left["mtt"] == 36_000_000 - (record.cpu_ms if record.kind == "mtt" else 0)


def test_calls_that_no_record_books_leave_the_share_no_balance_to_show(path):
    found = the_project_s(path, (*ON_RECORD, *NEARLY_USED), lines=[LINE])
    assert states(found)["share"] == (GAP, "calls_unaccounted") and states(found)["reclaimed"] == (CONFLICT, "calls_unaccounted")
    assert dict(of(found, "left_ms")) == {"cash": None, "mtt": 36_000_000, "speed": None}
    assert dict(of(found, "used_ms"))["cash"] == CASH - 10_000 and of(found, "calls") == (1, 0, 500_000, None)


@pytest.mark.parametrize("used, reclaimed", [(700, None), (701, (CONFLICT, "calls_exceed_what_is_booked"))])
def test_a_run_in_the_book_books_its_supervisor_s_calls_up_to_what_the_book_has_of_it(path, used, reclaimed):
    day = Day(HAND, [("return", 0)])
    day.enter(path, depends_on=(DEP,), inputs=("seeds-1",))
    line = {**LINE, "run_id": "run-1", "cpu_us": used * 1000, "least_cpu_us": used * 1000}
    found, _, _ = asked(path, lines=[line], run_id="run-1", listed=listed(run_id="run-1"))
    assert states(found)["run_id"] == (CONFLICT, "run_on_record") and states(found).get("reclaimed") == reclaimed
    assert dict(of(found, "used_ms"))["cash"] == 700 and of(found, "calls") == (1, 0, used * 1000, 700)


# ------------------------------------------------------------------------------------------------- the book as it stands


FIRST = {"first": True, "listed": listed(first=True)}


def first_run_by_another(path, journal):
    found, _ = Day(HAND, [("return", 0)], journal=journal).enter(path, first=True)
    assert found.outcome.cpu_ms == 700


def checked_on(book, path, **change):
    """The project's check asked on a connection the caller holds; what the caller holds is left as it was."""
    change = dict(change)
    wanted, read = change.pop("listed", listed()), change.pop("read", content)
    plan = Plan(**{"kind": "cash", "task": TASK, "version": SHA, "run_id": "run-2", "book_path": path, "depends_on": (DEP,),
                   "inputs": ("seeds-1",), "enabled": True, **change})
    host = Host()
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-2", enabled=True), TASK, SHA, "run-2")
    before = read(path), book._db.in_transaction, book._db.total_changes
    found = prestart(wanted, plan, book, "b", TEN, watcher, ON_RECORD)
    assert (read(path), book._db.in_transaction, book._db.total_changes) == before
    assert watcher.records == [] and not [call for call in host.calls if call[0] != "read"]
    return found


def taken(found):
    assert found.clear is False and states(found)["book"] == (CONFLICT, "started_before")
    assert states(found)["entry"] == (CONFLICT, "started_before") and of(found, "first_taken") is True
    assert dict(of(found, "used_ms"))["cash"] == 700 and dict(of(found, "left_ms"))["cash"] == 43_199_300


@pytest.mark.parametrize("held", ["a cursor not read to its end", "a transaction begun and a table read"])
def test_a_caller_whose_connection_still_sees_the_book_before_the_first_trial_is_not_told_that_it_is_free(path, held):
    """P1 (review 8172709248): the book in WAL; connection A with a cursor one row into `sqlite_master` - or a
    transaction begun and the empty tables read; the first trial run and booked on another connection, 700 ms.
    Asked on A: `clear`, the first start free, nothing used, 43200000 ms. The file says 700 used, 43199300 left,
    started before - and that is what is read, on a connection of the check's own. A's cursor and transaction are
    left as they were."""
    book = TrialBook(path)
    book._db.execute("PRAGMA journal_mode = wal")
    try:
        if held.startswith("a cursor"):
            cursor = book._db.execute("SELECT name FROM sqlite_master")
            first = cursor.fetchone()
            assert book._db.in_transaction is False
        else:
            book._db.execute("BEGIN")
            assert book._db.execute("SELECT count(*) FROM trial").fetchall() == [(0,)]
        first_run_by_another(path, "wal")
        if not held.startswith("a cursor"):
            assert book._db.execute("SELECT count(*) FROM trial").fetchall() == [(0,)]  # A's view: the book before
        taken(checked_on(book, path, **FIRST))
        if held.startswith("a cursor"):
            assert first is not None and len(cursor.fetchall()) >= 2  # the rest of its rows, still its to read
        else:
            assert book._db.in_transaction is True and book._db.execute("SELECT count(*) FROM trial").fetchall() == [(0,)]
            book._db.execute("ROLLBACK")
    finally:
        book.close()


def test_a_caller_whose_file_was_moved_away_and_another_book_put_in_its_place_is_told_what_the_place_holds(tmp_path, path):
    """... and in DELETE: the caller's connection kept, its empty file moved away, a book with the first trial used
    made at the path. The plan names the path; what is there is what is read."""
    book = TrialBook(path)
    try:
        os.rename(path, str(tmp_path / "moved.db"))
        first_run_by_another(path, "delete")
        assert book.trials() == []  # the caller's: the empty book that was moved
        taken(checked_on(book, path, **FIRST))
        assert book.trials() == []
    finally:
        book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_an_empty_book_a_cursor_over_nothing_changed_and_a_caller_with_writing_of_its_own_not_yet_in_the_file(path, journal):
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    try:
        assert checked_on(book, path, **FIRST).clear is True  # an empty book: the first start is to be had
        cursor = book._db.execute("SELECT name FROM sqlite_master")
        cursor.fetchone()
        free = checked_on(book, path, **FIRST)  # a cursor held, and nothing changed since: the same answer
        assert free.clear is True and of(free, "first_taken") is False and len(cursor.fetchall()) >= 2
        book._db.execute("BEGIN")
        book._db.execute("INSERT INTO once VALUES ('first', 'cash:a', 't', ?, 'run-1')", (SHA,))
        mine = checked_on(book, path, **FIRST)  # what the caller has written is not in the file: not told to be free
        assert mine.clear is False and states(mine)["book"][0] == GAP
        assert states(mine)["book"][1] == {"delete": "book_being_written", "wal": "book_in_transaction"}[journal]
        assert book._db.in_transaction is True and book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)]
        book._db.execute("ROLLBACK")
        assert checked_on(book, path, **FIRST).clear is True
    finally:
        book.close()


def test_a_caller_whose_used_book_was_moved_away_and_an_empty_one_put_in_its_place_is_not_told_that_it_is_free(tmp_path, path):
    """P1 (review 8173122495), the other way round: the first trial booked, the caller's connection A opened on that
    book, the file moved away and a whole empty book made at the path. A still has its `once`; the path's file has
    none - `clear`, the first start free, 43200000 ms. The path's file is not the one A opened: a gap."""
    first_run_by_another(path, "delete")
    book = TrialBook(path)
    try:
        os.rename(path, str(tmp_path / "moved.db"))
        TrialBook(path).close()
        assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)]
        found = checked_on(book, path, **FIRST)
        assert found.clear is False and states(found)["book"] == (GAP, "book_mismatch")
        assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)]
    finally:
        book.close()
    moved = TrialBook(str(tmp_path / "moved.db"))
    try:
        taken(checked_on(moved, str(tmp_path / "moved.db"), **FIRST))  # the book that was moved, asked of where it is
    finally:
        moved.close()


def test_a_book_whose_file_cannot_be_told_from_its_opening_is_not_known_to_be_the_path_s(path):
    book = TrialBook(path)
    try:
        assert checked_on(book, path, **FIRST).clear is True
        for unknown in (None, (0, 0), "inode"):
            book._file = unknown
            found = checked_on(book, path, **FIRST)
            assert found.clear is False and states(found)["book"] == (GAP, "book_mismatch")
    finally:
        book.close()


DAMAGE = {
    "no table of trials": "DROP TABLE trial", "no table of what is started once": "DROP TABLE once",
    "no table of closings unconfirmed": "DROP TABLE unconfirmed",
    "one column for what is started once": "DROP TABLE once; CREATE TABLE once (item TEXT)",
    "a column that may be empty": "DROP TABLE unconfirmed; CREATE TABLE unconfirmed (trial_id TEXT PRIMARY KEY)",
    "nothing but a table of something else": "DROP TABLE trial; DROP TABLE once; DROP TABLE unconfirmed; CREATE TABLE other (x)",
}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("what", sorted(DAMAGE))
def test_a_file_that_lacks_a_table_or_a_column_of_a_trial_book_is_not_an_empty_book(path, journal, what):
    """P1 (review 8173122495): an empty book short of `trial`, `once` or `unconfirmed`, or with a `once` of one
    column, was a book with nothing in it: clear. It cannot be verified, and nothing is made good by the check."""
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    try:
        assert checked_on(book, path, **FIRST).clear is True  # as it is made: an empty book
        book._db.executescript(DAMAGE[what])
        tables = book._db.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
        found = checked_on(book, path, **FIRST)
        assert found.clear is False and states(found)["book"] == states(found)["share"] == (GAP, "book_unverifiable")
        assert states(found)["entry"] == (CONFLICT, "book_unverifiable") and "left_ms" not in dict(found.evidence)
        assert book._db.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall() == tables  # no table made
    finally:
        book.close()


def bytes_of(path):
    """The file and what lies beside it, byte for byte. Only for files nobody here holds a lock on: opening and
    closing a file drops this process's locks on it."""
    return tuple(open(path + beside, "rb").read() if os.path.exists(path + beside) else None for beside in ("", "-journal", "-wal"))


def held(path):
    """A caller's book on a file as it is, however it came by it: no table is made."""
    book = object.__new__(TrialBook)
    book._path, book._db = path, sqlite3.connect(path, isolation_level=None)
    book._file = (os.stat(path).st_dev, os.stat(path).st_ino)
    return book


def test_a_file_of_no_bytes_is_not_an_empty_book(path):
    """Review 8173363720 (P2): the bytes are read as bytes here - `serialize()` of a file of none made it 4096."""
    open(path, "wb").close()
    book = held(path)
    try:
        found = checked_on(book, path, read=bytes_of, **FIRST)
        assert found.clear is False and states(found)["book"] == (GAP, "book_unverifiable")
        assert os.path.getsize(path) == 0 and bytes_of(path) == (b"", None, None)
    finally:
        book.close()


def test_a_book_whose_writing_was_broken_off_is_left_with_its_journal_as_they_are_and_is_not_clear(tmp_path, path):
    """P1 (review 8173363720): a book in DELETE with a transaction that had spilled to the file - a `once`, a trial
    of 65536 characters - copied with its journal before the commit: nobody holds it, and whoever opens it to
    write plays the journal back. The check did: 86016 bytes became 28672, the journal was gone, and the answer
    was `clear`. It is not opened; the two files are what they were, byte for byte."""
    import shutil

    book = TrialBook(path)
    copy = str(tmp_path / "broken.db")
    try:
        book._db.execute("PRAGMA cache_size = 2")
        book._db.execute("BEGIN")
        book._db.execute("INSERT INTO once VALUES ('first', 'cash:a', 't', ?, 'run-1')", (SHA,))
        book._db.execute("INSERT INTO trial VALUES ('cash:a', ?, 'none', 1, 1, 0, 0)", ("x" * 65536,))
        assert os.path.getsize(path + "-journal") > 0
        shutil.copyfile(path, copy)
        shutil.copyfile(path + "-journal", copy + "-journal")
        book._db.execute("ROLLBACK")
    finally:
        book.close()
    before = bytes_of(copy)
    assert before[1] and len(before[0]) > 28672
    caller = held(copy)
    plan = Plan("cash", TASK, SHA, "run-2", copy, (DEP,), ("seeds-1",), first=True, enabled=True)
    host = Host()
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-2", enabled=True), TASK, SHA, "run-2")
    try:
        found = prestart(FIRST["listed"], plan, caller, "b", TEN, watcher, ON_RECORD)
        assert bytes_of(copy) == before
        assert found.clear is False and states(found)["book"] == states(found)["share"] == (GAP, "book_being_written")
        assert states(found)["entry"] == (CONFLICT, "book_unverifiable") and "left_ms" not in dict(found.evidence)
        assert not [call for call in host.calls if call[0] != "read"]
    finally:
        caller.close()


def test_a_log_ahead_of_the_file_with_no_index_of_it_is_not_opened_either(tmp_path, path):
    """The same in WAL: the file and its log copied while a connection held them, the copy with no index."""
    import shutil

    book = TrialBook(path)
    copy = str(tmp_path / "broken.db")
    try:
        book._db.execute("PRAGMA journal_mode = wal")
        book._db.execute("INSERT INTO once VALUES ('first', 'cash:a', 't', ?, 'run-1')", (SHA,))
        assert os.path.getsize(path + "-wal") > 0
        shutil.copyfile(path, copy)
        shutil.copyfile(path + "-wal", copy + "-wal")
    finally:
        book.close()
    before = bytes_of(copy)
    plan = Plan("cash", TASK, SHA, "run-2", copy, (DEP,), ("seeds-1",), first=True, enabled=True)
    found = prestart(FIRST["listed"], plan, None, "b", TEN, None, ON_RECORD)
    assert bytes_of(copy) == before and not os.path.exists(copy + "-shm")
    assert found.clear is False and states(found)["book"] == (GAP, "book_being_written")


def beside(path):
    """The file, its journal, its log and the index of its log - each byte for byte, or None where there is none."""
    return tuple(open(path + end, "rb").read() if os.path.exists(path + end) else None for end in ("", "-journal", "-wal", "-shm"))


def broken_off(path, copy):
    """Review 8173363720's book: writing in DELETE spilled to the file and copied, with its journal, before the commit."""
    import shutil

    book = TrialBook(path)
    try:
        book._db.execute("PRAGMA cache_size = 2")
        book._db.execute("BEGIN")
        book._db.execute("INSERT INTO once VALUES ('first', 'cash:a', 't', ?, 'run-1')", (SHA,))
        book._db.execute("INSERT INTO trial VALUES ('cash:a', ?, 'none', 1, 1, 0, 0)", ("x" * 65536,))
        shutil.copyfile(path, copy)
        shutil.copyfile(path + "-journal", copy + "-journal")
        book._db.execute("ROLLBACK")
    finally:
        book.close()


def logged(path, copy, *ends):
    """An empty book in WAL with one thing in its log, copied - with those of its log and index - while it was open."""
    import shutil

    book = TrialBook(path)
    try:
        book._db.execute("PRAGMA journal_mode = wal")
        book._db.execute("PRAGMA user_version = 1")
        assert os.path.getsize(path + "-wal") > 0 and os.path.exists(path + "-shm")
        for end in ("", *ends):
            shutil.copyfile(path + end, copy + end)
    finally:
        book.close()


def asked_of(path, book="held"):
    """`prestart` itself, straight - nothing of the test's touches the file first; compared before the caller closes."""
    caller = held(path) if book == "held" else None
    plan = Plan("cash", TASK, SHA, "run-2", path, (DEP,), ("seeds-1",), first=True, enabled=True)
    host = Host()
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-2", enabled=True), TASK, SHA, "run-2")
    real = os.path.realpath(path)
    before = beside(real)
    try:
        found = prestart(FIRST["listed"], plan, caller, "b", TEN, watcher, ON_RECORD)
        assert beside(real) == before  # nothing played back, written back, cleared or made
        assert not [call for call in host.calls if call[0] != "read"]
    finally:
        if caller is not None:
            caller.close()
    return found


@pytest.mark.parametrize("kind", ["delete", "wal"])
def test_what_lies_beside_a_book_is_looked_for_beside_the_file_a_link_leads_to(tmp_path, path, kind):
    """P1 (review 8173742649): the plan's path a link to the book. The journal was looked for beside the link's
    name - none - and the file the link leads to was opened and played back: 86016 bytes became 28672, the
    journal gone, and the answer `clear`. It is looked for where the file is."""
    os.mkdir(str(tmp_path / "there"))
    target, link = str(tmp_path / "there" / "book.db"), str(tmp_path / "link.db")
    if kind == "delete":
        broken_off(path, target)
    else:
        logged(path, target, "-wal")
    os.symlink(target, link)
    was = beside(target)
    assert was[1] if kind == "delete" else was[2] and was[3] is None
    found = asked_of(link)
    assert beside(target) == was and not os.path.exists(target + "-shm") and sorted(os.listdir(str(tmp_path / "there"))) == sorted(
        "book.db" + end for end, there in zip(("", "-journal", "-wal", "-shm"), was, strict=True) if there is not None)
    assert found.clear is False and states(found)["book"] == states(found)["share"] == (GAP, "book_being_written")
    assert "left_ms" not in dict(found.evidence)


@pytest.mark.parametrize("index", ["as it was", "of no bytes"])
def test_a_log_and_its_index_that_nobody_keeps_open_are_not_written_back_or_cleared(tmp_path, path, index):
    """P1 (review 8173742649): file, log and index copied from an open book; nobody has the copy open. The caller
    opened it and ran nothing; the check read it - and, the last to close it, wrote the log into the file and
    cleared it: 4152 bytes of log became 0, the file's bytes changed, `clear`. Left as it is: a gap."""
    copy = str(tmp_path / "copied.db")
    logged(path, copy, "-wal", "-shm")
    if index == "of no bytes":
        open(copy + "-shm", "wb").close()
    was = beside(copy)
    assert was[2] and was[3] is not None
    found = asked_of(copy)
    assert beside(copy) == was
    assert found.clear is False and states(found)["book"] == (GAP, "book_being_written")
    assert asked_of(copy, book=None).clear is False and beside(copy) == was  # and with no caller's book at all


@pytest.mark.parametrize("order", ["the other name first", "opened first"])
def test_a_book_whose_file_has_another_name_is_told_no_balance(tmp_path, path, order):
    """P1 (review 8173914163): the file has two names. Opened by one, put in the log's mode and used by the other:
    its log lies beside the other name, beside this one there is nothing, and the file alone, read as it stands,
    is an empty book - clear, first start free, 43200000. A file of more names than one: a gap."""
    other = str(tmp_path / "other.db")
    if order == "the other name first":
        TrialBook(path).close()
        os.link(path, other)
        mine = TrialBook(other)
    else:
        mine = TrialBook(other)
        os.link(other, path)
    theirs = TrialBook(path)
    try:
        theirs._db.execute("PRAGMA journal_mode = wal")
        first_run_by_another(path, "wal")
        assert theirs._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)]
        by_theirs = checked_on(theirs, path, **FIRST)  # by either name: a file of two names
        assert by_theirs.clear is False and states(by_theirs)["book"] == (GAP, "book_has_other_names")
        assert not os.path.exists(other + "-wal") and os.stat(other).st_ino == os.stat(path).st_ino
        # not opened to be compared: opening and closing the file here would drop the locks this process holds on it
        as_it_is = lambda name: (os.stat(name).st_size, os.stat(name).st_mtime_ns, sorted(os.listdir(os.path.dirname(name))))
        found = checked_on(mine, other, read=as_it_is, **FIRST)
        assert found.clear is False and states(found)["book"] == states(found)["share"] == (GAP, "book_has_other_names")
        assert "left_ms" not in dict(found.evidence) and not os.path.exists(other + "-wal")
    finally:
        mine.close()
        theirs.close()
    os.unlink(other)
    one = TrialBook(path)  # one name again: read, and found used
    try:
        taken(checked_on(one, path, **FIRST))
    finally:
        one.close()


@pytest.mark.parametrize("index", ["as it was", "of no bytes", "and no log"])
def test_a_file_that_is_merely_open_is_not_a_connection_keeping_the_book_open(tmp_path, path, index):
    """P1 (review 8173914163): the index of the copy held open by `open()`, nothing more. It was taken for a
    connection keeping the book open; the book was opened and its index rewritten - one of no bytes grown to
    32768 - and, with no log, a log made. Kept open is shown by a connection's locks."""
    copy = str(tmp_path / "copied.db")
    logged(path, copy, "-wal", "-shm")
    if index == "of no bytes":
        open(copy + "-shm", "wb").close()
    if index == "and no log":
        os.unlink(copy + "-wal")
    was = beside(copy)
    with open(copy + "-shm", "rb"):
        found = asked_of(copy)  # compares, before the caller closes, each file's being there and its bytes
        assert beside(copy) == was and (was[2] is None) is (index == "and no log")
    assert found.clear is False and states(found)["book"] == (GAP, "book_being_written")


def test_a_file_whose_being_there_cannot_be_told_once_is_not_verified_and_then_is(path, monkeypatch):
    """P2 (review 8173914163): the first look at which file the path names failed, once - and the check went on to
    compare with what it never had: UnboundLocalError. Not verifiable; asked again, an empty book."""
    from training import prestart_check

    book = TrialBook(path)
    real = os.stat
    wanted, plan = FIRST["listed"], Plan("cash", TASK, SHA, "run-2", path, (DEP,), ("seeds-1",), first=True, enabled=True)
    host = Host()
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-2", enabled=True), TASK, SHA, "run-2")

    class Once:
        def __getattr__(self, name):
            return getattr(os, name)

        def stat(self, *args, **more):
            monkeypatch.setattr(prestart_check, "os", os)  # once, and it is as it was
            raise OSError("not now")

    try:
        monkeypatch.setattr(prestart_check, "os", Once())
        found = prestart(wanted, plan, book, "b", TEN, watcher, ON_RECORD)
        assert prestart_check.os is os and os.stat is real
        assert found.clear is False and states(found)["book"] == (GAP, "book_unverifiable")
        assert prestart(wanted, plan, book, "b", TEN, watcher, ON_RECORD).clear is True
    finally:
        book.close()


def test_a_book_in_the_log_s_mode_closed_whole_is_read_with_no_log_or_index_made_for_it(tmp_path, path):
    """Review 8173742649: closed as it should be, only the file is left - and the check, reading it, made it a log
    and an index. Read as a file that does not change: an empty book, and nothing beside it."""
    book = TrialBook(path)
    book._db.execute("PRAGMA journal_mode = wal")
    book.close()
    was = beside(path)
    assert was[1:] == (None, None, None)
    found = asked_of(path)
    assert beside(path) == was and found.clear is True and of(found, "first_taken") is False
    taken_before = TrialBook(str(tmp_path / "used.db"))
    taken_before._db.execute("PRAGMA journal_mode = wal")
    taken_before._db.execute("INSERT INTO once VALUES ('first', 'cash:a', 't', ?, 'run-1')", (SHA,))
    taken_before.close()
    assert beside(str(tmp_path / "used.db"))[1:] == (None, None, None)
    used = asked_of(str(tmp_path / "used.db"))  # and one that was used: read the same way, and found used
    assert used.clear is False and states(used)["book"][0] == CONFLICT and of(used, "first_taken") is True
    assert beside(str(tmp_path / "used.db"))[1:] == (None, None, None)


def test_a_book_kept_open_in_the_log_s_mode_keeps_its_log_as_it_is(path):
    """The other side of it (review 8173742649): a caller that keeps the book open - its log is read, the write
    lock asked for, and the log is what it was."""
    book = TrialBook(path)
    try:
        book._db.execute("PRAGMA journal_mode = wal")
        book._db.execute("PRAGMA user_version = 1")
        log = os.path.getsize(path + "-wal")
        assert log > 0
        assert checked_on(book, path, **FIRST).clear is True
        assert os.path.getsize(path + "-wal") == log and os.path.exists(path + "-shm")
        book._db.execute("INSERT INTO once VALUES ('first', 'cash:a', 't', ?, 'run-1')", (SHA,))
        found = checked_on(book, path, **FIRST)
        assert found.clear is False and of(found, "first_taken") is True
    finally:
        book.close()


def test_a_path_made_to_name_another_file_while_the_book_is_being_opened_is_not_that_book_s_file(tmp_path, path, monkeypatch):
    """P1 (review 8173363720): the used book opened - and, before the opening had returned, moved away and an empty
    book put at the path. The connection is on the used book; the path's file, looked at afterwards, is the empty
    one - and was taken for the book's: clear, the first start free. The file is the one this connection locks."""
    from training import trial_guard

    first_run_by_another(path, "delete")
    spare = str(tmp_path / "spare.db")
    TrialBook(spare).close()
    used = (os.stat(path).st_dev, os.stat(path).st_ino)
    real = sqlite3.connect

    def connect(*args, **more):
        made = real(*args, **more)
        monkeypatch.setattr(trial_guard.sqlite3, "connect", real)  # once
        os.rename(path, str(tmp_path / "moved.db"))
        os.rename(spare, path)
        return made

    monkeypatch.setattr(trial_guard.sqlite3, "connect", connect)
    book = TrialBook(path)
    try:
        assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)] and book._file == used != id_of(path)
        found = checked_on(book, path, **FIRST)
        assert found.clear is False and states(found)["book"] == (GAP, "book_mismatch")
    finally:
        book.close()
    moved = TrialBook(str(tmp_path / "moved.db"))
    try:
        taken(checked_on(moved, str(tmp_path / "moved.db"), **FIRST))
    finally:
        moved.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("empty_too", [False, True], ids=["the empty book held by a plain handle", "and by a connection"])
def test_a_book_opened_on_a_kept_descriptor_of_another_file_is_not_its_path_s(tmp_path, path, monkeypatch, journal, empty_too):
    """P1 (review 8175893470): an empty book at the path, kept open here; a used book beside it, held by a connection
    in a read, with a descriptor of it left to the library. As the path's book was opened the two files changed
    names, and changed back when the connection was made: nothing new was opened, the path named the empty book
    before and after and this process had it open - `_file` the empty book's, on a connection that reads the used
    one: clear, the first start free, 43200000 ms left. The file is the one the connection's own locks are on."""
    from training import trial_guard

    used_path, aside = str(tmp_path / "used.db"), str(tmp_path / "aside.db")
    TrialBook(path).close()
    first_run_by_another(used_path, journal)
    empty, used = [(os.stat(one).st_dev, os.stat(one).st_ino) for one in (path, used_path)]
    plain = open(path, "rb")  # noqa: SIM115 - the empty book, kept open
    also = None
    if empty_too:
        also = sqlite3.connect(path)
        also.execute("PRAGMA journal_mode = wal")
        also.execute("SELECT count(*) FROM once").fetchall()
    holder = sqlite3.connect(used_path, isolation_level=None)
    holder.execute("BEGIN")
    holder.execute("SELECT count(*) FROM once").fetchall()
    passing = sqlite3.connect(used_path)
    passing.execute("SELECT count(*) FROM sqlite_master").fetchall()
    passing.close()  # its descriptor is the library's to use again
    real = sqlite3.connect

    def connect(*args, **more):
        monkeypatch.setattr(trial_guard.sqlite3, "connect", real)  # once
        for one, other in ((path, aside), (used_path, path)):
            for side in ("", "-wal", "-shm"):
                if os.path.exists(one + side):
                    os.rename(one + side, other + side)
        made = real(*args, **more)
        made.execute("SELECT count(*) FROM sqlite_master").fetchall()
        for one, other in ((path, used_path), (aside, path)):
            for side in ("", "-wal", "-shm"):
                if os.path.exists(one + side):
                    os.rename(one + side, other + side)
        return made

    monkeypatch.setattr(trial_guard.sqlite3, "connect", connect)
    book = TrialBook(path)
    holder.execute("ROLLBACK")
    try:
        assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)]  # the used book, at the empty one's path
        assert book._file == used != empty  # never the path's
        assert (os.stat(path).st_dev, os.stat(path).st_ino) == empty
        found = checked_on(book, path, **FIRST)
        assert found.clear is False and states(found)["book"] == (GAP, "book_mismatch")
    finally:
        book.close()
        holder.close()
        plain.close()
        if also is not None:
            also.close()
    alone = TrialBook(used_path)  # the used book, asked of by its own path: its first start taken, 700 ms gone
    try:
        assert alone._file == used
        taken(checked_on(alone, used_path, **FIRST))
    finally:
        alone.close()


@pytest.mark.parametrize("kept, journal", [("a plain handle", "delete"), ("a connection", "delete"), ("none", "delete"),
                                           ("a plain handle", "wal"), ("none", "wal")])  # a log moved from under two connections is no fixture
def test_the_one_file_new_to_this_process_may_be_another_opening_s(tmp_path, path, monkeypatch, journal, kept):
    """P1 (review 8176299883): the used book at the path, held by a connection in a read, with a descriptor of it
    left to the library; a spare empty book beside it. When the connection was made - on the kept descriptor: no
    new one - the used book was moved away, the empty one put at the path, opened here and kept open. The one
    file new to this process was the empty book, and was taken for the connection's: clear, the first start free,
    43200000 ms left - on a connection that reads the used book."""
    from training import trial_guard

    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "used.db")
    TrialBook(spare).close()
    first_run_by_another(path, journal)
    used, empty = [(os.stat(one).st_dev, os.stat(one).st_ino) for one in (path, spare)]
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN")
    holder.execute("SELECT count(*) FROM once").fetchall()
    passing = sqlite3.connect(path)
    passing.execute("SELECT count(*) FROM sqlite_master").fetchall()
    passing.close()
    real, more = sqlite3.connect, []

    def connect(*args, **given):
        monkeypatch.setattr(trial_guard.sqlite3, "connect", real)  # once
        made = real(*args, **given)
        for side in ("", "-wal", "-shm"):
            if os.path.exists(path + side):
                os.rename(path + side, moved + side)
        os.rename(spare, path)
        if kept == "a plain handle":
            more.append(open(path, "rb"))  # noqa: SIM115
        elif kept == "a connection":
            more.append(real(path))
            more[-1].execute("SELECT count(*) FROM once").fetchall()
        return made

    monkeypatch.setattr(trial_guard.sqlite3, "connect", connect)
    try:
        book = TrialBook(path)
    except sqlite3.OperationalError:
        # In the log's mode the library may find the log moved from under it and open nothing: no book, no check.
        assert journal == "wal"
        book = None
    holder.execute("ROLLBACK")
    try:
        if book is None:
            return
        assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)]  # the used book
        assert (os.stat(path).st_dev, os.stat(path).st_ino) == empty and book._file != empty and book._file in (used, None)
        found = checked_on(book, path, **FIRST)
        assert found.clear is False and states(found)["book"] in ((GAP, "book_mismatch"), (GAP, "book_unverifiable"))
    finally:
        if book is not None:
            book.close()
        holder.close()
        for one in more:
            one.close()
    import gc

    gc.collect()  # what the case let go of without closing: a book is known alone
    alone = TrialBook(moved)
    try:
        assert alone._file == used
        taken(checked_on(alone, moved, **FIRST))
    finally:
        alone.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_a_book_opened_while_other_databases_are_kept_open_here_is_its_path_s_file(tmp_path, path, journal):
    """The control: a book newly opened, in either mode, beside another database of this process in the log's mode
    and one outside it - known by the file it brought and the index it writes under, or the lock it takes."""
    others = []
    for name, mode in (("x.db", "wal"), ("y.db", "delete")):
        others.append(sqlite3.connect(str(tmp_path / name)))
        others[-1].execute(f"PRAGMA journal_mode = {mode}")
        others[-1].execute("CREATE TABLE t (x)")
        others[-1].commit()
        others[-1].execute("SELECT count(*) FROM t").fetchall()
    import gc

    first_run_by_another(path, journal)
    gc.collect()  # what that run let go of without closing
    book = TrialBook(path)
    try:
        assert book._file == (os.stat(path).st_dev, os.stat(path).st_ino)
        taken(checked_on(book, path, **FIRST))
    finally:
        book.close()
        for one in others:
            one.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_a_book_opened_on_a_descriptor_the_library_kept(path, journal):
    """Found by CASH-06B's full run: a connection closed while another of this process held the file leaves its
    descriptor with the library, which opens the next connection on it - nothing new is opened. The book is known all
    the same, by what the library lets another connection to the path do while it begins to write - in the log's mode
    too, where by locks and descriptors alone it was not (reviews 8177017745, 8204409884)."""
    import gc

    gc.collect()  # connections other tests let go of without closing
    first = TrialBook(path)
    first._db.execute(f"PRAGMA journal_mode = {journal}")
    first._db.execute("SELECT count(*) FROM once").fetchall()
    passing = sqlite3.connect(path)
    passing.execute("SELECT count(*) FROM sqlite_master").fetchall()
    passing.close()  # kept by the library: `first` still holds the file
    again = TrialBook(path)
    try:
        assert again._file == first._file == (os.stat(path).st_dev, os.stat(path).st_ino)
        assert checked_on(again, path, **FIRST).clear is True
    finally:
        again.close()
        first.close()


@pytest.mark.parametrize("old_one", ["opened and closed", "opened and kept"])
def test_a_lock_this_process_no_longer_holds_is_not_taken_for_none(tmp_path, path, monkeypatch, old_one):
    """P1 (review 8177017745): the used book at the path, in the log's mode; a spare empty book beside it, in that
    mode too and kept open by a connection. The path's book opened - newly - and read; then moved away, the spare
    put at the path, and the moved file opened once more and closed: with that every lock this process held on it
    was gone. The only database file seen locked was the empty one, and was taken for the connection's: clear, the
    first start free, 43200000 ms left."""
    import gc

    from training import trial_guard

    gc.collect()
    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "used.db")
    first_run_by_another(path, "wal")
    gc.collect()
    made = TrialBook(spare)
    made._db.execute("PRAGMA journal_mode = wal")
    made.close()
    other = sqlite3.connect(spare)
    other.execute("SELECT count(*) FROM once").fetchall()
    used, empty = [(os.stat(one).st_dev, os.stat(one).st_ino) for one in (path, spare)]
    real, more = sqlite3.connect, []

    def connect(*args, **given):
        monkeypatch.setattr(trial_guard.sqlite3, "connect", real)  # once
        made = real(*args, **given)
        made.execute("SELECT count(*) FROM sqlite_master").fetchall()
        for one, to in ((path, moved), (spare, path)):
            for side in ("", "-wal", "-shm"):
                if os.path.exists(one + side):
                    os.rename(one + side, to + side)
        more.append(open(moved, "rb"))  # noqa: SIM115
        if old_one == "opened and closed":
            more.pop().close()
        return made

    monkeypatch.setattr(trial_guard.sqlite3, "connect", connect)
    try:
        book = TrialBook(path)
    except sqlite3.OperationalError:
        book = None  # the library found its log moved from under it: no book, no check
    try:
        if book is not None:
            assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)]  # the used book
            assert (os.stat(path).st_dev, os.stat(path).st_ino) == empty and book._file != empty
            found = checked_on(book, path, **FIRST)
            assert found.clear is False and states(found)["book"] in ((GAP, "book_mismatch"), (GAP, "book_unverifiable"))
    finally:
        if book is not None:
            book.close()
        other.close()
        for one in more:
            one.close()
    gc.collect()
    alone = TrialBook(moved)  # by its own path, alone: known, its first start taken, 700 ms gone
    try:
        assert alone._file == used
        taken(checked_on(alone, moved, **FIRST))
    finally:
        alone.close()


def test_a_book_on_a_kept_descriptor_is_known_where_this_process_keeps_another_file_in_the_log_s_mode(tmp_path, path):
    """What was the limit of it (review 8175893470): in the log's mode a connection's lock on its file is one with
    every other of this process's on that file, and is not seen to be taken; with another database kept open here in
    that mode there were two files it could be. The library knows which connections are on one file, and is asked."""
    import gc

    gc.collect()
    other = sqlite3.connect(str(tmp_path / "other.db"))
    other.execute("PRAGMA journal_mode = wal")
    other.execute("CREATE TABLE t (x)")
    other.commit()
    first = TrialBook(path)
    first._db.execute("PRAGMA journal_mode = wal")
    first._db.execute("SELECT count(*) FROM once").fetchall()
    passing = sqlite3.connect(path)
    passing.execute("SELECT count(*) FROM sqlite_master").fetchall()
    passing.close()
    again = TrialBook(path)
    try:
        assert again._file == id_of(path) and checked_on(again, path, **FIRST).clear is True
    finally:
        again.close()
        first.close()
        other.close()


def test_a_book_made_new_or_opened_again_is_the_file_its_path_names(tmp_path, path):
    made = TrialBook(path)
    try:
        assert made._file == (os.stat(path).st_dev, os.stat(path).st_ino) and checked_on(made, path, **FIRST).clear is True
    finally:
        made.close()
    again, other = TrialBook(path), TrialBook(str(tmp_path / "other.db"))  # another book open beside it: each its own file
    try:
        assert again._file == (os.stat(path).st_dev, os.stat(path).st_ino) != other._file
        assert checked_on(again, path, **FIRST).clear is True
        second = TrialBook(path)  # the same file opened a second time in one process: the same file
        try:
            assert second._file == again._file and checked_on(second, path, **FIRST).clear is True
        finally:
            second.close()
    finally:
        again.close()
        other.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_a_statement_that_writes_and_was_not_read_to_its_end_is_writing_not_yet_in_the_file(path, journal):
    """P1 (review 8173122495): `INSERT INTO once ... RETURNING name` on a connection that commits by itself, its
    row not fetched: `in_transaction` is False, the connection sees its row, the file has none - and the first
    start was free. The file's write lock is held: a gap. The caller's row is the caller's to fetch; fetched, the
    writing is in the file and is read."""
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    try:
        reading = book._db.execute("SELECT name FROM sqlite_master")
        reading.fetchone()
        assert checked_on(book, path, **FIRST).clear is True  # a cursor that only reads: nothing against it
        reading.fetchall()
        cursor = book._db.execute("INSERT INTO once VALUES ('first', 'cash:a', 't', ?, 'run-1') RETURNING name", (SHA,))
        assert book._db.in_transaction is False
        found = checked_on(book, path, **FIRST)
        assert found.clear is False and states(found)["book"] == (GAP, "book_being_written")
        assert cursor.fetchall() == [("first",)]  # not fetched for it
        after = checked_on(book, path, **FIRST)
        assert after.clear is False and states(after)["book"][0] == CONFLICT and of(after, "first_taken") is True
    finally:
        book.close()


def test_a_book_that_is_not_the_plan_s_file_or_a_file_that_is_not_there_is_a_gap(tmp_path, path):
    other = TrialBook(str(tmp_path / "other.db"))
    TrialBook(path).close()
    try:
        found = checked_on(other, path)
        assert found.clear is False and states(found)["book"] == (GAP, "book_mismatch")
    finally:
        other.close()
    book = TrialBook(path)
    try:
        plan = Plan("cash", TASK, SHA, "run-2", str(tmp_path / "none.db"), (DEP,), ("seeds-1",), enabled=True)
        found = prestart(listed(), plan, book, "b", TEN, None, ON_RECORD)
        assert states(found)["book"] == states(found)["share"] == (GAP, "book_mismatch") or \
            states(found)["book"] == (GAP, "book_unverifiable")
        assert states(found)["entry"] == (CONFLICT, "book_unverifiable") and not os.path.exists(str(tmp_path / "none.db"))
    finally:
        book.close()


# ------------------------------------------------------------------------------------------------- readings that fail


class Unreadable:
    """A supervisor one of whose words cannot be read."""

    def __init__(self, inner, key):
        self.__dict__["_inner"], self.__dict__["_key"] = inner, key

    def __getattr__(self, key):
        if key == self._key:
            raise OSError
        return getattr(self._inner, key)


@pytest.mark.parametrize("key, item, what", [("task", "task", "not_said"), ("version", "version", "not_said"), ("run_id", "run_id", "not_said"),
                                             ("records", "reclaimed", "no_record"), ("system", "run_id", "system_not_told"),
                                             ("missing", "isolation", ",".join(REQUIRED))])
def test_a_supervisor_one_of_whose_words_cannot_be_read_is_a_gap_and_not_an_error(path, key, item, what):
    """P2 (review 8172709248): a label or the record of calls that raised when read was raised on."""
    plan = Plan("cash", TASK, SHA, "run-2", path, (DEP,), ("seeds-1",), enabled=True)
    host = Host()
    watcher = Unreadable(GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-2", enabled=True), TASK, SHA, "run-2"), key)
    book = TrialBook(path)
    before = content(path)
    try:
        found = prestart(listed(), plan, book, "b", TEN, watcher, ON_RECORD)
    finally:
        book.close()
    assert found.clear is False and states(found)[item] == (GAP, what)
    assert content(path) == before and not [call for call in host.calls if call[0] != "read"]


@pytest.mark.parametrize("read", [0, 1, 2])
def test_records_that_fail_while_they_are_read_leave_no_balance_and_keep_what_was_read(path, read):
    """... and records that gave the file's own and a use of 43190000 ms of the cash share and then failed were
    refused with the cash share shown unused and whole. What was read is counted; no share is given a balance."""
    def records():
        yield from (*ON_RECORD, *NEARLY_USED)[:read]
        raise OSError

    found = the_project_s(path, records())
    assert found.clear is False and states(found)["records"] == (GAP, "bad_history") and of(found, "records_read_whole") is False
    assert dict(of(found, "used_ms")) == {"cash": CASH - 10_000 if read == 2 else 0, "mtt": 0, "speed": 64820}  # the file's, read or not
    assert dict(of(found, "left_ms")) == {"cash": None, "mtt": None, "speed": None}
    assert states(found)["share"] == (GAP, "records_not_read") and of(found, "left_out") == (() if read else (ON_RECORD[0].run_id,))


# ------------------------------------------------------------------------------------------------- the system's own run


def test_a_system_that_makes_its_groups_under_another_run_s_name_or_cannot_say_is_not_this_run_s(path):
    """P2 (review 8172356987): list, plan and supervisor all `run-2`, the system under them `run-1` - where the
    groups are really made - was clear."""
    assert asked(path)[0].clear is True and asked(path, under="run-2")[0].clear is True
    other, host, _ = asked(path, under="run-1")
    assert other.clear is False and states(other)["run_id"] == (CONFLICT, "system_of_another_run")
    assert not [call for call in host.calls if call[0] != "read"]
    plan = Plan("cash", TASK, SHA, "run-2", path, (DEP,), ("seeds-1",), enabled=True)

    class Silent:
        def missing(self):
            return ()

    class Failing(Silent):
        @property
        def run_id(self):
            raise OSError

    class Numbered(Silent):
        run_id = 2

    book = TrialBook(path)
    try:
        for system in (Silent(), Failing(), Numbered()):
            found = prestart(listed(), plan, book, "b", TEN, GroupSupervisor(system, TASK, SHA, "run-2"), (), made_up=True)
            assert found.clear is False and states(found) == {"run_id": (GAP, "system_not_told")}
    finally:
        book.close()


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
        found = prestart(listed(), plan, book, "b", TEN, watcher, history, made_up=True)
    finally:
        book.close()
    assert code == "balance_unknown" and states(found)["entry"] == (CONFLICT, code) and found.clear is False


# ------------------------------------------ review 8204409884: a lock that is not seen is not one that is not held


INDEX_KEPT, FILE_SHARED = 128, 0x40000002


def looks_without(monkeypatch, name, of, times):
    """Each of the first `times` looks (`_maps`, `_writes`) that shows the file `of()` leaves it out. How many did."""
    from training import trial_guard

    real, left_out = getattr(trial_guard, name), []

    def looked(*asked):
        found = real(*asked)
        shown = [one for one in found or () if one == of()]
        if shown and len(left_out) < times:
            left_out.append(of())
            found = Counter({one: times for one, times in found.items() if one not in shown}) if name == "_maps" else found - {of()}
        return found

    monkeypatch.setattr(trial_guard, name, looked)
    return left_out


def id_of(path):
    return (os.stat(path).st_dev, os.stat(path).st_ino)


@pytest.mark.parametrize("times", [0, 1, 10**9], ids=["no line missed", "one line missed once", "missed every time"])
def test_a_used_book_whose_lock_was_missed_is_not_taken_for_the_empty_one_at_its_path(tmp_path, path, monkeypatch, times):
    """The used book, in the log's mode, held open by a reader, with a descriptor of it left to the library. As it is
    opened again it is moved away with what lies beside it, and an empty book is put at the path, and is being read
    by another connection until the book is made. The one line of the reader's lock on byte 128 left out of the look
    before: `_file` was the empty book's, and both checks clear, 43200000 ms left."""
    from tests.test_joint_prestart import pair
    from training import trial_guard
    from training.joint_prestart import together

    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "used.db")
    TrialBook(spare).close()
    first_run_by_another(path, "wal")
    used, empty = id_of(path), id_of(spare)
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN")
    holder.execute("SELECT count(*) FROM once").fetchall()
    passing = sqlite3.connect(path)
    passing.execute("SELECT count(*) FROM sqlite_master").fetchall()
    passing.close()
    real, more = sqlite3.connect, []

    def connect(*args, **given):
        monkeypatch.setattr(trial_guard.sqlite3, "connect", real)  # once
        made = real(*args, **given)
        for side in ("", "-wal", "-shm"):
            if os.path.exists(path + side):
                os.rename(path + side, moved + side)
        os.rename(spare, path)
        more.append(real(path, isolation_level=None))
        more[-1].execute("BEGIN")
        more[-1].execute("SELECT count(*) FROM once").fetchall()
        return made

    left_out = looks_without(monkeypatch, "_maps", lambda: used, times)
    monkeypatch.setattr(trial_guard.sqlite3, "connect", connect)
    book = TrialBook(path)
    try:
        assert bool(left_out) is bool(times)
        for one in (holder, *more):
            one.execute("ROLLBACK")
        if os.path.exists(path + "-wal") and os.path.getsize(path + "-wal") == 0:
            os.rename(path + "-wal", str(tmp_path / "aside-wal"))
        assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)] and more[0].execute("SELECT count(*) FROM once").fetchall() == [(0,)]
        assert id_of(path) == empty != used and book._file == (used if times < 8 else None)  # never the path's
        found = checked_on(book, path, **FIRST)
        assert found.clear is False and states(found)["book"] == (GAP, "book_mismatch")
        both = together(pair(path)[0], book, ON_RECORD)
        assert both.clear is False and any("book_mismatch" in gap for gap in both.gaps), both.gaps
    finally:
        book.close()
        for one in (holder, *more):
            one.close()
    monkeypatch.undo()
    alone = TrialBook(moved)
    try:
        assert alone._file == used
        taken(checked_on(alone, moved, **FIRST))
    finally:
        alone.close()


@pytest.mark.parametrize("journal, how", [("delete", "_maps"), ("wal", "_maps"), ("wal", "_writes")])
@pytest.mark.parametrize("times", [1, 7, 10**9])
def test_a_line_missed_while_nothing_is_amiss_is_looked_for_again_and_a_line_never_seen_is_not_known(path, monkeypatch, journal, how, times):
    """Of its own reading, and, where that says nothing, of its own lock. Not to be shown at all is no other file."""
    from training import trial_guard

    made = sqlite3.connect(path)
    made.execute(f"PRAGMA journal_mode = {journal}")
    made.close()
    TrialBook(path).close()  # its tables are in the file, and not in the log alone
    if how == "_writes":
        monkeypatch.setattr(trial_guard, "_mapped", lambda _db: None)
    left_out = looks_without(monkeypatch, how, lambda: id_of(path), times)
    book = TrialBook(path)
    try:
        known = times == 1 or (journal, how) == ("wal", "_maps")  # (what its reading does not say, its file to itself does)
        assert len(left_out) == (min(8, times))
        assert book._file == (id_of(path) if known else None) and book._db.in_transaction is False
        assert book._gap == ("book_file_untold" if not known and times > 8 else None)
        assert book._db.execute("PRAGMA busy_timeout").fetchone() == (5000,) and book._db.execute("PRAGMA locking_mode").fetchone() == ("normal",)
        found = checked_on(book, path, **FIRST)
        assert found.clear is known and states(found).get("book") == (None if known else (GAP, book._gap or "book_mismatch"))
        assert book.trials() == [] == book.started_once()
    finally:
        book.close()


@pytest.mark.parametrize("times", [1, 7, 10**9])
@pytest.mark.parametrize("which", [INDEX_KEPT, FILE_SHARED])
def test_a_book_kept_open_here_is_known_to_be_by_a_look_that_shows_both_its_locks(path, monkeypatch, which, times):
    from training import prestart_check

    book = TrialBook(path)
    real, looks = prestart_check._spans, []
    try:
        book._db.execute("PRAGMA journal_mode = wal")
        book._db.execute("PRAGMA user_version = 1")

        def looked(kind):
            looks.append(kind)
            return {one for one in real(kind) if one[1] != which} if len(looks) <= times else real(kind)

        monkeypatch.setattr(prestart_check, "_spans", looked)
        found = checked_on(book, path, **FIRST)
        assert len(looks) == min(times + 1, 8) and found.clear is (times < 8)
        assert states(found).get("book") == (None if times < 8 else (GAP, "book_being_written"))
    finally:
        book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_a_book_this_process_is_writing_in_beside_it_is_not_taken_for_the_one_opened(tmp_path, path, monkeypatch, journal):
    """Another database of this process is being written in all the while, and its lock was missed before; the opened
    book's own is missed every time. It is not the other one's file - and with nothing missed it is its own."""
    from training import trial_guard

    other = str(tmp_path / "other.db")
    for name in (path, other):
        made = sqlite3.connect(name, isolation_level=None)
        made.execute(f"PRAGMA journal_mode = {journal}")
        made.execute("CREATE TABLE t (x)")
        made.close()
    writing = sqlite3.connect(other, isolation_level=None)
    writing.execute("PRAGMA locking_mode = exclusive")
    writing.execute("SELECT count(*) FROM t").fetchall()
    writing.execute("BEGIN IMMEDIATE")
    first = FILE_SHARED
    theirs, real, looks, reads = id_of(other), trial_guard._writes, [], trial_guard._mapped

    def looked(byte):
        looks.append(byte)
        assert byte == first
        return {theirs} if len(looks) > 1 else set()

    try:
        monkeypatch.setattr(trial_guard, "_mapped", lambda _db: None)
        monkeypatch.setattr(trial_guard, "_writes", looked)
        book = TrialBook(path)
        assert (len(looks) > 2) is (journal == "wal") and book._file is None
        book.close()
        monkeypatch.setattr(trial_guard, "_writes", real)
        book = TrialBook(path)
        assert book._file is None or (journal == "wal" and theirs not in real(first))  # with two that could be it, it is not known
        book.close()
        monkeypatch.setattr(trial_guard, "_mapped", reads)
        book = TrialBook(path)
        assert book._file == id_of(path)
        book.close()
        writing.execute("ROLLBACK")
        book = TrialBook(path)
        assert book._file == id_of(path)
        book.close()
    finally:
        writing.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_a_book_someone_is_writing_in_is_not_waited_for_and_not_known(path, journal):
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    book.close()
    writing = sqlite3.connect(path, isolation_level=None)
    from training.trial_guard import _file_of

    try:
        ours = sqlite3.connect(path, isolation_level=None)
        assert _file_of(ours) == id_of(path)
        writing.execute("BEGIN IMMEDIATE")
        assert _file_of(ours) is None and ours.in_transaction is False
        writing.execute("ROLLBACK")
        ours.close()
    finally:
        writing.close()


def test_this_process_s_locks_are_read_off_its_own_descriptors_as_the_whole_table_has_them(path):
    from training.trial_guard import _spans

    book = TrialBook(path)
    try:
        book._db.execute("PRAGMA journal_mode = wal")
        book._db.execute("BEGIN IMMEDIATE")
        for kind in ("READ", "WRITE"):
            mine = _spans(kind)
            with open("/proc/locks") as table:
                lines = [line.split() for line in table]
            whole = {(int(line[5].rpartition(":")[2]), int(line[6]), line[7]) for line in lines
                     if line[1:4] == ["POSIX", "ADVISORY", kind] and line[4] == str(os.getpid())}
            assert mine and whole <= {(file[1], first, last) for file, first, last in mine}
        book._db.execute("ROLLBACK")
    finally:
        book.close()


def swapped(monkeypatch, path, spare, moved, at_the_connect, then):
    """As the book is opened: `at_the_connect` is run, the library opens what is at the path, and that is moved away
    and the spare one put there; `then` is given the library's own `connect`."""
    from training import trial_guard

    real = sqlite3.connect

    def connect(*args, **more):
        monkeypatch.setattr(trial_guard.sqlite3, "connect", real)  # once
        at_the_connect()
        made = real(*args, **more)
        for side in ("", "-wal", "-shm"):
            if os.path.exists(path + side):
                os.rename(path + side, moved + side)
        os.rename(spare, path)
        then(real)
        return made

    monkeypatch.setattr(trial_guard.sqlite3, "connect", connect)


@pytest.mark.parametrize("holder", ["a plain handle", "a connection that read nothing"])
@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_a_descriptor_s_number_and_file_do_not_say_that_it_is_the_one_from_before(tmp_path, path, monkeypatch, journal, holder):
    """The adversarial review's own: the used book was open here and is closed as the book is opened, and the library
    opens it again under the same number. Nothing seemed new but the empty book put at the path - not one lock line
    missed - and the used book was called by the empty one's file: clear, the first start free."""
    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "moved.db")
    TrialBook(spare).close()
    first_run_by_another(path, journal)
    empty, used = id_of(spare), id_of(path)
    held = open(path, "rb") if holder == "a plain handle" else sqlite3.connect(path)  # noqa: SIM115
    beside = []

    def then(real):
        beside.append(real(path, isolation_level=None))
        beside[0].execute("BEGIN")
        beside[0].execute("SELECT count(*) FROM once").fetchall()

    swapped(monkeypatch, path, spare, moved, held.close, then)
    book = TrialBook(path)
    try:
        assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)] and id_of(path) == empty != used
        assert book._file in ((used,) if journal == "delete" else (used, None)) and checked_on(book, path, **FIRST).clear is False
    finally:
        book.close()
        beside[0].close()


@pytest.mark.parametrize("missed", ["its own line", "its own and the other's", "none: its lock was dropped"])
def test_another_s_lock_to_write_is_not_this_connection_s(tmp_path, path, monkeypatch, missed):
    """The empty book at the path is begun to be written in by another connection here while this one's lock is looked
    for, and this one's line is not seen: the one lock seen is the other's, on the file at the path."""
    from training import trial_guard

    spare, moved, beside, asked, real_writes = str(tmp_path / "spare.db"), str(tmp_path / "moved.db"), [], [], trial_guard._writes
    TrialBook(spare).close()
    first_run_by_another(path, "delete")
    empty, used = id_of(spare), id_of(path)
    swapped(monkeypatch, path, spare, moved, lambda: None, lambda real: beside.append(real(path, isolation_level=None)))

    def writes(byte):
        asked.append(byte)
        first = len(asked) == 1  # the first look after this connection began to write
        if missed.startswith("none"):
            open(moved, "rb").close()
        if not beside[0].in_transaction and (first or missed == "its own and the other's"):
            beside[0].execute("BEGIN IMMEDIATE")
        found = real_writes(byte)
        if missed != "its own and the other's":
            beside[0].rollback()
        if missed.startswith("none"):
            return found
        return found - {used} - ({empty} if missed == "its own and the other's" and len(asked) in (1, 9, 16) else set())

    monkeypatch.setattr(trial_guard, "_mapped", lambda _db: None)  # (its reading alone would have said it)
    monkeypatch.setattr(trial_guard, "_writes", writes)
    book = TrialBook(path)
    monkeypatch.setattr(trial_guard, "_writes", real_writes)
    try:
        beside[0].rollback()
        assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)] and id_of(path) == empty
        assert book._file is None and checked_on(book, path, **FIRST).clear is False
    finally:
        book.close()
        beside[0].close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("other", ["delete", "wal"])
def test_another_database_of_this_process_being_written_does_not_hide_which_file_the_book_is(tmp_path, path, journal, other):
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    book.close()
    writing = sqlite3.connect(str(tmp_path / "other.db"), isolation_level=None)
    writing.execute(f"PRAGMA journal_mode = {other}")
    writing.execute("BEGIN IMMEDIATE")
    book = TrialBook(path)
    try:
        assert book._file == id_of(path) and checked_on(book, path, **FIRST).clear is True
    finally:
        book.close()
        writing.close()


@pytest.mark.parametrize("readers", [1, 3, 4, 5])
def test_locks_that_the_system_gives_as_one_are_each_seen(path, readers):
    """Readers at as many places of the log: their bytes and the one that says the index is in use are neighbours."""
    book = TrialBook(path)
    book._db.execute("PRAGMA journal_mode = wal")
    beside, more = [], sqlite3.connect(path, isolation_level=None)
    more.execute("CREATE TABLE IF NOT EXISTS beside (x)")
    for number in range(readers):
        more.execute("INSERT INTO beside VALUES (?)", (number,))
        beside.append(sqlite3.connect(path, isolation_level=None))
        beside[-1].execute("BEGIN")
        beside[-1].execute("SELECT count(*) FROM beside").fetchall()
    try:
        assert checked_on(book, path, **FIRST).clear is True
    finally:
        for one in (*beside, more, book):
            one.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("what", ["a log opened twice to write", "an empty log opened twice", "a log copied", "a database twice", "one in the log's mode twice"])
def test_what_else_is_open_here_more_than_once_does_not_hide_which_file_the_book_is(tmp_path, path, journal, what):
    """Output and errors each sent to one file, a second connection to some other database: the book is known."""
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    book.close()
    other = str(tmp_path / "other")
    if "log " in what:
        mode = "a" if "write" in what else "a+"
        kept = [open(other, mode), open(other, mode)]  # noqa: SIM115
        if "empty" not in what:
            kept[0].write("said\n")
            kept[0].flush()
        if "copied" in what:
            kept[1].close()
            kept[1] = os.fdopen(os.dup(kept[0].fileno()), "a")
    else:
        kept = [sqlite3.connect(other), sqlite3.connect(other)]
        kept[0].execute(f"PRAGMA journal_mode = {'wal' if 'mode' in what else 'delete'}")
        kept[0].execute("CREATE TABLE t (x)")
        kept[0].commit()
        for one in kept:
            one.execute("SELECT * FROM t").fetchall()
    book = TrialBook(path)
    try:
        assert book._file == id_of(path) and checked_on(book, path, **FIRST).clear is True
    finally:
        for one in (book, *kept):
            one.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("how", ["another wrote as it was looked", "and its own lock was dropped"])
def test_a_kept_descriptor_and_others_writing_at_the_right_moments_do_not_make_it_the_path_s(tmp_path, path, monkeypatch, journal, how):
    """The second adversarial review's own: the used book is opened on a descriptor kept here, and moved away; the
    lock it takes is hidden by one that was held as this was first looked, or is dropped; and another connection
    begins to write in the empty book at the path as it is looked again. No line is missed in any look - and the one
    lock that seemed taken was the other's, on the file at the path: clear, the first start free."""
    from training import trial_guard

    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "moved.db")
    book = TrialBook(spare)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    book.close()
    first_run_by_another(path, journal)
    used = id_of(path)
    first = sqlite3.connect(path, isolation_level=None)
    first.execute("SELECT count(*) FROM once").fetchall()
    if journal == "delete":
        first.execute("BEGIN")  # so that the library keeps the next one's descriptor
        first.execute("SELECT count(*) FROM once").fetchall()
    passing = sqlite3.connect(path)
    passing.execute("SELECT count(*) FROM once").fetchall()
    passing.close()
    if journal == "delete":
        first.execute("ROLLBACK")
    if how == "another wrote as it was looked":
        first.execute("BEGIN IMMEDIATE")
    beside, asked, real_writes = [], [], trial_guard._writes
    swapped(monkeypatch, path, spare, moved, lambda: None, lambda real: beside.append(real(path, isolation_level=None)))

    def writes(byte):
        asked.append(byte)
        if first.in_transaction:
            first.execute("ROLLBACK")
        if len(asked) == 2:
            if how != "another wrote as it was looked":
                open(moved + ("-shm" if journal == "wal" else ""), "rb").close()
            beside[0].execute("BEGIN IMMEDIATE")
        elif len(asked) > 8:
            beside[0].rollback()
        return real_writes(byte)

    monkeypatch.setattr(trial_guard, "_mapped", lambda _db: None)  # (its reading alone would have said it)
    monkeypatch.setattr(trial_guard, "_writes", writes)
    book = TrialBook(path)
    monkeypatch.setattr(trial_guard, "_writes", real_writes)
    try:
        beside[0].rollback()
        assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)]
        assert book._file in (used, None) and checked_on(book, path, **FIRST).clear is False
    finally:
        for one in (book, first, *beside):
            one.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_asking_which_file_it_is_writes_nothing_and_makes_no_file(tmp_path, path, monkeypatch, journal):
    from training.trial_guard import _file_of

    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    book._db.execute("SELECT count(*) FROM once").fetchall()
    # (by their marks: a file opened here and closed again would take this process's locks on it away)
    kept = lambda: {one: (tmp_path / one).stat().st_mtime_ns for one in os.listdir(tmp_path)
                    if not one.endswith("-shm")}
    before, changes = kept(), book._db.total_changes
    try:
        assert _file_of(book._db) == id_of(path)
        assert kept() == before and book._db.total_changes == changes and book._db.in_transaction is False
        memory = sqlite3.connect(":memory:", isolation_level=None)
        assert _file_of(memory) is None  # it is on no file
        memory.close()
    finally:
        book.close()


@pytest.mark.parametrize("held", [False, True], ids=["nobody has the other open", "another has it open"])
def test_asking_which_file_it_is_carries_no_log_into_another_file_and_takes_none_away(tmp_path, path, held):
    """The third and the fourth adversarial review's own: the book's file is moved without its log, and an empty one put
    at the path. Tried against a second connection to the path, as it was for a while, the log was taken for the empty
    one's, written into it and deleted. Nothing is opened now; and the file is told, whatever it is called."""
    from training.trial_guard import _file_of

    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "used.db")
    TrialBook(spare).close()
    more = sqlite3.connect(spare)
    more.execute("PRAGMA journal_mode = wal")
    if held:
        more.execute("SELECT count(*) FROM once").fetchall()
        for side in ("-wal", "-shm"):
            os.unlink(spare + side)
    else:
        more.close()
    book = TrialBook(path)
    book._db.execute("PRAGMA journal_mode = wal")
    book._db.execute("INSERT INTO unconfirmed VALUES ('kept')")
    used = id_of(path)
    os.rename(path, moved)
    os.rename(spare, path)
    log, empty = os.stat(path + "-wal"), os.stat(path)
    try:
        assert _file_of(book._db) == used != id_of(path)
        assert (os.stat(path + "-wal").st_ino, os.stat(path + "-wal").st_size) == (log.st_ino, log.st_size) and log.st_size > 0
        assert os.stat(path).st_mtime_ns == empty.st_mtime_ns and os.path.exists(path + "-shm")
        assert book.unconfirmed() == ["kept"]
    finally:
        book.close()
        more.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_a_write_begun_in_another_database_as_it_is_looked_leaves_the_book_known(tmp_path, path, monkeypatch, journal):
    from training import trial_guard

    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    book.close()
    other, asked, real = sqlite3.connect(str(tmp_path / "other.db"), isolation_level=None), [], trial_guard._writes
    other.execute(f"PRAGMA journal_mode = {journal}")
    other.execute("CREATE TABLE t (x)")

    def writes(byte):
        asked.append(byte)
        if len(asked) == 2:
            other.execute("BEGIN IMMEDIATE")
        return real(byte)

    monkeypatch.setattr(trial_guard, "_mapped", lambda _db: None)  # (its reading alone would have said it)
    monkeypatch.setattr(trial_guard, "_writes", writes)
    book = TrialBook(path)
    try:
        assert other.in_transaction is (journal == "wal") and book._file == (id_of(path) if journal == "wal" else None)
    finally:
        book.close()
        other.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("written", ["/{}", "//{}", "a file whose name ends as one that is gone", "a?b#c%20 d"])
def test_however_a_healthy_book_s_path_is_written_it_is_known(tmp_path, journal, written):
    named = str(tmp_path / {"/": "t0.db"}.get(written[:1], f"{written} (deleted)" if "gone" in written else written))
    named = written.format(named) if written.startswith("/") else named
    TrialBook(named).close()
    for _ in range(2):
        book = TrialBook(named)
        assert book._file == id_of(named)
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        book.close()


def test_whatever_others_really_do_meanwhile_a_used_book_is_never_the_empty_one_s_file(tmp_path, monkeypatch):
    """Real threads, nothing injected but the move: one begins to write in the empty book at the path and lets go, over
    and over, one opens the used book and closes it, which takes this process's locks on it away."""
    import threading

    for number in range(60):
        folder = tmp_path / str(number)
        folder.mkdir()
        path, spare, moved = (str(folder / one) for one in ("t0.db", "spare.db", "used.db"))
        TrialBook(spare).close()
        first_run_by_another(path, "delete")
        empty, over, threads = id_of(spare), threading.Event(), []

        def write(path=path, over=over):
            db = sqlite3.connect(path, isolation_level=None, timeout=0)
            while not over.is_set():
                try:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("ROLLBACK")
                except sqlite3.OperationalError:
                    pass
            db.close()

        def touch(moved=moved, over=over):
            while not over.is_set():
                open(moved, "rb").close()

        def then(_real, threads=threads, write=write, touch=touch):
            for one in (write, touch):
                threads.append(threading.Thread(target=one))
                threads[-1].start()

        swapped(monkeypatch, path, spare, moved, lambda: None, then)
        try:
            book = TrialBook(path)
        except sqlite3.Error:
            book = None  # the tables could not be asked for: no book at all
        finally:
            over.set()
            for one in threads:
                one.join()
        if book is not None:
            assert book._file != empty and book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)]
            book.close()


def test_a_journal_at_the_path_that_is_another_file_s_is_left_there(tmp_path, path):
    """The fourth adversarial review's own: the used book is being written, its journal is on the disk already, and its
    file alone is moved. Another database is at the path: a connection to it would take the journal for its own."""
    from training.trial_guard import _file_of

    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "used.db")
    for name in (path, spare):
        db = sqlite3.connect(name)
        db.execute("CREATE TABLE t (x)")
        db.executemany("INSERT INTO t VALUES (?)", [(name * 40,)] * 400)
        db.commit()
        db.close()
    writer, asked, also = sqlite3.connect(path, isolation_level=None), sqlite3.connect(path, isolation_level=None), sqlite3.connect(spare)
    also.execute("SELECT count(*) FROM t").fetchall()
    writer.execute("PRAGMA cache_size = 2")
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("UPDATE t SET x = x || 'more'")
    os.rename(path, moved)
    os.rename(spare, path)
    before, size = os.stat(path).st_mtime_ns, os.stat(path + "-journal").st_size
    try:
        assert size > 0 and _file_of(asked) is None
        assert os.stat(path).st_mtime_ns == before and os.stat(path + "-journal").st_size == size
    finally:
        for one in (asked, writer, also):
            one.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("rest, hold", [(0.0003, 0.0001), (0.001, 0.0003), (0, 0)])
def test_one_who_writes_in_the_other_file_in_a_rhythm_is_not_taken_for_this_connection(tmp_path, path, monkeypatch, journal, rest, hold):
    """The fourth adversarial review's own: a thread that begins and lets go in the empty book at the path, in a time
    of its own. The used book's file is told all the same, or is not known - by the connection's own locks, and with
    those taken away as fast as can be."""
    import threading
    import time

    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "used.db")
    book = TrialBook(spare)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    book.close()
    first_run_by_another(path, journal)
    used, over, threads = id_of(path), threading.Event(), []

    def write():
        db = sqlite3.connect(path, isolation_level=None, timeout=0)
        while not over.is_set():
            db.execute("BEGIN IMMEDIATE")
            time.sleep(hold)
            db.execute("ROLLBACK")
            time.sleep(rest)
        db.close()

    def touch():
        while not over.is_set():  # (its index was made at the path, or was moved with it)
            for one in (moved, moved + "-shm", path + "-shm"):
                with contextlib.suppress(FileNotFoundError):  # (gone again just now)
                    open(one, "rb").close()

    def start(one):
        threads.append(threading.Thread(target=one))
        threads[-1].start()

    from training.trial_guard import _file_of

    swapped(monkeypatch, path, spare, moved, lambda: None, lambda _real: start(write))
    book = TrialBook(path)
    try:
        assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)]
        found = [book._file, *(_file_of(book._db) for _ in range(30))]
        start(touch)
        found += [_file_of(book._db) for _ in range(30)]
        assert set(found) <= {used, None} and (used in found or journal == "wal")
    finally:
        over.set()
        for one in threads:
            one.join()
        book.close()


@pytest.mark.parametrize("when", ["before it is opened", "as it is opened"])
def test_two_databases_in_the_log_s_mode_that_change_names_without_their_indexes_are_not_taken_for_each_other(tmp_path, path, monkeypatch, when):
    """The fifth adversarial review's own: two files and two indexes, all named as if they went together, each file with
    the other's. By the names the used book was the empty one's file: clear, the first start free."""
    from training import trial_guard

    spare, aside = str(tmp_path / "spare.db"), str(tmp_path / "aside.db")
    book = TrialBook(spare)
    book._db.execute("PRAGMA journal_mode = wal")
    book.close()
    first_run_by_another(path, "wal")
    other = sqlite3.connect(spare)
    other.execute("SELECT count(*) FROM once").fetchall()
    used, empty, real, first = id_of(path), id_of(spare), sqlite3.connect, []

    def exchange():
        for one, to in ((path, aside), (spare, path), (aside, spare)):
            os.rename(one, to)

    if when == "before it is opened":
        first.append(sqlite3.connect(path))
        first[0].execute("SELECT count(*) FROM once").fetchall()
        exchange()

    def connect(*args, **more):
        made = real(*args, **more)
        monkeypatch.setattr(trial_guard.sqlite3, "connect", real)  # once
        exchange()
        return made

    if when == "as it is opened":
        monkeypatch.setattr(trial_guard.sqlite3, "connect", connect)
    book = TrialBook(path)
    try:
        really = used if book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)] else empty
        assert book._file == really == (used if when == "as it is opened" else empty)
        assert checked_on(book, path, **FIRST).clear is (really == id_of(path))
        monkeypatch.setattr(trial_guard, "_mapped", lambda _db: None)
        assert trial_guard._file_of(book._db) in ((really,) if when == "as it is opened" else (None,))  # by its own lock, if alone
        monkeypatch.setattr(trial_guard, "_held_alone", lambda _db: None)
        assert trial_guard._file_of(book._db) is None  # by names and locks alone it is not known, with two of them here
    finally:
        for one in (book, other, *first):
            one.close()


@pytest.mark.parametrize("what", ["one that is asked nothing by", "one that only writes", "one that holds its file alone", "one that was read raw", "two that are gone"])
def test_what_state_another_database_in_the_log_s_mode_is_in_does_not_hide_which_file_the_book_is(tmp_path, path, what):
    book = TrialBook(path)
    book._db.execute("PRAGMA journal_mode = wal")
    book.close()
    kept, numbers = [], []
    for name in ("other.db", "other.db") if what == "two that are gone" else ("other.db",):
        other = str(tmp_path / name)
        kept.append(sqlite3.connect(other, isolation_level=None))
        kept[-1].execute("PRAGMA journal_mode = wal")
        kept[-1].execute("CREATE TABLE t (x)")
        if what == "two that are gone":
            for side in ("", "-wal", "-shm"):
                os.unlink(other + side)
    if what == "one that holds its file alone":
        kept[0].execute("PRAGMA locking_mode = exclusive")
        kept[0].execute("INSERT INTO t VALUES (1)")
    elif what == "one that was read raw":
        open(other, "rb").close()
    elif what.startswith("one that is asked") or what == "one that only writes":
        numbers += [os.open(one, os.O_PATH if "asked" in what else os.O_WRONLY) for one in (other, path)]
    book = TrialBook(path)
    try:
        assert book._file == id_of(path) and checked_on(book, path, **FIRST).clear is True
    finally:
        for one in (book, *kept):
            one.close()
        for one in numbers:
            os.close(one)


@pytest.mark.parametrize("journal", ["delete", "wal", "persist", "truncate"])
@pytest.mark.parametrize("allowed", [0, 65536])
def test_how_the_connection_reads_and_waits_is_as_it_was_after_it_is_asked(path, journal, allowed):
    from training.trial_guard import _file_of

    book = TrialBook(path)
    try:
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        book._db.execute(f"PRAGMA mmap_size = {allowed}")
        book._db.execute("PRAGMA busy_timeout = 1234")
        assert _file_of(book._db) == id_of(path) and book._db.in_transaction is False
        assert [book._db.execute(f"PRAGMA {one}").fetchone()[0] for one in ("mmap_size", "busy_timeout", "journal_mode")] == [allowed, 1234, journal]
    finally:
        book.close()


def in_the_log(name):
    """A book all of whose pages but the first are in its log alone, and what keeps them there."""
    made = sqlite3.connect(name, isolation_level=None)
    made.execute("PRAGMA journal_mode = wal")
    book = TrialBook(name)
    book._db.execute("PRAGMA wal_autocheckpoint = 0")
    made.close()
    return book


@pytest.mark.parametrize("others", [1, 5])
def test_a_new_book_with_all_it_has_in_its_log_is_known_beside_others_in_that_mode(tmp_path, path, others):
    """The joint suites' own: it reads nothing from its file, and is not the only one. It was not known, and every
    healthy first trial beside a store in the log's mode was refused."""
    from training import trial_guard

    beside = [in_the_log(str(tmp_path / f"other-{one}.db")) for one in range(others)]
    book = in_the_log(path)
    try:
        assert os.path.getsize(path) == 4096 and trial_guard._mapped(book._db) is None
        assert book._file == id_of(path) and checked_on(book, path, **FIRST).clear is True
        assert [one._file for one in beside] == [id_of(str(tmp_path / f"other-{one}.db")) for one in range(others)]
        assert book._db.execute("PRAGMA locking_mode").fetchone() == ("normal",) and book._db.in_transaction is False
        assert os.path.getsize(path) == 4096
        second = sqlite3.connect(path, isolation_level=None, timeout=0)  # nobody is kept out afterwards
        second.execute("INSERT INTO unconfirmed VALUES ('by another')")
        assert book._db.execute("SELECT count(*) FROM unconfirmed").fetchone() == (1,)
        second.close()
    finally:
        for one in (book, *beside):
            one.close()


def test_a_book_in_its_log_alone_that_another_connection_has_open_too_is_not_taken_for_the_other_book(tmp_path, path):
    """The sixth adversarial review's own: the lock on the book's file and the one on the other's index are both dropped
    by files opened and closed. One index and one file were left to be seen, and they were not each other's. And
    whoever has the book open is not put out by its being asked."""
    other = str(tmp_path / "other.db")
    first, beside = in_the_log(path), in_the_log(other)
    for one in (path, other + "-shm"):
        open(one, "rb").close()
    book = TrialBook(path)
    try:
        assert book._file in (id_of(path), None)
        assert book._db.execute("PRAGMA locking_mode").fetchone() == ("normal",) and book._db.in_transaction is False
        for number, one in enumerate((first, book, first)):
            one._db.execute("PRAGMA busy_timeout = 0")
            one._db.execute("INSERT INTO unconfirmed VALUES (?)", (str(number),))
        assert beside._db.execute("SELECT count(*) FROM unconfirmed").fetchone() == (0,)
    finally:
        for one in (book, beside, first):
            one.close()


def test_a_book_that_another_connection_reads_through_a_map_all_the_while_is_known(tmp_path, path):
    for name in (path, str(tmp_path / "other.db")):
        in_the_log(name).close()
    other, reads = sqlite3.connect(str(tmp_path / "other.db")), sqlite3.connect(path)
    reads.execute("PRAGMA mmap_size = 268435456")
    for one in (other, reads):
        one.execute("SELECT count(*) FROM once").fetchall()
        one.execute("SELECT count(*) FROM trial").fetchall()
    book = TrialBook(path)
    try:
        assert book._file == id_of(path) and checked_on(book, path, **FIRST).clear is True
    finally:
        for one in (book, other, reads):
            one.close()


@pytest.mark.parametrize("what", ["a book in another mode", "a file that is no book", "a book in the log's mode"])
def test_one_who_maps_another_file_in_a_time_of_its_own_is_not_taken_for_this_connection(tmp_path, path, what):
    """The sixth adversarial review's own: the book reads nothing from its file, and a thread maps another file and
    lets go of it. By one look at each it fell in with the asking about once in a hundred times."""
    import mmap
    import threading
    import time

    from training.trial_guard import _file_of

    other, over = str(tmp_path / "other.db"), threading.Event()
    TrialBook(other).close()
    if what == "a book in the log's mode":
        in_the_log(other).close()

    def maps():
        if what == "a file that is no book":
            with open(tmp_path / "data", "w+b") as file:
                file.write(b"x" * 8192)
                file.flush()
                while not over.is_set():
                    mmap.mmap(file.fileno(), 0).close()
                    time.sleep(2e-5)
            return
        db = sqlite3.connect(other)
        while not over.is_set():
            db.execute("PRAGMA mmap_size = 1048576")
            db.execute("PRAGMA shrink_memory")
            db.execute("SELECT count(*) FROM once").fetchall()
            time.sleep(2e-5)
            db.execute("PRAGMA mmap_size = 0")
            time.sleep(2e-5)
        db.close()

    book, thread = in_the_log(path), threading.Thread(target=maps)
    thread.start()
    try:
        assert {_file_of(book._db) for _ in range(60)} <= {id_of(path), None}
    finally:
        over.set()
        thread.join()
        book.close()


@pytest.mark.parametrize("what", [TimeoutError, KeyboardInterrupt])
@pytest.mark.parametrize("turn", [1, 8, 9])
@pytest.mark.parametrize("statement", ["ROLLBACK", "PRAGMA main.locking_mode = normal", "SELECT count(*) FROM main.sqlite_master"])
@pytest.mark.parametrize("after", [False, True])
def test_a_book_is_given_back_whenever_the_asking_is_broken_off(tmp_path, path, monkeypatch, what, turn, statement, after):
    """The seventh adversarial review's own: broken off as it gave its file back, the connection went on keeping the
    file to itself, and every other process was kept out. (The ninth is the end that is made sure of at last.)"""
    from training import trial_guard

    beside, kept, real, seen = in_the_log(str(tmp_path / "other.db")), in_the_log(path), sqlite3.connect, []
    log = [open(path + side, "rb").read() for side in ("", "-wal")]  # noqa: SIM115
    kept.close()
    for side, had in zip(("", "-wal"), log, strict=True):
        with open(path + side, "wb") as file:
            file.write(had)  # as it is left when nobody comes to close it
    alone = trial_guard._held_alone

    class Broken(sqlite3.Connection):
        breaks = False

        def execute(self, said, *more):
            if self.breaks and said == statement:
                seen.append(said)
                if len(seen) == turn:
                    if after:
                        super().execute(said, *more)
                    raise what
            return super().execute(said, *more)

    def held_alone(db):
        db.breaks = True
        return alone(db)

    monkeypatch.setattr(trial_guard, "_held_alone", held_alone)
    monkeypatch.setattr(trial_guard.sqlite3, "connect", lambda *args, **more: real(*args, factory=Broken, **more))
    book = None
    try:
        book = TrialBook(path)
        assert book._file == id_of(path)
        assert book._db.execute("PRAGMA locking_mode").fetchone() == ("normal",) and book._db.in_transaction is False
    except what:
        assert len(seen) >= turn  # whatever it was, it is passed on
    second = real(path, isolation_level=None, timeout=0)
    try:
        assert len(seen) >= turn or statement == "ROLLBACK"  # (there is nothing to take back in the ninth)
        assert (book is None) is (len(seen) >= turn)
        second.execute("INSERT INTO unconfirmed VALUES ('by another')")
    finally:
        second.close()
        beside.close()
        if book is not None:
            book.close()


def test_a_book_that_cannot_be_given_back_is_closed_and_not_handed_out(tmp_path, path, monkeypatch):
    from training import trial_guard

    beside, first = in_the_log(str(tmp_path / "other.db")), in_the_log(path)
    monkeypatch.setattr(trial_guard, "_mapped", lambda _db: None)
    first.close()

    told = []

    def broken(_byte, begin, begun, _end):
        begin()
        told.append(begun())
        raise OSError

    def never(_end):
        raise trial_guard._KeptAlone

    real = trial_guard._follows
    monkeypatch.setattr(trial_guard, "_follows", lambda byte, *more: real(byte, *more) if byte != FILE_SHARED else broken(byte, *more))
    monkeypatch.setattr(trial_guard, "_given_back", never)
    try:
        with pytest.raises(trial_guard._KeptAlone) as caught:
            TrialBook(path)
        # It had begun, had the file to itself, and broke off there: it is not the call that failed.
        assert told == [True] and type(caught.value.__context__) is OSError
        second = sqlite3.connect(path, isolation_level=None, timeout=0)
        second.execute("INSERT INTO unconfirmed VALUES ('by another')")
        second.close()
    finally:
        beside.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_a_build_without_the_asking_of_one_lock_tells_a_healthy_book_all_the_same(path, monkeypatch, journal):
    """Review 8208344982: the fixed interpreter's `fcntl` has no F_OFD_GETLK, and every book was refused."""
    import fcntl

    monkeypatch.delattr(fcntl, "F_OFD_GETLK", raising=False)
    book = in_the_log(path) if journal == "wal" else TrialBook(path)
    try:
        assert (book._file, book._gap) == (id_of(path), None) and checked_on(book, path, **FIRST).clear is True
        second = sqlite3.connect(path, isolation_level=None)
        second.execute("BEGIN IMMEDIATE")
        busy = TrialBook.__new__(TrialBook)
        busy._db = sqlite3.connect(path, isolation_level=None)
        from training.trial_guard import _file_of
        assert _file_of(busy._db) is None  # written in by another: not waited for, not known
        busy.close()
        second.execute("ROLLBACK")
        second.close()
    finally:
        book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("lacking", ["the maps and the locks", "the library's maps and the locks", "the locks", "the maps", "the library's maps"])
def test_a_system_that_cannot_say_is_told_from_a_book_that_was_changed_about(path, monkeypatch, journal, lacking):
    from tests.test_joint_prestart import pair
    from training import trial_guard
    from training.joint_prestart import together

    def never(_db):
        raise trial_guard._Untold

    made = sqlite3.connect(path)
    made.execute(f"PRAGMA journal_mode = {journal}")
    made.close()
    TrialBook(path).close()
    if "library's" in lacking:
        monkeypatch.setattr(trial_guard, "_mapped", never)
    elif "maps" in lacking:
        monkeypatch.setattr(trial_guard, "_maps", lambda *_: None)
    if "locks" in lacking:
        monkeypatch.setattr(trial_guard, "_spans", lambda _kind: None)
    book = TrialBook(path)
    try:
        cannot = "and" in lacking or (journal == "delete" and "maps" in lacking)
        assert (book._file, book._gap) == ((None, "book_file_untold") if cannot else (id_of(path), None))
        found = checked_on(book, path, **FIRST)
        assert found.clear is not cannot and states(found).get("book") == ((GAP, "book_file_untold") if cannot else None)
        both = together(pair(path)[0], book, ON_RECORD)
        assert any("book_file_untold" in gap for gap in both.gaps) is cannot and (both.clear is False or not cannot)
        assert book.trials() == [] == book.started_once()
    finally:
        book.close()


@pytest.mark.parametrize("dropped", [False, True], ids=["its index's lock kept", "its index's lock dropped"])
@pytest.mark.parametrize("unread", ["read", "once", "short", "never"])
def test_the_only_file_that_could_be_read_is_not_therefore_the_book_s(tmp_path, path, monkeypatch, dropped, unread):
    """Review 8208344982's own: the used book has all it has in its log and is on one connection; it is moved away with
    what lies beside it as it is opened, and an empty one, read by another connection, is at the path. The used one's
    header could not be read once, the other's index had lost its lock: the one left was taken for this one's -
    clear, the first start free and 43200000 ms left. No header is read any more, of any file."""
    from tests.test_joint_prestart import pair
    from training import trial_guard
    from training.joint_prestart import together

    source, spare, moved = (str(tmp_path / one) for one in ("source.db", "spare.db", "used.db"))
    first_run_by_another(source, "wal")
    made, had = in_the_log(path), sqlite3.connect(source)
    had.backup(made._db)
    had.close()
    kept = [open(path + side, "rb").read() for side in ("", "-wal")]  # noqa: SIM115
    made.close()
    for side, bytes_ in zip(("", "-wal"), kept, strict=True):
        with open(path + side, "wb") as file:
            file.write(bytes_)  # as it is left when nobody comes to close it
    in_the_log(spare).close()
    used, empty, beside, asks, reads, missed = id_of(path), id_of(spare), [], trial_guard._file_of, os.pread, []

    def asked(db):
        for side in ("", "-wal", "-shm"):
            if os.path.exists(path + side):
                os.rename(path + side, moved + side)
        os.rename(spare, path)
        beside.append(sqlite3.connect(path))
        beside[0].execute("SELECT count(*) FROM once").fetchall()
        if dropped:
            open(path + "-shm", "rb").close()
        return asks(db)

    def pread(number, *more):
        if unread != "read" and (os.fstat(number).st_dev, os.fstat(number).st_ino) == used and (unread == "never" or not missed):
            missed.append(number)
            if unread == "short":
                return reads(number, *more)[:7]
            raise OSError
        return reads(number, *more)

    monkeypatch.setattr(trial_guard, "_file_of", asked)
    monkeypatch.setattr(os, "pread", pread)
    book = TrialBook(path)
    for one in beside:
        one.close()
    try:
        assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(1,)] and id_of(path) == empty != used
        assert book._file == used and missed == []
        found = checked_on(book, path, **FIRST)
        assert found.clear is False and states(found)["book"] == (GAP, "book_mismatch")
        both = together(pair(path)[0], book, ON_RECORD)
        assert both.clear is False and any("book_mismatch" in gap for gap in both.gaps)
        for side in ("", "-wal", "-shm"):
            if os.path.exists(path + side):
                os.rename(path + side, spare + side)
            os.rename(moved + side, path + side)
        taken(checked_on(book, path, **FIRST))
    finally:
        book.close()


def hand_over(path, moved, spare):
    """The used book is moved away with what lies beside it, and the spare one put at the path."""
    for side in ("", "-wal", "-shm"):
        if os.path.exists(path + side):
            os.rename(path + side, moved + side)
    os.rename(spare, path)


def left_in_its_log(tmp_path, path):
    """The used book as it is left when nobody comes to close it: all it has is in its log."""
    source = str(tmp_path / "source.db")
    first_run_by_another(source, "wal")
    made, had = in_the_log(path), sqlite3.connect(source)
    had.backup(made._db)
    had.close()
    kept = [open(path + side, "rb").read() for side in ("", "-wal")]  # noqa: SIM115
    made.close()
    for side, bytes_ in zip(("", "-wal"), kept, strict=True):
        with open(path + side, "wb") as file:
            file.write(bytes_)


@pytest.mark.parametrize("used_is", ["in its log", "in its file, with a log", "in its file"])
@pytest.mark.parametrize("empty_is", ["empty", "just the same"])
@pytest.mark.parametrize("beat", ["as in the review", "both lengths at once", "one after the other", "as much as is let", "all the while", "only in the looks", "only one length"])
def test_what_another_connection_maps_meanwhile_is_not_this_one_s(tmp_path, path, monkeypatch, used_is, empty_is, beat):
    """Review 8210249786's own: another connection to the empty book at the path, reading through maps of its own at two
    of every six looks, was taken for this one, that had all it read in its log: clear, 43200000 ms left. Whoever
    maps what, and when: the used book is never the other file."""
    from tests.test_joint_prestart import pair
    from training import trial_guard
    from training.joint_prestart import together

    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "used.db")
    if used_is == "in its log":
        left_in_its_log(tmp_path, path)
    else:
        first_run_by_another(path, "wal" if "log" in used_is else "delete")
    if empty_is == "empty":
        made = TrialBook(spare)
        made._db.execute("PRAGMA journal_mode = wal")
        made.close()
    else:
        here, there = sqlite3.connect(str(tmp_path / "source.db") if used_is == "in its log" else path), sqlite3.connect(spare)
        here.backup(there)
        here.close()
        there.close()
    used, other, asks, real, looks, beside = id_of(path), id_of(spare), trial_guard._file_of, trial_guard._maps, [], []

    def read(one, much):
        one.execute(f"PRAGMA mmap_size = {much}")
        if much:
            one.execute("PRAGMA shrink_memory")
            one.execute("SELECT count(*) FROM once").fetchall()

    def maps(much):
        looks.append(much)
        at = len(looks)
        lengths = {"as in the review": {3: (4096,), 4: (8192,)}.get(at % 6, ()), "both lengths at once": (8192, 12288),
                   "one after the other": (8192,) if at % 2 else (12288,), "as much as is let": (much,), "all the while": (much, much),
                   "only in the looks": (much,) if at % 16 in range(1, 9) else (), "only one length": (4096,) if at % 6 == 3 else ()}[beat]
        for one, length in zip(beside, (*lengths, 0, 0), strict=False):
            read(one, length)
        return real(much)

    def asked(db):
        hand_over(path, moved, spare)
        beside.extend(sqlite3.connect(f"file:{path}?mode=ro", uri=True, isolation_level=None) for _ in range(2))
        if beat != "as in the review":
            for one in beside:
                read(one, 8192)  # already, before it is looked at all
        return asks(db)

    monkeypatch.setattr(trial_guard, "_maps", maps)
    monkeypatch.setattr(trial_guard, "_file_of", asked)
    book = TrialBook(path)
    monkeypatch.setattr(trial_guard, "_maps", real)
    for one in beside:
        one.close()
    try:
        assert id_of(path) == other != used and book._file in (used, None)
        assert book._file == used or used_is != "in its log"  # nobody else has it: its file to itself says it
        found = checked_on(book, path, **FIRST)
        both = together(pair(path)[0], book, ON_RECORD)
        assert found.clear is both.clear is False
        if empty_is == "empty":  # (else the book at the path says as much itself: started before)
            assert states(found)["book"] == (GAP, "book_mismatch") and any("book_mismatch" in gap for gap in both.gaps)
        for side in ("", "-wal", "-shm"):
            if os.path.exists(path + side):
                os.rename(path + side, spare + side)
            if os.path.exists(moved + side):
                os.rename(moved + side, path + side)
        if book._file == used:
            taken(checked_on(book, path, **FIRST))
    finally:
        book.close()


@pytest.mark.parametrize("beat", ["in every look", "in the looks as it has begun", "in one look", "before and in one look"])
def test_who_has_another_file_to_itself_meanwhile_is_not_this_one(tmp_path, path, monkeypatch, beat):
    from training import trial_guard

    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "used.db")
    left_in_its_log(tmp_path, path)
    made = TrialBook(spare)
    made._db.execute("PRAGMA journal_mode = wal")
    made.close()
    used, asks, real, looks, beside = id_of(path), trial_guard._file_of, trial_guard._writes, [], []

    def alone(yes):
        beside[0].execute(f"PRAGMA locking_mode = {'exclusive' if yes else 'normal'}").fetchall()
        beside[0].execute("BEGIN IMMEDIATE" if yes else "SELECT count(*) FROM once").fetchall()
        if yes:
            beside[0].execute("ROLLBACK")

    def writes(byte):
        looks.append(byte)
        at = (len(looks) - 1) % 16
        alone({"in every look": True, "in the looks as it has begun": at < 8, "in one look": at == 5}.get(beat, len(looks) == 3))
        return real(byte)

    def asked(db):
        hand_over(path, moved, spare)
        beside.append(sqlite3.connect(path, isolation_level=None))
        beside[0].execute("SELECT count(*) FROM once").fetchall()
        return asks(db)

    monkeypatch.setattr(trial_guard, "_writes", writes)
    monkeypatch.setattr(trial_guard, "_file_of", asked)
    book = TrialBook(path)
    monkeypatch.setattr(trial_guard, "_writes", real)
    try:
        alone(False)
        assert len(looks) >= 16 and book._file is None and id_of(moved) == used
        assert checked_on(book, path, **FIRST).clear is False
    finally:
        book.close()
        beside[0].close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_with_two_files_that_could_be_it_the_reading_does_not_say_which(tmp_path, path, journal):
    from training import trial_guard

    other = str(tmp_path / "other.db")
    for name in (path, other):
        made = TrialBook(name)
        made._db.execute(f"PRAGMA journal_mode = {journal}")
        made.close()
    db, beside = sqlite3.connect(path, isolation_level=None), sqlite3.connect(other, isolation_level=None)
    try:
        assert trial_guard._mapped(db) == id_of(path)
        beside.execute("PRAGMA mmap_size = 12288")
        beside.execute("SELECT count(*) FROM once").fetchall()
        assert trial_guard._mapped(db) is None
        beside.execute("PRAGMA mmap_size = 0")
        assert trial_guard._mapped(db) == id_of(path)
        assert db.execute("PRAGMA mmap_size").fetchone() == (0,) and db.in_transaction is False
    finally:
        db.close()
        beside.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("reads", [True, False], ids=["by its reading", "by its lock"])
@pytest.mark.parametrize("which", [1, 2, 3, 9, "every one"])
@pytest.mark.parametrize("what", ["ROLLBACK", "PRAGMA"])
def test_a_library_broken_off_as_it_puts_things_back_hands_out_no_book_that_holds_a_lock(path, monkeypatch, journal, reads, which, what):
    """Review 8210249786's own: the first ROLLBACK broken off by the library's own progress handler. The book was handed
    out in the midst of a write, and nobody else could begin one."""
    from training import trial_guard

    made = TrialBook(path)
    made._db.execute(f"PRAGMA journal_mode = {journal}")
    made.close()
    if not reads:
        monkeypatch.setattr(trial_guard, "_mapped", lambda _db: None)
    real, said, left = sqlite3.connect, [], []

    def connect(*args, **more):
        db = real(*args, **more)
        monkeypatch.setattr(trial_guard.sqlite3, "connect", real)

        def trace(statement):
            if statement.startswith(what):
                said.append(statement)
                if which in (len(said), "every one"):
                    left.append(statement)

        db.set_trace_callback(trace)
        db.set_progress_handler(lambda: bool(left and (which == "every one" or left.pop())), 1)
        return db

    monkeypatch.setattr(trial_guard.sqlite3, "connect", connect)
    book = None
    try:
        book = TrialBook(path)
        assert book._db.in_transaction is False and book._file in (id_of(path), None)
        book._db.set_progress_handler(None, 1)
        assert book._db.execute("PRAGMA busy_timeout").fetchone() == (5000,) and book._db.execute("PRAGMA locking_mode").fetchone() == ("normal",)
        assert book._db.execute("PRAGMA mmap_size").fetchone() == (0,)
    except (sqlite3.OperationalError, trial_guard._KeptAlone):
        assert book is None and which == "every one"
    other = real(path, isolation_level=None, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute("ROLLBACK")
    finally:
        other.close()
        if book is not None:
            book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("what", [TimeoutError, KeyboardInterrupt])
@pytest.mark.parametrize("reads", [True, False], ids=["by its reading", "by its lock"])
def test_what_breaks_in_as_a_book_is_opened_is_passed_on_and_leaves_nothing_held(path, monkeypatch, journal, what, reads):
    """The eighth adversarial review's own: a caller's time was up between a statement and what undoes it. It was taken
    for an answer of the library's, and the book was handed out with a transaction begun, or waiting for nobody."""
    import sys

    from training import trial_guard

    made = TrialBook(path)
    made._db.execute(f"PRAGMA journal_mode = {journal}")
    made.close()
    if not reads:
        monkeypatch.setattr(trial_guard, "_mapped", lambda _db: None)
    tables = 4  # what is executed before it is asked which file it is on: that is not caught by anything
    at, broken = tables, 0
    while True:
        count = [0]

        def after(_frame, event, called, at=at, count=count):
            if event == "c_return" and getattr(called, "__name__", "") == "execute":
                count[0] += 1
                if count[0] == at:
                    raise what

        sys.setprofile(after)
        try:
            book = TrialBook(path)
        except what:
            broken += 1
        else:
            assert count[0] < at, at  # it had all been done before
            book.close()
            break
        finally:
            sys.setprofile(None)
        other = sqlite3.connect(path, isolation_level=None, timeout=0)  # (not open meanwhile: it is asked alone)
        for one in ("BEGIN IMMEDIATE", "ROLLBACK"):
            other.execute(one)
        other.close()
        at += 1
    assert broken > (20 if reads or journal == "wal" else 6)


def test_what_the_caller_is_dealing_with_already_is_not_what_broke_in(path):
    TrialBook(path).close()
    writing = sqlite3.connect(path, isolation_level=None)
    writing.execute("BEGIN IMMEDIATE")
    try:
        raise ValueError
    except ValueError:
        book = TrialBook(path)
    assert (book._file, book._gap) == (None, None)
    book.close()
    writing.close()


def test_a_book_opened_in_the_midst_of_another_s_opening_waits_for_nobody(tmp_path, path, monkeypatch):
    from training import trial_guard

    real, inner = trial_guard._maps, []

    def maps(*asked):
        if not inner:
            inner.append(None)
            inner[0] = TrialBook(str(tmp_path / "inner.db"))  # as a signal's handler would
        return real(*asked)

    monkeypatch.setattr(trial_guard, "_maps", maps)
    book = TrialBook(path)
    try:
        assert inner[0]._file is None and book._file == id_of(path)
        assert inner[0]._db.execute("PRAGMA busy_timeout").fetchone() == (5000,)
    finally:
        for one in (book, *inner):
            one.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("name", [b"q\xff.db", b"a\rb.db", b"two  words.db"])
@pytest.mark.parametrize("whose", ["its own", "another's"])
def test_whatever_bytes_a_name_is_of_the_book_is_known(tmp_path, path, journal, name, whose):
    odd = os.fsdecode(os.path.join(os.fsencode(str(tmp_path)), name))
    beside = path if whose == "its own" else odd
    path = odd if whose == "its own" else path
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    book.close()
    other = sqlite3.connect(beside, isolation_level=None)
    other.execute("PRAGMA journal_mode = wal")
    other.execute("CREATE TABLE t (x)")
    more = sqlite3.connect(path, isolation_level=None)
    more.execute("SELECT count(*) FROM once").fetchall()
    book = TrialBook(path)
    try:
        assert book._file == id_of(path)
        assert checked_on(book, path, **FIRST).clear is path.isprintable()  # (no plan names another kind of path)
    finally:
        for one in (book, other, more):
            one.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("bytes_", [27028, 28672])
@pytest.mark.parametrize("more", [0, 400], ids=["as it is made", "with many trials before the others were made"])
def test_what_a_program_maps_of_its_own_is_a_doubt_where_it_could_be_the_book(tmp_path, path, journal, bytes_, more):
    """The ninth adversarial review's own: a book in the log's mode, read by another, with its first tables' pages in the
    log again. The language's table of character sets - 27028 bytes, in a map of 28672 - is a second that could be it. It
    is not known then, and refused: a length is no sign (review 8211730934)."""
    import mmap

    if more:
        made = sqlite3.connect(path)
        made.execute("CREATE TABLE trial (trial_id TEXT PRIMARY KEY, state TEXT NOT NULL, code TEXT NOT NULL, budget_cpu_seconds INTEGER NOT NULL,"
                     " budget_hands INTEGER NOT NULL, hands INTEGER NOT NULL, cpu_ms INTEGER NOT NULL) STRICT")
        made.executemany("INSERT INTO trial VALUES (?, 'x', '', 1, 1, 0, 0)", [(f"t{number}",) for number in range(more)])
        made.commit()
        made.close()
    made = TrialBook(path)
    made._db.execute(f"PRAGMA journal_mode = {journal}")
    made.close()
    reader = sqlite3.connect(path, isolation_level=None)
    reader.execute("SELECT count(*) FROM once").fetchall()
    reader.execute("INSERT INTO trial VALUES ('z', 'x', '', 1, 1, 0, 0)")
    reader.execute("INSERT INTO once VALUES ('a', 'b', 'c', 'd', 'e')")
    table = tmp_path / "table"
    table.write_bytes(b"x" * bytes_)
    with open(table, "rb") as file, mmap.mmap(file.fileno(), 0, prot=mmap.PROT_READ):
        book = TrialBook(path)
        try:
            could = journal == "wal" and not more
            assert book._file == (None if could else id_of(path)) and book._gap is None
        finally:
            book.close()
            reader.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("tail", [0, 1, 511, 512])
@pytest.mark.parametrize("other", ["mapped", "not mapped", "no other"])
def test_a_book_with_bytes_after_its_end_is_not_left_out_for_another_file(tmp_path, path, monkeypatch, journal, tail, other):
    """Review 8211730934's own: a used book of 65537 bytes, all of it to be read, was no candidate for being of no whole
    pages, and the empty one another connection had mapped was taken for it: clear, 43200000 ms left."""
    from tests.test_joint_prestart import pair
    from training import trial_guard
    from training.joint_prestart import together

    first_run_by_another(path, journal)
    with open(path, "ab") as file:
        file.write(b"\0" * tail)
    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "used.db")
    TrialBook(spare).close()
    used, looks, beside = id_of(path), [], []

    def watch(frame, event, _what):
        if event != "call":
            return
        if frame.f_code is trial_guard._file_of.__code__ and not beside:
            sys.setprofile(None)
            hand_over(path, moved, spare)
            beside.append(sqlite3.connect(f"file:{path}?mode=ro", uri=True, isolation_level=None))
            sys.setprofile(watch)
        elif frame.f_code is trial_guard._maps.__code__:
            looks.append(None)
            if other == "mapped" and len(looks) in (1, 9):
                sys.setprofile(None)
                beside[0].execute(f"PRAGMA mmap_size = {12288 if len(looks) == 1 else 0}")
                assert beside[0].execute("SELECT count(*) FROM once").fetchone() == (0,)
                sys.setprofile(watch)

    before = sys.getprofile()
    if other != "no other":
        sys.setprofile(watch)
    try:
        book = TrialBook(path)
    finally:
        sys.setprofile(before)
    for one in beside:
        one.close()
    try:
        assert book._db.execute("SELECT count(*) FROM once").fetchone() == (1,)
        assert book._file in ((used,) if other != "mapped" else (used, None))
        found, both = checked_on(book, path, **FIRST), together(pair(path)[0], book, ON_RECORD)
        assert found.clear is both.clear is False
        if other == "no other":
            taken(found)
        else:
            assert len(looks) >= 16 and states(found)["book"] == (GAP, "book_mismatch") and any("book_mismatch" in gap for gap in both.gaps)
            assert rows(path) == []  # nothing is registered in the one at the path
            hand_over(path, spare, moved)
    finally:
        book.close()
    again = TrialBook(path)
    try:
        assert again._file == used
        taken(checked_on(again, path, **FIRST))
        assert again._db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    finally:
        again.close()


def rows(path):
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return db.execute("SELECT trial_id FROM once UNION ALL SELECT trial_id FROM trial").fetchall()
    finally:
        db.close()


@pytest.mark.parametrize("answer", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY], ids=["passed over", "denied"])
@pytest.mark.parametrize("what", ["to share again", "the reading after it", "nothing"])
@pytest.mark.parametrize("times", [1, 2, 3, "for good"])
def test_a_book_that_was_told_to_share_again_and_does_not_is_not_handed_out(tmp_path, path, monkeypatch, answer, what, times):
    """Review 8211730934's own: the library passed over the request to share the file again. The book was handed out with
    no transaction and its file still to itself."""
    from training import trial_guard

    left_in_its_log(tmp_path, path)
    asks, said, alone = trial_guard._file_of, [], []

    def leave(action, first, second, _name, _by):
        if action == sqlite3.SQLITE_PRAGMA and first == "locking_mode":
            alone.append(second == "exclusive")
        if what == "to share again":
            hit = action == sqlite3.SQLITE_PRAGMA and (first, second) == ("locking_mode", "normal")
        else:
            hit = what != "nothing" and action == sqlite3.SQLITE_SELECT and True in alone
        if hit:
            said.append(None)
            if times == "for good" or len(said) <= times:
                return answer
        return sqlite3.SQLITE_OK

    made = []

    def asked(db):
        made.append(db)
        db.set_authorizer(leave)
        try:
            return asks(db)
        finally:
            db.set_authorizer(None)

    monkeypatch.setattr(trial_guard, "_file_of", asked)
    book = None
    try:
        book = TrialBook(path)
        assert times != "for good" or what == "nothing"
        assert book._db.execute("PRAGMA locking_mode").fetchone() == ("normal",) and book._db.in_transaction is False
        assert book._file in (id_of(path), None) and (what != "nothing" or book._file == id_of(path))
    except (sqlite3.DatabaseError, trial_guard._KeptAlone):
        assert times == "for good" and what != "nothing"
        with pytest.raises(sqlite3.ProgrammingError):
            made[0].execute("SELECT 1")
    assert (said != []) is (what != "nothing")
    other = sqlite3.connect(path, isolation_level=None, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute("ROLLBACK")
    finally:
        other.close()
        if book is not None:
            book.close()


@pytest.mark.parametrize("more, long", [(0, 0), (4, 3000), (8, 3000), (60, 0)])
@pytest.mark.parametrize("beside", [True, False], ids=["another mapped", "no other"])
def test_a_page_in_use_need_not_be_the_one_that_was_asked_for(tmp_path, path, monkeypatch, more, long, beside):
    """The tenth adversarial review's own: the used book's tables all in its log, and past the end of its file; what the
    connection had a page of was the list of tables. Its map was too short for the page asked for and was left out."""
    from training import trial_guard

    made = sqlite3.connect(path)
    made.execute("PRAGMA journal_mode = wal")
    for number in range(more):
        made.execute(f"CREATE TABLE more{number} (a, b) /* {'x' * long} */")
    made.commit()
    made.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    keeps = sqlite3.connect(path)  # so that nothing goes from the log into the file as the others close
    keeps.execute("SELECT count(*) FROM sqlite_master").fetchone()
    made.close()
    first = TrialBook(path)
    first._db.execute("INSERT INTO trial VALUES ('z', 'x', '', 1, 1, 0, 0)")
    first.close()
    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "used.db")
    TrialBook(spare).close()
    wide = sqlite3.connect(spare)
    wide.executescript("CREATE TABLE filler (a); INSERT INTO filler VALUES (zeroblob(400000)); DROP TABLE filler;")
    wide.close()
    used, asks, real, looks, others = id_of(path), trial_guard._file_of, trial_guard._maps, [], []

    def maps(much):
        looks.append(None)
        if len(looks) % 16 in (1, 9):
            others[0].execute(f"PRAGMA mmap_size = {much if len(looks) % 16 == 1 else 0}")
            others[0].execute("SELECT count(*) FROM once").fetchone()
        return real(much)

    def asked(db):
        hand_over(path, moved, spare)
        others.append(sqlite3.connect(f"file:{path}?mode=ro", uri=True, isolation_level=None))
        return asks(db)

    if beside:
        monkeypatch.setattr(trial_guard, "_maps", maps)
        monkeypatch.setattr(trial_guard, "_file_of", asked)
    book = TrialBook(path)
    try:
        assert book._db.execute("SELECT count(*) FROM trial").fetchone() == (1,) and book._file in (used, None)
        if beside:
            assert checked_on(book, path, **FIRST).clear is False
    finally:
        for one in (book, keeps, *others):
            one.close()


@pytest.mark.parametrize("what", ["to begin", "to keep it to itself", "nothing"])
@pytest.mark.parametrize("answer", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY], ids=["passed over", "denied"])
@pytest.mark.parametrize("times", [1, 2, "for good"])
@pytest.mark.parametrize("beside", ["locks and lets go in step", "does nothing", "no other"])
def test_a_lock_that_this_connection_has_not_got_is_another_s(tmp_path, path, monkeypatch, what, answer, times, beside):
    """Review 8212551610's own: told to begin, the library passed it over; the lock that was seen each time was another
    connection's on the empty book at the path: clear, 43200000 ms left, with the first run in this one's log."""
    from tests.test_joint_prestart import pair
    from training import trial_guard
    from training.joint_prestart import together

    left_in_its_log(tmp_path, path)
    spare, moved = str(tmp_path / "spare.db"), str(tmp_path / "used.db")
    made = TrialBook(spare)
    made._db.execute("PRAGMA journal_mode = wal")
    made.close()
    used, asks, tells, real, others, looks, said = id_of(path), trial_guard._file_of, trial_guard._held_alone, trial_guard._writes, [], [], []

    def leave(action, first, second, _name, _by):
        hit = {"to begin": action == sqlite3.SQLITE_TRANSACTION and first == "BEGIN", "nothing": False,
               "to keep it to itself": action == sqlite3.SQLITE_PRAGMA and (first, second) == ("locking_mode", "exclusive")}[what]
        if hit:
            said.append(None)
        return answer if hit and (times == "for good" or len(said) <= times) else sqlite3.SQLITE_OK

    def asked(db):
        if beside != "no other":
            hand_over(path, moved, spare)
            others.append(sqlite3.connect(path, isolation_level=None))
            others[0].execute("SELECT count(*) FROM once").fetchall()
        return asks(db)

    def told(db):
        db.set_authorizer(leave)
        try:
            return tells(db)
        finally:
            db.set_authorizer(None)

    def writes(byte):
        at = len(looks) % 16
        looks.append(None)
        if beside == "locks and lets go in step" and at == 0:
            others[0].execute("PRAGMA locking_mode = exclusive").fetchall()
            others[0].execute("BEGIN IMMEDIATE")
            others[0].execute("ROLLBACK")
        elif beside == "locks and lets go in step" and at == 8:
            others[0].execute("PRAGMA locking_mode = normal").fetchall()
            others[0].execute("SELECT count(*) FROM once").fetchall()
        return real(byte)

    for name, by in (("_file_of", asked), ("_held_alone", told), ("_writes", writes)):
        monkeypatch.setattr(trial_guard, name, by)
    book = None
    try:
        book = TrialBook(path)
        for one in others:
            one.close()
        assert book._db.execute("SELECT count(*) FROM once").fetchone() == (1,) and book._file in (used, None)
        assert book._file == used or what != "nothing" or beside == "locks and lets go in step"
        found, both = checked_on(book, path, **FIRST), together(pair(path)[0], book, ON_RECORD)
        assert found.clear is both.clear is False
        if beside == "no other" and book._file == used:
            taken(found)
        elif beside != "no other":
            assert rows(path) == []
        assert book._db.in_transaction is False and book._db.execute("PRAGMA locking_mode").fetchone() == ("normal",)
    except sqlite3.DatabaseError:
        assert answer == sqlite3.SQLITE_DENY and book is None
    finally:
        for one in others:
            one.close()
        for name in {path, moved if others else path}:
            free = sqlite3.connect(name, isolation_level=None, timeout=0)
            free.execute("BEGIN IMMEDIATE")
            free.execute("ROLLBACK")
            free.close()
        if book is not None:
            book.close()


@pytest.mark.parametrize("may_write", [True, False])
def test_a_connection_that_may_only_read_has_no_lock_to_be_known_by(tmp_path, path, monkeypatch, may_write):
    """It is told it has begun, and has its file to itself, and has locked nothing: a lock in step is another's."""
    from training import trial_guard

    left_in_its_log(tmp_path, path)
    db = sqlite3.connect(f"file:{path}?mode={'rw' if may_write else 'ro'}", uri=True, isolation_level=None)
    other, looks, real = (1, 2), [], trial_guard._writes
    try:
        db.execute("SELECT count(*) FROM once").fetchall()
        before = [db.execute(f"PRAGMA {name}").fetchone() for name in ("user_version", "locking_mode", "journal_mode")]

        def writes(byte):
            looks.append(None)
            return real(byte) if may_write else {other} if (len(looks) - 1) % 16 < 8 else set()

        monkeypatch.setattr(trial_guard, "_writes", writes)
        assert trial_guard._held_alone(db) == (id_of(path) if may_write else None)
        assert bool(looks) is may_write and db.in_transaction is False
        assert [db.execute(f"PRAGMA {name}").fetchone() for name in ("user_version", "locking_mode", "journal_mode")] == before
        free = sqlite3.connect(path, isolation_level=None, timeout=0)
        free.execute("BEGIN IMMEDIATE")
        free.execute("ROLLBACK")
        free.close()
    finally:
        db.close()
