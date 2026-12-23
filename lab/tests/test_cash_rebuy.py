"""D02-02H: a seat that busts buys in again in full, checked across hands against its money away from the table.

Cases from Issue #1, comment 8002578088. Synthetic sessions in virtual cents,
blinds 100/200, no ante, 500 basis points capped at 600. The hands are dealt
by the engine; balances away from the table and equity are worked out by hand
in the comments. The cash ledger is not needed.
"""

import sqlite3
from pathlib import Path

import pytest

from database.cash_continuity import check_session
from database.cash_feed import FeedPlan
from database.cash_rebuy import Rebuy, RebuyCheck, check_rebuys
from database.hand_record import record_hand
from database.hand_store import HandStore
from engine.game_engine import Hand, Rules

from .test_cash_continuity import filled
from .test_hand_record import RULES

PLAN_RULES = (("sb", 100), ("bb", 200), ("ante", 0), ("rake_bps", 500), ("cap", 600))


def plan(hands, seats=2, **changes):
    owners = tuple((i, "ABCDEF"[i]) for i in range(seats))
    return FeedPlan(**{**FeedPlan("S", "T", hands, PLAN_RULES, owners, 2).__dict__, **changes})


def dealt(stacks, button, seed, moves, hand_no, rules=RULES):
    hand = Hand(list(stacks), button, seed, rules)
    for move in moves:
        hand.act(*move)
    return record_hand(hand, "T", hand_no)


def after(record):
    return tuple(row["stack_after"] for row in record["seats"])


# heads-up: seat 0 calls all-in on the button, takes 380 of the 400; 20 rake
BUST = dealt((200, 200), 0, 42, [(0, "call")], 1)
# seat 1 folds its small blind on the button
FOLD = dealt((380, 200), 1, 43, [(1, "fold")], 2)
# seat 1 calls all-in again and loses again
BUST_AGAIN = dealt((380, 200), 1, 44, [(1, "call")], 2)
THIRD = dealt((560, 200), 0, 49, [(0, "fold")], 3)
# three seats, main pot and side pot
THREE = dealt((203, 209, 209), 0, 42, [(0, "raise_to", 203), (1, "raise_to", 209), (2, "call")], 1)
THREE_NEXT = dealt((579, 209, 11), 1, 43, [(1, "fold")], 2)


def test_the_hands_are_the_ones_the_task_describes():
    assert (after(BUST), BUST["rake"]) == ((380, 0), 20)
    assert (after(FOLD), FOLD["rake"]) == ((480, 100), 0)
    assert (after(BUST_AGAIN), BUST_AGAIN["rake"]) == ((560, 0), 20)
    assert (after(THIRD), THIRD["rake"]) == ((460, 300), 0)
    assert (after(THREE), THREE["rake"]) == ((579, 0, 11), 31)
    assert (after(THREE_NEXT), THREE_NEXT["rake"]) == ((568, 209, 21), 1)


def checked(tmp_path, records, plan_, funding, name="s.db"):
    """Twice on one store, twice more after reopening; the file is left as it was."""
    path = str(tmp_path / name)
    if not Path(path).exists():
        filled(path, "S", records)
    before = Path(path).read_bytes()
    answers = []
    for _ in range(2):
        store = HandStore(path)
        for _ in range(2):
            answers.append(check_rebuys(store, plan_, funding))
        store.close()
    assert Path(path).read_bytes() == before
    assert all(a == answers[0] for a in answers)
    text = repr(answers[0])
    assert not any(card in text for card in records[0]["deck"]) and "seed" not in text
    return answers[0]


def stopped(found, code, path, hands, rebuys=()):
    assert found == RebuyCheck(False, code, path, hands, tuple(rebuys))
    assert found.bank_cents is None and found.net_cents is None and found.rake_cents is None


B_REBUYS = Rebuy(2, 1, 200, 200, 0)


def test_one_rebuy(tmp_path):
    # B: 400 = 200 at the table + 200 away. Busts in hand 1, buys in for hand 2: away 200 -> 0.
    # After hand 2: A 0 + 480 = 480 (+280), B 0 + 100 = 100 (-300). 480 + 100 + 20 rake = 600.
    found = checked(tmp_path, [BUST, FOLD], plan(2), ((200, 200), (400, 200)))
    assert found == RebuyCheck(True, "ok", "", 2, (B_REBUYS,), (0, 0), (480, 100), (280, -300), 20, 600)
    store = HandStore(str(tmp_path / "s.db"))  # the plain continuity check stops at the bust, as it should
    assert check_session(store, "S").code == "segment_boundary"
    store.close()


def test_one_cent_short_stops_before_the_second_hand(tmp_path):
    stopped(checked(tmp_path, [BUST, FOLD], plan(2), ((200, 200), (399, 200))),
            "rebuy_unaffordable", "hand[2].stacks[1]", 1)


def test_second_hand_starting_with_other_stacks_is_located_by_seat(tmp_path):
    funding = ((200, 200), (400, 200))
    for stacks, code, place in (((381, 199), "stack_not_carried", "hand[2].stacks[0]"),
                                ((380, 199), "rebuy_not_full", "hand[2].stacks[1]"),
                                ((380, 201), "rebuy_not_full", "hand[2].stacks[1]"),
                                ((379, 200), "stack_not_carried", "hand[2].stacks[0]")):
        second = dealt(stacks, 1, 43, [(1, "fold")], 2)  # a lawful hand in itself
        name = f"{stacks[0]}-{stacks[1]}.db"
        stopped(checked(tmp_path, [BUST, second], plan(2), funding, name), code, place, 1)
        store = HandStore(str(tmp_path / name))
        assert store.audit("S").ok  # the store has nothing against it
        store.close()


def test_busted_in_the_last_hand_buys_nothing(tmp_path):
    # two hands planned: B buys once, busts again in hand 2, and that is the end
    found = checked(tmp_path, [BUST, BUST_AGAIN], plan(2), ((200, 200), (600, 200)))
    assert found == RebuyCheck(True, "ok", "", 2, (Rebuy(2, 1, 200, 400, 200),), (0, 200), (560, 0),
                               (360, -400), 40, 800)
    # even with nothing left away from the table
    found = checked(tmp_path, [BUST, BUST_AGAIN], plan(2), ((200, 200), (400, 200)), "broke.db")
    assert found == RebuyCheck(True, "ok", "", 2, (B_REBUYS,), (0, 0), (560, 0), (360, -400), 40, 600)


def test_two_rebuys_in_a_row(tmp_path):
    # B: 600 = 200 + 400 away; away 400 -> 200 -> 0. A 460 (+260), B 300 (-300), rake 40: 760 + 40 = 800.
    found = checked(tmp_path, [BUST, BUST_AGAIN, THIRD], plan(3), ((200, 200), (600, 200)))
    assert found == RebuyCheck(True, "ok", "", 3, (Rebuy(2, 1, 200, 400, 200), Rebuy(3, 1, 200, 200, 0)),
                               (0, 0), (460, 300), (260, -300), 40, 800)


def test_only_the_second_rebuy_is_short(tmp_path):
    # 599: away 399 -> 199; the first balance may not be used a second time
    stopped(checked(tmp_path, [BUST, BUST_AGAIN, THIRD], plan(3), ((200, 200), (599, 200))),
            "rebuy_unaffordable", "hand[3].stacks[1]", 2, (Rebuy(2, 1, 200, 399, 199),))


def test_three_seats_only_the_busted_one_rebuys(tmp_path):
    # each 1000. Seat 1 busts, buys 209: away 791 -> 582. Seat 2 carries its 11.
    # equity: 797 + 568, 582 + 209, 791 + 21 = 1365 + 791 + 812 = 2968; rake 32; 3000.
    found = checked(tmp_path, [THREE, THREE_NEXT], plan(2, 3), ((1000, 203), (1000, 209), (1000, 209)))
    assert found == RebuyCheck(True, "ok", "", 2, (Rebuy(2, 1, 209, 791, 582),), (797, 582, 791),
                               (568, 209, 21), (365, -209, -188), 32, 3000)
    assert sum(found.net_cents) + found.rake_cents == 0


def test_a_seat_with_chips_may_not_top_up(tmp_path):
    second = dealt((579, 209, 209), 1, 43, [(1, "fold"), (2, "fold")], 2)
    stopped(checked(tmp_path, [THREE, second], plan(2, 3), ((1000, 203), (1000, 209), (1000, 209))),
            "stack_not_carried", "hand[2].stacks[2]", 1)


def test_missing_hands_are_not_filled_in(tmp_path):
    funding = ((200, 200), (600, 200))
    once = (Rebuy(2, 1, 200, 400, 200),)  # the rebuy that happened; none is imagined for the hand that did not
    stopped(checked(tmp_path, [BUST, BUST_AGAIN], plan(3), funding), "session_incomplete", "hand[3]", 2, once)
    stopped(checked(tmp_path, [BUST, BUST_AGAIN, THIRD], plan(2), funding, "long.db"),
            "more_hands_than_planned", "hand[3]", 2, once)
    stopped(checked(tmp_path, [BUST], plan(3), funding, "short.db"), "session_incomplete", "hand[2]", 1)
    found = checked(tmp_path, [BUST], plan(1), funding, "one.db")
    assert found == RebuyCheck(True, "ok", "", 1, (), (0, 400), (380, 0), (180, -200), 20, 800)


def test_plan_first_buyin_rules_and_button(tmp_path):
    funding = ((200, 200), (400, 200))
    stopped(checked(tmp_path, [BUST, FOLD], plan(2), ((300, 201), (400, 200))),
            "first_buyin_mismatch", "hand[1].stacks[0]", 0)
    stopped(checked(tmp_path, [BUST, FOLD], plan(2), ((200, 200), (400, 199))),
            "first_buyin_mismatch", "hand[1].stacks[1]", 0)
    for i, (name, value) in enumerate((("sb", 50), ("bb", 400), ("ante", 1), ("rake_bps", 0), ("cap", 601))):
        rules = tuple((k, value if k == name else v) for k, v in PLAN_RULES)
        assert rules[i][0] == name
        stopped(checked(tmp_path, [BUST, FOLD], plan(2, rules=rules), funding),
                "rules_mismatch", f"hand[1].rules.{name}", 0)
    other = Rules(100, 200, 0, 500, 599)
    stopped(checked(tmp_path, [BUST, dealt((380, 200), 1, 43, [(1, "fold")], 2, other)], plan(2), funding,
                    "rules.db"), "rules_mismatch", "hand[2].rules.cap", 1)
    same_button = dealt((380, 200), 0, 43, [(0, "fold")], 2)
    stopped(checked(tmp_path, [BUST, same_button], plan(2), funding, "button.db"),
            "button_not_rotated", "hand[2].button", 1)
    stopped(checked(tmp_path, [BUST, FOLD], plan(2, 3), funding + ((400, 200),)),
            "mapping_mismatch", "hand[1].stacks", 0)
    stopped(checked(tmp_path, [BUST, FOLD], plan(2, table_id="U"), funding), "table_mismatch", "table", 0)
    stopped(checked(tmp_path, [BUST, FOLD], plan(2, session_id="nobody"), funding), "empty_session", "", 0)


@pytest.mark.parametrize(("funding", "place"), [
    (((200, 200),), "funding"),
    ([(200, 200), (400, 200)], "funding"),
    (((200, 200), (400, True)), "funding[1]"),
    (((200, 200), (400.0, 200)), "funding[1]"),
    (((200, 200), (100, 200)), "funding[1]"),
    (((200, 0), (400, 200)), "funding[0]"),
    (((2**63, 200), (400, 200)), "funding[0]"),
    (((200, 200), [400, 200]), "funding[1]"),
])
def test_bad_funding(tmp_path, funding, place):
    stopped(checked(tmp_path, [BUST, FOLD], plan(2), funding), "bad_funding", place, 0)


def test_bad_plan(tmp_path):
    funding = ((200, 200), (400, 200))
    stopped(checked(tmp_path, [BUST, FOLD], plan(2, session_id=chr(0xD800)), funding),
            "bad_plan", "plan.session_id", 0)
    stopped(checked(tmp_path, [BUST, FOLD], plan(2, rules=PLAN_RULES[:4]), funding), "bad_plan", "plan.rules", 0)
    stopped(checked(tmp_path, [BUST, FOLD], plan(True), funding), "bad_plan", "plan.planned_hands", 0)


def test_damaged_store_and_wrong_settlement_stop_the_check(tmp_path):
    funding = ((200, 200), (400, 200))
    path = str(tmp_path / "s.db")
    filled(path, "S", [BUST, FOLD])
    db = sqlite3.connect(path)
    db.execute("DELETE FROM hand_steps WHERE session_id='S' AND hand_no=2 AND kind='actions' AND idx=0")
    db.commit()
    db.close()
    stopped(checked(tmp_path, [BUST, FOLD], plan(2), funding), "rows_differ_from_text", "hand[2].actions[0]", 0)


def test_rebuy_leaves_the_seats_equity_alone(tmp_path):
    found = checked(tmp_path, [BUST, BUST_AGAIN, THIRD], plan(3), ((200, 200), (600, 200)))
    for rebuy in found.rebuys:
        assert rebuy.bank_before_cents - rebuy.bank_after_cents == rebuy.amount_cents == 200
    # B's equity after hand 1 is 400 away + 0 at the table; at the start of hand 2 it is 200 + 200
    assert found.rebuys[0].bank_before_cents + 0 == found.rebuys[0].bank_after_cents + 200


# --------------------------------------------- first review: source identity


def two_hands(tmp_path):
    path = str(tmp_path / "s.db")
    filled(path, "S", [BUST, FOLD])
    return path


GOOD = RebuyCheck(True, "ok", "", 2, (B_REBUYS,), (0, 0), (480, 100), (280, -300), 20, 600)
FUNDING = ((200, 200), (400, 200))
UNVERIFIABLE = RebuyCheck(False, "source_unverifiable", "source")


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0"])
def test_p1_source_of_another_identity_is_not_vouched_for(tmp_path, pragma):
    from database.hand_store import IncompatibleStore

    path = two_hands(tmp_path)
    store = HandStore(path)
    assert check_rebuys(store, plan(2), FUNDING) == GOOD  # with the right marks
    store._db.execute(f"PRAGMA {pragma}")
    before = Path(path).read_bytes()
    assert store.audit("S").ok  # the store's own audit does not look at the marks again
    for _ in range(2):
        found = check_rebuys(store, plan(2), FUNDING)
        assert found == UNVERIFIABLE and found.rebuys == () and found.bank_cents is None
    assert Path(path).read_bytes() == before  # not repaired
    store.close()
    with pytest.raises(IncompatibleStore):
        HandStore(path)


def test_p1_source_that_cannot_be_read(tmp_path):
    path = two_hands(tmp_path)
    store = HandStore(path)
    store._db.execute("BEGIN")  # the caller is in the middle of something
    for _ in range(2):
        assert check_rebuys(store, plan(2), FUNDING) == UNVERIFIABLE
        assert store._db.in_transaction
    store._db.execute("ROLLBACK")
    assert check_rebuys(store, plan(2), FUNDING) == GOOD

    def deny(action, table, *rest):
        return sqlite3.SQLITE_DENY if table == "hand_cards" else sqlite3.SQLITE_OK

    store._db.set_authorizer(deny)
    for _ in range(2):
        found = check_rebuys(store, plan(2), FUNDING)
        assert found == UNVERIFIABLE and "hand_cards" not in repr(found)
        assert not store._db.in_transaction
    store._db.set_authorizer(None)
    assert check_rebuys(store, plan(2), FUNDING) == GOOD

    store.close()
    for _ in range(2):
        assert check_rebuys(store, plan(2), FUNDING) == UNVERIFIABLE
    assert check_rebuys(object(), plan(2), FUNDING) == UNVERIFIABLE
    store = HandStore(path)
    assert check_rebuys(store, plan(2), FUNDING) == GOOD
    store.close()


def test_p1_the_audits_own_findings_keep_their_place(tmp_path):
    path = two_hands(tmp_path)
    db = sqlite3.connect(path)
    db.execute("DELETE FROM hand_steps WHERE session_id='S' AND hand_no=2 AND kind='actions' AND idx=0")
    db.commit()
    db.close()
    store = HandStore(path)
    stopped(check_rebuys(store, plan(2), FUNDING), "rows_differ_from_text", "hand[2].actions[0]", 0)
    store.close()


# --------------------------------- first review: the count comes after the hands


def test_p2_an_earlier_difference_is_not_hidden_by_a_missing_hand(tmp_path):
    short = ((200, 200), (399, 200))  # B has 199 away from the table after the first buy-in
    # one hand stored of three: nothing is inferred about a second
    stopped(checked(tmp_path, [BUST], plan(3), short, "one.db"), "session_incomplete", "hand[2]", 1)
    # two stored of three: the second hand was played on money B did not have
    stopped(checked(tmp_path, [BUST, BUST_AGAIN], plan(3), short, "two.db"),
            "rebuy_unaffordable", "hand[2].stacks[1]", 1)
    # resent and completed: the same finding, not a later one
    stopped(checked(tmp_path, [BUST, BUST_AGAIN, THIRD], plan(3), short, "three.db"),
            "rebuy_unaffordable", "hand[2].stacks[1]", 1)
    # with the money, two of three is simply incomplete, and no third rebuy is made up
    stopped(checked(tmp_path, [BUST, BUST_AGAIN], plan(3), ((200, 200), (600, 200)), "two.db"),
            "session_incomplete", "hand[3]", 2, (Rebuy(2, 1, 200, 400, 200),))


def test_p2_an_earlier_difference_is_not_hidden_by_a_surplus_hand(tmp_path):
    short = ((200, 200), (399, 200))
    stopped(checked(tmp_path, [BUST, BUST_AGAIN, THIRD], plan(2), short), "rebuy_unaffordable", "hand[2].stacks[1]", 1)
    # a surplus hand is not looked into: with hand 2 in order, the third is only too many
    stopped(checked(tmp_path, [BUST, BUST_AGAIN, THIRD], plan(2), ((200, 200), (400, 200))),
            "more_hands_than_planned", "hand[3]", 2, (B_REBUYS,))
    stopped(checked(tmp_path, [BUST, BUST_AGAIN, THIRD], plan(1), short), "more_hands_than_planned", "hand[2]", 1)


def test_p2_a_stack_off_by_one_is_found_before_the_missing_hand(tmp_path):
    funding = ((200, 200), (400, 200))
    moved = dealt((381, 199), 1, 43, [(1, "fold")], 2)
    stopped(checked(tmp_path, [BUST, moved], plan(3), funding), "stack_not_carried", "hand[2].stacks[0]", 1)
    stopped(checked(tmp_path, [BUST, FOLD], plan(3), funding, "fine.db"), "session_incomplete", "hand[3]", 2,
            (B_REBUYS,))


@pytest.mark.parametrize("hidden", ["application_id", "user_version"])
@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY])
def test_p2_identity_that_cannot_be_read_at_all(tmp_path, hidden, verdict):
    path = two_hands(tmp_path)
    before = Path(path).read_bytes()
    store = HandStore(path)

    def hide(action, name, *rest):
        return verdict if action == sqlite3.SQLITE_PRAGMA and name == hidden else sqlite3.SQLITE_OK

    store._db.set_authorizer(hide)
    if verdict == sqlite3.SQLITE_IGNORE:  # the query runs and yields no row
        assert store._db.execute(f"PRAGMA {hidden}").fetchone() is None
    for _ in range(2):
        found = check_rebuys(store, plan(2), FUNDING)
        assert found == UNVERIFIABLE and found.rebuys == () and found.bank_cents is None
        assert not store._db.in_transaction
    store._db.set_authorizer(None)
    assert check_rebuys(store, plan(2), FUNDING) == GOOD  # the same connection goes on
    store.close()
    assert Path(path).read_bytes() == before
    store = HandStore(path)
    assert check_rebuys(store, plan(2), FUNDING) == GOOD
    store.close()


def test_p2_other_errors_are_not_swallowed(tmp_path):
    path = two_hands(tmp_path)
    store = HandStore(path)

    def broken(session_id):
        raise TypeError("not a database error")

    store.audit = broken
    with pytest.raises(TypeError):
        check_rebuys(store, plan(2), FUNDING)
    store.close()
