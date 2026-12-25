"""D02-03L: a single OPEN or ENTRY is `accepted` only when all of it is in the books and the commit is seen.

Cases from Issue #1, comment 8068894937, in temporary files only. P5 is
opened with 10000 and has paid 2250 + 250; it is the account that must not
change. P3 is opened with 10000 over the schedule (2500,) at 10% and then
pays 2250 + 250. An authorizer answers SQLITE_IGNORE or SQLITE_DENY to one
operation and SQLITE_OK to all others. It is set and removed by the test.
The ledger neither removes it, nor reopens its connection, nor tries
anything again.
"""

import sqlite3
from pathlib import Path

import pytest

from database.mtt_ledger import MttLedger, entry_event, open_event

from .test_mtt_ignored_postings import JOURNALS
from .test_mtt_submit_prize import (
    INSERT,
    TRANSACTION,
    UPDATE,
    N,
    Name,
    nth_read,
    only,
    sweep,
)
from .test_mtt_table_check import dump

OPENING = open_event("P3", 10000, (2500,), 1000)
ENTRY = entry_event("P3", 1, 1, 2250, 250, 7500)
IGNORE, DENY = sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY


def books(tmp_path, journal, event, name="books.db"):
    """P5 opened and entered; P3 as it is just before `event`."""
    file = str(tmp_path / name)
    db = sqlite3.connect(file)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    ledger = MttLedger(file)
    first = [open_event("P5", 10000, (2500,), 1000), entry_event("P5", 1, 1, 2250, 250, 7500)]
    for done in first + ([OPENING] if event is ENTRY else []):
        assert ledger.submit(done).code == "accepted"
    return file, ledger


def of(file, owner):
    """Balances, (next_seq, settled, unsettled_event), and the events, postings and samples by sequence number."""
    db = sqlite3.connect(file)
    try:
        def rows(sql):
            return db.execute(sql, (owner,)).fetchall()

        return (dict(rows("SELECT account, cents FROM balances WHERE trajectory_id = ?")),
                rows("SELECT next_seq, settled, unsettled_event FROM trajectories WHERE trajectory_id = ?"),
                rows("SELECT seq, type FROM events WHERE trajectory_id = ? ORDER BY seq"),
                rows("SELECT seq, payer, payee, amount_cents FROM postings WHERE trajectory_id = ? ORDER BY seq, line_no"),
                rows("SELECT seq, equity_cents FROM equity_samples WHERE trajectory_id = ? ORDER BY seq"))
    finally:
        db.close()


ABSENT = ({}, [], [], [], [])
OPENED = ({"SEED": -10000, "BANK": 10000, "MTT_POOL": 0, "MTT_FEE": 0}, [(1, 0, None)], [(0, "OPEN")],
          [(0, "SEED", "BANK", 10000)], [(0, 10000)])
ENTERED = ({"SEED": -10000, "BANK": 7500, "MTT_POOL": 2250, "MTT_FEE": 250}, [(2, 0, 1)],
           [(0, "OPEN"), (1, "ENTRY")],
           [(0, "SEED", "BANK", 10000), (1, "BANK", "MTT_FEE", 250), (1, "BANK", "MTT_POOL", 2250)],
           [(0, 10000)])  # an entry adds two postings and one event, and no sample
BEFORE = {id(OPENING): ABSENT, id(ENTRY): OPENED}
AFTER = {id(OPENING): OPENED, id(ENTRY): ENTERED}

FAULTS = [  # name, the event, the operation that is ignored or denied; the first six are the review's
    ("open: sample", OPENING, (INSERT, "equity_samples")),
    ("open: balances", OPENING, (UPDATE, "balances")),
    ("entry: balances", ENTRY, (UPDATE, "balances")),
    ("entry: trajectory row", ENTRY, (UPDATE, "trajectories")),
    ("entry: next_seq", ENTRY, (UPDATE, "trajectories", "next_seq")),
    ("entry: unsettled_event", ENTRY, (UPDATE, "trajectories", "unsettled_event")),
    ("open: balances.cents", OPENING, (UPDATE, "balances", "cents")),
    ("open: trajectory row", OPENING, (INSERT, "trajectories")),
    ("open: balance rows", OPENING, (INSERT, "balances")),
    ("open: event", OPENING, (INSERT, "events")),
    ("open: postings", OPENING, (INSERT, "postings")),
    ("open: begin", OPENING, (TRANSACTION, "BEGIN")),
    ("open: commit", OPENING, (TRANSACTION, "COMMIT")),
    ("entry: balances.cents", ENTRY, (UPDATE, "balances", "cents")),
    ("entry: event", ENTRY, (INSERT, "events")),
    ("entry: postings", ENTRY, (INSERT, "postings")),
    ("entry: begin", ENTRY, (TRANSACTION, "BEGIN")),
    ("entry: commit", ENTRY, (TRANSACTION, "COMMIT")),
]


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("verdict", [IGNORE, DENY], ids=["ignore", "deny"])
@pytest.mark.parametrize("name, event, operation", FAULTS, ids=[fault[0] for fault in FAULTS])
def test_a_write_that_is_not_carried_out_is_an_error_and_nothing_is_booked(tmp_path, journal, verdict, name,
                                                                         event, operation):
    file, ledger = books(tmp_path, journal, event)
    content, other = dump(file), of(file, "P5")
    assert of(file, "P3") == BEFORE[id(event)]
    ledger._db.set_authorizer(only(*operation, verdict=verdict))
    with pytest.raises(sqlite3.Error):
        ledger.submit(event)
    assert not ledger._db.in_transaction  # nothing left open
    assert dump(file) == content  # the six tables as before
    ledger._db.set_authorizer(None)  # removed by the test
    assert ledger.submit(event).code == "accepted"  # the same connection, sent once more, explicitly
    assert ledger.submit(event).code == "duplicate_ignored"
    ledger.close()
    assert of(file, "P3") == AFTER[id(event)] and of(file, "P5") == other
    clean, plain = books(tmp_path, journal, event, "clean.db")
    assert plain.submit(event).code == "accepted"
    plain.close()
    assert dump(file) == dump(clean)  # table by table what an undisturbed booking leaves


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("column", ["settled", "status"])
def test_a_column_an_entry_leaves_as_it_is_may_go_unwritten(tmp_path, journal, column):
    """The entry sets it to the value it has; ignored, the books are still the true ones. Denied, it is an error."""
    file, ledger = books(tmp_path, journal, ENTRY)
    content = dump(file)
    ledger._db.set_authorizer(only(UPDATE, "trajectories", column, verdict=DENY))
    with pytest.raises(sqlite3.Error):
        ledger.submit(ENTRY)
    assert not ledger._db.in_transaction and dump(file) == content
    ledger._db.set_authorizer(only(UPDATE, "trajectories", column))
    assert ledger.submit(ENTRY).code == "accepted"
    ledger._db.set_authorizer(None)
    ledger.close()
    assert of(file, "P3") == ENTERED


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("event", [OPENING, ENTRY], ids=["open", "entry"])
def test_without_a_fault_the_books_are_as_written_out(tmp_path, journal, event):
    file, ledger = books(tmp_path, journal, event)
    other = of(file, "P5")
    assert ledger.submit(event).code == "accepted" and ledger.submit(event).code == "duplicate_ignored"
    ledger.close()
    assert of(file, "P3") == AFTER[id(event)] and of(file, "P5") == other


@pytest.mark.parametrize("event", [OPENING, ENTRY], ids=["open", "entry"])
@pytest.mark.parametrize("onward", [False, True], ids=["one read", "all reads from one on"])
def test_a_read_ignored_at_any_place_gives_an_error_or_the_true_books(tmp_path, event, onward):
    file, ledger = books(tmp_path, "DELETE", event, "template.db")
    ledger.close()
    outcomes = sweep(tmp_path, Path(file).read_bytes(), event, [lambda k: nth_read(k, onward=onward)])
    assert outcomes["refused"] > 0 and outcomes["true"] > 0


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("event", [OPENING, ENTRY], ids=["open", "entry"])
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
    assert of(file, "P3") == AFTER[id(event)]
    assert ledger.submit(event).code == "duplicate_ignored"
    ledger.close()


@pytest.mark.parametrize("event", [OPENING, ENTRY], ids=["open", "entry"])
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


def test_enum_values_are_booked_and_confirmed_as_plain_ones(tmp_path):
    file, ledger = books(tmp_path, "DELETE", OPENING)
    opening = open_event(Name.P3, 10000, (2500,), 1000)
    entry = entry_event(Name.P3, N.ONE, N.ONE, 2250, 250, 7500)
    assert ledger.submit(opening).code == "accepted" and ledger.submit(OPENING).code == "duplicate_ignored"
    assert ledger.submit(entry).code == "accepted" and ledger.submit(ENTRY).code == "duplicate_ignored"
    ledger.close()
    assert of(file, "P3") == ENTERED


def test_a_conflicting_entry_is_still_a_fault_and_a_rejected_one_still_rejected(tmp_path):
    file, ledger = books(tmp_path, "DELETE", ENTRY)
    content = dump(file)
    assert ledger.submit(entry_event("P3", 1, 1, 2000, 250, 7750)).code == "buyin_mismatch"
    assert ledger.submit(open_event("P3", 9000, (2500,), 1000)).code == "key_conflict"  # opened twice, differently
    assert ledger.summary("P3").suspended and ledger.summary("P3").audit_count == 1
    assert ledger.submit(ENTRY).code == "suspended"
    assert {t: rows for t, rows in dump(file).items() if t not in ("trajectories", "fault_audit")} == {
        t: rows for t, rows in content.items() if t not in ("trajectories", "fault_audit")}
    ledger.close()


# ---------------- first review: the event type given as an equal StrEnum

import dataclasses
import enum

from database.mtt_ledger import prize_event


class Kind(enum.StrEnum):
    OPEN = "OPEN"
    ENTRY = "ENTRY"
    PRIZE = "PRIZE"


FIRST_PRIZE = prize_event("P3", 2, 1, 1, 11000, 18500)
NO_PRIZE = prize_event("P3", 2, 1, 2, 0, 7500)
TYPED = {  # the plain events before it, the event, then BANK, (next_seq, settled, unsettled), events, postings, samples
    "open": ([], OPENING, 10000, (1, 0, None), 1, 1, 1),
    "entry": ([OPENING], ENTRY, 7500, (2, 0, 1), 2, 3, 1),
    "first prize": ([OPENING, ENTRY], FIRST_PRIZE, 18500, (3, 1, None), 3, 4, 2),
    "prize of nothing": ([OPENING, ENTRY], NO_PRIZE, 7500, (3, 1, None), 3, 3, 2),  # an event and a sample, no posting
}


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("first", ["enum", "plain"])
@pytest.mark.parametrize("case", TYPED)
def test_an_event_whose_type_is_an_equal_enum_is_booked_as_the_plain_one(tmp_path, journal, first, case):
    earlier, plain, bank, trajectory, events, postings, samples = TYPED[case]
    typed = dataclasses.replace(plain, type=Kind(plain.type))
    assert typed == plain and type(typed.type) is not str

    def booked(name, sent):
        file, ledger = books(tmp_path, journal, OPENING, name)
        for event in earlier:
            assert ledger.submit(event).code == "accepted"
        for event in sent:
            assert ledger.submit(event).code == "accepted"
        return file, ledger

    file, ledger = booked("typed.db", [typed if first == "enum" else plain])
    assert ledger.submit(plain).code == "duplicate_ignored" and ledger.submit(typed).code == "duplicate_ignored"
    ledger.close()
    balances, row, booked_events, lines, sampled = of(file, "P3")
    assert (balances["BANK"], row, len(booked_events), len(lines), len(sampled)) == (
        bank, [trajectory], events, postings, samples)
    clean, reference = booked("plain.db", [plain])
    reference.close()
    assert dump(file) == dump(clean)  # reopened: the six tables of the plain booking, a plain string in the file
