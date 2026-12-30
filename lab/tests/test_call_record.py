"""CASH-10B: the record of each call - its exit, its group's usage, what of it was counted already. On the made-up
machine of `test_linux_ops` only: no process is started, no group is made and nothing of this machine is touched."""

import errno
import json
import sqlite3
from dataclasses import FrozenInstanceError, asdict, replace

import pytest

from training.call_record import CallRecord, Handed, Unsettled, issuing
from training.cgroup_system import CgroupSystem, NotStarted
from training.group_supervisor import WAITS, GroupSupervisor, Unsupervisable
from training.host_adapter import HostAdapter, StartFailed
from training.linux_ops import NotMade, Refused
from training.trial_guard import Budget, TrialBook, _Watch, run_trial
from training.worker_gate import WORK

from .test_group_supervisor import PLENTY, ROLES
from .test_linux_ops import ROOT, Sim, occupied, ops_on

SHA = "a1b2c3d4e5" * 4
ONE, TWO = ROOT + "/run-t-1", ROOT + "/run-t-2"
LONG = 10**9
HUGE = 2**63


class Machine:
    """A supervisor on the operations on the made-up machine. Each call's worker returns at once; its group used
    `used` by then, and 200 ms of that are the worker's, which this process waits for."""

    def __init__(self, monkeypatch, used=500_000):
        self.sim, self.used = Sim(), used
        self.sim.wait_once = True
        self.ops = ops_on(self.sim)
        self.adapter = HostAdapter(self.ops, enabled=True)
        self.watcher = GroupSupervisor(CgroupSystem(self.adapter, ROOT, "run-t", enabled=True), "task", SHA, "run-t")
        self.act = lambda: self.ends()
        monkeypatch.setattr("training.host_adapter._Channel.poll", lambda _self, _us: self.act())

    def usage(self, path, used):
        self.sim.files[path + "/cpu.stat"] = f"usage_usec {used}\n"

    def ends(self):
        self.usage(self.sim.procs[self.sim.pid]["group"], self.used)
        self.sim._gone(self.sim.pid)
        return ("done", "returned", 1)

    def call(self, cpu_left=LONG):
        return self.watcher.call(WORK, ("the order", lambda: True), cpu_left, LONG)

    def record(self):
        self.call()
        return self.watcher.handed.records[-1]

    def fails(self, kind=Exception):
        with pytest.raises(kind):
            self.call()
        return self.watcher.handed.records[-1]


@pytest.fixture
def on(monkeypatch):
    return Machine(monkeypatch)


def ledger(*records):
    """A committed ledger, made up: the text of each line by whose it is. It notes what it was asked."""
    lines = {(one.run_id, one.chunk): one.text() for one in records}

    def held(record):
        held.asked.append(record)
        return lines.get((record.run_id, record.chunk))

    held.asked = []
    return held


def stays(on, path, record, held, code="line_not_written"):
    assert on.ops.retire(path, on.watcher.handed.written(record, held)) == code == on.ops.frozen
    assert path in on.sim.dirs and "rmdir" not in on.sim.names()


# ------------------------------------------------------------- a call that is settled


def test_the_record_says_whose_the_call_was_how_it_ended_and_what_was_counted_already(on):
    record = on.record()
    line = on.watcher.records[-1]
    assert record == CallRecord("task", SHA, "run-t", 1, ONE, "returned", "waited", 500_000, 200_000, line["wall_us"])
    assert record.amiss is None and on.watcher.handed.amiss(record) is None and on.watcher.handed.records == (record,)
    assert json.loads(record.text()) == asdict(record) and "\n" not in record.text()


def test_parent_100_children_300_group_500_of_which_200_are_shared_are_700_and_the_guard_says_the_same(on):
    counts, now = [0.0, 0.0], [0.0]
    watch = _Watch(lambda: tuple(counts), lambda: now[0])
    watch.enter()
    said = on.call()
    counts[:], now[0] = [0.1, 0.3], 1.0
    record = on.watcher.handed.records[0]
    assert watch.read(said.cpu_us, True, said.waited_us, True) is True
    assert on.watcher.handed.charged_us(record, 100_000, 300_000) == watch.cpu == 700_000


def test_a_healthy_group_is_taken_away_once_by_its_own_record(on):
    record = on.record()
    held, handed = ledger(record), on.watcher.handed
    assert on.ops.retire(ONE, handed.written(record, held)) is True and held.asked == [record]
    assert on.sim.names().count("rmdir") == 1 and on.ops.frozen is None
    with pytest.raises(Refused, match="not_our_group"):
        on.ops.retire(ONE, handed.written(record, held))
    assert on.sim.names().count("rmdir") == 1 and len(held.asked) == 1


def test_every_call_has_its_own_number_and_group_and_each_group_goes_by_its_own_record(on):
    first, second = on.record(), on.record()
    assert [(one.chunk, one.group) for one in (first, second)] == [(1, ONE), (2, TWO)]
    held = ledger(first, second)
    for path, record in ((TWO, second), (ONE, first)):
        assert on.ops.retire(path, on.watcher.handed.written(record, held)) is True
    assert on.sim.dirs == []


@pytest.mark.parametrize("end, ended", [("raised", "raised"), ("stopped", "stopped")])
def test_a_call_that_raised_or_was_stopped_is_settled_all_the_same(on, end, ended):
    if end == "raised":
        on.act = lambda: (on.ends(), ("done", "raised", None))[1]
        on.call()
    else:
        on.act = lambda: (on.usage(ONE, 500_000), ("idle",))[1]
        on.call(cpu_left=400_000)
    record = on.watcher.handed.records[0]
    assert (record.ended, record.exit, record.cpu_us, record.overlap_us, record.amiss) == (ended, "waited", 500_000, 200_000, None)
    assert on.ops.retire(ONE, on.watcher.handed.written(record, ledger(record))) is True


# ------------------------------------------------------------- two groups that used the same


def test_two_groups_that_used_the_same_are_not_taken_for_each_other(on):
    first, second = on.record(), on.record()
    assert (first.cpu_us, first.overlap_us, first.wall_us) == (second.cpu_us, second.overlap_us, second.wall_us) and first != second
    held = ledger(first, second)
    stays(on, ONE, second, held)
    assert held.asked == []
    assert on.watcher.handed.written(second, held)(TWO, 500_000) is True  # the record was not spent on another's group


@pytest.mark.parametrize("change", [{"group": TWO}, {"chunk": 2}, {"run_id": "run-u"}, {"task": "another"}, {"version": "0" * 40}, {"exit": "unsaid"},
                                     {"ended": "raised"}, {"cpu_us": 500_001}, {"cpu_us": 500_000.0}, {"overlap_us": 199_999}, {"wall_us": None}])
def test_a_ledger_s_line_that_differs_in_one_thing_alone_is_not_this_call_s(on, change):
    record = on.record()
    stays(on, ONE, record, lambda _: replace(record, **change).text())


@pytest.mark.parametrize("change", [{"group": TWO}, {"chunk": 2}, {"run_id": "run-u"}])
def test_a_record_whose_group_is_not_named_after_its_run_and_number_is_of_no_group(on, change):
    assert replace(on.record(), **change).amiss == "not_its_group"


# ------------------------------------------------------------- the number of a call


def sent(on):
    """The number the last call's order went across with."""
    return on.adapter.channels[-1].end._chunk


def refused(on):
    """One start refused before the system makes or counts anything; the machine is as it was afterwards."""
    groups, on.sim.groups = on.sim.groups, lambda _path: ("someone-else",)
    record = on.fails()
    on.sim.groups = groups
    assert on.watcher.ready() is True
    return record


def test_a_start_refused_before_there_was_a_group_has_no_number_and_moves_nobody_else_s(on):
    first = refused(on)
    assert (first.chunk, first.group, first.exit, first.amiss) == (None, None, "no_group", "no_group")
    for number in (1, 2, 3):
        record = on.record()
        assert (record.chunk, record.group, record.amiss) == (number, f"{ROOT}/run-t-{number}", None) and sent(on) == number
    record = on.watcher.handed.records[1]
    assert on.ops.retire(ONE, on.watcher.handed.written(record, ledger(record))) is True


def test_a_late_call_and_a_refused_one_do_not_move_the_number_of_the_healthy_one_after_them(on):
    on.sim.unwaited = True
    on.call()
    on.fails()
    on.sim.unwaited = False
    assert on.watcher.ready() is True
    record = on.record()
    assert [(one.chunk, one.amiss) for one in on.watcher.handed.records] == [(1, "not_waited"), (None, "no_group"), (2, None)]
    assert record.group == TWO and sent(on) == 2 and on.ops.retire(TWO, on.watcher.handed.written(record, ledger(record))) is True


def test_a_number_that_was_used_up_without_a_group_is_nobody_s(on):
    on.sim.fail.add("mkdir")
    assert on.fails().chunk is None
    on.sim.fail.clear()
    record = on.record()
    assert (record.chunk, record.group, sent(on), record.amiss) == (2, TWO, 2, None)


def test_a_call_made_from_within_another_does_not_change_the_other_s_number(on):
    events = iter((("ask",), None))
    on.act = lambda: next(events) or on.ends()

    def permit():
        with pytest.raises(Exception, match="not_ready"):
            on.call()
        return True

    on.watcher.call(WORK, ("the order", permit), LONG, LONG)
    assert [(one.chunk, one.group, one.amiss) for one in on.watcher.handed.records] == [(None, None, "no_group"), (1, ONE, None)]


def test_a_group_given_to_two_calls_is_the_first_one_s_only():
    records = recorded(Bare(200_000), Bare(200_000)).handed.records
    assert [(one.group, one.chunk, one.amiss) for one in records] == [(ONE, 1, None), (ONE, None, "bad_chunk")]


@pytest.mark.parametrize("name", ["run-t-01", "run-t-0", "run-t-", "run-t", "run-t-1x", "run-t--1", "run-t-+1", "run-t-\u0661", "run-u-1", "t-1", "run-t-1/a", "run-t-" + "9" * 19])
def test_a_group_not_named_after_the_run_and_one_plain_number_is_nobody_s(name):
    record = recorded(Bare(200_000, path=f"{ROOT}/{name}")).handed.records[0]
    assert (record.chunk, record.amiss) == (None, "not_its_group")


@pytest.mark.parametrize("chunk", [None, True, 1.0, 0, -1, "1", HUGE])
def test_a_number_that_is_none_leaves_a_record_unsettled(on, chunk):
    assert replace(on.record(), chunk=chunk).amiss == "bad_chunk"


@pytest.mark.parametrize("line", [None, "", True, 1, b"line", {"cpu_us": 500_000}])
def test_no_line_or_none_that_is_text_is_no_line(on, line):
    stays(on, ONE, on.record(), lambda _: line)


# ------------------------------------------------------------- not exited, late, in part


def test_a_group_not_known_to_be_gone_has_no_usage_and_is_not_nought(on):
    on.act = lambda: (on.usage(ONE, 500_000), ("done", "returned", 1))[1]
    on.sim.lingers = True
    said = on.call()
    record = on.watcher.handed.records[0]
    assert said.group_gone is False and (record.exit, record.cpu_us, record.overlap_us, record.wall_us) == ("not_exited", None, None, None)
    assert record.amiss == "not_exited"
    with pytest.raises(Unsettled, match="not_exited"):
        on.watcher.handed.charged_us(record, 100_000, 300_000)
    held = ledger(record)
    stays(on, ONE, record, held, "members_present")
    assert held.asked == []


def test_a_worker_waited_for_too_late_is_late_for_good(on):
    on.sim.unwaited = True
    said = on.call()
    record, before = on.watcher.handed.records[0], on.watcher.handed.records[0].text()
    assert said.waited_us == "not_yet" and (record.exit, record.cpu_us, record.overlap_us) == ("not_waited", 500_000, None)
    assert record.amiss == "not_waited" and on.sim.names().count("wait") >= WAITS
    held, written = ledger(record), on.watcher.handed.written(record, ledger(record))
    assert on.ops.retire(ONE, written) == "child_not_settled" and on.ops.frozen is None  # as before: it may be asked again
    on.sim.unwaited = False
    assert on.adapter.waited(ONE) == 200_000 and record.text() == before and record.amiss == "not_waited"
    with pytest.raises(Unsettled, match="not_waited"):
        on.watcher.handed.charged_us(record, 100_000, 300_000)
    stays(on, ONE, record, held)
    assert held.asked == []


def test_a_worker_waited_for_while_the_call_is_settled_is_in_time(on):
    real, asked = on.sim.wait, []

    def wait(pid):
        asked.append(pid)
        return None if len(asked) < WAITS // 2 else real(pid)

    on.sim.wait = wait
    record = on.record()
    assert record.amiss is None and record.overlap_us == 200_000 and len(asked) >= WAITS // 2


def test_a_second_child_of_the_group_not_waited_for_keeps_it_there(on):
    """The adapter answers for the one worker it started. Another put in the group is the operations' to know of."""
    record = on.record()
    other = type(on.ops._children[0])(999, ONE)
    other.joined, other.before_us = True, 0
    on.sim.procs[999] = {"exited": False, "used": 1, "group": ONE}
    on.ops._children.append(other)
    held = ledger(record)
    assert on.ops.retire(ONE, on.watcher.handed.written(record, held)) == "child_not_settled"
    assert held.asked == [] and ONE in on.sim.dirs


def second(on, used=100_000):
    """The call's worker ends, and before the call is settled another is put in its group by the operations' own fork
    and join, and ends there too. Returns nothing; its number is `on.other`."""
    def act():
        done = on.ends()
        worker = on.ops.fork((901, 902))
        on.ops.join(ONE, worker)
        on.sim.procs[worker.pid]["used"], on.other = used, worker.pid
        on.sim._gone(worker.pid)
        return done

    on.act = act


def test_a_second_child_of_the_group_that_was_waited_for_is_in_the_overlap_too(on):
    second(on)
    said = on.call()
    record = on.watcher.handed.records[0]
    assert (record.exit, record.overlap_us, record.amiss) == ("waited", 300_000, None)
    assert said.waited_us == 300_000  # the guard is answered the same
    assert on.watcher.handed.charged_us(record, 100_000, 300_000) == 600_000
    assert on.ops.retire(ONE, on.watcher.handed.written(record, ledger(record))) is True


def test_a_second_child_of_the_group_not_waited_for_in_time_leaves_the_record_unsettled_for_good(on):
    second(on)
    real, late = on.sim.wait, [True]
    on.sim.wait = lambda pid: None if late and pid == getattr(on, "other", None) else real(pid)
    record = on.record()
    assert (record.exit, record.cpu_us, record.overlap_us, record.amiss) == ("not_waited", 500_000, None, "not_waited")
    held, handed = ledger(record), on.watcher.handed
    with pytest.raises(Unsettled, match="not_waited"):
        handed.charged_us(record, 100_000, 200_000)
    assert on.ops.retire(ONE, handed.written(record, held)) == "child_not_settled"
    late.clear()
    stays(on, ONE, record, held)
    assert held.asked == []


def test_a_second_child_whose_wait_broke_leaves_the_record_unsettled(on):
    second(on)
    real = on.sim.wait
    on.sim.wait = lambda pid: "?" if pid == getattr(on, "other", None) else real(pid)
    record = on.record()
    assert (record.exit, record.overlap_us, record.amiss) == ("unsaid", None, "wait_unknown") and on.ops.frozen == "wait_unknown"


def test_a_child_that_never_became_the_worker_and_whose_wait_broke_leaves_the_record_unsettled(on):
    on.sim.ready, on.sim.said_by_wait = None, lambda _proc: "?"
    record = on.fails()
    assert (record.exit, record.overlap_us, record.amiss) == ("unsaid", None, "wait_unknown")


def test_children_that_used_more_than_their_group_did_are_no_overlap(on):
    second(on, used=300_001)
    assert (on.record().overlap_us, on.watcher.handed.records[0].amiss) == (None, "overlap_unknown")


@pytest.mark.parametrize("lingers", [False, True])
def test_a_forked_child_that_never_became_the_worker_and_was_not_waited_for_is_not_waited(on, lingers):
    on.sim.ready, on.sim.unwaited, on.sim.lingers = None, not lingers, lingers
    record = on.fails()
    assert on.sim.procs[101]["exited"] is not lingers and on.ops.frozen == "child_left" and on.adapter.waited(ONE) == 0
    assert (record.chunk, record.ended, record.exit, record.overlap_us, record.amiss) == (1, "not_started", "not_waited", None, "not_waited")
    with pytest.raises(Unsettled, match="not_waited"):
        on.watcher.handed.charged_us(record, 100_000, 0)
    held = ledger(record)
    assert on.ops.retire(ONE, on.watcher.handed.written(record, held)) == "child_left"
    on.sim.unwaited = on.sim.lingers = False
    on.sim._gone(101)
    stays(on, ONE, record, held)  # late for good, as a worker is
    assert held.asked == []


def test_a_forked_child_that_never_became_the_worker_and_was_waited_for_is_settled(on):
    on.sim.ready = None
    record = on.fails()
    assert (record.exit, record.cpu_us, record.overlap_us, record.amiss) == ("waited", 0, 0, None)
    assert on.watcher.handed.charged_us(record, 100_000, 200_000) == 300_000  # it was in no group: the children's count has it
    assert on.ops.retire(ONE, on.watcher.handed.written(record, ledger(record))) is True


def test_a_group_that_used_something_with_no_child_known_in_it_has_no_overlap_of_nought(on):
    on.sim.ready = None
    kill, on.sim.kill = on.sim.kill, lambda pid: (on.usage(ONE, 500_000), kill(pid))[1]
    record = on.fails()
    assert (record.exit, record.cpu_us, record.overlap_us, record.amiss) == ("unsaid", 500_000, None, "wait_unknown")


def test_the_operations_answer_for_the_children_of_their_own_groups_only(on):
    on.record()
    assert on.ops.shared(ONE) == 200_000 == on.adapter.shared(ONE)
    with pytest.raises(Refused, match="not_our_group"):
        on.ops.shared(TWO)


def test_operations_that_cannot_answer_for_other_children_leave_the_record_unsettled(on, monkeypatch):
    monkeypatch.setattr(on.ops, "shared", None, raising=False)
    on.watcher = GroupSupervisor(CgroupSystem(on.adapter, ROOT, "run-t", enabled=True), "task", SHA, "run-t")  # they never could
    said = on.call()
    record = on.watcher.handed.records[0]
    assert said.waited_us == 200_000 and (record.exit, record.overlap_us, record.amiss) == ("unsaid", None, "wait_unknown")


class Bare:
    """A group of no particular machine: gone after its call, and saying of the wait what it is made to."""

    def __init__(self, waited, used=500_000, path=ONE, shared="as waited"):
        self.waited, self.used, self.path = waited, used, path
        self.shared_us = lambda: self.waited_us() if shared == "as waited" else shared

    def cpu_us(self):
        return self.used

    def poll(self, _us):
        return ("done", "returned", 1)

    def kill(self):
        pass

    def gone(self):
        return True

    def waited_us(self):
        if isinstance(self.waited, BaseException):
            raise self.waited
        return self.waited


class Plain:
    def __init__(self, *groups):
        self.groups = list(groups)

    def clock_us(self):
        return 7

    def spawn(self, _step, _args):
        return self.groups.pop(0)


def recorded(*groups, **names):
    watcher = GroupSupervisor(Plain(*groups), **{"task": "task", "version": SHA, "run_id": "run-t", **names})
    for _ in groups:
        watcher.call(WORK, ("the order", lambda: True), LONG, LONG)
    return watcher


@pytest.mark.parametrize("waited, seen, amiss", [
    (None, "unsaid", "wait_unknown"), (True, "unsaid", "wait_unknown"), (False, "unsaid", "wait_unknown"), (200_000.0, "unsaid", "wait_unknown"), (0.0, "unsaid", "wait_unknown"),
    (-1, "unsaid", "wait_unknown"), (HUGE, "unsaid", "wait_unknown"), ("200000", "unsaid", "wait_unknown"), (OSError("wait"), "unsaid", "wait_unknown"),
    (500_001, "waited", "overlap_unknown"), (HUGE - 1, "waited", "overlap_unknown"), ("not_yet", "not_waited", "not_waited"),
])
def test_an_overlap_that_is_not_said_or_cannot_be_is_none_and_not_nought(waited, seen, amiss):
    handed = recorded(Bare(waited)).handed
    record = handed.records[0]
    assert (record.exit, record.overlap_us, record.cpu_us, record.amiss) == (seen, None, 500_000, amiss)
    with pytest.raises(Unsettled, match=amiss):
        handed.charged_us(record, 100_000, 300_000)
    held = ledger(record)
    assert handed.written(record, held)(ONE, 500_000) is False and held.asked == []


@pytest.mark.parametrize("shared, seen, amiss", [
    (199_999, "unsaid", "wait_unknown"), (0, "unsaid", "wait_unknown"), (None, "unsaid", "wait_unknown"), ("unsaid", "unsaid", "wait_unknown"), (True, "unsaid", "wait_unknown"),
    ("not_yet", "not_waited", "not_waited"), (500_001, "waited", "overlap_unknown"),
])
def test_what_is_said_of_all_the_children_is_what_counts_and_holds_the_worker_s(shared, seen, amiss):
    record = recorded(Bare(200_000, shared=shared)).handed.records[0]
    assert (record.exit, record.overlap_us, record.amiss) == (seen, None, amiss)


def test_a_group_that_can_not_be_asked_for_all_its_children_is_not_taken_to_have_had_one():
    group = Bare(200_000)
    del group.shared_us
    record = recorded(group).handed.records[0]
    assert (record.exit, record.overlap_us, record.amiss) == ("unsaid", None, "wait_unknown")


def test_a_group_not_known_to_be_gone_is_not_asked_for_its_other_children():
    group, asked = Bare(200_000), []
    group.gone, group.shared_us = lambda: False, lambda: asked.append(1)
    assert recorded(group).handed.records[0].exit == "not_exited" and asked == []


@pytest.mark.parametrize("waited", [0, 1, 500_000])
def test_an_overlap_that_is_said_is_taken_as_it_is_nought_too(waited):
    handed = recorded(Bare(waited)).handed
    assert handed.records[0].amiss is None and handed.charged_us(handed.records[0], 0, 500_000) == 1_000_000 - waited


def test_a_group_that_does_not_say_which_it_is_is_nobody_s():
    group = Bare(200_000)
    del group.path
    assert recorded(group).handed.records[0].amiss == "not_its_group"
    assert recorded(Bare(200_000, path=1)).handed.records[0].group is None


@pytest.mark.parametrize("names", [{"version": "a1b2c3d"}, {"version": SHA.upper()}, {"version": None}, {"task": ""}, {"task": object()}, {"run_id": 5}])
def test_a_record_without_a_task_a_full_version_or_a_run_is_no_one_s(names):
    record = recorded(Bare(200_000), **names).handed.records[0]
    assert record.amiss == "unlabelled"


# ------------------------------------------------------------- the sum


@pytest.mark.parametrize("own, children, why", [
    (100_000, 199_999, "overlap_unknown"), (100_000, 0, "overlap_unknown"), (True, 300_000, "usage_unknown"), (100_000, True, "usage_unknown"), (0.1, 300_000, "usage_unknown"),
    (100_000, 300_000.0, "usage_unknown"), (-1, 300_000, "usage_unknown"), (100_000, -1, "usage_unknown"), (None, 300_000, "usage_unknown"), (100_000, None, "usage_unknown"),
    (HUGE, 300_000, "usage_unknown"), (100_000, HUGE, "usage_unknown"), (HUGE - 1, 300_000, "usage_unknown"), (float("nan"), 300_000, "usage_unknown"),
])
def test_no_sum_is_made_of_counts_that_are_none_or_do_not_hold_what_is_shared(on, own, children, why):
    record = on.record()
    with pytest.raises(Unsettled, match=why):
        on.watcher.handed.charged_us(record, own, children)


@pytest.mark.parametrize("name", ["cpu_us", "overlap_us", "wall_us"])
@pytest.mark.parametrize("value", [None, True, 1.0, -1, HUGE, "1"])
def test_a_figure_that_is_no_count_leaves_a_record_unsettled(on, name, value):
    assert replace(on.record(), **{name: value}).amiss == ("overlap_unknown" if name == "overlap_us" else "usage_unknown")


def test_more_shared_than_the_group_used_is_no_overlap_whoever_made_the_record(on):
    record = on.record()
    assert replace(record, overlap_us=500_000).amiss is None and replace(record, overlap_us=500_001).amiss == "overlap_unknown"


# ------------------------------------------------------------- a meter that went back


def test_a_meter_that_went_back_in_the_call_leaves_no_usage_though_it_is_put_right(on):
    steps = iter((500_000, 400_000))

    def back():
        on.usage(ONE, next(steps))
        return ("idle",)

    on.act = back
    record = on.fails()
    assert (record.ended, record.cpu_us, record.overlap_us, record.amiss) == ("unknown", None, None, "end_unknown")
    on.usage(ONE, 500_000)
    held = ledger(record)
    stays(on, ONE, record, held, "usage_went_back")
    assert held.asked == []


def test_a_meter_that_went_back_at_the_last_reading_of_any_group_leaves_no_usage():
    group = Bare(200_000)
    said = iter((500_000, 400_000))
    group.cpu_us = lambda: next(said)
    watcher = GroupSupervisor(Plain(group), "task", SHA, "run-t")
    with pytest.raises(Unsupervisable):
        watcher.call(WORK, ("the order", lambda: True), LONG, LONG)
    assert (watcher.handed.records[0].cpu_us, watcher.handed.records[0].amiss) == (None, "end_unknown")


@pytest.mark.parametrize("after", [499_999, 0])
def test_a_meter_that_went_back_between_the_calls_or_before_the_group_is_taken_away_keeps_it_there(on, after):
    first, second = on.record(), on.record()
    on.usage(ONE, after)
    held = ledger(first, second)
    stays(on, ONE, first, held, "usage_went_back")
    on.usage(ONE, 500_000)  # put right: not unsaid, and nothing else is taken away on these operations either
    for path, record in ((ONE, first), (TWO, second)):
        stays(on, path, record, held, "usage_went_back")
    assert held.asked == []


def test_a_meter_that_went_on_after_the_record_was_made_is_not_what_it_says(on):
    record = on.record()
    on.usage(ONE, 500_001)
    stays(on, ONE, record, ledger(record))


@pytest.mark.parametrize("used", [499_999, 500_001, 500_000.0, True, None, 0])
def test_told_another_usage_than_its_own_a_record_says_no(on, used):
    record = on.record()
    held = ledger(record)
    assert on.watcher.handed.written(record, held)(ONE, used) is False and held.asked == []


# ------------------------------------------------------------- a call that failed


def test_a_start_that_made_no_group_has_a_record_of_nothing(on):
    on.sim.fail.add("mkdir")
    record = on.fails()
    assert (record.chunk, record.group, record.ended, record.exit, record.cpu_us, record.overlap_us) == (None, None, "not_started", "no_group", None, None)
    assert record.amiss == "no_group" and on.watcher.handed.written(record, ledger(record))(None, None) is False


def test_a_directory_made_by_a_making_that_broke_off_is_in_no_record_and_nothing_is_made_beside_it(on):
    make = on.sim.mkdir

    def mkdir(path):
        make(path)
        raise KeyboardInterrupt

    on.sim.mkdir = mkdir
    record = on.fails(KeyboardInterrupt)
    assert (record.chunk, record.group, record.exit, record.amiss) == (None, None, "no_group", "no_group") and on.sim.dirs == [ONE]
    on.sim.mkdir = make
    assert on.watcher.ready() is False and on.fails().amiss == "no_group" and on.sim.dirs == [ONE]


def test_a_start_that_failed_with_its_worker_in_the_group_is_settled_as_any_other(on):
    on.sim.fail.add("bind")
    kill, on.sim.kill = on.sim.kill, lambda pid: (on.usage(ONE, 500_000), kill(pid))[1]
    record = on.fails()
    assert (record.ended, record.exit, record.cpu_us, record.overlap_us, record.amiss) == ("not_started", "waited", 500_000, 200_000, None)
    assert on.ops.retire(ONE, on.watcher.handed.written(record, ledger(record))) is True


def test_a_group_that_held_somebody_before_anything_was_started_is_not_this_call_s(on):
    make = on.sim.mkdir

    def mkdir(path):
        make(path)
        on.sim.files.update({path + "/cgroup.procs": "77\n", path + "/cgroup.events": "populated 1\n"})

    on.sim.mkdir = mkdir
    record = on.fails()
    assert (record.group, record.ended, record.exit, record.cpu_us, record.amiss) == (ONE, "not_started", "not_exited", None, "not_exited")


@pytest.mark.parametrize("breaks", [OSError("kill"), KeyboardInterrupt()])
@pytest.mark.parametrize("where", ["gone", "cpu_us", "waited_us", "shared_us"])
def test_an_asking_that_breaks_as_the_call_is_settled_leaves_one_record_and_that_is_not_settled(where, breaks):
    group, usual = Bare(200_000), []
    group.poll = lambda _us: (setattr(group, where, broken), ("lost",))[1]

    def broken():
        usual.append(where)
        raise breaks

    watcher = GroupSupervisor(Plain(group), "task", SHA, "run-t")
    try:
        watcher.call(WORK, ("the order", lambda: True), LONG, LONG)
    except (Unsupervisable, OSError, KeyboardInterrupt):
        pass
    assert usual and len(watcher.records) == len(watcher.handed.records) == 1
    record = watcher.handed.records[0]
    assert record.amiss is not None and record.overlap_us is None and record.group == ONE
    assert watcher.handed.written(record, ledger(record))(ONE, 500_000) is False


@pytest.mark.parametrize("breaks", [None, OSError("kill"), KeyboardInterrupt()])
@pytest.mark.parametrize("gone", [True, False])
def test_a_kill_that_breaks_settles_nothing_by_itself_what_the_group_says_of_itself_does(gone, breaks):
    """Stopped at its limit, so that the kill is all that can break. The group is asked whatever became of the kill."""
    group, killed = Bare(200_000), []
    group.gone = lambda: gone

    def kill():
        killed.append(1)
        if breaks is not None:
            raise breaks

    group.kill = kill
    watcher = GroupSupervisor(Plain(group), "task", SHA, "run-t")
    if isinstance(breaks, KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            watcher.call(WORK, ("the order", lambda: True), 400_000, LONG)
    else:
        assert watcher.call(WORK, ("the order", lambda: True), 400_000, LONG).group_gone is gone
    record = watcher.handed.records[0]
    assert killed == [1] and len(watcher.records) == len(watcher.handed.records) == 1 and record.ended == "stopped"
    assert (record.exit, record.cpu_us, record.overlap_us, record.amiss) == (("waited", 500_000, 200_000, None) if gone else ("not_exited", None, None, "not_exited"))


def test_a_call_that_was_none_and_a_clock_that_says_nothing_leave_no_record_and_take_no_number(on):
    with pytest.raises(Unsupervisable):
        on.watcher.call(WORK, ("the order", lambda: True), -1, LONG)
    real, on.sim.clock_us = on.sim.clock_us, lambda: None
    with pytest.raises(Unsupervisable):
        on.call()
    assert on.watcher.handed.records == () and on.watcher.records == []
    on.sim.clock_us = real
    assert on.record().amiss is None


# ------------------------------------------------------------- used twice, altered, made by hand


def test_a_record_is_good_for_one_answer_whoever_asks_with_it(on):
    record = on.record()
    held, handed = ledger(record), on.watcher.handed
    one, other = handed.written(record, held), handed.written(record, held)
    assert [one(ONE, 500_000), one(ONE, 500_000), other(ONE, 500_000)] == [True, False, False] and len(held.asked) == 1


def test_a_record_asked_again_while_the_ledger_is_asked_says_no(on):
    record, handed, inner = on.record(), on.watcher.handed, []

    def held(one):
        inner.append(handed.written(record, held)(ONE, 500_000))
        return one.text()

    assert handed.written(record, held)(ONE, 500_000) is True and inner == [False]


def test_a_ledger_that_breaks_off_spends_the_record_and_keeps_the_group(on):
    def held(_record):
        raise OSError("ledger")

    record = on.record()
    stays(on, ONE, record, held, "retire_failed")
    assert on.watcher.handed.written(record, ledger(record))(ONE, 500_000) is False


def test_a_record_cannot_be_changed_and_one_that_was_all_the_same_is_no_longer_ours(on):
    record = on.record()
    for name in asdict(record):
        with pytest.raises(FrozenInstanceError):
            setattr(record, name, 1)
    object.__setattr__(record, "overlap_us", 0)
    assert record.amiss is None and on.watcher.handed.amiss(record) == "not_handed_out"
    with pytest.raises(Unsettled, match="not_handed_out"):
        on.watcher.handed.charged_us(record, 100_000, 300_000)
    held = ledger(record)  # ... though the ledger was written from it
    stays(on, ONE, record, held)
    assert held.asked == []


@pytest.mark.parametrize("value", [500_000.0, object()])
def test_altered_to_something_equal_or_to_no_text_is_altered(on, value):
    record = on.record()
    object.__setattr__(record, "cpu_us", value)
    assert on.watcher.handed.amiss(record) == "not_handed_out"


def test_altered_while_the_ledger_is_asked_is_a_no(on):
    record = on.record()
    text = record.text()
    stays(on, ONE, record, lambda one: (object.__setattr__(one, "chunk", 2), text)[1])


def test_a_record_made_by_hand_or_copied_is_none_of_the_supervisor_s(on):
    record = on.record()
    for made in (replace(record), CallRecord(**asdict(record)), None, asdict(record), record.text()):
        assert on.watcher.handed.amiss(made) == "not_handed_out" and Handed().amiss(record) == "not_handed_out"
        assert on.watcher.handed.written(made, lambda _: record.text())(ONE, 500_000) is False
    stays(on, ONE, replace(record), ledger(record))


def test_the_supervisor_s_lines_changed_afterwards_do_not_change_the_record(on):
    record = on.record()
    text = record.text()
    on.watcher.records[-1].update(cpu_us=0, group_gone=False)
    on.watcher.records.clear()
    assert record.text() == text and on.watcher.handed.amiss(record) is None and on.record().chunk == 2


def test_the_supervisor_s_line_changed_while_the_worker_is_waited_for_is_not_what_the_record_says():
    group = Bare(200_000)
    watcher = GroupSupervisor(Plain(group), "task", SHA, "run-t")
    group.waited_us = lambda: (watcher.records[-1].update(cpu_us=200_000, run_id="run-u"), 200_000)[1]
    watcher.call(WORK, ("the order", lambda: True), LONG, LONG)
    record = watcher.handed.records[0]
    assert (record.cpu_us, record.run_id, record.amiss) == (500_000, "run-t", None)


def test_the_same_run_supervised_anew_gives_the_same_text_so_the_ledger_must_write_a_call_once(on, monkeypatch):
    """What a record can not say, and the ledger has to hold to: see the module. The line of the first call would do
    for the second one's group; what stands against it is that the second call's own line can not be written."""
    book = sqlite3.connect(":memory:")
    book.execute("CREATE TABLE line (run_id TEXT NOT NULL, chunk INTEGER NOT NULL, said TEXT NOT NULL, PRIMARY KEY (run_id, chunk)) STRICT")

    def write(record):
        book.execute("INSERT INTO line VALUES (?, ?, ?)", (record.run_id, record.chunk, record.text()))

    first = on.record()
    write(first)
    assert on.ops.retire(ONE, on.watcher.handed.written(first, ledger(first))) is True
    anew = Machine(monkeypatch)
    again = anew.record()
    assert again.text() == first.text() and again is not first
    with pytest.raises(sqlite3.IntegrityError):
        write(again)
    assert anew.watcher.handed.amiss(first) == "not_handed_out" and on.watcher.handed.amiss(again) == "not_handed_out"
    assert anew.ops.retire(ONE, anew.watcher.handed.written(again, ledger(first))) is True  # the limit, as it is


# ------------------------------------------------------------- operations that do nothing more


def test_frozen_operations_take_nothing_away_and_do_not_spend_the_record(on):
    record = on.record()
    on.ops._freeze("wait_unknown")
    held = ledger(record)
    stays(on, ONE, record, held, "wait_unknown")
    assert held.asked == [] and on.watcher.handed.amiss(record) is None
    later = on.fails()
    assert (later.chunk, later.exit, later.amiss) == (None, "no_group", "no_group") and on.sim.dirs == [ONE]


@pytest.mark.parametrize("how", [KeyboardInterrupt, SystemExit, RuntimeError, None, -1, True, "101"])
def test_a_child_that_may_have_been_made_and_has_no_number_is_not_no_child(on, how):
    """The system made it, and the call was broken off before its number was had: nought used, nought shared was said."""
    real = on.sim.fork

    def fork():
        real()
        if isinstance(how, type):
            raise how
        return how

    on.sim.fork = fork
    record = on.fails()
    assert (record.exit, record.overlap_us, record.amiss) == ("unsaid", None, "wait_unknown") and on.ops.frozen == "child_unknown"
    with pytest.raises(Unsettled):
        on.watcher.handed.charged_us(record, 100_000, 0)
    stays(on, ONE, record, ledger(record), "child_unknown")
    on.sim.fork = real
    again = on.fails()  # and nothing more is started on these operations
    assert again.amiss is not None and len(on.sim.procs) == 1


def test_a_fork_the_system_refused_made_no_child(on):
    def fork():
        raise NotMade

    real, on.sim.fork = on.sim.fork, fork
    record = on.fails()
    assert (record.exit, record.cpu_us, record.overlap_us, record.amiss) == ("waited", 0, 0, None) and on.ops.frozen is None
    on.sim.fork = real
    assert on.call() is not None and on.watcher.handed.records[-1].amiss is None


# ------------------------------------------------------------- review 8215869520


@pytest.mark.parametrize("inside", [300_000, 800_000, 500_000])
@pytest.mark.parametrize("where", ["waited", "shared"])
def test_a_call_made_while_another_is_settled_leaves_each_its_own_figures(on, monkeypatch, where, inside):
    real, asked = getattr(on.adapter, where), []

    def asking(path):
        said = real(path)
        if path == ONE and not asked:
            asked.append(path)
            on.used = inside
            on.call()
        return said

    monkeypatch.setattr(on.adapter, where, asking)
    said, handed = on.call(), on.watcher.handed
    by = {record.chunk: record for record in handed.records}
    assert asked == [ONE] and [line["cpu_us"] for line in on.watcher.records] == [500_000, inside] and said.cpu_us == 500_000
    assert {chunk: (record.group, record.cpu_us, record.overlap_us, handed.amiss(record)) for chunk, record in by.items()} == {
        1: (ONE, 500_000, 200_000, None), 2: (TWO, inside, 200_000, None)}
    assert handed.charged_us(by[1], 100_000, 300_000) == 700_000 and handed.charged_us(by[2], 100_000, 300_000) == 200_000 + inside
    held = ledger(*by.values())
    assert handed.written(by[1], held)(TWO, inside) is False and held.asked == []
    assert [on.ops.retire(record.group, handed.written(record, held)) for record in by.values()] == [True, True]


@pytest.mark.parametrize("other, late, kids, amiss, charged", [
    (100_000, False, 0.3, None, 600_000),
    (100_000, True, 0.2, "not_waited", 600_000),  # (the least it can have used: 100 and the larger of 200 and 500)
    (300_001, False, 0.500001, "overlap_unknown", 600_001),  # more than the group used is no part of it
    (300_000, False, 0.5, None, 600_000),
])
def test_the_guard_and_the_record_come_to_the_same_of_all_the_children(on, other, late, kids, amiss, charged):
    """It went on with 700, 600 and 900.001 where the record said 600, not waited for, and not known."""
    second(on, other)
    real = on.sim.wait
    on.sim.wait = lambda pid: None if late and pid == getattr(on, "other", None) else real(pid)
    counts, now = [0.0, 0.0], [0.0]
    watch = _Watch(lambda: tuple(counts), lambda: now[0])
    watch.enter()
    said = on.call()
    counts[:], now[0] = [0.1, kids], 1.0
    record, handed = on.watcher.handed.records[0], on.watcher.handed
    assert record.amiss == amiss and watch.read(said.cpu_us, True, said.waited_us, True) is (amiss is None) is watch.known
    assert watch.cpu == charged
    if amiss is None:
        assert handed.charged_us(record, 100_000, round(kids * 1_000_000)) == charged
    else:
        with pytest.raises(Unsettled, match=amiss):
            handed.charged_us(record, 100_000, round(kids * 1_000_000))
        assert watch.read() is False  # and it is not known later either: nothing more is let go


def test_a_copy_cannot_be_made_one_of_the_supervisor_s_and_a_line_is_confirmed_once(on):
    record, handed = on.record(), on.watcher.handed
    held = ledger(record)
    assert [name for name in dir(handed) if not name.startswith("_")] == ["amiss", "charged_us", "records", "written"]
    assert [handed.written(record, held)(ONE, 500_000) for _ in range(2)] == [True, False] and len(held.asked) == 1
    stays(on, ONE, replace(record), held)
    assert len(held.asked) == 1


@pytest.mark.parametrize("change", [{}, {"group": TWO}, {"chunk": 2}, {"cpu_us": 400_000}])
def test_a_second_record_of_a_group_or_of_a_number_never_speaks_for_it(on, change):
    record, (handed, issue) = on.record(), issuing()
    issue(record)
    again = replace(record, **change)
    issue(again)
    held = ledger(again)
    assert handed.amiss(record) is None and handed.amiss(again) == (again.amiss or "handed_before")
    assert handed.written(again, held)(again.group, again.cpu_us) is False and held.asked == []
    with pytest.raises(Unsettled):
        handed.charged_us(again, 100_000, 300_000)
    assert handed.written(record, ledger(record))(ONE, 500_000) is True


# ------------------------------------------------------------- review 8216539558


@pytest.mark.parametrize("change", [{}, {"version": "b" * 40}, {"task": "other"}, {"run_id": "run-u"}, {"task": None, "version": None}])
@pytest.mark.parametrize("ends", ["returned", "raised", "a call inside", "the clock", "stopped"])
def test_whose_a_call_is_is_fixed_before_anything_is_asked(on, change, ends):
    """A permit gave the supervisor another version, and 700 ms were that one's."""
    def renames():
        for name, value in change.items():
            setattr(on.watcher, name, value)

    events = iter((("ask",), None))
    on.act = lambda: next(events) or (("lost",) if ends == "raised" and on.ends() else on.ends())

    def permit():
        renames()
        if ends == "a call inside":
            with pytest.raises(Exception, match="not_ready"):
                on.call()
        return True

    if ends == "the clock":
        clock = on.watcher.system.clock_us
        on.watcher.system.clock_us = lambda: (renames(), clock())[1]
    on.watcher.call(WORK, ("the order", permit), 500_000 if ends == "stopped" else LONG, LONG)
    record = next(one for one in on.watcher.handed.records if one.group == ONE)
    line = on.watcher.records[-1]
    assert (record.task, record.version, record.run_id, record.chunk, record.amiss) == ("task", SHA, "run-t", 1, None)
    assert (line["task"], line["version"], line["run_id"]) == ("task", SHA, "run-t")
    held = ledger(record)
    assert on.ops.retire(ONE, on.watcher.handed.written(record, held)) is True


@pytest.mark.parametrize("change", [{"version": "b" * 40}, {"task": "other"}])
def test_a_start_that_failed_is_whose_it_was_too(on, change):
    on.sim.ready = None
    kill = on.sim.kill
    on.sim.kill = lambda pid: ([setattr(on.watcher, name, value) for name, value in change.items()], kill(pid))[1]
    record = on.fails()
    assert (record.task, record.version, record.run_id, record.group) == ("task", SHA, "run-t", ONE)


def test_a_group_that_is_another_run_s_by_its_name_is_not_this_call_s(on):
    on.watcher.run_id = "run-u"
    record = on.record()
    assert (record.run_id, record.group, record.amiss) == ("run-u", ONE, "not_its_group")
    stays(on, ONE, record, ledger(record))


@pytest.mark.parametrize("lost, late, kids, known, charged", [
    (None, False, 0.3, True, 600_000), ("gone", False, 0.3, False, 600_000), ("gone", True, 0.2, False, 600_000),
    ("no answer", False, 0.3, False, 600_000), ("raises", False, 0.3, False, 600_000), ("a word", False, 0.3, False, 600_000),
])
@pytest.mark.parametrize("two", [True, False])
def test_a_count_of_all_the_children_lost_while_the_call_runs_is_known_to_nobody(on, monkeypatch, two, lost, late, kids, known, charged):
    if two:
        second(on)
    elif late or lost is None:
        kids, late = 0.2, False
    act, real = on.act, on.sim.wait
    on.sim.wait = lambda pid: None if late and pid == getattr(on, "other", None) else real(pid)
    answers = {"gone": None, "no answer": lambda path: None, "raises": lambda path: 1 // 0, "a word": lambda path: "none"}

    def acts():
        done = act()
        if lost is not None:
            monkeypatch.setattr(on.ops, "shared", answers[lost], raising=False)
        return done

    on.act = acts
    counts, now = [0.0, 0.0], [0.0]
    watch = _Watch(lambda: tuple(counts), lambda: now[0])
    watch.enter()
    assert on.watcher.ready() is True
    said = on.call()
    counts[:], now[0] = [0.1, kids], 1.0
    record = on.watcher.handed.records[0]
    assert (record.amiss is None) is known is watch.read(said.cpu_us, True, said.waited_us, True) is watch.read() is watch.known
    assert watch.cpu == charged
    if not known:
        held = ledger(record)
        assert on.ops.retire(ONE, on.watcher.handed.written(record, held)) == ("child_not_settled" if late else "line_not_written")
        assert held.asked == [] and ONE in on.sim.dirs


def test_a_count_that_was_there_for_the_call_before_is_not_one_that_never_was(on, monkeypatch):
    on.call()
    monkeypatch.setattr(on.ops, "shared", None, raising=False)
    assert on.call().waited_us == -1 and on.watcher.handed.records[-1].amiss == "wait_unknown"


@pytest.mark.parametrize("used", [100_000, 0])
@pytest.mark.parametrize("when", ["before it is taken away", "as the ledger is asked", "never"])
def test_one_more_in_the_group_after_the_record_was_made_keeps_it(on, used, when):
    """The group's reading is the same, and so is the line: 200 ms were shared by then, and 300 are now."""
    record = on.record()
    held, handed = ledger(record), on.watcher.handed

    def comes():
        worker = on.ops.fork((901, 902))
        on.ops.join(ONE, worker)
        on.sim.procs[worker.pid]["used"] = used
        on.sim._gone(worker.pid)
        assert on.ops.shared(ONE) == 200_000 + used

    if when == "never":
        assert on.ops.retire(ONE, handed.written(record, held)) is True
        return
    if when.startswith("before"):
        comes()
    stays(on, ONE, record, held if when.startswith("before") else lambda one: (comes(), held(one))[1], "changed_while_retired")
    assert len(held.asked) == (0 if when.startswith("before") else 1)


# ------------------------------------------------------------- review 8217453495


@pytest.mark.parametrize("answer", [None, lambda path: None])
def test_a_worker_not_answered_for_where_all_the_children_are_is_not_known_and_is_waited_for(on, answer):
    on.sim.unwaited = True
    act = on.act

    def acts():
        done = act()
        on.adapter.waited = answer
        return done

    on.act = acts
    counts, now = [0.0, 0.0], [0.0]
    watch = _Watch(lambda: tuple(counts), lambda: now[0])
    watch.enter()
    said = on.call()
    counts[:], now[0] = [0.1, 0.0], 1.0
    record = on.watcher.handed.records[0]
    assert (said.waited_us, record.exit, record.amiss) == ("not_yet", "not_waited", "not_waited") and on.sim.names().count("wait") == WAITS
    assert watch.read(said.cpu_us, True, said.waited_us, True) is watch.read() is watch.known is False and watch.cpu == 600_000


class Asking(Bare):
    """Asks once, and returns one hand. `lost` is done to it before it says so."""

    def __init__(self, path, waited=200_000, shared=300_000, lost=None):
        super().__init__(waited, path=path, shared=shared)
        self.events, self.lost, self.answers = [("done", "returned", 1), ("ask",)], lost, []

    def poll(self, _us):
        event = self.events.pop()
        if event[0] == "done" and self.lost is not None:
            self.lost(self)
        return event

    def answer(self, yes):
        self.answers.append(yes)


def without(name):
    return lambda group: delattr(group, name)


def says(name, what):
    return lambda group: setattr(group, name, lambda: what)


def alone(group):  # it never could answer for others: the class that has the question is not its own
    del group.shared_us


@pytest.mark.parametrize("declares, change, kids, given, ended", [
    (True, {}, 0.3, 2, ("hand_limit", 1200)),
    (False, {}, 0.3, 2, ("hand_limit", 1200)),
    (True, {"waited": "not_yet", "shared": "not_yet"}, 0.0, 1, ("usage_unknown", None)),
    (True, {"shared": "not_yet", "lost": says("waited_us", None)}, 0.0, 1, ("usage_unknown", None)),
    (True, {"shared": "not_yet", "lost": lambda group: setattr(group, "waited_us", None)}, 0.0, 1, ("usage_unknown", None)),
    (True, {"lost": says("waited_us", None)}, 0.0, 1, ("usage_unknown", None)),
    (False, {"lost": says("waited_us", None)}, 0.0, 1, ("usage_unknown", None)),
    (False, {"lost": without("shared_us")}, 0.3, 1, ("usage_unknown", None)),
    (True, {"lost": without("shared_us")}, 0.3, 1, ("usage_unknown", None)),
    (False, {"lost": says("shared_us", None)}, 0.3, 1, ("usage_unknown", None)),
])
def test_two_calls_and_the_second_is_not_made_when_the_first_is_not_known(tmp_path, declares, change, kids, given, ended):
    """The first group is the changed one. Two permits went out, and 1200 or 1300 ms were booked as known."""
    groups, counts, clock = [Asking(ONE, **change), Asking(TWO)], [0.0, 0.0], [0.0]
    system = Plain(*groups)
    system.missing = lambda: ()
    if declares:
        system.shares = lambda: True
    watcher, real = GroupSupervisor(system, "task", SHA, "run-t"), GroupSupervisor.call

    def call(*args):
        said = real(watcher, *args)
        counts[0] += 0.1
        counts[1] += kids if len(watcher.records) == 1 else 0.3
        return said

    watcher.call = call
    book = TrialBook(str(tmp_path / "trials.db"))
    try:
        found = run_trial(book, "T1", Budget(5, 2), ROLES, PLENTY, lambda *args: 0, supervisor=watcher, meter=lambda: tuple(counts),
                          clock=lambda: clock.__setitem__(0, clock[0] + 0.01) or clock[0], cores=lambda: 1, chunk=1)
        charged = book.charged()
    finally:
        book.close()
    assert sum(group.answers.count(True) for group in groups) == given and found.code == ended[0]
    assert (charged is None) is (ended[1] is None) and (charged is None or charged[0] == ended[1])
    if ended[1] is None:
        assert found.cpu_ms >= 600 and watcher.handed.records[0].amiss is not None and len(watcher.records) == 1


def test_a_group_that_never_could_answer_for_others_is_gone_by_as_before():
    group = Bare(200_000)
    alone(group)
    watcher = GroupSupervisor(Plain(group), "task", SHA, "run-t")
    assert watcher.call(WORK, ("the order", lambda: True), LONG, LONG).waited_us == 200_000 and watcher.handed.records[0].amiss == "wait_unknown"


def test_one_group_that_could_answer_makes_the_next_that_cannot_unknown():
    first, second_group = Bare(200_000), Bare(200_000, path=TWO)
    alone(second_group)
    watcher = GroupSupervisor(Plain(first, second_group), "task", SHA, "run-t")
    assert [watcher.call(WORK, ("the order", lambda: True), LONG, LONG).waited_us for _ in range(2)] == [200_000, -1]


@pytest.mark.parametrize("asked", ["cgroup.procs", "cgroup.events"])
@pytest.mark.parametrize("when", ["before it is taken away", "as the ledger is asked", "in the other group", "never"])
def test_somebody_read_in_the_group_and_gone_again_keeps_it(on, when, asked):
    """555 was read in it, and the group was empty again by the next look: the directory was taken away."""
    first, second_record = on.record(), on.record()
    held, handed = ledger(first, second_record), on.watcher.handed

    def comes(path):
        occupied(on.sim, path)
        assert on.ops.read_file(f"{path}/{asked}") != ""
        occupied(on.sim, path, "")

    if when.startswith("before"):
        comes(ONE)
    elif when.startswith("in the"):
        comes(TWO)
    if when in ("never", "in the other group"):
        assert on.ops.retire(ONE, handed.written(first, held)) is True and on.sim.names().count("rmdir") == 1
        if when == "never":
            assert on.ops.retire(TWO, handed.written(second_record, held)) is True
        else:
            assert on.ops.retire(TWO, handed.written(second_record, held)) == "changed_while_retired" and TWO in on.sim.dirs
        return
    stays(on, ONE, first, held if when.startswith("before") else lambda one: (comes(ONE), held(one))[1], "changed_while_retired")
    assert TWO in on.sim.dirs


# ------------------------------------------------------------- review 8217881047


class Shy(Bare):
    """A worker that is there until it returned or was killed. As long as it is, asking the group whether it answers
    for all the children breaks; then it says 500 ms, as it does of the wait. It used 500 ms from the start."""

    breaks = OSError("not now")

    def __init__(self):
        self.alive, self.kills, self.polls, self.used, self.path = True, 0, 0, 500_000, ONE

    @property
    def shared_us(self):
        if self.alive:
            raise self.breaks
        return lambda: 500_000

    def waited_us(self):
        return 0 if self.alive else 500_000

    def poll(self, _us):
        self.polls, self.alive = self.polls + 1, False
        return ("done", "returned", 1)

    def kill(self):
        self.kills, self.alive = self.kills + 1, False

    def gone(self):
        return not self.alive


def starting(group, failed=None, started=True):
    """A supervisor whose system makes that group - or, given what fails, fails with it in hand."""
    def spawn(_step, _args):
        if failed is None:
            return group
        failed.group, failed.started = group, started
        raise failed

    system = Plain()
    system.spawn = spawn
    return GroupSupervisor(system, "task", SHA, "run-t")


def asked_of(watcher):
    return watcher.call(WORK, ("the order", lambda: True), LONG, LONG)


def test_a_group_that_cannot_be_asked_yet_whether_it_answers_is_run_and_ended_as_any_other():
    group = Shy()
    watcher = starting(group)
    said = asked_of(watcher)
    assert (said.ended, said.group_gone, said.cpu_us, said.waited_us) == ("returned", True, 500_000, 500_000) and group.polls == 1
    record = watcher.handed.records[0]
    assert (record.cpu_us, record.overlap_us, record.amiss) == (500_000, 500_000, None) and len(watcher.records) == len(watcher.handed.records) == 1


def test_an_interruption_as_a_group_is_first_asked_ends_it_and_leaves_its_line_and_record():
    group = Shy()
    group.breaks = KeyboardInterrupt()
    watcher = starting(group)
    with pytest.raises(KeyboardInterrupt) as failed:
        asked_of(watcher)
    assert failed.value is group.breaks and failed.value.least_cpu_us == 500_000 and (group.kills, group.alive, group.polls) == (1, False, 0)
    assert [one["group_gone"] for one in watcher.records] == [True] and watcher.records[0]["least_cpu_us"] == 500_000
    record, = watcher.handed.records
    assert (record.ended, record.group, record.exit) == ("unknown", ONE, "waited") and record.amiss is not None


@pytest.mark.parametrize("breaks", [OSError("not now"), KeyboardInterrupt()], ids=["fails", "interrupted"])
@pytest.mark.parametrize("started", [True, False])
def test_a_start_that_failed_stays_what_the_call_fails_with_when_its_group_cannot_be_asked(started, breaks):
    group, first = Shy(), RuntimeError("the start")
    group.breaks = breaks
    watcher = starting(group, first, started)
    with pytest.raises(RuntimeError) as failed:
        asked_of(watcher)
    assert failed.value is first and len(watcher.records) == 1
    record, = watcher.handed.records
    if started:
        assert (group.kills, group.alive, first.least_cpu_us) == (1, False, 500_000)
        assert (record.ended, record.exit, record.cpu_us, record.overlap_us, record.amiss) == ("not_started", "waited", 500_000, 500_000, None)
    else:  # somebody was there before: not this call's to kill, to wait for or to be charged for
        assert (group.kills, group.alive, hasattr(first, "least_cpu_us")) == (0, True, False)
        assert (record.exit, record.cpu_us, record.amiss) == ("not_exited", None, "not_exited")


@pytest.mark.parametrize("where", ["kill", "gone", "cpu_us", "waited_us"])
@pytest.mark.parametrize("breaks", [OSError("later"), KeyboardInterrupt()], ids=["fails", "interrupted"])
def test_what_goes_wrong_as_a_failed_call_is_ended_takes_the_place_of_nothing(where, breaks):
    group, first = Bare(200_000), RuntimeError("first")
    readings = []

    def broken():
        if where == "cpu_us" and not readings:
            readings.append(1)
            return 500_000
        raise breaks

    def poll(_us):
        raise first

    group.poll = poll
    setattr(group, where, broken)
    watcher = starting(group)
    with pytest.raises(RuntimeError) as failed:
        asked_of(watcher)
    assert failed.value is first and first.least_cpu_us == 500_000
    record, = watcher.handed.records
    assert len(watcher.records) == 1 and record.group == ONE and record.ended == "unknown" and record.amiss is not None


@pytest.mark.parametrize("name", ["waited_us", "shared_us"])
@pytest.mark.parametrize("breaks", [OSError("gone"), KeyboardInterrupt()], ids=["fails", "interrupted"])
def test_a_question_that_breaks_as_it_is_looked_for_after_a_good_call_is_unknown_and_keeps_the_least(name, breaks):
    class Late(Bare):
        over = False

        def __getattribute__(self, asked):
            if asked == name and object.__getattribute__(self, "over"):
                raise breaks
            return object.__getattribute__(self, asked)

        def poll(self, _us):
            self.over = True
            return ("done", "returned", 1)

    watcher = starting(Late(200_000))
    if isinstance(breaks, KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt) as failed:
            asked_of(watcher)
        assert failed.value.least_cpu_us == 500_000
    else:
        assert asked_of(watcher).waited_us == -1
    record, = watcher.handed.records
    assert record.amiss == "wait_unknown" and len(watcher.records) == 1


SHARES = CgroupSystem.shares


def lost_once_there_is_a_group(on, monkeypatch, breaks):
    """The machine's own system, which cannot be asked for `shares` any more once a directory is there."""
    def shares(system):
        if on.sim.dirs:
            raise breaks
        return SHARES.__get__(system)

    monkeypatch.setattr(CgroupSystem, "shares", property(shares))


@pytest.mark.parametrize("breaks", [OSError("not now"), KeyboardInterrupt()], ids=["fails", "interrupted"])
def test_on_the_machine_a_system_that_cannot_be_asked_once_there_is_a_group_changes_nothing(on, monkeypatch, breaks):
    lost_once_there_is_a_group(on, monkeypatch, breaks)
    assert on.watcher.ready() is True
    record = on.record()
    assert (record.exit, record.cpu_us, record.overlap_us, record.amiss) == ("waited", 500_000, 200_000, None)
    assert on.sim.files[ONE + "/cgroup.procs"] == "" and on.sim.names().count("wait") >= 1 and len(on.watcher.records) == 1


@pytest.mark.parametrize("breaks", [OSError("not now"), KeyboardInterrupt()], ids=["fails", "interrupted"])
def test_on_the_machine_a_failed_bind_and_somebody_there_before_are_what_they_were(monkeypatch, breaks):
    on = Machine(monkeypatch)
    lost_once_there_is_a_group(on, monkeypatch, breaks)
    on.sim.fail.add("bind")
    kill, on.sim.kill = on.sim.kill, lambda pid: (on.usage(ONE, 500_000), kill(pid))[1]
    with pytest.raises(StartFailed) as failed:
        on.call()
    record, = on.watcher.handed.records
    assert failed.value.least_cpu_us == 500_000 and (record.exit, record.cpu_us, record.overlap_us, record.amiss) == ("waited", 500_000, 200_000, None)

    monkeypatch.setattr(CgroupSystem, "shares", SHARES)
    on = Machine(monkeypatch)
    lost_once_there_is_a_group(on, monkeypatch, breaks)
    make = on.sim.mkdir

    def mkdir(path):
        make(path)
        on.sim.files.update({path + "/cgroup.procs": "77\n", path + "/cgroup.events": "populated 1\n"})

    on.sim.mkdir = mkdir
    with pytest.raises(NotStarted):
        on.call()
    record, = on.watcher.handed.records
    assert (record.exit, record.cpu_us, record.amiss) == ("not_exited", None, "not_exited") and on.sim.files[ONE + "/cgroup.procs"] == "77\n"
    assert "kill" not in on.sim.names() and ONE in on.sim.dirs


def test_a_system_that_said_no_before_the_group_is_not_asked_again_once_there_is_one():
    group, asked = Bare(200_000), []
    alone(group)
    watcher = starting(group)

    def shares():
        asked.append(1)
        if len(asked) > 1:
            raise KeyboardInterrupt
        return False

    watcher.system.shares = shares
    assert asked_of(watcher).waited_us == 200_000 and asked == [1] and watcher.handed.records[0].amiss == "wait_unknown"


def test_no_second_permit_after_a_group_that_can_never_be_asked(tmp_path):
    """The first group cannot be asked at any time: one hand is let through, and what it used stays booked as a least."""
    class Mute(Asking):
        @property
        def shared_us(self):
            raise OSError("never")

        @shared_us.setter
        def shared_us(self, _said):
            pass

    groups, counts, clock = [Mute(ONE), Asking(TWO)], [0.0, 0.0], [0.0]
    system = Plain(*groups)
    system.missing = lambda: ()
    watcher, book = GroupSupervisor(system, "task", SHA, "run-t"), TrialBook(str(tmp_path / "trials.db"))
    try:
        found = run_trial(book, "T1", Budget(5, 2), ROLES, PLENTY, lambda *args: 0, supervisor=watcher, meter=lambda: tuple(counts),
                          clock=lambda: clock.__setitem__(0, clock[0] + 0.01) or clock[0], cores=lambda: 1, chunk=1)
        assert found.code == "usage_unknown" and book.charged() is None and found.cpu_ms >= 500
    finally:
        book.close()
    assert [group.answers for group in groups] == [[True], []]


# ------------------------------------------------------------- review 8218628930


def breaking(on, breaks, times):
    """The group's kill breaks that many times before the file is written; it had used 500 ms by the first."""
    write, tried = on.sim.write_text, []

    def write_text(path, text):
        if path == ONE + "/cgroup.kill":
            on.usage(ONE, 500_000)
            tried.append(path)
            if len(tried) <= times:
                raise breaks
        return write(path, text)

    on.sim.write_text = write_text
    return tried


BREAKS = pytest.mark.parametrize("breaks", [OSError("kill"), KeyboardInterrupt()], ids=["fails", "interrupted"])


@BREAKS
@pytest.mark.parametrize("times", [0, 1])
@pytest.mark.parametrize("by_pid", [True, False])
def test_the_first_kill_of_a_start_that_failed_may_break_and_the_group_is_the_supervisor_s_all_the_same(on, by_pid, times, breaks):
    on.sim.fail.add("bind")
    if not by_pid:
        on.sim.fail.add("kill")
    tried = breaking(on, breaks, times)
    assert on.watcher.ready() is True
    with pytest.raises(StartFailed) as failed:
        on.call()
    assert len(tried) == 2 and on.sim.files[ONE + "/cgroup.procs"] == "" and failed.value.least_cpu_us == 500_000
    record, = on.watcher.handed.records
    assert len(on.watcher.records) == 1 and (record.chunk, record.group, record.ended) == (1, ONE, "not_started")
    assert (record.exit, record.cpu_us, record.overlap_us, record.amiss) == ("waited", 500_000, 200_000, None)


@BREAKS
def test_a_group_whose_every_kill_breaks_is_kept_known_and_nothing_is_started_or_taken_away_after_it(on, breaks):
    on.sim.fail.update({"bind", "kill"})
    tried = breaking(on, breaks, HUGE)
    with pytest.raises(StartFailed) as failed:
        on.call()
    record, = on.watcher.handed.records
    assert len(tried) == 2 and failed.value.least_cpu_us == 500_000 and len(on.watcher.records) == 1
    assert (record.chunk, record.group, record.exit, record.cpu_us, record.amiss) == (1, ONE, "not_exited", None, "not_exited")
    assert on.sim.files[ONE + "/cgroup.procs"] == "101\n" and on.watcher.ready() is False
    with pytest.raises(NotStarted):
        on.call()
    assert on.sim.names().count("fork") == 1 and on.sim.dirs == [ONE]
    assert on.ops.retire(ONE, on.watcher.handed.written(record, ledger(record))) is not True and "rmdir" not in on.sim.names()


@BREAKS
@pytest.mark.parametrize("times", [1, HUGE])
def test_a_release_that_broke_after_it_was_made_and_a_kill_that_breaks_leave_the_group_to_the_supervisor(on, monkeypatch, times, breaks):
    release = on.ops.release

    def released(*args):
        release(*args)
        on.usage(ONE, 500_000)
        raise OSError("release")

    monkeypatch.setattr(on.ops, "release", released)
    tried = breaking(on, breaks, times)
    with pytest.raises(StartFailed) as failed:
        on.call()
    record, = on.watcher.handed.records
    assert len(tried) == 2 and failed.value.least_cpu_us == 500_000 and (record.chunk, record.group) == (1, ONE)
    if times == 1:
        assert on.sim.files[ONE + "/cgroup.procs"] == "" and (record.exit, record.overlap_us, record.amiss) == ("waited", 200_000, None)
    else:
        assert on.sim.files[ONE + "/cgroup.procs"] == "101\n" and record.amiss == "not_exited" and on.watcher.ready() is False


@pytest.mark.parametrize("name", ["discard", "close_fd"])
@BREAKS
def test_what_breaks_as_the_adapter_sees_to_a_failed_start_leaves_the_group_and_what_it_used(on, monkeypatch, breaks, name):
    """An interruption there goes up, as it did (#81) - and the group, and the least it used, go with it."""
    on.sim.fail.add("bind")
    closed = []

    def broken(what):
        closed.append(what)
        raise breaks

    monkeypatch.setattr(on.ops, name, broken)
    kill, on.sim.kill = on.sim.kill, lambda pid: (on.usage(ONE, 500_000), kill(pid))[1]
    breaking(on, breaks, 0)
    with pytest.raises(StartFailed if isinstance(breaks, OSError) else KeyboardInterrupt) as failed:
        on.call()
    record, = on.watcher.handed.records
    assert failed.value.least_cpu_us == 500_000 and (record.group, record.ended) == (ONE, "not_started") and len(on.watcher.records) == 1
    assert len(closed) == len(set(closed)) and on.adapter._ends[ONE] == [] and on.sim.files[ONE + "/cgroup.procs"] == ""


@BREAKS
@pytest.mark.parametrize("fails", [False, True])
def test_a_group_that_breaks_as_it_is_asked_which_it_is_leaves_one_record_that_is_nobody_s(fails, breaks):
    class Nameless(Bare):
        @property
        def path(self):
            raise breaks

        @path.setter
        def path(self, _said):
            pass

    first = RuntimeError("first")
    watcher = starting(Nameless(200_000), first if fails else None)
    if fails or isinstance(breaks, KeyboardInterrupt):
        with pytest.raises((RuntimeError, KeyboardInterrupt)) as failed:
            asked_of(watcher)
        assert failed.value is (first if fails else breaks) and failed.value.least_cpu_us == 500_000
    else:
        assert asked_of(watcher).cpu_us == 500_000
    record, = watcher.handed.records
    assert (record.chunk, record.group) == (None, None) and record.amiss is not None and len(watcher.records) == 1
    assert watcher.handed.written(record, ledger(record))(ONE, 500_000) is False


# ------------------------------------------------------------- every operation of a call, broken in turn


CALLS = [name for name in dir(Sim) if not name.startswith("_") and callable(getattr(Sim, name)) and name != "names"]


def broken_at(monkeypatch, scene, at, times, after, breaks):
    """One call on a machine on which the operation of that number, and the next `times` - 1, break - before they are
    done, or after. Returns the machine, what came out, how many there were and the first that broke."""
    on, seen = Machine(monkeypatch), {"count": 0, "inside": True, "first": None}
    if scene == "bind":
        on.sim.fail.add("bind")
    if scene == "stopped":
        on.act = lambda: (on.usage(ONE, 500_000), ("idle",))[1]

    def watched(name, real):
        def asked(*args, **more):
            if seen["inside"]:
                return real(*args, **more)
            seen["count"] += 1
            breaks_now = at <= seen["count"] < at + times
            seen["inside"] = True
            try:
                said = real(*args, **more) if after or not breaks_now else None
            finally:
                seen["inside"] = False
            if breaks_now:
                seen["first"] = seen["first"] or (name, args)
                raise breaks("broken")
            return said
        return asked

    for name in CALLS:
        setattr(on.sim, name, watched(name, getattr(on.sim, name)))
    failed, seen["inside"] = None, False
    try:
        on.call(400_000 if scene == "stopped" else LONG)
    except (Exception, KeyboardInterrupt) as broke:  # noqa: BLE001
        failed = broke
    seen["inside"] = True
    return on, failed, seen["count"], seen["first"]


@pytest.mark.parametrize("breaks", [OSError, TimeoutError, InterruptedError, RuntimeError, KeyboardInterrupt])
@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("scene", ["returns", "bind", "stopped"])
def test_whatever_operation_of_a_call_breaks_and_how_often_the_group_the_line_and_the_least_are_kept(monkeypatch, scene, after, breaks):
    """No worker that is left with a machine that says it is ready, or with a settled record; one line and one record;
    the group named; the least it used with the failure. An interruption twice over between the fork and the join had
    left a child nobody answered for."""
    count = broken_at(monkeypatch, scene, 0, 0, after, breaks)[2]
    assert count > 50
    for times in (1, 2, 3, HUGE):
        for at in range(1, count + 1):
            on, failed, _, first = broken_at(monkeypatch, scene, at, times, after, breaks)
            what, records, lines = (at, times, first, repr(failed)), on.watcher.handed.records, on.watcher.records
            left = [one for one in on.sim.procs.values() if not one["exited"]]
            assert len(lines) == len(records) <= 1 and (records or not on.sim.dirs), what
            if left:
                assert on.watcher.ready() is False and records[0].amiss is not None, what
            if first is not None and first[0] == "fork":
                assert records[0].amiss is not None and on.watcher.ready() is False, what  # nothing said that none was made
            if times == 1 and not (scene == "stopped" and first[0] == "write_text" and first[1][0].endswith("cgroup.kill")):
                assert not [one for one in left if one["group"]], what  # (the one kill of a call at its limit is tried once)
            if any(one["group"] for one in on.sim.procs.values()):
                assert records[0].group == ONE, what
            if failed is not None and lines and lines[0]["least_cpu_us"]:
                assert failed.least_cpu_us == lines[0]["least_cpu_us"], what


# ------------------------------------------------------------- review 8219135004


def another_run(on):
    return GroupSupervisor(CgroupSystem(on.adapter, ROOT, "run-u", enabled=True), "task", SHA, "run-u")


@pytest.mark.parametrize("breaks", [OSError("fork"), OSError(errno.EIO, "fork"), TimeoutError("fork"), TimeoutError(errno.ETIMEDOUT, "fork"),
                                    InterruptedError(errno.EINTR, "fork"), InterruptedError("fork"), RuntimeError("fork"), KeyboardInterrupt()], ids=repr)
def test_a_child_that_was_made_and_whose_number_was_lost_stops_everything_under_any_name(on, breaks):
    fork = on.sim.fork

    def lost():
        fork()
        raise breaks

    on.sim.fork = lost
    record = on.fails()
    on.sim.fork = fork
    assert on.sim.procs[101] == {"exited": False, "used": 200_000, "group": None}
    assert (record.chunk, record.group, record.overlap_us) == (1, ONE, None) and record.amiss is not None and on.ops.frozen == "child_unknown"
    with pytest.raises(Unsettled):
        on.watcher.handed.charged_us(record, 100_000, 0)
    assert on.ops.retire(ONE, on.watcher.handed.written(record, ledger(record))) is not True and "rmdir" not in on.sim.names()
    for watcher in (on.watcher, another_run(on)):
        assert watcher.ready() is False
        with pytest.raises(NotStarted):
            watcher.call(WORK, ("the order", lambda: True), LONG, LONG)
    assert on.sim.dirs == [ONE] and list(on.sim.procs) == [101] and on.sim.names().count("fork") == 1


def test_a_fork_that_says_it_made_nobody_did_not_and_the_next_call_is_made(on):
    on.sim.fail.add("fork")
    record = on.fails()
    on.sim.fail.clear()
    assert (record.chunk, record.cpu_us, record.overlap_us, record.amiss) == (1, 0, 0, None) and on.sim.procs == {} and on.ops.frozen is None
    assert on.ops.retire(ONE, on.watcher.handed.written(record, ledger(record))) is True
    assert on.watcher.ready() is True and on.record().amiss is None and list(on.sim.procs) == [101]


# ------------------------------------------------------------- review 8219816628


class Told(NotMade):
    """Something more than the word: not the word."""


@pytest.mark.parametrize("made", [False, True])
@pytest.mark.parametrize("breaks", [*(OSError(number, "fork") for number in (errno.EAGAIN, errno.ENOMEM, errno.ENOSYS, errno.ETIMEDOUT, errno.EINTR, errno.EIO)),
                                    Told("fork")], ids=repr)
def test_an_error_says_nothing_of_whether_the_child_was_made_before_it_or_not(on, breaks, made):
    """The same error from before there is a child, and from between the child and the giving back of its number."""
    class Files(dict):
        def __setitem__(self, name, text):
            if name == "/proc/101/cgroup":
                raise breaks
            super().__setitem__(name, text)

    usual, fork = on.sim.files, on.sim.fork
    if made:
        on.sim.files = Files(usual)
    else:
        def refused():
            raise breaks

        on.sim.fork = refused
    record = on.fails()
    on.sim.files, on.sim.fork = dict(on.sim.files), fork
    assert list(on.sim.procs) == ([101] if made else []) and len(on.watcher.records) == len(on.watcher.handed.records) == 1
    assert (record.chunk, record.group, record.overlap_us) == (1, ONE, None) and record.amiss is not None and on.ops.frozen == "child_unknown"
    with pytest.raises(Unsettled):
        on.watcher.handed.charged_us(record, 100_000, 0)
    assert on.ops.retire(ONE, on.watcher.handed.written(record, ledger(record))) is not True and "rmdir" not in on.sim.names()
    for watcher in (on.watcher, another_run(on)):
        assert watcher.ready() is False
        with pytest.raises(NotStarted):
            watcher.call(WORK, ("the order", lambda: True), LONG, LONG)
    assert on.sim.dirs == [ONE] and list(on.sim.procs) == ([101] if made else [])


@pytest.mark.parametrize("breaks", [OSError, TimeoutError, FileNotFoundError, KeyboardInterrupt])
@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("times", [1, 2, HUGE])
@pytest.mark.parametrize("at", range(1, 8))
def test_whatever_operation_of_a_removal_breaks_it_is_no_yes_and_nothing_is_begun_or_tried_again(on, at, times, after, breaks):
    """Seven there are: the readings of its three files, twice, and the removal."""
    record = on.record()
    ask, count, first, usual = on.watcher.handed.written(record, ledger(record)), [], [], (on.sim.read, on.sim.rmdir)

    def watched(name, real):
        def asked(*args):
            count.append(name)
            breaks_now = at <= len(count) < at + times
            said = real(*args) if after or not breaks_now else None
            if breaks_now:
                first.append(name)
                raise breaks("broken")
            return said
        return asked

    on.sim.read, on.sim.rmdir = watched("read", on.sim.read), watched("rmdir", on.sim.rmdir)
    try:
        assert on.ops.retire(ONE, ask) is not True
    except KeyboardInterrupt:
        assert breaks is KeyboardInterrupt
    on.sim.read, on.sim.rmdir = usual
    assert count == (["read"] * 6 + ["rmdir"])[:len(count)] and first[0] == ("rmdir" if at == 7 else "read")
    assert on.ops.frozen is not None and on.ops.retire(ONE, ask) == on.ops.frozen and on.watcher.ready() is False
    taken = at == 7 and after
    assert on.sim.names().count("rmdir") == taken and (ONE in on.sim.dirs) is not taken
