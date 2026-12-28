"""CASH-02A: the entry over the control-group system on a made-up host, with a callback that does nothing.

Issue #1, comment 8132134110. No file of the machine is read and no process is started: the host is the dict
of `test_cgroup_system`. What a real host must still show is listed in `training/t0_entry.py`.
"""

import pytest

from training.cgroup_system import CgroupSystem
from training.group_supervisor import REQUIRED, GroupSupervisor
from training.t0_entry import Plan, run_t0
from training.trial_guard import Budget, Outcome, TrialBook

from .test_cgroup_system import ROLES, ROOT, Host, S
from .test_group_supervisor import Sim, supervisor

SHA = "d" * 40


def nothing(request, train_seeds, train_opponents, permit):
    """The empty callback: it asks as it must and does nothing."""
    done = 0
    while done < request and permit():
        done += 1
    return done


SMALL = Budget(10, 3)


def entry(path, host, name="a", run_id="run-1", budget=SMALL, own=None, clock=None, step=nothing, system=None, settled=None, **plan):
    wanted = Plan(**{"kind": "cash", "task": "CASH-02 host", "version": SHA, "run_id": run_id, "book_path": path, "enabled": True,
                     **plan})
    system = system or CgroupSystem(host, root=ROOT, run_id=run_id, enabled=True)
    watcher = GroupSupervisor(system, wanted.task, SHA, run_id)
    book = TrialBook(path)
    own = own or (lambda: 1.0)
    if settled:
        real = book.settle

        def settle(*args):
            done = real(*args)
            settled()
            return done

        book.settle = settle

    def meter():  # this process's own time, and what groups that are gone have used
        return own(), sum(used for folder, used in host.used.items() if not host.members[folder]) / S

    try:
        found = run_t0(wanted, book, name, budget, ROLES, step, supervisor=watcher, meter=meter,
                       clock=clock or (lambda: host.now / S), cores=lambda: len(host.cores))
        return found, book.trials(), watcher
    finally:
        book.close()


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "host.db")


def test_a_run_goes_through_groups_of_its_own_on_the_host_and_is_booked_by_what_their_files_say(path):
    one_hand = [("ask",), ("spend", S // 2), ("return", 1)]
    host = Host(one_hand, one_hand, [("return", 0)])
    found, trials, watcher = entry(path, host)
    assert found.outcome == Outcome("completed", "completed", 2, 1000) and found.halted is False
    assert trials == [("cash:a", "completed", "completed", 9, 3, 2, 1000)]  # the trial's budget: ten less the reserved second
    made = [call[1] for call in host.started() if call[0] == "mkdir"]
    assert made == [f"{ROOT}/run-1-{n}" for n in (1, 2, 3)]  # one group a call, each under the run's own name
    assert all(call[1].startswith(ROOT + "/") for call in host.calls)  # and nothing outside its own directory
    assert [channel.answers for channel in host.channels] == [[True], [True], []]  # every hand asked for its permit
    assert [line["group_gone"] for line in watcher.records] == [True] * 3
    assert found.kind_left_ms == 43_200_000 - 1000 - 1000 and found.outside_ms == 1000  # and the reserved second


def test_a_worker_that_does_not_stop_is_killed_through_the_group_s_file_and_the_run_is_booked_whole(path):
    host = Host([("ask",), ("spend", 9000 * S)])
    found, trials, _ = entry(path, host)
    assert found.outcome.status in ("stopped", "failed") and trials[0][6] >= 10_000  # at least its whole budget
    assert ("write", ROOT + "/run-1-1/cgroup.kill", "1") in host.calls


def test_members_that_outlive_the_kill_stop_the_book(path):
    host = Host([("ask",), ("spend", 9000 * S)], stubborn=True)
    found, _, _ = entry(path, host)
    assert found.outcome.code == "group_not_stopped" and found.halted is True
    late = Host([("return", 0)])
    again, trials, _ = entry(path, late, name="b", run_id="run-2")
    assert again.outcome == Outcome("refused", "halted") and late.started() == [] and len(trials) == 1


LACKING = {"no_network": {"online": True}, "one_core": {"cores": (0, 1)}, "no_credentials": {"names": ("PATH", "API_TOKEN")}}


@pytest.mark.parametrize("lacking", list(LACKING))
def test_a_host_that_does_not_show_what_is_required_starts_nothing(path, lacking):
    assert lacking in REQUIRED
    host = Host([("return", 0)], **LACKING[lacking])
    found, trials, _ = entry(path, host)
    assert found.outcome.status == "refused" and host.started() == [] and trials == []
    assert found.halted is False  # refused before anything was opened: the book goes on


def test_the_system_is_off_unless_switched_on(path):
    host = Host([("return", 0)])
    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1"), wanted.task, SHA, "run-1")
    book = TrialBook(path)
    found = run_t0(wanted, book, "a", Budget(10, 3), ROLES, nothing, supervisor=watcher, meter=lambda: (1.0, 0.0),
                   clock=lambda: host.now / S, cores=lambda: 1)
    assert found.outcome == Outcome("refused", "supervisor_missing") and host.started() == []
    book.close()


def test_what_this_process_spends_on_the_checks_before_the_trial_is_charged_with_it(path):
    """The entry reads the meter first of all; 300 ms go by in its checks before the guard would have started counting."""
    readings = []

    def own():
        readings.append(1)
        return 1.0 if len(readings) == 1 else 1.3

    host = Host([("ask",), ("spend", S // 2), ("return", 1)], [("return", 0)])
    found, trials, _ = entry(path, host, own=own)
    assert found.outcome == Outcome("completed", "completed", 1, 800) and trials[0][6] == 800  # 300 of its own and 500 of the group


# ------------------------------------------------------------- review 8133670177: the first reading stands


ONE = [("ask",), ("spend", S // 2), ("return", 1)]


def failing_first(then, bad=OSError):
    """A reader that fails (or says `bad`) the first time it is asked and answers as `then` does after it."""
    asked = []

    def read():
        asked.append(1)
        if len(asked) == 1:
            if type(bad) is type and issubclass(bad, Exception):
                raise bad
            return bad
        return then(len(asked))

    return read


def the_book(path):
    book = TrialBook(path)
    try:
        tables = {name for (name,) in book._db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        runs = book._db.execute("SELECT run_id, state FROM run").fetchall() if "run" in tables else []
        return book.trials(), book.started_once(), runs
    finally:
        book.close()


FIRST_READING = {
    "the meter fails once": {"own": "fail"},
    "the clock fails once": {"clock": "fail"},
    "both fail once": {"own": "fail", "clock": "fail"},
    "the meter says nothing once": {"own": None},
    "the meter says less than nothing once": {"own": -1.0},
    "the meter says no number once": {"own": float("nan")},
    "the clock says no number once": {"clock": float("inf")},
    "the clock says a word once": {"clock": "now"},
    "the meter fails for good": {"own": "always"},
    "the clock fails for good": {"clock": "always"},
}


@pytest.mark.parametrize("how", list(FIRST_READING))
@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize("fails_after_permit", [False, True])
def test_a_first_reading_that_failed_is_not_replaced_by_the_second_and_nothing_starts(path, how, first, fails_after_permit):
    host = Host([("ask",), ("spend", S // 2), ("done", "raised", None)] if fails_after_permit else ONE, [("return", 0)])

    def reader(what, then):
        if what == "always":
            def never():
                raise OSError
            return never
        return failing_first(then) if what == "fail" else failing_first(then, bad=what)

    more = {}
    if "own" in FIRST_READING[how]:
        more["own"] = reader(FIRST_READING[how]["own"], lambda n: 1.3)
    if "clock" in FIRST_READING[how]:
        more["clock"] = reader(FIRST_READING[how]["clock"], lambda n: 11.0 + host.now / S)  # eleven seconds went by at the door
    found, trials, _ = entry(path, host, first=first, **more)
    assert found.outcome == Outcome("refused", "quota_unknown") and found.halted is False and found.outside_ms is None
    assert host.started() == [] and host.channels == [] and trials == []  # no group, no permit, no trial
    assert the_book(path) == ([], [], [])  # nothing opened, the first start not taken, no run registered
    again = Host(ONE, [("return", 0)])  # reopened, with readers that answer: the book goes on, and the first start is still to take
    found, trials, _ = entry(path, again, run_id="run-2", first=first, own=failing_first(lambda n: 1.3, bad=1.0))
    assert found.outcome == Outcome("completed", "completed", 1, 800) and len(the_book(path)[1]) == int(first)


@pytest.mark.parametrize("script, outcome", [(ONE, ("completed", "completed", 1)),
                                             ([("ask",), ("spend", S // 2), ("done", "raised", None)], ("failed", "step_failed", 1))])
def test_the_300_of_the_checks_and_the_500_of_the_group_are_800_also_when_the_step_fails(path, script, outcome):
    host = Host(script, [("return", 0)])
    found, trials, _ = entry(path, host, own=failing_first(lambda n: 1.3, bad=1.0))
    assert (found.outcome.status, found.outcome.code) == outcome[:2] and found.outcome.cpu_ms == 800 == trials[0][6]
    assert (found.outside_ms, found.measured_ms) == (1000, 0) and found.kind_left_ms == 43_200_000 - 800 - 1000


def test_a_group_that_is_gone_is_counted_once_though_the_children_s_count_shows_it_too(path):
    """The made-up meter shows a finished group's use among the children, as the system would once it was waited for."""
    host = Host(ONE, ONE, [("return", 0)])
    found, trials, _ = entry(path, host)
    assert found.outcome.cpu_ms == 1000 == trials[0][6]  # two groups of 500, not 2000


# ---------------------------------------------------------- what the run costs after the trial's last reading


def test_what_this_process_spends_after_the_trial_is_settled_comes_off_the_share_too(path):
    spent = {"own": 1.0}

    def own():
        return spent["own"]

    host = Host(ONE, [("return", 0)])
    found, trials, _ = entry(path, host, own=failing_first(lambda n: spent["own"], bad=1.0),
                             settled=lambda: spent.update(own=spent["own"] + 0.2))
    assert own() == 1.2 and trials[0][6] == 500  # the trial: the group's 500
    assert (found.measured_ms, found.outside_ms) == (200, 1000)  # 200 measured; charged: the reserved second, which covers it
    assert found.kind_left_ms == 43_200_000 - 1500 and found.halted is False
    book = TrialBook(path)
    assert book._db.execute("SELECT * FROM tail").fetchall() == [("run-1", 1000, 0, 0)]
    book.close()
    # 300 at the door and 500 in the group are the trial's 800; 200 after the settling are within the reserved second
    spent = {"own": 1.0}
    readings = []

    def with_checks():
        readings.append(1)
        return 1.0 if len(readings) == 1 else 1.3 + (spent["own"] - 1.0)

    host = Host(ONE, [("return", 0)])
    found, trials, _ = entry(path, host, run_id="run-2", name="b", own=with_checks,
                             settled=lambda: spent.update(own=spent["own"] + 0.2))
    assert (trials[1][6], found.measured_ms, found.outside_ms) == (800, 200, 1000)
    assert found.kind_left_ms == 43_200_000 - 1500 - 1800


def test_the_next_run_is_held_against_a_share_that_the_earlier_runs_cost_outside_their_trials_too(path):
    book = TrialBook(path)
    from .test_t0_entry import earlier

    earlier(book, "cash:old", 43_190_000)
    book._db.execute("UPDATE tail SET ms = 500")  # that run cost half a second outside its trial
    book.close()
    host = Host(ONE, [("return", 0)])
    found, _, _ = entry(path, host, budget=Budget(10, 3))  # ten seconds asked, 9.5 left
    assert found.outcome == Outcome("refused", "share_exhausted") and found.kind_left_ms == 9500 and host.started() == []
    found, trials, _ = entry(path, host, budget=Budget(9, 3))
    assert found.outcome.status == "completed" and len(trials) == 2


@pytest.mark.parametrize("bad", [OSError, None, 0.5, float("nan")], ids=["fails", "nothing", "gone back", "no number"])
def test_a_run_whose_last_reading_is_not_had_is_not_cleared(path, bad):
    state = {"settled": False}

    def own():
        if state["settled"]:
            if type(bad) is type:
                raise bad
            return bad
        return 1.0

    host = Host(ONE, [("return", 0)])
    found, _, _ = entry(path, host, own=own, settled=lambda: state.update(settled=True))
    assert found.halted is True and found.kind_left_ms is None and found.outside_ms is None
    assert the_book(path)[2] == [("run-1", "ended")]
    late = Host(ONE)
    again, trials, _ = entry(path, late, name="b", run_id="run-2")
    assert again.outcome == Outcome("refused", "halted") and late.started() == [] and len(trials) == 1


def test_a_run_whose_trial_the_guard_refused_is_charged_all_it_spent_since_the_door(path):
    host = Host(ONE, cores=(0,))
    readings = []

    def own():
        readings.append(1)
        return 1.0 if len(readings) == 1 else 1.25

    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    book = TrialBook(path)
    found = run_t0(wanted, book, "a", SMALL, ROLES, nothing, supervisor=watcher, meter=lambda: (own(), 0.0),
                   clock=lambda: host.now / S, cores=lambda: 2)
    assert found.outcome == Outcome("refused", "cores_unbound") and found.halted is False and book.trials() == []
    assert (found.measured_ms, found.outside_ms) == (250, 1000) and found.kind_left_ms == 43_200_000 - 1000 and host.started() == []
    book.close()


def test_a_tail_of_no_run_or_a_cleared_run_without_one_stops_the_book(path):
    for change in ("INSERT INTO tail VALUES ('run-7', 5, 0, 0)", "UPDATE tail SET over = 2", "UPDATE tail SET held = 1", "UPDATE tail SET held = 2", "DELETE FROM tail", "UPDATE tail SET ms = -1", "UPDATE tail SET ms = 'x'"):
        where = path + str(abs(hash(change)))
        entry(where, Host(ONE, [("return", 0)]))
        book = TrialBook(where)
        book._db.execute(change)
        book.close()
        late = Host(ONE)
        found, _, _ = entry(where, late, name="b", run_id="run-2")
        assert found.outcome.status == "refused" and found.halted is True and late.started() == []


# ----------------------------------------------- an adapter in this process that does call the callback


class Called:
    """One call of the step, made in this process (a thread, no process): it asks through the channel as a worker would."""

    def __init__(self, sim, step, args, cost):
        import queue
        import threading

        self.sim, self.cost, self.cpu, self.answers, self.kills, self.alive = sim, cost, 0.0, [], 0, True
        self.out, self.back = queue.Queue(), queue.Queue()

        def permit():
            self.out.put(("ask",))
            said = self.back.get(timeout=5)
            if said is None:
                raise SystemExit
            return said

        def work():
            try:
                value = step(args[0], args[1], args[2], permit)
            except BaseException:  # noqa: BLE001 - whatever stops the step is reported as a worker's failure
                self.out.put(("done", "raised", None))
            else:
                self.out.put(("done", "returned", value))

        threading.Thread(target=work, daemon=True).start()

    def poll(self, timeout_us):
        event = self.out.get(timeout=5)
        if event[0] == "done":
            self.alive = False
        return event

    def answer(self, yes):
        self.answers.append(yes)
        if yes is True:
            self.cpu, self.sim.now = self.cpu + self.cost, self.sim.now + self.cost  # a hand it may train costs this much
        self.back.put(yes)

    def cpu_us(self):
        return round(self.cpu * S)

    def kill(self):
        self.kills, self.alive = self.kills + 1, False
        self.back.put(None)

    def gone(self):
        return not self.alive


class Inside(Sim):
    def __init__(self, cost=0.25):
        super().__init__()
        self.cost = cost

    def spawn(self, step, args):
        self.groups.append(Called(self, step, args, self.cost))
        return self.groups[-1]


def inside(path, step, budget=SMALL, sim=None):
    sim = sim or Inside()
    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True)
    book = TrialBook(path)
    try:
        found = run_t0(wanted, book, "a", budget, ROLES, step, supervisor=supervisor(sim, task=wanted.task, version=SHA),
                       meter=sim.meter, clock=sim.clock, cores=lambda: 1)
        return found, sim, book.trials()
    finally:
        book.close()


def test_the_empty_callback_is_called_with_the_training_s_seeds_and_opponents_and_returns_the_hands_it_was_permitted(path):
    calls = []

    def counted(request, train_seeds, train_opponents, permit):
        calls.append((request, train_seeds, train_opponents))
        done = nothing(request, train_seeds, train_opponents, permit)
        calls.append(done)
        return done

    found, sim, trials = inside(path, counted)
    assert found.outcome.status in ("completed", "stopped") and found.outcome.hands == 3 == trials[0][5]  # the budget's three
    assert all(call[1:] == ((1, 2, 3), ("station-a",)) for call in calls[::2]) and len(calls) == 2 * len(sim.groups) > 0
    assert sum(calls[1::2]) == 3 == sum(answers.count(True) for answers in (g.answers for g in sim.groups))  # returned: permitted
    assert found.outcome.cpu_ms == 750 and found.halted is False


def test_the_empty_callback_stops_at_the_first_permit_that_is_refused():
    answers, asked = iter([True, True, False, True]), []

    def permit():
        asked.append(1)
        return next(answers)

    assert nothing(3, (1,), ("a",), permit) == 2 and len(asked) == 3  # it did not ask again after the refusal


def test_a_callback_that_raises_after_a_permit_fails_the_run_which_is_charged_and_booked(path):
    def breaks(request, train_seeds, train_opponents, permit):
        permit()
        raise RuntimeError("no")

    found, sim, trials = inside(path, breaks)
    assert (found.outcome.status, found.outcome.code) == ("failed", "step_failed") and len(sim.groups) == 1
    assert trials[0][6] == 250 and trials[0][5] == 1 == found.outcome.hands  # the hand it was permitted is charged and booked


def test_a_callback_that_claims_more_hands_than_it_was_permitted_is_not_believed(path):
    def claims(request, train_seeds, train_opponents, permit):
        permit()
        return 2

    found, _, _ = inside(path, claims)
    assert found.outcome.status == "failed" and found.outcome.hands == 0


def test_a_callback_that_never_asks_trains_nothing(path):
    found, sim, trials = inside(path, lambda request, seeds, opponents, permit: 0)
    assert found.outcome == Outcome("completed", "completed", 0, 0) and len(sim.groups) == 1 and trials[0][5] == 0


# ------------------------------------------- review 8134065724: the whole run against the whole budget


def overrun(path, tail_ms, script=ONE, wall_s=0.0, first=False, budget=None, used=43_198_000):
    """A cash book with `used` ms gone; one run whose process spends `tail_ms` (and `wall_s` of the clock) after the settling."""
    from .test_t0_entry import earlier

    book = TrialBook(path)
    earlier(book, "cash:old", used)
    book.close()
    spent, late = {"own": 1.0}, {"wall": 0.0}
    host = Host(script, [("return", 0)])

    def settled():
        spent["own"] += tail_ms / 1000
        late["wall"] += wall_s

    found, trials, _ = entry(path, host, budget=budget or Budget(2, 3), own=lambda: spent["own"], settled=settled, first=first,
                             clock=lambda: host.now / S + late["wall"])
    book = TrialBook(path)
    tail = book._db.execute("SELECT ms, over FROM tail WHERE run_id = 'run-1'").fetchall()
    state = book._db.execute("SELECT state FROM run WHERE run_id = 'run-1'").fetchall()
    marks = book.started_once()
    book.close()
    return found, trials[-1], tail, state, marks


@pytest.mark.parametrize("tail_ms, left, over", [(1499, 1, False), (1500, 0, False), (1501, -1, True)])
@pytest.mark.parametrize("first", [False, True])
def test_a_run_whose_end_takes_it_over_its_budget_is_charged_in_full_and_is_no_success(path, tail_ms, left, over, first):
    found, trial, tail, state, marks = overrun(path, tail_ms, first=first)
    assert trial[1:] == ("completed", "completed", 1, 3, 1, 500)  # the trial: one second of the two, 500 ms used
    assert tail == [(tail_ms, int(over))] and found.outside_ms == tail_ms  # written as it was, not cut to fit
    assert found.over is over and found.kind_left_ms == left and found.halted is False and state == [("cleared",)]
    assert len(marks) == int(first)  # the first start stays taken either way
    late = Host(ONE)
    again, _, _ = entry(path, late, name="b", run_id="run-2")  # reopened: the next cash run finds what is truly left
    assert again.outcome == Outcome("refused", "share_exhausted") and again.kind_left_ms == left and late.started() == []


def test_the_single_run_s_limit_holds_with_all_the_share_left(path):
    for tail_ms, over in ((1500, False), (1501, True)):
        found, _, tail, _, _ = overrun(path + str(tail_ms), tail_ms, used=0)
        assert found.over is over and tail == [(tail_ms, int(over))] and found.kind_left_ms == 43_200_000 - 500 - tail_ms


@pytest.mark.parametrize("wall_s, over", [(1.4, False), (1.6, True)])
def test_the_wall_clock_alone_takes_a_run_over(path, wall_s, over):
    found, _, tail, _, _ = overrun(path, 0, wall_s=wall_s, used=0)  # no processor time after the trial, only time going by
    assert found.over is over and tail == [(1000, int(over))] and (found.measured_ms, found.outside_ms) == (0, 1000)


def test_a_run_that_failed_and_then_went_over_is_both(path):
    found, trial, tail, state, _ = overrun(path, 1501, script=[("ask",), ("spend", S // 2), ("done", "raised", None)], used=0)
    assert trial[1:3] == ("failed", "step_failed") and trial[6] == 500 and tail == [(1501, 1)] and found.over is True
    assert state == [("cleared",)] and found.halted is False


def test_what_the_trial_really_used_and_what_was_held_back_for_it_are_two_numbers(path):
    """A trial stopped at its limit is booked its limit - the budget less the reserve - and the run is not over for that."""
    found, trial, tail, _, _ = overrun(path, 0, script=[("ask",), ("spend", 9000 * S)], used=0, budget=Budget(10, 3))
    assert trial[3] == 9 and trial[6] >= 9000 and found.outcome.status in ("stopped", "failed")
    assert tail[0][0] == 1000 and found.measured_ms == 0  # charged: what the trial was booked, and the reserved second
    assert found.over is True  # by the clock: the made-up worker ran 9000 seconds in one stretch


def test_a_budget_that_leaves_the_trial_nothing_after_the_reserve_starts_nothing(path):
    host = Host(ONE)
    found, trials, _ = entry(path, host, budget=Budget(1, 3))
    assert found.outcome == Outcome("refused", "bad_budget") and host.started() == [] and trials == []


# ------------------------------------- review 8134448417: the clearing's own cost, in the book


def clearing(path, cpu_ms=0, wall_s=0.0, fail=None, during=None, used=43_197_500, budget=None, first=False, on="clear"):
    """One cash run (a group of 500 ms, nothing after the settling) whose holding or clearing transaction costs
    `cpu_ms` of this process and `wall_s` of the clock; `fail` makes the meter fail from then on; `during` is called
    in the window between the holding and the clearing."""
    import training.t0_entry as module

    from .test_t0_entry import earlier

    book = TrialBook(path)
    earlier(book, "cash:old", used)
    book.close()
    spent = {"own": 1.0, "wall": 0.0, "broken": False}
    host = Host(ONE, [("return", 0)])
    real = module._change

    def change(book_, *statements):
        clears = len(statements) == 2
        if clears and during:
            during()
        done = real(book_, *statements)
        if (on == "clear" and clears) or (on == "hold" and "INSERT INTO tail" in statements[0][0]):
            spent["own"] += cpu_ms / 1000
            spent["wall"] += wall_s
            spent["broken"] = fail is not None
        return done

    def own():
        if spent["broken"]:
            raise fail
        return spent["own"]

    module._change = change
    try:
        found, _, _ = entry(path, host, budget=budget or Budget(2, 3), own=own, first=first,
                              clock=lambda: host.now / S + spent["wall"])
    finally:
        module._change = real
    book = TrialBook(path)
    tail = book._db.execute("SELECT ms, over, held FROM tail WHERE run_id = 'run-1'").fetchall()
    state = book._db.execute("SELECT state FROM run WHERE run_id = 'run-1'").fetchall()
    book.close()
    return found, tail, state


def next_run(path, budget=None):
    late = Host(ONE, [("return", 0)])
    found, _, _ = entry(path, late, name="b", run_id="run-2", budget=budget or Budget(2, 3))
    return found, late


@pytest.mark.parametrize("cpu_ms", [0, 1, 700, 1000])
def test_the_clearing_is_paid_for_out_of_the_reserve_before_anyone_can_be_given_what_is_left(path, cpu_ms):
    """43196500 used, two seconds asked, the group takes 500, the clearing alone costs `cpu_ms`: the run is charged its
    500 and the reserved second whatever the clearing cost within it, and that is in the book when the run is cleared."""
    found, tail, state = clearing(path, cpu_ms, used=43_196_500)
    assert (found.measured_ms, found.outside_ms, found.kind_left_ms) == (cpu_ms, 1000, 2000)
    assert found.over is False and found.halted is False and tail == [(1000, 0, 0)] and state == [("cleared",)]
    again, late = next_run(path)  # reopened: the two seconds that are left are truly left
    assert again.outcome.status == "completed" and late.started() != []


@pytest.mark.parametrize("cpu_ms", [0, 1])
def test_with_the_review_s_43197500_used_the_next_two_seconds_are_refused_whatever_the_clearing_cost(path, cpu_ms):
    found, tail, _ = clearing(path, cpu_ms)
    assert found.kind_left_ms == 1000 and tail == [(1000, 0, 0)]
    again, late = next_run(path)
    assert again.outcome == Outcome("refused", "share_exhausted") and again.kind_left_ms == 1000 and late.started() == []


def test_a_clearing_that_costs_more_than_the_reserve_had_left_holds_the_run_again_and_stops_the_book(path):
    found, tail, state = clearing(path, 1001, used=0)
    assert found.halted is True and found.kind_left_ms is None and tail == [(1001, 0, 1)] and state == [("cleared",)]
    again, late = next_run(path)
    assert again.outcome == Outcome("refused", "halted") and late.started() == []


def test_what_the_holding_cost_is_measured_and_within_the_reserve(path):
    found, tail, _ = clearing(path, 3, on="hold")
    assert tail == [(1000, 0, 0)] and (found.measured_ms, found.outside_ms) == (3, 1000)


@pytest.mark.parametrize("fail", [OSError, ValueError])
def test_a_clearing_after_which_the_meter_cannot_be_read_stops_the_book(path, fail):
    found, tail, _ = clearing(path, 1, fail=fail)
    assert found.halted is True and found.kind_left_ms is None and found.outside_ms is None
    assert tail == [(1000, 0, 1)]  # held again: what the run cost in the end is not known
    again, late = next_run(path)
    assert again.outcome == Outcome("refused", "halted") and again.halted is True and late.started() == []


@pytest.mark.parametrize("on", ["hold", "clear"])
@pytest.mark.parametrize("wall_s, over", [(0.751, False), (1.5, False), (1.501, True)])
def test_over_is_what_was_measured_by_the_clock_and_never_what_was_reserved(path, on, wall_s, over):
    """The group took half a second of the clock. Time that only goes by, during the holding or the clearing, counts
    once: 0.5 + 1.5 is the two seconds, 0.5 + 1.501 is over."""
    found, tail, state = clearing(path, 0, wall_s=wall_s, used=0, on=on)
    assert found.over is over and tail == [(1000, int(over), 0)] and state == [("cleared",)] and found.halted is False
    assert found.measured_ms == 0


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("how", ["asks", "answer lost", "interrupted"])
def test_once_the_run_is_cleared_the_book_holds_all_it_will_ever_be_charged(path, journal, how):
    """The review's case: B asks after the clearing is committed and before A has read anything again."""
    import sqlite3

    import training.t0_entry as module

    from .test_t0_entry import earlier

    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    earlier(book, "cash:old", 43_197_500)
    book.close()
    spent, seen = {"own": 1.0}, {}
    host = Host(ONE, [("return", 0)])
    real = module._change

    def change(book_, *statements):
        done = real(book_, *statements)
        if len(statements) == 2:  # the clearing is committed; A has not read again
            spent["own"] += 0.001
            other = sqlite3.connect(path)
            seen["book"] = other.execute("SELECT state FROM run WHERE run_id = 'run-1'").fetchall(), other.execute(
                "SELECT ms, over, held FROM tail WHERE run_id = 'run-1'").fetchall()
            other.close()
            late = Host(ONE, [("return", 0)])
            seen["b"], _, _ = entry(path, late, name="b", run_id="run-2", budget=Budget(2, 3))
            seen["started"] = late.started()
            if how == "answer lost":
                return False
            if how == "interrupted":
                raise KeyboardInterrupt
        return done

    module._change = change
    try:
        if how == "interrupted":
            with pytest.raises(KeyboardInterrupt):
                entry(path, host, own=lambda: spent["own"], first=True, budget=Budget(2, 3))
            found = None
        else:
            found, _, _ = entry(path, host, own=lambda: spent["own"], first=True, budget=Budget(2, 3))
    finally:
        module._change = real
    assert seen["book"] == ([("cleared",)], [(1000, 0, 0)])  # cleared, and charged the reserved second with it
    assert seen["b"].outcome == Outcome("refused", "share_exhausted") and seen["b"].kind_left_ms == 1000 and seen["started"] == []
    if found is not None:  # an answer that was lost is looked up: the book says cleared, and so does A
        assert found.halted is False and (found.measured_ms, found.outside_ms, found.kind_left_ms) == (1, 1000, 1000)
    again, late = next_run(path)  # reopened
    assert again.outcome == Outcome("refused", "share_exhausted") and again.kind_left_ms == 1000 and late.started() == []
    assert len(the_book(path)[1]) == 1  # the first start stays taken
    book = TrialBook(path)
    assert sum(row[6] for row in book.trials()) + book._db.execute("SELECT sum(ms) FROM tail").fetchone()[0] == 43_199_000
    book.close()


def test_a_stop_that_cannot_be_written_after_a_failed_last_reading_is_still_reported_as_a_stop(path):
    import training.t0_entry as module

    spent = {"broken": False}
    host = Host(ONE, [("return", 0)])
    real = module._change

    def change(book_, *statements):
        if spent["broken"]:
            return False  # the holding-again cannot be written
        done = real(book_, *statements)
        spent["broken"] = len(statements) == 2
        return done

    def own():
        if spent["broken"]:
            raise OSError
        return 1.0

    module._change = change
    try:
        found, _, _ = entry(path, host, own=own)
    finally:
        module._change = real
    assert found.halted is True and found.kind_left_ms is None  # told at once; the book has the reserve charged, not less
    book = TrialBook(path)
    assert book._db.execute("SELECT ms, over, held FROM tail").fetchall() == [(1000, 0, 0)]
    book.close()


def test_another_connection_that_asks_between_the_holding_and_the_clearing_is_stopped(path):
    seen = {}

    def during():
        other = Host(ONE)
        seen["b"], _, _ = entry(path, other, name="b", run_id="run-2")
        seen["started"] = other.started()
        book = TrialBook(path)
        seen["tail"] = book._db.execute("SELECT ms, over, held FROM tail WHERE run_id = 'run-1'").fetchall()
        book.close()

    found, tail, state = clearing(path, 0, during=during)
    assert seen["b"].outcome == Outcome("refused", "halted") and seen["started"] == []
    assert seen["tail"] == [(1500, 0, 1)]  # all that was left of the run's two seconds, held
    assert found.halted is False and tail == [(1000, 0, 0)] and state == [("cleared",)]  # and A, settled, gives the rest back


def test_a_run_left_between_the_holding_and_the_clearing_stops_the_book_after_reopening(path):
    def during():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        clearing(path, 0, during=during)
    book = TrialBook(path)
    assert book._db.execute("SELECT ms, over, held FROM tail WHERE run_id = 'run-1'").fetchall() == [(1500, 0, 1)]
    assert book._db.execute("SELECT state FROM run WHERE run_id = 'run-1'").fetchall() == [("ended",)]
    book.close()
    again, late = next_run(path)
    assert again.outcome == Outcome("refused", "halted") and late.started() == []


@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize("budget, code", [(Budget(1801, 3), "over_limit"), (Budget(1800, 1001), "over_limit"),
                                          (Budget(1800, 3, 2), "over_limit"), (Budget(1, 3), "bad_budget")])
def test_the_limits_hold_for_the_budget_as_asked_before_anything_is_registered(path, first, budget, code):
    host = Host([("ask",), ("spend", 1800 * S), ("return", 1)])
    found, trials, _ = entry(path, host, budget=budget, first=first)
    assert found.outcome == Outcome("refused", code) and host.started() == [] and trials == [] and the_book(path) == ([], [], [])


def test_the_largest_lawful_budget_gives_the_trial_1799_seconds(path):
    host = Host([("ask",), ("spend", 1799 * S), ("return", 1)], [("return", 0)])
    found, trials, _ = entry(path, host, budget=Budget(1800, 3), first=True)
    assert trials[0][3] == 1799 and trials[0][6] == 1_799_000 and found.over is False
