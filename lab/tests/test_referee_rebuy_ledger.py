"""D02-04J: a run dealt through rebuys is played again from the funding before anything is written or booked.

Cases of Issue #1, comment 8126962273, step 2. Table T, six seats, each with a
bankroll of 500000 and a buy-in of 20000 virtual cents, blinds 100/200, no
ante, rake 500 basis points capped at 600, button 5 then 0, seeds 60 and 61.
Seat 0 raises all in and everyone calls, twice. The referee is the scripted
one of test_referee_deal.py; nothing here needs a store.
"""

import copy
from dataclasses import replace

import pytest

from database.referee_deal import deal_session
from database.referee_rebuy_deal import Rebuy, deal_rebuy_session
from database.referee_rebuy_ledger import (
    Settled,
    _run_error,
    advance_rebuy_session,
    resume_rebuy_checked,
    settle_rebuy_session,
)
from database.referee_resume import Step

from .test_referee_deal import Referee
from .test_referee_record import RULES

PRESSURE = [(0, "raise_to", 20000)] + [(s, "call") for s in (1, 2, 3, 4, 5)]
SCRIPT = {1: [(s, "call") for s in (2, 3, 4, 5)] + PRESSURE, 2: [(s, "call") for s in (3, 4, 5)] + PRESSURE}
FUNDING = ((500000, 20000),) * 6
NET = (-40000, 79400, -40000, -40000, 79400, -40000)


def dealt_of(funding=FUNDING, seeds=(60, 61), button=5, script=SCRIPT):
    referee = Referee(script)
    return deal_rebuy_session("T", funding, button, RULES, seeds, referee), referee


def with_bank(seat, cents):
    return tuple((cents, 20000) if s == seat else pair for s, pair in enumerate(FUNDING))


RUN, _ = dealt_of()


class NoStore:
    """Fails the test if anything at all is asked of it."""

    def __getattr__(self, name):
        raise AssertionError(f"touched: {name}")


def test_six_seats_five_buy_in_again_and_the_two_winners_hold_the_table():
    assert (RUN.status, len(RUN.hands)) == ("complete", 2)
    assert RUN.rebuys == tuple(Rebuy(2, seat, 20000, 480000, 460000) for seat in (0, 2, 3, 4, 5))
    assert RUN.table_cents == (0, 99400, 0, 0, 119400, 0) and RUN.rake_cents == 1200
    assert sum(RUN.bank_cents) == 2780000 and sum(RUN.table_cents) == 218800
    net = tuple(a + t - 500000 for a, t in zip(RUN.bank_cents, RUN.table_cents, strict=True))
    assert net == NET and sum(net) == -1200
    assert _run_error(RUN, FUNDING) is None


def test_two_runs_dealt_apart_from_the_same_plan_are_the_same_hand_for_hand():
    other, referee = dealt_of()
    assert other == RUN and other.hands == RUN.hands and other.rebuys == RUN.rebuys
    assert [c[4] for c in referee.calls] == [60, 61]
    for a, b in zip(RUN.hands, other.hands, strict=True):
        assert a["report"] == b["report"]
        assert [x - y for x, y in zip(a["report"]["stacks"], b["report"]["stacks"], strict=True)] == [0] * 6


def test_seat_five_one_cent_short_is_refused_before_the_second_hand_and_exactly_enough_completes():
    short, referee = dealt_of(with_bank(5, 39999))
    assert (short.status, short.code, short.hand_no, short.seat, short.hands) == ("rejected", "rebuy_unaffordable", 2, 5, ())
    assert len(referee.calls) == 1
    enough, _ = dealt_of(with_bank(5, 40000))
    assert enough.status == "complete" and enough.bank_cents[5] == 0 and _run_error(enough, with_bank(5, 40000)) is None
    assert _run_error(short, with_bank(5, 39999)) == ("batch_rejected", 2)
    assert _run_error(enough, with_bank(5, 39999)) == ("run_differs", 2)  # this money does not reach a second hand


def _hand_two(**changes):
    return (RUN.hands[0], {**RUN.hands[1], **changes})


def _less(rebuy):
    return replace(rebuy, amount_cents=rebuy.amount_cents - 1, bank_after_cents=rebuy.bank_after_cents + 1)


OTHER, _ = dealt_of(seeds=(60, 62))
NOT_THIS_RUN = [
    ("a rebuy left out", replace(RUN, rebuys=RUN.rebuys[1:]), "run_differs", None),
    ("a rebuy a cent less", replace(RUN, rebuys=(_less(RUN.rebuys[0]), *RUN.rebuys[1:])), "run_differs", None),
    ("a rebuy for another seat", replace(RUN, rebuys=(replace(RUN.rebuys[0], seat=1), *RUN.rebuys[1:])), "run_differs", None),
    ("a rebuy too many", replace(RUN, rebuys=(*RUN.rebuys, Rebuy(2, 1, 20000, 480000, 460000))), "run_differs", None),
    ("a cent more away", replace(RUN, bank_cents=(460001, *RUN.bank_cents[1:])), "run_differs", None),
    ("a cent more at the table", replace(RUN, table_cents=(1, *RUN.table_cents[1:])), "run_differs", None),
    ("a cent less rake", replace(RUN, rake_cents=1199), "run_differs", None),
    ("cut to the first hand", replace(RUN, hands=RUN.hands[:1]), "run_differs", None),
    ("the second hand alone", replace(RUN, hands=RUN.hands[1:]), "run_differs", 1),
    ("the hands the other way round", replace(RUN, hands=RUN.hands[::-1]), "run_differs", 1),
    ("the second hand not bought into", replace(RUN, hands=_hand_two(stacks=[0, 119400, 0, 0, 0, 0])), "run_differs", 2),
    ("the second hand on another button", replace(RUN, hands=_hand_two(button=1)), "run_differs", 2),
    ("the second hand at another table", replace(RUN, hands=_hand_two(table="U")), "run_differs", 2),
    ("the second hand under another seed", replace(RUN, hands=_hand_two(seed=62)), None, 2),
    ("the second hand of another run", replace(RUN, hands=(RUN.hands[0], OTHER.hands[1])), "run_differs", None),
    ("no hands", replace(RUN, hands=()), "batch_empty", None),
    ("a refused run that carries hands", replace(RUN, status="rejected", code="deal_failed", hand_no=2), "batch_rejected", 2),
    ("hands in a list", replace(RUN, hands=list(RUN.hands)), "bad_type", None),
    ("a hand that is not a dict", replace(RUN, hands=(RUN.hands[0], "hand")), "bad_type", 2),
    ("a hand with a key more", replace(RUN, hands=_hand_two(bank=1)), "bad_type", 2),
    ("a plain run", deal_session("T", [20000] * 6, 5, RULES, (60,), Referee(SCRIPT)), "bad_type", None),
    ("nothing", None, "bad_type", None),
    # review 8127794620: figures that compare equal to the right ones and are not whole numbers of their own type
    ("a rebuy's seat as False", replace(RUN, rebuys=(replace(RUN.rebuys[0], seat=False), *RUN.rebuys[1:])), "bad_type", None),
    ("a rebuy's amount as a float", replace(RUN, rebuys=(replace(RUN.rebuys[0], amount_cents=20000.0), *RUN.rebuys[1:])), "bad_type", None),
    ("a rebuy's hand as a float", replace(RUN, rebuys=(replace(RUN.rebuys[0], hand_no=2.0), *RUN.rebuys[1:])), "bad_type", None),
    ("a rebuy as a plain tuple", replace(RUN, rebuys=((2, 0, 20000, 480000, 460000), *RUN.rebuys[1:])), "bad_type", None),
    ("rebuys in a list", replace(RUN, rebuys=list(RUN.rebuys)), "bad_type", None),
    ("the rake as a float", replace(RUN, rake_cents=1200.0), "bad_type", None),
    ("the rake as nothing", replace(RUN, rake_cents=None), "bad_type", None),
    ("the first seat's chips as False", replace(RUN, table_cents=(False, *RUN.table_cents[1:])), "bad_type", None),
    ("the chips in a list", replace(RUN, table_cents=list(RUN.table_cents)), "bad_type", None),
    ("a balance as a float", replace(RUN, bank_cents=(460000.0, *RUN.bank_cents[1:])), "bad_type", None),
    ("the balances as nothing", replace(RUN, bank_cents=None), "bad_type", None),
    ("the first hand's stacks as nothing", replace(RUN, hands=({**RUN.hands[0], "stacks": None}, RUN.hands[1])), "bad_type", 1),
    ("the first hand's stacks in a tuple", replace(RUN, hands=({**RUN.hands[0], "stacks": (20000,) * 6}, RUN.hands[1])), "bad_type", 1),
    ("a stack as a float", replace(RUN, hands=_hand_two(stacks=[20000.0, 119400, 20000, 20000, 20000, 20000])), "bad_type", 2),
    ("a hand number as True", replace(RUN, hands=({**RUN.hands[0], "hand_no": True}, RUN.hands[1])), "bad_type", 1),
    ("a button as a float", replace(RUN, hands=_hand_two(button=0.0)), "bad_type", 2),
    ("rules as a dict", replace(RUN, hands=_hand_two(rules={"sb": 100, "bb": 200, "ante": 0, "rake_bps": 500, "cap": 600})), "bad_type", 2),
    ("a table that is not text", replace(RUN, hands=({**RUN.hands[0], "table": 7}, RUN.hands[1])), "bad_type", 1),
    ("a status that is not text", replace(RUN, status=True), "bad_type", None),
]
WRONG = pytest.mark.parametrize("dealt, code, number", [case[1:] for case in NOT_THIS_RUN], ids=[case[0] for case in NOT_THIS_RUN])


@WRONG
def test_a_run_that_does_not_play_again_as_given_is_named(dealt, code, number):
    found = _run_error(dealt, FUNDING)
    assert found is not None and found[1] == number and (code is None or found[0] == code)


@WRONG
def test_such_a_run_reaches_no_store_and_no_ledger_through_any_entry(dealt, code, number):
    given = copy.deepcopy(dealt)
    step = advance_rebuy_session(dealt, FUNDING, NoStore(), "S")
    assert (step.status, step.hand_no, step.submitted) == ("rejected", number, False) and type(step) is Step
    booked = resume_rebuy_checked(dealt, NoStore(), FUNDING, NoStore(), NoStore(), NoStore())
    settled = settle_rebuy_session(dealt, NoStore(), FUNDING, NoStore(), NoStore(), NoStore())
    for found in (booked, settled):
        if found.code != "checks_unavailable":  # in a copy that holds the cash-game chain
            assert (found.ok, found.code, found.path, found.hand_no) == (False, step.code, "batch", number)
        assert not found.ok and found.scores == () and found.rake_cents is None
    assert dealt == given and type(settled) is Settled


def test_the_other_run_is_a_run_of_its_own_and_gives_other_winners():
    assert _run_error(OTHER, FUNDING) is None and OTHER.hands[0] == RUN.hands[0]
    net = tuple(a + t - 500000 for a, t in zip(OTHER.bank_cents, OTHER.table_cents, strict=True))
    assert (net[0], net[4], OTHER.rake_cents) == (79400, -40000, 1200)


@pytest.mark.parametrize("funding", [None, FUNDING[:5], (*FUNDING, (500000, 20000)), with_bank(0, 19999),
                                     tuple((500000, 20001) if s == 2 else pair for s, pair in enumerate(FUNDING)),
                                     with_bank(1, 500001)],
                         ids=["none", "a seat short", "a seat more", "bank under buy-in", "another buy-in", "a cent more"])
def test_funding_that_is_not_what_the_run_was_dealt_from_is_refused(funding):
    found = _run_error(RUN, funding)
    assert found is not None and found[0] in ("bad_funding", "bad_type", "run_differs")
    assert advance_rebuy_session(RUN, funding, NoStore(), "S").status == "rejected"


def test_funding_in_lists_is_the_funding_in_tuples():
    for funding in (list(FUNDING), [list(pair) for pair in FUNDING], tuple(list(pair) for pair in FUNDING)):
        assert _run_error(RUN, funding) is None
        assert dealt_of(funding)[0] == RUN


def test_a_refusal_shows_no_seed_no_card_and_no_amount():
    for found in (advance_rebuy_session(replace(RUN, rake_cents=1199), FUNDING, NoStore(), "S"),
                  settle_rebuy_session(replace(RUN, rake_cents=1199), NoStore(), FUNDING, NoStore(), NoStore(), NoStore())):
        text = repr(found)
        assert "60" not in text and "20000" not in text and "119" not in text
