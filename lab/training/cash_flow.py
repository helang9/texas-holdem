"""CASH-02A: one cash run as the step of a trial - permit, deal and decide, check, store, settle, read again.

Issue #1, plan 8132134110, item 1. `run_trial` calls a step with
`(request, train_seeds, train_opponents, permit)` and holds it to one permit a
hand. `FullFlow` is such a step for one fixed run: a table, its funding, its
button, rules and seeds, a `table_of` that gives a new referee with its seat
agents as they are at the first hand, and the plan, store, ledger and api of the batch path
(`settle_run`, CASH-01 step 4). All of it runs inside the call the guard
measures.

The flow is made for one run and one trial of the trial book: `run_id`,
`trial_id`, and `live(run_id, trial_id)` that says whether that run is the one
in progress and that trial is open in it (`t0_entry.run_in_progress` reads
both from the book). A flow is not called: `flow.run(plan, book, name,
budget, ...)` starts it through the entry, which is handed the flow's own
`roles` - so the run cannot be started under other partitions than the ones
the flow holds its streams against (review 8141635027). With it are fixed the whole schedule - `seeds`, the
training seeds of `roles`, which the guard hands over - and who sits: `lineup`, a snapshot for
each seat, `streams`, a random stream for each, and `hero`, the seat of the
one that is trained. The flow seats them itself, with a referee it makes
itself (reviews 8139590773, 8141363693); no stream is a seed of the training
or of the evaluation, which `roles` shows it and no agent is told: the
snapshots at the other seats are the opponents, and their ids must be the
`train_opponents` the guard hands over - not only names that agree.

A call
0. is refused - nothing dealt, no permit asked, nothing written, and the flow
   failed for good - unless the run is in progress and the seeds and
   opponents handed over are the fixed ones, item for item;
1. deals the next hands of the run, at most `request`, asking `permit()`
   before each one and dealing it only on a True. The hands before them are
   neither played nor checked again: the referee - one, made at the first
   call - is asked for new hands only, and each is checked once as it is dealt;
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

import copy
import dataclasses
import weakref
from random import Random
from types import SimpleNamespace

from agents.seat_policy import SeatAgent, Snapshot
from agents.seat_table import PolicyReferee
from database.referee_batch import _chain, settle_run
from database.referee_batch import _plan_error as _feed_error
from database.referee_deal import COMPLETE, _one_hand, _plan_error
from database.referee_rebuy_deal import Rebuy, RebuyDealt, _funding_error
from database.referee_session import MATCHED, check_session

from .cash_sources import stream_mark
from .trial_guard import Roles


class FlowError(Exception):
    """The run cannot go on; `code` says why."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _fixed(names, kind):
    """The names as a tuple when they are a tuple or list of exactly that type, without one twice; else None."""
    if type(names) not in (tuple, list) or any(type(name) is not kind for name in names) or len(set(names)) != len(names):
        return None
    return tuple(names)


_LEFT = weakref.WeakKeyDictionary()  # for each table: what its last hand left it at, and its schedule as it began


_OPENS = weakref.WeakKeyDictionary()  # for each table: what whoever made it says, from inputs of its own, that it opens as


def opens_as(flow, table, funding, button, rules, lineup, streams, hero, seeds):
    """Said of a table by the one that made it, from the inputs it holds itself - the case's, or an order's as it
    was read - and not from what the table then holds (review 8195947181): what the table is to be when it is
    begun, and to stay. Held apart from the table; a table that is anything else begins nothing and deals nothing."""
    _OPENS[flow] = ((type(table), table), tuple(tuple(pair) for pair in funding), (type(button), button), copy.deepcopy(rules),
                    tuple(lineup), tuple((type(stream), stream) for stream in streams), (type(hero), hero), _exact(seeds))


def opened_as_told(flow, seated=False):
    """Whether the table is what it was said to open as - where anything was said of it. With `seated`, the seats
    made for it too, of which nothing has been dealt: each one's snapshot, and its stream in the very state the
    seat's number starts it in."""
    told = _OPENS.get(flow)
    if told is None:
        return True
    try:
        table, funding, button, rules = flow._run
        lineup = tuple(flow._lineup)
        if ((type(table), table), tuple(tuple(pair) for pair in funding), (type(button), button)) != told[:3] or rules != told[3] \
                or type(rules) is not type(told[3]) or len(lineup) != len(told[4]) \
                or any(type(one) is not type(other) or one != other for one, other in zip(lineup, told[4], strict=True)) \
                or tuple((type(stream), stream) for stream in flow._streams) != told[5] or (type(flow._hero), flow._hero) != told[6] \
                or _exact(flow._seeds) != told[7]:
            return False
        if seated:
            agents = list(flow._deal.agents)
            return len(agents) == len(lineup) and all(
                type(agent._stream) is Random and agent._stream.getstate() == Random(stream).getstate() and agent.snapshot == seat
                and type(agent.snapshot) is type(seat)
                for agent, seat, (_, stream) in zip(agents, told[4], told[5], strict=True))
        return True
    except Exception:  # noqa: BLE001
        return False


def _exact(seeds):
    """A schedule to the letter: every seed with what kind of value it is - 61.0 is not 61, though it equals it."""
    return tuple((type(seed).__qualname__, seed) for seed in seeds)


def plan_refused(plan, table, rules, funding, hands):
    """Whether the settling would refuse this plan for a table of `hands` hands - asked before a permit (review
    8144437254), and by an entry before anything is registered (review 8194249020)."""
    try:
        asked = SimpleNamespace(hands=[{"table": table, "rules": rules}] * hands)
        chain = _chain()
        return getattr(plan, "first_hand_seq", 2) != 2 or (chain is not None and _feed_error(asked, plan, funding, chain) is not None)
    except Exception:  # noqa: BLE001
        return True


def _playing(deal, at):
    """What the next hand would be dealt from, as it is now: every seat's agent - which it is, the snapshot it
    decides by, its stream and the state that is in, what it remembers of the hand and of the others - and where
    the table stands. Nothing here is drawn from or changed."""
    seats = []
    for agent in list(getattr(deal, "agents", ())):
        stream = getattr(agent, "_stream", None)
        state = stream.getstate() if callable(getattr(stream, "getstate", None)) else None
        seats.append((id(agent), id(getattr(agent, "snapshot", None)), getattr(getattr(agent, "snapshot", None), "id", None), id(stream),
                      state, getattr(agent, "seat", None), repr(getattr(agent, "_seen", None)), repr(getattr(agent, "_acts", None)),
                      getattr(agent, "raise_opportunities", None), getattr(agent, "raises", None)))
    return seats, repr(at)


class FullFlow:
    def __init__(self, table, funding, button, rules, roles, lineup, streams, hero, plan, store, ledger, api, *, run_id, trial_id,
                 live, hero_may_bust=False):
        # Held as given at this moment, to the bottom: what is changed outside afterwards is not what is dealt
        # or settled (review 8143915667). Rows of the funding given as lists are taken as the tuples they were.
        if type(funding) in (tuple, list) and all(type(pair) in (tuple, list) for pair in funding):
            funding = tuple(tuple(pair) for pair in funding)
        try:
            held = copy.deepcopy((funding, rules, plan))
        except Exception:  # noqa: BLE001 - what cannot be copied is left; the checks before the first permit judge it
            held = (funding, rules, plan)
        funding, rules, plan = held
        self._run = (table, funding, button, rules)
        self._entry = None  # (the entry plan, the entry's record) of this flow's own run, once it has run
        known = type(roles) is Roles
        self._roles = roles
        self._seeds = _fixed(roles.train_seeds, int) if known else None  # taken once; None when it is no schedule
        self._apart = _fixed(roles.eval_seeds, int) if known else None  # the other partition: held to keep clear of, never handed on
        self._named = _fixed(roles.train_opponents, str) if known else None
        self._lineup = tuple(lineup) if type(lineup) in (tuple, list) and all(type(seat) is Snapshot for seat in lineup) else None
        self._streams = _fixed(streams, int)
        self._hero = hero
        # CASH-03C (review 8144974326, rules 7865519363 / 7927358466): in an evaluation the tested seat may lawfully
        # run out - nothing on the table and less than a buy-in off it. Its run ends there, settled with the hands
        # it had, and no permit is asked for a hand that is never dealt. Any other seat that cannot pay is a failure.
        self._may_bust, self._busted = hero_may_bust is True, None
        self._books = (plan, store, ledger, api)
        self._run_id, self._trial_id, self._live = run_id, trial_id, live
        self._deal, self._hands, self._at = None, [], None  # the referee, the hands dealt, and where the session stands
        self._permits, self._talks, self._built = [], [], None
        self._held = False  # whether what it settled was held to its hands when the call's receipt was taken over
        self.result = None
        self.state = "open"  # then "short", "failed" or "settled": none of them is left again

    @property
    def permits(self):
        """The number of the hand each permit was used for, in order: a copy - the flow's own record is not reachable."""
        return tuple(self._permits)

    @property
    def evidence(self):
        """(the hands dealt and checked so far, the talk of each): copies. `hand_evidence.rebuild_run` plays them again."""
        return copy.deepcopy((tuple(self._hands), tuple(self._talks)))

    @property
    def busted(self):
        """After how many hands the tested seat ran out, when it did and that ended the run; None otherwise."""
        return self._busted

    @property
    def built(self):
        """What this flow made its table with, noted before its first permit: a copy; None before that."""
        return copy.deepcopy(self._built)

    def verified_evidence(self, expected):
        """(every hand rebuilt, the totals) of this flow's run, for whoever fixed `expected` before the run.

        Only when the flow is settled. The record is the one the entry gave this flow's own `run` - none is taken
        from outside - and the book is the one that run was registered in, read again at its path
        (`hand_evidence.book_error`): `expected["entry"]`, the caller's entry plan, must be the plan it ran under,
        and the book must show the run whole, within its budget, with every hand done. Then
        `hand_evidence.run_evidence`: `expected` - not this flow's word for it - against what the flow noted when
        it made its table, every hand and its talk, and the batch path's answer. BadEvidence otherwise."""
        from .hand_evidence import (  # it reads this module's flows; not the other way round
            BadEvidence,
            book_error,
            run_evidence,
        )

        if self.state != "settled" or self.result is None or self._built is None or self._entry is None:
            raise BadEvidence("run_not_settled")
        plan, budget, record = self._entry
        try:
            same = expected["entry"] == plan and type(expected["entry"]) is type(plan)
        except Exception:  # noqa: BLE001
            same = False
        if not same:
            raise BadEvidence("another_run")
        # One permit a hand, in order, whole numbers - by the flow's own record as it is now (review 8145483454).
        if [type(n) for n in self._permits] != [int] * len(self._hands) or self._permits != list(range(1, len(self._hands) + 1)):
            raise BadEvidence("permits_differ")
        # A flow whose tested seat ran out had the hands it had (review 8145483454): the book is asked for those, and
        # `run_evidence` - told that this flow may end so, by the flow and not by the caller - holds the short run to
        # the chips. The plan stays the plan: every seed of it. A flow cut short in any other way is not settled.
        busted = self._may_bust and self._busted is not None
        if code := book_error(record, plan, self._trial_id, len(self._hands) if busted else len(self._seeds), budget):
            raise BadEvidence(code)
        if type(expected) is dict and busted:
            expected = {**expected, "hero_may_bust": True}
        return run_evidence(expected, *self.evidence, self.result, self.built)

    @property
    def run_id(self):
        return self._run_id

    @property
    def trial_id(self):
        return self._trial_id

    @property
    def seeds(self):
        return self._seeds

    @property
    def opponents(self):
        """The ids of the snapshots at the seats that are not the hero's, each once, in seat order; None when there is no such table."""
        seats = self._lineup
        if seats is None or type(self._hero) is not int or type(self._hero) is bool or not 0 <= self._hero < len(seats):
            return None
        return tuple(dict.fromkeys(seat.id for number, seat in enumerate(seats) if number != self._hero))

    def __deepcopy__(self, memo):
        """A copy made whole goes on from where this table stands, when this table stands where its last hand left
        it; a copy made any other way has nothing noted of it, and deals nothing more."""
        new = object.__new__(type(self))
        memo[id(self)] = new
        for name, value in self.__dict__.items():
            new.__dict__[name] = copy.deepcopy(value, memo)
        left = _LEFT.get(self)
        if left is not None and self._deal is not None and left == (_playing(self._deal, self._at), _exact(self._seeds)):
            _LEFT[new] = (_playing(new._deal, new._at), left[1])
        return new

    def _fail(self, code):
        self.state, self.result = "failed", None
        raise FlowError(code)

    def _start(self):
        """The session's opening, checked whole before the first permit; the code of what is wrong with it, or None."""
        if not opened_as_told(self):
            return "inputs_changed"  # not the table it was said to be: nothing is made of it, and nothing noted
        table, funding, button, rules = self._run
        if _funding_error(funding) is not None or self._streams is None or len(self._streams) != len(funding) \
                or len(self._lineup) != len(funding):
            return "bad_table"
        # Each seat's stream is its own and the training's: a whole number that is not negative (a stream and its
        # negative start the same generator), no two alike, and none of them a seed of either partition - the
        # evaluation's are known here, where both are seen, and are handed to no agent (review 8141363693).
        if not self._apart or any(stream < 0 for stream in self._streams) \
                or set(self._streams) & (set(self._seeds) | set(self._apart)) or set(self._seeds) & set(self._apart):
            return "source_shared"
        buyin = [pair[1] for pair in funding]
        try:
            # The referee is made here, of the snapshots and streams that were checked, and of nothing handed in.
            agents = [SeatAgent(frozen, stream) for frozen, stream in zip(self._lineup, self._streams, strict=True)]
            # Read from the agents that will sit, before any of them draws: the stream each one is really on, and
            # the snapshot it really holds - not what this flow was told to give them (review 8143441762).
            marks = tuple(stream_mark(agent._stream) for agent in agents)
            seated = tuple(agent.snapshot.id for agent in agents)
            deal = PolicyReferee(agents)
        except Exception:  # noqa: BLE001 - its text is not passed on
            return "deal_failed"
        if _plan_error(table, buyin, button, rules, self._seeds, deal):
            return "deal_failed"  # a seed, the rules, the button or the table's name: nothing of this run may be dealt
        # What the settling is known to ask of its plan is asked now, before a permit (review 8144437254): a plan
        # the batch path will refuse at the end is not dealt on first.
        if plan_refused(self._books[0], table, rules, funding, len(self._seeds)):
            return "bad_plan"
        plan = self._books[0]
        self._deal = deal
        if not opened_as_told(self, seated=True):
            self._deal = None
            return "inputs_changed"
        self._built = copy.deepcopy({  # what this table and its settling are made with, as they are now (CASH-03A)
            "run_id": self._run_id, "trial_id": self._trial_id, "table": table,
            "funding": tuple(tuple(pair) for pair in funding), "button": button, "rules": rules, "seeds": self._seeds,
            "lineup": seated, "streams": self._streams, "hero": self._hero, "plan": plan, "marks": marks})
        self._at = {"stacks": list(buyin), "bank": [pair[0] - pair[1] for pair in funding], "rake": 0, "rebuys": [],
                    "button": button, "total": sum(pair[0] for pair in funding), "buyin": buyin}
        # Where the table stands, and its whole schedule, noted apart from it (review 8194249020): each hand goes
        # on from what the hand before left, and from nothing that was changed between two hands or two calls.
        _LEFT[self] = (_playing(deal, self._at), _exact(self._seeds))
        return None

    def _next(self, permit):
        """One more hand, as `deal_rebuy_session` deals it: "no_permit", the code of a failure, or None when it is dealt."""
        at, number = self._at, len(self._hands) + 1
        # A table of which nothing was noted - one put in the place of the table that began - is not gone on with
        # (review 8195055113): what is missing is not what agrees, and nothing is noted anew from what stands now.
        left = _LEFT.get(self)
        if left is None or self._deal is None or left[0] != _playing(self._deal, at) or left[1] != _exact(self._seeds) \
                or not opened_as_told(self):
            return "inputs_changed"  # before the permit: nobody is charged for a hand that would be another
        table, rules, seed = self._run[0], self._run[3], self._seeds[len(self._hands)]
        empty = [seat for seat, chips in enumerate(at["stacks"]) if chips == 0]
        broke = [seat for seat in empty if at["bank"][seat] < at["buyin"][seat]]
        if broke:  # a rebuy that cannot be paid: before the permit, nobody is charged
            return "busted" if self._may_bust and broke == [self._hero] and self._hands else "deal_failed"
        # What the hand is dealt from is noted before the permit is asked and held to once it is given (review
        # 8193721090): the referee and its seats as they are - each seat's agent, its snapshot, its stream and
        # the state that is in, what it has seen - and the table as it stands. The permit is for that hand; a
        # seat whose stream was drawn from, or is another, while it was asked plays another. The permit stays used.
        deal, hands = self._deal, self._hands
        noted = _playing(deal, at)
        if permit() is not True:
            return "no_permit"
        self._permits.append(number)
        if self._deal is not deal or self._at is not at or self._hands is not hands or len(hands) + 1 != number \
                or (self._run[0], self._run[3], self._seeds[len(hands)]) != (table, rules, seed) or _playing(deal, at) != noted \
                or left[1] != _exact(self._seeds):
            return "inputs_changed"
        for seat in empty:
            at["rebuys"].append(Rebuy(number, seat, at["buyin"][seat], at["bank"][seat], at["bank"][seat] - at["buyin"][seat]))
            at["bank"][seat], at["stacks"][seat] = at["bank"][seat] - at["buyin"][seat], at["buyin"][seat]
        dealt = _one_hand(table, number, at["stacks"], at["button"], rules, seed, self._deal)
        if type(dealt) is str:
            return "deal_failed"
        hand, at["stacks"], taken = dealt
        at["rake"] += taken
        if sum(at["bank"]) + sum(at["stacks"]) + at["rake"] != at["total"]:
            return "deal_failed"
        self._hands.append(hand)
        self._talks.append(tuple(self._deal.talk))  # what each seat was shown and answered in this hand (CASH-03A)
        at["button"] = (at["button"] + 1) % len(at["stacks"])
        _LEFT[self] = (_playing(deal, at), left[1])
        return None

    def _bears_out(self, result):
        """What is said to be settled, held to this flow's hands now and not at the end of the run: the nets and the
        rake of these hands, at this table, with these seats and streams (`hand_evidence.run_evidence`). Raises."""
        from .hand_evidence import run_evidence

        table, funding, button, rules = self._run
        run_evidence({"run_id": self._run_id, "trial_id": self._trial_id, "table": table, "funding": funding,
                      "button": button, "rules": rules, "seeds": self._seeds, "lineup": self._lineup,
                      "streams": self._streams, "hero": self._hero, "plan": self._books[0],
                      "hero_may_bust": self._may_bust}, tuple(self._hands), tuple(self._talks), result, self.built)

    @staticmethod
    def _alike(one, other):
        """Whether two values are the same to the letter (review 8169517874): equal, and of one kind all the way
        down - True is no 1 and 1.0 no 1, though each equals the other, and a hand numbered True is no hand. A
        list is no tuple either (review 8170047163): a row of a hand's history that is a list is a row the
        evidence refuses, and is refused here as it was before."""
        alike = FullFlow._alike
        if type(one) is not type(other):
            return False
        if type(one) in (list, tuple):
            return len(one) == len(other) and all(alike(a, b) for a, b in zip(one, other, strict=True))
        if type(one) is dict:
            return len(one) == len(other) and all(any(alike(key, name) and alike(value, other[name]) for name in other if name == key)
                                                  for key, value in one.items())
        if dataclasses.is_dataclass(one):
            return all(alike(getattr(one, field.name), getattr(other, field.name)) for field in dataclasses.fields(one))
        return one == other

    def _adopt(self, hands, talks, permits, busted, state, result):
        """Take over what a call of the step that ran on a copy of this flow says it did (review 8145994092): the
        hands it adds are dealt again here, from where this flow stands, with no permit asked - they were given to
        that call - and must come out as it says, hand and talk. What it settled is taken as it says: the books
        were written by that call, and the evidence is held to them later. The code of what differs, or None."""
        try:
            if [type(n) for n in permits] != [int] * len(permits):
                return "receipt_differs"
            alike = self._alike
            # The rows a receipt brings its hands, talks and permits in are made the rows held here, as they always
            # were - and nothing inside them is.
            # ... which they must first be (review 8170583897): a dictionary made a list is its keys, and what it
            # held is gone before it is looked at.
            if any(type(row) not in (list, tuple) for row in (hands, talks, permits, *(talks if type(talks) in (list, tuple) else ()))):
                return "receipt_differs"
            hands, talks, permits = list(hands), [tuple(talk) for talk in talks], list(permits)
            if alike((self.state, list(self._permits), busted, hands, talks, result),
                     (state, permits, self._busted, self._hands, self._talks, self.result)):
                # This flow is the one that was stepped. What it settled in this call is held to its hands all the
                # same (review 8147712514): the call that settled a table wrongly is the last, on either path.
                if state == "settled" and not self._held:
                    self._bears_out(result)
                    self._held = True
                return None
            had = len(self._hands)
            # Review 8147002392: the permits are whole numbers 1..n, one a hand - True is not 1 here; and what was
            # confirmed before is there again whole, hands and talks alike.
            if [type(n) for n in permits] != [int] * len(hands) or list(permits) != list(range(1, len(hands) + 1)):
                return "receipt_differs"
            # ... and to the letter (review 8169517874): a hand that equals the hand dealt here and is not it - its
            # number True for 1 - is no hand of this table's, before this call or in it.
            if self.state != "open" or len(hands) < had or len(talks) != len(hands) or not alike(hands[:had], self._hands) \
                    or not alike(talks[:had], self._talks):
                return "receipt_differs"
            for number in range(had, len(hands)):
                if self._next(lambda: True) is not None or not alike(self._hands[-1], hands[number]) \
                        or not alike(tuple(self._talks[-1]), talks[number]):
                    return "receipt_differs"
            if not alike(list(self._permits), permits):
                return "receipt_differs"
            if busted is not None and (type(busted) is not int or busted != len(self._hands) or self._next(lambda: False) != "busted"):
                return "receipt_differs"
            whole = busted is not None or len(self._hands) == len(self._seeds)
            if state == "settled" and whole and result is not None:
                self._bears_out(result)
                # The hands this flow has just dealt again are the hands in the store, hand for hand (review
                # 8158505423): the call that settled read them back before it answered, and another lawful hand
                # of the same amounts put in their place since is found by no sum. Read here, by the one that
                # takes the answer; a store that cannot be read so is not taken either.
                plan, store = self._books[0], self._books[1]
                if dataclasses.is_dataclass(plan) and check_session(store, plan.session_id, list(self._hands)).status != MATCHED:
                    return "receipt_differs"
                self._busted, self.state, self.result, self._held = busted, "settled", copy.deepcopy(result), True
            elif state == "short" and not whole:
                self.state = "short"
            elif state != "open" or whole:
                return "receipt_differs"
            return None
        except Exception:  # noqa: BLE001
            return "receipt_differs"

    def run(self, plan, book, name, budget, **measures):
        """Run this flow as the trial `name` of `plan`, through `t0_entry.run_t0`: its record.

        This is the one way in (review 8141635027). The entry is handed the very roles the flow was made with, so
        the partitions the run is started under are the ones the streams were held against; nobody else is handed
        the step. A plan that is not this flow's run, or a name that is not its trial: FlowError, nothing begun."""
        from .t0_entry import Plan, run_t0  # the entry reads nothing of this module

        if type(plan) is not Plan or plan.run_id != self._run_id or type(name) is not str \
                or f"{plan.kind}:{name}" != self._trial_id or type(self._roles) is not Roles:
            raise FlowError("run_differs")
        fresh = self.state == "open" and not self._permits
        if fresh:
            self._entry = (plan, budget, None)
        record = run_t0(plan, book, name, budget, self._roles, self._step, **measures)
        if fresh:  # the record of the run that dealt: an entry asked again later does not put its answer in its place
            self._entry = (plan, budget, record)
        return record

    def _step(self, request, train_seeds, train_opponents, permit):
        if self.state != "open":
            if self.state == "failed":
                raise FlowError("flow_failed")
            return 0  # settled, or stopped short: no hand is dealt, so no permit is asked
        code = self._enter(request, train_seeds, train_opponents, permit)
        if code:
            self._fail(code)  # raised here, outside every handler: nothing of another's error goes with it
        granted = 0
        for _ in range(min(request, len(self._seeds) - len(self._hands))):
            try:
                code = self._next(permit)
            except Exception:  # noqa: BLE001
                code = "deal_failed"
            if code == "no_permit":
                self.state = "short"  # what was permitted and dealt stays counted; the run is never stored
                return granted
            if code == "busted":
                self._busted = len(self._hands)
                break
            if code:
                self._fail(code)
            granted += 1
        if len(self._hands) < len(self._seeds) and self._busted is None:
            return granted
        code, settled = self._close()
        if code:
            self._fail(code)
        self.state, self.result = "settled", settled
        return granted

    def _enter(self, request, train_seeds, train_opponents, permit):
        """Before the first permit, and before every later one: the code of why this call deals nothing, or None.

        This is the run and the trial the flow was made for, that run is in progress and that trial open in it; the
        whole schedule is the fixed one; the opponents handed over are the ones that sit (reviews 8138265718,
        8139590773). A flow is not carried on under another run or trial, or after its own has ended."""
        try:
            live = self._live(self._run_id, self._trial_id) is True
        except Exception:  # noqa: BLE001
            live = False
        if not live:
            return "run_not_live"
        if self._seeds is None or _fixed(train_seeds, int) != self._seeds:
            return "schedule_differs"
        sitting = self.opponents
        if sitting is None or not sitting or _fixed(train_opponents, str) is None or set(train_opponents) != set(sitting) \
                or self._named is None or set(self._named) != set(sitting):
            return "opponents_differ"
        if type(request) is not int or request < 1 or not callable(permit):
            return "bad_request"
        if len(self._hands) == len(self._seeds):
            return "run_empty"
        if self._deal is None:
            if self._hands or self._permits or _LEFT.get(self) is not None:
                return "inputs_changed"  # a table that has begun and has no referee is not begun again (review 8195055113)
            return self._start()
        return None

    def _close(self):
        """The whole run, settled and read again: (None, its figures), or (the code of what failed, None)."""
        at, hands = self._at, tuple(self._hands)
        # Before anything is written: one permit a hand, in order, whole numbers, by the flow's own record (review 8138646088).
        if [type(n) for n in self._permits] != [int] * len(hands) or self._permits != list(range(1, len(hands) + 1)):
            return "permits_differ", None
        dealt = RebuyDealt(COMPLETE, COMPLETE, None, None, hands, tuple(at["rebuys"]), tuple(at["bank"]), tuple(at["stacks"]), at["rake"])
        books = self._books
        # Whoever holds this table to where it writes is asked now, at the writing itself (review 8190219840): the
        # permit is given and the hand dealt, and what the table holds may have been changed since. It answers with
        # its own fixed plan, store, ledger and interface, and those are written by - or the table writes nothing.
        left = _LEFT.get(self)
        if left is None or left[1] != _exact(self._seeds):
            return "inputs_changed", None  # the hands were not dealt from the schedule the table began with
        bound = getattr(self, "_bound", None)
        if bound is not None:
            try:
                books = bound(self)
            except Exception:  # noqa: BLE001 - what cannot be asked is not known to hold
                books = None
            if type(books) is not tuple or len(books) != 4:
                return "inputs_changed", None
        plan, store, ledger, api = books
        if self._busted is not None and dataclasses.is_dataclass(plan):
            plan = dataclasses.replace(plan, planned_hands=len(hands))  # the session is the hands the seat had: all of them
        try:
            # The batch path's own settling and reading back, and no other (review 8142318106): what is called
            # settled was written and found again by them, not by something handed in that says so.
            settled = settle_run(dealt, plan, self._run[1], store, ledger, api)  # plays the run again, hand by hand, on its own
            if settled.ok is not True:
                return "settle_failed", None
            if check_session(store, plan.session_id, list(hands)).status != MATCHED:
                return "reread_failed", None
        except Exception:  # noqa: BLE001 - whatever it is, a FlowError of another's making too: its text is not passed on
            return "flow_failed", None
        return None, settled
