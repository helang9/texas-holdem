"""CASH-06A: two runs checked together, on made-up records, a made-up host and temporary books.

Issue #1, plan 8174207159 (1). Nothing is started, measured or booked by what is tested here.
"""

from dataclasses import replace

import pytest

from training import prestart_check
from training.cgroup_system import CgroupSystem
from training.group_supervisor import GroupSupervisor
from training.joint_prestart import TOGETHER, Joint, Stage, together
from training.ledger_audit import ON_RECORD, Earlier
from training.prestart_check import CONFLICT, GAP, HELD, Listed
from training.t0_entry import Plan
from training.trial_guard import Budget, TrialBook

from .test_cgroup_system import ROOT, Host
from .test_metering_gaps import HAND, Day
from .test_prestart_check import CASH, DEP, SHA, TASK, content

pytestmark = pytest.mark.usefixtures("stand_in_calls")

OTHER = "e" * 40  # a full commit as good as any - and not the one
TRAIN, EVAL = Budget(1800, 1000), Budget(60, 180)


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "t0.db")


def pair(path, kind="cash", budgets=(TRAIN, EVAL), second=None, second_listed=None, under=None, first=None, first_listed=None):
    """A trial's training and its evaluation as their list has them; `second` changes the later plan, `second_listed`
    its line of the list, `under` the run its groups are really made under, `first` the first stage's plan."""
    hosts, stages = [], []
    for number, (run, name, budget, inputs) in enumerate(
            (("run-t", "train", budgets[0], ("schedule-t", "lineup-t", "snapshot-0", "stream-t")),
             ("run-e", "eval", budgets[1], ("schedule-e", "lineup-e", "snapshot-1", "stream-e")))):
        line = Listed(kind, TASK, SHA, run, f"{kind}:{name}", (DEP,), inputs, budget.cpu_seconds, budget.hands, first=number == 0 and kind == "cash")
        plan = Plan(kind, TASK, SHA, run, path, (DEP,), inputs, first=number == 0 and kind == "cash", enabled=True)
        if number == 1:
            line, plan = replace(line, **(second_listed or {})), replace(plan, **(second or {}))
        else:
            line, plan = replace(line, **(first_listed or {})), replace(plan, **(first or {}))
        host = Host()
        system_run = under if number == 1 and under else plan.run_id
        watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id=system_run, enabled=True), plan.task, plan.version, plan.run_id)
        hosts.append(host)
        stages.append(Stage(line, plan, name, budget, watcher))
    return tuple(stages), hosts


def asked(path, history=(), on_record=None, made_up=False, name=None, **change):
    """Both asked, on the one book; the book as it was, no group made, no call recorded - whatever the answer."""
    stages, hosts = pair(path, **change)
    if name:
        stages = (stages[0], replace(stages[1], name=name))
    book = TrialBook(path)
    before = content(path)
    try:
        with pytest.MonkeyPatch.context() as patched:
            if on_record is not None:
                patched.setattr(prestart_check, "ON_RECORD", on_record)
            found = together(stages, book, history, made_up=made_up)
        assert content(path) == before and book._db.in_transaction is False
        assert book._db.execute("SELECT (SELECT count(*) FROM trial), (SELECT count(*) FROM once)").fetchall() == [(0, 0)] or before
    finally:
        book.close()
    assert all(one.supervisor.records == [] for one in stages) and not [call for host in hosts for call in host.calls if call[0] != "read"]
    return found


def where(found):
    return {(stage, item): (state, what) for stage, item, state, what in found.gaps}


def used(cpu_ms):
    return (Earlier("cash", "earlier", SHA, "old", cpu_ms, True),)


def test_two_runs_that_are_what_their_list_says_are_clear_together_and_nothing_is_registered(path):
    TrialBook(path).close()
    found = asked(path, history=ON_RECORD)
    assert type(found) is Joint and found.clear is True and found.gaps == () and found.made_up is False
    assert [one.clear for one in found.stages] == [True, True] and [item for item, *_ in found.items] == list(TOGETHER)
    assert all(state == HELD for _, state, _ in found.items)
    assert asked(path, history=ON_RECORD) == found  # asked again: the same, and still nothing done
    book = TrialBook(path)
    try:
        assert book._db.execute("SELECT (SELECT count(*) FROM trial), (SELECT count(*) FROM once)").fetchall() == [(0, 0)]
    finally:
        book.close()


CHANGES = {
    "another commit, as good as any": ({"second": {"version": OTHER}, "second_listed": {"version": OTHER}}, ("together", "version"), (CONFLICT, "differs")),
    "another commit in the plan only": ({"second": {"version": OTHER}}, (1, "version"), (CONFLICT, "differs")),
    "a commit cut short": ({"second": {"version": SHA[:12]}, "second_listed": {"version": SHA[:12]}}, (1, "version"), None),
    "another task": ({"second": {"task": "another"}, "second_listed": {"task": "another"}}, ("together", "task"), (CONFLICT, "differs")),
    "other dependencies": ({"second": {"depends_on": (OTHER,)}, "second_listed": {"depends_on": (OTHER,)}}, ("together", "depends_on"), (CONFLICT, "differs")),
    "the same names of other inputs": ({"second": {"inputs": ("schedule-e", "lineup-e", "snapshot-2", "stream-e")}}, (1, "inputs"), (CONFLICT, "differs")),
    "no inputs": ({"second": {"inputs": ()}, "second_listed": {"inputs": ()}}, ("together", "inputs"), (GAP, "not_said")),
    "groups under another run": ({"under": "run-x"}, (1, "run_id"), (CONFLICT, "system_of_another_run")),
    "its run called as the first's trial": ({"second": {"run_id": "cash:train"}, "second_listed": {"run_id": "cash:train"}, "under": "cash:train"},
                                             ("together", "names"), (CONFLICT, "names_cross")),
    "its run called as the first's run": ({"second": {"run_id": "run-t"}, "second_listed": {"run_id": "run-t"}, "under": "run-t"},
                                          ("together", "names"), (CONFLICT, "names_cross")),
    "another book": ({"second": {"book_path": "/nowhere/other.db"}}, ("together", "book"), (CONFLICT, "another_book")),
    "a first start too": ({"second": {"first": True}, "second_listed": {"first": True}}, ("together", "first"), (CONFLICT, "two_first_starts")),
    "another budget than listed": ({"second_listed": {"cpu_seconds": 61}}, (1, "budget"), (CONFLICT, "differs")),
}


@pytest.mark.parametrize("what", sorted(CHANGES))
def test_one_thing_changed_in_the_later_run_and_neither_is_clear_with_the_place_told(path, what):
    """Plan 8174207159 (1): only the later run changed, in one thing. The first, by itself, is as its list says -
    and is not to be registered: nothing is, no group is made, and the answer says where."""
    change, place, expected = CHANGES[what]
    TrialBook(path).close()
    found = asked(path, history=ON_RECORD, **change)
    assert found.clear is False and place in where(found)
    assert expected is None or where(found)[place] == expected
    assert found.stages[0].clear is True  # by itself the first would have gone


def test_the_later_trial_called_as_the_first_s_run_is_a_name_crossed(path):
    TrialBook(path).close()
    stages, _ = pair(path)
    crossed = (stages[0], replace(stages[1], name="x", listed=replace(stages[1].listed, trial="cash:x")))
    renamed = (replace(stages[0], plan=replace(stages[0].plan, run_id="cash:x"), listed=replace(stages[0].listed, run_id="cash:x")), crossed[1])
    book = TrialBook(path)
    try:
        assert together(crossed, book, ON_RECORD).clear is True
        found = together(renamed, book, ON_RECORD)
        assert found.clear is False and where(found)[("together", "names")] == (CONFLICT, "names_cross")
    finally:
        book.close()


@pytest.mark.parametrize("already, clear", [(CASH - 1_860_000, True), (CASH - 1_859_999, False)], ids=["41340000 used", "41340001 used"])
def test_both_budgets_together_as_frozen_must_be_left_of_the_share_before_the_first_is_begun(path, already, clear):
    """Plan 8174207159 (3): 1800 seconds and 60, of the one share. With 1859999 ms left the training alone would go -
    and the evaluation after it could not: neither. With 1860000, both."""
    TrialBook(path).close()
    records = (*ON_RECORD, *used(already))
    found = asked(path, history=records)
    assert found.clear is clear and dict(dict(found.stages[0].evidence)["left_ms"])["cash"] == CASH - already
    assert found.stages[0].clear is True and found.stages[1].clear is True  # each by itself has enough
    assert (where(found) == {}) is clear
    if not clear:
        assert where(found) == {("together", "share"): (CONFLICT, "share_short_for_both")}


@pytest.mark.parametrize("left, clear", [(120_000, True), (119_999, False)])
def test_two_arms_of_sixty_seconds_need_both_of_the_speed_share_on_made_up_records_only(path, left, clear):
    """Plan 8174207159 (2): on a made-up book only - the project's speed share is known by a least alone."""
    TrialBook(path).close()
    spent = (Earlier("speed", "earlier", SHA, "old", 7_200_000 - left, True),)
    sixty = (Budget(60, 2), Budget(60, 2))
    found = asked(path, history=spent, on_record=(), made_up=True, kind="speed", budgets=sixty)
    assert found.made_up is True and found.clear is clear
    assert clear or where(found) == {("together", "share"): (CONFLICT, "share_short_for_both")}
    real = asked(path, history=ON_RECORD, kind="speed", budgets=sixty)  # the project's records: a least, no balance
    assert real.clear is False and where(real)[("together", "share")] == (GAP, "balance_unknown")


def test_the_project_s_records_are_not_stood_in_for_by_none_or_by_a_flag(path):
    TrialBook(path).close()
    nothing = asked(path, history=())
    assert nothing.clear is False and where(nothing)[(0, "records")] == where(nothing)[(1, "records")] == (GAP, "records_left_out")
    flagged = asked(path, history=(), made_up=True)
    assert flagged.made_up is True and all(one.made_up is True for one in flagged.stages)  # an answer about a made-up book
    twice = asked(path, history=(*ON_RECORD, *ON_RECORD, *used(1000), *used(1000)))
    once = asked(path, history=(*ON_RECORD, *used(1000)))
    assert twice.clear is once.clear is True
    assert dict(twice.stages[0].evidence)["used_ms"] == dict(once.stages[0].evidence)["used_ms"]  # each record once


def test_the_records_are_read_once_for_both_and_a_reading_broken_off_is_broken_off_for_both(path):
    TrialBook(path).close()
    reads = []

    def records(fail):
        reads.append(1)
        yield from ON_RECORD
        if fail:
            raise OSError("no more")

    assert asked(path, history=records(False)).clear is True and len(reads) == 1
    found = asked(path, history=records(True))
    assert len(reads) == 2 and found.clear is False
    assert where(found)[(0, "records")] == where(found)[(1, "records")] == (GAP, "bad_history")


def test_the_two_stages_are_fixed_before_anything_is_asked_whatever_is_done_to_the_caller_s_list(path):
    """P1 (review 8174635870): 1859999 ms left, 1800 and 60 seconds - short for both. The caller's list had its second
    stage changed, as the second supervisor was asked what it lacks, for a copy of 59 seconds: each stage was
    checked as it had been, the two together as they then were - clear. The two are fixed first."""
    TrialBook(path).close()
    records = (*ON_RECORD, *used(CASH - 1_859_999))
    stages, _ = pair(path)
    mine = list(stages)

    class Changing(GroupSupervisor):
        def missing(self):
            mine[1] = replace(mine[1], budget=Budget(59, 180))
            return super().missing()

    watcher = Changing(CgroupSystem(Host(), root=ROOT, run_id="run-e", enabled=True), TASK, SHA, "run-e")
    mine[1] = replace(mine[1], supervisor=watcher)
    book = TrialBook(path)
    try:
        found = together(mine, book, records)
        assert mine[1].budget == Budget(59, 180)  # it was changed - and nothing came of it
        assert found.clear is False and where(found) == {("together", "share"): (CONFLICT, "share_short_for_both")}
    finally:
        book.close()


@pytest.mark.parametrize("kind", ["cash", "speed"])
def test_a_supervisor_whose_system_becomes_another_run_s_as_it_is_asked_what_it_lacks_is_not_clear(path, kind):
    """P1 (review 8175502618): the later supervisor, asked what it lacks, put a system of run-x in its own's place
    and answered as before. The run the groups are made under had been read already: clear - the supervisor
    `run-e`, its system `run-x`. Asked again at the end."""
    TrialBook(path).close()
    more = {"kind": kind, "budgets": (Budget(60, 2), Budget(60, 2))} if kind == "speed" else {}
    stages, _ = pair(path, **more)

    class Turning(GroupSupervisor):
        def missing(self):
            self.system = CgroupSystem(Host(), root=ROOT, run_id="run-x", enabled=True)
            return super().missing()

    def asked_with(watcher):
        book = TrialBook(path)
        try:
            with pytest.MonkeyPatch.context() as patched:
                patched.setattr(prestart_check, "ON_RECORD", ())
                return together((stages[0], replace(stages[1], supervisor=watcher)), book, (), made_up=True)
        finally:
            book.close()

    plain = GroupSupervisor(CgroupSystem(Host(), root=ROOT, run_id="run-e", enabled=True), TASK, SHA, "run-e")
    assert asked_with(plain).clear is True
    turning = Turning(CgroupSystem(Host(), root=ROOT, run_id="run-e", enabled=True), TASK, SHA, "run-e")
    found = asked_with(turning)
    assert turning.run_id == "run-e" and turning.system.run_id == "run-x"
    assert found.clear is False and where(found)[(1, "run_id")] == (CONFLICT, "system_of_another_run")
    before = GroupSupervisor(CgroupSystem(Host(), root=ROOT, run_id="run-x", enabled=True), TASK, SHA, "run-e")
    assert where(asked_with(before))[(1, "run_id")] == (CONFLICT, "system_of_another_run")  # turned before it was asked


@pytest.mark.parametrize("kind", ["cash", "speed"])
@pytest.mark.parametrize("item, to, what", [("version", "e" * 40, "supervisor_of_another_version"), ("task", "another task", "supervisor_of_another_task"),
                                            ("run_id", "run-y", "supervisor_of_another_run")])
def test_the_first_supervisor_made_another_s_as_the_second_is_asked_is_not_clear(path, kind, item, to, what):
    """P1 (review 8175893470): the second supervisor, asked what it lacks, gave the first another version - a whole
    one - and answered as before. The first had been checked: clear. Both are asked whose they are at the end -
    task, whole version, run and system."""
    TrialBook(path).close()
    more = {"kind": kind, "budgets": (Budget(60, 2), Budget(60, 2))} if kind == "speed" else {}
    stages, _ = pair(path, **more)
    first = stages[0].supervisor

    class Turning(GroupSupervisor):
        def missing(self):
            setattr(first, item, to)
            return super().missing()

    turning = Turning(CgroupSystem(Host(), root=ROOT, run_id="run-e", enabled=True), TASK, SHA, "run-e")
    book = TrialBook(path)
    try:
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(prestart_check, "ON_RECORD", ())
            found = together((stages[0], replace(stages[1], supervisor=turning)), book, (), made_up=True)
    finally:
        book.close()
    assert found.clear is False and where(found)[(0, item)] == (CONFLICT, what)


@pytest.mark.parametrize("then", ["one taken away", "one more", "none in its place", "another's budget"])
def test_a_list_changed_as_the_records_are_read_to_their_end_raises_nothing_and_changes_nothing(path, then):
    TrialBook(path).close()
    stages, _ = pair(path)
    mine = list(stages)

    def records():
        yield from ON_RECORD
        yield from used(CASH - 1_859_999)
        if then == "one taken away":
            del mine[1]
        elif then == "one more":
            mine.append(mine[0])
        elif then == "none in its place":
            mine[1] = None
        else:
            mine[1] = replace(mine[1], budget=Budget(59, 180))

    book = TrialBook(path)
    try:
        found = together(mine, book, records())
        assert found.clear is False and where(found) == {("together", "share"): (CONFLICT, "share_short_for_both")}
    finally:
        book.close()


def test_the_two_are_a_cash_trial_s_training_and_evaluation_or_a_timing_s_two_arms_and_nothing_else(path):
    """P2 (review 8174635870): one millisecond short of both in the cash share - and the later run, plan and line,
    made an mtt run: held against another share, clear. And two cash runs neither of them the first start, or
    the later one the first: clear. Two pairs there are."""
    TrialBook(path).close()
    records = (*ON_RECORD, *used(CASH - 1_859_999))
    other = asked(path, history=records, second={"kind": "mtt"}, second_listed={"kind": "mtt", "trial": "mtt:eval"})
    assert other.clear is False and where(other)[("together", "kind")] == (CONFLICT, "kinds_differ")
    neither = asked(path, history=ON_RECORD, first={"first": False}, first_listed={"first": False})
    assert neither.clear is False and where(neither) == {("together", "first"): (CONFLICT, "not_the_pair_s_first")}
    later = asked(path, history=ON_RECORD, first={"first": False}, first_listed={"first": False},
                  second={"first": True}, second_listed={"first": True})
    assert later.clear is False and where(later)[("together", "first")] == (CONFLICT, "not_the_pair_s_first")
    mtt = asked(path, history=ON_RECORD, kind="mtt")
    assert mtt.clear is False and where(mtt)[("together", "kind")] == (CONFLICT, "not_a_pair")
    arms = asked(path, history=(), on_record=(), made_up=True, kind="speed", budgets=(Budget(60, 2), Budget(60, 2)))
    assert arms.clear is True
    one_first = asked(path, history=(), on_record=(), made_up=True, kind="speed", budgets=(Budget(60, 2), Budget(60, 2)),
                      second={"first": True}, second_listed={"first": True})
    assert one_first.clear is False


@pytest.mark.parametrize("stages", [None, (), "ab", [1, 2]], ids=["none", "no stages", "text", "not stages"])
def test_what_is_not_two_stages_is_not_checked(path, stages):
    TrialBook(path).close()
    book = TrialBook(path)
    try:
        found = together(stages, book, ON_RECORD)
        assert found.clear is False and found.stages == () and found.gaps[0] == ("together", "stages", GAP, "bad_input")
        one, _ = pair(path)
        assert together(one[:1], book, ON_RECORD).clear is False and together((*one, one[0]), book, ON_RECORD).clear is False
    finally:
        book.close()


def test_an_answer_that_was_clear_is_no_leave_once_the_book_has_changed(path):
    """Plan 8174207159 (1): clear, and then the first start taken by another, 700 ms used. The old answer is a
    value like any other - nothing takes it; asked again, the book as it is now is read, and the registration
    itself, under the book's lock, refuses."""
    TrialBook(path).close()
    before = asked(path, history=ON_RECORD)
    assert before.clear is True
    found, _ = Day(HAND, [("return", 0)]).enter(path, first=True)
    assert found.outcome.cpu_ms == 700
    stages, _ = pair(path)
    book = TrialBook(path)
    try:
        now = together(stages, book, ON_RECORD)
    finally:
        book.close()
    assert now.clear is False and before.clear is True
    assert where(now)[(0, "book")] == (CONFLICT, "started_before") and (1, "book") not in where(now)
    assert dict(dict(now.stages[1].evidence)["used_ms"])["cash"] == 700
    again, _ = Day(HAND, [("return", 0)]).enter(path, first=True)  # the registration, asked now: on what the book says now
    assert again.outcome.status == "refused" or again.outcome.cpu_ms == 0
