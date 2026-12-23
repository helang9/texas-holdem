"""D02-02C: read-only continuity check of a fixed-seat cash session.

Cases from Issue #1, comment 7976705143. Seats count from 0, amounts are
virtual cents, blinds 100/200, no ante, rake 500 basis points capped at 600.
"""

import sqlite3
from pathlib import Path

import pytest

from database.cash_continuity import Continuity, check_session
from database.hand_record import record_hand
from database.hand_store import HandStore
from engine.game_engine import Hand, Rules

from .test_hand_record import RULES
from .test_hand_store import hand1, hand2, hand3

OK = "accepted"


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "hands.db")


def deal(stacks, button, seed, folds, hand_no, rules=RULES, table="T"):
    hand = Hand(list(stacks), button, seed, rules)
    for seat in folds:
        hand.act(seat, "fold")
    return record_hand(hand, table, hand_no)


def filled(path, session, records):
    store = HandStore(path)
    for record in records:
        assert store.submit(session, record).status == OK
    store.close()


def checked(path, session, expected):
    """Same verdict twice, again after reopening, and the file is left as it was."""
    before = Path(path).read_bytes()
    for _ in range(2):
        store = HandStore(path)
        for _ in range(2):
            assert check_session(store, session) == expected
        assert store.audit(session).ok  # the stored hands themselves are fine
        store.close()
    assert Path(path).read_bytes() == before


def final(record):
    return tuple(row["stack_after"] for row in record["seats"])


def test_three_fixed_hands_connect(path):
    records = [hand1(), hand2(), hand3()]
    assert [final(r) for r in records] == [(800, 1180), (900, 1080), (800, 1180)]
    filled(path, "S", records)
    assert 800 + 1180 + 20 == 2000
    checked(path, "S", Continuity(True, "ok", "", 3, (-200, 180), 20, 2000, ()))


def test_prefixes_of_the_fixed_hands(path):
    filled(path, "S", [hand1()])
    checked(path, "S", Continuity(True, "ok", "", 1, (-200, 180), 20, 2000, ()))
    filled(path, "S", [hand2()])
    checked(path, "S", Continuity(True, "ok", "", 2, (-100, 80), 20, 2000, ()))


def test_six_seats_two_hands(path):
    first = deal([20000] * 6, 5, 60, (2, 3, 4, 5, 0), 1)
    assert final(first) == (19900, 20100, 20000, 20000, 20000, 20000) and first["rake"] == 0
    second = deal(final(first), 0, 61, (3, 4, 5, 0, 1), 2)
    assert final(second) == (19900, 20000, 20100, 20000, 20000, 20000) and second["rake"] == 0
    filled(path, "S", [first, second])
    checked(path, "S", Continuity(True, "ok", "", 2, (-100, 0, 100, 0, 0, 0), 0, 120000, ()))


# Each counter-example is a second hand that replays on its own and is stored
# without complaint; only the link to hand 1 is wrong. After hand 1 the
# totals are (-200, +180) with 20 of rake.
AFTER_ONE = (1, (-200, 180), 20, 2000, ())


def test_start_stacks_shifted_by_one_chip(path):
    second = deal((801, 1179), 1, 43, (1,), 2)
    assert final(second) == (901, 1079) and 901 + 1079 + 20 == 2000
    filled(path, "S", [hand1(), second])
    checked(path, "S", Continuity(False, "stack_not_carried", "hand[2].stacks[0]", *AFTER_ONE))


def test_button_did_not_move(path):
    second = deal((800, 1180), 0, 43, (0,), 2)
    filled(path, "S", [hand1(), second])
    checked(path, "S", Continuity(False, "button_not_rotated", "hand[2].button", *AFTER_ONE))


def test_rake_cap_changed_with_the_same_settlement(path):
    second = deal((800, 1180), 1, 43, (1,), 2, Rules(100, 200, 0, 500, 601))
    assert final(second) == final(hand2()) and second["rake"] == 0
    filled(path, "S", [hand1(), second])
    checked(path, "S", Continuity(False, "rules_changed", "hand[2].rules.cap", *AFTER_ONE))


def test_other_rule_fields(path):
    for i, (rules, field) in enumerate((
        (Rules(50, 200, 0, 500, 600), "sb"), (Rules(100, 300, 0, 500, 600), "bb"),
        (Rules(100, 200, 5, 500, 600), "ante"), (Rules(100, 200, 0, 400, 600), "rake_bps"),
    )):
        p = f"{path}.{i}"
        filled(p, "S", [hand1(), deal((800, 1180), 1, 43, (1,), 2, rules)])
        checked(p, "S", Continuity(False, "rules_changed", f"hand[2].rules.{field}", *AFTER_ONE))


def test_seat_added(path):
    second = deal((800, 880, 300), 1, 43, (1, 2), 2)
    assert sum(second["stacks"]) == 1980
    filled(path, "S", [hand1(), second])
    checked(path, "S", Continuity(False, "seat_count_changed", "hand[2].stacks", *AFTER_ONE))


def test_break_in_the_third_hand_keeps_two(path):
    third = deal((900, 1080), 1, 51, (1,), 3)  # button stayed on seat 1
    filled(path, "S", [hand1(), hand2(), third])
    checked(path, "S", Continuity(False, "button_not_rotated", "hand[3].button", 2, (-100, 80), 20, 2000, ()))


def test_hand_that_empties_a_seat_is_counted_and_ends_the_segment(path):
    bust = deal((100, 200), 0, 9, (), 1)
    assert bust["actions"] == [] and final(bust) == (0, 290) and bust["rake"] == 10
    assert [(r["refunded"], r["won"]) for r in bust["seats"]] == [(0, 0), (100, 190)]
    filled(path, "S", [bust])
    one = (1, (-100, 90), 10, 300, (0,))
    checked(path, "S", Continuity(True, "ok", "", *one))
    # a hand after it, with seat 0 holding chips again from somewhere
    filled(path, "S", [deal((200, 290), 1, 10, (1,), 2)])
    checked(path, "S", Continuity(False, "segment_boundary", "hand[2]", *one))


def test_empty_and_unknown_sessions_have_no_result(path):
    filled(path, "S", [hand1()])
    store = HandStore(path)
    assert check_session(store, "nobody") == Continuity(False, "empty_session")
    assert check_session(store, "nobody").net is None
    store.close()


def test_store_audit_failure_is_passed_on_unchanged(path):
    filled(path, "S", [hand1(), hand2(), hand3()])
    filled(path, "OK", [hand1(), hand2()])
    db = sqlite3.connect(path)
    db.execute("UPDATE hand_seats SET stack_after=901 WHERE session_id='S' AND hand_no=2 AND seat=0")
    db.commit()
    db.close()
    before = Path(path).read_bytes()
    for _ in range(2):
        store = HandStore(path)
        found = check_session(store, "S")
        assert found == Continuity(False, "rows_differ_from_text", "hand[2].seats[0]")
        assert (found.hands, found.net, found.rake) == (0, None, None)
        assert check_session(store, "OK") == Continuity(True, "ok", "", 2, (-100, 80), 20, 2000, ())
        store.close()
    assert Path(path).read_bytes() == before


def test_results_quote_no_cards_seed_or_text(path):
    seed = 918273645
    first = deal((1000, 1000), 0, seed, (0,), 1)
    second = deal((1000, 1000), 1, seed + 1, (1,), 2)  # does not continue (900, 1100)
    filled(path, "S", [first, second])
    store = HandStore(path)
    found = check_session(store, "S")
    store.close()
    assert found == Continuity(False, "stack_not_carried", "hand[2].stacks[0]", 1, (-100, 100), 0, 2000, ())
    text = repr(found)
    assert not any(s in text for s in (str(seed), str(seed + 1), *first["deck"]))


def test_sessions_are_checked_separately(path):
    filled(path, "S", [hand1(), hand2(), hand3()])
    other = hand1()
    other["table"] = "U"
    filled(path, "S2", [other, deal((800, 1180), 0, 43, (0,), 2, table="U")])
    checked(path, "S", Continuity(True, "ok", "", 3, (-200, 180), 20, 2000, ()))
    checked(path, "S2", Continuity(False, "button_not_rotated", "hand[2].button", *AFTER_ONE))
