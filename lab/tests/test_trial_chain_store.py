"""CASH-05C: the first small trial of `hand-8 / hand-28`, whole, on the files of the cash-game chain.

Issue #1, plan 8162722153 (3). One fixed case that goes through #59's trial, #61's handing over, #62's account of
what was used and the taking up again of 05B together: four scenario tables and ninety evaluation tables, a
temporary store and ledger each - ninety-four pairs - under the one frozen manifest, called here or handed, call by
call, to workers of a made-up host that open the books anew by path.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not part of this branch; without them this
module is skipped. Temporary files, virtual cents, made-up microseconds; no process is started, no speed measured.
"""

import sqlite3
from dataclasses import replace

import pytest

pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")
FeedPlan = pytest.importorskip("database.cash_feed", reason="database/cash_feed.py of #20 is not in this branch").FeedPlan

from training.candidate_update import load_update
from training.cash_scenarios import ScenarioRun
from training.cash_trial import first_trial, simulated_first_trial
from training.cgroup_system import CgroupSystem
from training.chunk_handover import Handing
from training.evaluation_run import EvaluationRun, tables
from training.group_supervisor import GroupSupervisor
from training.ledger_audit import ON_RECORD, Earlier
from training.t0_entry import run_in_progress
from training.trial_guard import Budget, Outcome, Roles, TrialBook

from .test_cash_trial import (
    BETTER,
    LINED,
    PRESSURE,
    ROOT,
    SHA,
    TASK,
    TRAINER,
    TRIAL,
    Made,
    locked,
)
from .test_cgroup_system import ROOT as GROUP_ROOT
from .test_cgroup_system import S
from .test_chunk_handover import Working
from .test_chunk_handover_store import files_of, units_in
from .test_referee_ledger_store import RULES as FEED_RULES
from .test_referee_record import RULES
from .test_referee_submit_store import opened, rows

TRAINED, EVALUATED = 4, 90  # tables: two scenarios an arm, and the evaluation's ninety


class Stored(Made):
    """#59's trial as its caller fixed it, every table on a store and a ledger of its own."""

    def __init__(self, tmp_path, journal="DELETE", **more):
        feeds = lambda stand_ins: [
            FeedPlan(f"E-{n}", one["table"], len(one["seeds"]), FEED_RULES, tuple((seat, f"E-{n}-P{seat}") for seat in range(6)), 2)
            for n, one in enumerate(tables(*locked(TRIAL), RULES, stand_ins))]
        super().__init__(tmp_path, sessions=feeds, **more)
        self.files = files_of(tmp_path, journal, TRAINED + EVALUATED)
        self.books = [(opened(src), cl.CashLedger(dst)) for src, dst in self.files]
        self.scenarios = [replace(one, plan=FeedPlan(f"S-{one.label}-{one.arm}", one.table, 1, FEED_RULES, one.plan.seats, 2))
                          for one in self.scenarios]
        db = sqlite3.connect(self.path)
        db.execute(f"PRAGMA journal_mode = {journal}")
        db.close()
        live = lambda run_id, trial_id: run_in_progress(self.path, run_id, trial_id)
        self.training = ScenarioRun(ROOT, self.scenarios, Roles(self.train_seeds, self.deals, (TRAINER.id,), LINED),
                                    self.manifest["groups"], self.books[:TRAINED], cl, run_id="run-t", trial_id="cash:a", live=live,
                                    evaluation_hands=2)
        self.evaluations = {end: EvaluationRun(*self.locked[end], RULES, self.plans, Roles(self.deals, self.train_seeds, LINED, (TRAINER.id,)),
                                               self.books[TRAINED:], cl, run_id="run-e", trial_id="cash:a-evaluation", live=live)
                            for end in ("trial", "parent")}
        self.evaluation = self.evaluations["trial"]

    def handed(self, host=None, runs=("run-t", "run-e")):
        """Every call of either run a worker of the made-up host, handed a text; the books by path."""
        self.host = host = host or Working()
        host.shown = True  # the meter counts the groups that are gone

        def chain(run_id, files):
            return Handing(GroupSupervisor(CgroupSystem(host, root=GROUP_ROOT, run_id=run_id, enabled=True), TASK, SHA, run_id),
                           self.path, files)

        self.watch = chain(runs[0], self.files[:TRAINED]), chain(runs[1], self.files[TRAINED:])
        self.own, self.others = 1.0, 0.0  # this process, and children of it that are in no group of the chain's

        def meter():
            return self.own, self.others + sum(used for folder, used in host.used.items() if not host.members[folder]) / S

        self.measures = lambda chunk: {"meter": meter, "outer_meter": meter, "clock": lambda: host.now / S, "cores": lambda: 1,
                                       "chunk": chunk}
        return self

    def run(self, chunk=(4, 7), **change):
        book = TrialBook(self.path)
        asked = {
            "training": self.training, "expected": {"root": ROOT, "groups": self.manifest["groups"], "scenarios": self.scenarios,
                                                    "evaluation_hands": 2},
            "parent": PRESSURE, "parameter": "open_bps", "value": 5000, "evaluation_plan": self.evaluation_plan,
            "evaluation": self.evaluations, "evaluation_expected": self.wanted(),
            "evaluation_budget": Budget(60, 180), "training_supervisor": self.watch[0], "evaluation_supervisor": self.watch[1],
            "measures": self.measures(chunk[0]), "evaluating": self.measures(chunk[1]), **self.change, **change}
        if "listed" not in asked:
            asked["evaluation_plan"], asked["listed"] = self.listed(asked)
        # CASH-06C: records a test hands in are a fixture's, and go in by the entry for fixtures, whose answers say so.
        fixture = any(type(asked.get(key)) is dict and "history" in asked[key] for key in ("measures", "evaluating"))
        entry = simulated_first_trial if fixture else first_trial
        try:
            found = entry(self.plan, book, "a", **asked)
            assert found.made_up is fixture
            return found, book.trials()
        finally:
            book.close()

    def close(self):
        for store, ledger in self.books:
            store.close()
            ledger.close()

    def booked(self):
        """What the ninety-four pairs hold: hand rows and ledger entries, table by table."""
        return [(rows(src)["hands"], units_in(dst)) for src, dst in self.files]


def given(host, run_id):
    return sum(channel.answers.count(True) for channel in host.channels if f"/{run_id}-" in channel.path)


def whole(tmp_path, name, chunk, journal="DELETE", handed=True):
    (tmp_path / name).mkdir()
    made = Stored(tmp_path / name, journal)
    if handed:
        made.handed()
    try:
        found, trials = made.run(chunk=chunk)
        return made, found, trials, made.booked()
    finally:
        made.close()


def test_the_trial_of_hand_8_and_hand_28_on_ninety_four_pairs_is_one_trial_called_here_or_handed_over_in_either_chunking(tmp_path):
    """Plan 8162722153 (3): the direct path, and the chain in chunks (4, 7) under DELETE and (4, 180) under WAL - four
    permits and a hundred and eighty, the same nets, the same frozen snapshot, the same report, table by table the
    same books."""
    assert BETTER == ("hand-8", "hand-28")
    here = whole(tmp_path, "here", (4, 7), handed=False)
    ways = {"sevens": whole(tmp_path, "sevens", (4, 7)), "at once": whole(tmp_path, "at once", (4, 180), journal="WAL")}
    _, found, trials, booked = here
    update = load_update(found.update_text)
    assert found.valid is True and (update.parent_net, update.trial_net) == (3160, 14613) and found.kept is True
    assert found.candidate == TRIAL.id and found.report["verdict"] == "insufficient_evidence"
    assert [row[5] for row in trials] == [4, 180] and [len(hands) for hands, _ in booked] == [1] * 4 + [2] * 90
    for name, (made, handed, rows_, books) in ways.items():
        assert handed.valid is True, name
        assert (handed.update_text, handed.candidate, handed.kept, handed.report) == (found.update_text, found.candidate, found.kept, found.report)
        assert books == booked and [row[:6] for row in rows_] == [row[:6] for row in trials]
        assert (given(made.host, "run-t"), given(made.host, "run-e")) == (4, 180)
        assert made.training.permits == (1, 2, 3, 4) and len(made.evaluation.permits) == 180


# ------------------------------------------------------------------------------------------------- what was used


def figures(trials):
    return [(row[0], row[1], row[5], row[6]) for row in trials]


@pytest.mark.parametrize("another, used", [(False, 700), (True, 825)], ids=["the group's alone", "and another child's 125 ms"])
def test_the_parent_s_200_ms_and_the_group_s_500_that_the_children_s_count_shows_too_are_700_of_the_training(tmp_path, another, used):
    """#62's figures on the whole chain: four permits of 125 ms in one group that was waited for - 500, shown by the
    group's reading and by the children's count, counted once - and this process's own 200: 700. Another child of
    this process, in no group, 125 ms while the group ran: 825."""
    made = Stored(tmp_path).handed(Working(cost=S // 8))
    real = made.host.start

    def start(path, step, args):
        if not made.host.channels:  # while the training's one group runs
            made.own += 0.2
            made.others += 0.125 if another else 0
        return real(path, step, args)

    made.host.start = start
    try:
        found, trials = made.run(chunk=(4, 180))
    finally:
        made.close()
    assert found.valid is True and found.training.outcome == Outcome("stopped", "hand_limit", 4, used)
    assert figures(trials) == [("cash:a", "stopped", 4, used), ("cash:a-evaluation", "stopped", 180, 180 * 125)]
    assert (given(made.host, "run-t"), given(made.host, "run-e")) == (4, 180)


# ------------------------------------------------------------------------------------------------- what stops it


def group_that_does_not_go(host, at):
    def back(event):
        if len(host.receipts) == at:  # the worker has answered, and something of its group is there still
            host.stubborn = True
            host.members[host.channels[-1].path] = 1
        return event

    host.back = back


def receipt_lost(host, at):
    host.back = lambda event: (*event[:2], None) if len(host.receipts) == at else event


STOPS = {
    # what: (how, the receipt it happens at, the reason, the trials' rows, permits, hands in the books)
    "the training's group not known to be gone": (group_that_does_not_go, 1, "training:group_not_stopped",
                                                  [("cash:a", "unknown", 4, 1_799_000)], (4, 0)),
    "the evaluation's second group not known to be gone": (group_that_does_not_go, 3, "evaluation:group_not_stopped",
                                                           [("cash:a", "stopped", 4, 500), ("cash:a-evaluation", "unknown", 180, 59_000)], (4, 14)),
    "the training's receipt lost after its hands were written": (receipt_lost, 1, "training:step_failed", [("cash:a", "failed", 4, 500)], (4, 0)),
    "the evaluation's second receipt lost after its hands were written": (receipt_lost, 3, "evaluation:step_failed",
                                                                          [("cash:a", "stopped", 4, 500), ("cash:a-evaluation", "failed", 14, 1750)], (4, 14)),
}


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("what", sorted(STOPS))
def test_a_group_whose_end_is_not_known_or_a_receipt_lost_stops_the_trial_and_no_other_name_takes_the_first_start(tmp_path, journal, what):
    """Plan 8162722153 (3). What was used is kept - a group not known to be gone is charged all its run could still
    have used - the hands written stay written, there is no report; and neither the same run ids nor others are
    given a permit afterwards: the first start is taken."""
    how, at, reason, rows_, (trained, evaluated) = STOPS[what]
    made = Stored(tmp_path, journal).handed(Working(cost=S // 8))
    how(made.host, at)
    try:
        found, trials = made.run(chunk=(4, 7))
        booked = made.booked()
    finally:
        made.close()
    assert (found.valid, found.reason, found.report, found.update_text if at == 1 else None) == (False, reason, None, None)
    assert figures(trials) == rows_ and (given(made.host, "run-t"), given(made.host, "run-e")) == (trained, evaluated)
    assert [len(hands) for hands, _ in booked] == [1] * 4 + [2] * (evaluated // 2) + [0] * (90 - evaluated // 2)
    for runs, refused in ((("run-t", "run-e"), "training:run_started_before"), (("run-t2", "run-e2"), "training:trial_exists")):
        again = Stored(tmp_path, journal)
        if runs[0] != "run-t":
            again.renamed(*runs)
        again.handed(Working(cost=S // 8), runs)
        try:
            once_more, rows_again = again.run(chunk=(4, 7))
            assert (once_more.valid, once_more.reason, once_more.report) == (False, refused, None)
            assert again.host.channels == [] and figures(rows_again) == rows_ and again.booked() == booked
        finally:
            again.close()


def test_a_use_of_the_cash_share_that_is_not_known_whole_starts_nothing(tmp_path):
    """A record of the cash share whose whole use is not known: its balance is not known, and nothing is started -
    no run, no trial, no permit, no hand. (The one record on file, of 64820 ms at the least, is the speed share's:
    it is held to here as it is everywhere, and is not this share's to stop.)"""
    unknown = (Earlier("cash", "earlier", SHA, "old", 5, False),)
    made = Stored(tmp_path).handed()
    try:
        found, trials = made.run(measures={**made.measures(4), "history": unknown}, evaluating={**made.measures(7), "history": unknown})
        assert (found.valid, found.reason, found.report, trials) == (False, "training:balance_unknown", None, [])
        assert made.host.channels == [] and [len(hands) for hands, _ in made.booked()] == [0] * 94
    finally:
        made.close()
    assert ON_RECORD[0].kind == "speed" and ON_RECORD[0].cpu_ms == 64820 and ON_RECORD[0].complete is False


# ------------------------------------------------------------------------------------------------- the limits


@pytest.mark.parametrize("seconds, hands", [(450, 3), (500, 3), (600, 2)])
def test_one_core_s_1800_seconds_end_the_training_before_its_hands_do(tmp_path, seconds, hands):
    """1800 processor-seconds of one core or its hands, whichever comes first: a permit is not given when a hand as
    dear as the dearest so far would pass the limit. Short of its hands, the training is no training: no update, no
    evaluation, no report - and what it used is booked."""
    made = Stored(tmp_path).handed(Working(cost=seconds * S))
    try:
        found, trials = made.run(chunk=(4, 7))
        booked = made.booked()
    finally:
        made.close()
    assert (found.valid, found.reason, found.report) == (False, "training:hands_short", None)
    assert found.training.outcome == Outcome("stopped", "cpu_limit", hands, seconds * hands * 1000)
    assert figures(trials) == [("cash:a", "stopped", hands, seconds * hands * 1000)]
    assert (given(made.host, "run-t"), given(made.host, "run-e")) == (hands, 0)
    assert [len(rows_) for rows_, _ in booked] == [1] * hands + [0] * (94 - hands)


def test_a_schedule_of_more_hands_than_the_first_trial_may_play_starts_nothing(tmp_path, monkeypatch):
    """... or 1000 hands: the schedule is counted before anything is begun. Held here to three, for these four."""
    from training import cash_trial

    assert cash_trial.FIRST_BUDGET == Budget(1800, 1000)
    monkeypatch.setattr(cash_trial, "FIRST_BUDGET", Budget(1800, 3))
    made = Stored(tmp_path).handed()
    try:
        found, trials = made.run()
        assert (found.valid, found.reason, found.report, trials) == (False, "training:bad_schedule", None, [])
        assert made.host.channels == [] and [len(hands) for hands, _ in made.booked()] == [0] * 94
    finally:
        made.close()
