"""Feed one finished fixed-seat cash session, hand by hand, into a cash ledger.

Scope: one source session named in advance, one fixed table, one target
ledger file used for nothing else. The source store is only read. Seats and
rake terms are registered in the ledger, and every trajectory is opened and
bought in, before this is called. No transfers between hands; no CLOSE, STOP,
top-up or rebuy is produced here.

Nothing is sent until the whole session has been checked:

1. the plan against the source: session and table, the planned number of
   hands, the rules, the seat-to-trajectory mapping;
2. the stored hands themselves (`HandStore.audit`), their connection from hand
   to hand (`cash_continuity`), and each hand's settlement recomputed without
   the engine (`hand_settlement`);
3. the plan against the ledger: every trajectory exists with the same planned
   number of hands.

A session with no hands, a damaged store, a break between hands, a settlement
that does not recompute, or fewer or more hands than planned sends nothing and
returns the code and place found. A checked prefix is never taken for the
session.

Then each hand goes to the ledger's whole-hand entry once, in order. The
amounts are those of the checked record; the expected final stacks are the
independent recomputation, as (seat, cents) pairs; trajectories come from the
plan. A duplicate is passed over, so an interrupted feed is simply run again
from hand 1. Any refusal or fault stops the feed at that hand.

The ledger module is not imported here: its `TableHand` and `SeatResult` types
are handed in, so this file works with the ledger of another branch. Cards,
seeds and record text are never passed on, logged or put in a result.
"""

from dataclasses import dataclass

from .cash_continuity import check_session
from .hand_settlement import compare, settle_record
from .hand_store import HandStore

_RULES = ("sb", "bb", "ante", "rake_bps", "cap")


@dataclass(frozen=True)
class FeedPlan:
    session_id: str
    table_id: str
    planned_hands: int
    rules: tuple[tuple[str, int], ...]  # (("sb", 100), ("bb", 200), ("ante", 0), ("rake_bps", 500), ("cap", 600))
    seats: tuple[tuple[int, str], ...]  # (seat, trajectory), every seat of the table
    first_hand_seq: int  # the sequence number hand 1 takes in each trajectory


@dataclass(frozen=True)
class FeedResult:
    """`sent` hands were newly booked and `duplicates` were already there, before any stop."""

    ok: bool
    code: str = "ok"
    path: str = ""
    sent: int = 0
    duplicates: int = 0


def _prepare(store: HandStore, ledger, plan: FeedPlan, api):
    """Check everything and build every hand for the ledger, or return a refusal."""
    if (type(plan.planned_hands) is not int or plan.planned_hands < 1
            or type(plan.first_hand_seq) is not int or plan.first_hand_seq < 0):
        return FeedResult(False, "bad_plan", "plan")
    rules = dict(plan.rules)
    if tuple(rules) != _RULES or len(plan.rules) != len(_RULES):
        return FeedResult(False, "bad_plan", "plan.rules")
    seats = [seat for seat, _ in plan.seats]
    owners = [t for _, t in plan.seats]
    if (seats != list(range(len(seats))) or len(seats) < 2 or len(set(owners)) != len(owners)
            or any(type(t) is not str or not t for t in owners)):
        return FeedResult(False, "bad_plan", "plan.seats")

    found = check_session(store, plan.session_id)
    if not found.ok:
        return FeedResult(False, found.code, found.path)
    if store.table_of(plan.session_id) != plan.table_id:
        return FeedResult(False, "table_mismatch", "table")
    if found.hands < plan.planned_hands:
        return FeedResult(False, "session_incomplete", f"hand[{found.hands + 1}]")
    if found.hands > plan.planned_hands:
        return FeedResult(False, "more_hands_than_planned", f"hand[{plan.planned_hands + 1}]")

    records = store.records(plan.session_id)
    first = records[0]
    for name in _RULES:  # the continuity check has shown every hand uses the first hand's rules
        if first["rules"][name] != rules[name]:
            return FeedResult(False, "rules_mismatch", f"hand[1].rules.{name}")
    if len(first["stacks"]) != len(seats):
        return FeedResult(False, "mapping_mismatch", "hand[1].stacks")

    hands = []
    for record in records:
        settlement = settle_record(record)
        verdict = compare(record, settlement)
        if not verdict.ok:
            return FeedResult(False, verdict.code, verdict.path)
        seq = plan.first_hand_seq + record["hand_no"] - 1
        rows = tuple(
            api.SeatResult(
                seat, record["stacks"][seat], row["contributed"], row["refunded"], row["won"],
                row["stack_after"], owners[seat], seq,
            )
            for seat, row in enumerate(record["seats"])
        )
        hands.append(api.TableHand(
            plan.table_id, record["hand_no"], rows, len(record["board"]) >= 3, record["rake"],
            tuple(enumerate(settlement.expected_after_cents)), rules["rake_bps"], rules["cap"],
        ))

    for seat, owner in plan.seats:
        try:
            summary = ledger.summary(owner)
        except KeyError:
            return FeedResult(False, "unknown_trajectory", f"plan.seats[{seat}]")
        if summary.planned_hands != plan.planned_hands:
            return FeedResult(False, "planned_hands_mismatch", f"plan.seats[{seat}]")
    return hands


def feed_session(store: HandStore, ledger, plan: FeedPlan, api) -> FeedResult:
    """`api` supplies the ledger's `TableHand` and `SeatResult` types (its module will do)."""
    hands = _prepare(store, ledger, plan, api)
    if isinstance(hands, FeedResult):
        return hands
    sent = duplicates = 0
    for hand in hands:
        answer = ledger.submit_hand(hand)
        if answer.status == "accepted":
            sent += 1
        elif answer.status == "duplicate_ignored":
            duplicates += 1
        else:
            return FeedResult(False, answer.code, f"hand[{hand.hand_no}]", sent, duplicates)
    return FeedResult(True, "ok", "", sent, duplicates)
