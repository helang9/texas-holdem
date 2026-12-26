"""D02-04C on the SQLite hand store of the cash-game chain (#20, `database/hand_store.py`).

That file is not part of this branch. Without it this module is skipped; in a
throw-away copy with the file added it runs the cases of Issue #1, comment
8085701574, on temporary files, in both journal modes.
"""

import sqlite3

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")

from database.referee_lookup import Lookup, find_hand
from database.referee_submit import Submission

from .test_referee_submit import HAND_ONE, HAND_TWO
from .test_referee_submit_store import (
    ACCEPTED,
    JOURNALS,
    boom,
    journal_of,
    opened,
    rows,
    send,
)

MATCHED, ABSENT = Lookup("matched", "matched"), Lookup("absent", "absent")
CONFLICT, UNKNOWN = Lookup("conflict", "hand_conflict"), Lookup("unconfirmed", "outcome_unknown")


@pytest.fixture
def file(tmp_path):
    return str(tmp_path / "hands.db")


def look(file, hand, session_id="S", **changes):
    """One lookup on the file reopened: one read, no submission, no row and no write counted."""
    store = opened(file)
    before, writes, reads = rows(file), store._db.total_changes, []
    real = store.records
    store.records = lambda *given: (reads.append(given), real(*given))[1]
    store.submit = None  # calling it would fail the test
    try:
        found = find_hand(store, session_id, **{**hand, **changes})
        assert store._db.total_changes == writes and not store._db.in_transaction
    finally:
        store.close()
    assert rows(file) == before
    assert reads in ([], [(session_id,)])
    return found, len(reads)


def filled(file, journal, *hands):
    journal_of(file, journal)
    store = opened(file)
    for hand in hands:
        assert send(store, hand) == ACCEPTED
    store.close()


def held(file):
    db = sqlite3.connect(file)
    try:
        return db.execute("SELECT count(*) FROM hands").fetchone()[0]
    finally:
        db.close()


# 1 ------------------------------------------------------------------------


@JOURNALS
@pytest.mark.parametrize("hook, answer, hands", [("before_commit", ABSENT, 0), ("after_commit", MATCHED, 1)])
def test_after_an_unknown_outcome_the_lookup_says_whether_the_hand_is_there(file, journal, hook, answer, hands):
    journal_of(file, journal)
    store = opened(file)
    store.hooks[hook] = boom
    assert send(store, HAND_ONE) == Submission("unconfirmed", "outcome_unknown", "store", True)
    store.close()
    assert look(file, HAND_ONE) == (answer, 1)
    assert held(file) == hands  # as the failure left it: the lookup stored nothing


# 2 ------------------------------------------------------------------------


@JOURNALS
def test_with_the_first_hand_only_the_second_is_absent(file, journal):
    filled(file, journal, HAND_ONE)
    assert look(file, HAND_TWO) == (ABSENT, 1) and look(file, HAND_ONE) == (MATCHED, 1)


@JOURNALS
def test_two_stored_hands_are_each_matched(file, journal):
    filled(file, journal, HAND_ONE, HAND_TWO)
    assert look(file, HAND_ONE) == (MATCHED, 1) and look(file, HAND_TWO) == (MATCHED, 1)
    assert held(file) == 2


@JOURNALS
def test_another_seed_or_another_table_under_the_same_number_is_a_conflict(file, journal):
    filled(file, journal, HAND_ONE, HAND_TWO)
    assert look(file, HAND_ONE, seed=2) == (CONFLICT, 1)
    assert look(file, HAND_ONE, table="U") == (CONFLICT, 1)
    assert look(file, HAND_ONE) == (MATCHED, 1)


@JOURNALS
def test_a_session_nothing_was_stored_in_holds_no_hand(file, journal):
    filled(file, journal, HAND_ONE)
    assert look(file, HAND_ONE, session_id="other") == (ABSENT, 1)


# 3 ------------------------------------------------------------------------

BAD_REPORT = {**HAND_ONE["report"], "raise_opportunities": (2, 1, 1)}


@JOURNALS
@pytest.mark.parametrize("change", [{"hand_no": 0}, {"hand_no": True}, {"table": ""}, {"session_id": ""},
                                    {"session_id": chr(0xD83D)}, {"table": chr(0xD83D)}, {"report": BAD_REPORT}],
                         ids=["nought", "bool", "no-table", "no-session", "half-session", "half-table", "report"])
def test_what_cannot_be_asked_is_refused_without_reading_the_file(file, journal, change):
    filled(file, journal, HAND_ONE, HAND_TWO)
    found, reads = look(file, HAND_ONE, **change)
    assert found.status == "rejected" and reads == 0


# 4 ------------------------------------------------------------------------


def spoil(file):
    db = sqlite3.connect(file)
    db.execute("UPDATE hand_seats SET won = won + 1 WHERE hand_no = 2 AND seat = 0")
    db.commit()
    db.close()


@JOURNALS
def test_a_spoilt_second_hand_leaves_even_the_first_unconfirmed(file, journal):
    filled(file, journal, HAND_ONE, HAND_TWO)
    spoil(file)
    assert look(file, HAND_ONE) == (UNKNOWN, 1) and look(file, HAND_TWO) == (UNKNOWN, 1)
    assert look(file, HAND_TWO, hand_no=3) == (UNKNOWN, 1)  # nor is a third hand said to be missing


@JOURNALS
def test_inside_the_callers_transaction_nothing_is_read_and_it_stays_open(file, journal):
    filled(file, journal, HAND_ONE)
    store = opened(file)
    before = rows(file)
    store._db.execute("BEGIN")  # the caller's own
    assert find_hand(store, "S", **HAND_ONE) == UNKNOWN
    assert find_hand(store, "S", **HAND_TWO) == UNKNOWN  # not: absent
    assert store._db.in_transaction
    store._db.execute("ROLLBACK")
    assert find_hand(store, "S", **HAND_ONE) == MATCHED and find_hand(store, "S", **HAND_TWO) == ABSENT
    assert not store._db.in_transaction
    store.close()
    assert rows(file) == before
