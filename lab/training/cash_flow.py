"""CASH-02A: one cash run as the step of a trial - permit, deal and decide, check, store, settle, read again.

Issue #1, plan 8132134110, item 1. `run_trial` calls a step with
`(request, train_seeds, train_opponents, permit)` and holds it to one permit a
hand. `FullFlow` is such a step for one fixed run: a table, its funding, its
button, rules and seeds, a `table_of` that gives a new referee with its seat
agents as they are at the first hand (the deciding is its part; a referee
that has played has streams and memories that have moved, so each dealing
starts from a new one), and the plan, store, ledger and api of the batch path
(`settle_run`, CASH-01 step 4). All of it runs inside the call the guard
measures.

The flow is made for one run of the trial book: `run_id`, and `live(run_id)`
that says whether that run is the one in progress (`t0_entry.run_in_progress`
reads it from the book). With it are fixed the whole schedule - `seeds`, the
training seeds the guard hands over - and the `opponents`.

A call
0. is refused - nothing dealt, no permit asked, nothing written, and the flow
   failed for good - unless the run is in progress and the seeds and
   opponents handed over are the fixed ones, item for item;
1. deals the next hands of the run, at most `request`, asking `permit()`
   before each one and dealing it only on a True. The hands before them are
   not played again: the referee - one, made by `table_of` at the first call -
   is asked for new hands only;
2. when the last hand of the run has been dealt, has `settle_run` play the run
   again and check it hand by hand, store it, book it and give its figures;
3. reads the source once more and must find every hand of the run there;
4. returns how many permits it was given in this call: that many hands, and
   no other, were dealt for the first time in it.

`permits` gives, in order, the number of the hand each permit was used for:
one permit, one hand - a copy of the flow's own record, which is checked
before anything is stored. `result` is the settled run's figures and is there only
when the whole run was dealt, settled and read again. A run that is stopped
short - a permit refused - is not stored and has no result, now or in a later
call; neither has one in which anything failed. A failure is raised as
`FlowError` with a fixed code and nothing else: no card, seed, record or
error text.

One writer, virtual cents, the stand-in table. Nothing here starts a process.
"""

from database.referee_batch import settle_run
from database.referee_deal import COMPLETE
from database.referee_rebuy_deal import deal_rebuy_session
from database.referee_session import MATCHED, check_session


class FlowError(Exception):
    """The run cannot go on; `code` says why."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class _NoPermit(BaseException):
    """Leaves the dealing at the hand that was not permitted (never caught as an ordinary failure on the way)."""


class _Differs(BaseException):
    """An earlier hand is asked for with other stacks, button, rules or seed than it was dealt with."""


def _fixed(names, kind):
    """The names as a tuple when they are a tuple or list of exactly that type, without one twice; else None."""
    if type(names) not in (tuple, list) or any(type(name) is not kind for name in names) or len(set(names)) != len(names):
        return None
    return tuple(names)


class FullFlow:
    def __init__(self, table, funding, button, rules, seeds, table_of, plan, store, ledger, api, *, run_id, live, opponents,
                 settle=settle_run, check=check_session):
        self._run = (table, funding, button, rules)
        self._seeds = _fixed(seeds, int)  # taken once; None when it is no schedule
        self._opponents = _fixed(opponents, str)
        self._table_of, self._books = table_of, (plan, store, ledger, api)
        self._settle, self._check = settle, check
        self._run_id, self._live = run_id, live
        self._deal, self._hands, self._asked_with, self._answers = None, (), [], []
        self._permits = []
        self.result = None
        self.state = "open"  # then "short", "failed" or "settled": none of them is left again

    @property
    def permits(self):
        """The number of the hand each permit was used for, in order: a copy - the flow's own record is not reachable."""
        return tuple(self._permits)

    @property
    def run_id(self):
        return self._run_id

    @property
    def seeds(self):
        return self._seeds

    @property
    def opponents(self):
        return self._opponents

    def _fail(self, code):
        self.state, self.result = "failed", None
        raise FlowError(code)

    def _dealt(self, upto, permit):
        """The run's first `upto` hands, a permit asked for each one beyond those dealt before; and whether one was refused.

        The hands dealt before are not played again: the referee is asked for the new ones only, and for an earlier
        hand the session's own bookkeeping is given what the referee answered then - if it asks with what it asked
        with then."""
        table, funding, button, rules = self._run
        known, asked = len(self._hands), []

        def gated(hand_no, stacks, button, *, rules, deal_seed):
            with_ = (hand_no, tuple(stacks), button, rules, deal_seed)
            if hand_no <= known:
                if self._asked_with[hand_no - 1] != with_:
                    raise _Differs
                return self._answers[hand_no - 1]
            if permit is None or hand_no != known + len(asked) + 1 or permit() is not True:
                raise _NoPermit
            asked.append(hand_no)
            self._permits.append(hand_no)
            answer = self._deal(hand_no, stacks, button, rules=rules, deal_seed=deal_seed)
            self._asked_with.append(with_)
            self._answers.append(answer)
            return answer

        try:
            return deal_rebuy_session(table, funding, button, rules, self._seeds[:upto], gated), len(asked), False
        except _NoPermit:
            return None, len(asked), True

    def __call__(self, request, train_seeds, train_opponents, permit):
        if self.state != "open":
            if self.state == "failed":
                raise FlowError("flow_failed")
            return 0  # settled, or stopped short: no hand is dealt, so no permit is asked
        # Before the first permit, and before every later one: this is the run the flow was made for, and that run
        # is the one in progress; the whole schedule and the opponents are the ones fixed with the flow. A flow is
        # not carried on under another run, or after its own has ended (review 8138265718).
        try:
            live = self._live(self._run_id) is True
        except Exception:  # noqa: BLE001
            live = False
        if not live:
            self._fail("run_not_live")
        if self._seeds is None or self._opponents is None or _fixed(train_seeds, int) != self._seeds:
            self._fail("schedule_differs")
        if _fixed(train_opponents, str) != self._opponents:
            self._fail("opponents_differ")
        if type(request) is not int or request < 1 or not callable(permit):
            self._fail("bad_request")
        known = len(self._hands)
        upto = min(known + request, len(self._seeds))
        if upto == known:
            self._fail("run_empty")
        try:
            if self._deal is None:
                self._deal = self._table_of()
            dealt, granted, refused = self._dealt(upto, permit)
        except _Differs:
            self._fail("run_differs")
        except Exception:  # noqa: BLE001 - its text may quote hands and is not passed on
            self._fail("deal_failed")
        if refused:
            # What was permitted and dealt stays counted; the run as a whole is short and is never stored.
            self.state = "short"
            return granted
        if dealt.status != COMPLETE or len(dealt.hands) != upto or granted != upto - known:
            self._fail("deal_failed")
        if dealt.hands[:known] != self._hands:
            self._fail("run_differs")  # the earlier hands are not the ones that were permitted
        self._hands = dealt.hands
        if upto < len(self._seeds):
            return granted
        # Before anything is written: one permit a hand, in order, by the flow's own record (review 8138646088).
        if self._permits != list(range(1, len(dealt.hands) + 1)) or len(self._answers) != len(dealt.hands):
            self._fail("permits_differ")
        plan, store, ledger, api = self._books
        try:
            settled = self._settle(dealt, plan, self._run[1], store, ledger, api)
            code = None if settled.ok is True else "settle_failed"
            if code is None and self._check(store, plan.session_id, list(dealt.hands)).status != MATCHED:
                code = "reread_failed"
        except Exception:  # noqa: BLE001 - whatever it is, a FlowError of another's making too: its text is not passed on
            code = "flow_failed"
        if code:
            self._fail(code)
        self.state, self.result = "settled", settled
        return granted
