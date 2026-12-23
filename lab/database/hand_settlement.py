"""Settlement of one recorded hand, worked out again without the engine.

`settle_record` takes the opening inputs and the history of a record that has
already passed the replay check: starting stacks, button, rules, the original
deck order, forced bets and voluntary actions. From these alone it derives
what each seat put in, who folded, the uncalled chips that go back, the pots
layer by layer, the rake, the net payout and the final stacks.

It does not use the engine's `Hand`, `side_pot.settle` or any ledger pot
function, and it never reads the record's own `seats`, `rake` or `board`, so
its result is a second piece of evidence and not the first one repeated.
Showdowns are ranked with PokerKit directly. Whether an action was legal is
not judged here.

`compare` then sets a settlement against the results written in a record and
names the first difference by hand, seat and field. Nothing is changed or
repaired. Results carry chip amounts, codes and places only: no cards, no
seed, no record text. For the offline referee.

Rules applied (Issue #1, comment 7927358466): chips nobody could match go back
before anything else; rake is taken only if the flop was dealt, on the
cumulative contested pot, rounded down once and capped across all layers, each
layer paying the increase; a split pot's odd chips go one each clockwise from
the seat left of the button.
"""

from dataclasses import dataclass

from pokerkit import StandardHighHand

from .hand_record import Verdict

_FIELDS = ("contributed", "refunded", "won", "stack_after")


@dataclass(frozen=True)
class Layer:
    gross: int
    rake: int
    eligible: tuple[int, ...]
    winners: tuple[int, ...]


@dataclass(frozen=True)
class Settlement:
    hand_no: int
    saw_flop: bool
    cards_on_board: int
    folded: tuple[int, ...]
    contributed: tuple[int, ...]
    refunded: tuple[int, ...]
    won: tuple[int, ...]  # net of rake
    rake: int
    layers: tuple[Layer, ...]
    expected_after_cents: tuple[int, ...]


def _deal(deck: list[str], seats: int, button: int):
    """One card at a time from the small blind, twice round; burn before flop, turn and river."""
    first = (button + 1) % seats if seats > 2 else button  # heads-up the button is the small blind
    holes = [[] for _ in range(seats)]
    cards = iter(deck)
    for _ in range(2):
        for k in range(seats):
            holes[(first + k) % seats].append(next(cards))
    board = []
    for count in (3, 1, 1):
        next(cards)  # burn
        board += [next(cards) for _ in range(count)]
    return holes, board


def settle_record(record: dict) -> Settlement:
    stacks = record["stacks"]
    seats = len(stacks)
    button = record["button"]
    steps = record["forced"] + record["actions"]

    contributed = [0] * seats
    for step in steps:
        contributed[step["seat"]] += step["amount"]
    folded = {step["seat"] for step in record["actions"] if step["action"] == "fold"}
    live = [i for i in range(seats) if i not in folded]

    # With two or more seats left the board runs out to the river. Otherwise
    # only the streets that were reached before the last fold were dealt.
    last_street = max((step["street"] for step in record["actions"]), default=0)
    cards_on_board = 5 if len(live) > 1 else (last_street + 2 if last_street else 0)
    saw_flop = cards_on_board >= 3

    strength = {}
    if len(live) > 1:
        holes, board = _deal(record["deck"], seats, button)
        for i in live:
            strength[i] = StandardHighHand.from_game("".join(holes[i]), "".join(board))

    rules = record["rules"]
    refunded, won, layers = [0] * seats, [0] * seats, []
    contested = taken = previous = 0
    for level in sorted(set(contributed) - {0}):
        members = [i for i in range(seats) if contributed[i] >= level]
        amount = (level - previous) * len(members)
        previous = level
        if len(members) == 1:
            refunded[members[0]] += amount  # nobody could match this part
            continue
        eligible = [i for i in members if i not in folded]
        if len(live) > 1:
            best = max(strength[i] for i in eligible)
            winners = [i for i in eligible if strength[i] == best]
        else:
            winners = eligible
        winners.sort(key=lambda i: (i - button - 1) % seats)  # clockwise from left of the button
        contested += amount
        rake = 0
        if saw_flop:
            rake = min(rules["cap"], contested * rules["rake_bps"] // 10000) - taken
            taken += rake
        share, odd = divmod(amount - rake, len(winners))
        for place, i in enumerate(winners):
            won[i] += share + (place < odd)
        layers.append(Layer(amount, rake, tuple(sorted(eligible)), tuple(winners)))

    after = tuple(s - c + r + w for s, c, r, w in zip(stacks, contributed, refunded, won))
    return Settlement(
        record["hand_no"], saw_flop, cards_on_board, tuple(sorted(folded)),
        tuple(contributed), tuple(refunded), tuple(won), taken, tuple(layers), after,
    )


def compare(record: dict, settlement: Settlement) -> Verdict:
    """First difference between a settlement and the results written in `record`."""
    place = f"hand[{settlement.hand_no}]"
    if record["hand_no"] != settlement.hand_no:
        return Verdict(False, "other_hand", place)
    rows = record["seats"]
    if len(rows) != len(settlement.expected_after_cents):
        return Verdict(False, "settlement_mismatch", f"{place}.seats")
    expected = zip(settlement.contributed, settlement.refunded, settlement.won,
                   settlement.expected_after_cents)
    for seat, values in enumerate(expected):
        # the row must say which seat it is for; rows are not sorted or re-keyed
        if type(rows[seat]) is not dict or type(rows[seat].get("seat")) is not int \
                or rows[seat]["seat"] != seat:
            return Verdict(False, "settlement_mismatch", f"{place}.seats[{seat}].seat")
        for name, value in zip(_FIELDS, values):
            got = rows[seat].get(name)
            if type(got) is not int or got != value:
                return Verdict(False, "settlement_mismatch", f"{place}.seats[{seat}].{name}")
    if type(record["rake"]) is not int or record["rake"] != settlement.rake:
        return Verdict(False, "settlement_mismatch", f"{place}.rake")
    if len(record["board"]) != settlement.cards_on_board:
        return Verdict(False, "settlement_mismatch", f"{place}.board")
    return Verdict(True)


def check_record(record: dict) -> Verdict:
    return compare(record, settle_record(record))
