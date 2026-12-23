"""Read-only check that the stored hands of one session form one cash game.

Scope: one table, fixed seats, no transfers between hands. The first hand
fixes the number of seats, the rules and the starting stacks. Every later hand
must keep the seat count and the whole rule set, move the button one seat on,
and start each seat on the stack it ended the previous hand with. Chips are
conserved hand by hand: the starting total equals the current stacks plus the
rake taken so far.

The check is called per session and only reads. It first runs the store's own
audit; if that fails, its code and place are passed on unchanged and no totals
are given. An empty session has no result either. If the hands check out one
by one but do not connect, the first break is named by hand and field, and the
totals cover only the hands before it.

A hand that leaves a seat with no chips is counted in full and ends the
segment. A hand after it is reported as a segment boundary: nothing is topped
up, and nothing is concluded about a bust or about whose money comes next.

Results carry codes, places and chip totals; no cards, seeds or record text.
"""

from dataclasses import dataclass

from .hand_store import HandStore

_RULES = ("sb", "bb", "ante", "rake_bps", "cap")


@dataclass(frozen=True)
class Continuity:
    """`hands`, `net` and `rake` cover the connected hands from hand 1 on.

    With `ok` false they stop before the first break and are not a result for
    the session; after a failed store audit they are absent altogether.
    """

    ok: bool
    code: str = "ok"
    path: str = ""
    hands: int = 0
    net: tuple[int, ...] | None = None
    rake: int | None = None
    start_total: int | None = None
    empty_seats: tuple[int, ...] = ()


def _break(previous: dict, record: dict) -> tuple[str, str] | None:
    """The first field in which `record` does not continue `previous`."""
    after = [row["stack_after"] for row in previous["seats"]]
    if 0 in after:
        return "segment_boundary", ""
    if len(record["stacks"]) != len(after):
        return "seat_count_changed", "stacks"
    for name in _RULES:
        if record["rules"][name] != previous["rules"][name]:
            return "rules_changed", "rules." + name
    if record["button"] != (previous["button"] + 1) % len(after):
        return "button_not_rotated", "button"
    for seat, (stack, carried) in enumerate(zip(record["stacks"], after)):
        if stack != carried:
            return "stack_not_carried", f"stacks[{seat}]"
    return None


def check_session(store: HandStore, session_id: str) -> Continuity:
    audit = store.audit(session_id)
    if not audit.ok:
        return Continuity(False, audit.code, audit.path)
    if audit.hands == 0:
        return Continuity(False, "empty_session")
    records = store.records(session_id)

    start = records[0]["stacks"]
    total = sum(start)
    after, rake, hands, previous = list(start), 0, 0, None

    def result(ok, code="ok", path=""):
        net = tuple(a - s for a, s in zip(after, start))
        empty = tuple(i for i, x in enumerate(after) if x == 0)
        return Continuity(ok, code, path, hands, net, rake, total, empty)

    for record in records:
        place = f"hand[{record['hand_no']}]"
        if previous is not None and (found := _break(previous, record)):
            return result(False, found[0], place + ("." + found[1] if found[1] else ""))
        new_after = [row["stack_after"] for row in record["seats"]]
        if sum(new_after) + rake + record["rake"] != total:
            return result(False, "chips_not_conserved", place + ".rake")
        after, rake, hands, previous = new_after, rake + record["rake"], hands + 1, record
    return result(True)
