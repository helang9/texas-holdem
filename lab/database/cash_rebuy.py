"""Read-only check of a fixed-seat cash session in which a busted seat buys in again.

`cash_continuity` stops at a hand that leaves a seat with nothing: whether the
next hand may start, and with what, depends on money that is not at the table.
This module carries each seat's money away from the table along with the
hands. It takes the hand store, the plan used for the feed, and for each seat
(total starting bankroll, full buy-in) in virtual cents.

The store checks its file's application id and schema version only when it is
opened, so they are read again here on every call, through the store's own
connection: a file that could not be reopened as a hand store is not vouched
for. A store that is closed, inside the caller's transaction, or fails while
being read gives `source_unverifiable`; the caller's transaction is left alone.

The plan is checked, then the stored session (`HandStore.audit`), then hand by
hand, for the stored hands within the plan; only when those are all in order
is a missing or surplus hand reported, so a count that is off never hides an
earlier difference. Per hand: fixed seats, the plan's rules, the button moving one seat on, every
settlement recomputed independently (`hand_settlement`). A seat starts with
its buy-in at the table and the rest of its bankroll away from it. A positive
stack is carried into the next hand unchanged. Only when there is a next hand
and the seat ended the last one with nothing does it buy in again, for exactly
the full buy-in, out of what it has left away from the table; each rebuy is
deducted and listed with hand, seat, amount and the balance before and after.
A rebuy moves money to the table and changes nobody's equity. After every
hand, all equity plus all rake so far must equal the bankrolls the session
started with.

A seat that cannot pay the full buy-in does not play on: the next hand is the
first difference, located by hand and seat. Missing hands are not filled in
with imagined rebuys, and a seat busted in the last hand buys nothing. What
happens when no opponent is left is not decided here.

Nothing is written: no ledger, no top-up, no STOP, no score. The first
difference is a code and a place; cards, seeds and record text never appear.
The cash ledger is not used at all.
"""

import sqlite3
from dataclasses import dataclass

from .cash_feed import FeedPlan, _plan_error
from .hand_settlement import compare, settle_record
from .hand_store import APPLICATION_ID, SCHEMA_VERSION, HandStore

_INT64 = 2**63 - 1


@dataclass(frozen=True)
class Rebuy:
    hand_no: int  # the hand the seat buys in for
    seat: int
    amount_cents: int
    bank_before_cents: int
    bank_after_cents: int


@dataclass(frozen=True)
class RebuyCheck:
    """With `ok` false, `hands` and `rebuys` cover the hands before the first difference
    and the other figures are absent: they are not a result for the session.
    """

    ok: bool
    code: str = "ok"
    path: str = ""
    hands: int = 0
    rebuys: tuple[Rebuy, ...] = ()
    bank_cents: tuple[int, ...] | None = None  # away from the table, after the last hand
    table_cents: tuple[int, ...] | None = None
    net_cents: tuple[int, ...] | None = None  # equity now minus starting bankroll
    rake_cents: int | None = None
    start_total_cents: int | None = None


def _input_error(plan: FeedPlan, funding):
    if place := _plan_error(plan):
        return "bad_plan", place
    if type(funding) is not tuple or len(funding) != len(plan.seats):
        return "bad_funding", "funding"
    for i, pair in enumerate(funding):
        if (type(pair) is not tuple or len(pair) != 2 or any(type(x) is not int for x in pair)
                or not 0 < pair[1] <= pair[0] <= _INT64):
            return "bad_funding", f"funding[{i}]"
    return None


def _source_error(store) -> bool:
    """True unless the store's connection is open, idle, and on a hand store file of this version."""
    db = getattr(store, "_db", None)
    if type(db) is not sqlite3.Connection:
        return True
    try:
        if db.in_transaction:
            return True
        app = db.execute("PRAGMA application_id").fetchone()
        version = db.execute("PRAGMA user_version").fetchone()
    except sqlite3.Error:
        return True
    if app is None or version is None:  # the query was let through but answered with no row
        return True
    return (app[0], version[0]) != (APPLICATION_ID, SCHEMA_VERSION)


def check_rebuys(store: HandStore, plan: FeedPlan, funding) -> RebuyCheck:
    """`funding` gives (total starting bankroll, full buy-in) for each seat of the plan, in seat order."""
    if found := _input_error(plan, funding):
        return RebuyCheck(False, *found)
    if _source_error(store):
        return RebuyCheck(False, "source_unverifiable", "source")
    try:
        return _check(store, plan, funding)
    except sqlite3.Error:  # what the driver said is not passed on
        return RebuyCheck(False, "source_unverifiable", "source")


def _check(store: HandStore, plan: FeedPlan, funding) -> RebuyCheck:
    audit = store.audit(plan.session_id)
    if not audit.ok:
        return RebuyCheck(False, audit.code, audit.path)
    if audit.hands == 0:
        return RebuyCheck(False, "empty_session")
    if store.table_of(plan.session_id) != plan.table_id:
        return RebuyCheck(False, "table_mismatch", "table")

    seats = len(plan.seats)
    buyin = [pair[1] for pair in funding]
    bank = [pair[0] - pair[1] for pair in funding]
    total = sum(pair[0] for pair in funding)
    table, rake, hands, rebuys, button = None, 0, 0, [], None

    def stop(code, path):
        return RebuyCheck(False, code, path, hands, tuple(rebuys))

    for record in store.records(plan.session_id)[:plan.planned_hands]:
        place = f"hand[{record['hand_no']}]"
        if len(record["stacks"]) != seats:
            return stop("seat_count_changed" if table else "mapping_mismatch", place + ".stacks")
        for name, value in plan.rules:
            if record["rules"][name] != value:
                return stop("rules_mismatch", f"{place}.rules.{name}")
        if button is not None and record["button"] != (button + 1) % seats:
            return stop("button_not_rotated", place + ".button")

        bought = []
        for seat, stack in enumerate(record["stacks"]):
            spot = f"{place}.stacks[{seat}]"
            if table is None:
                if stack != buyin[seat]:
                    return stop("first_buyin_mismatch", spot)
            elif table[seat] > 0:
                if stack != table[seat]:
                    return stop("stack_not_carried", spot)
            else:
                if bank[seat] < buyin[seat]:
                    return stop("rebuy_unaffordable", spot)
                if stack != buyin[seat]:
                    return stop("rebuy_not_full", spot)
                bought.append(Rebuy(record["hand_no"], seat, buyin[seat], bank[seat], bank[seat] - buyin[seat]))

        verdict = compare(record, settle_record(record))
        if not verdict.ok:
            return stop(verdict.code, verdict.path)
        after = [row["stack_after"] for row in record["seats"]]
        new_bank = list(bank)
        for rebuy in bought:
            new_bank[rebuy.seat] = rebuy.bank_after_cents
        if sum(new_bank) + sum(after) + rake + record["rake"] != total:
            return stop("chips_not_conserved", place + ".rake")
        bank, table, rake, hands, button = new_bank, after, rake + record["rake"], hands + 1, record["button"]
        rebuys.extend(bought)

    # the stored hands within the plan are in order; only now does their number matter
    if audit.hands < plan.planned_hands:  # the missing hands are not supplied with rebuys of our own making
        return stop("session_incomplete", f"hand[{audit.hands + 1}]")
    if audit.hands > plan.planned_hands:  # and surplus hands are not counted
        return stop("more_hands_than_planned", f"hand[{plan.planned_hands + 1}]")

    net = tuple(b + t - pair[0] for b, t, pair in zip(bank, table, funding))
    return RebuyCheck(True, "ok", "", hands, tuple(rebuys), tuple(bank), tuple(table), net, rake, total)
