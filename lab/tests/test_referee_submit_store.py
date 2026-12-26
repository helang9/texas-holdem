"""D02-04B on the SQLite hand store of the cash-game chain (#20, `database/hand_store.py`).

That file is not part of this branch. Without it this module is skipped; in a
throw-away copy with the file added it runs the cases of Issue #1, comment
8081499607, on temporary files. Virtual cents throughout.
"""

import sqlite3

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")

from database.hand_record import dumps
from database.referee_submit import Submission, submit_hand

from .test_referee_record import changed
from .test_referee_submit import HALF, HAND_ONE, HAND_TWO, record_of

JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])
ACCEPTED = Submission("accepted", "accepted", "", True)
DUPLICATE = Submission("duplicate_ignored", "duplicate_ignored", "", True)


@pytest.fixture
def file(tmp_path):
    return str(tmp_path / "hands.db")


def journal_of(file, journal):
    db = sqlite3.connect(file)
    assert db.execute(f"PRAGMA journal_mode = {journal}").fetchone()[0].upper() == journal
    db.close()


def opened(file):
    return hand_store.HandStore(file)


def send(store, hand, session_id="S", **changes):
    return submit_hand(store, session_id, **{**hand, **changes})


def stored(file, session_id="S"):
    """Reopened: the audit, and the canonical text of every hand it holds."""
    store = opened(file)
    try:
        audit = store.audit(session_id)
        return audit, [dumps(record) for record in store.records(session_id)] if audit.ok else None
    finally:
        store.close()


def rows(file):
    db = sqlite3.connect(file)
    try:
        return {name: db.execute(f"SELECT * FROM {name} ORDER BY 1, 2, 3").fetchall() for name in hand_store._TABLES}
    finally:
        db.close()


# ---------------------------------------------------------------- 1. resend


@JOURNALS
def test_first_accepted_then_ignored_and_another_seed_is_a_conflict(file, journal):
    journal_of(file, journal)
    store = opened(file)
    assert send(store, HAND_ONE) == ACCEPTED
    assert send(store, HAND_ONE) == DUPLICATE
    before = rows(file)
    assert send(store, HAND_ONE, seed=2) == Submission("conflict", "hand_conflict", "seed", True)
    wrong = changed("folds", raise_opportunities=(1, 1, 0))
    assert send(store, HAND_ONE, report=wrong) == Submission(
        "rejected", "result_mismatch", "report.raise_opportunities[1]", False)  # the key is there; still not sent
    store.close()
    assert rows(file) == before
    audit, texts = stored(file)
    assert (audit.ok, audit.hands) == (True, 1) and texts == [dumps(record_of(HAND_ONE))]  # the first hand still


# ------------------------------------------------------- 2. two hands in order


def test_the_second_hand_first_is_a_gap(file):
    store = opened(file)
    assert send(store, HAND_TWO) == Submission("rejected", "hand_number_gap", "hand_no", True)
    store.close()
    assert stored(file)[0].hands == 0 and rows(file)["hands"] == []


@JOURNALS
def test_two_hands_in_order_are_there_on_reopening(file, journal):
    journal_of(file, journal)
    store = opened(file)
    assert send(store, HAND_ONE) == ACCEPTED and send(store, HAND_TWO) == ACCEPTED
    store.close()
    audit, texts = stored(file)
    assert (audit.ok, audit.hands) == (True, 2)
    assert texts == [dumps(record_of(HAND_ONE)), dumps(record_of(HAND_TWO))]
    store = opened(file)
    records = store.records("S")
    store.close()
    net = [sum(record["seats"][seat]["stack_after"] - record["stacks"][seat] for record in records) for seat in range(3)]
    assert net == [400, -100, -300] and sum(record["rake"] for record in records) == 0
    assert [record["hand_no"] for record in records] == [1, 2]


# ------------------------------------------------------------- 3. the names


def test_the_store_itself_fails_on_half_a_character(file):
    """What the entry keeps away from the store: handed over directly, the write raises."""
    store = opened(file)
    with pytest.raises(UnicodeEncodeError):
        store.submit(HALF, record_of(HAND_ONE))
    store.close()


@pytest.mark.parametrize("value, code", [(HALF, "unencodable"), ("", "bad_value"), (None, "bad_type"), (7, "bad_type")])
def test_a_name_that_cannot_be_written_never_reaches_the_file(file, value, code):
    store = opened(file)
    before = rows(file)
    assert send(store, HAND_ONE, session_id=value) == Submission("rejected", code, "session_id", False)
    assert send(store, HAND_ONE, table=value) == Submission("rejected", code, "table", False)
    assert rows(file) == before and not store._db.in_transaction
    assert send(store, HAND_ONE) == ACCEPTED  # the store is as sound as before
    store.close()


@pytest.mark.parametrize("name", ["一号桌", chr(0x1F600), "桌" + chr(0x1F600) + "1"])
def test_names_in_chinese_and_beyond_the_basic_plane_are_stored_and_read_again(file, name):
    store = opened(file)
    assert send(store, HAND_ONE, session_id=name, table=name) == ACCEPTED
    assert send(store, HAND_TWO, session_id=name, table=name) == ACCEPTED
    store.close()
    audit, texts = stored(file, name)
    assert (audit.ok, audit.hands) == (True, 2)
    assert texts == [dumps(record_of({**HAND_ONE, "table": name})), dumps(record_of({**HAND_TWO, "table": name}))]
    store = opened(file)
    assert store.table_of(name) == name
    store.close()


def test_other_refusals_of_the_store_come_back_as_they_are(file):
    store = opened(file)
    assert send(store, HAND_ONE) == ACCEPTED
    assert send(store, HAND_TWO, table="U") == Submission("rejected", "table_mismatch", "table", True)
    assert send(store, HAND_TWO, hand_no=3) == Submission("rejected", "hand_number_gap", "hand_no", True)
    store._db.execute("BEGIN")  # the caller's own transaction: not taken over, and said so by the store
    assert send(store, HAND_TWO) == Submission("rejected", "source_unverifiable", "transaction", True)
    assert store._db.in_transaction
    store._db.execute("ROLLBACK")
    assert send(store, HAND_TWO) == ACCEPTED
    store.close()


# ------------------------------------------------- 4. a commit that fails


def boom():
    raise sqlite3.OperationalError("disk I/O error")


@JOURNALS
@pytest.mark.parametrize("hook, held", [("before_commit", 0), ("after_commit", 1)])
def test_a_failure_around_the_commit_is_reported_as_unknown(file, journal, hook, held):
    journal_of(file, journal)
    store = opened(file)
    store.hooks[hook] = boom
    found = send(store, HAND_ONE)
    assert found == Submission("unconfirmed", "outcome_unknown", "store", True)
    assert "disk" not in repr(found)
    store.close()
    audit, texts = stored(file)
    assert (audit.ok, audit.hands) == (True, held)  # not stored before the commit, stored after it
    store = opened(file)
    assert send(store, HAND_ONE) == (DUPLICATE if held else ACCEPTED)  # sent again by the caller, not by the entry
    store.close()
    audit, texts = stored(file)
    assert (audit.ok, audit.hands) == (True, 1) and texts == [dumps(record_of(HAND_ONE))]


@pytest.mark.parametrize("hook", ["before_commit", "after_commit"])
def test_the_entry_does_not_send_a_second_time_by_itself(file, hook):
    store = opened(file)
    calls = []
    real = store.submit
    store.submit = lambda *given: (calls.append(1), real(*given))[1]
    store.hooks[hook] = boom
    assert send(store, HAND_ONE).status == "unconfirmed" and calls == [1]
    store.close()
