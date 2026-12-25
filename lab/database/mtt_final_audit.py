"""D02-03P: after a lost answer, read the books and say whether a last hand's prizes are in them, seat by seat.

Scope (Issue #1, comment 8074774126): offline, virtual whole cents, the
tournament ledger (D02-01A) in one file with its schema as it is, on a plain
connection of its own, and no later event yet booked for any player of the
hand. This entry only reads: nothing is booked, completed, repaired or tried
again, and no writing entry of the ledger is called.

`book_final` (D02-03J) can answer `batch_unconfirmed`. `audit_prizes`
(D02-03E) refuses a last hand, because its winner is paid, and the last hand
sent again is refused as already paid whether all of it, part of it or
something else is in the books. `audit_final` tells these apart. It is given
what `book_final` was given: the hand, the bindings as they were kept from
before the booking, and the events that were proposed.

1. What `book_final` refuses without reading the books is refused here in
   the same way, with the state `refused` and no statement sent: the pure
   check of the last hand (D02-03H) and a winner who began the hand with
   fewer chips than an opponent (D02-03I).
2. From there on it is `audit_prizes` step for step, by the same code, with
   every seat of the hand due a prize, the winner included: a caller's
   transaction is neither read in nor ended; one read transaction; the six
   tables read whole from the main database with every column checked to
   have really been read; then each seat from the lowest.
   - A seat with no prize event for the tournament must be as before the
     booking, with nothing standing where its next event will go.
   - A seat with one must be exactly as the proposed event leaves it: the
     account open, not suspended, without a fault flag or record; the
     tournament settled; the prize the last event, with the proposed
     sequence number, place, balance and content hash; the entry before it;
     the one posting of the prize, or none for a prize of nothing; the
     equity sample; whole balances equal to what the postings add up to;
     and nothing standing after it.
3. The states are those of `audit_prizes`, without `nothing_due`: a last
   hand always pays its winner.
   `complete`       every prize is booked as proposed: prizes and total;
   `not_booked`     none is booked and every seat is as it was before;
   `partly_booked`  some are booked as proposed and the others not at all;
   `conflict`       something in the books is not as either would have it;
   `unverifiable`   the books could not be read.
   A conflict anywhere comes before `partly_booked`. Only `complete` gives
   prizes and a total; `partly_booked` names the seats booked, from the
   lowest, and gives no amounts. A place names the winner as
   `winner[seat=n]`, another paid player as `busts[seat=n]`, and a seat not
   booked as `seats[seat=n]`, followed by the field.

What is told is what the books hold now. Equal rows do not show how they
came to be there: whether by one commit or by several is not known here.
"""

from dataclasses import dataclass

from .mtt_final_table import _final_hand
from .mtt_prize_audit import _audit
from .mtt_prize_check import CheckedPrize


@dataclass(frozen=True)
class FinalAudit:
    ok: bool  # True for `complete` only
    state: str  # refused | complete | not_booked | partly_booked | conflict | unverifiable
    code: str = "ok"
    path: str = ""
    prizes: tuple[CheckedPrize, ...] = ()  # with `complete` only: the winner first, then by place and seat
    total_cents: int | None = None  # with `complete` only
    booked: tuple[int, ...] = ()  # seats whose prize is booked as proposed, from the lowest


def audit_final(remaining, button, seats, prizes, bindings, events, ledger) -> FinalAudit:
    """`ledger` is the open tournament ledger; the bindings are those from before the booking. See the module text."""
    checked = _final_hand(remaining, button, seats, prizes, bindings, events)
    if not checked.ok:
        return FinalAudit(False, "refused", checked.code, checked.path)
    winner = checked.prizes[0].seat
    found = _audit(ledger, bindings, events, checked.prizes,
                   lambda prize: "winner" if prize.seat == winner else "busts")
    total = checked.total_cents if found.state == "complete" else None
    return FinalAudit(found.ok, found.state, found.code, found.path, found.prizes, total, found.booked)
