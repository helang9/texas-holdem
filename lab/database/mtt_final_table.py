"""D02-03I: before a tournament's last hand is booked, read the ledger and check every seat against it.

Scope (Issue #1, comment 8059955100): offline, virtual whole cents, one
writer, the tournament ledger (D02-01A) with its schema as it is, on a plain
connection of its own. This entry only reads. It books nothing and repairs
nothing; the pool of the whole tournament and other tables are not looked at.

`check_final_hand` (D02-03H) compares the events with what the caller says
about each seat. Two things it cannot know are added here.

1. `check_final_hand` is called first; if it refuses, its answer is returned
   as it is.
2. The winner must have begun the hand with at least as many chips as each
   opponent (`winner_short`, at `winner[seat=n].before`). A player can only
   win from each opponent what he put in himself, so with no rake a winner
   who began with fewer chips than some opponent leaves that opponent the
   difference, and the tournament is not over. Equal chips are enough; the
   winner need not cover the others taken together. This is a necessary
   condition only: the hand is not played again here.
   Neither of these two refusals sends a statement to the ledger.
3. Then every seat, the winner and those paid nothing included, is checked
   against one snapshot of the six tables of the main database exactly as
   `check_table` (D02-03C, D02-03G) checks a seat: the account, its state,
   no prize already booked, the tournament, the sequence numbers, the
   balance after the entry and the bankroll, and nothing standing where its
   next event will go. Seats are taken from the lowest. The first fault is
   given as there, with no prizes and no total. A caller's transaction is
   not read in and not ended.
4. Only if every seat passes is the answer of `check_final_hand` returned.

What was read is true at the time of reading. Nothing here makes the
bookings that follow all happen or none.
"""

from .mtt_final_hand import FinalCheck, check_final_hand
from .mtt_prize_check import _seat
from .mtt_table_check import _books_error


def _final_hand(remaining, button, seats, prizes, bindings, events) -> FinalCheck:
    """Steps 1 and 2 of the module text: what is refused without a statement reaching the ledger."""
    checked = check_final_hand(remaining, button, seats, prizes, bindings, events)
    if not checked.ok:
        return checked
    winner = checked.prizes[0].seat  # the one seat left with chips, as found from the chips
    before = {seat: chips for seat, chips, _ in seats}
    if any(before[winner] < chips for chips in before.values()):
        return FinalCheck(False, "winner_short", f"winner[{_seat(winner)}].before")
    return checked


def check_final_table(remaining, button, seats, prizes, bindings, events, ledger) -> FinalCheck:
    """`ledger` is the open tournament ledger. See the module text."""
    checked = _final_hand(remaining, button, seats, prizes, bindings, events)
    if not checked.ok:
        return checked
    error = _books_error(ledger, bindings)
    return FinalCheck(False, *error) if error else checked
