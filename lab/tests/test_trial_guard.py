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
    bound_cores,
    process_meter,
    run_trial,
)

FULL = Budget(1800, 1000)
PLENTY = Allowance(10 * 1800, 10 * 1000)
ROLES = Roles((1, 2, 3), (101, 102), ("station-a",), ("station-b", "pressure-b"))


class Machine:
    """A meter and a clock. Each hand `step` trains costs `own` + `child` processor seconds and `wall` seconds.

    The step asks `permit()` before every hand, as the guard requires; `deaf`
    is a step that does not ask. `dear` maps a hand's number to a cost of its
    own, `burn` is processor time spent in the call that trains nothing more.
    """

    def __init__(self, own=1.0, child=0.0, wall=None, stop_after=None, fail_at=None, claim=None, deaf=False, dear=None, burn=0.0):
        self.own_used, self.child_used, self.now = 5.0, 2.0, 1000.0  # already used before the trial: not the trial's
        self.own, self.child, self.wall = own, child, own + child if wall is None else wall
        self.stop_after, self.fail_at, self.claim, self.deaf, self.dear, self.burn = stop_after, fail_at, claim, deaf, dear or {}, burn
        self.calls, self.trained, self.permits = [], 0, []

    def meter(self):
        return self.own_used, self.child_used

    def clock(self):
        return self.now

    def spend(self, own, child=0.0, wall=None):
        self.own_used += own
        self.child_used += child
        self.now += own + child if wall is None else wall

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
    machine = Machine(own=2.0, deaf=True)
    assert go(book, machine, chunk=1000) == Outcome("failed", "step_overran", 0, 2_000_000)  # 2000 seconds were measured
    assert book.charged() == (2_000_000, 1000) and len(machine.calls) == 1
    small = Machine(own=0.5, deaf=True)
    assert go(book, small, "T2", chunk=10) == Outcome("failed", "step_overran", 0, 1_800_000)  # five measured: the budget


def test_asked_for_one_and_claiming_two_after_two_thousand_seconds_is_charged_two_thousand(book):
    machine = Machine(own=2000.0, claim=2)
    assert go(book, machine) == Outcome("failed", "step_overran", 0, 2_000_000)
    assert book.trials() == [("T1", "failed", "step_overran", 1800, 1000, 1000, 2_000_000)]


def test_a_last_call_that_trains_nothing_and_leaves_the_trial_over_its_time_is_not_a_completed_trial(book):
    machine = Machine(own=1.0, stop_after=3, burn=1997.0)
    found = go(book, machine)
    assert found == Outcome("failed", "cpu_overrun", 3, 2_000_000) and book.charged() == (2_000_000, 3)
    slow = Machine(own=0.0, wall=0.0, stop_after=0)
    slow.spend = lambda own, child=0.0, wall=None: setattr(slow, "now", slow.now + 2000.0)
    assert go(book, slow, "T2") == Outcome("failed", "wall_overrun", 0, 0)


def test_a_hand_dearer_than_any_before_it_that_takes_the_trial_over_is_a_failure_booked_as_measured(book):
    machine = Machine(own=1.0, dear={900: 1000.0})
    assert go(book, machine, chunk=1000) == Outcome("failed", "cpu_overrun", 900, 1_899_000)  # 899 at 1 and one at 1000
    assert book.charged() == (1_899_000, 900)


def test_after_a_dear_hand_the_guard_stops_as_soon_as_another_like_it_would_not_fit(book):
    machine = Machine(own=1.0, dear={2: 1000.0})
    assert go(book, machine, chunk=1000) == Outcome("stopped", "cpu_limit", 2, 1_001_000)  # 1001 + 1000 would be over


def test_a_permit_is_good_for_the_call_it_was_given_in_and_for_no_more_hands_than_were_asked(book):
    machine = Machine(own=1.0, stop_after=2)
    assert go(book, machine).status == "completed"
    assert all(permit() is False for permit in machine.permits)
    extra = []

    def greedy(request, seeds, opponents, permit):
        extra.append([permit() for _ in range(request + 3)])
        return request if len(extra) == 1 else 0

    assert run_trial(book, "T2", Budget(1800, 4), ROLES, PLENTY, greedy, meter=machine.meter, clock=machine.clock, chunk=2,
                     cores=lambda: 1) == Outcome("failed", "bad_step", 2, 1_800_000)
    assert extra == [[True, True, False, False, False], [True, True, False, False, False]]


def test_a_step_that_trains_fewer_hands_than_it_took_permits_for_is_charged_in_full(book):
    def shy(request, seeds, opponents, permit):
        permit()
        return 0

    machine = Machine()
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, shy, meter=machine.meter, clock=machine.clock, cores=lambda: 1)
    assert found == Outcome("failed", "bad_step", 0, 1_800_000) and book.charged() == (1_800_000, 1000)


@pytest.mark.parametrize("later", [(4.0, 4.0), (5.0, 1.5), (6.0, 1.0)], ids=["own down", "children down", "sum the same"])
def test_either_number_of_the_meter_going_down_is_no_measure_even_if_the_sum_does_not(book, later):
    machine, reads = Machine(), []

    def meter():
        reads.append(1)
        return machine.meter() if len(reads) < 3 else later

    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=meter, clock=machine.clock, cores=lambda: 1)
    assert found == Outcome("failed", "meter_failed", 0, 1_800_000) and machine.trained == 0
    assert book.charged() == (1_800_000, 1000)


def test_a_clock_that_steps_back_from_its_last_reading_fails_the_trial_though_it_is_past_the_start(book):
    machine = Machine()
    ticks = iter([100.0, 101.0, 100.5])
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=machine.meter, clock=lambda: next(ticks),
                      cores=lambda: 1)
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
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=lambda: reading, clock=machine.clock, cores=lambda: 1)
    assert found == Outcome("refused", "quota_unknown") and machine.calls == [] and book.trials() == []


def test_a_meter_that_fails_or_runs_backwards_during_the_trial_closes_it_as_failed_and_charged_in_full(book):
    for n, fault in enumerate(("raise", "backwards", "none")):
        machine, reads = Machine(), []

        def meter(machine=machine, reads=reads, fault=fault):
            reads.append(1)
            if len(reads) < 8:  # the start, then three readings a hand: before the call, at the permit, after the call
                return machine.meter()
            if fault == "raise":
                raise OSError("MARK")
            return None if fault == "none" else (0.0, 0.0)

        found = run_trial(book, f"T{n}", FULL, ROLES, PLENTY, machine.step, meter=meter, clock=machine.clock, cores=lambda: 1)
        assert found == Outcome("failed", "meter_failed", 2, 1_800_000) and len(machine.calls) == 2
    assert book.charged() == (3 * 1_800_000, 3 * 1000)


def test_a_clock_that_gives_no_time_refuses_and_one_that_runs_backwards_fails_the_trial(book):
    machine = Machine()
    assert run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=machine.meter, clock=lambda: None, cores=lambda: 1) \
        == Outcome("refused", "quota_unknown")
    ticks = iter([1000.0, 1000.0, 999.0])
    found = run_trial(book, "T1", FULL, ROLES, PLENTY, machine.step, meter=machine.meter, clock=lambda: next(ticks),
                      cores=lambda: 1)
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
        run_trial(book, "T1", FULL, ROLES, PLENTY, crashing, meter=machine.meter, clock=machine.clock, cores=lambda: 1)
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
                     cores=lambda: 1) == Outcome("refused", "bad_step")
    for chunk in (0, -1, 1.5, True):
        assert go(book, machine, chunk=chunk) == Outcome("refused", "bad_chunk")
    assert book.trials() == []


def test_the_real_meter_gives_two_finite_numbers_that_do_not_go_down():
    first, second = process_meter(), process_meter()
    assert len(first) == 2 and all(type(x) is float and x >= 0 for x in first)
    assert sum(second) >= sum(first)
