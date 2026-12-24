"""D02-02J: a session with full rebuys as ledger events, tried on a fresh ledger.

Cases from Issue #1, comment 8011622729: virtual cents, blinds 100/200, no
ante, rake 500 basis points capped at 600. The hands are those of
test_cash_rebuy.

Needs the cash ledger of PR #4 at 57a4449 outside the checkout; see
test_cash_feed for CASH_LEDGER_FILE. Without it everything here is skipped.
"""

import sqlite3
from pathlib import Path

import pytest

from database.cash_rebuy_events import RebuyEvents, rebuy_events
from database.hand_store import HandStore

from .test_cash_continuity import filled
from .test_cash_feed import cl
from .test_cash_rebuy import BUST, BUST_AGAIN, FOLD, THIRD, dealt, plan

pytestmark = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")

M = 2**63 - 1
ONE = ((200, 200), (400, 200))
SIX_1 = dealt((200,) * 6, 5, 60, [(i, "call") for i in (2, 3, 4, 5, 0)], 1)
SIX_2 = dealt((200, 1140, 200, 200, 200, 200), 0, 61, [(i, "fold") for i in (3, 4, 5, 0, 1)], 2)


class Api:
    """The ledger module, counting the ledgers it opens and closes; `spoil` may tamper with a new one."""

    def __init__(self, spoil=None):
        self.opened, self.closed, self.spoil = [], 0, spoil

    def __getattr__(self, name):
        return getattr(cl, name)

    def CashLedger(self, path):
        self.opened.append(path)
        ledger = cl.CashLedger(path)
        honest = ledger.close

        def close():
            self.closed += 1
            honest()

        ledger.close = close
        if self.spoil:
            self.spoil(ledger)
        return ledger


def built(tmp_path, records, plan_, funding, name="s.db", api=None):
    """Twice on one store and again after reopening: the same answer, the file as it was, nothing else written."""
    path = str(tmp_path / name)
    if not Path(path).exists():
        filled(path, "S", records)
    before = Path(path).read_bytes()
    files = sorted(p.name for p in tmp_path.iterdir())
    api = api or Api()
    found = []
    for _ in range(2):
        store = HandStore(path)
        found += [rebuy_events(store, plan_, funding, api), rebuy_events(store, plan_, funding, api)]
        assert not store._db.in_transaction
        store.close()
    assert all(one == found[0] for one in found)
    assert Path(path).read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == files
    assert all(path == ":memory:" for path in api.opened) and api.closed == len(api.opened)
    return found[0]


def refused(found, code, place):
    assert found == RebuyEvents(False, code, place)
    assert found.steps == () and found.bank_cents is None and found.rake_cents is None


def replayed(steps):
    """A ledger of our own that has taken the steps through its public entries."""
    ledger = cl.CashLedger(":memory:")
    for step in steps:
        if type(step) is cl.TableSpec:
            answer = ledger.register_table(step)
        elif type(step) is cl.TableHand:
            answer = ledger.submit_hand(step)
        else:
            answer = ledger.submit(step)
        assert answer.code == "accepted", (step, answer)
    return ledger


def hand_seqs(found):
    return [tuple(seat.seq for seat in step.seats) for step in found.steps if type(step) is cl.TableHand]


def buyins(found):
    """(owner, seq, unit) of every BUYIN after the first of each seat."""
    return [(s.trajectory_id, s.seq, s.unit_index) for s in found.steps
            if type(s) is cl.Event and s.type == "BUYIN" and s.seq > 1]


def samples(ledger, owner):
    return ledger._db.execute("SELECT seq, equity_cents FROM equity_samples WHERE trajectory_id = ? ORDER BY seq",
                              (owner,)).fetchall()


def only_opens_buyins_and_hands(found):
    kinds = {s.type for s in found.steps if type(s) is cl.Event}
    assert kinds == {"OPEN", "BUYIN"}
    assert all(type(s) in (cl.TableSpec, cl.Event, cl.TableHand) for s in found.steps)


# ------------------------------------------------------------- one rebuy


def test_one_rebuy_is_listed_event_by_event(tmp_path):
    found = built(tmp_path, [BUST, FOLD], plan(2), ONE)
    assert (found.ok, found.bank_cents, found.table_cents, found.net_cents, found.rake_cents) == (
        True, (0, 0), (480, 100), (280, -300), 20)
    steps = found.steps
    assert steps[0] == cl.TableSpec("T", ((0, "A"), (1, "B")), 500, 600)
    assert steps[1:5] == (
        cl.open_event("A", 200, 2, 200, 200), cl.buyin_event("A", 1, 1, 200, 0, 200),
        cl.open_event("B", 400, 2, 200, 200), cl.buyin_event("B", 1, 1, 200, 200, 200),
    )
    assert (type(steps[5]), steps[5].hand_no) == (cl.TableHand, 1)
    assert steps[6] == cl.buyin_event("B", 3, 2, 200, 0, 200)  # its unit is the hand about to start
    assert (type(steps[7]), steps[7].hand_no) == (cl.TableHand, 2) and len(steps) == 8
    assert hand_seqs(found) == [(2, 2), (3, 4)]
    only_opens_buyins_and_hands(found)

    ledger = replayed(steps)
    assert [ledger.summary(t).event_count for t in "AB"] == [4, 5]
    assert [(ledger.balances(t)["BANK"], ledger.balances(t)["TABLE"]) for t in "AB"] == [(0, 480), (0, 100)]
    assert samples(ledger, "A") == [(0, 200), (2, 380), (3, 480)]
    assert samples(ledger, "B") == [(0, 400), (2, 200), (4, 100)]  # nothing sampled at the rebuy
    # all planned hands are booked; nobody has left, and no score is asked for
    assert [(ledger.summary(t).status, ledger.summary(t).hands_played) for t in "AB"] == [("open", 2)] * 2
    ledger.close()


def test_a_sequence_number_shared_by_the_table_is_what_the_ledger_faults(tmp_path):
    found = built(tmp_path, [BUST, FOLD], plan(2), ONE)
    hand = found.steps[7]
    same = cl.TableHand(**{**hand.__dict__, "seats": tuple(
        cl.SeatResult(**{**seat.__dict__, "seq": 3}) for seat in hand.seats)})
    ledger = replayed(found.steps[:7])
    answer = ledger.submit_hand(same)
    assert (answer.status, answer.code) == ("fault", "seq_conflict")
    ledger.close()


def test_equity_at_the_edge_of_the_range(tmp_path):
    found = built(tmp_path, [BUST, FOLD], plan(2), ((M - 280, 200), (400, 200)))
    assert found.ok and found.net_cents == (280, -300) and found.bank_cents == (M - 480, 0)
    ledger = replayed(found.steps)
    assert samples(ledger, "A")[-1] == (3, M)
    ledger.close()
    # one more: the second hand would take A's equity to M + 1
    refused(built(tmp_path, [BUST, FOLD], plan(2), ((M - 279, 200), (400, 200))),
            "equity_out_of_range", "hand[2].seats[0]")


# ------------------------------------------------------------ two rebuys


def test_two_rebuys_in_a_row(tmp_path):
    found = built(tmp_path, [BUST, BUST_AGAIN, THIRD], plan(3), ((200, 200), (600, 200)))
    assert (found.ok, found.bank_cents, found.table_cents, found.net_cents, found.rake_cents) == (
        True, (0, 0), (460, 300), (260, -300), 40)
    assert buyins(found) == [("B", 3, 2), ("B", 5, 3)]
    assert hand_seqs(found) == [(2, 2), (3, 4), (4, 6)]
    only_opens_buyins_and_hands(found)
    ledger = replayed(found.steps)
    assert [seq for seq, _ in samples(ledger, "A")] == [0, 2, 3, 4]
    assert [seq for seq, _ in samples(ledger, "B")] == [0, 2, 4, 6]
    assert [ledger.summary(t).event_count for t in "AB"] == [5, 7]
    ledger.close()


def test_one_cent_short_for_the_second_rebuy_gives_no_events(tmp_path):
    refused(built(tmp_path, [BUST, BUST_AGAIN, THIRD], plan(3), ((200, 200), (599, 200))),
            "rebuy_unaffordable", "hand[3].stacks[1]")


def test_busted_in_the_last_planned_hand_buys_nothing(tmp_path):
    found = built(tmp_path, [BUST, BUST_AGAIN], plan(2), ((200, 200), (600, 200)))
    assert (found.ok, found.bank_cents, found.table_cents, found.rake_cents) == (True, (0, 200), (560, 0), 40)
    assert buyins(found) == [("B", 3, 2)] and type(found.steps[-1]) is cl.TableHand
    ledger = replayed(found.steps)
    assert ledger.balances("B")["TABLE"] == 0 and ledger.summary("B").hands_played == 2
    ledger.close()


# -------------------------------------------------------------- six seats


def test_six_seats_five_rebuy_at_once(tmp_path):
    assert [row["stack_after"] for row in SIX_1["seats"]] == [0, 1140, 0, 0, 0, 0] and SIX_1["rake"] == 60
    found = built(tmp_path, [SIX_1, SIX_2], plan(2, 6), ((400, 200),) * 6)
    assert found.ok and found.bank_cents == (0, 200, 0, 0, 0, 0)
    assert found.table_cents == (200, 1040, 300, 200, 200, 200) and found.rake_cents == 60
    assert sum(found.bank_cents) + sum(found.table_cents) + found.rake_cents == 200 + 2140 + 60 == 2400
    assert buyins(found) == [(t, 3, 2) for t in "ACDEF"]  # seat order, and not seat 1
    assert hand_seqs(found) == [(2,) * 6, (4, 3, 4, 4, 4, 4)]
    ledger = replayed(found.steps)
    assert [ledger.summary(t).event_count for t in "ABCDEF"] == [5, 4, 5, 5, 5, 5]
    ledger.close()


def test_six_seats_the_last_one_short_gives_no_part_of_the_hand(tmp_path):
    funding = ((400, 200),) * 5 + ((399, 200),)
    refused(built(tmp_path, [SIX_1, SIX_2], plan(2, 6), funding), "rebuy_unaffordable", "hand[2].stacks[5]")


# --------------------------------------------------------------- refusals


def test_only_the_second_sequence_number_is_taken_as_the_first_hands(tmp_path):
    refused(built(tmp_path, [BUST, FOLD], plan(2, first_hand_seq=3), ONE), "bad_plan", "plan.first_hand_seq")
    refused(built(tmp_path, [BUST, FOLD], plan(2), ((200, 200),)), "bad_funding", "funding")
    refused(built(tmp_path, [BUST, FOLD], plan(2), ((200, 200), (100, 200))), "bad_funding", "funding[1]")


def test_missing_and_surplus_hands_give_no_events(tmp_path):
    refused(built(tmp_path, [BUST, FOLD], plan(3), ONE), "session_incomplete", "hand[3]")
    refused(built(tmp_path, [BUST, FOLD], plan(1), ONE), "more_hands_than_planned", "hand[2]")


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0"])
def test_source_that_is_no_longer_a_hand_store(tmp_path, pragma):
    path = str(tmp_path / "s.db")
    filled(path, "S", [BUST, FOLD])
    store, api = HandStore(path), Api()
    assert rebuy_events(store, plan(2), ONE, api).ok
    store._db.execute(f"PRAGMA {pragma}")
    opened = len(api.opened)
    for _ in range(2):
        refused(rebuy_events(store, plan(2), ONE, api), "source_unverifiable", "source")
    assert len(api.opened) == opened  # no ledger was opened for it
    store.close()


def test_source_failing_while_read_and_a_damaged_record(tmp_path):
    path = str(tmp_path / "s.db")
    filled(path, "S", [BUST, FOLD])
    store = HandStore(path)

    def deny(action, table, *rest):
        return sqlite3.SQLITE_DENY if table == "hand_cards" else sqlite3.SQLITE_OK

    store._db.set_authorizer(deny)
    found = rebuy_events(store, plan(2), ONE, Api())
    refused(found, "source_unverifiable", "source")
    assert "hand_cards" not in repr(found) and not store._db.in_transaction
    store._db.set_authorizer(None)
    assert rebuy_events(store, plan(2), ONE, Api()).ok
    store.close()

    db = sqlite3.connect(path)
    db.execute("DELETE FROM hand_steps WHERE session_id='S' AND hand_no=2 AND kind='actions' AND idx=0")
    db.commit()
    db.close()
    refused(built(tmp_path, [BUST, FOLD], plan(2), ONE), "rows_differ_from_text", "hand[2].actions[0]")


# ------------------------------------------------------------- the trial


def test_what_the_trial_ledger_refuses_is_not_returned(tmp_path):
    def refuse_second_hand(ledger):
        honest = ledger.submit_hand
        ledger.submit_hand = lambda hand: cl.Result("rejected", "not_today") if hand.hand_no == 2 else honest(hand)

    api = Api(refuse_second_hand)
    refused(built(tmp_path, [BUST, FOLD], plan(2), ONE, api=api), "not_today", "hand[2]")
    assert api.closed == len(api.opened) > 0

    def refuse_rebuy(ledger):
        honest = ledger.submit
        ledger.submit = lambda e: cl.Result("rejected", "no_rebuy") if e.seq == 3 else honest(e)

    refused(built(tmp_path, [BUST, FOLD], plan(2), ONE, api=Api(refuse_rebuy)), "no_rebuy", "hand[2].stacks[1]")


@pytest.mark.parametrize("what, place", [
    ("balances", "balances[seat=1]"), ("journal", "journal[seat=1]"),
    ("equity", "equity_samples[seat=1]"), ("rake", "journal[seat=1,seq=4].postings"),
])
def test_a_trial_ledger_that_ends_elsewhere_is_not_believed(tmp_path, what, place):
    def spoil(ledger):
        if what == "balances":
            honest = ledger.balances
            ledger.balances = lambda t: {**honest(t), "BANK": honest(t)["BANK"] + (t == "B")}
        elif what == "journal":
            honest_journal = ledger.journal
            ledger.journal = lambda t: honest_journal(t)[:-1] if t == "B" else honest_journal(t)
        elif what == "rake":  # the rows are the right ones, one posting in them is a cent off
            honest_rows = ledger.journal

            def journal(t):
                rows = honest_rows(t)
                if t == "B":
                    payer, payee, amount = rows[-1][6][0]
                    rows[-1] = (*rows[-1][:6], ((payer, payee, amount + 1),))
                return rows

            ledger.journal = journal
        else:
            honest_hand = ledger.submit_hand

            def submit_hand(hand):
                answer = honest_hand(hand)
                if hand.hand_no == 2:
                    ledger._db.execute("UPDATE equity_samples SET equity_cents = equity_cents + 1"
                                       " WHERE trajectory_id = 'B' AND seq = 4")
                return answer

            ledger.submit_hand = submit_hand

    api = Api(spoil)
    found = built(tmp_path, [BUST, FOLD], plan(2), ONE, api=api)
    refused(found, "trial_mismatch", place)
    assert api.closed == len(api.opened) > 0


def test_the_trial_ledger_is_closed_and_nothing_else_is_opened(tmp_path):
    api = Api()
    assert built(tmp_path, [BUST, FOLD], plan(2), ONE, api=api).ok
    assert api.opened == [":memory:"] * 4 and api.closed == 4
    quiet = Api()
    refused(built(tmp_path, [BUST, FOLD], plan(3), ONE, api=quiet), "session_incomplete", "hand[3]")
    assert quiet.opened == []  # refused before any ledger was needed


def test_refusals_carry_no_cards_seeds_or_stored_text(tmp_path):
    for found in (built(tmp_path, [BUST, FOLD], plan(2), ((M - 279, 200), (400, 200))),
                  built(tmp_path, [BUST, FOLD], plan(3), ONE)):
        text = repr(found)
        assert "seed" not in text and "hole" not in text and "board" not in text and "{" not in text
    good = built(tmp_path, [BUST, FOLD], plan(2), ONE)
    for step in good.steps:
        assert not any(name in ("seed", "hole", "board", "deck", "actions") for name in step.__dict__)


# ------------------------------ first review: every posting and every detail


def after_second_hand(*statements, authorizer=None):
    """Tamper with the trial ledger's own rows once the last hand is booked."""
    def spoil(ledger):
        honest = ledger.submit_hand

        def submit_hand(hand):
            answer = honest(hand)
            if hand.hand_no == 2:
                for sql in statements:
                    assert ledger._db.execute(sql).rowcount == 1, sql
                if authorizer:
                    ledger._db.set_authorizer(authorizer)
            return answer

        ledger.submit_hand = submit_hand
    return spoil


STACK_BEFORE_199 = ("UPDATE events SET detail_json = replace(detail_json, '\"stack_before_cents\": 200',"
                    " '\"stack_before_cents\": 199') WHERE trajectory_id = 'B' AND seq = 4")
POSTING = "UPDATE postings SET {} WHERE trajectory_id = '{}' AND seq = {}"


@pytest.mark.parametrize("statements, place", [
    # B's rebuy a cent short, the balance rows left alone: equity and rake still add up
    ((POSTING.format("amount_cents = 199", "B", 3),), "journal[seat=1,seq=3].postings"),
    (("DELETE FROM postings WHERE trajectory_id = 'B' AND seq = 3",), "journal[seat=1,seq=3].postings"),
    ((POSTING.format("payer = 'TABLE', payee = 'BANK'", "B", 3),), "journal[seat=1,seq=3].postings"),
    # hand 2: A is paid a cent more and B pays a cent more, so the table's total is unchanged
    ((POSTING.format("amount_cents = amount_cents + 1", "A", 3),
      POSTING.format("amount_cents = amount_cents + 1", "B", 4)), "journal[seat=0,seq=3].postings"),
    ((POSTING.format("amount_cents = amount_cents + 1", "B", 4),), "journal[seat=1,seq=4].postings"),
    ((POSTING.format("amount_cents = 201", "A", 0),), "journal[seat=0,seq=0].postings"),
    ((POSTING.format("payee = 'OTHERS'", "A", 1),), "journal[seat=0,seq=1].postings"),
    ((STACK_BEFORE_199,), "journal[seat=1,seq=4].detail"),
    (("UPDATE events SET detail_json = '{\"x\": 1}' WHERE trajectory_id = 'B' AND seq = 3",),
     "journal[seat=1,seq=3].detail"),
    (("UPDATE events SET unit_index = 7 WHERE trajectory_id = 'A' AND seq = 3",), "journal[seat=0,seq=3]"),
])
def test_p1_a_trial_journal_wrong_in_one_line_is_located(tmp_path, statements, place):
    api = Api(after_second_hand(*statements))
    refused(built(tmp_path, [BUST, FOLD], plan(2), ONE, api=api), "trial_mismatch", place)
    assert api.closed == len(api.opened) == 4
    healthy = built(tmp_path, [BUST, FOLD], plan(2), ONE)  # the same source, an honest ledger
    assert healthy.ok and len(healthy.steps) == 8 and healthy.net_cents == (280, -300)


def test_p1_the_expected_journal_is_the_ledgers_own_in_full(tmp_path):
    found = built(tmp_path, [BUST, FOLD], plan(2), ONE)
    ledger = replayed(found.steps)
    rows = ledger.journal("B")
    assert [row[0] for row in rows] == [0, 1, 2, 3, 4]
    assert [row[6] for row in rows] == [
        (("SEED", "BANK", 400),), (("BANK", "TABLE", 200),), (("TABLE", "OTHERS", 200),),
        (("BANK", "TABLE", 200),), (("TABLE", "OTHERS", 100),)]
    assert rows[4][5]["stack_before_cents"] == 200 and rows[3][5] == {}
    ledger.close()


def deny_equity(action, table, *rest):
    return sqlite3.SQLITE_DENY if table == "equity_samples" else sqlite3.SQLITE_OK


@pytest.mark.parametrize("fault", ["denied", "not_json"])
def test_p2_a_trial_ledger_that_cannot_be_read_back(tmp_path, fault):
    if fault == "denied":
        spoil = after_second_hand(authorizer=deny_equity)
    else:
        spoil = after_second_hand("UPDATE events SET detail_json = '{' WHERE trajectory_id = 'B' AND seq = 4")
    path = str(tmp_path / "s.db")
    filled(path, "S", [BUST, FOLD])
    before = Path(path).read_bytes()
    store, api = HandStore(path), Api(spoil)
    for _ in range(2):
        found = rebuy_events(store, plan(2), ONE, api)
        refused(found, "trial_unverifiable", "trial")
        assert "equity_samples" not in repr(found) and "{" not in repr(found)
        assert not store._db.in_transaction
    assert api.opened == [":memory:"] * 2 and api.closed == 2
    # with the fault gone, the same source connection gives the eight steps again
    good = rebuy_events(store, plan(2), ONE, Api())
    assert good.ok and len(good.steps) == 8 and hand_seqs(good) == [(2, 2), (3, 4)]
    store.close()
    assert Path(path).read_bytes() == before
    assert good == built(tmp_path, [BUST, FOLD], plan(2), ONE)


# ------------------- second review: all the balance rows, kinds, absent detail

BALANCE = "UPDATE balances SET cents = {} WHERE trajectory_id = 'B' AND account = '{}'"
DETAIL = ("UPDATE events SET detail_json = replace(detail_json, '{}', '{}')"
          " WHERE trajectory_id = 'B' AND seq = 4 AND instr(detail_json, '{}')")


def test_the_healthy_balance_rows_are_the_four_accounts(tmp_path):
    ledger = replayed(built(tmp_path, [BUST, FOLD], plan(2), ONE).steps)
    assert ledger.balances("B") == {"SEED": -400, "BANK": 0, "TABLE": 100, "OTHERS": 300}
    assert ledger.balances("A") == {"SEED": -200, "BANK": 0, "TABLE": 480, "OTHERS": -280}
    ledger.close()


@pytest.mark.parametrize("statements", [
    (BALANCE.format(299, "OTHERS"),),  # one account a cent off: the seat no longer sums to zero
    (BALANCE.format(299, "OTHERS"), BALANCE.format(-399, "SEED")),  # two that cancel
    ("DELETE FROM balances WHERE trajectory_id = 'B' AND account = 'OTHERS'",),
    ("INSERT INTO balances VALUES ('B', 'EXTRA', 0)",),
    ("DELETE FROM balances WHERE trajectory_id = 'B' AND account = 'BANK'",),  # a missing row is not a zero
    ("DELETE FROM balances WHERE trajectory_id = 'B' AND account = 'TABLE'",),
    (BALANCE.format(1, "BANK"), BALANCE.format(99, "TABLE")),  # equity unchanged
])
def test_p1_balance_rows_that_are_not_what_the_postings_leave(tmp_path, statements):
    api = Api(after_second_hand(*statements))
    refused(built(tmp_path, [BUST, FOLD], plan(2), ONE, api=api), "trial_mismatch", "balances[seat=1]")
    assert api.closed == len(api.opened) == 4
    healthy = built(tmp_path, [BUST, FOLD], plan(2), ONE)
    assert healthy.ok and len(healthy.steps) == 8


@pytest.mark.parametrize("old, new", [
    ('"seat": 1', '"seat": true'),
    ('"stack_before_cents": 200', '"stack_before_cents": 200.0'),
    ('"rake_info_cents": 0', '"rake_info_cents": false'),
    ('"hand_no": 2', '"hand_no": "2"'),
])
def test_p2_detail_of_another_kind_is_not_the_same_detail(tmp_path, old, new):
    api = Api(after_second_hand(DETAIL.format(old, new, old)))
    refused(built(tmp_path, [BUST, FOLD], plan(2), ONE, api=api),
            "trial_mismatch", "journal[seat=1,seq=4].detail")
    assert api.closed == len(api.opened) == 4


def ignore_detail(action, table, column, *rest):
    if action == sqlite3.SQLITE_READ and (table, column) == ("events", "detail_json"):
        return sqlite3.SQLITE_IGNORE
    return sqlite3.SQLITE_OK


@pytest.mark.parametrize("fault", ["detail_ignored", "detail_blob", "detail_null_text"])
def test_p2_stored_detail_that_cannot_be_read_back(tmp_path, fault):
    if fault == "detail_ignored":
        spoil = after_second_hand(authorizer=ignore_detail)
    elif fault == "detail_blob":
        spoil = after_second_hand("UPDATE events SET detail_json = X'FF' WHERE trajectory_id = 'B' AND seq = 4")
    else:
        spoil = after_second_hand("UPDATE events SET detail_json = 'null' WHERE trajectory_id = 'B' AND seq = 4")
    path = str(tmp_path / "s.db")
    filled(path, "S", [BUST, FOLD])
    before = Path(path).read_bytes()
    store, api = HandStore(path), Api(spoil)
    for _ in range(2):
        found = rebuy_events(store, plan(2), ONE, api)
        if fault == "detail_null_text":  # readable, and not the detail: a difference, with its place
            refused(found, "trial_mismatch", "journal[seat=1,seq=4].detail")
        else:
            refused(found, "trial_unverifiable", "trial")
        assert "detail_json" not in repr(found) and "xff" not in repr(found).lower()
        assert not store._db.in_transaction
    assert api.opened == [":memory:"] * 2 and api.closed == 2
    good = rebuy_events(store, plan(2), ONE, Api())  # the same source connection, an honest ledger
    assert good.ok and len(good.steps) == 8 and hand_seqs(good) == [(2, 2), (3, 4)]
    store.close()
    assert Path(path).read_bytes() == before
    assert good == built(tmp_path, [BUST, FOLD], plan(2), ONE)


def test_p2_errors_of_this_modules_own_making_are_not_hidden(tmp_path):
    path = str(tmp_path / "s.db")
    filled(path, "S", [BUST, FOLD])
    store = HandStore(path)

    class Broken(Api):
        def CashLedger(self, path):
            raise RuntimeError("no ledger today")

    with pytest.raises(RuntimeError):
        rebuy_events(store, plan(2), ONE, Broken())
    store.close()
