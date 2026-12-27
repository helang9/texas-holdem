"""D02-04B: one referee hand converted and handed to a store, at most once.

Cases from Issue #1, comment 8081499607. The store here is a stand-in that
counts its calls; the same cases on the SQLite store are in
test_referee_submit_store.py. Virtual cents; expected values written by hand.
"""

import copy
import sqlite3
from dataclasses import dataclass

import pytest

from database.hand_record import dumps
from database.referee_record import audit_record
from database.referee_submit import Submission, _possible, submit_hand

from .test_referee_record import FOLDS, RULES, changed

# the second hand of the task: (1300, 900, 800), button 1, so seat 2 posts 100 and seat 0 posts 200; seats 1 and
# 2 fold in turn. Seat 0 gets back the 100 nobody called and wins 200.
SECOND = {
    "history": (
        (0, 2, "sb", 100, 100, 100), (0, 0, "bb", 200, 200, 300),
        (0, 1, "fold", 0, 0, 300), (0, 2, "fold", 0, 100, 300),
    ),
    "board": (), "rake": 0,
    "stacks": (1400, 900, 700), "awards": (200, 0, 0), "refunds": (100, 0, 0), "net": (100, 0, -100),
    "raise_opportunities": (0, 1, 1), "raises": (0, 0, 0),
}
HAND_ONE = {"table": "T", "hand_no": 1, "stacks": [1000, 1000, 1000], "button": 0, "rules": RULES, "seed": 1,
            "report": FOLDS}
HAND_TWO = {"table": "T", "hand_no": 2, "stacks": [1300, 900, 800], "button": 1, "rules": RULES, "seed": 3,
            "report": SECOND}
HALF = chr(0xD83D)  # half of a surrogate pair: not a character, and not writable as UTF-8


@dataclass(frozen=True)
class Answer:
    status: str
    code: str
    path: str = ""


class Counting:
    """A store that only counts: every call is kept, and the answer is whatever was set."""

    def __init__(self, answer=Answer("accepted", "accepted")):
        self.calls, self.answer = [], answer

    def submit(self, session_id, record):
        self.calls.append((session_id, copy.deepcopy(record)))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


def send(store, session_id="S", **changes):
    """One submission; whatever is given must come back unchanged."""
    given = {**copy.deepcopy(HAND_ONE), **changes}
    kept = copy.deepcopy(given)
    found = submit_hand(store, session_id, **given)
    assert given == kept
    return found


def record_of(hand):
    return audit_record(**hand).record


# --------------------------------------------------------------- one call


def test_a_true_hand_is_submitted_once_with_the_record_of_the_conversion():
    store = Counting()
    assert send(store) == Submission("accepted", "accepted", "", True)
    assert store.calls == [("S", record_of(HAND_ONE))]
    assert send(store, **HAND_TWO) == Submission("accepted", "accepted", "", True)
    assert store.calls[1] == ("S", record_of(HAND_TWO)) and len(store.calls) == 2


def test_the_second_hand_as_the_task_gives_it():
    record = record_of(HAND_TWO)
    assert [(row["contributed"], row["refunded"], row["won"], row["stack_after"]) for row in record["seats"]] == [
        (200, 100, 200, 1400), (0, 0, 0, 900), (100, 0, 0, 700)]
    assert record["rake"] == 0 and record["board"] == [] and record["button"] == 1


ANSWERS = [
    Answer("accepted", "accepted"), Answer("duplicate_ignored", "duplicate_ignored"),
    Answer("conflict", "hand_conflict", "seed"), Answer("rejected", "hand_number_gap", "hand_no"),
    Answer("rejected", "session_blocked", "hand[1].seats[0].won"), Answer("rejected", "table_mismatch", "table"),
    Answer("rejected", "source_unverifiable", "transaction"), Answer("rejected", "out_of_range", "hand_no"),
]


@pytest.mark.parametrize("answer", ANSWERS, ids=[a.code for a in ANSWERS])
def test_what_the_store_answers_is_passed_on_as_it_is(answer):
    store = Counting(answer)
    assert send(store) == Submission(answer.status, answer.code, answer.path, True)
    assert len(store.calls) == 1  # no second try, whatever the answer


# ------------------------------------------------- refused before the store


CONVERSION = [
    ({"report": changed("folds", raise_opportunities=(1, 1, 0))}, "result_mismatch", "report.raise_opportunities[1]"),
    ({"report": changed("folds", stacks=(1299, 901, 800), awards=(499, 1, 0), net=(299, -99, -200))},
     "result_mismatch", "report.stacks[0]"),
    ({"seed": None}, "bad_type", "seed"),
    ({"seed": 10 ** 4300}, "unwritable", "seed"),
    ({"button": 3}, "invalid_table", "button"),
    ({"hand_no": True}, "bad_type", "hand_no"),
    ({"report": None}, "bad_type", "report"),
]


@pytest.mark.parametrize("changes, code, path", CONVERSION, ids=[c[2] for c in CONVERSION])
def test_a_hand_that_does_not_convert_never_reaches_the_store(changes, code, path):
    store = Counting()
    assert send(store, **changes) == Submission("rejected", code, path, False)
    assert store.calls == []


NAMES = [("", "bad_value"), (None, "bad_type"), (7, "bad_type"), (b"S", "bad_type"), (HALF, "unencodable"),
         ("t" + HALF, "unencodable"), (chr(0xDE00) + chr(0xD83D), "unencodable"),
         (chr(0xD83D) + chr(0xDE00), "unencodable")]  # the two halves apart: found here, before the conversion


@pytest.mark.parametrize("value, code", NAMES, ids=[str(n) for n in range(len(NAMES))])
def test_a_name_that_cannot_be_filed_under_is_refused_before_anything_else(value, code):
    store = Counting()
    assert send(store, session_id=value) == Submission("rejected", code, "session_id", False)
    assert send(store, table=value) == Submission("rejected", code, "table", False)
    # the session is named first, and a name is looked at before the hand is
    assert send(store, session_id=value, table=value, seed=None) == Submission("rejected", code, "session_id", False)
    assert store.calls == []


@pytest.mark.parametrize("name", ["一号桌", chr(0x1F600), "T-1", " ", "é"])
def test_names_that_can_be_written_are_passed_on(name):
    store = Counting()
    assert send(store, session_id=name, table=name) == Submission("accepted", "accepted", "", True)
    assert store.calls[0][0] == name and store.calls[0][1]["table"] == name


# ----------------------------------------------------- a store that fails


FAILURES = [sqlite3.OperationalError("disk I/O error: seed 1 deck 5s"), RuntimeError("As Kd 987654"),
            UnicodeEncodeError("utf-8", HALF, 0, 1, "surrogates not allowed"), ValueError("987654")]


@pytest.mark.parametrize("failure", FAILURES, ids=[type(f).__name__ for f in FAILURES])
def test_a_store_that_raises_leaves_the_outcome_unknown(failure):
    store = Counting(failure)
    found = send(store)
    assert found == Submission("unconfirmed", "outcome_unknown", "store", True)
    assert len(store.calls) == 1  # called, and not called again
    for word in ("987654", "disk", "5s", "As", "surrogates"):
        assert word not in repr(found)


class Text(str):
    """A string of another class: not taken for a plain one."""


UNREADABLE = [
    None, "accepted", Answer("stored", "ok"), Answer("accepted", 7), Answer("accepted", "accepted", None),
    ("accepted", "accepted", ""),
    # first review (comment 8082609058): the three parts must agree
    Answer("accepted", "hand_number_gap", "hand_no"), Answer("rejected", "accepted"),
    Answer("duplicate_ignored", "hand_conflict", "seed"), Answer("accepted", "duplicate_ignored"),
    Answer("duplicate_ignored", "accepted"), Answer("accepted", "accepted", "hand_no"),
    Answer("duplicate_ignored", "duplicate_ignored", "seed"), Answer("conflict", "hand_number_gap", "hand_no"),
    Answer("rejected", "hand_conflict", "seed"), Answer("conflict", "accepted"), Answer("rejected", "duplicate_ignored"),
    Answer(Text("accepted"), "accepted"), Answer("accepted", Text("accepted")), Answer("accepted", "accepted", Text("")),
    Answer(True, "accepted"), Answer(b"accepted", "accepted"),
    # and neither the code nor the place may be anything but the store's own
    Answer("rejected", "hand_number_gap", "Session-SYNTHETIC"), Answer("rejected", "disk I/O error MARK-7", "hand_no"),
    Answer("rejected", "hand_number_gap", "session"), Answer("rejected", "hand_number_gap", "hand_no.987654"),
    Answer("rejected", "hand_number_gap", "hand[x]"), Answer("rejected", "hand_number_gap", "hand[1].seats[0]]"),
    Answer("rejected", "hand_number_gap", "hand_no "), Answer("rejected", "hand_number_gap", ".hand_no"),
    Answer("rejected", "hand_number_gap", "seats[01]"), Answer("rejected", "unknown_code", "hand_no"),
    Answer("rejected", "", "hand_no"), Answer("conflict", "hand_conflict", "Table-13579"),
    Answer("rejected", "session_blocked", "hand[1].S"), Answer("rejected", "HAND_NUMBER_GAP", "hand_no"),
    # second review (comment 8083667475): an index only on a list, and a fixed place for a fixed code
    Answer("conflict", "hand_conflict", "seed[987654]"), Answer("rejected", "hand_number_gap", "hand[987654]"),
    Answer("conflict", "hand_conflict", "table[13579]"), Answer("conflict", "hand_conflict", "hand_no[987654]"),
    Answer("conflict", "hand_conflict", "stacks[987654].seat"), Answer("conflict", "hand_conflict", "hand[987654]"),
    Answer("conflict", "hand_conflict", "rules.cap"), Answer("conflict", "hand_conflict", "source"),
    Answer("rejected", "hand_number_gap", "seed"), Answer("rejected", "hand_number_gap", ""),
    Answer("rejected", "hand_number_gap", "table"), Answer("rejected", "bad_table", "hand_no"),
    Answer("rejected", "table_mismatch", "stacks[13579]"), Answer("rejected", "bad_session", "hand_no"),
    Answer("rejected", "bad_text", "record"), Answer("rejected", "source_unverifiable", "hand[987654]"),
    Answer("rejected", "source_unverifiable", ""), Answer("rejected", "out_of_range", "seed"),
    Answer("rejected", "out_of_range", "deck[13579]"), Answer("rejected", "out_of_range", "table"),
    Answer("rejected", "session_blocked", "hand"), Answer("rejected", "session_blocked", "hand_no"),
    Answer("rejected", "session_blocked", "seats[987654]"), Answer("rejected", "session_blocked", "hand[1].hand[987654]"),
    Answer("rejected", "session_blocked", "hand[1].seed[987654]"), Answer("rejected", "session_blocked", "hand[1].source"),
    Answer("rejected", "session_blocked", "hand[1].seats[0].seats[987654]"),
    Answer("rejected", "session_blocked", "hand[1].stacks[0].seat"), Answer("rejected", "session_blocked", "hand[1].rules[987654]"),
    Answer("rejected", "session_blocked", "hand[1].seats[0].pot"), Answer("rejected", "session_blocked", "hand[1].actions[0].won"),
    Answer("rejected", "wrong_actor", "actions[0].street"), Answer("rejected", "wrong_actor", "forced[987654].seat"),
    Answer("rejected", "deck_mismatch", "deck"), Answer("rejected", "deck_mismatch", "board[13579]"),
    Answer("rejected", "result_mismatch", "seats[0].seat"), Answer("rejected", "result_mismatch", "seed"),
    Answer("rejected", "invalid_rules", "rules.cap"), Answer("rejected", "invalid_table", "button[987654]"),
    Answer("rejected", "unsupported_engine", "format"), Answer("rejected", "not_finished", "actions"),
    Answer("rejected", "bad_value", "rules[987654]"), Answer("rejected", "missing_field", "transaction"),
    # third review (comment 8084687613): HAND_ONE has three seats, two forced posts, three actions and no board
    Answer("conflict", "hand_conflict", "stacks[987654]"), Answer("conflict", "hand_conflict", "stacks[9]"),
    Answer("conflict", "hand_conflict", "stacks[4]"), Answer("conflict", "hand_conflict", "seats[4]"),
    Answer("conflict", "hand_conflict", "seats[5]"), Answer("conflict", "hand_conflict", "deck[52]"),
    Answer("conflict", "hand_conflict", "board[1]"), Answer("conflict", "hand_conflict", "board[5]"),
    Answer("conflict", "hand_conflict", "forced[3]"), Answer("conflict", "hand_conflict", "forced[11]"),
    Answer("conflict", "hand_conflict", "actions[4]"), Answer("conflict", "hand_conflict", "actions[987654]"),
    Answer("rejected", "out_of_range", "actions[0].action"), Answer("rejected", "out_of_range", "forced[0].action"),
    Answer("rejected", "out_of_range", "actions[987654].pot"), Answer("rejected", "out_of_range", "actions[3].pot"),
    Answer("rejected", "out_of_range", "actions[1].target"), Answer("rejected", "out_of_range", "forced[2].amount"),
    Answer("rejected", "out_of_range", "stacks[3]"), Answer("rejected", "out_of_range", "seats[3].won"),
    Answer("rejected", "out_of_range", "stacks[987654]"), Answer("rejected", "out_of_range", "seats[987654].seat"),
]


@pytest.mark.parametrize("answer", UNREADABLE, ids=[str(n) for n in range(len(UNREADABLE))])
def test_an_answer_that_is_not_one_of_the_stores_is_not_taken_for_one(answer):
    store = Counting(answer)
    found = send(store)
    assert found == Submission("unconfirmed", "outcome_unknown", "store", True)
    assert len(store.calls) == 1  # called once, and not again
    for word in ("SYNTHETIC", "MARK", "987654", "13579", "disk"):
        assert word not in repr(found) + str(found)


KEPT = [
    Answer("rejected", "session_blocked", "hand[1].seats[0]"), Answer("rejected", "session_blocked", "hand[12].deck[51]"),
    Answer("rejected", "session_blocked", "hand[1].actions[3].street_total"), Answer("rejected", "session_blocked"),
    Answer("rejected", "source_unverifiable", "source"), Answer("rejected", "bad_session"),
    Answer("rejected", "result_mismatch", "seats[2].stack_after"), Answer("rejected", "invalid_rules", "rules"),
    Answer("rejected", "missing_field", "rules.cap"), Answer("conflict", "hand_conflict", "stacks[1]"),
    Answer("conflict", "hand_conflict", "table"), Answer("conflict", "hand_conflict"),
    Answer("rejected", "bad_table", "table"), Answer("rejected", "session_blocked", "hand[9223372036854775807].record"),
    Answer("conflict", "hand_conflict", "seed"), Answer("conflict", "hand_conflict", "stacks[0]"),
    Answer("conflict", "hand_conflict", "seats[3]"), Answer("conflict", "hand_conflict", "rules"),
    Answer("conflict", "hand_conflict", "stacks[3]"), Answer("conflict", "hand_conflict", "deck[51]"),
    Answer("conflict", "hand_conflict", "board[0]"), Answer("conflict", "hand_conflict", "forced[2]"),
    Answer("conflict", "hand_conflict", "actions[3]"), Answer("conflict", "hand_conflict", "actions[0]"),
    Answer("rejected", "out_of_range", "stacks[2]"), Answer("rejected", "out_of_range", "actions[2].pot"),
    Answer("rejected", "out_of_range", "actions[0].target"),
    Answer("rejected", "out_of_range", "forced[1].amount"), Answer("rejected", "out_of_range", "seats[2].seat"),
    Answer("rejected", "out_of_range", "button"), Answer("rejected", "forced_mismatch", "forced[0].amount"),
    Answer("rejected", "session_blocked", "hand[1].stacks[9]"), Answer("rejected", "session_blocked", "hand[1].seats[9]"),
    Answer("rejected", "hand_number_gap", "hand_no"), Answer("rejected", "table_mismatch", "table"),
    Answer("rejected", "source_unverifiable", "transaction"), Answer("rejected", "out_of_range", "hand_no"),
    Answer("rejected", "out_of_range", "seats[1].won"), Answer("rejected", "out_of_range", "rules.cap"),
    Answer("rejected", "session_blocked", "hand[1]"), Answer("rejected", "session_blocked", "hand[1].seed"),
    Answer("rejected", "session_blocked", "hand[3].seats[2].won"), Answer("rejected", "session_blocked", "hand[2].rules.sb"),
    Answer("rejected", "wrong_actor", "actions[1].seat"), Answer("rejected", "history_mismatch", "actions[1].pot"),
    Answer("rejected", "result_mismatch", "board[0]"), Answer("rejected", "result_mismatch", "rake"),
    Answer("rejected", "invalid_table", ""), Answer("rejected", "invalid_table", "stacks[1]"),
    Answer("rejected", "unknown_field", ""), Answer("rejected", "bad_value", "deck[51]"),
    Answer("rejected", "forced_mismatch", "forced[2]"), Answer("rejected", "unsupported_engine", "evaluator"),
]


def test_a_first_difference_is_looked_for_no_further_than_the_shorter_list_and_the_ninth_seat():
    def may(place, **lists):
        return _possible("hand_conflict", place, lists)

    assert may("stacks[3]", stacks=[0] * 3) and may("stacks[3]", stacks=[0] * 4) and not may("stacks[4]", stacks=[0] * 3)
    assert may("stacks[8]", stacks=[0] * 8) and may("stacks[8]", stacks=[0] * 9) and not may("stacks[9]", stacks=[0] * 9)
    assert may("seats[8]", seats=[0] * 9) and not may("seats[9]", seats=[0] * 9)
    assert may("deck[51]", deck=[0] * 52) and not may("deck[52]", deck=[0] * 52)
    assert may("board[4]", board=[0] * 5) and not may("board[5]", board=[0] * 5)
    assert may("forced[10]", forced=[0] * 11) and not may("forced[11]", forced=[0] * 11)
    assert may("actions[60]", actions=[0] * 60) and not may("actions[61]", actions=[0] * 60)  # no limit but its own


@pytest.mark.parametrize("answer", KEPT, ids=[f"{a.code}-{a.path}" for a in KEPT])
def test_refusals_and_conflicts_of_the_stores_own_kind_are_kept_whole(answer):
    store = Counting(answer)
    assert send(store) == Submission(answer.status, answer.code, answer.path, True)
    assert len(store.calls) == 1


def test_an_interruption_is_not_swallowed():
    store = Counting(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        send(store)
    assert len(store.calls) == 1


# ------------------------------------------------------ what an answer holds


def test_no_answer_holds_the_hand_or_a_name():
    answers = [send(Counting(), session_id="Sess-987654", table="Table-13579"),
               send(Counting(Answer("conflict", "hand_conflict", "seed")), seed=2),
               send(Counting(), report=changed("folds", holes=("As", "Ah"))),
               send(Counting(RuntimeError("Table-13579"))), send(Counting(), table="Table-13579", seed=None)]
    for found in answers:
        assert tuple(vars(found)) == ("status", "code", "path", "submitted")
        text = repr(found) + str(found)
        for word in ("987654", "13579", "As", "deck", "holes", *dumps(record_of(HAND_ONE))[1:40].split('"')[1:2]):
            assert word not in text


def test_the_store_is_given_nothing_but_the_one_call():
    class Bare:
        def __init__(self):
            self.calls = 0

        def submit(self, session_id, record):
            self.calls += 1
            return Answer("accepted", "accepted")

        def __getattr__(self, name):  # a transaction, a connection, a hook: none of them is asked for
            raise AssertionError(name)

    store = Bare()
    assert send(store).submitted and store.calls == 1
    assert not send(store, seed=None).submitted and store.calls == 1


# ------------------------------- review 8129333948: a place past the record that was sent


def test_no_code_points_past_the_lists_of_the_record_that_was_sent():
    store = Counting()
    send(store)
    record = store.calls[0][1] if type(store.calls[0]) is tuple else store.calls[0]
    seats, steps, board, forced = len(record["seats"]), len(record["actions"]), len(record["board"]), len(record["forced"])
    for code, path in (("deck_mismatch", "deck[52]"), ("deck_mismatch", "deck[99]"), ("result_mismatch", f"seats[{seats}].won"),
                       ("result_mismatch", f"board[{board + 1}]"), ("not_finished", f"actions[{steps + 1}]"),
                       ("wrong_actor", f"actions[{steps + 1}].seat"), ("forced_mismatch", f"forced[{forced + 1}]"),
                       ("bad_value", f"stacks[{seats}]"), ("illegal_action", "actions[987654]"),
                       ("wrong_actor", f"actions[{steps}].seat"), ("wrong_street", f"actions[{steps}].street"),
                       ("illegal_action", f"actions[{steps}]"), ("action_after_end", f"actions[{steps}]"),
                       ("history_mismatch", f"actions[{steps}].pot"), ("not_finished", f"actions[{steps - 1}]"),
                       ("forced_mismatch", f"forced[{forced}].seat"), ("bad_value", f"actions[{steps}]")):
        store = Counting(Answer("rejected", code, path))
        assert send(store) == Submission("unconfirmed", "outcome_unknown", "store", True), (code, path)
    for code, path in (("deck_mismatch", "deck[51]"), ("result_mismatch", f"seats[{seats - 1}].won"),
                       ("not_finished", f"actions[{steps}]"), ("result_mismatch", f"board[{board}]"),
                       ("forced_mismatch", f"forced[{forced}]"), ("session_blocked", "hand[7].actions[3]"),
                       ("wrong_actor", f"actions[{steps - 1}].seat"), ("illegal_action", f"actions[{steps - 1}]")):
        store = Counting(Answer("rejected", code, path))
        assert send(store) == Submission("rejected", code, path, True), (code, path)
