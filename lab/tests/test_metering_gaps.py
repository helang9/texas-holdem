"""CASH-04C: what is used before a group starts and after it is gone, and what a supervisor waited for.

Issue #1, comments 8153211340 and 8154846407. A made-up host, made-up readings, temporary books: no process is
started and nothing is measured. The numbers of the plan: this process 200 ms, the group 500 ms which the
children's count shows too because the group was waited for - 700 ms; another child of the same task that used
125 ms before the group started, or after it was gone - 825 ms.
"""

import sqlite3

import pytest

from training.cgroup_system import CgroupSystem
from training.group_supervisor import GroupSupervisor, Unsupervisable
from training.ledger_audit import Earlier, audit
from training.t0_entry import Plan, run_t0
from training.trial_guard import Budget, Outcome, TrialBook

from .test_cgroup_system import ROLES, ROOT, Host, S
from .test_group_supervisor import FaultySim, Sim, call, supervisor, yes
from .test_t0_entry import continued

SHA = "d" * 40
JOURNALS = pytest.mark.parametrize("journal", ["delete", "wal"])
CASH = 43_200_000
TWO = Budget(10, 2)  # room for a second hand: a run that deals one and is asked again has completed
HAND = [("ask",), ("spend", S // 2), ("return", 1)]  # one hand: the group uses 500 ms
FAILING = [("ask",), ("spend", S // 2), ("done", "raised", None)]


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "t0.db")


class Day:
    """One made-up process: its own count, what its children's count shows beside the groups, and its host."""

    def __init__(self, *scripts, waits=True, journal="delete", **more):
        self.host, self.own, self.others, self.waits, self.journal = Host(*scripts, **more), 1.0, 0.0, waits, journal
        self.host.shown = waits
        self.at = {}  # moment -> what happens then
        real = self.host.start

        def start(path, step, args):
            self.happens("before the start")  # after the guard's last reading, before the group has a member
            if len(self.host.channels) == 0:
                self.own += 0.2  # this process's own 200 ms, while the first group runs
            return real(path, step, args)

        self.host.start = start

    def happens(self, moment):
        if moment in self.at:
            self.at.pop(moment)()

    def meter(self):  # the groups that are gone are in the children's count when they were waited for
        waited = sum(used for folder, used in self.host.used.items() if not self.host.members[folder]) if self.waits else 0
        return self.own, self.others + waited / S

    def enter(self, path, name="a", run_id="run-1", budget=TWO, history=None, **plan):
        wanted = Plan(**{"kind": "cash", "task": "CASH-04 metering", "version": SHA, "run_id": run_id, "book_path": path,
                         "enabled": True, **plan})
        host = self.host
        watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id=run_id, enabled=True), wanted.task, SHA, run_id)
        inner = watcher.call

        def supervised(*args):
            said = inner(*args)
            self.happens("after the return")  # the supervisor has answered; the guard has not read yet
            return said

        watcher.call = supervised
        db = sqlite3.connect(path)
        db.execute(f"PRAGMA journal_mode = {self.journal}")
        db.close()
        book = TrialBook(path)
        real = book.settle

        def settle(*args):
            done = real(*args)
            self.happens("after the trial")  # the trial is closed; what follows is the run's, outside its trial
            return done

        book.settle = settle
        try:
            one = continued(path, self.meter)
            more = {} if history is None else {"history": history}
            found = run_t0(wanted, book, name, budget, ROLES, lambda *args: 0, supervisor=watcher, meter=one,
                           outer_meter=lambda: one(), clock=lambda: host.now / S, cores=lambda: 1, **more)
            return found, book.trials()
        finally:
            book.close()

    def another(self, seconds=0.125):
        self.others += seconds


def tail_of(path, run_id="run-1"):
    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT ms, held FROM tail WHERE run_id = ?", (run_id,)).fetchall()
    finally:
        db.close()


# ------------------------------------------------------------------------------------------------- the plan's numbers


@JOURNALS
@pytest.mark.parametrize("script, status", [(HAND, "completed"), (FAILING, "failed")], ids=["a hand", "a call that fails"])
@pytest.mark.parametrize("moment, trial_ms, tail_ms", [(None, 700, 0), ("before the start", 825, 0), ("after the return", 825, 0),
                                                        ("after the trial", 700, 125)])
def test_the_parent_s_200_the_group_s_500_waited_for_and_another_child_s_125(path, journal, script, status, moment, trial_ms, tail_ms):
    day = Day(script, [("return", 0)], journal=journal)
    if moment:
        day.at[moment] = day.another
    found, trials = day.enter(path)
    hands = 1
    assert (found.outcome.status, found.outcome.hands, found.outcome.cpu_ms) == (status, hands, trial_ms) and found.halted is False
    assert trials[0][6] == trial_ms and tail_of(path) == [(tail_ms, 2)] and found.kind_left_ms == CASH - trial_ms - tail_ms
    assert all(call[1].startswith(f"{ROOT}/run-1-") for call in day.host.calls if call[0] in ("mkdir", "start", "write"))
    # opened again, the same book: nothing of it is charged a second time
    late = Day(HAND, [("return", 0)], journal=journal)
    late.own, late.others = day.own, day.others + sum(day.host.used.values()) / S  # the one meter, where it stood
    again, trials = late.enter(path, run_id="run-1", name="a")
    assert again.outcome == Outcome("refused", "run_started_before") and late.host.started() == [] and len(trials) == 1
    book = TrialBook(path)
    assert audit(book, ()).used_ms["cash"] == trial_ms + tail_ms
    book.close()


def test_a_group_that_was_not_waited_for_and_another_child_are_two_times(path):
    """The children's count shows 125 ms and the supervisor says none of the group's 500 is in it: 200 + 500 + 125."""
    day = Day(HAND, [("return", 0)], waits=False)
    day.at["before the start"] = day.another
    found, _ = day.enter(path)
    assert (found.outcome.status, found.outcome.cpu_ms, found.halted) == ("completed", 825, False)


# ------------------------------------------------------------------------------------------------- what contradicts


def halted_there(path, found, trials, least, journal):
    """The least that is known stays booked - here the trial's whole budget, which is more - and the book is stopped."""
    assert (found.outcome.status, found.outcome.code, found.halted) == ("failed", "usage_unknown", True)
    assert trials[0][1] == "unknown" and trials[0][6] == found.outcome.cpu_ms >= least and found.kind_left_ms is None
    late = Day(HAND, [("return", 0)], journal=journal)
    again, trials = late.enter(path, run_id="run-2", name="b")
    assert again.outcome == Outcome("refused", "halted") and late.host.started() == [] and len(trials) == 1
    book = TrialBook(path)
    assert audit(book, ()).stops != () and set(audit(book, ()).left_ms.values()) == {None}
    book.close()


@JOURNALS
@pytest.mark.parametrize("how", ["waited for, and the count shows nothing", "more than the group used", "more than the count rose",
                                 "not said, and both rose", "no count", "an answer that fails", "shown only later"])
def test_what_was_waited_for_must_be_a_part_of_both_counts(path, journal, how):
    """Review 8154846407 (P1): `waited_us=500000` with no rise of the children's count was 700 ms and a report; one of
    600000 against a group of 500000 was cut down to the group's and gave 825."""
    day = Day(HAND, [("return", 0)], journal=journal)
    host = day.host
    if how == "waited for, and the count shows nothing":
        day.waits = False  # the meter shows no group; the host still says it waited for all of it
    elif how == "more than the group used":
        day.at["before the start"] = day.another
        host.waited = lambda path: 600_000
    elif how == "more than the count rose":
        host.waited = lambda path: host.used[path] if not host.members[path] else 0
        day.waits = False
        day.at["before the start"] = lambda: day.another(0.3)  # the count rose by 300, and 500 is said to be in it
    elif how == "not said, and both rose":
        host.waited = lambda path: None
    elif how == "no count":
        host.waited = lambda path: "all"
    elif how == "an answer that fails":
        def waited(path):
            raise OSError("MARK-4")

        host.waited = waited
    else:  # the group's 500 reach the children's count only after the trial is closed
        day.waits = False
        day.at["after the trial"] = lambda: setattr(day, "waits", True)
    found, trials = day.enter(path)
    halted_there(path, found, trials, 700, journal)


@JOURNALS
def test_a_host_that_keeps_no_such_count_is_charged_the_group_when_the_children_s_count_does_not_rise(path, journal):
    """Not said is not a contradiction: with nothing in the children's count there is nothing to explain."""
    day = Day(HAND, [("return", 0)], waits=False, journal=journal)
    del day.host.shown
    day.host.waited = None  # the host has no such count at all
    found, _ = day.enter(path)
    assert (found.outcome.status, found.outcome.cpu_ms, found.halted) == ("completed", 700, False)


# ------------------------------------------------------------------------------------------------- before a permit


@pytest.mark.parametrize("word", [(), ("word",)], ids=["a plain question", "a question with the worker's word"])
@pytest.mark.parametrize("which", ["cpu", "wall"])
@pytest.mark.parametrize("short_by, permits", [(0, 0), (1, 1)], ids=["at the limit", "a microsecond short of it"])
def test_a_group_that_reaches_a_limit_while_it_waits_for_its_permit_gets_none(which, short_by, permits, word):
    """The group has used, or has run for, exactly what is left when it asks: stopped, no permit. A microsecond
    less, and it is asked for and given."""
    spend = (0.5, 0.0) if which == "cpu" else (0.0, 0.5)
    sim = Sim([("spend", *spend), ("ask", *word), ("return", 1)])
    asked = []

    def permit(*said):
        assert said == word
        asked.append(1)
        return True

    limits = {"cpu_left": 1800 * S, "wall_left": 1800 * S, f"{which}_left": S // 2 + short_by}
    found, _ = call(sim, permit=permit, **limits)
    assert len(asked) == permits == len(sim.groups[0].answers)
    assert found.ended == ("returned" if permits else "stopped") and found.group_gone is True and found.cpu_us == round(spend[0] * S)
    assert sim.groups[0].kills == (0 if permits else 1)


@pytest.mark.parametrize("where, script, cpu_at", [("at the permit", [("spend", 0.5, 0.5), ("ask",), ("return", 1)], 3),
                                                   ("at the turn", [("spend", 0.5, 0.5), ("spend", 0.5, 0.5), ("return", 1)], 3)])
@pytest.mark.parametrize("clock", ["missing", "back"])
def test_a_group_s_count_that_was_read_is_kept_when_the_clock_then_fails(where, script, cpu_at, clock):
    """Review 8154846407 (P1): the group's readings 0, 500000, then none; the clock's third reading missing or
    behind. Nothing was permitted and the group was killed - but the least it was known to have used was 0."""
    class Both(FaultySim):
        def clock_us(self):
            return self.ticks.pop(0) if self.ticks else round(self.now * S)

    sim = Both(script, cpu_at=cpu_at, cpu_says=None)
    sim.ticks = [1000 * S, 1000 * S + 1, None if clock == "missing" else 999 * S]
    watcher = supervisor(sim, tick_us=S // 2) if where == "at the turn" else supervisor(sim)
    with pytest.raises(Unsupervisable) as failed:
        watcher.call(None, (1, (1,), ("a",), yes), S, S)
    group = sim.groups[0]
    assert group.answers == [] and group.kills == 1
    assert failed.value.least_cpu_us >= 500_000 and watcher.records[0]["least_cpu_us"] >= 500_000


# ------------------------------------------------------------------------------------------------- the registration


RECORD = Earlier("cash", "an earlier day", SHA, "run-old", 1000, True)


@JOURNALS
def test_the_records_beside_the_book_are_held_against_it_where_the_run_is_registered(path, journal):
    """The look before an entry is no leave to start: the entry, given the records, asks again under its own lock."""
    day = Day(HAND, [("return", 0)], journal=journal)
    found, _ = day.enter(path, history=[RECORD])
    assert found.outcome.status == "completed" and found.kind_left_ms == CASH - 700  # the book's own balance, as before
    book = TrialBook(path)
    assert audit(book, [RECORD]).left_ms["cash"] == CASH - 1700 and audit(book, [RECORD]).waiting == "run-1"
    book.close()
    for history, run_id, name, code in (
            ([RECORD], "run-old", "b", "run_on_record"),  # a run of that name is on record beside the book
            ([RECORD, Earlier("cash", "x", SHA, "run-old", 2, True)], "run-2", "b", "halted:history_conflict"),
            ([Earlier("cash", "CASH-04 metering", SHA, "run-1", 701, True)], "run-2", "b", "halted:history_conflict"),
            ([Earlier("cash", "x", SHA, "run-far", CASH - 700 - 9_999, True)], "run-2", "b", "share_exhausted"),
            ([Earlier("cash", "x", SHA, "run-part", 5, False)], "run-2", "b", "balance_unknown"),
            (iter([None]), "run-2", "b", "halted:bad_history")):
        late = Day(HAND, [("return", 0)], journal=journal)
        late.own, late.others = day.own, day.others + sum(day.host.used.values()) / S
        again, trials = late.enter(path, run_id=run_id, name=name, history=history)
        assert again.outcome == Outcome("refused", code) and late.host.started() == [] and len(trials) == 1, code
        assert again.halted is code.startswith("halted:")
    late = Day(HAND, [("return", 0)], journal=journal)
    late.own, late.others = day.own, day.others + sum(day.host.used.values()) / S
    after, trials = late.enter(path, run_id="run-2", name="b", history=[RECORD, Earlier("speed", "x", SHA, "run-s", 5, False)])
    assert after.outcome.status == "completed" and len(trials) == 2  # another kind's unknown is not this kind's


def test_a_history_that_cannot_be_read_registers_nothing(path):
    day = Day(HAND)
    found, trials = day.enter(path, history=5)
    assert found.outcome == Outcome("refused", "bad_history") and trials == [] and day.host.started() == []
