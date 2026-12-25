"""D02-03H: the PRIZE events of a tournament's last hand, the winner's included, checked before booking.

Cases from Issue #1, comment 8058609700, on the synthetic table of comment
7927358466. Every account has 7500 left after its entry and its next
sequence number is 2. Virtual whole cents; expected figures are written out
by hand, not computed by the code under test.
"""

import copy
import itertools

import pytest

from database.mtt_final_hand import FinalCheck, check_final_hand
from database.mtt_ledger import Event, prize_event, stop_event
from database.mtt_prize_check import CheckedPrize, PrizeCheck, SeatBinding, check_prizes

from .test_mtt_prize_check import bound, prize

PRIZES = (11000, 6500, 4099, 501, 400)
TWO = [(3, 60000, 100000), (5, 40000, 0)]  # N = 2
TWO_EVENTS = [prize(3, 1, 11000), prize(5, 2, 6500)]
TWO_PASSED = (CheckedPrize(3, "P3", 1, 1, 11000, 18500), CheckedPrize(5, "P5", 2, 2, 6500, 14000))
THREE = [(3, 98000, 100000), (2, 1000, 0), (5, 1000, 0)]  # N = 3: seats 2 and 5 share places 2-3
THREE_EVENTS = [prize(3, 1, 11000), prize(2, 2, 5299), prize(5, 2, 5300)]
THREE_PASSED = (CheckedPrize(3, "P3", 1, 1, 11000, 18500), CheckedPrize(2, "P2", 2, 3, 5299, 12799),
                CheckedPrize(5, "P5", 2, 3, 5300, 12800))


def final(seats, events, remaining=None, button=3, prizes=PRIZES, bindings=None):
    bindings = bound(seats) if bindings is None else bindings
    remaining = len(seats) if remaining is None else remaining
    kept = copy.deepcopy((seats, events, bindings, prizes))
    found = check_final_hand(remaining, button, seats, prizes, bindings, events)
    assert (seats, events, bindings, prizes) == kept  # the input is not changed
    return found


def refused(found, code, place):
    assert found == FinalCheck(False, code, place)
    assert found.prizes == () and found.total_cents is None


# -------------------------------------------------------------- acceptance


def test_heads_up_the_winner_and_the_runner_up():
    found = final(TWO, TWO_EVENTS)
    assert found == FinalCheck(True, "ok", "", TWO_PASSED, 17500)
    assert [p.bank_after_cents for p in found.prizes] == [18500, 14000]


def test_only_the_runner_up_is_not_the_last_hand_paid():
    refused(final(TWO, TWO_EVENTS[1:]), "prize_missing", "winner[seat=3]")


def test_the_older_entry_keeps_its_agreement():
    # the knockouts alone pass it; with the winner's event it refuses, as it always did
    assert check_prizes(2, 3, TWO, PRIZES, bound(TWO), TWO_EVENTS[1:]) == PrizeCheck(
        True, "ok", "", (CheckedPrize(5, "P5", 2, 2, 6500, 14000),))
    assert check_prizes(2, 3, TWO, PRIZES, bound(TWO), TWO_EVENTS) == PrizeCheck(
        False, "survivor_event", "seats[seat=3]")


def test_three_left_two_out_together_share_second_and_third():
    found = final(THREE, THREE_EVENTS)
    assert found == FinalCheck(True, "ok", "", THREE_PASSED, 21599)
    assert 6500 + 4099 == 10599 == 5299 + 5300 and 11000 + 10599 == 21599
    assert 21599 + 501 + 400 == 22500 == sum(PRIZES)  # with what fourth and fifth were paid before


def test_the_button_at_five_moves_only_the_odd_cent():
    events = [prize(3, 1, 11000), prize(2, 2, 5300), prize(5, 2, 5299)]
    found = final(THREE, events, button=5)
    assert found.ok and found.total_cents == 21599
    assert [(p.seat, p.prize_cents, p.bank_after_cents) for p in found.prizes] == [
        (3, 11000, 18500), (2, 5300, 12800), (5, 5299, 12799)]
    refused(final(THREE, THREE_EVENTS, button=5), "wrong_posting", "busts[seat=2].postings[0].amount_cents")


def test_unequal_stacks_take_second_and_third_apart():
    seats = [(3, 97000, 100000), (2, 2000, 0), (5, 1000, 0)]
    found = final(seats, [prize(3, 1, 11000), prize(2, 2, 6500), prize(5, 3, 4099)])
    assert [(p.seat, p.first_place, p.last_place, p.prize_cents) for p in found.prizes] == [
        (3, 1, 1, 11000), (2, 2, 2, 6500), (5, 3, 3, 4099)]
    assert found.total_cents == 21599


def test_a_table_with_the_first_prize_only():
    events = [prize(3, 1, 11000), prize(5, 2, 0)]
    found = final(TWO, events, prizes=(11000,))
    assert found == FinalCheck(True, "ok", "", (CheckedPrize(3, "P3", 1, 1, 11000, 18500),
                                               CheckedPrize(5, "P5", 2, 2, 0, 7500)), 11000)
    assert events[1].postings == ()  # an event with no posting, and the bankroll stays at 7500
    refused(final(TWO, events[:1], prizes=(11000,)), "prize_missing", "busts[seat=5]")
    refused(final(TWO, TWO_EVENTS, prizes=(11000,)), "wrong_posting", "busts[seat=5].postings")


def test_no_prizes_at_all_still_wants_every_event():
    events = [prize(3, 1, 0), prize(5, 2, 0)]
    assert final(TWO, events, prizes=()).total_cents == 0
    refused(final(TWO, events[1:], prizes=()), "prize_missing", "winner[seat=3]")


def test_only_places_one_to_n_are_added_up():
    assert final(TWO, TWO_EVENTS, prizes=(11000, 6500, 4099, 501, 400, 77)).total_cents == 17500


def test_a_player_in_a_later_tournament_of_its_own():
    bindings = bound(TWO, s5={"unit_index": 2, "next_seq": 4, "bank_cents": 3000})
    events = [TWO_EVENTS[0], prize_event("P5", 4, 2, 2, 6500, 9500)]
    assert final(TWO, events, bindings=bindings).prizes[1] == CheckedPrize(5, "P5", 2, 2, 6500, 9500)
    refused(final(TWO, TWO_EVENTS, bindings=bindings), "wrong_unit", "busts[seat=5].unit_index")


# ---------------------------------------------------------------- refusals


def test_one_left_at_this_table_but_players_elsewhere():
    refused(final(TWO, TWO_EVENTS, remaining=3), "players_elsewhere", "remaining")
    refused(final(THREE, THREE_EVENTS, remaining=10), "players_elsewhere", "remaining")


def test_two_seats_still_with_chips():
    seats = [(3, 98000, 99000), (2, 1000, 1000), (5, 1000, 0)]
    refused(final(seats, THREE_EVENTS), "several_left", "seats")
    refused(final([(3, 60000, 70000), (5, 40000, 30000)], TWO_EVENTS), "several_left", "seats")


def test_the_winner_is_who_has_the_chips_not_who_the_events_say():
    swapped = [prize(5, 1, 11000), prize(3, 2, 6500)]  # the events name seat 5 the winner
    refused(final(TWO, swapped), "wrong_place", "winner[seat=3].place")


def test_the_winners_event_twice():
    refused(final(TWO, [*TWO_EVENTS, TWO_EVENTS[0]]), "duplicate_event", "winner[seat=3]")
    refused(final(TWO, [*TWO_EVENTS, prize(3, 1, 1)]), "duplicate_event", "winner[seat=3]")
    refused(final(TWO, [*TWO_EVENTS, TWO_EVENTS[1]]), "duplicate_event", "busts[seat=5]")


def test_first_and_second_prize_exchanged_with_the_balances_to_match():
    events = [prize(3, 1, 6500), prize(5, 2, 11000)]  # each consistent in itself: 14000 and 18500
    assert [e.bank_after_cents for e in events] == [14000, 18500]
    refused(final(TWO, events), "wrong_posting", "winner[seat=3].postings[0].amount_cents")


def test_the_odd_cent_at_the_wrong_seat():
    events = [prize(3, 1, 11000), prize(2, 2, 5300), prize(5, 2, 5299)]
    refused(final(THREE, events), "wrong_posting", "busts[seat=2].postings[0].amount_cents")


def test_a_shared_range_is_named_by_its_first_place():
    events = [prize(3, 1, 11000), prize(2, 2, 5299), prize(5, 3, 5300)]
    refused(final(THREE, events), "wrong_place", "busts[seat=5].place")


@pytest.mark.parametrize("events, code, place", [
    ([prize(3, 1, 11000, bank=18501), prize(5, 2, 6500)], "wrong_balance", "winner[seat=3].bank_after_cents"),
    ([prize(3, 1, 11000), prize(5, 2, 6500, bank=14001)], "wrong_balance", "busts[seat=5].bank_after_cents"),
    ([prize_event("P3", 3, 1, 1, 11000, 18500), prize(5, 2, 6500)], "wrong_seq", "winner[seat=3].seq"),
    ([prize_event("P3", 2, 2, 1, 11000, 18500), prize(5, 2, 6500)], "wrong_unit", "winner[seat=3].unit_index"),
    ([stop_event("P3", 2, 1, 7500), prize(5, 2, 6500)], "wrong_type", "winner[seat=3].type"),
    ([prize(3, 1, 11000), prize(5, 2, 6500), prize(9, 3, 0)], "event_unknown", "events"),
    ([prize(3, 1, 11000), "x"], "bad_events", "events"),
])
def test_one_thing_wrong(events, code, place):
    refused(final(TWO, events), code, place)


def test_the_winner_is_looked_at_before_the_others():
    refused(final(TWO, []), "prize_missing", "winner[seat=3]")
    both = [prize(3, 1, 11001), prize(5, 2, 6501)]
    refused(final(TWO, both), "wrong_posting", "winner[seat=3].postings[0].amount_cents")
    refused(final(THREE, [prize(2, 2, 5299)]), "prize_missing", "winner[seat=3]")
    refused(final(THREE, [prize(3, 1, 11000)]), "prize_missing", "busts[seat=2]")


@pytest.mark.parametrize("how, code, place", [
    ({"seats": [(3, 60000, 99999), (5, 40000, 0)]}, "chips_not_conserved", "seats"),
    ({"seats": [(3, 100000, 100000)]}, "too_few_players", "seats"),
    ({"remaining": 1}, "players_exceed_remaining", "remaining"),
    ({"remaining": True}, "bad_remaining", "remaining"),
    ({"button": -1}, "bad_button", "button"),
    ({"prizes": (11000, 6500.0)}, "bad_prizes", "prizes[1]"),
    ({"bindings": bound(TWO)[:1]}, "binding_missing", "seats[seat=5]"),
    ({"bindings": [*bound(TWO), SeatBinding(9, "P9", 1, 2, 7500)]}, "binding_unknown", "bindings[seat=9]"),
    ({"bindings": bound(TWO, s5={"trajectory_id": "P3"})}, "trajectory_reused", "bindings[seat=5].trajectory_id"),
])
def test_what_the_hand_and_the_bindings_refuse_is_refused_as_before(how, code, place):
    refused(final(how.pop("seats", TWO), TWO_EVENTS, **how), code, place)


def test_the_hand_is_judged_before_the_events():
    refused(final(TWO, "x", remaining=3), "players_elsewhere", "remaining")
    refused(final([(3, 60000, 70000), (5, 40000, 30000)], [], bindings="x"), "several_left", "seats")


# ------------------------------------------------------------------- order


def test_the_order_of_seats_events_and_bindings_changes_nothing():
    for seats in itertools.permutations(THREE):
        for events in itertools.permutations(THREE_EVENTS):
            for bindings in itertools.permutations(bound(THREE)):
                found = final(list(seats), list(events), bindings=list(bindings))
                assert found == FinalCheck(True, "ok", "", THREE_PASSED, 21599)


def test_the_fault_reported_does_not_depend_on_order_either():
    wrong = [prize(3, 1, 11001), prize(2, 2, 5300), prize(5, 2, 5299)]
    for events in itertools.permutations(wrong):
        for bindings in itertools.permutations(bound(THREE)):
            refused(final(THREE, list(events), bindings=list(bindings)),
                    "wrong_posting", "winner[seat=3].postings[0].amount_cents")
    for events in itertools.permutations(THREE_EVENTS[1:]):
        refused(final(THREE, list(events)), "prize_missing", "winner[seat=3]")


def test_events_are_those_of_the_ledger():
    assert all(type(event) is Event for event in THREE_EVENTS)
