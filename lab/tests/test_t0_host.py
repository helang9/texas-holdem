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

SHA = "d" * 40


def nothing(request, train_seeds, train_opponents, permit):
    """The empty callback: it asks as it must and does nothing."""
    done = 0
    while done < request and permit():
        done += 1
    return done


SMALL = Budget(10, 3)


def entry(path, host, name="a", run_id="run-1", budget=SMALL, own=None, **plan):
    wanted = Plan(**{"kind": "cash", "task": "CASH-02 host", "version": SHA, "run_id": run_id, "book_path": path, "enabled": True,
                     **plan})
    watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id=run_id, enabled=True), wanted.task, SHA, run_id)
    book = TrialBook(path)
    own = own or (lambda: 1.0)

    def meter():  # this process's own time, and what groups that are gone have used
        return own(), sum(used for folder, used in host.used.items() if not host.members[folder]) / S

    try:
        return run_t0(wanted, book, name, budget, ROLES, nothing, supervisor=watcher, meter=meter, clock=lambda: host.now / S,
                      cores=lambda: len(host.cores)), book.trials(), watcher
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
    assert trials == [("cash:a", "completed", "completed", 10, 3, 2, 1000)]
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


def test_a_meter_that_does_not_answer_at_the_door_is_left_to_the_guard_which_starts_nothing(path):
    def own():
        raise OSError

    host = Host([("return", 0)])
    found, trials, _ = entry(path, host, own=own)
    assert found.outcome == Outcome("refused", "quota_unknown") and host.started() == [] and trials == []
