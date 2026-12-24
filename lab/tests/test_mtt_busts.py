"""D02-03A: knockouts in one hand at one table: places, shared places and odd cents.

Cases from Issue #1, comment 8036523175. Virtual whole cents. The expected
figures are written out here by hand, not computed by the code under test.
Ten players entered: the prize table adds up to ten buy-ins of 2250.
"""

import copy
import itertools

import pytest

from database.mtt_busts import Bust, BustPrizes, bust_prizes

PRIZES = (11000, 6500, 4099, 501, 400)
assert sum(PRIZES) == 22500 == 10 * 2250
BUTTON = 3


def table(*out, alive=((1, 3000), (3, 5000), (4, 2000)), winner=3):
    """Seats: `out` are (seat, chips before) who lose everything; one of the others wins it all."""
    lost = sum(chips for _, chips in out)
    seats = [(seat, chips, 0) for seat, chips in out]
    seats += [(seat, chips, chips + (lost if seat == winner else 0)) for seat, chips in alive]
    assert sum(s[1] for s in seats) == sum(s[2] for s in seats)
    return seats


def paid(found):
    assert found.ok and found.code == "ok" and found.path == ""
    assert found.total_cents == sum(b.prize_cents for b in found.busts)
    return {b.seat: ((b.first_place, b.last_place), b.prize_cents) for b in found.busts}


def refused(found, code, place):
    assert found == BustPrizes(False, code, place)
    assert found.busts == () and found.total_cents is None  # never part of the prizes


# ------------------------------------------------------- the four given cases


def test_different_stacks_take_different_places():
    found = bust_prizes(5, BUTTON, table((2, 1200), (5, 1000)), PRIZES)
    assert paid(found) == {2: ((4, 4), 501), 5: ((5, 5), 400)}
    assert found.busts == (Bust(2, 4, 4, 501), Bust(5, 5, 5, 400)) and found.total_cents == 901


def test_equal_stacks_share_two_places_and_the_odd_cent_goes_left_of_the_button():
    found = bust_prizes(5, BUTTON, table((2, 1000), (5, 1000)), PRIZES)
    assert paid(found) == {2: ((4, 5), 450), 5: ((4, 5), 451)}
    # only the button moves, to seat 5: the two amounts change places
    moved = bust_prizes(5, 5, table((2, 1000), (5, 1000)), PRIZES)
    assert paid(moved) == {2: ((4, 5), 451), 5: ((4, 5), 450)}
    assert found.total_cents == moved.total_cents == 901 == 501 + 400


def test_three_equal_stacks_share_three_places_with_two_odd_cents():
    found = bust_prizes(5, BUTTON, table((0, 1000), (2, 1000), (5, 1000), alive=((1, 3000), (3, 5000))), PRIZES)
    assert paid(found) == {5: ((3, 5), 1667), 0: ((3, 5), 1667), 2: ((3, 5), 1666)}
    assert found.total_cents == 5000 == 4099 + 501 + 400


def test_a_tie_above_a_shorter_stack_and_a_place_that_pays_nothing():
    found = bust_prizes(6, BUTTON, table((0, 200), (2, 200), (5, 100)), PRIZES)
    # seat 5 is the first left of the button but is not in the tied group: it gets no odd cent, and place 6 pays 0
    assert paid(found) == {0: ((4, 5), 451), 2: ((4, 5), 450), 5: ((6, 6), 0)}
    assert found.busts == (Bust(0, 4, 5, 451), Bust(2, 4, 5, 450), Bust(5, 6, 6, 0))
    assert found.total_cents == 901


# ------------------------------------------------------------ further cases


def test_nobody_out():
    seats = [(1, 3000, 2900), (3, 5000, 5100), (4, 2000, 2000)]
    assert bust_prizes(5, BUTTON, seats, PRIZES) == BustPrizes(True, "ok", "", (), 0)


def test_one_player_out():
    found = bust_prizes(5, BUTTON, table((2, 1000)), PRIZES)
    assert paid(found) == {2: ((5, 5), 400)}
    assert paid(bust_prizes(9, BUTTON, table((2, 1000)), PRIZES)) == {2: ((9, 9), 0)}  # out of the money, still listed


def test_survivors_are_paid_nothing_even_when_only_one_is_left():
    # heads-up for the title: the loser is second; the winner's prize is not given here
    found = bust_prizes(2, 0, [(0, 4000, 0), (7, 6000, 10000)], PRIZES)
    assert paid(found) == {0: ((2, 2), 6500)}


def test_empty_seats_are_skipped_when_going_round():
    # seats 4, 5, 6 and 7 are empty; left of the button at 3 the first of the group is seat 8, then 0, then 2
    seats = [(0, 500, 0), (2, 500, 0), (8, 500, 0), (3, 5000, 6500), (1, 3000, 3000)]
    assert paid(bust_prizes(5, BUTTON, seats, (11000, 6500, 4100, 500, 400))) == {
        8: ((3, 5), 1667), 0: ((3, 5), 1667), 2: ((3, 5), 1666)}
    # the button on an empty seat (it stayed where a player went out): the count starts after it all the same
    assert paid(bust_prizes(5, 6, seats, (11000, 6500, 4100, 500, 400))) == {
        8: ((3, 5), 1667), 0: ((3, 5), 1667), 2: ((3, 5), 1666)}
    assert paid(bust_prizes(5, 8, seats, (11000, 6500, 4100, 500, 400))) == {
        0: ((3, 5), 1667), 2: ((3, 5), 1667), 8: ((3, 5), 1666)}


def test_two_tied_groups_each_keep_their_own_odd_cents():
    seats = table((0, 300), (2, 300), (5, 100), (6, 100), alive=((1, 3000), (3, 5000)))
    found = bust_prizes(6, BUTTON, seats, (9000, 5000, 3001, 2000, 1500, 1002))
    # places 3-4: 5001 between seats 0 and 2, the cent to seat 0 (5 and 6 come first but are not in that group)
    # places 5-6: 2502 between seats 5 and 6, no cent left over
    assert paid(found) == {0: ((3, 4), 2501), 2: ((3, 4), 2500), 5: ((5, 6), 1251), 6: ((5, 6), 1251)}
    assert found.total_cents == 3001 + 2000 + 1500 + 1002


def test_nobody_gets_more_than_one_odd_cent():
    seats = table((0, 100), (2, 100), (5, 100), (6, 100), alive=((1, 3000), (3, 5000)))
    found = bust_prizes(6, BUTTON, seats, (9000, 5000, 1001, 1001, 1001, 1000))  # 4003 between four: 1000 and 3 over
    assert paid(found) == {5: ((3, 6), 1001), 6: ((3, 6), 1001), 0: ((3, 6), 1001), 2: ((3, 6), 1000)}


def test_the_order_of_the_input_does_not_matter_and_the_input_is_not_changed():
    seats = table((0, 200), (2, 200), (5, 100))
    expected = bust_prizes(6, BUTTON, seats, PRIZES)
    for shuffled in itertools.permutations(seats):
        given = [list(entry) for entry in shuffled]
        kept = copy.deepcopy(given)
        prizes = list(PRIZES)
        assert bust_prizes(6, BUTTON, given, prizes) == expected
        assert given == kept and prizes == list(PRIZES)


def test_every_button_position_pays_the_same_total_to_the_same_group():
    for button in range(10):
        found = paid(bust_prizes(5, button, table((0, 1000), (2, 1000), (5, 1000), alive=((1, 3000), (3, 5000))),
                                 PRIZES))
        assert sorted(prize for _, prize in found.values()) == [1666, 1667, 1667]
        assert {places for places, _ in found.values()} == {(3, 5)}


# ------------------------------------------------------------------ refusals

GOOD = table((2, 1000), (5, 1000))


def changed(index, entry):
    return [entry if i == index else row for i, row in enumerate(GOOD)]


@pytest.mark.parametrize("remaining, button, seats, prizes, code, place", [
    # duplicates and contradictions
    (5, BUTTON, [*GOOD, (2, 500, 500)], PRIZES, "duplicate_seat", "seats[5].seat"),
    (4, BUTTON, GOOD, PRIZES, "players_exceed_remaining", "remaining"),  # five dealt in, four said to be left
    (5, BUTTON, changed(2, (1, 3000, 2999)), PRIZES, "chips_not_conserved", "seats"),
    (5, BUTTON, changed(2, (1, 3000, 3001)), PRIZES, "chips_not_conserved", "seats"),
    (5, BUTTON, GOOD[:1], PRIZES, "too_few_players", "seats"),
    (5, BUTTON, [], PRIZES, "too_few_players", "seats"),
    # negative values
    (-1, BUTTON, GOOD, PRIZES, "bad_remaining", "remaining"),
    (0, BUTTON, GOOD, PRIZES, "bad_remaining", "remaining"),
    (5, -1, GOOD, PRIZES, "bad_button", "button"),
    (5, BUTTON, changed(0, (-2, 1000, 0)), PRIZES, "bad_seats", "seats[0].seat"),
    (5, BUTTON, changed(0, (2, -1000, 0)), PRIZES, "bad_seats", "seats[0].before"),
    (5, BUTTON, changed(0, (2, 0, 0)), PRIZES, "bad_seats", "seats[0].before"),
    (5, BUTTON, changed(0, (2, 1000, -1)), PRIZES, "bad_seats", "seats[0].after"),
    (5, BUTTON, GOOD, (11000, 6500, 4099, -501, 400), "bad_prizes", "prizes[3]"),
    # booleans and floats passing for whole numbers
    (True, BUTTON, GOOD, PRIZES, "bad_remaining", "remaining"),
    (5.0, BUTTON, GOOD, PRIZES, "bad_remaining", "remaining"),
    (5, True, GOOD, PRIZES, "bad_button", "button"),
    (5, 3.0, GOOD, PRIZES, "bad_button", "button"),
    (5, BUTTON, changed(2, (True, 3000, 3000)), PRIZES, "bad_seats", "seats[2].seat"),
    (5, BUTTON, changed(0, (2, 1000.0, 0)), PRIZES, "bad_seats", "seats[0].before"),
    (5, BUTTON, changed(0, (2, 1000, False)), PRIZES, "bad_seats", "seats[0].after"),
    (5, BUTTON, changed(0, (2, 1000, 0.0)), PRIZES, "bad_seats", "seats[0].after"),
    (5, BUTTON, GOOD, (11000, 6500, 4099, 501.0, 400), "bad_prizes", "prizes[3]"),
    (5, BUTTON, GOOD, (11000, 6500, 4099, 501, True), "bad_prizes", "prizes[4]"),
    (5, BUTTON, GOOD, (11000, "6500"), "bad_prizes", "prizes[1]"),
    # shapes
    (None, BUTTON, GOOD, PRIZES, "bad_remaining", "remaining"),
    (5, None, GOOD, PRIZES, "bad_button", "button"),
    (5, BUTTON, None, PRIZES, "bad_seats", "seats"),
    (5, BUTTON, {2: (1000, 0)}, PRIZES, "bad_seats", "seats"),
    (5, BUTTON, changed(1, (5, 1000)), PRIZES, "bad_seats", "seats[1]"),
    (5, BUTTON, changed(1, (5, 1000, 0, 0)), PRIZES, "bad_seats", "seats[1]"),
    (5, BUTTON, changed(1, None), PRIZES, "bad_seats", "seats[1]"),
    (5, BUTTON, changed(1, "510"), PRIZES, "bad_seats", "seats[1]"),
    (5, BUTTON, GOOD, None, "bad_prizes", "prizes"),
    (5, BUTTON, GOOD, 22500, "bad_prizes", "prizes"),
])
def test_input_that_is_not_acceptable_is_refused_whole(remaining, button, seats, prizes, code, place):
    refused(bust_prizes(remaining, button, seats, prizes), code, place)


def test_the_first_fault_found_is_the_one_reported():
    refused(bust_prizes(0, -1, None, None), "bad_remaining", "remaining")
    refused(bust_prizes(5, BUTTON, [(2, 1000, 0), (2, -1, 0)], PRIZES), "bad_seats", "seats[1].before")


def test_an_empty_prize_table_pays_nobody_but_still_places_them():
    assert paid(bust_prizes(5, BUTTON, GOOD, ())) == {2: ((4, 5), 0), 5: ((4, 5), 0)}


def test_everyone_dealt_in_cannot_go_out_while_chips_are_conserved():
    refused(bust_prizes(5, BUTTON, [(2, 1000, 0), (5, 1000, 0)], PRIZES), "chips_not_conserved", "seats")


def test_large_amounts_stay_exact():
    big = 2**63 - 1
    found = bust_prizes(3, 0, [(0, 5, 0), (1, 5, 0), (2, 7, 17)], (big, big, big))
    assert paid(found) == {1: ((2, 3), big), 0: ((2, 3), big)} and found.total_cents == 2 * big
