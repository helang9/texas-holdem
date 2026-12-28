"""CASH-03A: several scenarios, each at a table of its own, as the one step of one metered run.

Issue #1, plan 8142605557, reviews 8143245395 and 8143441762. NOT RELEASED:
fixed small fixtures, offline, virtual cents, the stand-in table. Nothing here
starts a process, measures a speed or trains.

A scenario is one hand at a new table: its own stacks, new agents with empty
memories, and random sources of its own that are derived, not chosen -
`cash_sources.hand_sources(root, "training", label)` gives the deal and a
stream for every seat, and the seed really used is `derived >> 1`. Its books
are its own too: a store and a ledger for each scenario (`books`, a pair for
each, in order) - the batch path's ledger holds one table and says
`extra_row` of a second. `ScenarioRun` is the step for a fixed list of
scenarios: one run, one trial, one first registration - the entry is not
opened again for each scenario - and one permit before each deal.

Before the first permit the whole plan is held together:

  - every source is derived anew from its name, and no two of the run give
    one seed, deal or stream (`source_collision`);
  - none is a seed of the three other partitions, whose sources are handed in
    as `others`, or of the roles' evaluation seeds (`source_shared`);
  - the training seeds of the roles are the scenarios' deal seeds, in the
    scenarios' order (`schedule_differs`), and the training opponents are who
    sits beside the heroes (`opponents_differ`);
  - no two scenarios have one label or one session.

A plan that fails is not mended by drawing again: the run is refused whole,
with no permit asked and nothing dealt.

Each scenario is then dealt, checked, settled and read again by a `FullFlow`
of its own, made here - the batch path and its books as they are. A scenario
that is dealt is settled at once; the run is whole when the last is. A run
stopped short keeps what it wrote for the accounts and gives no evidence.

`verified_evidence(expected, record, book)` is for whoever fixed the plan:
`expected` is their plan, not this object's word for it. The entry's record
and the book must show the run whole and within its budget
(`hand_evidence.entry_error`); the sources are derived again from the
expected root and labels and must be the ones this run noted; and each
scenario is held, by `hand_evidence.run_evidence`, against what its flow
noted of the agents it seated, its hand and talk, and its settlement.
"""

from dataclasses import dataclass

from agents.seat_policy import Snapshot

from .cash_flow import FlowError, FullFlow, _fixed
from .cash_sources import BadSource, Source, flat, hand_sources, plan_error
from .trial_guard import Roles


@dataclass(frozen=True)
class Scenario:
    label: str  # what its sources are derived from: (root, "training", label, ...)
    table: str
    funding: tuple  # ((bankroll, buy-in), ...) seat by seat
    button: int
    rules: dict
    lineup: tuple  # a snapshot for each seat
    hero: int
    plan: object  # the feed plan of its own session


def scenario_sources(root, scenario) -> dict:
    """The sources of a scenario: {"deal": Source, "streams": (Source, ...)} - derived from the root and its label."""
    return hand_sources(root, "training", scenario.label, len(scenario.funding))


def _whole(scenarios):
    """The scenarios as a tuple when they are a list or tuple of scenarios that can be told apart, else None."""
    if type(scenarios) not in (tuple, list) or not scenarios or any(type(one) is not Scenario for one in scenarios):
        return None
    try:
        for one in scenarios:
            if type(one.label) is not str or not one.label or type(one.table) is not str \
                    or type(one.lineup) is not tuple or any(type(seat) is not Snapshot for seat in one.lineup) \
                    or type(one.funding) is not tuple or len(one.funding) != len(one.lineup) or len(one.lineup) < 2 \
                    or type(one.hero) is not int or not 0 <= one.hero < len(one.lineup) or type(one.plan.session_id) is not str:
                return None
        if len({one.label for one in scenarios}) != len(scenarios) or len({one.plan.session_id for one in scenarios}) != len(scenarios):
            return None
    except Exception:  # noqa: BLE001
        return None
    return tuple(scenarios)


class ScenarioRun:
    def __init__(self, root, scenarios, roles, others, books, api, *, run_id, trial_id, live):
        self._root, self._scenarios = root, _whole(scenarios)
        self._roles = roles
        self._others = others
        self._books, self._api = books, api
        self._run_id, self._trial_id, self._live = run_id, trial_id, live
        self._flows, self._sources, self._seeds = None, None, None
        self._permits = []
        self.result = None
        self.state = "open"  # then "short", "failed" or "settled": none of them is left again

    @property
    def permits(self):
        """The number of the scenario each permit was used for, in order."""
        return tuple(self._permits)

    @property
    def sources(self):
        """What this run derived and uses, scenario by scenario: ({"deal": Source, "streams": (Source, ...)}, ...); None before."""
        return None if self._sources is None else tuple({"deal": one["deal"], "streams": tuple(one["streams"])} for one in self._sources)

    @property
    def flows(self):
        """The flow of each scenario, in order; None before the plan is held together."""
        return None if self._flows is None else tuple(self._flows)

    def _fail(self, code):
        self.state, self.result = "failed", None
        raise FlowError(code)

    def _plan(self):
        """The whole plan, before the first permit: the code of what is wrong with it, or None."""
        roles, scenarios = self._roles, self._scenarios
        if scenarios is None or type(self._root) is not int or type(self._root) is bool:
            return "bad_scenarios"
        if type(roles) is not Roles or _fixed(roles.train_seeds, int) is None or not _fixed(roles.eval_seeds, int) \
                or _fixed(roles.train_opponents, str) is None:
            return "bad_roles"
        try:
            sources = [scenario_sources(self._root, one) for one in scenarios]
        except BadSource:
            return "source_not_derived"
        books = self._books
        if type(books) not in (list, tuple) or len(books) != len(scenarios) or any(type(pair) is not tuple or len(pair) != 2 for pair in books):
            return "bad_books"
        held = [id(one) for pair in books for one in pair if one is not None]
        if len(set(held)) != len(held):
            return "bad_books"  # one store or one ledger for two scenarios, or one thing for both
        if type(self._others) not in (list, tuple) or any(type(one) is not Source for one in self._others):
            return "bad_container"
        if code := plan_error(flat(sources), list(self._others), list(roles.eval_seeds)):
            return code  # a collision or a shared seed: refused, not drawn again
        seeds = tuple(one["deal"].seed for one in sources)
        if tuple(roles.train_seeds) != seeds:
            return "schedule_differs"  # the same seeds in another order are another schedule
        flows = []
        for one, mine, (store, ledger) in zip(scenarios, sources, books, strict=True):
            beside = tuple(dict.fromkeys(seat.id for number, seat in enumerate(one.lineup) if number != one.hero))
            own = Roles((mine["deal"].seed,), tuple(roles.eval_seeds), beside, tuple(roles.eval_opponents))
            flows.append(FullFlow(one.table, one.funding, one.button, one.rules, own, one.lineup,
                                  tuple(stream.seed for stream in mine["streams"]), one.hero, one.plan, store, ledger, self._api,
                                  run_id=self._run_id, trial_id=self._trial_id, live=self._live))
        sitting = {name for flow in flows for name in flow.opponents}
        if set(roles.train_opponents) != sitting:
            return "opponents_differ"
        self._flows, self._sources, self._seeds = flows, sources, seeds
        return None

    def _enter(self, request, train_seeds, train_opponents, permit):
        try:
            live = self._live(self._run_id, self._trial_id) is True
        except Exception:  # noqa: BLE001
            live = False
        if not live:
            return "run_not_live"
        if self._flows is None and (code := self._plan()):
            return code
        if _fixed(train_seeds, int) != self._seeds:
            return "schedule_differs"
        if _fixed(train_opponents, str) is None or set(train_opponents) != set(self._roles.train_opponents):
            return "opponents_differ"
        if type(request) is not int or request < 1 or not callable(permit):
            return "bad_request"
        if len(self._permits) == len(self._flows):
            return "run_empty"
        return None

    def _step(self, request, train_seeds, train_opponents, permit):
        if self.state != "open":
            if self.state == "failed":
                raise FlowError("flow_failed")
            return 0
        if code := self._enter(request, train_seeds, train_opponents, permit):
            self._fail(code)
        granted = 0
        for _ in range(min(request, len(self._flows) - len(self._permits))):
            number = len(self._permits) + 1
            flow, asked = self._flows[number - 1], []

            def once(asked=asked):
                asked.append(permit() is True)
                return asked[-1]

            code = None
            try:
                dealt = flow._step(1, flow.seeds, flow.opponents, once)
            except FlowError as failed:
                code = failed.code
            except Exception:  # noqa: BLE001
                code = "flow_failed"
            if code:
                self._fail(code)  # outside the handler: nothing of another's error goes with it
            if asked == [False] and dealt == 0 and flow.state == "short":
                self.state = "short"  # stopped before this scenario: what was dealt before stays as it was booked
                return granted
            if asked != [True] or dealt != 1 or flow.state != "settled" or flow.result is None:
                self._fail("scenario_not_settled")
            self._permits.append(number)
            granted += 1
        if len(self._permits) == len(self._flows):
            self.state, self.result = "settled", tuple(flow.result for flow in self._flows)
        return granted

    def run(self, plan, book, name, budget, **measures):
        """Run the scenarios as the trial `name` of `plan`, through `t0_entry.run_t0`: one registration, its record.

        The one way in. The entry is handed the roles this run holds its sources against; a plan that is not this
        run, or a name that is not its trial: FlowError, nothing begun."""
        from .t0_entry import Plan, run_t0

        if type(plan) is not Plan or plan.run_id != self._run_id or type(name) is not str \
                or f"{plan.kind}:{name}" != self._trial_id or type(self._roles) is not Roles:
            raise FlowError("run_differs")
        return run_t0(plan, book, name, budget, self._roles, self._step, **measures)

    def verified_evidence(self, expected, record, book):
        """Scenario by scenario, ({"deal": Source, "streams": (...)}, every hand rebuilt, the totals) - or BadEvidence.

        `expected` is the caller's plan: {"run_id", "trial_id", "root", "scenarios": [Scenario, ...]}."""
        from .hand_evidence import BadEvidence, entry_error, run_evidence

        if self.state != "settled" or self.result is None:
            raise BadEvidence("run_not_settled")
        try:
            rows = book.trials()
        except Exception:  # noqa: BLE001
            raise BadEvidence("book_differs") from None
        if code := entry_error(record, rows, self._run_id, self._trial_id, len(self._flows)):
            raise BadEvidence(code)
        try:
            planned = _whole(expected["scenarios"])
            root, run_id, trial_id = expected["root"], expected["run_id"], expected["trial_id"]
            derived = None if planned is None else tuple(scenario_sources(root, one) for one in planned)
        except Exception:  # noqa: BLE001
            raise BadEvidence("bad_expectation") from None
        if planned is None or type(root) is not int or len(planned) != len(self._flows):
            raise BadEvidence("bad_expectation")
        if derived != self.sources:
            raise BadEvidence("sources_differ")  # another root, another label, or the scenarios in another order
        found = []
        for one, mine, flow in zip(planned, derived, self._flows, strict=True):
            plan = {"run_id": run_id, "trial_id": trial_id, "table": one.table, "funding": one.funding, "button": one.button,
                    "rules": one.rules, "seeds": (mine["deal"].seed,), "lineup": one.lineup,
                    "streams": tuple(stream.seed for stream in mine["streams"]), "hero": one.hero, "plan": one.plan}
            if flow.state != "settled" or flow.result is None:
                raise BadEvidence("run_not_settled")
            rebuilt, totals = run_evidence(plan, *flow.evidence, flow.result, flow.built)
            found.append((mine, rebuilt, totals))
        return tuple(found)
