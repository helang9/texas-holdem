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

A call
1. deals the next hands of the run, at most `request`, asking `permit()`
   before each one and dealing it only on a True. The hands before them are
   played again from the same seeds without a permit - they were permitted
   when they were first dealt - and must come out as they did;
2. when the last hand of the run has been dealt, has `settle_run` play the run
   again and check it hand by hand, store it, book it and give its figures;
3. reads the source once more and must find every hand of the run there;
4. returns how many permits it was given in this call: that many hands, and
   no other, were dealt for the first time in it.

`permits` holds, in order, the number of the hand each permit was used for:
one permit, one hand. `result` is the settled run's figures and is there only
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


class FullFlow:
    def __init__(self, table, funding, button, rules, seeds, table_of, plan, store, ledger, api, *, settle=settle_run,
                 check=check_session):
        self._run = (table, funding, button, rules)
        self._seeds = tuple(seeds)  # taken once
        self._table_of, self._books = table_of, (plan, store, ledger, api)
        self._settle, self._check = settle, check
        self._hands = ()
        self.permits = []
        self.result = None
        self.state = "open"  # then "short", "failed" or "settled": none of them is left again

    def _fail(self, code):
        self.state, self.result = "failed", None
        raise FlowError(code)

    def _dealt(self, upto, permit):
        """The run's first `upto` hands, a permit asked for each one beyond those dealt before; and whether one was refused."""
        table, funding, button, rules = self._run
        known, asked = len(self._hands), []
        deal = self._table_of()

        def gated(hand_no, stacks, button, *, rules, deal_seed):
            if hand_no > known:
                if permit is None or hand_no != known + len(asked) + 1 or permit() is not True:
                    raise _NoPermit
                asked.append(hand_no)
                self.permits.append(hand_no)
            return deal(hand_no, stacks, button, rules=rules, deal_seed=deal_seed)

        try:
            return deal_rebuy_session(table, funding, button, rules, self._seeds[:upto], gated), len(asked), False
        except _NoPermit:
            return None, len(asked), True

    def __call__(self, request, train_seeds, train_opponents, permit):
        if self.state != "open":
            if self.state == "failed":
                raise FlowError("flow_failed")
            return 0  # settled, or stopped short: no hand is dealt, so no permit is asked
        if type(request) is not int or request < 1 or not callable(permit):
            self._fail("bad_request")
        known = len(self._hands)
        upto = min(known + request, len(self._seeds))
        if upto == known:
            self._fail("run_empty")
        dealt, granted, refused = self._dealt(upto, permit)
        if refused:
            # What was permitted and dealt stays counted; the run as a whole is short and is never stored.
            self.state = "short"
            return granted
        if dealt.status != COMPLETE or len(dealt.hands) != upto or granted != upto - known:
            self._fail("deal_failed")
        if dealt.hands[:known] != self._hands:
            self._fail("run_differs")  # played again, the earlier hands are not the ones that were permitted
        self._hands = dealt.hands
        if upto < len(self._seeds):
            return granted
        plan, store, ledger, api = self._books
        try:
            settled = self._settle(dealt, plan, self._run[1], store, ledger, api)
            if settled.ok is not True:
                self._fail("settle_failed")
            read = self._check(store, plan.session_id, list(dealt.hands))
            if read.status != MATCHED:
                self._fail("reread_failed")
        except FlowError:
            raise
        except Exception:  # noqa: BLE001 - its text may quote hands and is not passed on
            self.state, self.result = "failed", None
            raise FlowError("flow_failed") from None
        if self.permits != list(range(1, len(dealt.hands) + 1)):
            self._fail("permits_differ")
        self.state, self.result = "settled", settled
        return granted
