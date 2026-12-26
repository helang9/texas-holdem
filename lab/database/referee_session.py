"""D02-04D: the hands a referee expects of a session against the hands a store holds, read only.

Issue #1, comment 8086769104. Looking only for the last hand can miss an
earlier one stored under another seed with the same outcome, so the caller
gives its reports from the first hand on and `check_session` compares them all
with one read: every report is converted with `audit_record`, the session is
read once with `store.records(session_id)`, and canonical texts are compared
hand by hand.

It answers with a status, a fixed code and, where a hand is pointed at, its
number - never a record, a card, a seed, a name's own value or the text of an
error. It does not submit, read twice, count hands by another call, or begin
or end a transaction. It does not say whether play may go on.

  matched      the store holds exactly these hands
  conflict     the first hand, of those both have, that is not the same (hand_no)
  missing      all the store holds is the same; the first expected hand it lacks (hand_no)
  extra        all that is expected is the same; the first hand held beyond it (hand_no)
  rejected     the names, the list or one of its hands is not usable; nothing was read
  unconfirmed  the read failed or cannot be relied on; nothing is said of any hand
"""

from dataclasses import dataclass

from .hand_record import dumps
from .referee_record import audit_record
from .referee_submit import _name_error

MATCHED = "matched"
CONFLICT = "conflict"
MISSING = "missing"
EXTRA = "extra"
REJECTED = "rejected"
UNCONFIRMED = "unconfirmed"
_FIELDS = frozenset({"table", "hand_no", "stacks", "button", "rules", "seed", "report"})


@dataclass(frozen=True)
class Check:
    status: str
    code: str
    hand_no: int | None = None


_UNKNOWN = Check(UNCONFIRMED, "outcome_unknown")


def _texts(session_id, hands):
    """The canonical text of every expected hand, or the code the batch is refused with."""
    code = _name_error(session_id)
    if code:
        return None, code
    if type(hands) not in (list, tuple):
        return None, "bad_type"
    texts = []
    for number, hand in enumerate(hands, 1):
        if type(hand) is not dict or any(type(name) is not str for name in hand):
            return None, "bad_type"  # a name that only compares equal to a field's cannot be passed on as one
        if set(hand) != _FIELDS:
            return None, "unknown_field" if set(hand) - _FIELDS else "missing_field"
        code = _name_error(hand["table"])
        if code:
            return None, code
        if hand["table"] != hands[0]["table"]:
            return None, "table_mismatch"
        if type(hand["hand_no"]) is not int:
            return None, "bad_type"
        if hand["hand_no"] != number:  # from 1, each one more than the last: no gap, none twice
            return None, "hand_number_gap"
        converted = audit_record(**hand)
        if not converted.ok:
            return None, converted.code
        texts.append(dumps(converted.record))
    return texts, None


def check_session(store, session_id, hands) -> Check:
    """Whether `store` holds exactly the expected `hands` of the session, by one read and no write."""
    texts, code = _texts(session_id, hands)
    if code:
        return Check(REJECTED, code)
    try:
        held = store.records(session_id)
        if type(held) is not list:
            return _UNKNOWN
        for number, record in enumerate(held, 1):
            if type(record) is not dict or type(record.get("hand_no")) is not int or record["hand_no"] != number:
                return _UNKNOWN  # not the checked hands of a session, in order from the first
        differs = next((n for n, (text, record) in enumerate(zip(texts, held), 1) if dumps(record) != text), None)
    except Exception:  # noqa: BLE001 - a read that failed says nothing of any hand, and its text is not passed on
        return _UNKNOWN
    if differs is not None:
        return Check(CONFLICT, "hand_conflict", differs)
    if len(held) < len(texts):
        return Check(MISSING, "hand_missing", len(held) + 1)
    if len(held) > len(texts):
        return Check(EXTRA, "hand_extra", len(texts) + 1)
    return Check(MATCHED, MATCHED)
