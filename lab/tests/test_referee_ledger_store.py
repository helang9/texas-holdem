"""D02-04H on the files of the cash-game chain: source store, ledger and one-step resume.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not
part of this branch; without them this module is skipped. In a throw-away
copy with them added it runs the cases of Issue #1, comment 8093186404, on
temporary files that are opened anew for every call, in both journal modes.
Virtual cents; session S, table T, trajectories P0.., first hand at sequence 2.
"""

import sqlite3

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
chain = pytest.importorskip("database.cash_rebuy_resume", reason="the cash-game chain of #20 is not in this branch")
cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")

from database.cash_feed import FeedPlan

from database.referee_ledger import resume_checked

from .test_referee_ledger import (
    BOUNDARY,
    OTHER_SEED,
    SHORT_RUN,
    SIX_RUN,
    THREE_SEEDS,
    refused,
)
from .test_referee_lookup_store import filled
from .test_referee_submit_store import JOURNALS, journal_of, opened, rows

RULES = (("sb", 100), ("bb", 200), ("ante", 0), ("rake_bps", 500), ("cap", 600))
ENTRIES = ("register_table", "submit", "submit_hand")


def plan_of(seats, hands=2):
    return FeedPlan("S", "T", hands, RULES, tuple((i, f"P{i}") for i in range(seats)), 2)


SIX_PLAN, SIX_FUNDING = plan_of(6), ((500000, 20000),) * 6
TWO_PLAN, TWO_FUNDING = plan_of(2), ((1000, 500), (1000, 50))


@pytest.fixture
def files(tmp_path):
    return str(tmp_path / "hands.db"), str(tmp_path / "ledger.db")


def ledger_of(path, journal):
    journal_of(path, journal)
    cl.CashLedger(path).close()


def books(path):
    """Every table of the ledger, row by row."""
    db = sqlite3.connect(path)
    try:
        names = [n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        return {name: sorted(db.execute(f"SELECT * FROM {name}").fetchall(), key=repr) for name in names}
    finally:
        db.close()


def one(src, dst, dealt, plan, funding, entry=None, seam=None):
    """One call on both files freshly opened: the answer and what the ledger was sent."""
    store, ledger, sent = opened(src), cl.CashLedger(dst), []

    def counting(name, honest):
        def counted(step):
            sent.append(name)
            return honest(step)

        return counted

    for name in ENTRIES:
        setattr(ledger, name, counting(name, getattr(ledger, name)))
    if seam:
        setattr(ledger, *seam)
    writes = ledger._db.total_changes
    try:
        if entry:
            found = entry(store, ledger, plan, funding, cl)
        else:
            found = resume_checked(dealt, plan, funding, store, ledger, cl)
        assert not store._db.in_transaction
        if not sent:
            assert ledger._db.total_changes == writes
        return found, sent
    finally:
        store.close()
        ledger.close()


def to_the_end(src, dst, dealt, plan, funding, limit=40):
    """Call until complete: the final answer and what each call sent."""
    history, source = [], rows(src)
    for _ in range(limit):
        found, sent = one(src, dst, dealt, plan, funding)
        history.append((found.code, found.stage, tuple(sent)))
        assert found.ok and len(sent) <= 1 and rows(src) == source
        if found.code == "complete":
            assert sent == [] and not found.sent
            return found, history
        assert found.code == "advanced" and found.sent and found.scores == () and found.rake_cents is None
    raise AssertionError("did not finish")


# ------------------------------------------------------------------- the two usual runs


@JOURNALS
def test_six_seats_fifteen_bookings_six_departures_and_a_last_call_that_only_reads(files, journal):
    src, dst = files
    filled(src, journal, *SIX_RUN.hands)
    ledger_of(dst, journal)
    found, history = to_the_end(src, dst, SIX_RUN, SIX_PLAN, SIX_FUNDING)
    assert [stage for _, stage, _ in history] == ["steps"] * 15 + ["seats"] * 6 + ["complete"]
    assert [s.net_cents for s in found.scores] == [-100, 0, 100, 0, 0, 0] and found.rake_cents == 0
    before = books(dst)
    assert one(src, dst, SIX_RUN, SIX_PLAN, SIX_FUNDING) == (found, []) and books(dst) == before


@JOURNALS
def test_two_seats_seven_bookings_two_departures_and_the_tenth_call_reads(files, journal):
    src, dst = files
    filled(src, journal, *SHORT_RUN.hands)
    ledger_of(dst, journal)
    found, history = to_the_end(src, dst, SHORT_RUN, TWO_PLAN, TWO_FUNDING)
    assert [stage for _, stage, _ in history] == ["steps"] * 7 + ["seats"] * 2 + ["complete"]
    assert [s.net_cents for s in found.scores] == [36, -50] and found.rake_cents == 14


# ------------------------------------------ the same results under another deal seed


@JOURNALS
def test_another_seed_in_the_source_is_stopped_on_an_empty_ledger_and_on_a_settled_one(files, journal, tmp_path):
    src, dst = files
    other = str(tmp_path / "other.db")
    filled(src, journal, *SIX_RUN.hands)
    filled(other, journal, *OTHER_SEED.hands)
    ledger_of(dst, journal)

    # the chain alone, never told the hands: it advances an empty ledger from the other source
    empty = books(dst)
    alone, sent = one(other, dst, None, SIX_PLAN, SIX_FUNDING, entry=chain.resume_one)
    assert alone.code == "advanced" and sent == ["register_table"]
    ledger_of(str(tmp_path / "fresh.db"), journal)
    fresh = str(tmp_path / "fresh.db")
    assert books(fresh) == empty
    assert one(other, fresh, SIX_RUN, SIX_PLAN, SIX_FUNDING) == (refused("hand_conflict", "source", 2), [])
    assert books(fresh) == empty

    # a ledger settled from the right source: the chain alone still gives scores from the other one
    settled, _ = to_the_end(src, fresh, SIX_RUN, SIX_PLAN, SIX_FUNDING)
    before, source = books(fresh), rows(other)
    alone, sent = one(other, fresh, None, SIX_PLAN, SIX_FUNDING, entry=chain.resume_one)
    assert alone.code == "complete" and alone.scores == settled.scores and sent == []
    found, sent = one(other, fresh, SIX_RUN, SIX_PLAN, SIX_FUNDING)
    assert found == refused("hand_conflict", "source", 2) and sent == []
    assert found.scores == () and found.rake_cents is None and books(fresh) == before and rows(other) == source


@JOURNALS
@pytest.mark.parametrize("stored, code, n", [(SIX_RUN.hands[:1], "hand_missing", 2), ((), "hand_missing", 1),
                                             (THREE_SEEDS.hands, "hand_extra", 3)], ids=["one-short", "empty", "one-more"])
def test_a_source_a_hand_short_or_a_hand_long_reaches_no_ledger(files, journal, stored, code, n):
    src, dst = files
    filled(src, journal, *stored)
    ledger_of(dst, journal)
    before = books(dst)
    assert one(src, dst, SIX_RUN, SIX_PLAN, SIX_FUNDING) == (refused(code, "source", n), []) and books(dst) == before


@JOURNALS
def test_a_source_that_cannot_be_read_reaches_no_ledger(files, journal):
    src, dst = files
    filled(src, journal, *SIX_RUN.hands)
    ledger_of(dst, journal)
    before = books(dst)
    store, ledger = opened(src), cl.CashLedger(dst)
    store._db.execute("BEGIN")  # the caller's own transaction on the source
    found = resume_checked(SIX_RUN, SIX_PLAN, SIX_FUNDING, store, ledger, cl)
    assert found == refused("outcome_unknown", "source") and store._db.in_transaction
    store._db.execute("ROLLBACK")
    store.close()
    ledger.close()
    assert books(dst) == before


# -------------------------------------------------------------- a run not to be booked


@JOURNALS
@pytest.mark.parametrize("planned", [2, 3], ids=["two-planned", "three-planned"])
def test_a_run_that_stopped_at_a_boundary_is_not_settled_though_both_hands_are_stored(files, journal, planned):
    src, dst = files
    filled(src, journal, *BOUNDARY.hands)
    ledger_of(dst, journal)
    before = books(dst)
    found, sent = one(src, dst, BOUNDARY, plan_of(2, planned), TWO_FUNDING)
    assert found == refused("segment_boundary", "batch", 3) and sent == [] and books(dst) == before


@JOURNALS
def test_a_plan_of_one_hand_is_not_booked_from_the_first_hand_of_a_run_of_two(files, journal):
    src, dst = files
    filled(src, journal, *SHORT_RUN.hands[:1])
    ledger_of(dst, journal)
    before = books(dst)
    found, sent = one(src, dst, SHORT_RUN, plan_of(2, 1), TWO_FUNDING)
    assert found == refused("hands_not_planned", "batch") and sent == [] and books(dst) == before


# ------------------------------------------------------------- faults in the ledger


def boom(*_):
    raise RuntimeError("MARK-7 987654")


@JOURNALS
@pytest.mark.parametrize("seam", ["before_commit", "after_commit"])
@pytest.mark.parametrize("at", [0, 3, 5, 6, 8], ids=["table", "buyin", "hand-1", "hand-2", "leave"])
def test_a_fault_while_booking_is_not_retried_and_the_next_calls_finish_as_without_it(files, journal, seam, at, tmp_path):
    src, dst = files
    clean = str(tmp_path / "clean.db")
    filled(src, journal, *SHORT_RUN.hands)
    for path in (dst, clean):
        ledger_of(path, journal)
    wanted, _ = to_the_end(src, clean, SHORT_RUN, TWO_PLAN, TWO_FUNDING)
    source = rows(src)

    for _ in range(at):
        assert one(src, dst, SHORT_RUN, TWO_PLAN, TWO_FUNDING)[0].code == "advanced"
    found, sent = one(src, dst, SHORT_RUN, TWO_PLAN, TWO_FUNDING, seam=(seam, boom))
    assert not found.ok and found.sent and len(sent) == 1  # sent once, not again in this call
    assert found.scores == () and found.rake_cents is None and "MARK" not in repr(found)
    done, history = to_the_end(src, dst, SHORT_RUN, TWO_PLAN, TWO_FUNDING)
    assert done == wanted and len(history) == 10 - at - (seam == "after_commit")  # only what was missing
    assert books(dst) == books(clean) and rows(src) == source
