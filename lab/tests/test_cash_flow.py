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


OPPONENTS = ("pressure", "caller")


def flow(books=None, seeds=SEEDS, table_of=None, live=lambda run_id: run_id == "run-1", opponents=OPPONENTS):
    books = books or Books()
    return FullFlow("T", FUNDING, 5, RULES, seeds, table_of or (lambda: table(LINEUP)), PLAN, None, None, None, run_id="run-1",
                    live=live, opponents=opponents, settle=books.settle, check=books.check), books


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
    assert step(6, SEEDS, OPPONENTS, permit) == 6 and given == [True] * 6 and step.permits == (1, 2, 3, 4, 5, 6)
    assert step.state == "settled" and step.result.hands == 6 and books.asked == [("settle", 6), ("check", 6)]
    assert step._hands == whole().hands  # the run the dealer deals without a gate
    assert step(6, SEEDS, OPPONENTS, permit) == 0 and len(given) == 6  # settled: nothing more is asked or dealt


@pytest.mark.parametrize("chunk", [1, 2, 4])
def test_a_run_dealt_over_several_calls_is_the_same_run_and_asks_one_permit_a_new_hand(chunk):
    step, books = flow()
    permit, given = permits()
    returned = []
    while step.state == "open":
        returned.append(step(chunk, SEEDS, OPPONENTS, permit))
    assert sum(returned) == len(given) == 6 and step.permits == (1, 2, 3, 4, 5, 6) and all(0 < n <= chunk for n in returned)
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
    assert step(6, SEEDS, OPPONENTS, permit) == refused_at - 1 and given == [True] * (refused_at - 1) + [False]
    assert dealt == list(range(1, refused_at)) and step.permits == tuple(range(1, refused_at))  # the refused hand was not dealt
    assert step.state == "short" and step.result is None and books.asked == []
    assert step(6, SEEDS, OPPONENTS, permits()[0]) == 0 and step.result is None and books.asked == []  # nor later


@pytest.mark.parametrize("answer", [None, 1, "yes", 0])
def test_only_true_is_a_permit(answer):
    step, books = flow()
    assert step(6, SEEDS, OPPONENTS, lambda: answer) == 0 and step.state == "short" and step.permits == () and books.asked == []


@pytest.mark.parametrize("books, code", [(Books(ok=False), "settle_failed"), (Books(status="missing"), "reread_failed"),
                                         (Books(boom=RuntimeError("MARK As Kd")), "flow_failed")])
def test_a_run_that_does_not_settle_or_is_not_found_again_fails_without_a_result_or_a_text(books, code):
    step, _ = flow(books)
    with pytest.raises(FlowError) as raised:
        step(6, SEEDS, OPPONENTS, permits()[0])
    assert raised.value.code == code and str(raised.value) == code and "MARK" not in repr(raised.value)
    assert raised.value.__cause__ is None and step.state == "failed" and step.result is None
    with pytest.raises(FlowError):
        step(6, SEEDS, OPPONENTS, permits()[0])  # and stays failed


def counted(lineup=LINEUP):
    made, dealt = [], []

    def table_of():
        honest = table(lineup)
        made.append(1)

        def deal(hand_no, *args, **more):
            dealt.append(hand_no)
            return honest(hand_no, *args, **more)

        return deal

    return table_of, made, dealt


@pytest.mark.parametrize("chunk", [1, 2, 4, 6])
def test_a_run_in_chunks_asks_one_referee_for_each_hand_once_and_is_the_run_dealt_in_one(chunk):
    """Review 8138265718: a later call goes on from where the earlier one stopped - no hand is played a second time."""
    table_of, made, dealt = counted()
    step, books = flow(table_of=table_of)
    while step.state == "open":
        step(chunk, SEEDS, OPPONENTS, permits()[0])
    assert made == [1] and dealt == [1, 2, 3, 4, 5, 6] and step._hands == whole().hands
    assert step.state == "settled" and books.asked == [("settle", 6), ("check", 6)]


BAD_SCHEDULES = {
    "another partition": tuple(range(70, 76)),
    "one seed more": (*SEEDS, 66),
    "one seed less": SEEDS[:-1],
    "another order": tuple(reversed(SEEDS)),
    "a tail that is no seed": (*SEEDS[:-1], True),
    "a seed twice": (*SEEDS[:-1], 60),
    "no schedule": None,
    "a float": (*SEEDS[:-1], 65.0),
}


@pytest.mark.parametrize("how", list(BAD_SCHEDULES))
def test_a_schedule_that_is_not_the_fixed_one_deals_nothing_and_writes_nothing(how):
    table_of, made, dealt = counted()
    step, books = flow(table_of=table_of)
    permit, given = permits()
    with pytest.raises(FlowError) as raised:
        step(6, BAD_SCHEDULES[how], OPPONENTS, permit)
    assert raised.value.code == "schedule_differs" and given == [] and made == dealt == [] and books.asked == []
    assert step.state == "failed" and step.result is None and step.permits == ()


@pytest.mark.parametrize("opponents", [("pressure",), ("caller", "pressure"), ("pressure", "other"), (), None, ("pressure", 1), "pressure"])
def test_opponents_that_are_not_the_fixed_ones_deal_nothing_and_write_nothing(opponents):
    table_of, made, dealt = counted()
    step, books = flow(table_of=table_of)
    permit, given = permits()
    with pytest.raises(FlowError) as raised:
        step(6, SEEDS, opponents, permit)
    assert raised.value.code == "opponents_differ" and given == [] and made == dealt == [] and books.asked == []
    assert step.state == "failed" and step.result is None


@pytest.mark.parametrize("fixed", [(60, True), (60, 60), None, (60, 61.0)])
def test_a_flow_made_with_what_is_no_schedule_never_deals(fixed):
    step, books = flow(seeds=fixed)
    permit, given = permits()
    with pytest.raises(FlowError) as raised:
        step(2, fixed, OPPONENTS, permit)
    assert raised.value.code == "schedule_differs" and given == [] and books.asked == []


def test_a_flow_is_not_carried_on_once_its_run_is_no_longer_the_one_in_progress():
    """Review 8138265718: run-1 was given one hand of two and ended; under run-2 the same flow must not go on."""
    now = {"live": "run-1"}
    table_of, _, dealt = counted()
    step, books = flow(seeds=SEEDS[:2], table_of=table_of, live=lambda run_id: run_id == now["live"])
    assert step(1, SEEDS[:2], OPPONENTS, permits()[0]) == 1 and step.state == "open"
    now["live"] = "run-2"
    permit, given = permits()
    with pytest.raises(FlowError) as raised:
        step(1, SEEDS[:2], OPPONENTS, permit)
    assert raised.value.code == "run_not_live" and given == [] and dealt == [1] and books.asked == []
    assert step.state == "failed" and step.result is None and step.permits == (1,)
    now["live"] = "run-1"
    with pytest.raises(FlowError):
        step(1, SEEDS[:2], OPPONENTS, permit)  # nor when the old run's number is shown again
    assert given == [] and books.asked == []


@pytest.mark.parametrize("live", [lambda run_id: 1, lambda run_id: None, lambda run_id: 1 / 0, None])
def test_a_run_that_is_not_plainly_in_progress_is_not_dealt(live):
    step, books = flow(live=live)
    permit, given = permits()
    with pytest.raises(FlowError) as raised:
        step(6, SEEDS, OPPONENTS, permit)
    assert raised.value.code == "run_not_live" and given == [] and books.asked == []


def test_the_permit_record_is_the_flow_s_own_and_is_checked_before_anything_is_stored():
    """Review 8138646088: what is given out is a copy; a record that is not one permit a hand stores nothing."""
    step, books = flow()
    permit, _ = permits()
    assert step(1, SEEDS, OPPONENTS, permit) == 1
    shown = step.permits
    assert shown == (1,) and type(shown) is tuple
    assert step(5, SEEDS, OPPONENTS, permit) == 5 and step.state == "settled" and step.permits == (1, 2, 3, 4, 5, 6)

    broken, books = flow()
    assert broken(1, SEEDS, OPPONENTS, permit) == 1
    broken._permits.clear()  # the flow's own record, damaged
    with pytest.raises(FlowError) as raised:
        broken(5, SEEDS, OPPONENTS, permit)
    assert raised.value.code == "permits_differ" and books.asked == [] and broken.result is None  # nothing settled, nothing read


@pytest.mark.parametrize("boom", [RuntimeError("MARK As Kd"), FlowError("MARK As Kd")])
def test_a_table_that_cannot_be_made_fails_the_flow_with_a_fixed_code(boom):
    def table_of():
        raise boom

    step, books = flow(table_of=table_of)
    permit, given = permits()
    with pytest.raises(FlowError) as raised:
        step(6, SEEDS, OPPONENTS, permit)
    assert raised.value.code == "deal_failed" and "MARK" not in repr(raised.value) and raised.value.__cause__ is None
    assert step.state == "failed" and step.result is None and given == [] and books.asked == []
    with pytest.raises(FlowError):
        step(6, SEEDS, OPPONENTS, permit)


def test_a_settling_that_raises_a_flow_error_of_its_own_is_not_passed_on():
    step, _ = flow(Books(boom=FlowError("MARK As Kd")))
    with pytest.raises(FlowError) as raised:
        step(6, SEEDS, OPPONENTS, permits()[0])
    assert raised.value.code == "flow_failed" and "MARK" not in repr(raised.value) and step.state == "failed" and step.result is None


@pytest.mark.parametrize("request_", [0, -1, 1.0, True, None])
def test_a_request_that_is_not_a_count_is_refused(request_):
    step, books = flow()
    with pytest.raises(FlowError):
        step(request_, SEEDS, OPPONENTS, permits()[0])
    assert step.permits == () and books.asked == []
