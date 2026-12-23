"""D02-02E: a finished fixed-seat cash session fed into a cash ledger, with resends.

Cases from Issue #1, comment 7980998337. Session S at table T, seat 0 is
trajectory A and seat 1 is B. Test fixture in virtual cents: bankroll 2000
each, buy-in 1000, 3 planned hands, blinds 100/200, no ante, 500 basis points
capped at 600.

The integration tests need the cash ledger accepted in PR #4, exactly as at
commit 57a44494012eadfd4bd75ffcf88b60c695865388, as a file outside this
checkout. It is not part of this branch:

    git show 57a44494012eadfd4bd75ffcf88b60c695865388:lab/database/cash_ledger.py > /somewhere/cash_ledger.py
    CASH_LEDGER_FILE=/somewhere/cash_ledger.py python -m pytest -q tests/test_cash_feed.py

Without CASH_LEDGER_FILE those tests are skipped; the checks that need no
ledger still run against a stand-in.
"""

import hashlib
import importlib.util
import os
import sqlite3
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import pytest

from database.cash_feed import FeedPlan, FeedResult, feed_session
from database.cash_ledger_view import check_target
from database.hand_store import HandStore

from .test_cash_continuity import deal, filled
from .test_hand_store import hand1, hand2, hand3

LEDGER_BLOB = "d782d3563fcd58f454d415c20b811bd296ceb762"  # git blob id of the file at 57a4449
RULES = (("sb", 100), ("bb", 200), ("ante", 0), ("rake_bps", 500), ("cap", 600))
PLAN = FeedPlan("S", "T", 3, RULES, ((0, "A"), (1, "B")), 2)


def _load_ledger():
    file = os.environ.get("CASH_LEDGER_FILE")
    if not file:
        return None
    data = Path(file).read_bytes()
    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    assert blob == LEDGER_BLOB, "CASH_LEDGER_FILE is not cash_ledger.py at 57a4449"
    spec = importlib.util.spec_from_file_location("accepted_cash_ledger", file)
    module = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = module  # dataclasses look the module up while it loads
    spec.loader.exec_module(module)
    return module


cl = _load_ledger()
needs_ledger = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")


@pytest.fixture
def src(tmp_path):
    path = str(tmp_path / "source.db")
    filled(path, "S", [hand1(), hand2(), hand3()])
    return path


@pytest.fixture
def dst(tmp_path):
    return str(tmp_path / "ledger.db")


# ------------------------------------------------------- without a ledger


@dataclass(frozen=True)
class SeatResult:
    seat: int
    stack_before_cents: int
    contributed_cents: int
    refunded_uncalled_cents: int
    won_net_of_rake_cents: int
    stack_after_cents: int
    trajectory_id: str
    seq: int


@dataclass(frozen=True)
class TableHand:
    table_id: str
    hand_no: int
    seats: tuple
    saw_flop: bool
    rake_cents: int
    expected_after_cents: tuple
    rake_bps: int
    rake_cap_cents: int


@dataclass(frozen=True)
class Answer:
    status: str
    code: str


class StandIn:
    """Records what it is sent. Not a ledger."""

    SeatResult, TableHand = SeatResult, TableHand

    def __init__(self):
        self.hands = []

    def submit_hand(self, hand):
        self.hands.append(hand)
        return Answer("accepted", "accepted")


def fits(plan):
    return None


def refused(src, plan, code, place, target=fits):
    """Nothing is sent, the verdict repeats, and the source file is not touched."""
    before = Path(src).read_bytes()
    ledger = StandIn()
    for _ in range(2):
        store = HandStore(src)
        for _ in range(2):
            assert feed_session(store, ledger, plan, StandIn, target) == FeedResult(False, code, place)
        store.close()
    assert ledger.hands == [] and Path(src).read_bytes() == before


def test_hands_are_built_from_the_record_and_the_independent_expectation(src):
    ledger = StandIn()
    store = HandStore(src)
    assert feed_session(store, ledger, PLAN, StandIn, fits) == FeedResult(True, "ok", "", 3, 0)
    store.close()
    assert ledger.hands == [
        TableHand("T", 1, (SeatResult(0, 1000, 200, 0, 0, 800, "A", 2),
                           SeatResult(1, 1000, 1000, 800, 380, 1180, "B", 2)),
                  True, 20, ((0, 800), (1, 1180)), 500, 600),
        TableHand("T", 2, (SeatResult(0, 800, 200, 100, 200, 900, "A", 3),
                           SeatResult(1, 1180, 100, 0, 0, 1080, "B", 3)),
                  False, 0, ((0, 900), (1, 1080)), 500, 600),
        TableHand("T", 3, (SeatResult(0, 900, 100, 0, 0, 800, "A", 4),
                           SeatResult(1, 1080, 200, 100, 200, 1180, "B", 4)),
                  False, 0, ((0, 800), (1, 1180)), 500, 600),
    ]
    text = repr(ledger.hands)
    assert not any(card in text for card in hand1()["deck"]) and "seed" not in text


def test_plan_must_match_the_source(src, tmp_path):
    def plan(**changes):
        return FeedPlan(**{**PLAN.__dict__, **changes})

    refused(src, plan(session_id="nobody"), "empty_session", "")
    refused(src, plan(table_id="U"), "table_mismatch", "table")
    refused(src, plan(planned_hands=4), "session_incomplete", "hand[4]")
    refused(src, plan(planned_hands=2), "more_hands_than_planned", "hand[3]")
    for i, (name, value) in enumerate((("sb", 50), ("bb", 400), ("ante", 1), ("rake_bps", 0), ("cap", 601))):
        changed = tuple((k, value if k == name else v) for k, v in RULES)
        assert changed[i][0] == name
        refused(src, plan(rules=changed), "rules_mismatch", f"hand[1].rules.{name}")
    refused(src, plan(seats=((0, "A"), (1, "B"), (2, "C"))), "mapping_mismatch", "hand[1].stacks")
    for bad, place in ((((0, "A"),), "plan.seats"), (((0, "A"), (1, "A")), "plan.seats[1]"),
                       (((1, "A"), (0, "B")), "plan.seats[0]"), (((0, "A"), (2, "B")), "plan.seats[1]"),
                       (((0, "A"), (1, "")), "plan.seats[1]")):
        refused(src, plan(seats=bad), "bad_plan", place)
    refused(src, plan(rules=RULES[:4]), "bad_plan", "plan.rules")
    refused(src, plan(planned_hands=0), "bad_plan", "plan.planned_hands")
    # the target check is asked last and its answer is passed on; without one nothing is sent
    refused(src, PLAN, "big_blind_mismatch", "plan.seats[1]", lambda p: ("big_blind_mismatch", "plan.seats[1]"))
    refused(src, PLAN, "target_unverifiable", "target", None)


def test_p2_plan_values_must_be_integers(src):
    def plan(**changes):
        return FeedPlan(**{**PLAN.__dict__, **changes})

    def rules(name, value):
        return tuple((k, value if k == name else v) for k, v in RULES)

    for seats, place in ((((False, "A"), (True, "B")), "plan.seats[0]"),
                         (((0.0, "A"), (1.0, "B")), "plan.seats[0]"),
                         (((0, "A"), (True, "B")), "plan.seats[1]"),
                         (((0, "A"), (1.0, "B")), "plan.seats[1]")):
        refused(src, plan(seats=seats), "bad_plan", place)
    for name, value in (("ante", False), ("bb", 200.0), ("sb", "100"), ("rake_bps", None),
                        ("cap", True), ("cap", -1)):
        refused(src, plan(rules=rules(name, value)), "bad_plan", f"plan.rules.{name}")
    refused(src, plan(planned_hands=3.0), "bad_plan", "plan.planned_hands")
    refused(src, plan(planned_hands=True), "bad_plan", "plan.planned_hands")
    refused(src, plan(first_hand_seq=2.0), "bad_plan", "plan.first_hand_seq")
    refused(src, plan(table_id=""), "bad_plan", "plan.table_id")
    refused(src, plan(rules=list(RULES)), "bad_plan", "plan.rules")


def test_a_checked_prefix_is_not_the_session(tmp_path):
    path = str(tmp_path / "two.db")
    filled(path, "S", [hand1(), hand2()])
    refused(path, PLAN, "session_incomplete", "hand[3]")


def test_break_between_hands_sends_nothing(tmp_path):
    path = str(tmp_path / "break.db")
    filled(path, "S", [hand1(), hand2(), deal((900, 1080), 1, 51, (1,), 3)])  # button did not move
    refused(path, PLAN, "button_not_rotated", "hand[3].button")


def test_damaged_source_sends_nothing(src):
    db = sqlite3.connect(src)
    db.execute("DELETE FROM hand_steps WHERE session_id='S' AND hand_no=3 AND kind='actions' AND idx=0")
    db.commit()
    db.close()
    refused(src, PLAN, "rows_differ_from_text", "hand[3].actions[0]")


def test_a_refusal_stops_the_feed(src):
    class Refusing(StandIn):
        def submit_hand(self, hand):
            self.hands.append(hand)
            if hand.hand_no == 2:
                return Answer("rejected", "stack_mismatch")
            return Answer("duplicate_ignored", "duplicate_ignored")

    ledger = Refusing()
    store = HandStore(src)
    assert feed_session(store, ledger, PLAN, StandIn, fits) == FeedResult(
        False, "stack_mismatch", "hand[2]", 0, 1)
    store.close()
    assert [h.hand_no for h in ledger.hands] == [1, 2]  # hand 3 was never offered


# ------------------------------------------- with the ledger of PR #4


def opened(dst, spec=None, big_blind=200, planned=3, owners=("A", "B")):
    """Table registered, both trajectories opened and bought in: sequence numbers 0 and 1."""
    ledger = cl.CashLedger(dst)
    ledger.path = dst
    spec = spec or cl.TableSpec("T", ((0, "A"), (1, "B")), 500, 600)
    assert ledger.register_table(spec).code == "accepted"
    for t in owners:
        assert ledger.submit(cl.open_event(t, 2000, planned, big_blind, 1000)).code == "accepted"
        assert ledger.submit(cl.buyin_event(t, 1, 1, 1000, 1000, 1000)).code == "accepted"
    return ledger


def reopened(dst):
    ledger = cl.CashLedger(dst)
    ledger.path = dst
    return ledger


class Counting:
    """Passes everything on and counts the calls to the whole-hand entry."""

    def __init__(self, ledger):
        self.ledger, self.calls, self.path = ledger, 0, ledger.path

    def submit_hand(self, hand):
        self.calls += 1
        return self.ledger.submit_hand(hand)


def feed(src, ledger, plan=PLAN):
    before = Path(src).read_bytes()
    store = HandStore(src)
    try:
        return feed_session(store, ledger, plan, cl, lambda p: check_target(ledger.path, p))
    finally:
        store.close()
        assert Path(src).read_bytes() == before  # the source is only read


def state(ledger):
    return {t: (ledger.journal(t), ledger.balances(t), ledger.audit(t), ledger.summary(t)) for t in ("A", "B")}


def facts(ledger, t):
    s = ledger.summary(t)
    return (s.status, s.suspended, s.fault, s.event_count, s.hands_played, s.bank_cents, s.table_cents)


def finished(ledger):
    a, b = ledger.summary("A"), ledger.summary("B")
    assert facts(ledger, "A") == ("open", False, False, 5, 3, 1000, 800)
    assert facts(ledger, "B") == ("open", False, False, 5, 3, 1000, 1180)
    assert (a.net_cents, b.net_cents) == (-200, 180)
    assert (a.bb_per_100_planned, b.bb_per_100_planned) == (Fraction(-100, 3), Fraction(30))
    assert (a.max_drawdown, b.max_drawdown) == (Fraction(1, 10), Fraction(5, 109))
    assert (a.audit_count, b.audit_count) == (0, 0)
    assert a.equity_cents + b.equity_cents + 20 == 4000  # the 20 of rake is gone once, not twice


@needs_ledger
def test_three_hands_reach_the_ledger(src, dst):
    ledger = opened(dst)
    assert feed(src, ledger) == FeedResult(True, "ok", "", 3, 0)
    finished(ledger)
    assert [row[:5] for row in ledger.journal("A")] == [
        (0, 0, "OPEN", 2000, 0), (1, 1, "BUYIN", 1000, 1000), (2, 1, "HAND_RESULT", 1000, 800),
        (3, 2, "HAND_RESULT", 1000, 900), (4, 3, "HAND_RESULT", 1000, 800)]
    assert [row[:5] for row in ledger.journal("B")][2:] == [
        (2, 1, "HAND_RESULT", 1000, 1180), (3, 2, "HAND_RESULT", 1000, 1080),
        (4, 3, "HAND_RESULT", 1000, 1180)]
    reference = state(ledger)
    ledger.close()
    ledger = reopened(dst)
    assert state(ledger) == reference
    assert feed(src, ledger) == FeedResult(True, "ok", "", 0, 3)  # sent again: nothing new
    assert state(ledger) == reference
    finished(ledger)
    ledger.close()


class Crash(Exception):
    pass


@needs_ledger
@pytest.mark.parametrize(("where", "hands_after"), [("first_seat", 1), ("before_commit", 1), ("after_commit", 2)])
def test_interrupted_at_the_second_hand(src, dst, tmp_path, where, hands_after):
    control = opened(str(tmp_path / "control.db"))
    assert feed(src, control).ok
    reference = state(control)
    control.close()

    ledger = opened(dst)

    def crash(subject):
        if getattr(subject, "hand_no", None) == 2 or (where == "first_seat" and subject.seq == 3):
            raise Crash

    if where == "first_seat":
        ledger.after_seat_booked = crash
    else:
        setattr(ledger, where, crash)
    with pytest.raises(Crash):
        feed(src, ledger)
    ledger.close()

    ledger = reopened(dst)
    assert [ledger.summary(t).hands_played for t in ("A", "B")] == [hands_after, hands_after]
    assert feed(src, ledger) == FeedResult(True, "ok", "", 3 - hands_after, hands_after)  # from hand 1 again
    assert state(ledger) == reference
    assert feed(src, ledger) == FeedResult(True, "ok", "", 0, 3)
    assert state(ledger) == reference
    finished(ledger)
    ledger.close()


@needs_ledger
def test_damaged_source_leaves_only_open_and_buyin(src, dst):
    db = sqlite3.connect(src)
    db.execute("DELETE FROM hand_steps WHERE session_id='S' AND hand_no=3 AND kind='actions' AND idx=0")
    db.commit()
    db.close()
    ledger = opened(dst)
    before = state(ledger)
    for _ in range(2):
        assert feed(src, ledger) == FeedResult(False, "rows_differ_from_text", "hand[3].actions[0]")
    assert state(ledger) == before
    for t in ("A", "B"):
        assert facts(ledger, t) == ("open", False, False, 2, 0, 1000, 1000)
    ledger.close()


@needs_ledger
def test_mispayment_injected_at_the_ledger_entry_is_caught_by_the_independent_expectation(src, dst):
    ledger = opened(dst)

    class Tampering:
        """Changes the last hand on its way in; the expected stacks are left as computed."""

        path = dst

        def submit_hand(self, hand):
            if hand.hand_no == 3:
                assert [s.won_net_of_rake_cents for s in hand.seats] == [0, 200]
                assert [s.stack_after_cents for s in hand.seats] == [800, 1180]
                a, b = hand.seats
                a = cl.SeatResult(**{**a.__dict__, "won_net_of_rake_cents": 1, "stack_after_cents": 801})
                b = cl.SeatResult(**{**b.__dict__, "won_net_of_rake_cents": 199, "stack_after_cents": 1179})
                assert hand.expected_after_cents == ((0, 800), (1, 1180))
                hand = cl.TableHand(**{**hand.__dict__, "seats": (a, b)})
            return ledger.submit_hand(hand)

    assert feed(src, Tampering()) == FeedResult(False, "seat_mismatch", "hand[3]", 2, 0)
    ledger.close()
    ledger = reopened(dst)
    assert facts(ledger, "A") == ("open", True, True, 4, 2, 1000, 900)
    assert facts(ledger, "B") == ("open", True, True, 4, 2, 1000, 1080)
    assert (ledger.summary("A").audit_count, ledger.summary("B").audit_count) == (1, 1)
    # the honest feed does not go on over a suspended table, and does not even try
    before = state(ledger)
    counting = Counting(ledger)
    assert feed(src, counting) == FeedResult(False, "target_not_open", "plan.seats[0]")
    assert counting.calls == 0 and state(ledger) == before
    ledger.close()


def untouched(src, dst, code, place, plan=PLAN):
    """The target does not fit: no hand is offered, now or after reopening, and nothing changes."""
    for _ in range(2):
        ledger = reopened(dst)
        before = state(ledger) if plan is PLAN else None
        counting = Counting(ledger)
        for _ in range(2):
            assert feed(src, counting, plan) == FeedResult(False, code, place)
        assert counting.calls == 0
        if before:
            assert state(ledger) == before
            for t in ("A", "B"):
                assert facts(ledger, t) == ("open", False, False, 2, 0, 1000, 1000)
                assert ledger.summary(t).audit_count == 0 and ledger.audit(t) == []
        ledger.close()


@needs_ledger
@pytest.mark.parametrize("big_blind", [100, 400])
def test_p1_big_blind_at_the_target_must_be_the_sessions(src, dst, big_blind):
    opened(dst, big_blind=big_blind).close()
    untouched(src, dst, "big_blind_mismatch", "plan.seats[0]")


@needs_ledger
def test_p1_big_blind_of_one_seat_only(src, dst, tmp_path):
    # the ledger itself refuses mixed blinds at one table, so plant it behind its back
    opened(dst).close()
    db = sqlite3.connect(dst)
    db.execute("UPDATE trajectories SET big_blind_cents = 100 WHERE trajectory_id = 'B'")
    db.commit()
    db.close()
    for _ in range(2):
        ledger = reopened(dst)
        counting = Counting(ledger)
        assert feed(src, counting) == FeedResult(False, "big_blind_mismatch", "plan.seats[1]")
        assert counting.calls == 0 and [ledger.summary(t).hands_played for t in ("A", "B")] == [0, 0]
        ledger.close()


@needs_ledger
def test_p1_rake_terms_of_every_planned_hand(src, tmp_path):
    cases = [
        (cl.TableSpec("T", ((0, "A"), (1, "B")), 500, 600, ((3, 500, 601),)), "hand[3]"),
        (cl.TableSpec("T", ((0, "A"), (1, "B")), 500, 600, ((2, 0, 0),)), "hand[2]"),
        (cl.TableSpec("T", ((0, "A"), (1, "B"))), "hand[1]"),
        (cl.TableSpec("T", ((0, "A"), (1, "B")), 400, 600, ((1, 500, 600),)), "hand[2]"),
    ]
    for i, (spec, place) in enumerate(cases):
        dst = str(tmp_path / f"rake{i}.db")
        opened(dst, spec).close()
        untouched(src, dst, "rake_config_mismatch", place)
    # an override that says the same as the plan, or lies beyond the planned hands, is fine
    dst = str(tmp_path / "same.db")
    ledger = opened(dst, cl.TableSpec("T", ((0, "A"), (1, "B")), 500, 600, ((2, 500, 600), (4, 0, 0))))
    assert feed(src, ledger) == FeedResult(True, "ok", "", 3, 0)
    finished(ledger)
    ledger.close()


@needs_ledger
def test_p1_roster_must_be_the_plans_seat_for_seat(src, tmp_path):
    cases = [
        (cl.TableSpec("T", ((0, "B"), (1, "A")), 500, 600), ("A", "B"), "seat_mapping_mismatch", "plan.seats[0]"),
        (cl.TableSpec("T", ((0, "A"), (1, "C")), 500, 600), ("A", "B", "C"), "seat_mapping_mismatch",
         "plan.seats[1]"),
        (cl.TableSpec("T", ((0, "A"), (1, "B"), (2, None)), 500, 600), ("A", "B"), "seat_mapping_mismatch",
         "plan.seats[2]"),
        (cl.TableSpec("T", ((0, "A"), (1, None)), 500, 600), ("A", "B"), "seat_mapping_mismatch",
         "plan.seats[1]"),
        (cl.TableSpec("U", ((0, "A"), (1, "B")), 500, 600), ("A", "B"), "unknown_table", "table"),
    ]
    for i, (spec, owners, code, place) in enumerate(cases):
        dst = str(tmp_path / f"roster{i}.db")
        opened(dst, spec, owners=owners).close()
        untouched(src, dst, code, place)


@needs_ledger
def test_p1_trajectories_planned_hands_and_state(src, tmp_path):
    dst = str(tmp_path / "planned.db")
    opened(dst, planned=5).close()
    for _ in range(2):
        ledger = reopened(dst)
        counting = Counting(ledger)
        assert feed(src, counting) == FeedResult(False, "planned_hands_mismatch", "plan.seats[0]")
        assert counting.calls == 0
        ledger.close()
    dst = str(tmp_path / "unopened.db")
    ledger = cl.CashLedger(dst)
    ledger.path = dst
    ledger.register_table(cl.TableSpec("T", ((0, "A"), (1, "B")), 500, 600))
    counting = Counting(ledger)
    assert feed(src, counting) == FeedResult(False, "unknown_trajectory", "plan.seats[0]")
    assert counting.calls == 0
    ledger.close()


@needs_ledger
def test_p1_a_file_that_is_not_the_ledger_cannot_be_verified(src, tmp_path):
    ledger = opened(str(tmp_path / "real.db"))
    for name, make in (("missing.db", None), ("other.db", "CREATE TABLE t (x)"), ("source", src)):
        path = src if name == "source" else str(tmp_path / name)
        if make and name != "source":
            db = sqlite3.connect(path)
            db.execute(make)
            db.commit()
            db.close()
        counting = Counting(ledger)
        counting.path = path
        assert feed(src, counting) == FeedResult(False, "target_unverifiable", "target")
        assert counting.calls == 0
    assert not (tmp_path / "missing.db").exists()  # looking did not create it
    ledger.close()


@needs_ledger
def test_p1_correct_prefix_can_still_be_continued(src, dst, tmp_path):
    two = str(tmp_path / "two.db")
    filled(two, "S", [hand1(), hand2()])
    ledger = opened(dst)
    # two of three planned hands are not a session ...
    assert feed(two, ledger) == FeedResult(False, "session_incomplete", "hand[3]")
    # ... but a ledger that already holds a correct prefix takes the rest
    class FirstTwo(Counting):
        def submit_hand(self, hand):
            if hand.hand_no == 3:
                raise Crash
            return super().submit_hand(hand)

    with pytest.raises(Crash):
        feed(src, FirstTwo(ledger))
    assert [ledger.summary(t).hands_played for t in ("A", "B")] == [2, 2]
    ledger.close()
    ledger = reopened(dst)
    assert feed(src, ledger) == FeedResult(True, "ok", "", 1, 2)
    finished(ledger)
    ledger.close()
