"""CASH-02A: the entry for a measured run, on made-up groups and clocks. Nothing is started for real.

Issue #1, comment 8132134110.
"""

from dataclasses import replace

import pytest

from training.t0_entry import SHARES, Plan, run_t0
from training.trial_guard import Budget, Outcome, TrialBook

from .test_group_supervisor import ROLES, Sim, hand, supervisor

SHA, OTHER = "a" * 40, "b" * 40
SMALL = Budget(2, 1)
JOURNALS = pytest.mark.parametrize("journal", ["delete", "wal"])


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "t0.db")


def plan(path, **more):
    return Plan(**{"kind": "cash", "task": "CASH-02 T0", "version": SHA, "run_id": "run-1", "book_path": path,
                   "depends_on": (OTHER,), "inputs": ("fixture-60-61",), "enabled": True, **more})


def run(plan_, book, sim, name="a", budget=SMALL, meter=None, **labels):
    watcher = supervisor(sim, **{"task": plan_.task, "version": plan_.version, "run_id": plan_.run_id, **labels})
    return run_t0(plan_, book, name, budget, ROLES, lambda *args: 0, supervisor=watcher, meter=meter or sim.meter, clock=sim.clock,
                  cores=lambda: 1)


def test_it_is_off_unless_the_plan_says_so_and_a_plan_that_is_not_one_starts_nothing(path):
    book = TrialBook(path)
    for bad, code in ((replace(plan(path), enabled=False), "disabled"), (Plan("cash", "t", SHA, "r", path), "disabled"),
                      (replace(plan(path), enabled=1), "disabled"), (replace(plan(path), kind="sng"), "bad_plan"),
                      (replace(plan(path), version="abc"), "bad_plan"), (replace(plan(path), version=SHA[:39] + "G"), "bad_plan"),
                      (replace(plan(path), depends_on=("abc",)), "bad_plan"), (replace(plan(path), task=""), "bad_plan"),
                      (replace(plan(path), book_path="t0.db"), "bad_plan"), (replace(plan(path), inputs=["x"]), "bad_plan"),
                      (None, "bad_plan")):
        sim = Sim(hand(0.5))
        found = run(bad if bad is not None else plan(path), book, sim) if bad is not None else run_t0(None, book, "a", SMALL, ROLES, None)
        assert found.outcome == Outcome("refused", code) and sim.groups == [] and book.trials() == []
    for name in ("", "A", "a b", "../a", "a:b", None):
        sim = Sim(hand(0.5))
        assert run(plan(path), book, sim, name=name).outcome == Outcome("refused", "bad_name") and sim.groups == []
    book.close()


def test_another_book_another_version_another_task_or_another_run_starts_nothing(path, tmp_path):
    book, other = TrialBook(path), TrialBook(str(tmp_path / "other.db"))
    sim = Sim(hand(0.5))
    assert run(plan(path), other, sim).outcome == Outcome("refused", "book_mismatch")
    for labels in ({"version": OTHER}, {"task": "something else"}, {"run_id": "run-2"}):
        assert run(plan(path), book, sim, **labels).outcome == Outcome("refused", "version_mismatch")
    assert sim.groups == [] and book.trials() == [] and other.trials() == []
    book.close()
    other.close()


@pytest.mark.parametrize("script, status, code", [([("spend", 0.5, 0.5), ("return", 0)], "completed", "completed"),
                                                  ([("spend", 0.5, 0.5), ("raise",)], "failed", "step_failed")],
                         ids=["completed", "failed"])
def test_a_parent_s_200_ms_and_a_group_s_500_that_the_children_s_count_shows_too_are_700_also_when_it_fails(path, script, status, code):
    book = TrialBook(path)
    sim = Sim(script)

    def meter():  # this process has used 0.2 s since the start once the group has run; the group is in the children's count
        own, kids = sim.meter()
        return own + (0.2 if sim.groups and sim.groups[0].cpu else 0.0), kids

    found = run(plan(path), book, sim, meter=meter)
    assert found.outcome == Outcome(status, code, 0, 700) and found.halted is False
    assert found.kind_left_ms == SHARES["cash"] * 1000 - 700 and found.trial_id == "cash:a" and found.plan == plan(path)
    assert book.trials() == [("cash:a", status, code, 2, 1, 0, 700)]
    book.close()


def test_the_three_shares_are_two_twelve_and_ten_hours_and_none_lends_to_another(path):
    assert SHARES == {"speed": 7200, "cash": 43200, "mtt": 36000} and sum(SHARES.values()) == 24 * 3600
    book = TrialBook(path)
    full = Budget(1800, 1000)
    for n in range(4):  # four half hours of speed tests: the two hours are gone
        sim = Sim([("spend", 5000.0, 5000.0)])
        found = run(plan(path, kind="speed"), book, sim, name=f"s{n}", budget=full)
        assert found.outcome == Outcome("stopped", "cpu_limit", 0, 1_800_000) and found.kind_left_ms == (3 - n) * 1_800_000
    sim = Sim(hand(0.5))
    found = run(plan(path, kind="speed"), book, sim, name="s4", budget=SMALL)
    assert found.outcome == Outcome("refused", "share_exhausted") and found.kind_left_ms == 0 and sim.groups == []  # not from cash
    for kind in ("cash", "mtt"):  # and the others have all of theirs
        sim = Sim(hand(0.5))
        found = run(plan(path, kind=kind), book, sim, name="x")
        assert found.outcome.status == "stopped" and found.kind_left_ms == SHARES[kind] * 1000 - 500
    book.close()


def test_a_share_takes_exactly_what_fits_and_not_a_second_more(path):
    book = TrialBook(path)
    db = book._db
    db.execute("INSERT INTO trial VALUES ('speed:old', 'stopped', 'cpu_limit', 1800, 1000, 0, ?)", (7200 * 1000 - 2000,))
    db.execute("INSERT INTO trial VALUES ('cash:old', 'stopped', 'cpu_limit', 1800, 1000, 0, 123456)")
    sim = Sim(hand(0.5))
    assert run(plan(path, kind="speed"), book, sim, name="a", budget=Budget(3, 1)).outcome == Outcome("refused", "share_exhausted")
    assert sim.groups == []
    found = run(plan(path, kind="speed"), book, sim, name="a", budget=Budget(2, 1))
    assert found.outcome == Outcome("stopped", "hand_limit", 1, 500) and found.kind_left_ms == 1500
    book.close()


def test_a_trial_of_no_kind_in_the_book_leaves_no_share_known(path):
    book = TrialBook(path)
    book._db.execute("INSERT INTO trial VALUES ('T1', 'stopped', 'cpu_limit', 1800, 1000, 0, 5)")
    sim = Sim(hand(0.5))
    found = run(plan(path), book, sim)
    assert found.outcome == Outcome("refused", "quota_unknown") and found.halted and sim.groups == []
    book.close()


UNKNOWN = {
    "a group not seen to stop": ([("ask",), ("child", True), ("spend", 9.0, 9.0)], "group_not_stopped"),
    "a group that cannot be measured": ("blind", "supervisor_failed"),
}


@JOURNALS
@pytest.mark.parametrize("how", [*UNKNOWN, "closing not confirmed", "the last answer of a sound closing lost"])
@pytest.mark.parametrize("next_kind", ["cash", "speed", "mtt"])
def test_a_run_that_leaves_anything_not_known_halts_the_book_for_every_kind_across_reopening(path, journal, how, next_kind):
    import sqlite3

    db = sqlite3.connect(path)
    db.execute(f"PRAGMA journal_mode={journal}")
    db.close()
    book = TrialBook(path)
    if how in UNKNOWN:
        script, code = UNKNOWN[how]
        sim = Sim(hand(0.5), blind=True) if script == "blind" else Sim(script)
    else:
        sim, code, real = Sim(hand(0.5)), "settle_unconfirmed", book.settle
        if how == "closing not confirmed":
            read = book._history
            book.settle = lambda *args: (setattr(book, "_history", lambda db=None: read(db) if db is None else None), real(*args))[1]
        else:  # every step of the closing is done and in the file; only the answer does not arrive
            book.settle = lambda *args: (real(*args), False)[1]
    found = run(plan(path), book, sim)
    assert found.outcome.code == code and found.halted is True and found.kind_left_ms is None
    kept = TrialBook(path).trials()
    if how == "the last answer of a sound closing lost":
        assert kept == [("cash:a", "stopped", "hand_limit", 2, 1, 1, 500)] and book.unconfirmed() == []  # the book itself is sound
    book.close()
    book = TrialBook(path)  # a new process
    late = Sim(hand(0.5))
    again = run(plan(path, kind=next_kind, run_id="run-2"), book, late, name="b")
    assert again.outcome == Outcome("refused", "halted") and again.halted and late.groups == []  # stopped; not tried again
    assert book.trials() == kept  # and not a record removed
    book.close()


def test_the_first_small_trial_goes_through_the_start_once_entry(path):
    book = TrialBook(path)
    found = run(plan(path, first=True), book, Sim([("ask",), ("spend", 0.5, 0.5), ("raise",)]))
    assert found.outcome == Outcome("failed", "step_failed", 1, 500) and not found.halted
    book.close()
    book = TrialBook(path)
    late = Sim(hand(0.5))
    again = run(plan(path, first=True, run_id="run-2"), book, late, name="b")
    assert again.outcome == Outcome("refused", "started_before") and late.groups == [] and len(book.trials()) == 1
    assert run(plan(path, run_id="run-2"), book, late, name="c").outcome == Outcome("stopped", "hand_limit", 1, 500)  # another, ordinary run
    book.close()
