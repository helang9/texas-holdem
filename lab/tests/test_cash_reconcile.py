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
    assert "CANARY" not in repr(found) and "bad" not in found.path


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
    ("INSERT INTO balances VALUES ('B', 'CANARY_NO_ECHO', 1)", "extra_row", "balances[seat=1].account"),
    ("INSERT INTO balances VALUES ('B', x'00ff', 1)", "value_mismatch", "balances[seat=1].account"),
    ("DELETE FROM balances WHERE trajectory_id='A' AND account='TABLE'", "missing_row",
     "balances[seat=0,account=TABLE]"),
    ("UPDATE equity_samples SET seq='bad' WHERE trajectory_id='B' AND seq=3", "value_mismatch",
     "equity_samples[seat=1].seq"),
    ("UPDATE postings SET line_no='bad' WHERE trajectory_id='B' AND seq=3", "value_mismatch",
     "postings[seat=1,seq=3].line_no"),
    ("UPDATE postings SET seq='CANARY_NO_ECHO' WHERE trajectory_id='B' AND seq=3", "value_mismatch",
     "postings[seat=1].seq"),
    ("UPDATE hands SET hand_no='bad' WHERE hand_no=2", "value_mismatch", "hands.hand_no"),
    ("UPDATE hands SET hand_hash=7 WHERE hand_no=2", "value_mismatch", "hands[hand_no=2].hand_hash"),
    ("UPDATE trajectories SET hands_played='bad' WHERE trajectory_id='B'", "value_mismatch",
     "trajectories[seat=1].hands_played"),
    ("UPDATE trajectories SET next_seq='5' || 'x' WHERE trajectory_id='A'", "value_mismatch",
     "trajectories[seat=0].next_seq"),
    ("UPDATE equity_samples SET equity_cents='CANARY_NO_ECHO' WHERE trajectory_id='A' AND seq=4", "value_mismatch",
     "equity_samples[seat=0,seq=4].equity_cents"),
    ("UPDATE events SET detail_json=x'00' WHERE trajectory_id='A' AND seq=2", "value_mismatch",
     "events[seat=0,seq=2].detail_json"),
    ("UPDATE tables SET spec_hash='0'", "value_mismatch", "tables.spec_hash"),
    ("UPDATE tables SET spec_hash=0", "value_mismatch", "tables.spec_hash"),
    ("UPDATE tables SET rake_bps='bad'", "value_mismatch", "tables.rake_bps"),
    ("INSERT INTO table_rake VALUES ('T', 'bad', 500, 600)", "value_mismatch", "table_rake.hand_no"),
    ("INSERT INTO table_rake VALUES ('T', 2, 500, 600)", "value_mismatch", "tables.spec_hash"),
    ("INSERT INTO table_rake VALUES ('T', 4, 0, 0)", "value_mismatch", "tables.spec_hash"),
    ("INSERT INTO table_seats VALUES ('T', 'bad', NULL)", "value_mismatch", "table_seats.seat"),
    ("UPDATE table_seats SET trajectory_id=x'00' WHERE seat=1", "value_mismatch", "table_seats.trajectory_id"),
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


def test_p1_registration_digest_is_what_a_second_registration_would_meet(full):
    src, dst = full
    spec = cl.TableSpec("T", ((0, "A"), (1, "B")), 500, 600)
    ledger = reopened(dst)
    assert ledger.register_table(spec).code == "duplicate_ignored"
    ledger.close()
    damage(dst, "UPDATE tables SET spec_hash='0'")
    caught(src, dst, "value_mismatch", "tables.spec_hash")  # examined first: it must not be registered into
    ledger = reopened(dst)
    assert ledger.register_table(spec).code == "table_conflict"
    ledger.close()


def test_p1_overrides_that_change_nothing_for_the_planned_hands_pass(tmp_path):
    src, dst = str(tmp_path / "source.db"), str(tmp_path / "ledger.db")
    filled(src, "S", [hand1(), hand2(), hand3()])
    ledger = opened(dst, cl.TableSpec("T", ((0, "A"), (1, "B")), 500, 600, ((2, 500, 600), (4, 0, 0))))
    assert feed(src, ledger).sent == 3
    ledger.close()
    assert examine(src, dst) == Reconciliation(True, "ok", "", SCORES)
    damage(dst, "UPDATE table_rake SET rake_cap_cents=1 WHERE hand_no=4")  # beyond the plan, but not as registered
    caught(src, dst, "value_mismatch", "tables.spec_hash")


class CountingApi:
    """The ledger module with its fresh ledgers counted."""

    def __init__(self):
        self.made, self.closed = [], []
        outer = self

        class Ledger(cl.CashLedger):
            def __init__(self, path):
                super().__init__(path)
                outer.made.append(path)

            def close(self):
                outer.closed.append(1)
                super().close()

        self.CashLedger = Ledger

    def __getattr__(self, name):
        return getattr(cl, name)


def plan_with(**changes):
    return FeedPlan(**{**PLAN.__dict__, **changes})


def rules_with(name, value):
    return tuple((k, value if k == name else v) for k, v in PLAN.rules)


@pytest.mark.parametrize(("plan", "funding", "code", "place", "made"), [
    (PLAN, FUNDING, "ok", "", 1),
    (plan_with(rules=PLAN.rules[:4]), FUNDING, "bad_plan", "plan.rules", 0),
    (plan_with(table_id=chr(0xD800)), FUNDING, "bad_plan", "plan.table_id", 0),
    (plan_with(seats=((0, "A"), (1, chr(0xD800)))), FUNDING, "bad_plan", "plan.seats[1]", 0),
    (plan_with(first_hand_seq=1), FUNDING, "bad_plan", "plan.first_hand_seq", 0),
    (plan_with(planned_hands=2**63), FUNDING, "bad_plan", "plan.planned_hands", 0),
    (plan_with(first_hand_seq=2**63 - 3), FUNDING, "bad_plan", "plan.first_hand_seq", 0),
    (plan_with(rules=rules_with("cap", 2**63)), FUNDING, "bad_plan", "plan.rules.cap", 0),
    (plan_with(rules=rules_with("bb", 0)), FUNDING, "bad_plan", "plan.rules.bb", 0),
    (PLAN, ((2**63, 1000), (2000, 1000)), "bad_funding", "funding[0]", 0),
    (PLAN, ((2000, 1000), (2000, True)), "bad_funding", "funding[1]", 0),
    (PLAN, ((2000, 1000), (2000, 0)), "bad_funding", "funding[1]", 0),
    (PLAN, [(2000, 1000), (2000, 1000)], "bad_funding", "funding", 0),
    (PLAN, ((2**63 - 1, 1000), (2000, 1000)), "value_mismatch", "trajectories[seat=0].start_cents", 1),
    (plan_with(session_id="nobody"), FUNDING, "empty_session", "", 1),
    (plan_with(table_id="U"), FUNDING, "table_mismatch", "table", 1),
    (PLAN, ((2000, 1000), (2000, 900)), "bad_funding", "funding[1]", 1),
])
def test_p2_inputs_are_checked_first_and_the_fresh_ledger_is_closed_once(full, plan, funding, code, place, made):
    src, dst = full
    api = CountingApi()
    store, ledger = HandStore(src), reopened(dst)
    before = state(ledger)
    found = reconcile(store, ledger, plan, funding, api)
    assert (found.ok, found.code, found.path) == (code == "ok", code, place)
    assert api.made == [":memory:"] * made and len(api.closed) == made
    assert state(ledger) == before  # the caller's ledger is still open and as it was
    store.close()
    ledger.close()


def test_p2_the_fresh_ledger_is_closed_when_the_examined_one_cannot_be_read(full):
    src, dst = full
    api = CountingApi()
    store, ledger = HandStore(src), reopened(dst)
    ledger.close()
    assert reconcile(store, ledger, PLAN, FUNDING, api).code == "target_unverifiable"
    assert (len(api.made), len(api.closed)) == (1, 1)

    class Broken(Exception):
        pass

    def broken(spec):
        raise Broken

    api = CountingApi()
    api.spec_hash = broken
    ledger = reopened(dst)
    with pytest.raises(Broken):
        reconcile(store, ledger, PLAN, FUNDING, api)
    assert (len(api.made), len(api.closed)) == (1, 1)
    assert not ledger._db.in_transaction
    assert reconcile(store, ledger, PLAN, FUNDING, cl).ok
    store.close()
    ledger.close()


def registered(dst, default, overrides):
    """Rewrite T's rake registration behind the ledger's back, digest kept in step."""
    db = sqlite3.connect(dst)
    db.execute("UPDATE tables SET rake_bps=?, rake_cap_cents=? WHERE table_id='T'", default)
    db.execute("DELETE FROM table_rake WHERE table_id='T'")
    db.executemany("INSERT INTO table_rake VALUES ('T', ?, ?, ?)", overrides)
    digest = cl.spec_hash(cl.TableSpec("T", ((0, "A"), (1, "B")), *default, tuple(overrides)))
    db.execute("UPDATE tables SET spec_hash=? WHERE table_id='T'", (digest,))
    db.commit()
    db.close()


ALL_THREE = ((1, 500, 600), (2, 500, 600), (3, 500, 600))


@pytest.mark.parametrize(("default", "overrides", "refusal", "place"), [
    ((500, 600), ((4, 500, 0),), "bad_rake_config", "table_rake[hand_no=4].rake_cap_cents"),
    ((500, 600), ((0, 0, 0),), "bad_table", "table_rake.hand_no"),
    ((500, 600), ((-1, 0, 0),), "bad_table", "table_rake.hand_no"),
    ((500, 600), ((4, 10001, 5),), "bad_rake_config", "table_rake[hand_no=4].rake_bps"),
    ((500, 600), ((4, -1, 0),), "bad_rake_config", "table_rake[hand_no=4].rake_bps"),
    ((500, 600), ((4, 0, -1),), "bad_rake_config", "table_rake[hand_no=4].rake_cap_cents"),
    ((500, 600), ((2, 500, 600), (9, 1, 0)), "bad_rake_config", "table_rake[hand_no=9].rake_cap_cents"),
    ((500, 0), ALL_THREE, "bad_rake_config", "tables.rake_cap_cents"),
    ((10001, 600), ALL_THREE, "bad_rake_config", "tables.rake_bps"),
    ((0, -1), ALL_THREE, "bad_rake_config", "tables.rake_cap_cents"),
])
def test_p1_registration_the_ledger_would_refuse_gives_no_scores(full, tmp_path, default, overrides, refusal, place):
    src, dst = full
    registered(dst, default, overrides)
    caught(src, dst, "value_mismatch", place)
    fresh = cl.CashLedger(str(tmp_path / "fresh.db"))  # the ledger itself, asked to register the same
    assert fresh.register_table(cl.TableSpec("T", ((0, "A"), (1, "B")), *default, overrides)).code == refusal
    fresh.close()


@pytest.mark.parametrize(("default", "overrides"), [
    ((0, 0), ALL_THREE),
    ((500, 600), ((4, 0, 0),)),
    ((500, 600), ((2, 500, 600), (4, 0, 0), (5, 10000, 1))),
    ((300, 5), ALL_THREE + ((4, 0, 7),)),
])
def test_p1_lawful_registrations_with_the_planned_terms_pass(full, tmp_path, default, overrides):
    src, dst = full
    registered(dst, default, overrides)
    assert examine(src, dst) == Reconciliation(True, "ok", "", SCORES)
    fresh = cl.CashLedger(str(tmp_path / "fresh.db"))
    assert fresh.register_table(cl.TableSpec("T", ((0, "A"), (1, "B")), *default, overrides)).code == "accepted"
    fresh.close()


def test_p1_table_registered_at_zero_with_every_hand_overridden_passes_end_to_end(tmp_path):
    src, dst = str(tmp_path / "source.db"), str(tmp_path / "ledger.db")
    filled(src, "S", [hand1(), hand2(), hand3()])
    ledger = opened(dst, cl.TableSpec("T", ((0, "A"), (1, "B")), 0, 0, ALL_THREE))
    assert feed(src, ledger).sent == 3
    ledger.close()
    assert examine(src, dst) == Reconciliation(True, "ok", "", SCORES)


def test_p2_equity_beyond_what_can_be_stored(full):
    src, dst = full
    top = 2**63 - 1
    api = CountingApi()
    store, ledger = HandStore(src), reopened(dst)
    before = state(ledger)
    # B wins 180 in the first hand: from top - 179 that is one more than fits
    found = reconcile(store, ledger, PLAN, (FUNDING[0], (top - 179, 1000)), api)
    assert found == Reconciliation(False, "equity_out_of_range", "hand[1].seats[1]")
    assert (len(api.made), len(api.closed)) == (1, 1)
    # from top - 180 the peak is exactly top: carried through, and the real difference is found
    found = reconcile(store, ledger, PLAN, (FUNDING[0], (top - 180, 1000)), api)
    assert found == Reconciliation(False, "value_mismatch", "trajectories[seat=1].start_cents")
    assert (len(api.made), len(api.closed)) == (2, 2)
    # seat 0 only loses: its first equity is its largest
    found = reconcile(store, ledger, PLAN, ((top, 1000), FUNDING[1]), api)
    assert found == Reconciliation(False, "value_mismatch", "trajectories[seat=0].start_cents")
    assert state(ledger) == before
    assert reconcile(store, ledger, PLAN, FUNDING, api).ok
    store.close()
    ledger.close()


def test_p2_source_that_cannot_be_read(full):
    src, dst = full
    api = CountingApi()
    unreadable = Reconciliation(False, "source_unverifiable", "source")
    store, ledger = HandStore(src), reopened(dst)
    store._db.execute("BEGIN")  # the caller is in the middle of something
    for _ in range(2):
        assert reconcile(store, ledger, PLAN, FUNDING, api) == unreadable
        assert store._db.in_transaction  # and still is
    store._db.execute("ROLLBACK")
    assert reconcile(store, ledger, PLAN, FUNDING, api) == Reconciliation(True, "ok", "", SCORES)
    store.close()
    for _ in range(2):
        assert reconcile(store, ledger, PLAN, FUNDING, api) == unreadable
    assert reconcile(object(), ledger, PLAN, FUNDING, api) == unreadable
    store = HandStore(src)
    assert reconcile(store, ledger, PLAN, FUNDING, api) == Reconciliation(True, "ok", "", SCORES)
    assert (len(api.made), len(api.closed)) == (2, 2)  # only the two that got as far as a replay
    store.close()
    ledger.close()


def test_p2_source_failing_in_the_middle_of_the_replay(full):
    src, dst = full
    api = CountingApi()
    store, ledger = HandStore(src), reopened(dst)

    def failing(session_id):
        raise sqlite3.OperationalError("disk I/O error")

    store.records = failing
    assert reconcile(store, ledger, PLAN, FUNDING, api) == Reconciliation(False, "source_unverifiable", "source")
    assert (len(api.made), len(api.closed)) == (1, 1)
    del store.records
    assert reconcile(store, ledger, PLAN, FUNDING, api).ok
    store.close()
    ledger.close()
