"""CASH-04D: the one fixed case a T0 timing of the whole flow would run. NOT RELEASED, and closed by default.

Issue #1, plan 8153211340. Nothing here has timed anything: the tests drive it with a supervisor that calls the
step in this process and a meter and a clock that are numbers. It only fixes, ahead of any timing, what would be
run and how its cost would be read, so that the case cannot be chosen after the readings are seen.

The case (`CASE`) is CASH-01's six-seat run: table T, a bankroll of 500000 and a buy-in of 20000 virtual cents a
seat, blinds 100/200, no ante, rake 500 basis points capped at 600, button 5, the deals of seeds 60 and 61. Seat 0
holds `SHOVE`, which raises all in whenever it may; the five others hold `CALLER`, which calls whatever it costs
and never raises. Dealt by the seats' own decisions that is, hand for hand, the scripted run of that step: five
seats buy in again for the second hand, the rake is 1200, the nets are `CASE.nets`.

It is run twice, as arms "a" and "b" of one and the same lineup - an A/A: every seat's two nets must be the same,
and each must be the fixed one. Each arm is a run of its own through `FullFlow.run`, and so through `t0_entry.run_t0`
with everything that entry holds a run to: a permit a hand, every hand checked as it is dealt, the batch path's
storing, settling and reading back, the run cleared. Then the arm's evidence is rebuilt and held to the plan
(`FullFlow.verified_evidence`). The runs are of the kind "speed" and are not first runs: a timing does not take
the first small trial's one start, and its cost is the speed share's.

What is read of the cost is what the book says of each run: the trial's processor time, what was spent on the
run before and after its trial - reading the records, checking the evidence, the way out - the hands, and what the
kind's share shows used before and after. A hand's cost is the whole of that over the hands, exact. With made-up
readings these figures only show that the reading adds up - they say nothing of any machine (`MISSING`).

Once both arms are booked, with the line of each of their calls, and all is read, the groups their calls were made
in are taken away - these and no others, each on its own line in the book, once (`copy_evidence.Beside.retire`,
CASH-10C) - before the last reading, and only then is there a timing: one group that stays, or a book that does not
hold both arms' accounts as they were written and confirmed here (`t0_entry.Accounts`) - before the first group goes,
when the last is gone, at the last charge or after it, were it for a moment - and there is none, and the operations
that made them begin nothing further; for a book that did not, that book is stopped too. A stand-in on a fixture's
records whose groups cannot be taken away leaves them, and `Timing.taken` says so.

Closed: `timing(...)` does nothing - no book opened, no run registered - unless it is called with `enabled=True`,
and the entry it then goes through still asks for a plan that is enabled and for the records beside the book
(`ledger_audit.ON_RECORD` unless others are bound). By those records the speed share's balance is not known, so a
timing bound to them is refused `balance_unknown` until that is settled.
"""

import copy
import dataclasses
import hashlib
import importlib
import os
from dataclasses import dataclass
from fractions import Fraction

from agents.seat_policy import snapshot
from database.referee_rebuy_ledger import Settled
from database.referee_session import MATCHED, check_session
from engine.game_engine import Rules

from .cash_flow import FlowError, opened_as_told, opens_as, plan_refused
from .cash_scenarios import _file_of
from .chunk_handover import _Fresh, _light, _looked, _path_of, _raw
from .copy_evidence import (
    Beside,
    hold_to,
    light,
    reread,
)
from .copy_evidence import entry as evidence_for
from .hand_evidence import BadEvidence
from .joint_prestart import Stage, together
from .joint_prestart import loose as apart_from
from .ledger_audit import ON_RECORD, audit, names_cross
from .prestart_check import GAP
from .t0_entry import (
    _MOST_AFTER,
    Accounts,
    Plan,
    _finite,
    _plan_error,
    _storable,
    charge_after,
    hold_open,
    note_back,
    pair_mark,
    run_in_progress,
    told_by,
)
from .table_run import TableRun
from .trial_guard import Budget, Roles, _reading, _tick

SHOVE = snapshot("pressure", open_bps=0, reraise_bps=0, multiway_bps=0, versus_raiser_bps=0, bluff_bps=0, call_margin_bps=0,
                 raise_pot_bps=7500, short_stack_bb=100)
CALLER = snapshot("station", call_price_bps=10000, call_strength_bps=0, raise_bps=10001)


@dataclass(frozen=True)
class Case:
    name: str
    task: str
    table: str
    funding: tuple
    button: int
    rules: Rules
    seeds: tuple
    apart: tuple  # seeds this case keeps clear of: the other partition of its roles
    hero: int
    lineup: tuple  # the snapshot ids, seat by seat
    streams: tuple
    budget: Budget  # of one arm
    hands: int
    again: tuple  # the seats that buy in again for the second hand
    entries: int  # calls of the ledger's entries the whole run takes: the table, 23 events that are no hand's results, two hands
    rake: int
    nets: tuple


CASE = Case("t0-timing/1", "CASH-04D T0 timing", "T", ((500000, 20000),) * 6, 5, Rules(sb=100, bb=200, ante=0, rake_bps=500, cap=600),
            (60, 61), (4, 5), 0, (SHOVE.id,) + (CALLER.id,) * 5, (101, 102, 103, 104, 105, 106), Budget(60, 2), 2,
            (0, 2, 3, 4, 5), 26, 1200, (-40000, 79400, -40000, -40000, 79400, -40000))
ARMS = ("a", "b")
_LINEUP = (SHOVE,) + (CALLER,) * 5

# What a timing on a machine would still have to show, and nothing here does (plan 8153211340):
MISSING = (
    "one core: that the worker and everything it starts are held to a single processor, read from the system",
    "offline: that the worker has no network, shown by the system and not by the absence of a failure",
    "no credentials: that the worker's surroundings hold no token, key or account of any kind",
    "the whole group's meter: processor time of the worker and every process it starts, read from the group itself",
    "recovery: that a group which is stopped or fails is gone, its time booked, and the same run not started again",
    "the speed share's balance: the record of 2026-12-27 is not complete (ledger_audit.ON_RECORD)",
)


@dataclass(frozen=True)
class Timing:
    valid: bool
    reason: str | None  # "<arm>:<code>" of what stopped it
    records: tuple = ()  # the entry's record of each arm that was begun
    nets: tuple = ()  # each arm's nets, seat by seat
    difference: tuple = ()  # seat by seat, arm b less arm a
    hands: tuple = ()
    cost_ms: tuple = ()  # each arm's whole flow as booked: its trial, and what was spent on it before and after
    trial_ms: tuple = ()  # of that, each arm's trial alone
    per_hand_ms: tuple = ()  # the whole flow's cost over the hands, exact
    used_ms: int | None = None  # what the speed share shows used more than before: the two arms, and nothing else
    missing: tuple = MISSING
    made_up: bool = False  # an answer of `simulated_timing`, on a fixture's records: not the project's
    # CASH-10C: of a valid timing, how many groups of each arm were taken away once booked: all of its calls'. None:
    # its groups were made by a stand-in that takes none away, and stand.
    taken: tuple = ()


def expected(plan, feed_plan, arm):
    """What an arm's evidence is held to: fixed here, not taken from the flow."""
    return {"entry": plan, "run_id": plan.run_id, "trial_id": f"speed:t0-{arm}", "table": CASE.table, "funding": CASE.funding,
            "button": CASE.button, "rules": CASE.rules, "seeds": CASE.seeds, "lineup": _LINEUP, "streams": CASE.streams,
            "hero": CASE.hero, "plan": feed_plan}


def _apart_and_empty(books):
    """Why the two arms' books are not four files of their own with nothing in them, or None (review 8156797047):
    an arm that finds its hands stored or its ledger begun writes less than the flow that is to be timed, and two
    arms on one file are one arm. Tables with neither store nor ledger - a stand-in settling - have nothing to hold."""
    files = []
    for pair in books:
        if tuple(pair) == (None, None):
            continue
        store, ledger = pair
        try:
            files += [_file_of(store), _file_of(ledger)]
            holds = store._db.execute("SELECT (SELECT count(*) FROM hands) + (SELECT count(*) FROM sessions)").fetchone()[0] \
                + ledger._db.execute(_UNITS + " + (SELECT count(*) FROM events) + (SELECT count(*) FROM trajectories)").fetchone()[0]
        except Exception:  # noqa: BLE001 - a book that cannot say what file it is or what it holds
            return "books_unreadable"
        if holds:
            return "books_not_empty"
    return "books_shared" if len(set(files)) != len(files) else None


_UNITS = "SELECT (SELECT count(*) FROM tables) + (SELECT count(*) FROM hands) + (SELECT count(*) FROM events WHERE type != 'HAND_RESULT')"


def _wrote(pair, result):
    """Whether an arm's books hold what the whole flow writes, and its answer says so: every hand newly stored, and
    as many entries of the ledger called as the ledger shows - `CASE.entries` of them."""
    if tuple(pair) == (None, None):
        return True
    store, ledger = pair
    try:
        hands = store._db.execute("SELECT count(*) FROM hands").fetchone()[0]
        units = ledger._db.execute(_UNITS).fetchone()[0]
        return (hands, units) == (CASE.hands, CASE.entries) == (result.stored, result.booked)
    except Exception:  # noqa: BLE001
        return False


def _mark(pair):
    """What moves when anyone writes to an arm's files at all - read on the arm's own connections; None for books
    with no files, False for files that cannot be read just now."""
    if tuple(pair) == (None, None) or not all(hasattr(held, "_db") for held in pair):
        return None  # a stand-in: nothing to read
    try:
        # Each file as it is on disk and holds now - not as a connection held since before sees it (review
        # 8166177579) - and what the connection has itself changed (review 8164316715).
        return tuple((_raw(_path_of(held)), held._db.total_changes) for held in pair)
    except Exception:  # noqa: BLE001 - files that are there and cannot be read: not the same as none to read
        return False


def _light_mark(pair):
    """`_mark` without reading a page (review 8178472751): which files an arm's are and when each was last written
    to, and what its own connections have changed. For after the last reading, when what is done is counted to
    no one: it opens nothing. None for books with no files, False for files that cannot be told."""
    if tuple(pair) == (None, None) or not all(hasattr(held, "_db") for held in pair):
        return None
    try:
        return tuple((_light(_path_of(held)), held._db.total_changes) for held in pair)
    except Exception:  # noqa: BLE001
        return False


def _intact(supervisor):
    """Whether a supervisor that keeps what it confirmed - the files its paths were, its records of every call -
    says it still stands; one that keeps nothing is not asked."""
    asked = getattr(supervisor, "intact", None)
    try:
        return asked is None or asked() is True
    except Exception:  # noqa: BLE001
        return False


def _still(supervisor):
    """`_intact`, for after the last reading: the records as they are in memory against what was taken down of them, word for
    word, which has a most to it (`Handing.still`), and no file looked at (reviews of the repair of 717257a and of f0d9629)."""
    asked = getattr(supervisor, "still", None) or getattr(supervisor, "intact", None)
    try:
        return asked is None or asked() is True
    except Exception:  # noqa: BLE001
        return False


def _reads_again(pair, flow, case=True, hands=None):
    """Whether an arm's files, read now, are the arm that was settled (review 8163540338): the cash-game chain's own
    reading of store and ledger against the plan, its figures the flow's result, and every hand of the flow the
    hand in the store. For books of the chain; others - a made-up settlement, no files - are not read here."""
    plan, _, _, api = flow._books
    if tuple(pair) == (None, None) or type(flow.result) is not Settled or not dataclasses.is_dataclass(plan):
        return True
    if hands is not None:  # a session that ended early, by its caller's word: read as the hands it had
        if type(hands) is not int or not 0 < hands <= plan.planned_hands or hands != len(flow.evidence[0]):
            return False
        plan = dataclasses.replace(plan, planned_hands=hands)
    try:
        reconcile_left = importlib.import_module("database.cash_rebuy_reconcile").reconcile_left
        # ... on a store and a ledger opened for the reading (review 8166177579): what is committed now
        with _Fresh((_path_of(pair[0]), _path_of(pair[1]))) as (store, ledger):
            read = reconcile_left(store, ledger, plan, flow._run[1], api)
            return (read.ok is True and tuple(read.scores) == tuple(flow.result.scores) and read.rake_cents == flow.result.rake_cents
                    and check_session(store, plan.session_id, list(flow.evidence[0])).status == MATCHED
                    and (_looked(_path_of(pair[0]), "SELECT count(*) FROM hands"), _looked(_path_of(pair[1]), _UNITS))
                    == (flow.result.stored, flow.result.booked)
                    and (not case or (CASE.hands, CASE.entries) == (flow.result.stored, flow.result.booked)))
    except Exception:  # noqa: BLE001
        return False


def _all_intact(supervisors):
    return all(_intact(one) for one in supervisors)


_LOOSE = "supervisor_of_another"  # a mark: the reason given is the arm's and the place's


class _Loose(FlowError):
    """An arm's supervisor is not its plan's run's: `arm` says whose."""

    def __init__(self, arm, where):
        super().__init__(where)
        self.arm = arm


class _SentAs:
    """What an arm's table is sent as when its calls are handed on: the words of what it is made with, taken when it
    is made and found to be the case's - its table, accounts, money, rules, button, line-up, tested seat and the
    streams of every seat - with the roles and the feed the entry was given. Held apart from the run."""

    def __init__(self, table, roles, feed_plan, books, api):
        handover = importlib.import_module("training.chunk_handover")
        self._pack, self._made_of, self._run = handover.pack, handover.made_of, table
        try:
            kind, made = handover.unpack(handover.pack(handover.made_of(table)))
        except Exception:  # noqa: BLE001 - a plan that cannot be written down is no plan to be sent (review 8193721090)
            raise FlowError("bad_plan") from None
        flow = table.flow
        # ... and where the table settles, called here or handed on: the arm's feed, store, ledger and interface as
        # the entry was given them - asked before every hand, and at the writing, where it writes by these.
        self._plan, self._books, self._api = copy.deepcopy(feed_plan), tuple(books), api
        # ... and the table that will be begun, which is not begun yet (review 8195055113): this very table, with the
        # name, money, button and rules, the snapshots seat by seat, the streams, the tested seat and the schedule
        # it holds now - the case's. Asked before every hand, the first too.
        if [(type(seed), seed) for seed in flow._seeds] != [(type(seed), seed) for seed in CASE.seeds]:
            raise FlowError("inputs_changed")
        self._flow, self._opens = flow, self._opening(flow)
        flow._bound = self.bound
        if kind != "table" or (made["table"], made["button"], made["hero"], tuple(made["streams"]), made["hero_may_bust"]) \
                != (CASE.table, CASE.button, CASE.hero, tuple(CASE.streams), False) \
                or tuple(tuple(pair) for pair in made["funding"]) != tuple(tuple(pair) for pair in flow._run[1]) \
                or made["rules"] != flow._run[3] or made["roles"] != roles or made["plan"] != feed_plan \
                or tuple(seat.id for seat in made["lineup"]) != tuple(seat.id for seat in _LINEUP):
            raise FlowError("inputs_changed")
        self._word = handover.pack((kind, made))

    @staticmethod
    def _opening(flow):
        return (copy.deepcopy(tuple(flow._run)), tuple(flow._lineup), tuple(seat.id for seat in flow._lineup),
                [(type(stream), stream) for stream in flow._streams], (type(flow._hero), flow._hero),
                [(type(seed), seed) for seed in flow._seeds])

    def settles(self):
        try:
            flow = self._run.flow
            now, was = self._opening(flow), self._opens
            if flow is not self._flow or now[0] != was[0] or len(now[1]) != len(was[1]) \
                    or any(one is not other for one, other in zip(now[1], was[1], strict=True)) or now[2:] != was[2:]:
                return False
            held = flow._books
            return type(held[0]) is type(self._plan) and held[0] == self._plan \
                and held[1] is self._books[0] \
                and held[2] is self._books[1] and held[3] is self._api
        except Exception:  # noqa: BLE001
            return False

    def bound(self, flow):
        if flow is not self._run.flow or not self.settles():
            raise ValueError("inputs_changed")
        return (copy.deepcopy(self._plan), self._books[0], self._books[1], self._api)

    def sends(self, kind, made):
        try:
            return self._pack((kind, made)) == self._word
        except Exception:  # noqa: BLE001
            return False

    def still(self):
        try:
            return self._pack(self._made_of(self._run)) == self._word
        except Exception:  # noqa: BLE001
            return False


class _Watching:
    """An arm's supervisor: the same in everything, but that no hand is given leave for once what was confirmed no
    longer stands (reviews 8163540338, 8165272768) - either arm's files another's, a record of an earlier call
    changed, arm a's settled files written to by anyone. `still` says whether it all stands."""

    def __init__(self, inner, still):
        self._inner, self._still, self.broke = inner, still, False

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def call(self, step, args, cpu_left, wall_left):
        if type(args) is tuple and len(args) == 4 and callable(args[3]):
            real = args[3]

            def stands():
                self.broke = self.broke or not self._still()
                return not self.broke

            def permit():
                # ... and once more when the guard has read its meter (review 8176299883): what was confirmed may have
                # changed at that reading. The guard asks, for the clock is to be looked at after it (review of f0d9629):
                # this takes time, and no leave is given in time that is gone.
                return stands() and real(also=stands)

            for name in ("left", "stands", "unbegun"):  # the guard's, for whoever hands the call on
                setattr(permit, name, getattr(real, name))
            args = (*args[:3], permit)
        return self._inner.call(step, args, cpu_left, wall_left)


def _since(clock, start):
    now = clock()
    return None if now is None or start is None or now < start else now - start


class _OrderedCounts:
    """The readings of one process's meter - (own, children's) - in the order they are taken, whoever takes them."""

    def __init__(self):
        self.high, self.back, self.since = [None, None], False, [None, None]
        self.left = lambda: None  # what the run settled last left, by the entry's accounts (`Accounts.since`)
        self.stepped = False  # as `back`, but for a reading that was only broken off
        self.raw = None  # [what a reader was last given by its meter], before it is judged

    def note(self, book, run_id, trial_id):
        """A count that went back is written into the book, to the run it was seen under: a reading that cannot be
        trusted is not a limit passed with a use that is known. The book is stopped by it, as by the entry's own."""
        if self.back:
            noted = False
            try:
                noted = note_back(book, run_id, self.noted())
            finally:  # a note that cannot be written: the book is stopped by the other mark - once
                if not noted and book.unconfirmed() == []:
                    hold_open(book, trial_id)

    def noted(self):
        """The highest of each count, for the note of one that went back."""
        return [0.0 if x is None else x for x in self.high]

    def keep(self, book, run_id, trial_id, meter, over, accounts=None):
        """Book to the settled run `run_id` what the counts are known to have reached since the reading it left -
        the highest of each that any reading showed, own time and children's each for itself, and not only what
        the meter shows when asked again: it may raise then, or show less. `meter` is one of this order's readers. Asked twice, the second books only what
        the first had not. A count that went back, or was no count, is noted with it and stops the book."""
        asked = []

        def highest():
            """Read when the book has been looked at, so that this is counted too (review of 717257a)."""
            asked.append(None)
            try:
                meter()  # once more, through this order: what it shows now counts where it is more, and tells where it is less
            except Exception:  # noqa: BLE001 - seen, and marked, by the reader itself
                self.back = True
            return None if None in self.high else tuple(self.high)  # (or nothing is known but that it cannot be trusted)

        charge_after(book, run_id, highest, over=lambda: over is True or self.back, accounts=accounts)
        # nothing was charged by it: whether it has gone back is told all the same - but not of a book that was found amiss: what the meter
        # showed then would be charged to nobody, and nothing would say so
        if not asked and (accounts is None or accounts.wrong is None):
            highest()
        self.note(book, run_id, trial_id)

    def first(self, meter):
        """A reading taken here, or None - a meter that raises has shown nothing, and is not to be trusted."""
        try:
            now = meter()
        except Exception:  # noqa: BLE001
            self.back = True
            return None
        return _reading(lambda: now)

    def of(self, meter):
        def read():
            try:
                self.raw = [meter()]
            except BaseException as error:
                self.back = True  # one that raises, raises to whoever asked - and has been seen to
                self.stepped = self.stepped or isinstance(error, Exception)
                raise
            now, = self.raw
            if type(now) is not tuple or len(now) != 2:
                self.back = self.stepped = True
                return now
            for i in (0, 1):
                # a count that is no finite number is no count: it is never the highest shown (an infinity kept
                # here could not be written down afterwards)
                # afterwards) - nor is one no book could hold; and each is judged for itself (review 8160918635)
                # - nor one that rose by more than a run can be charged with (review 8161661525)
                # - reckoned from where it would be charged from, `since` (review 8162225121): the reading a
                # settled run left (either arm's: review 8298778576), or the first this order was shown, and not the highest so far
                sound = _finite(now[i]) and _storable((now[i],))
                if sound and self.since[i] is None:
                    self.since[i] = now[i]
                since = self.since[i] if (left := self.left()) is None else left[i]
                if not sound or now[i] - since > _MOST_AFTER or (self.high[i] is not None and now[i] < self.high[i]):
                    self.back = self.stepped = True
                else:
                    self.high[i] = now[i]
            return now

        return read


class _Ordered:
    """The readings of one wall clock, in the order they are taken, whoever takes them."""

    def __init__(self):
        self.last, self.back = None, False

    def of(self, clock):
        def read():
            now = _tick(clock)
            if now is None or (self.last is not None and now < self.last):
                self.back = True
                return now
            self.last = now
            return now

        return read


def arm_inputs(arm, feed_plan):
    """The names of what an arm is really given (CASE-06B): the case's schedule, seeds, line-up and streams, and the
    arm's own feed - each by what it is, so that the same name is never another input."""
    mark = lambda value: hashlib.sha256(repr(value).encode()).hexdigest()[:16]
    return (f"case:{CASE.name}", f"arm:{arm}", "seeds:" + "-".join(str(seed) for seed in CASE.seeds),
            f"schedule:{mark((CASE.table, CASE.funding, CASE.button, CASE.rules, CASE.hands, CASE.hero))}",
            f"lineup:{mark(CASE.lineup)}", f"streams:{mark(CASE.streams)}", f"feed:{mark(feed_plan)}")


def timing(book, version, run_ids, feed_plans, books, api, supervisors, measures, *, enabled=False, history=ON_RECORD,
           listed=None, depends_on=(), evidence=None) -> Timing:
    """The project's entry: bound to the project's own records (`ledger_audit.ON_RECORD`), whatever `history` it is
    handed - records that leave those out are records left out. There is no switch here that stands a fixture's
    records in for them (review 8174635870). See `_timing`."""
    return _timing(book, version, run_ids, feed_plans, books, api, supervisors, measures, enabled, history, listed, depends_on, False, evidence)


def simulated_timing(book, version, run_ids, feed_plans, books, api, supervisors, measures, *, enabled=False, history=(),
                     listed=None, depends_on=(), evidence=None) -> Timing:
    """The same on a fixture's records, for tests: every answer it gives says so (`made_up`), valid or not. It is
    not the project's entry and its answers are not the project's."""
    found = _timing(book, version, run_ids, feed_plans, books, api, supervisors, measures, enabled, history, listed, depends_on, True, evidence)
    return dataclasses.replace(found, made_up=True)


def _timing(*given) -> Timing:
    """`_arms`, and what it held the makers of the groups to for its own length let go, however it ends."""
    ending = []
    try:
        return _arms(ending, *given)
    finally:
        for one in ending:
            one.end()


def _arms(ending, book, version, run_ids, feed_plans, books, api, supervisors, measures, enabled, history, listed, depends_on, made_up,
          evidence=None) -> Timing:
    """Run the case's two arms in `book` and read their cost off it. See the module.

    `run_ids`, `feed_plans`, `books` ((store, ledger) of each arm), `supervisors` and `measures` are pairs, arm a
    then arm b; nothing is shared between the arms but the book. Each arm's measures name its `meter`,
    `outer_meter` and `clock`. An arm that is refused, fails, is cut short, does not settle, goes over its budget
    by processor or by clock, or whose evidence is not the case, stops the timing there: not valid, no cost.

    The cost is the whole flow's (review 8156797047): arm a is charged from this entry's first reading - before the
    records are read - and each arm, however it ends once it was begun, is charged what was spent on its evidence
    and its way out (`t0_entry.charge_after`), to its own run. Before either arm is begun, both arms' names are held
    to the book and the records, and their books must be four empty files of their own. At the end the book is read
    again: the share must show exactly the two arms' cost more than before, or there is no cost to give.

    `listed` is the two arms' lines of the list the timing was fixed in (`prestart_check.Listed`), `depends_on` the
    full commits added to the checkout; each arm's inputs are named here from what it is really given
    (`arm_inputs`). Both arms are held to their lines together (`joint_prestart.together`) before arm a is
    registered. On the project's own records the speed share has no balance, and no timing is begun.

    The pairs are fixed as they are handed in (review 8174635870): what a caller's list is made to hold while the
    records are read is not what is run - each arm is listed, planned, run and read again from the one feed plan."""
    if enabled is not True:
        return Timing(False, "closed")
    pairs = (run_ids, feed_plans, books, supervisors, measures)
    if any(type(pair) not in (tuple, list) or len(pair) != 2 for pair in pairs) or run_ids[0] == run_ids[1] \
            or any(type(pair) not in (tuple, list) or len(pair) != 2 for pair in books) \
            or any(not isinstance(given, dict) or "history" in given or "outer_start" in given or "outer_seen" in given
                   or not all(callable(given.get(key)) for key in ("meter", "outer_meter", "clock")) for given in measures):
        return Timing(False, "bad_arms")
    # Fixed here, before anything outside is read (review 8174635870): the arms' run ids, feed plans, books,
    # supervisors and measures, and the list's two lines - what the caller's lists hold afterwards is not looked at.
    run_ids, feed_plans, supervisors, measures = tuple(run_ids), tuple(feed_plans), tuple(supervisors), tuple(measures)
    books = tuple(tuple(pair) for pair in books)
    # Both arms' feed plans can be written down as an order would carry them, before either arm is begun (review
    # 8193721090): one that cannot - a number of hands that is no whole number - is no plan, and nothing is registered.
    for number, arm in enumerate(ARMS):
        try:
            importlib.import_module("training.chunk_handover").pack(feed_plans[number])
            hands = getattr(feed_plans[number], "planned_hands", CASE.hands)
            bad = type(hands) is not int or hands != CASE.hands \
                or plan_refused(feed_plans[number], CASE.table, CASE.rules, CASE.funding, len(CASE.seeds))
        except Exception:  # noqa: BLE001
            bad = True
        if bad:
            return Timing(False, f"{arm}:bad_plan")  # as the table would refuse it at its first hand - said before either arm
    listed = tuple(listed) if type(listed) in (tuple, list) and len(listed) == 2 else None
    # One wall clock for the whole timing, read in one order (review 8157444699): the arms' clocks are that clock,
    # and every reading of it - this entry's, the run's entry's, the guard's - is held to the one before, across the
    # arms too. A reading that is none, or less than the last, is remembered: nothing is begun or given out after it.
    # Both arms' plans, by the entry's own rules for a plan, before anything is read or looked up (review
    # 8158505423): an arm b that cannot be is known before arm a is begun.
    path = getattr(book, "_path", None)
    plans = []
    for number, arm in enumerate(ARMS):
        try:
            plans.append(Plan("speed", CASE.task, version, run_ids[number], path, depends_on, arm_inputs(arm, feed_plans[number]),
                              enabled=True))
            bad = _plan_error(plans[-1])
        except Exception:  # noqa: BLE001 - a run id no plan can be made of
            bad = "bad_plan"
        if bad:
            return Timing(False, f"{arm}:{bad}")
    order, counts = _Ordered(), _OrderedCounts()
    walls = [order.of(given.get("outer_clock", given["clock"])) for given in measures]
    # The same for the processor's counts: the two arms' meters are one process's, read in one order - own time
    # and children's each for itself. One that shows less than it showed, though it shows more again at the next
    # reading, has been back.
    measures = [{**given, "meter": counts.of(given["meter"]), "outer_meter": counts.of(given["outer_meter"])} for given in measures]
    beside = Beside(supervisors, made_up, ending)  # somebody in a group seen gone, since now (review 8204409884)
    start = _reading(measures[0]["outer_meter"]), walls[0]()  # arm a's start: before anything else is done
    if None in start or order.back or counts.back:
        return Timing(False, "a:quota_unknown")
    try:
        history = tuple(history)  # once; what reading them costs is arm a's
    except Exception:  # noqa: BLE001 - records that cannot be read through are none
        return Timing(False, "bad_history")
    accounts = Accounts(book, path, beside.stays)
    accounts.answers, accounts.most, accounts.behind = lambda: counts.raw, lambda: tuple(counts.high), lambda: counts.noted() if counts.stepped else None
    counts.left = accounts.since
    # what was written and confirmed of each arm's run: the book is held to it, whole
    ending.append(accounts)
    try:
        accounts.rest_on()  # what is read here is what arm a is begun on, or it is not begun
        seen = audit(book, history)
        before = seen.used_ms["speed"]
    except Exception:  # noqa: BLE001 - a book that cannot be read
        return Timing(False, "book_unreadable")
    if stops := told_by(seen):
        return Timing(False, "halted:" + stops[0][0])
    for arm, plan in zip(ARMS, plans, strict=True):  # both arms' names, before either is begun
        if plan.run_id in seen.names:
            return Timing(False, f"{arm}:run_on_record")
        if f"speed:t0-{arm}" in seen.names:
            return Timing(False, f"{arm}:trial_on_record")
    if names_cross(plans[0], "t0-a", ((plans[1].run_id, "speed:t0-b"),)):
        return Timing(False, "b:names_cross")  # one arm's run called as the other's trial is: taken once a is registered
    left = seen.left_ms["speed"]
    if left is None or left < 2 * CASE.budget.cpu_seconds * 1000:
        return Timing(False, "a:balance_unknown" if left is None else "a:share_exhausted")
    if code := _apart_and_empty(books):
        return Timing(False, code)
    # CASH-06B (plan 8174207159): the two arms as their list has them - task, run and trial names, the full version,
    # what is added to the checkout, what each is really given, the one core's budget, the supervisor and the run
    # its groups are made under - both, on the one book and these records, before arm a is registered. After the
    # outer reading: what it costs is arm a's. It reads only, and is no leave: each arm's entry registers under the
    # book's lock on what it reads there then.
    if listed is None:
        return Timing(False, "a:not_listed")  # no list of exactly two lines
    stages = tuple(Stage(listed[number], plans[number], f"t0-{arm}", CASE.budget, supervisors[number]) for number, arm in enumerate(ARMS))
    # CASH-08B (plan 8183214286): with `evidence` (`copy_evidence.Source`) the two arms' files are read from the
    # frozen copy here and held to what is expected of them, and each arm's inputs named from the feed it is
    # really given, in the same list and on the same reading of the records as the joint check. The project's
    # entry does not begin without it, nor on a list that is not the project's in every line; nothing gathered
    # before or elsewhere can be handed in instead.
    both, lacking, held = evidence_for(stages, book, history, evidence, tuple(("arm", arm, feed_plans[number])
                                                                             for number, arm in enumerate(ARMS)), made_up, together)
    if both is not None and not both.clear:
        stage, item, _, what = both.gaps[0] if both.gaps else ("together", "stages", GAP, "not_clear")
        return Timing(False, f"{ARMS[stage] if stage in (0, 1) else 'both'}:{item}:{what}")
    if lacking or both is None:
        return Timing(False, f"both:{lacking or 'no_evidence'}")
    if (number := beside.untaken()) is not None:
        return Timing(False, f"{ARMS[number]}:not_held_to")  # its yes would go out unasked beside the other's group
    if not hold_to(evidence, supervisors, made_up, beside):
        return Timing(False, "both:evidence:not_held_to")  # what makes the groups would not ask what was loaded
    moved = lambda: held is not None and light(evidence) != held  # the copy's files, by their marks: asked before every hand
    records, wanted, whole, inside, used = [], [], [], [], None

    def otherwise():
        """Whose account the book was found to have otherwise, in this entry's words: nothing further is done on it."""
        return f"{ARMS[accounts.wrong[0]]}:{accounts.wrong[1]}"

    def arm_a_left(why, over):
        """The timing that is not gone on with once arm a was closed: what is known to have been used since is arm a's."""
        counts.keep(book, plans[0].run_id, "speed:t0-a", measures[0]["meter"], over, accounts)
        return Timing(False, why if accounts.wrong is None else otherwise(), tuple(records))

    taken = ()
    lights = []  # what each arm's files were, by `_light_mark`, when last read whole
    settled, watch = [], None  # (the flow, its files' marks) of each arm once it is confirmed; arm b's supervisor
    roles = Roles(CASE.seeds, CASE.apart, (CALLER.id,), ("t0-timing-apart",))
    for number, arm in enumerate(ARMS):
        plan, given = plans[number], dict(measures[number])
        given["clock"] = order.of(given["clock"])
        given["outer_clock"] = walls[number]
        # Each arm's start is read here, once, and handed to its entry: the entry and the guard time the arm from
        # it, and hold their first readings against it. Arm b's is read when arm a has been closed.
        # Between the arms the book is held open (review 8160068315): the mark is written before arm b's first
        # reading is taken, and taken away by arm b's entry as it registers. A reading that is none, or less, or
        # no number, an entry that turns arm b away - the mark stays, and the book stopped.
        # (And first: what arm a was charged is there, on the whole look at the book that was taken as it was. The look
        # arm b is begun on is its entry's own, under the lock it is registered in: `Accounts.rests`.)
        if number and accounts.last() is not None:
            return arm_a_left(otherwise(), order.back)
        closed = order.last  # where arm a's time ended: arm b's begins there, and nothing between them is nobody's
        mark = pair_mark(book, plans[0].run_id, "speed:t0-a", plan, "speed:t0-b") if number else None
        if number and (mark is None or not hold_open(book, mark)):
            accounts.doubt(0, "account_differs")  # what arm a left could not be read, or the mark was not found written
            return arm_a_left("a:usage_unknown", order.back)
        began = start if number == 0 else (counts.first(given["outer_meter"]), walls[number]())
        if None in began or order.back or counts.back:
            if number:  # arm a, begun, is marked for it where that is kept; what it is known to have used stays
                return arm_a_left("a:usage_unknown", True)
            return Timing(False, "a:usage_unknown", tuple(records))
        if number:
            began = began[0], closed
            # The mark is not taken away here (review 8160918635): arm b's entry does that, in the transaction
            # that takes arm a's run over and registers arm b's. Until that is committed the book is stopped -
            # for another run on another connection, and for whoever opens it after this process was cut off.
            given["releasing"] = mark  # arm a's run, as it was left, to arm b's run and to no other
        given["outer_start"] = began
        if number == 0:
            given["outer_seen"] = (_reading(given["outer_meter"]), walls[0]())
        code = booked = kept = None
        try:
            # CASH-05A: the table as a run whose calls can be handed on (`chunk_handover.Handing`) - each call's
            # receipt taken over before the entry hears of it, whoever the supervisor has do the call.
            table = TableRun(CASE.table, CASE.funding, CASE.button, CASE.rules, roles, _LINEUP, CASE.streams, CASE.hero,
                             feed_plans[number], [books[number]], api, run_id=plan.run_id, trial_id=f"speed:t0-{arm}",
                             live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
            flow = table.flow
            # Said of the table from the case itself, before anything is read off it (review 8195947181).
            opens_as(flow, CASE.table, CASE.funding, CASE.button, CASE.rules, _LINEUP, CASE.streams, CASE.hero, CASE.seeds)
            if not opened_as_told(flow):
                raise FlowError("inputs_changed")
            sent = table._watch = _SentAs(table, roles, feed_plans[number], books[number], api)
            # What the arm would be sent as, fixed here from the case, the roles and the arm's own feed as the entry
            # was given them (review 8192913512): every order of the arm's - the first too - is held to it before
            # anything is started on it, and it is asked again under the arm's registration lock.
            # What was confirmed is looked after while an arm runs, before it is entered and before every hand of it
            # is given leave for: the four files the paths were when the supervisors were made (review 8165272768),
            # every record of the calls before, and - while arm b runs - arm a's settled files, untouched.
            # ... and each arm's supervisor is its plan's run's, down to the system that makes its groups (review
            # 8175502618): asked before an arm is entered and before every hand, of both arms - one that became
            # another run's after both were checked starts nothing more.
            # Whose, and where - its task, its whole version, its run or its system's (review 8175893470).
            loose = lambda: [(ARMS[n], ":".join(where)) for n in (0, 1)
                             for where in (apart_from(supervisors[n], plans[n]),) if where is not None]
            still = lambda marks=tuple(was for _, was in settled), loose=loose, sent=sent: _all_intact(supervisors) and not loose() \
                and not moved() and all(_mark(books[n]) == was for n, was in enumerate(marks)) and sent.settles() \
                and beside.last(evidence) is None
            if loose():
                raise _Loose(*loose()[0])
            if moved() or (number and held is not None and reread(evidence, number, held)):
                raise FlowError("copy_changed")  # arm b's files are read whole again before it is begun
            if (amiss := beside.amiss()) is not None:
                raise _Loose(ARMS[amiss[0]] if amiss[1] != "group_back" else arm, amiss[1])
            if not still():
                raise FlowError("arm_a_differs" if _all_intact(supervisors) else "files_differ")
            watch = supervisor = _Watching(supervisors[number], still)
            if arm_inputs(arm, feed_plans[number]) != plan.inputs:
                raise FlowError("inputs_changed")  # the feed this arm would be dealt from is not the one it was listed with
            if number == 0:
                # Under arm a's own registration lock (review 8174635870): arm b's names free, the book the file
                # its path names, and arm b's frozen limit left of the share beside arm a's.
                given["with_free"] = ((plans[1].run_id, "speed:t0-b"),)
                given["with_reserve_ms"] = CASE.budget.cpu_seconds * 1000
            # ... and both supervisors asked whose they are once more under each arm's registration lock (review
            # 8175893470): one that became another's after the look above is refused there - nothing registered.
            # (and last of all again, for the book is read in between: `bound`)
            bound = lambda loose=loose: _LOOSE if loose() else None
            given["with_held"] = lambda loose=loose, sent=sent, run_id=plan.run_id, bound=bound: \
                _LOOSE if loose() else "copy_changed" if moved() else "inputs_changed" if not sent.still() \
                else accounts.taken_over(run_id) or beside.last(evidence) or bound()
            # ... and at the moment a group is made, a worker started or a hand let go, by whoever does it, after its last look
            # at the clock (review of c274492): whose both are, down to their systems - eight names in memory, and no more.
            given["with_bound"] = bound
            given["with_settled"], given["with_base"] = accounts.settled, accounts.rests  # before anything of the book is changed there
            accounts.entered()
            # (a copy of this entry's own: what is given out is this, whatever is made of the run's own object afterwards)
            record = copy.deepcopy(table.run(plan, book, f"t0-{arm}", CASE.budget, supervisor=supervisor, history=history, **given))
            if record.outcome.status == "refused" and record.outcome.code == _LOOSE:
                raise _Loose(*(loose() or [(arm, "run_id:system_of_another_run")])[0])
        except FlowError as failed:
            why = f"{getattr(failed, 'arm', arm)}:{failed.code}"
            return arm_a_left(why, order.back) if number else Timing(False, why, tuple(records))
        records.append(record)
        accounts.keep(record, supervisors[number])
        outcome = record.outcome
        if outcome.status == "refused":
            # Not begun: nothing of it to charge. But what arm b's readings showed used since arm a was closed -
            # its first, handed to the entry, and any the entry took before it turned the arm away - is arm a's
            # still (review 8160613013): the entry, refusing, leaves the book as it found it.
            why = (outcome.code == "host_frozen" and beside.frozen_side(ARMS, arm)) or f"{arm}:{outcome.code}"
            return arm_a_left(why, order.back) if number else Timing(False, why, tuple(records))
        try:
            # Whole: ended by itself, or stopped at its limit of hands and at nothing else - the budget is the case's hands.
            ended = outcome.status == "completed" or (outcome.status, outcome.code) == ("stopped", "hand_limit")
            if watch is not None and watch.broke:
                code = _LOOSE if loose() else "arm_a_differs" if number and _all_intact(supervisors) else "files_differ"
            elif (ended or outcome.code == "not_held") and loose():
                code = _LOOSE  # the guard asked, after a reading of its own, and gave no more leave
            elif not ended or outcome.hands != CASE.hands or flow.state != "settled":
                code = "not_settled" if ended else outcome.code
            elif record.halted or record.over:
                code = "halted" if record.halted else "over"
            else:
                if arm_inputs(arm, feed_plans[number]) != plan.inputs:
                    raise BadEvidence("inputs_changed")
                _, totals = flow.verified_evidence(expected(plan, feed_plans[number], arm))
                hands, _ = flow.evidence
                again = tuple(seat for seat, chips in enumerate(hands[0]["report"]["stacks"]) if chips == 0)
                if (tuple(totals["net"]), totals["rake"], again) != (CASE.nets, CASE.rake, CASE.again):
                    code = "not_the_case"
                elif not _wrote(books[number], flow.result):
                    code = "not_written_whole"
                elif (mark := _mark(books[number])) is False or not _intact(supervisors[number]) \
                        or not _reads_again(books[number], flow) or _mark(books[number]) != mark:
                    # confirmed by nothing - its files not to be read, or not the arm that was settled when read on
                    # connections opened for it (review 8166177579): arm b is not begun
                    code = "books_unread" if mark is False else "not_written_whole"
                else:
                    wanted.append(tuple(totals["net"]))
                    settled.append((flow, mark))
            if code is None and loose():
                code = _LOOSE  # whatever it did, it was not this arm's run's to the end
            if code is None and number == 1:
                # Before there is a result: both arms' files once more, whole - untouched since each was confirmed,
                # and read again as the arm that was settled, hand for hand.
                stand = lambda: [n for n, (_, was) in enumerate(settled) if _mark(books[n]) != was or not _intact(supervisors[n])]
                other = stand() or [n for n, (one, _) in enumerate(settled) if not _reads_again(books[n], one)]
                # ... and what was read while the round went on is what stands when it is over (review 8165272768):
                # an arm read first and changed while the other was read is seen here.
                other = other or stand()
                # ... with what tells, without a page read, that no one has touched them since (review 8178472751):
                # taken here, where taking it is counted, after all that was read; all that is looked at later.
                lights = [_light_mark(books[n]) for n in range(len(settled))]
                other = other or [n for n, one in enumerate(lights) if one is False] or stand()
                code = None if not other else "not_written_whole" if other == [1] else "arm_a_differs"
            if code is None and number == 1:
                # The last look at the book, which the timing cannot do without, is the last arm's cost like its
                # evidence: done here, before that arm is closed. It sees everything but what closing it books.
                code = "book_differs"
                after = audit(book, history, whole=False)  # (whole it was asked before each arm was begun)
                used = None if told_by(after) else after.used_ms["speed"] - before
                code = None if used is not None else "book_differs"
                if code is not None:
                    accounts.doubt(0, "line_lost")
            if code is None and number == 1:
                # CASH-10C: both arms are booked, their calls' lines with them, and all there is to be read of them has
                # been: their groups are taken away, here, where doing it is still counted to an arm. What was
                # confirmed is asked for once more just before; what comes to nothing afterwards is found below.
                taken, kept = beside.retire(evidence, accounts, ARMS, "both:copy_changed",
                                            lambda loose=loose: ":".join(where[0]) if (where := loose()) else "both:copy_changed" if moved() else None)
                code = kept
                if code is None and (other := stand()):  # ... and the records gone through for the last time, here where it is counted
                    code = "not_written_whole" if other == [1] else "arm_a_differs"
        except BadEvidence as failed:
            code = failed.code
        except Exception:  # noqa: BLE001 - the last look failing: the arm is closed and charged all the same
            if code == "book_differs":
                accounts.doubt(0, "line_lost")
            code = code or "book_differs"
        finally:
            # The arm is closed here, however it ends: what was spent on it since its last reading is booked to
            # it now, with the wall clock held to the arm's seconds like the processor. This is where the timing's
            # account ends - after it nothing is read but what this call answers. While something may still be built on
            # it the whole book is looked at there (review of 717257a), and then the meter is read, and then the clock.
            def late(start=began[1], clock=walls[number]):
                lasted = _since(clock, start)
                return lasted is None or lasted >= CASE.budget.cpu_seconds or order.back or counts.back

            booked = charge_after(book, plan.run_id, measures[number]["meter"], over=late, accounts=accounts, whole=code is None)
            counts.note(book, plan.run_id, f"speed:t0-{arm}")
        if accounts.wrong is not None and (code is None or code == "not_held" and beside.frozen_side(ARMS, arm, own=True) is None):
            return Timing(False, otherwise(), tuple(records))  # (at a permit, or as it was charged: from a base that is another it was not)
        if code is None and booked is None:
            code = "usage_unknown"
        if code is None and booked[1]:  # (over, whichever reading of the run's showed it)
            code = "over"
        if code is _LOOSE:
            whose = loose() or [(arm, "run_id:system_of_another_run")]
            return Timing(False, ":".join(whose[0]), tuple(records))  # the arm whose supervisor it is, and where
        if code is not None:  # (a group that was not taken away froze what made it: said for what it was, not for that)
            return Timing(False, kept or beside.frozen_side(ARMS, arm, own=True) or f"{arm}:{code}", tuple(records))
        inside.append(outcome.cpu_ms)
        whole.append(accounts.cost_ms(number))

    def altered():
        """What of the arms is not as it was when arm b was charged, in this entry's words, or None."""
        # After the last reading taken of anything (review 8176299883), and before there is a result: both arms'
        # supervisors asked whose they are. What was used stays used; it is no timing.
        if whose := loose():
            return ":".join(whose[0])
        # ... and the book (review 8177017745): the file this connection wrote both arms to is the one the plans' path
        # names now. A book moved away at the last reading holds what was used; the one at the path holds nothing of it.
        try:
            there = os.stat(plans[0].book_path)
            same = type(book._file) is tuple and book._file == (there.st_dev, there.st_ino)
        except Exception:  # noqa: BLE001
            same = False
        if not same:
            return "book_mismatch"
        # ... and both arms' own files (review 8177432439): the look at them above came before arm b was closed, and
        # readings were taken since. Each arm's hands and ledger are still the files that were confirmed, and untouched,
        # and its supervisor's records the ones confirmed - or there is no timing. What was used stays used.
        # No more than that (reviews 8177947356, 8178472751): reading both arms again, hand for hand, and every page
        # of their files, is work, and was done above, where it is counted to arm b; what is done after the last
        # reading is counted to no one - which files they are, when each was last written, and that every record in
        # memory is word for word the one that was gone through, of which there are no more than hands and one (`_still`).
        try:
            changed = len(settled) != 2 or len(lights) != 2 or [n for n, was in enumerate(lights) if _light_mark(books[n]) != was
                                                               or not _still(supervisors[n])]
        except Exception:  # noqa: BLE001
            changed = True
        return f"{ARMS[changed[0]] if type(changed) is list else 'a'}:files_differ" if changed else None

    if (why := altered()) is not None:
        return Timing(False, why, tuple(records))
    difference = tuple(b - a for a, b in zip(*wanted, strict=True))
    if any(difference):
        return Timing(False, "b:arms_differ", tuple(records), tuple(wanted), difference)
    # The share showed, at the last look, the two arms' cost more than before, less what closing arm b then booked.
    if used is None or used + booked[0] != sum(whole):
        accounts.doubt(0, "account_differs")  # both arms were begun on what was read before them: it was not that
        return Timing(False, "book_differs", tuple(records), tuple(wanted), difference)
    if moved():  # CASH-08B: the copy's files, last of all - a timing of files that were replaced on the way is no timing
        return Timing(False, "both:copy_changed", tuple(records), tuple(wanted), difference)
    # CASH-10C (reviews of ce6713f and 717257a): the book as it is now that everything is charged - both arms' accounts,
    # whole, in one state of it, by both connections - was looked at as arm b was charged, before the meter was read.
    # What is left is that what was then written is there and nobody has written since: a few rows, the same for any
    # book. What is written after it nobody can see.
    if accounts.last() is not None:
        return Timing(False, otherwise(), tuple(records), tuple(wanted), difference)
    # All of that was looked at since the last charge. So the meter and the clock are asked once more (review of f0d9629):
    # past arm b's limit by now there is no timing, and what was used is booked to it, over. Within it, what that reading
    # showed is arm b's cost like the rest (review of c274492): booked, once, before any figure is made of it. What is used
    # after it is in nobody's.
    if accounts.past(measures[1]["meter"], late):
        accounts.booked(True)  # (that very reading: it is not asked for again)
        counts.note(book, plans[1].run_id, "speed:t0-b")
        records[1:] = [accounts.brought(1, records[1])]
        return Timing(False, "b:over" if accounts.wrong is None else otherwise(), tuple(records))
    if accounts.booked() is None or accounts.wrong is not None:
        return Timing(False, "b:usage_unknown" if accounts.wrong is None else otherwise(), tuple(records))
    whole = [accounts.cost_ms(number) for number in (0, 1)]
    records = [accounts.brought(number, record) for number, record in enumerate(records)]  # with what was charged since
    done = tuple(record.outcome.hands for record in records)
    timing = Timing(True, None, tuple(records), tuple(wanted), difference, done, tuple(whole), tuple(inside),
                    tuple(Fraction(ms, hands) for ms, hands in zip(whole, done, strict=True)), sum(whole), taken=taken)
    # As these are readings too, at which anything may have become another (reviews 8176299883, 8177017745, 8177432439), it
    # is looked at once more whether anything has - and what that takes nobody sees: whatever comes last, a look or a
    # reading, the other is not after it. So it is only what has a fixed most to it and has just been seen to fit in
    # there: the marks of a fixed number of files, the book's own word of whether anybody wrote to it, and what is in
    # memory. Nothing is opened and nothing read through. The timing says what stood at that reading.
    if (why := altered() or ("both:copy_changed" if moved() else None)) is not None:
        return Timing(False, why, tuple(records))
    if not accounts.rested():
        return Timing(False, otherwise(), tuple(records))
    # Last of all, with the result made and nothing left to be done but to give it (review 8212551610), what is in memory:
    # that no load was refused since, whoever caught it, and nothing found amiss with what either arm's groups were made
    # with - an exit or a usage that could not be read, be it put right since, somebody in a group seen gone. As of one
    # moment. The accounts stay as they are.
    if (why := beside.unfit(evidence, ARMS, "both:copy_changed")) is not None:
        return Timing(False, why, tuple(records), tuple(wanted), difference)
    # ... and whose the supervisors are and their calls' records, which anybody may alter who has them.
    if left := [n for n in (0, 1) if not _still(supervisors[n])]:
        return Timing(False, f"{ARMS[left[0]]}:files_differ", tuple(records))
    return timing
