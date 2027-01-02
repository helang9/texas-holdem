"""CASH-02A: the entry over the control-group system on a made-up host, with a callback that does nothing.

Issue #1, comment 8132134110. No file of the machine is read and no process is started: the host is the dict
of `test_cgroup_system`. What a real host must still show is listed in `training/t0_entry.py`.
"""

import pytest

from training.cgroup_system import CgroupSystem
from training.group_supervisor import REQUIRED, GroupSupervisor
from training.t0_entry import Plan
from training.t0_entry import run_t0 as entry_t0
from training.trial_guard import Budget, Outcome, TrialBook

from .test_cgroup_system import ROLES, ROOT, S
from .test_cgroup_system import Host as MadeUp
from .test_group_supervisor import Sim, supervisor
from .test_t0_entry import continued


class Host(MadeUp):
    def shared(self, path):
        """One worker was made for a group and no other child: what all of them come to is the one's (CASH-11A). Without this
        answer the record of every call says `wait_unknown`, and no entry begins on a book that has such a call."""
        return self.waited(path)


def run_t0(*args, **more):
    """`run_t0` as these tests ask it. A test that gives a meter and says nothing of the outer start is given one
    of this fixture's own, apart from the meter - which is not asked for it: where the book's meter was left
    (the highest reading kept there, or handed over), and nothing in a book that has none."""
    if "meter" in more and "outer_meter" not in more and "outer_start" not in more:
        left = where_the_book_stands(getattr(args[0], "book_path", None))
        more["outer_meter"] = lambda: left
    return entry_t0(*args, **more)


def where_the_book_stands(path):
    import sqlite3

    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            left = db.execute("SELECT max(own), max(children) FROM (SELECT own, children FROM handover UNION ALL "
                              "SELECT own, children FROM highest)").fetchone()
        finally:
            db.close()
    except (sqlite3.Error, TypeError):
        return (0.0, 0.0)
    return (0.0, 0.0) if None in left else (float(left[0]), float(left[1]))


SHA = "d" * 40
pytestmark = pytest.mark.usefixtures("stand_in_calls")  # most runs before the one in question are written by hand, or by a stand-in that keeps no record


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

    host.shown = True  # CASH-04C: this meter counts the groups that are gone - they were waited for

    def meter():  # this process's own time, and what groups that are gone have used
        return own(), sum(used for folder, used in host.used.items() if not host.members[folder]) / S

    try:
        # the outer start is this fake process's count as it stands before the entry: in a scripted meter, its first line
        one = continued(path, meter)
        found = run_t0(wanted, book, name, budget, ROLES, step, supervisor=watcher, meter=one, outer_meter=lambda: one(),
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
    assert found.kind_left_ms == 43_200_000 - 1000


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
    assert found.outside_ms == 0 and found.kind_left_ms == 43_200_000 - 800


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
    assert found.outside_ms == 200 and found.kind_left_ms == 43_200_000 - 700 and found.halted is False
    book = TrialBook(path)
    assert book._db.execute("SELECT * FROM tail").fetchall() == [("run-1", 200, 0, 2)]
    book.close()
    # 300 at the door, 500 in the group, 200 after the settling: 1000 of the share
    spent = {"own": 1.0}
    readings = []

    def with_checks():
        readings.append(1)
        return 1.0 if len(readings) == 1 else 1.3 + (spent["own"] - 1.0)

    host = Host(ONE, [("return", 0)])
    found, trials, _ = entry(path, host, run_id="run-2", name="b", own=with_checks,
                             settled=lambda: spent.update(own=spent["own"] + 0.2))
    assert (trials[1][6], found.outside_ms) == (800, 200) and found.kind_left_ms == 43_200_000 - 700 - 1000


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
                   outer_meter=lambda: (own(), 0.0), clock=lambda: host.now / S, cores=lambda: 2)
    assert found.outcome == Outcome("refused", "cores_unbound") and found.halted is False and book.trials() == []
    assert found.outside_ms == 250 and found.kind_left_ms == 43_200_000 - 250 and host.started() == []
    book.close()


def test_a_tail_of_no_run_or_a_cleared_run_without_one_stops_the_book(path):
    for change in ("INSERT INTO tail VALUES ('run-7', 5, 0, 0)", "UPDATE tail SET over = 2", "UPDATE tail SET held = 1", "UPDATE tail SET held = 3", "UPDATE tail SET held = 0", "DELETE FROM handover",
                   "INSERT INTO handover VALUES ('run-7', 1.0, 0.0, 5)", "UPDATE handover SET limit_ms = 0", "UPDATE handover SET own = -1", "DELETE FROM tail", "UPDATE tail SET ms = -1", "UPDATE tail SET ms = 'x'"):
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

    def waited_us(self):
        return 0 if self.alive else round(self.cpu * S)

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
                       meter=sim.meter, outer_meter=lambda: sim.meter(), clock=sim.clock, cores=lambda: 1)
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
    assert found.over is over and found.kind_left_ms == left and found.halted is False and state == [("ended",)]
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
    assert found.over is over and tail == [(0, int(over))] and found.outside_ms == 0


def test_a_run_that_failed_and_then_went_over_is_both(path):
    found, trial, tail, state, _ = overrun(path, 1501, script=[("ask",), ("spend", S // 2), ("done", "raised", None)], used=0)
    assert trial[1:3] == ("failed", "step_failed") and trial[6] == 500 and tail == [(1501, 1)] and found.over is True
    assert state == [("ended",)] and found.halted is False


def test_what_the_trial_really_used_and_what_was_held_back_for_it_are_two_numbers(path):
    """A trial stopped at its limit is booked its limit - the budget less the reserve - and the run is not over for that."""
    found, trial, tail, _, _ = overrun(path, 0, script=[("ask",), ("spend", 9000 * S)], used=0, budget=Budget(10, 3))
    assert trial[3] == 9 and trial[6] >= 9000 and found.outcome.status in ("stopped", "failed")
    assert tail[0][0] == 0 and found.outside_ms == 0


def test_a_budget_that_leaves_the_trial_nothing_after_the_reserve_starts_nothing(path):
    host = Host(ONE)
    found, trials, _ = entry(path, host, budget=Budget(1, 3))
    assert found.outcome == Outcome("refused", "bad_budget") and host.started() == [] and trials == []


# ------------------------- reviews 8134448417, 8134700493, 8135039446: nothing is given out before it is settled


def stage_of(statements):
    """Which step of the end of a run a change is: the holding, a writing of the measure, or the release."""
    first = statements[0][0]
    if "DELETE FROM handover" in statements[-1][0]:
        return "taken back"
    if any("INSERT INTO handover" in sql for sql, _ in statements):
        return "settle"
    return "hold" if "INSERT INTO tail" in first else "measure" if "SET ms" in first else None


def ending(path, costs=None, wall=None, fail_after=None, at=None, used=43_197_500, budget=None, first=False, settle_ms=0,
           journal=None, lose=None):
    """One cash run (a group of 500 ms; `settle_ms` of this process after the settling) whose steps at the end cost
    this process `costs[stage]` ms each time they are made and take `wall[stage]` s of the clock. `fail_after` makes
    the meter fail once that stage was made; `at[stage]()` is called when that stage has been committed; `lose` is a
    stage whose answer is lost after it was committed."""
    import training.t0_entry as module

    from .test_t0_entry import earlier

    costs, wall, at = ({} if costs is None else costs), ({} if wall is None else wall), at or {}
    book = TrialBook(path)
    if journal:
        book._db.execute(f"PRAGMA journal_mode = {journal}")
    earlier(book, "cash:old", used)
    book.close()
    spent = {"own": 1.0, "wall": 0.0, "broken": False, "made": []}
    host = Host(ONE, [("return", 0)])
    real = module._change

    def change(book_, *statements):
        done = real(book_, *statements)
        stage = stage_of(statements)
        spent["made"].append(stage)
        spent["own"] += costs.get(stage, 0) / 1000
        spent["wall"] += wall.get(stage, 0.0)
        spent["broken"] = spent["broken"] or (stage is not None and stage == fail_after)
        if stage in at:
            at[stage]()
        return False if stage == lose else done

    def own():
        if spent["broken"]:
            raise OSError
        return spent["own"]

    module._change = change
    try:
        found, _, _ = entry(path, host, budget=budget or Budget(2, 3), own=own, first=first,
                            settled=lambda: spent.update(own=spent["own"] + settle_ms / 1000),
                            clock=lambda: host.now / S + spent["wall"])
    finally:
        module._change = real
    return found, book_of(path), spent["made"]


def book_of(path, run_id="run-1"):
    book = TrialBook(path)
    try:
        return (book._db.execute("SELECT ms, over, held FROM tail WHERE run_id = ?", (run_id,)).fetchall(),
                book._db.execute("SELECT state FROM run WHERE run_id = ?", (run_id,)).fetchall())
    finally:
        book.close()


def next_run(path, budget=None, **more):
    late = Host(ONE, [("return", 0)])
    found, _, _ = entry(path, late, name="b", run_id="run-2", budget=budget or Budget(2, 3), **more)
    return found, late


def asks(path, seen):
    def ask():
        seen["book"] = book_of(path)
        seen["b"], late = next_run(path)
        seen["started"] = late.started()

    return ask


def test_the_end_of_a_run_is_held_measured_until_the_book_has_the_last_reading_and_only_then_released(path):
    found, (tail, state), made = ending(path)
    assert made == ["hold", "measure", "settle"]  # one writing: read again after it, nothing had moved
    assert tail == [(0, 0, 2)] and state == [("ended",)] and found.kind_left_ms == 2000 and found.outside_ms == 0


@pytest.mark.parametrize("cost, left", [(0, 2000), (1, 1999), (700, 1300)])
def test_what_the_writing_of_the_measure_costs_is_written_too_before_the_release(path, cost, left):
    """The review's case: 43197500 used, two seconds asked, the group takes 500. The writing of the measure costs
    `cost` ms the first time it is made."""
    spent = {"n": 0}

    class Once(dict):  # the cost falls on the first writing only; the second, which writes it down, costs nothing
        def get(self, stage, default=0):
            if stage == "measure":
                spent["n"] += 1
                return cost if spent["n"] == 1 else 0
            return default

    found, (tail, state), made = ending(path, costs=Once())
    assert made == (["hold", "measure", "settle"] if cost == 0 else ["hold", "measure", "measure", "settle"])
    assert tail == [(cost, 0, 2)] and state == [("ended",)] and found.outside_ms == cost and found.kind_left_ms == left
    again, late = next_run(path)  # reopened: two seconds are there only when the end cost nothing
    if cost == 0:
        assert again.outcome.status == "completed" and late.started() != []
    else:
        assert again.outcome == Outcome("refused", "share_exhausted") and again.kind_left_ms == left and late.started() == []


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("stage", ["hold", "measure"])
@pytest.mark.parametrize("settle_ms", [999, 1000])
def test_another_connection_that_asks_before_the_release_gets_no_permit(path, journal, stage, settle_ms):
    """The review's case: 43196500 used, A's settling takes a second (or 999 ms) and a writing at the end 1 ms more.
    B asks while A's measure is written but not released."""
    seen = {}
    found, (tail, state), _ = ending(path, used=43_196_500, settle_ms=settle_ms, costs={"hold": 1}, journal=journal,
                                     first=True, at={stage: asks(path, seen)})
    assert seen["b"].outcome == Outcome("refused", "halted") and seen["started"] == []  # whatever the numbers: not released
    assert seen["book"][1] == [("ended",)] and seen["book"][0][0][2] == 1  # held
    assert state == [("ended",)] and tail == [(settle_ms + 1, 0, 2)] and found.halted is False
    assert found.kind_left_ms == 43_200_000 - 43_196_500 - 500 - settle_ms - 1  # 1999, or 2000 when the settling took 999
    again, late = next_run(path)  # and B, once A is released, is judged on what is truly left
    if settle_ms == 999:
        assert again.outcome.status == "completed"
    else:
        assert again.outcome == Outcome("refused", "share_exhausted") and again.kind_left_ms == 1999 and late.started() == []
    assert len(the_book(path)[1]) == 1


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("stage", ["hold", "measure"])
def test_a_run_interrupted_before_its_release_stops_the_book_after_reopening(path, journal, stage):
    def interrupt():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        ending(path, used=43_196_500, settle_ms=1000, journal=journal, first=True, at={stage: interrupt})
    tail, state = book_of(path)
    assert state == [("ended",)] and tail[0][2] == 1 and len(the_book(path)[1]) == 1  # held, and the first start taken
    again, late = next_run(path)
    assert again.outcome == Outcome("refused", "halted") and late.started() == []


@pytest.mark.parametrize("stage", ["hold", "measure"])
def test_a_meter_that_fails_before_the_release_leaves_the_run_held(path, stage):
    found, (tail, state), made = ending(path, fail_after=stage)
    assert found.halted is True and found.kind_left_ms is None and found.outside_ms is None and "settle" not in made
    assert state == [("ended",)] and tail[0][2] == 1
    again, late = next_run(path)
    assert again.outcome == Outcome("refused", "halted") and late.started() == []


def test_a_measure_that_no_writing_ever_catches_up_with_leaves_the_run_held(path):
    found, (tail, state), made = ending(path, costs={"measure": 1})  # every writing of it costs another millisecond
    assert found.halted is True and "settle" not in made and made[:5] == ["hold"] + ["measure"] * 4  # (and then the stop's own holding)
    assert state == [("ended",)] and tail[0][2] == 1
    again, late = next_run(path)
    assert again.outcome == Outcome("refused", "halted") and late.started() == []


@pytest.mark.parametrize("lose", ["hold", "measure"])
def test_a_step_before_the_release_whose_answer_is_lost_leaves_the_run_held(path, lose):
    found, (tail, state), made = ending(path, lose=lose)
    assert found.halted is True and "settle" not in made and state == [("ended",)] and tail[0][2] == 1
    assert next_run(path)[0].outcome == Outcome("refused", "halted")


def test_a_release_whose_answer_is_lost_is_looked_up_once_and_found_made(path):
    found, (tail, state), _ = ending(path, lose="settle")
    assert found.halted is False and found.kind_left_ms == 2000 and tail == [(0, 0, 2)] and state == [("ended",)]


@pytest.mark.parametrize("read", ["nothing", "runs only", "tails only", "raises"])
def test_a_lost_release_that_cannot_be_looked_up_whole_is_reported_as_a_stop_and_nothing_is_raised(path, read, monkeypatch):
    import training.t0_entry as module

    real = module._released
    answers = {"nothing": lambda r: (None, None, None), "runs only": lambda r: (r[0], None, None), "tails only": lambda r: (None, r[1], None)}
    monkeypatch.setattr(module, "_released", (lambda book: (None, None, None)) if read == "raises" else lambda book: answers[read](real(book)))
    found, _, _ = ending(path, lose="settle")
    assert found.halted is True and found.kind_left_ms is None  # told as a stop: what the book says was not read


def test_the_release_changes_no_number(path):
    seen = {}
    ending(path, settle_ms=7, costs={"hold": 2}, at={"measure": lambda: seen.update(before=book_of(path))})
    tail, _ = book_of(path)
    assert seen["before"][0][-1][:2] == tail[0][:2] == (9, 0) and (seen["before"][0][0][2], tail[0][2]) == (1, 2)


@pytest.mark.parametrize("stage", ["hold", "measure"])
@pytest.mark.parametrize("wall_s, over", [(0.751, False), (1.5, False), (1.501, True)])
def test_over_is_what_the_clock_measured_once(path, stage, wall_s, over):
    """The group took half a second of the clock. Time that only goes by during a step at the end counts once: 0.5 +
    1.5 is the two seconds, 0.5 + 1.501 is over."""
    spent = {"n": 0}

    class Once(dict):
        def get(self, name, default=0.0):
            if name == stage:
                spent["n"] += 1
                return wall_s if spent["n"] == 1 else 0.0
            return default

    found, (tail, state), _ = ending(path, wall=Once(), used=0)
    assert found.over is over and tail == [(0, int(over), 2)] and state == [("ended",)] and found.halted is False


@pytest.mark.parametrize("settle_ms, over", [(1500, False), (1501, True)])
def test_over_is_what_the_meter_measured(path, settle_ms, over):
    found, (tail, _), _ = ending(path, settle_ms=settle_ms, used=0)
    assert found.over is over and tail == [(settle_ms, int(over), 2)]  # 500 + 1500 are the two seconds


def test_runs_to_follow_must_be_free_when_this_one_is_registered(path):
    from .test_t0_entry import earlier

    book = TrialBook(path)
    earlier(book, "cash:later", 1000)
    book.close()
    for with_free, code in (((("old-cash:later", "cash:z"),), "later_run_started_before"),
                            ((("run-z", "cash:later"),), "later_trial_exists"), ((("run-z", "cash:z"),), None)):
        host = Host(ONE, [("return", 0)])
        book = TrialBook(path)
        wanted = Plan("cash", "CASH-02 host", SHA, "run-" + str(len(str(code))), path, enabled=True, first=True)
        watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id=wanted.run_id, enabled=True), wanted.task, SHA, wanted.run_id)
        found = run_t0(wanted, book, "n" + str(len(str(code))), Budget(2, 3), ROLES, nothing, supervisor=watcher, with_free=with_free,
                       meter=lambda: (1.0, 0.0), clock=lambda host=host: host.now / S, cores=lambda: 1)
        if code:
            assert found.outcome == Outcome("refused", code) and found.halted is False and host.started() == []
            assert book.started_once() == [] and len(book.trials()) == 1
        else:
            assert found.outcome.status == "completed", found.outcome
            assert len(book.started_once()) == 1
        book.close()


# ------------------------------------------ review 8135500423: a settled run is taken over by the next entry


def settled_run(path, spent, gap_ms=0, journal=None, used=43_196_500, settle_ms=1000, interrupt=False):
    """A: a first run of two seconds on the meter `spent`, 500 in its group and `settle_ms` after it, which settles
    and stays held. Marking itself settled costs `gap_ms` - after the last reading it wrote."""
    import training.t0_entry as module

    from .test_t0_entry import earlier

    book = TrialBook(path)
    if journal:
        book._db.execute(f"PRAGMA journal_mode = {journal}")
    earlier(book, "cash:old", used)
    book.close()
    real = module._change

    def change(book_, *statements):
        done = real(book_, *statements)
        if stage_of(statements) == "settle":
            spent["own"] += gap_ms / 1000
            if interrupt:
                raise KeyboardInterrupt
        return done

    module._change = change
    try:
        return entry(path, Host(ONE, [("return", 0)]), budget=Budget(2, 3), own=lambda: spent["own"], first=True,
                     settled=lambda: spent.update(own=spent["own"] + settle_ms / 1000))[0]
    finally:
        module._change = real


def follower(path, spent, settle_ms=0, name="b", run_id="run-2", budget=None, **more):
    late = Host(ONE, [("return", 0)])
    found, trials, _ = entry(path, late, name=name, run_id=run_id, budget=budget or Budget(2, 3), own=lambda: spent["own"],
                             settled=lambda: spent.update(own=spent["own"] + settle_ms / 1000), **more)
    return found, late, trials


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("settle_ms, over", [(1499, False), (1500, True)])
def test_what_a_settled_run_spent_after_its_last_reading_is_in_the_next_run_s_measure_once(path, journal, settle_ms, over):
    """The review's case: 43196500 used, A takes 500 and 1000 and has 2000 left; marking itself settled costs 1 ms more.
    B, of the same kind, is given its two seconds - and the millisecond is the first of them."""
    spent = {"own": 1.0}
    a = settled_run(path, spent, gap_ms=1, journal=journal)
    assert a.halted is False and (a.outside_ms, a.kind_left_ms) == (1000, 2000) and book_of(path) == ([(1000, 0, 2)], [("ended",)])
    b, late, trials = follower(path, spent, settle_ms=settle_ms)
    assert book_of(path) == ([(1000, 0, 0)], [("cleared",)])  # A: taken over once, and charged nothing again
    assert late.started() != [] and trials[-1][6] == 501  # the millisecond and the group's 500 are B's trial
    assert b.over is over and b.outside_ms == settle_ms and b.kind_left_ms == 2000 - 501 - settle_ms  # 501 + 1499 are the two seconds
    book = TrialBook(path)
    assert sum(row[6] for row in book.trials()) + book._db.execute("SELECT sum(ms) FROM tail").fetchone()[0] == 43_198_501 + settle_ms  # 43200000, or one more
    book.close()
    assert len(the_book(path)[1]) == 1


def test_with_999_after_the_trial_and_the_millisecond_the_next_run_has_its_two_seconds_whole(path):
    spent = {"own": 1.0}
    a = settled_run(path, spent, gap_ms=0, settle_ms=999)
    assert a.kind_left_ms == 2001
    b, _, trials = follower(path, spent, settle_ms=1500)
    assert trials[-1][6] == 500 and b.over is False and b.kind_left_ms == 1


def test_a_next_run_of_another_kind_starts_at_its_own_door_and_the_settled_run_pays_what_lies_before_it(path):
    spent = {"own": 1.0}
    settled_run(path, spent, gap_ms=1)
    b, _, trials = follower(path, spent, kind="mtt")
    assert trials[-1][6] == 500 and b.kind_left_ms == 36_000_000 - 500  # nothing of the cash run in the tournaments' share
    assert book_of(path) == ([(1001, 0, 0)], [("cleared",)])  # the millisecond is the cash run's own


def test_a_next_run_that_is_refused_leaves_the_settled_run_for_whoever_comes_after(path):
    spent = {"own": 1.0}
    settled_run(path, spent, gap_ms=1)
    b, late, _ = follower(path, spent, budget=Budget(3, 3))
    assert b.outcome == Outcome("refused", "share_exhausted") and b.kind_left_ms == 2000 and late.started() == []
    assert book_of(path) == ([(1000, 0, 2)], [("ended",)])  # as it was: not taken over by a run that did not start
    spent["own"] += 0.002  # and what the refused one spent is on the same meter
    c, _, trials = follower(path, spent, name="c", run_id="run-3")
    assert trials[-1][6] == 503 and c.halted is False and book_of(path) == ([(1000, 0, 0)], [("cleared",)])


def test_a_settled_run_is_taken_over_once_and_whoever_asks_meanwhile_gets_nothing(path):
    spent, seen = {"own": 1.0}, {}
    settled_run(path, spent, used=0)

    def asked():
        seen["c"], late, _ = follower(path, spent, name="c", run_id="run-3")
        seen["started"] = late.started()
        seen["book"] = book_of(path)

    b, _, _ = entry(path, Host(ONE, [("return", 0)]), name="b", run_id="run-2", budget=Budget(2, 3), own=lambda: spent["own"],
                    settled=asked)
    assert seen["c"].outcome == Outcome("refused", "halted") and seen["started"] == []  # B has it, and B is not done
    assert seen["book"] == ([(1000, 0, 0)], [("cleared",)]) and b.halted is False
    d, _, _ = follower(path, spent, name="d", run_id="run-4")  # reopened: B, settled, is taken over in its turn
    assert d.halted is False and book_of(path, "run-2")[1] == [("cleared",)] and book_of(path, "run-4")[1] == [("ended",)]


def test_the_last_run_stays_held_when_nobody_comes_after_it(path):
    spent = {"own": 1.0}
    settled_run(path, spent)
    for _ in range(2):  # also after reopening
        assert book_of(path) == ([(1000, 0, 2)], [("ended",)])
    book = TrialBook(path)
    assert book._db.execute("SELECT * FROM handover").fetchall() == [("run-1", 2.0, 0.5, 2000)]  # the reading it left, and its budget
    book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_a_run_interrupted_after_it_was_marked_settled_is_taken_over_with_what_the_marking_cost(path, journal):
    spent = {"own": 1.0}
    with pytest.raises(KeyboardInterrupt):
        settled_run(path, spent, gap_ms=1, journal=journal, interrupt=True)
    assert book_of(path) == ([(1000, 0, 2)], [("ended",)])  # whole and consistent: its last reading is beside it
    _, _, trials = follower(path, spent)
    assert trials[-1][6] == 501


def test_a_meter_that_is_behind_the_reading_left_is_not_that_meter_and_stops_the_book(path):
    spent = {"own": 1.0}
    settled_run(path, spent)
    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")
    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: (0.25, 0.0),
                   clock=lambda: late.now / S, cores=lambda: 1)
    book.close()
    # behind the highest reading the book keeps (which the settled run's own reading raised): a step back, and it stays noted
    assert found.outcome == Outcome("refused", "meter_went_back") and found.halted is True and late.started() == []
    assert book_of(path) == ([(1000, 0, 2)], [("ended",)])


@pytest.mark.parametrize("read", ["nothing", "raises"])
def test_a_settling_told_as_a_stop_is_a_stop_in_the_book_too(path, read, monkeypatch):
    import training.t0_entry as module

    monkeypatch.setattr(module, "_released", lambda book: (None, None, None))
    found, (tail, state), _ = ending(path, lose="settle")
    assert found.halted is True and found.stopped is True and tail == [(1500, 0, 1)] and state == [("ended",)]  # the mark taken back, the rest held
    again, late = next_run(path)  # reopened
    assert again.outcome == Outcome("refused", "halted") and late.started() == []


def direct(path, readings, run_id="run-2", name="b", kind="cash", budget=None, wait=True):
    """B, asked straight with a meter that shows `readings` in turn (the last one from then on): no helper in between."""
    late, shown = Host(ONE, [("return", 0)]), []
    book = TrialBook(path)
    if not wait:
        book._db.execute("PRAGMA busy_timeout = 0")
    wanted = Plan(kind, "CASH-02 host", SHA, run_id, path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id=run_id, enabled=True), wanted.task, SHA, run_id)

    def meter():
        shown.append(readings[min(len(shown), len(readings) - 1)])
        return shown[-1]

    try:
        # the outer start is what the script begins with: the script itself is not asked for it
        found = run_t0(wanted, book, name, budget or Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter,
                       outer_meter=lambda: readings[0], clock=lambda: late.now / S, cores=lambda: 1)
        return found, late, book.trials()
    finally:
        book.close()


BACK = {  # A left (2.0, 0.5). At the door, under the lock, at the first reading after the registration, and after
    "door ahead, own": [(3.001, 0.5), (2.0, 0.5), (2.0, 0.5)],
    "lock ahead, own": [(2.0, 0.5), (3.001, 0.5), (2.0, 0.5)],
    "door ahead, children": [(2.0, 1.501), (2.0, 0.5), (2.0, 0.5)],
    "lock ahead, children": [(2.0, 0.5), (2.0, 1.501), (2.0, 0.5)],
    "lock ahead, own, and up again": [(2.0, 0.5), (3.001, 0.5), (2.0, 0.5), (3.001, 0.5)],
    "door ahead, own, and up again": [(3.001, 0.5), (2.0, 0.5), (3.001, 0.5)],
    "one up and the other down": [(2.0, 0.5), (2.5, 0.5), (3.0, 0.4), (3.0, 0.5)],
}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("how", list(BACK))
def test_a_meter_that_goes_back_behind_anything_it_has_shown_gets_no_permit(path, journal, how):
    """Review 8136035430: where the cost starts and what has been seen are two things."""
    spent = {"own": 1.0}
    settled_run(path, spent, used=0, journal=journal)
    found, late, trials = direct(path, BACK[how])
    assert found.outcome.hands == 0 and found.halted is True and late.started() == [] and late.channels == []  # no group, no permit
    assert len(the_book(path)[1]) == 1  # A's mark kept
    if how.startswith("door"):  # seen under the lock, before anything was written: A is as it was
        assert found.outcome == Outcome("refused", "meter_went_back") and len(trials) == 2
        assert book_of(path) == ([(1000, 0, 2)], [("ended",)])
    else:  # seen after B was registered: B is in the book, not ended, and the book takes no more
        assert book_of(path, "run-2")[1] == [("pending",)]
        again, after, _ = direct(path, [(4.0, 0.5)], run_id="run-3", name="c")  # reopened, with a meter that holds
        assert again.outcome == Outcome("refused", "halted") and after.started() == []


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("door", [(3.001, 0.5), (2.0, 1.501)])
@pytest.mark.parametrize("kind", ["cash", "mtt"])
def test_between_the_reading_under_the_lock_and_the_note_in_the_book_nobody_else_can_be_registered(path, journal, door, kind):
    """Review 8136438798: the note is made before the reading and committed with it; the lock is never let go."""
    import sqlite3

    spent, seen, shown = {"own": 1.0}, {}, []
    settled_run(path, spent, journal=journal)
    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")

    def meter():
        shown.append(door if not shown else (2.0, 0.5))
        if len(shown) == 2:  # the reading under the lock: what can another connection do at this moment?
            seen["mine"] = book._db.in_transaction, book._db.execute("SELECT run_id, own, children FROM anomaly").fetchall()
            other = sqlite3.connect(path, timeout=0, isolation_level=None)
            seen["theirs"] = other.execute("SELECT count(*) FROM anomaly").fetchall()
            try:
                other.execute("BEGIN IMMEDIATE")
                seen["could write"] = True
            except sqlite3.OperationalError:
                seen["could write"] = False
            other.close()
        return shown[-1]

    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter, clock=lambda: late.now / S,
                   cores=lambda: 1)
    book.close()
    assert seen["mine"] == (True, [("run-2", *door)]) and seen["could write"] is False  # noted first, and under the lock
    assert seen["theirs"] == [(1,)]  # and the note was committed before: every other connection has it already
    assert found.outcome == Outcome("refused", "meter_went_back") and found.stopped is True and len(shown) == 2
    after, c, trials = direct(path, [(2.0, 0.5), (2.0, 0.5), (2.0, 0.5), (2.0, 1.0)], run_id="run-3", name="c", kind=kind)
    assert after.outcome == Outcome("refused", "halted") and c.started() == [] and c.channels == [] and len(trials) == 2
    assert book_of(path) == ([(1000, 0, 2)], [("ended",)]) and len(the_book(path)[1]) == 1


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_an_entry_that_cannot_make_the_note_does_not_read_under_the_lock_and_starts_nothing(path, journal):
    import sqlite3

    spent, shown = {"own": 1.0}, []
    settled_run(path, spent, journal=journal)
    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    book._db.execute("CREATE TABLE IF NOT EXISTS anomaly (seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, own REAL NOT NULL, children REAL NOT NULL)")
    book._db.set_authorizer(lambda action, one, *rest: sqlite3.SQLITE_IGNORE if (action, one) == (sqlite3.SQLITE_INSERT, "anomaly")
                            else sqlite3.SQLITE_OK)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")

    def meter():
        shown.append((3.001, 0.5) if not shown else (2.0, 0.5))
        return shown[-1]

    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter, clock=lambda: late.now / S,
                   cores=lambda: 1)
    assert found.outcome == Outcome("refused", "book_unverifiable") and found.halted is True and late.started() == []
    assert shown == [] and book._db.in_transaction is False  # the claim is not in the book: the meter was not read at all
    book.close()
    assert book_of(path) == ([(1000, 0, 2)], [("ended",)])


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("fault", ["the reading cannot be added", "the commit fails", "interrupted"])
@pytest.mark.parametrize("kind", ["cash", "mtt"])
def test_the_note_outlives_whatever_fails_after_the_meter_went_back(path, journal, fault, kind):
    """Review 8136641248: A left (2, 0.5). B shows (3.001, 0.5) at the door and (2, 0.5) under the lock, and then one
    thing fails on B's connection. The note was committed before the reading: C gets nothing, then and after."""
    import sqlite3

    spent, shown, commits = {"own": 1.0}, [], []
    settled_run(path, spent, journal=journal)
    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")

    def refuse(action, one, two, *rest):
        if fault == "the reading cannot be added" and (action, one) == (sqlite3.SQLITE_UPDATE, "anomaly"):
            commits.append(1)
            return sqlite3.SQLITE_DENY
        if fault == "the commit fails" and (action, one) == (sqlite3.SQLITE_TRANSACTION, "COMMIT"):
            commits.append(1)
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def meter():
        shown.append((3.001, 0.5) if not shown else (2.0, 0.5))
        if len(shown) == 2:  # the reading under the lock: the note's own commit is behind us; from here one thing fails
            book._db.set_authorizer(refuse)  # (set here, so that a statement prepared before is asked about again)
            if fault == "interrupted":
                raise KeyboardInterrupt
        return shown[-1]

    def ask():
        return run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter, clock=lambda: late.now / S,
                      cores=lambda: 1)

    if fault == "interrupted":
        with pytest.raises(KeyboardInterrupt):
            ask()
    else:
        found = ask()
        assert found.outcome == Outcome("refused", "meter_went_back") and found.halted is True and found.stopped is True
    assert book._db.in_transaction is False and late.started() == []
    assert fault == "interrupted" or len(commits) == 1  # the fault did strike, once
    book._db.set_authorizer(None)
    assert book._db.execute("SELECT run_id, own, children FROM anomaly").fetchall() == [("run-2", 3.001, 0.5)]
    book.close()
    for _ in range(2):  # at once, and after reopening
        after, c, trials = direct(path, [(2.0, 0.5)] * 5 + [(2.0, 1.0)], run_id="run-3", name="c", kind=kind)
        assert after.outcome == Outcome("refused", "halted") and after.halted is True and c.started() == [] and c.channels == []
        assert len(trials) == 2
    assert book_of(path) == ([(1000, 0, 2)], [("ended",)]) and len(the_book(path)[1]) == 1  # A and its mark, kept


CROSSING = {  # what B's meter would show, and what A's meter shows from the crossing on (it showed (1, 0) before)
    "theirs higher, mine as before": ((2.001, 0.0), (1.0, 0.0)),
    "theirs higher in the children": ((1.0, 1.001), (1.0, 0.0)),
    "theirs higher, mine up in the other number": ((1.501, 0.0), (1.0, 1.501)),
    "both the same": ((1.0, 0.0), (1.0, 0.0)),
    "mine up": ((1.001, 0.0), (1.001, 0.0)),
    "mine up by more than the trial has": ((2.001, 0.0), (2.001, 0.0)),
}


def crossed(path, where, how, kind, journal="delete", others=True):
    """A, a first cash run of two seconds on a new book, and B - another connection, another run id, the same meter -
    coming in while A checks its cores, at every reading A takes after that, or just before A settles its trial.
    With `others` False nobody comes, and A's meter does the same."""
    theirs, mine_after = CROSSING[how]
    shown, came, asked = {"now": (1.0, 0.0)}, [], []
    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")

    def b_comes():
        shown["now"] = mine_after
        if not others:
            return
        late, other = Host(ONE, [("return", 0)]), TrialBook(path)
        run_id = f"run-b{len(came)}"
        wanted = Plan(kind, "CASH-02 host", SHA, run_id, path, enabled=True)
        watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id=run_id, enabled=True), wanted.task, SHA, run_id)

        def their_meter():
            asked.append(run_id)
            return theirs

        def their_clock():  # its own clock is not the book's meter: an entry may look at it (ruling 8139008778)
            return late.now / S

        found = run_t0(wanted, other, f"b{len(came)}", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=their_meter,
                       clock=their_clock, cores=lambda: 1)
        came.append((found.outcome, found.halted, late.started(), list(late.channels)))
        other.close()

    real = book.settle

    def settle(*args, **more):
        if where == "settle":
            b_comes()
        return real(*args, **more)

    book.settle = settle
    state = {"cores": False}

    def cores():
        state["cores"] = True
        if where == "cores":
            b_comes()
        return 1

    def meter():
        if where == "every reading" and state["cores"]:
            b_comes()  # before the value is taken: B has come and gone when A's reading is made
        return shown["now"]

    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    found = run_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter,
                   outer_meter=lambda: shown["now"], clock=lambda: host.now / S, cores=cores)  # A's count, without B's coming
    mine = (found.outcome, found.halted, found.kind_left_ms, found.over, book.trials(), book.started_once(), host.started(),
            len(host.channels), book._db.execute("SELECT run_id, own, children FROM anomaly").fetchall(),
            book._db.execute("SELECT own, children FROM highest").fetchall(), book_of(path, "run-1"))
    book.close()
    return mine, came, asked


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("kind", ["cash", "mtt"])
@pytest.mark.parametrize("where", ["cores", "every reading", "settle"])
@pytest.mark.parametrize("how", list(CROSSING))
def test_an_entry_that_crosses_a_run_reads_nothing_writes_nothing_and_changes_nothing_for_the_run(path, tmp_path, journal, kind, where, how):
    """Review 8138015175: of two entries on one book only one gets as far as a reading. The other is turned away
    before its first reading of meter or clock; the run goes by what its own meter shows, as if nobody had come."""
    mine, came, asked = crossed(path, where, how, kind, journal)
    assert came != [] and asked == []  # B: not one reading
    assert all(b == (Outcome("refused", "halted"), True, [], []) for b in came)  # nothing started, nothing permitted
    alone, _, _ = crossed(str(tmp_path / "alone.db"), where, how, kind, journal, others=False)
    assert mine == alone  # A's outcome, its trial and mark, its groups and permits, and all the book holds
    assert len(mine[5]) == 1 and mine[8] == []  # the first-trial mark; and no note of a stop
    if how == "mine up by more than the trial has" and where != "settle":
        assert mine[6] == [] and mine[4][-1][6] == 1001  # 1001 ms before the first group: none, and booked
    if how in ("both the same", "theirs higher, mine as before"):
        assert mine[0].hands == 1 and mine[1] is False
        after, late, _ = direct(path, [(1.0, 0.0)], run_id="run-3", name="c")  # reopened, another run: the book goes on
        assert after.halted is False and late.started() != []


def test_a_run_whose_own_meter_steps_back_while_another_entry_crosses_is_stopped_by_its_own_readings(path):
    """The step back that is real: A's meter itself shows less than it did. (B, turned away, has no part in it.)"""
    shown, readings = [], [(1.0, 0.0)] * 3 + [(1.001, 0.0), (1.0, 0.0)]
    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    seen = {}

    def meter():
        shown.append(readings[min(len(shown), len(readings) - 1)])
        if len(shown) == 5:
            seen["b"] = direct(path, [(9.0, 9.0)])[0]
        return shown[-1]

    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    found = run_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter, clock=lambda: host.now / S,
                   cores=lambda: 1)
    odd = book._db.execute("SELECT run_id, own, children FROM anomaly").fetchall()
    book.close()
    assert seen["b"].outcome == Outcome("refused", "halted")
    assert found.halted is True and odd == [("run-1", 1.001, 0.0)]
    after, late, _ = direct(path, [(4.0, 3.0)], run_id="run-3", name="c")
    assert after.outcome == Outcome("refused", "halted") and late.started() == []


REFUSED_HIGH = {  # B's readings at the door and under the lock, how B is refused, and what the book then keeps
    "both high": ([(3.001, 0.5)], {"budget": Budget(3, 3)}, "share_exhausted", (3.001, 0.5)),
    "high under the lock only": ([(2.0, 0.5), (3.001, 0.5)], {"budget": Budget(3, 3)}, "share_exhausted", (3.001, 0.5)),
    "the children's number high": ([(2.0, 1.501)], {"budget": Budget(3, 3)}, "share_exhausted", (2.0, 1.501)),
    "refused for its run id": ([(3.001, 0.5)], {"run_id": "run-1"}, "run_started_before", (3.001, 0.5)),
}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("how", list(REFUSED_HIGH))
@pytest.mark.parametrize("kind", ["cash", "mtt"])
def test_what_a_refused_entry_was_shown_is_kept_and_a_meter_behind_it_gets_nothing(path, journal, how, kind):
    """Review 8137033977: 43196500 used, A leaves (2, 0.5) and 2000. B reads soundly, twice, and is refused in the
    ordinary way. Reopened, C's meter is back at (2, 0.5): that is a step back between two entries."""
    readings, more, code, high = REFUSED_HIGH[how]
    spent = {"own": 1.0}
    settled_run(path, spent, journal=journal)
    b, late, _ = direct(path, readings, **more)
    assert b.outcome == Outcome("refused", code) and b.halted is False and late.started() == []  # an ordinary refusal
    book = TrialBook(path)
    assert book._db.execute("SELECT count(*) FROM anomaly").fetchall() == [(0,)]  # which stops nothing
    assert book._db.execute("SELECT own, children FROM highest").fetchall() == [high]  # but what it read is kept
    assert book._db.execute("SELECT own, children FROM handover").fetchall() == [(2.0, 0.5)]  # and the cost starts where it did
    book.close()
    c, late, trials = direct(path, [(2.0, 0.5)] * 5 + [(2.0, 1.0)], run_id="run-3", name="c", kind=kind)
    assert c.outcome == Outcome("refused", "meter_went_back") and c.halted is True and late.started() == [] and late.channels == []
    assert len(trials) == 2 and book_of(path) == ([(1000, 0, 2)], [("ended",)]) and len(the_book(path)[1]) == 1
    book = TrialBook(path)
    assert book._db.execute("SELECT run_id, own, children FROM anomaly").fetchall() == [("run-3", *high)]
    book.close()
    d, late, _ = direct(path, [(4.0, 3.0)], run_id="run-4", name="d")
    assert d.outcome == Outcome("refused", "halted") and late.started() == []


def test_after_an_ordinary_refusal_a_meter_that_holds_goes_on_and_pays_once_from_the_reading_left(path):
    spent = {"own": 1.0}
    settled_run(path, spent)
    b, _, _ = direct(path, [(3.001, 0.5)], budget=Budget(3, 3))
    assert b.outcome == Outcome("refused", "share_exhausted") and b.halted is False
    c, late, trials = direct(path, [(3.001, 0.5)], run_id="run-3", name="c")  # the same high reading, kept up
    assert late.started() == [] and trials[-1][6] == 1001 and c.kind_left_ms == 999 and c.halted is False
    assert book_of(path) == ([(1000, 0, 0)], [("cleared",)])  # A taken over; the 1001 ms counted once, in C


class Interrupting:
    """The book's connection, but for one statement, at which the process is interrupted - before it, or after."""

    def __init__(self, db, when):
        self._db, self._when = db, when

    def __getattr__(self, name):
        return getattr(self._db, name)

    def execute(self, sql, *args):
        if sql.startswith("INSERT INTO anomaly"):
            if self._when == "before":
                raise KeyboardInterrupt
            self._db.execute(sql, *args)
            raise KeyboardInterrupt
        return self._db.execute(sql, *args)


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_an_entry_interrupted_while_it_makes_its_note_leaves_no_transaction_and_no_lock(path, journal, when):
    import sqlite3

    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    real = book._db
    book._db = Interrupting(real, when)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    with pytest.raises(KeyboardInterrupt):
        run_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: (1.0, 0.0),
               clock=lambda: host.now / S, cores=lambda: 1)
    book._db = real
    assert real.in_transaction is False and host.started() == []
    assert real.execute("SELECT count(*) FROM anomaly").fetchall() == [(0,)]  # it was not committed: nothing of it is there
    other = sqlite3.connect(path, timeout=0, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")  # at once
    other.execute("ROLLBACK")
    other.close()
    book.close()
    found, late, _ = direct(path, [(1.0, 0.0)], run_id="run-1", name="a")  # and the book goes on
    assert found.halted is False and late.started() != []


@pytest.mark.parametrize("door", [(2**63, 0), (1.0, 2**63), (10**400, 0)])
def test_a_reading_the_book_cannot_hold_begins_nothing_and_holds_no_lock(path, door):
    import sqlite3

    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    found = run_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: door,
                   clock=lambda: host.now / S, cores=lambda: 1)
    assert found.outcome == Outcome("refused", "quota_unknown") and host.started() == [] and book._db.in_transaction is False
    assert book.started_once() == [] and book.trials() == []
    other = sqlite3.connect(path, timeout=0, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    other.execute("ROLLBACK")
    other.close()
    book.close()


BEFORE_THE_FIRST_GROUP = {  # door, under the lock, after the registration, and the guard's own first reading
    "own back by a millisecond": ([(2.0, 0.5), (2.0, 0.5), (2.001, 0.5), (2.0, 0.5)], 1000),
    "children back by a millisecond": ([(2.0, 0.5), (2.0, 0.5), (2.0, 0.501), (2.0, 0.5)], 1000),
    "own back, children up": ([(2.0, 0.5), (2.0, 0.5), (2.501, 0.5), (2.0, 2.001)], 2002),  # 501 and 1501
    "children back, own up": ([(2.0, 0.5), (2.0, 0.5), (2.0, 1.001), (3.501, 0.5)], 2002),
}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("how", list(BEFORE_THE_FIRST_GROUP))
def test_a_step_back_at_the_guard_s_first_reading_is_seen_there_and_then_with_all_that_was_shown_before(path, journal, how):
    """Review 8136641248: no group is made on a reading that is behind what the entry itself has read."""
    readings, cpu_ms = BEFORE_THE_FIRST_GROUP[how]
    spent = {"own": 1.0}
    settled_run(path, spent, used=0, journal=journal)
    found, late, trials = direct(path, readings)
    assert late.started() == [] and late.channels == [] and found.halted is True  # no mkdir, no start, no permit
    assert found.outcome.cpu_ms == trials[-1][6] == cpu_ms  # the trial's second, or more when more is known
    book = TrialBook(path)
    high = tuple(max(pair[i] for pair in readings) for i in (0, 1))
    assert book._db.execute("SELECT own, children FROM anomaly").fetchall() == [high]
    book.close()
    after, c, _ = direct(path, [(4.0, 3.0)], run_id="run-3", name="c")
    assert after.outcome == Outcome("refused", "halted") and c.started() == []


def test_a_reading_that_holds_after_the_registration_is_part_of_the_trial_once(path):
    spent = {"own": 1.0}
    settled_run(path, spent, used=0)
    found, late, trials = direct(path, [(2.0, 0.5), (2.0, 0.5), (2.3, 0.5)])  # 300 ms before the trial is opened, and it stays
    assert late.started() != [] and found.halted is False and trials[-1][6] == 800 and found.outcome.hands == 1


COSTLY = {  # what the step before the first group does to the meter's own number (it stood at 1.0)
    "a second": (lambda spent: spent.update(own=2.0), "cpu_limit", 1000),
    "2001 ms": (lambda spent: spent.update(own=3.001), "cpu_overrun", 2001),
    "a step back": (lambda spent: spent.update(own=0.5), None, None),
    "a failure": (lambda spent: spent.update(fail=True), None, None),
}


@pytest.mark.parametrize("where", ["cores", "open"])
@pytest.mark.parametrize("how", list(COSTLY))
def test_what_the_checks_and_the_opening_of_the_trial_cost_is_counted_before_the_first_group(path, where, how):
    """Review 8136438798: a new book, a first run of two seconds (one of them the trial's), a worker that asks nothing."""
    change, code, cpu_ms = COSTLY[how]
    spent = {"own": 1.0, "fail": False}
    host = Host([("return", 0)])
    book = TrialBook(path)
    real = book.open

    def open_(*args, **more):
        done = real(*args, **more)
        if where == "open":
            change(spent)
        return done

    book.open = open_

    def cores():
        if where == "cores":
            change(spent)
        return 1

    def meter():
        if spent["fail"]:
            raise OSError
        return spent["own"], 0.0

    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    found = run_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter,
                   outer_meter=lambda: (spent["own"], 0.0), clock=lambda: host.now / S, cores=cores)
    trials = book.trials()
    book.close()
    assert host.started() == [] and host.channels == [] and found.outcome.hands == 0  # no group, no permit
    if code:
        assert (found.outcome.code, found.outcome.cpu_ms) == (code, cpu_ms) and trials[-1][6] == cpu_ms and found.halted is False
    else:
        assert found.halted is True and found.kind_left_ms is None


REOPENED = {"the same run": {}, "another run": {"run_id": "run-3", "name": "c"}, "another kind": {"run_id": "run-3", "name": "c", "kind": "mtt"}}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("again", list(REOPENED))
@pytest.mark.parametrize("door, high", [((3.001, 0.5), (3.001, 0.5)), ((2.0, 1.501), (2.0, 1.501))])
def test_a_meter_that_went_back_at_the_door_is_in_the_book_and_nothing_starts_after_reopening(path, journal, again, door, high):
    """Review 8136256436: 43196500 used; A takes 500 and 1000 and leaves (2, 0.5) and 2000. B's meter shows 1001 ms
    more at the door than under the lock. Reopened, a meter that shows the low reading from the start gets nothing."""
    spent = {"own": 1.0}
    settled_run(path, spent, journal=journal)
    found, late, _ = direct(path, [door, (2.0, 0.5)])
    assert found.outcome == Outcome("refused", "meter_went_back") and found.halted is True and found.stopped is True
    assert late.started() == []
    book = TrialBook(path)
    assert book._db.execute("SELECT run_id, own, children FROM anomaly").fetchall() == [("run-2", *high)]  # what it had shown
    book.close()
    after, late, trials = direct(path, [(2.0, 0.5), (2.0, 0.5), (2.0, 0.5), (2.0, 1.0)], **REOPENED[again])
    assert after.outcome == Outcome("refused", "halted") and after.halted is True and late.started() == [] and late.channels == []
    assert len(trials) == 2 and book_of(path) == ([(1000, 0, 2)], [("ended",)]) and len(the_book(path)[1]) == 1  # A, and its mark, kept


def test_the_same_reading_kept_up_gets_no_permit_either_and_is_booked_in_full(path):
    spent = {"own": 1.0}
    settled_run(path, spent)
    found, late, trials = direct(path, [(3.001, 0.5)])
    assert late.started() == [] and trials[-1][6] == 1001 and found.kind_left_ms == 999 and found.halted is False


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("steady", [4, 5, 6, 7])  # the reading that goes back comes before the permit, or after it
@pytest.mark.parametrize("bad, cpu_ms", [((3.501, 0.499), 2001), ((1.999, 2.001), 1501)])
def test_when_one_number_goes_back_what_the_other_shows_is_still_booked(path, journal, steady, bad, cpu_ms):
    """From (2, 0.5), two seconds asked, the group takes 500: own 1501 and the group's 500, or the children's 1501
    and the group's 500 - not the second the trial was given. CASH-04C (review 8153211340): the host of this test
    waited for none of the group, so none of the children's 1501 is the group's 500 - 2001 in all, whether the rise
    is read in the group's call or after it. (Before, a rise in the call was taken for the group's: 1501.)"""
    spent = {"own": 1.0}
    settled_run(path, spent, used=0, journal=journal)
    found, late, trials = direct(path, [(2.0, 0.5)] * steady + [bad])
    cpu_ms = 2001
    assert found.halted is True and found.stopped is True and found.outcome.cpu_ms == cpu_ms and trials[-1][6] == cpu_ms
    assert late.started() != [] and found.outcome.code == "usage_unknown"
    book = TrialBook(path)
    assert book._db.execute("SELECT own, children FROM anomaly").fetchall() == [(max(2.0, bad[0]), max(0.5, bad[1]))]
    book.close()
    after, late, _ = direct(path, [(4.0, 3.0)], run_id="run-3", name="c")
    assert after.outcome == Outcome("refused", "halted") and late.started() == []


@pytest.mark.parametrize("bad", [(3.501, 0.499), (1.999, 2.001)])
def test_a_reading_that_goes_back_before_the_first_group_starts_none_and_what_it_showed_is_booked(path, bad):
    spent = {"own": 1.0}
    settled_run(path, spent, used=0)
    found, late, trials = direct(path, [(2.0, 0.5)] * 3 + [bad])  # the guard's first reading of its own
    assert late.started() == [] and late.channels == [] and found.halted is True
    assert found.outcome.cpu_ms == trials[-1][6] == 1501  # one number's 1501; no group ran


@pytest.mark.parametrize("bad, held", [((3.501, 0.499), 1501), ((1.999, 2.001), 1501)])  # the children's time too (8148416051)
def test_a_meter_that_goes_back_after_the_trial_was_settled_leaves_what_it_showed_held_against_the_run(path, bad, held):
    spent = {"own": 1.0}
    settled_run(path, spent, used=0)
    found, _, trials = direct(path, [(2.0, 0.5)] * 8 + [bad])
    assert trials[-1][6] == 500 and found.halted is True and found.kind_left_ms is None
    assert book_of(path, "run-2") == ([(held, 0, 1)], [("ended",)])  # no less than the rest of its two seconds, nor than was seen
    after, late, _ = direct(path, [(4.0, 3.0)], run_id="run-3", name="c")
    assert after.outcome == Outcome("refused", "halted") and late.started() == []


def test_a_reading_ahead_under_the_lock_and_back_again_before_anything_is_opened_leaves_the_run_registered_and_the_reading_in_the_book(path):
    spent = {"own": 1.0}
    settled_run(path, spent, used=0)
    found, late, trials = direct(path, [(2.0, 0.5), (3.001, 0.5), (2.0, 0.5)])
    assert found.outcome == Outcome("refused", "meter_went_back") and late.started() == [] and len(trials) == 2
    book = TrialBook(path)
    assert book._db.execute("SELECT run_id, own, children FROM anomaly").fetchall() == [("run-2", 3.001, 0.5)]  # the 1001 ms are known
    book.close()


FIRST_BEHIND = {  # A left (2, 0.5); B's first reading, and its next ones
    "own, a millisecond": [(1.999, 0.5), (2.0, 0.5)],
    "children, a millisecond": [(2.0, 0.499), (2.0, 0.5)],
    "both, and then well ahead": [(1.5, 0.25), (3.0, 1.0)],
}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("kind", ["cash", "mtt"])
@pytest.mark.parametrize("how", list(FIRST_BEHIND))
def test_a_first_reading_behind_what_a_settled_run_left_is_a_step_back_though_the_next_one_has_caught_up(path, journal, kind, how):
    """Review 8138399911: A has settled; nobody else is about. B looks, and then reads less than A left."""
    spent = {"own": 1.0}
    settled_run(path, spent, used=0, journal=journal)
    found, late, trials = direct(path, FIRST_BEHIND[how], kind=kind)
    assert found.outcome == Outcome("refused", "meter_went_back") and found.halted is True and found.stopped is True
    assert late.started() == [] and late.channels == [] and len(trials) == 2  # the old one and A's: none of B
    assert book_of(path) == ([(1000, 0, 2)], [("ended",)]) and len(the_book(path)[1]) == 1  # A as it was, and its mark
    book = TrialBook(path)
    assert book._db.execute("SELECT run_id, own, children FROM anomaly").fetchall() == [("run-2", 2.0, 0.5)]
    book.close()
    after, late, _ = direct(path, [(4.0, 3.0)], run_id="run-3", name="c")  # reopened: stopped
    assert after.outcome == Outcome("refused", "halted") and late.started() == []


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("kind", ["cash", "mtt"])
@pytest.mark.parametrize("theirs", [(2.001, 0.5), (2.0, 0.501)])
@pytest.mark.parametrize("at", [1, 2])
@pytest.mark.parametrize("b_run", ["run-1", "run-9"])
def test_an_entry_that_comes_while_another_takes_its_first_readings_reads_nothing(path, journal, kind, theirs, at, b_run):
    """Review 8138646088: A left (2, 0.5) and has settled. B is about to take its first reading (or its second, under
    the lock) when C - another connection, the same meter, a run id that is taken or one that is free - comes in.
    B holds the book's lock for each of these readings: C gets no reading at all, and B goes by its own."""
    spent = {"own": 1.0}
    settled_run(path, spent, used=0, journal=journal)
    shown, asked, seen = [], [], {}
    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)

    def their_meter():
        asked.append(1)
        return theirs

    def meter():
        shown.append((2.0, 0.5))
        if len(shown) == at:
            other, host = TrialBook(path), Host(ONE, [("return", 0)])
            other._db.execute("PRAGMA busy_timeout = 0")
            wanted = Plan(kind, "CASH-02 host", SHA, b_run, path, enabled=True)
            watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id=b_run, enabled=True), wanted.task, SHA, b_run)
            seen["c"] = run_t0(wanted, other, "c", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=their_meter,
                               clock=lambda: host.now / S, cores=lambda: 1)
            seen["started"] = host.started()
            other.close()
        return shown[-1]

    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")
    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter, clock=lambda: late.now / S,
                   cores=lambda: 1)
    odd, top = book._db.execute("SELECT count(*) FROM anomaly").fetchall(), book._db.execute("SELECT own, children FROM highest").fetchall()
    book.close()
    assert asked == [] and seen["started"] == [] and seen["c"].outcome.status == "refused" and seen["c"].halted is True
    assert found.halted is False and found.outcome.hands == 1 and late.started() != [] and odd == [(0,)] and top == [(2.0, 0.5)]


@pytest.mark.parametrize("fault", [OSError, KeyboardInterrupt])
@pytest.mark.parametrize("first", [(1.999, 0.5), (2.0, 0.499)])
def test_a_first_reading_that_is_behind_is_noted_before_the_clock_is_asked_at_all(path, fault, first):
    """Review 8138646088: A left (2, 0.5); B's first reading is behind, and B's clock would fail."""
    spent, ticks = {"own": 1.0}, []
    settled_run(path, spent, used=0)
    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)

    def clock():
        ticks.append(1)
        raise fault

    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")
    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: first, clock=clock,
                   outer_clock=lambda: 0.0, cores=lambda: 1)
    odd = book._db.execute("SELECT run_id, own, children FROM anomaly").fetchall()
    book.close()
    assert found.outcome == Outcome("refused", "meter_went_back") and found.halted is True and ticks == [] and late.started() == []
    assert odd == [("run-2", 2.0, 0.5)]
    after, late, _ = direct(path, [(2.0, 0.5)] * 5 + [(2.0, 1.0)], run_id="run-3", name="c")  # reopened, caught up: stopped
    assert after.outcome == Outcome("refused", "halted") and late.started() == []


OUTER = {  # ruling 8139008778, by the meter's own number: A left 2.0; B's outer start 2.2, its first reading 2.5; a hand of 500 ms
    "another kind before": ("mtt", 800, 1200),  # the earlier run's tail gains the 200; this run has 300 + 500
    "the same kind before": ("cash", 1000, 1000),  # from the reading left, as ever: 500 + 500
    "a new book": (None, 800, None),
}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("how", list(OUTER))
def test_a_run_is_charged_from_its_outer_start_and_the_time_before_that_is_the_earlier_run_s(path, journal, how):
    before, cpu_ms, tail = OUTER[how]
    spent = {"own": 1.0}
    if before:
        settled_run(path, spent, used=0, journal=journal)  # the first run is a cash run; "mtt": this one is the other kind
    shown = []
    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    if not before:
        book._db.execute(f"PRAGMA journal_mode = {journal}")

    def meter():  # the hand's 500 ms are the group's, by the host
        shown.append(1)
        return (2.5, 0.5)

    run_id = "run-2" if before else "run-1"
    wanted = Plan("mtt" if before == "mtt" else "cash", "CASH-02 host", SHA, run_id, path, enabled=True, first=not before)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id=run_id, enabled=True), wanted.task, SHA, run_id)
    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter, outer_meter=lambda: (2.2, 0.5),
                   clock=lambda: host.now / S, cores=lambda: 1)
    trials = book.trials()
    book.close()
    assert found.halted is False and host.started() != [] and trials[-1][6] == found.outcome.cpu_ms == cpu_ms
    if before:
        assert book_of(path)[0][0][0] == tail
    else:
        assert found.kind_left_ms == 43_200_000 - 800  # 43199200


@pytest.mark.parametrize("outer, clock0", [((2.6, 0.5), 0.0), ((2.2, 0.6), 0.0), (None, 0.0), ((2.2, 0.5), 5000.0), ((2.2, 0.5), None)])
def test_an_outer_start_that_is_not_before_the_first_readings_is_no_start(path, outer, clock0):
    spent = {"own": 1.0}
    settled_run(path, spent, used=0)
    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")
    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: (2.5, 0.5),
                   outer_meter=lambda: outer, clock=lambda: host.now / S, outer_clock=lambda: clock0, cores=lambda: 1)
    top = book._db.execute("SELECT own, children FROM highest").fetchall()
    noted = book._db.execute("SELECT own, children FROM anomaly").fetchall()
    book.close()
    if outer is not None and clock0 == 0.0:
        # The meter behind this entry's own outer reading of it is a step back like any other (review 8149406490):
        # the note stands with the highest of each count, and the book takes no entry until it is looked into.
        assert found.outcome == Outcome("refused", "meter_went_back") and host.started() == [] and found.stopped is True
        assert noted == [(max(2.5, outer[0]), max(0.5, outer[1]))] and top == [(2.0, 0.5)]
        return
    assert found.outcome == Outcome("refused", "quota_unknown") and host.started() == [] and noted == []
    # a start that is none at all is refused before the book's meter is read; one that turns out later than the
    # first readings is refused after it, and that reading is kept
    assert top == ([(2.0, 0.5)] if outer is None or clock0 is None else [(2.5, 0.5)])
    assert book_of(path) == ([(1000, 0, 2)], [("ended",)])


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("before", [None, "cash", "mtt"])
@pytest.mark.parametrize("how", ["300 ms of processor", "3.1 s of clock"])
def test_what_the_first_look_at_the_book_costs_is_this_run_s_when_it_has_an_outer_start(path, journal, before, how):
    """Review 8139008778: the time is used at the entry's first query of the runs, before its first reading."""
    spent = {"own": 1.0, "wall": 0.0, "done": False}
    if before:
        settled_run(path, spent, used=0, journal=journal)  # the first run is a cash run; "mtt": this one is the other kind
        spent["own"] = 2.0
    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)

    def traced(sql):
        if sql.startswith("SELECT * FROM run ORDER BY rowid") and not spent["done"]:
            spent["done"] = True
            if how == "300 ms of processor":
                spent["own"] += 0.3
            else:
                spent["wall"] = 3.1

    book._db.set_trace_callback(traced)
    run_id = "run-2" if before else "run-1"
    wanted = Plan("mtt" if before == "mtt" else "cash", "CASH-02 host", SHA, run_id, path, enabled=True, first=not before)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id=run_id, enabled=True), wanted.task, SHA, run_id)

    def reading():
        return spent["own"], 0.5 if before else 0.0

    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=reading, outer_meter=reading,
                   clock=lambda: host.now / S + spent["wall"], cores=lambda: 1)
    book._db.set_trace_callback(None)
    trials = book.trials()
    book.close()
    assert spent["done"]
    if how == "300 ms of processor":
        assert host.started() != [] and trials[-1][6] == 800 and found.halted is False
        if before:
            assert book_of(path)[0][0][0] == 1000  # nothing of it in the earlier run's tail
        else:
            assert found.kind_left_ms == 43_199_200
    else:
        assert host.started() == [] and host.channels == [] and trials[-1][5] == 0  # over its time already: nothing starts


LOST_WRITES = {  # what B's connection will not do
    "the note is ignored": lambda sq: lambda action, one, *rest: sq.SQLITE_IGNORE if (action, one) == (sq.SQLITE_INSERT, "anomaly") else sq.SQLITE_OK,
    "the note is refused": lambda sq: lambda action, one, *rest: sq.SQLITE_DENY if (action, one) == (sq.SQLITE_INSERT, "anomaly") else sq.SQLITE_OK,
    "the highest is ignored": lambda sq: lambda action, one, *rest: sq.SQLITE_IGNORE if one == "highest" and action in (
        sq.SQLITE_INSERT, sq.SQLITE_UPDATE) else sq.SQLITE_OK,
    "the highest is refused": lambda sq: lambda action, one, *rest: sq.SQLITE_DENY if one == "highest" and action in (
        sq.SQLITE_INSERT, sq.SQLITE_UPDATE) else sq.SQLITE_OK,
    "the commit is refused": lambda sq: lambda action, one, *rest: sq.SQLITE_DENY if (action, one) == (sq.SQLITE_TRANSACTION, "COMMIT") else sq.SQLITE_OK,
}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("kind", ["cash", "mtt"])
@pytest.mark.parametrize("fault", list(LOST_WRITES))
@pytest.mark.parametrize("case", ["first reading behind, own", "first reading behind, children", "read high, then no clock"])
def test_a_stop_or_a_reading_this_connection_cannot_write_is_in_the_book_all_the_same_and_no_transaction_is_left(path, journal, kind, fault, case):
    """Review 8139008778: A left (2, 0.5). B's first reading is behind - or ahead, and then its clock fails - and
    B's own connection will not write what follows from that."""
    import sqlite3

    if ("note" in fault) != ("behind" in case) and "commit" not in fault:
        pytest.skip("the write this case makes is another")
    spent = {"own": 1.0}
    settled_run(path, spent, used=0, journal=journal)
    first = {"first reading behind, own": (1.999, 0.5), "first reading behind, children": (2.0, 0.499)}.get(case, (3.001, 0.5))
    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")
    armed = []

    def meter():
        if not armed:
            armed.append(1)
            book._db.set_authorizer(LOST_WRITES[fault](sqlite3))  # from the first reading on
        return first

    def clock():
        if "clock" in case:
            raise OSError
        return late.now / S

    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter, clock=clock,
                   outer_clock=lambda: 0.0, cores=lambda: 1)
    assert book._db.in_transaction is False and late.started() == []  # whatever was refused: nothing is left open
    book._db.set_authorizer(None)
    book.close()
    assert found.outcome == Outcome("refused", "meter_went_back" if "behind" in case else "quota_unknown")
    check = sqlite3.connect(path)
    odd, top = check.execute("SELECT run_id, own, children FROM anomaly").fetchall(), check.execute("SELECT own, children FROM highest").fetchall()
    check.close()
    if "behind" in case:
        assert odd == [("run-2", 2.0, 0.5)] and found.stopped is True and found.halted is True  # said, and so
    else:
        # the reading is the book's highest and the note is out - or, where that could not be written, the note stands
        assert (top == [(3.001, 0.5)] and odd == []) or (found.halted is True and [row[0] for row in odd] == ["run-2"])
    c, host, trials = direct(path, [(2.0, 0.5)] * 5 + [(2.0, 1.0)], run_id="run-3", name="c", kind=kind)  # reopened, caught up
    assert c.halted is True and host.started() == [] and host.channels == [] and len(trials) == 2
    assert book_of(path) == ([(1000, 0, 2)], [("ended",)]) and len(the_book(path)[1]) == 1  # A and its mark, as they were


COSTS_BEFORE_THE_CLAIM = {  # what the meter's own number and the clock gain while the entry puts its note into the book
    "300 ms of processor": (0.3, 0.0),
    "2.1 s of clock": (0.0, 2.1),
}


@pytest.mark.parametrize("before", [None, "cash", "mtt"])
@pytest.mark.parametrize("how", list(COSTS_BEFORE_THE_CLAIM))
def test_what_the_checks_and_the_claim_cost_is_this_run_s_by_processor_and_by_clock(path, before, how):
    """Review 8138399911: a cash run of two seconds; while it claims the book its process uses time."""
    import sqlite3

    cpu, wall = COSTS_BEFORE_THE_CLAIM[how]
    spent = {"own": 1.0, "wall": 0.0}
    if before:
        settled_run(path, spent, used=0)  # the first run is a cash run; "mtt": this one is the other kind
        spent["own"] = 2.0
    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)

    def at_the_claim(action, one, *rest):
        if (action, one) == (sqlite3.SQLITE_INSERT, "anomaly") and not spent.get("done"):
            spent.update(own=spent["own"] + cpu, wall=wall, done=True)
        return sqlite3.SQLITE_OK

    book._db.set_authorizer(at_the_claim)
    run_id = "run-2" if before else "run-1"
    wanted = Plan("mtt" if before == "mtt" else "cash", "CASH-02 host", SHA, run_id, path, enabled=True, first=not before)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id=run_id, enabled=True), wanted.task, SHA, run_id)
    def reading():
        return spent["own"], 0.5 if before else 0.0

    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=reading, outer_meter=reading,
                   clock=lambda: host.now / S + spent["wall"], cores=lambda: 1)
    book._db.set_authorizer(None)
    trials = book.trials()
    book.close()
    assert spent.get("done")
    if cpu:
        assert late_free(host) and trials[-1][6] == 800 and found.halted is False  # the 300 ms and the hand's 500, in this run
        if before:
            assert book_of(path)[0][0][0] == 1000  # and not in the earlier run's tail, whatever its kind
    else:
        assert host.started() == [] and host.channels == [] and trials[-1][5] == 0  # over its time by the clock: nothing starts


def late_free(host):
    return host.started() != []


READ_AND_THEN_NO_CLOCK = {"own": (3.001, 0.5), "children": (2.0, 1.501)}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("part", list(READ_AND_THEN_NO_CLOCK))
@pytest.mark.parametrize("fault", [OSError, KeyboardInterrupt, None])
def test_a_good_reading_of_the_meter_is_kept_when_the_clock_then_fails(path, journal, part, fault):
    """Review 8138399911: A left (2, 0.5). B reads more, and then its clock fails - or says nothing."""
    spent, high = {"own": 1.0}, READ_AND_THEN_NO_CLOCK[part]
    settled_run(path, spent, journal=journal)
    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")

    def clock():
        if fault:
            raise fault

    def ask():
        return run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: high, clock=clock,
                      outer_clock=lambda: 0.0, cores=lambda: 1)

    if fault is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt):
            ask()
    else:
        found = ask()
        assert found.outcome == Outcome("refused", "quota_unknown") and found.halted is False
    assert book._db.execute("SELECT own, children FROM highest").fetchall() == [(max(high[0], 2.0), max(high[1], 0.5))]
    assert book._db.execute("SELECT count(*) FROM anomaly").fetchall() == [(0,)] and late.started() == []
    book.close()
    c, late, _ = direct(path, [(2.0, 0.5)] * 5 + [(2.0, 1.0)], run_id="run-3", name="c")  # reopened, back at what A left
    assert c.outcome == Outcome("refused", "meter_went_back") and c.halted is True and late.started() == []


def test_after_a_failed_clock_a_meter_that_has_not_gone_down_goes_on(path):
    spent = {"own": 1.0}
    settled_run(path, spent, used=0)
    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")
    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: (2.2, 0.5), clock=lambda: None,
                   cores=lambda: 1)
    book.close()
    assert found.outcome == Outcome("refused", "quota_unknown")
    c, late, trials = direct(path, [(2.2, 0.5)], run_id="run-3", name="c")
    assert c.halted is False and late.started() != [] and trials[-1][6] == 700  # the 200 ms since A, once, and the hand


def test_a_meter_that_stays_ahead_is_measured_from_the_reading_left(path):
    spent = {"own": 1.0}
    settled_run(path, spent, used=0)
    found, late, trials = direct(path, [(3.001, 0.5)])
    # 1001 ms were gone before its trial could start, and the trial has one second: no group, no permit, and all of it booked
    assert late.started() == [] and found.halted is False and found.outcome == Outcome("failed", "cpu_overrun", 0, 1001)
    assert trials[-1][6] == 1001


@pytest.mark.parametrize("used, settle_ms, gap_ms, over", [
    (43_198_000, 1500, 1, True), (43_198_000, 1499, 1, False), (43_198_000, 1500, 0, False),  # the kind's share, to the millisecond
    (0, 1500, 1, True), (0, 1499, 1, False)])  # the run's own two seconds, with all the share there is
def test_what_a_run_of_another_kind_leaves_to_the_settled_run_is_judged_against_that_run_s_budget_and_share(path, used, settle_ms, gap_ms, over):
    spent = {"own": 1.0}
    a = settled_run(path, spent, used=used, settle_ms=settle_ms, gap_ms=gap_ms)
    assert a.over is False and a.outside_ms == settle_ms
    b, _, trials = follower(path, spent, kind="mtt")
    assert book_of(path) == ([(settle_ms + gap_ms, int(over), 0)], [("cleared",)])  # in full, and marked
    assert trials[-1][6] == 500 and b.kind_left_ms == 36_000_000 - 500 and b.over is False  # nothing of it is the tournaments'
    assert len(the_book(path)[1]) == 1


def test_a_settling_this_call_could_not_confirm_nor_take_back_is_told_as_such_and_the_next_entry_checks_the_book(path, monkeypatch):
    import training.t0_entry as module

    spent = {"own": 1.0}
    real = module._change

    def change(book, *statements):
        if "DELETE FROM handover" in statements[-1][0]:
            return False  # the taking back cannot be written
        done = real(book, *statements)
        return False if stage_of(statements) == "settle" else done  # the settling is written; its answer is lost

    monkeypatch.setattr(module, "_change", change)
    monkeypatch.setattr(module, "_released", lambda book: (None, None, None))
    a, _, _ = entry(path, Host(ONE, [("return", 0)]), budget=Budget(2, 3), own=lambda: spent["own"], first=True)
    assert a.halted is True and a.stopped is None and a.kind_left_ms is None  # not confirmed by this call; no more is claimed
    monkeypatch.undo()
    assert book_of(path) == ([(0, 0, 2)], [("ended",)])  # the book holds it settled, whole: run, tail and reading
    for broken in ("UPDATE handover SET limit_ms = 0", "DELETE FROM handover"):  # or with one of the three not whole: nothing
        book = TrialBook(path)
        kept = book._db.execute("SELECT * FROM handover").fetchall()
        book._db.execute(broken)
        book.close()
        c, late, _ = follower(path, spent, name="c", run_id="run-3")
        assert c.halted is True and late.started() == []
        book = TrialBook(path)
        book._db.execute("DELETE FROM handover")
        book._db.execute("INSERT INTO handover VALUES (?, ?, ?, ?)", kept[0])
        book.close()
    d, late, _ = follower(path, spent, name="d", run_id="run-4")  # all three whole and the meter the same: taken over
    assert d.halted is False and late.started() != [] and book_of(path) == ([(0, 0, 0)], [("cleared",)])


@pytest.mark.parametrize("with_free", [(("run-2",),), None, (("run-2", 3),), "ab", ((("run-2", "cash:b"), "x"))])
def test_a_list_of_later_runs_that_is_no_such_list_is_refused_before_the_lock_and_leaves_none(path, with_free):
    import sqlite3

    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    found = run_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, with_free=with_free,
                   meter=lambda: (1.0, 0.0), clock=lambda: host.now / S, cores=lambda: 1)
    assert found.outcome == Outcome("refused", "bad_with_free") and found.halted is False and host.started() == []
    assert book._db.in_transaction is False and book.started_once() == [] and book.trials() == []
    other = sqlite3.connect(path, timeout=0, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")  # at once: nothing is held
    other.execute("ROLLBACK")
    other.close()
    book.close()


def test_an_exception_inside_the_registration_rolls_back_the_transaction_the_entry_opened(path, monkeypatch):
    import sqlite3

    import training.t0_entry as module

    def broken(book, kind):
        raise ValueError("no")

    monkeypatch.setattr(module, "_used", broken)
    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    with pytest.raises(ValueError):
        run_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: (1.0, 0.0),
               clock=lambda: host.now / S, cores=lambda: 1)
    assert book._db.in_transaction is False and host.started() == []
    other = sqlite3.connect(path, timeout=0, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    other.execute("ROLLBACK")
    other.close()
    book.close()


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


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("kind", ["cash", "mtt"])
@pytest.mark.parametrize("fault", list(LOST_WRITES))
@pytest.mark.parametrize("first", [(1.999, 0.5), (3.001, 0.5)])
def test_whoever_comes_while_an_entry_is_still_putting_down_what_it_read_gets_nothing(path, journal, kind, fault, first):
    """Review 8139405389: A left (2, 0.5). B reads behind - or ahead, and its clock fails - and its connection will
    not write what follows. At B's very next statement C comes in on a connection of its own: B's claim is in the
    book since before B read anything, so C reads nothing and starts nothing - then, and after B has returned."""
    import sqlite3

    spent = {"own": 1.0}
    settled_run(path, spent, used=0, journal=journal)
    late, seen, armed = Host(ONE, [("return", 0)]), {}, []
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")

    def meter():
        if not armed:
            armed.append(1)
            book._db.set_authorizer(LOST_WRITES[fault](sqlite3))
            book._db.set_trace_callback(between)
        return first

    def between(sql):
        if "c" not in seen:
            seen["c"] = None
            seen["c"] = direct(path, [(2.0, 0.5)] * 5 + [(2.0, 1.0)], run_id="run-3", name="c", kind=kind, wait=False)

    def clock():
        if first[0] > 2.0:
            raise OSError
        return late.now / S

    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter, clock=clock,
                   outer_clock=lambda: 0.0, cores=lambda: 1)
    book._db.set_trace_callback(None)
    book._db.set_authorizer(None)
    assert book._db.in_transaction is False and late.started() == []
    book.close()
    c, host, trials = seen["c"]
    assert c.outcome.status == "refused" and c.halted is True and host.started() == [] and host.channels == [] and len(trials) == 2
    assert found.halted is True or the_anomalies(path) == []  # B: stopped - or all of it is in the book and the note out
    again, host, trials = direct(path, [(2.0, 0.5)] * 5 + [(2.0, 1.0)], run_id="run-4", name="d", kind=kind)
    assert host.started() == [] and len(trials) == 2 and again.outcome.status == "refused"  # 2.0 is behind 3.001, or the note stands
    assert book_of(path) == ([(1000, 0, 2)], [("ended",)]) and len(the_book(path)[1]) == 1


def the_anomalies(path):
    import sqlite3

    check = sqlite3.connect(path)
    try:
        return check.execute("SELECT run_id FROM anomaly").fetchall()
    finally:
        check.close()


@pytest.mark.parametrize("when", ["before the claim", "after the claim"])
def test_a_reader_that_holds_the_book_keeps_the_claim_out_or_leaves_it_standing(path, when):
    """Review 8139405389, a rollback journal: another connection holds a read transaction, and B does not wait.
    Held before B's claim, B's claim cannot be committed: B reads nothing and nothing is said to have gone back.
    Held from B's first reading on, the claim is in the book and stays there: C is stopped when the reader has gone."""
    import sqlite3

    spent, shown, held = {"own": 1.0}, [], []
    settled_run(path, spent, used=0, journal="delete")

    def hold():
        reader = sqlite3.connect(path, isolation_level=None)
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM run").fetchall()
        held.append(reader)

    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    book._db.execute("PRAGMA busy_timeout = 0")
    for table in ("anomaly (seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, own REAL NOT NULL, children REAL NOT NULL)",
                  "highest (one INTEGER PRIMARY KEY CHECK (one = 1), own REAL NOT NULL, children REAL NOT NULL) STRICT"):
        book._db.execute(f"CREATE TABLE IF NOT EXISTS {table}")
    if when == "before the claim":
        hold()

    def meter():
        shown.append((1.999, 0.5))
        if when == "after the claim" and not held:
            hold()
        return shown[-1]

    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")
    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter, clock=lambda: late.now / S,
                   cores=lambda: 1)
    assert book._db.in_transaction is False and late.started() == [] and found.halted is True
    book.close()
    held[0].close()
    c, host, _ = direct(path, [(2.0, 0.5)] * 5 + [(2.0, 1.0)], run_id="run-3", name="c")
    if when == "before the claim":
        assert shown == [] and found.outcome == Outcome("refused", "book_unverifiable") and the_anomalies(path) == []
        assert c.outcome.hands == 1  # nothing was read, nothing went back: the book is as A left it
    else:
        assert shown == [(1.999, 0.5)] and found.outcome == Outcome("refused", "meter_went_back")
        assert the_anomalies(path) == [("run-2",)] and c.outcome == Outcome("refused", "halted") and host.started() == []


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("at", ["the first reading", "the clock"])
def test_an_entry_interrupted_after_its_claim_leaves_the_claim_or_what_it_read(path, journal, at):
    spent = {"own": 1.0}
    settled_run(path, spent, used=0, journal=journal)
    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")

    def meter():
        if at == "the first reading":
            raise KeyboardInterrupt
        return (3.001, 0.5)

    def clock():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=meter, clock=clock, outer_clock=lambda: 0.0,
               cores=lambda: 1)
    assert book._db.in_transaction is False and late.started() == []
    book.close()
    c, host, _ = direct(path, [(2.0, 0.5)] * 5 + [(2.0, 1.0)], run_id="run-3", name="c")
    assert host.started() == [] and c.outcome.status == "refused"
    if at == "the first reading":
        assert the_anomalies(path) == [("run-2",)] and c.outcome.code == "halted"  # the claim stands
    else:
        assert the_anomalies(path) == [("run-3",)] and c.outcome.code == "meter_went_back"  # 3.001 was kept, and C is behind it


CLOCKS = {  # outer start 1000.0; then what the clock shows under the lock, and after
    "late for good": ([1003.1], 1003.1, False),
    "late once, then back": ([1003.1], 1000.0, False),
    "in time, then back": ([1000.5], 1000.2, False),
    "in time and on": ([1000.5], 1000.5, True),
}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("how", list(CLOCKS))
def test_a_clock_that_was_late_or_goes_back_after_the_lock_starts_no_group(path, journal, how):
    """Review 8139405389: a run of two seconds. The start of its time and the latest its clock has shown are two things."""
    script, on_from, runs = CLOCKS[how]
    spent, ticks = {"own": 1.0}, []
    settled_run(path, spent, used=0, journal=journal)
    late = Host(ONE, [("return", 0)])
    book = TrialBook(path)

    def clock():
        ticks.append(script[len(ticks)] if len(ticks) < len(script) else on_from + (len(ticks) - len(script)) * 0.001)
        return ticks[-1]

    wanted = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    watcher = GroupSupervisor(CgroupSystem(late, root=ROOT, run_id="run-2", enabled=True), wanted.task, SHA, "run-2")
    found = run_t0(wanted, book, "b", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: (2.0, 0.5), clock=clock,
                   outer_clock=lambda: 1000.0, cores=lambda: 1)
    book.close()
    assert (late.started() != []) is runs and found.outcome.hands == 0 and found.halted is ("back" in how)  # gone back: stopped
    # (the control's group is started; this clock is not the host's, so the hand itself is not finished here)


@pytest.mark.parametrize("handed, cpu_ms", [(((0.7, 0.0), "now"), 800), (((1.0, 0.0), "now"), 500), (((1.1, 0.0), "now"), None),
                                            (((0.7, 0.0), 9e9), None), ((0.7, 0.0), None), ("x", None), (((0.7,), "now"), None)])
def test_an_outer_start_handed_over_is_taken_as_it_is_and_judged_like_the_entry_s_own(path, handed, cpu_ms):
    """Review 8139980842: the caller read its start before it first looked at the book; the entry reads none of its own."""
    asked = []
    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    if type(handed) is tuple and handed[1] == "now":
        handed = (handed[0], host.now / S)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    found = run_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: (1.0, 0.0),
                   outer_meter=lambda: asked.append("meter"), outer_clock=lambda: asked.append("clock"), outer_start=handed,
                   clock=lambda: host.now / S, cores=lambda: 1)
    trials = book.trials()
    book.close()
    assert asked == []
    if cpu_ms is None:
        # a start handed over that lies after the meter's first reading: the meter has gone back (review 8149406490)
        code = "meter_went_back" if handed == ((1.1, 0.0), host.now / S) else "quota_unknown"
        assert found.outcome == Outcome("refused", code) and host.started() == [] and trials == []
    else:
        assert host.started() != [] and trials[-1][6] == cpu_ms


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("outer_meter", [None, object(), "first", 0])
@pytest.mark.parametrize("handed", [None, ((0.7, 0.0), "now"), ((1.1, 0.0), "now"), ((0.7,), "now")])
def test_no_run_is_charged_from_its_first_reading_under_the_lock(path, journal, outer_meter, handed):
    """Review 8140177142: an outer meter that is no reader is no start, whatever readings are handed in with it -
    nothing is read of the book's meter, no group, no trial, and the first start is not taken."""
    asked = []
    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    if handed:
        handed = (handed[0], host.now / S - 0.3)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    found = entry_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: asked.append(1) or (1.0, 0.0),
                     outer_meter=outer_meter, outer_start=handed, clock=lambda: host.now / S, cores=lambda: 1)
    assert found.outcome == Outcome("refused", "quota_unknown") and found.halted is False
    assert asked == [] and host.started() == [] and book.trials() == [] and book.started_once() == []
    again = entry_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: (1.0, 0.0),
                     outer_meter=lambda: asked.append("outer"), outer_start=((0.7, 0.0), host.now / S - 0.3), clock=lambda: host.now / S,
                     cores=lambda: 1)
    trials = book.trials()
    book.close()
    assert asked == [] and host.started() != [] and trials[-1][6] == 800 and again.kind_left_ms == 43_199_200  # the lawful hand-over


# ------------------------------------------------------ review 8141967673: keywords before registration; what was seen


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("more", [{"chunks": 1}, {"once": None}, {"seen": {}}, {"allowance": None}])
def test_a_keyword_that_is_not_the_guard_s_to_set_is_refused_before_anything_is_registered(path, journal, more):
    """Review 8141967673: `chunks=1` raised a TypeError under a run already registered, and the book was halted."""
    host = Host(ONE, [("return", 0)], [("return", 0)])
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    asked = []
    found = entry_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: asked.append(1) or (1.0, 0.0),
                     outer_meter=lambda: (0.7, 0.0), clock=lambda: host.now / S, cores=lambda: 1, **more)
    assert found.outcome == Outcome("refused", "bad_keyword") and found.halted is False
    assert asked == [] and host.started() == [] and book.trials() == [] and book.started_once() == []
    assert book._db.execute("SELECT name FROM sqlite_master WHERE name IN ('run', 'anomaly')").fetchall() == []
    again = entry_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: (1.0, 0.0),
                     outer_meter=lambda: (0.7, 0.0), clock=lambda: host.now / S, cores=lambda: 1, chunk=1)
    book.close()
    assert again.outcome.status in ("completed", "stopped") and host.started() != []  # the same run, the same book


SEEN = {  # (the start handed in, what was seen after it, the first reading under the lock, the clock's lag) -> the code
    "seen and then the same": (((0.7, 0.0), (1.0, 0.0)), (1.0, 0.0), 0.0, None),
    "seen and then more": (((0.7, 0.0), (0.9, 0.0)), (1.0, 0.0), 0.0, None),
    "own time gone back since it was seen": (((0.7, 0.0), (1.3, 0.0)), (1.0, 0.0), 0.0, "meter_went_back"),
    "children gone back since they were seen": (((0.7, 0.0), (1.0, 0.5)), (1.0, 0.0), 0.0, "meter_went_back"),
    "the clock gone back since it was seen": (((0.7, 0.0), (1.0, 0.0)), (1.0, 0.0), 5.0, "quota_unknown"),
    "seen before the start": (((0.7, 0.0), (0.6, 0.0)), (1.0, 0.0), 0.0, "quota_unknown"),
    "seen as a list": (((0.7, 0.0), [1.0, 0.0]), (1.0, 0.0), 0.0, "quota_unknown"),
    "seen with a flag": (((0.7, 0.0), (True, 0.0)), (1.0, 0.0), 0.0, "quota_unknown"),
    "seen and not a pair": (((0.7, 0.0), (1.0,)), (1.0, 0.0), 0.0, "quota_unknown"),
}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("how", list(SEEN))
def test_a_start_reckoned_back_does_not_hide_a_reading_gone_back_since(path, journal, how):
    """Review 8141967673: the caller hands over the start and, as they were read, the readings it has seen since."""
    (start, seen), first, lag, code = SEEN[how]
    host = Host(ONE, [("return", 0)], [("return", 0)])
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    now = host.now / S
    found = entry_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: first,
                     outer_meter=lambda: 1 / 0, outer_start=(start, now - 0.3), outer_seen=(seen, now + lag),
                     clock=lambda: host.now / S, cores=lambda: 1)
    if code is None:
        trials = book.trials()
        assert found.outcome.status in ("completed", "stopped") and trials[-1][6] == 800  # charged from the start, as before
    else:
        assert found.outcome == Outcome("refused", code) and host.started() == [] and book.trials() == [] and book.started_once() == []
        assert found.halted is (code == "meter_went_back")  # a meter gone back is kept in the book, with the highest it showed
        if code == "meter_went_back":
            import sqlite3

            check = sqlite3.connect(path)
            assert check.execute("SELECT run_id, own, children FROM anomaly").fetchall() == [
                ("run-1", max(first[0], seen[0]), max(first[1], seen[1]))]
            check.close()
    book.close()


def test_what_was_seen_is_handed_over_with_a_start_or_not_at_all(path):
    host = Host(ONE, [("return", 0)])
    book = TrialBook(path)
    wanted = Plan("cash", "CASH-02 host", SHA, "run-1", path, enabled=True, first=True)
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True), wanted.task, SHA, "run-1")
    found = entry_t0(wanted, book, "a", Budget(2, 3), ROLES, nothing, supervisor=watcher, meter=lambda: (1.0, 0.0),
                     outer_meter=lambda: (0.7, 0.0), outer_seen=((1.0, 0.0), host.now / S), clock=lambda: host.now / S, cores=lambda: 1)
    assert found.outcome == Outcome("refused", "quota_unknown") and host.started() == [] and book.trials() == []
    book.close()
