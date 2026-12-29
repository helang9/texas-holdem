"""CASH-05A: one table's run in the shape a call of its step can be handed on in.

Issue #1, comment 8162722153. NOT RELEASED: nothing here starts a process, and nothing here has timed anything.

`FullFlow` is one table: its step deals on the flow itself. `chunk_handover.Handing` hands a call of a run's step to
a worker that shares nothing with the caller but text - and takes a *run*: something that can be made again from
plain values, that gives a receipt of each call and takes each receipt over. `ScenarioRun` and `EvaluationRun`
are such runs, of many tables. `TableRun` is the same for the one table of a `FullFlow`, however many hands a call
is asked for:

  `_chunk`   the step a supervisor is handed: the flow's own step, and a `Receipt` of where it left the table;
  `_take`    a receipt taken over, in order: the hands it adds dealt again here (`FullFlow._adopt`), no permit asked;
  `run`      the one way in - the flow's own, with every call's receipt taken over before the entry hears of the call.

A call starts only from progress that was confirmed, as with the other runs: a flow that stands further than the
last receipt taken has a receipt missing, and asks for no permit.
"""

import copy

from .cash_flow import FlowError, FullFlow
from .cash_scenarios import Receipt, _file_of, _Relay

MADE = ("table", "funding", "button", "rules", "roles", "lineup", "streams", "hero", "plan", "hero_may_bust")


class TableRun:
    def __init__(self, table, funding, button, rules, roles, lineup, streams, hero, plan, books, api, *, run_id, trial_id, live,
                 hero_may_bust=False):
        books = [tuple(pair) for pair in books]
        if len(books) != 1 or len(books[0]) != 2:
            raise FlowError("bad_table")
        self._flow = FullFlow(table, funding, button, rules, roles, lineup, streams, hero, plan, *books[0], api, run_id=run_id,
                              trial_id=trial_id, live=live, hero_may_bust=hero_may_bust)
        # What the run was made with, as the flow holds it - its own copies, in plain values (`Order.made`).
        self._made = dict(zip(MADE, (table, self._flow._run[1], button, self._flow._run[3], roles, self._flow._lineup,
                                     self._flow._streams, hero, self._flow._books[0], hero_may_bust is True), strict=True))
        self._books, self._api = books, api
        self._files = self._told()
        self._run_id, self._trial_id = run_id, trial_id
        self._confirmed, self._begun = (0, 0), False  # (tables done, permits taken) of the last receipt taken over
        self.state, self.result = "open", None

    @property
    def flow(self):
        return self._flow

    def _fail(self, code):
        self.state, self.result = "failed", None
        raise FlowError(code)

    def _stands(self):
        flow = self._flow
        return (1 if flow.state == "settled" else 0, len(flow.permits))

    def _told(self):
        """What file the table's store and ledger was when this run was made (review 8165616073); None if it could
        not be told."""
        try:
            return tuple(tuple(None if one is None else _file_of(one) for one in pair) for pair in self._books)
        except Exception:  # noqa: BLE001
            return None

    def prepared(self):
        """Before the run is entered: the table made and its opening checked whole, no permit asked and nothing
        registered - the code of what is wrong with it, or None. What is made here is what the run deals on."""
        flow = self._flow
        if self.state != "open" or flow.state != "open" or flow.permits or self._confirmed != (0, 0):
            return "run_not_new"
        if flow._deal is not None:
            return None
        try:
            return flow._start()
        except Exception:  # noqa: BLE001 - whatever was handed in: nothing is begun on it
            return "bad_plan"

    def _chunk(self, request, train_seeds, train_opponents, permit):
        flow, before = self._flow, self._stands()
        if self.state == "failed":
            raise FlowError("flow_failed")
        if before != self._confirmed:
            self._fail("receipt_missing")
        try:
            flow._step(request, train_seeds, train_opponents, permit)
        except FlowError:
            self.state, self.result = "failed", None
            raise
        self.state, self.result = flow.state, (None if flow.result is None else (flow.result,))
        table = (0, *flow.evidence, flow.permits, flow.busted, flow.state, copy.deepcopy(flow.result))
        return Receipt(self._run_id, self._trial_id, before, (1,) * (len(flow.permits) - before[1]), flow.state, (table,))

    @property
    def _permits(self):
        return [1] * len(self._flow.permits)

    def _resume(self, done, permits):
        """One table is taken over from its first hand: there is nothing settled before it to stand after."""
        return None if (done, permits) == (0, ()) and self._confirmed == (0, 0) else "order_differs"

    def _take(self, receipt):
        """Take a call's receipt over: the code of why it cannot be, or None."""
        try:
            flow = self._flow
            if type(receipt) is not Receipt or (receipt.run_id, receipt.trial_id) != (self._run_id, self._trial_id):
                return "receipt_unknown"
            # (where it starts from is two counts, and False no 0: review 8169517874)
            if self.state == "failed" or not FullFlow._alike(receipt.before, self._confirmed) or type(receipt.before) is not tuple:
                return "receipt_out_of_order"
            if receipt.state not in ("open", "short", "settled") or type(receipt.tables) is not tuple or len(receipt.tables) != 1 \
                    or type(receipt.tables[0]) is not tuple or len(receipt.tables[0]) != 7 or type(receipt.permits) is not tuple or any(type(n) is not int or n != 1 for n in receipt.permits):
                return "receipt_differs"
            if flow._deal is None and flow.state == "open" and flow._start():
                return "receipt_differs"
            number, hands, talks, permits, busted, state, result = receipt.tables[0]
            if type(number) is not int or number != 0 or state != receipt.state:
                return "receipt_differs"
            if code := flow._adopt(hands, talks, permits, busted, state, result):
                return code
            stands = self._stands()
            if flow.state != receipt.state or stands[1] - self._confirmed[1] != len(receipt.permits):
                return "receipt_differs"
            self.state, self.result = flow.state, (None if flow.result is None else (flow.result,))
            self._confirmed = stands
            return None
        except Exception:  # noqa: BLE001
            return "receipt_differs"

    def run(self, plan, book, name, budget, **measures):
        """Run the table as the trial `name` of `plan`, through the flow's own way in (`FullFlow.run`): its record."""
        if measures.get("supervisor") is not None:  # every call's receipt is taken over before the next call is made
            measures = {**measures, "supervisor": _Relay(measures["supervisor"], self)}
        return self._flow.run(plan, book, name, budget, **measures)
