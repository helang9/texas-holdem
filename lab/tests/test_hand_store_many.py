"""CASH-01 step 4: a run of hands stored in one transaction, the session read a fixed number of times.

Issue #1, comment 8128229048. `submit` reads the session's hand numbers for
every hand it stores; over N hands that is N(N-1)/2 numbers. `submit_many`
reads them once. What it stores must be, row for row, what `submit` stores
hand by hand. Nothing is timed: statements and rows are counted.
"""

import sqlite3

import pytest

from database.hand_store import Audit, HandStore, Result

from .test_cash_continuity import deal
from .test_cash_rebuy import after
from .test_hand_store import ACCEPTED, Crash, crash, dump
from .test_source_reads import selects

JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])


def chain(hands, table="T", first=1, stacks=(20000, 20000), button=0):
    """Two seats; the button folds its small blind every hand."""
    records = []
    for hand_no in range(first, first + hands):
        records.append(deal(stacks, button, 41 + hand_no, [button], hand_no, table=table))
        stacks, button = after(records[-1]), 1 - button
    return records


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "hands.db")


def one_by_one(tmp_path, records, name="steps.db"):
    file = str(tmp_path / name)
    store = HandStore(file)
    for record in records:
        assert store.submit("S", record) == ACCEPTED
    store.close()
    return dump(file)


def many(path, records, session="S", journal=None, hooks=None):
    if journal:
        db = sqlite3.connect(path)
        assert db.execute(f"PRAGMA journal_mode={journal}").fetchone()[0].upper() == journal
        db.close()
    store = HandStore(path)
    store.hooks.update(hooks or {})
    try:
        found = store.submit_many(session, records)
        assert not store._db.in_transaction
        return found
    finally:
        store.close()


# ------------------------------------------------------------------ the same rows


@pytest.mark.parametrize("hands", [1, 2, 4, 8])
def test_a_run_stored_at_once_is_row_for_row_the_run_stored_hand_by_hand(tmp_path, path, hands):
    records = chain(hands)
    assert many(path, records) == ACCEPTED
    assert dump(path) == one_by_one(tmp_path, records)
    store = HandStore(path)
    assert store.audit("S") == Audit(True, hands) and store.records("S") == records
    store.close()


def test_a_tuple_and_the_hands_as_text_are_taken_alike(tmp_path, path):
    records = chain(3)
    store = HandStore(str(tmp_path / "t.db"))
    texts = [__import__("json").dumps(record) for record in records]
    assert store.submit_many("S", tuple(texts)) == ACCEPTED
    store.close()
    assert many(path, records) == ACCEPTED and dump(path) == dump(str(tmp_path / "t.db"))


@pytest.mark.parametrize("stored", [1, 3, 5])
def test_a_run_goes_on_from_the_hands_a_session_already_has(tmp_path, path, stored):
    records = chain(6)
    store = HandStore(path)
    for record in records[:stored]:
        assert store.submit("S", record) == ACCEPTED
    assert store.submit_many("S", records[stored:]) == ACCEPTED
    assert store.submit_many("S", chain(2, first=7, stacks=after(records[-1]), button=0)) == ACCEPTED  # and again
    store.close()
    assert dump(path) == one_by_one(tmp_path, records + chain(2, first=7, stacks=after(records[-1]), button=0))


def test_sessions_stay_apart(tmp_path, path):
    store = HandStore(path)
    assert store.submit_many("S", chain(3)) == ACCEPTED
    assert store.submit_many("R", chain(2, table="U")) == ACCEPTED
    assert (store.count("S"), store.count("R"), store.table_of("R")) == (3, 2, "U")
    assert store.audit("S").ok and store.audit("R").ok
    store.close()


# ----------------------------------------------------------- all of them, or none


def mispaid(record):
    bad = {**record, "seats": [dict(row) for row in record["seats"]]}
    bad["seats"][0]["won"] += 1
    return bad


@pytest.mark.parametrize("change, code, place", [
    (lambda r: [r[0], r[1], mispaid(r[2]), r[3]], None, "hands[2]"),
    (lambda r: [r[0], r[1], {**r[2], "table": "U"}, r[3]], "table_mismatch", "hands[2].table"),
    (lambda r: [r[0], r[2], r[1], r[3]], "hand_number_gap", "hands[1].hand_no"),
    (lambda r: [r[0], r[1], r[3]], "hand_number_gap", "hands[2].hand_no"),
    (lambda r: [r[1], r[2], r[3]], "hand_number_gap", "hands[0].hand_no"),
    (lambda r: [r[0], r[1], r[1], r[2]], "hand_number_gap", "hands[2].hand_no"),
    (lambda r: [r[0], {**r[1], "hand_no": 2**63}, r[2]], "out_of_range", "hands[1].hand_no"),
    (lambda r: [r[0], "{not json", r[2]], "bad_text", "hands[1]"),
    (lambda r: [r[0], 7, r[2]], "bad_type", "hands[1]"),
    (lambda r: [r[0], None], "bad_type", "hands[1]"),
    (lambda r: [{**r[0], "table": ""}, r[1]], "bad_table", "hands[0].table"),
], ids=["mispaid", "other table", "out of order", "one missing", "from the second", "one twice", "number too large",
        "not json", "a number", "nothing", "no table"])
def test_one_hand_that_does_not_pass_leaves_nothing_of_the_run_and_the_right_run_is_then_stored(tmp_path, path, change,
                                                                                               code, place):
    records = chain(4)
    HandStore(path).close()
    empty = dump(path)
    found = many(path, change(records))
    assert found.status == "rejected" and found.path.startswith(place) and (code is None or found.code == code)
    assert dump(path) == empty
    assert "20000" not in repr(found) and str(records[2]["seed"]) not in repr(found)
    assert many(path, records) == ACCEPTED and dump(path) == one_by_one(tmp_path, records)


def test_a_refused_run_leaves_the_hands_a_session_had(tmp_path, path):
    records = chain(5)
    assert many(path, records[:2]) == ACCEPTED
    before = dump(path)
    assert many(path, [records[2], mispaid(records[3]), records[4]]).path.startswith("hands[1]")
    assert many(path, records[1:]).code == "hand_number_gap"  # a stored hand is `submit`'s to answer
    assert dump(path) == before
    assert many(path, records[2:]) == ACCEPTED and dump(path) == one_by_one(tmp_path, records)


@pytest.mark.parametrize("records", [[], (), None, "[]", {"hand_no": 1}, iter([])], ids=range(6))
def test_what_is_not_a_run_is_refused(path, records):
    assert many(path, records) == Result("rejected", "bad_batch")


@pytest.mark.parametrize("session", ["", None, 7])
def test_a_run_needs_a_session(path, session):
    assert many(path, chain(2), session) == Result("rejected", "bad_session")


def test_a_blocked_session_takes_no_run(path):
    records = chain(4)
    assert many(path, records[:2]) == ACCEPTED
    db = sqlite3.connect(path)
    db.execute("DELETE FROM hand_steps WHERE session_id = 'S' AND hand_no = 2 AND kind = 'actions' AND idx = 0")
    db.commit()
    db.close()
    before = dump(path)
    store = HandStore(path)
    assert not store.audit("S").ok
    found = store.submit_many("S", records[2:])
    assert (found.status, found.code) == ("rejected", "session_blocked") and found.path.startswith("hand[2]")
    store.close()
    assert dump(path) == before


def test_a_last_number_that_does_not_agree_with_the_hands_blocks_the_run_without_an_audit_first(path):
    records = chain(4)
    assert many(path, records[:2]) == ACCEPTED
    db = sqlite3.connect(path)
    db.execute("DELETE FROM hands WHERE session_id = 'S' AND hand_no = 2")
    db.commit()
    db.close()
    before = dump(path)
    found = many(path, records[2:])
    assert (found.status, found.code) == ("rejected", "session_blocked") and dump(path) == before


def test_the_caller_s_transaction_is_not_taken_over(path):
    store = HandStore(path)
    store._db.execute("BEGIN")
    assert store.submit_many("S", chain(2)) == Result("rejected", "source_unverifiable", "transaction")
    assert store._db.in_transaction
    store._db.execute("ROLLBACK")
    assert store.submit_many("S", chain(2)) == ACCEPTED
    store.close()


# ----------------------------------------------------------------------- interruptions


@JOURNALS
@pytest.mark.parametrize(("where", "stored"), [("partial", 0), ("before_commit", 0), ("after_commit", 4)])
def test_an_interrupted_run_is_stored_whole_or_not_at_all(tmp_path, path, journal, where, stored):
    records = chain(4)
    with pytest.raises(Crash):
        many(path, records, journal=journal, hooks={where: crash})
    store = HandStore(path)  # the next process
    assert store.audit("S") == Audit(True, stored) and store.count("S") == stored
    found = store.submit_many("S", records)
    assert found == (ACCEPTED if stored == 0 else Result("rejected", "hand_number_gap", "hands[0].hand_no"))
    for record in records:  # the hand-by-hand entry answers for what is stored
        assert store.submit("S", record).status == "duplicate_ignored"
    store.close()
    assert dump(path) == one_by_one(tmp_path, records)


@JOURNALS
def test_a_run_interrupted_in_its_third_hand_leaves_no_first_and_second(tmp_path, path, journal):
    records, seen = chain(4), []

    def third():
        seen.append(1)
        if len(seen) == 3:
            raise Crash

    with pytest.raises(Crash):
        many(path, records, journal=journal, hooks={"partial": third})
    store = HandStore(path)
    assert store.count("S") == 0 and store.audit("S") == Audit(True, 0)
    store.close()
    assert many(path, records) == ACCEPTED and dump(path) == one_by_one(tmp_path, records)


def test_any_one_read_of_the_run_left_unrun_stores_nothing(tmp_path, path):
    records = chain(3)
    HandStore(path).close()
    empty = dump(path)
    store = HandStore(path)
    authorizer, count = selects(set())
    store._db.set_authorizer(authorizer)
    assert store.submit_many("S", records) == ACCEPTED
    store._db.set_authorizer(None)
    store.close()
    total = count[0]
    assert total > 0
    for number in range(1, total + 1):
        file = str(tmp_path / f"unrun{number}.db")
        HandStore(file).close()
        store = HandStore(file)
        authorizer, _ = selects({number})
        store._db.set_authorizer(authorizer)
        found = store.submit_many("S", records)
        store._db.set_authorizer(None)
        assert not store._db.in_transaction
        store.close()
        assert found.status == "rejected" and dump(file) == empty, number


# ------------------------------------------------------- counted: statements and rows read


def reads(store, call):
    """(SELECT statements, rows they gave) while `call` runs on the store."""
    seen = {"selects": 0, "rows": 0, "numbers": 0}
    answered, numbers = HandStore._answered, HandStore._hand_numbers

    def counting(self, sql, args, names):
        seen["selects"] += 1
        for row in answered(self, sql, args, names):
            seen["rows"] += 1
            yield row

    def numbered(self, session_id):
        found = numbers(self, session_id)
        seen["numbers"] += len(found)
        return found

    HandStore._answered, HandStore._hand_numbers = counting, numbered
    try:
        call(store)
    finally:
        HandStore._answered, HandStore._hand_numbers = answered, numbers
    return seen


def test_the_session_is_read_a_fixed_number_of_times_however_many_hands_the_run_has(tmp_path):
    seen = {}
    for hands in (3, 4, 8, 16):
        store = HandStore(str(tmp_path / f"m{hands}.db"))
        seen[hands] = reads(store, lambda s, hands=hands: s.submit_many("S", chain(hands)))
        assert store.count("S") == hands
        store.close()
    assert seen[3]["selects"] == seen[4]["selects"] == seen[8]["selects"] == seen[16]["selects"]
    assert [seen[n]["numbers"] for n in (4, 8, 16)] == [0, 0, 0]  # read once, before the first hand
    per_hand = seen[4]["rows"] - seen[3]["rows"]
    assert per_hand > 0 and seen[8]["rows"] - seen[4]["rows"] == 4 * per_hand
    assert seen[16]["rows"] - seen[8]["rows"] == 8 * per_hand


def test_hand_by_hand_the_numbers_already_stored_are_read_again_for_every_hand(tmp_path):
    for hands in (4, 8, 16):
        store = HandStore(str(tmp_path / f"s{hands}.db"))
        records = chain(hands)
        seen = reads(store, lambda s, records=records: [s.submit("S", record) for record in records])
        assert seen["numbers"] == hands * (hands - 1) // 2  # 6, 28, 120
        store.close()


def test_a_run_added_to_a_long_session_reads_that_session_once_more_not_once_a_hand(tmp_path):
    store = HandStore(str(tmp_path / "long.db"))
    records = chain(24)
    assert store.submit_many("S", records[:16]) == ACCEPTED
    seen = reads(store, lambda s: s.submit_many("S", records[16:]))
    assert seen["numbers"] == 16 and store.count("S") == 24
    store.close()
