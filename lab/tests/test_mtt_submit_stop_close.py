"""D02-03M: a single STOP or CLOSE is `accepted` only when all of it is in the books and the commit is seen.

Cases from Issue #1, comment 8071313764, in temporary files only. P5 is
opened with 10000 and has paid 2250 + 250; it must not change. For STOP, P3
is opened with 2400 over the schedule (2500,), which it cannot afford. For
CLOSE, P3 is opened with 10000, pays 2250 + 250 and wins 11000. An
authorizer answers SQLITE_IGNORE or SQLITE_DENY to one operation and
SQLITE_OK to all others. It is set and removed by the test. The ledger
neither removes it, nor reopens its connection, nor tries anything again.
"""

import dataclasses
import enum
import sqlite3
from pathlib import Path

import pytest

from database.mtt_ledger import (
    MttLedger,
    close_event,
    entry_event,
    open_event,
    prize_event,
    stop_event,
)

from .test_mtt_ignored_postings import JOURNALS
from .test_mtt_submit_prize import (
    INSERT,
    TRANSACTION,
    UPDATE,
    Name,
    nth_read,
    only,
    sweep,
)
from .test_mtt_table_check import dump

STOP = stop_event("P3", 1, 1, 2400)
CLOSE = close_event("P3", 3, 2, 18500)
EARLIER = {
    id(STOP): [open_event("P3", 2400, (2500,), 1000)],
    id(CLOSE): [open_event("P3", 10000, (2500,), 1000), entry_event("P3", 1, 1, 2250, 250, 7500),
                prize_event("P3", 2, 1, 1, 11000, 18500)],
}
BOTH = pytest.mark.parametrize("event", [STOP, CLOSE], ids=["stop", "close"])
IGNORE, DENY = sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY


def books(tmp_path, journal, event, name="books.db"):
    """P5 opened and entered; P3 as it is just before `event`."""
    file = str(tmp_path / name)
    db = sqlite3.connect(file)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    ledger = MttLedger(file)
    control = [open_event("P5", 10000, (2500,), 1000), entry_event("P5", 1, 1, 2250, 250, 7500)]
    for done in control + EARLIER[id(event)]:
        assert ledger.submit(done).code == "accepted"
    return file, ledger


def end(file, owner="P3"):
    """(status, next_seq, settled, unsettled_event) and the (seq, type) of the last event."""
    db = sqlite3.connect(file)
    try:
        return (db.execute("SELECT status, next_seq, settled, unsettled_event FROM trajectories"
                           " WHERE trajectory_id = ?", (owner,)).fetchone(),
                db.execute("SELECT seq, type FROM events WHERE trajectory_id = ? ORDER BY seq DESC", (owner,)).fetchone())
    finally:
        db.close()


BEFORE = {id(STOP): (("open", 1, 0, None), (0, "OPEN")), id(CLOSE): (("open", 3, 1, None), (2, "PRIZE"))}
AFTER = {id(STOP): (("stopped", 2, 0, None), (1, "STOP")), id(CLOSE): (("completed", 4, 1, None), (3, "CLOSE"))}
UNTOUCHED = ("postings", "balances", "equity_samples", "fault_audit")

FAULTS = [  # the first four are the review's
    ("event", (INSERT, "events")),
    ("trajectory row", (UPDATE, "trajectories")),
    ("status", (UPDATE, "trajectories", "status")),
    ("next_seq", (UPDATE, "trajectories", "next_seq")),
    ("begin", (TRANSACTION, "BEGIN")),
    ("commit", (TRANSACTION, "COMMIT")),
]


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("verdict", [IGNORE, DENY], ids=["ignore", "deny"])
@pytest.mark.parametrize("name, operation", FAULTS, ids=[fault[0] for fault in FAULTS])
@BOTH
def test_an_ending_that_is_not_all_written_is_an_error_and_nothing_is_booked(tmp_path, journal, verdict, name,
                                                                           operation, event):
    file, ledger = books(tmp_path, journal, event)
    content = dump(file)
    assert end(file) == BEFORE[id(event)]
    ledger._db.set_authorizer(only(*operation, verdict=verdict))
    with pytest.raises(sqlite3.Error):
        ledger.submit(event)
    assert not ledger._db.in_transaction  # nothing left open
    assert dump(file) == content  # the six tables as before
    ledger._db.set_authorizer(None)  # removed by the test
    assert ledger.submit(event).code == "accepted"  # the same connection, sent once more, explicitly
    assert ledger.submit(event).code == "duplicate_ignored"
    ledger.close()
    assert end(file) == AFTER[id(event)]
    booked = dump(file)
    assert all(booked[table] == content[table] for table in UNTOUCHED)  # nothing but the event and the trajectory
    assert len(booked["events"]) == len(content["events"]) + 1
    assert [row for row in booked["trajectories"] if row[0] == "P5"] == [
        row for row in content["trajectories"] if row[0] == "P5"]
    clean, plain = books(tmp_path, journal, event, "clean.db")
    assert plain.submit(event).code == "accepted"
    plain.close()
    assert booked == dump(clean)  # table by table what an undisturbed booking leaves


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("column", ["settled", "unsettled_event"])
@BOTH
def test_a_column_an_ending_leaves_as_it_is_may_go_unwritten(tmp_path, journal, column, event):
    """The ending sets it to the value it has; ignored, the books are still the true ones. Denied, it is an error."""
    file, ledger = books(tmp_path, journal, event)
    content = dump(file)
    ledger._db.set_authorizer(only(UPDATE, "trajectories", column, verdict=DENY))
    with pytest.raises(sqlite3.Error):
        ledger.submit(event)
    assert not ledger._db.in_transaction and dump(file) == content
    ledger._db.set_authorizer(only(UPDATE, "trajectories", column))
    assert ledger.submit(event).code == "accepted"
    ledger._db.set_authorizer(None)
    ledger.close()
    clean, plain = books(tmp_path, journal, event, "clean.db")
    assert plain.submit(event).code == "accepted"
    plain.close()
    assert end(file) == AFTER[id(event)] and dump(file) == dump(clean)


@pytest.mark.parametrize("onward", [False, True], ids=["one read", "all reads from one on"])
@BOTH
def test_a_read_ignored_at_any_place_gives_an_error_or_the_true_books(tmp_path, event, onward):
    file, ledger = books(tmp_path, "DELETE", event, "template.db")
    ledger.close()
    outcomes = sweep(tmp_path, Path(file).read_bytes(), event, [lambda k: nth_read(k, onward=onward)])
    assert outcomes["refused"] > 0 and outcomes["true"] > 0


@pytest.mark.parametrize("journal", JOURNALS)
@BOTH
def test_a_failure_before_the_commit_books_nothing_and_one_after_it_leaves_it_booked(tmp_path, journal, event):
    file, ledger = books(tmp_path, journal, event)
    content = dump(file)
    ledger.before_commit = lambda sent: (_ for _ in ()).throw(RuntimeError("before the commit"))
    with pytest.raises(RuntimeError):
        ledger.submit(event)
    assert not ledger._db.in_transaction and dump(file) == content
    ledger.before_commit = None
    ledger.after_commit = lambda sent: (_ for _ in ()).throw(RuntimeError("after the commit"))
    with pytest.raises(RuntimeError):  # the answer is lost; the booking is not
        ledger.submit(event)
    ledger.after_commit = None
    assert end(file) == AFTER[id(event)] and ledger.submit(event).code == "duplicate_ignored"
    ledger.close()


@BOTH
def test_a_callers_transaction_is_refused_before_anything_is_sent(tmp_path, event):
    file, ledger = books(tmp_path, "DELETE", event)
    content = dump(file)
    ledger._db.execute("BEGIN")
    ledger._db.execute("PRAGMA user_version = 7")
    with pytest.raises(sqlite3.OperationalError, match="not the ledger's"):
        ledger.submit(event)
    assert ledger._db.in_transaction and ledger._db.execute("PRAGMA user_version").fetchone()[0] == 7
    ledger._db.execute("ROLLBACK")
    assert dump(file) == content and ledger.submit(event).code == "accepted"
    ledger.close()


class Number(enum.IntEnum):
    ONE = 1
    TWO = 2
    THREE = 3


class Kind(enum.StrEnum):
    STOP = "STOP"
    CLOSE = "CLOSE"


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("first", ["enum", "plain"])
@BOTH
def test_an_ending_given_in_equal_enums_is_booked_as_the_plain_one(tmp_path, journal, first, event):
    typed = dataclasses.replace(event, type=Kind(event.type), trajectory_id=Name.P3, seq=Number(event.seq),
                                unit_index=Number(event.unit_index))
    assert typed == event and type(typed.type) is not str
    file, ledger = books(tmp_path, journal, event)
    assert ledger.submit(typed if first == "enum" else event).code == "accepted"
    assert ledger.submit(event).code == "duplicate_ignored" and ledger.submit(typed).code == "duplicate_ignored"
    ledger.close()
    clean, plain = books(tmp_path, journal, event, "clean.db")
    assert plain.submit(event).code == "accepted"
    plain.close()
    assert end(file) == AFTER[id(event)] and dump(file) == dump(clean)


@pytest.mark.parametrize("journal", JOURNALS)
@BOTH
def test_after_the_ending_a_new_key_is_refused_and_a_changed_ending_is_a_fault(tmp_path, journal, event):
    file, ledger = books(tmp_path, journal, event)
    assert ledger.submit(event).code == "accepted"
    booked = dump(file)
    after, next_seq = ("after_stop", 2) if event is STOP else ("after_close", 4)
    assert ledger.submit(entry_event("P3", next_seq, 9, 2250, 250, 0)).code == after  # a key not booked
    assert dump(file) == booked
    changed = dataclasses.replace(event, bank_after_cents=event.bank_after_cents + 1)
    assert ledger.submit(changed).code == "key_conflict"  # the booked key with other content
    summary = ledger.summary("P3")
    assert (summary.audit_count, summary.fault, summary.status) == (1, True, AFTER[id(event)][0][0])
    assert ledger.submit(event).code == "duplicate_ignored"
    ledger.close()
