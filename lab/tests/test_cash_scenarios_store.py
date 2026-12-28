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
FeedPlan = pytest.importorskip("database.cash_feed", reason="database/cash_feed.py of #20 is not in this branch").FeedPlan

from dataclasses import replace

from training.cash_scenarios import ScenarioRun
from training.hand_evidence import BadEvidence
from training.t0_entry import run_in_progress
from training.trial_guard import Budget, TrialBook

from .test_cash_scenarios import (
    GROUPS,
    ROOT,
    STORY,
    Inside,
    entry,
    expected,
    planned,
    roles_of,
)
from .test_referee_ledger_store import RULES as FEED_RULES
from .test_referee_rebuy_ledger_store import fresh
from .test_referee_submit_store import opened, rows


def stored_plan(journal="DELETE"):
    return [replace(one, plan=FeedPlan("S-" + one.label, one.table, 1, FEED_RULES, one.plan.seats, 2)) for one in planned()]


def ran(tmp_path, journal, chunk=1, cost=0.25):
    files = []
    for n in range(2):  # a store and a ledger for each scenario
        (tmp_path / f"books-{n}").mkdir()
        files.append(fresh(tmp_path / f"books-{n}", journal))
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    path = str(tmp_path / "t0.db")
    scenarios = stored_plan()
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, cl, run_id="run-1", trial_id="cash:a",
                       live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book, inside = TrialBook(path), Inside(cost)
    try:
        record = made.run(entry(path), book, "a", Budget(60, 2),
                          supervisor=inside, meter=inside.meter, outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own,
                          cores=lambda: 1, chunk=chunk)
        try:
            found = made.verified_evidence(expected(scenarios, path=path))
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


def test_one_source_file_opened_twice_refuses_the_run_before_anything_is_dealt(tmp_path):
    """Review 8143915667: the real stores - two connections to one source, and one target for both."""
    from training.cash_flow import FlowError

    files = []
    for n in range(2):
        (tmp_path / f"books-{n}").mkdir()
        files.append(fresh(tmp_path / f"books-{n}", "DELETE"))
    scenarios = stored_plan()
    for same in ("source", "target"):
        if same == "source":
            books = [(opened(files[0][0]), cl.CashLedger(files[0][1])), (opened(files[0][0]), cl.CashLedger(files[1][1]))]
        else:
            books = [(opened(files[0][0]), cl.CashLedger(files[0][1])), (opened(files[1][0]), cl.CashLedger(files[0][1]))]
        made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, cl, run_id="run-1", trial_id="cash:a", live=lambda *_: True)
        asked = []
        try:
            with pytest.raises(FlowError) as raised:
                made._step(2, roles_of(scenarios).train_seeds, roles_of(scenarios).train_opponents, lambda asked=asked: asked.append(1) or True)
            assert raised.value.code == "bad_books" and asked == [] and made.permits == ()
            assert all(rows(src)["hands"] == [] for src, _ in files)
        finally:
            for store, ledger in books:
                store.close()
                ledger.close()


def refused_whole(tmp_path, scenarios, books_of=None):
    from training.cash_flow import FlowError

    files = []
    for n in range(2):
        (tmp_path / f"books-{n}").mkdir()
        files.append(fresh(tmp_path / f"books-{n}", "DELETE"))
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files] if books_of is None else books_of(files)
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, cl, run_id="run-1", trial_id="cash:a", live=lambda *_: True)
    asked = []
    try:
        with pytest.raises(FlowError) as raised:
            made._step(2, roles_of(scenarios).train_seeds, roles_of(scenarios).train_opponents, lambda: asked.append(1) or True)
        assert asked == [] and made.permits == () and made.done == 0
        assert all(rows(src)["hands"] == [] for src, _ in files)  # nothing of any scenario was written
        return raised.value.code
    finally:
        for store, ledger in books:
            store.close()
            ledger.close()


@pytest.mark.parametrize("change", [{"first_hand_seq": 3}, {"planned_hands": 2}, {"table_id": "elsewhere"}])
def test_a_second_feed_plan_the_batch_path_refuses_is_found_before_the_first_scenario_writes(tmp_path, change):
    """Review 8144437254: the first scenario was settled, and only then did the second say settle_failed."""
    scenarios = stored_plan()
    scenarios[1] = replace(scenarios[1], plan=replace(scenarios[1].plan, **change))
    assert refused_whole(tmp_path, scenarios) == "bad_plan"


def test_a_source_opened_by_a_hard_link_is_the_same_source(tmp_path):
    """Review 8144437254, DELETE journal: two independent targets, and the second source a hard link to the first."""
    import os

    def linked(files):
        os.link(files[0][0], tmp_path / "hard.db")
        return [(opened(files[0][0]), cl.CashLedger(files[0][1])), (opened(str(tmp_path / "hard.db")), cl.CashLedger(files[1][1]))]

    assert refused_whole(tmp_path, stored_plan(), linked) == "bad_books"


FAULTS = (  # review 8144699584: one thing changed in a fresh copy of the book, each a book the next entry stops on
    "UPDATE once SET name = 'other'",
    "UPDATE handover SET own = -1",
    "UPDATE handover SET children = -1",
    "UPDATE tail SET ms = 1",
    "INSERT INTO handover VALUES ('run-9', 1.25, 0, 60000)",  # review 8144974326: rows of a run that is not there
    "INSERT INTO tail VALUES ('run-9', 0, 0, 0)",
    *STORY,  # review 8145483454: a trial nobody ran, a trial of two runs, a trial booked as its run did not end
)


def test_a_book_the_next_entry_would_stop_on_gives_no_evidence_of_the_real_settling(tmp_path):
    import shutil
    import sqlite3

    record, made, found, _ = ran(tmp_path, "DELETE", chunk=2)
    path = str(tmp_path / "t0.db")
    assert record.outcome.hands == 2 and record.outside_ms == 0 and len(found) == 2 and made.permits == (1, 2)
    shutil.copy(path, path + ".kept")
    for sql in FAULTS:
        db = sqlite3.connect(path)
        assert db.execute(sql).rowcount == 1
        db.commit()
        db.close()
        with pytest.raises(BadEvidence) as raised:
            made.verified_evidence(expected(stored_plan(), path=path))
        assert raised.value.code in ("book_differs", "run_not_cleared"), sql
        assert made.permits == (1, 2) and made.done == 2  # what was used stays used
        shutil.copy(path + ".kept", path)
        assert len(made.verified_evidence(expected(stored_plan(), path=path))) == 2  # the book as it was: borne out again
