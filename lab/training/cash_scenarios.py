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
  - none is a seed of the three other partitions or of the roles' evaluation
    seeds (`source_shared`). The other partitions' sources are not handed
    in - a list can be short (review 8143915667): they are derived here from
    the root and the fixed design `groups`, which must name every lineup;
  - the training seeds of the roles are the scenarios' deal seeds, in the
    scenarios' order (`schedule_differs`), and the training opponents are who
    sits beside the heroes (`opponents_differ`);
  - no two scenarios have one label or one session, and no two of the books
    are one file;
  - every scenario's table is made and its whole deal checked - a button that
    does not exist at the second table stops the run before the first writes.

Everything handed in is copied to the bottom when the run is made, and rows
given as lists are refused: what is changed outside between two calls is not
what the next scenario plays.

A plan that fails is not mended by drawing again: the run is refused whole,
with no permit asked and nothing dealt.

Each scenario is then dealt, checked, settled and read again by a `FullFlow`
of its own, made here - the batch path and its books as they are. A scenario
that is dealt is settled at once; the run is whole when the last is. A run
stopped short keeps what it wrote for the accounts and gives no evidence.

`permits` are the scenarios a permit was given for, noted as it is given;
`done` those that settled - a scenario whose settling failed has its permit.

`verified_evidence(expected)` is for whoever fixed the plan: `expected` is
their plan, not this object's word for it. The record is the one the entry
gave this run, and the book the one it was registered in, read again at its
path (`hand_evidence.book_error`) - not a record or a book handed in; the sources are derived again from the
expected root and labels and must be the ones this run noted; and each
scenario is held, by `hand_evidence.run_evidence`, against what its flow
noted of the agents it seated, its hand and talk, and its settlement.
"""

import copy
import os
from dataclasses import dataclass, replace

from agents.seat_policy import Snapshot

from .cash_flow import FlowError, FullFlow, _fixed
from .cash_sources import BadSource, evaluation_sources, flat, hand_sources, plan_error
from .evaluation_report import LINEUPS
from .trial_guard import Roles, Supervised


@dataclass(frozen=True)
class Scenario:
    label: str  # what its sources are derived from: (root, "training", label, ...)
    table: str
    funding: tuple  # ((bankroll, buy-in), ...) seat by seat
    button: int
    rules: object  # the table's rules, as the referee takes them
    lineup: tuple  # a snapshot for each seat
    hero: int
    plan: object  # the feed plan of its own session
    # CASH-03B: one scenario may be played by several arms - the same label, so the same deal and the same streams,
    # at tables and in books of their own - that differ in nothing but the snapshot at the hero's seat.
    arm: str = ""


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
                    or any(type(pair) is not tuple or len(pair) != 2 or any(type(x) is not int for x in pair) for pair in one.funding) \
                    or type(one.button) is not int \
                    or type(one.hero) is not int or not 0 <= one.hero < len(one.lineup) or type(one.plan.session_id) is not str:
                return None
        if len({(one.label, one.arm) for one in scenarios}) != len(scenarios) \
                or len({one.plan.session_id for one in scenarios}) != len(scenarios) or any(type(one.arm) is not str for one in scenarios):
            return None
        first = {}
        for number, one in enumerate(scenarios):
            head = first.setdefault(one.label, (number, one))
            if head[1] is one:
                continue
            # The arms of a scenario stand together, and are one table but for who the hero is.
            if scenarios[number - 1].label != one.label or (one.funding, one.button, one.rules, one.hero, len(one.lineup)) != (
                    head[1].funding, head[1].button, head[1].rules, head[1].hero, len(head[1].lineup)) \
                    or any(a != b for seat, (a, b) in enumerate(zip(one.lineup, head[1].lineup, strict=True)) if seat != one.hero):
                return None
    except Exception:  # noqa: BLE001
        return None
    try:
        return copy.deepcopy(tuple(scenarios))  # the caller's objects are not these: a later change there is not seen here
    except Exception:  # noqa: BLE001
        return None


def _design(groups):
    """The fixed design as {lineup: (group, ...)} when it names every lineup with whole-numbered groups, else None."""
    if type(groups) is not dict or set(groups) != set(LINEUPS):
        return None
    for numbers in groups.values():
        if type(numbers) not in (list, tuple) or not numbers or any(type(n) is not int for n in numbers) or len(set(numbers)) != len(numbers):
            return None
    return {lineup: tuple(groups[lineup]) for lineup in sorted(groups)}


def _file_of(held):
    """The file a store or ledger really writes: (device, inode), whatever name or connection it was opened by.
    What holds no database at all, or one in memory, is the thing itself. Raises when a database's file cannot be
    told just now (review 8150191362): a store that cannot be told from another is not known to be apart from it."""
    if not hasattr(held, "_db"):
        return id(held)
    files = [path for _, name, path in held._db.execute("PRAGMA database_list").fetchall() if name == "main"]
    if len(files) != 1:
        raise OSError("no main database")
    if not files[0]:
        return id(held._db)  # in memory: this connection's own
    on_disk = os.stat(files[0])  # the file itself: a link is the same file
    return (on_disk.st_dev, on_disk.st_ino)


@dataclass(frozen=True)
class Receipt:
    """What one call of a run's step did, in plain values: all that comes back from a call made on a copy."""

    run_id: str
    trial_id: str
    before: tuple  # (tables done, permits taken) the call started from
    permits: tuple  # the table of each permit it took, in order
    state: str  # the run after it
    tables: tuple  # (number, hands, talks, permits, busted, state, result) of each table it stood at, in order


class _Relay:
    """The supervisor a run hands to the entry in its own supervisor's place: the same in everything, but that it
    has the supervisor call `_chunk`, and takes the receipt over before the entry hears of the call. A call that
    returned without a receipt the run can take over - unknown, missing, out of order, or not what the run finds
    when it deals the hands again - is a call that failed: the run is failed and no further permit is asked."""

    def __init__(self, inner, run):
        self._inner, self._run = inner, run

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def call(self, step, args, cpu_left, wall_left):
        run = self._run
        try:
            said = self._inner.call(run._chunk, args, cpu_left, wall_left)
        except BaseException:
            run.state, run.result = "failed", None  # what the call did is not known: the guard hears it as it came
            raise
        # Whatever the supervisor says goes to the guard as it was said (review 8147002392): an answer that is
        # none, a state that is not known, a group not gone, a stop - the guard's to judge, and to charge. Only
        # a call that returned whole is put in the entry's terms: the hands of a receipt taken over, or - when
        # there is no receipt this run can take over - a step that failed: its permits stay booked as they were
        # given, and no other is asked.
        whole = type(said) is Supervised and said.ended == "returned" and said.group_gone is True
        if whole and run._take(said.value) is None:
            # A supervisor that keeps the books of what it confirmed is asked once more when every table is settled
            # (review 8164055107): the files, table by table, against the hands and answers taken over here.
            stands = getattr(self._inner, "stands", None)
            if run.state != "settled" or stands is None or stands(run) is True:
                return replace(said, value=len(said.value.permits))
        run.state, run.result = "failed", None
        return replace(said, ended="raised", value=None) if whole else said


class ScenarioRun:
    def __init__(self, root, scenarios, roles, groups, books, api, *, run_id, trial_id, live, evaluation_hands=0):
        self._root, self._scenarios = root, _whole(scenarios)
        self._roles = copy.deepcopy(roles) if type(roles) is Roles else roles
        self._groups = _design(groups)
        # CASH-03C: how many hands a group of the other partitions plays - each from a source of its own, which the
        # training must keep clear of too. Part of the design: fixed here, and held against what is expected.
        self._evaluation_hands = evaluation_hands
        self._books = tuple(books) if type(books) in (list, tuple) else None
        self._entry = None
        self._api = api
        self._run_id, self._trial_id, self._live = run_id, trial_id, live
        self._flows, self._sources, self._seeds = None, None, None
        self._permits, self._done = [], 0
        self._confirmed, self._had = (0, 0), {}  # the progress the receipts taken over bear out; hands a table had then
        self._skipped = 0  # CASH-05B: the tables a run made from an order stands after without dealing them (`_resume`)
        self.result = None
        self.state = "open"  # then "short", "failed" or "settled": none of them is left again

    @property
    def permits(self):
        """The number of the scenario each permit was given for, in order - noted when it is given."""
        return tuple(self._permits)

    @property
    def scenarios(self):
        """The plan as it was fixed when the run was made: copies, in order."""
        return copy.deepcopy(self._scenarios)

    @property
    def done(self):
        """How many scenarios were dealt, settled and read again."""
        return self._done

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
        if books is None or len(books) != len(scenarios) or any(type(pair) is not tuple or len(pair) != 2 for pair in books):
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
        if len(set(held)) != len(held):
            return "bad_books"  # one file for two scenarios, or for a store and a ledger - whatever connection holds it
        if self._groups is None:
            return "bad_design"
        try:
            others = evaluation_sources(self._root, {lineup: list(numbers) for lineup, numbers in self._groups.items()},
                                        self._evaluation_hands)
        except BadSource:
            return "bad_design"
        once = list({one.label: mine for one, mine in zip(scenarios, sources, strict=True)}.values())  # arms share their scenario's
        if code := plan_error(flat(once), others, list(roles.eval_seeds)):
            return code  # a collision or a shared seed: refused, not drawn again
        seeds = tuple(one["deal"].seed for one in once)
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
        for flow in flows:  # every table made and every deal checked now: nothing of the run is written before the last is known good
            if code := flow._start():
                return code
        self._flows, self._sources, self._seeds = flows, sources, seeds
        return None

    def prepared(self):
        """Before the run is entered: the whole plan held together and every table made, with no permit asked and
        nothing registered - the code of what is wrong with it, or None (review 8145994092). What is made here is
        what the run then deals on: the plan is not put together a second time."""
        if self.state != "open" or self._permits or self._entry is not None:
            return "run_not_new"
        if self._flows is not None:
            return None
        try:
            return self._plan()
        except Exception:  # noqa: BLE001 - whatever was handed in: nothing is begun on it
            self._flows = None
            return "bad_plan"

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
        if self._done == len(self._flows):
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
        while granted < request and self._done < len(self._flows):  # a table may have several hands
            number = self._done + 1
            flow, asked = self._flows[number - 1], []

            def once(asked=asked, number=number):
                asked.append(permit() is True)
                if asked[-1]:
                    self._permits.append(number)  # noted as it is given: it stays given if what follows fails
                return asked[-1]

            # Whoever holds this run to what its seats really play from is asked before the hand, and so before its
            # permit, and told when the hand is over (review 8187398016). Nobody set: nothing asked.
            watch = getattr(self, "_watch", None)
            if watch is not None:
                try:
                    why = watch.before(number, flow)
                except Exception:  # noqa: BLE001 - what cannot be asked is not known to hold
                    why = "inputs_changed"
                if why is not None:
                    self._fail(why if type(why) is str and why else "inputs_changed")
            code = None
            try:
                dealt = flow._step(1, flow.seeds, flow.opponents, once)
            except FlowError as failed:
                code = failed.code
            except Exception:  # noqa: BLE001
                code = "flow_failed"
            if code:
                self._fail(code)  # outside the handler: nothing of another's error goes with it
            if asked == [] and dealt == 0 and flow.state == "settled" and flow.busted is not None and flow.result is not None:
                self._done += 1  # the tested seat had run out: its table is settled with the hands it had, no permit asked
                continue
            if asked == [False] and dealt == 0 and flow.state == "short":
                self.state = "short"  # stopped before this scenario: what was dealt before stays as it was booked
                return granted
            whole = flow.state == "settled" if flow.busted is not None else len(flow.permits) == len(flow.seeds)
            if asked != [True] or dealt != 1 or flow.state != ("settled" if whole else "open") or (whole and flow.result is None):
                self._fail("scenario_not_settled")
            if watch is not None:
                try:
                    watch.after(number, flow)
                except Exception:  # noqa: BLE001
                    self._fail("inputs_changed")
            self._done += whole
            granted += 1
        if self._done == len(self._flows):
            self.state, self.result = "settled", tuple(flow.result for flow in self._flows)
        return granted

    def _chunk(self, request, train_seeds, train_opponents, permit):
        """The step a supervisor is handed: `_step`, and a receipt of what it did (review 8145994092).

        A supervisor may call it on a copy of this run - another process would. So a call starts only from progress
        that was confirmed: a run that stands further than the last receipt taken has a receipt missing, and asks
        for no permit."""
        before = (self._done, len(self._permits))
        if before != self._confirmed:
            self._fail("receipt_missing")
        self._step(request, train_seeds, train_opponents, permit)
        last = min(self._done, len(self._flows) - 1)
        tables = tuple((number, *flow.evidence, flow.permits, flow.busted, flow.state, copy.deepcopy(flow.result))
                       for number in range(before[0], last + 1) for flow in (self._flows[number],))
        return Receipt(self._run_id, self._trial_id, before, tuple(self._permits[before[1]:]), self.state, tables)

    def _resume(self, done, permits):
        """CASH-05B: stand where the caller's confirmed progress is, the tables settled before it left as they are -
        not dealt again here and not written. (Their files are opened all the same, by whoever makes this run from
        an order: it answers for every table's files, in order - review 8155082574.) For a run made anew from an order, before any receipt is
        taken over: `done` tables settled, `permits` the table of each permit given for them, in order. The code of
        why it cannot be, or None. What is said here is the caller's own word for what it has confirmed - every
        receipt of those tables taken over by it, dealt again by it and read back from its books; this run deals
        only what comes after."""
        try:
            if self.state != "open" or self._permits or self._done or self._confirmed != (0, 0) or self._had:
                return "order_differs"
            if self._flows is None and self._plan():
                return "order_differs"
            if type(done) is not int or not 0 <= done <= len(self._flows) or type(permits) is not tuple \
                    or any(type(n) is not int for n in permits) or list(permits) != sorted(permits) \
                    or set(permits) != set(range(1, done + 1)):
                return "order_differs"
            self._done, self._permits, self._confirmed, self._skipped = done, list(permits), (done, len(permits)), done
            if done == len(self._flows):
                # After the last table (review 8164055107): the run is settled, and a call of it asks for nothing
                # and answers that it is - which the caller takes only if that is where it stands itself. The
                # tables' answers are the caller's; none is held here.
                self.state = "settled"
            return None
        except Exception:  # noqa: BLE001
            return "order_differs"

    def _take(self, receipt):
        """Take a call's receipt over: the code of why it cannot be, or None. In order, of this run, and every hand
        it adds dealt again here from the confirmed progress and found the same (`FullFlow._adopt`)."""
        try:
            if type(receipt) is not Receipt or (receipt.run_id, receipt.trial_id) != (self._run_id, self._trial_id):
                return "receipt_unknown"
            # (where it starts from is two counts, and False no 0: review 8169517874)
            if self.state == "failed" or not FullFlow._alike(receipt.before, self._confirmed) or type(receipt.before) is not tuple:
                return "receipt_out_of_order"
            if self._flows is None and self._plan():
                return "receipt_differs"
            confirmed = self._permits[:self._confirmed[1]]
            # What a receipt is made of, before any of it is gone over (review 8170814704): its permits and its
            # tables tuples, and a table the seven things a table is. A dictionary gone over is its keys.
            if type(receipt.permits) is not tuple or type(receipt.tables) is not tuple \
                    or any(type(table) is not tuple or len(table) != 7 for table in receipt.tables):
                return "receipt_differs"
            numbers = [table[0] for table in receipt.tables]
            if any(type(number) is not int for number in numbers):
                return "receipt_differs"
            if receipt.state not in ("open", "short", "settled") or numbers != list(range(self._confirmed[0], self._confirmed[0] + len(numbers))) \
                    or (numbers and numbers[-1] >= len(self._flows)) or self._permits not in (confirmed, confirmed + list(receipt.permits)):
                return "receipt_differs"
            added = []
            for number, hands, talks, permits, busted, state, result in receipt.tables:
                flow = self._flows[number]
                had = self._had.get(number, 0)
                # The hands a receipt adds are dealt again here, on this run's own tables: whoever holds the run to
                # what its seats play from is asked before that, and told after it (review 8187398016) - a receipt
                # taken over moves the seats on as the hands themselves do, and nothing else does.
                watch = getattr(self, "_watch", None)
                if watch is not None and watch.before(number + 1, flow) is not None:
                    return "inputs_changed"
                if code := flow._adopt(hands, talks, permits, busted, state, result):
                    return code
                if watch is not None:
                    watch.after(number + 1, flow)
                added += [number + 1] * (len(flow.permits) - had)
                self._had[number] = len(flow.permits)
            # (the tables a resumed run stands after are the caller's: settled, and not this run's to look at)
            done = next((number for number in range(self._skipped, len(self._flows)) if self._flows[number].state != "settled"),
                        len(self._flows))
            if added != list(receipt.permits) or (receipt.state == "settled") != (done == len(self._flows)) \
                    or any(type(n) is not int for n in receipt.permits):
                return "receipt_differs"
            self._permits = confirmed + added
            self._done, self.state = done, receipt.state
            if receipt.state == "settled":
                self.result = tuple(flow.result for flow in self._flows)
            self._confirmed = (self._done, len(self._permits))
            return None
        except Exception:  # noqa: BLE001
            return "receipt_differs"

    def run(self, plan, book, name, budget, **measures):
        """Run the scenarios as the trial `name` of `plan`, through `t0_entry.run_t0`: one registration, its record.

        The one way in. The entry is handed the roles this run holds its sources against; a plan that is not this
        run, or a name that is not its trial: FlowError, nothing begun."""
        from .t0_entry import Plan, run_t0

        if type(plan) is not Plan or plan.run_id != self._run_id or type(name) is not str \
                or f"{plan.kind}:{name}" != self._trial_id or type(self._roles) is not Roles:
            raise FlowError("run_differs")
        fresh = self.state == "open" and not self._permits
        if fresh:
            self._entry = (plan, budget, None)
        if measures.get("supervisor") is not None:  # every call's receipt is taken over before the next call is made
            measures = {**measures, "supervisor": _Relay(measures["supervisor"], self)}
        record = run_t0(plan, book, name, budget, self._roles, self._step, **measures)
        if fresh:  # the record of the run that dealt: an entry asked again later does not put its answer in its place
            self._entry = (plan, budget, record)
        return record

    def charged_after(self, gap, over):
        """Note on this run's record what `t0_entry.charge_after` booked to its run since it settled: the record
        goes on saying what the book says, and the evidence is still held to the book to the millisecond."""
        plan, budget, record = self._entry
        left = record.kind_left_ms  # what the kind has left goes down with it (review 8147002392)
        record = replace(record, outside_ms=record.outside_ms + gap, over=bool(record.over or over),
                         kind_left_ms=None if left is None else left - gap)
        self._entry = (plan, budget, record)
        return record

    def verified_evidence(self, expected):
        """Scenario by scenario, ({"deal": Source, "streams": (...)}, every hand rebuilt, the totals) - or BadEvidence.

        `expected` is the caller's plan: {"entry": the entry plan, "run_id", "trial_id", "root", "groups",
        "scenarios": [Scenario, ...]}."""
        from .hand_evidence import BadEvidence, book_error, run_evidence

        if self.state != "settled" or self.result is None or self._entry is None:
            raise BadEvidence("run_not_settled")
        plan, budget, record = self._entry
        try:
            same = expected["entry"] == plan and type(expected["entry"]) is type(plan)
        except Exception:  # noqa: BLE001
            same = False
        if not same:
            raise BadEvidence("another_run")
        if code := book_error(record, plan, self._trial_id, len(self._flows), budget):
            raise BadEvidence(code)
        # Every table's own permits and the run's, as they are now (review 8145483454): whole numbers, 1..n at each
        # table for the n hands it had, the run's the tables' in order - and every table done.
        mine = [number for number, flow in enumerate(self._flows, 1) for _ in flow.evidence[0]]
        if [type(n) for n in self._permits] != [int] * len(mine) or list(self._permits) != mine or self._done != len(self._flows) \
                or any([type(n) for n in flow.permits] != [int] * len(flow.evidence[0])
                       or list(flow.permits) != list(range(1, len(flow.evidence[0]) + 1)) for flow in self._flows):
            raise BadEvidence("permits_differ")
        try:
            planned = _whole(expected["scenarios"])
            root, run_id, trial_id = expected["root"], expected["run_id"], expected["trial_id"]
            derived = None if planned is None else tuple(scenario_sources(root, one) for one in planned)
        except Exception:  # noqa: BLE001
            raise BadEvidence("bad_expectation") from None
        if planned is None or type(root) is not int or len(planned) != len(self._flows):
            raise BadEvidence("bad_expectation")
        try:
            design = _design(expected["groups"])
        except Exception:  # noqa: BLE001
            design = None
        if design is None or design != self._groups or expected.get("evaluation_hands", 0) != self._evaluation_hands \
                or type(expected.get("evaluation_hands", 0)) is not int:
            raise BadEvidence("design_differs")
        if derived != self.sources:
            raise BadEvidence("sources_differ")  # another root, another label, or the scenarios in another order
        whole = planned != self._scenarios  # judged last, after the checks that say what differs: every field of every scenario
        found = []
        for one, mine, flow in zip(planned, derived, self._flows, strict=True):
            plan = {"run_id": run_id, "trial_id": trial_id, "table": one.table, "funding": one.funding, "button": one.button,
                    "rules": one.rules, "seeds": (mine["deal"].seed,), "lineup": one.lineup,
                    "streams": tuple(stream.seed for stream in mine["streams"]), "hero": one.hero, "plan": one.plan}
            if flow.state != "settled" or flow.result is None:
                raise BadEvidence("run_not_settled")
            rebuilt, totals = run_evidence(plan, *flow.evidence, flow.result, flow.built)
            found.append((mine, rebuilt, totals))
        if whole:
            raise BadEvidence("plan_differs")  # the plan this run was made with is not the one expected, item for item
        return tuple(found)
