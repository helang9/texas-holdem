"""D02-04F on the SQLite hand store and the continuity check of the cash-game chain (#20).

`database/hand_store.py` and `database/cash_continuity.py` are not part of this
branch. Without them this module is skipped; in a throw-away copy with both
added it runs the cases of Issue #1, comment 8089888043, on temporary files,
in both journal modes.
"""

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
cash_continuity = pytest.importorskip("database.cash_continuity",
                                      reason="database/cash_continuity.py of #20 is not in this branch")

from database.hand_record import dumps
from database.referee_cash import advance_cash_session
from database.referee_resume import Step, advance_session

from .test_referee_cash import (
    AFTER_BUST,
    ALL_IN,
    BPS_499,
    CAP_LARGE,
    SAME_BUTTON,
    SHIFTED,
    TWO_SEATS,
    refused,
)
from .test_referee_lookup_store import filled
from .test_referee_resume import MATCHED, PLAN, UNKNOWN_SENT, UNKNOWN_UNSENT, advanced
from .test_referee_resume_store import counted, texts
from .test_referee_session import SEED_TWO
from .test_referee_submit import HAND_ONE, HAND_TWO, record_of
from .test_referee_submit_store import JOURNALS, boom, opened, rows

ONE, BOTH = [dumps(record_of(HAND_ONE))], [dumps(record_of(HAND_ONE)), dumps(record_of(HAND_TWO))]


@pytest.fixture
def file(tmp_path):
    return str(tmp_path / "hands.db")


def advance(file, hands=PLAN, session_id="S", hooks=None, entry=advance_cash_session):
    """One call on the file reopened: the answer, the reads and the submissions; no write is left uncounted."""
    store = counted(file)
    store.hooks.update(hooks or {})
    writes = store._db.total_changes
    try:
        found = entry(store, session_id, hands)
        assert not store._db.in_transaction
        if not store.calls["submit"]:
            assert store._db.total_changes == writes
        return found, store.calls["records"], store.calls["submit"]
    finally:
        store.close()


@JOURNALS
def test_three_calls_write_the_first_hand_then_the_second_then_nothing(file, journal):
    filled(file, journal)
    assert advance(file) == (advanced(1), 2, 1) and texts(file) == ONE
    assert advance(file) == (advanced(2), 2, 1) and texts(file) == BOTH
    before = rows(file)
    assert advance(file) == (MATCHED, 1, 0) and rows(file) == before
    store = opened(file)
    found = cash_continuity.check_session(store, "S")
    store.close()
    assert (found.ok, found.hands, found.net, found.rake) == (True, 2, (400, -100, -300), 0)


@JOURNALS
def test_a_first_hand_stored_under_another_seed_still_stops_the_second(file, journal):
    filled(file, journal, SEED_TWO)
    before = rows(file)
    assert advance(file) == (Step("conflict", "hand_conflict", 1), 1, 0) and rows(file) == before


@JOURNALS
def test_inside_the_callers_transaction_nothing_is_written_and_it_stays_open(file, journal):
    filled(file, journal, HAND_ONE)
    before = rows(file)
    store = counted(file)
    store._db.execute("BEGIN")  # the caller's own
    assert advance_cash_session(store, "S", PLAN) == UNKNOWN_UNSENT and store.calls == {"records": 1, "submit": 0}
    assert store._db.in_transaction
    store._db.execute("ROLLBACK")
    assert rows(file) == before
    assert advance_cash_session(store, "S", PLAN) == advanced(2)
    store.close()
    assert texts(file) == BOTH


@JOURNALS
def test_an_answer_lost_after_the_commit_is_found_matched_on_reopening(file, journal):
    filled(file, journal, HAND_ONE)
    assert advance(file, hooks={"after_commit": boom}) == (UNKNOWN_SENT, 1, 1) and texts(file) == BOTH
    before = rows(file)
    assert advance(file) == (MATCHED, 1, 0) and rows(file) == before


# ------------------------------------------------- what the earlier entry lets through


@JOURNALS
def test_the_resume_alone_stores_a_second_hand_that_does_not_follow_the_first(file, journal):
    filled(file, journal)
    plan = [HAND_ONE, SHIFTED]
    answers = [advance(file, plan, entry=advance_session)[0] for _ in range(3)]
    assert answers == [advanced(1), advanced(2), MATCHED]  # each hand replays, and each is the one expected
    store = opened(file)
    found = cash_continuity.check_session(store, "S")
    store.close()
    assert (found.ok, found.code, found.path) == (False, "stack_not_carried", "hand[2].stacks[0]")


@JOURNALS
@pytest.mark.parametrize("second, code", [(SHIFTED, "stack_not_carried"), (BPS_499, "rules_changed"),
                                          (CAP_LARGE, "out_of_range"), (SAME_BUTTON, "button_not_rotated"),
                                          (TWO_SEATS, "seat_count_changed")],
                         ids=["stacks", "rules", "range", "button", "seats"])
@pytest.mark.parametrize("stored", [(), (HAND_ONE,)], ids=["empty", "first-stored"])
def test_a_second_hand_that_does_not_follow_the_first_keeps_every_hand_out_of_the_file(file, journal, second, code, stored):
    filled(file, journal, *stored)
    before = rows(file)
    assert advance(file, [HAND_ONE, second]) == (refused(code, 2), 0, 0)
    assert rows(file) == before


@JOURNALS
def test_a_number_too_large_is_found_before_the_first_hand_is_written_not_after(file, journal):
    filled(file, journal)
    plan = [HAND_ONE, CAP_LARGE]
    before = rows(file)
    assert advance(file, plan) == (refused("out_of_range", 2), 0, 0) and rows(file) == before
    # the resume alone: the first hand goes in, and only then is the second refused by the store
    assert advance(file, plan, entry=advance_session)[0] == advanced(1)
    assert advance(file, plan, entry=advance_session) == (Step("rejected", "out_of_range", None, True), 1, 1)
    assert texts(file) == ONE


@JOURNALS
def test_a_seed_beyond_sixty_four_bits_is_stored(file, journal):
    filled(file, journal)
    large = {**HAND_ONE, "seed": 2**64}
    assert advance(file, [large]) == (advanced(1), 2, 1) and texts(file) == [dumps(record_of(large))]
    assert advance(file, [large]) == (MATCHED, 1, 0)


@JOURNALS
def test_a_hand_after_a_seat_has_no_chips_left_is_a_boundary(file, journal):
    filled(file, journal)
    before = rows(file)
    assert advance(file, [ALL_IN, AFTER_BUST]) == (refused("segment_boundary", 2), 0, 0) and rows(file) == before
    assert advance(file, [ALL_IN]) == (advanced(1), 2, 1)  # as the last hand it is stored
    before = rows(file)
    assert advance(file, [ALL_IN, AFTER_BUST]) == (refused("segment_boundary", 2), 0, 0) and rows(file) == before
