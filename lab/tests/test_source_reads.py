"""D02-02L: the hand store reads its own file, and knows when a read was not made.

Cases from Issue #1, comment 8019337329: session S, two seats, BUST then FOLD,
bankrolls (200, 400), buy-in 200 each; where a target is involved it holds the
first seven steps. Virtual chips only.

The tests of the entries built on the ledger need the cash ledger of PR #4 at
57a4449 outside the checkout (CASH_LEDGER_FILE, see test_cash_feed) and are
skipped without it; the hand store's own tests always run.
"""

import sqlite3
from pathlib import Path

import pytest

from database.cash_rebuy import RebuyCheck, check_rebuys
from database.hand_store import _COLUMNS, Audit, HandStore, SourceUnanswered

from .test_cash_continuity import filled
from .test_cash_feed import cl
from .test_cash_rebuy import BUST, FOLD, plan

needs_ledger = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")

ONE = ((200, 200), (400, 200))
UNVERIFIABLE = Audit(False, 0, "source_unverifiable", "source")
IGNORE, DENY = sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY
DAMAGE = {
    "hand_steps": "DELETE FROM main.hand_steps WHERE session_id='S' AND hand_no=2 AND kind='actions' AND idx=0",
    "hand_cards": "DELETE FROM main.hand_cards WHERE session_id='S' AND hand_no=2 AND pile='deck' AND idx=51",
    "hand_seats": "UPDATE main.hand_seats SET won = won + 1 WHERE session_id='S' AND hand_no=2 AND seat=0",
    "hands": "UPDATE main.hands SET rake = rake + 1 WHERE session_id='S' AND hand_no=1",
    "sessions": "UPDATE main.sessions SET last_hand_no = 1 WHERE session_id='S'",
}


def source(tmp_path):
    path = str(tmp_path / "source.db")
    filled(path, "S", [BUST, FOLD])
    return path


def selects(numbers=None, verdict=IGNORE):
    """An authorizer answering the chosen SELECT statements (counted from 1; None: all) with `verdict`."""
    count = [0]

    def authorizer(action, *rest):
        if action == sqlite3.SQLITE_SELECT:
            count[0] += 1
            if numbers is None or count[0] in numbers:
                return verdict
        return sqlite3.SQLITE_OK

    return authorizer, count


def counted(store, call):
    """How many SELECT statements `call` makes on the store's connection."""
    authorizer, count = selects(set())
    store._db.set_authorizer(authorizer)
    try:
        call()
    finally:
        store._db.set_authorizer(None)
    return count[0]


# ------------------------------------------- P1: the file, not a stand-in


@pytest.mark.parametrize("table", sorted(DAMAGE))
def test_p1_a_temporary_table_does_not_hide_what_the_file_lacks(tmp_path, table):
    path = source(tmp_path)
    store = HandStore(path)
    store._db.execute(f"CREATE TEMP TABLE {table} AS SELECT * FROM main.{table}")
    kept = store._db.execute(f"SELECT * FROM temp.{table}").fetchall()
    assert store.audit("S") == Audit(True, 2)  # file and copy still agree
    assert store._db.execute(DAMAGE[table]).rowcount == 1
    before = Path(path).read_bytes()
    found = store.audit("S")
    assert not found.ok and found.code != "source_unverifiable"
    assert store.audit("S") == found and not store._db.in_transaction
    with pytest.raises(ValueError):
        store.records("S")
    assert store.submit("S", FOLD).code == "session_blocked"  # real damage still stops writing; nothing is filled in
    assert store._db.execute(f"SELECT * FROM temp.{table}").fetchall() == kept  # the caller's table is as it was
    store.close()
    assert Path(path).read_bytes() == before
    again = HandStore(path)
    assert again.audit("S") == found  # what a fresh connection has always said
    again.close()


def test_p1_the_missing_action_is_named_on_the_same_connection(tmp_path):
    store = HandStore(source(tmp_path))
    store._db.execute("CREATE TEMP TABLE hand_steps AS SELECT * FROM main.hand_steps")
    store._db.execute(DAMAGE["hand_steps"])
    assert store.audit("S") == Audit(False, 1, "rows_differ_from_text", "hand[2].actions[0]")
    found = check_rebuys(store, plan(2), ONE)
    assert found == RebuyCheck(False, "rows_differ_from_text", "hand[2].actions[0]")
    store.close()


def test_p1_table_of_and_count_read_the_file(tmp_path):
    store = HandStore(source(tmp_path))
    store._db.execute("CREATE TEMP TABLE sessions AS SELECT * FROM main.sessions")
    store._db.execute("CREATE TEMP TABLE hands AS SELECT * FROM main.hands")
    store._db.execute("UPDATE temp.sessions SET table_id = 'ELSEWHERE'")
    store._db.execute("DELETE FROM temp.hands")
    assert store.table_of("S") == "T" and store.count("S") == 2
    assert store.audit("S") == Audit(True, 2)
    store.close()


# ------------------------------------- P1: a read that was not made is no answer


def test_p1_every_select_of_the_audit_left_unrun_one_at_a_time(tmp_path):
    path = source(tmp_path)
    store = HandStore(path)
    before = Path(path).read_bytes()
    total = counted(store, lambda: store.audit("S"))
    assert total == 5  # one whole read of each table
    for n in range(1, total + 1):
        authorizer, count = selects({n})
        store._db.set_authorizer(authorizer)
        assert store.audit("S") == UNVERIFIABLE, n
        assert count[0] >= n and not store._db.in_transaction
    store._db.set_authorizer(None)
    assert store._blocked == {}  # a healthy session was not locked for it
    assert store.audit("S") == Audit(True, 2) and len(store.records("S")) == 2
    store.close()
    assert Path(path).read_bytes() == before


@pytest.mark.parametrize("verdict", [IGNORE, DENY])
def test_p1_all_selects_unrun_or_refused(tmp_path, verdict):
    path = source(tmp_path)
    store = HandStore(path)
    authorizer, _ = selects(None, verdict)
    store._db.set_authorizer(authorizer)
    for _ in range(2):
        if verdict == IGNORE:
            assert store.audit("S") == UNVERIFIABLE
        else:  # a refused read is the driver's error, as before; it is not a finding either
            with pytest.raises(sqlite3.Error):
                store.audit("S")
        for read in (store.records, store.table_of, store.count):
            with pytest.raises(sqlite3.Error):
                read("S")
        assert not store._db.in_transaction
        found = check_rebuys(store, plan(2), ONE)
        assert found == RebuyCheck(False, "source_unverifiable", "source")
    store._db.set_authorizer(None)
    assert store._blocked == {}
    assert store.audit("S") == Audit(True, 2) and store.table_of("S") == "T" and store.count("S") == 2
    assert check_rebuys(store, plan(2), ONE).net_cents == (280, -300)
    store.close()
    again = HandStore(path)
    assert again.audit("S") == Audit(True, 2)
    again.close()


def test_p1_empty_answers_that_were_really_given_are_still_empty(tmp_path):
    store = HandStore(source(tmp_path))
    assert store.audit("nobody") == Audit(True, 0)
    assert store.table_of("nobody") is None and store.count("nobody") == 0
    assert store.records("nobody") == []
    store.close()


def test_p1_unanswered_is_a_database_error_and_says_nothing_else():
    assert issubclass(SourceUnanswered, sqlite3.Error)
    assert str(SourceUnanswered()) == ""


def test_p1_a_confirmed_damage_is_not_cleared_by_an_unanswered_read(tmp_path):
    path = source(tmp_path)
    db = sqlite3.connect(path)
    db.execute(DAMAGE["hand_steps"].replace("main.", ""))
    db.commit()
    db.close()
    store = HandStore(path)
    damaged = Audit(False, 1, "rows_differ_from_text", "hand[2].actions[0]")
    assert store.audit("S") == damaged
    authorizer, _ = selects(None)
    store._db.set_authorizer(authorizer)
    assert store.audit("S") == UNVERIFIABLE
    assert store._blocked == {"S": damaged}
    store._db.set_authorizer(None)
    assert store.audit("S") == damaged
    assert store.submit("S", FOLD).code == "session_blocked"
    store.close()


def transactions(verdicts):
    def authorizer(action, operation, *rest):
        if action == sqlite3.SQLITE_TRANSACTION:
            return verdicts.get(operation, sqlite3.SQLITE_OK)
        return sqlite3.SQLITE_OK
    return authorizer


@pytest.mark.parametrize("verdicts, left_open", [
    ({"BEGIN": IGNORE, "ROLLBACK": IGNORE}, False), ({"BEGIN": IGNORE}, False), ({"ROLLBACK": IGNORE}, True)])
def test_p1_a_read_transaction_that_did_not_begin_or_end(tmp_path, verdicts, left_open):
    store = HandStore(source(tmp_path))
    seen = []
    store._db.set_authorizer(transactions(verdicts))
    store._db.set_trace_callback(seen.append)
    assert store.audit("S") == UNVERIFIABLE
    store._db.set_trace_callback(None)
    if "BEGIN" in verdicts:
        assert not any(line.startswith("SELECT") for line in seen)  # nothing read outside a transaction
    assert store._db.in_transaction is left_open and store._blocked == {}
    store._db.set_authorizer(None)
    if left_open:  # an empty read transaction is left; the caller ends it
        store._db.execute("ROLLBACK")
    assert store.audit("S") == Audit(True, 2)
    store.close()


# ----------------------------------------------- through the later entries


class Chain:
    """Source and a target holding the first seven steps, both open; the target's statements are recorded."""

    def __init__(self, tmp_path):
        from database.cash_rebuy_events import rebuy_events
        from database.cash_rebuy_progress import check_progress

        self.rebuy_events, self.check_progress = rebuy_events, check_progress
        self.src, self.dst = source(tmp_path), str(tmp_path / "target.db")
        store = HandStore(self.src)
        steps = rebuy_events(store, plan(2), ONE, cl).steps
        store.close()
        ledger = cl.CashLedger(self.dst)
        for step in steps[:7]:
            call = (ledger.register_table if type(step) is cl.TableSpec
                    else ledger.submit_hand if type(step) is cl.TableHand else ledger.submit)
            assert call(step).code == "accepted"
        ledger.close()
        self.store, self.ledger = HandStore(self.src), cl.CashLedger(self.dst)
        self.files = Path(self.src).read_bytes(), Path(self.dst).read_bytes()
        self.target_statements = []
        self.ledger._db.set_trace_callback(self.target_statements.append)

    def all_three(self):
        return (check_rebuys(self.store, plan(2), ONE),
                self.rebuy_events(self.store, plan(2), ONE, cl),
                self.check_progress(self.store, self.ledger, plan(2), ONE, cl))

    def refused(self, code, place):
        rebuys, events, progress = self.all_three()
        assert (rebuys.ok, rebuys.code, rebuys.path) == (False, code, place)
        assert rebuys.bank_cents is None and rebuys.net_cents is None
        assert (events.ok, events.code, events.path, events.steps, events.net_cents) == (False, code, place, (), None)
        assert (progress.ok, progress.code, progress.path) == (False, code, place)
        assert progress.done is None and progress.next is None and progress.complete is None
        assert self.target_statements == []  # the target was not asked anything
        assert not self.store._db.in_transaction and not self.ledger._db.in_transaction
        for found in (rebuys, events, progress):
            text = repr(found)
            assert "seed" not in text and "deck" not in text and "{" not in text
        assert (Path(self.src).read_bytes(), Path(self.dst).read_bytes()) == self.files

    def healthy(self):
        rebuys, events, progress = self.all_three()
        assert rebuys.ok and rebuys.net_cents == (280, -300) and rebuys.rake_cents == 20
        assert events.ok and len(events.steps) == 8 and events.net_cents == (280, -300) and events.rake_cents == 20
        assert (progress.ok, progress.done, progress.total, progress.next) == (True, 7, 8, "hand[2]")
        assert (Path(self.src).read_bytes(), Path(self.dst).read_bytes()) == self.files

    def close(self):
        self.store.close()
        self.ledger.close()


@needs_ledger
def test_p1_the_hidden_missing_row_stops_all_three_entries(tmp_path):
    chain = Chain(tmp_path)
    chain.healthy()
    chain.target_statements.clear()
    chain.store._db.execute("CREATE TEMP TABLE hand_steps AS SELECT * FROM main.hand_steps")
    kept = chain.store._db.execute("SELECT * FROM temp.hand_steps").fetchall()
    chain.store._db.execute(DAMAGE["hand_steps"])
    chain.files = Path(chain.src).read_bytes(), Path(chain.dst).read_bytes()
    for _ in range(2):
        chain.refused("rows_differ_from_text", "hand[2].actions[0]")
    assert chain.store._db.execute("SELECT * FROM temp.hand_steps").fetchall() == kept
    chain.close()
    again = Chain.__new__(Chain)  # the same files, fresh connections
    again.__dict__.update(chain.__dict__)
    again.store, again.ledger = HandStore(chain.src), cl.CashLedger(chain.dst)
    again.target_statements = []
    again.ledger._db.set_trace_callback(again.target_statements.append)
    again.refused("rows_differ_from_text", "hand[2].actions[0]")
    again.close()


@needs_ledger
def test_p1_any_one_select_of_the_source_left_unrun_stops_all_three_entries(tmp_path):
    chain = Chain(tmp_path)
    total = counted(chain.store, chain.all_three)
    chain.target_statements.clear()
    assert total >= 10
    for n in range(1, total + 1):
        authorizer, _ = selects({n})
        chain.store._db.set_authorizer(authorizer)
        rebuys, events, progress = chain.all_three()
        answers = [(found.ok, found.code, found.path) for found in (rebuys, events, progress)]
        # the unrun statement falls in one of the three calls; that one and those built on it are refused
        assert (False, "source_unverifiable", "source") in answers, n
        assert all(answer in ((False, "source_unverifiable", "source"), (True, "ok", "")) for answer in answers), n
        assert not chain.store._db.in_transaction
    chain.store._db.set_authorizer(None)
    assert chain.store._blocked == {}
    chain.healthy()
    chain.close()


@needs_ledger
@pytest.mark.parametrize("verdict", [IGNORE, DENY])
def test_p1_all_source_selects_unrun_or_refused_stop_all_three_entries(tmp_path, verdict):
    chain = Chain(tmp_path)
    authorizer, _ = selects(None, verdict)
    chain.store._db.set_authorizer(authorizer)
    for _ in range(2):
        chain.refused("source_unverifiable", "source")
    chain.store._db.set_authorizer(None)
    assert chain.store._blocked == {}
    chain.target_statements.clear()
    chain.healthy()  # the same connections
    chain.close()
    again = Chain.__new__(Chain)
    again.__dict__.update(chain.__dict__)
    again.store, again.ledger = HandStore(chain.src), cl.CashLedger(chain.dst)
    again.healthy()  # and after reopening
    again.close()


@needs_ledger
def test_p1_the_callers_transaction_on_the_source_is_left_alone(tmp_path):
    chain = Chain(tmp_path)
    chain.store._db.execute("BEGIN")
    chain.target_statements.clear()
    rebuys, events, progress = chain.all_three()
    assert {(f.ok, f.code, f.path) for f in (rebuys, events, progress)} == {(False, "source_unverifiable", "source")}
    assert chain.store._db.in_transaction and chain.target_statements == []
    chain.store._db.execute("ROLLBACK")
    chain.healthy()
    chain.close()


# ------------------------- first review: single columns, one read, the caller's work

HIDDEN_TARGET = ("UPDATE main.hand_steps SET target = 1"
                 " WHERE session_id='S' AND hand_no=2 AND kind='actions' AND idx=0 AND target IS NULL")
DAMAGED = Audit(False, 1, "rows_differ_from_text", "hand[2].actions[0]")
COLUMNS = [(table, name) for table, names in sorted(_COLUMNS.items()) for name in names]


def column(table, name, verdict=IGNORE):
    def authorizer(action, first, second, *rest):
        if action == sqlite3.SQLITE_READ and (first, second) == (table, name):
            return verdict
        return sqlite3.SQLITE_OK
    return authorizer


def reads(number=None):
    """An authorizer that blanks the chosen single column reference (counted from 1) and counts them all."""
    count = [0]

    def authorizer(action, *rest):
        if action == sqlite3.SQLITE_READ:
            count[0] += 1
            if count[0] == number:
                return IGNORE
        return sqlite3.SQLITE_OK

    return authorizer, count


def references(store, call):
    authorizer, count = reads()
    store._db.set_authorizer(authorizer)
    try:
        call()
    finally:
        store._db.set_authorizer(None)
    return count[0]


def test_p1_a_blanked_column_does_not_pass_a_wrong_value_off_as_null(tmp_path):
    path = source(tmp_path)
    store = HandStore(path)
    assert store._db.execute(HIDDEN_TARGET).rowcount == 1  # the text of the record is left alone
    store._db.set_authorizer(column("hand_steps", "target"))
    for _ in range(2):
        assert store.audit("S") == UNVERIFIABLE
        assert check_rebuys(store, plan(2), ONE) == RebuyCheck(False, "source_unverifiable", "source")
        with pytest.raises(SourceUnanswered):
            store.records("S")
    assert store._blocked == {}
    store._db.set_authorizer(None)
    assert store.audit("S") == DAMAGED  # the same connection, once the column can be read
    store.close()
    again = HandStore(path)
    assert again.audit("S") == DAMAGED
    again.close()


@pytest.mark.parametrize("table, name", COLUMNS)
@pytest.mark.parametrize("verdict", [IGNORE, DENY])
def test_p1_a_healthy_session_is_not_blocked_for_a_column_that_could_not_be_read(tmp_path, table, name, verdict):
    store = HandStore(source(tmp_path))
    store._db.set_authorizer(column(table, name, verdict))
    for _ in range(2):
        if verdict == IGNORE:
            assert store.audit("S") == UNVERIFIABLE
        else:
            with pytest.raises(sqlite3.Error):
                store.audit("S")
        assert check_rebuys(store, plan(2), ONE) == RebuyCheck(False, "source_unverifiable", "source")
        assert not store._db.in_transaction
    assert store._blocked == {}
    store._db.set_authorizer(None)
    assert store.audit("S") == Audit(True, 2)
    assert store.submit("S", FOLD).code == "duplicate_ignored"  # and it is not locked
    store.close()


def test_p1_a_null_that_is_really_stored_still_passes(tmp_path):
    store = HandStore(source(tmp_path))
    nulls = store._db.execute("SELECT COUNT(*) FROM main.hand_steps WHERE target IS NULL").fetchone()[0]
    assert nulls > 0 and store.audit("S") == Audit(True, 2)
    assert any(step["target"] is None for record in store.records("S") for step in record["actions"])
    store.close()


def test_p1_any_single_column_reference_blanked_gives_no_half_answer(tmp_path):
    path = source(tmp_path)
    store = HandStore(path)
    whole = store.records("S")
    for name, call, good in (
        ("audit", lambda: store.audit("S"), Audit(True, 2)),
        ("records", lambda: store.records("S"), whole),
        ("table_of", lambda: store.table_of("S"), "T"),
        ("count", lambda: store.count("S"), 2),
        ("check_rebuys", lambda: check_rebuys(store, plan(2), ONE), check_rebuys(store, plan(2), ONE)),
    ):
        total = references(store, call)
        assert total > 0, name
        for n in range(1, total + 1):
            authorizer, _ = reads(n)
            store._db.set_authorizer(authorizer)
            try:
                found = call()
            except SourceUnanswered:
                found = None
            if name == "audit":
                assert found == UNVERIFIABLE, n
            elif name == "check_rebuys":
                assert found == RebuyCheck(False, "source_unverifiable", "source"), n
            else:
                assert found is None, (name, n)  # never a shorter list, a None among records, or another error
            assert not store._db.in_transaction
        store._db.set_authorizer(None)
        assert call() == good and store._blocked == {}, name
    store.close()


@needs_ledger
def test_p1_a_blanked_column_stops_all_three_entries(tmp_path):
    chain = Chain(tmp_path)
    assert chain.store._db.execute(HIDDEN_TARGET).rowcount == 1
    chain.files = Path(chain.src).read_bytes(), Path(chain.dst).read_bytes()
    chain.store._db.set_authorizer(column("hand_steps", "target"))
    for _ in range(2):
        chain.refused("source_unverifiable", "source")
    chain.store._db.set_authorizer(None)
    chain.refused("rows_differ_from_text", "hand[2].actions[0]")
    chain.close()

    (tmp_path / "healthy").mkdir()
    healthy = Chain(tmp_path / "healthy")
    healthy.store._db.set_authorizer(column("hands", "rake"))
    healthy.refused("source_unverifiable", "source")
    healthy.store._db.set_authorizer(None)
    assert healthy.store._blocked == {}
    healthy.healthy()
    healthy.close()


@needs_ledger
def test_p1_any_single_source_column_reference_blanked_stops_the_entries_without_an_exception(tmp_path):
    chain = Chain(tmp_path)
    for index, name in enumerate(("check_rebuys", "rebuy_events", "check_progress")):
        def call(index=index):
            return chain.all_three()[index]

        chain.store._db.set_authorizer(None)
        total = references(chain.store, lambda index=index: (
            check_rebuys(chain.store, plan(2), ONE) if index == 0 else
            chain.rebuy_events(chain.store, plan(2), ONE, cl) if index == 1 else
            chain.check_progress(chain.store, chain.ledger, plan(2), ONE, cl)))
        chain.target_statements.clear()
        for n in range(1, total + 1):
            authorizer, _ = reads(n)
            chain.store._db.set_authorizer(authorizer)
            found = (check_rebuys(chain.store, plan(2), ONE) if index == 0 else
                     chain.rebuy_events(chain.store, plan(2), ONE, cl) if index == 1 else
                     chain.check_progress(chain.store, chain.ledger, plan(2), ONE, cl))
            assert (found.ok, found.code, found.path) == (False, "source_unverifiable", "source"), (name, n)
            assert chain.target_statements == [] and not chain.store._db.in_transaction
        chain.store._db.set_authorizer(None)
    assert chain.store._blocked == {}
    chain.healthy()
    chain.close()


@pytest.mark.parametrize("entry", ["audit", "records"])
def test_p1_the_direct_reads_do_not_end_the_callers_transaction(tmp_path, entry):
    store = HandStore(source(tmp_path))
    db = store._db
    db.execute("CREATE TEMP TABLE caller (x)")
    db.execute("BEGIN")
    db.execute("INSERT INTO caller VALUES (1)")
    db.set_authorizer(transactions({"BEGIN": IGNORE}))
    seen = []
    db.set_trace_callback(seen.append)
    for _ in range(2):
        if entry == "audit":
            assert store.audit("S") == UNVERIFIABLE
        else:
            with pytest.raises(SourceUnanswered):
                store.records("S")
    db.set_trace_callback(None)
    assert seen == []  # no business row read, nothing begun, nothing rolled back
    assert db.in_transaction and store._blocked == {}
    db.set_authorizer(None)
    assert db.execute("SELECT x FROM caller").fetchall() == [(1,)]  # kept until the caller decides
    assert store.audit("S") == UNVERIFIABLE and db.in_transaction  # still the caller's
    db.execute("ROLLBACK")
    assert db.execute("SELECT x FROM caller").fetchall() == []
    assert store.audit("S") == Audit(True, 2) and len(store.records("S")) == 2
    store.close()


# ------------------------------------------------------ first review: resending


def test_p2_resending_reads_the_file_like_the_full_check(tmp_path):
    path = source(tmp_path)
    store = HandStore(path)
    store._db.execute("CREATE TEMP TABLE hands AS SELECT * FROM main.hands WHERE hand_no = 1")
    kept = store._db.execute("SELECT * FROM temp.hands").fetchall()
    before = Path(path).read_bytes()
    for _ in range(2):
        found = store.submit("S", FOLD)
        assert (found.status, found.code) == ("duplicate_ignored", "duplicate_ignored")
    assert store._blocked == {} and store.audit("S") == Audit(True, 2)
    assert store._db.execute("SELECT * FROM temp.hands").fetchall() == kept
    store.close()
    assert Path(path).read_bytes() == before
    again = HandStore(path)
    assert again.submit("S", FOLD).code == "duplicate_ignored"  # as a fresh connection has always said
    again.close()
    assert Path(path).read_bytes() == before


@pytest.mark.parametrize("what", ["selects", "hands.record", "hands.hand_no", "sessions.last_hand_no"])
def test_p2_a_resend_decided_on_reads_that_were_not_made_decides_nothing(tmp_path, what):
    path = source(tmp_path)
    store = HandStore(path)
    before = Path(path).read_bytes()
    if what == "selects":
        authorizer, _ = selects(None)
    else:
        authorizer = column(*what.split("."))
    store._db.set_authorizer(authorizer)
    for record in (FOLD, BUST):
        found = store.submit("S", record)
        assert (found.status, found.code, found.path) == ("rejected", "source_unverifiable", "source")
        assert not store._db.in_transaction
    assert store._blocked == {}
    store._db.set_authorizer(None)
    assert store.submit("S", FOLD).code == "duplicate_ignored"
    store.close()
    assert Path(path).read_bytes() == before


# --------------------------------------- second review: one submit, one file, read and written

HAND = {"hands": 1, "hand_cards": 52, "hand_steps": 3, "hand_seats": 2}


def one_hand(tmp_path):
    path = str(tmp_path / "source.db")
    filled(path, "S", [BUST])
    return path


def stored(path, hand_no=2):
    """(last hand number, rows of that hand per table) as a fresh connection finds them in the file."""
    db = sqlite3.connect(path)
    try:
        last = db.execute("SELECT last_hand_no FROM main.sessions WHERE session_id = 'S'").fetchone()[0]
        return last, {table: db.execute(
            f"SELECT COUNT(*) FROM main.{table} WHERE session_id = 'S' AND hand_no = ?", (hand_no,)
        ).fetchone()[0] for table in HAND}
    finally:
        db.close()


def test_p1_a_normal_submit_is_whole_in_the_file(tmp_path):
    path = one_hand(tmp_path)
    store = HandStore(path)
    assert store.submit("S", FOLD).status == "accepted"
    store.close()
    assert stored(path) == (2, HAND)
    again = HandStore(path)
    assert again.audit("S") == Audit(True, 2)
    assert again.submit("S", FOLD).code == "duplicate_ignored"
    again.close()


@pytest.mark.parametrize("table", sorted(_COLUMNS))
@pytest.mark.parametrize("filled_copy", [False, True])
def test_p1_a_temporary_table_of_the_same_name_takes_no_part_in_a_submit(tmp_path, table, filled_copy):
    path = one_hand(tmp_path)
    store = HandStore(path)
    store._db.execute(
        f"CREATE TEMP TABLE {table} AS SELECT * FROM main.{table} WHERE {1 if filled_copy else 0}")
    kept = store._db.execute(f"SELECT * FROM temp.{table}").fetchall()
    assert store.submit("S", FOLD).status == "accepted"
    assert store._db.execute(f"SELECT * FROM temp.{table}").fetchall() == kept
    assert store.audit("S") == Audit(True, 2) and store._blocked == {}
    store.close()
    assert stored(path) == (2, HAND)
    again = HandStore(path)
    assert again.audit("S") == Audit(True, 2)
    assert again.submit("S", FOLD).code == "duplicate_ignored"
    again.close()


def once_after_update(table, name):
    """Blank the one read of table.name that directly follows the update of sessions.last_hand_no."""
    armed = [False]

    def authorizer(action, first, second, *rest):
        if action == sqlite3.SQLITE_UPDATE and (first, second) == ("sessions", "last_hand_no"):
            armed[0] = True
        elif action == sqlite3.SQLITE_READ and armed[0] and (first, second) == (table, name):
            armed[0] = False
            return IGNORE
        return sqlite3.SQLITE_OK

    return authorizer


def test_p1_an_update_whose_condition_was_not_read_is_not_an_accepted_hand(tmp_path):
    path = one_hand(tmp_path)
    store = HandStore(path)
    store._db.set_authorizer(once_after_update("sessions", "session_id"))
    found = store.submit("S", FOLD)
    assert (found.status, found.code, found.path) == ("rejected", "source_unverifiable", "source")
    assert not store._db.in_transaction and store._blocked == {}
    store._db.set_authorizer(None)
    assert stored(path) == (1, dict.fromkeys(HAND, 0))  # only the first hand is in the file
    assert store.audit("S") == Audit(True, 1)
    assert store.submit("S", FOLD).status == "accepted"  # and the second goes in once reads are made
    store.close()
    assert stored(path) == (2, HAND)


def submit_references(path, record):
    store = HandStore(path)
    total = references(store, lambda: store.submit("S", record))
    store.close()
    return total


def test_p1_no_single_column_reference_blanked_during_a_submit_leaves_half_a_hand(tmp_path):
    path = one_hand(tmp_path)
    before = Path(path).read_bytes()
    total = submit_references(path, FOLD)
    assert total > 20
    for n in range(1, total + 1):
        Path(path).write_bytes(before)
        store = HandStore(path)
        authorizer, _ = reads(n)
        store._db.set_authorizer(authorizer)
        found = store.submit("S", FOLD)
        assert not store._db.in_transaction
        store._db.set_authorizer(None)
        blocked = dict(store._blocked)
        store.close()
        if found.status == "accepted":
            assert stored(path) == (2, HAND), n
        else:
            assert (found.code, found.path) == ("source_unverifiable", "source"), (n, found)
            assert blocked == {} and Path(path).read_bytes() == before, n
        again = HandStore(path)  # whatever was answered, a fresh connection finds a sound session
        assert again.audit("S").ok and again.submit("S", FOLD).status in ("accepted", "duplicate_ignored"), n
        again.close()


@pytest.mark.parametrize("record", ["FOLD", "BUST", "CHANGED"])
def test_p2_no_single_column_reference_blanked_during_a_resend_invents_a_new_key(tmp_path, record):
    path = source(tmp_path)
    before = Path(path).read_bytes()
    sent = {"FOLD": FOLD, "BUST": BUST, "CHANGED": {**FOLD, "seed": FOLD["seed"] + 1}}[record]
    store = HandStore(path)
    good = store.submit("S", sent)
    assert good.status == ("conflict" if record == "CHANGED" else "duplicate_ignored")
    total = references(store, lambda: store.submit("S", sent))
    assert total > 10
    for n in range(1, total + 1):
        authorizer, _ = reads(n)
        store._db.set_authorizer(authorizer)
        found = store.submit("S", sent)
        assert (found.status, found.code, found.path) == ("rejected", "source_unverifiable", "source"), n
        assert not store._db.in_transaction
        store._db.set_authorizer(None)
        assert store._blocked == {}
    assert store.submit("S", sent) == good
    store.close()
    assert Path(path).read_bytes() == before


@pytest.mark.parametrize("name", ["session_id", "hand_no"])
@pytest.mark.parametrize("record", ["FOLD", "BUST"])
def test_p2_a_resend_with_a_key_column_blanked_everywhere_stays_unverifiable(tmp_path, name, record):
    path = source(tmp_path)
    before = Path(path).read_bytes()
    store = HandStore(path)

    def authorizer(action, first, second, *rest):
        return IGNORE if action == sqlite3.SQLITE_READ and second == name else sqlite3.SQLITE_OK

    store._db.set_authorizer(authorizer)
    for _ in range(2):
        found = store.submit("S", {"FOLD": FOLD, "BUST": BUST}[record])
        assert (found.status, found.code, found.path) == ("rejected", "source_unverifiable", "source")
        assert not store._db.in_transaction
    assert store._blocked == {}
    store._db.set_authorizer(None)
    assert store.submit("S", FOLD).code == "duplicate_ignored"
    store.close()
    assert Path(path).read_bytes() == before


def test_the_walk_looks_at_each_stored_row_once(tmp_path):
    """Rows are grouped by hand as they are read, so a longer session costs in proportion."""
    path = source(tmp_path)
    store = HandStore(path)
    rows = store._session("S")
    assert all(sorted(rows[table]) == [1, 2] for table in HAND)
    assert [len(rows[table][2]) for table in HAND] == list(HAND.values())
    store._db.execute("PRAGMA foreign_keys = OFF")
    store._db.execute("INSERT INTO main.hand_cards VALUES ('S', 'x', 'deck', 0, 'As')")
    assert store._session("S")["hand_cards"][None] == [("deck", 0, "As")]
    assert store.audit("S") == Audit(False, 2, "uncommitted_rows", "hand[3]")  # out-of-range rows still found
    store.close()


# ------------------------------------- third review: the submit's own transaction, unrun inserts

UNVERIFIED = ("rejected", "source_unverifiable", "source")
LEFT_OPEN = ("rejected", "source_unverifiable", "transaction")


def answer(found):
    return found.status, found.code, found.path


def hooked(store):
    called = []
    for name in ("partial", "before_commit", "after_commit"):
        store.hooks[name] = lambda name=name: called.append(name)
    return called


def traced(store):
    seen = []
    store._db.set_trace_callback(seen.append)
    return seen


def test_p1_a_commit_that_did_not_happen_is_not_an_accepted_hand(tmp_path):
    path = one_hand(tmp_path)
    store = HandStore(path)
    called = hooked(store)
    store._db.set_authorizer(transactions({"COMMIT": IGNORE}))
    for _ in range(2):
        assert answer(store.submit("S", FOLD)) == UNVERIFIED
        assert not store._db.in_transaction  # its own transaction was rolled back
    assert "after_commit" not in called and store._blocked == {}
    assert stored(path) == (1, dict.fromkeys(HAND, 0))
    store._db.set_authorizer(None)
    assert store.submit("S", FOLD).status == "accepted"
    assert store.submit("S", FOLD).code == "duplicate_ignored"
    store.close()
    assert stored(path) == (2, HAND)


def test_p1_a_begin_that_did_not_happen_reads_and_writes_nothing(tmp_path):
    path = one_hand(tmp_path)
    before = Path(path).read_bytes()
    store = HandStore(path)

    def fail():
        raise RuntimeError("partial")

    called = hooked(store)
    store.hooks["partial"] = fail
    store._db.set_authorizer(transactions({"BEGIN": IGNORE}))
    seen = traced(store)
    for _ in range(2):
        assert answer(store.submit("S", FOLD)) == UNVERIFIED
    store._db.set_trace_callback(None)
    assert [line for line in seen if not line.startswith("BEGIN")] == []  # no business read or write
    assert called == [] and store._blocked == {} and not store._db.in_transaction
    store._db.set_authorizer(None)
    store.close()
    assert Path(path).read_bytes() == before
    again = HandStore(path)
    assert again.audit("S") == Audit(True, 1) and again.submit("S", FOLD).status == "accepted"
    again.close()


@pytest.mark.parametrize("verdicts", [{}, {"BEGIN": IGNORE}])
def test_p1_a_submit_does_not_take_over_the_callers_transaction(tmp_path, verdicts):
    path = one_hand(tmp_path)
    store = HandStore(path)
    db = store._db
    db.execute("CREATE TEMP TABLE caller (x)")
    db.execute("BEGIN")
    db.execute("INSERT INTO caller VALUES (1)")
    db.set_authorizer(transactions(verdicts))
    called, seen = hooked(store), traced(store)
    for _ in range(2):
        assert answer(store.submit("S", FOLD)) == LEFT_OPEN
    db.set_trace_callback(None)
    assert seen == [] and called == []  # not begun, read, written, committed or rolled back
    assert db.in_transaction and store._blocked == {}
    db.set_authorizer(None)
    assert db.execute("SELECT x FROM caller").fetchall() == [(1,)]
    db.execute("ROLLBACK")  # the caller's own
    assert db.execute("SELECT x FROM caller").fetchall() == []
    assert store.submit("S", FOLD).status == "accepted"
    store.close()
    assert stored(path) == (2, HAND)


def nth_select_and(operations, number):
    """Leave the chosen SELECT (counted from 1) unrun, and the named transaction operations too."""
    count = [0]

    def authorizer(action, operation, *rest):
        if action == sqlite3.SQLITE_SELECT:
            count[0] += 1
            return IGNORE if count[0] == number else sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_TRANSACTION and operation in operations:
            return IGNORE
        return sqlite3.SQLITE_OK

    return authorizer


def first_read_back(path):
    """Which SELECT of a submit is the first to follow the writes."""
    Path(path + ".copy").write_bytes(Path(path).read_bytes())
    store = HandStore(path + ".copy")
    seen = traced(store)
    assert store.submit("S", FOLD).status == "accepted"
    store.close()
    kinds = [line.split()[0] for line in seen if line.split()[0] in ("SELECT", "INSERT", "UPDATE")]
    last_write = max(i for i, kind in enumerate(kinds) if kind != "SELECT")
    return kinds[:last_write + 1].count("SELECT") + 1


def test_p1_a_failed_read_back_rolls_the_hand_back(tmp_path):
    path = one_hand(tmp_path)
    before = Path(path).read_bytes()
    number = first_read_back(path)
    store = HandStore(path)
    called = hooked(store)
    store._db.set_authorizer(nth_select_and((), number))
    assert answer(store.submit("S", FOLD)) == UNVERIFIED
    assert not store._db.in_transaction and store._blocked == {}
    assert "before_commit" not in called and "after_commit" not in called
    store._db.set_authorizer(None)
    store.close()
    assert Path(path).read_bytes() == before


def test_p1_a_rollback_that_did_not_happen_is_said_and_not_retried_over(tmp_path):
    path = one_hand(tmp_path)
    number = first_read_back(path)
    store = HandStore(path)
    db = store._db
    called = hooked(store)
    authorizer = nth_select_and(("ROLLBACK",), number)
    db.set_authorizer(authorizer)
    assert answer(store.submit("S", FOLD)) == LEFT_OPEN  # not undone, and not said to be
    assert db.in_transaction
    assert db.execute("SELECT COUNT(*) FROM main.hands /* left */").fetchone() == (2,)  # still on the connection
    assert stored(path) == (1, dict.fromkeys(HAND, 0))  # and not in the file
    seen = traced(store)
    for _ in range(2):
        assert answer(store.submit("S", FOLD)) == LEFT_OPEN  # no retry inside the leftover
        assert store.audit("S") == UNVERIFIABLE
        with pytest.raises(SourceUnanswered):
            store.records("S")
    db.set_trace_callback(None)
    assert seen == [] and db.in_transaction and store._blocked == {}
    assert "after_commit" not in called
    db.set_authorizer(None)
    db.execute("ROLLBACK")  # by whoever holds the connection
    assert store.audit("S") == Audit(True, 1)
    assert store.submit("S", FOLD).status == "accepted"
    assert store.submit("S", FOLD).code == "duplicate_ignored"
    store.close()
    assert stored(path) == (2, HAND)


def test_p1_a_hook_failure_is_still_the_hooks_own(tmp_path):
    path = one_hand(tmp_path)
    before = Path(path).read_bytes()
    store = HandStore(path)

    def fail():
        raise RuntimeError("partial")

    store.hooks["partial"] = fail
    with pytest.raises(RuntimeError, match="partial"):
        store.submit("S", FOLD)
    assert not store._db.in_transaction
    store.close()
    assert Path(path).read_bytes() == before


def nth_insert(table, number=1):
    count = [0]

    def authorizer(action, first, *rest):
        if action == sqlite3.SQLITE_INSERT and first == table:
            count[0] += 1
            if count[0] == number:
                return IGNORE
        return sqlite3.SQLITE_OK

    return authorizer


@pytest.mark.parametrize("first_hand", [False, True])
@pytest.mark.parametrize("table", sorted(_COLUMNS))
def test_p2_an_insert_left_unrun_is_answered_not_raised(tmp_path, table, first_hand):
    if table == "sessions" and not first_hand:
        pytest.skip("a later hand updates the session row")
    path = str(tmp_path / "source.db")
    record = BUST if first_hand else FOLD
    if first_hand:
        HandStore(path).close()
    else:
        filled(path, "S", [BUST])
    before = Path(path).read_bytes()
    store = HandStore(path)
    store._db.set_authorizer(nth_insert(table))
    assert answer(store.submit("S", record)) == UNVERIFIED
    assert not store._db.in_transaction and store._blocked == {}
    store._db.set_authorizer(None)
    assert Path(path).read_bytes() == before
    assert store.submit("S", record).status == "accepted"  # once the fault is gone
    assert store.submit("S", record).code == "duplicate_ignored"
    store.close()
    again = HandStore(path)
    assert again.audit("S") == Audit(True, 1 if first_hand else 2)
    assert again.submit("S", record).code == "duplicate_ignored"
    again.close()


def test_p2_an_update_left_unrun_is_answered_not_raised(tmp_path):
    path = one_hand(tmp_path)
    before = Path(path).read_bytes()
    store = HandStore(path)

    def authorizer(action, first, *rest):
        return IGNORE if action == sqlite3.SQLITE_UPDATE and first == "sessions" else sqlite3.SQLITE_OK

    store._db.set_authorizer(authorizer)
    assert answer(store.submit("S", FOLD)) == UNVERIFIED
    store._db.set_authorizer(None)
    assert Path(path).read_bytes() == before
    assert store.submit("S", FOLD).status == "accepted"
    store.close()
    assert stored(path) == (2, HAND)
