"""D02-01B acceptance tests for the offline cash-game ledger.

Synthetic hands and temporary databases only. Expected values are literals
from the written acceptance tables in issue #1 (C-A to C-D, R1 to R6, the
last-hand mispayment case, amounts as revised in comment 7927358466); none is
derived from the code under test. Amounts are integer cents, 100 per unit.
Small configuration: 5 planned hands, big blind 2, full buy-in 200.
"""

import sqlite3
import threading
from fractions import Fraction

import pytest

from database.cash_ledger import (
    BANK,
    OTHERS,
    SEED,
    TABLE,
    CashLedger,
    Event,
    IncompatibleLedger,
    Posting,
    SeatResult,
    TableHand,
    TableSpec,
    bb_per_100,
    buyin_event,
    cents_to_units,
    close_event,
    effective_pots,
    open_event,
    rake_by_layer,
    stop_event,
    topup_event,
)

T = "cash/seat2"
T4 = "cash/seat4"
PLANNED, BB, BUYIN = 5, 200, 20000
HALF = Fraction(1, 2)


def table_id(t):
    return f"tbl/{t}"


def solo(seq, k, before, net, t=T, seat=2, table=None, opp=9, idle=()):
    """A zero-rake hand between one tracked seat and the untracked seat `opp`;
    seats in `idle` sit the hand out with a row of their own."""
    lost, gained = max(-net, 0), max(net, 0)
    stake = lost + gained
    rows = [SeatResult(seat, before, stake, 0, 2 * gained, before + net, t, seq),
            SeatResult(opp, 100000, stake, 0, 2 * lost, 100000 - net)]
    rows += [SeatResult(i, 50000, 0, 0, 0, 50000) for i in idle]
    expected = [(seat, before + net), (opp, 100000 - net)] + [(i, 50000) for i in idle]
    return TableHand(table or table_id(t), k, tuple(rows), True, 0, tuple(expected))


def solo_table(t, seat=2):
    return TableSpec(table_id(t), ((seat, t), (9, None)))


def ca():
    """C-A up to the point where the table stack is gone. Start 399."""
    return [
        open_event(T, 39900, PLANNED, BB, BUYIN),
        buyin_event(T, 1, 1, 20000, 19900, 20000),
        solo(2, 1, 20000, -16300),
        solo(3, 2, 3700, -3700),
    ]


def cb(start=40000):
    """C-B, uninterrupted. Start 400: lose 163 and 37, rebuy, then +50, 0, 0."""
    return [
        open_event(T, start, PLANNED, BB, BUYIN),
        buyin_event(T, 1, 1, 20000, start - 20000, 20000),
        solo(2, 1, 20000, -16300),
        solo(3, 2, 3700, -3700),
        buyin_event(T, 4, 3, 20000, 0, 20000),
        solo(5, 3, 20000, 5000),
        solo(6, 4, 25000, 0),
        solo(7, 5, 25000, 0),
        close_event(T, 8, 6, 25000, 25000, 25000),
    ]


def hand_detail(hand_no, before, contributed, won, after):
    return {
        "table_id": "tbl/cash/seat2", "hand_no": hand_no, "seat": 2, "stack_before_cents": before,
        "contributed_cents": contributed, "refunded_uncalled_cents": 0,
        "won_net_of_rake_cents": won, "stack_after_cents": after, "rake_info_cents": 0,
    }


# C-B written out by hand: (seq, unit, type, bank_after, table_after, detail, postings)
CB_JOURNAL = [
    (0, 0, "OPEN", 40000, 0, {}, ((SEED, BANK, 40000),)),
    (1, 1, "BUYIN", 20000, 20000, {}, ((BANK, TABLE, 20000),)),
    (2, 1, "HAND_RESULT", 20000, 3700,
     hand_detail(1, 20000, 16300, 0, 3700), ((TABLE, OTHERS, 16300),)),
    (3, 2, "HAND_RESULT", 20000, 0,
     hand_detail(2, 3700, 3700, 0, 0), ((TABLE, OTHERS, 3700),)),
    (4, 3, "BUYIN", 0, 20000, {}, ((BANK, TABLE, 20000),)),
    (5, 3, "HAND_RESULT", 0, 25000,
     hand_detail(3, 20000, 5000, 10000, 25000), ((OTHERS, TABLE, 5000),)),
    (6, 4, "HAND_RESULT", 0, 25000, hand_detail(4, 25000, 0, 0, 25000), ()),
    (7, 5, "HAND_RESULT", 0, 25000, hand_detail(5, 25000, 0, 0, 25000), ()),
    (8, 6, "CLOSE", 25000, 0, {"engine_stack_cents": 25000}, ((TABLE, BANK, 25000),)),
]
CB_BALANCES = {SEED: -40000, BANK: 25000, TABLE: 0, OTHERS: 15000}


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "cash.sqlite")


@pytest.fixture
def led(path):
    ledger = CashLedger(path)
    yield ledger
    ledger.close()


def send(ledger, item):
    if isinstance(item, TableSpec):
        return ledger.register_table(item)
    if isinstance(item, TableHand):
        return ledger.submit_hand(item)
    if item.type == "OPEN":
        # the one-on-one table used by most cases; a no-op when the test has
        # already seated this trajectory at a table of its own
        ledger.register_table(solo_table(item.trajectory_id))
    return ledger.submit(item)


def feed(ledger, items):
    for item in items:
        r = send(ledger, item)
        assert (r.status, r.code) == ("accepted", "accepted"), (item, r)


def snap(ledger, *ts):
    """Everything a rejected input must leave untouched."""
    return [(ledger.journal(t), ledger.balances(t), ledger.audit(t), ledger.summary(t))
            for t in ts or (T,)]


def state(ledger, t=T):
    """(events, audit rows, bank cents, table cents, max drawdown)."""
    s = ledger.summary(t)
    return s.event_count, s.audit_count, s.bank_cents, s.table_cents, s.max_drawdown


def rejected(ledger, item, code, *ts):
    before = snap(ledger, *ts)
    r = send(ledger, item)
    assert (r.status, r.code) == ("rejected", code)
    assert snap(ledger, *ts) == before


def duplicate(ledger, item, *ts):
    before = snap(ledger, *ts)
    r = send(ledger, item)
    assert (r.status, r.code) == ("duplicate_ignored", "duplicate_ignored")
    assert snap(ledger, *ts) == before


def fault(ledger, item, code, *ts):
    """A fault adds audit rows and flags only: events, postings, balances stay."""
    ts = ts or (T,)
    before = [(ledger.journal(t), ledger.balances(t)) for t in ts]
    r = send(ledger, item)
    assert (r.status, r.code) == ("fault", code)
    assert [(ledger.journal(t), ledger.balances(t)) for t in ts] == before


def flags(ledger, t=T):
    s = ledger.summary(t)
    return s.status, s.suspended, s.fault


# ------------------------------------------------------------ C-A / C-B


def test_ca_keeps_playing_with_chips_and_stops_only_when_it_cannot_rebuy(led):
    e = ca()
    feed(led, e[:3])
    assert state(led)[2:4] == (19900, 3700)
    # 37 on the table, 199 off it: neither a stop nor a top-up nor a buy-in
    rejected(led, stop_event(T, 3, 2, 19900, 3700), "premature_stop")
    rejected(led, topup_event(T, 3, 2, 16300, 3600, 20000), "topup_disabled")
    rejected(led, buyin_event(T, 3, 2, 20000, -100, 23700), "buyin_with_chips")
    feed(led, e[3:])
    assert state(led)[2:4] == (19900, 0)
    rejected(led, buyin_event(T, 4, 3, 19900, 0, 19900), "short_buyin")
    rejected(led, buyin_event(T, 4, 3, 20000, -100, 20000), "insufficient_bankroll")
    rejected(led, solo(4, 3, 0, 0), "no_chips")
    feed(led, [stop_event(T, 4, 3, 19900, 0)])
    rejected(led, solo(5, 3, 0, 0), "after_stop")
    rejected(led, buyin_event(T, 5, 3, 20000, -100, 20000), "after_stop")

    s = led.summary(T)
    assert (s.status, s.suspended, s.fault) == ("stopped", False, False)
    assert (s.event_count, s.planned_hands, s.hands_played) == (5, 5, 2)
    assert s.completion == Fraction(2, 5)
    assert (s.bank_cents, s.table_cents, s.equity_cents, s.net_cents) == (19900, 0, 19900, -20000)
    assert s.bb_per_100_planned == Fraction(-2000)
    assert s.bb_per_100_played == Fraction(-5000)
    assert cents_to_units(s.net_cents) == Fraction(-200)
    assert s.max_drawdown == Fraction(20000, 39900)


def test_cb_must_rebuy_at_exactly_200_and_finishes(led):
    e = cb()
    feed(led, e[:4])
    assert state(led)[2:4] == (20000, 0)
    rejected(led, stop_event(T, 4, 3, 20000, 0), "can_rebuy")
    rejected(led, close_event(T, 4, 6, 0, 20000, 0), "premature_close")
    feed(led, e[4:])

    assert led.journal(T) == CB_JOURNAL
    assert led.balances(T) == CB_BALANCES
    s = led.summary(T)
    assert (s.status, s.suspended, s.fault) == ("completed", False, False)
    assert (s.event_count, s.audit_count, s.hands_played) == (9, 0, 5)
    assert s.completion == Fraction(1)
    assert (s.bank_cents, s.table_cents, s.equity_cents, s.net_cents) == (25000, 0, 25000, -15000)
    assert s.bb_per_100_planned == Fraction(-1500)
    assert s.bb_per_100_played == Fraction(-1500)
    assert s.max_drawdown == HALF  # 400 -> 200
    rejected(led, solo(9, 6, 0, 0), "after_close")


def test_leaving_the_table_is_not_income(led):
    feed(led, cb()[:8])
    before = led.summary(T)
    assert (before.bank_cents, before.table_cents, before.equity_cents) == (0, 25000, 25000)
    feed(led, cb()[8:])
    after = led.summary(T)
    assert (after.bank_cents, after.table_cents, after.equity_cents) == (25000, 0, 25000)
    assert before.net_cents == after.net_cents == -15000


def test_busting_on_the_last_planned_hand_still_completes(led):
    feed(led, [
        open_event(T, 39900, 2, BB, BUYIN),
        buyin_event(T, 1, 1, 20000, 19900, 20000),
        solo(2, 1, 20000, -16300),
        solo(3, 2, 3700, -3700),
    ])
    rejected(led, stop_event(T, 4, 3, 19900, 0), "nothing_left_to_play")
    rejected(led, buyin_event(T, 4, 3, 20000, -100, 20000), "nothing_left_to_play")
    feed(led, [close_event(T, 4, 3, 0, 19900, 0)])
    s = led.summary(T)
    assert (s.status, s.hands_played, s.completion, s.equity_cents) == ("completed", 2, Fraction(1), 19900)
    assert s.bb_per_100_planned == Fraction(-5000)


# ------------------------------------------------------------------ C-C


def test_cc_topup_transfer_is_not_income(led):
    t = T
    feed(led, [
        TableSpec("cc", ((2, t), (8, None), (9, None))),
        open_event(t, 500000, PLANNED, BB, BUYIN, allow_topup=True),
        buyin_event(t, 1, 1, 20000, 480000, 20000),
        solo(2, 1, 20000, -15000, table="cc", idle=(8,)),
        topup_event(t, 3, 2, 15000, 465000, 20000),
        # +300: three seats put in 150 each, the tracked seat takes the 450 pot
        TableHand("cc", 2, (
            SeatResult(2, 20000, 15000, 0, 45000, 50000, t, 4),
            SeatResult(8, 90000, 15000, 0, 0, 75000),
            SeatResult(9, 90000, 15000, 0, 0, 75000),
        ), True, 0, ((2, 50000), (8, 75000), (9, 75000))),
    ])
    s = led.summary(t)
    assert (s.bank_cents, s.table_cents, s.equity_cents, s.net_cents) == (465000, 50000, 515000, 15000)
    rejected(led, topup_event(t, 5, 3, 1, 464999, 50001), "topup_above_buyin")
    feed(led, [
        solo(5, 3, 50000, 0, table="cc", idle=(8,)), solo(6, 4, 50000, 0, table="cc", idle=(8,)),
        solo(7, 5, 50000, 0, table="cc", idle=(8,)),
        close_event(t, 8, 6, 50000, 515000, 50000),
    ])
    s = led.summary(t)
    # not +300 (top-up counted as income) and not +650 (chips carried off counted)
    assert (s.bank_cents, s.table_cents, s.net_cents) == (515000, 0, 15000)
    assert cents_to_units(s.net_cents) == Fraction(150)
    assert s.bb_per_100_planned == Fraction(1500)
    assert led.balances(t) == {SEED: -500000, BANK: 515000, TABLE: 0, OTHERS: -15000}


# ------------------------------------------------------------------ C-D


def cd_hand(mine_won=12400, mine_after=26400, rake=600, saw_flop=True, expected_mine=26400):
    """Three seats put in 120, 60, 10; the 10 folded; seat 1 wins alone."""
    return TableHand(
        "cd", 1, (
            SeatResult(1, 20000, 12000, 6000, mine_won, mine_after, T, 2),
            SeatResult(2, 50000, 6000, 0, 0, 44000),
            SeatResult(3, 30000, 1000, 0, 0, 29000),
        ), saw_flop, rake, ((1, expected_mine), (2, 44000), (3, 29000)), 500, 600,
    )


def cd_ready(led):
    feed(led, [
        TableSpec("cd", ((1, T), (2, None), (3, None)), 500, 600),
        open_event(T, 500000, PLANNED, BB, BUYIN),
        buyin_event(T, 1, 1, 20000, 480000, 20000),
    ])


def test_cd_uncalled_refund_and_rake_count_once(led):
    cd_ready(led)
    feed(led, [cd_hand()])
    s = led.summary(T)
    assert (s.table_cents, s.net_cents) == (26400, 6400)  # 200 - 120 + 60 + 124 = 264
    assert led.journal(T)[2][6] == ((OTHERS, TABLE, 6400),)  # one posting, no rake line
    assert led.journal(T)[2][5]["rake_info_cents"] == 600


def test_cd_wrong_settlements_are_refused(led):
    cd_ready(led)
    rejected(led, cd_hand(mine_after=32400), "stack_arithmetic")  # refund booked twice
    rejected(led, cd_hand(mine_after=25800), "stack_arithmetic")  # rake taken twice
    refund_missing = TableHand(
        "cd", 1, (
            SeatResult(1, 20000, 12000, 0, 18400, 26400, T, 2),
            SeatResult(2, 50000, 6000, 0, 0, 44000),
            SeatResult(3, 30000, 1000, 0, 0, 29000),
        ), True, 600, ((1, 26400), (2, 44000), (3, 29000)), 500, 600,
    )
    rejected(led, refund_missing, "refund_mismatch")
    rejected(led, cd_hand(rake=650), "rake_mismatch")  # the cap is 6 units
    # rake taken twice with consistent seat arithmetic: 6 units leave the table
    fault(led, cd_hand(mine_won=11800, mine_after=25800, expected_mine=25800), "table_imbalance")
    assert flags(led) == ("open", True, True)
    assert state(led) == (2, 1, 480000, 20000, Fraction(0))


def test_no_flop_no_rake(led):
    cd_ready(led)
    rejected(led, cd_hand(saw_flop=False), "rake_mismatch")
    feed(led, [cd_hand(mine_won=13000, mine_after=27000, rake=0, saw_flop=False, expected_mine=27000)])
    assert led.summary(T).table_cents == 27000


def test_rake_is_rounded_once_per_hand_under_a_shared_cap():
    assert effective_pots([12000, 6000, 1000]) == ([6000, 0, 0], [3000, 10000])
    assert sum(rake_by_layer([3000, 10000], True, 500, 600)) == 600  # 5% of 130 capped at 6
    assert effective_pots([203, 209, 209]) == ([0, 0, 0], [609, 12])
    assert rake_by_layer([609, 12], True, 500, 600) == [30, 1]  # per-pot flooring gives 30, 0
    assert rake_by_layer([609, 12], False, 500, 600) == [0, 0]
    assert effective_pots([5300, 100, 5300, 0, 0, 0]) == ([0] * 6, [300, 10400])
    assert sum(rake_by_layer([300, 10400], True, 500, 600)) == 535  # 5.35 units
    assert effective_pots([12000, 7000]) == ([5000, 0], [14000])  # one caller of 70: refund 50
    assert rake_by_layer([30000], True, 500, 600) == [600]


def test_units_and_big_blinds_are_exact():
    assert bb_per_100(-15000, 200, 5) == Fraction(-1500)
    assert bb_per_100(1, 200, 3) == Fraction(1, 6)
    assert cents_to_units(1) == Fraction(1, 100)
    with pytest.raises(ValueError):
        bb_per_100(1, 200, 0)
    with pytest.raises(ValueError):
        bb_per_100(1.5, 200, 5)


# ------------------------------------------- last hand paid to another seat


MAIN = TableSpec("main", ((2, T), (4, T4), (5, None)), rake_by_hand=((5, 500, 600),))


def main_hand(k, seq2, seq4, rows):
    """rows: (before, contributed, won, after) for seats 2, 4, 5."""
    r2, r4, r5 = rows
    return TableHand("main", k, (
        SeatResult(2, r2[0], r2[1], 0, r2[2], r2[3], T, seq2),
        SeatResult(4, r4[0], r4[1], 0, r4[2], r4[3], T4, seq4),
        SeatResult(5, r5[0], r5[1], 0, r5[2], r5[3]),
    ), True, 0, ((2, r2[3]), (4, r4[3]), (5, r5[3])))


def last_hand_table(ledger):
    """C-B variant with hands 3 and 4 flat for seat 2, at a table where seat 4
    is tracked too. Seat 2: 400 -> lose 163, 37, rebuy, 0, 0. Seat 4: start 600,
    buy in 200, win 37 and 63, so it holds 300 before hand 5."""
    feed(ledger, [
        MAIN,
        open_event(T, 40000, PLANNED, BB, BUYIN),
        buyin_event(T, 1, 1, 20000, 20000, 20000),
        open_event(T4, 60000, PLANNED, BB, BUYIN),
        buyin_event(T4, 1, 1, 20000, 40000, 20000),
        main_hand(1, 2, 2, ((20000, 16300, 0, 3700), (20000, 0, 0, 20000), (50000, 16300, 32600, 66300))),
        main_hand(2, 3, 3, ((3700, 3700, 0, 0), (20000, 3700, 7400, 23700), (50000, 0, 0, 50000))),
        buyin_event(T, 4, 3, 20000, 0, 20000),
        main_hand(3, 5, 4, ((20000, 0, 0, 20000), (23700, 6300, 12600, 30000), (50000, 6300, 0, 43700))),
        main_hand(4, 6, 5, ((20000, 0, 0, 20000), (30000, 0, 0, 30000), (18000, 0, 0, 18000))),
    ])


RIGHT = ((2, 24865), (4, 29900), (5, 12700))  # 248.65, 299, 127
WRONG = ((2, 20000), (4, 34765), (5, 12700))  # 200, 347.65, 127


def last_hand(paid_right, expected):
    """Button seat 3; seats 2, 4, 5 put in 53, 1, 53; seat 2 wins; rake 5.35."""
    won2, won4 = (10165, 0) if paid_right else (5300, 4865)
    after = dict(RIGHT if paid_right else WRONG)
    return TableHand(
        "main", 5, (
            SeatResult(2, 20000, 5300, 0, won2, after[2], T, 7),
            SeatResult(4, 30000, 100, 0, won4, after[4], T4, 6),
            SeatResult(5, 18000, 5300, 0, 0, after[5]),
        ), True, 535, expected, 500, 600,
    )


def test_both_vectors_conserve_the_table_total():
    for vector in (RIGHT, WRONG):
        assert sum(v for _, v in vector) + 535 == 68000 == 20000 + 30000 + 18000
    assert [w - r for (_, w), (_, r) in zip(WRONG, RIGHT)] == [-4865, 4865, 0]


def test_last_hand_paid_right_books_both_seats(led):
    last_hand_table(led)
    feed(led, [last_hand(True, RIGHT)])
    assert state(led, T) == (8, 0, 0, 24865, HALF)
    assert state(led, T4) == (7, 0, 40000, 29900, Fraction(100, 70000))


def test_last_hand_paid_to_another_seat_is_caught_seat_by_seat(path):
    led = CashLedger(path)
    last_hand_table(led)
    fault(led, last_hand(False, RIGHT), "seat_mismatch", T, T4)
    for _ in range(2):  # now, and after closing and reopening the file
        assert state(led, T) == (7, 1, 0, 20000, HALF)
        assert state(led, T4) == (6, 1, 40000, 30000, Fraction(0))
        assert flags(led, T) == flags(led, T4) == ("open", True, True)
        assert led.audit(T) == [("seat_mismatch", 5, "HAND_RESULT", 7)]
        assert led.audit(T4) == [("seat_mismatch", 5, "HAND_RESULT", 6)]
        assert led.summary(T).hands_played == 4
        led.close()
        led = CashLedger(path)
    # suspended: not even the correct hand is booked now, and no audit row is added
    rejected(led, last_hand(True, RIGHT), "suspended", T, T4)
    rejected(led, close_event(T, 7, 6, 20000, 20000, 20000), "suspended")
    led.close()


def test_close_catches_a_wrong_last_hand_that_slipped_through(path):
    led = CashLedger(path)
    last_hand_table(led)
    # planted error: the "independent" expectation shares the settlement bug
    feed(led, [last_hand(False, WRONG)])
    assert state(led, T) == (8, 0, 0, 20000, HALF)
    # the engine reports 248.65 for the seat; the ledger holds 200
    fault(led, close_event(T, 8, 6, 20000, 20000, 24865), "close_mismatch")
    led.close()
    led = CashLedger(path)
    assert state(led, T) == (8, 1, 0, 20000, HALF)
    assert flags(led, T) == ("open", True, True)
    assert led.audit(T) == [("close_mismatch", 6, "CLOSE", 8)]
    rejected(led, close_event(T, 8, 6, 20000, 20000, 20000), "suspended")
    led.close()


def test_close_needs_the_engine_stack(led):
    feed(led, cb()[:8])
    no_report = Event(T, 8, 6, "CLOSE", 25000, 0, (Posting(TABLE, BANK, 25000),))
    rejected(led, no_report, "engine_stack_missing")
    rejected(led, close_event(T, 8, 6, 24000, 24000, 25000), "bad_posting")
    feed(led, cb()[8:])


def ca_hand2(paid_right, expected):
    """C-A hand 2: seat 2 loses its last 37 to seat 5. The wrong version
    charges seat 4 instead and hands seat 2 its money back."""
    if paid_right:
        seats = (SeatResult(2, 3700, 3700, 0, 0, 0, T, 3),
                 SeatResult(4, 50000, 0, 0, 0, 50000),
                 SeatResult(5, 50000, 3700, 0, 7400, 53700))
    else:
        seats = (SeatResult(2, 3700, 3700, 0, 3700, 3700, T, 3),
                 SeatResult(4, 50000, 3700, 0, 0, 46300),
                 SeatResult(5, 50000, 3700, 0, 7400, 53700))
    return TableHand("ca3", 2, seats, True, 0, expected)


def ca3_start(ledger):
    """C-A through hand 1 at a three-seat table: seat 2 lost 163 to seat 5."""
    feed(ledger, [TableSpec("ca3", ((2, T), (4, None), (5, None)))] + ca()[:2]
         + [solo(2, 1, 20000, -16300, table="ca3", opp=5, idle=(4,))])


CA_RIGHT = ((2, 0), (4, 50000), (5, 53700))
CA_WRONG = ((2, 3700), (4, 46300), (5, 53700))


def test_stop_path_checks_seats_before_the_hand_is_booked(led):
    ca3_start(led)
    assert sum(v for _, v in CA_RIGHT) == sum(v for _, v in CA_WRONG) == 103700
    fault(led, ca_hand2(False, CA_RIGHT), "seat_mismatch")
    assert state(led) == (3, 1, 19900, 3700, Fraction(16300, 39900))  # 163/399
    assert flags(led) == ("open", True, True)


def test_stop_catches_a_wrong_last_hand_that_slipped_through(path):
    led = CashLedger(path)
    ca3_start(led)
    feed(led, [ca_hand2(False, CA_WRONG)])  # planted error
    assert state(led) == (4, 0, 19900, 3700, Fraction(16300, 39900))
    # the engine says the seat is empty and asks to stop; the ledger holds 37.
    # Neither "keep playing on the ledger" nor "stop on the engine's word".
    fault(led, stop_event(T, 4, 3, 19900, 0), "stop_mismatch")
    led.close()
    led = CashLedger(path)
    assert state(led) == (4, 1, 19900, 3700, Fraction(16300, 39900))
    assert flags(led) == ("open", True, True)
    rejected(led, solo(4, 3, 3700, 0, table="ca3", opp=5, idle=(4,)), "suspended")
    led.close()


def test_payment_to_another_table_breaks_the_table_sum(led):
    feed(led, [TableSpec(table_id(T), ((2, T), (9, None)), rake_by_hand=((3, 500, 600),))])
    feed(led, cb()[:5])
    # seat 2 should win 100.70 of a 106 pot (rake 5.30); its winnings went elsewhere
    hand = TableHand(
        table_id(T), 3, (
            SeatResult(2, 20000, 5300, 0, 5300, 20000, T, 5),
            SeatResult(9, 18000, 5300, 0, 0, 12700),
        ), True, 530, ((2, 24770), (9, 12700)), 500, 600,
    )
    fault(led, hand, "table_imbalance")  # 0 - 53 + 5.30 = -47.70
    assert state(led) == (5, 1, 0, 20000, HALF)
    assert flags(led) == ("open", True, True)


# ----------------------------------------------------------------- R1-R6


class Crash(Exception):
    pass


def boom(_subject):
    raise Crash


def test_r1_resend_is_ignored_before_and_after_close(path):
    e = cb()
    led = CashLedger(path)
    feed(led, e[:6])
    duplicate(led, e[5])
    assert state(led)[2:4] == (0, 25000)
    # the same hand under another sequence number and with seats listed in reverse
    again = solo(77, 3, 20000, 5000)
    again = TableHand(again.table_id, 3, again.seats[::-1], True, 0, again.expected_after_cents[::-1])
    duplicate(led, again)
    feed(led, e[6:])
    led.close()
    led = CashLedger(path)
    for item in e:
        duplicate(led, item)
    duplicate(led, again)
    assert state(led) == (9, 0, 25000, 0, HALF)
    assert led.journal(T) == CB_JOURNAL
    led.close()


def test_r2_changed_net_under_the_same_key_suspends_for_good(path):
    e = cb()
    led = CashLedger(path)
    feed(led, e[:6])
    changed = solo(5, 3, 20000, 6000)  # +60 instead of +50
    fault(led, changed, "hand_conflict")
    for seq in (5, 99, 100):  # the same fault again is still one fault
        fault(led, solo(seq, 3, 20000, 6000), "hand_conflict")
        led.close()
        led = CashLedger(path)
        assert state(led) == (6, 1, 0, 25000, HALF)
        assert flags(led) == ("open", True, True)
    assert led.audit(T) == [("hand_conflict", 3, "HAND_RESULT", 5)]
    rejected(led, e[6], "suspended")
    duplicate(led, e[5])
    fault(led, solo(5, 3, 20000, 7000), "hand_conflict")  # a different change: second fault
    assert led.summary(T).audit_count == 2
    led.close()


def test_r2_account_event_conflicts(led):
    e = cb()
    feed(led, e[:5])
    fault(led, buyin_event(T, 4, 3, 20000, 0, 20001), "key_conflict")  # declared balance only
    assert state(led) == (5, 1, 0, 20000, HALF)
    assert flags(led) == ("open", True, True)


def test_conflict_after_close_keeps_the_finished_record(path):
    led = CashLedger(path)
    feed(led, cb())
    fault(led, solo(5, 3, 20000, 6000), "hand_conflict")
    led.close()
    led = CashLedger(path)
    assert flags(led) == ("completed", False, True)
    assert state(led) == (9, 1, 25000, 0, HALF)
    assert led.journal(T) == CB_JOURNAL
    led.close()


def test_r3_rebuy_interrupted_before_commit_rolls_back(path):
    e = cb()
    led = CashLedger(path)
    feed(led, e[:4])
    before = snap(led)
    led.before_commit = boom
    with pytest.raises(Crash):
        led.submit(e[4])
    led.close()

    led = CashLedger(path)
    assert snap(led) == before
    assert state(led) == (4, 0, 20000, 0, HALF)
    feed(led, e[4:])
    assert led.journal(T) == CB_JOURNAL
    assert led.balances(T) == CB_BALANCES
    led.close()


def test_r4_rebuy_committed_but_unacknowledged_is_not_booked_twice(path):
    e = cb()
    led = CashLedger(path)
    feed(led, e[:4])
    led.after_commit = boom
    with pytest.raises(Crash):
        led.submit(e[4])
    led.close()

    led = CashLedger(path)
    assert state(led) == (5, 0, 0, 20000, HALF)
    duplicate(led, e[4])
    feed(led, e[5:])
    assert led.journal(T) == CB_JOURNAL
    assert led.balances(T) == CB_BALANCES
    led.close()


def test_r5_a_hand_that_fails_part_way_leaves_nothing(path):
    led = CashLedger(path)
    last_hand_table(led)
    before = snap(led, T, T4)
    booked = []

    def fail_after_first_seat(seat):
        booked.append(seat.seat)
        raise Crash

    led.after_seat_booked = fail_after_first_seat
    with pytest.raises(Crash):
        led.submit_hand(last_hand(True, RIGHT))
    assert booked == [2]  # seat 2 was written, seat 4 was not, then the failure
    led.close()

    led = CashLedger(path)
    assert snap(led, T, T4) == before
    assert state(led, T) == (7, 0, 0, 20000, HALF)
    assert led.summary(T).hands_played == 4
    feed(led, [last_hand(True, RIGHT)])
    duplicate(led, last_hand(True, RIGHT), T, T4)
    assert state(led, T) == (8, 0, 0, 24865, HALF)
    assert state(led, T4) == (7, 0, 40000, 29900, Fraction(100, 70000))
    led.close()


def test_r5_hand_commit_crash_points(path):
    e = cb()
    led = CashLedger(path)
    feed(led, e[:5])
    led.before_commit = boom
    with pytest.raises(Crash):
        led.submit_hand(e[5])
    led.close()
    led = CashLedger(path)
    assert state(led) == (5, 0, 0, 20000, HALF)  # buy-in kept, hand gone
    led.after_commit = boom
    with pytest.raises(Crash):
        led.submit_hand(e[5])
    led.close()
    led = CashLedger(path)
    duplicate(led, e[5])
    feed(led, e[6:])
    assert led.journal(T) == CB_JOURNAL
    led.close()


def test_r6_rebuild_from_the_same_events_in_an_empty_file(tmp_path):
    first = CashLedger(str(tmp_path / "a.sqlite"))
    feed(first, cb())
    second = CashLedger(str(tmp_path / "b.sqlite"))
    feed(second, cb())
    for led in (first, second):
        assert led.journal(T) == CB_JOURNAL
        assert led.balances(T) == CB_BALANCES
        s = led.summary(T)
        assert (s.bank_cents, s.table_cents, s.bb_per_100_planned, s.max_drawdown) == (
            25000, 0, Fraction(-1500), HALF)
    hashes = [
        led._db.execute("SELECT seq, content_hash FROM events ORDER BY seq").fetchall()
        for led in (first, second)
    ]
    assert hashes[0] == hashes[1] and len(hashes[0]) == 9
    first.close()
    second.close()


# ---------------------------------------------------- sequence, isolation


def test_sequence_rules(path):
    e = cb()
    led = CashLedger(path)
    feed(led, e[:5])
    rejected(led, solo(6, 3, 20000, 5000), "out_of_order")
    fault(led, solo(2, 3, 20000, 5000), "seq_conflict")  # seq 2 is hand 1
    led.close()
    led = CashLedger(path)
    assert led.audit(T) == [("seq_conflict", 3, "HAND_RESULT", 2)]
    assert state(led) == (5, 1, 0, 20000, HALF)
    assert flags(led) == ("open", True, True)
    led.close()


def test_suspension_does_not_leak_into_other_trajectories(path):
    a, b = "cash/a", "cash/b"

    def run(t):
        return [
            open_event(t, 40000, PLANNED, BB, BUYIN),
            buyin_event(t, 1, 1, 20000, 20000, 20000),
            solo(2, 1, 20000, -16300, t=t),
            solo(3, 2, 3700, 1000, t=t),
        ]

    led = CashLedger(path)
    feed(led, run(a))
    feed(led, run(b)[:3])
    fault(led, solo(3, 2, 3700, 2000, t=a), "hand_conflict", a)
    led.close()
    led = CashLedger(path)
    rejected(led, solo(4, 3, 4700, 0, t=a), "suspended", a)
    feed(led, run(b)[3:] + [solo(4, 3, 4700, 0, t=b)])
    assert flags(led, a) == ("open", True, True)
    assert flags(led, b) == ("open", False, False)
    assert state(led, a)[:4] == (4, 1, 20000, 4700)
    assert state(led, b)[:4] == (5, 0, 20000, 4700)
    led.close()


def test_other_rejections_leave_no_trace(led):
    e = cb()
    assert send(led, e[1]).code == "unknown_trajectory"
    assert send(led, e[2]).code == "unknown_table"
    feed(led, [solo_table(T)])
    assert send(led, e[2]).code == "unknown_trajectory"
    feed(led, e[:2])
    rejected(led, solo(2, 1, 19000, -1000), "stack_mismatch")
    rejected(led, solo(2, 2, 20000, -1000), "bad_unit_index")
    too_much = TableHand(  # 221 from a 200 stack
        table_id(T), 1, (SeatResult(2, 20000, 22100, 0, 2100, 0, T, 2),
                 SeatResult(9, 100000, 22100, 0, 42100, 120000)),
        True, 0, ((2, 0), (9, 120000)))
    rejected(led, too_much, "over_contribution")
    for bad in (None, False, 0.0, "", 1.5):
        broken = SeatResult(2, 20000, 1000, 0, bad, 19000, T, 2)
        other = SeatResult(9, 100000, 1000, 0, 2000, 101000)
        hand = TableHand(table_id(T), 1, (broken, other), True, 0, ((2, 19000), (9, 101000)))
        rejected(led, hand, "bad_amount")
    negative = TableHand(
        table_id(T), 1, (SeatResult(2, 20000, -1000, 0, 0, 21000, T, 2),
                SeatResult(9, 100000, 1000, 0, 0, 99000)),
        True, 0, ((2, 21000), (9, 99000)))
    rejected(led, negative, "bad_amount")
    missing_seat = TableHand(
        table_id(T), 1, (SeatResult(2, 20000, 0, 0, 0, 20000, T, 2),), True, 0, ((2, 20000),))
    rejected(led, missing_seat, "roster_mismatch")
    for bad in (None, False, 0.0, ""):
        rejected(led, buyin_event(T, 2, 1, bad, 20000, 20000), "bad_amount")
    with_config = Event(T, 2, 1, "TOPUP", 19999, 20001, (Posting(BANK, TABLE, 1),), allow_topup=True)
    rejected(led, with_config, "config_on_non_open")
    assert state(led) == (2, 0, 20000, 20000, Fraction(0))
    feed(led, e[2:3])


def test_open_rules(led):
    def code(event):
        return led.submit(event).code

    assert code(open_event(T, 40000, 0, BB, BUYIN)) == "bad_config"
    assert code(open_event(T, 0, PLANNED, BB, BUYIN)) == "bad_amount"
    assert code(open_event(T, None, PLANNED, BB, BUYIN)) == "bad_amount"
    with pytest.raises(KeyError):
        led.summary(T)
    assert code(open_event(T, 40000, PLANNED, BB, BUYIN)) == "accepted"
    assert code(open_event(T, 40000, PLANNED, BB, BUYIN)) == "duplicate_ignored"
    assert code(open_event(T, 40000, PLANNED, BB, BUYIN, allow_topup=True)) == "key_conflict"
    assert flags(led) == ("open", True, True)


# -------------------------------------------- file compatibility, snapshot


def test_a_file_from_another_schema_is_refused_before_any_write(tmp_path):
    older = str(tmp_path / "older.sqlite")
    led = CashLedger(older)
    feed(led, cb()[:3])
    led.close()
    raw = sqlite3.connect(older)
    raw.execute("PRAGMA user_version = 0")
    raw.commit()
    raw.close()
    with pytest.raises(IncompatibleLedger):
        CashLedger(older)

    foreign = str(tmp_path / "foreign.sqlite")
    raw = sqlite3.connect(foreign)
    raw.execute("CREATE TABLE events (x)")
    raw.commit()
    raw.close()
    with pytest.raises(IncompatibleLedger):
        CashLedger(foreign)
    raw = sqlite3.connect(foreign)
    assert raw.execute("SELECT name FROM sqlite_master").fetchall() == [("events",)]
    raw.close()

    raw = sqlite3.connect(older)
    assert raw.execute("SELECT COUNT(*) FROM events").fetchone() == (3,)
    raw.execute("PRAGMA user_version = 2")
    raw.commit()
    raw.close()
    led = CashLedger(older)  # same version: reopens and continues
    feed(led, cb()[3:])
    led.close()


def test_summary_is_one_snapshot_while_a_hand_is_committed(path):
    e = cb()
    led = CashLedger(path)
    feed(led, e[:5])
    led.close()

    reader = CashLedger(path)
    go, done = threading.Event(), threading.Event()
    seen = {"row": False, "fired": False, "inside": None}

    def writer():
        go.wait()
        w = CashLedger(path)
        try:
            assert w.submit_hand(e[5]).code == "accepted"
        finally:
            w.close()
            done.set()

    def trace(sql):
        if seen["fired"]:
            return
        if "FROM trajectories" in sql:
            seen["row"] = True
        elif seen["row"]:
            seen["fired"] = True
            go.set()
            # a reader inside one snapshot blocks the commit, so this runs out
            seen["inside"] = done.wait(0.5)

    thread = threading.Thread(target=writer)
    thread.start()
    reader._db.set_trace_callback(trace)
    try:
        s = reader.summary(T)
    finally:
        reader._db.set_trace_callback(None)
        go.set()
        thread.join(30)
    assert seen["fired"] and not thread.is_alive()
    got = (s.event_count, s.hands_played, s.table_cents, s.net_cents)
    assert got in [(5, 2, 20000, -20000), (6, 3, 25000, -15000)]
    assert got == (5, 2, 20000, -20000) and seen["inside"] is False
    after = reader.summary(T)
    assert (after.event_count, after.hands_played, after.table_cents, after.net_cents) == (
        6, 3, 25000, -15000)
    reader.close()


# ------------------------------------- first-review regressions (7961152009)
# A and B each start with 400 and buy in for 200. Seat 2 is A, seat 4 is B.
# Each puts in 10 per hand; zero rake unless a case fixes other terms.

A, B = "cash/A", "cash/B"


def ab_table(ledger, planned, extra_seats=(), **rake):
    seats = ((2, A), (4, B)) + tuple((i, None) for i in extra_seats)
    feed(ledger, [
        TableSpec("ab", seats, **rake),
        open_event(A, 40000, planned, BB, BUYIN),
        buyin_event(A, 1, 1, 20000, 20000, 20000),
        open_event(B, 40000, planned, BB, BUYIN),
        buyin_event(B, 1, 1, 20000, 20000, 20000),
    ])


def ab_hand(k, seq, winner, ids=(A, B), expected=None, before=(20000, 20000), extra=(),
            saw_flop=True, seqs=None):
    """Seats 2 and 4 put in 1,000 each; `winner` takes 2,000, None splits."""
    won = {2: (2000, 0), 4: (0, 2000), None: (1000, 1000)}[winner]
    after = tuple(b - 1000 + w for b, w in zip(before, won))
    seqs = seqs or (seq, seq)
    rows = [SeatResult(2, before[0], 1000, 0, won[0], after[0], ids[0], seqs[0] if ids[0] else None),
            SeatResult(4, before[1], 1000, 0, won[1], after[1], ids[1], seqs[1] if ids[1] else None)]
    rows += [SeatResult(seat, stack, 0, 0, 0, stack) for seat, stack in extra]
    exp = expected or (((2, after[0]), (4, after[1])) + tuple(extra))
    return TableHand("ab", k, tuple(rows), saw_flop, 0, exp)


def nets(ledger):
    return ledger.summary(A).net_cents, ledger.summary(B).net_cents


def tables(ledger):
    return ledger.summary(A).table_cents, ledger.summary(B).table_cents


def test_p1_swapped_trajectories_are_caught_by_the_registered_seating(path):
    led = CashLedger(path)
    ab_table(led, 5)
    feed(led, [ab_hand(1, 2, None)])  # split pot: both still hold 200
    assert tables(led) == (20000, 20000)
    # seat 2 wins 2,000. Submitted and expected vectors agree on (21000, 19000);
    # only the two trajectory ids are exchanged.
    swapped = ab_hand(2, 3, 2, ids=(B, A))
    assert swapped.expected_after_cents == ((2, 21000), (4, 19000))
    fault(led, swapped, "seat_mapping_mismatch", A, B)
    for _ in range(2):
        assert nets(led) == (0, 0) and tables(led) == (20000, 20000)
        assert flags(led, A) == flags(led, B) == ("open", True, True)
        assert led.audit(A) == [("seat_mapping_mismatch", 2, "HAND_RESULT", 3)]
        assert led.audit(B) == [("seat_mapping_mismatch", 2, "HAND_RESULT", 3)]
        assert (led.summary(A).event_count, led.summary(B).event_count) == (3, 3)
        led.close()
        led = CashLedger(path)
    rejected(led, ab_hand(2, 3, 2), "suspended", A, B)
    led.close()


def test_p1_row_order_alone_does_not_matter(led):
    ab_table(led, 5)
    feed(led, [ab_hand(1, 2, None)])
    right = ab_hand(2, 3, 2)
    shuffled = TableHand("ab", 2, right.seats[::-1], True, 0, right.expected_after_cents[::-1])
    feed(led, [shuffled])
    assert nets(led) == (1000, -1000)
    assert tables(led) == (21000, 19000)
    duplicate(led, right, A, B)


def test_p1_a_hand_must_carry_every_seat_of_the_table(led):
    feed(led, [
        TableSpec("one", ((2, A), (4, None))),
        open_event(A, 40000, 1, BB, BUYIN),
        buyin_event(A, 1, 1, 20000, 20000, 20000),
    ])
    alone = TableHand("one", 1, (SeatResult(2, 20000, 0, 0, 0, 20000, A, 2),), True, 0, ((2, 20000),))
    rejected(led, alone, "roster_mismatch", A)
    rejected(led, close_event(A, 2, 2, 20000, 40000, 20000), "premature_close", A)
    assert led.summary(A).hands_played == 0
    no_expectation = TableHand("one", 1, (
        SeatResult(2, 20000, 1000, 0, 0, 19000, A, 2), SeatResult(4, 30000, 1000, 0, 2000, 31000),
    ), True, 0, ((2, 19000),))
    rejected(led, no_expectation, "roster_mismatch", A)
    # tracking one seat is fine once the opponent's row is there
    full = TableHand("one", 1, (
        SeatResult(2, 20000, 1000, 0, 0, 19000, A, 2), SeatResult(4, 30000, 1000, 0, 2000, 31000),
    ), True, 0, ((2, 19000), (4, 31000)))
    feed(led, [full, close_event(A, 3, 2, 19000, 39000, 19000)])
    assert (led.summary(A).status, led.summary(A).net_cents) == ("completed", -1000)


def test_p1_one_hand_cannot_be_booked_in_two_halves(path):
    led = CashLedger(path)
    ab_table(led, 5)
    # "seat 2 won", tracking only A
    fault(led, ab_hand(1, 2, 2, ids=(A, None)), "seat_mapping_mismatch", A, B)
    led.close()
    led = CashLedger(path)
    # "seat 4 won", tracking only B
    rejected(led, ab_hand(1, 2, 4, ids=(None, B)), "suspended", A, B)
    assert nets(led) == (0, 0) and tables(led) == (20000, 20000)
    assert (led.summary(A).audit_count, led.summary(B).audit_count) == (1, 1)
    led.close()


def test_p1_second_half_after_a_proper_booking_is_a_conflict(path):
    led = CashLedger(path)
    ab_table(led, 5)
    feed(led, [ab_hand(1, 2, 2)])
    assert nets(led) == (1000, -1000)
    led.close()
    led = CashLedger(path)
    fault(led, ab_hand(1, 2, 4, ids=(None, B)), "hand_conflict", A, B)
    assert nets(led) == (1000, -1000)  # B is not paid a second pot
    assert flags(led, A) == flags(led, B) == ("open", True, True)
    led.close()


C = "cash/C"  # an unrelated trajectory at its own table
BOOKED = {"extra": ((6, 5000),)}  # seat 6 is untracked and sits out with 50
VARIANTS = {
    "expectation exchanged": {"extra": ((6, 5000),), "expected": ((2, 19000), (4, 21000), (6, 5000))},
    "untracked seat changed": {"extra": ((6, 6000),)},
    "flop flag changed": {"extra": ((6, 5000),), "saw_flop": False},
    "seat dropped": {},
    "tracking list cut": {"extra": ((6, 5000),), "ids": (A, None)},
    "other winner": {"extra": ((6, 5000),), "ids": (A, B), "expected": None},
}


@pytest.mark.parametrize("closed", [False, True])
def test_p1_any_change_to_a_booked_hand_is_a_persistent_fault(path, closed):
    led = CashLedger(path)
    ab_table(led, 1, extra_seats=(6,))
    feed(led, [open_event(C, 40000, 5, BB, BUYIN), buyin_event(C, 1, 1, 20000, 20000, 20000),
               solo(2, 1, 20000, 500, t=C)])
    feed(led, [ab_hand(1, 2, 2, **BOOKED)])
    if closed:
        feed(led, [close_event(A, 3, 2, 21000, 41000, 21000),
                   close_event(B, 3, 2, 19000, 39000, 19000)])
    journals = led.journal(A), led.journal(B), led.balances(A), led.balances(B)
    status = "completed" if closed else "open"

    # delivery details only: other sequence numbers, rows reversed -> still a duplicate
    same = ab_hand(1, 2, 2, seqs=(77, 88), **BOOKED)
    same = TableHand("ab", 1, same.seats[::-1], True, 0, same.expected_after_cents[::-1])
    duplicate(led, same, A, B)
    assert flags(led, A) == (status, False, False)

    count = 0
    for name, change in VARIANTS.items():
        winner = 4 if name == "other winner" else 2
        for seq in (2, 99):  # the same fault under another sequence number counts once
            fault(led, ab_hand(1, seq, winner, **change), "hand_conflict", A, B)
            led.close()
            led = CashLedger(path)
        count += 1
        assert (led.summary(A).audit_count, led.summary(B).audit_count) == (count, count), name
        assert flags(led, A) == flags(led, B) == (status, not closed, True), name
        assert (led.journal(A), led.journal(B), led.balances(A), led.balances(B)) == journals, name
    assert count == 6
    assert nets(led) == (1000, -1000)
    assert {kind for kind, *_ in led.audit(A)} == {"hand_conflict"}
    duplicate(led, same, A, B)
    # the unrelated trajectory is untouched and keeps playing
    assert flags(led, C) == ("open", False, False)
    assert led.summary(C).audit_count == 0
    feed(led, [solo(3, 2, 20500, 0, t=C)])
    led.close()


def test_p2_rake_terms_are_fixed_by_the_table_not_by_the_hand(led):
    def spec(bps, cap, table="r"):
        return TableSpec(table, ((2, A), (4, None)), bps, cap)

    for bps, cap in ((20000, 600), (10001, 600), (500, 0), (-1, 600), (500, -1), (5.0, 600), (True, 600)):
        r = led.register_table(spec(bps, cap))
        assert (r.status, r.code) == ("rejected", "bad_rake_config"), (bps, cap)
    r = led.register_table(TableSpec("r", ((2, A), (4, None)), rake_by_hand=((1, 20000, 600),)))
    assert (r.status, r.code) == ("rejected", "bad_rake_config")

    # zero-rake table: pot 2,000 after the flop, the hand claims 200% capped at 600
    feed(led, [spec(0, 0), open_event(A, 40000, 5, BB, BUYIN), buyin_event(A, 1, 1, 20000, 20000, 20000)])
    greedy = TableHand("r", 1, (
        SeatResult(2, 20000, 1000, 0, 1400, 20400, A, 2), SeatResult(4, 20000, 1000, 0, 0, 19000),
    ), True, 600, ((2, 20400), (4, 19000)), 20000, 600)
    rejected(led, greedy, "rake_config_mismatch", A)
    assert (led.summary(A).table_cents, led.summary(A).hands_played) == (20000, 0)


def test_p2_a_hand_cannot_waive_the_fixed_rake(led):
    feed(led, [TableSpec("r", ((2, A), (4, None)), 500, 600),
               open_event(A, 40000, 5, BB, BUYIN), buyin_event(A, 1, 1, 20000, 20000, 20000)])

    def hand(won, rake, bps, cap):
        return TableHand("r", 1, (
            SeatResult(2, 20000, 1000, 0, won, 19000 + won, A, 2),
            SeatResult(4, 20000, 1000, 0, 0, 19000),
        ), True, rake, ((2, 19000 + won), (4, 19000)), bps, cap)

    # zero rate reported, and the payout adjusted to match: still refused
    rejected(led, hand(2000, 0, 0, 0), "rake_config_mismatch", A)
    rejected(led, hand(2000, 0, 500, 600), "rake_mismatch", A)
    feed(led, [hand(1900, 100, 500, 600)])  # 5% of 2,000
    assert (led.summary(A).table_cents, led.summary(A).net_cents) == (20900, 900)


def test_table_registration_rules(path):
    led = CashLedger(path)
    spec = TableSpec("t", ((2, A), (4, B)), 500, 600, ((3, 0, 0),))
    assert led.register_table(spec).code == "accepted"
    led.close()
    led = CashLedger(path)
    reordered = TableSpec("t", ((4, B), (2, A)), 500, 600, ((3, 0, 0),))
    assert led.register_table(reordered).code == "duplicate_ignored"
    for other in (
        TableSpec("t", ((2, B), (4, A)), 500, 600, ((3, 0, 0),)),  # seats exchanged
        TableSpec("t", ((2, A), (4, B)), 0, 0, ((3, 0, 0),)),
        TableSpec("t", ((2, A), (4, B)), 500, 600),
        TableSpec("t", ((2, A), (4, None)), 500, 600, ((3, 0, 0),)),
    ):
        r = led.register_table(other)
        assert (r.status, r.code) == ("rejected", "table_conflict")
    r = led.register_table(TableSpec("u", ((2, A), (4, None))))
    assert (r.status, r.code) == ("rejected", "trajectory_at_another_table")
    for bad in (
        TableSpec("v", ((2, C),)),  # a table needs an opponent
        TableSpec("v", ((2, None), (4, None))),  # and someone to keep accounts for
        TableSpec("v", ((2, C), (2, None))),
        TableSpec("v", ((2, C), (4, C))),
        TableSpec("", ((2, C), (4, None))),
    ):
        r = led.register_table(bad)
        assert (r.status, r.code) == ("rejected", "bad_table")
    led.close()


def test_per_hand_rake_terms_listed_in_advance(led):
    # zero rake except hand 2, which is fixed at 5% capped at 6 units
    feed(led, [TableSpec("ab", ((2, A), (4, B)), rake_by_hand=((2, 500, 600),)),
               open_event(A, 40000, 5, BB, BUYIN), buyin_event(A, 1, 1, 20000, 20000, 20000),
               open_event(B, 40000, 5, BB, BUYIN), buyin_event(B, 1, 1, 20000, 20000, 20000),
               ab_hand(1, 2, 2)])
    rejected(led, ab_hand(2, 3, 2, before=(21000, 19000)), "rake_config_mismatch", A, B)
    raked = TableHand("ab", 2, (
        SeatResult(2, 21000, 1000, 0, 1900, 21900, A, 3), SeatResult(4, 19000, 1000, 0, 0, 18000, B, 3),
    ), True, 100, ((2, 21900), (4, 18000)), 500, 600)
    feed(led, [raked])
    assert nets(led) == (1900, -2000)


# ------------------------------------------ second review (7963051850)


def scores(ledger, *ts):
    return tuple(ledger.summary(t).bb_per_100_planned for t in ts)


def one_hand_ab(ledger):
    """A and B put in 1,000 each, A takes 2,000; both then leave the table."""
    feed(ledger, [
        buyin_event(A, 1, 1, 20000, 20000, 20000),
        buyin_event(B, 1, 1, 20000, 20000, 20000),
        ab_hand(1, 2, 2),
        close_event(A, 3, 2, 21000, 41000, 21000),
        close_event(B, 3, 2, 19000, 39000, 19000),
    ])


AB = TableSpec("ab", ((2, A), (4, B)))


def test_p1_table_first_then_a_seat_opened_on_another_big_blind(path):
    led = CashLedger(path)
    feed(led, [AB, open_event(A, 40000, 1, 200, BUYIN)])
    r = led.submit(open_event(B, 40000, 1, 100, BUYIN))  # big blind 100 instead of 200
    assert (r.status, r.code) == ("rejected", "table_config_mismatch")
    r = led.submit(open_event(B, 40000, 2, 200, BUYIN))  # 2 planned hands instead of 1
    assert (r.status, r.code) == ("rejected", "table_config_mismatch")
    led.close()
    led = CashLedger(path)
    with pytest.raises(KeyError):  # no half-opened account
        led.summary(B)
    assert led.balances(B) == {}
    feed(led, [open_event(B, 55000, 1, 200, BUYIN)])  # corrected; another bankroll is fine
    feed(led, [buyin_event(A, 1, 1, 20000, 20000, 20000), buyin_event(B, 1, 1, 20000, 35000, 20000),
               ab_hand(1, 2, 2),
               close_event(A, 3, 2, 21000, 41000, 21000), close_event(B, 3, 2, 19000, 54000, 19000)])
    assert scores(led, A, B) == (Fraction(500), Fraction(-500))
    led.close()


def test_p1_registration_after_open_checks_both_orders(path):
    led = CashLedger(path)
    for t, planned, bb in ((A, 1, 200), (B, 2, 200), (C, 1, 100)):
        assert led.submit(open_event(t, 40000, planned, bb, BUYIN)).code == "accepted"
    for spec in (TableSpec("ab", ((2, A), (4, B))),  # 1 hand against 2
                 TableSpec("ac", ((2, A), (4, C))),  # big blind 200 against 100
                 TableSpec("abc", ((2, A), (4, B), (5, C)))):
        r = led.register_table(spec)
        assert (r.status, r.code) == ("rejected", "table_config_mismatch")
    led.close()
    led = CashLedger(path)
    raw = sqlite3.connect(path)
    assert raw.execute("SELECT COUNT(*) FROM tables").fetchone() == (0,)
    assert raw.execute("SELECT COUNT(*) FROM table_seats").fetchone() == (0,)  # no half registration
    raw.close()
    # hands cannot start without a table, so nothing was scored on mixed terms
    assert led.submit_hand(ab_hand(1, 2, 2)).code == "unknown_table"
    # tables that do not mix terms register fine, and do not affect each other
    for spec in (TableSpec("a", ((2, A), (9, None))), TableSpec("b", ((2, B), (9, None))),
                 TableSpec("c", ((2, C), (9, None)))):
        assert led.register_table(spec).code == "accepted"
    led.close()


def test_p1_uniform_terms_score_as_expected(led):
    feed(led, [AB])
    assert led.submit(open_event(A, 40000, 1, 200, BUYIN)).code == "accepted"
    assert led.submit(open_event(B, 40000, 1, 200, BUYIN)).code == "accepted"
    one_hand_ab(led)
    assert scores(led, A, B) == (Fraction(500), Fraction(-500))


# A, B, C on seats 2, 4, 5; 2 planned hands; bankrolls 399, 400, 400.
ABC = TableSpec("abc", ((2, A), (4, B), (5, C)))


def abc_row(seat, t, seq, before, put_in, won):
    return SeatResult(seat, before, put_in, 0, won, before - put_in + won, t, seq)


def abc_hand(k, rows):
    return TableHand("abc", k, tuple(rows), True, 0, tuple((r.seat, r.stack_after_cents) for r in rows))


def abc_start(ledger, a_stops=True):
    """Hand 1: A and B all in for 200, B wins 400, C looks on. A is left with 199 off the table."""
    feed(ledger, [ABC] + [
        e for t, start in ((A, 39900), (B, 40000), (C, 40000))
        for e in (open_event(t, start, 2, BB, BUYIN), buyin_event(t, 1, 1, 20000, start - 20000, 20000))
    ])
    feed(ledger, [abc_hand(1, [abc_row(2, A, 2, 20000, 20000, 0), abc_row(4, B, 2, 20000, 20000, 40000),
                               abc_row(5, C, 2, 20000, 0, 0)])])
    if a_stops:
        feed(ledger, [stop_event(A, 3, 2, 19900, 0)])


PLACEHOLDER = SeatResult(2, 0, 0, 0, 0, 0, A, None)


def abc_hand2(a_row=PLACEHOLDER, c_won=2000):
    """Hand 2: only B and C play, 1,000 each; C wins."""
    return abc_hand(2, [a_row, abc_row(4, B, 3, 40000, 1000, 2000 - c_won),
                        abc_row(5, C, 3, 20000, 1000, c_won)])


def a_frozen(ledger):
    s = ledger.summary(A)
    assert (s.status, s.event_count, s.hands_played) == ("stopped", 4, 1)
    assert (s.bank_cents, s.table_cents, s.max_drawdown) == (19900, 0, Fraction(200, 399))
    samples = ledger._db.execute(
        "SELECT COUNT(*) FROM equity_samples WHERE trajectory_id = ?", (A,)).fetchone()
    assert samples == (2,)  # OPEN and hand 1 only


def test_p2_a_stopped_seat_does_not_block_the_table(path):
    led = CashLedger(path)
    abc_start(led)
    a_frozen(led)
    a_journal = led.journal(A)
    led.close()

    led = CashLedger(path)
    feed(led, [abc_hand2()])
    a_frozen(led)
    assert led.journal(A) == a_journal and led.audit(A) == []
    assert (led.summary(B).table_cents, led.summary(C).table_cents) == (39000, 21000)
    feed(led, [close_event(B, 4, 3, 39000, 59000, 39000), close_event(C, 4, 3, 21000, 41000, 21000)])
    assert scores(led, A, B, C) == (Fraction(-5000), Fraction(4750), Fraction(250))
    assert [flags(led, t) for t in (A, B, C)] == [
        ("stopped", False, False), ("completed", False, False), ("completed", False, False)]
    led.close()

    # after a restart: the same hand again is a duplicate, a changed one a conflict
    led = CashLedger(path)
    duplicate(led, abc_hand2(), A, B, C)
    reordered = abc_hand2()
    reordered = TableHand("abc", 2, reordered.seats[::-1], True, 0, reordered.expected_after_cents)
    duplicate(led, reordered, A, B, C)
    paid = abc_hand(2, [SeatResult(2, 1000, 1000, 0, 0, 0, A, None), abc_row(4, B, 3, 40000, 1000, 0),
                        abc_row(5, C, 3, 20000, 1000, 3000)])
    fault(led, paid, "hand_conflict", A, B, C)  # the stopped seat's row is part of the hand
    led.close()
    led = CashLedger(path)
    assert [flags(led, t) for t in (A, B, C)] == [
        ("stopped", False, True), ("completed", False, True), ("completed", False, True)]
    assert [led.summary(t).audit_count for t in (A, B, C)] == [1, 1, 1]
    assert scores(led, A, B, C) == (Fraction(-5000), Fraction(4750), Fraction(250))
    a_frozen(led)
    led.close()


def test_p2_placeholder_needs_a_recorded_stop(led):
    abc_start(led, a_stops=False)  # A is out of chips but has not STOPped
    rejected(led, abc_hand2(), "placeholder_not_stopped", A, B, C)
    # nor can a seat that still plays hide behind a zero row
    hiding = abc_hand(2, [abc_row(2, A, 3, 0, 0, 0), SeatResult(4, 0, 0, 0, 0, 0, B, None),
                          abc_row(5, C, 3, 20000, 0, 0)])
    rejected(led, hiding, "placeholder_not_stopped", A, B, C)
    feed(led, [stop_event(A, 3, 2, 19900, 0)])
    feed(led, [abc_hand2()])


def test_p2_stopped_seat_cannot_pay_or_collect(led):
    abc_start(led)
    with_seq = abc_hand(2, [abc_row(2, A, 4, 0, 0, 0), abc_row(4, B, 3, 40000, 1000, 0),
                            abc_row(5, C, 3, 20000, 1000, 2000)])
    rejected(led, with_seq, "after_stop", A, B, C)
    collecting = abc_hand(2, [SeatResult(2, 0, 0, 0, 2000, 2000, A, None),
                              abc_row(4, B, 3, 40000, 1000, 0), abc_row(5, C, 3, 20000, 1000, 0)])
    rejected(led, collecting, "stopped_seat_not_zero", A, B, C)
    paying = abc_hand(2, [SeatResult(2, 1000, 1000, 0, 0, 0, A, None),
                          abc_row(4, B, 3, 40000, 1000, 0), abc_row(5, C, 3, 20000, 1000, 3000)])
    rejected(led, paying, "stopped_seat_not_zero", A, B, C)
    zero_row_other_expectation = abc_hand2()
    zero_row_other_expectation = TableHand(
        "abc", 2, zero_row_other_expectation.seats, True, 0, ((2, 500), (4, 39000), (5, 21000)))
    rejected(led, zero_row_other_expectation, "stopped_seat_not_zero", A, B, C)
    no_id = abc_hand(2, [SeatResult(2, 0, 0, 0, 0, 0), abc_row(4, B, 3, 40000, 1000, 0),
                         abc_row(5, C, 3, 20000, 1000, 2000)])
    fault(led, no_id, "seat_mapping_mismatch", A, B, C)  # the id must stay
    assert [flags(led, t) for t in (A, B, C)] == [
        ("stopped", False, True), ("open", True, True), ("open", True, True)]
    a_frozen(led)


def test_p2_missing_row_for_the_stopped_seat(led):
    abc_start(led)
    two_rows = abc_hand(2, [abc_row(4, B, 3, 40000, 1000, 0), abc_row(5, C, 3, 20000, 1000, 2000)])
    rejected(led, two_rows, "roster_mismatch", A, B, C)
    feed(led, [abc_hand2()])


def test_p2_everyone_stopped(path):
    led = CashLedger(path)
    feed(led, [TableSpec("xy", ((2, A), (4, B), (5, None)))] + [
        e for t in (A, B)
        for e in (open_event(t, 39900, 3, BB, BUYIN), buyin_event(t, 1, 1, 20000, 19900, 20000))
    ])
    bust = TableHand("xy", 1, (abc_row(2, A, 2, 20000, 20000, 0), abc_row(4, B, 2, 20000, 20000, 0),
                               SeatResult(5, 50000, 20000, 0, 60000, 90000)),
                     True, 0, ((2, 0), (4, 0), (5, 90000)))
    feed(led, [bust, stop_event(A, 3, 2, 19900, 0), stop_event(B, 3, 2, 19900, 0)])
    led.close()
    led = CashLedger(path)
    empty = TableHand("xy", 2, (SeatResult(2, 0, 0, 0, 0, 0, A, None), SeatResult(4, 0, 0, 0, 0, 0, B, None),
                                SeatResult(5, 90000, 0, 0, 0, 90000)),
                      True, 0, ((2, 0), (4, 0), (5, 90000)))
    rejected(led, empty, "no_active_seat", A, B)
    assert (led.summary(A).hands_played, led.summary(B).hands_played) == (1, 1)
    led.close()


def test_p2_suspended_or_closed_is_not_stopped(led):
    abc_start(led)
    feed(led, [abc_hand2(), close_event(C, 4, 3, 21000, 41000, 21000)])
    # C has CLOSEd, B still has to: a "hand 3" with C as a placeholder is not a stop
    third = abc_hand(3, [PLACEHOLDER, abc_row(4, B, 4, 39000, 0, 0), SeatResult(5, 0, 0, 0, 0, 0, C, None)])
    rejected(led, third, "placeholder_not_stopped", A, B, C)
    # a suspended seat is not a stopped seat either
    fault(led, abc_hand2(c_won=0), "hand_conflict", A, B, C)
    assert flags(led, B) == ("open", True, True)
    rejected(led, third, "suspended", A, B, C)


# ------------------------------------------- third review (7964954143)


def lone_table(ledger, seat7=False):
    """A and B, 2 planned hands; A loses its 200 to B in hand 1 and STOPs."""
    seats = ((2, A), (4, B)) + (((7, None),) if seat7 else ())
    extra = [SeatResult(7, 0, 0, 0, 0, 0)] if seat7 else []
    feed(ledger, [
        TableSpec("ab", seats),
        open_event(A, 39900, 2, BB, BUYIN), buyin_event(A, 1, 1, 20000, 19900, 20000),
        open_event(B, 40000, 2, BB, BUYIN), buyin_event(B, 1, 1, 20000, 20000, 20000),
    ])
    rows = [abc_row(2, A, 2, 20000, 20000, 0), abc_row(4, B, 2, 20000, 20000, 40000)] + extra
    feed(ledger, [TableHand("ab", 1, tuple(rows), True, 0,
                            tuple((r.seat, r.stack_after_cents) for r in rows)),
                  stop_event(A, 3, 2, 19900, 0)])


def b_after_one_hand(ledger):
    s = ledger.summary(B)
    assert (s.status, s.event_count, s.hands_played, s.table_cents) == ("open", 3, 1, 40000)
    assert (s.completion, s.bb_per_100_played, s.bb_per_100_planned) == (
        Fraction(1, 2), Fraction(10000), Fraction(5000))
    counts = [ledger._db.execute(sql, args).fetchone()[0] for sql, args in (
        ("SELECT COUNT(*) FROM equity_samples WHERE trajectory_id = ?", (B,)),
        ("SELECT COUNT(*) FROM hands WHERE table_id = ?", ("ab",)),
        ("SELECT COUNT(*) FROM postings WHERE trajectory_id = ?", (B,)),
    )]
    assert counts == [2, 1, 3]  # OPEN + hand 1 samples; one hand; seed, buy-in, winnings


def lone_hand(b_row, seventh=None, flop=False):
    rows = [PLACEHOLDER, b_row] + ([seventh] if seventh else [])
    return TableHand("ab", 2, tuple(rows), flop, 0, tuple((r.seat, r.stack_after_cents) for r in rows))


def test_p2_nobody_plays_out_the_schedule_alone(path):
    led = CashLedger(path)
    lone_table(led)
    led.close()
    led = CashLedger(path)
    b_after_one_hand(led)
    idle = lone_hand(SeatResult(4, 40000, 0, 0, 0, 40000, B, 3))
    assert idle.expected_after_cents == ((2, 0), (4, 40000))
    rejected(led, idle, "not_enough_players", A, B)
    bet_and_refund = lone_hand(SeatResult(4, 40000, 200, 200, 0, 40000, B, 3))
    rejected(led, bet_and_refund, "not_enough_players", A, B)
    rejected(led, lone_hand(SeatResult(4, 40000, 0, 0, 0, 40000, B, 3), flop=True),
             "not_enough_players", A, B)
    led.close()

    led = CashLedger(path)
    b_after_one_hand(led)
    # B is not finished and is not stopped for it: the next free number is still 3
    rejected(led, close_event(B, 3, 3, 40000, 60000, 40000), "premature_close", B)
    rejected(led, stop_event(B, 3, 2, 20000, 40000), "premature_stop", B)
    assert flags(led, B) == ("open", False, False)
    assert led.summary(A).hands_played == 1
    led.close()


def test_p2_an_empty_untracked_seat_is_not_an_opponent(path):
    led = CashLedger(path)
    lone_table(led, seat7=True)
    led.close()
    led = CashLedger(path)
    empty = lone_hand(SeatResult(4, 40000, 0, 0, 0, 40000, B, 3), SeatResult(7, 0, 0, 0, 0, 0))
    rejected(led, empty, "not_enough_players", A, B)
    b_after_one_hand(led)
    # with chips in seat 7 the hand is a hand: both put in 1,000, seat 7 takes 2,000
    played = lone_hand(SeatResult(4, 40000, 1000, 0, 0, 39000, B, 3),
                       SeatResult(7, 20000, 1000, 0, 2000, 21000), flop=True)
    assert played.expected_after_cents == ((2, 0), (4, 39000), (7, 21000))
    feed(led, [played, close_event(B, 4, 3, 39000, 59000, 39000)])
    s = led.summary(B)
    assert (s.status, s.hands_played, s.completion, s.net_cents) == ("completed", 2, Fraction(1), 19000)
    led.close()


def test_p2_booked_hand_checks_still_come_first(led):
    lone_table(led, seat7=True)
    played = lone_hand(SeatResult(4, 40000, 1000, 0, 0, 39000, B, 3),
                       SeatResult(7, 20000, 1000, 0, 2000, 21000), flop=True)
    feed(led, [played])
    duplicate(led, played, A, B)
    # the same hand number resent as a one-player hand is a conflict, not a plain refusal
    alone = lone_hand(SeatResult(4, 40000, 0, 0, 0, 40000, B, 3), SeatResult(7, 0, 0, 0, 0, 0))
    fault(led, alone, "hand_conflict", A, B)
    assert flags(led, B) == ("open", True, True)
