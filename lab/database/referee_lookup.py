"""D02-04C: whether one referee hand is in a store, read only (Issue #1, comment 8085701574).

After `submit_hand` has answered that the outcome is not known, the caller
reopens the store and asks here. `find_hand` converts the same referee report
with `audit_record`, reads the session once with `store.records(session_id)`
- the store's own checked read - and compares the canonical text of the hand
stored under that number with the text of the hand converted.

It answers with a status and a fixed code, nothing else: never a record, a
card, the seed, a name's own value or the text of an error. It does not
submit, does not read a second time, and does not begin or end a transaction.

  matched      the hand stored under this number is this hand, text for text
  conflict     another hand is stored under this number
  absent       this read found no hand under this number; it says no more
  rejected     the names, the hand number or the report are not usable; nothing was read
  unconfirmed  the read failed, or what it gave is not a session's hands; not a missing hand
"""

from dataclasses import dataclass

from .hand_record import dumps
from .referee_record import audit_record
from .referee_submit import _name_error

MATCHED = "matched"
CONFLICT = "conflict"
ABSENT = "absent"
REJECTED = "rejected"
UNCONFIRMED = "unconfirmed"


@dataclass(frozen=True)
class Lookup:
    status: str
    code: str


_UNKNOWN = Lookup(UNCONFIRMED, "outcome_unknown")


def find_hand(store, session_id, table, hand_no, stacks, button, rules, seed, report) -> Lookup:
    """Whether `store` holds this very hand of the session, by one read and no write."""
    for value in (session_id, table):
        code = _name_error(value)
        if code:
            return Lookup(REJECTED, code)
    if type(hand_no) is not int:
        return Lookup(REJECTED, "bad_type")
    if hand_no < 1:  # the conversion allows 0; here it would count back from the last hand
        return Lookup(REJECTED, "bad_value")
    converted = audit_record(table, hand_no, stacks, button, rules, seed, report)
    if not converted.ok:
        return Lookup(REJECTED, converted.code)
    try:
        sent = dumps(converted.record)
        hands = store.records(session_id)
        if type(hands) is not list:
            return _UNKNOWN
        if hand_no > len(hands):
            return Lookup(ABSENT, ABSENT)
        held = hands[hand_no - 1]
        if type(held) is not dict or type(held.get("hand_no")) is not int or held["hand_no"] != hand_no:
            return _UNKNOWN  # not the checked hands of a session, in order from the first
        same = dumps(held) == sent
    except Exception:  # noqa: BLE001 - a read that failed is not a missing hand, and its text is not passed on
        return _UNKNOWN
    return Lookup(MATCHED, MATCHED) if same else Lookup(CONFLICT, "hand_conflict")
