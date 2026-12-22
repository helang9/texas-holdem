"""D02-01A acceptance tests for the offline MTT ledger.

Synthetic events and temporary databases only. Every expected value below is
a literal taken from the written acceptance tables in issue #1 (M-A to M-C,
T0 to T12, X1 to X4, amounts as revised in comment 7927358466); none is
derived from the code under test. Amounts are integer cents, 100 per unit.
"""

import dataclasses
import threading
from fractions import Fraction

import pytest

from database.mtt_ledger import (
    BANK,
    MTT_FEE,
    MTT_POOL,
    SEED,
    Event,
    MttLedger,
    Posting,
    cents_to_units,
    close_event,
    entry_event,
    mean_net_cents_per_planned_event,
    open_event,
    prize_event,
    stop_event,
)

T = "mtt/seat0"
SCHEDULE = (5000, 2500, 2500, 500)  # fee-inclusive buy-ins 50, 25, 25, 5 units
FEE_BPS = 1000  # 10% fee, 90% prize pool


def mb(t=T):
    """M-B, uninterrupted: start 100, win 110 in event 3. Indexed by seq."""
    return [
        open_event(t, 10000, SCHEDULE, FEE_BPS),
        entry_event(t, 1, 1, 4500, 500, 5000),
        prize_event(t, 2, 1, 7, 0, 5000),
        entry_event(t, 3, 2, 2250, 250, 2500),
        prize_event(t, 4, 2, 8, 0, 2500),
        entry_event(t, 5, 3, 2250, 250, 0),
        prize_event(t, 6, 3, 1, 11000, 11000),
        entry_event(t, 7, 4, 450, 50, 10500),
        prize_event(t, 8, 4, 9, 0, 10500),
        close_event(t, 9, 5, 10500),
    ]


# The M-B journal written out by hand, to compare whole ledgers row by row.
MB_JOURNAL = [
    (0, 0, "OPEN", None, 10000, ((SEED, BANK, 10000),)),
    (1, 1, "ENTRY", None, 5000, ((BANK, MTT_FEE, 500), (BANK, MTT_POOL, 4500))),
    (2, 1, "PRIZE", 7, 5000, ()),
    (3, 2, "ENTRY", None, 2500, ((BANK, MTT_FEE, 250), (BANK, MTT_POOL, 2250))),
    (4, 2, "PRIZE", 8, 2500, ()),
    (5, 3, "ENTRY", None, 0, ((BANK, MTT_FEE, 250), (BANK, MTT_POOL, 2250))),
    (6, 3, "PRIZE", 1, 11000, ((MTT_POOL, BANK, 11000),)),
    (7, 4, "ENTRY", None, 10500, ((BANK, MTT_FEE, 50), (BANK, MTT_POOL, 450))),
    (8, 4, "PRIZE", 9, 10500, ()),
    (9, 5, "CLOSE", None, 10500, ()),
]
MB_BALANCES = {SEED: -10000, BANK: 10500, MTT_POOL: -1550, MTT_FEE: 1050}


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "ledger.sqlite")


@pytest.fixture
def led(path):
    ledger = MttLedger(path)
    yield ledger
    ledger.close()


def feed(ledger, events):
    for e in events:
        r = ledger.submit(e)
        assert (r.status, r.code) == ("accepted", "accepted"), (e, r)


def snap(ledger, t=T):
    """Everything a rejected input must leave untouched."""
    return ledger.journal(t), ledger.balances(t), ledger.audit(t), ledger.summary(t)


def state(ledger, t=T):
    """(events, audit rows, bank cents, settled events, max drawdown)."""
    s = ledger.summary(t)
    return s.event_count, s.audit_count, s.bank_cents, s.settled_events, s.max_drawdown


def rejected(ledger, event, code, t=T):
    before = snap(ledger, t)
    r = ledger.submit(event)
    assert (r.status, r.code) == ("rejected", code)
    assert snap(ledger, t) == before


def duplicate(ledger, event, t=T):
    before = snap(ledger, t)
    r = ledger.submit(event)
    assert (r.status, r.code) == ("duplicate_ignored", "duplicate_ignored")
    assert snap(ledger, t) == before


def fault(ledger, event, code, t=T):
    """A fault adds audit/flags only: events, postings and balances stay."""
    journal, balances = ledger.journal(t), ledger.balances(t)
    r = ledger.submit(event)
    assert (r.status, r.code) == ("fault", code)
    assert (ledger.journal(t), ledger.balances(t)) == (journal, balances)


# ---------------------------------------------------------------- M-A


def test_ma_cannot_skip_expensive_event_and_scores_on_planned_count(led):
    feed(led, [
        open_event(T, 9900, SCHEDULE, FEE_BPS),
        entry_event(T, 1, 1, 4500, 500, 4900),
        prize_event(T, 2, 1, 7, 0, 4900),
        entry_event(T, 3, 2, 2250, 250, 2400),
        prize_event(T, 4, 2, 8, 0, 2400),
    ])
    rejected(led, entry_event(T, 5, 3, 2250, 250, -100), "insufficient_bankroll")
    rejected(led, entry_event(T, 5, 4, 450, 50, 1900), "schedule_skip")
    feed(led, [stop_event(T, 5, 3, 2400)])
    rejected(led, entry_event(T, 6, 4, 450, 50, 1900), "after_stop")

    s = led.summary(T)
    assert (s.status, s.suspended, s.fault) == ("stopped", False, False)
    assert (s.planned_events, s.entered_events, s.settled_events, s.wins) == (4, 2, 2, 0)
    assert (s.total_spent_cents, s.total_prize_cents, s.net_cents) == (7500, 0, -7500)
    assert s.bank_cents == 2400
    assert s.mean_net_cents_per_planned_event == Fraction(-1875)
    assert s.mean_net_units_per_planned_event == Fraction(-75, 4)  # -18.75
    assert s.roi == Fraction(-1)
    assert s.max_drawdown == Fraction(7500, 9900)  # 99 -> 24


# ---------------------------------------------------------------- M-B


def test_mb_full_run(led):
    events = mb()
    feed(led, events[:5])
    # bank is exactly 25: stopping is not allowed, entering is
    rejected(led, stop_event(T, 5, 3, 2500), "can_afford_next")
    feed(led, events[5:])

    assert led.journal(T) == MB_JOURNAL
    assert led.balances(T) == MB_BALANCES
    s = led.summary(T)
    assert (s.status, s.suspended, s.fault) == ("completed", False, False)
    assert (s.event_count, s.audit_count) == (10, 0)
    assert (s.planned_events, s.entered_events, s.settled_events, s.wins) == (4, 4, 4, 1)
    assert s.unsettled_event is None
    assert (s.total_spent_cents, s.total_prize_cents) == (10500, 11000)
    assert (s.bank_cents, s.net_cents) == (10500, 500)
    assert s.max_drawdown == Fraction(3, 4)
    assert s.roi == Fraction(500, 10500)


def test_mb_units_are_not_confused_with_cents(led):
    feed(led, mb())
    s = led.summary(T)
    assert s.mean_net_cents_per_planned_event == Fraction(125)
    assert s.mean_net_units_per_planned_event == Fraction(5, 4)  # 1.25 units, not 125
    assert cents_to_units(s.mean_net_cents_per_planned_event) == Fraction(5, 4)
    assert (s.roi.numerator, s.roi.denominator) == (1, 21)  # 500 / 10,500


def test_one_cent_over_four_planned_events_is_a_quarter_cent():
    mean = mean_net_cents_per_planned_event(1, 4)
    assert (mean.numerator, mean.denominator) == (1, 4)
    units = cents_to_units(mean)
    assert (units.numerator, units.denominator) == (1, 400)
    # 0.0025 units per event is far below the 0.185 threshold; 1 would not be
    assert units < Fraction(185, 1000) < Fraction(1)
    with pytest.raises(ValueError):
        mean_net_cents_per_planned_event(1, 0)
    with pytest.raises(ValueError):
        mean_net_cents_per_planned_event(0.5, 4)


def test_zero_prize_is_an_event_without_a_posting(led):
    feed(led, mb()[:3])
    assert led.journal(T)[2] == (2, 1, "PRIZE", 7, 5000, ())
    s = led.summary(T)
    assert (s.event_count, s.settled_events, s.bank_cents) == (3, 1, 5000)


# ---------------------------------------------------------------- M-C


@pytest.mark.parametrize(
    "place, prize, end_bank, completes, entered, spent, mean_cents, drawdown",
    [
        (6, 0, 0, False, 3, 10000, -2500, Fraction(1)),
        (5, 400, 400, False, 3, 10000, -2400, Fraction(96, 100)),
        (4, 500, 0, True, 4, 10500, -2500, Fraction(1)),
    ],
)
def test_mc_boundaries(led, place, prize, end_bank, completes, entered, spent, mean_cents, drawdown):
    feed(led, mb()[:6])
    feed(led, [prize_event(T, 6, 3, place, prize, prize)])
    if completes:
        rejected(led, stop_event(T, 7, 4, 500), "can_afford_next")
        feed(led, [
            entry_event(T, 7, 4, 450, 50, 0),
            prize_event(T, 8, 4, 9, 0, 0),
            close_event(T, 9, 5, 0),
        ])
    else:
        rejected(led, entry_event(T, 7, 4, 450, 50, prize - 500), "insufficient_bankroll")
        rejected(led, close_event(T, 7, 5, prize), "premature_close")
        feed(led, [stop_event(T, 7, 4, prize)])

    s = led.summary(T)
    assert s.status == ("completed" if completes else "stopped")
    assert (s.bank_cents, s.entered_events, s.total_spent_cents, s.wins) == (end_bank, entered, spent, 0)
    assert s.planned_events == 4
    assert s.mean_net_cents_per_planned_event == Fraction(mean_cents)
    assert s.max_drawdown == drawdown


# ------------------------------------------------- T0-T12, across restarts


def test_main_line_t0_to_t12_with_real_close_and_reopen(path):
    e = mb()
    three_quarters = Fraction(3, 4)

    led = MttLedger(path)
    feed(led, e[:6])  # T0: ENTRY 3 committed, then the process dies
    led.close()

    led = MttLedger(path)  # T1: restart
    assert state(led) == (6, 0, 0, 2, three_quarters)
    s = led.summary(T)
    assert (s.status, s.suspended, s.unsettled_event) == ("open", False, 3)

    rejected(led, stop_event(T, 6, 4, 0), "event_unsettled")  # T2: zero is not bust
    rejected(led, entry_event(T, 6, 4, 450, 50, -500), "event_unsettled")  # T3
    duplicate(led, e[5])  # T4
    # T5: same content, postings reordered and renumbered, different seq
    reshuffled = Event(T, 99, 3, "ENTRY", 0, (
        Posting(BANK, MTT_FEE, 250, 7),
        Posting(BANK, MTT_POOL, 2250, 3),
    ))
    duplicate(led, reshuffled)
    assert state(led) == (6, 0, 0, 2, three_quarters)

    feed(led, [e[6]])  # T6
    assert state(led) == (7, 0, 11000, 3, three_quarters)
    duplicate(led, e[6])  # T7
    assert led.summary(T).wins == 1

    feed(led, [e[7]])  # T8
    assert state(led) == (8, 0, 10500, 3, three_quarters)
    assert led.summary(T).unsettled_event == 4
    feed(led, [e[8]])  # T9
    assert state(led) == (9, 0, 10500, 4, three_quarters)
    feed(led, [e[9]])  # T10
    assert state(led) == (10, 0, 10500, 4, three_quarters)
    led.close()

    led = MttLedger(path)
    duplicate(led, e[5])  # T11: late resend after CLOSE is not after_close
    duplicate(led, reshuffled)
    rejected(led, entry_event(T, 10, 5, 450, 50, 10000), "after_close")  # T12
    assert state(led) == (10, 0, 10500, 4, three_quarters)
    s = led.summary(T)
    assert (s.status, s.net_cents, s.wins) == ("completed", 500, 1)
    # identical to the run that was never interrupted
    assert led.journal(T) == MB_JOURNAL
    assert led.balances(T) == MB_BALANCES
    led.close()


# --------------------------------------------------- crash and resend


class Crash(Exception):
    pass


def boom(_event):
    raise Crash


@pytest.mark.parametrize("cut", [5, 6])  # ENTRY 3 (two postings), PRIZE 3
def test_exception_before_commit_rolls_back_everything(path, cut):
    e = mb()
    led = MttLedger(path)
    feed(led, e[:cut])
    before = snap(led)
    led.before_commit = boom
    with pytest.raises(Crash):
        led.submit(e[cut])
    led.close()

    led = MttLedger(path)
    assert snap(led) == before  # no event, no posting, no balance change
    feed(led, e[cut:])  # replay applies the same event exactly once
    assert led.journal(T) == MB_JOURNAL
    assert led.balances(T) == MB_BALANCES
    assert state(led) == (10, 0, 10500, 4, Fraction(3, 4))
    led.close()


@pytest.mark.parametrize("cut", [5, 6])
def test_committed_but_unacknowledged_event_is_not_booked_twice(path, cut):
    e = mb()
    led = MttLedger(path)
    feed(led, e[:cut])
    led.after_commit = boom  # commit succeeds, the acknowledgement is lost
    with pytest.raises(Crash):
        led.submit(e[cut])
    led.close()

    led = MttLedger(path)
    assert led.summary(T).event_count == cut + 1
    duplicate(led, e[cut])
    feed(led, e[cut + 1:])
    assert led.journal(T) == MB_JOURNAL
    assert led.balances(T) == MB_BALANCES
    assert state(led) == (10, 0, 10500, 4, Fraction(3, 4))
    led.close()


def test_every_event_resent_twice_changes_nothing(led):
    for e in mb():
        assert led.submit(e).code == "accepted"
        duplicate(led, e)
    for e in mb():
        duplicate(led, e)
    assert led.journal(T) == MB_JOURNAL
    assert led.balances(T) == MB_BALANCES


# ------------------------------------------------- conflict branches


def assert_suspended(path, led, expected_state, t=T):
    """Suspension holds now and after closing and reopening the file."""
    for _ in range(2):
        assert state(led, t) == expected_state
        s = led.summary(t)
        assert (s.status, s.suspended, s.fault) == ("open", True, True)
        led.close()
        led = MttLedger(path)
    return led


def test_x1_entry_amount_changed_under_same_key(path):
    e = mb()
    led = MttLedger(path)
    feed(led, e[:6])
    fault(led, entry_event(T, 5, 3, 450, 50, 2000), "key_conflict")  # X1: 25 -> 5
    led = assert_suspended(path, led, (6, 1, 0, 2, Fraction(3, 4)))
    assert led.audit(T) == [("key_conflict", 3, "ENTRY", 5)]
    rejected(led, e[6], "suspended")  # X1': the normal 110 prize is not booked
    rejected(led, stop_event(T, 6, 4, 0), "suspended")
    assert state(led) == (6, 1, 0, 2, Fraction(3, 4))  # still one audit row
    duplicate(led, e[5])
    # suspended is neither bust nor finished
    s = led.summary(T)
    assert (s.status, s.unsettled_event) == ("open", 3)
    led.close()


def test_same_total_different_split_is_a_conflict(path):
    e = mb()
    led = MttLedger(path)
    feed(led, e[:6])  # booked as 22.50 + 2.50
    fault(led, entry_event(T, 5, 3, 2400, 100, 0), "key_conflict")  # 24 + 1, total 25
    led = assert_suspended(path, led, (6, 1, 0, 2, Fraction(3, 4)))
    assert led.journal(T)[5] == MB_JOURNAL[5]
    led.close()


def test_same_total_different_posting_count_is_a_conflict(led):
    e = mb()
    feed(led, e[:6])
    merged = Event(T, 5, 3, "ENTRY", 0, (Posting(BANK, MTT_POOL, 2500),))
    fault(led, merged, "key_conflict")
    wrong_account = Event(T, 5, 3, "ENTRY", 0, (
        Posting(BANK, MTT_POOL, 250), Posting(BANK, MTT_FEE, 2250),
    ))
    fault(led, wrong_account, "key_conflict")
    assert state(led) == (6, 2, 0, 2, Fraction(3, 4))  # two independent faults


@pytest.mark.parametrize(
    "conflicting",
    [
        prize_event(T, 6, 3, 1, 12500, 12500),  # amount 110 -> 125
        prize_event(T, 6, 3, 2, 11000, 11000),  # place 1 -> 2
    ],
)
def test_x2_prize_amount_or_place_changed(path, conflicting):
    e = mb()
    led = MttLedger(path)
    feed(led, e[:7])
    fault(led, conflicting, "key_conflict")  # X2
    led = assert_suspended(path, led, (7, 1, 11000, 3, Fraction(3, 4)))
    rejected(led, e[7], "suspended")  # X2'
    assert state(led) == (7, 1, 11000, 3, Fraction(3, 4))
    assert led.summary(T).wins == 1
    led.close()


def test_x3_conflict_after_close_keeps_the_finished_record(path):
    led = MttLedger(path)
    feed(led, mb())
    fault(led, prize_event(T, 6, 3, 1, 12500, 12500), "key_conflict")  # not after_close
    for _ in range(2):
        assert state(led) == (10, 1, 10500, 4, Fraction(3, 4))
        s = led.summary(T)
        assert (s.status, s.suspended, s.fault) == ("completed", False, True)
        assert led.journal(T) == MB_JOURNAL
        led.close()
        led = MttLedger(path)
    # the identical faulty resend is the same fault, not a second one
    fault(led, prize_event(T, 6, 3, 1, 12500, 12500), "key_conflict")
    assert led.summary(T).audit_count == 1
    led.close()


def test_x4_new_key_on_a_sequence_number_already_bound(path):
    e = mb()
    led = MttLedger(path)
    feed(led, e[:7])
    fault(led, entry_event(T, 5, 4, 450, 50, 10500), "seq_conflict")  # seq 5 is ENTRY 3
    led = assert_suspended(path, led, (7, 1, 11000, 3, Fraction(3, 4)))
    assert led.audit(T) == [("seq_conflict", 4, "ENTRY", 5)]
    rejected(led, e[7], "suspended")
    led.close()


def test_suspension_does_not_leak_into_other_trajectories(path):
    a, b = "mtt/a", "mtt/b"
    led = MttLedger(path)
    feed(led, mb(a)[:6])
    feed(led, mb(b)[:6])
    fault(led, entry_event(a, 5, 3, 450, 50, 2000), "key_conflict", a)
    led.close()

    led = MttLedger(path)
    rejected(led, mb(a)[6], "suspended", a)
    feed(led, mb(b)[6:])
    sa, sb = led.summary(a), led.summary(b)
    assert (sa.suspended, sa.fault, sa.event_count, sa.audit_count, sa.bank_cents) == (True, True, 6, 1, 0)
    assert (sb.suspended, sb.fault, sb.event_count, sb.audit_count, sb.bank_cents) == (False, False, 10, 0, 10500)
    assert (sb.status, sb.net_cents) == ("completed", 500)
    assert led.balances(b) == MB_BALANCES
    led.close()


# ------------------------------------------------------ other rejections


def test_rejections_leave_no_trace(led):
    e = mb()
    rejected_unknown = led.submit(e[1])
    assert (rejected_unknown.status, rejected_unknown.code) == ("rejected", "unknown_trajectory")
    feed(led, e[:1])
    rejected(led, e[2], "out_of_order")  # seq 2 while 1 is expected
    rejected(led, prize_event(T, 1, 1, 1, 0, 10000), "no_open_entry")
    rejected(led, entry_event(T, 1, 1, 4500, 500, 4999), "balance_mismatch")
    rejected(led, entry_event(T, 1, 1, 4400, 600, 5000), "fee_split_mismatch")
    rejected(led, entry_event(T, 1, 1, 2250, 250, 7500), "buyin_mismatch")
    rejected(led, entry_event(T, 1, 5, 450, 50, 9500), "beyond_schedule")
    rejected(led, entry_event(T, 1, 1, 5500, -500, 5000), "bad_amount")
    rejected(led, entry_event(T, 1, 1, 4500.0, 500, 5000), "bad_amount")
    rejected(led, close_event(T, 1, 5, 10000), "premature_close")
    feed(led, e[1:2])
    rejected(led, close_event(T, 2, 5, 5000), "event_unsettled")
    rejected(led, prize_event(T, 2, 1, 0, 0, 5000), "bad_place")
    rejected(led, prize_event(T, 2, 2, 1, 0, 5000), "no_open_entry")
    assert led.summary(T).event_count == 2


def test_open_rules(led):
    def code(event):
        return led.submit(event).code

    assert code(open_event(T, 10000, (), FEE_BPS)) == "bad_schedule"
    assert code(open_event(T, 10000, (5,), FEE_BPS)) == "bad_schedule"  # 0.5 cent fee
    assert code(open_event(T, 0, SCHEDULE, FEE_BPS)) == "bad_amount"
    with pytest.raises(KeyError):
        led.summary(T)
    assert code(open_event(T, 10000, SCHEDULE, FEE_BPS)) == "accepted"
    assert code(open_event(T, 10000, SCHEDULE, FEE_BPS)) == "duplicate_ignored"
    assert code(open_event(T, 20000, SCHEDULE, FEE_BPS)) == "key_conflict"
    s = led.summary(T)
    assert (s.bank_cents, s.event_count, s.audit_count, s.suspended) == (10000, 1, 1, True)


def test_full_schedule_fee_split_matches_the_agreed_quota(led):
    # 125 x 5 + 175 x 10 + 125 x 25 + 75 x 50 units = 9,250, split 90% / 10%.
    # Synthetic bankroll of 10,000 units so that all 500 events can be entered.
    schedule = (500,) * 125 + (1000,) * 175 + (2500,) * 125 + (5000,) * 75
    split = {500: (450, 50), 1000: (900, 100), 2500: (2250, 250), 5000: (4500, 500)}
    bank, seq = 1_000_000, 1
    feed(led, [open_event(T, bank, schedule, FEE_BPS)])
    for k, buyin in enumerate(schedule, start=1):
        pool, fee = split[buyin]
        bank -= buyin
        feed(led, [entry_event(T, seq, k, pool, fee, bank), prize_event(T, seq + 1, k, 9, 0, bank)])
        seq += 2
    feed(led, [close_event(T, seq, 501, bank)])
    assert led.balances(T) == {SEED: -1_000_000, BANK: 75_000, MTT_POOL: 832_500, MTT_FEE: 92_500}
    s = led.summary(T)
    assert (s.event_count, s.entered_events, s.total_spent_cents) == (1002, 500, 925_000)
    assert s.mean_net_units_per_planned_event == Fraction(-37, 2)  # -18.5 units per event


# ------------------------------------- first-review regressions (7957066433)


@pytest.mark.parametrize("bad", [None, False, 0.0, "", -1, 11000.0])
def test_missing_prize_is_not_booked_as_a_zero_prize(path, bad):
    e = mb()
    led = MttLedger(path)
    feed(led, e[:6])
    rejected(led, prize_event(T, 6, 3, 1, bad, 0), "bad_amount")
    led.close()

    led = MttLedger(path)
    assert state(led) == (6, 0, 0, 2, Fraction(3, 4))
    s = led.summary(T)
    assert (s.unsettled_event, s.wins, s.status) == (3, 0, "open")
    rejected(led, stop_event(T, 6, 4, 0), "event_unsettled")
    feed(led, [e[6]])  # the real 110 prize still books
    assert state(led) == (7, 0, 11000, 3, Fraction(3, 4))
    assert led.summary(T).wins == 1
    led.close()


@pytest.mark.parametrize("bad", [None, False, 0.0, "", -250])
def test_missing_fee_is_not_dropped_from_an_entry(led, bad):
    e = mb()
    feed(led, e[:5])
    rejected(led, entry_event(T, 5, 3, 2250, bad, 0), "bad_amount")
    rejected(led, entry_event(T, 5, 3, bad, 250, 0), "bad_amount")
    assert state(led) == (5, 0, 2500, 2, Fraction(3, 4))
    feed(led, [e[5]])
    assert led.journal(T)[5] == MB_JOURNAL[5]


def test_integer_zero_prize_is_still_legal(led):
    feed(led, mb()[:6])
    feed(led, [prize_event(T, 6, 3, 6, 0, 0)])
    assert state(led) == (7, 0, 0, 3, Fraction(1))


def read_summary_while_writer_commits(path, write):
    """Start `write` on a second connection after summary() has read the
    trajectory row and before it reads anything else. Returns the summary and
    whether the writer finished while that summary was still being read."""
    reader = MttLedger(path)
    go, done = threading.Event(), threading.Event()
    seen = {"trajectory_row": False, "fired": False, "writer_done_inside": None}

    def writer():
        go.wait()
        w = MttLedger(path)
        try:
            write(w)
        finally:
            w.close()
            done.set()

    def trace(sql):
        if seen["fired"]:
            return
        if "FROM trajectories" in sql:
            seen["trajectory_row"] = True
        elif seen["trajectory_row"]:
            seen["fired"] = True
            go.set()
            # A consistent reader holds its snapshot, so the writer cannot
            # finish here and this wait runs out; a reader without a snapshot
            # lets the commit through and mixes two states.
            seen["writer_done_inside"] = done.wait(0.5)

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
    after = reader.summary(T)
    reader.close()
    return s, seen["writer_done_inside"], after


def test_summary_is_one_snapshot_while_a_prize_is_committed(path):
    e = mb()
    led = MttLedger(path)
    feed(led, e[:6])
    led.close()

    def write(w):
        assert w.submit(e[6]).code == "accepted"

    s, writer_done_inside, after = read_summary_while_writer_commits(path, write)
    got = (s.event_count, s.settled_events, s.unsettled_event, s.bank_cents, s.wins)
    assert got in [(6, 2, 3, 0, 0), (7, 3, None, 11000, 1)]
    assert got == (6, 2, 3, 0, 0) and writer_done_inside is False
    # the writer completes once the read transaction is over
    assert (after.event_count, after.settled_events, after.unsettled_event, after.bank_cents, after.wins) == (
        7, 3, None, 11000, 1,
    )


def test_summary_is_one_snapshot_while_a_fault_is_recorded(path):
    led = MttLedger(path)
    feed(led, mb())
    led.close()

    def write(w):
        assert w.submit(prize_event(T, 6, 3, 1, 12500, 12500)).code == "key_conflict"

    s, writer_done_inside, after = read_summary_while_writer_commits(path, write)
    assert (s.fault, s.audit_count) in [(False, 0), (True, 1)]
    assert (s.fault, s.audit_count) == (False, 0) and writer_done_inside is False
    assert (after.fault, after.audit_count, after.event_count, after.bank_cents) == (True, 1, 10, 10500)


@pytest.mark.parametrize("closed", [False, True])
def test_same_conflict_under_other_sequence_numbers_is_one_fault(path, closed):
    e = mb()
    led = MttLedger(path)
    feed(led, e if closed else e[:6])  # event 3 booked as 2250 + 250
    for seq in (5, 99, 100):
        fault(led, entry_event(T, seq, 3, 2400, 100, 0), "key_conflict")
        led.close()
        led = MttLedger(path)
        assert led.summary(T).audit_count == 1
    assert led.audit(T) == [("key_conflict", 3, "ENTRY", 5)]  # first delivery kept
    # a different conflicting content is a second, independent fault
    fault(led, entry_event(T, 5, 3, 2300, 200, 0), "key_conflict")
    fault(led, entry_event(T, 77, 3, 2300, 200, 0), "key_conflict")
    led.close()
    led = MttLedger(path)
    assert led.audit(T) == [("key_conflict", 3, "ENTRY", 5), ("key_conflict", 3, "ENTRY", 5)]
    s = led.summary(T)
    assert (s.audit_count, s.event_count, s.bank_cents) == ((2, 10, 10500) if closed else (2, 6, 0))
    led.close()


def test_seq_conflict_still_names_the_occupied_number(led):
    e = mb()
    feed(led, e[:7])
    fault(led, entry_event(T, 3, 4, 450, 50, 10500), "seq_conflict")  # seq 3 is ENTRY 2
    assert led.audit(T) == [("seq_conflict", 4, "ENTRY", 3)]
    assert state(led) == (7, 1, 11000, 3, Fraction(3, 4))


@pytest.mark.parametrize("extra", [{"fee_bps": 0}, {"schedule_cents": (10,)}])
def test_config_fields_are_refused_outside_open(path, extra):
    e = mb()
    led = MttLedger(path)
    feed(led, e[:5])
    rejected(led, dataclasses.replace(e[5], **extra), "config_on_non_open")
    led.close()

    led = MttLedger(path)
    s = led.summary(T)
    assert (s.event_count, s.audit_count, s.bank_cents, s.fault, s.suspended) == (5, 0, 2500, False, False)
    feed(led, [e[5]])  # the plain ENTRY books once
    duplicate(led, e[5])
    # carried on a resend of a booked key it is a changed content
    fault(led, dataclasses.replace(e[5], **extra), "key_conflict")
    assert state(led) == (6, 1, 0, 2, Fraction(3, 4))
    led.close()
