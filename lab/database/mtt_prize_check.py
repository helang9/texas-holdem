"""D02-03B: before anything is booked, check the PRIZE events of one hand's knockouts seat by seat.

Scope (Issue #1, comment 8038105923): a pure check on synthetic input,
offline, with virtual whole cents. No ledger is read or written. A ledger of
one player's account cannot tell who at the table an odd cent belonged to;
this check can, because it is given the hand.

Input:

- the hand as `bust_prizes` (D02-03A) takes it: players left, button, seats
  with chips before and after, prize table;
- `bindings`: for every seat dealt in, given independently of the events, a
  `SeatBinding` with its account (trajectory), the planned tournament number
  it is playing, the sequence number its next event must carry, and its
  bankroll after paying the entry;
- `events`: the ledger events proposed for this hand, each for the first time.

What is expected is worked out by `bust_prizes` from the hand alone; nothing
about bindings, places or amounts is read back out of the events. Then:

- bindings and seats dealt in correspond one to one, and no account is bound
  twice;
- each player knocked out has exactly one event and nobody else has any;
- each event is a PRIZE for the bound account, tournament number and
  sequence number, carries no OPEN configuration, gives as its place the
  first place of the range the player occupies, pays the prize as a single
  posting from the pool to the bankroll (no posting at all for a prize of
  zero, though the event must still be there), and leaves the bankroll at
  what it was after the entry plus the prize. No fee is taken again.

The order of the events, the order of the bindings and a posting's line
number make no difference, to the answer or to which fault is reported. One
fault is reported, with a stable code and a place naming the seat, never a
position in the input: first the hand, then the bindings in the order given
at `_bindings_error`, then events of unknown accounts, then by seat from the
lowest an event for a survivor, then by place a missing or repeated event,
then by place the fields of each event. Then nothing at all is passed. A
seat number of more than 63 bits is not written out in a place. The input is not changed. This is not a resend
check: what the ledger does with an event it has already booked is its own
business.
"""

from dataclasses import dataclass
from itertools import pairwise

from .mtt_busts import bust_prizes
from .mtt_ledger import BANK, MTT_POOL, PRIZE, Event, Posting


@dataclass(frozen=True)
class SeatBinding:
    seat: int
    trajectory_id: str
    unit_index: int  # the planned tournament being played, counted from 1
    next_seq: int  # the sequence number the account's next event must carry
    bank_cents: int  # the bankroll after the entry was paid


@dataclass(frozen=True)
class CheckedPrize:
    seat: int
    trajectory_id: str
    first_place: int
    last_place: int
    prize_cents: int
    bank_after_cents: int


@dataclass(frozen=True)
class PrizeCheck:
    """With `ok` false nothing is passed: `prizes` is empty."""

    ok: bool
    code: str = "ok"
    path: str = ""
    prizes: tuple[CheckedPrize, ...] = ()  # best place first, by seat within a shared range


def _whole(value, least=0) -> bool:
    return type(value) is int and value >= least


def _seat(seat) -> str:
    """A seat as it is written in a place. A number too long to print safely is not printed."""
    return f"seat={seat}" if seat < 2**63 else "seat=over-63-bits"


BINDING_FIELDS = (  # checked in this order
    ("trajectory_id", lambda value: type(value) is str and value != ""),
    ("unit_index", lambda value: _whole(value, 1)),
    ("next_seq", lambda value: _whole(value, 2)),  # an account has opened and entered before it can be paid
    ("bank_cents", _whole),
)


def _bindings_error(bindings, dealt):
    """The bindings by seat, or the first fault as (code, place).

    Which fault is first does not depend on the order the bindings come in:
    1. the shape of the whole, and of each binding with its seat number;
    2. the lowest seat bound more than once;
    3. the lowest seat bound but not dealt in;
    4. the lowest seat dealt in but not bound;
    5. by seat from the lowest, the fields in the order of BINDING_FIELDS;
    6. the lowest seat whose account is also bound to a lower seat.
    """
    if type(bindings) not in (list, tuple):
        return "bad_bindings", "bindings"
    if any(type(binding) is not SeatBinding or not _whole(binding.seat) for binding in bindings):
        return "bad_bindings", "bindings"
    seats = sorted(binding.seat for binding in bindings)
    for seat, following in pairwise(seats):
        if seat == following:
            return "duplicate_binding", f"bindings[{_seat(seat)}]"
    for seat in seats:
        if seat not in dealt:
            return "binding_unknown", f"bindings[{_seat(seat)}]"
    for seat in sorted(dealt):
        if seat not in seats:
            return "binding_missing", f"seats[{_seat(seat)}]"
    by_seat = {binding.seat: binding for binding in bindings}
    for seat in seats:
        for field, fits in BINDING_FIELDS:
            if not fits(getattr(by_seat[seat], field)):
                return "bad_bindings", f"bindings[{_seat(seat)}].{field}"
    owners = set()
    for seat in seats:
        if by_seat[seat].trajectory_id in owners:
            return "trajectory_reused", f"bindings[{_seat(seat)}].trajectory_id"
        owners.add(by_seat[seat].trajectory_id)
    return by_seat


def _event_error(event, binding, bust):
    """The first thing wrong with one player's event, as (code, field), or None."""
    if event.type != PRIZE:
        return "wrong_type", "type"
    if event.schedule_cents is not None or event.fee_bps is not None:
        return "open_configuration", "schedule_cents" if event.schedule_cents is not None else "fee_bps"
    if type(event.unit_index) is not int or event.unit_index != binding.unit_index:
        return "wrong_unit", "unit_index"
    if type(event.seq) is not int or event.seq != binding.next_seq:
        return "wrong_seq", "seq"
    if type(event.place) is not int or event.place != bust.first_place:
        return "wrong_place", "place"
    lines = event.postings
    if type(lines) is not tuple or any(type(line) is not Posting for line in lines):
        return "wrong_posting", "postings"
    if len(lines) != (1 if bust.prize_cents else 0):
        return "wrong_posting", "postings"
    for line in lines:
        if (line.payer, line.payee) != (MTT_POOL, BANK):
            return "wrong_posting", "postings[0].accounts"
        if type(line.amount_cents) is not int or line.amount_cents != bust.prize_cents:
            return "wrong_posting", "postings[0].amount_cents"
    if type(event.bank_after_cents) is not int or event.bank_after_cents != binding.bank_cents + bust.prize_cents:
        return "wrong_balance", "bank_after_cents"
    return None


def check_prizes(remaining, button, seats, prizes, bindings, events) -> PrizeCheck:
    """See the module text."""
    expected = bust_prizes(remaining, button, seats, prizes)
    if not expected.ok:  # the hand itself is not acceptable: its code and place
        return PrizeCheck(False, expected.code, expected.path)
    by_seat = _bindings_error(bindings, {entry[0] for entry in seats})
    if type(by_seat) is tuple:
        return PrizeCheck(False, *by_seat)
    if type(events) not in (list, tuple) or any(
            type(event) is not Event or type(event.trajectory_id) is not str for event in events):
        return PrizeCheck(False, "bad_events", "events")

    seat_of = {binding.trajectory_id: seat for seat, binding in by_seat.items()}
    busts = {bust.seat: bust for bust in expected.busts}
    given = {}
    for event in events:
        if event.trajectory_id not in seat_of:
            return PrizeCheck(False, "event_unknown", "events")
        given.setdefault(seat_of[event.trajectory_id], []).append(event)
    for seat in sorted(given):
        if seat not in busts:  # still in the tournament: paid nothing in this hand
            return PrizeCheck(False, "survivor_event", f"seats[{_seat(seat)}]")
    for bust in expected.busts:
        if bust.seat not in given:
            return PrizeCheck(False, "prize_missing", f"busts[{_seat(bust.seat)}]")
        if len(given[bust.seat]) > 1:
            return PrizeCheck(False, "duplicate_event", f"busts[{_seat(bust.seat)}]")
    passed = []
    for bust in expected.busts:
        binding = by_seat[bust.seat]
        if error := _event_error(given[bust.seat][0], binding, bust):
            return PrizeCheck(False, error[0], f"busts[{_seat(bust.seat)}].{error[1]}")
        passed.append(CheckedPrize(bust.seat, binding.trajectory_id, bust.first_place, bust.last_place,
                                   bust.prize_cents, binding.bank_cents + bust.prize_cents))
    return PrizeCheck(True, "ok", "", tuple(passed))
