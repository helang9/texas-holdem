"""CASH-04D on the files of the cash-game chain: the fixed case, stored, booked and read back. Nothing is timed.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not part of this branch; without them this
module is skipped. Temporary files, virtual cents; the supervisor calls the step in this process and the meter
and the clock are numbers.
"""

import sqlite3
from fractions import Fraction
from types import SimpleNamespace

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")
feed = pytest.importorskip("database.cash_feed", reason="database/cash_feed.py of #20 is not in this branch")

from training.ledger_audit import audit
from training.t0_timing import CASE, timing
from training.trial_guard import TrialBook

from .test_referee_rebuy_ledger import NET
from .test_referee_rebuy_ledger_store import fresh
from .test_referee_submit_store import opened, rows
from .test_t0_timing import SHA, Inside

JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])
RULES = (("sb", 100), ("bb", 200), ("ante", 0), ("rake_bps", 500), ("cap", 600))


def plan_of(arm):
    return feed.FeedPlan(f"S-t0-{arm}", "T", 2, RULES, tuple((seat, f"T0-{arm}-{seat}") for seat in range(6)), 2)


def ran(tmp_path, journal, chunk=1, cost=0.25, **more):
    files = []
    for arm in "ab":
        (tmp_path / arm).mkdir(exist_ok=True)
        files.append(fresh(tmp_path / arm, journal))
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    clock = SimpleNamespace(own=1.0)
    watch = tuple(Inside(clock, run_id, cost) for run_id in ("speed-a", "speed-b"))
    meter = lambda: (clock.own, 0.0)
    measures = {"meter": meter, "outer_meter": meter, "clock": lambda: clock.own, "cores": lambda: 1, "chunk": chunk}
    path = str(tmp_path / "t0.db")
    book = TrialBook(path)
    try:
        found = timing(book, SHA, ("speed-a", "speed-b"), (plan_of("a"), plan_of("b")), books, cl, watch,
                       (dict(measures), dict(measures)), **{"enabled": True, "history": (), **more})
        return found, book.trials(), files, path
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
def test_the_case_on_real_books_two_arms_alike_five_buy_in_again_rake_1200(tmp_path, journal, chunk):
    found, trials, files, path = ran(tmp_path, journal, chunk)
    assert found.valid is True and found.nets == (NET, NET) == (CASE.nets, CASE.nets) and found.difference == (0,) * 6
    assert found.hands == (2, 2) and found.cost_ms == (500 // chunk, 500 // chunk) == (trials[0][6], trials[1][6])
    assert found.per_hand_ms == (Fraction(250, chunk),) * 2 and found.used_ms == 1000 // chunk
    for src, dst in files:
        assert len(rows(src)["hands"]) == 2
        db = sqlite3.connect(dst)
        assert db.execute("SELECT count(*) FROM trajectories").fetchone()[0] == 6
        assert db.execute("SELECT count(*) FROM hands").fetchone()[0] == 2
        db.close()
    book = TrialBook(path)
    seen = audit(book, ())
    assert seen.first_taken is False and seen.used_ms["cash"] == 0 and seen.stops == ()
    book.close()


@JOURNALS
def test_asked_again_nothing_is_dealt_stored_or_booked_again(tmp_path, journal):
    found, trials, files, _ = ran(tmp_path, journal)
    again, rows_again, files, _ = ran(tmp_path, journal)
    assert found.valid is True and again.valid is False and again.reason.startswith("a:") and rows_again == trials
    assert [len(rows(src)["hands"]) for src, _ in files] == [2, 2]
