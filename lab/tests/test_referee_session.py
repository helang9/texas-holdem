"""D02-04D: a session's expected hands against a store's, by one read and no write.

Cases from Issue #1, comment 8086769104. The store here is the read-only
stand-in of test_referee_lookup.py; the same cases on the SQLite store are in
test_referee_session_store.py.
"""

import copy
from collections import UserString
from dataclasses import fields

import pytest

from database.referee_session import Check, check_session

from .test_referee_lookup import Shelf
from .test_referee_submit import HALF, HAND_ONE, HAND_TWO, record_of

MATCHED, UNKNOWN = Check("matched", "matched"), Check("unconfirmed", "outcome_unknown")
SEED_TWO = {**HAND_ONE, "seed": 2}  # the same folds, stacks and net under another deck


def conflict(n):
    return Check("conflict", "hand_conflict", n)


def missing(n):
    return Check("missing", "hand_missing", n)


def extra(n):
    return Check("extra", "hand_extra", n)


def check(store, hands, session_id="S"):
    """One check; whatever is given must come back unchanged."""
    given = copy.deepcopy(hands)
    found = check_session(store, session_id, given)
    assert given == hands
    return found


def held(*hands):
    return [record_of(hand) for hand in hands]


def test_the_answer_holds_a_status_a_code_and_a_hand_number_and_nothing_else():
    assert [f.name for f in fields(Check)] == ["status", "code", "hand_no"]


# ------------------------------------------------------------ the comparison


def test_nothing_expected_and_nothing_held_is_matched():
    store = Shelf([])
    assert check(store, []) == MATCHED and check(store, ()) == MATCHED and store.reads == ["S", "S"]


@pytest.mark.parametrize("stored, answer", [((), missing(1)), ((HAND_ONE,), missing(2)), ((HAND_ONE, HAND_TWO), MATCHED)],
                         ids=["none", "one", "two"])
def test_two_hands_expected_against_none_one_and_two_held(stored, answer):
    store = Shelf(held(*stored))
    assert check(store, [HAND_ONE, HAND_TWO]) == answer and store.reads == ["S"]


def test_a_tuple_of_hands_is_taken_as_a_list_is():
    assert check(Shelf(held(HAND_ONE, HAND_TWO)), (HAND_ONE, HAND_TWO)) == MATCHED


def test_two_held_and_only_the_first_expected_is_one_too_many():
    assert check(Shelf(held(HAND_ONE, HAND_TWO)), [HAND_ONE]) == extra(2)


def test_nothing_expected_and_one_held_is_one_too_many():
    assert check(Shelf(held(HAND_ONE)), []) == extra(1)


def test_a_first_hand_under_another_seed_is_found_though_the_last_is_the_same():
    store = Shelf(held(HAND_ONE, HAND_TWO))
    assert record_of(SEED_TWO)["seats"] == record_of(HAND_ONE)["seats"]  # nothing of the outcome differs
    assert check(store, [SEED_TWO, HAND_TWO]) == conflict(1)
    assert check(store, [SEED_TWO]) == conflict(1)  # before the hand too many
    assert store.reads == ["S", "S"]


def test_a_difference_comes_before_a_missing_hand():
    assert check(Shelf(held(HAND_ONE)), [SEED_TWO, HAND_TWO]) == conflict(1)


def test_the_second_hand_alone_differing_is_named():
    stored = held(HAND_ONE, HAND_TWO)
    stored[1]["seed"] = 4
    assert check(Shelf(stored), [HAND_ONE, HAND_TWO]) == conflict(2)


def test_the_session_asked_for_is_the_one_read():
    store = Shelf([])
    name = "一号" + chr(0x1F600)
    assert check(store, [HAND_ONE], session_id=name) == missing(1) and store.reads == [name]


# ----------------------------------------------------- refused, nothing read

BAD_REPORT = {**HAND_TWO["report"], "raise_opportunities": (0, 2, 1)}
SECOND = [
    ({"hand_no": 1}, "hand_number_gap"), ({"hand_no": 3}, "hand_number_gap"), ({"hand_no": True}, "bad_type"),
    ({"hand_no": 2.0}, "bad_type"), ({"hand_no": "2"}, "bad_type"), ({"table": "U"}, "table_mismatch"),
    ({"table": ""}, "bad_value"), ({"table": HALF}, "unencodable"), ({"table": 7}, "bad_type"),
    ({"report": BAD_REPORT}, "result_mismatch"), ({"report": None}, None), ({"stacks": [1300, 900]}, None),
    ({"extra": 1}, "unknown_field"),
]


@pytest.mark.parametrize("change, code", SECOND, ids=[str(i) for i in range(len(SECOND))])
def test_a_second_hand_that_cannot_be_used_refuses_the_whole_list_without_a_read(change, code):
    store = Shelf(held(HAND_ONE, HAND_TWO))
    found = check(store, [HAND_ONE, {**HAND_TWO, **change}])
    assert found.status == "rejected" and found.hand_no is None and store.reads == []
    assert code is None or found.code == code


LISTS = [
    (None, "bad_type"), ("ab", "bad_type"), ({1: HAND_ONE}, "bad_type"), (iter([HAND_ONE]), "bad_type"),
    ([None], "bad_type"), ([[HAND_ONE]], "bad_type"), ([tuple(HAND_ONE.items())], "bad_type"),
    ([{k: v for k, v in HAND_ONE.items() if k != "seed"}], "missing_field"), ([{**HAND_ONE, "hand_no": 0}], "hand_number_gap"),
    ([{**HAND_ONE, "hand_no": 2}], "hand_number_gap"), ([HAND_TWO], "hand_number_gap"), ([HAND_ONE, HAND_ONE], "hand_number_gap"),
    ([{**HAND_ONE, "hand_no": True}], "bad_type"), ([{**HAND_ONE, "hand_no": False}], "bad_type"),
]


@pytest.mark.parametrize("hands, code", LISTS, ids=[str(i) for i in range(len(LISTS))])
def test_a_list_that_cannot_be_used_is_refused_without_a_read(hands, code):
    store = Shelf(held(HAND_ONE, HAND_TWO))
    assert check_session(store, "S", hands) == Check("rejected", code) and store.reads == []


# first review (comment 8087765114): a field name that equals a field's name and is not a plain string


class Name(str):
    """A string of another class."""


@pytest.mark.parametrize("position", [0, 1], ids=["only-hand", "second-hand"])
@pytest.mark.parametrize("field", sorted(HAND_ONE))
@pytest.mark.parametrize("other", [UserString, Name], ids=["UserString", "str-subclass"])
def test_a_field_name_that_is_not_a_plain_string_refuses_the_list_without_a_read(position, field, other):
    hands = [HAND_ONE, HAND_TWO][: position + 1]
    odd = {(other(name) if name == field else name): value for name, value in hands[position].items()}
    assert set(odd) == set(hands[position]) and type(odd) is dict  # the seven names, to all appearances
    given = [*hands[:position], odd]
    kept = [dict(hand) for hand in given]
    store = Shelf(held(*hands))
    assert check_session(store, "S", given) == Check("rejected", "bad_type") and store.reads == []
    assert [dict(hand) for hand in given] == kept and [type(k) for k in odd] == [type(k) for k in kept[position]]
    assert check(store, hands) == MATCHED and store.reads == ["S"]  # with plain names the same store is checked


@pytest.mark.parametrize("name, code", [("", "bad_value"), (HALF, "unencodable"), (None, "bad_type"), (7, "bad_type")])
def test_a_session_name_that_cannot_be_used_is_refused_without_a_read(name, code):
    store = Shelf([])
    assert check(store, [], session_id=name) == Check("rejected", code) and store.reads == []


# ---------------------------------------------- a read that cannot be relied on

UNRELIABLE = [
    ValueError("session does not check out at hand[2] MARK-7"), RuntimeError("MARK-7"),
    None, "MARK-7", (), {1: "MARK-7"},
    ["MARK-7"], [None], held(HAND_TWO), held(HAND_ONE, HAND_ONE), held(HAND_ONE) + ["MARK-7"],
    held(HAND_ONE, HAND_TWO) + [None],  # even beyond what is expected
    [{**record_of(HAND_ONE), "hand_no": True}], [{**record_of(HAND_ONE), "seed": {1, 2}}],
]


@pytest.mark.parametrize("stored", UNRELIABLE, ids=[str(i) for i in range(len(UNRELIABLE))])
@pytest.mark.parametrize("hands", [[HAND_ONE], [HAND_ONE, HAND_TWO]], ids=["one", "two"])
def test_a_failed_or_unreadable_read_says_nothing_of_any_hand(stored, hands):
    store = Shelf(stored)
    found = check(store, hands)
    assert found == UNKNOWN and found.hand_no is None and store.reads == ["S"]  # read once, and not again
    assert "MARK" not in repr(found) + str(found)


def test_an_interruption_is_not_swallowed():
    with pytest.raises(KeyboardInterrupt):
        check(Shelf(KeyboardInterrupt()), [HAND_ONE])


def test_no_answer_shows_a_card_a_seed_or_a_name():
    answers = [
        check(Shelf(held(HAND_ONE)), [{**HAND_ONE, "seed": 987654}], session_id="Session-SYNTHETIC"),
        check(Shelf([]), [{**HAND_ONE, "seed": 987654}], session_id="Session-SYNTHETIC"),
        check(Shelf(held(HAND_ONE, HAND_TWO)), [HAND_ONE], session_id="Session-SYNTHETIC"),
        check(Shelf(None), [{**HAND_ONE, "seed": 987654}], session_id="Session-SYNTHETIC"),
        check(Shelf([]), [{**HAND_ONE, "seed": 987654, "hand_no": 5}], session_id="Session-SYNTHETIC"),
    ]
    assert [a.status for a in answers] == ["conflict", "missing", "extra", "unconfirmed", "rejected"]
    text = "".join(repr(a) + str(a) for a in answers)
    assert "SYNTHETIC" not in text and "987654" not in text
    assert not any(card in text for card in record_of(HAND_ONE)["deck"])
