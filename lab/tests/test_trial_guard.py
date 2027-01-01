"""CASH-01 step 4: the guard round a training step, with made-up clocks and a callback that trains nothing.

Issue #1, comment 8126962273. No hand is played and nothing is trained here:
`Machine` is a processor meter and a wall clock that move only when the
callback says so.
"""

import json
import sqlite3

import pytest

from training.trial_guard import (
    _CALLS,
    CORES,
    CPU_LIMIT_SECONDS,
    HAND_LIMIT,
    Allowance,
    Budget,
    Outcome,
    Roles,
    Supervised,
    TrialBook,
    _OnRecord,
    bound_cores,
    call_lines,
    process_meter,
    run_trial,
)

FULL = Budget(1800, 1000)
PLENTY = Allowance(10 * 1800, 10 * 1000)
ROLES = Roles((1, 2, 3), (101, 102), ("station-a",), ("station-b", "pressure-b"))


class Killed(BaseException):
    """The made-up supervisor stopping the step in the middle of what it was doing."""


class Machine:
    """A meter, a clock and a supervisor. Each hand `step` trains costs `own` + `child` processor seconds and `wall` seconds.

    The step asks `permit()` before every hand, as the guard requires; `deaf`
    is a step that does not ask. `dear` maps a hand's number to a cost of its
    own, `burn` is processor time spent in the call that trains nothing more.
    As a supervisor it stops the step the moment either limit it was given
    is used up - unless `hard` is False - and says the group is gone unless
    `gone` is False; `answer`, if given, is said instead of the truth.
    """

    def __init__(self, own=1.0, child=0.0, wall=None, stop_after=None, fail_at=None, claim=None, deaf=False, dear=None, burn=0.0,
                 hard=True, gone=True, is_ready=True, answer=None):
        self.own_used, self.child_used, self.now = 5.0, 2.0, 1000.0  # already used before the trial: not the trial's
        self.own, self.child, self.wall = own, child, own + child if wall is None else wall
        self.stop_after, self.fail_at, self.claim, self.deaf, self.dear, self.burn = stop_after, fail_at, claim, deaf, dear or {}, burn
        self.hard, self.gone, self.is_ready, self.answer = hard, gone, is_ready, answer
        self.calls, self.trained, self.permits, self.limits, self.stops = [], 0, [], [], None

    def meter(self):
        return self.own_used, self.child_used

    def clock(self):
        return self.now

    def ready(self):
        return self.is_ready() if callable(self.is_ready) else self.is_ready

    def call(self, step, args, cpu_left, wall_left):
        self.limits.append((cpu_left, wall_left))
        if self.hard:
            self.stops = (self.own_used + self.child_used + cpu_left / 1e6, self.now + wall_left / 1e6)
        try:
            value = step(*args)
        except Killed:
            return Supervised("stopped", None, self.gone)
        except Exception:  # noqa: BLE001
            return Supervised("raised", None, self.gone)
        finally:
            self.stops = None
        return self.answer(value) if self.answer else Supervised("returned", value, self.gone)

    def spend(self, own, child=0.0, wall=None):
        wall = own + child if wall is None else wall
        part = 1.0
        if self.stops:
            cpu_room, wall_room = self.stops[0] - self.own_used - self.child_used, self.stops[1] - self.now
            if own + child > cpu_room:
                part = min(part, cpu_room / (own + child))
            if wall > wall_room:
                part = min(part, wall_room / wall)
        self.own_used += own * part
        self.child_used += child * part
        self.now += wall * part
        if part < 1.0:
            raise Killed

    def step(self, request, seeds, opponents, permit):
        self.calls.append((request, seeds, opponents))
        self.permits.append(permit)
        done = 0
        while done < request:
            if self.stop_after is not None and self.trained >= self.stop_after:
                self.spend(self.burn)
                break
            if not self.deaf and not permit():
                break
            own = self.dear.get(self.trained + 1, self.own)
            self.spend(own, self.child, self.wall if own == self.own else own)
            if self.fail_at is not None and len(self.calls) == self.fail_at:
                raise RuntimeError("MARK-7 As Kd 987654")
            self.trained += 1
            done += 1
        return done if self.claim is None else self.claim


@pytest.fixture
def book(tmp_path):
    made = TrialBook(str(tmp_path / "trials.db"))
    yield made
    made.close()


def go(book, machine, trial_id="T1", budget=FULL, roles=ROLES, allowance=PLENTY, **more):
    more.setdefault("cores", lambda: 1)
    more.setdefault("supervisor", machine)
    return run_trial(book, trial_id, budget, roles, allowance, machine.step, meter=machine.meter, clock=machine.clock, **more)


def test_the_limits_are_one_core_thirty_minutes_and_a_thousand_hands():
    assert (CORES, CPU_LIMIT_SECONDS, HAND_LIMIT) == (1, 1800, 1000)


# ------------------------------------------------------------------ whichever comes first


def test_a_thousand_hands_come_first_and_the_callback_is_not_asked_for_one_more(book):
    machine = Machine(own=1.0)
    assert go(book, machine) == Outcome("stopped", "hand_limit", 1000, 1_000_000)
    assert len(machine.calls) == 1000 and book.trials() == [("T1", "stopped", "hand_limit", 1800, 1000, 1000, 1_000_000)]


def test_thirty_minutes_of_processor_come_first(book):
    machine = Machine(own=2.0)
    assert go(book, machine) == Outcome("stopped", "cpu_limit", 900, 1_800_000) and len(machine.calls) == 900


def test_the_processor_of_the_children_is_added_to_the_parent_s(book):
    machine = Machine(own=0.5, child=1.5, wall=0.5)  # the parent alone would reach neither limit
    assert go(book, machine) == Outcome("stopped", "cpu_limit", 900, 1_800_000)
    alone = Machine(own=0.5, child=0.0, wall=0.5)
    assert go(book, alone, "T2") == Outcome("stopped", "hand_limit", 1000, 500_000)


def test_thirty_minutes_by_the_wall_clock_stop_a_trial_that_uses_little_processor(book):
    machine = Machine(own=0.1, wall=3.0)
    assert go(book, machine) == Outcome("stopped", "wall_limit", 600, 60_000)


def test_what_the_process_had_used_before_the_trial_is_not_the_trial_s(book):
    machine = Machine(own=1.0, stop_after=10)
    assert go(book, machine) == Outcome("completed", "completed", 10, 10_000) and len(machine.calls) == 11


def test_a_smaller_budget_is_kept_and_a_larger_one_is_refused(book):
    assert go(book, Machine(), "small", Budget(60, 1000)) == Outcome("stopped", "cpu_limit", 60, 60_000)
    assert go(book, Machine(own=0.001), "few", Budget(1800, 7)) == Outcome("stopped", "hand_limit", 7, 7)
    for n, budget in enumerate((Budget(1801, 1000), Budget(1800, 1001), Budget(1800, 1000, 2), Budget(10**9, 10**9))):
        machine = Machine()
        assert go(book, machine, f"big{n}", budget) == Outcome("refused", "over_limit") and machine.calls == []
    assert [row[0] for row in book.trials()] == ["small", "few"]


def test_hands_are_asked_for_a_chunk_at_a_time_and_never_more_than_are_left(book):
    machine = Machine(own=0.01)
    assert go(book, machine, budget=Budget(1800, 25), chunk=10) == Outcome("stopped", "hand_limit", 25, 250)
    assert [call[0] for call in machine.calls] == [10, 10, 5]


# ------------------------------------- review 8128229048: the limits hold inside a call, not between calls


def test_a_whole_budget_asked_for_in_one_call_is_stopped_inside_it_at_thirty_minutes(book):
    machine = Machine(own=2.0)
    assert go(book, machine, chunk=1000) == Outcome("stopped", "cpu_limit", 900, 1_800_000)
    assert [call[0] for call in machine.calls] == [1000] and machine.trained == 900
    assert book.trials() == [("T1", "stopped", "cpu_limit", 1800, 1000, 900, 1_800_000)]


def test_a_chunk_does_not_run_over_a_small_budget(book):
    machine = Machine(own=1.0)
    assert go(book, machine, budget=Budget(95, 1000), chunk=10) == Outcome("stopped", "cpu_limit", 95, 95_000)
    assert go(book, Machine(own=2.0), "odd", Budget(95, 1000), chunk=10) == Outcome("stopped", "cpu_limit", 47, 94_000)


def test_the_wall_clock_stops_a_large_chunk_inside_the_call_too(book):
    machine = Machine(own=0.1, wall=3.0)
    assert go(book, machine, chunk=1000) == Outcome("stopped", "wall_limit", 600, 60_000) and len(machine.calls) == 1


def test_the_hands_of_the_budget_are_all_the_permits_there_are(book):
    machine = Machine(own=0.01)
    assert go(book, machine, budget=Budget(1800, 25), chunk=1000) == Outcome("stopped", "hand_limit", 25, 250)
    assert [call[0] for call in machine.calls] == [25]


def test_a_step_that_does_not_ask_before_each_hand_is_a_failure_charged_all_it_used_and_no_less_than_the_budget(book):
    machine = Machine(own=2.0, deaf=True, hard=False)  # and a supervisor that lets it run on
    assert go(book, machine, chunk=1000) == Outcome("failed", "step_overran", 0, 2_000_000)  # 2000 seconds were measured
    assert book.charged() == (2_000_000, 1000) and len(machine.calls) == 1
    small = Machine(own=0.5, deaf=True)
    assert go(book, small, "T2", chunk=10) == Outcome("failed", "step_overran", 0, 1_800_000)  # five measured: the budget


def test_asked_for_one_and_claiming_two_after_two_thousand_seconds_is_charged_two_thousand(book):
    machine = Machine(own=2000.0, claim=2, hard=False)
    assert go(book, machine) == Outcome("failed", "step_overran", 0, 2_000_000)
    assert book.trials() == [("T1", "failed", "step_overran", 1800, 1000, 1000, 2_000_000)]


def test_a_last_call_that_trains_nothing_and_leaves_the_trial_over_its_time_is_not_a_completed_trial(book):
    machine = Machine(own=1.0, stop_after=3, burn=1997.0, hard=False)
    found = go(book, machine)
    assert found == Outcome("failed", "cpu_overrun", 3, 2_000_000) and book.charged() == (2_000_000, 3)
    slow = Machine(own=0.0, wall=0.0, stop_after=0, hard=False)
    slow.spend = lambda own, child=0.0, wall=None: setattr(slow, "now", slow.now + 2000.0)
    assert go(book, slow, "T2") == Outcome("failed", "wall_overrun", 0, 0)


def test_a_hand_dearer_than_any_before_it_that_takes_the_trial_over_is_a_failure_booked_as_measured(book):
    machine = Machine(own=1.0, dear={900: 1000.0}, hard=False)  # nobody stops it: 899 at 1 and one at 1000
    assert go(book, machine, chunk=1000) == Outcome("failed", "cpu_overrun", 900, 1_899_000)
    assert book.charged() == (1_899_000, 900)


def test_after_a_dear_hand_the_guard_stops_as_soon_as_another_like_it_would_not_fit(book):
    machine = Machine(own=1.0, dear={2: 1000.0})
    assert go(book, machine, chunk=1000) == Outcome("stopped", "cpu_limit", 2, 1_001_000)  # 1001 + 1000 would be over


# ----------------------------------------- review of f0d9629: what went by before the first call is off what is left


@pytest.mark.parametrize("waited, hands", [(0, 1000), (1000, 800), (1799, 1), (1800, 0), (1801, 0)])
@pytest.mark.parametrize("chunk", [1, 1000])
def test_the_time_before_the_first_call_is_taken_off_once_and_is_no_hand_s(book, waited, hands, chunk):
    """The start is where the caller says it is. It was off twice: a wait was taken for the dearest hand so far as well."""
    machine = Machine(own=0.001, wall=1.0)
    first, given = [machine.now - waited], []
    call = machine.call
    machine.call = lambda step, args, cpu_left, wall_left: (given.append((wall_left, machine.now)), call(step, args, cpu_left, wall_left))[1]
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, supervisor=machine, cores=lambda: 1, chunk=chunk,
                      meter=machine.meter, clock=lambda: first.pop() if first else machine.now)
    assert machine.trained == hands and found.code == ("hand_limit" if hands == 1000 else "wall_overrun" if waited == 1801 else "wall_limit")
    assert [left for left, _ in given[:1]] == ([(1800 - waited) * 1_000_000] if hands else [])


@pytest.mark.parametrize("waited, hands, code", [(1700, 100, "wall_limit"), (1800, 0, "wall_limit"), (1801, 0, "wall_overrun")])
def test_what_is_asked_before_a_call_is_off_what_it_is_given(book, waited, hands, code):
    machine, asked = Machine(own=0.001, wall=1.0), []

    def held():
        if not asked:
            machine.now += waited
        asked.append(None)

    assert go(book, machine, held=held).code == code and machine.trained == hands
    assert machine.limits[:1] == ([(1_800_000_000, (1800 - waited) * 1_000_000)] if hands else [])


@pytest.mark.parametrize("chunk", [1, 10])
@pytest.mark.parametrize("waited, hands", [(1794, 4), (1796, 4), (1796.000001, 3), (1797, 3)])
def test_what_is_asked_before_a_permit_is_off_what_the_hand_is_given(book, chunk, waited, hands):
    """Three hands of a second each; then the asking takes so long before the fourth, and it is one more only while that fits.
    (The supervisor stops nobody here: it would hide a permit given too late.)"""
    machine, done = Machine(own=0.001, wall=1.0, hard=False), []

    def held():
        if machine.trained == 3 and machine.calls and not done and (chunk == 10 or len(machine.calls) == 4):
            done.append(None)
            machine.now += waited

    found = go(book, machine, held=held, chunk=chunk)
    assert done and found.code == "wall_limit" and machine.trained == hands


@pytest.mark.parametrize("waited, late", [(1799, False), (1800, True), (1861, True)])
@pytest.mark.parametrize("chunk", [1, 4])
@pytest.mark.parametrize("nth", range(1, 9))
def test_whichever_asking_the_time_goes_in_nothing_is_begun_or_given_leave_for_after_it(book, nth, chunk, waited, late):
    """The clock is the last that is looked at: before a call, and before a hand. Not one more, and no call either.
    (The supervisor stops nobody here. A hand takes no time to speak of.)"""
    machine, asked, moments = Machine(own=0.0, wall=0.0, hard=False, stop_after=4), [], []
    began = machine.now

    def held():
        asked.append(None)
        if len(asked) == nth:
            machine.now += waited

    call, spend = machine.call, machine.spend
    machine.call = lambda step, args, cpu_left, wall_left: (moments.append(machine.now), call(step, args, cpu_left, wall_left))[1]
    machine.spend = lambda *given: (moments.append(machine.now), spend(*given))[1]
    found = go(book, machine, held=held, chunk=chunk)
    assert all(when - began < 1800 for when in moments) and (not late or len(asked) < nth or found.code in ("wall_limit", "wall_overrun"))
    assert late or found.status == "completed" or found.code == "wall_limit"  # (another stretch as dear would not fit)


@pytest.mark.parametrize("chunk", [1, 3])
def test_what_changes_at_whatever_reading_gets_no_hand(book, chunk):
    """The clock comes last of what is read, and after it only `bound` is asked, which is in memory (review of c274492: what
    changed at that very look had one hand more)."""
    seen, codes = {}, set()
    for of in ("meter", "clock"):
        for nth in range(1, 14):
            machine, state = Machine(own=0.001), {"read": 0, "stands": True, "at": None}
            real = getattr(machine, of)

            def reader(state=state, real=real, nth=nth, machine=machine):
                state["read"] += 1
                if state["read"] == nth:
                    state["stands"], state["at"] = False, machine.trained
                return real()

            setattr(machine, of, reader)
            found = go(book, machine, f"{of}-{nth}", Budget(10, 9), chunk=chunk, held=lambda state=state: None if state["stands"] else "another's",
                       bound=lambda state=state: None if state["stands"] else "another's")
            assert state["at"] is not None
            seen.setdefault(of, set()).add(machine.trained - state["at"])
            codes.add((found.status, found.code))
    assert seen == {"meter": {0}, "clock": {0}} and codes <= {("failed", "not_held"), ("completed", "completed")}
    # (completed: what was another's only after the last hand is for whoever builds on it to find)


@pytest.mark.parametrize("nth", [1, 2, 3, 4, 5, 6])
@pytest.mark.parametrize("said", ["another's", "raises"])
def test_what_did_not_stand_once_does_not_again(book, nth, said):
    """`bound` is asked last before every hand; what it said once, or could not be asked, is the end of the trial."""
    machine, asked = Machine(), []

    def bound():
        asked.append(machine.trained)
        if len(asked) == nth and said == "raises":
            raise ValueError("not to be asked")
        return "another's" if len(asked) == nth else None

    found = go(book, machine, budget=Budget(10, 9), bound=bound)
    assert (found.status, found.code, len(asked)) == ("failed", "not_held", nth) and machine.trained == asked[-1]


def told_what(machine, act):
    """`machine`, as a supervisor that lets no hand go but calls `act(permit)` in the place of it."""
    machine.call = lambda step, args, cpu_left, wall_left: act(args[3]) or Supervised("raised", None, True, 0)


@pytest.mark.parametrize("late, stands, code", [(True, True, ("stopped", "wall_limit")), (False, True, ("failed", "not_held")), (True, False, ("failed", "not_held"))])
def test_a_call_no_group_was_made_for_is_ended_by_what_kept_it(book, late, stands, code):
    machine, called = Machine(), []
    told_what(machine, lambda permit: (called.append(None), permit.unbegun(late))[1])
    found = go(book, machine, budget=Budget(10, 9), bound=lambda: None if stands or not called else "another's")
    assert (found.status, found.code, found.hands) == (*code, 0)


@pytest.mark.parametrize("on", [0, 1, 250_000])
def test_what_is_left_is_said_from_the_clock_read_after_the_other_s(book, on):
    """`mark` is called between two looks at the clock: what goes by there is off what is left."""
    machine, told = Machine(), []
    began = machine.now

    def act(permit):
        told.append(permit.left(lambda: setattr(machine, "now", machine.now + on / 1_000_000)))

    told_what(machine, act)
    go(book, machine, budget=Budget(10, 9))
    assert began == machine.now - on / 1_000_000 and told == [(10_000_000, 10_000_000 - on)]


def asks_what_is_left(machine, before=lambda: None):
    """`machine`, as a supervisor that makes its call ready first and then asks the guard what is left: (what it was told)."""
    call, told = machine.call, []

    def called(step, args, cpu_left, wall_left):
        before()
        told.append(args[3].left())
        return Supervised("raised", None, True, 0) if told[-1] is None else call(step, args, *told[-1])

    machine.call = called
    return told


@pytest.mark.parametrize("own, wall, left", [(0, 0, (1_800_000_000, 1_800_000_000)), (600, 0, (1_200_000_000, 1_800_000_000)),
                                             (0, 600, (1_800_000_000, 1_200_000_000)), (900, 900, (900_000_000, 900_000_000))])
def test_what_is_used_to_make_a_call_ready_is_off_what_is_left_of_both(book, own, wall, left):
    machine = Machine(own=0.001)

    def ready():
        machine.own_used, machine.now = machine.own_used + own, machine.now + wall

    told = asks_what_is_left(machine, ready)
    go(book, machine, budget=Budget(1800, 3), chunk=3)
    assert told == [left] == machine.limits


@pytest.mark.parametrize("own, wall, ended", [(1799, 1799, ("stopped", "cpu_limit")), (0, 1800, ("stopped", "wall_limit")), (1800, 0, ("stopped", "cpu_limit")),
                                              (0, 1801, ("failed", "wall_overrun")), (1801, 0, ("failed", "cpu_overrun"))])
def test_a_call_with_nothing_left_for_it_is_ended_by_that_limit_and_no_step_has_failed(book, own, wall, ended):
    machine = Machine(own=0.001)

    def ready():
        machine.own_used, machine.now = machine.own_used + own, machine.now + wall

    told = asks_what_is_left(machine, ready)
    found = go(book, machine)
    assert told == [None] and machine.calls == [] and (found.status, found.code) == ended and found.hands == 0


def test_nor_when_what_it_is_held_to_does_not_stand_any_more(book):
    machine, state = Machine(), {"stands": True}
    told = asks_what_is_left(machine, lambda: state.update(stands=False))
    found = go(book, machine, held=lambda: None if state["stands"] else "another's")
    assert told == [None] and machine.calls == [] and (found.status, found.code, found.hands) == ("failed", "not_held", 0)


def test_what_is_left_is_told_in_its_own_call_and_in_no_other(book):
    machine, kept, told = Machine(own=1.0), [], []
    call = machine.call
    machine.call = lambda step, args, *left: (kept.append(args[3]), told.append([one.left() for one in kept]), call(step, args, *left))[2]
    found = go(book, machine, budget=Budget(10, 3))
    assert (found.code, machine.trained, len(kept)) == ("hand_limit", 3, 3) and [one.left() for one in kept] == [None] * 3
    assert told == [[(10_000_000, 10_000_000)], [None, (9_000_000, 9_000_000)], [None, None, (8_000_000, 8_000_000)]]


@pytest.mark.parametrize("chunk", [1, 100])
def test_the_processor_s_time_before_the_first_call_is_no_hand_s_either(book, chunk):
    """1000 s used from the caller's start on: 800 are left, and hands of one second fill them."""
    machine = Machine(own=1.0)
    machine.own_used += 1000
    first = [(machine.own_used - 1000, machine.child_used)]
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, supervisor=machine, cores=lambda: 1, chunk=chunk, clock=machine.clock,
                      meter=lambda: first.pop() if first else machine.meter())
    assert (found.code, machine.trained, machine.limits[0][0]) == ("cpu_limit", 800, 800_000_000)


@pytest.mark.parametrize("answer, leave", [(True, True), (False, False), (None, False), (1, False)])
def test_what_the_one_who_hands_a_call_on_asks_goes_before_the_clock_too(book, answer, leave):
    machine, given = Machine(own=0.0), []

    def step(request, seeds, opponents, permit):
        given.append(permit(also=lambda: answer))
        given.append(permit(also=lambda: setattr(machine, "now", machine.now + 1800) or True))  # ... and its time is seen
        return sum(given)

    run_trial(book, "T1", Budget(1800, 5), ROLES, PLENTY, step, supervisor=machine, cores=lambda: 1, chunk=5, meter=machine.meter, clock=machine.clock)
    assert given == [leave, False]


@pytest.mark.parametrize("shows", [-1.0, None])
def test_a_clock_that_goes_back_as_the_call_is_about_to_be_made_begins_none(book, shows):
    machine, asked = Machine(), []
    real = machine.clock
    machine.clock = lambda: real() if not asked else None if shows is None else real() + shows
    found = go(book, machine, held=lambda: asked.append(None))
    assert (found.status, found.code) == ("failed", "meter_failed") and machine.calls == []


# --------------------------- review 8128712270: the hard stop is the supervisor's, and it ends the trial


def test_a_first_hand_dearer_than_the_whole_budget_is_stopped_at_the_limit_and_not_trained(book):
    machine = Machine(own=1801.0)
    assert go(book, machine) == Outcome("stopped", "cpu_limit", 0, 1_800_000)
    assert machine.trained == 0 and len(machine.calls) == 1 and machine.limits == [(1_800_000_000, 1_800_000_000)]
    assert book.trials() == [("T1", "stopped", "cpu_limit", 1800, 1000, 1000, 1_800_000)]  # its hands booked in full


def test_a_hand_that_surges_in_the_middle_of_a_run_is_stopped_at_the_limit(book):
    machine = Machine(own=1.0, dear={900: 1000.0})
    assert go(book, machine) == Outcome("stopped", "cpu_limit", 899, 1_800_000)
    assert machine.trained == 899 and len(machine.calls) == 900  # stopped in the 900th, and no 901st call
    assert machine.limits[-1] == (901_000_000, 901_000_000)  # what was left of each when that call began
    whole = Machine(own=1.0, dear={900: 1000.0})
    assert go(book, whole, "T2", chunk=1000) == Outcome("stopped", "cpu_limit", 0, 1_800_000) and whole.trained == 899


def test_a_step_that_stops_asking_and_runs_on_is_stopped_at_the_limit(book):
    machine = Machine(own=2.0, deaf=True)
    assert go(book, machine, chunk=1000) == Outcome("stopped", "cpu_limit", 0, 1_800_000)
    assert machine.trained == 900 and len(machine.calls) == 1 and book.charged() == (1_800_000, 1000)  # stopped in the 901st
    idle = Machine(own=1.0, stop_after=3, burn=1997.0)  # trains three hands, then burns without asking
    assert go(book, idle, "T2", allowance=Allowance(3600, 2000)) == Outcome("stopped", "cpu_limit", 3, 1_800_000)


def test_the_wall_clock_s_hard_stop_ends_the_trial_as_well(book):
    machine = Machine(own=0.001, wall=1801.0)
    assert go(book, machine) == Outcome("stopped", "wall_limit", 0, 1_800_000) and machine.trained == 0


def test_after_a_stop_nothing_more_is_asked_and_the_trial_is_not_completed(book):
    machine = Machine(own=1801.0)
    found = go(book, machine)
    assert found.status == "stopped" and len(machine.calls) == 1 and all(permit() is False for permit in machine.permits)


def test_a_group_not_known_to_have_exited_fails_the_trial_and_stops_the_book(book):
    machine = Machine(own=1801.0, gone=False)  # stopped, but a child may still be running
    assert go(book, machine) == Outcome("failed", "group_not_stopped", 0, 1_800_000)
    assert book.trials() == [("T1", "unknown", "group_not_stopped", 1800, 1000, 1000, 1_800_000)] and book.charged() is None
    quiet = Machine(own=1.0, stop_after=2, gone=False)  # the call returned, and left something behind
    late = Machine()
    for n, next_one in enumerate((quiet, late)):
        assert go(book, next_one, f"N{n}") == Outcome("refused", "quota_unknown") and next_one.calls == []
    assert len(book.trials()) == 1


def test_a_step_that_returns_with_its_group_still_there_is_not_a_completed_trial(book):
    machine = Machine(own=1.0, stop_after=2, gone=False)
    assert go(book, machine) == Outcome("failed", "group_not_stopped", 0, 1_800_000) and len(machine.calls) == 1


@pytest.mark.parametrize("supervisor", [None, object(), Machine(is_ready=False), Machine(is_ready=1), Machine(is_ready=None),
                                        Machine(is_ready=lambda: 1 // 0)], ids=["none", "no call", "not ready", "one", "nothing", "fails"])
def test_without_a_supervisor_that_says_it_is_ready_no_trial_is_opened(book, supervisor):
    machine = Machine()
    assert go(book, machine, supervisor=supervisor) == Outcome("refused", "supervisor_missing")
    assert machine.calls == [] and book.trials() == []


@pytest.mark.parametrize("answer", [
    lambda value: None, lambda value: ("returned", value, True), lambda value: Supervised("finished", value, True),
    lambda value: Supervised("returned", value, 1), lambda value: Supervised("returned", value, None), lambda value: 1 // 0,
], ids=["nothing", "a tuple", "an ending of its own", "gone as 1", "gone as nothing", "fails"])
def test_a_supervisor_whose_answer_is_not_one_fails_the_trial_and_stops_the_book(book, answer):
    machine = Machine(answer=answer)
    found = go(book, machine)
    if getattr(found, "code", None) == "group_not_stopped":  # `gone` given as nothing: not known to be gone
        assert found == Outcome("failed", "group_not_stopped", 0, 1_800_000)
    else:
        assert found == Outcome("failed", "supervisor_failed", 0, 1_800_000)
    assert len(machine.calls) == 1 and book.charged() is None and go(book, Machine(), "T2") == Outcome("refused", "quota_unknown")


def test_a_stop_at_no_limit_is_a_failure_charged_in_full(book):
    machine = Machine(answer=lambda value: Supervised("stopped", None, True))
    assert go(book, machine) == Outcome("failed", "supervisor_stopped", 0, 1_800_000) and book.charged() == (1_800_000, 1000)


def test_the_permit_of_one_call_is_refused_in_the_next(book):
    machine, kept, said = Machine(), [], []

    def keeping(request, seeds, opponents, permit):
        kept.append(permit)
        if len(kept) == 2:
            said.append(kept[0]())  # the first call's permit, used in the second call
        said.append(permit())
        machine.spend(1.0)
        return 1

    found = run_trial(book, "T1", Budget(1800, 2), ROLES, PLENTY, keeping, meter=machine.meter, clock=machine.clock,
                      cores=lambda: 1, supervisor=machine)
    assert said == [True, False, True] and found == Outcome("stopped", "hand_limit", 2, 2_000)
    assert [permit() for permit in kept] == [False, False]


# ------------------------------------ review 8128712270: what a book already holds is not handed back


def test_a_book_kept_by_the_first_version_still_charges_its_unmeasured_failure_in_full(tmp_path):
    path = str(tmp_path / "old.db")
    book = TrialBook(path)
    book._db.execute("INSERT INTO trial VALUES ('old', 'failed', 'step_overran', 1800, 1000, 0, -1)")  # as c6b6694 wrote it
    book.close()
    book = TrialBook(path)
    before = book.trials()
    assert book.charged() == (1_800_000, 1000)
    machine = Machine()
    assert go(book, machine, "new", allowance=Allowance(1800, 1000)) == Outcome("refused", "allowance_exhausted")
    assert machine.calls == [] and book.trials() == before
    assert go(book, Machine(stop_after=1), "next", allowance=Allowance(3600, 2000)).status == "completed"
    book.close()


@pytest.mark.parametrize("row", [("x", "failed", "bad_step", 1800, 1000, -5, 10), ("x", "failed", "bad_step", 1800, 1000, 0, 1.5),
                                 ("x", "stopped", "cpu_limit", 1800, 1000, None, 5)], ids=["hands below zero", "a float", "no hands"])
def test_a_row_whose_use_is_no_whole_number_counts_for_its_whole_budget(book, row):
    book._db.execute("DROP TABLE trial")
    book._db.execute("CREATE TABLE trial (trial_id, state, code, budget_cpu_seconds, budget_hands, hands, cpu_ms)")
    book._db.execute("INSERT INTO trial VALUES (?, ?, ?, ?, ?, ?, ?)", row)
    cpu, hands = book.charged()
    assert cpu >= 1_800_000 and hands >= 1000


# ---------------------------- review 8129000724: an open trial, and what is read on the way out


def test_a_trial_left_open_by_a_crash_lets_no_other_start_however_large_the_allowance(tmp_path):
    path = str(tmp_path / "trials.db")
    book, machine = TrialBook(path), Machine()

    def crashing(request, seeds, opponents, permit):
        assert permit() is True
        raise KeyboardInterrupt  # the process goes down with a hand in progress

    with pytest.raises(KeyboardInterrupt):
        run_trial(book, "A", FULL, ROLES, Allowance(3600, 2000), crashing, meter=machine.meter, clock=machine.clock,
                  cores=lambda: 1, supervisor=machine)
    book.close()
    book = TrialBook(path)  # the next process: whether A's processes are gone is not known
    before = book.trials()
    assert before == [("A", "open", "open", 1800, 1000, 0, 0)] and book.charged() == (1_800_000, 1000)
    for trial_id, code in (("B", "trial_open"), ("A", "trial_exists")):
        for allowance in (Allowance(3600, 2000), Allowance(10**9, 10**9)):
            late = Machine(stop_after=1)
            assert go(book, late, trial_id, allowance=allowance) == Outcome("refused", code) and late.calls == []
    assert book.trials() == before
    book.close()


def test_a_reading_that_failed_at_the_permit_does_not_hide_what_the_step_used_after_it(book):
    machine, state = Machine(hard=False), {"asked": False}

    def step(request, seeds, opponents, permit):
        state["asked"] = True
        assert permit() is False  # the clock gave nothing: refused
        state["asked"] = False
        machine.own_used += 2000.0
        return 0

    def clock():
        return None if state["asked"] else machine.now

    found = run_trial(book, "T1", FULL, ROLES, PLENTY, step, meter=machine.meter, clock=clock, cores=lambda: 1,
                      supervisor=machine)
    assert found == Outcome("failed", "meter_failed", 0, 2_000_000) and book.charged() == (2_000_000, 1000)


@pytest.mark.parametrize("own, wall, wanted", [
    (1801.0, 0.0, Outcome("failed", "cpu_overrun", 0, 1_801_000)), (0.0, 1801.0, Outcome("failed", "wall_overrun", 0, 1_800_000)),
    (1800.0, 0.0, Outcome("stopped", "cpu_limit", 0, 1_800_000)), (0.0, 1800.0, Outcome("stopped", "wall_limit", 0, 1_800_000)),
    (1800.000001, 0.0, Outcome("failed", "cpu_overrun", 0, 1_800_001)),
], ids=["cpu 1801", "wall 1801", "cpu 1800", "wall 1800", "cpu a microsecond over"])
def test_a_supervisor_that_says_stopped_past_the_limit_has_not_kept_it(book, own, wall, wanted):
    machine = Machine(hard=False, answer=lambda value: Supervised("stopped", None, True))

    def step(request, seeds, opponents, permit):
        machine.own_used += own
        machine.now += wall
        return 0

    found = run_trial(book, "T1", FULL, ROLES, PLENTY, step, meter=machine.meter, clock=machine.clock, cores=lambda: 1,
                      supervisor=machine)
    assert found == wanted and book.charged() == (wanted.cpu_ms, 1000)


# ------------------------------- review 8129333948: what the group used, and a count that goes down


def test_a_children_count_that_goes_down_on_the_way_out_keeps_the_rise_of_the_other_and_stops_the_book(tmp_path):
    path = str(tmp_path / "trials.db")
    book = TrialBook(path)
    machine, state = Machine(stop_after=0, burn=2000, hard=False), {"out": False}

    def step(request, seeds, opponents, permit):
        found = machine.step(request, seeds, opponents, permit)
        state["out"] = True
        return found

    def meter():
        return (machine.own_used, 1.0) if state["out"] else machine.meter()  # children: 2 -> 1; own: 5 -> 2005

    found = run_trial(book, "A", FULL, ROLES, Allowance(3600, 2000), step, meter=meter, clock=machine.clock, cores=lambda: 1,
                      supervisor=machine)
    assert found == Outcome("failed", "usage_unknown", 0, 2_000_000)
    assert book.trials() == [("A", "unknown", "usage_unknown", 1800, 1000, 1000, 2_000_000)] and book.charged() is None
    book.close()
    book = TrialBook(path)
    late = Machine()
    assert go(book, late, "B", allowance=Allowance(3600, 2000)) == Outcome("refused", "quota_unknown") and late.calls == []
    book.close()


@pytest.mark.parametrize("out, least", [
    ((2005.0, None), 2_000_000), ((None, 2002.0), 2_000_000), ((2005.0, float("nan")), 2_000_000),
    ((float("inf"), 2002.0), 2_000_000), ((2005.0, -1.0), 2_000_000), ((2005.0, "2"), 2_000_000), ((None, 3.0), 1_800_000),
], ids=["no children", "no own", "children nan", "own inf", "children negative", "children text", "little known"])
def test_a_meter_with_one_count_missing_on_the_way_out_keeps_the_other_and_stops_the_book(tmp_path, out, least):
    """Review 8129850690: (5, 2) -> (2005, None) was dropped whole, 1800 s charged, and B could open."""
    path = str(tmp_path / "trials.db")
    book = TrialBook(path)
    machine, state = Machine(stop_after=0, burn=2000, hard=False), {"out": False}

    def step(request, seeds, opponents, permit):
        found = machine.step(request, seeds, opponents, permit)
        state["out"] = True
        return found

    found = run_trial(book, "A", FULL, ROLES, Allowance(3600, 2000), step, meter=lambda: out if state["out"] else machine.meter(),
                      clock=machine.clock, cores=lambda: 1, supervisor=machine)
    assert found == Outcome("failed", "usage_unknown", 0, least) and book.charged() is None
    book.close()
    book = TrialBook(path)
    late = Machine()
    assert go(book, late, "B", allowance=Allowance(3600, 2000)) == Outcome("refused", "quota_unknown") and late.calls == []
    book.close()


@pytest.mark.parametrize("seen, group_us, waited_us, cpu_ms", [
    (0.0, 500_000, None, 500), (0.0, 500_000, 0, 500), (0.5, 500_000, 500_000, 500), (0.2, 500_000, 200_000, 500),
    (0.9, 500_000, 500_000, 900), (0.0, 0, None, 0), (0.3, 0, None, 300),
    # CASH-04C (review 8153211340): what the children's count shows beyond what was waited for is another's time
    (0.125, 500_000, 0, 625), (0.625, 500_000, 500_000, 625), (0.5, 500_000, 0, 1000),
], ids=["not in the meter", "not waited for", "all in the meter", "partly", "meter shows more", "nothing used", "children only",
        "another child, group not waited for", "another child beside the group", "two times of 500"])
def test_what_the_supervisor_says_the_group_used_is_charged_once(book, seen, group_us, waited_us, cpu_ms):
    machine = Machine(own=0.0, stop_after=0, answer=lambda value: Supervised("returned", value, True, group_us, waited_us))

    def step(request, seeds, opponents, permit):
        machine.child_used += seen  # what of the group the guard's own meter shows
        return 0

    found = run_trial(book, "T1", FULL, ROLES, PLENTY, step, meter=machine.meter, clock=machine.clock, cores=lambda: 1,
                      supervisor=machine)
    assert found == Outcome("completed", "completed", 0, cpu_ms) and book.charged() == (cpu_ms, 0)


@pytest.mark.parametrize("seen, waited_us, least", [(0.5, None, 500), (0.2, None, 500), (0.9, None, 900), (0.5, 600_000, 500),
                                                    (0.2, 300_000, 500), (0.5, -1, 500), (0.5, 1.5, 500), (0.5, True, 500)],
                         ids=["alike", "less", "more", "waited more than it shows", "waited more than it shows, less", "negative",
                              "a fraction", "not a number"])
def test_both_counts_risen_and_no_word_of_how_much_of_one_is_the_other_stops_the_trial(tmp_path, seen, waited_us, least):
    """CASH-04C: the supervisor says 500 ms, the children's count rose too, and what was waited for is not said, or
    is more than the count rose by. The larger is the least it used; what it used is not known: the budget is held
    and the book is stopped."""
    path = str(tmp_path / "trials.db")
    book = TrialBook(path)
    machine = Machine(own=0.0, stop_after=0, answer=lambda value: Supervised("returned", value, True, 500_000, waited_us))

    def step(request, seeds, opponents, permit):
        machine.child_used += seen
        return 0

    found = run_trial(book, "T1", FULL, ROLES, PLENTY, step, meter=machine.meter, clock=machine.clock, cores=lambda: 1,
                      supervisor=machine)
    assert found == Outcome("failed", "usage_unknown", 0, max(least, FULL.cpu_seconds * 1000)) and book.charged() is None
    book.close()
    book = TrialBook(path)
    late = Machine()
    assert go(book, late, "T2") == Outcome("refused", "quota_unknown") and late.calls == []
    book.close()


@pytest.mark.parametrize("cpu_us", [None, -1, 1.5, True, "1", 2**63])
def test_a_supervisor_that_does_not_say_what_the_group_used_has_said_nothing(book, cpu_us):
    machine = Machine(answer=lambda value: Supervised("returned", value, True, cpu_us))
    assert go(book, machine) == Outcome("failed", "supervisor_failed", 0, 1_800_000) and book.charged() is None


def test_a_group_over_the_limit_by_the_supervisor_s_count_alone_is_a_failure(book):
    machine = Machine(own=0.0, stop_after=0, answer=lambda value: Supervised("returned", value, True, 1_800_000_001))
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, lambda *a: 0, meter=machine.meter, clock=machine.clock, cores=lambda: 1,
                      supervisor=machine)
    assert found == Outcome("failed", "cpu_overrun", 0, 1_800_001)


# ------------------------------- review 8128712270: a reading that half fails, or is too large to book


def test_a_clock_that_fails_does_not_lose_what_the_meter_had_just_shown(book):
    machine, state = Machine(own=0.0, wall=0.0, stop_after=0, hard=False), {"n": 0}

    def step(request, seeds, opponents, permit):
        machine.own_used += 2000.0
        state["n"] = 1
        return 0

    def clock():
        return None if state["n"] else machine.now

    found = run_trial(book, "T1", FULL, ROLES, PLENTY, step, meter=machine.meter, clock=clock, cores=lambda: 1,
                      supervisor=machine)
    assert found == Outcome("failed", "meter_failed", 0, 2_000_000) and book.charged() == (2_000_000, 1000)


def test_a_meter_that_fails_does_not_lose_the_wall_clock_either_and_the_budget_is_the_least_charged(book):
    machine, state = Machine(own=0.0, wall=0.0, stop_after=0, hard=False), {"n": 0}

    def step(request, seeds, opponents, permit):
        machine.own_used += 5.0
        state["n"] = 1
        return 0

    found = run_trial(book, "T1", FULL, ROLES, PLENTY, step, meter=lambda: None if state["n"] else machine.meter(),
                      clock=machine.clock, cores=lambda: 1, supervisor=machine)
    assert found == Outcome("failed", "usage_unknown", 0, 1_800_000) and book.charged() is None


@pytest.mark.parametrize("which", ["own", "children", "clock"])
def test_a_reading_too_large_to_be_a_trial_s_is_no_overflow_and_leaves_the_book_closed_to_new_trials(book, which):
    machine = Machine(own=0.0, wall=0.0, stop_after=0, hard=False)

    def step(request, seeds, opponents, permit):
        if which == "own":
            machine.own_used = 1e308
        elif which == "children":
            machine.child_used = 1e300
        else:
            machine.now = 1e308
        return 0

    found = run_trial(book, "T1", FULL, ROLES, PLENTY, step, meter=machine.meter, clock=machine.clock, cores=lambda: 1,
                      supervisor=machine)
    assert found == Outcome("failed", "usage_unknown", 0, 1_800_000)
    assert book.trials() == [("T1", "unknown", "usage_unknown", 1800, 1000, 1000, 1_800_000)] and book.charged() is None
    later = Machine()
    assert go(book, later, "T2") == Outcome("refused", "quota_unknown") and later.calls == [] and len(book.trials()) == 1


def test_a_permit_is_good_for_the_call_it_was_given_in_and_for_no_more_hands_than_were_asked(book):
    machine = Machine(own=1.0, stop_after=2)
    assert go(book, machine).status == "completed"
    assert all(permit() is False for permit in machine.permits)
    extra = []

    def greedy(request, seeds, opponents, permit):
        extra.append([permit() for _ in range(request + 3)])
        return request if len(extra) == 1 else 0

    assert run_trial(book, "T2", Budget(1800, 4), ROLES, PLENTY, greedy, meter=machine.meter, clock=machine.clock, chunk=2,
                     cores=lambda: 1, supervisor=machine) == Outcome("failed", "bad_step", 2, 1_800_000)
    assert extra == [[True, True, False, False, False], [True, True, False, False, False]]


def test_a_step_that_trains_fewer_hands_than_it_took_permits_for_is_charged_in_full(book):
    def shy(request, seeds, opponents, permit):
        permit()
        return 0

    machine = Machine()
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, shy, meter=machine.meter, clock=machine.clock, cores=lambda: 1, supervisor=machine)
    assert found == Outcome("failed", "bad_step", 0, 1_800_000) and book.charged() == (1_800_000, 1000)


@pytest.mark.parametrize("later", [(4.0, 4.0), (5.0, 1.5), (6.0, 1.0)], ids=["own down", "children down", "sum the same"])
def test_either_number_of_the_meter_going_down_is_no_measure_even_if_the_sum_does_not(book, later):
    machine, reads = Machine(), []

    def meter():
        reads.append(1)
        return machine.meter() if len(reads) < 3 else later

    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=meter, clock=machine.clock, cores=lambda: 1, supervisor=machine)
    # what a count that went down has lost cannot be told (review 8129333948): the book is stopped
    assert found == Outcome("failed", "usage_unknown", 0, 1_800_000) and machine.trained == 0
    assert book.charged() is None and go(book, Machine(), "T2") == Outcome("refused", "quota_unknown")


def test_a_clock_that_steps_back_from_its_last_reading_fails_the_trial_though_it_is_past_the_start(book):
    machine = Machine()
    ticks = iter([100.0, 101.0, 100.5])
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=machine.meter, clock=lambda: next(ticks),
                      cores=lambda: 1, supervisor=machine)
    assert found == Outcome("failed", "meter_failed", 0, 1_800_000) and machine.trained == 0


@pytest.mark.parametrize("probe", [lambda: 2, lambda: 0, lambda: None, lambda: True, lambda: 1.0, lambda: 1 // 0],
                         ids=["two", "none", "nothing", "bool", "float", "fails"])
def test_a_process_not_known_to_be_bound_to_one_core_starts_no_trial(book, probe):
    machine = Machine()
    assert go(book, machine, cores=probe) == Outcome("refused", "cores_unbound") and machine.calls == [] and book.trials() == []


def test_the_real_probe_counts_the_cores_this_process_may_use():
    assert type(bound_cores()) is int and bound_cores() >= 1


# ------------------------------------------------------------------------------ failures


def test_a_callback_that_fails_closes_the_trial_as_failed_with_what_it_used_and_no_text_of_the_error(book):
    machine = Machine(own=2.0, fail_at=4)
    found = go(book, machine)
    assert found == Outcome("failed", "step_failed", 4, 8_000) and len(machine.calls) == 4  # the hand it failed in is counted
    assert "MARK" not in repr(found) and "As" not in repr(book.trials())
    assert book.charged() == (8_000, 4)


@pytest.mark.parametrize("claim, code", [(2, "step_overran"), (-1, "bad_step"), (True, "bad_step"), (1.0, "bad_step"),
                                         (None, None)], ids=["more", "negative", "bool", "float", "honest"])
def test_a_callback_that_claims_more_than_it_was_asked_for_is_a_failure_charged_in_full(book, claim, code):
    machine = Machine(claim=claim, stop_after=3)
    found = go(book, machine)
    if code is None:
        assert found == Outcome("completed", "completed", 3, 3_000)
    else:
        assert found == Outcome("failed", code, 0, 1_800_000) and len(machine.calls) == 1
        assert book.charged() == (1_800_000, 1000)


@pytest.mark.parametrize("reading", [None, (1.0,), (1.0, float("nan")), (-1.0, 0.0), ("1", 0), (float("inf"), 0), [1.0, 0.0],
                                     (True, 0), (1e308, 1e308)], ids=range(9))
def test_a_meter_that_gives_no_measure_refuses_the_trial_before_it_is_opened(book, reading):
    machine = Machine()
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=lambda: reading, clock=machine.clock, cores=lambda: 1, supervisor=machine)
    assert found == Outcome("refused", "quota_unknown") and machine.calls == [] and book.trials() == []


@pytest.mark.parametrize("fault", ["raise", "none", "backwards", "both none", "shape"])
def test_a_meter_that_fails_or_runs_backwards_once_the_trial_is_open_stops_the_book(book, fault):
    """Review 8130388448: with no count at all the trial was closed at its budget and another could open beside what it used."""
    machine, reads = Machine(), []

    def meter():
        reads.append(1)
        if len(reads) < 8:
            return machine.meter()  # the start, then three readings a hand: before the call, at the permit, after the call
        if fault == "raise":
            raise OSError("MARK")
        return {"none": None, "backwards": (0.0, 0.0), "both none": (None, None), "shape": (1.0, 2.0, 3.0)}[fault]

    found = run_trial(book, "T0", FULL, ROLES, PLENTY, machine.step, meter=meter, clock=machine.clock, cores=lambda: 1, supervisor=machine)
    assert found == Outcome("failed", "usage_unknown", 2, 1_800_000) and len(machine.calls) == 2
    assert book.trials() == [("T0", "unknown", "usage_unknown", 1800, 1000, 1000, 1_800_000)] and book.charged() is None
    late = Machine()
    assert go(book, late, "T9") == Outcome("refused", "quota_unknown") and late.calls == []


def test_a_meter_lost_at_the_permit_and_back_on_the_way_out_trains_nothing_and_still_stops_the_book(tmp_path):
    """Review 8130576141: the reading that comes back is really read, and does not make the trial known again."""
    path = str(tmp_path / "trials.db")
    book = TrialBook(path)
    machine, reads, asked = Machine(hard=False), [], []

    def meter():
        reads.append(None if len(reads) == 2 else machine.meter())  # the start, before the call, then the first permit
        return reads[-1]

    def step(request, seeds, opponents, permit):
        asked.append(permit())
        machine.own_used += 2000.0
        return 0

    found = run_trial(book, "A", FULL, ROLES, Allowance(3600, 2000), step, meter=meter, clock=machine.clock, cores=lambda: 1,
                      supervisor=machine)
    assert asked == [False] and reads == [(5.0, 2.0), (5.0, 2.0), None, (2005.0, 2.0)]  # refused; then read again, and whole
    assert found == Outcome("failed", "usage_unknown", 0, 2_000_000)
    assert book.trials() == [("A", "unknown", "usage_unknown", 1800, 1000, 1000, 2_000_000)]
    book.close()
    book = TrialBook(path)
    late = Machine()
    assert book.charged() is None
    assert go(book, late, "B", allowance=Allowance(3600, 2000)) == Outcome("refused", "quota_unknown") and late.calls == []
    book.close()


@pytest.mark.parametrize("out, group_us, least", [
    ((2005.0, 1_000_000_003.0), 0, 2_000_000), ((1_000_000_006.0, 2002.0), 0, 2_000_000),
    ((2005.0, 1_000_000_003.0), 500_000, 2_000_500), ((2005.0, 2.0), 10**15 + 1, 2_000_000), ((5.0, 1_000_000_003.0), 3_000_000, 1_800_000),
    ((1_000_000_006.0, 1_000_000_003.0), 0, 1_800_000), ((5.0, 1_000_000_003.0), 2_000_000_000, 2_000_000),
    ((5.0, 2002.0), 10**15 + 1, 2_000_000), ((1_000_000_006.0, 2002.0), 2_500_000_000, 2_500_000),
    ((2005.0, 1_000_000_003.0), 10**15 + 1, 2_000_000),
], ids=["children past all bounds", "own past all bounds", "the group beside the own time", "group past all bounds",
        "a small group alone", "both past all bounds", "the group alone", "the children alone", "own past, the larger of the two",
        "nothing sound but the own time"])
def test_a_sum_too_large_to_be_a_trial_s_keeps_the_count_that_is_sound(tmp_path, out, group_us, least):
    path = str(tmp_path / "trials.db")
    book = TrialBook(path)
    machine, state = Machine(stop_after=0, hard=False, answer=lambda value: Supervised("returned", value, True, group_us)), {"out": False}

    def step(request, seeds, opponents, permit):
        state["out"] = True
        return 0

    found = run_trial(book, "A", FULL, ROLES, Allowance(3600, 2000), step, meter=lambda: out if state["out"] else machine.meter(),
                      clock=machine.clock, cores=lambda: 1, supervisor=machine)
    assert found == Outcome("failed", "usage_unknown", 0, least)
    book.close()
    book = TrialBook(path)
    late = Machine()
    assert book.charged() is None
    assert go(book, late, "B", allowance=Allowance(3600, 2000)) == Outcome("refused", "quota_unknown") and late.calls == []
    book.close()


def test_a_group_that_is_in_the_children_s_count_too_is_charged_once_and_a_whole_measure_over_the_limit_is_an_overrun(book):
    """The control of review 8130765399: own 2000 s, children 0.5 s, the same 0.5 s said by the supervisor."""
    machine, state = Machine(stop_after=0, hard=False, answer=lambda value: Supervised("returned", value, True, 500_000, 500_000)), {"out": False}

    def step(request, seeds, opponents, permit):
        state["out"] = True
        return 0

    found = run_trial(book, "A", FULL, ROLES, Allowance(3600, 2000), step, meter=lambda: (2005.0, 2.5) if state["out"] else machine.meter(),
                      clock=machine.clock, cores=lambda: 1, supervisor=machine)
    assert found == Outcome("failed", "cpu_overrun", 0, 2_000_500) and book.charged() == (2_000_500, 0)


@pytest.mark.parametrize("out, least", [
    ((None, None), 1_800_000), (None, 1_800_000), ((1.0,), 1_800_000), ("raise", 1_800_000),
    ((2005.0, 10**309), 2_000_000), ((10**309, 2002.0), 2_000_000), ((10**309, 10**309), 1_800_000), ((2005.0, 2**63), 2_000_000),
], ids=["both none", "none", "shape", "raises", "children huge", "own huge", "both huge", "children past int64"])
def test_no_count_at_all_on_the_way_out_stops_the_book_and_a_number_too_large_is_no_error(tmp_path, out, least):
    path = str(tmp_path / "trials.db")
    book = TrialBook(path)
    machine, state = Machine(stop_after=0, burn=2000, hard=False), {"out": False}

    def step(request, seeds, opponents, permit):
        found = machine.step(request, seeds, opponents, permit)
        state["out"] = True
        return found

    def meter():
        if not state["out"]:
            return machine.meter()
        if out == "raise":
            raise OSError("MARK")
        return out

    found = run_trial(book, "A", FULL, ROLES, Allowance(3600, 2000), step, meter=meter, clock=machine.clock, cores=lambda: 1,
                      supervisor=machine)
    assert found == Outcome("failed", "usage_unknown", 0, least)
    assert book.trials() == [("A", "unknown", "usage_unknown", 1800, 1000, 1000, least)]
    book.close()
    book = TrialBook(path)
    late = Machine()
    assert book.charged() is None
    assert go(book, late, "B", allowance=Allowance(3600, 2000)) == Outcome("refused", "quota_unknown") and late.calls == []
    book.close()


def test_a_clock_that_fails_alone_with_the_meter_whole_is_still_a_failure_that_leaves_the_book_open(book):
    machine, state = Machine(own=0.0, wall=0.0, stop_after=0, hard=False), {"n": 0}

    def step(request, seeds, opponents, permit):
        machine.own_used += 5.0
        state["n"] = 1
        return 0

    found = run_trial(book, "T1", FULL, ROLES, PLENTY, step, meter=machine.meter, clock=lambda: None if state["n"] else machine.now,
                      cores=lambda: 1, supervisor=machine)
    assert found == Outcome("failed", "meter_failed", 0, 1_800_000) and book.charged() == (1_800_000, 1000)


def test_a_clock_that_gives_no_time_refuses_and_one_that_runs_backwards_fails_the_trial(book):
    machine = Machine()
    assert run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=machine.meter, clock=lambda: None, cores=lambda: 1, supervisor=machine) \
        == Outcome("refused", "quota_unknown")
    ticks = iter([1000.0, 1000.0, 999.0])
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=machine.meter, clock=lambda: next(ticks),
                      cores=lambda: 1, supervisor=machine)
    assert found == Outcome("failed", "meter_failed", 0, 1_800_000) and machine.trained == 0  # refused at the permit


# ------------------------------------------------------------------------- once, and booked


@pytest.mark.parametrize("first", [{}, {"fail_at": 2}, {"stop_after": 3}], ids=["stopped", "failed", "completed"])
def test_the_same_trial_is_not_started_a_second_time_whatever_became_of_the_first(book, first):
    assert go(book, Machine(**first)).status in ("stopped", "failed", "completed")
    before = book.trials()
    again = Machine()
    assert go(book, again) == Outcome("refused", "trial_exists") and again.calls == [] and book.trials() == before


def test_the_trial_is_in_the_book_before_the_callback_is_first_called_and_a_crash_leaves_it_open(tmp_path):
    path = str(tmp_path / "trials.db")
    book, seen = TrialBook(path), []

    def crashing(request, seeds, opponents, permit):
        other = sqlite3.connect(path)
        seen.append(other.execute("SELECT trial_id, state FROM trial").fetchall())
        other.close()
        raise KeyboardInterrupt  # not an error of the step: the process is going down

    machine = Machine()
    with pytest.raises(KeyboardInterrupt):
        run_trial(book, "T1", FULL, ROLES, PLENTY, crashing, meter=machine.meter, clock=machine.clock, cores=lambda: 1, supervisor=machine)
    book.close()
    assert seen == [[("T1", "open")]]
    book = TrialBook(path)  # the next process
    assert book.trials() == [("T1", "open", "open", 1800, 1000, 0, 0)] and book.charged() == (1_800_000, 1000)
    assert go(book, Machine()) == Outcome("refused", "trial_exists")
    book.close()


def test_what_failed_and_stopped_trials_used_is_taken_off_the_allowance(book):
    allowance = Allowance(2801, 1500)  # after A: 1002 seconds and 501 hands are gone
    assert go(book, Machine(own=2.0, fail_at=501), "A", allowance=allowance) == Outcome("failed", "step_failed", 501, 1_002_000)
    assert book.charged() == (1_002_000, 501)
    late = Machine()
    assert go(book, late, "B", allowance=allowance) == Outcome("refused", "allowance_exhausted") and late.calls == []
    assert go(book, Machine(), "C", Budget(1800, 1000), allowance=Allowance(3000, 1499)) == Outcome("refused", "allowance_exhausted")
    assert go(book, Machine(), "D", Budget(1800, 1000), allowance=Allowance(2802, 1501)) == Outcome("stopped", "hand_limit", 1000, 1_000_000)
    assert [row[0] for row in book.trials()] == ["A", "D"]  # a refusal opens nothing and can be asked again


@pytest.mark.parametrize("allowance", [None, (18000, 10000), Allowance(None, 1000), Allowance(1800.0, 1000), Allowance(-1, 1000),
                                       Allowance(True, 1000), {"cpu_seconds": 1800, "hands": 1000}], ids=range(7))
def test_an_allowance_that_is_not_known_is_refused(book, allowance):
    machine = Machine()
    assert go(book, machine, allowance=allowance) == Outcome("refused", "quota_unknown") and machine.calls == []
    assert book.trials() == []


@pytest.mark.parametrize("budget", [None, (1800, 1000), Budget(None, 1000), Budget(0, 1000), Budget(1800, 0), Budget(1800.0, 1000),
                                    Budget(1800, True)], ids=range(7))
def test_a_budget_that_is_not_known_is_refused(book, budget):
    machine = Machine()
    assert go(book, machine, budget=budget) == Outcome("refused", "quota_unknown") and machine.calls == []


def test_an_allowance_of_nothing_lets_nothing_start(book):
    assert go(book, Machine(), allowance=Allowance(0, 0)) == Outcome("refused", "allowance_exhausted")


# ----------------------------------------------------------------------------------- roles


def test_only_the_training_seeds_and_opponents_are_handed_to_the_callback(book):
    machine = Machine(stop_after=2)
    go(book, machine)
    assert {call[1:] for call in machine.calls} == {((1, 2, 3), ("station-a",))}
    assert not any(seed in (101, 102) for call in machine.calls for seed in call[1])


@pytest.mark.parametrize("roles, code", [
    (Roles((1, 2, 3), (3, 101), ("a",), ("b",)), "seeds_shared"),
    (Roles((1,), (1,), ("a",), ("b",)), "seeds_shared"),
    (Roles((1, 2), (101,), ("a", "b"), ("b", "c")), "opponents_shared"),
    (Roles((1, 2), (101,), ("a",), ("a",)), "opponents_shared"),
    (Roles((), (101,), ("a",), ("b",)), "bad_roles"), (Roles((1,), (), ("a",), ("b",)), "bad_roles"),
    (Roles((1,), (101,), (), ("b",)), "bad_roles"), (Roles((1,), (101,), ("a",), ()), "bad_roles"),
    (Roles((1, 1), (101,), ("a",), ("b",)), "bad_roles"), (Roles([1], (101,), ("a",), ("b",)), "bad_roles"),
    (Roles((1,), (True,), ("a",), ("b",)), "bad_roles"), (Roles((1,), (101,), ("",), ("b",)), "bad_roles"),
    (Roles((1,), (101,), (7,), ("b",)), "bad_roles"), (None, "bad_roles"),
    (Roles(([],), (101,), ("a",), ("b",)), "bad_roles"), (Roles((1,), (101,), ("a",), ({},)), "bad_roles"),
], ids=range(16))
def test_training_and_evaluation_may_share_no_seed_and_no_opponent(book, roles, code):
    machine = Machine()
    assert go(book, machine, roles=roles) == Outcome("refused", code) and machine.calls == [] and book.trials() == []


@pytest.mark.parametrize("trial_id", ["", None, 7, "x" * 201, "a\nb"])
def test_a_trial_needs_a_name(book, trial_id):
    assert go(book, Machine(), trial_id) == Outcome("refused", "bad_trial_id")


def test_what_is_not_a_callback_or_a_chunk_is_refused_and_opens_nothing(book):
    machine = Machine()
    assert run_trial(book, "T1", FULL, ROLES, PLENTY, None, meter=machine.meter, clock=machine.clock,
                     cores=lambda: 1, supervisor=machine) == Outcome("refused", "bad_step")
    for chunk in (0, -1, 1.5, True):
        assert go(book, machine, chunk=chunk) == Outcome("refused", "bad_chunk")
    assert book.trials() == []


def test_the_real_meter_gives_two_finite_numbers_that_do_not_go_down():
    first, second = process_meter(), process_meter()
    assert len(first) == 2 and all(type(x) is float and x >= 0 for x in first)
    assert sum(second) >= sum(first)


# ------------------------------------------------------------- CASH-10C: the lines of the calls, booked with the trial


class Call:
    """A record as a supervisor hands one out of a call."""

    def __init__(self, chunk, cpu_us=0, run_id="run-1", said=""):
        self.run_id, self.chunk, self.cpu_us, self.said = run_id, chunk, cpu_us, said

    def text(self):
        return json.dumps({"run_id": self.run_id, "chunk": self.chunk, "cpu_us": self.cpu_us, "said": self.said})


class HandsOut(Machine):
    """The machine above, whose supervisor hands out a record of every call: `makes(number)` gives those of a call."""

    def __init__(self, makes=lambda number: [Call(number)], **more):
        super().__init__(**more)
        self.handed, self._makes, self._was = self, makes, {}
        self.records = ()

    def call(self, *given):
        try:
            return super().call(*given)
        finally:
            for one in self._makes(len(self.limits)):
                self.records += (one,)
                self._was[id(one)] = one.text()

    def amiss(self, one):
        return None if self._was.get(id(one)) == one.text() else "not_handed_out"


TWO = Budget(1800, 2)
CALLS = [("run-1", number, "T1", Call(number).text()) for number in (1, 2)]


def tables(book):
    return {name for name, in book._db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_a_supervisor_that_hands_nothing_out_leaves_the_book_as_it_always_was(book):
    assert go(book, Machine(), budget=TWO).code == "hand_limit" and "call" not in tables(book) and call_lines(book._db) == []
    assert book.called([("run-1", 1, "")]) is False and "call" not in tables(book)  # nor does looking make one


def test_a_line_a_call_is_written_with_the_closing_and_nothing_is_charged_by_it(tmp_path):
    seen = []
    for name, machine in (("without", Machine()), ("with", HandsOut())):
        one = TrialBook(str(tmp_path / name))
        found = go(one, machine, budget=TWO)
        seen.append((found, one.trials(), one.charged(), one.unconfirmed()))
        if name == "with":
            assert call_lines(one._db) == CALLS
            go(one, HandsOut(lambda number: [Call(number, run_id="run-2")]), trial_id="T2", budget=TWO)
            assert [line[:3] for line in call_lines(one._db)] == [("run-1", 1, "T1"), ("run-1", 2, "T1"), ("run-2", 1, "T2"), ("run-2", 2, "T2")]
        one.close()
    assert seen[0] == seen[1] and seen[0][0] == Outcome("stopped", "hand_limit", 2, 2000) and seen[0][2:] == ((2000, 2), [])


def test_records_of_calls_before_the_trial_are_not_the_trial_s(book):
    machine = HandsOut()
    machine.records = (Call(7),)
    assert go(book, machine, budget=TWO).code == "hand_limit" and call_lines(book._db) == CALLS


@pytest.mark.parametrize("makes", [
    lambda number: [Call(number)] if number == 1 else [], lambda number: [Call(number), Call(number + 10)],
    lambda number: [Call(number, cpu_us=number - 1)], lambda number: [Call(number, cpu_us=None)]],
    ids=["one missing", "one too many", "another use than was told", "no use"])
def test_records_that_are_not_the_trial_s_calls_make_no_trial_and_what_it_used_stays_as_measured(book, makes):
    found = go(book, HandsOut(makes), budget=TWO)
    assert found == Outcome("failed", "call_unrecorded", 2, 2000) and book.trials()[0][1:] == ("failed", "call_unrecorded", 1800, 2, 2, 2000)
    assert book.unconfirmed() == [] and go(book, Machine(), trial_id="T2", budget=TWO).code == "hand_limit"


def test_a_record_altered_since_is_not_written_and_makes_no_trial(book):
    machine = HandsOut()
    real = machine.meter

    def meter():
        if len(machine.records) == 2:
            machine.records[0].said = "altered"
        return real()

    machine.meter = meter
    assert go(book, machine, budget=TWO) == Outcome("failed", "call_unrecorded", 2, 2000)
    assert [line[1] for line in call_lines(book._db)] == [2]


def test_records_that_cannot_be_read_make_no_trial(book):
    machine = HandsOut()
    machine.amiss = lambda one: 1 / 0
    assert go(book, machine, budget=TWO) == Outcome("failed", "call_unrecorded", 2, 2000) and call_lines(book._db) == []


def test_a_trial_that_failed_keeps_its_own_reason_and_what_lines_there_are(book):
    found = go(book, HandsOut(lambda number: [Call(number if number == 1 else None)], fail_at=2), budget=TWO)
    assert found.code == "step_failed" and call_lines(book._db) == CALLS[:1]  # a call that had no number of the run's has no line


@pytest.mark.parametrize("fails", [False, True])
def test_a_line_that_stands_already_is_not_written_again_though_it_be_the_same_text(book, fails):
    assert go(book, HandsOut(), budget=TWO).code == "hand_limit"
    found = go(book, HandsOut(fail_at=2 if fails else None), trial_id="T2", budget=TWO)
    assert (found.status, found.code, found.cpu_ms) == ("failed", "step_failed" if fails else "call_on_record", 2000)
    assert call_lines(book._db) == CALLS and [row[6] for row in book.trials()] == [2000, 2000] and book.unconfirmed() == []


@pytest.mark.parametrize("calls", [[("run-1", 1, "a"), ("run-1", 1, "a")], [("run-1", 1, None)], [("run-1", "x", "a")], [("run-0", 1, "a")]],
                         ids=["twice", "no text", "no number", "one that stands"])
def test_a_line_that_cannot_be_written_as_it_is_leaves_nothing_of_the_closing(book, calls):
    book.open("T0", TWO, PLENTY)
    assert book.settle("T0", "stopped", "hand_limit", 2, 2000, [("run-0", 1, "a")]) is True
    book.open("T1", TWO, PLENTY)
    was = book.trials(), call_lines(book._db)
    if calls[0][:2] == ("run-0", 1) or len(calls) == 2:  # what is there is there: it can be closed without them
        with pytest.raises(_OnRecord):
            book.settle("T1", "stopped", "hand_limit", 2, 2000, calls)
    else:
        assert book.settle("T1", "stopped", "hand_limit", 2, 2000, calls) is False
    assert (book.trials(), call_lines(book._db)) == was and book.unconfirmed() == [] and not book._db.in_transaction
    assert was[0][1][1] == "open" and go(book, Machine(), trial_id="T2", budget=TWO) == Outcome("refused", "trial_open")


def test_the_table_goes_with_the_closing_that_would_have_made_it(book):
    book.open("T1", TWO, PLENTY)
    assert book.settle("T1", "stopped", "hand_limit", 2, 2000, [("run-1", 1, "a"), ("run-1", 2, None)]) is False and "call" not in tables(book)


def test_two_records_under_one_number_are_no_lines_and_what_was_used_stays_as_measured(book):
    found = go(book, HandsOut(lambda number: [Call(1)]), budget=TWO)
    assert found == Outcome("failed", "call_on_record", 2, 2000) and book.trials()[0][1:] == ("failed", "call_on_record", 1800, 2, 2, 2000)
    assert call_lines(book._db) == [] and book.unconfirmed() == []


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
def test_a_line_another_writes_as_the_closing_begins_is_found_in_the_closing_itself(tmp_path, journal, fails):
    """After whatever was asked beforehand: the look and the write are one transaction, and what was used is booked."""
    path = str(tmp_path / "book")
    other = sqlite3.connect(path, isolation_level=None)
    other.execute(f"PRAGMA journal_mode = {journal}")
    book, real = TrialBook(path), TrialBook.settle

    class First(TrialBook):
        def settle(self, *given):
            if call_lines(other) == []:
                other.execute(_CALLS)
                other.execute("INSERT INTO call VALUES (?, ?, ?, ?)", CALLS[0])
            return real(self, *given)

    book.__class__ = First
    found = go(book, HandsOut(fail_at=2 if fails else None), budget=TWO)
    assert (found.status, found.code, found.cpu_ms) == ("failed", "step_failed" if fails else "call_on_record", 2000)
    assert [row[1:3] + row[6:] for row in book.trials()] == [("failed", found.code, 2000)] and call_lines(book._db) == CALLS[:1] and book.unconfirmed() == []
    book.close()
    other.close()


def test_a_table_of_that_name_that_is_not_the_calls_closes_no_trial(book):
    book._db.execute("CREATE TABLE call (something TEXT)")
    assert call_lines(book._db) is None
    assert go(book, HandsOut(), budget=TWO).code == "settle_unconfirmed" and book.trials()[0][1] == "open"


def test_lines_a_second_connection_does_not_find_leave_the_trial_on_the_list(book, monkeypatch):
    from training import trial_guard

    monkeypatch.setattr(trial_guard, "call_lines", lambda db: call_lines(db) if db is book._db else [])
    assert go(book, HandsOut(), budget=TWO).code == "settle_unconfirmed"
    assert book.unconfirmed() == ["T1"] and book.trials()[0][1:3] == ("stopped", "hand_limit") and call_lines(book._db) == CALLS
