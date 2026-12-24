"""D02-02O: read-only reconciliation of a fully booked session with rebuys after everyone has left.

Scope (Issue #1, comment 8033122859): offline virtual chips, one writer, one
fixed session with fixed seats, a target ledger kept for that session alone
with its original schema, on a plain connection of its own. Nothing is ever
sent to the target: none of its entries is called at any stage, nothing is
repaired, and its caller's transaction is not ended.

1. `rebuy_events` (D02-02J) verifies the whole stored session and lists its
   steps. If it does not, the target is not looked at.
2. The target's ten tables are read once, as in D02-02K: identity and schema
   version first, then every row, in one read-only transaction on its own
   connection. Everything below is judged on that one reading.
3. All steps and every seat's expected CLOSE (D02-02N) are replayed on a
   ledger in memory, and every row must be equal by key, value and kind.
   A target short of a step is `steps_incomplete` with the place of that
   step; one where a seat has not left is `seats_not_left` with that seat's
   place; any other difference is given as in D02-02K. In all these cases
   there are no figures for anyone at the table.
4. From the same reading, each seat's equity samples are taken in sequence
   order: the starting bankroll and one after each hand, H + 1 in all. A
   rebuy uses a sequence number and adds no sample. Net change, planned
   bb/100 and the largest drawdown from the running peak, the starting
   bankroll included, are computed exactly from them; the ledger's own
   summary is not consulted.
5. Three things are then checked on that reading and refused as
   `accounts_inconsistent` if they fail: each seat's last sample is its bank
   balance and its table balance is zero; the rake of each hand, taken once
   per hand from the booked results, is what the source gave; and the
   table's net changes and that rake sum to zero. Rake is not taken out of
   anyone's net a second time.

Results carry codes, places built from fixed names, seat numbers and the
session's own key texts, and amounts; no cards, seeds, stored text or driver
messages. The older `reconcile` (D02-02F) is not changed.
"""

import json
import sqlite3
from dataclasses import dataclass

from .cash_feed import FeedPlan
from .cash_rebuy_events import rebuy_events
from .cash_rebuy_leave import _closes, _left
from .cash_rebuy_progress import (
    _candidate,
    _first_difference,
    _places,
    _read_target,
    _replayed,
)
from .cash_reconcile import SeatScore, _score
from .hand_store import HandStore


@dataclass(frozen=True)
class LeftReconciliation:
    """`scores` is empty and `rake_cents` absent unless `ok`: no figures for part of a table."""

    ok: bool
    code: str = "ok"
    path: str = ""
    scores: tuple[SeatScore, ...] = ()
    rake_cents: int | None = None  # each hand's rake once, over the whole session


def _hand_rake(have, plan):
    """{hand number: rake} from the booked hand results; None if the seats of a hand do not agree."""
    rake = {}
    for row in have["events"]:
        if row[3] != "HAND_RESULT":
            continue
        detail = json.loads(row[6])
        n, cents = detail["hand_no"], detail["rake_info_cents"]
        if type(n) is not int or type(cents) is not int or rake.setdefault(n, cents) != cents:
            return None
    return rake if sorted(rake) == list(range(1, plan.planned_hands + 1)) else None


def _figures(have, plan, events):
    """(scores, rake) from the verified reading, or the place of an account that does not add up."""
    big_blind = dict(plan.rules)["bb"]
    balances = {(row[0], row[1]): row[2] for row in have["balances"]}
    scores = []
    for seat, (_, owner) in enumerate(plan.seats):
        samples = sorted((row[1], row[2]) for row in have["equity_samples"] if row[0] == owner)
        if len(samples) != plan.planned_hands + 1:
            return f"seats[{seat}].equity"
        if balances.get((owner, "BANK")) != samples[-1][1] or balances.get((owner, "TABLE")) != 0:
            return f"seats[{seat}].balance"
        scores.append(_score(seat, owner, samples, big_blind, plan.planned_hands))
    rake = _hand_rake(have, plan)
    if rake is None or sum(rake.values()) != events.rake_cents:
        return "rake"
    if sum(score.net_cents for score in scores) + sum(rake.values()) != 0:
        return "table"
    return tuple(scores), sum(rake.values())


def reconcile_left(store: HandStore, ledger, plan: FeedPlan, funding, api) -> LeftReconciliation:
    """`ledger` is the open target, which is only read; `api` is its module, used for in-memory ledgers only."""
    try:
        events = rebuy_events(store, plan, funding, api)
        if not events.ok:
            return LeftReconciliation(False, events.code, events.path)
        # only now is the plan known to be well formed
        known = {plan.table_id, "SEED", "BANK", "TABLE", "OTHERS"} | {owner for _, owner in plan.seats}
        have = _read_target(ledger)  # the one reading everything below is judged on
        if have is None:
            return LeftReconciliation(False, "target_unverifiable", "target")
        steps = list(events.steps)
        closes = _closes(steps, plan, events, api)
        left = _left(have, plan)
        k = len(steps) if left else _candidate(steps, have)
        want = _replayed(steps[:k] + [closes[seat] for seat in left], api)
    except sqlite3.Error:  # from a trial ledger in memory; what it said is not passed on
        return LeftReconciliation(False, "trial_unverifiable", "trial")
    if want is None:
        return LeftReconciliation(False, "trial_unverifiable", "trial")
    if found := _first_difference(want, have, known):
        return LeftReconciliation(False, *found)
    if k < len(steps):
        return LeftReconciliation(False, "steps_incomplete", _places(steps, plan)[k])
    if len(left) < len(plan.seats):
        seat = min(set(range(len(plan.seats))) - set(left))
        return LeftReconciliation(False, "seats_not_left", f"seats[{seat}].close")
    try:
        found = _figures(have, plan, events)
    except (ValueError, TypeError, KeyError):  # a booked detail that cannot be read; not quoted
        found = "rake"
    if type(found) is str:
        return LeftReconciliation(False, "accounts_inconsistent", found)
    return LeftReconciliation(True, "ok", "", *found)
