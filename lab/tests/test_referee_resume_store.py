"""D02-04E on the SQLite hand store of the cash-game chain (#20, `database/hand_store.py`).

That file is not part of this branch. Without it this module is skipped; in a
throw-away copy with the file added it runs the cases of Issue #1, comment
8088813595, on temporary files, in both journal modes.
"""

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")

from database.hand_record import dumps
from database.referee_resume import Step, advance_session

from .test_referee_lookup_store import filled, spoil
from .test_referee_resume import MATCHED, PLAN, UNKNOWN_SENT, UNKNOWN_UNSENT, advanced
from .test_referee_session import SEED_TWO
from .test_referee_submit import HAND_ONE, HAND_TWO, record_of
from .test_referee_submit_store import JOURNALS, boom, opened, rows, stored


@pytest.fixture
def file(tmp_path):
    return str(tmp_path / "hands.db")


def counted(file):
    """The store reopened, with its reads and submissions counted."""
    store = opened(file)
    store.calls = {"records": 0, "submit": 0}

    def counting(name, real):
        def call(*given):
            store.calls[name] += 1
            return real(*given)
        return call

    for name in store.calls:
        setattr(store, name, counting(name, getattr(store, name)))
    return store


def advance(file, hands=PLAN, session_id="S", hooks=None):
    """One call on the file reopened: the answer, the reads and the submissions."""
    store = counted(file)
    store.hooks.update(hooks or {})
    try:
        found = advance_session(store, session_id, hands)
        assert not store._db.in_transaction
        return found, store.calls["records"], store.calls["submit"]
    finally:
        store.close()


def texts(file):
    audit, found = stored(file)
    assert audit.ok
    return found


ONE, BOTH = [dumps(record_of(HAND_ONE))], [dumps(record_of(HAND_ONE)), dumps(record_of(HAND_TWO))]


@JOURNALS
def test_three_calls_on_an_empty_file_write_the_first_then_the_second_then_nothing(file, journal):
    filled(file, journal)
    assert advance(file) == (advanced(1), 2, 1) and texts(file) == ONE
    assert advance(file) == (advanced(2), 2, 1) and texts(file) == BOTH
    before = rows(file)
    assert advance(file) == (MATCHED, 1, 0) and rows(file) == before


@JOURNALS
def test_a_first_hand_stored_under_another_seed_stops_the_second(file, journal):
    filled(file, journal, SEED_TWO)
    before = rows(file)
    assert advance(file) == (Step("conflict", "hand_conflict", 1), 1, 0) and rows(file) == before
    store = opened(file)  # what the check is for: alone, the second hand would have been taken
    assert store.submit("S", record_of(HAND_TWO)).status == "accepted"
    store.close()


@JOURNALS
def test_a_hand_too_many_in_the_file_stops_everything(file, journal):
    filled(file, journal, HAND_ONE, HAND_TWO)
    before = rows(file)
    assert advance(file, [HAND_ONE]) == (Step("extra", "hand_extra", 2), 1, 0) and rows(file) == before


@JOURNALS
def test_a_spoilt_later_hand_stops_everything(file, journal):
    filled(file, journal, HAND_ONE, HAND_TWO)
    spoil(file)
    before = rows(file)
    three = [*PLAN, {**HAND_ONE, "hand_no": 3, "stacks": [1400, 900, 700]}]
    assert advance(file)[0::2] == (UNKNOWN_UNSENT, 0) and advance(file, three[:1])[0::2] == (UNKNOWN_UNSENT, 0)
    assert rows(file) == before


@JOURNALS
def test_inside_the_callers_transaction_nothing_is_written_and_it_stays_open(file, journal):
    filled(file, journal, HAND_ONE)
    before = rows(file)
    store = counted(file)
    store._db.execute("BEGIN")  # the caller's own
    assert advance_session(store, "S", PLAN) == UNKNOWN_UNSENT and store.calls == {"records": 1, "submit": 0}
    assert store._db.in_transaction
    store._db.execute("ROLLBACK")
    assert rows(file) == before
    assert advance_session(store, "S", PLAN) == advanced(2) and store.calls == {"records": 3, "submit": 1}
    store.close()
    assert texts(file) == BOTH


BAD_REPORT = {**HAND_TWO["report"], "raise_opportunities": (0, 2, 1)}


@JOURNALS
@pytest.mark.parametrize("change", [{"hand_no": 1}, {"hand_no": True}, {"table": "U"}, {"report": BAD_REPORT}],
                         ids=["twice", "bool", "table", "report"])
def test_an_unusable_second_hand_keeps_the_first_out_of_an_empty_file(file, journal, change):
    filled(file, journal)
    before = rows(file)
    found, reads, sent = advance(file, [HAND_ONE, {**HAND_TWO, **change}])
    assert found.status == "rejected" and (reads, sent) == (0, 0) and rows(file) == before


@JOURNALS
@pytest.mark.parametrize("hook, then", [("partial", (advanced(2), 2, 1)), ("before_commit", (advanced(2), 2, 1)),
                                        ("after_commit", (MATCHED, 1, 0))])
def test_a_failure_while_writing_the_second_hand_is_unconfirmed_and_mended_by_the_next_call(file, journal, hook, then):
    filled(file, journal, HAND_ONE)
    found, reads, sent = advance(file, hooks={hook: boom})
    assert found == UNKNOWN_SENT and "disk" not in repr(found)
    assert (reads, sent) == (1, 1)  # one check, one submission, and no second look once the outcome is unknown
    assert texts(file) == (BOTH if hook == "after_commit" else ONE)
    assert advance(file) == then and texts(file) == BOTH
    before = rows(file)
    assert advance(file) == (MATCHED, 1, 0) and rows(file) == before


@JOURNALS
def test_another_session_of_the_file_is_left_alone(file, journal):
    filled(file, journal, HAND_ONE, HAND_TWO)
    assert advance(file, [HAND_ONE], session_id="other") == (advanced(1), 2, 1)
    assert texts(file) == BOTH and stored(file, "other")[0].hands == 1
