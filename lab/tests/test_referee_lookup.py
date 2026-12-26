"""D02-04C: one referee hand looked for in a store, by one read and no write.

Cases from Issue #1, comment 8085701574. The store here is a stand-in that
counts its reads and fails the test if anything else is asked of it; the same
cases on the SQLite store are in test_referee_lookup_store.py.
"""

import copy
from dataclasses import fields

import pytest

from database.referee_lookup import Lookup, find_hand

from .test_referee_submit import HALF, HAND_ONE, HAND_TWO, record_of

MATCHED, ABSENT = Lookup("matched", "matched"), Lookup("absent", "absent")
CONFLICT, UNKNOWN = Lookup("conflict", "hand_conflict"), Lookup("unconfirmed", "outcome_unknown")


class Shelf:
    """A store that can only be read: every read is counted, and nothing else exists on it."""

    def __init__(self, hands=()):
        self.reads, self.hands = [], hands

    def records(self, session_id):
        self.reads.append(session_id)
        if isinstance(self.hands, BaseException):
            raise self.hands
        return copy.deepcopy(self.hands)

    def __getattr__(self, name):  # submit, audit, count, the connection: none of them may be touched
        raise AssertionError(f"the store was asked for {name}")


def look(store, hand=HAND_ONE, session_id="S", **changes):
    """One lookup; whatever is given must come back unchanged."""
    given = {**copy.deepcopy(hand), **changes}
    kept = copy.deepcopy(given)
    found = find_hand(store, session_id, **given)
    assert given == kept
    return found


def both():
    return [record_of(HAND_ONE), record_of(HAND_TWO)]


# ------------------------------------------------------- found or not found


def test_the_answer_holds_a_status_and_a_code_and_nothing_else():
    assert [f.name for f in fields(Lookup)] == ["status", "code"]


def test_an_empty_session_holds_no_first_hand():
    store = Shelf([])
    assert look(store) == ABSENT and store.reads == ["S"]


def test_with_only_the_first_hand_the_second_is_absent_and_the_first_matched():
    store = Shelf([record_of(HAND_ONE)])
    assert look(store, HAND_TWO) == ABSENT and look(store) == MATCHED
    assert store.reads == ["S", "S"]  # one read for each question


def test_each_of_two_hands_is_matched_under_its_own_number():
    store = Shelf(both())
    assert look(store) == MATCHED and look(store, HAND_TWO) == MATCHED
    assert look(store, HAND_TWO, hand_no=3) == ABSENT  # the same report under a number nothing is stored at
    assert store.reads == ["S"] * 3


def test_another_seed_for_the_same_hand_is_a_conflict():
    store = Shelf(both())
    assert look(store, seed=2) == CONFLICT and store.reads == ["S"]  # the fold report converts under any seed


def test_another_table_for_the_same_hand_is_a_conflict():
    store = Shelf(both())
    assert look(store, table="U") == CONFLICT and store.reads == ["S"]


def test_the_second_hand_asked_for_as_the_first_is_a_conflict():
    store = Shelf(both())
    assert look(store, HAND_TWO, hand_no=1) == CONFLICT


def test_the_session_asked_for_is_the_one_read():
    store = Shelf([])
    assert look(store, session_id="一号" + chr(0x1F600)) == ABSENT and store.reads == ["一号" + chr(0x1F600)]


# ----------------------------------------------------- refused, nothing read

BAD_REPORT = {**HAND_ONE["report"], "raise_opportunities": (2, 1, 1)}
REFUSED = [
    ({"hand_no": 0}, "bad_value"), ({"hand_no": -1}, "bad_value"), ({"hand_no": True}, "bad_type"),
    ({"hand_no": False}, "bad_type"), ({"hand_no": 1.0}, "bad_type"), ({"hand_no": "1"}, "bad_type"),
    ({"hand_no": None}, "bad_type"), ({"table": ""}, "bad_value"), ({"table": HALF}, "unencodable"),
    ({"table": 7}, "bad_type"), ({"session_id": ""}, "bad_value"), ({"session_id": HALF}, "unencodable"),
    ({"session_id": None}, "bad_type"), ({"report": BAD_REPORT}, "result_mismatch"),
    ({"stacks": [1000, 1000]}, None), ({"report": None}, None),
]


@pytest.mark.parametrize("change, code", REFUSED, ids=[str(i) for i in range(len(REFUSED))])
def test_what_cannot_be_asked_is_refused_without_a_read(change, code):
    store = Shelf(both())
    found = look(store, **change)
    assert found.status == "rejected" and store.reads == []
    assert code is None or found.code == code


def test_hand_number_nought_does_not_reach_the_last_hand():
    store = Shelf([record_of(HAND_ONE), {**record_of(HAND_ONE), "hand_no": 0}])  # even if one were there
    assert look(store, hand_no=0) == Lookup("rejected", "bad_value") and store.reads == []


# ---------------------------------------------- a read that cannot be relied on

UNRELIABLE = [
    ValueError("session does not check out at hand[2] MARK-7"), RuntimeError("MARK-7"), KeyError("MARK-7"),
    None, "MARK-7", (), {1: "MARK-7"}, 7,
    ["MARK-7"], [None], [record_of(HAND_TWO)], [{**record_of(HAND_ONE), "hand_no": True}],
    [{k: v for k, v in record_of(HAND_ONE).items() if k != "hand_no"}], [{**record_of(HAND_ONE), "seed": {1, 2}}],
]


@pytest.mark.parametrize("hands", UNRELIABLE, ids=[str(i) for i in range(len(UNRELIABLE))])
def test_a_failed_or_unreadable_read_is_not_taken_for_a_missing_hand(hands):
    store = Shelf(hands)
    found = look(store)
    assert found == UNKNOWN and store.reads == ["S"]  # read once, and not again
    assert "MARK" not in repr(found) + str(found)


def test_an_interruption_is_not_swallowed():
    store = Shelf(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        look(store)


@pytest.mark.parametrize("answer", [MATCHED, ABSENT, CONFLICT, UNKNOWN, Lookup("rejected", "bad_value")])
def test_no_answer_shows_a_card_a_seed_or_a_name(answer):
    stores = {"matched": Shelf(both()), "absent": Shelf([]), "conflict": Shelf(both()), "unconfirmed": Shelf(None),
              "rejected": Shelf(both())}
    changes = {"conflict": {"seed": 987654}, "rejected": {"hand_no": 0, "seed": 987654}}.get(answer.status, {})
    found = look(stores[answer.status], session_id="Session-SYNTHETIC", **changes)
    assert found == answer
    text = repr(found) + str(found)
    assert "SYNTHETIC" not in text and "987654" not in text
    assert not any(card in text for card in record_of(HAND_ONE)["deck"])
