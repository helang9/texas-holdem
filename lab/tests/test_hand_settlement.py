"""D02-02D: settlement of a recorded hand recomputed without the engine.

Cases from Issue #1, comment 7978116287. Amounts are virtual cents, blinds
100/200, no ante, rake 500 basis points, cap 600 unless stated. Expected
values are written by hand.
"""

import copy
import inspect
from random import Random

import pytest

from database import hand_settlement
from database.hand_record import Verdict, record_hand, verify
from database.hand_settlement import (
    Layer,
    Settlement,
    check_record,
    compare,
    settle_record,
)
from engine.game_engine import Hand, Rules

from .test_hand_record import RULES
from .test_hand_store import hand1, hand2

OK = Verdict(True)


def played(stacks, button, seed, moves, rules=RULES, hand_no=1):
    hand = Hand(list(stacks), button, seed, rules)
    for move in moves:
        hand.act(*move)
    return record_hand(hand, "T", hand_no)


def stripped(record):
    """The same record without the results: the recomputation must not need them."""
    r = copy.deepcopy(record)
    del r["seats"], r["rake"], r["board"]
    return r


def both(record):
    """Settle with and without the result fields present; they must agree."""
    before = copy.deepcopy(record)
    full, blind = settle_record(record), settle_record(stripped(record))
    assert full == blind == settle_record(record) and record == before
    return full


THREE = {"stacks": (203, 209, 209), "button": 0, "seed": 42,
             "moves": [(0, "raise_to", 203), (1, "raise_to", 209), (2, "call")]}


def test_fixed_hand_one_flop_bet_and_fold():
    s = both(hand1())
    assert s == Settlement(
        hand_no=1, saw_flop=True, cards_on_board=3, folded=(0,),
        contributed=(200, 1000), refunded=(0, 800), won=(0, 380), rake=20,
        layers=(Layer(400, 20, (1,), (1,)),), expected_after_cents=(800, 1180))
    assert check_record(hand1()) == OK


def test_fixed_hand_two_fold_before_the_flop():
    s = both(hand2())
    assert s == Settlement(
        hand_no=2, saw_flop=False, cards_on_board=0, folded=(1,),
        contributed=(200, 100), refunded=(100, 0), won=(200, 0), rake=0,
        layers=(Layer(200, 0, (0,), (0,)),), expected_after_cents=(900, 1080))
    assert check_record(hand2()) == OK


def test_three_seats_main_and_side_pot_share_one_cap():
    record = played(**THREE)
    s = both(record)
    assert (s.contributed, s.refunded, s.won, s.rake) == ((203, 209, 209), (0, 0, 0), (579, 0, 11), 31)
    assert s.layers == (Layer(609, 30, (0, 1, 2), (0,)), Layer(12, 1, (1, 2), (2,)))
    assert s.expected_after_cents == (579, 0, 11) and (s.saw_flop, s.cards_on_board) == (True, 5)
    assert 579 + 0 + 11 + 31 == 621 and check_record(record) == OK


def test_three_seats_cap_reached_in_the_main_pot():
    record = played(**THREE, rules=Rules(100, 200, 0, 500, 30))
    s = both(record)
    assert s.layers == (Layer(609, 30, (0, 1, 2), (0,)), Layer(12, 0, (1, 2), (2,)))
    assert (s.won, s.rake, s.expected_after_cents) == ((579, 0, 12), 30, (579, 0, 12))
    assert check_record(record) == OK


@pytest.mark.parametrize(("button", "after"), [(0, (104, 105)), (1, (105, 104))])
def test_split_pot_odd_chip_goes_left_of_the_button(button, after):
    record = played((110, 110), button, 65, [(button, "call")])
    s = both(record)
    assert s.contributed == (110, 110) and s.refunded == (0, 0) and s.rake == 11
    left = 1 - button
    assert s.layers == (Layer(220, 11, (0, 1), (left, button)),)
    assert s.expected_after_cents == after and sum(after) + 11 == 220
    assert check_record(record) == OK


def test_blinds_only_all_in_runs_to_the_river():
    record = played((100, 200), 0, 9, [])
    assert record["actions"] == []
    s = both(record)
    assert s == Settlement(
        hand_no=1, saw_flop=True, cards_on_board=5, folded=(),
        contributed=(100, 200), refunded=(0, 100), won=(0, 190), rake=10,
        layers=(Layer(200, 10, (0, 1), (1,)),), expected_after_cents=(0, 290))
    assert check_record(record) == OK


def test_same_result_is_not_counted_as_two_pieces_of_evidence():
    record = played(**THREE)
    forged = copy.deepcopy(record)
    for seat, (won, after) in enumerate(((578, 578), (0, 0), (12, 12))):
        forged["seats"][seat].update(won=won, stack_after=after)
    # the forgery balances: total, rake and every seat's own sum
    assert sum(r["stack_after"] for r in forged["seats"]) + forged["rake"] == 621
    for row, start in zip(forged["seats"], forged["stacks"]):
        assert start - row["contributed"] + row["refunded"] + row["won"] == row["stack_after"]
    before = copy.deepcopy(forged)
    s = settle_record(forged)
    assert s.expected_after_cents == (579, 0, 11) and s.won == (579, 0, 11) and s == settle_record(record)
    for _ in range(2):
        assert compare(forged, s) == Verdict(False, "settlement_mismatch", "hand[1].seats[0].won")
        assert check_record(forged) == Verdict(False, "settlement_mismatch", "hand[1].seats[0].won")
    assert forged == before
    # with seat 0 put right, the next difference is seat 2
    forged["seats"][0].update(won=579, stack_after=579)
    assert check_record(forged) == Verdict(False, "settlement_mismatch", "hand[1].seats[2].won")
    forged["seats"][2].update(won=11)
    assert check_record(forged) == Verdict(False, "settlement_mismatch", "hand[1].seats[2].stack_after")


def test_each_result_field_is_located():
    record = hand1()  # seat 1: put in 1000, 800 back, won 380, rake 20
    for path, edit in (
        ("seats[1].refunded", lambda r: r["seats"][1].update(refunded=799)),
        ("seats[1].refunded", lambda r: r["seats"][1].update(refunded=780, won=400)),
        ("seats[0].contributed", lambda r: r["seats"][0].update(contributed=199)),
        ("seats[1].won", lambda r: r["seats"][1].update(won=381)),
        ("seats[1].stack_after", lambda r: r["seats"][1].update(stack_after=1181)),
        ("seats[1].won", lambda r: r["seats"][1].update(won=True)),
        ("rake", lambda r: r.update(rake=19)),
        ("rake", lambda r: r.update(rake=0)),
        ("rake", lambda r: r.update(rake=20.0)),
        ("board", lambda r: r["board"].pop()),
        ("seats", lambda r: r["seats"].pop()),
    ):
        r = copy.deepcopy(record)
        edit(r)
        assert check_record(r) == Verdict(False, "settlement_mismatch", "hand[1]." + path), path
    other = hand2()
    assert compare(other, settle_record(record)) == Verdict(False, "other_hand", "hand[1]")


def test_refund_only_and_rake_only_changes_in_the_three_seat_hand():
    record = played(**THREE)
    r = copy.deepcopy(record)
    r["seats"][2].update(refunded=6, won=5)  # seat 2's side-pot winnings booked as a refund
    assert check_record(r) == Verdict(False, "settlement_mismatch", "hand[1].seats[2].refunded")
    r = copy.deepcopy(record)
    r["rake"] = 30
    assert check_record(r) == Verdict(False, "settlement_mismatch", "hand[1].rake")


def test_no_rake_without_a_flop_even_with_a_large_pot():
    record = played((5000, 5000, 5000), 0, 7, [(0, "raise_to", 5000), (1, "fold"), (2, "fold")])
    s = both(record)
    assert (s.saw_flop, s.rake, s.refunded, s.won) == (False, 0, (4800, 0, 0), (500, 0, 0))
    assert s.expected_after_cents == (5300, 4900, 4800)


def test_folded_chips_stay_in_the_layer_they_reached():
    # seat 0 is all in for 300; seats 1 and 2 go on, seat 2 folds on the flop
    record = played((300, 2000, 2000), 0, 3, [
        (0, "raise_to", 300), (1, "raise_to", 800), (2, "call"), (1, "raise_to", 500), (2, "fold")])
    s = both(record)
    assert s.contributed == (300, 1300, 800) and s.folded == (2,) and s.refunded == (0, 500, 0)
    assert [(layer.gross, layer.eligible) for layer in s.layers] == [(900, (0, 1)), (1000, (1,))]
    assert s.layers[0].rake == 45 and s.layers[1].rake == 95 - 45 and s.rake == 95
    assert s.layers[1].winners == (1,) and s.cards_on_board == 5
    assert sum(s.expected_after_cents) + s.rake == 4300 and check_record(record) == OK


def test_recomputation_does_not_reach_for_the_engine_or_the_results():
    source = inspect.getsource(hand_settlement)
    code = source.split('"""', 2)[2]
    for name in ("engine", "side_pot", "cash_ledger", "game_engine", "hand_evaluator", "import Hand"):
        assert name not in code, name
    body = inspect.getsource(settle_record)
    for key in ('"seats"', '"rake"]', '"board"', "stack_after", '"won"', '"refunded"'):
        assert key not in body, key


def test_agrees_with_the_engine_on_randomly_played_hands():
    """A cross-check, not an expectation: any disagreement is a finding for one of the two."""
    rng = Random(4242)
    showdowns = splits = side = 0
    for seed in range(600):
        n = rng.randint(2, 7)
        rules = Rules(100, 200, rng.choice((0, 25)), 500, rng.choice((30, 600)))
        hand = Hand([rng.choice((150, 320, 1000, 5000)) for _ in range(n)], rng.randrange(n), seed, rules)
        while hand.actor is not None:
            menu = hand.legal()
            choice = rng.random()
            if menu.minimum is not None and choice < 0.3:
                hand.act(hand.actor, "raise_to", rng.choice((menu.minimum, menu.maximum)))
            elif choice < 0.38:
                hand.act(hand.actor, "fold")
            else:
                hand.act(hand.actor, "call" if menu.call else "check")
        record = record_hand(hand, "fuzz", seed + 1)
        assert verify(record).ok
        s = settle_record(stripped(record))
        assert compare(record, s) == OK, seed
        showdowns += len(s.folded) < n - 1
        splits += any(len(layer.winners) > 1 for layer in s.layers)
        side += len(s.layers) > 1
    assert showdowns > 150 and splits > 3 and side > 50


# ------------------------------------------ first review (7979538368)


def seat_error(record, seat):
    before = copy.deepcopy(record)
    expected = Verdict(False, "settlement_mismatch", f"hand[1].seats[{seat}].seat")
    settlement = settle_record(stripped(record))
    for _ in range(2):
        assert compare(record, settlement) == expected and check_record(record) == expected
    assert record == before


@pytest.mark.parametrize(("button", "after"), [(0, (104, 105)), (1, (105, 104))])
def test_p2_rows_must_name_their_own_seat(button, after):
    record = played((110, 110), button, 65, [(button, "call")])
    assert check_record(record) == OK
    swapped = copy.deepcopy(record)
    swapped["seats"][0]["seat"], swapped["seats"][1]["seat"] = 1, 0
    # read by position it still says `after`; keyed by the declared seat it says the reverse
    assert tuple(r["stack_after"] for r in swapped["seats"]) == after
    assert {r["seat"]: r["stack_after"] for r in swapped["seats"]} == {1: after[0], 0: after[1]}
    assert settle_record(swapped).expected_after_cents == after  # the recomputation never read them
    seat_error(swapped, 0)

    for seat, value in ((1, 0), (1, 2), (0, False), (0, None), (0, "0"), (0, 0.0), (1, True)):
        r = copy.deepcopy(record)
        r["seats"][seat]["seat"] = value
        seat_error(r, seat)
    r = copy.deepcopy(record)
    del r["seats"][1]["seat"]
    seat_error(r, 1)
    r = copy.deepcopy(record)
    r["seats"][0] = None
    seat_error(r, 0)
    assert check_record(record) == OK


def test_p2_seat_is_checked_before_the_amounts_of_that_row():
    record = played(**THREE)
    r = copy.deepcopy(record)
    r["seats"][1]["seat"] = 2
    r["seats"][1]["won"] = 5
    r["seats"][0]["stack_after"] = 578  # an earlier row's amount still comes first
    assert check_record(r) == Verdict(False, "settlement_mismatch", "hand[1].seats[0].stack_after")
    r["seats"][0]["stack_after"] = 579
    seat_error(r, 1)


@pytest.mark.parametrize(("button", "after"),
                         [(0, (104, 105, 105)), (1, (105, 104, 105)), (2, (105, 105, 104))])
def test_three_way_split_with_two_odd_chips(button, after):
    record = played((110, 110, 110), button, 334, [(button, "call"), ((button + 1) % 3, "call")])
    s = both(record)
    assert s.rake == 16 and s.layers[0].gross == 330 and len(s.layers[0].winners) == 3
    assert (330 - 16) % 3 == 2 and s.expected_after_cents == after and check_record(record) == OK
