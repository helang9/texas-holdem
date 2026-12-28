"""CASH-02B: one reproducible update of the pressure candidate from checked training records, and nothing else.

Issue #1, comment 8132134110. A worked sample of the procedure on made-up
records. It changes no incumbent and no promotion rule, and it is not
training: nothing is played here.

`update(parent, name, value, schedule, checked, partitions)` tries one
parameter of `parent` at `value` (the plan's first try: `open_bps` of
`PRESSURE` from 5200 to 5000).

Three things are compared before any net is (review 8132733824):

  schedule    fixed beforehand: one row a hand - schedule (its name),
              partition "training", deal, seat, stream_seed. Every row is
              played once by each arm; a hand that is not on it, or one of it
              that is missing, refuses the update.
  checked     the per-hand record checked independently of the seat's own
              (the referee's): schedule, arm, deal, seat, stream_seed,
              decisions (how many), digest (SHA-256 of the seat's views and
              replies in order), net after rake and fees.
  partitions  only `partitions["training"]` is read, so that replacing the
              evaluation data cannot change the result. A training record:
              partition, schedule, arm, snapshot, deal, seat, stream_seed,
              decisions [[view text, reply text], ...], net, checked True.

A record must agree with its schedule row in deal, seat and stream and with
its checked row in the number, order and content of its decisions and in its
net. It is then checked again here: each view is this seat's own view and
each reply a legal answer to it, and an agent rebuilt from the arm's snapshot
and the record's stream gives the same replies to the same views. The two
arms of a hand must have been shown the same first view - the same deal from
the same seat; after the first decision they may see different things. A
record that says any partition but "training" refuses the update before
anything is compared. Any failure is `Refused(code)` and nothing is written.

The trial is kept only when the sum of its nets is strictly greater than the
parent's over the whole schedule; equal or less, the parent stays. Either way
the `Update` holds the parent's id, the parameter, both values, the texts of
the snapshot before, tried and after, the sums, the number of hands and the
SHA-256 of the schedule, the checked rows and the training records. A net is
at most 10^12 either way and a schedule at most 10^6 hands; `update` reloads
what it is about to return, so that every update given out can be loaded.
`load_update` accepts the canonical text only.
"""

import hashlib
import json
import re
from dataclasses import dataclass

from agents.seat_policy import (
    BadSnapshot,
    BadView,
    SeatAgent,
    Snapshot,
    load_snapshot,
    parse_view,
)

RECORD_KEYS = ("partition", "schedule", "arm", "snapshot", "deal", "seat", "stream_seed", "decisions", "net", "checked")
SCHEDULE_KEYS = ("schedule", "partition", "deal", "seat", "stream_seed")
CHECKED_KEYS = ("schedule", "arm", "deal", "seat", "stream_seed", "decisions", "digest", "net")
NET_LIMIT = 10**12  # of one hand, either way
HANDS_LIMIT = 10**6
_HEX = re.compile(r"[0-9a-f]{64}")


class Refused(ValueError):
    """The update was not made; the code says why and names no card and no amount."""


def _whole(value, low=0, high=10**15):
    return type(value) is int and low <= value <= high


def _name(value):
    return type(value) is str and 0 < len(value) <= 200


def digest(decisions) -> str:
    """The name of a seat's views and replies in a hand, in their order."""
    return hashlib.sha256(json.dumps(decisions, separators=(",", ":")).encode()).hexdigest()


def _legal(view, reply, seat):
    if type(reply) is not dict or set(reply) != {"seat", "turn", "action", "target"}:
        return False
    if type(reply["seat"]) is not int or type(reply["turn"]) is not int or (reply["seat"], reply["turn"]) != (seat, view["turn"]):
        return False
    legal, action, target = view["legal"], reply["action"], reply["target"]
    if action == "raise_to":
        return legal["minimum"] is not None and type(target) is int and legal["minimum"] <= target <= legal["maximum"]
    if target is not None:
        return False
    return action == "fold" or (action == "check" and legal["call"] == 0) or (action == "call" and legal["call"] > 0)


def _replayed(record, snap):
    """Every view the seat's own, every reply legal, and the snapshot at this stream answers the same."""
    agent = SeatAgent(snap, record["stream_seed"])
    for pair in record["decisions"]:
        try:
            view = parse_view(pair[0])
            reply = json.loads(pair[1])
        except (BadView, ValueError):
            raise Refused("record_incomplete") from None
        if view["seat"] != record["seat"] or not _legal(view, reply, record["seat"]):
            raise Refused("record_incomplete")
        try:
            again = agent.act(pair[0])
        except BadView:
            raise Refused("record_incomplete") from None
        if again != pair[1]:
            raise Refused("not_reproduced")


def _table(schedule, checked, records, arms):
    """{name: {arm: record}} of records that are all of the schedule, agree with the checked rows and reproduce."""
    if type(schedule) not in (list, tuple) or not 0 < len(schedule) <= HANDS_LIMIT or type(checked) not in (list, tuple):
        raise Refused("schedule_incomplete")
    fixed = {}
    for row in schedule:
        if (type(row) is not dict or set(row) != set(SCHEDULE_KEYS) or not _name(row["schedule"]) or row["schedule"] in fixed
                or not _name(row["deal"]) or not _whole(row["seat"], 0, 8) or type(row["stream_seed"]) is not int):
            raise Refused("schedule_incomplete")
        if row["partition"] != "training":
            raise Refused("not_training")
        fixed[row["schedule"]] = row
    if len({row["deal"] for row in schedule}) != len(schedule):
        raise Refused("schedule_incomplete")  # one deal, one hand: a deal used twice is two names for one sample
    proof = {}
    for row in checked:
        if (type(row) is not dict or set(row) != set(CHECKED_KEYS) or type(row["schedule"]) is not str or type(row["arm"]) is not str
                or (row["schedule"], row["arm"]) in proof or not _whole(row["decisions"], 1) or type(row["digest"]) is not str
                or not _name(row["deal"]) or not _whole(row["seat"], 0, 8) or type(row["stream_seed"]) is not int
                or not _HEX.fullmatch(row["digest"]) or not _whole(row["net"], -NET_LIMIT, NET_LIMIT)):
            raise Refused("checked_incomplete")
        proof[row["schedule"], row["arm"]] = row
    if set(proof) != {(name, arm) for name in fixed for arm in arms}:
        raise Refused("checked_incomplete")
    for record in records:  # no record of another partition is looked at any further, and none is compared
        if type(record) is not dict or set(record) != set(RECORD_KEYS):
            raise Refused("record_incomplete")
        if record["partition"] != "training":
            raise Refused("not_training")
    table = {name: {} for name in fixed}
    for record in records:
        name, arm = record["schedule"], record["arm"]
        if type(name) is not str or type(arm) is not str or (name, arm) not in proof or arm in table[name]:
            raise Refused("record_incomplete")
        decisions = record["decisions"]
        if (record["snapshot"] != arms[arm].id or record["checked"] is not True or type(decisions) is not list or not decisions
                or any(type(pair) is not list or len(pair) != 2 or any(type(x) is not str for x in pair) for pair in decisions)
                or not _whole(record["net"], -NET_LIMIT, NET_LIMIT)):
            raise Refused("record_incomplete")
        plan, seen = fixed[name], proof[name, arm]
        if any(row[key] != plan[key] or type(row[key]) is not type(plan[key])  # 2.0 is not seat 2 and False is not stream 0
               for row in (record, seen) for key in ("deal", "seat", "stream_seed")):
            raise Refused("schedule_mismatch")
        if (len(decisions), digest(decisions), record["net"]) != (seen["decisions"], seen["digest"], seen["net"]):
            raise Refused("checked_mismatch")
        _replayed(record, arms[arm])
        table[name][arm] = record
    for pair in table.values():
        if set(pair) != set(arms):
            raise Refused("record_incomplete")
        if len({pair[arm]["decisions"][0][0] for arm in arms}) != 1:
            raise Refused("schedule_mismatch")  # the two arms were not dealt the same hand at the same seat
    return table


@dataclass(frozen=True)
class Update:
    parent: str  # the id of the snapshot before
    parameter: str
    before: int
    tried: int
    kept: bool  # the trial was strictly better
    before_text: str
    tried_text: str
    after_text: str  # tried_text when kept, before_text otherwise
    schedules: int
    parent_net: int
    trial_net: int
    evidence: str  # SHA-256 of the training records read

    def text(self) -> str:
        return json.dumps(self.__dict__, sort_keys=True, separators=(",", ":"))

    def after(self) -> Snapshot:
        return load_snapshot(self.after_text)


def update(parent: Snapshot, name: str, value: int, schedule, checked, partitions) -> Update:
    """Try `name` at `value` against `parent` on the scheduled training hands. See the module."""
    try:
        if type(parent) is not Snapshot:
            raise BadSnapshot
        trial = parent.changed(name, value)
    except (BadSnapshot, TypeError):
        raise Refused("bad_trial") from None
    if trial == parent:
        raise Refused("bad_trial")
    records = partitions.get("training") if type(partitions) is dict else None
    if type(records) is not list or not records:
        raise Refused("record_incomplete")
    table = _table(schedule, checked, records, {"parent": parent, "trial": trial})
    parent_net = sum(pair["parent"]["net"] for pair in table.values())
    trial_net = sum(pair["trial"]["net"] for pair in table.values())
    kept = trial_net > parent_net
    read = json.dumps([list(schedule), list(checked), records], sort_keys=True, separators=(",", ":"))
    found = Update(parent.id, name, parent.get(name), value, kept, parent.text(), trial.text(),
                   trial.text() if kept else parent.text(), len(table), parent_net, trial_net,
                   hashlib.sha256(read.encode()).hexdigest())
    if load_update(found.text()) != found:  # never: what is given out can be loaded
        raise Refused("bad_update")
    return found


def load_update(text: str) -> Update:
    """The update of a canonical text, and of nothing else: the same types, ranges and evidence format `update` writes."""
    try:
        raw = json.loads(text) if type(text) is str else None
        found = Update(**raw)
        before, tried = load_snapshot(found.before_text), load_snapshot(found.tried_text)
        most = NET_LIMIT * found.schedules if _whole(found.schedules, 1, HANDS_LIMIT) else -1
        sound = (found.text() == text and before.id == found.parent and type(found.parameter) is str
                 and type(found.before) is int and type(found.tried) is int
                 and before.changed(found.parameter, found.tried) == tried
                 and before.get(found.parameter) == found.before and found.before != found.tried and type(found.kept) is bool
                 and found.after_text == (found.tried_text if found.kept else found.before_text)
                 and all(_whole(x, -most, most) for x in (found.parent_net, found.trial_net))
                 and found.kept == (found.trial_net > found.parent_net)
                 and type(found.evidence) is str and _HEX.fullmatch(found.evidence) is not None)
    except (ValueError, TypeError, KeyError):
        sound = False
    if not sound:
        raise Refused("bad_update")
    return found
