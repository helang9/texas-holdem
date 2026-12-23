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
3. the plan against the target ledger, through a read-only check handed in by
   the caller (`cash_ledger_view.check_target` for the ledger of PR #4): the
   table, the complete seat-to-trajectory roster, every trajectory's planned
   hands and big blind, and the rake terms in force for each planned hand. A
   hand sent to the ledger carries no big blind, so a wrong one would not be
   refused hand by hand; it would silently change every bb/100 figure.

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


def _plan_error(plan: FeedPlan) -> str | None:
    """Place of the first thing wrong with the plan itself. Types are strict: no bool, no float."""
    for name in ("session_id", "table_id"):
        value = getattr(plan, name)
        if type(value) is not str or not value:
            return "plan." + name
    if type(plan.planned_hands) is not int or plan.planned_hands < 1:
        return "plan.planned_hands"
    if type(plan.first_hand_seq) is not int or plan.first_hand_seq < 0:
        return "plan.first_hand_seq"
    if type(plan.rules) is not tuple or len(plan.rules) != len(_RULES):
        return "plan.rules"
    for name, pair in zip(_RULES, plan.rules):
        if type(pair) is not tuple or len(pair) != 2 or pair[0] != name:
            return "plan.rules"
        if type(pair[1]) is not int or pair[1] < 0:
            return "plan.rules." + name
    if type(plan.seats) is not tuple or len(plan.seats) < 2:
        return "plan.seats"
    owners = set()
    for i, pair in enumerate(plan.seats):
        if (type(pair) is not tuple or len(pair) != 2 or type(pair[0]) is not int or pair[0] != i
                or type(pair[1]) is not str or not pair[1] or pair[1] in owners):
            return f"plan.seats[{i}]"
        owners.add(pair[1])
    return None


def _prepare(store: HandStore, plan: FeedPlan, api, check_target):
    """Check everything and build every hand for the ledger, or return a refusal."""
    if place := _plan_error(plan):
        return FeedResult(False, "bad_plan", place)
    rules = dict(plan.rules)
    seats = [seat for seat, _ in plan.seats]
    owners = [t for _, t in plan.seats]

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

    if check_target is None:
        return FeedResult(False, "target_unverifiable", "target")
    if found := check_target(plan):
        return FeedResult(False, *found)
    return hands


def feed_session(store: HandStore, ledger, plan: FeedPlan, api, check_target) -> FeedResult:
    """`api` supplies the ledger's `TableHand` and `SeatResult` types (its module will do).

    `check_target(plan)` looks at the target ledger without writing and returns
    None or (code, place). Without one, nothing is sent.
    """
    hands = _prepare(store, plan, api, check_target)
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
