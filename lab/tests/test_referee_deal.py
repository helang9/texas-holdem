"""D02-04G: hands dealt one after another by the referee and checked as they come.

Cases from Issue #1, comment 8090963445. Table T, blinds 100/200, no ante,
rake 500 basis points capped at 600; virtual cents. The referee here is
`played` of test_referee_record.py following a written script of moves; it
counts its calls and keeps what it was given.
"""

import copy
from dataclasses import replace

import pytest

from database.hand_record import dumps
from database.referee_deal import Dealt, deal_session
from database.referee_record import audit_record

from .test_referee_record import RULES, played

SIX = ([20000] * 6, 5, (1, 3), {1: [(s, "fold") for s in (2, 3, 4, 5, 0)], 2: [(s, "fold") for s in (3, 4, 5, 0, 1)]})
SHORT = ([500, 50], 0, (9, 11), {})
THREE = ([1000] * 3, 0, (1, 2, 3), {1: [(0, "fold"), (1, "fold")], 2: [(1, "fold"), (2, "fold")],
                                    3: [(2, "fold"), (0, "fold")]})


class Referee:
    """Plays the scripted moves of each hand on the engine; `spoil` changes one hand's report or raises."""

    def __init__(self, script=None, spoil=None):
        self.script, self.spoil, self.calls = script or {}, spoil or {}, []

    def __call__(self, hand_no, stacks, button, *, rules, deal_seed):
        self.calls.append((hand_no, tuple(stacks), button, rules, deal_seed))
        report = played(stacks, deal_seed, rules, self.script.get(hand_no, []), button=button)
        return self.spoil[hand_no](report) if hand_no in self.spoil else report


def run(stacks, button, seeds, script, table="T", rules=RULES, spoil=None):
    """One session; whatever is given must come back unchanged."""
    referee = Referee(script, spoil)
    given = copy.deepcopy((stacks, seeds))
    found = deal_session(table, stacks, button, rules, seeds, referee)
    assert (stacks, seeds) == given
    return found, referee


def closing(found):
    return [(hand["button"], tuple(hand["stacks"]), hand["report"]["stacks"], hand["report"]["rake"])
            for hand in found.hands]


def texts(found):
    return [dumps(audit_record(**hand).record) for hand in found.hands]


# -------------------------------------------------------------- the two usual runs


def test_six_seats_two_hands_the_button_wraps_and_the_stacks_carry():
    found, referee = run(*SIX)
    assert (found.status, found.code, found.hand_no) == ("complete", "complete", None)
    assert closing(found) == [
        (5, (20000,) * 6, (19900, 20100, 20000, 20000, 20000, 20000), 0),
        (0, (19900, 20100, 20000, 20000, 20000, 20000), (19900, 20000, 20100, 20000, 20000, 20000), 0),
    ]
    assert [hand["report"]["refunds"] for hand in found.hands] == [(0, 100, 0, 0, 0, 0), (0, 0, 100, 0, 0, 0)]
    assert [(hand["table"], hand["hand_no"], hand["seed"]) for hand in found.hands] == [("T", 1, 1), ("T", 2, 3)]
    assert referee.calls == [(1, (20000,) * 6, 5, RULES, 1), (2, (19900, 20100, 20000, 20000, 20000, 20000), 0, RULES, 3)]


def test_two_seats_the_short_one_all_in_twice_and_out_on_the_last_hand():
    found, referee = run(*SHORT)
    assert (found.status, found.hand_no) == ("complete", None)  # a seat is empty, and nothing was left to deal
    assert closing(found) == [(0, (500, 50), (450, 95), 5), (1, (450, 95), (536, 0), 9)]
    assert [hand["report"]["refunds"] for hand in found.hands] == [(50, 0), (105, 0)]
    assert all(len(hand["report"]["history"]) == 2 for hand in found.hands)  # the blinds only
    assert 550 == 536 + 0 + 5 + 9 and len(referee.calls) == 2


@pytest.mark.parametrize("case", [SIX, SHORT, THREE], ids=["six", "short", "three"])
def test_the_same_run_twice_gives_the_same_records(case):
    assert texts(run(*case)[0]) == texts(run(*case)[0]) != []


def test_no_seeds_is_an_empty_run_and_no_call():
    for seeds in ((), []):
        found, referee = run([500, 50], 0, seeds, {})
        assert found == Dealt("complete", "complete") and found.hands == () and referee.calls == []


# -------------------------------------------------------------------- the boundary


def test_a_seed_left_after_a_seat_is_empty_is_a_boundary_at_the_hand_not_opened():
    found, referee = run([500, 50], 0, (9, 11, 13), {})
    assert (found.status, found.code, found.hand_no) == ("segment_boundary", "segment_boundary", 3)
    assert len(referee.calls) == 2 and closing(found) == closing(run(*SHORT)[0])


def test_a_first_hand_that_empties_a_seat_stops_before_the_second():
    found, referee = run([500, 50], 0, (1, 11), {})
    assert (found.status, found.hand_no) == ("segment_boundary", 2) and len(referee.calls) == 1
    assert closing(found) == [(0, (500, 50), (545, 0), 5)]
    alone, _ = run([500, 50], 0, (1,), {})
    assert alone.status == "complete" and closing(alone) == closing(found)


# ---------------------------------------------------------- nothing dealt at all

BAD_SEEDS = [((1, True), "bad_type", 2), ((False, 1), "bad_type", 1), ((1, -1), "bad_value", 2), ((1, None), "bad_type", 2),
             ((1, 2.0), "bad_type", 2), ((1, "3"), "bad_type", 2), ((1, 2, 10**5000), "unwritable", 3)]


@pytest.mark.parametrize("seeds, code, n", BAD_SEEDS, ids=["true", "false", "negative", "none", "float", "text", "too-long"])
def test_a_seed_that_is_not_one_keeps_the_referee_from_being_called(seeds, code, n):
    found, referee = run([1000] * 3, 0, seeds, THREE[3])
    assert found == Dealt("rejected", code, n) and found.hands == () and referee.calls == []


@pytest.mark.parametrize("seeds", [None, 7, "12", iter((1, 2)), {1, 2}, range(2)], ids=lambda s: type(s).__name__)
def test_seeds_not_in_a_list_or_tuple_are_refused(seeds):
    referee = Referee()
    assert deal_session("T", [500, 50], 0, RULES, seeds, referee) == Dealt("rejected", "bad_type")
    assert referee.calls == []


OPENINGS = [
    ({"table": 7}, "bad_type"), ({"stacks": [500]}, "invalid_table"), ({"stacks": [500, 0]}, "invalid_table"),
    ({"stacks": [500, True]}, "bad_type"), ({"stacks": "500"}, "bad_type"), ({"button": 2}, "invalid_table"),
    ({"button": True}, "bad_type"), ({"button": -1}, "bad_value"), ({"rules": None}, "bad_type"),
    ({"rules": (100, 200, 0, 500, 600)}, "bad_type"),
]


@pytest.mark.parametrize("change, code", OPENINGS, ids=[repr(c)[:28] for c, _ in OPENINGS])
@pytest.mark.parametrize("seeds", [(), (9, 11)], ids=["no-seeds", "seeds"])
def test_an_opening_that_cannot_be_dealt_is_refused_with_or_without_seeds(change, code, seeds):
    given = {"table": "T", "stacks": [500, 50], "button": 0, "rules": RULES, **change}
    referee = Referee()
    assert deal_session(seeds=seeds, deal=referee, **given) == Dealt("rejected", code) and referee.calls == []


# first review (comment 8092010003): a table name the session entries refuse was dealt and reported complete
BAD_TABLES = [("", "bad_value"), (chr(0xD800), "unencodable"), (chr(0xDC00), "unencodable"),
              ("T" + chr(0xDFFF), "unencodable"), (7, "bad_type"), (None, "bad_type"), (b"T", "bad_type")]


@pytest.mark.parametrize("table, code", BAD_TABLES, ids=["empty", "high", "low", "low-inside", "int", "none", "bytes"])
@pytest.mark.parametrize("seeds", [(9,), (1, 11), ()], ids=["one", "boundary", "no-seeds"])
def test_a_table_name_the_session_would_refuse_is_refused_before_any_hand(table, code, seeds):
    found, referee = run([500, 50], 0, seeds, {}, table=table)
    assert found == Dealt("rejected", code) and found.hands == () and referee.calls == []
    if type(table) is str and table:
        assert table not in repr(found) + str(found)


@pytest.mark.parametrize("table", ["一号桌", "桌\U0001F0A1", "\U00020000", "T 1", "\x00"], ids=["chinese", "card", "cjk-b", "space", "nul"])
def test_a_table_name_the_session_takes_is_dealt_and_passes_its_whole_list_check(table):
    from database.referee_session import _texts

    found, referee = run(*SHORT, table=table)
    assert found.status == "complete" and len(referee.calls) == 2
    assert all(hand["table"] == table for hand in found.hands)
    converted, code = _texts("S", found.hands)
    assert not code and converted == texts(found)


def test_a_referee_that_cannot_be_called_is_refused():
    assert deal_session("T", [500, 50], 0, RULES, (9,), None) == Dealt("rejected", "bad_type")


# ------------------------------------------------- stopped at the hand at fault


def boom(report):
    raise RuntimeError("MARK-7 987654")


def shifted(report):
    stacks = list(report["stacks"])
    stacks[0], stacks[1] = stacks[0] + 1, stacks[1] - 1  # the total is what it was
    return {**report, "stacks": tuple(stacks)}


SPOILT = [
    (boom, "deal_failed"), (shifted, None), (lambda report: None, "bad_type"),
    (lambda report: {**report, "extra": 1}, None), (lambda report: {**report, "rake": report["rake"] + 1}, None),
    (lambda report: {**report, "history": report["history"][:-1]}, None),
    (lambda report: {**report, "board": ("As",)}, None), (lambda report: [report], "bad_type"),
]


@pytest.mark.parametrize("spoil, code", SPOILT, ids=["raises", "shifted", "none", "extra", "rake", "short", "board", "list"])
def test_a_second_hand_that_fails_or_is_not_the_hand_played_stops_there_with_nothing_to_write(spoil, code):
    stacks, button, seeds, script = THREE
    found, referee = run(stacks, button, seeds, script, spoil={2: spoil})
    assert (found.status, found.hand_no, found.hands) == ("rejected", 2, ())
    assert [call[0] for call in referee.calls] == [1, 2]  # no second try, and the third hand is not asked for
    assert found.code == code if code else found.code not in ("complete", "segment_boundary", "deal_failed")
    assert "MARK" not in repr(found) + str(found) and "987654" not in repr(found)


def test_the_three_hands_unspoilt_are_complete():
    found, referee = run(*THREE)
    assert found.status == "complete" and len(found.hands) == 3 and [c[2] for c in referee.calls] == [0, 1, 2]


def test_a_first_hand_that_fails_asks_for_no_other():
    found, referee = run(*THREE, spoil={1: boom})
    assert found == Dealt("rejected", "deal_failed", 1) and len(referee.calls) == 1


def test_a_report_of_another_seed_that_reads_differently_is_refused():
    lying = Referee()
    real = lying.__call__

    def other(hand_no, stacks, button, *, rules, deal_seed):
        return real(hand_no, stacks, button, rules=rules, deal_seed=deal_seed + 2)  # the board differs

    found = deal_session("T", [500, 50], 0, RULES, (9,), other)
    assert (found.status, found.hand_no, found.hands) == ("rejected", 1, ())


# --------------------------------------------- what the referee is given, and keeps


def test_the_referee_is_given_that_hand_only():
    seen = []

    def deal(*args, **kwargs):
        seen.append((args, sorted(kwargs)))
        return played(args[1], kwargs["deal_seed"], kwargs["rules"], [], button=args[2])

    assert deal_session("T", [500, 50], 0, RULES, (9, 11, 13), deal).status == "segment_boundary"
    assert seen == [((1, [500, 50], 0), ["deal_seed", "rules"]), ((2, [450, 95], 1), ["deal_seed", "rules"])]


def test_a_referee_that_reuses_its_containers_changes_no_earlier_hand():
    kept, given = {}, []

    def deal(hand_no, stacks, button, *, rules, deal_seed):
        report = played(stacks, deal_seed, rules, THREE[3][hand_no], button=button)
        given.append(stacks)
        for stale in given:
            stale[:] = [1, 1, 1]  # what it was handed, written over
        kept.clear()  # one dict used again for every hand
        kept.update({name: list(value) for name, value in report.items() if name != "rake"}, rake=report["rake"])
        return kept

    found = deal_session("T", THREE[0], THREE[1], RULES, THREE[2], deal)
    assert found.status == "complete" and texts(found) == texts(run(*THREE)[0])
    assert len({id(hand["report"]) for hand in found.hands}) == 3 and len({id(hand["stacks"]) for hand in found.hands}) == 3
    kept["stacks"][0] = 999999
    assert texts(found) == texts(run(*THREE)[0])


def test_a_report_changed_by_the_referee_after_it_returned_is_not_the_one_kept():
    late = []

    def deal(hand_no, stacks, button, *, rules, deal_seed):
        for report in late:
            report["stacks"] = (0, 0, 0)
        late.append(played(stacks, deal_seed, rules, THREE[3][hand_no], button=button))
        return late[-1]

    found = deal_session("T", THREE[0], THREE[1], RULES, THREE[2], deal)
    assert found.status == "complete" and texts(found) == texts(run(*THREE)[0])


def test_other_rules_are_handed_on_and_kept_for_every_hand():
    ante = replace(RULES, ante=25)
    found, referee = run([1000] * 3, 0, (1, 2), THREE[3], rules=ante)
    assert found.status == "complete" and all(hand["rules"] == ante for hand in found.hands)
    assert all(call[3] == ante for call in referee.calls)


def test_printing_a_result_shows_no_seed_no_stack_and_no_card():
    found, _ = run([500, 50], 0, (987654, 11), {}, table="Table-SYNTHETIC")
    text = repr(found) + str(found)
    assert found.hands and not any(word in text for word in ("987654", "SYNTHETIC", "450", "history", "board"))


# ---------------------------------------------------- the hands are the input of D02-04D


@pytest.mark.parametrize("case", [SIX, SHORT, THREE], ids=["six", "short", "three"])
def test_the_hands_pass_the_whole_list_check_of_the_session(case):
    from database.referee_session import _texts

    found, _ = run(*case)
    converted, code = _texts("S", found.hands)
    assert not code and converted == texts(found)
    assert all(sorted(hand) == sorted(("table", "hand_no", "stacks", "button", "rules", "seed", "report"))
               for hand in found.hands)
