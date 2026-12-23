"""D02-02B: audit records in SQLite, resend and reopen checks.

Fixed hands from Issue #1, comment 7970334129: session S at table T, blinds
100/200, no ante, rake 500 basis points capped at 600. Hand 1 is the second
case of D02-02A; hand 2 starts from (800, 1180) with the button on seat 1,
seed 43, and seat 1 folds at once. Amounts are virtual cents.
"""

import copy
import json
import sqlite3
from pathlib import Path

import pytest

from database import hand_record as hr
from database.hand_record import dumps, record_hand
from database.hand_store import (
    APPLICATION_ID,
    Audit,
    HandStore,
    IncompatibleStore,
    Result,
)
from engine.game_engine import Hand

from .test_hand_record import (
    BASELINE_ENGINE,
    RULES,
    RULES_JSON,
    expected,
    rows,
    shuffled,
    step,
)

ACCEPTED = Result("accepted", "accepted")
DUPLICATE = Result("duplicate_ignored", "duplicate_ignored")


def hand1():
    r = expected("flop_bet_and_fold")
    r.update(table="T", hand_no=1)
    return r


def hand2(seed=43):
    return {
        "format": 1, "engine": BASELINE_ENGINE, "evaluator": hr.EVALUATOR,
        "table": "T", "hand_no": 2, "stacks": [800, 1180], "button": 1, "rules": dict(RULES_JSON),
        "seed": seed, "deck": shuffled(seed),
        "forced": [step(0, 1, "sb", None, 100, 100, 100), step(0, 0, "bb", None, 200, 200, 300)],
        "actions": [step(0, 1, "fold", None, 0, 100, 300)],
        "board": [], "seats": rows((200, 100, 200, 900), (100, 0, 0, 1080)), "rake": 0,
    }


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "hands.db")


def counts(path):
    db = sqlite3.connect(path)
    out = tuple(db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("sessions", "hands", "hand_steps", "hand_seats", "hand_cards"))
    db.close()
    return out


def dump(path):
    db = sqlite3.connect(path)
    out = "\n".join(db.iterdump())
    db.close()
    return out


def the_two_hands(path):
    """Reopen and check that exactly the two fixed hands are stored."""
    store = HandStore(path)
    assert store.audit("S") == Audit(True, 2)
    assert store.records("S") == [hand1(), hand2()] and store.table_of("S") == "T"
    store.close()
    assert counts(path) == (1, 2, 9, 4, 52 + 3 + 52)
    db = sqlite3.connect(path)
    after = db.execute("SELECT stack_after FROM hand_seats WHERE hand_no = 2 ORDER BY seat").fetchall()
    rake = db.execute("SELECT SUM(rake) FROM hands").fetchone()[0]
    db.close()
    assert after == [(900,), (1080,)] and rake == 20 and 900 + 1080 + rake == 2000


def test_hand_two_expectation_is_what_the_engine_plays():
    hand = Hand([800, 1180], 1, 43, RULES)
    hand.act(1, "fold")
    assert record_hand(hand, "T", 2) == hand2()
    assert hr.verify(hand2()).ok and hr.verify(hand1()).ok


def test_two_hands_survive_reopening(path):
    store = HandStore(path)
    assert store.submit("S", hand1()) == ACCEPTED
    assert store.submit("S", dumps(hand2())) == ACCEPTED  # text entry
    assert store.count("S") == 2
    store.close()
    the_two_hands(path)


def test_second_hand_first_is_refused(path):
    store = HandStore(path)
    assert store.submit("S", hand2()) == Result("rejected", "hand_number_gap", "hand_no")
    assert store.count("S") == 0 and store.table_of("S") is None
    store.close()
    assert counts(path) == (0, 0, 0, 0, 0)
    store = HandStore(path)
    assert store.submit("S", hand1()) == ACCEPTED and store.submit("S", hand2()) == ACCEPTED
    third = hand2()
    third["hand_no"] = 4  # a gap after two hands
    assert store.submit("S", third).code == "hand_number_gap"
    store.close()
    the_two_hands(path)


def test_mispaid_hand_is_refused_and_takes_no_number(path):
    store = HandStore(path)
    wrong = hand1()
    wrong["seats"][0]["stack_after"], wrong["seats"][1]["stack_after"] = 801, 1179
    for _ in range(2):
        assert store.submit("S", wrong) == Result("rejected", "result_mismatch", "seats[0].stack_after")
    assert store.submit("S", dumps(wrong)).code == "result_mismatch"
    store.close()
    assert counts(path) == (0, 0, 0, 0, 0)
    store = HandStore(path)
    assert store.submit("S", hand1()) == ACCEPTED  # corrected, still number 1
    assert store.submit("S", hand2()) == ACCEPTED
    store.close()
    the_two_hands(path)


def test_resend_is_ignored_whatever_the_key_order_or_spacing(path):
    store = HandStore(path)
    store.submit("S", hand1())
    store.submit("S", hand2())
    store.close()
    before = dump(path)
    store = HandStore(path)
    reordered = json.dumps(dict(reversed(list(hand1().items()))), indent=3)
    assert reordered != dumps(hand1())
    for again in (hand1(), dumps(hand1()), reordered, hand2(), dumps(hand2())):
        assert store.submit("S", again) == DUPLICATE
    store.close()
    assert dump(path) == before
    the_two_hands(path)


def test_same_key_other_content_is_a_conflict(path):
    store = HandStore(path)
    store.submit("S", hand1())
    store.submit("S", hand2())
    store.close()
    before = dump(path)

    store = HandStore(path)
    other_deal = hand2(seed=44)  # same play, same settlement, another deal
    assert hr.verify(other_deal).ok and other_deal["seats"] == hand2()["seats"]
    assert store.submit("S", other_deal) == Result("conflict", "hand_conflict", "seed")

    negative = hand2()
    negative["seed"] = -43  # deals the same deck in this Python
    assert shuffled(-43) == shuffled(43) and hr.verify(negative).ok
    assert {k for k in negative if negative[k] != hand2()[k]} == {"seed"}
    assert store.submit("S", negative) == Result("conflict", "hand_conflict", "seed")
    assert store.submit("S", dumps(negative)) == Result("conflict", "hand_conflict", "seed")

    # a conflict is reported before the content is judged on its own merits
    mispaid = hand1()
    mispaid["seats"][0]["stack_after"] = 801
    assert store.submit("S", mispaid) == Result("conflict", "hand_conflict", "seats[0]")
    retabled = hand1()
    retabled["table"] = "U"
    assert store.submit("S", retabled) == Result("conflict", "hand_conflict", "table")
    assert store.submit("S", {"hand_no": 1}).status == "conflict"
    store.close()
    assert dump(path) == before  # nothing overwritten
    the_two_hands(path)


def test_sessions_are_independent_and_bound_to_one_table(path):
    store = HandStore(path)
    assert store.submit("S", hand1()) == ACCEPTED
    elsewhere = hand1()
    elsewhere["table"] = "U"
    assert store.submit("S2", elsewhere) == ACCEPTED  # same number, other session
    assert store.submit("S2", hand2()) == Result("rejected", "table_mismatch", "table")
    assert store.count("S2") == 1  # changing table takes no number
    moved = hand2()
    moved["table"] = "U"
    assert store.submit("S", moved) == Result("rejected", "table_mismatch", "table")
    assert store.submit("S", hand2()) == ACCEPTED and store.submit("S2", moved) == ACCEPTED
    store.close()
    store = HandStore(path)
    assert (store.table_of("S"), store.table_of("S2")) == ("T", "U")
    assert store.audit("S") == store.audit("S2") == Audit(True, 2)
    assert store.audit("nobody") == Audit(True, 0)
    store.close()


def test_empty_names_and_malformed_input(path):
    store = HandStore(path)
    assert store.submit("", hand1()) == Result("rejected", "bad_session")
    assert store.submit(None, hand1()) == Result("rejected", "bad_session")
    nameless = hand1()
    nameless["table"] = ""
    assert store.submit("S", nameless) == Result("rejected", "bad_table", "table")
    assert store.submit("S", "{not json") == Result("rejected", "bad_text")
    assert store.submit("S", ["x"]) == Result("rejected", "bad_type")
    for bad in (0, -1, True, "1", None):
        r = hand1()
        r["hand_no"] = bad
        assert store.submit("S", r).status == "rejected"
    zero = hand1()
    zero["hand_no"] = 0
    assert store.submit("S", zero) == Result("rejected", "hand_number_gap", "hand_no")
    store.close()
    assert counts(path) == (0, 0, 0, 0, 0)


class Crash(Exception):
    pass


def crash():
    raise Crash


@pytest.mark.parametrize(("where", "stored"), [("partial", 1), ("before_commit", 1), ("after_commit", 2)])
def test_interrupted_second_hand(path, where, stored):
    store = HandStore(path)
    assert store.submit("S", hand1()) == ACCEPTED
    store.hooks[where] = crash
    with pytest.raises(Crash):
        store.submit("S", hand2())  # no receipt reaches the sender
    store.close()

    store = HandStore(path)
    assert store.audit("S") == Audit(True, stored) and store.count("S") == stored
    assert store.records("S") == [hand1(), hand2()][:stored]
    resent = store.submit("S", hand2())
    assert resent == (DUPLICATE if stored == 2 else ACCEPTED)
    assert store.submit("S", hand1()) == DUPLICATE
    store.close()
    the_two_hands(path)


def stored_two(path):
    store = HandStore(path)
    store.submit("S", hand1())
    store.submit("S", hand2())
    store.submit("OK", hand1())
    store.close()


def damaged(path, sql, code, place, good=0, args=()):
    """Apply `sql` behind the store's back; reopening must find it and block the session."""
    db = sqlite3.connect(path)
    assert db.execute(sql, args).rowcount >= 1
    db.commit()
    db.close()
    before = Path(path).read_bytes()
    for _ in range(2):
        store = HandStore(path)
        assert store.audit("S") == Audit(False, good, code, place)
        with pytest.raises(ValueError, match=r"^session does not check out at hand\[\d\]$"):
            store.records("S")
        # resending cannot repair it, and nothing more can be appended
        for record in (hand1(), hand2()):
            assert store.submit("S", record) == Result("rejected", "session_blocked", place)
        third = hand2()
        third["hand_no"] = 3
        assert store.submit("S", third) == Result("rejected", "session_blocked", place)
        for number in (1, 2, 3):  # nor can a freshly dealt hand take any of the numbers
            redealt = hand2(seed=44)
            redealt["hand_no"] = number
            assert store.submit("S", dumps(redealt)) == Result("rejected", "session_blocked", place)
        # other sessions in the same file are untouched
        assert store.audit("OK") == Audit(True, 1) and store.submit("OK", hand1()) == DUPLICATE
        store.close()
    assert Path(path).read_bytes() == before  # nothing repaired, nothing filled in


def test_deleted_action_row_fails_the_check(path):
    stored_two(path)
    damaged(path, "DELETE FROM hand_steps WHERE session_id='S' AND hand_no=1 AND kind='actions' AND idx=3",
            "rows_differ_from_text", "hand[1].actions[3]")


def test_changed_final_stack_fails_the_check(path):
    stored_two(path)
    damaged(path, "UPDATE hand_seats SET stack_after=801 WHERE session_id='S' AND hand_no=1 AND seat=0",
            "rows_differ_from_text", "hand[1].seats[0]")


def test_rows_and_text_changed_together_fail_the_replay(path):
    stored_two(path)
    forged = hand1()
    forged["seats"][0]["stack_after"], forged["seats"][1]["stack_after"] = 801, 1179
    db = sqlite3.connect(path)
    db.execute("UPDATE hand_seats SET stack_after=801 WHERE session_id='S' AND hand_no=1 AND seat=0")
    db.execute("UPDATE hand_seats SET stack_after=1179 WHERE session_id='S' AND hand_no=1 AND seat=1")
    db.execute("UPDATE hands SET record=? WHERE session_id='S' AND hand_no=1", (dumps(forged),))
    db.commit()
    db.close()
    damaged(path, "UPDATE hands SET rake=rake WHERE session_id='S' AND hand_no=1",
            "result_mismatch", "hand[1].seats[0].stack_after")


def test_other_damage_is_located_at_the_first_bad_hand(path):
    cases = [
        ("UPDATE hands SET seed='44' WHERE session_id='S' AND hand_no=2",
         "rows_differ_from_text", "hand[2].seed", 1),
        ("UPDATE hand_cards SET card='2c' WHERE session_id='S' AND hand_no=2 AND pile='deck' AND idx=51",
         "rows_differ_from_text", "hand[2].deck[51]", 1),
        ("UPDATE hands SET record=record||' ' WHERE session_id='S' AND hand_no=2",
         "text_not_canonical", "hand[2].record", 1),
        ("UPDATE hands SET record='{' WHERE session_id='S' AND hand_no=1",
         "text_unreadable", "hand[1].record", 0),
        ("UPDATE sessions SET table_id='U' WHERE session_id='S'",
         "rows_differ_from_text", "hand[1].table", 0),
        ("UPDATE hand_steps SET idx=9 WHERE session_id='S' AND hand_no=1 AND kind='forced' AND idx=0",
         "row_index_gap", "hand[1].forced[0]", 0),
    ]
    for i, (sql, code, place, good) in enumerate(cases):
        p = f"{path}.{i}"
        stored_two(p)
        damaged(p, sql, code, place, good)


def test_missing_first_hand_blocks_the_session(path):
    stored_two(path)
    db = sqlite3.connect(path)
    for table in ("hand_cards", "hand_steps", "hand_seats"):
        db.execute(f"DELETE FROM {table} WHERE session_id='S' AND hand_no=1")
    db.commit()
    db.close()
    damaged(path, "DELETE FROM hands WHERE session_id='S' AND hand_no=1", "missing_hand", "hand[1]")


def test_results_and_errors_quote_no_hidden_value(path):
    seed = 918273645
    hand = Hand([1000, 1000], 0, seed, RULES)
    hand.act(0, "fold")
    good = record_hand(hand, "T", 1)
    secrets = [str(seed), *good["deck"]]
    store = HandStore(path)
    assert store.submit("S", good) == ACCEPTED
    seen = []
    for edit in (lambda r: r.update(seed=seed + 1), lambda r: r["deck"].reverse(),
                 lambda r: r.update({good["deck"][0]: 1}), lambda r: r.pop("deck")):
        for number in (1, 2):
            r = copy.deepcopy(good)
            r["hand_no"] = number
            edit(r)
            seen.append(store.submit("S", r))
    store.close()
    db = sqlite3.connect(path)
    db.execute("UPDATE hands SET seed='1'")
    db.commit()
    db.close()
    store = HandStore(path)
    seen += [store.audit("S"), store.submit("S", good)]
    with pytest.raises(ValueError) as caught:
        store.records("S")
    store.close()
    for item in [*seen, caught.value]:
        text = repr(item)
        assert not any(s in text for s in secrets), text
    assert all(not r.ok if isinstance(r, Audit) else r.status != "accepted" for r in seen)


def test_foreign_file_is_refused_unchanged(tmp_path):
    p = str(tmp_path / "other.db")
    db = sqlite3.connect(p)
    db.execute("CREATE TABLE t (x)")
    db.commit()
    db.close()
    before = Path(p).read_bytes()
    with pytest.raises(IncompatibleStore):
        HandStore(p)
    assert Path(p).read_bytes() == before


# ------------------------------------------ first review (7972015267)

HAND_TABLES = ("hand_cards", "hand_steps", "hand_seats", "hands")


def inject(path, *statements):
    db = sqlite3.connect(path)
    for sql in statements:
        assert db.execute(sql).rowcount >= 1, sql
    db.commit()
    db.close()


def test_p1_committed_last_hand_goes_missing(path):
    stored_two(path)
    inject(path, *(f"DELETE FROM {t} WHERE session_id='S' AND hand_no=2" for t in HAND_TABLES[:3]))
    damaged(path, "DELETE FROM hands WHERE session_id='S' AND hand_no=2", "missing_hand", "hand[2]", 1)


def test_p1_session_row_goes_missing(path):
    stored_two(path)
    damaged(path, "DELETE FROM sessions WHERE session_id='S'", "session_missing", "hand[1]")


def test_p1_last_number_and_hand_rows_must_agree(path):
    cases = [
        ("UPDATE sessions SET last_hand_no=3 WHERE session_id='S'", "missing_hand", "hand[3]", 2),
        ("UPDATE sessions SET last_hand_no=1 WHERE session_id='S'", "uncommitted_rows", "hand[2]", 1),
        ("UPDATE sessions SET last_hand_no=0 WHERE session_id='S'", "session_row_invalid", "hand[1]", 0),
        ("UPDATE sessions SET last_hand_no='x' WHERE session_id='S'", "session_row_invalid", "hand[1]", 0),
        ("UPDATE sessions SET table_id='' WHERE session_id='S'", "session_row_invalid", "hand[1]", 0),
        ("INSERT INTO hand_steps VALUES ('S', 7, 'actions', 0, 0, 0, 'fold', NULL, 0, 0, 0)",
         "uncommitted_rows", "hand[3]", 2),
        ("INSERT INTO hand_cards VALUES ('S', 3, 'board', 0, '2c')", "uncommitted_rows", "hand[3]", 2),
    ]
    for i, (sql, code, place, good) in enumerate(cases):
        p = f"{path}.{i}"
        stored_two(p)
        damaged(p, sql, code, place, good)


def test_p1_text_and_rows_compared_with_strict_types(path):
    cases = [
        ("""UPDATE hands SET record=replace(record,'"button":0','"button":false')""", "hand[1].button"),
        ("""UPDATE hands SET record=replace(record,'"seed":42,','"seed":42.0,')""", "hand[1].seed"),
        ("""UPDATE hands SET record=replace(record,'"hand_no":1,','"hand_no":true,')""", "hand[1].hand_no"),
        ("""UPDATE hands SET record=replace(record,'"rake":20,','"rake":20.0,')""", "hand[1].rake"),
    ]
    for i, (sql, place) in enumerate(cases):
        p = f"{path}.{i}"
        stored_two(p)
        damaged(p, sql + " WHERE session_id='S' AND hand_no=1", "rows_differ_from_text", place)


def test_p1_row_indices_must_run_from_zero_without_gaps(path):
    where = "WHERE session_id='S' AND hand_no="
    cases = [
        (f"UPDATE hand_steps SET idx=1 {where}2 AND kind='actions' AND idx=0", "hand[2].actions[0]", 1),
        (f"UPDATE hand_steps SET idx=2 {where}1 AND kind='forced' AND idx=1", "hand[1].forced[1]", 0),
        (f"UPDATE hand_cards SET idx=52 {where}1 AND pile='deck' AND idx=51", "hand[1].deck[51]", 0),
        (f"UPDATE hand_cards SET idx=3 {where}1 AND pile='board' AND idx=2", "hand[1].board[2]", 0),
        (f"UPDATE hand_seats SET seat=2 {where}1 AND seat=1", "hand[1].seats[1]", 0),
        (f"UPDATE hand_steps SET idx=0.5 {where}1 AND kind='actions' AND idx=0", "hand[1].actions[0]", 0),
    ]
    for i, (sql, place, good) in enumerate(cases):
        p = f"{path}.{i}"
        stored_two(p)
        damaged(p, sql, "row_index_gap", place, good)


def test_p1_failed_audit_blocks_an_open_store(path):
    stored_two(path)
    store = HandStore(path)
    assert store.audit("S") == Audit(True, 2)
    inject(path, "DELETE FROM hand_steps WHERE session_id='S' AND hand_no=1 AND kind='actions' AND idx=3")
    before = dump(path)
    place = "hand[1].actions[3]"
    assert store.audit("S") == Audit(False, 0, "rows_differ_from_text", place)
    third = hand2()
    third["hand_no"] = 3
    for record in (hand1(), hand2(), third, hand2(seed=44)):
        assert store.submit("S", record) == Result("rejected", "session_blocked", place)
    with pytest.raises(ValueError, match=r"^session does not check out at hand\[1\]$"):
        store.records("S")
    assert store.audit("S") == Audit(False, 0, "rows_differ_from_text", place)
    assert store.audit("OK") == Audit(True, 1) and store.submit("OK", hand1()) == DUPLICATE
    ok2 = hand2()
    assert store.submit("OK", ok2) == ACCEPTED  # the healthy session goes on
    store.close()
    inject(path, "DELETE FROM hands WHERE session_id='OK' AND hand_no=2",
           *(f"DELETE FROM {t} WHERE session_id='OK' AND hand_no=2" for t in HAND_TABLES[:3]),
           "UPDATE sessions SET last_hand_no=1 WHERE session_id='OK'")
    assert dump(path) == before


def test_p1_missing_hand_is_caught_on_the_next_write_without_an_audit(path):
    stored_two(path)
    store = HandStore(path)
    inject(path, *(f"DELETE FROM {t} WHERE session_id='S' AND hand_no=2" for t in HAND_TABLES))
    before = dump(path)
    redealt = hand2(seed=44)
    assert store.submit("S", redealt) == Result("rejected", "session_blocked", "hand[2]")
    assert store.submit("S", hand2()) == Result("rejected", "session_blocked", "hand[2]")
    assert store.submit("S", hand1()) == Result("rejected", "session_blocked", "hand[2]")
    store.close()
    assert dump(path) == before


def test_p1_damaged_hand_number_does_not_take_the_store_down(path):
    stored_two(path)
    broken = "UPDATE hand_steps SET hand_no=2.5 WHERE session_id='S' AND hand_no=2 AND kind='actions'"
    damaged(path, broken, "rows_differ_from_text", "hand[2].actions[0]", 1)
    # with hand 1 damaged as well, hand 1 is the one reported
    p = path + ".both"
    stored_two(p)
    inject(p, broken)
    damaged(p, "DELETE FROM hand_steps WHERE session_id='S' AND hand_no=1 AND kind='actions' AND idx=3",
            "rows_differ_from_text", "hand[1].actions[3]")
    # a hand row with a text or negative number is never walked to
    for i, bad in enumerate(("'two'", "-2", "9223372036854775807")):
        p = f"{path}.n{i}"
        stored_two(p)
        damaged(p, f"UPDATE hands SET hand_no={bad} WHERE session_id='S' AND hand_no=2",
                "missing_hand", "hand[2]", 1)


def test_p2_integers_beyond_sqlite_are_refused_with_their_place(path):
    store = HandStore(path)
    huge = hand1()
    huge["hand_no"] = 2**63
    assert store.submit("S", huge) == Result("rejected", "out_of_range", "hand_no")
    assert store.submit("S", dumps(huge)) == Result("rejected", "out_of_range", "hand_no")
    capped = hand1()
    capped["rules"]["cap"] = 2**63
    assert hr.verify(capped).ok
    assert store.submit("S", capped) == Result("rejected", "out_of_range", "rules.cap")
    assert store.count("S") == 0 and store.table_of("S") is None
    assert store.submit("S", hand1()) == ACCEPTED  # corrected: still number 1
    late = hand2()
    late["hand_no"] = -(2**63) - 5
    assert store.submit("S", late) == Result("rejected", "out_of_range", "hand_no")
    edge = hand2()
    edge["rules"]["cap"] = 2**63 - 1  # the largest value that fits
    assert store.submit("S", edge) == ACCEPTED
    store.close()
    store = HandStore(path)
    assert store.audit("S") == Audit(True, 2) and store.records("S") == [hand1(), edge]
    store.close()


def test_seed_of_any_size_is_kept_as_text(path):
    for i, seed in enumerate((2**80, -(2**70), 0)):
        hand = Hand([1000, 1000], 0, seed, RULES)
        hand.act(0, "fold")
        record = record_hand(hand, "T", 1)
        p = f"{path}.{i}"
        store = HandStore(p)
        assert store.submit("S", record) == ACCEPTED
        store.close()
        store = HandStore(p)
        assert store.records("S") == [record] and store.records("S")[0]["seed"] == seed
        store.close()
        damaged_seed = f"UPDATE hands SET seed='0{seed}' WHERE session_id='S'"
        inject(p, damaged_seed)
        store = HandStore(p)
        assert store.audit("S") == Audit(False, 0, "rows_differ_from_text", "hand[1].seed")
        store.close()


def test_version_one_file_is_refused_unchanged(tmp_path):
    p = str(tmp_path / "v1.db")
    db = sqlite3.connect(p)
    db.execute("CREATE TABLE sessions (session_id TEXT PRIMARY KEY, table_id TEXT NOT NULL)")
    db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
    db.execute("PRAGMA user_version = 1")
    db.commit()
    db.close()
    before = Path(p).read_bytes()
    with pytest.raises(IncompatibleStore):
        HandStore(p)
    assert Path(p).read_bytes() == before


# ----------------------------------------- second review (7973637058)


def negative_two(path):
    """The two fixed hands with the negative-seed variant of hand 2, plus a healthy session."""
    second = hand2()
    second["seed"] = -43
    store = HandStore(path)
    assert store.submit("S", hand1()) == ACCEPTED and store.submit("S", second) == ACCEPTED
    assert store.submit("OK", hand1()) == ACCEPTED
    store.close()
    return second


def bad_utf8(text):
    return text.encode()[:-1] + b"\xff"


TEXT_DAMAGE = [
    ("UPDATE hands SET seed='--43' WHERE session_id='S' AND hand_no=2", (),
     "rows_differ_from_text", "hand[2].seed"),
    ("UPDATE hands SET seed=? WHERE session_id='S' AND hand_no=2", ("9" * 4301,),
     "rows_differ_from_text", "hand[2].seed"),
    ("UPDATE hands SET seed=? WHERE session_id='S' AND hand_no=2", ("-" + "9" * 5000,),
     "rows_differ_from_text", "hand[2].seed"),
    ("UPDATE hands SET seed='-0' WHERE session_id='S' AND hand_no=2", (),
     "rows_differ_from_text", "hand[2].seed"),
    ("UPDATE hands SET seed=' -43' WHERE session_id='S' AND hand_no=2", (),
     "rows_differ_from_text", "hand[2].seed"),
    ("UPDATE hands SET record=CAST(? AS TEXT) WHERE session_id='S' AND hand_no=2", "record",
     "text_unreadable", "hand[2].record"),
    ("UPDATE hands SET record=CAST(? AS BLOB) WHERE session_id='S' AND hand_no=2", "record",
     "text_unreadable", "hand[2].record"),
    ("UPDATE hands SET seed=CAST(? AS TEXT) WHERE session_id='S' AND hand_no=2", (b"-4\xff",),
     "rows_differ_from_text", "hand[2].seed"),
    ("UPDATE hands SET engine=CAST(? AS TEXT) WHERE session_id='S' AND hand_no=2", (b"sha256:\xff",),
     "rows_differ_from_text", "hand[2].engine"),
    (("UPDATE hand_cards SET card=CAST(? AS TEXT) WHERE session_id='S' AND hand_no=2 AND pile='deck'"
     " AND idx=0"), (b"A\xff",), "rows_differ_from_text", "hand[2].deck[0]"),
    (("UPDATE hand_steps SET action=CAST(? AS TEXT) WHERE session_id='S' AND hand_no=2"
     " AND kind='actions'"), (b"fol\xff",), "rows_differ_from_text", "hand[2].actions[0]"),
]


def text_damage_args(args, second):
    return (bad_utf8(dumps(second)),) if args == "record" else args


@pytest.mark.parametrize(("sql", "args", "code", "place"), TEXT_DAMAGE)
def test_p1_damaged_text_found_on_reopening(path, sql, args, code, place):
    second = negative_two(path)
    damaged(path, sql, code, place, 1, text_damage_args(args, second))
    store = HandStore(path)  # the healthy session still reads and writes
    assert store.records("OK") == [hand1()]
    assert store.submit("OK", hand2()) == ACCEPTED and store.audit("OK") == Audit(True, 2)
    store.close()


@pytest.mark.parametrize(("sql", "args", "code", "place"), TEXT_DAMAGE)
@pytest.mark.parametrize("first_call", ["audit", "records", "submit"])
def test_p1_damaged_text_found_in_an_open_store(path, sql, args, code, place, first_call, caplog):
    second = negative_two(path)
    secrets = ["-43", *second["deck"], dumps(second)[:40]]
    store = HandStore(path)
    assert store.audit("S") == Audit(True, 2)
    db = sqlite3.connect(path)
    assert db.execute(sql, text_damage_args(args, second)).rowcount == 1
    db.commit()
    db.close()
    before = Path(path).read_bytes()

    third = hand2()
    third["hand_no"] = 3
    seen = []
    if first_call == "audit":
        seen.append(store.audit("S"))
        assert seen[0] == Audit(False, 1, code, place)
    elif first_call == "records":
        with pytest.raises(ValueError) as caught:
            store.records("S")
        seen.append(caught.value)
        assert str(caught.value) == "session does not check out at hand[2]"
        assert caught.value.__cause__ is None and caught.value.__context__ is None
    elif "record" in place:
        # the stored text of hand 2 cannot be read: a resend of that key stops the session
        assert store.submit("S", second) == Result("rejected", "session_blocked", place)
    else:
        assert store.audit("S").ok is False
    for record in (third, second, hand1(), hand2(seed=44)):
        seen.append(store.submit("S", record))
        assert seen[-1] == Result("rejected", "session_blocked", place)
    with pytest.raises(ValueError) as caught:
        store.records("S")
    seen.append(caught.value)
    assert store.count("S") == 2
    assert store.records("OK") == [hand1()] and store.submit("OK", hand1()) == DUPLICATE
    store.close()
    assert Path(path).read_bytes() == before

    for item in seen:
        text = repr(item) + repr(getattr(item, "__cause__", None)) + repr(getattr(item, "__context__", None))
        assert not any(s in text for s in secrets), text
    assert caplog.text == ""


# ------------------------------------------ third review (7975170633)


def hand3():
    """Starts from (900, 1080), button 0, seed 51, seat 0 folds: ends (800, 1180)."""
    return {
        "format": 1, "engine": BASELINE_ENGINE, "evaluator": hr.EVALUATOR,
        "table": "T", "hand_no": 3, "stacks": [900, 1080], "button": 0, "rules": dict(RULES_JSON),
        "seed": 51, "deck": shuffled(51),
        "forced": [step(0, 0, "sb", None, 100, 100, 100), step(0, 1, "bb", None, 200, 200, 300)],
        "actions": [step(0, 0, "fold", None, 0, 100, 300)],
        "board": [], "seats": rows((100, 0, 0, 800), (200, 100, 200, 1180)), "rake": 0,
    }


def s_counts(path):
    db = sqlite3.connect(path)
    out = tuple(db.execute(f"SELECT COUNT(*) FROM {t} WHERE session_id='S'").fetchone()[0]
                for t in ("hands", "hand_steps", "hand_seats"))
    last = db.execute("SELECT last_hand_no FROM sessions WHERE session_id='S'").fetchone()[0]
    db.close()
    return (*out, last)


def test_hand_three_expectation_is_what_the_engine_plays():
    hand = Hand([900, 1080], 0, 51, RULES)
    hand.act(0, "fold")
    assert record_hand(hand, "T", 3) == hand3()


STORED_TEXT_DAMAGE = [
    # the closing brace of the stored text is gone; every row is intact
    ("UPDATE hands SET record=substr(record, 1, length(record) - 1) WHERE session_id='S' AND hand_no=2",
     "correct", "text_unreadable", "hand[2].record"),
    # the stored text says false where the rows say 0, and that very text is sent again
    (("""UPDATE hands SET record=replace(record,'"rake":0,','"rake":false,')"""
     " WHERE session_id='S' AND hand_no=2"), "as_stored", "rows_differ_from_text", "hand[2].rake"),
]


@pytest.mark.parametrize(("sql", "resend", "code", "place"), STORED_TEXT_DAMAGE)
def test_p1_resend_checks_the_stored_hand_first(path, sql, resend, code, place):
    stored_two(path)
    store = HandStore(path)
    inject(path, sql)
    before = Path(path).read_bytes()
    db = sqlite3.connect(path)
    stored_text = db.execute("SELECT record FROM hands WHERE session_id='S' AND hand_no=2").fetchone()[0]
    db.close()
    if resend == "as_stored":
        assert hr.verify_text(stored_text) == hr.Verdict(False, "bad_type", "rake")
        first = stored_text
    else:
        first = hand2()

    blocked = Result("rejected", "session_blocked", place)
    assert store.submit("S", first) == blocked  # the first call after the damage is a submit
    assert store.submit("S", hand3()) == blocked
    for again in (hand1(), hand2(), hand2(seed=44), stored_text):
        assert store.submit("S", again) == blocked
    assert store.audit("S") == Audit(False, 1, code, place)
    with pytest.raises(ValueError, match=r"^session does not check out at hand\[2\]$"):
        store.records("S")
    assert store.submit("OK", hand1()) == DUPLICATE and store.audit("OK") == Audit(True, 1)
    store.close()
    assert Path(path).read_bytes() == before and s_counts(path) == (2, 9, 4, 2)

    for _ in range(2):  # reopening still finds the place
        store = HandStore(path)
        assert store.audit("S") == Audit(False, 1, code, place)
        assert store.submit("S", hand3()) == blocked and store.submit("S", first) == blocked
        store.close()
    assert Path(path).read_bytes() == before
    store = HandStore(path)
    assert store.submit("OK", hand2()) == ACCEPTED and store.audit("OK") == Audit(True, 2)
    store.close()
    assert s_counts(path) == (2, 9, 4, 2)


def test_p1_resend_of_an_earlier_hand_also_checks_it(path):
    stored_two(path)
    store = HandStore(path)
    inject(path, "DELETE FROM hand_steps WHERE session_id='S' AND hand_no=1 AND kind='actions' AND idx=3")
    blocked = Result("rejected", "session_blocked", "hand[1].actions[3]")
    assert store.submit("S", hand1()) == blocked and store.submit("S", hand3()) == blocked
    store.close()
    assert s_counts(path) == (2, 8, 4, 2)


def test_healthy_store_is_not_blocked_by_resends_or_conflicts(path):
    stored_two(path)
    store = HandStore(path)
    assert store.submit("S", hand2()) == DUPLICATE
    assert store.submit("S", hand2(seed=44)) == Result("conflict", "hand_conflict", "seed")
    assert store.submit("S", hand1()) == DUPLICATE
    assert store.submit("S", hand3()) == ACCEPTED
    assert store.submit("S", hand3()) == DUPLICATE
    store.close()
    store = HandStore(path)
    assert store.audit("S") == Audit(True, 3) and store.records("S") == [hand1(), hand2(), hand3()]
    store.close()
    assert s_counts(path) == (3, 12, 6, 3)
