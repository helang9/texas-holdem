"""CASH-01 step 4: the guard round a training step, with made-up clocks and a callback that trains nothing.

Issue #1, comment 8126962273. No hand is played and nothing is trained here:
`Machine` is a processor meter and a wall clock that move only when the
callback says so.
"""

import sqlite3

import pytest

from training.trial_guard import (
    CORES,
    CPU_LIMIT_SECONDS,
    HAND_LIMIT,
    Allowance,
    Budget,
    Outcome,
    Roles,
    TrialBook,
    process_meter,
    run_trial,
)

FULL = Budget(1800, 1000)
PLENTY = Allowance(10 * 1800, 10 * 1000)
ROLES = Roles((1, 2, 3), (101, 102), ("station-a",), ("station-b", "pressure-b"))


class Machine:
    """A meter and a clock. Each hand asked of `step` costs `own` + `child` processor seconds and `wall` seconds."""

    def __init__(self, own=1.0, child=0.0, wall=None, stop_after=None, fail_at=None, claim=None):
        self.own_used, self.child_used, self.now = 5.0, 2.0, 1000.0  # already used before the trial: not the trial's
        self.own, self.child, self.wall = own, child, own + child if wall is None else wall
        self.stop_after, self.fail_at, self.claim = stop_after, fail_at, claim
        self.calls, self.trained = [], 0

    def meter(self):
        return self.own_used, self.child_used

    def clock(self):
        return self.now

    def step(self, request, seeds, opponents):
        self.calls.append((request, seeds, opponents))
        if self.stop_after is not None and self.trained >= self.stop_after:
            return 0
        self.own_used += self.own * request
        self.child_used += self.child * request
        self.now += self.wall * request
        if self.fail_at is not None and len(self.calls) == self.fail_at:
            raise RuntimeError("MARK-7 As Kd 987654")
        self.trained += request
        return request if self.claim is None else self.claim


@pytest.fixture
def book(tmp_path):
    made = TrialBook(str(tmp_path / "trials.db"))
    yield made
    made.close()


def go(book, machine, trial_id="T1", budget=FULL, roles=ROLES, allowance=PLENTY, **more):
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


def test_the_processor_is_read_between_chunks_so_a_chunk_can_run_over_and_what_it_used_is_booked(book):
    machine = Machine(own=1.0)
    found = go(book, machine, budget=Budget(95, 1000), chunk=10)
    assert found == Outcome("stopped", "cpu_limit", 100, 100_000)  # five seconds over, and said so


# ------------------------------------------------------------------------------ failures


def test_a_callback_that_fails_closes_the_trial_as_failed_with_what_it_used_and_no_text_of_the_error(book):
    machine = Machine(own=2.0, fail_at=4)
    found = go(book, machine)
    assert found == Outcome("failed", "step_failed", 3, 8_000) and len(machine.calls) == 4
    assert "MARK" not in repr(found) and "As" not in repr(book.trials())
    assert book.charged() == (8_000, 3)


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
                                     (True, 0)], ids=range(8))
def test_a_meter_that_gives_no_measure_refuses_the_trial_before_it_is_opened(book, reading):
    machine = Machine()
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=lambda: reading, clock=machine.clock)
    assert found == Outcome("refused", "quota_unknown") and machine.calls == [] and book.trials() == []


def test_a_meter_that_fails_or_runs_backwards_during_the_trial_closes_it_as_failed_and_charged_in_full(book):
    for n, fault in enumerate(("raise", "backwards", "none")):
        machine, reads = Machine(), []

        def meter(machine=machine, reads=reads, fault=fault):
            reads.append(1)
            if len(reads) < 4:
                return machine.meter()
            if fault == "raise":
                raise OSError("MARK")
            return None if fault == "none" else (0.0, 0.0)

        found = run_trial(book, f"T{n}", FULL, ROLES, PLENTY, machine.step, meter=meter, clock=machine.clock)
        assert found == Outcome("failed", "meter_failed", 2, 1_800_000) and len(machine.calls) == 3
    assert book.charged() == (3 * 1_800_000, 3 * 1000)


def test_a_clock_that_gives_no_time_refuses_and_one_that_runs_backwards_fails_the_trial(book):
    machine = Machine()
    assert run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=machine.meter, clock=lambda: None) \
        == Outcome("refused", "quota_unknown")
    ticks = iter([1000.0, 1000.0, 999.0])
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=machine.meter, clock=lambda: next(ticks))
    assert found == Outcome("failed", "meter_failed", 1, 1_800_000)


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

    def crashing(request, seeds, opponents):
        other = sqlite3.connect(path)
        seen.append(other.execute("SELECT trial_id, state FROM trial").fetchall())
        other.close()
        raise KeyboardInterrupt  # not an error of the step: the process is going down

    machine = Machine()
    with pytest.raises(KeyboardInterrupt):
        run_trial(book, "T1", FULL, ROLES, PLENTY, crashing, meter=machine.meter, clock=machine.clock)
    book.close()
    assert seen == [[("T1", "open")]]
    book = TrialBook(path)  # the next process
    assert book.trials() == [("T1", "open", "open", 1800, 1000, 0, 0)] and book.charged() == (1_800_000, 1000)
    assert go(book, Machine()) == Outcome("refused", "trial_exists")
    book.close()


def test_what_failed_and_stopped_trials_used_is_taken_off_the_allowance(book):
    allowance = Allowance(2801, 1500)  # after A: 1002 seconds and 500 hands are gone
    assert go(book, Machine(own=2.0, fail_at=501), "A", allowance=allowance) == Outcome("failed", "step_failed", 500, 1_002_000)
    assert book.charged() == (1_002_000, 500)
    late = Machine()
    assert go(book, late, "B", allowance=allowance) == Outcome("refused", "allowance_exhausted") and late.calls == []
    assert go(book, Machine(), "C", Budget(1800, 1000), allowance=Allowance(3000, 1499)) == Outcome("refused", "allowance_exhausted")
    assert go(book, Machine(), "D", Budget(1800, 1000), allowance=Allowance(2802, 1500)) == Outcome("stopped", "hand_limit", 1000, 1_000_000)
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
], ids=range(14))
def test_training_and_evaluation_may_share_no_seed_and_no_opponent(book, roles, code):
    machine = Machine()
    assert go(book, machine, roles=roles) == Outcome("refused", code) and machine.calls == [] and book.trials() == []


@pytest.mark.parametrize("trial_id", ["", None, 7, "x" * 201, "a\nb"])
def test_a_trial_needs_a_name(book, trial_id):
    assert go(book, Machine(), trial_id) == Outcome("refused", "bad_trial_id")


def test_what_is_not_a_callback_or_a_chunk_is_refused_and_opens_nothing(book):
    machine = Machine()
    assert run_trial(book, "T1", FULL, ROLES, PLENTY, None, meter=machine.meter, clock=machine.clock) == Outcome("refused", "bad_step")
    for chunk in (0, -1, 1.5, True):
        assert go(book, machine, chunk=chunk) == Outcome("refused", "bad_chunk")
    assert book.trials() == []


def test_the_real_meter_gives_two_finite_numbers_that_do_not_go_down():
    first, second = process_meter(), process_meter()
    assert len(first) == 2 and all(type(x) is float and x >= 0 for x in first)
    assert sum(second) >= sum(first)
