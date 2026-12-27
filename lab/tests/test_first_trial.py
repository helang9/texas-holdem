"""CASH-01 step 4: the first small trial starts once. Made-up groups and clocks; nothing is started for real.

Issue #1, comment 8131011964.
"""

import pytest

from training.trial_guard import (
    FIRST_TRIAL,
    Allowance,
    Budget,
    Outcome,
    TrialBook,
    run_first_trial,
    run_trial,
)

from .test_group_supervisor import ROLES, Sim, hand, supervisor

SMALL, TWICE = Budget(2, 1), Allowance(4, 2)
SHA = "0" * 40


def first(path, sim, trial_id="A", allowance=TWICE, crash=None, **labels):
    book = TrialBook(path)
    watcher = supervisor(sim, **{"version": SHA, **labels})
    try:
        return run_first_trial(book, trial_id, SMALL, ROLES, allowance, lambda *args: 0, supervisor=watcher, meter=sim.meter,
                               clock=sim.clock, cores=lambda: 1), book.trials(), book.started_once()
    finally:
        book.close()


FIRSTS = {  # how the first start ends: its script, and what it leaves in the book
    "failed": ([("ask",), ("spend", 0.5, 0.5), ("raise",)], Outcome("failed", "step_failed", 1, 500), ("A", "failed", "step_failed", 2, 1, 1, 500)),
    "completed": ([("return", 0)], Outcome("completed", "completed", 0, 0), ("A", "completed", "completed", 2, 1, 0, 0)),
    "at the hand limit": (hand(0.5), Outcome("stopped", "hand_limit", 1, 500), ("A", "stopped", "hand_limit", 2, 1, 1, 500)),
    "at the time limit": ([("ask",), ("spend", 9.0, 9.0)], Outcome("stopped", "cpu_limit", 0, 2000), ("A", "stopped", "cpu_limit", 2, 1, 1, 2000)),
}
AGAIN = {"another trial id": {"trial_id": "B"}, "another run": {"trial_id": "B", "run_id": "run-2"},
         "another version": {"trial_id": "B", "version": "1" * 40}, "another task": {"trial_id": "B", "task": "something else"},
         "the same": {}}


@pytest.mark.parametrize("how", list(FIRSTS))
@pytest.mark.parametrize("again", list(AGAIN))
def test_once_started_it_is_not_started_again_under_any_other_name(tmp_path, how, again):
    path = str(tmp_path / "trials.db")
    script, outcome, row = FIRSTS[how]
    found, trials, once = first(path, Sim(script))
    assert found == outcome and trials == [row]
    assert once == [(FIRST_TRIAL, "A", "CASH-01 guard test", SHA, "run-1")]
    late = Sim(hand(0.5))  # 500 + 2000 <= 4000 ms and 1 + 1 <= 2 hands: the allowance alone would let it in
    found, trials, kept = first(path, late, **AGAIN[again])
    assert found == Outcome("refused", "started_before") and late.groups == []  # no group, no permit
    assert trials == [row] and kept == once  # what the first start used stays as booked


def test_a_first_start_that_crashed_is_still_the_one_start(tmp_path):
    path = str(tmp_path / "trials.db")
    sim = Sim(hand(0.5))
    book = TrialBook(path)

    class Down(BaseException):
        pass

    def poll(timeout_us):
        raise Down

    watcher = supervisor(sim, version=SHA)
    real = sim.spawn

    def spawn(step, args):
        group = real(step, args)
        group.poll = poll  # the process goes down with the group running
        return group

    sim.spawn = spawn
    with pytest.raises(Down):
        run_first_trial(book, "A", SMALL, ROLES, TWICE, lambda *args: 0, supervisor=watcher, meter=sim.meter, clock=sim.clock,
                        cores=lambda: 1)
    book.close()
    book = TrialBook(path)
    assert book.trials() == [("A", "open", "open", 2, 1, 0, 0)] and book.started_once() == [(FIRST_TRIAL, "A", "CASH-01 guard test", SHA, "run-1")]
    book.close()
    for again in AGAIN.values():
        late = Sim(hand(0.5))
        found, trials, _ = first(path, late, **again)
        assert found == Outcome("refused", "started_before") and late.groups == [] and trials == [("A", "open", "open", 2, 1, 0, 0)]


def test_a_start_refused_before_anything_is_opened_writes_nothing_and_may_be_tried_again(tmp_path):
    path = str(tmp_path / "trials.db")
    for sim, more, code in ((Sim(hand(0.5), lacking=("one_core",)), {}, "supervisor_missing"),
                            (Sim(hand(0.5)), {"allowance": Allowance(1, 1)}, "allowance_exhausted"),
                            (Sim(hand(0.5)), {"version": "abc"}, "unlabelled"), (Sim(hand(0.5)), {"version": "0" * 39 + "G"}, "unlabelled"),
                            (Sim(hand(0.5)), {"run_id": ""}, "unlabelled"), (Sim(hand(0.5)), {"task": None}, "unlabelled")):
        found, trials, once = first(path, sim, **more)
        assert found == Outcome("refused", code) and sim.groups == [] and trials == [] and once == []
    book = TrialBook(path)
    sim = Sim(hand(0.5))
    blind = run_first_trial(book, "A", SMALL, ROLES, TWICE, lambda *args: 0, supervisor=supervisor(sim, version=SHA),
                            meter=lambda: None, clock=sim.clock, cores=lambda: 1)  # how much is left cannot be told
    assert blind == Outcome("refused", "quota_unknown") and sim.groups == [] and book.trials() == [] and book.started_once() == []
    book.close()
    found, _, once = first(path, Sim(hand(0.5)))
    assert found == Outcome("stopped", "hand_limit", 1, 500) and len(once) == 1


def test_a_book_whose_use_is_not_known_opens_no_first_trial_and_keeps_no_mark(tmp_path):
    path = str(tmp_path / "trials.db")
    book = TrialBook(path)
    sim = Sim([("ask",), ("child", True), ("spend", 9.0, 9.0)])
    assert run_trial(book, "earlier", SMALL, ROLES, TWICE, lambda *args: 0, supervisor=supervisor(sim), meter=sim.meter,
                     clock=sim.clock, cores=lambda: 1).code == "group_not_stopped"
    book.close()
    late = Sim(hand(0.5))
    found, trials, once = first(path, late)
    assert found == Outcome("refused", "quota_unknown") and late.groups == [] and len(trials) == 1 and once == []


def test_other_trials_in_the_same_book_are_opened_as_before(tmp_path):
    path = str(tmp_path / "trials.db")
    assert first(path, Sim(hand(0.5)), allowance=Allowance(40, 20))[0] == Outcome("stopped", "hand_limit", 1, 500)
    book = TrialBook(path)
    for n in range(3):
        sim = Sim(hand(0.5))
        assert run_trial(book, f"T{n}", SMALL, ROLES, Allowance(40, 20), lambda *args: 0, supervisor=supervisor(sim), meter=sim.meter,
                         clock=sim.clock, cores=lambda: 1) == Outcome("stopped", "hand_limit", 1, 500)
    assert len(book.trials()) == 4 and len(book.started_once()) == 1
    book.close()
