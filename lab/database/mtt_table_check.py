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
3. In one read transaction the six tables needed are read whole from the
   main database, each column checked to have really been read, and every
   seat dealt in is looked up in what was read, survivors included, by the
   account its binding names. That a seat is that account
   is the caller's statement; the ledger cannot prove it.
4. For each seat, from the lowest, in this order:
   the account exists; it is open; it is not suspended; it has no fault
   flag and no fault record; no prize is booked for the tournament; the
   tournament awaiting settlement is the one bound; the tournaments settled
   are one fewer; the last event booked is the entry to that tournament; the
   account's next sequence number, and the last event's number plus one, are
   the binding's; the balance after that entry, and the bankroll, are the
   binding's; and then (D02-03G) the account has no equity sample, and no
   posting, at or after that next sequence number or at a number that is
   not a whole number, the sample looked for before the posting: the place
   where its next event will go must be empty.
5. Only if every seat passes is the answer of `check_prizes` returned.
   Otherwise one fault is given, with a code and a place naming the seat,
   and no prize for anyone. A read that fails, or a transaction that does
   not begin or end, is `ledger_unverifiable`.

What was read is true at the time of reading. Nothing here makes the
bookings that follow all happen or none: that is not promised.
"""

import sqlite3
from itertools import count

from .mtt_ledger import ACCOUNTS, BANK, ENTRY, MTT_FEE, MTT_POOL, PRIZE, SEED
from .mtt_prize_check import PrizeCheck, _seat, check_prizes


class _Unanswered(sqlite3.Error):
    """A statement that did not do what it says, or a column that was not really read."""


_READS = {  # the columns read, all of them from the main database
    "trajectories": ("trajectory_id", "status", "suspended", "fault", "next_seq", "settled", "unsettled_event"),
    "fault_audit": ("trajectory_id",),
    "events": ("trajectory_id", "seq", "unit_index", "type", "bank_after_cents"),
    "balances": ("trajectory_id", "account", "cents"),
    "equity_samples": ("trajectory_id", "seq"),
    "postings": ("trajectory_id", "seq", "line_no", "payer", "payee", "amount_cents"),  # all: balances are re-added
}
_serial = count()


def _table(db, table, columns=None):
    """Every row of a table of the main database, in the columns given, or else those of _READS.

    The whole table is read and the rows wanted are picked out afterwards, so
    that no condition is evaluated on a column that could not be read: a
    connection told to ignore a column gives NULL for it, and a count of the
    rows "matching" would then be an honest-looking zero. Such a column comes
    back under another name, which is how it is noticed. The table is named
    with its database, so a temporary table of the same name is not read in
    its place. The text differs each time so that no statement prepared under
    other rules is used again.
    """
    columns = columns or _READS[table]
    listed = ", ".join(f"h.{column}" for column in columns)
    cursor = db.execute(f"SELECT {listed} FROM main.{table} AS h /* {next(_serial)} */")
    if cursor.description is None or tuple(d[0] for d in cursor.description) != columns:
        raise _Unanswered
    return cursor.fetchall()


def _seat_error(read, binding):
    """The first thing in the books that is not as the binding says, as (code, field), or None."""
    owner, unit = binding.trajectory_id, binding.unit_index
    account = [row[1:] for row in read["trajectories"] if row[0] == owner]
    if len(account) != 1:
        return "trajectory_missing", "trajectory"
    status, suspended, fault, next_seq, settled, unsettled = account[0]
    if status != "open":
        return "trajectory_not_open", "status"
    if type(suspended) is not int or suspended != 0:
        return "trajectory_suspended", "suspended"
    if type(fault) is not int or fault != 0 or any(row[0] == owner for row in read["fault_audit"]):
        return "trajectory_fault", "fault"
    booked = [row[1:] for row in read["events"] if row[0] == owner]
    if any(kind == PRIZE and number == unit for _, number, kind, _ in booked):
        return "prize_already_booked", "prize"

    def same(value, wanted):
        return type(value) is int and value == wanted

    if not same(unsettled, unit):
        return "unit_mismatch", "unsettled_event"
    if not same(settled, unit - 1):
        return "settled_mismatch", "settled"
    if any(type(row[0]) is not int for row in booked):
        return "seq_mismatch", "last_seq"
    last = sorted(booked, key=lambda row: row[0])[-1:]
    if len(last) != 1 or last[0][2] != ENTRY or not same(last[0][1], unit):
        return "last_event_not_entry", "last_event"
    if not same(next_seq, binding.next_seq):
        return "seq_mismatch", "next_seq"
    if last[0][0] + 1 != binding.next_seq:
        return "seq_mismatch", "last_seq"
    if not same(last[0][3], binding.bank_cents):
        return "balance_mismatch", "entry_balance"
    bank = [row[2] for row in read["balances"] if row[0] == owner and row[1] == BANK]
    if len(bank) != 1 or not same(bank[0], binding.bank_cents):
        return "balance_mismatch", "bank_balance"
    return None


def _stray_error(tables, owner, start):
    """A posting or an equity sample standing at or after `start`, the number the account's next event must carry."""
    for table, code, field in (("equity_samples", "stray_sample", "equity_sample"),
                               ("postings", "stray_posting", "postings")):
        if any(row[0] == owner and (type(row[1]) is not int or row[1] >= start) for row in tables[table]):
            return code, field
    return None


def _accounts_error(tables, owner):
    """An account's four balances against all of its postings, before anything more is booked on it.

    `tables` holds balances and postings in all their columns. The four
    accounts must all be there, once each, in whole numbers, and each must
    equal what the account's postings add up to: the bankroll, the pool, the
    fee and the seed are looked at in that order, one by one and not as a
    sum. A booking on top of balances that disagree with the postings would
    be confirmed as written and found in conflict at the next reading.
    """
    held = [(row[1], row[2]) for row in tables["balances"] if row[0] == owner]
    names = [name for name, _ in held]
    if len(names) != len(ACCOUNTS) or any(type(name) is not str for name in names) or set(names) != set(ACCOUNTS):
        return "balance_mismatch", "balances"
    held, moved = dict(held), dict.fromkeys(ACCOUNTS, 0)
    fields = ((BANK, "bank_balance"), (MTT_POOL, "pool_balance"), (MTT_FEE, "fee_balance"), (SEED, "seed_balance"))
    for name, field in fields:
        if type(held[name]) is not int:
            return "balance_mismatch", field
    for row in tables["postings"]:
        if row[0] == owner:
            if type(row[5]) is not int or row[3] not in moved or row[4] not in moved:
                return "posting_mismatch", "postings"
            moved[row[3]] -= row[5]
            moved[row[4]] += row[5]
    for name, field in fields:
        if held[name] != moved[name]:
            return "balance_mismatch", field
    return None


def _books_error(ledger, bindings):
    """Every binding checked against one snapshot of the six tables: None, or the first fault as (code, place).

    Seats are taken from the lowest. A caller's transaction is not read in and
    not ended; a read that fails, or a transaction that does not begin or
    end, is `ledger_unverifiable`.
    """
    db = ledger._db
    if db.in_transaction:  # the caller's: not read in, not ended
        return "ledger_unverifiable", "ledger.transaction"
    error = None
    try:
        db.execute("BEGIN")
        if not db.in_transaction:
            raise _Unanswered
        try:
            read = {table: _table(db, table) for table in _READS}
            for binding in sorted(bindings, key=lambda binding: binding.seat):
                found = (_seat_error(read, binding) or _stray_error(read, binding.trajectory_id, binding.next_seq)
                         or _accounts_error(read, binding.trajectory_id))  # as the booking requires before it writes
                if found:
                    error = found[0], f"seats[{_seat(binding.seat)}].{found[1]}"
                    break
        finally:
            if db.in_transaction:
                db.execute("ROLLBACK")  # nothing was written; the snapshot is simply given up
        if db.in_transaction:
            raise _Unanswered
    except sqlite3.Error:
        return "ledger_unverifiable", "ledger"
    return error


def check_table(remaining, button, seats, prizes, bindings, events, ledger) -> PrizeCheck:
    """`ledger` is the open tournament ledger. See the module text."""
    checked = check_prizes(remaining, button, seats, prizes, bindings, events)
    if not checked.ok:
        return checked
    error = _books_error(ledger, bindings)
    return PrizeCheck(False, *error) if error else checked
