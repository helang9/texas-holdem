"""D02-04I against the rebuy check of the cash-game chain (#20).

The missing `lab/database/*.py` of #20 are not part of this branch; without
them this module is skipped. In a throw-away copy with them added, every run
dealt in memory is written hand by hand through `submit_hand` (D02-04B) into a
temporary source, the file is reopened, and `cash_rebuy.check_rebuys` is asked
for the rebuys and balances it finds there. Both journal modes.
"""

from dataclasses import astuple

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
cash_rebuy = pytest.importorskip("database.cash_rebuy", reason="database/cash_rebuy.py of #20 is not in this branch")

from database.cash_feed import FeedPlan

from .test_referee_lookup_store import filled
from .test_referee_rebuy_deal import (
    LONG,
    RUNS,
    TABLE,
    TWO,
    refused,
    run,
    texts,
    with_bank,
)
from .test_referee_resume_store import texts as stored
from .test_referee_submit_store import JOURNALS, opened

RULES = (("sb", 100), ("bb", 200), ("ante", 0), ("rake_bps", 500), ("cap", 600))


@pytest.fixture
def file(tmp_path):
    return str(tmp_path / "hands.db")


def check(file, funding, hands):
    plan = FeedPlan("S", "T", hands, RULES, tuple((i, f"P{i}") for i in range(len(funding))), 2)
    store = opened(file)
    try:
        return cash_rebuy.check_rebuys(store, plan, tuple(funding))
    finally:
        store.close()


@JOURNALS
@RUNS
def test_the_chain_finds_in_the_stored_hands_the_rebuys_and_balances_dealt(file, journal, case):
    found, _ = run(*case)
    filled(file, journal, *found.hands)
    assert stored(file) == texts(found)
    read = check(file, case[0], len(found.hands))
    assert (read.ok, read.code, read.hands) == (True, "ok", len(found.hands))
    assert [astuple(r) for r in read.rebuys] == [astuple(r) for r in found.rebuys] != []
    assert (read.bank_cents, read.table_cents, read.rake_cents) == (found.bank_cents, found.table_cents, found.rake_cents)
    assert read.start_total_cents == sum(pair[0] for pair in case[0])
    assert read.net_cents == tuple(b + t - pair[0] for b, t, pair in zip(found.bank_cents, found.table_cents, case[0]))


@JOURNALS
@pytest.mark.parametrize("case, seat, cents, hand", [(TWO, 1, 399, 2), (LONG, 1, 599, 3), (TABLE, 5, 399, 2)],
                         ids=["two", "long", "table"])
def test_where_the_generator_stops_for_want_of_money_the_chain_refuses_the_same_hand_and_seat(file, journal, case, seat, cents, hand):
    short = with_bank(case, seat, cents)
    assert run(*short)[0] == refused("rebuy_unaffordable", hand, seat)
    funded, _ = run(*case)  # the hands as dealt with the money there, read with the money short
    filled(file, journal, *funded.hands)
    read = check(file, short[0], len(funded.hands))
    assert (read.ok, read.code, read.path) == (False, "rebuy_unaffordable", f"hand[{hand}].stacks[{seat}]")


@JOURNALS
def test_a_shorter_plan_of_the_same_run_is_a_whole_run_for_the_chain_too(file, journal):
    short = with_bank(LONG, 1, 599)
    found, _ = run(short[0], short[1], short[2][:2], short[3])
    filled(file, journal, *found.hands)
    read = check(file, short[0], 2)
    assert read.ok and [astuple(r) for r in read.rebuys] == [astuple(r) for r in found.rebuys]
    assert (read.bank_cents, read.table_cents, read.rake_cents) == ((0, 199), (560, 0), 40)
