"""D02-02F: a fully booked cash session reconciled seat by seat, read-only, before leaving.

Cases from Issue #1, comment 7985770573. Session S at table T as in
test_cash_feed: bankroll 2000 and buy-in 1000 each, 3 planned hands, blinds
100/200, 500 basis points capped at 600. All amounts are virtual cents.

Every test needs the cash ledger of PR #4 at 57a4449 outside the checkout;
see test_cash_feed for how to provide CASH_LEDGER_FILE. Without it they are
skipped.
"""

import shutil
import sqlite3
from fractions import Fraction
from pathlib import Path

import pytest

from database.cash_feed import FeedPlan
from database.cash_reconcile import Reconciliation, SeatScore, reconcile
from database.hand_store import HandStore

from .test_cash_continuity import filled
from .test_cash_feed import (
    PLAN,
    cl,
    feed,
    finished,
    hand1,
    hand2,
    hand3,
    opened,
    reopened,
    state,
)

pytestmark = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")

FUNDING = ((2000, 1000), (2000, 1000))
SCORES = (
    SeatScore(0, "A", ((0, 2000), (2, 1800), (3, 1900), (4, 1800)), -200, Fraction(-100, 3), Fraction(1, 10)),
    SeatScore(1, "B", ((0, 2000), (2, 2180), (3, 2080), (4, 2180)), 180, Fraction(30), Fraction(5, 109)),
)
TABLES = ("trajectories", "events", "postings", "balances", "equity_samples", "tables", "table_seats",
          "table_rake", "hands", "fault_audit")


@pytest.fixture(scope="module")
def fixture_dir(tmp_path_factory):
    """The source and the fully booked ledger, built once; each test works on its own copy."""
    root = tmp_path_factory.mktemp("full")
    filled(str(root / "source.db"), "S", [hand1(), hand2(), hand3()])
    ledger = opened(str(root / "ledger.db"))
    assert feed(str(root / "source.db"), ledger).ok
    finished(ledger)
    ledger.close()
    return root


@pytest.fixture
def full(fixture_dir, tmp_path):
    for name in ("source.db", "ledger.db"):
        shutil.copy(fixture_dir / name, tmp_path / name)
    return str(tmp_path / "source.db"), str(tmp_path / "ledger.db")


def dump(path):
    db = sqlite3.connect(path)
    try:
        return {t: db.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall() for t in TABLES}
    finally:
        db.close()


def examine(src, dst, plan=PLAN, funding=FUNDING):
    """Twice on one connection, then twice more after reopening; neither file may change."""
    before = Path(src).read_bytes(), Path(dst).read_bytes(), dump(dst)
    answers = []
    for _ in range(2):
        store, ledger = HandStore(src), reopened(dst)
        for _ in range(2):
            answers.append(reconcile(store, ledger, plan, funding, cl))
        store.close()
        ledger.close()
    assert (Path(src).read_bytes(), Path(dst).read_bytes(), dump(dst)) == before
    assert all(a == answers[0] for a in answers)
    return answers[0]


def damage(dst, statement, *args, rows=1):
    db = sqlite3.connect(dst)
    assert db.execute(statement, args).rowcount == rows
    db.commit()
    db.close()


def caught(src, dst, code, place):
    found = examine(src, dst)
    assert found == Reconciliation(False, code, place) and found.scores == ()


def test_three_hands_reconcile(full):
    src, dst = full
    assert examine(src, dst) == Reconciliation(True, "ok", "", SCORES)
    ledger = reopened(dst)
    for score in SCORES:  # the same figures the ledger gives, reached without asking it
        summary = ledger.summary(score.trajectory_id)
        assert summary.event_count == 5 and summary.status == "open"
        assert (summary.net_cents, summary.bb_per_100_planned, summary.max_drawdown) == (
            score.net_cents, score.bb_per_100_planned, score.max_drawdown)
    ledger.close()


def test_two_hands_are_not_finished_until_the_feed_goes_on(tmp_path):
    src, dst = str(tmp_path / "source.db"), str(tmp_path / "ledger.db")
    filled(src, "S", [hand1(), hand2(), hand3()])
    ledger = opened(dst)

    class Stop(Exception):
        pass

    def stop(hand):
        if hand.hand_no == 3:
            raise Stop

    ledger.before_commit = stop
    with pytest.raises(Stop):
        feed(src, ledger)
    ledger.close()
    caught(src, dst, "session_incomplete", "hands[hand_no=3]")
    ledger = reopened(dst)
    assert [ledger.summary(t).hands_played for t in ("A", "B")] == [2, 2]
    assert feed(src, ledger).sent == 1
    ledger.close()
    assert examine(src, dst) == Reconciliation(True, "ok", "", SCORES)


def test_nothing_booked_yet(tmp_path):
    src, dst = str(tmp_path / "source.db"), str(tmp_path / "ledger.db")
    filled(src, "S", [hand1(), hand2(), hand3()])
    opened(dst).close()
    caught(src, dst, "session_incomplete", "hands[hand_no=1]")


def test_deleted_equity_sample(full):
    src, dst = full
    damage(dst, "DELETE FROM equity_samples WHERE trajectory_id='B' AND seq=3")
    ledger = reopened(dst)  # what the ledger alone makes of it: a resend passes, the drawdown is gone
    assert feed(src, ledger).duplicates == 3
    assert (ledger.summary("B").net_cents, ledger.summary("B").max_drawdown) == (180, 0)
    ledger.close()
    caught(src, dst, "missing_row", "equity_samples[seat=1,seq=3]")


def test_altered_equity_sample_that_leaves_the_drawdown_alone(full):
    src, dst = full
    damage(dst, "UPDATE equity_samples SET equity_cents=1901 WHERE trajectory_id='A' AND seq=3 AND equity_cents=1900")
    ledger = reopened(dst)
    assert ledger.summary("A").max_drawdown == Fraction(1, 10)
    ledger.close()
    caught(src, dst, "value_mismatch", "equity_samples[seat=0,seq=3].equity_cents")


def test_altered_posting(full):
    src, dst = full
    damage(dst, "UPDATE postings SET amount_cents=99 WHERE trajectory_id='B' AND seq=3 AND amount_cents=100")
    caught(src, dst, "value_mismatch", "postings[seat=1,seq=3,line_no=0].amount_cents")


def test_balances_moved_between_accounts_with_equity_unchanged(full):
    src, dst = full
    damage(dst, "UPDATE balances SET cents=999 WHERE trajectory_id='A' AND account='BANK' AND cents=1000")
    damage(dst, "UPDATE balances SET cents=801 WHERE trajectory_id='A' AND account='TABLE' AND cents=800")
    ledger = reopened(dst)
    assert ledger.summary("A").equity_cents == 1800
    ledger.close()
    caught(src, dst, "value_mismatch", "balances[seat=0,account=BANK].cents")


@pytest.mark.parametrize(("statement", "code", "place"), [
    ("DELETE FROM postings WHERE trajectory_id='A' AND seq=4", "missing_row", "postings[seat=0,seq=4,line_no=0]"),
    ("INSERT INTO equity_samples VALUES ('A', 1, 2000)", "extra_row", "equity_samples[seat=0,seq=1]"),
    ("INSERT INTO postings VALUES ('B', 2, 1, 'OTHERS', 'TABLE', 1)", "extra_row",
     "postings[seat=1,seq=2,line_no=1]"),
    ("INSERT INTO balances VALUES ('B', 'EXTRA', 1)", "extra_row", "balances[seat=1,account=EXTRA]"),
    ("UPDATE events SET table_after_cents=1081 WHERE trajectory_id='B' AND seq=3", "value_mismatch",
     "events[seat=1,seq=3].table_after_cents"),
    (("UPDATE events SET detail_json=replace(detail_json, '\"contributed_cents\": 100', '\"contributed_cents\": 101')"
      " WHERE trajectory_id='A' AND seq=4"), "value_mismatch", "events[seat=0,seq=4].detail_json"),
    ("UPDATE events SET bank_after_cents=1001 WHERE trajectory_id='A' AND seq=1", "value_mismatch",
     "events[seat=0,seq=1].bank_after_cents"),
    ("UPDATE hands SET hand_hash='0' WHERE hand_no=2", "value_mismatch", "hands[hand_no=2].hand_hash"),
    ("INSERT INTO hands VALUES ('T', 4, '0')", "extra_row", "hands[hand_no=4]"),
    ("UPDATE trajectories SET start_cents=2001 WHERE trajectory_id='B'", "value_mismatch",
     "trajectories[seat=1].start_cents"),
    ("UPDATE trajectories SET buyin_cents=999 WHERE trajectory_id='A'", "value_mismatch",
     "trajectories[seat=0].buyin_cents"),
    ("UPDATE trajectories SET hands_played=2, next_seq=4 WHERE trajectory_id='A'", "value_mismatch",
     "trajectories[seat=0].next_seq"),
    ("UPDATE trajectories SET big_blind_cents=100 WHERE trajectory_id='B'", "big_blind_mismatch", "plan.seats[1]"),
    ("UPDATE trajectories SET suspended=1 WHERE trajectory_id='B'", "target_not_open", "plan.seats[1]"),
    ("UPDATE trajectories SET fault=1 WHERE trajectory_id='A'", "target_not_open", "plan.seats[0]"),
    ("UPDATE trajectories SET status='completed' WHERE trajectory_id='A'", "target_not_open", "plan.seats[0]"),
    ("UPDATE table_seats SET trajectory_id=NULL WHERE seat=1", "seat_mapping_mismatch", "plan.seats[1]"),
    ("UPDATE tables SET rake_cap_cents=601", "rake_config_mismatch", "hand[1]"),
    ("INSERT INTO table_rake VALUES ('T', 3, 0, 0)", "rake_config_mismatch", "hand[3]"),
    (("INSERT INTO fault_audit (trajectory_id, kind, unit_index, type, seq, bound_seq, offending_hash, booked_hash)"
      " VALUES ('B', 'k', 1, 'HAND_RESULT', 2, -1, 'x', 'y')"), "extra_row", "fault_audit[seat=1]"),
])
def test_other_damage_is_located(full, statement, code, place):
    src, dst = full
    damage(dst, statement)
    caught(src, dst, code, place)


def test_detail_text_is_what_the_damage_case_assumes(full):
    db = sqlite3.connect(full[1])
    text = db.execute("SELECT detail_json FROM events WHERE trajectory_id='A' AND seq=4").fetchone()[0]
    db.close()
    assert '"contributed_cents": 100' in text


def test_a_session_that_has_left_the_table_is_not_examined(full):
    src, dst = full
    ledger = reopened(dst)
    assert ledger.submit(cl.close_event("A", 5, 4, 800, 1800, 800)).status == "accepted"
    ledger.close()
    found = examine(src, dst)
    assert (found.ok, found.code, found.scores) == (False, "target_not_open", ())


def test_funding_and_plan_are_inputs_not_read_from_the_ledger(full):
    src, dst = full
    caught_as = lambda funding, code, place: examine(src, dst, funding=funding) == Reconciliation(False, code, place)
    assert caught_as(((2000, 1000), (2100, 1000)), "value_mismatch", "trajectories[seat=1].start_cents")
    assert caught_as(((2000, 1000), (2000, 900)), "bad_funding", "funding[1]")
    assert caught_as(((2000, 1000),), "bad_funding", "funding")
    assert caught_as(((2000, 1000), (2000, True)), "bad_funding", "funding[1]")
    assert caught_as(((2000, 1000), (500, 1000)), "bad_funding", "funding[1]")
    assert caught_as(((2000.0, 1000), (2000, 1000)), "bad_funding", "funding[0]")
    plan = FeedPlan(**{**PLAN.__dict__, "session_id": "nobody"})
    assert examine(src, dst, plan) == Reconciliation(False, "empty_session", "")
    plan = FeedPlan(**{**PLAN.__dict__, "first_hand_seq": 1})
    assert examine(src, dst, plan) == Reconciliation(False, "bad_plan", "plan.first_hand_seq")


def test_damaged_source_gives_no_scores(full):
    src, dst = full
    db = sqlite3.connect(src)
    db.execute("DELETE FROM hand_steps WHERE session_id='S' AND hand_no=3 AND kind='actions' AND idx=0")
    db.commit()
    db.close()
    caught(src, dst, "rows_differ_from_text", "hand[3].actions[0]")


def test_a_ledger_that_cannot_be_looked_at(full):
    src, dst = full
    store, ledger = HandStore(src), reopened(dst)
    before = state(ledger)

    class Hidden:
        pass

    assert reconcile(store, Hidden(), PLAN, FUNDING, cl) == Reconciliation(False, "target_unverifiable", "target")
    ledger._db.execute("BEGIN IMMEDIATE")
    assert reconcile(store, ledger, PLAN, FUNDING, cl) == Reconciliation(False, "target_unverifiable", "target")
    ledger._db.execute("ROLLBACK")
    assert state(ledger) == before
    ledger.close()
    assert reconcile(store, ledger, PLAN, FUNDING, cl) == Reconciliation(False, "target_unverifiable", "target")
    store.close()


def test_results_carry_no_cards_or_values(full):
    src, dst = full
    damage(dst, "UPDATE equity_samples SET equity_cents=1901 WHERE trajectory_id='A' AND seq=3")
    text = repr(examine(src, dst))
    assert "1901" not in text and "1900" not in text
    assert not any(card in text for card in hand1()["deck"])
