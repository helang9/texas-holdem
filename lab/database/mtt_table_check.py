"""D02-03C: before a hand's prizes are booked, read the ledger and check the whole table against it.

Scope (Issue #1, comment 8041267965): offline, virtual whole cents, one
writer, the tournament ledger (D02-01A) with its schema as it is, opened or
reopened on a plain connection of its own. This entry only reads. It books
nothing, repairs nothing, keeps no state and calls no entry of the ledger.

`check_prizes` (D02-03B) compares what is proposed with what the caller says
about each seat. It cannot know that what the caller says is what the books
say: a sequence number or a balance wrong in the binding and in the event
alike passes, and the ledger then books one player's prize and refuses the
next one's. `check_table` asks the books.

1. `check_prizes` is called first. If it refuses, its answer is returned as
   it is and no statement reaches the ledger.
2. If the ledger's connection is already in a transaction, that is the
   caller's: nothing is read, and the transaction is left as it was.
3. In one read transaction, every seat dealt in is looked up, survivors
   included, by the account its binding names. That a seat is that account
   is the caller's statement; the ledger cannot prove it.
4. For each seat, from the lowest, in this order:
   the account exists; it is open; it is not suspended; it has no fault
   flag and no fault record; no prize is booked for the tournament; the
   tournament awaiting settlement is the one bound; the tournaments settled
   are one fewer; the last event booked is the entry to that tournament; the
   account's next sequence number, and the last event's number plus one, are
   the binding's; the balance after that entry, and the bankroll, are the
   binding's.
5. Only if every seat passes is the answer of `check_prizes` returned.
   Otherwise one fault is given, with a code and a place naming the seat,
   and no prize for anyone. A read that fails, or a transaction that does
   not begin or end, is `ledger_unverifiable`.

What was read is true at the time of reading. Nothing here makes the
bookings that follow all happen or none: that is not promised.
"""

import sqlite3

from .mtt_ledger import BANK, ENTRY, PRIZE
from .mtt_prize_check import PrizeCheck, _seat, check_prizes


class _Unanswered(sqlite3.Error):
    """A transaction statement that did not do what it says."""


def _seat_error(db, binding):
    """The first thing in the books that is not as the binding says, as (code, field), or None."""
    owner, unit = binding.trajectory_id, binding.unit_index
    try:
        account = db.execute(
            "SELECT status, suspended, fault, next_seq, settled, unsettled_event FROM trajectories"
            " WHERE trajectory_id = ?", (owner,)).fetchall()
    except UnicodeError:  # a name that cannot be stored is the name of no account
        return "trajectory_missing", "trajectory"
    if len(account) != 1:
        return "trajectory_missing", "trajectory"
    status, suspended, fault, next_seq, settled, unsettled = account[0]
    if status != "open":
        return "trajectory_not_open", "status"
    if type(suspended) is not int or suspended != 0:
        return "trajectory_suspended", "suspended"
    faults = db.execute("SELECT COUNT(*) FROM fault_audit WHERE trajectory_id = ?", (owner,)).fetchall()
    if type(fault) is not int or fault != 0 or faults != [(0,)]:
        return "trajectory_fault", "fault"
    booked = db.execute("SELECT seq, unit_index, type, bank_after_cents FROM events WHERE trajectory_id = ?"
                        " ORDER BY seq", (owner,)).fetchall()
    if any(kind == PRIZE and number == unit for _, number, kind, _ in booked):
        return "prize_already_booked", "prize"

    def same(value, wanted):
        return type(value) is int and value == wanted

    if not same(unsettled, unit):
        return "unit_mismatch", "unsettled_event"
    if not same(settled, unit - 1):
        return "settled_mismatch", "settled"
    last = booked[-1:]
    if len(last) != 1 or last[0][2] != ENTRY or not same(last[0][1], unit):
        return "last_event_not_entry", "last_event"
    if not same(next_seq, binding.next_seq):
        return "seq_mismatch", "next_seq"
    if type(last[0][0]) is not int or last[0][0] + 1 != binding.next_seq:
        return "seq_mismatch", "last_seq"
    if not same(last[0][3], binding.bank_cents):
        return "balance_mismatch", "entry_balance"
    bank = db.execute("SELECT cents FROM balances WHERE trajectory_id = ? AND account = ?", (owner, BANK)).fetchall()
    if len(bank) != 1 or not same(bank[0][0], binding.bank_cents):
        return "balance_mismatch", "bank_balance"
    return None


def check_table(remaining, button, seats, prizes, bindings, events, ledger) -> PrizeCheck:
    """`ledger` is the open tournament ledger. See the module text."""
    checked = check_prizes(remaining, button, seats, prizes, bindings, events)
    if not checked.ok:
        return checked
    db = ledger._db
    if db.in_transaction:  # the caller's: not read in, not ended
        return PrizeCheck(False, "ledger_unverifiable", "ledger.transaction")
    error = None
    try:
        db.execute("BEGIN")
        if not db.in_transaction:
            raise _Unanswered
        try:
            for binding in sorted(bindings, key=lambda binding: binding.seat):
                if found := _seat_error(db, binding):
                    error = found[0], f"seats[{_seat(binding.seat)}].{found[1]}"
                    break
        finally:
            if db.in_transaction:
                db.execute("ROLLBACK")  # nothing was written; the snapshot is simply given up
        if db.in_transaction:
            raise _Unanswered
    except sqlite3.Error:
        return PrizeCheck(False, "ledger_unverifiable", "ledger")
    return PrizeCheck(False, *error) if error else checked
