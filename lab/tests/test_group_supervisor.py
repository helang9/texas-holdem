"""CASH-01 step 4: the supervisor's decisions, on made-up process groups and a made-up clock.

Issue #1, comments 8128712270 and 8129000724. Nothing is forked, nothing is
trained and no trial of any real kind is opened: a `Group` is a list of things
a worker would do, played out as the supervisor waits for it.
"""

from dataclasses import replace

import pytest

from training.group_supervisor import REQUIRED, GroupSupervisor, Unsupervisable
from training.trial_guard import (
    Allowance,
    Budget,
    Outcome,
    Roles,
    Supervised,
    TrialBook,
    run_trial,
)

FULL, PLENTY = Budget(1800, 1000), Allowance(18000, 10000)
ROLES = Roles((1, 2, 3), (101, 102), ("station-a",), ("station-b",))
S = 1_000_000


class Group:
    """A worker's script: ("ask",), ("spend", cpu seconds, wall seconds), ("child", stubborn), ("return", n), ("raise",),
    ("vanish",), ("odd",). A script that runs out hangs, using nothing."""

    def __init__(self, sim, script):
        self.sim, self.script = sim, list(script)
        self.cpu, self.alive, self.children, self.stubborn = 0.0, True, 0, False
        self.answers, self.kills, self.waits = [], 0, []

    def poll(self, timeout_us):
        self.waits.append(timeout_us)
        left = timeout_us / S
        while self.script and self.alive:
            act = self.script[0]
            if act[0] == "spend":
                cpu, wall = act[1], act[2]
                if wall > left:
                    part = left / wall
                    self.cpu, self.sim.now = self.cpu + cpu * part, self.sim.now + left
                    self.script[0] = ("spend", cpu * (1 - part), wall - left)
                    return ("idle",)
                self.cpu, self.sim.now, left = self.cpu + cpu, self.sim.now + wall, left - wall
                self.script.pop(0)
                continue
            self.script.pop(0)
            if act[0] == "ask":
                return act  # ("ask",), or with the worker's word (CASH-04B, review 8155082574)
            if act[0] == "child":
                self.children, self.stubborn = self.children + 1, act[1]
            elif act[0] == "return":
                self.alive = False
                return ("done", "returned", act[1])
            elif act[0] == "raise":
                self.alive = False
                return ("done", "raised", None)
            elif act[0] == "vanish":
                self.alive = False
                return ("lost",)
            else:
                return ("done", "finished", 7)
        self.sim.now += left
        return ("idle",)

    def answer(self, yes):
        self.answers.append(yes)

    def cpu_us(self):
        return None if self.sim.blind else round(self.cpu * S)

    def waited_us(self):  # CASH-04C: the sim's meter counts a group that is gone among the children - it was waited for
        return round(self.cpu * S) if self.gone() and getattr(self.sim, "shown", True) else 0

    def kill(self):
        self.kills += 1
        self.alive = False
        if not self.stubborn:
            self.children = 0

    def gone(self):
        return not self.alive and self.children == 0


class Sim:
    """The system: a clock, and one scripted group for each call. Also the guard's meter and clock."""

    def __init__(self, *scripts, lacking=(), blind=False):
        self.now, self.scripts, self.groups, self.lacking, self.blind = 1000.0, list(scripts), [], lacking, blind

    def missing(self):
        return self.lacking() if callable(self.lacking) else self.lacking

    def clock_us(self):
        return round(self.now * S)

    def spawn(self, step, args):
        self.groups.append(Group(self, self.scripts.pop(0) if self.scripts else [("return", 0)]))
        return self.groups[-1]

    def meter(self):  # the guard's: its own time, and that of groups that are gone
        return 5.0, 2.0 + sum(group.cpu for group in self.groups if group.gone())

    def clock(self):
        return self.now


def supervisor(sim, **more):
    return GroupSupervisor(sim, **{"task": "CASH-01 guard test", "version": "0" * 40, "run_id": "run-1", **more})


def hand(cpu=1.0, wall=None):
    return [("ask",), ("spend", cpu, cpu if wall is None else wall), ("return", 1)]


def bare(said):
    """The call's answer without what it used, which has tests of its own."""
    return replace(said, cpu_us=0, waited_us=None)


def yes():
    return True


def call(sim, cpu_left=1800 * S, wall_left=1800 * S, permit=yes, **more):
    watcher = supervisor(sim, **more)
    return watcher.call(None, (1, (1,), ("a",), permit), cpu_left, wall_left), watcher


# ------------------------------------------------------------------------------ one call


def test_a_worker_that_returns_is_reported_with_its_answer_and_its_permits_are_asked_in_this_process():
    sim, asked = Sim([("ask",), ("spend", 1.0, 1.0), ("ask",), ("spend", 1.0, 1.0), ("return", 2)]), []

    def permit():
        asked.append(sim.now)
        return True

    found, watcher = call(sim, permit=permit)
    assert bare(found) == Supervised("returned", 2, True) and asked == [1000.0, 1001.0] and sim.groups[0].answers == [True, True]
    assert sim.groups[0].kills == 0
    assert watcher.records == [{"task": "CASH-01 guard test", "version": "0" * 40, "run_id": "run-1", "ended": "returned",
                                "cpu_us": 2 * S, "least_cpu_us": 2 * S, "wall_us": 2 * S, "group_gone": True}]


def test_a_refused_permit_is_sent_back_as_refused_and_anything_but_true_is_a_refusal():
    for said in (False, None, 1, "yes"):
        sim = Sim([("ask",), ("return", 0)])
        found, _ = call(sim, permit=lambda said=said: said)
        assert bare(found) == Supervised("returned", 0, True) and sim.groups[0].answers == [False]


@pytest.mark.parametrize("script, used, waited", [
    ([("ask",), ("spend", 1801.0, 1801.0), ("return", 1)], 1800, 1800),  # the first hand is dearer than all there is
    ([("spend", 5000.0, 5000.0)], 1800, 1800),  # never asks, runs on
    ([("ask",), ("spend", 0.5, 0.5), ("ask",), ("spend", 9999.0, 9999.0), ("return", 2)], 1800, 1800),  # a surge in the second hand
    ([("spend", 1.0, 5000.0)], 0.36, 1800),  # hardly any processor: the wall clock
    ([], 0, 1800),  # hangs
], ids=["first hand", "no permit", "surge", "wall", "hang"])
def test_a_group_at_either_limit_is_killed_there_and_reported_stopped(script, used, waited):
    sim = Sim(script)
    found, watcher = call(sim)
    group = sim.groups[0]
    assert bare(found) == Supervised("stopped", None, True) and group.kills == 1 and not group.alive
    assert watcher.records[0]["ended"] == "stopped" and watcher.records[0]["wall_us"] == waited * S
    assert group.cpu_us() == round(used * S) and sim.now == 1000.0 + waited  # not a microsecond later
    assert max(group.waits) <= 1_000_000  # never a wait longer than the tick


def test_what_is_left_is_what_the_guard_says_not_a_budget_of_the_supervisor_s_own():
    sim = Sim([("spend", 100.0, 100.0)])
    found, _ = call(sim, cpu_left=7 * S, wall_left=1800 * S)
    assert found.ended == "stopped" and sim.groups[0].cpu_us() == 7 * S
    sim = Sim([("spend", 1.0, 100.0)])
    found, _ = call(sim, cpu_left=1800 * S, wall_left=3 * S + 1)
    assert found.ended == "stopped" and sim.now == pytest.approx(1003.000001)
    sim = Sim(hand())
    found, _ = call(sim, cpu_left=0, wall_left=1800 * S)
    assert bare(found) == Supervised("stopped", None, True) and sim.groups[0].waits == [] and sim.groups[0].answers == []


def test_a_group_that_uses_processor_faster_than_the_clock_is_stopped_at_the_next_reading_and_shown_as_it_is():
    sim = Sim([("spend", 3600.0, 1800.0)])  # two cores' worth: the binding to one was not kept
    found, watcher = call(sim, tick_us=7 * S)
    assert bare(found) == Supervised("stopped", None, True) and watcher.records[0]["cpu_us"] > 1800 * S  # for the guard to fail


def test_a_child_that_outlives_the_kill_is_reported_as_not_gone():
    sim = Sim([("child", True), ("spend", 5000.0, 5000.0)])
    found, watcher = call(sim)
    assert bare(found) == Supervised("stopped", None, False) and sim.groups[0].kills == 1 and watcher.records[0]["group_gone"] is False


def test_a_worker_that_returns_and_leaves_a_child_is_not_a_return_and_the_child_is_killed():
    sim = Sim([("ask",), ("child", False), ("spend", 1.0, 1.0), ("return", 1)])
    found, _ = call(sim)
    assert bare(found) == Supervised("raised", None, True) and sim.groups[0].kills == 1
    sim = Sim([("ask",), ("child", True), ("return", 1)])
    assert bare(call(sim)[0]) == Supervised("raised", None, False)


def test_a_worker_that_raises_or_disappears_is_raised():
    for script in ([("ask",), ("raise",)], [("ask",), ("spend", 1.0, 1.0), ("vanish",)]):
        sim = Sim(script)
        found, watcher = call(sim)
        assert bare(found) == Supervised("raised", None, True) and watcher.records[0]["ended"] == "raised"


@pytest.mark.parametrize("how", ["blind", "odd event", "permit fails", "clock"])
def test_what_cannot_be_measured_or_understood_kills_the_group_and_is_not_dressed_up_as_an_answer(how):
    sim = Sim([("ask",), ("odd",)] if how == "odd event" else hand(), blind=how == "blind")
    watcher = supervisor(sim)

    def permit():
        if how == "permit fails":
            raise RuntimeError("MARK")
        if how == "clock":
            sim.now = float("nan")
        return True

    with pytest.raises((Unsupervisable, RuntimeError, ValueError)):
        watcher.call(None, (1, (1,), ("a",), permit), 1800 * S, 1800 * S)
    assert sim.groups[0].kills == 1 and watcher.records[0]["ended"] == "unknown"


@pytest.mark.parametrize("args, cpu_left, wall_left", [((), S, S), ((1, 2, 3, None), S, S), ((1, yes), -1, S), ((1, yes), S, 1.5),
                                                       ((1, yes), True, S)])
def test_a_call_that_is_not_one_starts_no_group(args, cpu_left, wall_left):
    sim = Sim(hand())
    with pytest.raises(Unsupervisable):
        supervisor(sim).call(None, args, cpu_left, wall_left)
    assert sim.groups == []


# ------------------------------------------------------------------------------- ready


def test_a_supervisor_is_ready_only_when_its_system_lacks_nothing():
    assert supervisor(Sim()).ready() is True and supervisor(Sim()).missing() == ()
    assert supervisor(None).missing() == ("system",) and supervisor(None).ready() is False
    for name in REQUIRED:
        watcher = supervisor(Sim(lacking=(name,)))
        assert watcher.missing() == (name,) and watcher.ready() is False
    for said in ([], None, ("gpu",), "one_core", lambda: 1 // 0):
        assert supervisor(Sim(lacking=said)).missing() == REQUIRED
    assert supervisor(Sim(), task="").missing() == ("labels",) and supervisor(Sim(), run_id=None).missing() == ("labels",)
    assert supervisor(Sim(), version="a\nb").ready() is False
    assert supervisor(Sim(), tick_us=0).missing() == ("tick",) and supervisor(Sim(), tick_us=1.5).ready() is False


# -------------------------------------------------------------- with the guard, end to end


@pytest.fixture
def book(tmp_path):
    made = TrialBook(str(tmp_path / "trials.db"))
    yield made
    made.close()


def trial(book, sim, trial_id="T1", budget=FULL, allowance=PLENTY, **more):
    watcher = supervisor(sim, **more)
    found = run_trial(book, trial_id, budget, ROLES, allowance, lambda *args: 0, supervisor=watcher, meter=sim.meter,
                      clock=sim.clock, cores=lambda: 1)
    return found, watcher


def test_three_hands_and_done_under_the_supervisor(book):
    sim = Sim(hand(), hand(), hand(), [("ask",), ("return", 0)])
    found, watcher = trial(book, sim, budget=Budget(1800, 3))
    assert [line["ended"] for line in watcher.records] == ["returned"] * 3
    assert found == Outcome("stopped", "hand_limit", 3, 3_000) and len(sim.groups) == 3
    sim = Sim(hand(), hand(), [("return", 0)])
    assert trial(book, sim, "T2")[0] == Outcome("completed", "completed", 2, 2_000)


def test_a_first_hand_over_the_budget_is_killed_at_the_limit_and_the_trial_stopped(book):
    sim = Sim([("ask",), ("spend", 1801.0, 1801.0), ("return", 1)])
    found, watcher = trial(book, sim)
    assert watcher.records[0]["ended"] == "stopped" and watcher.records[0]["cpu_us"] == 1800 * S
    assert found == Outcome("stopped", "cpu_limit", 0, 1_800_000) and len(sim.groups) == 1 and sim.groups[0].kills == 1
    assert book.trials() == [("T1", "stopped", "cpu_limit", 1800, 1000, 1000, 1_800_000)]


def test_a_surge_in_a_later_hand_and_a_step_that_stops_asking_end_the_same_way(book):
    sim = Sim(hand(), hand(), [("ask",), ("spend", 5000.0, 5000.0), ("return", 1)])
    assert trial(book, sim)[0] == Outcome("stopped", "cpu_limit", 2, 1_800_000) and len(sim.groups) == 3
    sim = Sim(hand(), [("spend", 5000.0, 5000.0)])
    assert trial(book, sim, "T2")[0] == Outcome("stopped", "cpu_limit", 1, 1_800_000) and len(sim.groups) == 2


def test_a_hang_is_ended_by_the_wall_clock(book):
    sim = Sim(hand(), [])
    assert trial(book, sim)[0] == Outcome("stopped", "wall_limit", 1, 1_800_000)


def test_a_child_that_does_not_exit_fails_the_trial_and_closes_the_book(book):
    sim = Sim([("ask",), ("child", True), ("spend", 5000.0, 5000.0)])
    assert trial(book, sim)[0] == Outcome("failed", "group_not_stopped", 0, 1_800_000) and book.charged() is None
    late = Sim(hand())
    assert trial(book, late, "T2")[0] == Outcome("refused", "quota_unknown") and late.groups == []


def test_a_group_that_cannot_be_measured_fails_the_trial_and_closes_the_book(book):
    sim = Sim(hand(), blind=True)
    assert trial(book, sim)[0] == Outcome("failed", "supervisor_failed", 0, 1_800_000) and sim.groups[0].kills == 1
    assert book.charged() is None


def test_a_group_that_ran_on_two_cores_is_a_failure_charged_what_it_used(book):
    sim = Sim([("ask",), ("spend", 3600.0, 1800.0), ("return", 1)])
    found, _ = trial(book, sim, tick_us=7 * S)
    assert found.status == "failed" and found.code == "cpu_overrun" and found.cpu_ms >= 1_800_000
    assert book.charged()[0] == found.cpu_ms > 1_800_000


def test_a_supervisor_that_lacks_anything_opens_no_trial(book):
    for lacking in (("one_core",), ("confirmed_kill",), ("no_network",), REQUIRED):
        sim = Sim(hand(), lacking=lacking)
        assert trial(book, sim)[0] == Outcome("refused", "supervisor_missing") and sim.groups == []
    watcher = supervisor(None)
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, lambda *args: 0, supervisor=watcher, meter=Sim().meter, clock=Sim().clock,
                      cores=lambda: 1)
    assert found == Outcome("refused", "supervisor_missing") and book.trials() == []


# ----------------------------- review 8129333948: what the group used, and every way out


def test_the_group_s_time_reaches_the_trial_s_account_though_the_guard_s_meter_never_shows_it(book):
    for meter, cpu_ms in ((lambda: (5.0, 2.0), 500), (None, 500)):
        sim = Sim([("spend", 0.5, 0.5), ("return", 0)])
        sim.shown = meter is None  # CASH-04C: a meter that never shows the group is one whose process did not wait for it
        watcher = supervisor(sim)
        found = run_trial(book, f"T{cpu_ms}{meter is None}", FULL, ROLES, PLENTY, lambda *args: 0, supervisor=watcher,
                          meter=meter or sim.meter, clock=sim.clock, cores=lambda: 1)
        assert watcher.records[0]["cpu_us"] == 500_000
        assert found == Outcome("completed", "completed", 0, cpu_ms)  # once, whether or not the meter shows it too
    assert book.charged() == (1000, 0)


class Faulty(Group):
    """A group whose `gone` or `cpu_us` misbehaves at a chosen call."""

    def __init__(self, sim, script, gone_at=None, cpu_at=None, cpu_says=None):
        super().__init__(sim, script)
        self.gone_at, self.cpu_at, self.cpu_says, self.gone_calls, self.cpu_calls = gone_at, cpu_at, cpu_says, 0, 0

    def gone(self):
        self.gone_calls += 1
        if self.gone_calls == self.gone_at or self.gone_at == "always":
            raise OSError("MARK-7")
        return super().gone()

    def cpu_us(self):
        self.cpu_calls += 1
        if self.cpu_at is not None and self.cpu_calls >= self.cpu_at:
            if isinstance(self.cpu_says, BaseException):
                raise self.cpu_says
            return self.cpu_says
        return super().cpu_us()


class FaultySim(Sim):
    def __init__(self, script, **faults):
        super().__init__(script)
        self.faults = faults

    def spawn(self, step, args):
        self.groups.append(Faulty(self, self.scripts.pop(0), **self.faults))
        return self.groups[-1]

    def meter(self):  # the guard's own look does not count as a question to the group
        return 5.0, 2.0 + sum(group.cpu for group in self.groups if Group.gone(group))


def test_a_first_question_whether_the_group_is_gone_that_fails_still_kills_it_and_leaves_its_line(book):
    sim = FaultySim([("ask",), ("child", False), ("return", 0)], gone_at=1)
    watcher = supervisor(sim)
    with pytest.raises(OSError):
        watcher.call(None, (1, (1,), ("a",), yes), 1800 * S, 1800 * S)
    group = sim.groups[0]
    assert group.kills == 1 and group.children == 0 and len(watcher.records) == 1
    assert watcher.records[0]["ended"] == "unknown" and watcher.records[0]["group_gone"] is True
    sim = FaultySim([("ask",), ("child", False), ("return", 0)], gone_at=1)
    assert trial(book, sim)[0] == Outcome("failed", "supervisor_failed", 0, 1_800_000) and book.charged() is None
    late = Sim(hand())
    assert trial(book, late, "T2")[0] == Outcome("refused", "quota_unknown") and late.groups == []


def test_a_group_that_can_never_be_asked_is_not_gone():
    sim = FaultySim([("spend", 5000.0, 5000.0)], gone_at="always")
    found, watcher = call(sim)
    assert bare(found) == Supervised("stopped", None, False) and sim.groups[0].kills == 1
    assert watcher.records[0]["group_gone"] is False


@pytest.mark.parametrize("says", [None, 0, 999_999, -1, 1.5, OSError("MARK-7")],
                         ids=["nothing", "zero", "less than before", "negative", "a fraction", "raises"])
def test_a_last_reading_that_is_none_or_less_than_an_earlier_one_is_not_a_completed_call(book, says):
    script = [("ask",), ("spend", 1.0, 1.0), ("ask",), ("return", 2)]
    # five readings in the loop - one a turn, and one more before each permit (CASH-04C) - then the last
    sim = FaultySim(script, cpu_at=6, cpu_says=says)
    watcher = supervisor(sim)
    with pytest.raises(Unsupervisable):
        watcher.call(None, (1, (1,), ("a",), yes), 1800 * S, 1800 * S)
    assert watcher.records == [{"task": "CASH-01 guard test", "version": "0" * 40, "run_id": "run-1", "ended": "unknown",
                                "cpu_us": None, "least_cpu_us": 1 * S, "wall_us": 1 * S, "group_gone": True}]
    sim = FaultySim(script, cpu_at=6, cpu_says=says)
    found, _ = trial(book, sim)
    assert found == Outcome("failed", "supervisor_failed", 0, 1_800_000) and book.charged() is None
    late = Sim(hand())
    assert trial(book, late, "T2")[0] == Outcome("refused", "quota_unknown") and late.groups == []


def test_a_reading_in_the_middle_that_goes_down_kills_the_group():
    sim = FaultySim([("ask",), ("spend", 2.0, 2.0), ("ask",), ("spend", 2.0, 2.0), ("return", 2)], cpu_at=5, cpu_says=5)
    watcher = supervisor(sim)
    with pytest.raises(Unsupervisable):
        watcher.call(None, (1, (1,), ("a",), yes), 1800 * S, 1800 * S)
    assert sim.groups[0].kills == 1 and watcher.records[0]["ended"] == "unknown" and watcher.records[0]["least_cpu_us"] == 1 * S


# ----------------------------------------------------------------- review 8129850690


class Clocked(Sim):
    """A system whose clock reads what it is told to, one after the other; the guard's clock is the real one."""

    def __init__(self, script, ticks):
        super().__init__(script)
        self.ticks = list(ticks)

    def clock_us(self):
        return self.ticks.pop(0) if self.ticks else round(self.now * S)


def test_a_supervisor_s_clock_that_steps_back_is_not_waited_on_again(book):
    sim = Clocked([("spend", 0.0, 3.0), ("return", 0)], [1000 * S, 1000 * S, 1001 * S, 1000 * S, 1003 * S])
    watcher = supervisor(sim)
    found = run_trial(book, "T1", Budget(2, 1000), ROLES, PLENTY, lambda *args: 0, supervisor=watcher, meter=sim.meter,
                      clock=sim.clock, cores=lambda: 1)
    group = sim.groups[0]
    assert len(group.waits) == 2 and group.kills == 1 and sim.now == 1002.0  # two waits, then the clock went back: no third
    assert found == Outcome("failed", "supervisor_failed", 0, 2_000) and book.charged() is None
    assert watcher.records[0]["ended"] == "unknown" and watcher.records[0]["group_gone"] is True
    late = Sim(hand())
    assert trial(book, late, "T2")[0] == Outcome("refused", "quota_unknown") and late.groups == []


@pytest.mark.parametrize("last", [None, 999 * S, -1, 1.5], ids=["nothing", "before the start", "negative", "a fraction"])
def test_a_last_clock_reading_that_is_none_is_not_a_completed_call(book, last):
    sim = Clocked([("return", 0)], [1000 * S, 1000 * S, last])
    watcher = supervisor(sim)
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, lambda *args: 0, supervisor=watcher, meter=sim.meter, clock=sim.clock,
                      cores=lambda: 1)
    assert found == Outcome("failed", "supervisor_failed", 0, 1_800_000) and book.charged() is None
    assert watcher.records[0]["wall_us"] is None and watcher.records[0]["ended"] == "unknown"


def test_a_group_that_runs_exactly_to_the_wall_limit_is_a_stop_at_the_limit(book):
    sim = Sim([("spend", 0.0, 5.0), ("return", 0)])
    found, watcher = trial(book, sim, budget=Budget(2, 1000))
    assert found == Outcome("stopped", "wall_limit", 0, 2_000) and sim.now == 1002.0 and watcher.records[0]["wall_us"] == 2 * S


# ----------------------------------------------------------------- review 8130388448


@pytest.mark.parametrize("spend, cpu_ms", [(0.5, 1_800_000), (2000.0, 2_000_000)], ids=["within the budget", "past the budget"])
def test_a_last_clock_reading_that_fails_keeps_the_group_s_time_that_was_read(book, spend, cpu_ms):
    sim = Clocked([("spend", spend, 0.5), ("return", 0)], [1000 * S, 1000 * S, None])
    watcher = supervisor(sim)
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, lambda *args: 0, supervisor=watcher, meter=lambda: (5.0, 2.0),
                      clock=sim.clock, cores=lambda: 1)
    line = watcher.records[0]
    assert (line["ended"], line["wall_us"], line["cpu_us"], line["least_cpu_us"]) == ("unknown", None, round(spend * S),
                                                                                    round(spend * S))
    assert found == Outcome("failed", "supervisor_failed", 0, cpu_ms) and book.charged() is None  # not less than it used


# ------------------------------------------------------------------ review 8203185368: the worker of a call that failed


class Collected(Faulty):
    """A group whose worker's time comes into the children's count when it is waited for, and not before."""

    collected = 0
    says = None

    def waited_us(self):
        self.asked = getattr(self, "asked", 0) + 1
        if isinstance(self.says, BaseException):
            raise self.says
        if self.says != "not yet" and not self.collected:
            self.collected += 1
        return round(self.cpu * S) if self.collected else 0


class CollectedSim(FaultySim):
    says = None

    def spawn(self, step, args):
        self.groups.append(Collected(self, self.scripts.pop(0), **self.faults))
        self.groups[-1].says = self.says
        return self.groups[-1]

    def meter(self):
        return 5.0, 2.0 + sum(group.cpu for group in self.groups if group.collected)


@pytest.mark.parametrize("says", [None, "not yet", OSError("MARK-9")])
@pytest.mark.parametrize("cpu_at", [2, 3, 4])
def test_a_call_that_failed_waits_for_its_worker_and_is_charged_no_more_for_it(book, cpu_at, says):
    sim = CollectedSim(hand(), cpu_at=cpu_at, cpu_says=OSError("MARK-8"))
    sim.says = says
    found, watcher = trial(book, sim)
    # All of the budget, as before, and the book closed: the worker's second in the children's count adds nothing to it.
    assert found == Outcome("failed", "supervisor_failed", 0, 1_800_000) and book.charged() is None
    assert sim.groups[0].collected == (says is None) and sim.groups[0].asked == 1 and len(watcher.records) == 1


def test_the_first_failure_is_the_one_given_on_whatever_the_wait_says():
    sim = CollectedSim(hand(), cpu_at=2, cpu_says=OSError("MARK-8"))
    sim.says = OSError("MARK-9")
    with pytest.raises(OSError, match="MARK-8"):
        call(sim)


# ------------------------------------------ review 8204409884: not waited for yet, nothing in common, no answer


class Late(CollectedSim):
    """The wait has its answer at the `late`-th asking; what a worker used `before` it was in its group is not the
    group's, and only that is known to be in both counts."""

    late, shared = 1, None

    def spawn(self, step, args):
        group = super().spawn(step, args)

        def waited_us():
            group.asked = getattr(group, "asked", 0) + 1
            if group.asked < self.late:
                return "not_yet"
            if isinstance(self.says, BaseException):
                raise self.says
            group.collected = 1
            return round(group.cpu * S) if self.shared is None else self.shared

        group.waited_us = waited_us
        return group


def after(late, **more):
    sim = Late(hand())
    sim.late = late
    for name, value in more.items():
        setattr(sim, name, value)
    return sim, call(sim)[0]


def test_a_wait_not_answered_yet_is_asked_again_before_the_call_is_settled_and_so_often_at_the_most():
    from training.group_supervisor import NOT_YET, WAITS

    for late in (1, 2, WAITS):
        sim, found = after(late)
        assert found.waited_us == found.cpu_us > 0 and sim.groups[0].asked == late and sim.groups[0].collected == 1
    sim, found = after(WAITS + 1)
    assert found.waited_us == NOT_YET and found.group_gone is True and sim.groups[0].asked == WAITS and not sim.groups[0].collected
    sim, found = after(2, shared=0)
    assert found.waited_us == 0 and type(found.waited_us) is int and sim.groups[0].asked == 2  # waited for: nothing in common
    sim, found = after(2, says=OSError("MARK-9"))
    assert found.waited_us == -1 and sim.groups[0].asked == 2  # no answer is no "not yet", and is not asked again


def test_a_worker_never_waited_for_leaves_the_trial_and_the_book_unknown(book):
    sim = Late(hand())
    sim.late = 10**9
    found, watcher = trial(book, sim)
    assert found == Outcome("failed", "usage_unknown", 0, 1_800_000) and book.charged() is None and len(watcher.records) == 1
