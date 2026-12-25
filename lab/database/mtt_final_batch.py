"""D02-03J: the prizes of a tournament's last hand, the winner's included, booked all together or not at all.

Scope (Issue #1, comment 8061220963): offline, virtual whole cents, one
writer, the tournament ledger (D02-01A) in one file with its schema as it
is, on a plain connection of its own. Only the first booking of the last
hand's prizes is done here. A hand half booked in the past is not repaired,
nothing is sent a second time, and no other table is looked at.

Booked one at a time through the ledger's `submit`, the winner can be paid
and the runner-up not: the books then refuse the rest. `book_final` uses one
transaction for the whole hand.

1. What `check_final_table` (D02-03I) refuses without reading the books is
   refused here in the same way, and no statement reaches the ledger: the
   pure check of the last hand (D02-03H), and a winner who began the hand
   with fewer chips than an opponent.
2. From there on it is `book_prizes` (D02-03D, D02-03F) step for step, by
   the same code: a caller's transaction is left alone; `BEGIN IMMEDIATE`;
   the six tables of the main database read whole; every seat checked
   against them, with nothing standing where its next event will go; every
   balance a whole number that still fits the file after the prize; then
   each event through the ledger's own rules, the winner first, then by
   place and by seat; the six tables read again and compared with what they
   must be; one COMMIT. Nothing read earlier by another entry is relied on.
3. A seat paid nothing still gets its event: no posting, an equity sample,
   the tournament settled.

Refusals in 2 roll the transaction back and have `booked` 0. If the COMMIT
or a ROLLBACK cannot be seen to have done its work the answer is
`batch_unconfirmed` with `booked` None, no prizes and no total, and nothing
is tried again; the books say which it was the next time they are opened.
A place names the winner as `winner[seat=n]`, another player as
`busts[seat=n]`, and what the books say of a seat as `seats[seat=n]`.
"""

from dataclasses import dataclass

from .mtt_final_table import _final_hand
from .mtt_prize_batch import _book
from .mtt_prize_check import CheckedPrize


@dataclass(frozen=True)
class FinalBatch:
    """`booked` is how many prize events are in the books by this call, or None if that is not known."""

    ok: bool
    code: str = "ok"
    path: str = ""
    prizes: tuple[CheckedPrize, ...] = ()
    total_cents: int | None = None
    booked: int | None = 0


def book_final(remaining, button, seats, prizes, bindings, events, ledger) -> FinalBatch:
    """`ledger` is the open tournament ledger. See the module text."""
    checked = _final_hand(remaining, button, seats, prizes, bindings, events)
    if not checked.ok:
        return FinalBatch(False, checked.code, checked.path)
    winner = checked.prizes[0].seat
    done = _book(ledger, bindings, events, checked.prizes, lambda prize: "winner" if prize.seat == winner else "busts")
    if not done.ok:
        return FinalBatch(False, done.code, done.path, (), None, done.booked)
    return FinalBatch(True, "ok", "", done.prizes, checked.total_cents, done.booked)
