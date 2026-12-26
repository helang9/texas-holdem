"""D02-04F: a cash game's run of hands checked whole before any of it is written.

Cases from Issue #1, comment 8089888043. The range check and the adjacency rule
come from `database/hand_store.py` and `database/cash_continuity.py` of the
cash-game chain (#20), which are not part of this branch: without them only
the refusal to write unchecked is tested here, and the rest is skipped. The
store is the counting stand-in of test_referee_resume.py; the SQLite cases are
in test_referee_cash_store.py.
"""

import copy
import importlib.util
import sys
from dataclasses import replace

import pytest

from database.referee_cash import advance_cash_session
from database.referee_resume import Step

from .test_referee_record import RULES, played
from .test_referee_resume import (
    MATCHED,
    PLAN,
    UNKNOWN_SENT,
    UNKNOWN_UNSENT,
    Ledger,
    advanced,
    counts,
)
from .test_referee_session import SEED_TWO
from .test_referee_submit import HAND_ONE, HAND_TWO, Answer, record_of

CHECKS = all(importlib.util.find_spec(f"database.{name}") for name in ("hand_store", "cash_continuity"))
needs_checks = pytest.mark.skipif(not CHECKS, reason="hand_store.py and cash_continuity.py of #20 are not in this branch")

# the second hand of the plan with one chip moved between seats before it: the total is still 3000 and every
# seat wins or loses what it did, so the hand replays, and it is not the hand that follows the first
SHIFTED = {**HAND_TWO, "stacks": [1301, 899, 800], "report": {**HAND_TWO["report"], "stacks": (1401, 899, 700)}}
BPS_499 = {**HAND_TWO, "rules": replace(RULES, rake_bps=499)}
CAP_LARGE = {**HAND_TWO, "rules": replace(RULES, cap=2**63)}
SAME_BUTTON = {**HAND_TWO, "button": 0, "report": played([1300, 900, 800], 3, RULES, [(0, "fold"), (1, "fold")])}
TWO_SEATS = {**HAND_TWO, "stacks": [1300, 900], "report": played([1300, 900], 3, RULES, [(1, "fold")], button=1)}
# two seats of 500 and 50: the blinds put the short one all in, and it loses - (545, 0) and 5 of rake
ALL_IN = {"table": "T", "hand_no": 1, "stacks": [500, 50], "button": 0, "rules": RULES, "seed": 1,
          "report": played([500, 50], 1, RULES, [])}
AFTER_BUST = {"table": "T", "hand_no": 2, "stacks": [1000, 1000], "button": 1, "rules": RULES, "seed": 3,
              "report": played([1000, 1000], 3, RULES, [(1, "fold")], button=1)}


def refused(code, n):
    return Step("rejected", code, n, False)


def advance(store, hands=PLAN, session_id="S"):
    """One call; whatever is given must come back unchanged."""
    given = copy.deepcopy(hands)
    found = advance_cash_session(store, session_id, given)
    assert given == hands
    return found


# ------------------------------------------------- without the checks, no write


@pytest.mark.parametrize("gone", ["database.hand_store", "database.cash_continuity"])
def test_without_either_check_nothing_is_read_or_written(monkeypatch, gone):
    for name in ("database.hand_store", "database.cash_continuity"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setitem(sys.modules, gone, None)  # importing it now fails
    store = Ledger()
    assert advance(store) == Step("rejected", "checks_unavailable") and counts(store) == (0, 0)
    assert advance(store, []) == Step("rejected", "checks_unavailable") and counts(store) == (0, 0)


# -------------------------------------------------------------- the usual run


@needs_checks
def test_three_calls_write_the_first_hand_then_the_second_then_nothing():
    store = Ledger()
    assert advance(store) == advanced(1) and counts(store) == (2, 1)
    assert advance(store) == advanced(2) and counts(store) == (4, 2)
    assert advance(store) == MATCHED and counts(store) == (5, 2)
    assert store.hands == [record_of(HAND_ONE), record_of(HAND_TWO)]


@needs_checks
def test_nothing_expected_is_still_checked_against_the_store():
    assert advance(Ledger(), []) == MATCHED and advance(Ledger(HAND_ONE), []) == Step("extra", "hand_extra", 1)


@needs_checks
def test_what_the_resume_answers_is_returned_as_it_is():
    assert advance(Ledger(SEED_TWO)) == Step("conflict", "hand_conflict", 1)
    assert advance(Ledger(HAND_ONE, keep=False)) == UNKNOWN_SENT
    assert advance(Ledger(HAND_ONE, reads={1: OSError("MARK-7")})) == UNKNOWN_UNSENT
    store = Ledger(HAND_ONE, answer=Answer("rejected", "source_unverifiable", "transaction"), keep=False)
    assert advance(store) == Step("rejected", "source_unverifiable", None, True)


@needs_checks
def test_a_seed_beyond_sixty_four_bits_is_kept_as_text_and_passes():
    large = {**HAND_ONE, "seed": 2**64}
    store = Ledger()
    assert advance(store, [large]) == advanced(1) and store.hands == [record_of(large)]


# ------------------------------------------- the whole run refused, nothing read

BROKEN = [
    (SHIFTED, "stack_not_carried"), (BPS_499, "rules_changed"), (CAP_LARGE, "out_of_range"),
    (SAME_BUTTON, "button_not_rotated"), (TWO_SEATS, "seat_count_changed"),
    ({**HAND_TWO, "rules": replace(RULES, sb=99)}, None),  # may not replay at all: refused either way
]


@needs_checks
@pytest.mark.parametrize("second, code", BROKEN[:5], ids=[code for _, code in BROKEN[:5]])
@pytest.mark.parametrize("stored", [(), (HAND_ONE,)], ids=["empty", "first-stored"])
def test_a_second_hand_that_does_not_follow_the_first_keeps_every_hand_out(second, code, stored):
    assert record_of(second)["hand_no"] == 2  # by itself the hand replays
    store = Ledger(*stored)
    assert advance(store, [HAND_ONE, second]) == refused(code, 2) and counts(store) == (0, 0)
    assert store.hands == [record_of(hand) for hand in stored]


@needs_checks
def test_a_number_too_large_is_named_before_what_else_is_wrong_with_the_same_hand():
    both = {**SHIFTED, "rules": replace(RULES, cap=2**63)}  # its rules differ and its stacks do not follow
    store = Ledger()
    assert advance(store, [HAND_ONE, both]) == refused("out_of_range", 2) and counts(store) == (0, 0)


@needs_checks
def test_a_number_too_large_in_the_first_hand_is_named_there():
    store = Ledger()
    first = {**HAND_ONE, "rules": replace(RULES, cap=2**63)}
    assert advance(store, [first]) == refused("out_of_range", 1) and counts(store) == (0, 0)


@needs_checks
def test_the_first_failure_in_hand_order_is_the_one_named():
    third = {**HAND_ONE, "hand_no": 3, "rules": replace(RULES, cap=2**63)}
    store = Ledger()
    assert advance(store, [HAND_ONE, SHIFTED, third]) == refused("stack_not_carried", 2) and counts(store) == (0, 0)


@needs_checks
def test_a_hand_after_a_seat_has_no_chips_left_is_a_boundary():
    assert (ALL_IN["report"]["stacks"], ALL_IN["report"]["rake"]) == ((545, 0), 5)  # 100 in the pot, 5 of it raked
    alone, store = Ledger(), Ledger()
    assert advance(alone, [ALL_IN]) == advanced(1)  # as a last hand it is good
    assert record_of(AFTER_BUST)["hand_no"] == 2
    assert advance(store, [ALL_IN, AFTER_BUST]) == refused("segment_boundary", 2) and counts(store) == (0, 0)
    assert advance(alone, [ALL_IN, AFTER_BUST]) == refused("segment_boundary", 2) and counts(alone) == (2, 1)


@needs_checks
@pytest.mark.parametrize("change", [{"hand_no": 1}, {"hand_no": 3}, {"hand_no": True}, {"table": "U"}],
                         ids=["twice", "gap", "bool", "table"])
def test_an_unusable_list_keeps_its_own_refusal_and_no_hand_number(change):
    store = Ledger()
    found = advance(store, [HAND_ONE, {**HAND_TWO, **change}])
    assert found.status == "rejected" and (found.hand_no, found.submitted) == (None, False)
    assert found.code in ("hand_number_gap", "bad_type", "table_mismatch") and counts(store) == (0, 0)


@needs_checks
def test_no_refusal_shows_a_stack_a_seed_or_a_name():
    found = advance(Ledger(), [HAND_ONE, {**SHIFTED, "seed": 987654}], session_id="Session-SYNTHETIC")
    text = repr(found) + str(found)
    assert found == refused("stack_not_carried", 2)
    assert not any(word in text for word in ("SYNTHETIC", "987654", "1301", "899"))
