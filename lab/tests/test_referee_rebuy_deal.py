"""D02-04I: hands dealt on through full rebuys out of each seat's own money.

Cases from Issue #1, comment 8094394960. Table T, blinds 100/200, no ante,
rake 500 basis points capped at 600; synthetic hands, virtual cents. The
referee is the scripted one of test_referee_deal.py.
"""

import copy

import pytest

from database.hand_record import dumps
from database.referee_deal import deal_session
from database.referee_rebuy_deal import Rebuy, RebuyDealt, deal_rebuy_session
from database.referee_record import audit_record

from .test_referee_deal import SHORT, SIX, THREE, Referee
from .test_referee_record import RULES

# (funding, button, seeds, script)
TWO = (((200, 200), (400, 200)), 0, (42, 43), {1: [(0, "call")], 2: [(1, "fold")]})
LONG = (((200, 200), (600, 200)), 0, (42, 44, 49), {1: [(0, "call")], 2: [(1, "call")], 3: [(0, "fold")]})
UNEVEN = (((1000, 203), (1000, 209), (1000, 209)), 0, (42, 43),
          {1: [(0, "raise_to", 203), (1, "raise_to", 209), (2, "call")], 2: [(1, "fold")]})
TABLE = (((400, 200),) * 6, 5, (60, 61), {1: [(s, "call") for s in (2, 3, 4, 5, 0)], 2: [(s, "fold") for s in (3, 4, 5, 0, 1)]})
RUNS = pytest.mark.parametrize("case", [TWO, LONG, UNEVEN, TABLE], ids=["two", "long", "uneven", "table"])


def run(funding, button, seeds, script, table="T", rules=RULES, spoil=None):
    """One session; whatever is given must come back unchanged."""
    referee = Referee(script, spoil)
    given = copy.deepcopy((funding, seeds))
    found = deal_rebuy_session(table, funding, button, rules, seeds, referee)
    assert (funding, seeds) == given
    return found, referee


def with_bank(case, seat, cents):
    funding = list(case[0])
    funding[seat] = (cents, funding[seat][1])
    return (tuple(funding), *case[1:])


def play(found):
    return [(tuple(hand["stacks"]), hand["report"]["stacks"], hand["report"]["rake"]) for hand in found.hands]


def texts(found):
    return [dumps(audit_record(**hand).record) for hand in found.hands]


def refused(code, hand_no=None, seat=None):
    return RebuyDealt("rejected", code, hand_no, seat)


def nothing(found):
    return (found.hands, found.rebuys, found.bank_cents, found.table_cents, found.rake_cents) == ((), (), None, None, None)


# ------------------------------------------------------------------ the four runs


def test_two_seats_the_loser_buys_in_again_with_all_it_has_left():
    found, referee = run(*TWO)
    assert (found.status, found.code, found.hand_no, found.seat) == ("complete", "complete", None, None)
    assert play(found) == [((200, 200), (380, 0), 20), ((380, 200), (480, 100), 0)]
    assert found.rebuys == (Rebuy(2, 1, 200, 200, 0),)
    assert (found.bank_cents, found.table_cents, found.rake_cents) == ((0, 0), (480, 100), 20)
    assert [(c[0], c[1], c[2]) for c in referee.calls] == [(1, (200, 200), 0), (2, (380, 200), 1)]


def test_one_cent_short_of_a_buy_in_stops_before_the_second_hand():
    found, referee = run(*with_bank(TWO, 1, 399))
    assert found == refused("rebuy_unaffordable", 2, 1) and nothing(found) and len(referee.calls) == 1


def test_a_seat_emptied_twice_buys_in_twice_and_ends_with_nothing_away():
    found, referee = run(*LONG)
    assert play(found) == [((200, 200), (380, 0), 20), ((380, 200), (560, 0), 20), ((560, 200), (460, 300), 0)]
    assert found.rebuys == (Rebuy(2, 1, 200, 400, 200), Rebuy(3, 1, 200, 200, 0))
    assert (found.bank_cents, found.table_cents, found.rake_cents) == ((0, 0), (460, 300), 40)
    assert [c[2] for c in referee.calls] == [0, 1, 0]


def test_one_cent_short_of_the_second_rebuy_stops_before_the_third_hand():
    short = with_bank(LONG, 1, 599)
    found, referee = run(*short)
    assert found == refused("rebuy_unaffordable", 3, 1) and nothing(found) and len(referee.calls) == 2
    two, referee = run(short[0], short[1], short[2][:2], short[3])  # with two hands planned it is a whole run
    assert two.status == "complete" and two.rebuys == (Rebuy(2, 1, 200, 399, 199),) and len(referee.calls) == 2
    assert (two.bank_cents, two.table_cents, two.rake_cents) == ((0, 199), (560, 0), 40)  # emptied last: no rebuy


def test_three_seats_of_unequal_buy_ins_only_the_emptied_one_buys():
    found, _ = run(*UNEVEN)
    assert play(found) == [((203, 209, 209), (579, 0, 11), 31), ((579, 209, 11), (568, 209, 21), 1)]
    assert found.rebuys == (Rebuy(2, 1, 209, 791, 582),)  # seat 2 plays on with its 11
    assert (found.bank_cents, found.table_cents, found.rake_cents) == ((797, 582, 791), (568, 209, 21), 32)


def test_six_seats_five_buy_in_again_and_every_cent_is_accounted_for():
    found, _ = run(*TABLE)
    assert play(found) == [((200,) * 6, (0, 1140, 0, 0, 0, 0), 60),
                           ((200, 1140, 200, 200, 200, 200), (200, 1040, 300, 200, 200, 200), 0)]
    assert found.rebuys == tuple(Rebuy(2, seat, 200, 200, 0) for seat in (0, 2, 3, 4, 5))
    assert sum(found.bank_cents) + sum(found.table_cents) + found.rake_cents == 200 + 2140 + 60 == 2400


def test_the_last_of_five_one_cent_short_is_named_and_the_four_before_it_are_not_charged():
    found, referee = run(*with_bank(TABLE, 5, 399))
    assert found == refused("rebuy_unaffordable", 2, 5) and nothing(found) and len(referee.calls) == 1


def test_the_first_seat_that_cannot_pay_is_the_one_named():
    short = with_bank(with_bank(TABLE, 5, 399), 2, 201)
    assert run(*short)[0] == refused("rebuy_unaffordable", 2, 2)


@RUNS
def test_the_same_run_twice_gives_the_same_records_and_rebuys(case):
    first, second = run(*case)[0], run(*case)[0]
    assert texts(first) == texts(second) != [] and first.rebuys == second.rebuys != ()
    assert first == second


@RUNS
def test_after_every_hand_bank_table_and_rake_make_up_the_starting_bankrolls(case):
    funding, button, seeds, script = case
    for count in range(1, len(seeds) + 1):  # every shorter plan is a run of its own
        found, _ = run(funding, button, seeds[:count], script)
        assert found.status == "complete"
        assert sum(found.bank_cents) + sum(found.table_cents) + found.rake_cents == sum(pair[0] for pair in funding)
        spent = [sum(r.amount_cents for r in found.rebuys if r.seat == seat) for seat in range(len(funding))]
        assert found.bank_cents == tuple(pair[0] - pair[1] - s for pair, s in zip(funding, spent))


@RUNS
def test_every_hand_is_one_the_session_entries_take(case):
    from database.referee_session import _texts

    found, _ = run(*case)
    converted, code = _texts("S", found.hands)
    assert not code and converted == texts(found)


# ------------------------------------------------------------- with no seat emptied


@pytest.mark.parametrize("case", [SIX, THREE], ids=["six", "three"])
def test_a_run_in_which_nobody_is_emptied_is_the_run_of_the_plain_entry(case):
    stacks, button, seeds, script = case
    found, _ = run(tuple((chips * 3, chips) for chips in stacks), button, seeds, script)
    plain = deal_session("T", stacks, button, RULES, seeds, Referee(script))
    assert found.status == "complete" and found.rebuys == () and found.hands == plain.hands


def test_a_seat_emptied_by_the_last_hand_buys_nothing():
    _, button, seeds, script = SHORT
    found, _ = run(((500, 500), (5000, 50)), button, seeds, script)
    assert found.rebuys == () and (found.bank_cents, found.table_cents, found.rake_cents) == ((0, 4950), (536, 0), 14)
    more, referee = run(((500, 500), (5000, 50)), button, (*seeds, 13), script)  # where the plain entry stops
    assert more.status == "complete" and more.rebuys == (Rebuy(3, 1, 50, 4950, 4900),) and len(referee.calls) == 3


def test_no_seeds_is_an_empty_run_and_no_call():
    found, referee = run(TWO[0], 0, (), {})
    assert (found.status, found.hands, found.rebuys, referee.calls) == ("complete", (), (), [])
    assert (found.bank_cents, found.table_cents, found.rake_cents) == ((0, 200), (200, 200), 0)


# --------------------------------------------------------------- nothing dealt at all

BAD_FUNDING = [
    (((200, 200), (400, True)), 1), (((200, 200), (True, 1)), 1), (((200, 200), (400, 0)), 1), (((200, 200), (199, 200)), 1),
    (((200, 200), (400.0, 200)), 1), (((200, 200), (2**63, 200)), 1), (((200, 200), (400, -200)), 1),
    (((200,), (400, 200)), 0), (((200, 200, 1), (400, 200)), 0), ((200, (400, 200)), 0), (((200, 200), "ab"), 1),
    (((200, 200), None), 1), (None, None), ("abcd", None), (7, None), ({0: (200, 200), 1: (400, 200)}, None),
]


@pytest.mark.parametrize("funding, seat", BAD_FUNDING, ids=[str(i) for i in range(len(BAD_FUNDING))])
def test_funding_that_is_not_a_bankroll_and_a_buy_in_out_of_it_is_refused_before_any_hand(funding, seat):
    referee = Referee(TWO[3])
    found = deal_rebuy_session("T", funding, 0, RULES, (42, 43), referee)
    assert found == refused("bad_funding", None, seat) and nothing(found) and referee.calls == []


def test_the_largest_bankroll_that_can_be_stored_is_taken():
    found, _ = run(((2**63 - 1, 200), (400, 200)), 0, (42, 43), TWO[3])
    assert found.status == "complete" and found.bank_cents == (2**63 - 201, 0)


@pytest.mark.parametrize("seeds, code, n", [((42, True), "bad_type", 2), ((42, -1), "bad_value", 2), ((42, None), "bad_type", 2),
                                            (iter((42, 43)), "bad_type", None), (None, "bad_type", None)],
                         ids=["true", "negative", "none", "iterator", "no-list"])
def test_a_seed_that_is_not_one_keeps_the_referee_from_being_called(seeds, code, n):
    referee = Referee(TWO[3])
    assert deal_rebuy_session("T", TWO[0], 0, RULES, seeds, referee) == refused(code, n) and referee.calls == []


@pytest.mark.parametrize("change, code", [({"table": ""}, "bad_value"), ({"table": chr(0xD800)}, "unencodable"),
                                          ({"table": 7}, "bad_type"), ({"button": 2}, "invalid_table"),
                                          ({"button": True}, "bad_type"), ({"rules": None}, "bad_type"),
                                          ({"funding": ((200, 200),)}, "invalid_table"),
                                          ({"funding": ((400, 200),) * 10}, "invalid_table"), ({"deal": None}, "bad_type")],
                         ids=["empty", "surrogate", "int", "button", "bool", "rules", "one-seat", "ten-seats", "no-referee"])
def test_an_opening_that_cannot_be_dealt_is_refused(change, code):
    referee = Referee(TWO[3])
    given = {"table": "T", "funding": TWO[0], "button": 0, "rules": RULES, "seeds": (42, 43), "deal": referee, **change}
    assert deal_rebuy_session(**given) == refused(code) and referee.calls == []


# ------------------------------------------------------- stopped at the hand at fault


def boom(report):
    raise RuntimeError("MARK-7 987654")


def shifted(report):
    stacks = list(report["stacks"])
    stacks[0], stacks[1] = stacks[0] + 1, stacks[1] - 1
    return {**report, "stacks": tuple(stacks)}


@pytest.mark.parametrize("spoil, code", [(boom, "deal_failed"), (shifted, None), (lambda report: None, "bad_type")],
                         ids=["raises", "shifted", "none"])
@pytest.mark.parametrize("at", [2, 3])
def test_a_hand_after_a_rebuy_that_fails_gives_neither_hands_nor_rebuys(spoil, code, at):
    found, referee = run(*LONG, spoil={at: spoil})
    assert (found.status, found.hand_no, found.seat) == ("rejected", at, None) and nothing(found)
    assert [c[0] for c in referee.calls] == list(range(1, at + 1))
    assert found.code == code if code else found.code not in ("complete", "deal_failed", "rebuy_unaffordable")
    assert "MARK" not in repr(found) and "987654" not in repr(found)


# ------------------------------------------------ what the referee is given, and print


def test_the_referee_is_given_the_table_of_that_hand_and_no_balance():
    seen = []

    def deal(*args, **kwargs):
        seen.append((args, sorted(kwargs)))
        return Referee(LONG[3])(*args, **kwargs)

    assert deal_rebuy_session("T", LONG[0], 0, RULES, LONG[2], deal).status == "complete"
    assert seen == [((1, [200, 200], 0), ["deal_seed", "rules"]), ((2, [380, 200], 1), ["deal_seed", "rules"]),
                    ((3, [560, 200], 0), ["deal_seed", "rules"])]


def test_a_referee_that_writes_over_what_it_was_handed_changes_no_hand_and_no_rebuy():
    honest = Referee(LONG[3])

    def deal(hand_no, stacks, button, *, rules, deal_seed):
        report = honest(hand_no, stacks, button, rules=rules, deal_seed=deal_seed)
        stacks[:] = [1] * len(stacks)
        return report

    found = deal_rebuy_session("T", LONG[0], 0, RULES, LONG[2], deal)
    wanted = run(*LONG)[0]
    assert found == wanted and texts(found) == texts(wanted)


def test_printing_a_result_shows_no_seed_no_amount_and_no_record():
    found, _ = run(*UNEVEN, table="Table-SYNTHETIC")
    text = repr(found) + str(found)
    assert found.rebuys and not any(word in text for word in ("SYNTHETIC", "209", "791", "582", "42", "history", "Rebuy("))
    short = run(*with_bank(TWO, 1, 399))[0]
    assert not any(word in repr(short) for word in ("399", "199", "200", "380"))


# ------------------------------------------------ the seeds are taken once (review 8095545472)


class Meddler(Referee):
    """A referee whose wrapper shares the caller's list of seeds and changes it while the first hand is played."""

    def __init__(self, script, seeds, change):
        super().__init__(script)
        self.seeds, self.change = seeds, change

    def __call__(self, hand_no, stacks, button, *, rules, deal_seed):
        report = super().__call__(hand_no, stacks, button, rules=rules, deal_seed=deal_seed)
        if hand_no == 1:
            self.change(self.seeds)
        return report


def _replace(seeds):
    seeds[1] = 1


def _append(seeds):
    seeds.append(77)


def _to_true(seeds):
    seeds[1] = True


CHANGES = pytest.mark.parametrize("change", [_replace, lambda seeds: seeds.pop(0), lambda seeds: seeds.pop(), _append,
                                             _to_true, lambda seeds: seeds.clear()],
                                  ids=["replace", "drop_first", "drop_last", "append", "true", "clear"])
SHORT_FUNDING = ((1000, 500), (1000, 50))


def _both(funding, button, seeds, script, change=None):
    """The same plan through both entries; with `change`, from a list that is changed during the first hand."""
    found = []
    for entry, opening in ((deal_rebuy_session, funding), (deal_session, [pair[1] for pair in funding])):
        given = list(seeds)
        referee = Meddler(script, given, change) if change else Referee(script)
        found.append((entry("T", opening, button, RULES, given, referee), referee.calls))
    return found


@CHANGES
def test_a_list_of_seeds_changed_during_the_first_hand_changes_no_later_hand(change):
    for (plain, plain_calls), (meddled, calls) in zip(_both(SHORT_FUNDING, 0, [9, 11], {}),
                                                      _both(SHORT_FUNDING, 0, [9, 11], {}, change), strict=True):
        assert plain.status == "complete" and [c[4] for c in calls] == [9, 11] and calls == plain_calls
        assert meddled == plain and texts(meddled) == texts(plain)
        assert [hand["report"]["stacks"] for hand in meddled.hands][-1] == (536, 0)
    rebuy = _both(SHORT_FUNDING, 0, [9, 11], {}, change)[0][0]
    assert (rebuy.rebuys, rebuy.bank_cents, rebuy.table_cents, rebuy.rake_cents) == ((), (500, 950), (536, 0), 14)


@CHANGES
def test_a_changed_list_does_not_hide_a_rebuy_that_cannot_be_paid_or_a_boundary(change):
    funding, button, seeds, script = with_bank(TWO, 1, 399)
    (rebuy, rebuy_calls), (plain, plain_calls) = _both(funding, button, list(seeds), script, change)
    assert rebuy == refused("rebuy_unaffordable", 2, 1) and nothing(rebuy) and len(rebuy_calls) == 1
    assert (plain.status, plain.code, plain.hand_no, len(plain.hands)) == ("segment_boundary", "segment_boundary", 2, 1)
    assert [c[4] for c in plain_calls] == [42]


@pytest.mark.parametrize("last", [True, -1, None], ids=["true", "negative", "none"])
def test_a_list_whose_last_seed_is_wrong_from_the_start_is_still_refused_with_no_call(last):
    for found, calls in _both(SHORT_FUNDING, 0, [9, last], {}, _replace):
        assert (found.status, found.hand_no, found.hands, calls) == ("rejected", 2, (), [])
