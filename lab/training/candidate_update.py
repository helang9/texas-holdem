"""CASH-02B: one reproducible update of the pressure candidate from checked training records, and nothing else.

Issue #1, comment 8132134110. A worked sample of the procedure on made-up
records. It changes no incumbent and no promotion rule, and it is not
training: nothing is played here.

`update(parent, name, value, partitions)` tries one parameter of `parent` at
`value` (the plan's first try: `open_bps` of `PRESSURE` from 5200 to 5000).

It reads `partitions["training"]` and no other partition, so that replacing
the evaluation data cannot change what it does. Every training record must be

    partition   "training" - a record that says anything else, such as an
                evaluation record put among them, refuses the update before
                anything is compared
    schedule    the name of the hand as scheduled; the same for both arms
    arm         "parent" or "trial"
    snapshot    the id of the snapshot that played: the parent's or the trial's
    seat, stream_seed
    decisions   [[view text, reply text], ...] - what this seat was shown and
                what it answered, in order
    net         this seat's net for the hand after rake and fees, a whole number
    checked     True: the hand was checked against the referee's record

and is checked again here: each view is this seat's own view and each reply a
legal answer to it, and an agent rebuilt from the arm's snapshot and the
record's stream gives the same replies to the same views. A schedule must
have exactly one record of each arm, at the same seat and stream. A record
that fails any of this, or a schedule with one arm, refuses the update -
`Refused(code)` - and no result is written.

The trial is kept only when the sum of its nets is strictly greater than the
parent's over the same schedules; equal or less, the parent stays. Either way
the `Update` holds the parent's id, the parameter, both values, the texts of
the snapshot before, tried and after, the sums, the number of schedules and
the SHA-256 of the training records it read. `Update.text()` is canonical and
`load_update` accepts that text only, so what is reloaded decides as what was
written.
"""

import hashlib
import json
from dataclasses import dataclass

from agents.seat_policy import (
    BadSnapshot,
    BadView,
    SeatAgent,
    Snapshot,
    load_snapshot,
    parse_view,
)

RECORD_KEYS = ("partition", "schedule", "arm", "snapshot", "seat", "stream_seed", "decisions", "net", "checked")
_LIMIT = 10**15


class Refused(ValueError):
    """The update was not made; the code says why and names no card and no amount."""


def _whole(value, low=0):
    return type(value) is int and low <= value <= _LIMIT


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


def _checked(record, arms):
    """(schedule, arm, seat, stream, net) of a record that is whole and reproduces; raises Refused."""
    if type(record) is not dict or set(record) != set(RECORD_KEYS):
        raise Refused("record_incomplete")
    if record["partition"] != "training":
        raise Refused("not_training")
    snap = arms.get(record["arm"]) if type(record["arm"]) is str else None
    if (snap is None or record["snapshot"] != snap.id or type(record["schedule"]) is not str or not record["schedule"]
            or not _whole(record["seat"]) or type(record["stream_seed"]) is not int or not _whole(record["net"], -_LIMIT)
            or record["checked"] is not True or type(record["decisions"]) is not list or not record["decisions"]):
        raise Refused("record_incomplete")
    agent = SeatAgent(snap, record["stream_seed"])
    for pair in record["decisions"]:
        if type(pair) is not list or len(pair) != 2 or any(type(x) is not str for x in pair):
            raise Refused("record_incomplete")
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
    return record["schedule"], record["arm"], record["seat"], record["stream_seed"], record["net"]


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


def update(parent: Snapshot, name: str, value: int, partitions) -> Update:
    """Try `name` at `value` against `parent` on the training records. See the module."""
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
    arms = {"parent": parent, "trial": trial}
    seen = {}
    for record in records:  # every record is checked before any is compared
        schedule, arm, seat, stream, net = _checked(record, arms)
        pair = seen.setdefault(schedule, {})
        if arm in pair:
            raise Refused("record_incomplete")
        pair[arm] = (seat, stream, net)
    if any(set(pair) != {"parent", "trial"} or pair["parent"][:2] != pair["trial"][:2] for pair in seen.values()):
        raise Refused("record_incomplete")
    parent_net = sum(pair["parent"][2] for pair in seen.values())
    trial_net = sum(pair["trial"][2] for pair in seen.values())
    kept = trial_net > parent_net
    evidence = hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return Update(parent.id, name, parent.get(name), value, kept, parent.text(), trial.text(),
                  trial.text() if kept else parent.text(), len(seen), parent_net, trial_net, evidence)


def load_update(text: str) -> Update:
    """The update of a canonical text, and of nothing else."""
    try:
        raw = json.loads(text) if type(text) is str else None
        found = Update(**raw)
        before, tried = load_snapshot(found.before_text), load_snapshot(found.tried_text)
        sound = (found.text() == text and before.id == found.parent and before.changed(found.parameter, found.tried) == tried
                 and before.get(found.parameter) == found.before and found.before != found.tried and type(found.kept) is bool
                 and found.after_text == (found.tried_text if found.kept else found.before_text)
                 and found.kept == (found.trial_net > found.parent_net) and _whole(found.schedules, 1)
                 and all(_whole(x, -_LIMIT) for x in (found.parent_net, found.trial_net))
                 and type(found.evidence) is str and len(found.evidence) == 64)
    except (ValueError, TypeError, KeyError):
        sound = False
    if not sound:
        raise Refused("bad_update")
    return found
