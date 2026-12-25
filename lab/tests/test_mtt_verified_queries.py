"""D02-03O: `summary`, `journal`, `balances` and `audit` give only what could really be read.

Cases from Issue #1, comment 8073619991, in temporary files only. P5 is
opened with 2400 and is the account that must not change. P3 plays M-B of
comment 7927358466 up to its third entry and is then stopped by a conflict:
the same entry again as 2400 + 100. An authorizer answers SQLITE_IGNORE or
SQLITE_DENY to the read of one column and SQLITE_OK to all else. It is set
and removed by the test. The ledger neither removes it, nor reopens its
connection, nor tries anything again, nor writes.
"""

import sqlite3
from fractions import Fraction

import pytest

from database.mtt_ledger import MttLedger, entry_event, open_event

from .test_mtt_ignored_postings import JOURNALS
from .test_mtt_ledger import MB_BALANCES, MB_JOURNAL, mb
from .test_mtt_submit_prize import ALL_COLUMNS, Name, only
from .test_mtt_table_check import dump

READ, IGNORE, DENY = sqlite3.SQLITE_READ, sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY
SEED, BANK, POOL, FEE = "SEED", "BANK", "MTT_POOL", "MTT_FEE"

JOURNAL = [(*row[:5], row[5]) for row in MB_JOURNAL[:6]]  # six events, seven postings
BALANCES = {SEED: -10000, BANK: 0, POOL: 9000, FEE: 1000}
AUDIT = [("key_conflict", 3, "ENTRY", 5)]
P5 = {SEED: -2400, BANK: 2400, POOL: 0, FEE: 0}


def stopped(tmp_path, journal):
    file = str(tmp_path / "queries.db")
    db = sqlite3.connect(file)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    ledger = MttLedger(file)
    assert ledger.submit(open_event("P5", 2400, (2500,), 1000)).code == "accepted"
    for event in mb("P3")[:6]:
        assert ledger.submit(event).code == "accepted"
    assert ledger.submit(entry_event("P3", 5, 3, 2400, 100, 0)).code == "key_conflict"
    ledger.close()
    return file, MttLedger(file)  # opened again


def figures(summary):
    return (summary.status, summary.suspended, summary.fault, summary.event_count, summary.audit_count,
            summary.bank_cents, summary.settled_events, summary.unsettled_event, summary.entered_events,
            summary.wins, summary.total_spent_cents, summary.total_prize_cents, summary.max_drawdown)


# settled equity 10000 -> 5000 -> 2500: three quarters lost; the bankroll of 0 after the third entry is not sampled
SUMMARY = ("open", True, True, 6, 1, 0, 2, 3, 3, 0, 10000, 0, Fraction(3, 4))
TRUE = {"summary": SUMMARY, "journal": JOURNAL, "balances": BALANCES, "audit": AUDIT}


def ask(ledger, entry, owner="P3"):
    answer = getattr(ledger, entry)(owner)
    return figures(answer) if entry == "summary" else answer


def test_the_books_without_a_fault_are_as_written_out(tmp_path):
    ledger = stopped(tmp_path, "DELETE")[1]
    assert sum(len(row[5]) for row in JOURNAL) == 7 and len(JOURNAL) == 6
    for entry, true in TRUE.items():
        assert ask(ledger, entry) == true
    assert ledger.balances("P5") == P5 and ledger.audit("P5") == [] and len(ledger.journal("P5")) == 1
    ledger.close()


REVIEWED = [  # entry, table, column: the review's cases
    ("summary", "equity_samples", "trajectory_id"),
    ("summary", "trajectories", "unsettled_event"),
    ("summary", "trajectories", "suspended"),
    ("summary", "trajectories", "fault"),
    ("summary", "fault_audit", "trajectory_id"),
    ("audit", "fault_audit", "trajectory_id"),
    ("journal", "events", "trajectory_id"),
    ("journal", "postings", "seq"),
    ("balances", "balances", "trajectory_id"),
]


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("verdict", [IGNORE, DENY], ids=["ignore", "deny"])
@pytest.mark.parametrize("entry, table, column", REVIEWED, ids=[f"{e}-{t}.{c}" for e, t, c in REVIEWED])
def test_a_column_that_cannot_be_read_is_an_error_not_a_smaller_report(tmp_path, journal, verdict, entry, table,
                                                                     column):
    file, ledger = stopped(tmp_path, journal)
    content = dump(file)
    ledger._db.set_authorizer(only(READ, table, column, verdict=verdict))
    with pytest.raises(sqlite3.Error):
        getattr(ledger, entry)("P3")
    assert not ledger._db.in_transaction
    ledger._db.set_authorizer(None)  # removed by the test
    assert ask(ledger, entry) == TRUE[entry]  # the same connection reads the true values
    assert dump(file) == content and ledger.balances("P5") == P5  # nothing written, the other account as it was
    ledger.close()


@pytest.mark.parametrize("verdict", [IGNORE, DENY], ids=["ignore", "deny"])
@pytest.mark.parametrize("entry", TRUE)
@pytest.mark.parametrize("table, column", ALL_COLUMNS, ids=[f"{t}.{c}" for t, c in ALL_COLUMNS])
def test_every_column_of_every_table_gives_an_error_or_the_true_answer(tmp_path, entry, table, column, verdict):
    file, ledger = stopped(tmp_path, "DELETE")
    content = dump(file)
    ledger._db.set_authorizer(only(READ, table, column, verdict=verdict))
    try:
        answer = ask(ledger, entry)
    except sqlite3.Error:
        answer = None
    assert not ledger._db.in_transaction
    ledger._db.set_authorizer(None)
    assert answer in (None, TRUE[entry])  # never a wrong report
    assert ask(ledger, entry) == TRUE[entry] and dump(file) == content
    ledger.close()


def reads_of(entry):
    """The tables an entry reads."""
    return {"summary": {"trajectories", "events", "postings", "fault_audit", "equity_samples", "balances"},
            "journal": {"events", "postings"}, "balances": {"balances"}, "audit": {"fault_audit"}}[entry]


@pytest.mark.parametrize("entry", TRUE)
def test_each_entry_refuses_for_every_column_of_the_tables_it_reads(tmp_path, entry):
    ledger = stopped(tmp_path, "DELETE")[1]
    refused = set()
    for table, column in ALL_COLUMNS:
        ledger._db.set_authorizer(only(READ, table, column))
        try:
            ask(ledger, entry)
        except sqlite3.Error:
            refused.add((table, column))
        ledger._db.set_authorizer(None)
    assert refused == {(table, column) for table, column in ALL_COLUMNS if table in reads_of(entry)}
    ledger.close()


@pytest.mark.parametrize("journal", JOURNALS)
def test_the_whole_of_m_b_without_a_conflict(tmp_path, journal):
    file = str(tmp_path / "mb.db")
    db = sqlite3.connect(file)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    ledger = MttLedger(file)
    for event in mb("P3"):
        assert ledger.submit(event).code == "accepted"
    ledger.close()
    ledger = MttLedger(file)
    summary = ledger.summary("P3")
    assert (summary.event_count, summary.bank_cents, summary.net_cents, summary.roi, summary.max_drawdown) == (
        10, 10500, 500, Fraction(1, 21), Fraction(3, 4))
    assert (summary.status, summary.suspended, summary.fault, summary.audit_count, summary.wins,
            summary.total_spent_cents, summary.total_prize_cents) == ("completed", False, False, 0, 1, 10500, 11000)
    assert ledger.journal("P3") == MB_JOURNAL and ledger.balances("P3") == MB_BALANCES and ledger.audit("P3") == []
    ledger.close()


def test_the_ordinary_meanings_are_kept(tmp_path):
    ledger = stopped(tmp_path, "DELETE")[1]
    with pytest.raises(KeyError):
        ledger.summary("nobody")  # an unknown trajectory, as before
    assert ledger.journal("nobody") == [] and ledger.balances("nobody") == {} and ledger.audit("nobody") == []
    assert [row[0] for row in ledger.journal("P3")] == [0, 1, 2, 3, 4, 5]  # in sequence order
    assert ledger.journal("P3")[2][5] == ()  # a prize of nothing has no postings
    assert ledger.journal("P3")[1][5] == ((BANK, FEE, 500), (BANK, POOL, 4500))  # postings in their stored order
    for entry, true in TRUE.items():  # an equal StrEnum finds the same account
        assert ask(ledger, entry, Name.P3) == true
    ledger._db.execute("BEGIN")  # balances and audit are single reads and take no transaction of their own
    assert ledger.balances("P3") == BALANCES and ledger.audit("P3") == AUDIT and ledger._db.in_transaction
    ledger._db.execute("ROLLBACK")
    ledger.close()
