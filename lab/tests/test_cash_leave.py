"""D02-02G: every seat of a booked fixed-seat cash session leaves the table; interrupted runs resume.

Cases from Issue #1, comment 7998565061. Session S at table T as in
test_cash_feed and test_cash_reconcile; all amounts are virtual cents.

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
from database.cash_leave import Leave, leave_session
from database.cash_reconcile import Reconciliation, reconcile
from database.hand_record import record_hand
from database.hand_store import HandStore
from engine.game_engine import Hand

from .test_cash_continuity import filled
from .test_cash_feed import PLAN, cl, facts, feed, hand1, hand2, hand3, opened, reopened
from .test_cash_reconcile import FUNDING, SCORES, CountingApi, damage, dump
from .test_hand_record import RULES as ENGINE_RULES

pytestmark = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")

DONE = Leave(True, "ok", "", 2, 0, SCORES)
AGAIN = Leave(True, "ok", "", 0, 2, SCORES)


@pytest.fixture(scope="module")
def fixture_dir(tmp_path_factory):
    """Source, the fully booked ledger, and the same ledger after an uninterrupted leave."""
    root = tmp_path_factory.mktemp("leave")
    src = str(root / "source.db")
    filled(src, "S", [hand1(), hand2(), hand3()])
    ledger = opened(str(root / "ledger.db"))
    assert feed(src, ledger).ok
    ledger.close()
    shutil.copy(root / "ledger.db", root / "left.db")
    store, ledger = HandStore(src), reopened(str(root / "left.db"))
    assert leave_session(store, ledger, PLAN, FUNDING, cl) == DONE
    store.close()
    ledger.close()
    return root


@pytest.fixture
def full(fixture_dir, tmp_path):
    for name in ("source.db", "ledger.db"):
        shutil.copy(fixture_dir / name, tmp_path / name)
    return str(tmp_path / "source.db"), str(tmp_path / "ledger.db")


@pytest.fixture
def control(fixture_dir):
    return dump(str(fixture_dir / "left.db"))


def leave(src, dst, plan=PLAN, funding=FUNDING, prepare=None):
    """One call on a freshly opened ledger; the source file may not change."""
    before = Path(src).read_bytes()
    store, ledger = HandStore(src), reopened(dst)
    if prepare:
        prepare(ledger)
    try:
        return leave_session(store, ledger, plan, funding, cl)
    finally:
        store.close()
        ledger.close()
        assert Path(src).read_bytes() == before


def events(dst):
    ledger = reopened(dst)
    try:
        return tuple(ledger.summary(t).event_count for t in ("A", "B"))
    finally:
        ledger.close()


def refused(src, dst, code, place, already=0):
    """Nothing is written, now or on a second try after reopening."""
    before = Path(dst).read_bytes(), dump(dst)
    for _ in range(2):
        found = leave(src, dst)
        assert found == Leave(False, code, place, 0, already) and found.scores == ()
    assert (Path(dst).read_bytes(), dump(dst)) == before


def close_a(dst):
    ledger = reopened(dst)
    assert ledger.submit(cl.close_event("A", 5, 4, 800, 1800, 800)).status == "accepted"
    ledger.close()


def test_both_seats_leave(full, control):
    src, dst = full
    assert leave(src, dst) == DONE
    ledger = reopened(dst)
    assert facts(ledger, "A") == ("completed", False, False, 6, 3, 1800, 0)
    assert facts(ledger, "B") == ("completed", False, False, 6, 3, 2180, 0)
    assert [row[:5] for row in (ledger.journal("A")[-1], ledger.journal("B")[-1])] == [
        (5, 4, "CLOSE", 1800, 0), (5, 4, "CLOSE", 2180, 0)]
    assert [row[6] for row in (ledger.journal("A")[-1], ledger.journal("B")[-1])] == [
        (("TABLE", "BANK", 800),), (("TABLE", "BANK", 1180),)]
    for score in SCORES:  # the ledger's own summary agrees, and no equity sample was added
        summary = ledger.summary(score.trajectory_id)
        assert (summary.net_cents, summary.bb_per_100_planned, summary.max_drawdown, summary.audit_count) == (
            score.net_cents, score.bb_per_100_planned, score.max_drawdown, 0)
    ledger.close()
    assert dump(dst)["equity_samples"] == [
        ("A", 0, 2000), ("A", 2, 1800), ("A", 3, 1900), ("A", 4, 1800),
        ("B", 0, 2000), ("B", 2, 2180), ("B", 3, 2080), ("B", 4, 2180)]
    assert dump(dst) == control
    for _ in range(2):  # called again: nothing new
        assert leave(src, dst) == AGAIN
        assert dump(dst) == control


def test_the_read_only_reconciliation_still_refuses_a_table_someone_has_left(full):
    src, dst = full
    close_a(dst)
    store, ledger = HandStore(src), reopened(dst)
    assert reconcile(store, ledger, PLAN, FUNDING, cl) == Reconciliation(False, "target_not_open", "plan.seats[0]")
    store.close()
    ledger.close()
    assert leave(src, dst) == Leave(True, "ok", "", 1, 1, SCORES)
    store, ledger = HandStore(src), reopened(dst)
    assert reconcile(store, ledger, PLAN, FUNDING, cl) == Reconciliation(False, "target_not_open", "plan.seats[0]")
    store.close()
    ledger.close()


class Crash(Exception):
    pass


@pytest.mark.parametrize(("hook", "who", "after_crash", "resumed"), [
    ("before_commit", "A", (5, 5), Leave(True, "ok", "", 2, 0, SCORES)),
    ("after_commit", "A", (6, 5), Leave(True, "ok", "", 1, 1, SCORES)),
    ("before_commit", "B", (6, 5), Leave(True, "ok", "", 1, 1, SCORES)),
    ("after_commit", "B", (6, 6), AGAIN),
])
def test_interrupted_and_resumed(full, control, hook, who, after_crash, resumed):
    src, dst = full

    def crash(event):
        if getattr(event, "type", None) == "CLOSE" and event.trajectory_id == who:
            raise Crash

    with pytest.raises(Crash):
        leave(src, dst, prepare=lambda ledger: setattr(ledger, hook, crash))
    assert events(dst) == after_crash
    assert leave(src, dst) == resumed
    assert dump(dst) == control
    assert leave(src, dst) == AGAIN
    assert dump(dst) == control


def test_altered_posting_of_a_seat_that_has_left_stops_the_other(full):
    src, dst = full
    close_a(dst)
    damage(dst, "UPDATE postings SET amount_cents=799 WHERE trajectory_id='A' AND seq=5 AND amount_cents=800")
    ledger = reopened(dst)  # the ledger alone: balance unchanged, and a resend is a plain duplicate
    assert ledger.balances("A")["BANK"] == 1800
    assert ledger.submit(cl.close_event("A", 5, 4, 800, 1800, 800)).code == "duplicate_ignored"
    ledger.close()
    refused(src, dst, "value_mismatch", "postings[seat=0,seq=5,line_no=0].amount_cents")
    assert events(dst) == (6, 5)


def test_missing_equity_sample_before_anyone_left_stops_both(full):
    src, dst = full
    damage(dst, "DELETE FROM equity_samples WHERE trajectory_id='B' AND seq=3")
    refused(src, dst, "missing_row", "equity_samples[seat=1,seq=3]")
    assert events(dst) == (5, 5)


@pytest.mark.parametrize(("statement", "code", "place"), [
    ("UPDATE events SET bank_after_cents=1801 WHERE trajectory_id='A' AND seq=5", "value_mismatch",
     "events[seat=0,seq=5].bank_after_cents"),
    ("UPDATE events SET detail_json='CANARY_NO_ECHO' WHERE trajectory_id='A' AND seq=5", "value_mismatch",
     "events[seat=0,seq=5].detail_json"),
    ("DELETE FROM postings WHERE trajectory_id='A' AND seq=5", "missing_row", "postings[seat=0,seq=5,line_no=0]"),
    ("UPDATE balances SET cents=1 WHERE trajectory_id='A' AND account='TABLE'", "value_mismatch",
     "balances[seat=0,account=TABLE].cents"),
    ("UPDATE balances SET cents=1799 WHERE trajectory_id='A' AND account='BANK'", "value_mismatch",
     "balances[seat=0,account=BANK].cents"),
    ("INSERT INTO equity_samples VALUES ('A', 5, 1800)", "extra_row", "equity_samples[seat=0,seq=5]"),
    ("UPDATE trajectories SET status='stopped' WHERE trajectory_id='A'", "target_not_open", "plan.seats[0]"),
    ("UPDATE trajectories SET suspended=1 WHERE trajectory_id='A'", "target_not_open", "plan.seats[0]"),
    ("UPDATE trajectories SET status='open' WHERE trajectory_id='A'", "sequence_mismatch", "plan.seats[0]"),
    ("UPDATE trajectories SET status='completed' WHERE trajectory_id='B'", "sequence_mismatch", "plan.seats[1]"),
    ("DELETE FROM events WHERE trajectory_id='A' AND seq=5", "missing_row", "events[seat=0,seq=5]"),
    ("UPDATE postings SET amount_cents=99 WHERE trajectory_id='B' AND seq=3", "value_mismatch",
     "postings[seat=1,seq=3,line_no=0].amount_cents"),
    ("UPDATE tables SET spec_hash='0'", "value_mismatch", "tables.spec_hash"),
    ("INSERT INTO table_rake VALUES ('T', 3, 0, 0)", "rake_config_mismatch", "hand[3]"),
    ("UPDATE equity_samples SET seq='bad' WHERE trajectory_id='B' AND seq=3", "value_mismatch",
     "equity_samples[seat=1].seq"),
])
def test_damage_found_with_one_seat_gone_writes_nothing(full, statement, code, place):
    src, dst = full
    close_a(dst)
    if "DELETE FROM events" in statement:
        damage(dst, "DELETE FROM postings WHERE trajectory_id='A' AND seq=5")
    damage(dst, statement)
    for _ in range(2):
        found = leave(src, dst)
        assert (found.ok, found.code, found.path, found.closed, found.scores) == (False, code, place, 0, ())
        assert "CANARY" not in repr(found)
    assert events(dst)[1] == 5


def test_session_not_fully_booked_cannot_leave(tmp_path):
    src, dst = str(tmp_path / "source.db"), str(tmp_path / "ledger.db")
    filled(src, "S", [hand1(), hand2(), hand3()])
    ledger = opened(dst)

    def stop(hand):
        if getattr(hand, "hand_no", None) == 3:
            raise Crash

    ledger.before_commit = stop
    with pytest.raises(Crash):
        feed(src, ledger)
    ledger.close()
    refused(src, dst, "session_incomplete", "hands[hand_no=3]")
    ledger = reopened(dst)
    assert feed(src, ledger).sent == 1
    ledger.close()
    assert leave(src, dst) == DONE


def test_a_refusal_by_the_ledger_stops_at_that_seat_and_keeps_the_rest(full, control):
    src, dst = full

    def refuse_b(ledger):
        honest = ledger.submit

        def submit(event):
            if event.trajectory_id == "B":
                return cl.Result("rejected", "made_up_refusal")
            return honest(event)

        ledger.submit = submit

    assert leave(src, dst, prepare=refuse_b) == Leave(False, "made_up_refusal", "plan.seats[1]", 1, 0)
    assert events(dst) == (6, 5)
    assert leave(src, dst) == Leave(True, "ok", "", 1, 1, SCORES)
    assert dump(dst) == control


def test_a_wrong_close_slipped_in_at_the_entry_is_not_called_success(full):
    src, dst = full

    def tamper(ledger):
        honest = ledger.submit

        def submit(event):
            if event.trajectory_id == "B":  # the ledger takes it: B leaves with less than its stack says
                event = cl.close_event("B", 5, 4, 1180, 2180, 1180)
                answer = honest(event)
                ledger._db.execute("UPDATE postings SET amount_cents=1179 WHERE trajectory_id='B' AND seq=5")
                return answer
            return honest(event)

        ledger.submit = submit

    found = leave(src, dst, prepare=tamper)
    assert found == Leave(False, "value_mismatch", "postings[seat=1,seq=5,line_no=0].amount_cents", 2, 0)
    assert leave(src, dst) == Leave(False, "value_mismatch", "postings[seat=1,seq=5,line_no=0].amount_cents", 0, 0)


def test_inputs_source_and_target_are_checked_before_anything_is_written(full):
    src, dst = full
    before = dump(dst)
    assert leave(src, dst, funding=((2000, 1000), (2000, True))) == Leave(False, "bad_funding", "funding[1]")
    assert leave(src, dst, funding=((2000, 1000), (2100, 1000))) == Leave(
        False, "value_mismatch", "trajectories[seat=1].start_cents")
    assert leave(src, dst, FeedPlan(**{**PLAN.__dict__, "first_hand_seq": 1})) == Leave(
        False, "bad_plan", "plan.first_hand_seq")
    assert leave(src, dst, FeedPlan(**{**PLAN.__dict__, "session_id": "nobody"})) == Leave(False, "empty_session", "")
    api = CountingApi()
    store, ledger = HandStore(src), reopened(dst)
    store._db.execute("BEGIN")
    assert leave_session(store, ledger, PLAN, FUNDING, api) == Leave(False, "source_unverifiable", "source")
    assert store._db.in_transaction and api.made == []
    store._db.execute("ROLLBACK")
    ledger._db.execute("BEGIN IMMEDIATE")
    assert leave_session(store, ledger, PLAN, FUNDING, api) == Leave(False, "target_unverifiable", "target")
    ledger._db.execute("ROLLBACK")
    assert leave_session(store, object(), PLAN, FUNDING, api) == Leave(False, "target_unverifiable", "target")
    assert len(api.made) == len(api.closed) == 1
    ledger.close()
    assert leave_session(store, ledger, PLAN, FUNDING, api) == Leave(False, "target_unverifiable", "target")
    assert len(api.made) == len(api.closed) == 2
    store.close()
    assert dump(dst) == before
    db = sqlite3.connect(src)
    db.execute("DELETE FROM hand_steps WHERE session_id='S' AND hand_no=3 AND kind='actions' AND idx=0")
    db.commit()
    db.close()
    assert leave(src, dst) == Leave(False, "rows_differ_from_text", "hand[3].actions[0]")
    assert dump(dst) == before


def test_the_fresh_ledger_is_closed_once_on_success_too(full):
    src, dst = full
    api = CountingApi()
    store, ledger = HandStore(src), reopened(dst)
    assert leave_session(store, ledger, PLAN, FUNDING, api) == DONE
    assert leave_session(store, ledger, PLAN, FUNDING, api) == AGAIN
    assert len(api.made) == len(api.closed) == 2
    assert facts(ledger, "A")[0] == "completed"  # the caller's ledger is still open
    store.close()
    ledger.close()


# ------------------------------------------------ one hand, one seat busted

ONE = FeedPlan("S", "T", 1, PLAN.rules, ((0, "A"), (1, "B")), 2)
ONE_FUNDING = ((200, 200), (200, 200))


def one_hand(tmp_path):
    hand = Hand([200, 200], 0, 42, ENGINE_RULES)
    hand.act(0, "call")
    record = record_hand(hand, "T", 1)
    assert [row["stack_after"] for row in record["seats"]] == [380, 0] and record["rake"] == 20
    src, dst = str(tmp_path / "source.db"), str(tmp_path / "ledger.db")
    filled(src, "S", [record])
    ledger = cl.CashLedger(dst)
    assert ledger.register_table(cl.TableSpec("T", ((0, "A"), (1, "B")), 500, 600)).code == "accepted"
    for t in ("A", "B"):
        assert ledger.submit(cl.open_event(t, 200, 1, 200, 200)).code == "accepted"
        assert ledger.submit(cl.buyin_event(t, 1, 1, 200, 0, 200)).code == "accepted"
    assert feed(src, ledger, ONE).sent == 1
    ledger.close()
    return src, dst


def test_a_seat_with_no_chips_left_still_leaves(tmp_path):
    src, dst = one_hand(tmp_path)
    scores = leave(src, dst, ONE, ONE_FUNDING)
    assert (scores.ok, scores.closed, scores.already) == (True, 2, 0)
    assert [(s.net_cents, s.bb_per_100_planned, s.max_drawdown) for s in scores.scores] == [
        (180, Fraction(90), Fraction(0)), (-200, Fraction(-100), Fraction(1))]
    ledger = reopened(dst)
    assert facts(ledger, "A") == ("completed", False, False, 4, 1, 380, 0)
    assert facts(ledger, "B") == ("completed", False, False, 4, 1, 0, 0)
    a, b = ledger.journal("A")[-1], ledger.journal("B")[-1]
    assert (a[:5], a[6]) == ((3, 2, "CLOSE", 380, 0), (("TABLE", "BANK", 380),))
    assert (b[:5], b[6]) == ((3, 2, "CLOSE", 0, 0), ())  # an event, and no transfer
    ledger.close()
    after = dump(dst)
    again = leave(src, dst, ONE, ONE_FUNDING)
    assert (again.ok, again.closed, again.already, again.scores) == (True, 0, 2, scores.scores)
    assert dump(dst) == after


def test_a_transfer_invented_for_the_busted_seat_is_found(tmp_path):
    src, dst = one_hand(tmp_path)
    assert leave(src, dst, ONE, ONE_FUNDING).ok
    damage(dst, "INSERT INTO postings VALUES ('B', 3, 0, 'TABLE', 'BANK', 1)")
    found = leave(src, dst, ONE, ONE_FUNDING)
    assert found == Leave(False, "extra_row", "postings[seat=1,seq=3,line_no=0]", 0, 0)


# ------------------------------------------------ the target's file identity

def count_events(dst):
    """Without opening it as a ledger: a file of another version cannot be reopened as one."""
    db = sqlite3.connect(dst)
    try:
        return tuple(db.execute("SELECT COUNT(*) FROM events WHERE trajectory_id=?", (t,)).fetchone()[0]
                     for t in ("A", "B"))
    finally:
        db.close()


def identity(dst):
    db = sqlite3.connect(dst)
    try:
        return db.execute("PRAGMA application_id").fetchone()[0], db.execute("PRAGMA user_version").fetchone()[0]
    finally:
        db.close()


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0"])
@pytest.mark.parametrize("already", [0, 1, 2])
def test_p1_target_of_another_identity_is_not_written_to(full, pragma, already):
    src, dst = full
    if already == 1:
        close_a(dst)
    if already == 2:
        assert leave(src, dst) == DONE
    counts = count_events(dst)
    assert counts == ((5, 5), (6, 5), (6, 6))[already]
    store, ledger = HandStore(src), reopened(dst)  # opened as a proper ledger, then the mark is changed
    ledger._db.execute(f"PRAGMA {pragma}")
    before = Path(dst).read_bytes(), dump(dst), identity(dst)
    calls = []
    honest = ledger.submit
    ledger.submit = lambda event: calls.append(event) or honest(event)
    for _ in range(2):
        assert reconcile(store, ledger, PLAN, FUNDING, cl) == Reconciliation(False, "target_unverifiable", "target")
        assert leave_session(store, ledger, PLAN, FUNDING, cl) == Leave(False, "target_unverifiable", "target")
    assert calls == []
    assert (Path(dst).read_bytes(), dump(dst), identity(dst)) == before  # nothing booked, the mark not repaired
    store.close()
    ledger.close()
    with pytest.raises(cl.IncompatibleLedger):
        cl.CashLedger(dst)
    assert count_events(dst) == counts


@pytest.mark.parametrize("already", [0, 1, 2])
def test_p1_with_the_right_identity_the_same_states_go_through(full, control, already):
    src, dst = full
    if already == 1:
        close_a(dst)
    if already == 2:
        assert leave(src, dst) == DONE
    assert leave(src, dst) == Leave(True, "ok", "", 2 - already, already, SCORES)
    assert dump(dst) == control and identity(dst) == (0x44303142, 2)


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0"])
def test_p1_identity_lost_while_leaving_fails_the_final_check(full, pragma):
    src, dst = full

    def prepare(ledger):
        def spoil(event):
            if getattr(event, "type", None) == "CLOSE" and event.trajectory_id == "B":
                ledger._db.execute(f"PRAGMA {pragma}")

        ledger.after_commit = spoil

    found = leave(src, dst, prepare=prepare)
    assert found == Leave(False, "target_unverifiable", "target", 2, 0) and found.scores == ()
    assert count_events(dst) == (6, 6)  # both were booked and stay booked
    with pytest.raises(cl.IncompatibleLedger):
        cl.CashLedger(dst)
