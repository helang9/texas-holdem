"""D02-03H: before anything is booked, check the PRIZE events of a tournament's last hand, the winner's included.

Scope (Issue #1, comment 8058609700): a pure check on synthetic input,
offline, with virtual whole cents. No ledger is read or written, nothing is
booked and no other table is looked at.

`check_prizes` (D02-03B) pays the players knocked out in a hand and refuses
any event for a player still in the tournament. That stays as it is. In the
last hand it leaves the winner unpaid: the knockouts can be booked and found
complete while the first prize is still in the pool. This entry is for that
one hand, and takes the whole set of events at once.

Input: as `check_prizes` takes it. The hand (players left, button, seats
with chips before and after, prize table), a `SeatBinding` for every seat
dealt in, given independently of the events, and the events proposed.

1. The hand must be acceptable to `bust_prizes` (D02-03A), chips conserved.
2. It must be the last hand: the players left in the whole tournament are
   exactly those dealt in here (`players_elsewhere` otherwise), and when it
   is settled exactly one seat has chips (`several_left` otherwise).
3. That seat is the winner. It takes first place alone and the first prize
   of the table given, or nothing if the table is empty. Who the winner is
   comes from the chips only, never from the events.
4. The others are placed and paid as `bust_prizes` does it, which with
   everybody at this table starts them at second place: more chips before
   the hand is a better place, equal chips share places and their prizes,
   odd cents going clockwise from the button's left within the group.
5. Bindings are checked as in D02-03B. Every seat has exactly one event, a
   prize of zero included; each is checked as in D02-03B against its
   binding, the first place of its range, its single posting from the pool
   (none for zero) and its bankroll afterwards.
6. The prizes passed are added up again and must equal the table's prizes
   for places 1 to N, places beyond the table paying nothing.

One fault is reported, with a stable code and a place naming the seat
(`winner[seat=n]` or `busts[seat=n]`), in this order: the hand; the last
hand's two conditions; the bindings; events of unknown accounts; by place,
the winner first, a missing or repeated event; by place the fields of each
event. Then nothing at all is passed. The order of events and bindings makes
no difference. The input is not changed.

Not decided here: the formal prize table, and where an odd cent goes when
players at different tables go out together. Those are the owner's.
"""

from dataclasses import dataclass

from .mtt_busts import Bust, bust_prizes
from .mtt_ledger import Event
from .mtt_prize_check import CheckedPrize, _bindings_error, _event_error, _seat


@dataclass(frozen=True)
class FinalCheck:
    """With `ok` false nothing is passed: no prizes and no total."""

    ok: bool
    code: str = "ok"
    path: str = ""
    prizes: tuple[CheckedPrize, ...] = ()  # the winner first, then by place, by seat within a shared range
    total_cents: int | None = None  # what the last hand pays out between all its players


def check_final_hand(remaining, button, seats, prizes, bindings, events) -> FinalCheck:
    """See the module text."""
    hand = bust_prizes(remaining, button, seats, prizes)
    if not hand.ok:
        return FinalCheck(False, hand.code, hand.path)
    if remaining != len(seats):  # more is refused above; fewer means players at other tables
        return FinalCheck(False, "players_elsewhere", "remaining")
    left = [seat for seat, _, after in seats if after > 0]
    if len(left) != 1:  # conserved chips are somewhere, so never none
        return FinalCheck(False, "several_left", "seats")
    due = [("winner", Bust(left[0], 1, 1, prizes[0] if prizes else 0))]
    due += [("busts", bust) for bust in hand.busts]

    by_seat = _bindings_error(bindings, {entry[0] for entry in seats})
    if type(by_seat) is tuple:
        return FinalCheck(False, *by_seat)
    if type(events) not in (list, tuple) or any(
            type(event) is not Event or type(event.trajectory_id) is not str for event in events):
        return FinalCheck(False, "bad_events", "events")
    seat_of = {binding.trajectory_id: seat for seat, binding in by_seat.items()}
    given = {}
    for event in events:
        if event.trajectory_id not in seat_of:
            return FinalCheck(False, "event_unknown", "events")
        given.setdefault(seat_of[event.trajectory_id], []).append(event)
    for role, bust in due:
        if bust.seat not in given:
            return FinalCheck(False, "prize_missing", f"{role}[{_seat(bust.seat)}]")
        if len(given[bust.seat]) > 1:
            return FinalCheck(False, "duplicate_event", f"{role}[{_seat(bust.seat)}]")
    passed = []
    for role, bust in due:
        binding = by_seat[bust.seat]
        if error := _event_error(given[bust.seat][0], binding, bust):
            return FinalCheck(False, error[0], f"{role}[{_seat(bust.seat)}].{error[1]}")
        passed.append(CheckedPrize(bust.seat, binding.trajectory_id, bust.first_place, bust.last_place,
                                   bust.prize_cents, binding.bank_cents + bust.prize_cents))
    total = sum(prize.prize_cents for prize in passed)
    if total != sum(prizes[:remaining]) or len(passed) != remaining:
        return FinalCheck(False, "prizes_do_not_add_up", "prizes")
    return FinalCheck(True, "ok", "", tuple(passed), total)
