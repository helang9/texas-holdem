"""D02-04D on the SQLite hand store of the cash-game chain (#20, `database/hand_store.py`).

That file is not part of this branch. Without it this module is skipped; in a
throw-away copy with the file added it runs the cases of Issue #1, comment
8086769104, on temporary files, in both journal modes.
"""

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")

from database.referee_session import check_session

from .test_referee_lookup_store import filled, spoil
from .test_referee_session import MATCHED, SEED_TWO, UNKNOWN, conflict, extra, missing
from .test_referee_submit import HAND_ONE, HAND_TWO
from .test_referee_submit_store import JOURNALS, journal_of, opened, rows


@pytest.fixture
def file(tmp_path):
    return str(tmp_path / "hands.db")


def check(file, hands, session_id="S"):
    """One check on the file reopened: one read, no submission, no row and no write counted."""
    store = opened(file)
    before, writes, reads = rows(file), store._db.total_changes, []
    real = store.records
    store.records = lambda *given: (reads.append(given), real(*given))[1]
    store.submit = None  # calling it would fail the test
    try:
        found = check_session(store, session_id, hands)
        assert store._db.total_changes == writes and not store._db.in_transaction
    finally:
        store.close()
    assert rows(file) == before
    assert reads in ([], [(session_id,)])
    return found, len(reads)


@JOURNALS
def test_nothing_expected_of_an_empty_file_is_matched(file, journal):
    filled(file, journal)
    assert check(file, []) == (MATCHED, 1)


@JOURNALS
@pytest.mark.parametrize("stored, answer", [((), missing(1)), ((HAND_ONE,), missing(2)), ((HAND_ONE, HAND_TWO), MATCHED)],
                         ids=["none", "one", "two"])
def test_two_hands_expected_against_none_one_and_two_stored(file, journal, stored, answer):
    filled(file, journal, *stored)
    assert check(file, [HAND_ONE, HAND_TWO]) == (answer, 1)


@JOURNALS
def test_two_stored_and_only_the_first_expected_is_one_too_many(file, journal):
    filled(file, journal, HAND_ONE, HAND_TWO)
    assert check(file, [HAND_ONE]) == (extra(2), 1) and check(file, []) == (extra(1), 1)


@JOURNALS
def test_a_first_hand_under_another_seed_is_found_though_the_last_is_the_same(file, journal):
    filled(file, journal, SEED_TWO, HAND_TWO)  # stored under seed 2: accepted, and the second hand follows on it
    assert check(file, [HAND_ONE, HAND_TWO]) == (conflict(1), 1)
    assert check(file, [HAND_ONE]) == (conflict(1), 1)
    assert check(file, [SEED_TWO, HAND_TWO]) == (MATCHED, 1)


@JOURNALS
def test_another_session_of_the_file_is_not_looked_at(file, journal):
    filled(file, journal, HAND_ONE)
    assert check(file, [HAND_ONE], session_id="other") == (missing(1), 1)


BAD_REPORT = {**HAND_TWO["report"], "raise_opportunities": (0, 2, 1)}


@JOURNALS
@pytest.mark.parametrize("change", [{"hand_no": 1}, {"hand_no": 3}, {"hand_no": True}, {"table": "U"},
                                    {"report": BAD_REPORT}], ids=["twice", "gap", "bool", "table", "report"])
def test_a_second_hand_that_cannot_be_used_is_refused_without_reading_the_file(file, journal, change):
    filled(file, journal, HAND_ONE, HAND_TWO)
    found, reads = check(file, [HAND_ONE, {**HAND_TWO, **change}])
    assert found.status == "rejected" and found.hand_no is None and reads == 0


@JOURNALS
def test_a_spoilt_second_hand_leaves_the_first_alone_unconfirmed_too(file, journal):
    filled(file, journal, HAND_ONE, HAND_TWO)
    spoil(file)
    assert check(file, [HAND_ONE]) == (UNKNOWN, 1)
    assert check(file, [HAND_ONE, HAND_TWO]) == (UNKNOWN, 1) and check(file, []) == (UNKNOWN, 1)


@JOURNALS
def test_inside_the_callers_transaction_nothing_is_said_and_it_stays_open(file, journal):
    filled(file, journal, HAND_ONE)
    store = opened(file)
    before = rows(file)
    store._db.execute("BEGIN")  # the caller's own
    assert check_session(store, "S", [HAND_ONE, HAND_TWO]) == UNKNOWN  # not: missing
    assert store._db.in_transaction
    store._db.execute("ROLLBACK")
    assert check_session(store, "S", [HAND_ONE, HAND_TWO]) == missing(2)
    assert check_session(store, "S", [HAND_ONE]) == MATCHED and not store._db.in_transaction
    store.close()
    assert rows(file) == before


@JOURNALS
def test_a_read_that_raises_is_unconfirmed_and_writes_nothing(file, journal):
    filled(file, journal, HAND_ONE, HAND_TWO)
    journal_of(file, journal)
    store = opened(file)
    before, writes = rows(file), store._db.total_changes

    def fail(*given):
        raise OSError("disk I/O error on Session-SYNTHETIC")

    store.records = fail
    found = check_session(store, "S", [HAND_ONE, HAND_TWO])
    assert found == UNKNOWN and "disk" not in repr(found) and store._db.total_changes == writes
    store.close()
    assert rows(file) == before
