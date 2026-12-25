"""D02-03D: the prizes of one hand's knockouts booked all together or not at all.

Scope (Issue #1, comment 8044230920): offline, virtual whole cents, one
writer, the tournament ledger (D02-01A) in one file with its schema as it
is, on a plain connection of its own. Only the first booking of a hand's
prizes is done here. A hand half booked in the past is not repaired, and
nothing is ever sent a second time.

Booked one at a time through the ledger's `submit`, each prize is a
transaction of its own: stop between two and one player is paid, the other
is not, and the table no longer passes the check that would let the rest be
booked. `book_prizes` uses one transaction for the hand.

1. `check_prizes` (D02-03B) first. If it refuses, its answer is given and no
   statement reaches the ledger.
2. A connection already in a transaction is the caller's: nothing is read or
   written and the transaction is left as it was.
3. `BEGIN IMMEDIATE`: from here no other connection can write. The six
   tables are read whole from the main database, every column checked to
   have really been read, and every seat dealt in, survivors included, is
   checked against them as `check_table` (D02-03C) checks it. Nor may any
   of their accounts have an equity sample or a posting standing at or
   after the sequence number its next event must carry, or at a number that
   is not a whole number: the place where an event is about to go must be
   empty. Seats are taken from the lowest, the sample before the posting.
   All this is done before anything is put to the ledger's rules.
4. With nobody knocked out the transaction is given up: nothing is written.
   Otherwise each knocked-out player's event is put through the ledger's own
   rules (its `_decide`, which `submit` uses, without `submit`'s commit), by
   place and then by seat. Every one must be accepted.
5. Before the commit the six tables are read again and must be exactly what
   was read before with these events added: nothing less, nothing else.
6. One COMMIT.

Before anything is written, each player's bankroll and pool balance must be
whole numbers and must still fit the file's 64-bit whole numbers after the
prize; the comparison in 5 tells a whole number from a float of the same
size. (Past that range SQLite would quietly keep a float.) A pool balance
below zero is ordinary: the pool is the field's money.

Anything that goes wrong in 3 to 5 is answered by rolling the transaction
back: `booked` is 0. If the COMMIT, or a ROLLBACK, cannot be seen to have
done its work, or the connection can no longer say whether it is in a
transaction, the answer is `batch_unconfirmed` with `booked` None: it is
not known whether the hand is in the books, no figure is given, and nothing
is tried again. An exception that is not the database's goes on to the
caller only once the transaction is seen to be undone. The books say which it was, the next time they are opened;
`check_table` then refuses a hand already paid.

The ledger's `before_commit` and `after_commit` seams belong to `submit` and
are not called here.
"""

import sqlite3
from dataclasses import dataclass

from .mtt_ledger import ACCEPTED, BANK, MTT_POOL, PRIZE, content_hash
from .mtt_prize_check import CheckedPrize, _seat, check_prizes
from .mtt_table_check import (
    _READS,
    _accounts_error,
    _seat_error,
    _serial,
    _stray_error,
    _table,
    _Unanswered,
)

_ALL = {  # every column that a booking touches or must leave alone
    "trajectories": ("trajectory_id", "schedule_json", "fee_bps", "start_cents", "status", "suspended", "fault",
                     "next_seq", "settled", "unsettled_event"),
    "events": ("trajectory_id", "seq", "unit_index", "type", "place", "bank_after_cents", "content_hash"),
    "postings": ("trajectory_id", "seq", "line_no", "payer", "payee", "amount_cents"),
    "balances": ("trajectory_id", "account", "cents"),
    "equity_samples": ("trajectory_id", "seq", "equity_cents"),
    "fault_audit": ("id", "trajectory_id", "kind", "unit_index", "type", "seq", "bound_seq", "offending_hash",
                    "booked_hash"),
}


@dataclass(frozen=True)
class PrizeBatch:
    """`prizes` are given only with `ok`. `booked` is how many events are in the books because of this call."""

    ok: bool
    code: str = "ok"
    path: str = ""
    prizes: tuple[CheckedPrize, ...] = ()
    booked: int | None = 0  # None: not known


class _Stop(Exception):
    def __init__(self, code, path):
        self.answer = code, path


def _all(db):
    return {table: _table(db, table, columns) for table, columns in _ALL.items()}


def _as_checked(tables):
    """The columns `check_table` reads, out of the full rows."""
    return {table: [tuple(row[_ALL[table].index(column)] for column in columns) for row in tables[table]]
            for table, columns in _READS.items()}


def _expected(before, booked):
    """The six tables as they must be once `booked`, a list of (prize, event), is in them."""
    after = {table: list(rows) for table, rows in before.items()}
    for prize, event in booked:
        owner, cents = prize.trajectory_id, prize.prize_cents
        after["trajectories"] = [
            (*row[:7], event.seq + 1, event.unit_index, None) if row[0] == owner else row
            for row in after["trajectories"]]
        after["events"].append((owner, event.seq, event.unit_index, PRIZE, prize.first_place,
                                prize.bank_after_cents, content_hash(event)))
        after["equity_samples"].append((owner, event.seq, prize.bank_after_cents))
        if cents:
            after["postings"].append((owner, event.seq, 0, MTT_POOL, BANK, cents))
            change = {BANK: cents, MTT_POOL: -cents}
            after["balances"] = [
                (row[0], row[1], row[2] + change[row[1]]) if row[0] == owner and row[1] in change else row
                for row in after["balances"]]
    return after


def _same(left, right):
    """Equal in value and in kind: a whole number is not the same as a float of the same size."""
    return all(sorted(map(repr, left[table])) == sorted(map(repr, right[table])) for table in _ALL)


_LEAST, _MOST = -2**63, 2**63 - 1  # what the file holds as a whole number


def _amount_error(before, prize):
    """A balance of the player's that is not a whole number, or that the prize would take out of range."""
    held = {row[1]: row[2] for row in before["balances"] if row[0] == prize.trajectory_id}
    for account, change, field in ((BANK, prize.prize_cents, "bank_balance"),
                                   (MTT_POOL, -prize.prize_cents, "pool_balance")):
        if type(held.get(account)) is not int:
            return "balance_mismatch", field
        if not _LEAST <= held[account] + change <= _MOST:
            return "amount_out_of_range", field
    return None


def _fresh(statement):
    """The statement in a text not used before, so that none prepared under other rules is used again."""
    return f"{statement} /* {next(_serial)} */"


def _state(db):
    """Whether the connection is in a transaction; None if even that cannot be learnt."""
    try:
        return bool(db.in_transaction)
    except sqlite3.Error:
        return None


def book_prizes(remaining, button, seats, prizes, bindings, events, ledger) -> PrizeBatch:
    """`ledger` is the open tournament ledger. See the module text."""
    checked = check_prizes(remaining, button, seats, prizes, bindings, events)
    if not checked.ok:
        return PrizeBatch(False, checked.code, checked.path)
    return _book(ledger, bindings, events, checked.prizes, lambda prize: "busts")


def _book(ledger, bindings, events, due, role) -> PrizeBatch:
    """Steps 2 to 6 of the module text for prizes already checked, `due`, in the order they are to be booked.

    `role(prize)` is the word a prize's seat is named by in a place. Shared
    with the booking of a tournament's last hand (D02-03J).
    """
    db = ledger._db
    if db.in_transaction:  # the caller's: not read in, not written in, not ended
        return PrizeBatch(False, "ledger_unverifiable", "ledger.transaction")
    proposed = {event.trajectory_id: event for event in events}
    committing = False
    try:
        db.execute(_fresh("BEGIN IMMEDIATE"))
        if not db.in_transaction:
            raise _Unanswered
        before = _all(db)
        read = _as_checked(before)
        for binding in sorted(bindings, key=lambda binding: binding.seat):
            found = (_seat_error(read, binding) or _stray_error(before, binding.trajectory_id, binding.next_seq)
                     or _accounts_error(before, binding.trajectory_id))  # survivors too, each account by itself
            if found:
                raise _Stop(found[0], f"seats[{_seat(binding.seat)}].{found[1]}")
        for prize in due:
            if found := _amount_error(before, prize):
                raise _Stop(found[0], f"{role(prize)}[{_seat(prize.seat)}].{found[1]}")
        booked = []
        for prize in due:
            event = proposed[prize.trajectory_id]
            try:
                said = ledger._decide(event)
            except sqlite3.Error:
                raise
            except Exception as error:  # an amount the file cannot hold, or the ledger's own alarm
                raise _Stop("batch_not_booked", f"{role(prize)}[{_seat(prize.seat)}]") from error
            if said.status != ACCEPTED:
                raise _Stop("booking_refused", f"{role(prize)}[{_seat(prize.seat)}].{said.code}")
            booked.append((prize, event))
        if booked:
            if not _same(_all(db), _expected(before, booked)):
                raise _Stop("batch_not_booked", "ledger.written")
            committing = True
            db.execute(_fresh("COMMIT"))
            if db.in_transaction:
                raise _Unanswered
            return PrizeBatch(True, "ok", "", due, len(booked))
        answer = PrizeBatch(True, "ok", "", due, 0)  # nobody out: checked, nothing to write
    except _Stop as stop:
        answer = PrizeBatch(False, *stop.answer)
    except BaseException as error:
        if not isinstance(error, Exception):  # the process is being stopped: clean up as far as possible, go on
            _undo(db)
            raise
        if committing and _state(db) is not True:
            # the commit was sent; it is not seen to have failed with the transaction still open
            return PrizeBatch(False, "batch_unconfirmed", "ledger.commit", (), None)
        if not _undo(db):
            return PrizeBatch(False, "batch_unconfirmed", "ledger.transaction", (), None)
        if not isinstance(error, sqlite3.Error):
            raise  # undone, and seen to be undone: the caller's own exception goes on
        return PrizeBatch(False, "ledger_unverifiable", "ledger")
    if not _undo(db):
        return PrizeBatch(False, "batch_unconfirmed", "ledger.transaction", (), None)
    return answer


def _undo(db) -> bool:
    """Give the transaction up; False if it cannot be seen to have ended."""
    try:
        if db.in_transaction:
            db.execute(_fresh("ROLLBACK"))
        return db.in_transaction is False
    except sqlite3.Error:
        return False
