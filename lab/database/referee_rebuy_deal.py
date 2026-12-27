"""D02-04I: a fixed-seat cash game dealt on after a seat is emptied, by a full rebuy from that seat's own money.

Issue #1, comment 8094394960. `deal_session` (D02-04G) stops where a seat has
no chips, and the rebuy check of the cash-game chain can only read hands that
already exist. `deal_rebuy_session` opens the next hand itself: in memory,
from each seat's checked closing stack and what that seat still holds away
from the table. Synthetic hands and virtual cents only.

It is given the table, for each seat (total starting bankroll, full buy-in),
the first button, the rules, a finite list of deal seeds and the trusted
referee of D02-04G. Both figures of a seat are whole numbers, not bools, with
0 < buy-in <= bankroll <= 2**63 - 1. The opening, the funding and every seed
are checked before the referee is called at all. A seat starts with its
buy-in at the table and the rest away from it. The referee is given one
hand's values and nothing else: no balance away from the table, no later seed.

Only when another hand is to be dealt: a seat with chips carries them as they
are; a seat with none buys in again for exactly its full buy-in out of its
own balance. Seats are looked at in seat order, and nobody is charged until
every empty seat can pay: the first that cannot stops everything with
`rebuy_unaffordable`, the hand not opened and the seat, no later call, and
neither hands nor rebuys returned. A seat emptied by the last hand buys
nothing and the run is complete. After every hand the money away from the
table, the stacks and all rake so far must add up to the bankrolls the run
started with.

A complete run gives the hands, each checked with `audit_record`, and every
rebuy with hand, seat, amount and the balance before and after. Nothing here
reads or writes a store or a ledger; no top-up, no stop and no score is
made. What happens when no opponent is left, who fills a seat and whose
money a rebuy may be is not decided here. Printing a result shows no card, no
seed, no amount and no record.
"""

from dataclasses import dataclass, field

from .referee_deal import COMPLETE, REJECTED, _fixed, _one_hand, _plan_error

_INT64 = 2**63 - 1


@dataclass(frozen=True)
class Rebuy:
    hand_no: int  # the hand the seat buys in for
    seat: int
    amount_cents: int
    bank_before_cents: int
    bank_after_cents: int


@dataclass(frozen=True)
class RebuyDealt:
    """`hands`, `rebuys` and the three totals are given only with `complete`.

    In a refusal `hand_no` is the hand at fault or not opened and `seat` the
    seat whose funding is wrong or who cannot pay; both None where neither applies.
    """

    status: str
    code: str
    hand_no: int | None = None
    seat: int | None = None
    hands: tuple = field(default=(), repr=False)  # they hold the seeds: never printed
    rebuys: tuple[Rebuy, ...] = field(default=(), repr=False)
    bank_cents: tuple[int, ...] | None = field(default=None, repr=False)  # away from the table, after the last hand
    table_cents: tuple[int, ...] | None = field(default=None, repr=False)
    rake_cents: int | None = field(default=None, repr=False)


def _refused(code, hand_no=None, seat=None):
    return RebuyDealt(REJECTED, code, hand_no, seat)


def _funding_error(funding):
    """The seat whose two figures are not a bankroll and a buy-in out of it; -1 for the list itself; or None."""
    if type(funding) not in (list, tuple):
        return -1
    for seat, pair in enumerate(funding):
        if (type(pair) not in (list, tuple) or len(pair) != 2 or any(type(x) is not int for x in pair)
                or not 0 < pair[1] <= pair[0] <= _INT64):
            return seat
    return None


def deal_rebuy_session(table, funding, button, rules, seeds, deal) -> RebuyDealt:
    """Deal one hand for each seed, emptied seats buying in again in full; every hand and rebuy, or none."""
    if (seat := _funding_error(funding)) is not None:
        return _refused("bad_funding", None, None if seat < 0 else seat)
    buyin = [pair[1] for pair in funding]
    bank = [pair[0] - pair[1] for pair in funding]
    total = sum(pair[0] for pair in funding)
    seeds = _fixed(seeds)  # taken once: the list given is not read again
    if found := _plan_error(table, buyin, button, rules, seeds, deal):
        return _refused(*found)

    stacks, rake, hands, rebuys = list(buyin), 0, [], []
    for number, seed in enumerate(seeds, 1):
        empty = [seat for seat, chips in enumerate(stacks) if chips == 0]
        for seat in empty:  # nobody is charged until all of them can pay
            if bank[seat] < buyin[seat]:
                return _refused("rebuy_unaffordable", number, seat)
        for seat in empty:
            rebuys.append(Rebuy(number, seat, buyin[seat], bank[seat], bank[seat] - buyin[seat]))
            bank[seat], stacks[seat] = bank[seat] - buyin[seat], buyin[seat]
        dealt = _one_hand(table, number, stacks, button, rules, seed, deal)
        if type(dealt) is str:
            return _refused(dealt, number)
        hand, stacks, taken = dealt
        rake += taken
        if sum(bank) + sum(stacks) + rake != total:
            return _refused("chips_not_conserved", number)
        hands.append(hand)
        button = (button + 1) % len(stacks)
    return RebuyDealt(COMPLETE, COMPLETE, None, None, tuple(hands), tuple(rebuys), tuple(bank), tuple(stacks), rake)
