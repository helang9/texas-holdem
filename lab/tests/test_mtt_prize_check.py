"""D02-03B: the PRIZE events of one hand's knockouts, checked seat by seat before booking.

Cases from Issue #1, comment 8038105923. Ten players entered the first
tournament with 10000 each and paid 2500 including the fee: 7500 left, and
the next sequence number is 2. Virtual whole cents; expected figures are
written out by hand.
"""

import copy
import itertools

import pytest

from database.mtt_ledger import (
    Event,
    Posting,
    entry_event,
    open_event,
    prize_event,
    stop_event,
)
from database.mtt_prize_check import CheckedPrize, PrizeCheck, SeatBinding, check_prizes

from .test_mtt_busts import BUTTON, PRIZES, table

BANK_AFTER_ENTRY = 7500
TIE = table((2, 1000), (5, 1000))  # N = 5: seats 2 and 5 share places 4-5
MIXED = table((0, 200), (2, 200), (5, 100))  # N = 6: seats 0 and 2 share 4-5, seat 5 is sixth


def owner(seat):
    return f"P{seat}"


def bound(seats, **changes):
    """One binding per seat dealt in; `changes` maps a seat to replaced fields."""
    out = []
    for seat, _, _ in seats:
        fields = {"seat": seat, "trajectory_id": owner(seat), "unit_index": 1, "next_seq": 2,
                  "bank_cents": BANK_AFTER_ENTRY}
        fields.update(changes.get(f"s{seat}", {}))
        out.append(SeatBinding(**fields))
    return out


def prize(seat, place, cents, bank=None):
    return prize_event(owner(seat), 2, 1, place, cents, BANK_AFTER_ENTRY + cents if bank is None else bank)


GOOD = [prize(2, 4, 450), prize(5, 4, 451)]


DEFAULT = object()


def tie(events, button=BUTTON, bindings=DEFAULT):
    return check_prizes(5, button, TIE, PRIZES, bound(TIE) if bindings is DEFAULT else bindings, events)


def refused(found, code, place):
    assert found == PrizeCheck(False, code, place)
    assert found.prizes == ()  # nothing is passed, not even the events that were right


# -------------------------------------------------------- the given cases


def test_the_correct_split_passes():
    assert tie(GOOD) == PrizeCheck(True, "ok", "", (
        CheckedPrize(2, "P2", 4, 5, 450, 7950), CheckedPrize(5, "P5", 4, 5, 451, 7951)))


def test_the_two_amounts_swapped_with_balances_to_match_do_not_pass():
    refused(tie([prize(2, 4, 451), prize(5, 4, 450)]), "wrong_posting", "busts[seat=2].postings[0].amount_cents")


def test_one_place_changed_from_four_to_five_does_not_pass():
    refused(tie([prize(2, 4, 450), prize(5, 5, 451)]), "wrong_place", "busts[seat=5].place")


def test_with_the_button_at_seat_five_the_amounts_and_balances_change_places():
    moved = [prize(2, 4, 451), prize(5, 4, 450)]
    assert tie(moved, button=5) == PrizeCheck(True, "ok", "", (
        CheckedPrize(2, "P2", 4, 5, 451, 7951), CheckedPrize(5, "P5", 4, 5, 450, 7950)))
    refused(tie(GOOD, button=5), "wrong_posting", "busts[seat=2].postings[0].amount_cents")


def mixed(events):
    return check_prizes(6, BUTTON, MIXED, PRIZES, bound(MIXED), events)


def test_the_mixed_hand_and_the_prize_of_zero_that_must_still_be_there():
    events = [prize(0, 4, 451), prize(2, 4, 450), prize(5, 6, 0)]
    assert mixed(events) == PrizeCheck(True, "ok", "", (
        CheckedPrize(0, "P0", 4, 5, 451, 7951), CheckedPrize(2, "P2", 4, 5, 450, 7950),
        CheckedPrize(5, "P5", 6, 6, 0, 7500)))
    assert events[2].postings == ()  # a prize of zero has no posting
    refused(mixed(events[:2]), "prize_missing", "busts[seat=5]")
    zero_line = Event("P5", 2, 1, "PRIZE", 7500, (Posting("MTT_POOL", "BANK", 0),), place=6)
    refused(mixed([*events[:2], zero_line]), "wrong_posting", "busts[seat=5].postings")


# ------------------------------------------------- order, line numbers, input


def test_the_order_of_events_and_bindings_does_not_matter_and_nothing_is_changed():
    events = [prize(0, 4, 451), prize(2, 4, 450), prize(5, 6, 0)]
    expected = mixed(events)
    for shuffled in itertools.permutations(events):
        for bindings in (bound(MIXED), bound(MIXED)[::-1]):
            given, seats, table_ = list(shuffled), [list(s) for s in MIXED], list(PRIZES)
            kept = copy.deepcopy((given, seats, table_, bindings))
            assert check_prizes(6, BUTTON, seats, table_, bindings, given) == expected
            assert (given, seats, table_, bindings) == kept
    wrong = [prize(0, 4, 451), prize(2, 4, 449), prize(5, 7, 0)]  # two faults: the same one is reported in any order
    for shuffled in itertools.permutations(wrong):
        refused(mixed(list(shuffled)), "wrong_posting", "busts[seat=2].postings[0].amount_cents")


def test_a_postings_line_number_makes_no_difference():
    renumbered = Event("P5", 2, 1, "PRIZE", 7951, (Posting("MTT_POOL", "BANK", 451, 7),), place=4)
    assert tie([GOOD[0], renumbered]) == tie(GOOD)


# ---------------------------------------------------------------- refusals


def test_nobody_out():
    seats = [(1, 3000, 2900), (3, 5000, 5100), (4, 2000, 2000)]
    assert check_prizes(5, BUTTON, seats, PRIZES, bound(seats), []) == PrizeCheck(True, "ok", "", ())
    refused(check_prizes(5, BUTTON, seats, PRIZES, bound(seats), [prize(1, 5, 400)]),
            "survivor_event", "seats[seat=1]")


def test_bindings_missing_duplicated_unknown_or_reused():
    refused(tie(GOOD, bindings=bound(TIE)[1:]), "binding_missing", "seats[seat=2]")
    refused(tie(GOOD, bindings=[*bound(TIE), bound(TIE)[0]]), "duplicate_binding", "bindings[seat=2]")
    refused(tie(GOOD, bindings=[*bound(TIE), SeatBinding(9, "P9", 1, 2, 7500)]), "binding_unknown", "bindings[seat=9]")
    refused(tie(GOOD, bindings=bound(TIE, s5={"trajectory_id": "P2"})),
            "trajectory_reused", "bindings[seat=5].trajectory_id")
    refused(tie(GOOD, bindings=[]), "binding_missing", "seats[seat=1]")


@pytest.mark.parametrize("field, value", [
    ("trajectory_id", ""), ("trajectory_id", None), ("trajectory_id", 5),
    ("unit_index", 0), ("unit_index", True), ("unit_index", 1.0),
    ("next_seq", 1), ("next_seq", True), ("next_seq", 2.0),
    ("bank_cents", -1), ("bank_cents", 7500.0), ("bank_cents", True), ("bank_cents", "7500"),
])
def test_a_binding_with_a_value_that_is_not_what_it_should_be(field, value):
    refused(tie(GOOD, bindings=bound(TIE, s5={field: value})), "bad_bindings", f"bindings[seat=5].{field}")


@pytest.mark.parametrize("bindings", [None, {}, [None], [(2, "P2", 1, 2, 7500)], [SeatBinding(True, "P2", 1, 2, 7500)],
                                      [SeatBinding(2.0, "P2", 1, 2, 7500)], [SeatBinding(-1, "P2", 1, 2, 7500)]])
def test_bindings_of_the_wrong_shape(bindings):
    refused(tie(GOOD, bindings=bindings), "bad_bindings", "bindings")


def test_events_repeated_extra_unknown_or_of_the_wrong_shape():
    refused(tie([*GOOD, GOOD[1]]), "duplicate_event", "busts[seat=5]")
    refused(tie([*GOOD, prize(5, 4, 451, 7952)]), "duplicate_event", "busts[seat=5]")
    refused(tie([*GOOD, prize(3, 1, 11000)]), "survivor_event", "seats[seat=3]")
    refused(tie([*GOOD, prize(9, 4, 0)]), "event_unknown", "events")
    refused(tie([GOOD[0]]), "prize_missing", "busts[seat=5]")
    refused(tie([]), "prize_missing", "busts[seat=2]")
    for events in (None, {}, [None], [*GOOD, ("P5", 2, 1)], [GOOD[0], Event(5, 2, 1, "PRIZE", 7951)]):
        refused(tie(events), "bad_events", "events")


def other(**fields):
    """Seat 5's event with some fields replaced; seat 2's is right."""
    base = GOOD[1]
    return [GOOD[0], Event(**{**base.__dict__, **fields})]


@pytest.mark.parametrize("fields, code, field", [
    # the wrong tournament or sequence number
    ({"unit_index": 2}, "wrong_unit", "unit_index"),
    ({"unit_index": True}, "wrong_unit", "unit_index"),
    ({"unit_index": 1.0}, "wrong_unit", "unit_index"),
    ({"seq": 3}, "wrong_seq", "seq"),
    ({"seq": 1}, "wrong_seq", "seq"),
    ({"seq": 2.0}, "wrong_seq", "seq"),
    # the wrong kind of event, or an opening's configuration slipped in
    ({"type": "ENTRY"}, "wrong_type", "type"),
    ({"type": "prize"}, "wrong_type", "type"),
    ({"schedule_cents": (2500,)}, "open_configuration", "schedule_cents"),
    ({"schedule_cents": ()}, "open_configuration", "schedule_cents"),
    ({"fee_bps": 1000}, "open_configuration", "fee_bps"),
    ({"fee_bps": 0}, "open_configuration", "fee_bps"),
    # the place
    ({"place": 5}, "wrong_place", "place"),
    ({"place": None}, "wrong_place", "place"),
    ({"place": 4.0}, "wrong_place", "place"),
    ({"place": True}, "wrong_place", "place"),
    # direction, split, amount
    ({"postings": (Posting("BANK", "MTT_POOL", 451),)}, "wrong_posting", "postings[0].accounts"),
    ({"postings": (Posting("MTT_POOL", "MTT_FEE", 451),)}, "wrong_posting", "postings[0].accounts"),
    ({"postings": (Posting("SEED", "BANK", 451),)}, "wrong_posting", "postings[0].accounts"),
    ({"postings": (Posting("MTT_POOL", "BANK", 450), Posting("MTT_POOL", "BANK", 1, 1))}, "wrong_posting", "postings"),
    ({"postings": (Posting("MTT_POOL", "BANK", 451), Posting("BANK", "MTT_FEE", 45, 1))}, "wrong_posting", "postings"),
    ({"postings": ()}, "wrong_posting", "postings"),
    ({"postings": [Posting("MTT_POOL", "BANK", 451)]}, "wrong_posting", "postings"),
    ({"postings": (("MTT_POOL", "BANK", 451),)}, "wrong_posting", "postings"),
    ({"postings": (Posting("MTT_POOL", "BANK", 450),)}, "wrong_posting", "postings[0].amount_cents"),
    ({"postings": (Posting("MTT_POOL", "BANK", 451.0),)}, "wrong_posting", "postings[0].amount_cents"),
    ({"postings": (Posting("MTT_POOL", "BANK", True),)}, "wrong_posting", "postings[0].amount_cents"),
    # the balance alone
    ({"bank_after_cents": 7950}, "wrong_balance", "bank_after_cents"),
    ({"bank_after_cents": 7952}, "wrong_balance", "bank_after_cents"),
    ({"bank_after_cents": 7951 - 45}, "wrong_balance", "bank_after_cents"),  # a fee taken a second time
    ({"bank_after_cents": 7951.0}, "wrong_balance", "bank_after_cents"),
    ({"bank_after_cents": None}, "wrong_balance", "bank_after_cents"),
])
def test_one_thing_wrong_in_one_event_fails_the_whole_hand(fields, code, field):
    refused(tie(other(**fields)), code, f"busts[seat=5].{field}")


def test_events_that_are_not_prizes_at_all():
    refused(tie([GOOD[0], open_event("P5", 10000, (2500,), 1000)]), "wrong_type", "busts[seat=5].type")
    refused(tie([GOOD[0], entry_event("P5", 2, 1, 2250, 250, 5000)]), "wrong_type", "busts[seat=5].type")
    refused(tie([GOOD[0], stop_event("P5", 2, 1, 7500)]), "wrong_type", "busts[seat=5].type")


def test_the_binding_decides_not_the_event():
    # seat 5 is playing its second tournament with sequence number 6 and another bankroll
    bindings = bound(TIE, s5={"unit_index": 2, "next_seq": 6, "bank_cents": 3000})
    refused(tie(GOOD, bindings=bindings), "wrong_unit", "busts[seat=5].unit_index")
    right = [GOOD[0], prize_event("P5", 6, 2, 4, 451, 3451)]
    assert tie(right, bindings=bindings).prizes[1] == CheckedPrize(5, "P5", 4, 5, 451, 3451)
    # two accounts' events exchanged: each is a well-formed PRIZE, for the wrong player's amount
    refused(tie([prize_event("P2", 2, 1, 4, 451, 7951), prize_event("P5", 2, 1, 4, 450, 7950)]),
            "wrong_posting", "busts[seat=2].postings[0].amount_cents")


@pytest.mark.parametrize("remaining, button, seats, prizes, code, place", [
    (4, BUTTON, TIE, PRIZES, "players_exceed_remaining", "remaining"),
    (5, True, TIE, PRIZES, "bad_button", "button"),
    (5.0, BUTTON, TIE, PRIZES, "bad_remaining", "remaining"),
    (5, BUTTON, [*TIE, (2, 500, 500)], PRIZES, "duplicate_seat", "seats[5].seat"),
    (5, BUTTON, [(2, 1000, 0), (5, 1000, 0), (3, 5000, 6999)], PRIZES, "chips_not_conserved", "seats"),
    (5, BUTTON, TIE, (11000, 6500, 4099, 501.0, 400), "bad_prizes", "prizes[3]"),
])
def test_a_hand_that_is_not_acceptable_is_refused_before_anything_else_is_looked_at(remaining, button, seats, prizes,
                                                                                    code, place):
    refused(check_prizes(remaining, button, seats, prizes, None, None), code, place)


def test_one_player_out_of_the_money():
    seats = table((2, 1000))
    found = check_prizes(9, BUTTON, seats, PRIZES, bound(seats), [prize(2, 9, 0)])
    assert found.prizes == (CheckedPrize(2, "P2", 9, 9, 0, 7500),)
    refused(check_prizes(9, BUTTON, seats, PRIZES, bound(seats), [prize(2, 9, 0, 7501)]),
            "wrong_balance", "busts[seat=2].bank_after_cents")


# --------------------------------- first review: order of bindings, huge seats

HEADS_UP = [(0, 1000, 0), (1, 1000, 2000)]
T = [SeatBinding(0, "T0", 1, 2, 7500), SeatBinding(1, "T1", 1, 2, 7500)]
SECOND = [prize_event("T0", 2, 1, 2, 6500, 14000)]


def heads_up(bindings, seats=HEADS_UP, events=SECOND):
    kept = copy.deepcopy((bindings, seats, events))
    found = check_prizes(2, 1, seats, PRIZES, bindings, events)
    assert (bindings, seats, events) == kept
    return found


def same_in_any_order(bindings, code, place):
    for shuffled in itertools.permutations(bindings):
        refused(heads_up(list(shuffled)), code, place)


def test_the_heads_up_hand_passes():
    assert heads_up(T).prizes == (CheckedPrize(0, "T0", 2, 2, 6500, 14000),)


def test_a_repeated_binding_with_a_bad_field_is_a_repeat_in_any_order():
    same_in_any_order([*T, SeatBinding(0, "T0", 1, 2, -1)], "duplicate_binding", "bindings[seat=0]")


def test_two_bad_fields_at_two_seats_report_the_lower_seat_in_any_order():
    same_in_any_order([SeatBinding(0, "T0", 1, 1, 7500), SeatBinding(1, "T1", 1, 2, -1)],
                      "bad_bindings", "bindings[seat=0].next_seq")
    same_in_any_order([SeatBinding(0, "T0", 0, 1, -1), SeatBinding(1, "", 1, 2, 7500)],
                      "bad_bindings", "bindings[seat=0].unit_index")  # fields in their fixed order


def test_both_seats_repeated_report_the_lower_in_any_order():
    same_in_any_order([*T, SeatBinding(1, "T9", 1, 2, 7500), SeatBinding(0, "T8", 1, 2, 7500)],
                      "duplicate_binding", "bindings[seat=0]")


def test_the_fixed_order_of_faults_among_bindings():
    extra, bad = SeatBinding(7, "T7", 1, 2, 7500), SeatBinding(1, "T1", 1, 2, -1)
    same_in_any_order([T[0], bad, extra, extra], "duplicate_binding", "bindings[seat=7]")  # repeat before unknown
    same_in_any_order([bad, extra], "binding_unknown", "bindings[seat=7]")  # unknown before missing
    same_in_any_order([bad], "binding_missing", "seats[seat=0]")  # missing before fields
    same_in_any_order([SeatBinding(0, "T1", 1, 2, 7500), bad], "bad_bindings", "bindings[seat=1].bank_cents")
    same_in_any_order([SeatBinding(0, "T1", 1, 2, 7500), T[1]], "trajectory_reused", "bindings[seat=1].trajectory_id")
    same_in_any_order([*T, None], "bad_bindings", "bindings")  # shape before everything


HUGE = 10**4300  # more digits than Python 3.12 will print by default


def short(found):
    assert len(repr(found)) < 200
    return found


def test_an_extra_binding_for_a_seat_too_long_to_print():
    same_in_any_order([*T, SeatBinding(HUGE, "X", 1, 2, 7500)], "binding_unknown", "bindings[seat=over-63-bits]")
    short(heads_up([*T, SeatBinding(HUGE, "X", 1, 2, 7500)]))
    same_in_any_order([*T, SeatBinding(HUGE, "X", 1, 2, 7500), SeatBinding(HUGE, "Y", 1, 2, 7500)],
                      "duplicate_binding", "bindings[seat=over-63-bits]")
    assert heads_up(T).ok


def test_a_hand_played_at_a_seat_too_long_to_print():
    seats = [(0, 1000, 0), (HUGE, 1000, 2000)]
    bindings = [T[0], SeatBinding(HUGE, "T1", 1, 2, 7500)]
    assert heads_up(bindings, seats).prizes == (CheckedPrize(0, "T0", 2, 2, 6500, 14000),)
    refused(short(heads_up(bindings[:1], seats)), "binding_missing", "seats[seat=over-63-bits]")
    refused(short(heads_up([*bindings, bindings[1]], seats)), "duplicate_binding", "bindings[seat=over-63-bits]")
    refused(short(heads_up([T[0], SeatBinding(HUGE, "T1", 1, 2, -1)], seats)),
            "bad_bindings", "bindings[seat=over-63-bits].bank_cents")
    refused(short(heads_up([T[0], SeatBinding(HUGE, "T0", 1, 2, 7500)], seats)),
            "trajectory_reused", "bindings[seat=over-63-bits].trajectory_id")
    refused(short(heads_up(bindings, seats, [*SECOND, prize_event("T1", 2, 1, 1, 11000, 18500)])),
            "survivor_event", "seats[seat=over-63-bits]")
    # the huge seat is the one knocked out
    out = [(0, 1000, 2000), (HUGE, 1000, 0)]
    won = [prize_event("T1", 2, 1, 2, 6500, 14000)]
    assert heads_up(bindings, out, won).prizes == (CheckedPrize(HUGE, "T1", 2, 2, 6500, 14000),)
    refused(short(heads_up(bindings, out, [])), "prize_missing", "busts[seat=over-63-bits]")
    refused(short(heads_up(bindings, out, [*won, *won])), "duplicate_event", "busts[seat=over-63-bits]")
    refused(short(heads_up(bindings, out, [prize_event("T1", 2, 1, 1, 6500, 14000)])),
            "wrong_place", "busts[seat=over-63-bits].place")
    assert heads_up(T).ok


def test_the_largest_seat_still_written_out():
    seats = [(0, 1000, 0), (2**63 - 1, 1000, 2000)]
    refused(heads_up(T[:1], seats), "binding_missing", f"seats[seat={2**63 - 1}]")
    refused(heads_up(T[:1], [(0, 1000, 0), (2**63, 1000, 2000)]), "binding_missing", "seats[seat=over-63-bits]")
