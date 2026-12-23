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

import copy
import hashlib
import importlib.util
import os
import sqlite3
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import pytest

from database.cash_feed import FeedPlan, FeedResult, feed_session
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


@dataclass(frozen=True)
class Planned:
    planned_hands: int


class StandIn:
    """Records what it is sent. Not a ledger."""

    SeatResult, TableHand = SeatResult, TableHand

    def __init__(self, planned=3, known=("A", "B")):
        self.hands, self.planned, self.known = [], planned, known

    def summary(self, trajectory_id):
        if trajectory_id not in self.known:
            raise KeyError(trajectory_id)
        return Planned(self.planned)

    def submit_hand(self, hand):
        self.hands.append(hand)
        return Answer("accepted", "accepted")


def refused(src, plan, code, place, ledger=None):
    """Nothing is sent, the verdict repeats, and the source file is not touched."""
    before = Path(src).read_bytes()
    ledger = ledger or StandIn()
    for _ in range(2):
        store = HandStore(src)
        for _ in range(2):
            assert feed_session(store, ledger, plan, StandIn) == FeedResult(False, code, place)
        store.close()
    assert ledger.hands == [] and Path(src).read_bytes() == before


def test_hands_are_built_from_the_record_and_the_independent_expectation(src):
    ledger = StandIn()
    store = HandStore(src)
    assert feed_session(store, ledger, PLAN, StandIn) == FeedResult(True, "ok", "", 3, 0)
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
    refused(src, plan(planned_hands=4), "session_incomplete", "hand[4]", StandIn(4))
    refused(src, plan(planned_hands=2), "more_hands_than_planned", "hand[3]", StandIn(2))
    for i, (name, value) in enumerate((("sb", 50), ("bb", 400), ("ante", 1), ("rake_bps", 0), ("cap", 601))):
        changed = tuple((k, value if k == name else v) for k, v in RULES)
        assert changed[i][0] == name
        refused(src, plan(rules=changed), "rules_mismatch", f"hand[1].rules.{name}")
    refused(src, plan(seats=((0, "A"), (1, "B"), (2, "C"))), "mapping_mismatch", "hand[1].stacks",
            StandIn(known=("A", "B", "C")))
    for bad in (((0, "A"),), ((0, "A"), (1, "A")), ((1, "A"), (0, "B")), ((0, "A"), (2, "B")),
                ((0, "A"), (1, ""))):
        refused(src, plan(seats=bad), "bad_plan", "plan.seats")
    refused(src, plan(rules=RULES[:4]), "bad_plan", "plan.rules")
    refused(src, plan(planned_hands=0), "bad_plan", "plan")
    refused(src, PLAN, "unknown_trajectory", "plan.seats[1]", StandIn(known=("A",)))
    refused(src, PLAN, "planned_hands_mismatch", "plan.seats[0]", StandIn(planned=5))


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
    assert feed_session(store, ledger, PLAN, StandIn) == FeedResult(False, "stack_mismatch", "hand[2]", 0, 1)
    store.close()
    assert [h.hand_no for h in ledger.hands] == [1, 2]  # hand 3 was never offered


# ------------------------------------------- with the ledger of PR #4


def opened(dst):
    """Table registered, both trajectories opened and bought in: sequence numbers 0 and 1."""
    ledger = cl.CashLedger(dst)
    assert ledger.register_table(cl.TableSpec("T", ((0, "A"), (1, "B")), 500, 600)).code == "accepted"
    for t in ("A", "B"):
        assert ledger.submit(cl.open_event(t, 2000, 3, 200, 1000)).code == "accepted"
        assert ledger.submit(cl.buyin_event(t, 1, 1, 1000, 1000, 1000)).code == "accepted"
    return ledger


def feed(src, ledger, plan=PLAN):
    before = Path(src).read_bytes()
    store = HandStore(src)
    try:
        return feed_session(store, ledger, plan, cl)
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
    ledger = cl.CashLedger(dst)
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

    ledger = cl.CashLedger(dst)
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

        def __getattr__(self, name):
            return getattr(ledger, name)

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
    ledger = cl.CashLedger(dst)
    assert facts(ledger, "A") == ("open", True, True, 4, 2, 1000, 900)
    assert facts(ledger, "B") == ("open", True, True, 4, 2, 1000, 1080)
    assert (ledger.summary("A").audit_count, ledger.summary("B").audit_count) == (1, 1)
    # the honest feed cannot go on over a suspended table
    again = feed(src, ledger)
    assert (again.ok, again.sent, again.path) == (False, 0, "hand[3]")
    assert facts(ledger, "A")[3:5] == (4, 2)
    ledger.close()


@needs_ledger
def test_ledger_set_up_differently_refuses_the_first_hand(src, tmp_path):
    cases = []
    ledger = cl.CashLedger(str(tmp_path / "norake.db"))  # table registered without rake
    ledger.register_table(cl.TableSpec("T", ((0, "A"), (1, "B"))))
    cases.append((ledger, "rake_config_mismatch"))
    ledger = cl.CashLedger(str(tmp_path / "swapped.db"))  # seats the other way round
    ledger.register_table(cl.TableSpec("T", ((0, "B"), (1, "A")), 500, 600))
    cases.append((ledger, "seat_mapping_mismatch"))
    for ledger, code in cases:
        for t in ("A", "B"):
            ledger.submit(cl.open_event(t, 2000, 3, 200, 1000))
            ledger.submit(cl.buyin_event(t, 1, 1, 1000, 1000, 1000))
        assert feed(src, ledger) == FeedResult(False, code, "hand[1]", 0, 0)
        assert [ledger.summary(t).hands_played for t in ("A", "B")] == [0, 0]
        ledger.close()
    ledger = cl.CashLedger(str(tmp_path / "none.db"))
    assert feed(src, ledger) == FeedResult(False, "unknown_trajectory", "plan.seats[0]")
    ledger.close()
    assert copy.deepcopy(PLAN) == PLAN
