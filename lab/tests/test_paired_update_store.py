"""CASH-03B: the paired update on the files of the cash-game chain - four tables, four stores, four ledgers.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not
part of this branch; without them this module is skipped.
"""

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
chain = pytest.importorskip("database.cash_rebuy_resume", reason="the cash-game chain of #20 is not in this branch")
cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")
FeedPlan = pytest.importorskip("database.cash_feed", reason="database/cash_feed.py of #20 is not in this branch").FeedPlan

from dataclasses import replace

from agents.seat_policy import PRESSURE
from training.cash_scenarios import ScenarioRun
from training.paired_update import paired_update
from training.t0_entry import run_in_progress
from training.trial_guard import Budget, TrialBook

from .test_cash_scenarios import GROUPS, ROOT, Inside, entry, expected
from .test_paired_update import BETTER, TIE, TRIAL, paired, roles_of
from .test_referee_ledger_store import RULES as FEED_RULES
from .test_referee_rebuy_ledger_store import fresh
from .test_referee_submit_store import opened


def judged(tmp_path, labels, journal, chunk):
    scenarios = [replace(one, plan=FeedPlan(one.plan.session_id, one.table, 1, FEED_RULES, one.plan.seats, 2)) for one in paired(labels)]
    books = []
    for n in range(len(scenarios)):
        (tmp_path / f"books-{n}").mkdir()
        src, dst = fresh(tmp_path / f"books-{n}", journal)
        books.append((opened(src), cl.CashLedger(dst)))
    path = str(tmp_path / "t0.db")
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, cl, run_id="run-1", trial_id="cash:a",
                       live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book, inside = TrialBook(path), Inside()
    try:
        record = made.run(entry(path), book, "a", Budget(60, 4), supervisor=inside, meter=inside.meter,
                          outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1, chunk=chunk)
        return record, made, paired_update(made, expected(scenarios, path=path), PRESSURE, "open_bps", 5000)
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("chunk", [1, 4])
def test_the_update_judged_on_real_books_keeps_the_better_trial_and_ties_keep_the_parent(tmp_path, journal, chunk):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    record, made, (found, _, checked, _) = judged(tmp_path / "a", BETTER, journal, chunk)
    assert record.outcome.hands == 4 and made.permits == (1, 2, 3, 4) and all(result.ok and result.stored == 1 for result in made.result)
    assert found.kept is True and found.trial_net - found.parent_net == 37240 and found.after() == TRIAL
    for row, result in zip(checked, made.result, strict=True):
        assert row["net"] == result.scores[0].net_cents  # the hero's net the update read is the one the batch path booked
    _, _, (tie, _, _, _) = judged(tmp_path / "b", TIE, journal, chunk)
    assert tie.kept is False and tie.parent_net == tie.trial_net and tie.after() == PRESSURE


def test_a_book_the_next_entry_would_stop_on_gives_no_update_from_four_real_tables(tmp_path):
    """Review 8144699584: hand-7 / 63 on real books; each fault alone gave the very update of the clean book."""
    import shutil
    import sqlite3

    from training.candidate_update import Refused
    from training.hand_evidence import BadEvidence

    from .test_cash_scenarios_store import FAULTS

    record, made, (found, _, _, _) = judged(tmp_path, BETTER, "DELETE", 4)
    path = str(tmp_path / "t0.db")
    wanted = expected(list(made.scenarios), path=path)
    assert record.outcome.hands == 4 and found.kept is True and found.trial_net - found.parent_net == 37240
    shutil.copy(path, path + ".kept")
    for sql in (*FAULTS, "UPDATE tail SET ms = 61000", "INSERT INTO unconfirmed VALUES ('cash:a')"):
        db = sqlite3.connect(path)
        assert db.execute(sql).rowcount == 1
        db.commit()
        db.close()
        with pytest.raises((BadEvidence, Refused)):  # FAULTS has the rows of a run that is not there too (8144974326)
            paired_update(made, wanted, PRESSURE, "open_bps", 5000)
        assert made.permits == (1, 2, 3, 4) and made.done == 4
        shutil.copy(path + ".kept", path)
        assert paired_update(made, wanted, PRESSURE, "open_bps", 5000)[0] == found  # the clean book: the same update
