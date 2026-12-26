"""D02-04E: the first missing hand of a session written after a check, one at a call.

Cases from Issue #1, comment 8088813595. The store here is a stand-in that
keeps hands in a list and counts reads and submissions; the same cases on the
SQLite store are in test_referee_resume_store.py.
"""

import copy
from dataclasses import fields

import pytest

from database.referee_resume import Step, advance_session

from .test_referee_session import SEED_TWO
from .test_referee_submit import HAND_ONE, HAND_TWO, Answer, record_of

PLAN = [HAND_ONE, HAND_TWO]
MATCHED = Step("matched", "matched")
UNKNOWN_UNSENT = Step("unconfirmed", "outcome_unknown")
UNKNOWN_SENT = Step("unconfirmed", "outcome_unknown", None, True)


def advanced(n):
    return Step("advanced", "advanced", n, True)


class Ledger:
    """Hands in a list. Reads and submissions are counted; each may be made to misbehave."""

    def __init__(self, *hands, answer=None, keep=True, reads=None):
        self.hands = [record_of(hand) for hand in hands]
        self.read, self.sent = 0, []
        self.answer, self.keep, self.reads = answer, keep, reads or {}

    def records(self, session_id):
        self.read += 1
        fault = self.reads.get(self.read)
        if isinstance(fault, BaseException):
            raise fault
        return copy.deepcopy(self.hands if fault is None else fault)

    def submit(self, session_id, record):
        self.sent.append(copy.deepcopy(record))
        if isinstance(self.answer, BaseException):
            raise self.answer
        if self.keep:
            self.hands.append(copy.deepcopy(record))
        return self.answer or Answer("accepted", "accepted")

    def __getattr__(self, name):
        raise AssertionError(f"the store was asked for {name}")


def advance(store, hands=PLAN, session_id="S"):
    """One call; whatever is given must come back unchanged."""
    given = copy.deepcopy(hands)
    found = advance_session(store, session_id, given)
    assert given == hands
    return found


def counts(store):
    return store.read, len(store.sent)


def test_the_answer_holds_a_status_a_code_a_hand_number_and_whether_it_wrote():
    assert [f.name for f in fields(Step)] == ["status", "code", "hand_no", "submitted"]


# ------------------------------------------------------------ one hand a call


def test_three_calls_on_an_empty_store_write_the_first_then_the_second_then_nothing():
    store = Ledger()
    assert advance(store) == advanced(1) and counts(store) == (2, 1)
    assert advance(store) == advanced(2) and counts(store) == (4, 2)
    assert advance(store) == MATCHED and counts(store) == (5, 2)
    assert store.hands == [record_of(HAND_ONE), record_of(HAND_TWO)] == store.sent


def test_the_hand_written_is_the_first_one_missing_and_no_other():
    store = Ledger(HAND_ONE)
    assert advance(store) == advanced(2) and store.sent == [record_of(HAND_TWO)]


def test_nothing_expected_of_an_empty_store_is_matched_and_writes_nothing():
    store = Ledger()
    assert advance(store, []) == MATCHED and counts(store) == (1, 0)


def test_a_plan_of_one_hand_is_advanced_once_and_then_matched():
    store = Ledger()
    assert advance(store, [HAND_ONE]) == advanced(1) and advance(store, [HAND_ONE]) == MATCHED
    assert counts(store) == (3, 1)


# --------------------------------------------------- the check stops the write


def test_a_first_hand_stored_under_another_seed_stops_the_second_from_being_written():
    store = Ledger(SEED_TWO)
    assert advance(store) == Step("conflict", "hand_conflict", 1) and counts(store) == (1, 0)


def test_a_hand_too_many_in_the_store_stops_everything():
    store = Ledger(HAND_ONE, HAND_TWO)
    assert advance(store, [HAND_ONE]) == Step("extra", "hand_extra", 2) and counts(store) == (1, 0)


@pytest.mark.parametrize("fault", [ValueError("session does not check out at hand[2] MARK-7"), 7, "MARK-7",
                                   ["MARK-7"]], ids=["raises", "number", "text", "junk"])
def test_a_first_read_that_cannot_be_relied_on_stops_everything(fault):
    store = Ledger(HAND_ONE, reads={1: fault})
    found = advance(store)
    assert found == UNKNOWN_UNSENT and counts(store) == (1, 0) and "MARK" not in repr(found)


BAD_REPORT = {**HAND_TWO["report"], "raise_opportunities": (0, 2, 1)}


@pytest.mark.parametrize("change", [{"hand_no": 1}, {"hand_no": 3}, {"hand_no": True}, {"table": "U"},
                                    {"report": BAD_REPORT}], ids=["twice", "gap", "bool", "table", "report"])
def test_an_unusable_second_hand_keeps_even_the_first_from_being_written(change):
    store = Ledger()
    found = advance(store, [HAND_ONE, {**HAND_TWO, **change}])
    assert found.status == "rejected" and (found.hand_no, found.submitted) == (None, False)
    assert counts(store) == (0, 0)


@pytest.mark.parametrize("hands", [None, "ab", [None], [HAND_TWO]], ids=["none", "text", "item", "from-two"])
def test_an_unusable_list_is_refused_without_a_read_or_a_write(hands):
    store = Ledger()
    assert advance_session(store, "S", hands).status == "rejected" and counts(store) == (0, 0)


def test_an_unusable_session_name_is_refused_without_a_read_or_a_write():
    store = Ledger()
    assert advance(store, session_id="") == Step("rejected", "bad_value") and counts(store) == (0, 0)


# ---------------------------------------- a submission that is not plainly stored

OTHER = [
    (Answer("duplicate_ignored", "duplicate_ignored"), Step("duplicate_ignored", "duplicate_ignored", None, True)),
    (Answer("conflict", "hand_conflict", "seed"), Step("conflict", "hand_conflict", None, True)),
    (Answer("rejected", "hand_number_gap", "hand_no"), Step("rejected", "hand_number_gap", None, True)),
    (Answer("rejected", "source_unverifiable", "transaction"), Step("rejected", "source_unverifiable", None, True)),
    (Answer("rejected", "session_blocked", "hand[1].seats[0]"), Step("rejected", "session_blocked", None, True)),
    (Answer("accepted", "hand_number_gap", "hand_no"), UNKNOWN_SENT),
    (Answer("stored", "MARK-7"), UNKNOWN_SENT),
    (OSError("disk I/O error MARK-7"), UNKNOWN_SENT),
]


@pytest.mark.parametrize("answer, step", OTHER, ids=[str(i) for i in range(len(OTHER))])
def test_any_other_answer_of_the_submission_is_kept_and_claims_no_progress(answer, step):
    store = Ledger(HAND_ONE, answer=answer, keep=False)
    found = advance(store)
    assert found == step and found.hand_no is None and counts(store) == (1, 1)  # no second read, no second try
    assert "MARK" not in repr(found)


def test_said_to_be_stored_and_not_there_is_not_progress():
    store = Ledger(HAND_ONE, keep=False)
    assert advance(store) == UNKNOWN_SENT and counts(store) == (2, 1)


def test_a_second_check_that_fails_is_not_progress():
    store = Ledger(HAND_ONE, reads={2: OSError("disk I/O error MARK-7")})
    found = advance(store)
    assert found == UNKNOWN_SENT and counts(store) == (2, 1) and "MARK" not in repr(found)


AFTER = [
    [record_of(HAND_ONE)],  # still missing the hand just written
    [record_of(HAND_ONE), record_of({**HAND_TWO, "seed": 4})],  # another hand under its number
    [record_of(SEED_TWO), record_of(HAND_TWO)],  # an earlier hand no longer the same
    [],  # fewer than before
    "MARK-7",
]


@pytest.mark.parametrize("after", AFTER, ids=["missing", "other", "earlier", "fewer", "junk"])
def test_a_second_check_that_finds_anything_but_this_one_hand_more_is_not_progress(after):
    store = Ledger(HAND_ONE, reads={2: after})
    assert advance(store) == UNKNOWN_SENT and counts(store) == (2, 1)


def test_one_hand_more_than_the_one_written_is_not_progress_either():
    store = Ledger(reads={2: [record_of(HAND_ONE), record_of(HAND_TWO)]})  # after hand 1, hand 2 is there as well
    assert advance(store) == UNKNOWN_SENT and counts(store) == (2, 1)


def test_an_interruption_is_not_swallowed():
    store = Ledger(HAND_ONE, answer=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        advance(store)
    assert len(store.sent) == 1


def test_no_answer_shows_a_card_a_seed_or_a_name():
    plan = [{**HAND_ONE, "seed": 987654}]
    answers = [
        advance(Ledger(), plan, session_id="Session-SYNTHETIC"),
        advance(Ledger(HAND_ONE), plan, session_id="Session-SYNTHETIC"),
        advance(Ledger(answer=OSError("Session-SYNTHETIC 987654")), plan, session_id="Session-SYNTHETIC"),
        advance(Ledger(answer=Answer("conflict", "hand_conflict", "seed"), keep=False), plan, session_id="Session-SYNTHETIC"),
    ]
    assert [a.status for a in answers] == ["advanced", "conflict", "unconfirmed", "conflict"]
    text = "".join(repr(a) + str(a) for a in answers)
    assert "SYNTHETIC" not in text and "987654" not in text
    assert not any(card in text for card in record_of(HAND_ONE)["deck"])
