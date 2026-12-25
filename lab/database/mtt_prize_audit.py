"""D02-03E: after a lost answer, read the books and say whether a hand's prizes are in them, seat by seat.

Scope (Issue #1, comment 8052409978): offline, virtual whole cents, the
tournament ledger (D02-01A) in one file with its schema as it is, on a plain
connection of its own, and no later event yet booked for any player of the
hand. This entry only reads: nothing is booked, completed, repaired or tried
again, and no entry of the ledger is called.

`book_prizes` (D02-03D) can answer `batch_unconfirmed`, and a hand sent again
is refused as already paid whether all of it, part of it or something else
is in the books. `audit_prizes` tells these apart. It is given what
`book_prizes` was given: the hand, the bindings as they were before the
booking, and the events that were proposed.

1. `check_prizes` (D02-03B) first: what is due comes from the hand alone. If
   it refuses, the answer is `refused` and no statement reaches the ledger.
2. A connection already in a transaction is the caller's: nothing is read.
3. In one read transaction the six tables are read whole from the main
   database, every column checked to have really been read.
4. Each seat dealt in is judged, from the lowest:
   - a survivor, and a knocked-out player with no prize event for the
     tournament, must be as `check_table` (D02-03C) requires before booking,
     and must have no posting or equity sample standing at or after the
     sequence number its next event must carry;
   - a knocked-out player with a prize event for the tournament must be
     exactly as the proposed event leaves it: see `_booked_error` for the
     fields and their order.
5. The answer is one of these states:
   `nothing_due`    nobody was knocked out and the whole table is in order;
   `complete`       every prize is booked as proposed: the prizes are given;
   `not_booked`     none is booked and the table is as it was before;
   `partly_booked`  some are booked as proposed and the others not at all;
   `conflict`       something in the books is not as either would have it;
   `unverifiable`   the books could not be read.
   A conflict anywhere comes before `partly_booked`. Only `complete` gives
   prizes; `partly_booked` names the seats booked and gives no amounts.

What is told is what the books hold now. Equal rows do not show how they
came to be there: whether by one commit or by several is not known here.
"""

import sqlite3
from dataclasses import dataclass

from .mtt_ledger import (
    ACCOUNTS,
    BANK,
    ENTRY,
    MTT_FEE,
    MTT_POOL,
    PRIZE,
    SEED,
    content_hash,
)
from .mtt_prize_batch import _all, _as_checked
from .mtt_prize_check import CheckedPrize, _seat, check_prizes
from .mtt_table_check import _accounts_error, _seat_error, _stray_error, _Unanswered


@dataclass(frozen=True)
class PrizeAudit:
    ok: bool  # True for `complete` and `nothing_due` only
    state: str  # refused | nothing_due | complete | not_booked | partly_booked | conflict | unverifiable
    code: str = "ok"
    path: str = ""
    prizes: tuple[CheckedPrize, ...] = ()  # with `complete` only
    booked: tuple[int, ...] = ()  # seats whose prize is booked as proposed: with `complete` and `partly_booked`


def _whole(value, wanted) -> bool:
    return type(value) is int and value == wanted


def _booked_error(tables, binding, prize, event):
    """The first thing not as the proposed event leaves it, as (code, field), or None.

    In this order: the account exists, is open, is not suspended, has no
    fault flag or record; its next sequence number is one past the event's,
    the tournament is settled and none awaits settlement; the last event
    booked is the prize, with the proposed sequence number, place and
    balance and the hash of the proposed content; before it comes the entry
    to the tournament with the bound balance; the event's postings are the
    one posting of the prize, or none for a prize of zero; the equity sample
    is there; the bankroll is the proposed balance; and each of the
    account's balances is a whole number equal to what its postings add up
    to.
    """
    owner, unit, seq = binding.trajectory_id, binding.unit_index, binding.next_seq
    account = [row for row in tables["trajectories"] if row[0] == owner]
    if len(account) != 1:
        return "trajectory_missing", "trajectory"
    status, suspended, fault, next_seq, settled, unsettled = account[0][4:]
    if status != "open":
        return "trajectory_not_open", "status"
    if not _whole(suspended, 0):
        return "trajectory_suspended", "suspended"
    if not _whole(fault, 0) or any(row[1] == owner for row in tables["fault_audit"]):
        return "trajectory_fault", "fault"
    if not _whole(next_seq, seq + 1):
        return "seq_mismatch", "next_seq"
    if not _whole(settled, unit):
        return "settled_mismatch", "settled"
    if unsettled is not None:
        return "unit_mismatch", "unsettled_event"
    booked = [row[1:] for row in tables["events"] if row[0] == owner]
    if any(type(row[0]) is not int for row in booked):
        return "seq_mismatch", "last_seq"
    booked.sort(key=lambda row: row[0])
    last, before = booked[-1], booked[-2:-1]
    if last[2] != PRIZE or not _whole(last[1], unit):
        return "later_event", "last_event"
    if last[0] != seq:
        return "seq_mismatch", "prize_seq"
    if not _whole(last[3], prize.first_place):
        return "place_mismatch", "place"
    if not _whole(last[4], prize.bank_after_cents):
        return "balance_mismatch", "prize_balance"
    if last[5] != content_hash(event):
        return "content_mismatch", "content_hash"
    if not before or before[0][2] != ENTRY or not _whole(before[0][1], unit) or before[0][0] != seq - 1:
        return "entry_mismatch", "entry"
    if not _whole(before[0][4], binding.bank_cents):
        return "balance_mismatch", "entry_balance"
    lines = [repr(row[2:]) for row in tables["postings"] if row[0] == owner and row[1] == seq]
    wanted = [repr((0, MTT_POOL, BANK, prize.prize_cents))] if prize.prize_cents else []
    if lines != wanted:  # compared as written: nothing of mixed kinds is put in order
        return "posting_mismatch", "postings"
    samples = [row[2] for row in tables["equity_samples"] if row[0] == owner and row[1] == seq]
    if len(samples) != 1 or not _whole(samples[0], prize.bank_after_cents):
        return "sample_mismatch", "equity_sample"
    if stray := _stray_error(tables, owner, seq + 1):  # nothing may stand after the prize either
        return stray
    held = [(row[1], row[2]) for row in tables["balances"] if row[0] == owner]
    names = [name for name, _ in held]
    if len(names) != len(ACCOUNTS) or any(type(name) is not str for name in names) or set(names) != set(ACCOUNTS):
        return "balance_mismatch", "balances"
    if any(type(cents) is not int for _, cents in held):
        return "balance_mismatch", "balances"
    held = dict(held)
    if held[BANK] != prize.bank_after_cents:
        return "balance_mismatch", "bank_balance"
    moved = dict.fromkeys(ACCOUNTS, 0)
    for row in tables["postings"]:
        if row[0] == owner:
            if type(row[5]) is not int or row[3] not in moved or row[4] not in moved:
                return "posting_mismatch", "postings"
            moved[row[3]] -= row[5]
            moved[row[4]] += row[5]
    for name, field in ((BANK, "bank_balance"), (MTT_POOL, "pool_balance"), (MTT_FEE, "fee_balance"),
                        (SEED, "seed_balance")):
        if held[name] != moved[name]:
            return "balance_mismatch", field
    return None


def audit_prizes(remaining, button, seats, prizes, bindings, events, ledger) -> PrizeAudit:
    """`ledger` is the open tournament ledger; the bindings are those from before the booking. See the module text."""
    checked = check_prizes(remaining, button, seats, prizes, bindings, events)
    if not checked.ok:
        return PrizeAudit(False, "refused", checked.code, checked.path)
    return _audit(ledger, bindings, events, checked.prizes, lambda prize: "busts")


def _audit(ledger, bindings, events, prizes, role) -> PrizeAudit:
    """Steps 2 to 5 of the module text for prizes already checked; `role` names a paid seat's place in a path.

    Shared with the audit of a tournament's last hand (D02-03P), where the
    winner is paid too and is named `winner[seat=n]`.
    """
    db = ledger._db
    if db.in_transaction:  # the caller's: not read in, not ended
        return PrizeAudit(False, "unverifiable", "ledger_unverifiable", "ledger.transaction")
    try:
        db.execute("BEGIN")
        if not db.in_transaction:
            raise _Unanswered
        try:
            tables = _all(db)
        finally:
            if db.in_transaction:
                db.execute("ROLLBACK")
        if db.in_transaction:
            raise _Unanswered
    except sqlite3.Error:
        return PrizeAudit(False, "unverifiable", "ledger_unverifiable", "ledger")

    read = _as_checked(tables)
    due = {prize.seat: prize for prize in prizes}
    proposed = {event.trajectory_id: event for event in events}
    paid = []
    for binding in sorted(bindings, key=lambda binding: binding.seat):
        prize = due.get(binding.seat)
        owner, unit = binding.trajectory_id, binding.unit_index
        if prize and any(row[0] == owner and row[3] == PRIZE and _whole(row[2], unit) for row in tables["events"]):
            found = _booked_error(tables, binding, prize, proposed[owner])
            place = f"{role(prize)}[{_seat(binding.seat)}]"
            paid.append(binding.seat)
        else:
            found = (_seat_error(read, binding) or _stray_error(tables, owner, binding.next_seq)
                     or _accounts_error(tables, owner))  # as the booking itself requires before it writes
            place = f"seats[{_seat(binding.seat)}]"
        if found:
            return PrizeAudit(False, "conflict", found[0], f"{place}.{found[1]}")
    if not due:
        return PrizeAudit(True, "nothing_due")
    if not paid:
        return PrizeAudit(False, "not_booked", "not_booked")
    if len(paid) < len(due):
        missing = min(seat for seat in due if seat not in paid)
        return PrizeAudit(False, "partly_booked", "partly_booked", f"{role(due[missing])}[{_seat(missing)}]", (),
                          tuple(paid))
    return PrizeAudit(True, "complete", "ok", "", tuple(prizes), tuple(paid))
