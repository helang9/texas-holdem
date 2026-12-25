"""D02-03N: `summary` and `journal` read in a transaction of the ledger's own, begun and ended for certain.

Cases from Issue #1, comment 8072469609, in temporary files only. An
authorizer answers SQLITE_IGNORE or SQLITE_DENY to BEGIN or COMMIT and
SQLITE_OK to all else. It is set and removed by the test. The ledger neither
removes it, nor reopens its connection, nor tries anything again.
"""

import sqlite3

import pytest

from database.mtt_ledger import (
    MttLedger,
    close_event,
    entry_event,
    open_event,
    prize_event,
)

from .test_mtt_ignored_postings import JOURNALS
from .test_mtt_submit_prize import TRANSACTION, only
from .test_mtt_table_check import dump

IGNORE, DENY = sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY
ENTRIES = pytest.mark.parametrize("read", ["summary", "journal"])
OPENED = open_event("P3", 2400, (2500,), 1000)
WON = [open_event("P3", 10000, (2500,), 1000), entry_event("P3", 1, 1, 2250, 250, 7500),
       prize_event("P3", 2, 1, 1, 11000, 18500)]
CLOSE = close_event("P3", 3, 2, 18500)


def books(tmp_path, journal, events):
    file = str(tmp_path / "read.db")
    db = sqlite3.connect(file)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    ledger = MttLedger(file)
    for event in events:
        assert ledger.submit(event).code == "accepted"
    return file, ledger


def version_seen_by_another(file):
    db = sqlite3.connect(file)
    try:
        return db.execute("PRAGMA user_version").fetchone()[0]
    finally:
        db.close()


def tables_read(ledger, call):
    """What the call gives or raises, and the statements that read a table while it ran."""
    statements = []
    ledger._db.set_trace_callback(statements.append)
    try:
        try:
            return call(), [s for s in statements if "FROM" in s]
        except sqlite3.Error as error:
            return error, [s for s in statements if "FROM" in s]
    finally:
        ledger._db.set_trace_callback(None)


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("fault", [True, False], ids=["begin ignored", "no fault"])
@ENTRIES
def test_a_callers_transaction_is_neither_joined_nor_ended_by_a_read(tmp_path, journal, read, fault):
    file, ledger = books(tmp_path, journal, [OPENED])
    content, db = dump(file), ledger._db
    expected = getattr(ledger, read)("P3")
    db.execute("BEGIN")
    db.execute("PRAGMA user_version = 7")
    db.execute("SAVEPOINT hold")
    db.execute("PRAGMA user_version = 8")
    if fault:
        db.set_authorizer(only(TRANSACTION, "BEGIN"))
    statements = []
    db.set_trace_callback(statements.append)
    with pytest.raises(sqlite3.OperationalError, match="not the ledger's"):
        getattr(ledger, read)("P3")
    db.set_trace_callback(None)
    assert statements == []  # refused before anything was sent
    assert db.in_transaction and db.execute("PRAGMA user_version").fetchone()[0] == 8
    db.execute("ROLLBACK TO hold")  # the savepoint is still there
    assert db.execute("PRAGMA user_version").fetchone()[0] == 7  # this connection still sees its own change
    assert version_seen_by_another(file) == 0  # and nothing of it was committed
    db.execute("ROLLBACK")  # the caller ends its own transaction
    db.set_authorizer(None)
    assert version_seen_by_another(file) == 0 and dump(file) == content
    assert getattr(ledger, read)("P3") == expected
    ledger.close()


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("verdict", [IGNORE, DENY], ids=["ignore", "deny"])
@pytest.mark.parametrize("statement", ["BEGIN", "COMMIT"])
@ENTRIES
def test_a_read_transaction_that_does_not_begin_or_end_gives_nothing(tmp_path, journal, read, statement, verdict):
    file, ledger = books(tmp_path, journal, WON)
    content = dump(file)
    expected = getattr(ledger, read)("P3")
    ledger._db.set_authorizer(only(TRANSACTION, statement, verdict=verdict))
    answer, reads = tables_read(ledger, lambda: getattr(ledger, read)("P3"))
    assert isinstance(answer, sqlite3.Error)  # no result is given out
    assert not ledger._db.in_transaction  # and the ledger's own transaction is not left open
    if statement == "BEGIN":
        assert reads == []  # not begun: no table is read
    else:
        assert reads  # begun and read, then not seen to end
    ledger._db.set_authorizer(None)  # removed by the test
    assert getattr(ledger, read)("P3") == expected and not ledger._db.in_transaction
    assert dump(file) == content
    assert ledger.submit(CLOSE).code == "accepted"  # the connection writes as before
    ledger.close()


@pytest.mark.parametrize("journal", JOURNALS)
@ENTRIES
def test_an_error_while_reading_ends_the_ledgers_own_transaction(tmp_path, journal, read):
    ledger = books(tmp_path, journal, WON)[1]
    with pytest.raises(KeyError if read == "summary" else sqlite3.Error):
        if read == "summary":
            ledger.summary("nobody")
        else:
            ledger._db.set_authorizer(only(sqlite3.SQLITE_READ, "events", "seq", verdict=DENY))
            ledger.journal("P3")
    ledger._db.set_authorizer(None)
    assert not ledger._db.in_transaction
    assert ledger.summary("P3").bank_cents == 18500 and len(ledger.journal("P3")) == 3
    ledger.close()


def summary_while_another_closes(tmp_path, faulty):
    """A summary of P3 in WAL; once its trajectory row is read, another connection books the CLOSE."""
    file, reader = books(tmp_path, "WAL", WON)
    seen = {"row": False, "closed": False}

    def trace(sql):
        if "FROM trajectories" in sql:
            seen["row"] = True
        elif seen["row"] and not seen["closed"]:
            seen["closed"] = True
            writer = MttLedger(file)
            assert writer.submit(CLOSE).code == "accepted"  # WAL: a reader does not hold a writer back
            writer.close()

    if faulty:
        reader._db.set_authorizer(lambda act, a, *_: IGNORE if (act, a) in (
            (TRANSACTION, "BEGIN"), (TRANSACTION, "COMMIT")) else sqlite3.SQLITE_OK)
    reader._db.set_trace_callback(trace)
    try:
        first = reader.summary("P3")
    except sqlite3.Error as error:
        first = error
    reader._db.set_trace_callback(None)
    reader._db.set_authorizer(None)
    if not seen["closed"]:  # the read never started: the other connection books now
        writer = MttLedger(file)
        assert writer.submit(CLOSE).code == "accepted"
        writer.close()
    second = reader.summary("P3")
    reader.close()
    return first, second, seen


def test_in_wal_a_summary_is_one_state_while_another_connection_closes_the_account(tmp_path):
    first, second, seen = summary_while_another_closes(tmp_path, faulty=False)
    assert seen["closed"]  # the CLOSE was committed in the middle of the read
    assert (first.status, first.event_count, first.bank_cents) == ("open", 3, 18500)
    assert (second.status, second.event_count, second.bank_cents) == ("completed", 4, 18500)


def test_in_wal_with_begin_and_commit_ignored_the_summary_stops_instead_of_mixing_two_states(tmp_path):
    first, second, seen = summary_while_another_closes(tmp_path, faulty=True)
    assert isinstance(first, sqlite3.OperationalError) and "did not begin" in str(first)
    assert not seen["row"]  # stopped before the trajectory was read: never (open, 4)
    assert (second.status, second.event_count) == ("completed", 4)
