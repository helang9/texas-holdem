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
from training.ledger_audit import ON_RECORD, Earlier, audit, entry_error
from training.t0_entry import Plan, run_t0
from training.trial_guard import Budget, Outcome, TrialBook

from .test_cgroup_system import ROLES, ROOT, Host, S
from .test_group_supervisor import FaultySim, Sim, call, supervisor, yes
from .test_t0_entry import continued

pytestmark = pytest.mark.usefixtures("stand_in_calls")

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

    def enter(self, path, name="a", run_id="run-1", budget=TWO, history=None, with_free=(), **plan):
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
                           outer_meter=lambda: one(), clock=lambda: host.now / S, cores=lambda: 1, with_free=with_free, **more)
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


# ------------------------------------------------------------------------------------------------- review 8155651642


def after(day, journal="delete"):
    """A later process on the one meter, where `day` left it."""
    late = Day(HAND, [("return", 0)], journal=journal)
    late.own, late.others = day.own, day.others + sum(day.host.used.values()) / S
    return late


def rows(path, table):
    db = sqlite3.connect(path)
    try:
        return db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
    finally:
        db.close()


@JOURNALS
@pytest.mark.parametrize("history", [None, ON_RECORD], ids=["no records bound", "the records on file"])
def test_a_run_left_waiting_behind_a_later_one_is_not_taken_over_and_nothing_is_registered(path, journal, history):
    """P1: run-1 and run-2 done; the first set back to ended and held with the reading left to its name, the second
    cleared. The look before said `halted:run_left` - and the entry took the first over, cleared it, and with the
    contradiction gone registered run-3, gave it a permit, and left a book with nothing to see."""
    one = Day(HAND, [("return", 0)], journal=journal)
    assert one.enter(path, history=history)[0].outcome.cpu_ms == 700
    two = after(one, journal)
    assert two.enter(path, run_id="run-2", name="b", history=history)[0].outcome.cpu_ms == 700
    three = after(two, journal)
    three.own += two.own - one.own  # (the two days' own 200 ms each are on the one meter)
    db = sqlite3.connect(path)
    for change in ("UPDATE run SET state = 'ended' WHERE run_id = 'run-1'", "UPDATE tail SET held = 2 WHERE run_id = 'run-1'",
                   "UPDATE run SET state = 'cleared' WHERE run_id = 'run-2'", "UPDATE tail SET held = 0 WHERE run_id = 'run-2'",
                   "UPDATE handover SET run_id = 'run-1'"):
        db.execute(change)
    db.commit()
    db.close()
    before = [rows(path, table) for table in ("run", "tail", "handover", "trial", "once")]
    found, trials = three.enter(path, run_id="run-3", name="c", history=history)
    assert found.outcome == Outcome("refused", "halted") and found.halted is True and three.host.started() == [] and len(trials) == 2
    assert [rows(path, table) for table in ("run", "tail", "handover", "trial", "once")] == before  # as it was, to be looked at
    book = TrialBook(path)
    assert ("run_left", "run-1") in audit(book, history or ()).stops
    wanted = Plan("cash", "CASH-04 metering", SHA, "run-4", path, enabled=True)
    assert entry_error(wanted, book, "d", TWO, None, history or ()) is not None
    book.close()
    again, _ = after(three, journal).enter(path, run_id="run-4", name="d", history=history)
    assert again.outcome == Outcome("refused", "halted")


@JOURNALS
def test_the_last_run_s_hand_over_in_order_goes_on_three_runs_2100(path, journal):
    day, total = Day(HAND, [("return", 0)], journal=journal), 0
    for number in (1, 2, 3):
        found, _ = day.enter(path, run_id=f"run-{number}", name="abc"[number - 1], history=ON_RECORD)
        assert (found.outcome.status, found.outcome.cpu_ms) == ("completed", 700)
        total += found.outcome.cpu_ms
        day = after(day, journal)
    book = TrialBook(path)
    assert total == 2100 == audit(book, ON_RECORD).used_ms["cash"] and audit(book, ON_RECORD).stops == ()
    book.close()


@JOURNALS
@pytest.mark.parametrize("taken, code", [("run-old", "later_run_on_record"), ("cash:b", "later_trial_on_record")])
def test_a_run_whose_successor_s_name_is_on_record_is_not_begun_and_takes_no_first_start(path, journal, taken, code):
    """P1: the records hold a name of the run that is to follow - its run id, or its trial's. This one was registered,
    dealt, and took the one first start; the follower was then refused."""
    record = Earlier("speed", "an earlier day", SHA, taken, 5, True)
    day = Day(HAND, [("return", 0)], journal=journal)
    found, trials = day.enter(path, history=[record], with_free=(("run-old" if taken == "run-old" else "run-2", "cash:b"),), first=True)
    assert found.outcome == Outcome("refused", code) and found.halted is False and day.host.started() == [] and trials == []
    assert rows(path, "run") == [] and rows(path, "once") == []
    book = TrialBook(path)
    assert audit(book, [record]).first_taken is False
    book.close()
    late = after(day, journal)
    found, trials = late.enter(path, history=[record], with_free=(("run-2", "cash:c"),), first=True)  # free names: begun
    assert found.outcome.status == "completed" and len(trials) == 1


class Slow:
    """Records that cost their reader time: at the first of them the made-up process and clock move on."""

    def __init__(self, day, seconds, records=ON_RECORD):
        self.day, self.seconds, self.records, self.read = day, seconds, records, 0

    def __iter__(self):
        self.read += 1
        self.day.own += self.seconds
        self.day.host.now += round(self.seconds * S)
        return iter(self.records)


@JOURNALS
@pytest.mark.parametrize("seconds, cpu_ms", [(0.0, 700), (0.125, 825)])
def test_what_reading_the_records_costs_is_the_run_s(path, journal, seconds, cpu_ms):
    """P1: the records were read through before the outer start was taken: 125 ms of it were nobody's."""
    day = Day(HAND, [("return", 0)], journal=journal)
    slow = Slow(day, seconds)
    found, trials = day.enter(path, budget=Budget(10, 2), history=slow)
    assert (found.outcome.status, found.outcome.cpu_ms, trials[0][6], slow.read) == ("completed", cpu_ms, cpu_ms, 1)


@JOURNALS
@pytest.mark.parametrize("seconds", [10.0, 9.999, 12.5])
def test_records_that_take_the_whole_budget_to_read_leave_no_permit(path, journal, seconds):
    """P1: ten seconds to read them, a budget of ten: one permit was given, `completed`, 700 ms booked."""
    day = Day(HAND, [("return", 0)], journal=journal)
    slow = Slow(day, seconds)
    found, trials = day.enter(path, budget=Budget(10, 2), history=slow)
    known = round(seconds * 1000)
    assert slow.read == 1 and day.host.started() == [] and found.outcome == Outcome("failed", "cpu_overrun", 0, known)
    assert trials[0][6] == known and found.over is (seconds > 10) and [row[1] for row in rows(path, "tail")] == [0]


# ------------------------------------------------------------------------------------------------- review 8157444699


@pytest.mark.parametrize("with_free", [(("run-1", "cash:x"),), (("run-9", "cash:a"),), (("cash:a", "cash:x"),),
                                       (("run-9", "run-1"),), (("run-9", "run-9"),), (("run-9", "cash:x"), ("run-8", "cash:x"))])
@pytest.mark.parametrize("history", [None, ()])
def test_a_run_whose_successor_bears_one_of_its_own_names_is_not_begun(path, with_free, history):
    day = Day(HAND, [("return", 0)])
    record, trials = day.enter(path, "a", "run-1", history=history, with_free=with_free)
    assert (record.outcome.status, record.outcome.code, trials) == ("refused", "later_names_cross", [])
    assert rows(path, "run") == [] and rows(path, "once") == []
    free, trials = day.enter(path, "a", "run-1", history=history, with_free=(("run-9", "cash:x"),))
    assert free.outcome.cpu_ms == 700 and len(trials) == 1
