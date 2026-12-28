"""CASH-03A: the scenarios on the files of the cash-game chain - each a session of its own in one store and one ledger.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not
part of this branch; without them this module is skipped. Temporary files,
virtual cents, the stand-in table; the supervisor calls the step in this
process, the meter and the clock are numbers.
"""

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
chain = pytest.importorskip("database.cash_rebuy_resume", reason="the cash-game chain of #20 is not in this branch")
cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")

from dataclasses import replace

from database.cash_feed import FeedPlan

from training.cash_scenarios import ScenarioRun
from training.hand_evidence import BadEvidence
from training.t0_entry import Plan, run_in_progress
from training.trial_guard import Budget, TrialBook

from .test_cash_scenarios import OTHERS, ROOT, SHA, Inside, expected, planned, roles_of
from .test_referee_ledger_store import RULES as FEED_RULES
from .test_referee_rebuy_ledger_store import fresh
from .test_referee_submit_store import opened, rows


def stored_plan(journal="DELETE"):
    return [replace(one, plan=FeedPlan("S-" + one.label, one.table, 1, FEED_RULES, tuple((i, f"{one.label}-P{i}") for i in range(6)), 2)) for one in planned()]


def ran(tmp_path, journal, chunk=1, cost=0.25):
    files = []
    for n in range(2):  # a store and a ledger for each scenario
        (tmp_path / f"books-{n}").mkdir()
        files.append(fresh(tmp_path / f"books-{n}", journal))
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    path = str(tmp_path / "t0.db")
    scenarios = stored_plan()
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), OTHERS, books, cl, run_id="run-1", trial_id="cash:a",
                       live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book, inside = TrialBook(path), Inside(cost)
    try:
        record = made.run(Plan("cash", inside.task, SHA, "run-1", path, enabled=True, first=True), book, "a", Budget(60, 2),
                          supervisor=inside, meter=inside.meter, outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own,
                          cores=lambda: 1, chunk=chunk)
        try:
            found = made.verified_evidence(expected(scenarios), record, book)
        except BadEvidence as failed:
            found = failed.code
        return record, made, found, [src for src, _ in files]
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("chunk", [1, 2])
def test_two_scenarios_settle_as_two_sessions_and_their_evidence_is_the_batch_path_s_figures(tmp_path, journal, chunk):
    record, made, found, src = ran(tmp_path, journal, chunk)
    assert record.outcome.hands == 2 and record.halted is False and made.state == "settled" and made.permits == (1, 2)
    assert all(result.ok and result.stored == 1 for result in made.result)
    assert [sorted({row[0] for row in rows(one)["hands"]}) for one in src] == [["S-hand-63"], ["S-hand-64"]]
    for (mine, rebuilt, totals), result in zip(found, made.result, strict=True):
        assert totals["net"] == tuple(score.net_cents for score in result.scores) and totals["rake"] == result.rake_cents
        assert len(rebuilt) == 1 and sum(totals["net"]) == -totals["rake"] and mine["deal"].seed < 2**63


def test_the_two_journals_and_both_chunks_give_one_evidence(tmp_path):
    seen = []
    for n, (journal, chunk) in enumerate((("DELETE", 1), ("WAL", 2))):
        (tmp_path / str(n)).mkdir()
        seen.append(ran(tmp_path / str(n), journal, chunk)[2])
    assert seen[0] == seen[1] and type(seen[0]) is tuple


def test_scenarios_settled_under_a_run_that_went_over_give_no_evidence(tmp_path):
    record, made, found, _ = ran(tmp_path, "DELETE", 2, cost=61.0)
    assert (record.outcome.status, record.outcome.code) == ("failed", "cpu_overrun") and made.state == "settled"
    assert found == "run_not_whole"
