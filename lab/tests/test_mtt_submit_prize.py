"""D02-03K: a single PRIZE is `accepted` only when all of it is in the books and the commit is seen.

Cases from Issue #1, comment 8063713405, in temporary files only. P3 and P5
paid 2250 + 250 from 10000: bankroll 7500, pool 2250, next sequence number
2. Each case starts from clean books; an authorizer answers SQLITE_IGNORE
(or, for comparison, SQLITE_DENY) to one operation and SQLITE_OK to all
others. It is set and removed by the test. The ledger neither removes it,
nor reopens its connection, nor tries anything again.
"""

import sqlite3

import pytest

from database.mtt_ledger import MttLedger

from .test_mtt_final_hand import TWO_EVENTS
from .test_mtt_ignored_postings import JOURNALS, USES, entered, lines, reference
from .test_mtt_prize_check import prize
from .test_mtt_table_check import dump

WINNER = TWO_EVENTS[0]  # P3, first place, 11000: bankroll 18500
NOTHING = prize(5, 2, 0)  # P5, second place of a table that pays the first only: bankroll stays 7500
INSERT, UPDATE, TRANSACTION = sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_TRANSACTION


def only(action, first, second=None, verdict=sqlite3.SQLITE_IGNORE):
    """An authorizer for one operation; `second` None means any column."""

    def decide(act, a, b, *_):
        return verdict if (act, a) == (action, first) and second in (None, b) else sqlite3.SQLITE_OK

    return decide


def state(file, owner):
    """(bankroll, pool, fee), (next_seq, settled, unsettled), postings at 2, events at 2, samples at 2."""
    db = sqlite3.connect(file)
    try:
        held = dict(db.execute("SELECT account, cents FROM balances WHERE trajectory_id = ?", (owner,)))
        row = db.execute("SELECT next_seq, settled, unsettled_event FROM trajectories WHERE trajectory_id = ?",
                         (owner,)).fetchone()
        number = [db.execute(f"SELECT COUNT(*) FROM {table} WHERE trajectory_id = ? AND seq = 2", (owner,)).fetchone()[0]
                  for table in ("postings", "events", "equity_samples")]
        return (held["BANK"], held["MTT_POOL"], held["MTT_FEE"]), row, *number
    finally:
        db.close()


ENTERED = ((7500, 2250, 250), (2, 0, 1), 0, 0, 0)
WON = ((18500, -8750, 250), (3, 1, None), 1, 1, 1)
PAID_NOTHING = ((7500, 2250, 250), (3, 1, None), 0, 1, 1)

FAULTS = [  # what is ignored, the event sent
    ("sample", only(INSERT, "equity_samples"), WINNER),
    ("balances", only(UPDATE, "balances"), WINNER),
    ("balances.cents", only(UPDATE, "balances", "cents"), WINNER),
    ("settled", only(UPDATE, "trajectories", "settled"), WINNER),
    ("next_seq", only(UPDATE, "trajectories", "next_seq"), WINNER),
    ("unsettled_event", only(UPDATE, "trajectories", "unsettled_event"), WINNER),
    ("trajectory row", only(UPDATE, "trajectories"), WINNER),
    ("postings", only(INSERT, "postings"), WINNER),
    ("event", only(INSERT, "events"), WINNER),
    ("event of a prize of nothing", only(INSERT, "events"), NOTHING),
    ("sample of a prize of nothing", only(INSERT, "equity_samples"), NOTHING),
    ("trajectory row of a prize of nothing", only(UPDATE, "trajectories"), NOTHING),
    ("begin", only(TRANSACTION, "BEGIN"), WINNER),
    ("commit", only(TRANSACTION, "COMMIT"), WINNER),
    ("commit of a prize of nothing", only(TRANSACTION, "COMMIT"), NOTHING),
]


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("use", USES)
@pytest.mark.parametrize("name, fault, event", FAULTS, ids=[fault[0] for fault in FAULTS])
def test_an_ignored_write_is_not_accepted_and_the_same_connection_books_it_afterwards(
        tmp_path, journal, use, name, fault, event):
    file, ledger = entered(tmp_path, journal, use)
    content, owner = dump(file), event.trajectory_id
    ledger._db.set_authorizer(fault)
    for _ in range(2):  # the fault still there the second time: still not accepted
        with pytest.raises(sqlite3.Error):
            ledger.submit(event)
        assert not ledger._db.in_transaction  # nothing left open
        assert dump(file) == content and state(file, owner) == ENTERED  # another connection: six tables as before

    ledger._db.set_authorizer(None)  # removed by its owner; the same connection, sent again once
    assert ledger.submit(event).code == "accepted"
    assert state(file, owner) == (WON if event is WINNER else PAID_NOTHING)
    assert lines(file, owner) == ([(0, "MTT_POOL", "BANK", 11000)] if event is WINNER else [])
    assert ledger.submit(event).code == "duplicate_ignored"  # and again: nothing twice
    ledger.close()
    assert dump(file) == reference(tmp_path, journal, [event])  # reopened; the other account untouched
    assert state(file, "P5" if event is WINNER else "P3") == ENTERED


def test_ignoring_a_column_that_does_not_change_is_no_fault(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    ledger._db.set_authorizer(only(UPDATE, "trajectories", "status"))  # a prize leaves the status as it is
    assert ledger.submit(WINNER).code == "accepted" and state(file, "P3") == WON
    ledger.close()
    assert dump(file) == reference(tmp_path, "DELETE", [WINNER])


DENIED = [
    ("sample", only(INSERT, "equity_samples", verdict=sqlite3.SQLITE_DENY)),
    ("balances", only(UPDATE, "balances", verdict=sqlite3.SQLITE_DENY)),
    ("trajectory row", only(UPDATE, "trajectories", verdict=sqlite3.SQLITE_DENY)),
    ("postings", only(INSERT, "postings", verdict=sqlite3.SQLITE_DENY)),
    ("event", only(INSERT, "events", verdict=sqlite3.SQLITE_DENY)),
    ("begin", only(TRANSACTION, "BEGIN", verdict=sqlite3.SQLITE_DENY)),
    ("commit", only(TRANSACTION, "COMMIT", verdict=sqlite3.SQLITE_DENY)),
]


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("name, fault", DENIED, ids=[fault[0] for fault in DENIED])
def test_a_refused_write_for_comparison(tmp_path, journal, name, fault):
    file, ledger = entered(tmp_path, journal, "reopened")
    content = dump(file)
    ledger._db.set_authorizer(fault)
    with pytest.raises(sqlite3.Error):
        ledger.submit(WINNER)
    assert not ledger._db.in_transaction and dump(file) == content
    ledger._db.set_authorizer(None)
    assert ledger.submit(WINNER).code == "accepted" and ledger.submit(WINNER).code == "duplicate_ignored"
    ledger.close()
    assert dump(file) == reference(tmp_path, journal, [WINNER])


# ---------------------------------------------------------- transactions


def test_without_a_transaction_of_its_own_nothing_is_written(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content, statements = dump(file), []
    ledger._db.set_authorizer(only(TRANSACTION, "BEGIN"))
    ledger._db.set_trace_callback(statements.append)
    with pytest.raises(sqlite3.OperationalError, match="did not begin"):
        ledger.submit(WINNER)
    assert all(s.split()[0] not in ("INSERT", "UPDATE", "DELETE", "COMMIT", "ROLLBACK") for s in statements)
    ledger.close()
    assert dump(file) == content  # not written outside a transaction and so not in the books


def test_a_commit_not_carried_out_is_not_accepted_and_not_sent_again(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content, statements = dump(file), []
    ledger._db.set_authorizer(only(TRANSACTION, "COMMIT"))
    ledger._db.set_trace_callback(statements.append)
    with pytest.raises(sqlite3.OperationalError, match="not carried out"):
        ledger.submit(WINNER)
    assert not ledger._db.in_transaction and dump(file) == content
    ledger.close()
    assert dump(file) == content


def test_a_rollback_that_fails_too_is_reported_and_nothing_is_accepted(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content = dump(file)

    def decide(act, first, *_):
        return sqlite3.SQLITE_DENY if act == TRANSACTION and first in ("COMMIT", "ROLLBACK") else sqlite3.SQLITE_OK

    ledger._db.set_authorizer(decide)
    with pytest.raises(sqlite3.Error):
        ledger.submit(WINNER)
    assert ledger._db.in_transaction  # it could not be ended: that is the holder's to clear
    assert dump(file) == content  # not committed: another connection sees nothing of it
    ledger._db.set_authorizer(None)
    ledger._db.execute("ROLLBACK")
    assert ledger.submit(WINNER).code == "accepted"
    ledger.close()
    assert dump(file) == reference(tmp_path, "DELETE", [WINNER])


def test_the_callers_transaction_is_not_written_in_and_not_ended(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content = dump(file)
    ledger._db.execute("BEGIN")
    with pytest.raises(sqlite3.OperationalError):
        ledger.submit(WINNER)
    assert ledger._db.in_transaction  # still the caller's
    ledger._db.execute("ROLLBACK")
    assert dump(file) == content
    assert ledger.submit(WINNER).code == "accepted"
    ledger.close()


# ------------------------------------------------- what is kept as it was


def test_the_seams_and_the_answers_other_than_accepted_are_as_before(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content = dump(file)

    class Crash(Exception):
        pass

    def crash(event):
        raise Crash

    ledger.before_commit = crash  # an exception before the commit: rolled back
    with pytest.raises(Crash):
        ledger.submit(WINNER)
    assert dump(file) == content and not ledger._db.in_transaction
    ledger.before_commit, ledger.after_commit = None, crash  # after it: committed, the answer lost
    with pytest.raises(Crash):
        ledger.submit(WINNER)
    assert state(file, "P3") == WON
    ledger.after_commit = None
    assert ledger.submit(WINNER).code == "duplicate_ignored"
    assert ledger.submit(prize(3, 1, 11001)).code != "accepted"  # a conflicting resend: the ledger's own answer
    assert ledger.submit(prize(5, 2, 6500, bank=14001)).code == "balance_mismatch"
    assert ledger.submit(TWO_EVENTS[1]).code == "accepted" and state(file, "P5")[0] == (14000, -4250, 250)
    ledger.close()


def test_balances_that_still_add_up_to_nothing_but_are_a_cent_out(tmp_path, monkeypatch):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content, honest = dump(file), MttLedger._book

    def book(self, e, digest, delta):
        honest(self, e, digest, delta)
        self._db.execute("UPDATE balances SET cents = cents + 1 WHERE trajectory_id = 'P3' AND account = 'BANK'")
        self._db.execute("UPDATE balances SET cents = cents - 1 WHERE trajectory_id = 'P3' AND account = 'MTT_POOL'")

    monkeypatch.setattr(MttLedger, "_book", book)
    with pytest.raises(sqlite3.IntegrityError, match="not in the books as accepted"):
        ledger.submit(WINNER)
    assert dump(file) == content
    ledger.close()


# ------------------- first review: whose transaction, reads that are ignored, numbers too large

READ = sqlite3.SQLITE_READ


def seen_by_another(file):
    db = sqlite3.connect(file)
    try:
        return (db.execute("PRAGMA user_version").fetchone()[0],
                db.execute("SELECT cents FROM balances WHERE trajectory_id = 'P3' AND account = 'BANK'").fetchone()[0])
    finally:
        db.close()


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("seam", [False, True])
def test_a_callers_transaction_with_begin_ignored_is_neither_committed_nor_rolled_back(tmp_path, journal, seam):
    file, ledger = entered(tmp_path, journal, "continued")
    content, db, statements = dump(file), ledger._db, []
    db.execute("BEGIN")
    db.execute("PRAGMA user_version = 7")
    db.execute("SAVEPOINT hold")
    db.execute("PRAGMA user_version = 8")
    db.set_authorizer(only(TRANSACTION, "BEGIN"))
    if seam:
        ledger.before_commit = lambda event: (_ for _ in ()).throw(RuntimeError("before the commit"))
    db.set_trace_callback(statements.append)
    with pytest.raises(sqlite3.OperationalError, match="not the ledger's"):
        ledger.submit(WINNER)
    db.set_trace_callback(None)
    assert statements == []  # refused before anything was sent
    assert db.in_transaction and db.execute("PRAGMA user_version").fetchone()[0] == 8  # the caller's, as it was
    db.execute("ROLLBACK TO hold")  # the savepoint is still there
    assert db.execute("PRAGMA user_version").fetchone()[0] == 7
    assert seen_by_another(file) == (0, 7500) and dump(file) == content  # nothing of it committed

    db.execute("ROLLBACK")  # the caller ends its own transaction and removes its own fault
    db.set_authorizer(None)
    ledger.before_commit = None
    assert ledger.submit(WINNER).code == "accepted" and ledger.submit(WINNER).code == "duplicate_ignored"
    ledger.close()
    assert seen_by_another(file) == (0, 18500) and dump(file) == reference(tmp_path, journal, [WINNER])


def blind_once_written(table, column):
    """The UPDATE of one column is ignored, and from then on so is every read of it."""
    seen = []

    def decide(act, a, b, *_):
        if (act, a, b) == (UPDATE, table, column):
            seen.append(True)
            return sqlite3.SQLITE_IGNORE
        if seen and (act, a, b) == (READ, table, column):
            return sqlite3.SQLITE_IGNORE
        return sqlite3.SQLITE_OK

    return decide


BLIND = [(WINNER, "trajectories", "unsettled_event"), (WINNER, "trajectories", "next_seq"),
         (WINNER, "trajectories", "settled"), (WINNER, "balances", "cents"),
         (NOTHING, "trajectories", "unsettled_event"), (NOTHING, "trajectories", "next_seq"),
         (NOTHING, "trajectories", "settled")]  # a prize of nothing updates no balance


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("event, table, column", BLIND,
                         ids=[f"{'winner' if e is WINNER else 'nothing'}-{c}" for e, _, c in BLIND])
def test_a_null_read_back_through_an_ignored_read_is_not_evidence(tmp_path, journal, event, table, column):
    file, ledger = entered(tmp_path, journal, "reopened")
    content, owner = dump(file), event.trajectory_id
    ledger._db.set_authorizer(blind_once_written(table, column))
    with pytest.raises(sqlite3.Error):
        ledger.submit(event)
    assert not ledger._db.in_transaction and dump(file) == content and state(file, owner) == ENTERED
    ledger._db.set_authorizer(None)
    assert ledger.submit(event).code == "accepted"
    assert state(file, owner) == (WON if event is WINNER else PAID_NOTHING)  # (3, 1, NULL), really cleared
    assert ledger.submit(event).code == "duplicate_ignored"
    ledger.close()
    assert dump(file) == reference(tmp_path, journal, [event])


ALL_COLUMNS = [(table, column) for table, columns in {
    "trajectories": ("trajectory_id", "schedule_json", "fee_bps", "start_cents", "status", "suspended", "fault",
                     "next_seq", "settled", "unsettled_event"),
    "events": ("trajectory_id", "seq", "unit_index", "type", "place", "bank_after_cents", "content_hash"),
    "postings": ("trajectory_id", "seq", "line_no", "payer", "payee", "amount_cents"),
    "balances": ("trajectory_id", "account", "cents"),
    "equity_samples": ("trajectory_id", "seq", "equity_cents"),
    "fault_audit": ("id", "trajectory_id", "kind", "unit_index", "type", "seq", "bound_seq", "offending_hash",
                    "booked_hash"),
}.items() for column in columns]


@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY], ids=["ignore", "deny"])
@pytest.mark.parametrize("table, column", ALL_COLUMNS)
def test_any_column_that_cannot_be_read_gives_an_error_or_the_true_books(tmp_path, table, column, verdict):
    file, ledger = entered(tmp_path, "DELETE", "reopened")
    content = dump(file)
    ledger._db.set_authorizer(only(READ, table, column, verdict=verdict))
    try:
        answer = ledger.submit(WINNER).code
    except sqlite3.Error:
        answer = None
    assert not ledger._db.in_transaction
    ledger._db.set_authorizer(None)
    if answer is None:
        assert dump(file) == content  # refused whole
        assert ledger.submit(WINNER).code == "accepted"
    else:  # a column the booking never reads: accepted, and then really all there
        assert answer == "accepted" and (table, column) in [
            ("fault_audit", c) for c in ("id", "kind", "unit_index", "type", "seq", "bound_seq", "offending_hash",
                                         "booked_hash")]
    assert ledger.submit(WINNER).code == "duplicate_ignored"
    ledger.close()
    assert dump(file) == reference(tmp_path, "DELETE", [WINNER])


# --- a suspended account (M-B of comment 7927358466, stopped by X1 after the third entry)


def suspended_account(tmp_path, journal):
    from .test_mtt_ledger import T, mb

    file = str(tmp_path / "mb.db")
    db = sqlite3.connect(file)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    ledger = MttLedger(file)
    events = mb()
    for event in events[:6]:
        assert ledger.submit(event).code == "accepted"
    from database.mtt_ledger import entry_event

    assert ledger.submit(entry_event(T, 5, 3, 450, 50, 2000)).code == "key_conflict"  # X1
    ledger.close()
    return file, MttLedger(file), events[6], T  # reopened; X1': the ordinary first prize of 11000


def held(ledger, owner):
    summary = ledger.summary(owner)
    return summary.event_count, ledger.balances(owner)["BANK"], summary.audit_count, summary.suspended


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY, None], ids=["ignore", "deny", "read"])
def test_a_suspension_that_cannot_be_read_does_not_let_a_prize_in(tmp_path, journal, verdict):
    file, ledger, first_prize, owner = suspended_account(tmp_path, journal)
    content = dump(file)
    assert held(ledger, owner) == (6, 0, 1, True)
    if verdict is not None:
        ledger._db.set_authorizer(only(READ, "trajectories", "suspended", verdict=verdict))
        with pytest.raises(sqlite3.Error):
            ledger.submit(first_prize)
        assert not ledger._db.in_transaction and dump(file) == content
        ledger._db.set_authorizer(None)
    assert ledger.submit(first_prize).code == "suspended"  # read as it is: refused by the rule, as always
    assert held(ledger, owner) == (6, 0, 1, True) and dump(file) == content
    ledger.close()


# --- a sequence number the file cannot hold


@pytest.mark.parametrize("seq", [2**63 - 1, 2**63, 2**64, -(2**63)])
def test_a_sequence_number_at_the_edge_is_answered_by_the_rules_as_before(tmp_path, seq):
    from database.mtt_ledger import prize_event

    file, ledger = entered(tmp_path, "DELETE", "continued")
    content, far = dump(file), prize_event("P3", seq, 1, 1, 11000, 18500)
    assert ledger.submit(far).code == "out_of_order"  # not booked yet: simply not the next number
    assert not ledger._db.in_transaction and dump(file) == content
    assert ledger.submit(WINNER).code == "accepted"
    booked = dump(file)
    assert ledger.submit(far).code == "duplicate_ignored"  # booked at 2: the same business content sent again
    assert not ledger._db.in_transaction and dump(file) == booked
    ledger.close()


# ---------------- second review: a read ignored at one place only, wherever that place is


def nth_read(first, table=None, column=None, onward=False):
    """Ignore the `first`-th read (of one column, or of any), or every one from it on; `.fired` says if it came."""

    def decide(act, a, b, *_):
        if act != READ or (table, column) not in ((None, None), (a, b)):
            return sqlite3.SQLITE_OK
        decide.count += 1
        if decide.count == first or (onward and decide.count > first):
            decide.fired = True
            return sqlite3.SQLITE_IGNORE
        return sqlite3.SQLITE_OK

    decide.count, decide.fired = 0, False
    return decide


def clean_run(tmp_path, template, event):
    """Without any fault: the answer and the books after sending once, and after sending again."""
    file = str(tmp_path / "clean.db")
    Path(file).write_bytes(template)
    ledger = MttLedger(file)
    first = ledger.submit(event).code
    once = dump(file)
    second = ledger.submit(event).code
    ledger.close()
    return first, once, second, dump(file)


def sweep(tmp_path, template, event, faults):
    """Each fault on a fresh copy: an error with the books untouched, or the true answer with the true books."""
    first, once, second, twice = clean_run(tmp_path, template, event)
    file, outcomes = str(tmp_path / "swept.db"), {"refused": 0, "true": 0}
    for make in faults:
        position = 0
        while True:
            position += 1
            Path(file).write_bytes(template)
            before = dump(file)
            ledger = MttLedger(file)
            fault = make(position)
            ledger._db.set_authorizer(fault)
            try:
                answer = ledger.submit(event).code
            except (sqlite3.Error, AssertionError):
                answer = None
            assert not ledger._db.in_transaction
            ledger._db.set_authorizer(None)
            if answer is None:
                assert dump(file) == before  # refused whole: nothing booked, no audit row, no suspension
                assert ledger.submit(event).code == first  # the fault gone: the same connection, sent once
                outcomes["refused"] += 1
            else:
                assert answer == first
                outcomes["true"] += 1
            assert dump(file) == once
            assert ledger.submit(event).code == second and dump(file) == twice
            ledger.close()
            if not fault.fired:  # past the last read there is: every place has been tried
                break
    return outcomes


from pathlib import Path

EVERY_COLUMN = [lambda k, t=table, c=column: nth_read(k, t, c) for table, column in ALL_COLUMNS]
SWEEPS = {
    "one read anywhere": [nth_read],
    "one read of each column": EVERY_COLUMN,
    "all reads from one on": [lambda k: nth_read(k, onward=True)],
    "all reads of a column from one on": [lambda k, t=table, c=column: nth_read(k, t, c, onward=True)
                                          for table, column in ALL_COLUMNS],
}


def templates(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued", "template.db")
    ledger.close()
    fresh = Path(file).read_bytes()
    ledger = MttLedger(file)
    assert ledger.submit(WINNER).code == "accepted"
    ledger.close()
    return fresh, Path(file).read_bytes()


@pytest.mark.parametrize("how", SWEEPS)
@pytest.mark.parametrize("case", ["first prize", "prize of nothing", "sent again", "sent again as seq 8",
                                  "sent again as second place"])
def test_a_read_ignored_at_any_one_place_never_gives_a_wrong_answer_or_wrong_books(tmp_path, case, how):
    from database.mtt_ledger import prize_event

    fresh, booked = templates(tmp_path)
    template, event, clean = {
        "first prize": (fresh, WINNER, "accepted"),
        "prize of nothing": (fresh, NOTHING, "accepted"),
        "sent again": (booked, WINNER, "duplicate_ignored"),
        "sent again as seq 8": (booked, prize_event("P3", 8, 1, 1, 11000, 18500), "duplicate_ignored"),
        "sent again as second place": (booked, prize_event("P3", 2, 1, 2, 11000, 18500), "key_conflict"),
    }[case]
    assert clean_run(tmp_path, template, event)[0] == clean  # what it is with nothing wrong
    outcomes = sweep(tmp_path, template, event, SWEEPS[how])
    assert outcomes["refused"] > 0 and outcomes["true"] > 0  # the sweep reached reads that matter and its own end


@pytest.mark.parametrize("journal", JOURNALS)
def test_an_identical_resend_with_one_read_ignored_does_not_suspend_the_account(tmp_path, journal):
    from database.mtt_ledger import close_event

    position = 0
    while True:
        position += 1
        file, ledger = entered(tmp_path, journal, "continued", f"resend{position}.db")
        assert ledger.submit(WINNER).code == "accepted"
        booked = dump(file)
        fault = nth_read(position, "events", "type")
        ledger._db.set_authorizer(fault)
        try:
            assert ledger.submit(WINNER).code == "duplicate_ignored"
        except (sqlite3.Error, AssertionError):
            pass
        ledger._db.set_authorizer(None)
        assert dump(file) == booked  # no audit row, not suspended, either way
        assert ledger.summary("P3").audit_count == 0 and not ledger.summary("P3").suspended
        assert ledger.submit(WINNER).code == "duplicate_ignored"
        assert ledger.submit(close_event("P3", 3, 2, 18500)).code == "accepted"  # the account goes on
        ledger.close()
        if not fault.fired:
            break
    assert position > 2  # both places where the column is read were tried


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("event", [WINNER, NOTHING], ids=["winner", "nothing"])
@pytest.mark.parametrize("table", ["trajectories", "balances"])
def test_the_owner_column_ignored_wherever_it_is_read_never_leaves_half_a_booking(tmp_path, journal, event, table):
    """Every set of two or more of the places where the owner's column is read, not only one place."""
    import itertools

    file, ledger = entered(tmp_path, journal, "continued", "count.db")
    counter = nth_read(0, table, "trajectory_id")
    ledger._db.set_authorizer(counter)
    assert ledger.submit(event).code == "accepted"
    ledger.close()
    places = range(1, counter.count + 1)
    chosen = [set(c) for n in range(2, counter.count + 1) for c in itertools.combinations(places, n)]
    assert len(chosen) >= 11  # at least four places: 2**4 - 4 - 1
    reference_books, owner = reference(tmp_path, journal, [event]), event.trajectory_id
    for number, these in enumerate(chosen):
        file, ledger = entered(tmp_path, journal, "continued", f"set{number}.db")
        content, seen = dump(file), [0]

        def decide(act, a, b, *_, these=these, seen=seen):
            if (act, a, b) != (READ, table, "trajectory_id"):
                return sqlite3.SQLITE_OK
            seen[0] += 1
            return sqlite3.SQLITE_IGNORE if seen[0] in these else sqlite3.SQLITE_OK

        ledger._db.set_authorizer(decide)
        try:
            assert ledger.submit(event).code == "accepted"
        except (sqlite3.Error, AssertionError):
            assert dump(file) == content and state(file, owner) == ENTERED
            ledger._db.set_authorizer(None)
            assert ledger.submit(event).code == "accepted"
        ledger._db.set_authorizer(None)
        assert not ledger._db.in_transaction and dump(file) == reference_books
        assert state(file, owner) == (WON if event is WINNER else PAID_NOTHING)  # (3, 1, NULL)
        assert ledger.submit(event).code == "duplicate_ignored"
        ledger.close()


def test_an_account_that_is_not_whole_in_the_books_is_not_confirmed(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    db = sqlite3.connect(file)
    db.execute("PRAGMA foreign_keys = OFF")
    db.execute("DELETE FROM balances WHERE trajectory_id = 'P5' AND account = 'MTT_FEE'")
    db.execute("UPDATE balances SET cents = 2500 WHERE trajectory_id = 'P5' AND account = 'MTT_POOL'")  # sums to 0
    db.commit()
    db.close()
    content = dump(file)
    with pytest.raises(sqlite3.IntegrityError, match="not whole"):
        ledger.submit(NOTHING)  # a prize of nothing touches no balance, and still the account must be all there
    assert not ledger._db.in_transaction and dump(file) == content
    ledger.close()


# ---------------- third review: values the entry accepts that are not plain int or str

import enum
from fractions import Fraction


class N(enum.IntEnum):
    ONE = 1
    TWO = 2
    FIVE = 5


class Name(enum.StrEnum):
    A = "A"
    P3 = "P3"


def mb_at_t6(tmp_path, journal):
    """M-B of comments 7867006612 and 7927358466 on trajectory "A", after T6: the first prize of 11000 booked."""
    from .test_mtt_ledger import mb

    file = str(tmp_path / "enum.db")
    db = sqlite3.connect(file)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    ledger, events = MttLedger(file), mb("A")
    for event in events[:7]:
        assert ledger.submit(event).code == "accepted"
    return file, ledger, events


def figures(ledger, owner="A"):
    s = ledger.summary(owner)
    return s.event_count, s.audit_count, s.bank_cents, s.settled_events, s.max_drawdown, s.suspended, s.fault


T6 = (7, 0, 11000, 3, Fraction(3, 4), False, False)
STOPPED = (7, 1, 11000, 3, Fraction(3, 4), True, True)


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("plain", [True, False], ids=["plain", "enum"])
@pytest.mark.parametrize("case, code", [("X4", "seq_conflict"), ("X2", "key_conflict")])
def test_a_conflict_sent_with_an_equal_enum_is_the_same_conflict(tmp_path, journal, plain, case, code):
    from database.mtt_ledger import entry_event, prize_event

    file, ledger, events = mb_at_t6(tmp_path, journal)
    assert figures(ledger) == T6
    if case == "X4":  # the fourth entry under sequence number 5, which the third entry holds
        conflict = entry_event("A", 5 if plain else N.FIVE, 4, 450, 50, 10500)
    else:  # the first prize of the third tournament reported again as second place
        conflict = prize_event("A" if plain else Name.A, 6, 3, 2, 11000, 11000)
    assert ledger.submit(conflict).code == code
    for _ in range(2):  # now, and after the file is opened again
        assert figures(ledger) == STOPPED
        assert ledger.submit(events[7]).code == "suspended"  # the 500 of the fourth entry is not taken
        assert figures(ledger) == STOPPED
        ledger.close()
        ledger = MttLedger(file)
    ledger.close()


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_resend_and_a_summary_under_an_equal_enum_are_as_under_the_string(tmp_path, journal):
    file, ledger, events = mb_at_t6(tmp_path, journal)
    assert ledger.submit(events[7]).code == "accepted"  # T7
    content, t7 = dump(file), events[7]
    again = type(t7)(**{**{f: getattr(t7, f) for f in t7.__dataclass_fields__}, "trajectory_id": Name.A})
    assert ledger.submit(again).code == "duplicate_ignored" and dump(file) == content
    assert ledger.summary(Name.A) == ledger.summary("A") and ledger.summary("A").bank_cents == 10500
    assert ledger.balances(Name.A) == ledger.balances("A")
    ledger.close()


@pytest.mark.parametrize("journal", JOURNALS)
def test_an_occupied_number_sent_as_an_equal_enum_is_a_conflict_not_out_of_order(tmp_path, journal):
    from database.mtt_ledger import prize_event

    file, ledger = entered(tmp_path, journal, "continued")
    assert ledger.submit(prize_event("P3", N.ONE, 1, 1, 11000, 18500)).code == "seq_conflict"
    ledger.close()
    ledger = MttLedger(file)
    summary = ledger.summary("P3")
    assert (summary.audit_count, summary.fault, summary.suspended, summary.bank_cents) == (1, True, True, 7500)
    assert ledger.submit(WINNER).code == "suspended" and ledger.summary("P3").bank_cents == 7500
    ledger.close()


ENUMS = {"trajectory": {"trajectory_id": Name.P3}, "seq": {"seq": N.TWO}, "unit": {"unit_index": N.ONE},
         "place": {"place": N.ONE},
         "all": {"trajectory_id": Name.P3, "seq": N.TWO, "unit_index": N.ONE, "place": N.ONE}}


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("field", ENUMS)
def test_a_prize_with_enum_fields_is_booked_and_confirmed_as_the_plain_one(tmp_path, journal, field):
    file, ledger = entered(tmp_path, journal, "continued")
    event = type(WINNER)(**{**{f: getattr(WINNER, f) for f in WINNER.__dataclass_fields__}, **ENUMS[field]})
    assert ledger.submit(event).code == "accepted"
    assert ledger.submit(WINNER).code == "duplicate_ignored" and ledger.submit(event).code == "duplicate_ignored"
    ledger.close()
    assert dump(file) == reference(tmp_path, journal, [WINNER])  # plain integers and strings in the file


@pytest.mark.parametrize("seq", [True, 2.0])
def test_a_boolean_or_float_sequence_number_is_still_refused(tmp_path, seq):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content = dump(file)
    event = type(WINNER)(**{**{f: getattr(WINNER, f) for f in WINNER.__dataclass_fields__}, "seq": seq})
    assert ledger.submit(event).status == "rejected" and dump(file) == content
    ledger.close()
