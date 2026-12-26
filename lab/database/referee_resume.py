"""D02-04E: at the caller's request, the first missing hand of a session written - one, after a check.

Issue #1, comment 8088813595. A second hand submitted alone is accepted by a
store whose first hand was played under another seed, since the two follow on
each other all the same. So nothing is written here before `check_session` has
compared every hand the store holds with the caller's reports.

`advance_session` is for one writer, a list of reports that does not change
during the call, and a store already open. It calls `check_session` once; only
when that names a first missing hand does it call `submit_hand` for that hand,
once; and only when the store answers that the hand is stored does it call
`check_session` a second time, which must find exactly that one hand more.

It answers with a status, a fixed code, a hand number where one is meant, and
whether `store.submit` was called - never a record, a name, a card, a seed or
the text of an error. It does not retry, begin or end a transaction, change a
stored hand, or say that play may go on.

  matched      the first check found every expected hand stored; nothing was written
  advanced     hand_no was missing, was submitted, and the second check found it and no other change
  conflict, extra, rejected, unconfirmed
               as the first check said; nothing was written
  any other answer of the submission (duplicate_ignored, conflict, rejected, unconfirmed)
               as `submit_hand` said, without a hand number: no progress is claimed
  unconfirmed  also when the store said stored and the second check failed or disagreed
"""

from dataclasses import dataclass

from .referee_session import MATCHED as _MATCHED
from .referee_session import MISSING, UNCONFIRMED, Check, check_session
from .referee_submit import submit_hand

MATCHED = _MATCHED
ADVANCED = "advanced"


@dataclass(frozen=True)
class Step:
    status: str
    code: str
    hand_no: int | None = None
    submitted: bool = False


def advance_session(store, session_id, hands) -> Step:
    """Check the session, then submit its first missing hand if there is one - at most one write."""
    first = check_session(store, session_id, hands)
    if first.status != MISSING:
        return Step(first.status, first.code, first.hand_no)
    number = first.hand_no
    sent = submit_hand(store, session_id, **hands[number - 1])
    if sent.status != "accepted":
        return Step(sent.status, sent.code, None, sent.submitted)
    expected = Check(MATCHED, MATCHED) if number == len(hands) else Check(MISSING, first.code, number + 1)
    if check_session(store, session_id, hands) != expected:  # said to be stored, and not found so
        return Step(UNCONFIRMED, "outcome_unknown", None, True)
    return Step(ADVANCED, ADVANCED, number, True)
