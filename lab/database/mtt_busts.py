"""D02-03A: places and prizes of the players knocked out of a tournament in one hand at one table.

Scope (Issue #1, comment 8036523175): a pure calculation on synthetic input,
offline, with virtual whole cents. Nothing is read from or written to any
ledger. Only one table and one hand are looked at, with no player going out
at another table at the same time.

Input:

- `remaining`: players left in the whole tournament before the hand (N);
- `button`: the seat number of the button at this table;
- `seats`: for every player dealt in at this table, (seat number, chips
  before antes and blinds are taken, chips after the hand is settled). Seat
  numbers are stable; an empty seat is simply not listed;
- `prizes`: the prize of each place, first place first. Places beyond the
  table pay nothing.

The e players who end with nothing take places N - e + 1 to N. Whoever began
the hand with more chips is placed higher. Players who began with the same
chips share the places they occupy between them: each is given the same
range, and the next group starts after it. A group's prize is the sum for
the places it occupies, divided equally in whole cents; the cents left over
go one each to members of that group only, in clockwise order starting from
the seat on the button's left, clockwise being increasing seat number with
wrap-around. Nobody still in the tournament is paid anything here.

The answer lists only the players knocked out, each with seat, place range
and prize (a prize of zero is still listed), best place first and by seat
within a group. Before it is returned the prizes are added up again and must
equal the prizes of the places occupied. Input that is not acceptable is
refused with a code and a place and no prizes at all. The input is not
changed, and its order does not matter.

Chips and prizes are different things: chips at the table are conserved by
the hand (a tournament takes no rake from a pot), prizes come from the table
given here.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Bust:
    seat: int
    first_place: int  # the range is first_place..last_place; equal for a player placed alone
    last_place: int
    prize_cents: int


@dataclass(frozen=True)
class BustPrizes:
    """With `ok` false there are no busts and no total."""

    ok: bool
    code: str = "ok"
    path: str = ""
    busts: tuple[Bust, ...] = ()
    total_cents: int | None = None  # what the hand's knockouts are paid between them


def _whole(value, least=0) -> bool:
    """A whole number of at least `least`; True, 1.0 and "1" are not whole numbers."""
    return type(value) is int and value >= least


def _input_error(remaining, button, seats, prizes):
    if not _whole(remaining, 1):
        return "bad_remaining", "remaining"
    if not _whole(button):
        return "bad_button", "button"
    if type(seats) not in (list, tuple):
        return "bad_seats", "seats"
    seen = set()
    for i, entry in enumerate(seats):
        if type(entry) not in (list, tuple) or len(entry) != 3:
            return "bad_seats", f"seats[{i}]"
        seat, before, after = entry
        if not _whole(seat):
            return "bad_seats", f"seats[{i}].seat"
        if not _whole(before, 1):  # a player dealt in has chips; an empty seat is not listed
            return "bad_seats", f"seats[{i}].before"
        if not _whole(after):
            return "bad_seats", f"seats[{i}].after"
        if seat in seen:
            return "duplicate_seat", f"seats[{i}].seat"
        seen.add(seat)
    if type(prizes) not in (list, tuple):
        return "bad_prizes", "prizes"
    for i, prize in enumerate(prizes):
        if not _whole(prize):
            return "bad_prizes", f"prizes[{i}]"
    if len(seats) < 2:
        return "too_few_players", "seats"
    if len(seats) > remaining:
        return "players_exceed_remaining", "remaining"
    if sum(entry[1] for entry in seats) != sum(entry[2] for entry in seats):
        return "chips_not_conserved", "seats"
    return None


def bust_prizes(remaining, button, seats, prizes) -> BustPrizes:
    """See the module text. Whole cents in, whole cents out."""
    if error := _input_error(remaining, button, seats, prizes):
        return BustPrizes(False, *error)
    out = [(seat, before) for seat, before, after in seats if after == 0]
    # conserved chips are all somewhere: with players dealt in, at least one of them still has some

    def prize(place):
        return prizes[place - 1] if place <= len(prizes) else 0

    ring = max([button] + [seat for seat, _, _ in seats]) + 1

    def clockwise(seat):
        """0 for the seat on the button's left, counting on round the table."""
        return (seat - button - 1) % ring

    busts, owed = [], 0
    place = remaining - len(out) + 1
    for chips in sorted({before for _, before in out}, reverse=True):
        group = sorted((seat for seat, before in out if before == chips), key=clockwise)
        first, last = place, place + len(group) - 1
        pool = sum(prize(p) for p in range(first, last + 1))
        share, odd = divmod(pool, len(group))
        busts += [Bust(seat, first, last, share + (1 if i < odd else 0)) for i, seat in enumerate(group)]
        owed += pool
        place = last + 1
    busts.sort(key=lambda bust: (bust.first_place, bust.seat))
    total = sum(bust.prize_cents for bust in busts)
    if total != owed or place != remaining + 1:  # checked again, seat by seat, before anything is given out
        return BustPrizes(False, "prizes_do_not_add_up", "busts")
    return BustPrizes(True, "ok", "", tuple(busts), total)
