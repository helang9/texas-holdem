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


def solo(seq, k, before, net, t=T, seat=2, tag=""):
    """A zero-rake hand between one tracked seat and an untracked seat 9."""
    lost, gained = max(-net, 0), max(net, 0)
    stake = lost + gained
    mine = SeatResult(seat, before, stake, 0, 2 * gained, before + net, t, seq, k)
    other = SeatResult(9, 100000, stake, 0, 2 * lost, 100000 - net)
    return TableHand(f"{t}/h{k}{tag}", (mine, other), True, 0,
                     ((seat, before + net), (9, 100000 - net)))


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


def hand_detail(hand_id, before, contributed, won, after):
    return {
        "hand_id": hand_id, "seat": 2, "stack_before_cents": before,
        "contributed_cents": contributed, "refunded_uncalled_cents": 0,
        "won_net_of_rake_cents": won, "stack_after_cents": after, "rake_info_cents": 0,
    }


# C-B written out by hand: (seq, unit, type, bank_after, table_after, detail, postings)
CB_JOURNAL = [
    (0, 0, "OPEN", 40000, 0, {}, ((SEED, BANK, 40000),)),
    (1, 1, "BUYIN", 20000, 20000, {}, ((BANK, TABLE, 20000),)),
    (2, 1, "HAND_RESULT", 20000, 3700,
     hand_detail("cash/seat2/h1", 20000, 16300, 0, 3700), ((TABLE, OTHERS, 16300),)),
    (3, 2, "HAND_RESULT", 20000, 0,
     hand_detail("cash/seat2/h2", 3700, 3700, 0, 0), ((TABLE, OTHERS, 3700),)),
    (4, 3, "BUYIN", 0, 20000, {}, ((BANK, TABLE, 20000),)),
    (5, 3, "HAND_RESULT", 0, 25000,
     hand_detail("cash/seat2/h3", 20000, 5000, 10000, 25000), ((OTHERS, TABLE, 5000),)),
    (6, 4, "HAND_RESULT", 0, 25000, hand_detail("cash/seat2/h4", 25000, 0, 0, 25000), ()),
    (7, 5, "HAND_RESULT", 0, 25000, hand_detail("cash/seat2/h5", 25000, 0, 0, 25000), ()),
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
    return ledger.submit_hand(item) if isinstance(item, TableHand) else ledger.submit(item)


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
        open_event(t, 500000, PLANNED, BB, BUYIN, allow_topup=True),
        buyin_event(t, 1, 1, 20000, 480000, 20000),
        solo(2, 1, 20000, -15000),
        topup_event(t, 3, 2, 15000, 465000, 20000),
        # +300: three seats put in 150 each, the tracked seat takes the 450 pot
        TableHand("cc/h2", (
            SeatResult(2, 20000, 15000, 0, 45000, 50000, t, 4, 2),
            SeatResult(8, 90000, 15000, 0, 0, 75000),
            SeatResult(9, 90000, 15000, 0, 0, 75000),
        ), True, 0, ((2, 50000), (8, 75000), (9, 75000))),
    ])
    s = led.summary(t)
    assert (s.bank_cents, s.table_cents, s.equity_cents, s.net_cents) == (465000, 50000, 515000, 15000)
    rejected(led, topup_event(t, 5, 3, 1, 464999, 50001), "topup_above_buyin")
    feed(led, [
        solo(5, 3, 50000, 0), solo(6, 4, 50000, 0), solo(7, 5, 50000, 0),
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
        "cd", (
            SeatResult(1, 20000, 12000, 6000, mine_won, mine_after, T, 2, 1),
            SeatResult(2, 50000, 6000, 0, 0, 44000),
            SeatResult(3, 30000, 1000, 0, 0, 29000),
        ), saw_flop, rake, ((1, expected_mine), (2, 44000), (3, 29000)), 500, 600,
    )


def cd_ready(led):
    feed(led, [open_event(T, 500000, PLANNED, BB, BUYIN), buyin_event(T, 1, 1, 20000, 480000, 20000)])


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
        "cd", (
            SeatResult(1, 20000, 12000, 0, 18400, 26400, T, 2, 1),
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


def last_hand_table(ledger):
    """C-B variant with hands 3 and 4 flat, plus a second tracked seat."""
    feed(ledger, [
        open_event(T, 40000, PLANNED, BB, BUYIN),
        buyin_event(T, 1, 1, 20000, 20000, 20000),
        solo(2, 1, 20000, -16300),
        solo(3, 2, 3700, -3700),
        buyin_event(T, 4, 3, 20000, 0, 20000),
        solo(5, 3, 20000, 0),
        solo(6, 4, 20000, 0),
        open_event(T4, 60000, PLANNED, BB, BUYIN),
        buyin_event(T4, 1, 1, 20000, 40000, 20000),
        solo(2, 1, 20000, 10000, t=T4, seat=4),
    ])


RIGHT = ((2, 24865), (4, 29900), (5, 12700))  # 248.65, 299, 127
WRONG = ((2, 20000), (4, 34765), (5, 12700))  # 200, 347.65, 127


def last_hand(paid_right, expected):
    """Button seat 3; seats 2, 4, 5 put in 53, 1, 53; seat 2 wins; rake 5.35."""
    won2, won4 = (10165, 0) if paid_right else (5300, 4865)
    after = dict(RIGHT if paid_right else WRONG)
    return TableHand(
        "table/h5", (
            SeatResult(2, 20000, 5300, 0, won2, after[2], T, 7, 5),
            SeatResult(4, 30000, 100, 0, won4, after[4], T4, 3, 2),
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
    assert state(led, T4) == (4, 0, 40000, 29900, Fraction(100, 70000))


def test_last_hand_paid_to_another_seat_is_caught_seat_by_seat(path):
    led = CashLedger(path)
    last_hand_table(led)
    fault(led, last_hand(False, RIGHT), "seat_mismatch", T, T4)
    for _ in range(2):  # now, and after closing and reopening the file
        assert state(led, T) == (7, 1, 0, 20000, HALF)
        assert state(led, T4) == (3, 1, 40000, 20000 + 10000, Fraction(0))
        assert flags(led, T) == flags(led, T4) == ("open", True, True)
        assert led.audit(T) == [("seat_mismatch", 5, "HAND_RESULT", 7)]
        assert led.audit(T4) == [("seat_mismatch", 2, "HAND_RESULT", 3)]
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
        seats = (SeatResult(2, 3700, 3700, 0, 0, 0, T, 3, 2),
                 SeatResult(4, 50000, 0, 0, 0, 50000),
                 SeatResult(5, 50000, 3700, 0, 7400, 53700))
    else:
        seats = (SeatResult(2, 3700, 3700, 0, 3700, 3700, T, 3, 2),
                 SeatResult(4, 50000, 3700, 0, 0, 46300),
                 SeatResult(5, 50000, 3700, 0, 7400, 53700))
    return TableHand("ca/h2", seats, True, 0, expected)


CA_RIGHT = ((2, 0), (4, 50000), (5, 53700))
CA_WRONG = ((2, 3700), (4, 46300), (5, 53700))


def test_stop_path_checks_seats_before_the_hand_is_booked(led):
    feed(led, ca()[:3])
    assert sum(v for _, v in CA_RIGHT) == sum(v for _, v in CA_WRONG) == 103700
    fault(led, ca_hand2(False, CA_RIGHT), "seat_mismatch")
    assert state(led) == (3, 1, 19900, 3700, Fraction(16300, 39900))  # 163/399
    assert flags(led) == ("open", True, True)


def test_stop_catches_a_wrong_last_hand_that_slipped_through(path):
    led = CashLedger(path)
    feed(led, ca()[:3])
    feed(led, [ca_hand2(False, CA_WRONG)])  # planted error
    assert state(led) == (4, 0, 19900, 3700, Fraction(16300, 39900))
    # the engine says the seat is empty and asks to stop; the ledger holds 37.
    # Neither "keep playing on the ledger" nor "stop on the engine's word".
    fault(led, stop_event(T, 4, 3, 19900, 0), "stop_mismatch")
    led.close()
    led = CashLedger(path)
    assert state(led) == (4, 1, 19900, 3700, Fraction(16300, 39900))
    assert flags(led) == ("open", True, True)
    rejected(led, solo(4, 3, 3700, 0), "suspended")
    led.close()


def test_payment_to_another_table_breaks_the_table_sum(led):
    feed(led, cb()[:5])
    # seat 2 should win 100.70 of a 106 pot (rake 5.30); its winnings went elsewhere
    hand = TableHand(
        "x", (
            SeatResult(2, 20000, 5300, 0, 5300, 20000, T, 5, 3),
            SeatResult(5, 18000, 5300, 0, 0, 12700),
        ), True, 530, ((2, 24770), (5, 12700)), 500, 600,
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
    again = TableHand(again.hand_id, again.seats[::-1], True, 0, again.expected_after_cents[::-1])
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
    fault(led, changed, "key_conflict")
    for seq in (5, 99, 100):  # the same fault again is still one fault
        fault(led, solo(seq, 3, 20000, 6000), "key_conflict")
        led.close()
        led = CashLedger(path)
        assert state(led) == (6, 1, 0, 25000, HALF)
        assert flags(led) == ("open", True, True)
    assert led.audit(T) == [("key_conflict", 3, "HAND_RESULT", 5)]
    rejected(led, e[6], "suspended")
    duplicate(led, e[5])
    fault(led, solo(5, 3, 20000, 7000), "key_conflict")  # a different change: second fault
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
    fault(led, solo(5, 3, 20000, 6000), "key_conflict")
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
    assert state(led, T4) == (4, 0, 40000, 29900, Fraction(100, 70000))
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
    fault(led, solo(3, 2, 3700, 2000, t=a), "key_conflict", a)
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
    assert send(led, e[2]).code == "unknown_trajectory"
    feed(led, e[:2])
    rejected(led, solo(2, 1, 19000, -1000), "stack_mismatch")
    rejected(led, solo(2, 2, 20000, -1000), "bad_unit_index")
    too_much = TableHand(  # 221 from a 200 stack
        "over", (SeatResult(2, 20000, 22100, 0, 2100, 0, T, 2, 1),
                 SeatResult(9, 100000, 22100, 0, 42100, 120000)),
        True, 0, ((2, 0), (9, 120000)))
    rejected(led, too_much, "over_contribution")
    for bad in (None, False, 0.0, "", 1.5):
        broken = SeatResult(2, 20000, 1000, 0, bad, 19000, T, 2, 1)
        other = SeatResult(9, 100000, 1000, 0, 2000, 101000)
        hand = TableHand("bad", (broken, other), True, 0, ((2, 19000), (9, 101000)))
        rejected(led, hand, "bad_amount")
    negative = TableHand(
        "neg", (SeatResult(2, 20000, -1000, 0, 0, 21000, T, 2, 1),
                SeatResult(9, 100000, 1000, 0, 0, 99000)),
        True, 0, ((2, 21000), (9, 99000)))
    rejected(led, negative, "bad_amount")
    missing_seat = TableHand(
        "exp", (SeatResult(2, 20000, 0, 0, 0, 20000, T, 2, 1),), True, 0, ((9, 0),))
    rejected(led, missing_seat, "bad_event")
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
    raw.execute("PRAGMA user_version = 1")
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
