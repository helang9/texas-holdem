"""CASH-02A: the full flow as a step - one permit a hand, a result only for a whole run that settled and read back.

Issue #1, plan 8132134110. The run is the six-seat run of CASH-01 step 3 (the
stand-in table and its policies); the settling is a stand-in here - the real
books are in test_cash_flow_store.py, which needs the cash-game chain.
"""

from types import SimpleNamespace

import pytest

from database.referee_rebuy_deal import deal_rebuy_session
from training.cash_flow import FlowError, FullFlow

from .test_referee_rebuy_ledger import FUNDING
from .test_referee_record import RULES
from .test_seat_table import LINEUP, table

SEEDS = tuple(range(60, 66))
PLAN = SimpleNamespace(session_id="S")


class Books:
    """What the settling and the reading back were asked, and what they answer."""

    def __init__(self, ok=True, status="matched", boom=None):
        self.ok, self.status, self.boom, self.asked = ok, status, boom, []

    def settle(self, dealt, plan, funding, store, ledger, api):
        self.asked.append(("settle", len(dealt.hands)))
        if self.boom:
            raise self.boom
        return SimpleNamespace(ok=self.ok, code="complete", hands=len(dealt.hands))

    def check(self, store, session_id, hands):
        self.asked.append(("check", len(hands)))
        return SimpleNamespace(status=self.status)


def flow(books=None, seeds=SEEDS, table_of=None):
    books = books or Books()
    return FullFlow("T", FUNDING, 5, RULES, seeds, table_of or (lambda: table(LINEUP)), PLAN, None, None, None, settle=books.settle,
                    check=books.check), books


def permits(answers=None):
    given = []

    def permit():
        given.append(True if answers is None else answers.pop(0))
        return given[-1]

    return permit, given


def whole():
    return deal_rebuy_session("T", FUNDING, 5, RULES, SEEDS, table(LINEUP))


def test_a_whole_run_in_one_call_is_dealt_hand_for_permit_settled_once_and_read_again():
    step, books = flow()
    permit, given = permits()
    assert step(6, (), (), permit) == 6 and given == [True] * 6 and step.permits == [1, 2, 3, 4, 5, 6]
    assert step.state == "settled" and step.result.hands == 6 and books.asked == [("settle", 6), ("check", 6)]
    assert step._hands == whole().hands  # the run the dealer deals without a gate
    assert step(6, (), (), permit) == 0 and len(given) == 6  # settled: nothing more is asked or dealt


@pytest.mark.parametrize("chunk", [1, 2, 4])
def test_a_run_dealt_over_several_calls_is_the_same_run_and_asks_one_permit_a_new_hand(chunk):
    step, books = flow()
    permit, given = permits()
    returned = []
    while step.state == "open":
        returned.append(step(chunk, (), (), permit))
    assert sum(returned) == len(given) == 6 and step.permits == [1, 2, 3, 4, 5, 6] and all(0 < n <= chunk for n in returned)
    assert step._hands == whole().hands and books.asked == [("settle", 6), ("check", 6)] and step.state == "settled"


@pytest.mark.parametrize("refused_at", [1, 3, 6])
def test_a_refused_permit_deals_no_hand_and_the_short_run_is_never_stored_nor_given_a_result(refused_at):
    dealt = []
    honest = table(LINEUP)

    def counting(hand_no, *args, **more):
        dealt.append(hand_no)
        return honest(hand_no, *args, **more)

    step, books = flow(table_of=lambda: counting)
    permit, given = permits([True] * (refused_at - 1) + [False])
    assert step(6, (), (), permit) == refused_at - 1 and given == [True] * (refused_at - 1) + [False]
    assert dealt == list(range(1, refused_at)) and step.permits == list(range(1, refused_at))  # the refused hand was not dealt
    assert step.state == "short" and step.result is None and books.asked == []
    assert step(6, (), (), permits()[0]) == 0 and step.result is None and books.asked == []  # nor later


@pytest.mark.parametrize("answer", [None, 1, "yes", 0])
def test_only_true_is_a_permit(answer):
    step, books = flow()
    assert step(6, (), (), lambda: answer) == 0 and step.state == "short" and step.permits == [] and books.asked == []


@pytest.mark.parametrize("books, code", [(Books(ok=False), "settle_failed"), (Books(status="missing"), "reread_failed"),
                                         (Books(boom=RuntimeError("MARK As Kd")), "flow_failed")])
def test_a_run_that_does_not_settle_or_is_not_found_again_fails_without_a_result_or_a_text(books, code):
    step, _ = flow(books)
    with pytest.raises(FlowError) as raised:
        step(6, (), (), permits()[0])
    assert raised.value.code == code and str(raised.value) == code and "MARK" not in repr(raised.value)
    assert raised.value.__cause__ is None and step.state == "failed" and step.result is None
    with pytest.raises(FlowError):
        step(6, (), (), permits()[0])  # and stays failed


def test_earlier_hands_that_play_differently_the_second_time_stop_the_run():
    lineups = [LINEUP, tuple(reversed(LINEUP))]
    step, books = flow(table_of=lambda: table(lineups.pop(0)))
    assert step(3, (), (), permits()[0]) == 3
    with pytest.raises(FlowError) as raised:
        step(3, (), (), permits()[0])
    assert raised.value.code in ("run_differs", "deal_failed") and step.result is None and books.asked == []


@pytest.mark.parametrize("request_", [0, -1, 1.0, True, None])
def test_a_request_that_is_not_a_count_is_refused(request_):
    step, books = flow()
    with pytest.raises(FlowError):
        step(request_, (), (), permits()[0])
    assert step.permits == [] and books.asked == []
