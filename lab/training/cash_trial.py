"""CASH-03D: the one entry of the first small trial - played, updated, frozen, evaluated and reported in one book.

Issue #1, plan 8142605557. NOT RELEASED: this module is exercised with a
made-up clock, a stand-in supervisor and temporary books only. No process is
started by it, nothing is timed, and no training or match has been run.

`first_trial_drill.drill` rehearsed the order of the stages on records it was
handed, with a step that deals nothing. Here the same order is kept and the
records are the runs' own:

  0 before     every static question, of both halves, before the first start
               is taken: the plans (a first cash run, and a second cash run
               of the same task, version and dependencies in the same book),
               the two runs unopened and of those plans, the measures, the
               budgets (1800 processor-seconds or 1000 training hands - one
               permit a hand - whichever comes first), the manifest and its
               tables, the snapshots of both evaluations (the incumbent is
               the parent; the candidate the parent with the one value
               changed, or the parent itself), and the two
               partitions held apart both ways: each run's roles name the
               other's seeds and the opponents that really sit at the
               other's tables, and the training derives its own picture of
               the other partitions from the very root, groups and hands the
               manifest has. Neither run id nor trial name may be taken.
  1 training   `ScenarioRun.run`: all its scenarios under ONE registration,
               the first start. The evaluation's run id and trial name are
               looked at again in the transaction that registers it.
  2 snapshot   `paired_update` on the run's own verified evidence.
  3 freeze     the update is read back from its own canonical text
               (`load_update`) and the snapshot it leaves is loaded from
               that: the trial version when it was strictly better, the
               parent on a tie or a loss (review 8145483454). Two
               evaluations were locked beforehand, one for each outcome -
               the same design, the candidate the trial version in one and
               the parent in the other; the one whose candidate is the
               snapshot loaded is run, the other is never opened.
  4 evaluation `EvaluationRun.run`: a second run in the same book, cash too,
               booked apart.
  5 report     `evaluated` on the run's own verified records - and the
               training's evidence asked for once more, now that the
               evaluation has taken its account over: a training whose
               account does not stand after the hand-over gives no report.
  6 groups     both runs booked, with the line of each of their calls, and
               all of it read: the groups their calls were made in are taken
               away - these and no others, each on its own line in the book,
               once (`copy_evidence.Beside.retire`, CASH-10C). One that
               stays, or a book that does not hold both runs' accounts as
               they were written and confirmed here (`t0_entry.Accounts`) -
               before the first group goes, when the last is gone, at the
               last charge or after it, were it for a moment - and the
               report is not given, and the operations that made them
               begin nothing further; for a book that did not, that
               book is stopped too. A
               stand-in on a fixture's records whose groups cannot be taken
               away leaves them, and `Trial.taken` says so.

Neither run's step is taken out of it: each goes through its own `run`, and
that through `t0_entry.run_t0`. Nothing is opened a second time for a
scenario.

What is metered. The entry's own first readings of this process are taken
before anything handed in is touched and given to the first run as its outer
start, as in the rehearsal: the questions of stage 0 are the training's
cost. A run's account in the book ends with the reading it left there; what
is spent after it is charged, in the book, to whoever takes the account
over. This entry does not wait for that to judge (review 8145994092):

  - before the evaluation is started, what the update and the freeze cost
    - this process's own time and its children's - is booked to the
    training's run (`t0_entry.charge_after`) and the reading it left is
    moved on. With the training's own use it must be within the first
    trial's limit, by the meter and by the wall clock from this entry's
    first reading - else `freeze:over_limit`, the run marked over, and no
    evaluation; a meter or a clock that cannot be read or shows less than
    it showed, `freeze:usage_unknown`. The evaluation starts at the
    reading moved on: a child's time spent on the update is not taken for
    the time of a group its supervisor reports later. The same time counts
    against the evaluation's budget at the end: booked once, limited twice.
    The evaluation's wall clock starts there too, once: its entry, the guard
    and the supervisor are handed that start, so what is waited for before
    it is off what it may deal in, and at the guard's limit - its seconds
    less the one kept for the closing - it is not begun (review of f0d9629);
  - after the evaluation's records, the report and the training's evidence
    are taken and the groups are gone - the last things done here - that time is booked to the
    evaluation's run in the book (`t0_entry.charge_after`): added to what
    it spent outside its trial, the reading it left moved on, in one
    transaction. With it the run must be within the evaluation's budget -
    else the run is marked over in the book and `report:over_limit`; a
    meter that cannot be read or shows less, or a book that cannot be
    written, `report:usage_unknown`, the run marked over where that can be
    written. Either way there is no report and the trial is not valid.

`Trial.pending_ms` is that last stretch, as booked. What is not in it: the
return of this function and whatever its caller does with the result. A
next entry on the book measures from the reading moved on, so that is
charged once, to the run that takes the account over.

A stage that is refused, fails, is cut short, goes over or lacks its record
stops the trial there: `valid` is False, `reason` is "<stage>:<code>", what
was gathered up to then is kept - the permits used stay used in the book -
and there is no report. Starting again is the book's to refuse: the first
trial's mark, the run ids and whatever is left unsettled are all in it.
"""

import contextlib
import copy
import dataclasses
import hashlib
import importlib
import math
import os
from dataclasses import dataclass, replace
from random import Random
from types import SimpleNamespace

from agents.seat_policy import Snapshot

from .candidate_update import Refused, load_update
from .cash_flow import FlowError
from .cash_scenarios import ScenarioRun, _file_of, scenario_sources
from .cash_sources import BadSource
from .copy_evidence import (
    Beside,
    hold_to,
    light,
    reread,
)
from .copy_evidence import entry as evidence_for
from .evaluation_run import EvaluationRun, evaluated, tables
from .first_trial_drill import (
    _MEASURES,
    FIRST_BUDGET,
    _booked,
    _first,
    _whole,
    wall_clock,
)
from .hand_evidence import BadEvidence
from .joint_prestart import Stage, loose, together
from .ledger_audit import ON_RECORD, audit, names_cross, names_error
from .paired_update import paired_update
from .prestart_check import GAP
from .t0_entry import (
    _MOST_AFTER,
    RESERVE_SECONDS,
    Accounts,
    Plan,
    Record,
    _finite,
    _left,
    _storable,
    charge_after,
    hold_open,
    note_back,
    pair_mark,
    precheck,
    taken,
    told_by,
)
from .trial_guard import (
    STOPPED,
    Allowance,
    Budget,
    Roles,
    _input_error,
    process_meter,
)

_SIDES = ("training", "evaluation")
# What the evaluation is turned away with, not registered, that is not said of the book: what holds it asks more than the
# book, and says of that what it finds itself (`Accounts`); the share's rest was reckoned from a book that was right; and
# a meter that says nothing, or less, is noted in the book for itself where that is to stop it. Anything else is.
_NOT_THE_BOOK_S = ("not_held", "share_exhausted", "quota_unknown", "meter_went_back", "handover_unmeasured")


@dataclass(frozen=True)
class Trial:
    valid: bool
    reason: str | None  # "<stage>:<code>" of the stage that stopped it
    training: Record | None = None
    update_text: str | None = None
    candidate: str | None = None  # the id of the frozen snapshot that was evaluated
    kept: bool | None = None  # whether that is the trial version (strictly better) or the parent (a tie or a loss)
    evaluation: Record | None = None
    report: dict | None = None
    pending_ms: int | None = None  # spent after the evaluation's last reading, as booked to its run before this is given out
    made_up: bool = False  # an answer of `simulated_first_trial`, on a fixture's records: not the project's
    # CASH-10C: of a valid trial, how many groups of the training and of the evaluation were taken away once booked: all
    # of their calls'. None: its groups were made by a stand-in that takes none away, and stand.
    taken: tuple = ()


def _measures(given, phase):
    given = {} if given is None else given
    if not isinstance(given, dict) or any(type(key) is not str or key not in (*_MEASURES, "history") for key in given):
        return None, f"{phase}:bad_measure"
    if any(key in given and not callable(given[key]) for key in ("meter", "clock", "cores", "outer_clock")):
        return None, f"{phase}:bad_measure"
    if "chunk" in given and (type(given["chunk"]) is not int or given["chunk"] < 1):
        return None, f"{phase}:bad_chunk"
    if ("meter" in given) != ("outer_meter" in given) or ("outer_meter" in given and not callable(given["outer_meter"])):
        return None, f"{phase}:outer_start_missing"
    return dict(given), None


def _unopened(run, kind, plan, name):
    return type(run) is kind and run.state == "open" and run.permits == () and run._entry is None \
        and (run._run_id, run._trial_id) == (plan.run_id, f"{plan.kind}:{name}")


ENDS = ("trial", "parent")  # what an update may leave: the trial version, or the parent


class _Seen:
    """The meters and wall clocks of a trial, each with what it has shown - to this entry or to the guard of
    either run (reviews 8147712514, 8148416051, 8149406490). The readers handed on are these, the default ones
    too. A clock that shows less than it showed has measured nothing from then on. A meter's two counts are kept
    apart: one that shows less than it showed stays at the least it then showed, though the real one comes back
    up, and the other is passed on as it is read - so that whoever reads next sees the step back, keeps what the
    other count shows, and writes it down. `back` says that any did, for good; `behind`, that a meter did, or failed, whoever
    asked it and whatever it shows afterwards: what was used is not known by that one, and the book is stopped by it."""

    def __init__(self):
        self._cells, self._made, self.back, self.behind = {}, {}, False, False
        self.stepped = False  # as `behind`, but for a reading that was only broken off
        self.left = lambda: None  # what the run settled last left, by the entry's accounts (`Accounts.since`)
        self.raw = None  # [what a reader was last given by its meter], before it is judged

    def _cell(self, readers, new):
        """One history for all the readers of a trial that tell one thing - the clocks, the meters - whichever phase
        they are of and whatever callable reads them (reviews 8152607273, 8158505423): the two runs are this one
        process's, one after the other, so what a reader of the training showed, a reader of the evaluation may
        not show less than, in the order they are really read. Another callable on the same count is no new
        count, and a step back that the next reading makes good again is a step back."""
        kind = "clock" if "last" in new else "meter"
        cell = self._cells.setdefault(kind, new)
        for read in readers:
            self._cells.setdefault(read, cell)
        return cell

    def most(self):
        """The most of each count that any reader was shown, or None for one."""
        return tuple(self._cells["meter"]["high"]) if "meter" in self._cells else (None, None)

    def clocks(self, readers):
        cell = self._cell(readers, {"last": None, "gone": False})

        def make(read):
            def reader():
                now = _first(read)
                if cell["gone"] or not _finite(now) or (cell["last"] is not None and now < cell["last"]):
                    cell["gone"] = self.back = True
                    return None
                cell["last"] = now
                return now
            return reader
        return [self._made.setdefault((read, id(cell)), make(read)) for read in readers]

    def meters(self, readers):
        cell = self._cell(readers, {"high": [None, None], "low": [None, None], "since": [None, None]})
        high, low, since = cell["high"], cell["low"], cell["since"]

        def make(read):
            def reader():
                try:
                    self.raw = [read()]  # one that raises, raises to whoever asked
                except BaseException as error:
                    self.behind = True
                    self.stepped = self.stepped or isinstance(error, Exception)
                    raise
                now, = self.raw
                if type(now) is not tuple or len(now) != 2:
                    self.back = self.behind = self.stepped = True  # no reading: what was used is not known by this meter
                    return now
                out = list(now)
                for i in (0, 1):
                    fit = _finite(now[i]) and _storable((now[i],))
                    since[i] = now[i] if fit and since[i] is None else since[i]
                    left = self.left()
                    if fit and now[i] - (since[i] if left is None else left[i]) > _MOST_AFTER or _finite(now[i]) and not fit:
                        # No run could have come to that, from where it would be charged from (review 8298778576: not from the
                        # first reading), or no book could hold it: it takes nothing of the most known with it.
                        out[i] = now[i] if low[i] is None else low[i]
                        self.back = self.behind = self.stepped = True
                    elif not fit:
                        # A count that is no number - an int no float can hold among them (review 8151776750) -
                        # is passed on as no number, and the other as it is read.
                        out[i], self.back, self.behind, self.stepped = math.nan, True, True, True
                    elif low[i] is not None:
                        # That it went back is one thing, and the most it has shown another (review 8297579398): it stays passed on as
                        # the least, and what it shows beyond that most is known to be used all the same.
                        out[i] = low[i] = min(low[i], now[i])
                        high[i] = max(high[i], now[i])
                    elif high[i] is not None and now[i] < high[i]:
                        low[i], self.back, self.behind, self.stepped = now[i], True, True, True
                    else:
                        high[i] = now[i]
                return tuple(out)
            return reader
        return [self._made.setdefault((read, id(cell)), make(read)) for read in readers]

    def reached(self, meter):
        """What the counts are known to have reached, asked now of `meter`, one of these readers (review of c274492): of each
        the highest it showed anybody, where it shows less now, or nothing. None when nothing is known of one."""
        with contextlib.suppress(Exception):  # (seen by the reader itself, like one that shows less)
            meter()
        self.back = self.back or self.behind
        high = self._cells["meter"]["high"]
        return None if None in high else tuple(high)

    def noted(self):
        """The same for a note, which takes a number of each: 0 of one that showed none."""
        return [0.0 if x is None else x for x in self._cells["meter"]["high"]]


def _default_meter():
    return process_meter()  # this module's, as it is when asked


def _default_clock():
    return wall_clock()


def _since(clock, start):
    now = clock()
    return None if now is None or start is None or now < start else now - start


def _mark(value):
    return hashlib.sha256(repr(value).encode()).hexdigest()[:16]


def _shape(value):
    """A value as plain data, the same whenever it is told: what a table's rules or a feed plan say, field by field.
    What is none of these is told by its type alone - and so by nothing that could differ unseen."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return (type(value).__name__, tuple((one.name, _shape(getattr(value, one.name))) for one in dataclasses.fields(value)))
    if type(value) is SimpleNamespace:  # the rules, as the referee takes them
        return ("namespace", tuple(sorted((key, _shape(one)) for key, one in vars(value).items())))
    if type(value) is dict:
        return ("dict", tuple(sorted((repr(key), _shape(one)) for key, one in value.items())))
    if type(value) in (tuple, list):
        return (type(value).__name__, tuple(_shape(one) for one in value))
    if value is None or type(value) in (str, int, bool, bytes):
        return value
    if isinstance(value, (int, str)) or type(value).__name__ == "Fraction":
        return (type(value).__name__, repr(value))
    raise TypeError("not plain")


def _plays_one(flow, one):
    """True when what this table would play from, as it stands now, is what was laid for it: its name, button,
    accounts and rules, its line-up - the snapshots, seat by seat - its deals, its streams and the seat tested.
    Read off the flow the hands are really taken from (review 8186328298), not off what was noted of it."""
    return (tuple(seat.id for seat in flow._lineup), tuple(flow.seeds), tuple(flow._streams), flow._hero) \
        == (tuple(seat.id for seat in one["lineup"]), tuple(one["seeds"]), tuple(one["streams"]), one["hero"]) \
        and type(flow._hero) is int \
        and (flow._run[0], flow._run[2], tuple(tuple(pair) for pair in flow._run[1]), flow._run[3]) \
        == (one["table"], one["button"], tuple(tuple(pair) for pair in one["funding"]), one["rules"]) \
        and type(flow._books[0]) is type(one["plan"]) and flow._books[0] == one["plan"]  # the accounts it settles to, seat by seat


def _plays(run, laid, first=0):
    """... and that of every table of the run from `first` on, each in its own place: two tables alike in all the
    rest are still two tables, in one order."""
    try:
        flows = run.flows
        return len(flows) == len(laid) and all(_plays_one(flows[at], laid[at]) for at in range(first, len(flows)))
    except Exception:  # noqa: BLE001
        return False


def _as_laid(run, laid):
    """... and what each flow noted of its table when it was made, and the run's own tables, are the same too."""
    try:
        return _plays(run, laid) and run.tables == laid and all(
            (flow.built["lineup"], flow.built["seeds"], flow.built["streams"], flow.built["hero"], flow.built["funding"])
            == (tuple(seat.id for seat in one["lineup"]), tuple(one["seeds"]), tuple(one["streams"]), one["hero"],
                tuple(tuple(pair) for pair in one["funding"]))
            for flow, one in zip(run.flows, laid, strict=True))
    except Exception:  # noqa: BLE001
        return False


def _seated(flow):
    """What a table really plays its next hand from (review 8187398016): not what it was made with, but the seats'
    agents as they are - the snapshot each decides by, the state its stream is in, what it remembers - and the
    table as it stands: the hands had, the stacks, the bank, the button."""
    at, agents = flow._at, list(flow._deal.agents)
    if any(type(agent._stream) is not Random for agent in agents):
        raise ValueError("stream")
    return (len(flow._hands),
            tuple((agent.snapshot.id, agent._stream.getstate(), agent.seat, agent._seen,
                   tuple(sorted((seat, tuple(pair)) for seat, pair in agent._acts.items())), agent.raise_opportunities, agent.raises)
                  for agent in agents),
            (tuple(at["stacks"]), tuple(at["bank"]), at["rake"], tuple(at["rebuys"]), at["button"], at["total"], tuple(at["buyin"])))


def _unplayed(one):
    """... and what that is for a table of which no hand was dealt, worked out from what was laid and from nothing
    the table says of itself: each seat's own snapshot, its stream as its number starts it, nothing remembered."""
    funding = tuple(tuple(pair) for pair in one["funding"])
    buyin = tuple(pair[1] for pair in funding)
    return (0, tuple((seat.id, Random(stream).getstate(), None, (), (), 0, 0) for seat, stream in zip(one["lineup"], one["streams"], strict=True)),
            (buyin, tuple(pair[0] - pair[1] for pair in funding), 0, (), one["button"], sum(pair[0] for pair in funding), buyin))


class _Seats:
    """The entry's own note of what each table of a run plays from, kept apart from the run. Made before the run is
    registered - every table as `_unplayed` - asked before every hand, and moved on only by the hand the run has
    just dealt, or dealt again from a receipt it takes over (a worker's run, made from an order, is another run)
    - each asked first whether the table is still as noted, so the note goes on from itself and is never made anew
    from a table as it happens to stand: a stream that has been drawn from, a snapshot that is another, a button moved, between the hands or
    between the calls, is not what was noted. A table is looked at whole only when it is its turn or a call begins."""

    def __init__(self, run, laid, books, lays):
        # `lays`: what an order would say this run is made with -> its tables, laid as `laid` is (review 8191996874):
        # a run handed over is made again from what the run holds to be sent, which is not the tables it holds
        # `books`: for each table, in order, its hand store and its ledger, each with the file it writes as the entry
        # found it when it held the runs' files apart (review 8189376659) - not read off the tables again
        self._run, self._laid, self._kept, self._swept, self._books = run, laid, None, None, books
        self._lays, self._word = lays, None
        self.others = ()  # notes of other runs, gone through with this one's whenever all of its tables are

    def open(self):
        try:
            flows = self._run.flows
            kept = [_seated(flow) for flow in flows]
            if len(flows) != len(self._laid) or kept != [_unplayed(one) for one in self._laid] or len(self._books) != len(flows) \
                    or not all(self._written(at) for at in range(len(flows))):
                return False
            word = self._said()
            if word is None:
                return False
            for flow in flows:
                flow._bound = self.bound  # asked again where the table writes
        except Exception:  # noqa: BLE001
            return False
        self._kept, self._word = kept, word
        return True

    def _said(self):
        """What the run would be sent as, now, to the letter - when its tables, laid from that, are the entry's."""
        handover = importlib.import_module("training.chunk_handover")
        kind, made = handover.made_of(self._run)
        word = handover.pack((kind, made))
        sent = handover.unpack(word)
        return word if self._lays(sent[1]) == self._laid else None

    def sends(self, kind, made):
        """Asked of an order as it was written, before anything is started on it: it says the run is made with what
        was noted when the note was made - all of it, to the letter - and its tables are the entry's."""
        try:
            handover = importlib.import_module("training.chunk_handover")
            return self._word is not None and handover.pack((kind, made)) == self._word and self._lays(made) == self._laid
        except Exception:  # noqa: BLE001
            return False

    def bound(self, flow):
        """At the writing: the plan, the store, the ledger and the interface this table is to write by - the note's
        own, not the table's - when the table still holds the same; raises when it does not, or is none of this run's."""
        at = next(number for number, one in enumerate(self._run.flows) if one is flow)
        if not (_plays_one(flow, self._laid[at]) and self._written(at)):
            raise ValueError("inputs_changed")
        (store, _), (ledger, _) = self._books[at]
        return (copy.deepcopy(self._laid[at]["plan"]), store, ledger, self._run._api)

    def _written(self, at):
        """The table writes where the entry found its run's books to be: this very store and this very ledger, in
        this table's place, each still on its file - and through the run's own interface."""
        flow, (store, ledger) = self._run.flows[at], self._books[at]
        return flow._books[1] is store[0] and flow._books[2] is ledger[0] and flow._books[3] is self._run._api \
            and all(one is None or _file_of(one) == file for one, file in (store, ledger))

    def _one(self, at):
        flow = self._run.flows[at]
        return _plays_one(flow, self._laid[at]) and self._written(at) and _seated(flow) == self._kept[at]

    def still(self):
        """Every table not yet finished is as it was laid and as it was noted, each in its place."""
        try:
            flows = self._run.flows
            return self._kept is not None and len(flows) == len(self._kept) == len(self._laid) \
                and all(self._one(at) for at in range(self._run.done, len(flows))) and self._said() == self._word
        except Exception:  # noqa: BLE001
            return False

    def held(self):
        """Asked before every permit (review 8187961024). All the tables still to come are gone through once for
        each step of the run's confirmed progress - when it is registered, and when a call begins from a receipt
        taken over; at the permits between, only the table whose turn it is."""
        try:
            run = self._run
            if run._confirmed != self._swept:
                if not self.still() or not all(other.still() for other in self.others):
                    return False
                self._swept = run._confirmed
                return True
            return self._kept is not None and (run.done >= len(self._kept) or self._one(run.done))
        except Exception:  # noqa: BLE001
            return False

    def before(self, number, flow):
        try:
            same = self._kept is not None and self._run.flows[number - 1] is flow and self._one(number - 1)
        except Exception:  # noqa: BLE001
            same = False
        return None if same else "inputs_changed"

    def after(self, number, flow):
        self._kept[number - 1] = _seated(flow)


def training_inputs(root, scenarios, parent, parameter, value):
    """The names of what the training is really given (CASH-06C): by what each is, so the same name is never
    another input. The streams and the deals are derived from the root and the labels. The whole rules of every
    table and the whole feed plan of its session - the session, the accounts seat by seat, where it starts - are
    named too (review 8175502618): a rake cap changed, or another session's feed, is another input."""
    scenarios = tuple(scenarios)
    return ("phase:training",
            f"rules:{_mark(tuple(_shape(one.rules) for one in scenarios))}",
            f"feed:{_mark(tuple(_shape(one.plan) for one in scenarios))}",
            f"schedule:{_mark(tuple((one.label, one.arm, one.table, one.button, one.hero, tuple(tuple(pair) for pair in one.funding)) for one in scenarios))}",
            f"lineup:{_mark(tuple(tuple(seat.id for seat in one.lineup) for one in scenarios))}",
            f"snapshot:{_mark((parent.id, parameter, value, parent.changed(parameter, value).id))}",
            f"streams:{_mark((root, tuple(one.label for one in scenarios)))}")


def evaluation_inputs(manifests, lays):
    """The names of what the evaluation is really given, whichever of the two locked plans is run: `manifests` and
    `lays` are {"trial": ..., "parent": ...} - each plan's manifest and its tables as `tables()` lays them."""
    laid = tuple(lays[end] for end in ENDS)
    return ("phase:evaluation",
            f"rules:{_mark(tuple(tuple(_shape(one['rules']) for one in end) for end in laid))}",
            f"feed:{_mark(tuple(tuple(_shape(one['plan']) for one in end) for end in laid))}",
            f"schedule:{_mark(tuple(tuple((one['key'], one['table'], one['button'], tuple(one['seeds']), one['hero'], tuple(tuple(pair) for pair in one['funding'])) for one in end) for end in laid))}",
            f"lineup:{_mark(tuple(tuple(tuple(seat.id for seat in one['lineup']) for one in end) for end in laid))}",
            f"snapshot:{_mark(tuple((manifests[end]['root'], tuple(sorted((key, str(value)) for key, value in manifests[end]['snapshots'].items()))) for end in ENDS))}",
            f"streams:{_mark(tuple(tuple(tuple(one['streams']) for one in end) for end in laid))}")


def first_trial(plan, book, name, *, training, expected, parent, parameter, value, evaluation_plan, evaluation,
                evaluation_expected, evaluation_budget, training_supervisor=None, evaluation_supervisor=None,
                measures=None, evaluating=None, listed=None, evidence=None) -> Trial:
    """The first small trial, whole. `expected` is the training's plan as its caller fixed it - {"root", "groups",
    "scenarios"} and "evaluation_hands". `evaluation` is {"trial": an EvaluationRun, "parent": another} and
    `evaluation_expected` {"trial": ..., "parent": ...}, each the plan of its run - {"manifest", "snapshots",
    "rules", "plans"}: one design, locked twice, for the two snapshots the update may leave. The entry plans, run
    ids and trial names are put to them here.

    CASH-06C: `listed` is the two runs' lines of the list the trial was fixed in (`prestart_check.Listed`), training
    then evaluation. Each plan's `inputs` must be the names of what its run is really given (`training_inputs`,
    `evaluation_inputs`), and both runs are held to their lines together (`joint_prestart.together`) - the frozen
    limits of both within what is left of the cash share - before the first start is taken.

    This is the project's entry: bound to the project's own records whatever records it is handed, with no switch
    that stands a fixture's in for them (review 8174635870). Fixtures go in by `simulated_first_trial`."""
    return _first_trial(plan, book, name, training, expected, parent, parameter, value, evaluation_plan, evaluation,
                        evaluation_expected, evaluation_budget, training_supervisor, evaluation_supervisor, measures, evaluating,
                        listed, False, evidence)


def simulated_first_trial(plan, book, name, *, training, expected, parent, parameter, value, evaluation_plan, evaluation,
                          evaluation_expected, evaluation_budget, training_supervisor=None, evaluation_supervisor=None,
                          measures=None, evaluating=None, listed=None, evidence=None) -> Trial:
    """The same on a fixture's records, for tests: every answer it gives says so (`made_up`), valid or not. Not the
    project's entry, and its answers are not the project's."""
    found = _first_trial(plan, book, name, training, expected, parent, parameter, value, evaluation_plan, evaluation,
                         evaluation_expected, evaluation_budget, training_supervisor, evaluation_supervisor, measures, evaluating,
                         listed, True, evidence)
    return replace(found, made_up=True)


def _first_trial(plan, book, name, training, expected, parent, parameter, value, evaluation_plan, evaluation,
                 evaluation_expected, evaluation_budget, training_supervisor, evaluation_supervisor, measures, evaluating,
                 listed, made_up, evidence=None) -> Trial:
    waiting = {"ending": []}  # once a run is registered: the runs whose account may be waiting, with the meter each is read by
    found = None
    try:
        found = _trial(plan, book, name, training, expected, parent, parameter, value, evaluation_plan, evaluation,
                       evaluation_expected, evaluation_budget, training_supervisor, evaluation_supervisor, measures, evaluating,
                       waiting, listed, made_up, evidence)
    finally:
        try:
            if found is None or not found.valid:
                found = _close(book, waiting, found)
        finally:
            for one in waiting["ending"]:
                one.end()  # (what the makers of the groups were held to for this trial's length; and a doubt that is in no book yet)
    return found


def _close(book, waiting, found):
    """On every way out that is not the report's (review 8147002392): what was spent since the last reading a run
    of this trial left is booked to that run now - the update that took too long, the evidence that did not hold -
    and the run marked over when the stop was a limit's or the use cannot be told. The record given back says what
    the book says. A run whose rows in the book are not the ones confirmed is not charged: the book is marked, and
    whatever makes the groups begins nothing further (`Accounts.doubt`)."""
    accounts = waiting.get("accounts")

    def note(run_id):
        if not note_back(book, run_id, waiting["seen"].noted()) and accounts is not None:
            accounts.stop(run_id)  # the book does not take it: it is stopped by the other mark (review 8272)

    for field in ("evaluation", "training"):
        if field not in waiting:
            continue
        run_id, meter, run = waiting[field]
        try:
            left = _left(book._db)
        except Exception:  # noqa: BLE001
            left = None
        if (not left or run_id not in left) and (accounts is None or not accounts.waits(run_id)):
            continue  # closed by the guard in its own way, or taken over already (what cannot be read is no such answer)
        # The same limit on a way out that failed: the evaluation's, less what the update and the freeze took of it.
        # And the same clock (review 8149406490): the stage's, from where the stage began - a way out that failed
        # after the wall clock ran out, or went back, is over like one that did not fail.
        timed = waiting.get("walls", {}).get(field)

        def over(timed=timed):
            lasted = None if timed is None else _since(*timed[:2])
            return waiting.get("over") is True or waiting["seen"].back or (timed is not None and (lasted is None or lasted > timed[2]))

        # A meter that shows less now, or nothing, takes nothing away of what it showed before: that is booked, and the
        # book is stopped by a note, as by the entry's own (review of c274492). So it is by one that did at any reading
        # before, though it shows all of it again now: whether that is all is not for this entry to say.
        instead = accounts.instead(waiting.get("mark")) if accounts is not None and field == "training" else None
        booked = charge_after(book, run_id, lambda meter=meter: waiting["seen"].reached(meter), over=over, opened=instead,
                              also=waiting.get("also", 0) if field == "evaluation" else 0, accounts=accounts)
        if waiting["seen"].behind:
            note(run_id)
        if booked is not None and found is not None:
            with contextlib.suppress(Exception):  # a run with no record of its own: the book has it
                found = replace(found, **{field: run.charged_after(*booked)})
        break
    else:  # nothing is left to be charged: the evaluation had its last charge, by a meter that may have failed at it or since
        if "charged" in waiting and waiting["seen"].behind:
            note(waiting["charged"])
    return found


def _trial(plan, book, name, training, expected, parent, parameter, value, evaluation_plan, evaluation,
           evaluation_expected, evaluation_budget, training_supervisor, evaluation_supervisor, measures, evaluating, waiting,
           listed=None, made_up=False, evidence=None) -> Trial:
    # The two lines of the list, fixed before anything outside is read or asked (review 8175893470): copies of its
    # own, of exactly two - what a caller does to its list afterwards is not what the runs are held to.
    try:
        listed = tuple(replace(one) for one in listed) if type(listed) in (tuple, list) and len(listed) == 2 else None
    except Exception:  # noqa: BLE001 - not lines
        listed = None
    measures, code = _measures(measures, "training")
    if code:
        return Trial(False, code)
    evaluating, code = _measures(evaluating, "evaluation")
    if code:
        return Trial(False, code)
    seen = waiting["seen"] = _Seen()
    kinds = {}
    # CASH-04C: the project's entry is bound to what is on record beside the book, unless its caller binds others.
    # One set of records for both runs (review 8155651642), read once, below, after the start is taken.
    # Given for both runs, they are one and the same thing or the trial is refused (review 8156346681): neither side's
    # records are dropped for the other's.
    if "history" in measures and "history" in evaluating and measures["history"] is not evaluating["history"]:
        return Trial(False, "evaluation:history_differs")
    history = measures.pop("history", evaluating.get("history", ON_RECORD))
    evaluating.pop("history", None)
    for phase, given in (("training", measures), ("evaluation", evaluating)):  # the same reader under either name, in either run, is one reader
        # The default readers too (review 8149406490): the entries below are given them, not left to take their own.
        if "meter" not in given:
            given["meter"] = given["outer_meter"] = _default_meter
        given.setdefault("clock", _default_clock)
        # A reader is a meter or a clock, not both (reviews 8153211340, 8153667372) - the default ones too - and one
        # that cannot be told from another by what it is, is none: nothing can be measured, and nothing is registered.
        try:
            if any(key in given and kinds.setdefault(given[key], key[-5:]) != key[-5:]
                   for key in ("meter", "outer_meter", "clock", "outer_clock")):
                return Trial(False, f"{phase}:bad_measure")
        except TypeError:
            return Trial(False, f"{phase}:bad_measure")
        given["meter"], given["outer_meter"] = seen.meters([given["meter"], given["outer_meter"]])
        keys = [key for key in ("clock", "outer_clock") if key in given]
        for key, reader in zip(keys, seen.clocks([given[key] for key in keys]), strict=True):
            given[key] = reader
    wall, wall_later = measures["clock"], evaluating["clock"]
    meter, meter_later = measures["meter"], evaluating["meter"]
    # The training's start: its own meter and clock as they read now, before anything else is done - read by the
    # readers that are read ever after, not reckoned back from other readings later (review 8150191362).
    outer_wall = measures.get("outer_clock", wall)
    # what is found amiss of either since now, somebody in a group seen gone too (review 8204409884)
    beside_both = Beside((training_supervisor, evaluation_supervisor), made_up, waiting["ending"])
    start = _first(measures["outer_meter"]), _first(outer_wall)
    # The wall clock of the whole first trial - training, update, freeze - from the one start the training's own
    # entry times it from (review 8151154716): not from a reading after it.
    # Two readers given for it are taken to tell one time, as that entry takes them (review 8151776750): the
    # start is the outer one's, and what the other shows next may not lie before it - else nothing is registered.
    began = start[1]
    try:  # the records, once, after the start: what reading them costs is the training's (review 8155651642)
        history = measures["history"] = evaluating["history"] = tuple(history)
    except Exception:  # noqa: BLE001 - records that cannot be read through are none
        return Trial(False, "training:bad_history")
    if outer_wall is not wall:
        beside = wall()
        if began is None or beside is None or beside < began:
            return Trial(False, "training:clocks_differ")
    if type(plan) is not Plan or plan.first is not True or plan.kind != "cash":
        return Trial(False, "training:not_first_cash")
    if type(evaluation_plan) is not Plan or evaluation_plan.first is not False or evaluation_plan.kind != "cash" \
            or evaluation_plan.run_id == plan.run_id or evaluation_plan.book_path != plan.book_path:
        return Trial(False, "evaluation:bad_plan")
    if (evaluation_plan.task, evaluation_plan.version, evaluation_plan.depends_on) != (plan.task, plan.version, plan.depends_on):
        return Trial(False, "evaluation:another_version")
    if type(name) is not str:
        return Trial(False, "training:bad_name")
    later = name + "-evaluation"
    if not _unopened(training, ScenarioRun, plan, name):
        return Trial(False, "training:not_this_run")
    if type(evaluation) is not dict or tuple(evaluation) != ENDS or evaluation["trial"] is evaluation["parent"] \
            or not all(_unopened(evaluation[end], EvaluationRun, evaluation_plan, later) for end in ENDS):
        return Trial(False, "evaluation:not_this_run")
    evaluation = {end: evaluation[end] for end in ENDS}  # these two runs, whatever the caller's mapping is made to hold later
    try:
        # Fixed here, as copies of this entry's own (review 8147002392): what the caller's objects are made to say
        # afterwards - while a run is on, before the report - changes nothing of what the runs are held to.
        expected, evaluation_expected, parent = copy.deepcopy((expected, evaluation_expected, parent))
        scenarios = list(expected["scenarios"])
        ours = {**{key: expected[key] for key in ("root", "groups", "scenarios")}, "evaluation_hands": expected["evaluation_hands"],
                "entry": plan, "run_id": plan.run_id, "trial_id": f"cash:{name}"}
        if type(evaluation_expected) is not dict or tuple(evaluation_expected) != ENDS:
            raise TypeError("evaluation_expected")
        both = {end: {**{key: evaluation_expected[end][key] for key in ("manifest", "snapshots", "rules", "plans")},
                      "entry": evaluation_plan, "run_id": evaluation_plan.run_id, "trial_id": f"cash:{later}"} for end in ENDS}
        lays = {end: tables(both[end]["manifest"], both[end]["snapshots"], both[end]["rules"], both[end]["plans"]) for end in ENDS}
        manifest, laid = both["trial"]["manifest"], lays["trial"]
        played = sum(len(one["seeds"]) for one in laid)
        deals = tuple(dict.fromkeys(seed for one in laid for seed in one["seeds"]))
        if type(parent) is not Snapshot:
            raise TypeError("parent")
        tried = parent.changed(parameter, value)
        leaves = {"trial": tried, "parent": parent}
        seated = {seat.id for one in laid for number, seat in enumerate(one["lineup"]) if number != one["hero"]}
        beside = {seat.id for one in scenarios for number, seat in enumerate(one.lineup) if number != one.hero}
        # One design, locked twice: the two plans differ in the candidate and in nothing else.
        one_design = all({**both["parent"]["manifest"], "snapshots": None} == {**manifest, "snapshots": None}
                         and both[end]["rules"] == both["trial"]["rules"] and list(both[end]["plans"]) == list(both["trial"]["plans"])
                         and evaluation[end]._roles == evaluation["trial"]._roles and type(evaluation[end]._roles) is Roles
                         for end in ENDS)
        frozen_before = all(both[end]["snapshots"]["incumbent"] == parent and both[end]["snapshots"]["candidate"] == leaves[end]
                            and both[end]["snapshots"]["initial"] == both["trial"]["snapshots"]["initial"] for end in ENDS)
    except Exception:  # noqa: BLE001 - whatever is wrong with what was handed in, nothing is begun on it
        return Trial(False, "freeze:bad_input")
    wanted = len(scenarios)
    if not 0 < wanted <= FIRST_BUDGET.hands:
        return Trial(False, "training:bad_schedule")
    if not frozen_before or tried == parent:
        return Trial(False, "freeze:not_the_frozen_snapshot")  # known beforehand: what would be evaluated is not this trial's
    if not one_design:
        return Trial(False, "freeze:another_design")
    mine, other = training._roles, evaluation["trial"]._roles
    for roles in (mine, other):  # every field of the roles, by the guard's own rules, before any is used (review 8145994092)
        if type(roles) is not Roles:
            return Trial(False, "freeze:bad_input")
        if code := _input_error("cash:x", FIRST_BUDGET, roles, Allowance(0, 0), 1):
            return Trial(False, f"freeze:{code}")
    if tuple(other.train_seeds) != deals \
            or tuple(mine.eval_seeds) != deals or tuple(other.eval_seeds) != tuple(mine.train_seeds) \
            or set(mine.eval_opponents) != set(other.train_opponents) or set(other.eval_opponents) != set(mine.train_opponents) \
            or set(mine.train_opponents) != beside or set(other.train_opponents) != seated:
        # Each run names the other's seeds and opponents, and no others - and the opponents by who really sits at
        # the tables (review 8144974326): a name put in an identity's place would hide a shared opponent from the guard.
        return Trial(False, "freeze:partitions_not_apart")
    if (ours["root"], ours["evaluation_hands"]) != (manifest["root"], manifest["planned_hands"]) or ours["groups"] != manifest["groups"]:
        return Trial(False, "freeze:another_design")  # the training keeps clear of this evaluation's sources, not of another's
    if type(evaluation_budget) is not Budget or evaluation_budget.cores != 1 \
            or any(type(x) is not int or x < 1 for x in (evaluation_budget.cpu_seconds, evaluation_budget.hands)):
        return Trial(False, "evaluation:bad_budget")
    if evaluation_budget.hands < played:
        return Trial(False, "evaluation:budget_short")
    budgets = Budget(FIRST_BUDGET.cpu_seconds, wanted), Budget(evaluation_budget.cpu_seconds, played)
    if code := precheck(plan, book, name, budgets[0], training_supervisor):
        return Trial(False, f"training:{code}")
    for budget in (evaluation_budget, budgets[1]):
        if code := precheck(evaluation_plan, book, later, budget, evaluation_supervisor):
            return Trial(False, f"evaluation:{code}")
    if code := taken(book, plan, name):
        return Trial(False, f"training:{code}")
    if code := taken(book, evaluation_plan, later):
        return Trial(False, f"evaluation:{code}")
    # Both runs' names against the records beside the book, before either is begun (review 8155651642): a trial
    # whose evaluation cannot be registered does not take the one first start for its training.
    for phase, wanted_plan, trial_name, budget in (("training", plan, name, budgets[0]), ("evaluation", evaluation_plan, later, budgets[1])):
        if code := names_error(wanted_plan, book, trial_name, history):
            return Trial(False, f"{phase}:{code}")
    # ... and against each other (review 8157444699): the evaluation's run called as the training's trial is, or
    # its trial as the training's run, would be found taken only once the training had been registered and run.
    if names_cross(plan, name, ((evaluation_plan.run_id, f"{evaluation_plan.kind}:{later}"),)):
        return Trial(False, "evaluation:names_cross")
    # Each run's own plan, as the run itself holds it together - sessions, accounts, files, sources, tables - now,
    # before the first start is taken (review 8145994092): what is made here is what is dealt on.
    # The hand stores and ledgers of the two partitions are apart (review 8148416051): by the file each really
    # writes, whatever connection or name holds it. The two evaluations, of which one runs, may share theirs.
    try:
        # each run's books in order, each with its file, as they are now: what the tables are held to from here on
        placed = [[tuple((one, None if one is None else _file_of(one)) for one in pair) for pair in run._books]
                  for run in (training, evaluation["trial"], evaluation["parent"])]
        if any(len(pair) != 2 for run in placed for pair in run):
            raise ValueError("books")
        files = [{file for pair in run for _, file in pair if file is not None} for run in placed]
        shared = "freeze:books_shared" if files[0] & (files[1] | files[2]) else None
    except Exception:  # noqa: BLE001
        shared = "freeze:books_unknown"  # which file one of them writes cannot be told now: not known to be apart
    if shared:
        return Trial(False, shared)
    for phase, run in (("training", training), ("evaluation", evaluation["trial"]), ("evaluation", evaluation["parent"])):
        if code := run.prepared():
            return Trial(False, f"{phase}:{code}")
    # And what each run really holds, item for item, against the copies fixed above (review 8147002392): a run made
    # with another candidate, or scenarios in another order, is found here - not after its permits are used.
    try:
        same = list(training.scenarios) == scenarios and training._root == ours["root"] \
            and training._evaluation_hands == ours["evaluation_hands"] \
            and {key: list(row) for key, row in training._groups.items()} == {key: list(row) for key, row in ours["groups"].items()}
    except Exception:  # noqa: BLE001
        same = False
    if not same:
        return Trial(False, "training:plan_differs")
    # The pairing, as far as it can be told before a hand is dealt (review 8147712514): two tables a schedule, the
    # parent's then the trial version's, each seating the snapshot it is named for - the one this update tries.
    try:
        arms, paired = {"parent": parent, "trial": tried}, wanted % 2 == 0
        for at in range(0, wanted if paired else 0, 2):
            pair = scenarios[at:at + 2]
            paired = paired and [one.arm for one in pair] == ["parent", "trial"] and pair[0].label == pair[1].label and all(
                one.lineup[one.hero] == arms[one.arm] and flow.built["lineup"][one.hero] == arms[one.arm].id
                for one, flow in zip(pair, training.flows[at:at + 2], strict=True))
    except Exception:  # noqa: BLE001
        paired = False
    if not paired:
        return Trial(False, "training:bad_pairing")
    for end in ENDS:
        try:
            same = _as_laid(evaluation[end], lays[end])
        except Exception:  # noqa: BLE001
            same = False
        if not same:
            return Trial(False, "evaluation:plan_differs")
    measures["outer_start"], measures["outer_seen"] = start, (_first(measures["outer_meter"]), _first(outer_wall))
    if seen.back:  # a reader has gone back since the entry: nothing is registered, no permit asked for
        return Trial(False, "training:usage_unknown")
    # CASH-06C (plan 8174207159): each plan names what its run is really given - schedule, line-ups, snapshots,
    # streams - and both runs are held to their lines of the list together, with both frozen limits within what is
    # left of the share, before the first start is taken. It reads only and is no leave: the training's entry
    # registers under the book's lock on what it reads there then.
    try:
        named = (training_inputs(ours["root"], scenarios, parent, parameter, value),
                 evaluation_inputs({end: both[end]["manifest"] for end in ENDS}, lays))
    except Exception:  # noqa: BLE001 - what cannot be named is not what any plan names
        named = (None, None)
    for phase, wanted_plan, names in (("training", plan, named[0]), ("evaluation", evaluation_plan, named[1])):
        if names is None or wanted_plan.inputs != names:
            return Trial(False, f"{phase}:inputs_differ")
    try:
        first_line, later_line = listed
        stages = (Stage(first_line, plan, name, budgets[0], training_supervisor),
                  Stage(later_line, evaluation_plan, later, budgets[1], evaluation_supervisor))
    except Exception:  # noqa: BLE001 - no list of two lines
        return Trial(False, "training:not_listed")

    def apart():
        """Where what both runs were checked on no longer stands (reviews 8175502618, 8176299883, 8177017745) - a
        supervisor not its plan's by task, whole version, run or the system that makes its groups; the book not
        the file its path names - or None. Asked last before a run is registered, after each reading a permit
        takes, before the evaluation and before any result."""
        for phase, supervisor, wanted_plan in (("training", training_supervisor, plan), ("evaluation", evaluation_supervisor, evaluation_plan)):
            where = loose(supervisor, wanted_plan)
            if where is not None:
                return f"{phase}:{where[0]}:{where[1]}"
        try:
            there = os.stat(plan.book_path)
            same_file = type(book._file) is tuple and book._file == (there.st_dev, there.st_ino)
        except Exception:  # noqa: BLE001
            same_file = False
        if not same_file:
            return "training:book_mismatch"
        return "training:copy_changed" if held is not None and light(evidence) != held else None

    # CASH-08B (plan 8183214286): with `evidence` (`copy_evidence.Source`) both runs' files are read from the frozen
    # copy here and held to what is expected of them, and each run's inputs named from what it is really given,
    # in the same list and on the same reading of the records as the joint check. The project's entry does not
    # begin without it, nor on a list that is not the project's in every line. Afterwards the files are asked for
    # by their marks wherever `apart` is asked - under each registration's lock, at every permit - and the
    # evaluation's are read whole once more before it is begun.
    held = None
    joint, lacking, held = evidence_for(stages, book, history, evidence, (
        ("training", ours["root"], scenarios, parent, parameter, value),
        ("evaluation", {end: both[end]["manifest"] for end in ENDS}, lays)), made_up, together)
    if joint is None or (joint.clear and lacking):
        return Trial(False, f"both:{lacking or 'no_evidence'}")
    if not joint.clear:
        stage, item, _, what = joint.gaps[0] if joint.gaps else ("together", "stages", GAP, "not_clear")
        if stage in (0, 1) and item == "share":  # as the run's own entry would have said it, registering
            return Trial(False, f"{_SIDES[stage]}:{what}")
        return Trial(False, f"{_SIDES[stage] if stage in (0, 1) else 'both'}:{item}:{what}")
    if (number := beside_both.untaken()) is not None:
        return Trial(False, f"{_SIDES[number]}:not_held_to")  # its yes would go out unasked beside the other's group
    if not hold_to(evidence, (training_supervisor, evaluation_supervisor), made_up, beside_both):
        return Trial(False, "both:evidence:not_held_to")  # what makes the groups would not ask what was loaded
    # The training's seats too (review 8188489259): what each of its tables really plays from - the agents made for
    # it, their streams, the table's state - against what the entry's own copy of the scenarios lays, worked out
    # here from the root and the labels; noted apart from the run before it is registered, asked before every hand.
    try:
        laid = []
        for one in scenarios:
            mine = scenario_sources(ours["root"], one)
            laid.append({"table": one.table, "funding": one.funding, "button": one.button, "rules": one.rules, "lineup": one.lineup,
                         "streams": tuple(stream.seed for stream in mine["streams"]), "seeds": (mine["deal"].seed,), "hero": one.hero,
                         "plan": one.plan})
        def relaid(made):
            found = []
            for one in made["scenarios"]:
                mine = scenario_sources(made["root"], one)
                found.append({"table": one.table, "funding": one.funding, "button": one.button, "rules": one.rules, "lineup": one.lineup,
                              "streams": tuple(stream.seed for stream in mine["streams"]), "seeds": (mine["deal"].seed,),
                              "hero": one.hero, "plan": one.plan})
            return found

        sitting = _Seats(training, laid, placed[0], relaid)
        seated = sitting.open() and _plays(training, laid)
        if seated:
            training._watch = sitting
    except Exception:  # noqa: BLE001
        seated = False
    if not seated:
        return Trial(False, "training:inputs_changed")
    # ... and both evaluations' tables, now, before the training is registered (review 8190219840): what each really
    # plays from and where it really writes, noted here and gone through again with the training's own tables under
    # its registration's lock and when each of its calls begins. One that is amiss uses nothing of the training's.
    try:
        watching = {end: _Seats(evaluation[end], lays[end], placed[1 if end == "trial" else 2],
                                 lambda made: tables(made["manifest"], made["snapshots"], made["rules"], made["plans"])) for end in ENDS}
        seated = all(_as_laid(evaluation[end], lays[end]) and watching[end].open() for end in ENDS)
        if seated:
            for end in ENDS:
                evaluation[end]._watch = watching[end]
            sitting.others = tuple(watching.values())
    except Exception:  # noqa: BLE001
        seated = False
    if not seated:
        return Trial(False, "evaluation:inputs_changed")
    # What is written and confirmed of each run from here on: the book is held to it, whole (CASH-10C, review of ce6713f).
    accounts = waiting["accounts"] = Accounts(book, plan.book_path, beside_both.stays)
    accounts.answers, accounts.most, accounts.behind = lambda: seen.raw, seen.most, lambda: seen.noted() if seen.stepped else None
    seen.left = accounts.since
    waiting["ending"].append(accounts)
    otherwise = lambda: f"{_SIDES[accounts.wrong[0]]}:{accounts.wrong[1]}"
    # Whose both supervisors are, down to their systems: asked last of what each run is held to, and at the moment a group is
    # made, a worker started or a hand let go, by whoever does it, after its last look at the clock (review of c274492).
    # Eight names in memory, and no more.
    both_runs = ((training_supervisor, plan), (evaluation_supervisor, evaluation_plan))
    bound = lambda: None if all(loose(*one) is None for one in both_runs) else "not_held"
    try:
        # (a copy of this entry's own: what is given out is this, whatever is made of the run's own object afterwards)
        trained = copy.deepcopy(training.run(
            plan, book, name, budgets[0], supervisor=training_supervisor, with_free=((evaluation_plan.run_id, f"cash:{later}"),),
            with_reserve_ms=budgets[1].cpu_seconds * 1000, with_base=accounts.rests, with_settled=accounts.settled,
            with_held=lambda: None if apart() is None and sitting.held() and accounts.taken_over(plan.run_id) is None
            and beside_both.last(evidence) is None and bound() is None else "not_held", with_bound=bound, **measures))
    except FlowError as failed:
        return Trial(False, f"training:{failed.code}")
    waiting["training"] = (plan.run_id, meter, training)
    accounts.keep(trained, training_supervisor)
    waiting["walls"] = {"training": (wall, began, budgets[0].cpu_seconds)}
    wall()  # where the wall clock stood when the training came back: it may not show less afterwards
    if trained.outcome.code in ("later_run_started_before", "later_trial_exists", "later_run_on_record", "later_trial_on_record",
                                "later_names_cross", "later_share_short"):
        return Trial(False, "evaluation:" + trained.outcome.code[len("later_"):])
    if trained.outcome.code == "not_held" and trained.outcome.status == "refused":
        return Trial(False, apart() or beside_both.frozen_side(_SIDES, "training") or "training:not_held")  # under its registration's lock: nothing registered
    if (why := apart()) is not None:
        return Trial(False, why, trained)  # what it used stays used; nothing is built on it
    if (why := beside_both.frozen_side(_SIDES, "training", own=trained.outcome.code != "not_held")) is not None:
        return Trial(False, why, trained)
    if accounts.wrong is not None:  # somebody wrote to the book while the training was on: found at a permit
        return Trial(False, otherwise(), trained)
    if not _whole(trained):
        return Trial(False, f"training:{trained.outcome.code}", trained)
    if trained.over is not False:
        return Trial(False, "training:over_limit", trained)  # charged in full, and nothing is built on it
    if trained.outcome.hands != wanted:
        return Trial(False, "training:hands_short" if trained.outcome.hands < wanted else "training:hands_over", trained)
    if _booked(book, trained) != wanted:
        accounts.doubt(0, "account_differs")
        return Trial(False, "training:permit_not_finished", trained)
    try:
        made = paired_update(training, ours, parent, parameter, value)[0]
    except BadEvidence as failed:
        return Trial(False, f"snapshot:{failed.code}", trained)
    except Refused as refused:
        return Trial(False, f"snapshot:{refused}", trained)
    # Read back from its own text, and the snapshot loaded from that: nothing is evaluated on the object in hand.
    try:
        again = load_update(made.text())
        frozen = again.after()
    except Exception:  # noqa: BLE001
        return Trial(False, "freeze:update_not_reloaded", trained)
    end = "trial" if again.kept is True else "parent"
    kept = Trial(False, None, trained, made.text(), frozen.id, again.kept)
    if again != made or frozen != leaves[end] or frozen.id != both[end]["manifest"]["snapshots"]["candidate"]:
        return replace(kept, reason="freeze:not_the_frozen_snapshot")
    # The update and the freeze are booked now, to the training's run, own time and children's alike, and the
    # reading it left is moved on (review 8147712514): the evaluation starts from here, so a child's time spent
    # here is not taken for the time of a group the evaluation's supervisor reports later. It is the first trial's
    # cost, within the first limit - and it counts against the evaluation's budget too, at the end: booked once,
    # limited twice.
    # The evaluation is built on it: the whole book is looked at there, before the meter and then the clock are read.
    # The evaluation's wall clock is read there too, and first (reviews of 717257a and of its repair): the writing of that
    # charge, what is looked at before its run, the run, its records, the report. Nothing between the two is nobody's.
    lasted = opened = None

    def frozen_late():
        nonlocal lasted, opened
        opened = wall_later()
        lasted = _since(wall, began)
        lasted = None if seen.back else lasted  # a reader went back somewhere since the entry: nothing is known by it
        waiting["over"] = lasted is None or lasted > budgets[0].cpu_seconds  # by the wall clock: training, update and freeze
        return waiting["over"]

    frozen_cost = charge_after(book, plan.run_id, meter, over=frozen_late, accounts=accounts, whole=True)
    if frozen_cost is None:
        return replace(kept, reason="freeze:usage_unknown" if accounts.wrong is None else otherwise())
    training.charged_after(*frozen_cost)
    trained = accounts.brought(0, trained)
    kept = replace(kept, training=trained)
    if accounts.wrong is not None:
        return replace(kept, reason=otherwise())
    if lasted is None or opened is None or seen.back:  # the clock, or the meter as it was read just now
        return replace(kept, reason="freeze:usage_unknown")
    # The evaluation starts with what is left of its budget (review 8148416051): the guard gives no permit past
    # it, and keeps its own reserve for the end inside it. Whole seconds are the guard's; the part of a second
    # left over stays the run's to use after its trial.
    left = budgets[1].cpu_seconds * 1000 - frozen_cost[0]
    budget, slack = Budget(max(left // 1000, 0), played), left % 1000 if left > 0 else 0
    if frozen_cost[1] or left < 1000 or precheck(evaluation_plan, book, later, budget, evaluation_supervisor):
        return replace(kept, reason="freeze:over_limit")  # past the first limit, or nothing left to evaluate in: none is started
    # CASH-06C: before the second run is begun, what is left of the share and what the supervisor lacks, once more -
    # as the book and the system stand now, with the training booked. What the training used stays used.
    if (why := beside_both.frozen_side(_SIDES, "training")) is not None:  # said of the side it is, before the other is asked anything
        return replace(kept, reason=why)
    try:
        lacking = evaluation_supervisor.missing()
    except Exception:  # noqa: BLE001 - a supervisor that cannot say
        lacking = None
    try:
        now = audit(book, history)
        short = "halted" if told_by(now) else "balance_unknown" if type(now.left_ms["cash"]) is not int else \
            "share_exhausted" if now.left_ms["cash"] < budget.cpu_seconds * 1000 else None
    except Exception:  # noqa: BLE001 - a book that cannot be read
        short = "halted"
    if short == "halted":
        accounts.doubt(0, "line_lost")
    if short := "isolation_unknown" if lacking != () else short:
        return replace(kept, reason=f"evaluation:{short}")
    if (why := apart()) is not None:
        return replace(kept, reason=why)
    # CASH-08B: what the evaluation is given, named once more, and its files read whole once more. What the training
    # used stays used; no permit is asked for.
    try:
        renamed = evaluation_inputs({end: both[end]["manifest"] for end in ENDS}, lays)
    except Exception:  # noqa: BLE001
        renamed = None
    try:
        # ... and the run that is handed in plays, table for table, what it was listed with: the order of its tables,
        # each one's snapshots, deals, streams and tested seat - as its flows hold them now (review 8186328298)
        # ... and each table's seats as they really are (review 8187398016): noted here, apart from the run
        seats = watching[end]  # the note made before the training, not a new one made from the tables as they are now
        laid_still = _as_laid(evaluation[end], lays[end]) and evaluation[end]._watch is seats and seats.still()
    except Exception:  # noqa: BLE001
        laid_still = False
    if renamed != evaluation_plan.inputs or not laid_still:
        return replace(kept, reason="evaluation:inputs_changed")
    if held is not None and (why := reread(evidence, 1, held)) is not None:
        return replace(kept, reason=f"evaluation:{why}")
    # What the training was charged is there, on the whole look at the book taken then. The look the evaluation is begun on
    # is its entry's own, under the lock it is registered in (`Accounts.rests`).
    if accounts.last() is not None:
        return replace(kept, reason=otherwise())
    # There is one start for the evaluation's time, `opened`, and what is left of it is reckoned from there by everyone
    # (review of f0d9629): this entry, its run's entry and the guard, which are handed it - with the readings taken now, for
    # them to hold theirs against - and by the guard the supervisor, call for call. The wait, the accounts, the
    # registration are so off what hands may be dealt in, and the second kept for the closing is after that. (The
    # processor's time is measured from the reading the training's last charge left, by the run's entry as it takes over.)
    # Nothing left to deal in, and it is not begun.
    # Before that reading the book is held open, as between the timing's arms (reviews 8160068315, 8285079439): what it shows is booked to
    # nobody until the evaluation is registered, and by that the mark goes out - or the training is charged in its place (`_close`).
    mark = waiting["mark"] = pair_mark(book, plan.run_id, f"cash:{name}", evaluation_plan, f"cash:{later}")
    if mark is None or not hold_open(book, mark):
        accounts.doubt(0, "account_differs")
        return replace(kept, reason=otherwise())
    evaluating["releasing"] = mark
    shown = _first(evaluating["outer_meter"]), _first(evaluating.get("outer_clock", wall_later))
    spent = _since(wall_later, opened)
    if spent is None or round(spent * 1_000_000) >= (budget.cpu_seconds - RESERVE_SECONDS) * 1_000_000:
        return replace(kept, reason="evaluation:wall_overrun")
    evaluating["outer_start"], evaluating["outer_seen"] = (shown[0], opened), shown
    waiting["over"], waiting["also"] = False, -slack
    waiting["walls"].pop("training")  # booked and judged; what follows is the evaluation's
    evaluation, theirs = evaluation[end], both[end]
    accounts.entered()
    try:
        # under the registration's lock and before every permit: the same question of the flows, once more
        judged = copy.deepcopy(evaluation.run(
            evaluation_plan, book, later, budget, supervisor=evaluation_supervisor, with_base=accounts.rests, with_settled=accounts.settled,
            with_held=lambda: None if apart() is None and seats.held() and accounts.taken_over(evaluation_plan.run_id) is None
            and beside_both.last(evidence) is None and bound() is None else "not_held", with_bound=bound, **evaluating))
    except FlowError as failed:
        return replace(kept, reason=f"evaluation:{failed.code}")
    waiting["evaluation"] = (evaluation_plan.run_id, meter_later, evaluation)
    accounts.keep(judged, evaluation_supervisor)
    waiting["walls"]["evaluation"] = (wall_later, opened, budgets[1].cpu_seconds)
    wall_later()
    if accounts.wrong is not None:  # the training's rows were not the ones confirmed when they were to be taken over
        return replace(kept, reason=otherwise(), evaluation=judged)
    if (why := beside_both.frozen_side(_SIDES, "evaluation", own=judged.outcome.code != "not_held")) is not None:
        return replace(kept, reason=why, evaluation=judged)
    if judged.outcome.status == "refused" and judged.account is None and judged.outcome.code not in _NOT_THE_BOOK_S:
        accounts.doubt(0, "line_lost")
    if not _whole(judged) or (judged.outcome.status == STOPPED and judged.outcome.code != "hand_limit"):
        return replace(kept, reason=f"evaluation:{judged.outcome.code}", evaluation=judged)
    if judged.over is not False:
        return replace(kept, reason="evaluation:over_limit", evaluation=judged)
    # The hands it really had (review 8145994092): every table all of its planned hands, but for those whose tested
    # seat ran out - which the records below hold to the chips. The planned hands stay the report's denominator.
    try:
        flows = evaluation.flows
        had = sum(len(flow.evidence[0]) for flow in flows) if len(flows) == len(lays[end]) else None
        whole = had is not None and all(len(flow.evidence[0]) == (len(one["seeds"]) if flow.busted is None else flow.busted)
                                        and flow.state == "settled" for flow, one in zip(flows, lays[end], strict=True))
    except Exception:  # noqa: BLE001
        had, whole = None, False
    if judged.outcome.hands != played and not whole:
        return replace(kept, reason="evaluation:hands_short" if judged.outcome.hands < played else "evaluation:hands_over",
                       evaluation=judged)
    if not whole or evaluation.state != "settled":
        return replace(kept, reason="evaluation:run_not_settled", evaluation=judged)
    if judged.outcome.hands != had or had > played:
        return replace(kept, reason="evaluation:hands_short" if judged.outcome.hands < had else "evaluation:hands_over",
                       evaluation=judged)
    if _booked(book, judged) != had:
        accounts.doubt(1, "account_differs")
        return replace(kept, reason="evaluation:permit_not_finished", evaluation=judged)
    from .t0_timing import _still  # (that module is not loaded with this one)

    def stand(after=False):
        """Both runs' files as they are now - every table's hands and ledger: which files, when each was last
        written to, what their own connections changed - and whether both supervisors' records are the ones
        confirmed (reviews 8177947356, 8178472751). (marks, True) while nothing is amiss. It opens no file and
        reads no page. `after` the last reading, when it is counted to no one, the records are not written down again: they
        are held, in memory, to what was taken down of them, word for word (`Handing.still`), and there is a most to that."""
        from .t0_timing import _intact, _light_mark

        try:
            marks = tuple(_light_mark(pair) for run in (training, evaluation) for pair in (run._books or ()))
            return marks, False not in marks and all((_still if after else _intact)(one) for one in (training_supervisor, evaluation_supervisor))
        except Exception:  # noqa: BLE001
            return None, False

    def written():
        """Whether every table of both runs, read now from its files, is the table its run settled - the hands in
        the store the hands of the evidence the report is made of, to the chips, and no more and no fewer (review
        8178472751: a hand taken out of an evaluation table by another connection left files that were the same
        files and records that were the same records). Work: done before the evaluation's last reading."""
        from .t0_timing import _reads_again

        def played(run, flow):
            # A table the tested seat was busted at is the hands it had (review 8179943154), as `cash_flow` settled
            # it: fewer than planned by the flow's own word and by the evidence - held, before this is asked, to
            # the chips by `evaluated`, which gives fewer hands only to a seat with nothing left to sit with.
            # Never by what the store happens to hold. The training's tables are their plan, whole.
            return len(flow.evidence[0]) if run is evaluation and getattr(flow, "_busted", None) is not None else None

        try:
            return all(_reads_again(pair, flow, case=False, hands=played(run, flow))
                       for run in (training, evaluation) for pair, flow in zip(run._books or (), run.flows, strict=True))
        except Exception:  # noqa: BLE001
            return False

    # What the report is made of is read here, where it is counted to the evaluation: the files are marked, then
    # read whole against the evidence, and must stand as marked after it - and after the last reading, below.
    marks, sound = stand()
    if not sound:
        return replace(kept, reason="report:files_differ", evaluation=judged)
    try:
        found = copy.deepcopy(evaluated(evaluation, theirs)[0])  # this entry's own, to be given out
    except (BadEvidence, BadSource) as failed:
        return replace(kept, reason=f"evaluation:{getattr(failed, 'code', failed)}", evaluation=judged)
    try:  # the training again, now that its account has been taken over with the update's and the freeze's cost on it
        training.verified_evidence(ours)
    except BadEvidence as failed:
        return replace(kept, reason=f"training:{failed.code}_at_hand_over", evaluation=judged)
    if not written():  # after the evidence was held to the chips: a table that ended early ended as the evidence says
        return replace(kept, reason="report:files_differ", evaluation=judged)
    if found.get("scored") is not True:
        return replace(kept, reason=f"report:{found.get('reason')}", evaluation=judged)
    # Before the report: the version loaded from the update is the one that sat at the candidate's tables.
    try:
        sat = {flow.built["lineup"][flow.built["hero"]] for flow, one in zip(evaluation.flows, lays[end], strict=True)
               if one["key"][3] == "candidate"}
    except Exception:  # noqa: BLE001
        sat = set()
    if sat != {frozen.id} or load_update(kept.update_text).after().id != frozen.id:
        return replace(kept, reason="report:not_the_frozen_snapshot", evaluation=judged)
    if stand() != (marks, True):
        return replace(kept, reason="report:files_differ", evaluation=judged)
    # CASH-10C: both runs are booked, their calls' lines with them, and all there is to be read of them has been: their
    # groups are taken away, here, where doing it is still counted to the evaluation. What was confirmed is asked for
    # once more just before; what comes to nothing afterwards is found below.
    gone, why = beside_both.retire(evidence, accounts, _SIDES, "training:copy_changed", apart)
    if why is not None:
        return replace(kept, reason=why, evaluation=judged)
    if stand() != (marks, True):  # ... and the records gone through for the last time, here where it is counted
        return replace(kept, reason="report:files_differ", evaluation=judged)
    # The last thing done here: what all of that cost since the evaluation's last reading, before anything is given out.
    # The whole look at the book that it is given out on is a part of it: it is taken first (review of 717257a).
    lasted = None

    def late():
        nonlocal lasted
        lasted = _since(wall_later, opened)
        lasted = None if seen.back else lasted
        return lasted is None or lasted > budgets[1].cpu_seconds  # by the wall clock: its run, its records and the report

    waiting["charged"] = waiting.pop("evaluation")[0]  # booked here, once
    booked = charge_after(book, evaluation_plan.run_id, meter_later, over=late, also=-slack, accounts=accounts, whole=True)
    if booked is None:
        return replace(kept, reason="report:usage_unknown" if accounts.wrong is None else otherwise(), evaluation=judged)
    evaluation.charged_after(*booked)
    judged = accounts.brought(1, judged)  # the record as the book now has the run
    if accounts.wrong is not None:
        return replace(kept, reason=otherwise(), evaluation=judged, pending_ms=booked[0])
    if lasted is None or seen.back:
        return replace(kept, reason="report:usage_unknown", evaluation=judged, pending_ms=booked[0])
    if booked[1] or judged.outcome.cpu_ms + judged.outside_ms + frozen_cost[0] > budgets[1].cpu_seconds * 1000:
        return replace(kept, reason="report:over_limit", evaluation=judged, pending_ms=booked[0])
    # After the last reading taken of anything, and before there is a result: both supervisors and the book.
    if (why := apart()) is not None:
        return replace(kept, reason=why, evaluation=judged, pending_ms=booked[0])
    # ... and both runs' files and records (reviews 8177432439, 8177947356, 8178472751): as they stood when they
    # were read whole and the report made of them - or there is no result, and no report. Only that: reading them
    # again, or the records, would be work no one is charged for. What was used stays used.
    if stand(after=True) != (marks, True):
        return replace(kept, reason="report:files_differ", evaluation=judged, pending_ms=booked[0])
    # ... and the book as it is now that everything is charged (CASH-10C, reviews of ce6713f and 717257a). Both runs'
    # accounts, whole, in one state of it, by both connections, were looked at as the evaluation was charged, before the
    # meter was read. The two records given say what it holds: each was held to its account as the run was settled
    # (`Accounts.keep`), and what was charged since was added to both. What is left is that what was then written is
    # there and nobody has written since: a few rows, the same for any book. What is written after it nobody can see.
    if accounts.last() is not None:
        return replace(kept, reason=otherwise(), evaluation=judged, pending_ms=booked[0])
    # All of that was looked at since the last charge. So the meter and the clock are asked once more (review of f0d9629):
    # past the evaluation's limit by now there is no report, and what was used is booked to it, over. Within it, what that
    # reading showed is the evaluation's cost like the rest (review of c274492): booked, once, before anything is given out.
    # What is used after it is in nobody's figure.
    past = accounts.past(meter_later, late, -slack) or seen.back
    more = accounts.booked(past, -slack)
    judged = accounts.brought(1, judged)
    booked = (booked[0] + (0 if more is None else more[0]), booked[1])
    if past or more is None or accounts.wrong is not None:
        why = otherwise() if accounts.wrong is not None else "report:over_limit" if past and not seen.back else "report:usage_unknown"
        return replace(kept, reason=why, evaluation=judged, pending_ms=booked[0])
    if more[0]:
        evaluation.charged_after(*more)
    # As these are readings too, at which anything may have become another (reviews 8176299883, 8177017745, 8177432439), it
    # is looked at once more whether anything has - and what that takes nobody sees: whatever comes last, a look or a
    # reading, the other is not after it. So it is only what has a fixed most to it and has just been seen to fit in
    # there: the marks of the tables' and the copy's files, the book's own word of whether anybody wrote to it, and what is
    # in memory. Nothing is opened and nothing read through. The report is of what stood at that reading.
    why = apart() or (None if stand(after=True) == (marks, True) else "report:files_differ") or (None if accounts.rested() else otherwise())
    if why is not None:
        return replace(kept, reason=why, evaluation=judged, pending_ms=booked[0])
    # Last of all, with the result made and nothing left to be done but to give it (review 8212551610), what is in memory:
    # that no load was refused since, whoever caught it, and nothing found amiss with what either run's groups were made
    # with. As of one moment. What was used stays used.
    trial = replace(kept, valid=True, evaluation=judged, report=found, pending_ms=booked[0], taken=gone)
    if (why := beside_both.unfit(evidence, _SIDES, "training:copy_changed")) is not None:
        return replace(kept, reason=why, evaluation=judged, pending_ms=booked[0])
    # ... and whose the supervisors are and their calls' records, which anybody may alter who has them.
    if not all(_still(one) for one in (training_supervisor, evaluation_supervisor)):
        return replace(kept, reason="report:files_differ", evaluation=judged, pending_ms=booked[0])
    return trial
