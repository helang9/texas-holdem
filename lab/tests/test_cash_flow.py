"""CASH-02A: the full flow as a step - one permit a hand, a result only for a whole run that settled and read back.

Issue #1, plan 8132134110. The run is the six-seat run of CASH-01 step 3 (the
stand-in table and its policies); the settling is a stand-in here - the real
books are in test_cash_flow_store.py, which needs the cash-game chain.
"""

import traceback
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agents.seat_policy import PRESSURE, STATION, Snapshot
from agents.seat_table import PolicyReferee
from database.referee_rebuy_deal import deal_rebuy_session
from training import cash_flow
from training.cash_flow import FlowError, FullFlow
from training.trial_guard import Roles

from .test_referee_rebuy_ledger import FUNDING
from .test_referee_record import RULES
from .test_seat_table import LINEUP, table

pytestmark = pytest.mark.usefixtures("stand_in_books")

SEEDS = tuple(range(60, 66))
PLAN = SimpleNamespace(session_id="S", seats=tuple((seat, f"P{seat}") for seat in range(6)), first_hand_seq=2)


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


OPPONENTS = (STATION.id,)  # who sits at the five other seats of LINEUP
STREAMS = (101, 102, 103, 104, 105, 106)
OTHER = Snapshot("station", (("call_price_bps", 3400), ("call_strength_bps", 6000), ("raise_bps", 9000)))  # a station, but another one


EVAL = (4, 5)


def flow(books=None, seeds=SEEDS, live=lambda run_id, trial_id: (run_id, trial_id) == ("run-1", "cash:a"),
         lineup=LINEUP, streams=STREAMS, hero=0, named=None, roles=None):
    books = books or Books()
    if roles is None:
        roles = Roles(seeds, EVAL, OPPONENTS if named is None else named, ("another",))
    return Asked(FullFlow("T", FUNDING, 5, RULES, roles, lineup, streams, hero, PLAN, None, None, None, run_id="run-1",
                          trial_id="cash:a", live=live), books), books


class Asked:
    """A flow's step as the guard asks it. A flow is not called from outside - `flow.run` hands the step to the
    entry (review 8141635027); these tests of the step alone reach for it."""

    def __init__(self, made, books):
        self.__dict__.update(made=made, books=books)

    def __call__(self, *args):
        # The flow settles with the batch path's own functions, taken from nowhere else (review 8142318106); these
        # tests of the step alone put their stand-ins in the module's place for the length of the call.
        with patch.object(cash_flow, "settle_run", self.books.settle), patch.object(cash_flow, "check_session", self.books.check):
            return self.made._step(*args)

    def __getattr__(self, name):
        return getattr(self.made, name)


COUNT = {"made": [], "dealt": [], "boom": None}


class Counted(PolicyReferee):
    def __call__(self, hand_no, *args, **more):
        COUNT["dealt"].append(hand_no)
        return super().__call__(hand_no, *args, **more)


@pytest.fixture(autouse=True)
def counting_referee(monkeypatch):
    """The module's own referee, counted: the flow takes none from outside (review 8141363693)."""
    COUNT.update(made=[], dealt=[], boom=None)

    def referee(agents):
        if COUNT["boom"]:
            raise COUNT["boom"]
        COUNT["made"].append(1)
        return Counted(agents)

    monkeypatch.setattr(cash_flow, "PolicyReferee", referee)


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
    assert tuple(step._hands) == whole().hands  # the run the dealer deals without a gate
    assert step(6, SEEDS, OPPONENTS, permit) == 0 and len(given) == 6  # settled: nothing more is asked or dealt


@pytest.mark.parametrize("chunk", [1, 2, 4])
def test_a_run_dealt_over_several_calls_is_the_same_run_and_asks_one_permit_a_new_hand(chunk):
    step, books = flow()
    permit, given = permits()
    returned = []
    while step.state == "open":
        returned.append(step(chunk, SEEDS, OPPONENTS, permit))
    assert sum(returned) == len(given) == 6 and step.permits == (1, 2, 3, 4, 5, 6) and all(0 < n <= chunk for n in returned)
    assert tuple(step._hands) == whole().hands and books.asked == [("settle", 6), ("check", 6)] and step.state == "settled"


@pytest.mark.parametrize("refused_at", [1, 3, 6])
def test_a_refused_permit_deals_no_hand_and_the_short_run_is_never_stored_nor_given_a_result(refused_at):
    _, _, dealt = counted()
    step, books = flow()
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


def counted():
    return None, COUNT["made"], COUNT["dealt"]


@pytest.mark.parametrize("chunk", [1, 2, 4, 6])
def test_a_run_in_chunks_asks_one_referee_for_each_hand_once_and_is_the_run_dealt_in_one(chunk):
    """Review 8138265718: a later call goes on from where the earlier one stopped - no hand is played a second time."""
    _, made, dealt = counted()
    step, books = flow()
    while step.state == "open":
        step(chunk, SEEDS, OPPONENTS, permits()[0])
    assert made == [1] and dealt == [1, 2, 3, 4, 5, 6] and tuple(step._hands) == whole().hands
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
    _, made, dealt = counted()
    step, books = flow()
    permit, given = permits()
    with pytest.raises(FlowError) as raised:
        step(6, BAD_SCHEDULES[how], OPPONENTS, permit)
    assert raised.value.code == "schedule_differs" and given == [] and made == dealt == [] and books.asked == []
    assert step.state == "failed" and step.result is None and step.permits == ()


@pytest.mark.parametrize("opponents", [(PRESSURE.id,), (STATION.id, PRESSURE.id), (STATION.id, "other"), (), None, (STATION.id, 1),
                                       STATION.id, (STATION.id, STATION.id), ("station",)])
def test_opponents_that_are_not_the_fixed_ones_deal_nothing_and_write_nothing(opponents):
    _, made, dealt = counted()
    step, books = flow()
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
    _, _, dealt = counted()
    step, books = flow(seeds=SEEDS[:2], live=lambda run_id, trial_id: run_id == now["live"])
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


@pytest.mark.parametrize("live", [lambda run_id, trial_id: 1, lambda run_id, trial_id: None, lambda run_id, trial_id: 1 / 0, None,
                                  lambda run_id: True])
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

    for damage in (lambda record: record.clear(), lambda record: record.__setitem__(0, True), lambda record: record.__setitem__(0, 1.0)):
        broken, books = flow()
        assert broken(1, SEEDS, OPPONENTS, permit) == 1
        damage(broken._permits)  # the flow's own record, damaged: emptied, or a first entry that is no whole number
        with pytest.raises(FlowError) as raised:
            broken(5, SEEDS, OPPONENTS, permit)
        assert raised.value.code == "permits_differ" and books.asked == [] and broken.result is None  # nothing settled, nothing read


@pytest.mark.parametrize("boom", [RuntimeError("MARK As Kd"), FlowError("MARK As Kd")])
def test_a_table_that_cannot_be_made_fails_the_flow_with_a_fixed_code(boom):
    COUNT["boom"] = boom
    step, books = flow()
    permit, given = permits()
    with pytest.raises(FlowError) as raised:
        step(6, SEEDS, OPPONENTS, permit)
    told = "".join(traceback.format_exception(raised.value))
    assert raised.value.code == "deal_failed" and "MARK" not in repr(raised.value) and "MARK" not in told
    assert raised.value.__cause__ is None and raised.value.__context__ is None
    assert step.state == "failed" and step.result is None and given == [] and books.asked == []
    with pytest.raises(FlowError):
        step(6, SEEDS, OPPONENTS, permit)


def test_a_settling_that_raises_a_flow_error_of_its_own_is_not_passed_on():
    step, _ = flow(Books(boom=FlowError("MARK As Kd")))
    with pytest.raises(FlowError) as raised:
        step(6, SEEDS, OPPONENTS, permits()[0])
    assert "MARK" not in "".join(traceback.format_exception(raised.value)) and raised.value.__context__ is None
    assert raised.value.code == "flow_failed" and "MARK" not in repr(raised.value) and step.state == "failed" and step.result is None


@pytest.mark.parametrize("request_", [0, -1, 1.0, True, None])
def test_a_request_that_is_not_a_count_is_refused(request_):
    step, books = flow()
    with pytest.raises(FlowError):
        step(request_, SEEDS, OPPONENTS, permits()[0])
    assert step.permits == () and books.asked == []


SEATED = {  # who really sits, and what the guard hands over as the training's opponents
    "another at one seat, the old names": ((PRESSURE, OTHER, STATION, STATION, STATION, STATION), OPPONENTS, False),
    "another at one seat, named to the guard alone": ((PRESSURE, OTHER, STATION, STATION, STATION, STATION), (STATION.id, OTHER.id), None),
    "another at one seat, named": ((PRESSURE, OTHER, STATION, STATION, STATION, STATION), (STATION.id, OTHER.id), True),
    "another at every seat, the old names": ((PRESSURE, OTHER, OTHER, OTHER, OTHER, OTHER), OPPONENTS, False),
    "the lineup": (LINEUP, OPPONENTS, True),
}


@pytest.mark.parametrize("how", list(SEATED))
def test_who_sits_is_who_the_guard_named_or_no_hand_is_dealt(how):
    """Review 8139590773: the flow seats the lineup it was made with; the opponents handed over are held against
    the snapshots at the table, not against a list of names beside it."""
    lineup, named, lawful = SEATED[how]
    _, made, dealt = counted()
    step, books = flow(lineup=lineup, named=OPPONENTS if lawful is None else named)
    permit, given = permits()
    if lawful:
        assert step(6, SEEDS, named, permit) == 6 and step.state == "settled" and dealt == [1, 2, 3, 4, 5, 6]
        assert tuple(step._hands) == deal_rebuy_session("T", FUNDING, 5, RULES, SEEDS, table(lineup)).hands
    else:
        with pytest.raises(FlowError) as raised:
            step(6, SEEDS, named, permit)
        assert raised.value.code == "opponents_differ" and given == [] and made == dealt == [] and books.asked == []
        assert step.state == "failed" and step.result is None


@pytest.mark.parametrize("change", [{"lineup": LINEUP[:5]}, {"lineup": None}, {"lineup": (*LINEUP[:5], "station")}, {"streams": STREAMS[:5]},
                                    {"streams": (*STREAMS[:5], 101)}, {"streams": None}, {"hero": 6}, {"hero": True}, {"hero": None}])
def test_a_table_that_is_not_six_snapshots_with_a_stream_each_and_a_hero_among_them_deals_nothing(change):
    step, books = flow(**change)
    permit, given = permits()
    with pytest.raises(FlowError) as raised:
        step(6, SEEDS, OPPONENTS, permit)
    assert raised.value.code in ("opponents_differ", "bad_table") and given == [] and books.asked == [] and step.state == "failed"


@pytest.mark.parametrize("chunk", [1, 3, 8])
@pytest.mark.parametrize("hands", [4, 8])
def test_each_hand_is_asked_of_the_referee_and_checked_once_however_the_run_is_cut(monkeypatch, chunk, hands):
    """Review 8139590773: 4 and 8 hands dealt one by one were checked 10 and 36 times."""
    import database.referee_deal as dealing

    checked, real = [], dealing.audit_record
    monkeypatch.setattr(dealing, "audit_record", lambda *args, **more: checked.append(args[1]) or real(*args, **more))
    seeds = tuple(range(60, 60 + hands))
    _, made, dealt = counted()
    step, books = flow(seeds=seeds)
    while step.state == "open":
        step(chunk, seeds, OPPONENTS, permits()[0])
    assert made == [1] and dealt == checked == list(range(1, hands + 1)) and books.asked == [("settle", hands), ("check", hands)]
    monkeypatch.undo()
    assert tuple(step._hands) == deal_rebuy_session("T", FUNDING, 5, RULES, seeds, table(LINEUP)).hands


@pytest.mark.parametrize("seeds", [(60, -1), (60, 61, -5), (-1, 60)])
@pytest.mark.parametrize("chunk", [1, 2])
def test_a_seed_out_of_range_anywhere_in_the_schedule_deals_no_hand(seeds, chunk):
    """Review 8139590773: dealt one by one, a bad last seed had let the first hand be dealt."""
    _, _, dealt = counted()
    step, books = flow(seeds=seeds)
    permit, given = permits()
    with pytest.raises(FlowError) as raised:
        step(chunk, seeds, OPPONENTS, permit)
    assert raised.value.code == "deal_failed" and given == [] and dealt == [] and books.asked == [] and step.state == "failed"


def test_a_flow_is_for_one_trial_of_its_run():
    seen = []
    step, _ = flow(live=lambda run_id, trial_id: seen.append((run_id, trial_id)) or False)
    with pytest.raises(FlowError) as raised:
        step(6, SEEDS, OPPONENTS, permits()[0])
    assert seen == [("run-1", "cash:a")] and raised.value.code == "run_not_live" and (step.run_id, step.trial_id) == ("run-1", "cash:a")


STREAMS_APART = {
    "an evaluation seed as the hero's stream": (4, 102, 103, 104, 105, 106),
    "an evaluation seed as an opponent's": (101, 102, 103, 104, 105, 5),
    "a stream and its negative": (101, -101, 103, 104, 105, 106),
    "a negative stream": (-7, 102, 103, 104, 105, 106),
    "a training seed as a stream": (60, 102, 103, 104, 105, 106),
    "a flag as a stream": (True, 102, 103, 104, 105, 106),
}


@pytest.mark.parametrize("how", list(STREAMS_APART))
def test_a_stream_that_is_not_the_seat_s_own_and_the_training_s_deals_no_hand(how):
    """Review 8141363693: the evaluation's seeds are (4, 5); `Random(101)` and `Random(-101)` are one generator."""
    _, made, dealt = counted()
    step, books = flow(seeds=SEEDS[:2], streams=STREAMS_APART[how])
    permit, given = permits()
    with pytest.raises(FlowError) as raised:
        step(1, SEEDS[:2], OPPONENTS, permit)
    assert raised.value.code in ("source_shared", "bad_table") and given == [] and made == dealt == [] and books.asked == []
    assert step.state == "failed" and step.result is None
    lawful, books = flow(seeds=SEEDS[:2])
    assert lawful(2, SEEDS[:2], OPPONENTS, permits()[0]) == 2 and lawful.state == "settled"


def test_the_flow_takes_no_referee_from_outside():
    import inspect

    assert not {"referee", "table_of", "settle", "check"} & set(inspect.signature(FullFlow.__init__).parameters)
    with pytest.raises(TypeError):
        FullFlow("T", FUNDING, 5, RULES, Roles(SEEDS, EVAL, OPPONENTS, ("another",)), LINEUP, STREAMS, 0, PLAN, None, None, None,
                 run_id="run-1", trial_id="cash:a", live=lambda *a: True, referee=PolicyReferee)


@pytest.mark.parametrize("roles", [None, SEEDS, Roles(SEEDS, (60, 5), OPPONENTS, ("another",)), Roles(SEEDS, None, OPPONENTS, ("another",)),
                                   Roles(SEEDS, (), OPPONENTS, ("another",))])
def test_a_flow_that_is_not_shown_both_partitions_apart_deals_nothing(roles):
    step = FullFlow("T", FUNDING, 5, RULES, roles, LINEUP, STREAMS, 0, PLAN, None, None, None, run_id="run-1", trial_id="cash:a",
                    live=lambda *a: True)
    permit, given = permits()
    with pytest.raises(FlowError):
        step._step(6, SEEDS, OPPONENTS, permit)
    assert given == [] and COUNT["made"] == [] and step.state == "failed"


def test_a_flow_is_not_a_step_to_hand_to_an_entry_with_roles_of_one_s_own():
    """Review 8141635027: the entry was handed the flow and, beside it, roles with other evaluation seeds."""
    import inspect

    made = flow()[0].made
    assert not callable(made) and "roles" not in inspect.signature(FullFlow.run).parameters
    assert [name for name in vars(FullFlow) if not name.startswith("_")] == ["permits", "evidence", "busted", "built", "verified_evidence", "run_id", "trial_id", "seeds", "opponents",
                                                                                    "run"]


def test_funding_given_in_lists_is_held_as_it_was_when_the_flow_was_made():
    """Review 8143915667: a row changed outside between two calls is not what the next hand is dealt or settled on."""
    given = [list(pair) for pair in FUNDING]
    made = FullFlow("T", given, 5, RULES, Roles(SEEDS, EVAL, OPPONENTS, ("another",)), LINEUP, STREAMS, 0, PLAN, None, None, None,
                    run_id="run-1", trial_id="cash:a", live=lambda *_: True)
    step, permit = Asked(made, Books()), permits()[0]
    assert step(1, SEEDS, OPPONENTS, permit) == 1
    given[0][0], given[0][1] = 20000, 1
    given.append([1, 1])
    assert step(5, SEEDS, OPPONENTS, permit) == 5 and step.state == "settled"
    assert tuple(step._hands) == whole().hands and step.built["funding"] == FUNDING


def out_of_chips(funding, may, hero=0):
    """The table on the deals 57 and 60 - seats 0, 1 and 5 lose their 20000 in the first hand - with this funding."""
    from unittest.mock import patch

    from agents.seat_table import PolicyReferee

    books, seeds = Books(), (57, 60)
    made = FullFlow("T", funding, 5, RULES, Roles(seeds, EVAL, OPPONENTS, ("another",)), LINEUP, STREAMS, hero, PLAN, None, None, None,
                    run_id="run-1", trial_id="cash:a", live=lambda *_: True, hero_may_bust=may)
    step, (permit, asked) = Asked(made, books), permits()
    with patch.object(cash_flow, "PolicyReferee", PolicyReferee):
        try:
            return step(2, seeds, OPPONENTS, permit), made, asked, None
        except FlowError as failed:
            return None, made, asked, failed.code


DEEP, ONE_BUY_IN = (500000, 20000), (39999, 20000)


def test_the_tested_seat_of_an_evaluation_that_cannot_buy_in_again_ends_its_run_settled_with_no_further_permit():
    """Review 8144974326. Only the tested seat, only where the flow was made for an evaluation, only by the chips."""
    dealt, made, asked, code = out_of_chips((ONE_BUY_IN, *[DEEP] * 5), True)
    assert (dealt, code, made.state, made.busted, made.permits, len(asked)) == (1, None, "settled", 1, (1,), 1)
    assert made.result is not None and len(made.evidence[0]) == 1
    # A training flow - not made to end so - fails as before, before the second permit.
    dealt, made, asked, code = out_of_chips((ONE_BUY_IN, *[DEEP] * 5), False)
    assert (dealt, code, made.state, made.busted, len(asked)) == (None, "deal_failed", "failed", None, 1)
    # An opponent that cannot pay is not the tested seat running out - alone, or together with it.
    for funding in ((DEEP, ONE_BUY_IN, *[DEEP] * 4), (ONE_BUY_IN, ONE_BUY_IN, *[DEEP] * 4), (*[DEEP] * 5, ONE_BUY_IN)):
        dealt, made, asked, code = out_of_chips(funding, True)
        assert (dealt, code, made.state, made.busted, len(asked)) == (None, "deal_failed", "failed", None, 1)
    # With exactly a buy-in left it buys in again and plays the second hand.
    dealt, made, asked, code = out_of_chips(((40000, 20000), *[DEEP] * 5), True)
    assert (dealt, code, made.state, made.busted, made.permits) == (2, None, "settled", None, (1, 2))
    assert made.evidence[0][1]["stacks"][0] == 20000


def test_a_flow_s_own_permits_changed_after_it_settled_give_no_evidence(tmp_path):
    """Review 8145483454: the record of the permits is read again when the evidence is taken - 1..n, whole numbers."""
    from training.hand_evidence import BadEvidence
    from training.t0_entry import Plan, run_in_progress
    from training.trial_guard import Budget, TrialBook

    from .test_cash_scenarios import Inside

    path = str(tmp_path / "t0.db")
    seeds = SEEDS[:2]
    made = FullFlow("T", FUNDING, 5, RULES, Roles(seeds, EVAL, OPPONENTS, ("another",)), LINEUP, STREAMS, 0, PLAN, None, None, None,
                    run_id="run-1", trial_id="cash:a", live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    books, book, inside = Books(), TrialBook(path), Inside()
    inside.task = "CASH-02 full flow"
    entry = Plan("cash", inside.task, "e" * 40, "run-1", path, enabled=True, first=True)
    try:
        with patch.object(cash_flow, "settle_run", books.settle), patch.object(cash_flow, "check_session", books.check):
            record = made.run(entry, book, "a", Budget(60, 2), supervisor=inside, meter=inside.meter,
                              outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1, chunk=2)
    finally:
        book.close()
    assert record.outcome.hands == 2 and made.state == "settled" and made.permits == (1, 2)
    wanted = {"entry": entry, "run_id": "run-1", "trial_id": "cash:a", "table": "T", "funding": FUNDING, "button": 5, "rules": RULES,
              "seeds": seeds, "lineup": LINEUP, "streams": STREAMS, "hero": 0, "plan": PLAN}
    try:
        made.verified_evidence(wanted)
    except BadEvidence as failed:  # the stand-in books answer in their own way: what matters here is the code below
        assert failed.code != "permits_differ"
    for forged in ([True, 2], [1], [2, 1], [1, 1], [1, 2, 3], []):
        kept, made._permits = made._permits, forged
        with pytest.raises(BadEvidence) as raised:
            made.verified_evidence(wanted)
        assert raised.value.code == "permits_differ"
        made._permits = kept
