"""CASH-03A, second part: what each seat was shown and answered, and the hand rebuilt from it.

Issue #1, comment 8142605557. NOT RELEASED: fixed small fixtures, offline.

A full flow keeps, for every hand it deals, the talk of that hand: each view
a seat was handed and the answer it gave, in order. `rebuild` takes a hand
that was checked (`referee_deal._one_hand`) and its talk and plays the hand
again on the engine alone - no agent, no stream, no referee of the flow:

  * the deck comes from the hand's own seed, stacks, button and rules;
  * at every turn the view the engine gives the seat to act must be, to the
    byte, the view that was recorded - so a view with another seat's cards,
    a seed, or anything else the seat may not see is not a view of this hand;
  * the answer recorded is read as the referee reads one, and played;
  * the hand must end with the talk, and its history, stacks, rake and net
    must be the checked record's.

What comes out is seat by seat: the net after rake, the raises and the
chances to raise, and a digest of the seat's own decisions. A talk with one
answer changed, one hand left out, or another hand's talk is refused - also
when the totals still add up.
"""

import json
import sqlite3
from dataclasses import dataclass, is_dataclass
from fractions import Fraction

from agents.seat_policy import SeatAgent
from agents.seat_table import VIEW_KEYS, PolicyReferee, read_reply, view_of
from database.referee_rebuy_ledger import Settled
from database.referee_record import audit_record
from engine.game_engine import Hand

from .candidate_update import digest
from .cash_sources import fresh_mark


class BadEvidence(Exception):
    """The talk is not this hand's; `code` says why."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Rebuilt:
    hand_no: int
    net: tuple[int, ...]  # after rake, seat by seat: closing stack less opening stack
    rake: int
    raises: tuple[int, ...]
    raise_opportunities: tuple[int, ...]
    decisions: tuple[str, ...]  # seat by seat: `candidate_update.digest` of its [view, answer] pairs, in order
    decided: tuple[int, ...] = ()  # seat by seat: how many decisions that is


def rebuild(hand, talk) -> Rebuilt:
    try:
        stacks, report = list(hand["stacks"]), hand["report"]
        engine = Hand(list(stacks), hand["button"], hand["seed"], hand["rules"])
        seats = range(len(stacks))
    except Exception:  # noqa: BLE001 - a hand that cannot be set up is no hand
        raise BadEvidence("bad_hand") from None
    if type(talk) not in (tuple, list) or any(type(row) not in (tuple, list) or len(row) != 2 for row in talk):
        raise BadEvidence("bad_talk")
    if type(hand.get("hand_no")) is not int:  # a whole number: True is not hand 1
        raise BadEvidence("bad_hand")
    try:  # the record itself, whole, by the check that passed it when it was dealt: it may have been stored and read again since
        whole = audit_record(hand["table"], hand["hand_no"], list(stacks), hand["button"], hand["rules"], hand["seed"], report).ok
    except Exception:  # noqa: BLE001
        whole = False
    if not whole:
        raise BadEvidence("record_differs")
    could, did, said = [0 for _ in seats], [0 for _ in seats], [[] for _ in seats]
    for asked, answer in talk:
        seat = engine.actor
        if seat is None:
            raise BadEvidence("talk_too_long")
        view = view_of(engine, seat)
        if tuple(view) != VIEW_KEYS or type(asked) is not str or asked != json.dumps(view, separators=(",", ":")):
            raise BadEvidence("view_differs")
        try:
            action, target = read_reply(answer, seat, len(engine.history))
            could[seat] += engine.legal().minimum is not None
            if action == "raise_to":
                engine.act(seat, "raise_to", target)
                did[seat] += 1
            else:
                engine.act(seat, action)
        except Exception:  # noqa: BLE001 - whatever the reading or the engine raised, its text is not passed on
            raise BadEvidence("answer_refused") from None
        said[seat].append([asked, answer])
    if engine.actor is not None:
        raise BadEvidence("talk_too_short")
    net = tuple(after - before for after, before in zip(engine.stacks, stacks, strict=True))
    try:
        same = (tuple(engine.history) == tuple(report["history"]) and tuple(engine.stacks) == tuple(report["stacks"])
                and engine.rake == report["rake"] and net == tuple(report["net"]) and tuple(did) == tuple(report["raises"])
                and tuple(could) == tuple(report["raise_opportunities"]))
    except Exception:  # noqa: BLE001
        same = False
    if not same:
        raise BadEvidence("record_differs")
    return Rebuilt(hand["hand_no"], net, engine.rake, tuple(did), tuple(could), tuple(digest(one) for one in said), tuple(len(one) for one in said))


def rebuild_run(hands, talks) -> tuple:
    """Every hand of a run rebuilt, in order: one talk a hand, numbered 1, 2, 3 ... - or BadEvidence."""
    if type(hands) not in (tuple, list) or type(talks) not in (tuple, list) or len(hands) != len(talks) or not hands:
        raise BadEvidence("hands_and_talks_differ")
    found = tuple(rebuild(hand, talk) for hand, talk in zip(hands, talks, strict=True))
    if [one.hand_no for one in found] != list(range(1, len(found) + 1)):
        raise BadEvidence("hands_not_in_order")
    return found


def totals(rebuilt) -> dict:
    """Seat by seat over the run: net after rake, raises, chances; and the rake."""
    seats = range(len(rebuilt[0].net))
    return {"net": tuple(sum(one.net[seat] for one in rebuilt) for seat in seats),
            "raises": tuple(sum(one.raises[seat] for one in rebuilt) for seat in seats),
            "raise_opportunities": tuple(sum(one.raise_opportunities[seat] for one in rebuilt) for seat in seats),
            "rake": sum(one.rake for one in rebuilt)}


BUILT_KEYS = ("run_id", "trial_id", "table", "funding", "button", "rules", "seeds", "lineup", "streams", "hero", "plan", "marks")


def _same_run(expected, built):
    """Whether what the flow built its table and its settling with is, item by item, what was planned."""
    if type(built) is not dict or tuple(built) != BUILT_KEYS or any(key not in expected for key in BUILT_KEYS[:-1]):
        return False
    for key in BUILT_KEYS:
        planned, was = expected["streams" if key == "marks" else key], built[key]
        if key == "marks":  # the state each seated agent's stream was in before its first draw is the planned stream's
            planned = tuple(fresh_mark(stream) for stream in planned)
        elif key == "lineup":
            planned = tuple(seat.id for seat in planned)
        elif key in ("funding", "seeds", "streams"):
            planned = tuple(tuple(x) if type(x) in (list, tuple) else x for x in planned)
            if any(type(x) is not int for x in (planned if key != "funding" else [n for pair in planned for n in pair])):
                return False
        if type(planned) is not type(was) or planned != was:
            return False
    return True


def run_evidence(expected, hands, talks, settled, built) -> tuple:
    """The evidence of one whole run, held against what was fixed before it and what was settled: (rebuilt, totals).

    `rebuild_run` alone takes any hands and talks that agree with each other - the first hand of two, or another
    run's hands with their own talks (review 8143245395). Here the run is the one that was planned and settled:

      expected   {"table", "funding", "button", "rules", "seeds", "lineup", "streams"} as fixed before the first
                 permit: the deal of every hand in order, a snapshot and a stream for every seat
      settled    the batch path's answer for this run: ok, a score for every seat, the rake

    Every hand is there, numbered 1..n in whole numbers, dealt from its own seed at this table under these rules;
    every opening stack is what the hands before and the buy-ins make it; the talk is, to the byte, what new agents
    of the fixed snapshots on the fixed streams say when the hands are played again in order - so each seat's
    stream was the one fixed; and seat by seat the nets rebuilt are the nets settled, and the rake the rake.
    `built` is what the flow itself noted when it made its table, before its first permit: the run and trial, the
    funding, the plan it settles under, the hero's seat, the streams - and, read from the agents it seated, the
    snapshot each holds and the state its stream was in before the first draw (`marks`). It must be the
    plan, item for item (review 8143441762): hands and nets cannot show that - a bankroll of 20000 for 500000
    plays the same two hands, another player's account takes the same net, the stream 8 draws like 101 here, and
    a parent and its trial version may answer alike. The same cards and the same actions are not the same run.

    Anything else: BadEvidence, and nothing to build an update or a score on."""
    try:
        seeds, funding = tuple(expected["seeds"]), tuple(expected["funding"])
        lineup, streams = tuple(expected["lineup"]), tuple(expected["streams"])
        table, button, rules = expected["table"], expected["button"], expected["rules"]
        scores, rake = tuple(score.net_cents for score in settled.scores), settled.rake_cents
        ok = settled.ok is True
    except Exception:  # noqa: BLE001
        raise BadEvidence("bad_expectation") from None
    if not ok or not seeds or not len(lineup) == len(streams) == len(funding) == len(scores):
        raise BadEvidence("bad_expectation")
    try:
        same = _same_run(expected, built)
    except Exception:  # noqa: BLE001
        same = False
    if not same:
        raise BadEvidence("run_differs")
    # CASH-03C: with `hero_may_bust` in the plan a run may be shorter than its seeds - and is held, below, to have
    # ended exactly where its tested seat had nothing on the table and less than a buy-in off it.
    may_bust = type(expected) is dict and expected.get("hero_may_bust") is True
    if type(hands) not in (tuple, list) or type(talks) not in (tuple, list) or len(hands) != len(talks) or not hands \
            or len(hands) > len(seeds) or (len(hands) < len(seeds) and not may_bust):
        raise BadEvidence("run_not_whole")
    seeds = seeds[:len(hands)]
    rebuilt = rebuild_run(hands, talks)
    try:
        referee = PolicyReferee([SeatAgent(frozen, stream) for frozen, stream in zip(lineup, streams, strict=True)])
        stacks, bank = [pair[1] for pair in funding], [pair[0] - pair[1] for pair in funding]
        bought = []  # for every hand, the seats that bought in again for it: read from the chips, hand by hand
        for number, (hand, talk, seed) in enumerate(zip(hands, talks, seeds, strict=True), 1):
            again = [seat for seat, chips in enumerate(stacks) if chips == 0] if number > 1 else []
            for seat in again:
                if bank[seat] < funding[seat][1]:
                    raise BadEvidence("hand_not_the_planned_one")  # a hand dealt on a buy-in that could not be paid
                bank[seat], stacks[seat] = bank[seat] - funding[seat][1], funding[seat][1]
            bought.append(frozenset(again))
            if type(hand["seed"]) is not int or (hand["table"], hand["hand_no"], hand["seed"], hand["rules"], hand["button"]) != (
                    table, number, seed, rules, (button + number - 1) % len(funding)) or list(hand["stacks"]) != stacks:
                raise BadEvidence("hand_not_the_planned_one")
            report = referee(number, list(stacks), hand["button"], rules=rules, deal_seed=seed)
            if [tuple(row) for row in talk] != [tuple(row) for row in referee.talk]:
                raise BadEvidence("stream_differs")
            stacks = list(report["stacks"])
        if len(hands) < len(expected["seeds"]):
            hero = expected["hero"]
            broke = [seat for seat, chips in enumerate(stacks) if chips == 0 and bank[seat] < funding[seat][1]]
            if type(hero) is not int or broke != [hero]:
                raise BadEvidence("run_not_whole")  # cut short, and not by the tested seat running out - or not by it alone
    except BadEvidence:
        raise
    except Exception:  # noqa: BLE001
        raise BadEvidence("hand_not_the_planned_one") from None
    found = totals(rebuilt)
    if found["net"] != scores or found["rake"] != rake:
        raise BadEvidence("settled_differs")
    # Whose figures the settlement's are (review 8143915667): the same net is another result on another bankroll
    # or in another account. Seat by seat the answer names the planned seat and account, starts at the planned
    # bankroll and stands, after every hand, where the hands rebuilt here put it - at the sequence number the
    # seat's own events give that hand (review 8144974326, #20's rule): 0 opens, 1 is the first buy-in, hand 1 is
    # at the plan's first sequence, and every later buy-in of the seat takes a number of its own before its hand.
    # A seat that bought in again for hand 2 has its hands at 2 and 4; its neighbour, who did not, at 2 and 3.
    try:
        accounts, first = tuple(tuple(pair) for pair in expected["plan"].seats), expected["plan"].first_hand_seq
        if type(first) is not int or len(accounts) != len(funding):
            raise BadEvidence("settled_differs")
        for seat, score in enumerate(settled.scores):
            path, stands, at = [(0, funding[seat][0])], funding[seat][0], first
            for one, again in zip(rebuilt, bought, strict=True):
                at += seat in again
                stands += one.net[seat]
                path.append((at, stands))
                at += 1
            if type(score.seat) is not int or (score.seat, score.trajectory_id) != accounts[seat] or accounts[seat][0] != seat \
                    or tuple(tuple(step) for step in score.equity_cents) != tuple(path) \
                    or any(type(x) is not int for step in score.equity_cents for x in step):
                raise BadEvidence("settled_differs")
            # What is reckoned from those figures is reckoned again (review 8155082574): the score over the hands
            # the session was planned for - all the seat had, when the run ended on the tested seat's last chip -
            # and the deepest fall from the highest equity, both exact. Under a plan of the ledger's own kind.
            plan = expected["plan"]
            if is_dataclass(plan) and not isinstance(plan, type):
                planned = plan.planned_hands if len(hands) == len(expected["seeds"]) else len(hands)
                peak, fall = 0, Fraction(0)
                for _, stands in path:
                    peak = max(peak, stands)
                    fall = max(fall, Fraction(peak - stands, peak))
                wanted = (Fraction((stands - funding[seat][0]) * 100, dict(plan.rules)["bb"] * planned), fall)
                if (type(score.bb_per_100_planned), type(score.max_drawdown)) != (Fraction, Fraction) \
                        or (score.bb_per_100_planned, score.max_drawdown) != wanted or type(score.net_cents) is not int:
                    raise BadEvidence("settled_differs")
        # The answer itself is the whole one: complete, at no place, at no hand - and its counts are counts. Under a
        # plan of the ledger's own kind it is the batch path's own record and nothing else (review 8156346681):
        # the plan held here decides what an answer is held to, not the type the answer came in.
        real = is_dataclass(expected["plan"]) and not isinstance(expected["plan"], type)
        if real and type(settled) is not Settled:
            raise BadEvidence("settled_differs")
        if type(settled) is Settled and ((settled.ok, settled.code, settled.path, settled.hand_no) != (True, "complete", "", None) or any(
                type(n) is not int or n < 0 for n in (settled.stored, settled.booked)) or settled.stored > len(hands)):
            raise BadEvidence("settled_differs")
        if getattr(settled, "code", "complete") != "complete":
            raise BadEvidence("settled_differs")  # whatever it is made of: an answer that names a failure is none
    except BadEvidence:
        raise
    except Exception:  # noqa: BLE001
        raise BadEvidence("settled_differs") from None
    return rebuilt, found


def entry_error(record, rows, run_id, trial_id, hands):
    """Why the entry's own end of the run does not allow its evidence to be used, or None (review 8143441762).

    `record` is what `flow.run` returned, `rows` the book's trial rows. The run is this one; it ended whole - completed,
    or stopped at its limit of hands and at nothing else; it is not over its budget or its share; the book is not
    halted; every hand was done; and the book's own row says the same. A run that settled and then went over is
    kept for the accounts, and builds nothing."""
    try:
        outcome = record.outcome
        if record.plan.run_id != run_id or record.trial_id != trial_id:
            return "another_run"
        if outcome.status != "completed" and (outcome.status, outcome.code) != ("stopped", "hand_limit"):
            return "run_not_whole"
        if record.over is not False or record.halted is not False:
            return "run_over_or_halted"
        if type(outcome.hands) is not int or outcome.hands != hands:
            return "hands_differ"
        mine = [row for row in rows if row[0] == trial_id]
        if len(mine) != 1 or tuple(mine[0][1:3]) != (outcome.status, outcome.code) or mine[0][5] != hands or mine[0][6] != outcome.cpu_ms:
            return "book_differs"
    except Exception:  # noqa: BLE001
        return "bad_record"
    return None


def book_error(record, plan, trial_id, hands, budget):
    """Why the book this run was registered in does not bear its record out, or None (reviews 8143915667, 8144437254).

    `record` is the entry's own answer to the run, `plan` the entry plan and `budget` the budget it ran under. The
    record is of that plan - task, version, inputs, book and all. The book at the plan's path is read here by a
    connection of its own, everything in one read transaction, and must hold, without a contradiction:

      - this run's registration as that plan, ended as the record says;
      - the first-trial mark, whole and under its own name, of this run when the plan is a first one - the one
        mark of the book - and none of this run or trial otherwise (review 8144699584: the entry reads the
        mark by its name, and a mark under another name is a book the next entry calls inconsistent);
      - the trial's row as `entry_error` wants it, opened under this budget less the reserve, not unconfirmed;
      - the whole-run account in one of its two lawful states: ended, held as settled, with the reading it left
        and its budget beside it - or, once a later run has taken it over, cleared, no longer held, with nothing
        left beside it. In both: not over, and the trial's time and the run's time outside it within the budget
        (a hand-over adds what was spent in between, and may find the run over). The readings are read as the
        entry reads them - every row of them, by the entry's own rules: a reading it cannot use is a book it
        stops on. Before a hand-over the time outside the trial is the record's own, to the millisecond; after
        one it is no less;
      - no note standing.

    A record of another book's run of the same name is not this book's."""
    from .t0_entry import RESERVE_SECONDS, Plan, Record, _left, _runs, _tails
    from .trial_guard import FIRST_TRIAL, REFUSED, Budget, TrialBook

    if type(record) is not Record or type(plan) is not Plan or record.plan != plan or type(trial_id) is not str \
            or type(budget) is not Budget:
        return "another_run"
    try:
        db = sqlite3.connect(f"file:{plan.book_path}?mode=ro", uri=True, isolation_level=None)
        try:
            db.execute("BEGIN")
            runs = db.execute("SELECT * FROM run WHERE run_id = ?", (plan.run_id,)).fetchall()
            every_run = _runs(db)
            tails = db.execute("SELECT ms, over, held FROM tail WHERE run_id = ?", (plan.run_id,)).fetchall()
            every_tail, every_left = _tails(db), _left(db)  # as the entry reads them: all of them, or nothing
            history = TrialBook._history(None, db)  # every trial and mark, as the book's own reader takes them - or None
            trials, marks = history if history is not None else ([], [])
            open_still = db.execute("SELECT count(*) FROM unconfirmed").fetchall()
            odd = db.execute("SELECT count(*) FROM anomaly").fetchall()
            db.execute("COMMIT")
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        return "book_differs"
    if history is None or every_run is None:
        return "book_differs"
    if code := entry_error(record, trials, plan.run_id, trial_id, hands):
        return code
    # The runs and the trials tell one story, as the entry wants them to before it starts anything (review
    # 8145483454; `t0_entry._contradiction`, without its demand that nothing be waiting to be taken over): every
    # run that was not refused has exactly one trial, booked as the run ended - state, reason, hands and cost; a
    # refused run has none; no trial is without its run or of two; and the marks are the first runs', whole. A
    # trial's row copied under another name is a charge nobody ran - and a book the next entry stops on.
    by_name, owned, firsts = {row[0]: row for row in trials}, set(), []
    for run in every_run:
        try:
            told = json.loads(run[9])
        except ValueError:
            return "book_differs"  # also a run still pending: nothing is borne out while another run is open
        if type(told) is not list or len(told) != 5 or run[7] in owned or run[7].split(":", 1)[0] != run[3] or run[4] not in (0, 1):
            return "book_differs"
        owned.add(run[7])
        row = by_name.get(run[7])
        if told[0] == REFUSED:
            if row is not None or told[2:] != [0, 0, 0]:
                return "book_differs"
            continue
        if row is None or [row[1], row[2], row[6], row[5]] != [told[0], told[1], told[3], told[4]]:
            return "book_differs"
        if type(told[2]) is not int or not 0 <= told[2] <= row[5] or (told[1] == "hand_limit" and told[2] != row[4]):
            return "book_differs"
        if run[4]:
            firsts.append((FIRST_TRIAL, run[7], run[1], run[2], run[0]))
    if set(by_name) - owned or len(firsts) > 1 or [tuple(mark) for mark in marks] != firsts:
        return "book_differs"
    outcome, limit = record.outcome, budget.cpu_seconds * 1000
    registered = (plan.run_id, plan.task, plan.version, plan.kind, int(plan.first), json.dumps(plan.depends_on), json.dumps(plan.inputs),
                  trial_id)
    ended = json.dumps([outcome.status, outcome.code, outcome.hands, outcome.cpu_ms, hands])
    if len(runs) != 1 or tuple(runs[0][:8]) != registered or runs[0][9] != ended:
        return "book_differs"
    if plan.first:
        if marks != [(FIRST_TRIAL, trial_id, plan.task, plan.version, plan.run_id)]:
            return "book_differs"
    elif len(marks) > 1 or any(plan.run_id in (mark[4],) or trial_id in (mark[1],) or mark[0] != FIRST_TRIAL for mark in marks):
        return "book_differs"
    own = [row for row in trials if row[0] == trial_id]
    if len(own) != 1 or tuple(own[0][3:5]) != (budget.cpu_seconds - RESERVE_SECONDS, budget.hands):
        return "book_differs"
    if open_still != [(0,)] or odd != [(0,)] or len(tails) != 1 or any(type(x) is not int for x in tails[0]):
        return "run_not_cleared"
    if every_run is None or every_tail is None or every_left is None or plan.run_id not in every_tail:
        return "run_not_cleared"  # a run, a tail or a reading the entry itself could not use
    # The tables together, as the entry holds them together when it starts a run (review 8144974326): a tail for
    # every run and for nothing else; a reading left beside exactly the runs that ended and are held as settled -
    # of which there is at most one. A row of a run that is not there is a book the next entry stops on.
    waiting = {run[0] for run in every_run if run[8] == "ended" and every_tail.get(run[0], (0, 0))[1] == 2}
    if set(every_tail) != {run[0] for run in every_run} or set(every_left) != waiting or len(waiting) > 1:
        return "run_not_cleared"
    outside, over, held = tails[0]
    mine, booked = every_left.get(plan.run_id), record.outside_ms
    if type(booked) is not int or booked < 0:
        return "run_not_cleared"
    if (runs[0][8], held) == ("ended", 2):  # before a hand-over: the reading it left and its budget beside it
        lawful = mine is not None and mine[1] == limit and outside == booked
    else:  # after one: cleared, nothing beside it, and no less spent than the record says
        lawful = (runs[0][8], held) == ("cleared", 0) and mine is None and outside >= booked
    if not lawful or over != 0 or outcome.cpu_ms + outside > limit:
        return "run_not_cleared"
    return None
