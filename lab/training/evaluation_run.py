"""CASH-03C: the evaluation of a locked manifest, really played - one metered run, every run record from its own table.

Issue #1, plan 8142605557. NOT RELEASED: fixed small fixtures, offline,
virtual cents, the stand-in table. Nothing here starts a process, measures a
speed or decides a promotion; `evaluation_report.report` still says
`calibrated: False` and `insufficient_evidence`.

`evaluation_report.report` scores run records it is handed. Here they are
not handed in. `tables(manifest, snapshots, rules, plans)` lays the locked
design out as tables, in a fixed order - lineup, group, starting seat, arm:

  - six seats; the tested snapshot of the arm at the starting seat, the
    lineup's five frozen opponents at the others, in their order. Only the
    tested seat changes between the arms of a group;
  - the group's hands are dealt in the same order for all six starting seats
    and all three arms: hand n from the source (lineup, group, "deal", n);
  - the tested seat's stream and the five opponents' streams are the run's
    own sources (`evaluation_report.sources`); the seed really used is
    `derived >> 1` (`cash_sources.seed_of`), of a deal and of a stream alike.
    The record names the sources; the seeds follow from them;
  - every table has new agents - no memory from another run - its own stake,
    its own feed plan, its own store and ledger. The tested seat's stake is
    the manifest's principal. An opponent's is a buy-in for every planned
    hand: the principal is the tested version's risk, and a table must not
    fail because a frozen opponent ran out (review 8144974326) - with a
    buy-in a hand it cannot.

`EvaluationRun` is the step for all of it: one registration, one permit a
hand, `FullFlow` and the batch path for every table, everything fixed, copied
and checked before the first permit as in `ScenarioRun` - the seeds really
used all different and none of them one the roles' other partition uses,
the roles' schedule the deals in order, the opponents the lineups'.

The roles are the evaluation's: `roles.train_seeds` here are the evaluation's
deal seeds - the guard hands a step the first seeds of its roles - and
`roles.eval_seeds` the training's, which this run keeps clear of.

`verified_records(expected)`: the run records, for whoever fixed `expected`
= {"entry", "run_id", "trial_id", "manifest", "snapshots", "rules",
"plans"} - laid out again from that and held, table for table, against what
this run was made with; the entry's own record and book; every table as
`hand_evidence.run_evidence` wants it. A record's hands are the tested
seat's [what it brought, its net after rake] from the hands rebuilt on the
engine alone; its raises and chances are the rebuild's.

A tested seat that runs out (review 8144974326; rules 7865519363,
7927358466): nothing on the table and less than a buy-in off it when another
hand is due. Its table ends there - settled with the hands it had, no permit
asked for a hand that is not dealt - and its record is `busted`: the net
frozen, the planned hands the denominator. The other tables go on as
planned. An opponent that cannot pay, or a table cut short for any other
reason, is a failure of the whole run, and there are no records.

`evaluated(run, expected)` gives (the report, the records).
"""

import copy

from agents.seat_policy import Snapshot

from .cash_flow import FlowError, FullFlow, _fixed
from .cash_scenarios import ScenarioRun, _file_of
from .cash_sources import BadSource, derive, plan_error
from .evaluation_report import ARMS, LINEUPS, SEATS, _manifest_error, report
from .trial_guard import Roles

BUTTON = 5  # every table's first button: the starting seat moves the tested snapshot round it


def tables(manifest, snapshots, rules, plans) -> list:
    """The locked design as tables, in order: dicts of what each is made with. BadSource when it is no design."""
    if _manifest_error(manifest) or type(snapshots) is not dict or set(snapshots) != set(ARMS) \
            or any(type(one) is not Snapshot for one in snapshots.values()) \
            or {arm: one.id for arm, one in snapshots.items()} != manifest["snapshots"] or getattr(rules, "bb", None) != manifest["bb"]:
        raise BadSource("bad_manifest")
    root, hands = manifest["root"], manifest["planned_hands"]
    keys = [(lineup, group, seat, arm) for lineup in LINEUPS for group in manifest["groups"][lineup] for seat in range(SEATS)
            for arm in ARMS]
    if type(plans) not in (list, tuple) or len(plans) != len(keys):
        raise BadSource("bad_plans")
    found = []
    for (lineup, group, seat, arm), plan in zip(keys, plans, strict=True):
        deals = tuple(derive(root, "evaluation", lineup, group, "deal", n) for n in range(1, hands + 1))
        tested = derive(root, "evaluation", lineup, group, "tested", seat)
        beside = tuple(derive(root, "evaluation", lineup, group, "opponent", seat, n) for n in range(5))
        others, streams = list(LINEUPS[lineup]), [one.seed for one in beside]
        found.append({
            "key": (lineup, group, seat, arm), "table": f"E/{lineup}/{group}/{seat}/{arm}",
            "funding": tuple((manifest["principal"] if number == seat else manifest["buy_in"] * hands, manifest["buy_in"])
                             for number in range(SEATS)), "button": BUTTON, "rules": rules,
            "seeds": tuple(one.seed for one in deals), "hero": seat, "plan": plan,
            "lineup": tuple(others[:seat] + [snapshots[arm]] + others[seat:]),
            "streams": tuple(streams[:seat] + [tested.seed] + streams[seat:]),
            "sources": {"deals": deals, "tested": tested, "opponents": beside},
            "group_source": derive(root, "evaluation", lineup, group, "deal"),
        })
    return found


class EvaluationRun(ScenarioRun):
    def __init__(self, manifest, snapshots, rules, plans, roles, books, api, *, run_id, trial_id, live):
        try:
            self._given = copy.deepcopy((manifest, snapshots, rules, list(plans) if type(plans) in (list, tuple) else None))
        except Exception:  # noqa: BLE001
            self._given = None
        self._roles = copy.deepcopy(roles) if type(roles) is Roles else roles
        self._books = tuple(books) if type(books) in (list, tuple) else None
        self._api, self._entry = api, None
        self._run_id, self._trial_id, self._live = run_id, trial_id, live
        self._flows, self._sources, self._seeds, self._tables = None, None, None, None
        self._permits, self._done = [], 0
        self._confirmed, self._had, self._skipped = (0, 0), {}, 0
        self.result = None
        self.state = "open"

    @property
    def tables(self):
        """The tables this run was made with: copies, in order; None before the plan is held together."""
        return copy.deepcopy(self._tables)

    def _plan(self):
        roles = self._roles
        if type(roles) is not Roles or _fixed(roles.train_seeds, int) is None or not _fixed(roles.eval_seeds, int) \
                or _fixed(roles.train_opponents, str) is None:
            return "bad_roles"
        try:
            laid = tables(*self._given)
        except Exception:  # noqa: BLE001
            return "bad_manifest"
        books = self._books
        if books is None or len(books) != len(laid) or any(type(pair) is not tuple or len(pair) != 2 for pair in books):
            return "bad_books"
        try:
            # Told once (review 8166722029): what is held apart below is what is kept, and a second telling may
            # find other files where the first found these.
            told = tuple(tuple(None if one is None else _file_of(one) for one in pair) for pair in books)
        except Exception:  # noqa: BLE001
            return "bad_books"  # which file one of them writes cannot be told
        held = [one for pair in told for one in pair if one is not None]
        if getattr(self, "_files", None) is None:
            # What file each table's store and ledger was when it was first told (review 8165616073): kept, and
            # what a supervisor's paths are held to - a path looked up again says what is there then.
            self._files = told
        elif self._files != told:
            return "bad_books"  # other files than were first told
        if len(set(held)) != len(held) or len({one["plan"].session_id for one in laid}) != len(laid):
            return "bad_books"
        # Every source once: the arms and starting seats of a group share its deals, the arms of a seat its streams.
        used = {}
        for one in laid:
            for source in (*one["sources"]["deals"], one["sources"]["tested"], *one["sources"]["opponents"]):
                used[source.purpose, source.path] = source
        if code := plan_error(list(used.values()), [], list(roles.eval_seeds)):
            return code  # two seeds alike, or one the training uses: refused, not drawn again
        seeds = tuple(dict.fromkeys(seed for one in laid for seed in one["seeds"]))
        if tuple(roles.train_seeds) != seeds:
            return "schedule_differs"
        flows = []
        for one, (store, ledger) in zip(laid, books, strict=True):
            beside = tuple(dict.fromkeys(seat.id for number, seat in enumerate(one["lineup"]) if number != one["hero"]))
            own = Roles(one["seeds"], tuple(roles.eval_seeds), beside, tuple(roles.eval_opponents))
            flows.append(FullFlow(one["table"], one["funding"], one["button"], one["rules"], own, one["lineup"], one["streams"],
                                  one["hero"], one["plan"], store, ledger, self._api, run_id=self._run_id, trial_id=self._trial_id,
                                  live=self._live, hero_may_bust=True))
        if set(roles.train_opponents) != {name for flow in flows for name in flow.opponents}:
            return "opponents_differ"
        for flow in flows:
            if code := flow._start():
                return code
        self._flows, self._seeds, self._tables = flows, seeds, laid
        self._sources = tuple(one["sources"] for one in laid)
        return None

    def verified_records(self, expected):
        """(the run records in order, each table's (rebuilt, totals)) - or BadEvidence. See the module."""
        from .hand_evidence import BadEvidence, book_error, run_evidence

        if self.state != "settled" or self.result is None or self._entry is None:
            raise BadEvidence("run_not_settled")
        plan, budget, record = self._entry
        try:
            same = expected["entry"] == plan and type(expected["entry"]) is type(plan)
            laid = tables(expected["manifest"], expected["snapshots"], expected["rules"], expected["plans"])
            manifest, run_id, trial_id = expected["manifest"], expected["run_id"], expected["trial_id"]
        except (BadSource, KeyError, TypeError):
            raise BadEvidence("bad_expectation") from None
        if not same:
            raise BadEvidence("another_run")
        # The hands each table really had: all it was planned, or fewer where its tested seat ran out - which
        # `run_evidence` holds, table by table, to the chips. A permit for each, and none for a hand never dealt.
        had = [len(flow.evidence[0]) for flow in self._flows]
        if any([type(n) for n in flow.permits] != [int] * count or list(flow.permits) != list(range(1, count + 1))
               for flow, count in zip(self._flows, had, strict=True)):
            raise BadEvidence("permits_differ")  # each table's own, before the book is asked for their sum
        if code := book_error(record, plan, self._trial_id, sum(had), budget):
            raise BadEvidence(code)
        if [type(n) for n in self._permits] != [int] * sum(had) or self._done != len(self._flows) \
                or list(self._permits) != [number for number, count in enumerate(had, 1) for _ in range(count)]:
            raise BadEvidence("permits_differ")
        if len(laid) != len(self._tables) or len(self._flows) != len(self._tables):
            raise BadEvidence("plan_differs")
        records, proof = [], []
        for one, flow in zip(laid, self._flows, strict=True):
            if flow.state != "settled" or flow.result is None:
                raise BadEvidence("run_not_settled")
            wanted = {"run_id": run_id, "trial_id": trial_id, "hero_may_bust": True, **{key: one[key] for key in (
                "table", "funding", "button", "rules", "seeds", "lineup", "streams", "hero", "plan")}}
            rebuilt, totals = run_evidence(wanted, *flow.evidence, flow.result, flow.built)
            # The table's own permits, by the hands rebuilt (review 8145483454): whole numbers 1..n, one a hand.
            if [type(n) for n in flow.permits] != [int] * len(rebuilt) or list(flow.permits) != list(range(1, len(rebuilt) + 1)):
                raise BadEvidence("permits_differ")
            lineup, group, seat, arm = one["key"]
            brought, table = [], 0
            for again in rebuilt:  # what the tested seat brought before each hand, and its net after rake
                rebuy = 0 if table else manifest["buy_in"]
                brought.append([rebuy, again.net[seat]])
                table += rebuy + again.net[seat]
            # Fewer hands than planned: `run_evidence` gave them only because the seat had nothing on the table and
            # less than a buy-in off it. Busted: the net is frozen there and the planned hands stay the denominator.
            status = "complete" if len(rebuilt) == manifest["planned_hands"] else "busted"
            records.append({
                "partition": "evaluation", "lineup": lineup, "group": group, "start_seat": seat, "arm": arm,
                "snapshot": one["lineup"][seat].id, "opponents": [frozen.id for frozen in LINEUPS[lineup]],
                "deal_source": one["group_source"].derived, "tested_stream": one["sources"]["tested"].derived,
                "opponent_streams": [source.derived for source in one["sources"]["opponents"]], "memory_reset": True,
                "status": status, "principal": manifest["principal"], "hands": brought,
                "raises": totals["raises"][seat], "raise_opportunities": totals["raise_opportunities"][seat]})
            proof.append((rebuilt, totals))
        if laid != self._tables:
            raise BadEvidence("plan_differs")  # judged last: the plan this run was made with, item for item
        return records, tuple(proof)

    def verified_evidence(self, expected):
        raise FlowError("run_differs")  # an evaluation gives run records, by `verified_records`


def evaluated(run, expected):
    """(the report of the manifest on the records this run really played, the records)."""
    if type(run) is not EvaluationRun:
        raise BadSource("bad_run")
    records, _ = run.verified_records(expected)
    return report(copy.deepcopy(expected["manifest"]), records), records
