"""CASH-02D: the rehearsal, on a made-up clock, simulated supervisors, small fixtures and callbacks that do nothing.

Issue #1, comments 8132134110 and 8133506119. Nothing is trained and no number here is a result.
"""

import copy
import functools
import json
from unittest.mock import patch

import pytest

import training.first_trial_drill as drill_module
from agents.seat_policy import PRESSURE, STATION, SeatAgent
from agents.seat_table import PolicyReferee
from training.candidate_update import digest
from training.evaluation_report import opponents, sources
from training.first_trial_drill import (
    FIRST_BUDGET,
    Drill,
    drill,
    empty_training,
    training_sources,
)
from training.t0_entry import Plan
from training.trial_guard import Budget, Outcome, Roles, TrialBook

from .test_candidate_update import SEAT, TRIAL
from .test_evaluation_report import ROOT, H, manifest, runs
from .test_group_supervisor import Sim, hand, supervisor
from .test_referee_record import RULES
from .test_t0_entry import continued

pytestmark = pytest.mark.usefixtures("stand_in_calls")  # a rehearsal has no supervisor that hands out a record of any call

SHA = "c" * 40
ROLES = Roles((1, 2, 3), (ROOT, 102), ("station-a",), ("station-b",))  # training's, the evaluation's, and never the same
NETS = {"parent": (-200, 300, -100, 0), "trial": (-200, 300, -100, 1)}  # invented: the trial is one chip better
IDS = {"initial": PRESSURE.changed("open_bps", 5600).id, "incumbent": PRESSURE.id, "candidate": TRIAL.id}
PLANNED = 2  # hands of an evaluation run in this fixture: 90 runs, 180 hands


LABELS = ("hand-60", "hand-61", "hand-62", "hand-63")
SCHEDULE = [{"schedule": label, "partition": "training", "seat": SEAT, **training_sources(ROLES.train_seeds[0], label)}
            for label in LABELS]  # every deal and stream from the training's first seed, and from nothing else


def table(frozen, row):
    """One scheduled hand played at a table of its own; what the tested seat was shown and answered."""
    agents = [SeatAgent(STATION, 900 + k) for k in range(6)]
    agents[SEAT] = SeatAgent(frozen, row["stream_seed"])
    referee = PolicyReferee(agents)
    referee(int(row["deal"]) % 2**32, [20000] * 6, 5, rules=RULES, deal_seed=int(row["deal"]) % 2**32)
    return [[asked, answer] for asked, answer in referee.talk if json.loads(asked)["seat"] == SEAT]


def seat_records(schedule=None):
    """The seat's own records of the scheduled hands, in the order the permits are given: parent, trial, hand by hand."""
    return [{"partition": "training", "schedule": row["schedule"], "arm": arm, "snapshot": frozen.id, "deal": row["deal"],
             "seat": SEAT, "stream_seed": row["stream_seed"], "decisions": table(frozen, row), "net": NETS[arm][n], "checked": True}
            for n, row in enumerate(schedule or SCHEDULE) for arm, frozen in (("parent", PRESSURE), ("trial", TRIAL))]


def referee_rows(schedule=None):
    """The referee's rows of the same hands. They are made here from tables of the referee's own, played again, and from
    the fixed table of nets - not from the seat's records, which a test may spoil."""
    rows = []
    for n, row in enumerate(schedule or SCHEDULE):
        for arm, frozen in (("parent", PRESSURE), ("trial", TRIAL)):
            seen = table(frozen, row)
            rows.append({"schedule": row["schedule"], "arm": arm, "deal": row["deal"], "seat": SEAT,
                         "stream_seed": row["stream_seed"], "decisions": len(seen), "digest": digest(seen), "net": NETS[arm][n]})
    return rows


@pytest.fixture(scope="module")
def fixture():
    return seat_records(), referee_rows()


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "first.db")


def judged(candidate=-200, incumbent=-800):
    nets = {"initial": incumbent, "incumbent": incumbent, "candidate": candidate}
    return runs({arm: (lambda lineup, group, seat, net=net: [net, 0]) for arm, net in nets.items()}, planned=PLANNED, ids=IDS)


class Seen(Sim):
    """A simulated system that keeps what every group was started with."""

    def __init__(self, *scripts, **more):
        super().__init__(*scripts, **more)
        self.given = []

    def spawn(self, step, args):
        self.given.append((args[1], args[2]))
        return super().spawn(step, args)


def plans(path, run="run-1", **second):
    first = Plan("cash", "CASH-02 first small trial", SHA, run, path, first=True, enabled=True)
    return first, Plan(**{"kind": "cash", "task": first.task, "version": SHA, "run_id": run + "-evaluation", "book_path": path,
                          "enabled": True, **second})


STILL = (lambda: (0.0, 0.0), lambda: 0.0)  # this process's own meter and clock, standing still while the rehearsal checks


def rehearse(path, fixture, book, *, train=None, judge=None, name="a", run="run-1", second=None, roles=ROLES, own=STILL, **more):
    rows, checked = fixture
    first, after = plans(path, run, **(second or {}))
    train = train if train is not None else Seen(*[hand(0.25)] * 8)
    judge = judge if judge is not None else Seen(*[hand(0.01)] * 180)
    given = {"parent": PRESSURE, "parameter": "open_bps", "value": 5000, "schedule": SCHEDULE, "checked": checked,
             "partitions": {"training": rows}, "manifest": manifest(planned=PLANNED, ids=IDS), "evaluation_plan": after,
             "evaluation_budget": Budget(600, 500), "evaluation": {"run_id": after.run_id, "runs": judged()},
             "training_supervisor": supervisor(train, task=first.task, version=first.version, run_id=first.run_id),
             "evaluation_supervisor": supervisor(judge, task=after.task, version=after.version, run_id=after.run_id),
             "training": {"meter": train.meter, "clock": train.clock, "cores": lambda: 1},
             "evaluating": {"meter": judge.meter, "clock": judge.clock, "cores": lambda: 1}, **more}
    for half in ("training", "evaluating"):  # the two sims are stretches of the one meter the book is measured by
        if type(given[half]) is dict and "meter" in given[half]:
            given[half] = {**given[half], "meter": continued(path, given[half]["meter"])}
            given[half].setdefault("outer_meter", given[half]["meter"])  # the same source, asked before the entry's look
        elif isinstance(given[half], Raw) and "meter" in given[half]:
            # a meter that is to be asked by the entry only: the outer start is given apart (both runs are cash,
            # so the evaluation is charged from where the training stopped whatever this says)
            given[half] = {"outer_meter": lambda: (0.0, 0.0), **given[half]}
    if own is None:  # the test has put its own in the module's place
        return drill(first, book, name, roles, **given), train, judge
    with patch.object(drill_module, "process_meter", own[0]), patch.object(drill_module, "wall_clock", own[1]):
        return drill(first, book, name, roles, **given), train, judge


def test_the_first_trial_is_1800_seconds_of_one_core_or_1000_hands():
    assert FIRST_BUDGET == Budget(1800, 1000) and FIRST_BUDGET.cores == 1


def test_the_empty_callback_asks_before_every_hand_and_trains_none_it_was_not_allowed():
    answers = iter([True, True, False, True])
    assert empty_training(5, (), (), lambda: next(answers)) == 2 and empty_training(0, (), (), lambda: 1 / 0) == 0


def test_the_referee_s_rows_are_made_apart_from_the_seat_s_records_and_agree_with_them(fixture):
    rows, checked = fixture
    assert [(r["schedule"], r["arm"]) for r in rows] == [(c["schedule"], c["arm"]) for c in checked]
    assert all(len(r["decisions"]) == c["decisions"] and digest(r["decisions"]) == c["digest"] and r["net"] == c["net"]
               for r, c in zip(rows, checked, strict=True))
    spoiled = copy.deepcopy(rows)
    spoiled[0]["decisions"].pop()
    assert referee_rows() == checked  # whatever becomes of the seat's records


def test_a_whole_rehearsal_can_be_followed_from_the_training_to_the_report(path, fixture):
    book = TrialBook(path)
    found, train, judge = rehearse(path, fixture, book)
    assert found.valid and found.reason is None
    assert found.training.outcome == Outcome("stopped", "hand_limit", 8, 2000) and found.training.trial_id == "cash:a"
    assert found.candidate == TRIAL.id and '"kept":true' in found.update_text and PRESSURE.id in found.update_text
    assert found.evaluation.outcome == Outcome("stopped", "hand_limit", 180, 1800)
    assert found.report["versus"]["incumbent"]["bb100_planned"] == 150 and found.report["verdict"] == "insufficient_evidence"
    # eight permits for four scheduled hands by two arms; 180 for the 180 hands the evidence shows as played
    assert len(train.groups) == 8 and len(judge.groups) == 180  # and no group is started beyond them
    # training and evaluation are two runs, both cash, each with its own cost, and one first-trial mark
    assert [(row[0], row[1], row[5], row[6]) for row in book.trials()] == [("cash:a", "stopped", 8, 2000),
                                                                           ("cash:a-evaluation", "stopped", 180, 1800)]
    assert [row[:5] for row in book._db.execute("SELECT * FROM run")] == [
        ("run-1", "CASH-02 first small trial", SHA, "cash", 1), ("run-1-evaluation", "CASH-02 first small trial", SHA, "cash", 0)]
    assert len(book.started_once()) == 1 and found.evaluation.kind_left_ms == 43_200_000 - 3800
    book.close()


# ------------------------------------------------- review 8133506119, 1: permits, hands and records


NOT_DONE = {
    "no hand trained and none judged": ({"train": Seen(), "judge": Seen()}, "training:hands_short"),
    "no hand trained": ({"train": Seen()}, "training:hands_short"),
    "no hand judged": ({"judge": Seen()}, "evaluation:hands_short"),
    "the limit before the first permit": ({"train": Seen([("spend", 1801.0, 1801.0), ("ask",), ("return", 0)])}, None),
    "one hand short": ({"train": Seen(*[hand(0.25)] * 7)}, "training:hands_short"),
    "one hand short in the evaluation": ({"judge": Seen(*[hand(0.01)] * 179)}, "evaluation:hands_short"),
}


@pytest.mark.parametrize("how", list(NOT_DONE))
def test_hands_that_were_not_done_as_scheduled_update_nothing_and_score_nothing(path, fixture, how):
    more, reason = NOT_DONE[how]
    book = TrialBook(path)
    found, _, judge = rehearse(path, fixture, book, **copy.deepcopy(more))
    assert found.valid is False and found.report is None and (reason is None or found.reason == reason)
    if found.reason.startswith("training:"):
        assert found.update_text is None and found.candidate is None and judge.groups == []  # no update, and no evaluation
    if how == "the limit before the first permit":  # booked the whole schedule for safety; done: none. The booking is no count.
        assert found.reason == "training:hands_short" and found.training.outcome.hands == 0 and book.trials()[0][5] == 8
    book.close()


def _swap(rows):
    rows[0], rows[1] = rows[1], rows[0]


def _other_pair(rows):
    rows[2], rows[3] = copy.deepcopy(rows[4]), copy.deepcopy(rows[5])  # hand 62 put where hand 61 was scheduled


RECORDS = {
    "out of the order of the permits": (_swap, "snapshot:records_not_in_permit_order"),
    "hands out of the order of the schedule": (lambda rows: rows.extend([rows.pop(0), rows.pop(0)]),
                                               "snapshot:records_not_in_permit_order"),
    "a pair replaced by another hand's": (_other_pair, "snapshot:records_not_in_permit_order"),
    "a hand missing": (lambda rows: rows.pop(), "snapshot:records_not_in_permit_order"),
    "a hand too many": (lambda rows: rows.append(copy.deepcopy(rows[-1])), "snapshot:records_not_in_permit_order"),
    "a hand not finished": (lambda rows: rows[3]["decisions"].pop(), "snapshot:record_incomplete"),
    "a net that is not the referee's": (lambda rows: rows[7].update(net=10**6), "snapshot:checked_mismatch"),
    "no records": (lambda rows: rows.clear(), "snapshot:records_not_in_permit_order"),
}


@pytest.mark.parametrize("how", list(RECORDS))
def test_training_records_that_are_not_the_hands_that_were_permitted_update_nothing(path, fixture, how):
    change, reason = RECORDS[how]
    rows = copy.deepcopy(fixture[0])
    change(rows)
    book = TrialBook(path)
    found, _, judge = rehearse(path, (rows, fixture[1]), book)
    assert found.valid is False and found.reason == reason and found.update_text is None and judge.groups == []
    assert found.training.outcome.hands == 8  # the training was whole; its records were not
    book.close()


def test_an_evaluation_run_that_ran_out_early_is_counted_by_the_hands_it_played(path, fixture):
    rows = judged()
    wanted = manifest(planned=PLANNED, ids=IDS, principal=20000)
    for row in rows:
        row["principal"] = 20000
        if row["arm"] == "candidate" and row["start_seat"] == 0:
            row.update(status="busted", hands=H([-20000]))  # one hand, and nothing left for the second
    played = sum(len(row["hands"]) for row in rows)
    assert played == 180 - 5
    for groups, reason in ((played, None), (180, None), (played - 1, "evaluation:hands_short")):  # a 176th is not started
        book = TrialBook(path + str(groups))
        after = plans(path + str(groups))[1]
        found, _, _ = rehearse(path + str(groups), fixture, book, judge=Seen(*[hand(0.01)] * groups), manifest=wanted,
                               evaluation={"run_id": after.run_id, "runs": copy.deepcopy(rows)})
        assert found.reason == reason and found.valid is (reason is None)
        if found.valid:  # planned and played stay two numbers in the report
            assert found.report["arms"]["candidate"]["bust"] == 1 / 6 or found.report["arms"]["candidate"]["bust"].numerator == 1
            assert found.report["arms"]["candidate"]["bb100_planned"] != found.report["arms"]["candidate"]["bb100_played"]
        book.close()


def test_evidence_that_names_another_run_starts_nothing(path, fixture):
    book = TrialBook(path)
    found, train, _ = rehearse(path, fixture, book, evaluation={"run_id": "run-9", "runs": judged()})
    assert found == Drill(False, "evaluation:evidence_of_another_run") and train.groups == [] and book.trials() == []
    for bad in (None, [], {"runs": judged()}, {"run_id": "run-1-evaluation", "runs": judged(), "extra": 1}):
        assert rehearse(path, fixture, book, evaluation=bad)[0].valid is False
    assert rehearse(path, fixture, book, evaluation={"run_id": "run-1-evaluation", "runs": None})[0].report is None
    book.close()


# -------------------------------------------------- review 8133506119, 2: what each stage is given


def test_the_training_is_given_the_training_s_seeds_and_opponents_and_the_evaluation_only_its_own(path, fixture):
    book = TrialBook(path)
    found, train, judge = rehearse(path, fixture, book)
    assert found.valid
    assert set(train.given) == {((1, 2, 3), ("station-a",))} and len(train.given) == 8
    assert set(judge.given) == {((ROOT, 102), ("station-b",))} and len(judge.given) == 180  # none of the training's
    book.close()


@pytest.mark.parametrize("roles, reason", [
    (Roles((1, 2, ROOT), (102,), ("station-a",), ("station-b",)), "freeze:root_not_an_evaluation_seed"),
    (Roles((1, 2, 3), (101, 102), ("station-a",), ("station-b",)), "freeze:root_not_an_evaluation_seed"),
    (Roles((1, ROOT), (ROOT, 102), ("station-a",), ("station-b",)), "freeze:seeds_shared"),
    (Roles((1, 2, 3), (ROOT,), ("station-a",), ("station-a",)), "freeze:opponents_shared"),
    (Roles((1, 2, 3), None, ("station-a",), ("station-b",)), "freeze:bad_roles"),
    (Roles(None, (ROOT,), ("station-a",), ("station-b",)), "freeze:bad_roles"),
    (Roles((1, 2, 3), (ROOT,), None, ("station-b",)), "freeze:bad_roles"),
    (Roles((1, 2, 3), (ROOT,), ("station-a",), 7), "freeze:bad_roles"),
    (Roles((1, 2.0), (ROOT,), ("station-a",), ("station-b",)), "freeze:bad_roles"),
    (Roles((), (ROOT,), ("station-a",), ("station-b",)), None),
    (Roles((1, 2, 3), (ROOT, 1), ("station-a",), ("station-b",)), "freeze:seeds_shared"),
    (((1,), (ROOT,), ("a",), ("b",)), "freeze:bad_input"),
])
def test_seeds_or_opponents_that_the_stages_would_share_start_nothing(path, fixture, roles, reason):
    book = TrialBook(path)
    found, train, judge = rehearse(path, fixture, book, roles=roles)
    assert found.valid is False and train.groups == [] and judge.groups == [] and book.trials() == []
    assert found.report is None and (found.reason == reason if reason else found.reason.startswith("freeze:"))
    book.close()


# ---------------------------------------------- review 8133670177: sources, permits beyond the schedule


def test_a_training_hand_on_a_stream_or_deal_that_is_not_the_training_s_own_updates_nothing(path):
    theirs = sources(ROOT, "evaluation", "tight_weak", 0, 2)
    assert theirs["tested_stream"] == 13436146485002677336  # the review's
    for change in ({"stream_seed": theirs["tested_stream"]}, {"deal": str(theirs["deal_source"])},
                   {"stream_seed": theirs["opponent_streams"][3]}, {"stream_seed": 7060}, {"deal": "deal-60"},
                   {"stream_seed": float(SCHEDULE[0]["stream_seed"])},
                   training_sources(ROLES.train_seeds[1], "hand-60"), training_sources(ROLES.train_seeds[0], "hand-61")):
        schedule = [{**SCHEDULE[0], **change}, *SCHEDULE[1:]]
        try:
            given = seat_records(schedule), referee_rows(schedule)  # records and checked rows changed with it: they replay
        except (TypeError, ValueError):
            given = seat_records(), referee_rows()
        where = path + str(len(str(change))) + str(abs(hash(str(change))))
        book = TrialBook(where)
        found, train, judge = rehearse(where, given, book, schedule=schedule)
        assert found == Drill(False, "freeze:source_not_training") and train.groups == [] and judge.groups == []
        assert book.trials() == []
        book.close()


@pytest.mark.parametrize("which", ["deal_source", "tested_stream", "opponent"])
@pytest.mark.parametrize("purpose", ["evaluation", "screening", "sealed", "training"])
def test_a_seed_of_the_training_that_is_a_source_of_the_manifest_s_root_starts_nothing(path, fixture, which, purpose):
    made = sources(ROOT, purpose, "tight_weak", 0, 2)
    seed = made["opponent_streams"][4] if which == "opponent" else made[which]
    book = TrialBook(path)
    found, train, judge = rehearse(path, fixture, book, roles=Roles((1, 2, seed), (ROOT, 102), ("station-a",), ("station-b",)))
    # the guard takes no seed beyond 63 bits: such a source is no seed at all, which refuses it as well
    assert found == Drill(False, "freeze:source_shared" if seed < 2**63 else "freeze:bad_roles")
    assert train.groups == [] and judge.groups == [] and book.trials() == []
    book.close()


def test_the_deal_source_of_the_review_as_a_training_seed_starts_nothing(path, fixture):
    seed = 6019190987083193905
    assert seed in {row["deal_source"] for row in judged()}
    book = TrialBook(path)
    found, train, _ = rehearse(path, fixture, book, roles=Roles((seed, 2, 3), (ROOT, 102), ("station-a",), ("station-b",)))
    assert found.valid is False and found.reason.startswith("freeze:") and train.groups == [] and book.trials() == []
    book.close()


def test_a_seed_of_the_evaluation_that_is_a_training_source_starts_nothing(path, fixture):
    for seed in (SCHEDULE[2]["stream_seed"], int(SCHEDULE[1]["deal"])):
        book = TrialBook(path + str(seed))
        found, train, _ = rehearse(path + str(seed), fixture, book, roles=Roles((1, 2, 3), (ROOT, seed), ("station-a",), ("station-b",)))
        assert found == Drill(False, "freeze:source_shared" if seed < 2**63 else "freeze:bad_roles")
        assert train.groups == [] and book.trials() == []
        book.close()


def test_hands_paired_by_the_schedule_within_the_training_s_own_sources_go_through(path, fixture):
    assert len({row["stream_seed"] for row in SCHEDULE} | {row["deal"] for row in SCHEDULE}) == 8
    rows = fixture[0]
    assert all(rows[2 * n]["stream_seed"] == rows[2 * n + 1]["stream_seed"] == SCHEDULE[n]["stream_seed"] for n in range(4))
    book = TrialBook(path)
    assert rehearse(path, fixture, book)[0].valid
    book.close()


LATE = {"the processor's limit": ("spend", 1801.0, 1801.0), "the wall clock's limit": ("spend", 0.0, 1801.0)}


@pytest.mark.parametrize("how", list(LATE))
def test_no_ninth_permit_is_given_so_no_hand_beyond_the_schedule_is_begun(path, fixture, how):
    """The review's case: eight hands, then a ninth that would ask, run into a limit and say it was done. With the
    permits ending at the schedule the ninth group is never started: nothing was begun that was not ended."""
    train = Seen(*[hand(0.25)] * 8, [("ask",), LATE[how], ("return", 1)])
    book = TrialBook(path)
    found, _, _ = rehearse(path, fixture, book, train=train)
    assert len(train.groups) == 8 and len(train.scripts) == 1  # the ninth script was never played
    assert found.training.outcome == Outcome("stopped", "hand_limit", 8, 2000) and book.trials()[0][5] == 8
    assert found.valid and found.reason is None
    book.close()


@pytest.mark.parametrize("how", list(LATE))
def test_a_limit_met_inside_a_scheduled_hand_leaves_a_permit_that_was_not_finished(path, fixture, how):
    train = Seen(*[hand(0.25)] * 7, [("ask",), LATE[how], ("return", 1)])
    book = TrialBook(path)
    found, _, judge = rehearse(path, fixture, book, train=train)
    assert found.valid is False and found.reason.startswith("training:") and found.update_text is None and judge.groups == []
    assert found.training.outcome.hands == 7 and book.trials()[0][5] == 8  # seven done, eight permitted
    book.close()


def test_a_run_that_meets_its_limit_exactly_when_the_schedule_is_done_is_whole(path, fixture):
    book = TrialBook(path)
    found, train, _ = rehearse(path, fixture, book, train=Seen(*[hand(224.875)] * 8))  # 8 x 224.875 s: the trial's 1799 to the last
    assert found.training.outcome.hands == 8 and book.trials()[0][5] == 8 and book.trials()[0][6] == 1_799_000
    assert found.training.outcome.status in ("completed", "stopped") and found.training.over is False
    assert found.valid and found.reason is None
    assert all(group.answers == [True] for group in train.groups[:8])
    book.close()


# ------------------------------------------------------------------ review 8134065724: runs that went over


def with_tail(book, sim, ms, stage="cash:a"):
    """The guard's keywords for a run whose process spends `ms` more, and as much of the clock, once `stage` is settled."""
    late = {"s": 0.0}
    real = book.settle

    def settle(trial_id, *rest):
        done = real(trial_id, *rest)
        if trial_id == stage:
            late["s"] += ms / 1000
        return done

    book.settle = settle

    def meter():
        own, kids = sim.meter()
        return own + late["s"], kids

    return {"meter": meter, "clock": lambda: sim.clock() + late["s"], "cores": lambda: 1}


@pytest.mark.parametrize("each, tail_ms, over", [(224.875, 1000, False), (224.875, 1001, True), (224.875, 1200, True),
                                                 (224.855, 1161, True), (224.855, 1160, False)])
def test_a_training_that_went_over_its_1800_seconds_after_the_trial_updates_nothing_and_scores_nothing(path, fixture, each, tail_ms, over):
    book = TrialBook(path)
    train = Seen(*[hand(each)] * 8)
    found, _, judge = rehearse(path, fixture, book, train=train, training=with_tail(book, train, tail_ms))
    assert found.training.outcome.hands == 8 and found.training.outside_ms == tail_ms and found.training.over is over
    assert book._db.execute("SELECT ms, over FROM tail WHERE run_id = 'run-1'").fetchall() == [(tail_ms, int(over))]  # in full
    if over:
        assert found.valid is False and found.reason == "training:over_limit" and found.update_text is None
        assert found.report is None and judge.groups == [] and len(book.trials()) == 1 and len(book.started_once()) == 1
    else:
        assert found.valid
    book.close()


def at_the_end(monkeypatch, stage, run_id, then):
    """Calls `then()` once the given step at the end of the run `run_id` has been committed."""
    import training.t0_entry as module

    from .test_t0_host import stage_of

    real = module._change

    def change(book, *statements):
        done = real(book, *statements)
        if stage_of(statements) == stage and run_id in statements[0][1]:
            then()
        return done

    monkeypatch.setattr(module, "_change", change)


@pytest.mark.parametrize("wall_s, over", [(1.0, False), (1.001, True)])
def test_time_that_goes_by_while_the_training_writes_its_measure_is_the_training_s(path, fixture, monkeypatch, wall_s, over):
    """Review 8135500423: eight hands of 224.875 s are 1799 s; `wall_s` more of the clock, before the last reading."""
    late = {"s": 0.0}
    book = TrialBook(path)
    train = Seen(*[hand(224.875)] * 8)
    at_the_end(monkeypatch, "hold", "run-1", lambda: late.update(s=wall_s))
    found, _, judge = rehearse(path, fixture, book, train=train,
                               training={"meter": train.meter, "clock": lambda: train.clock() + late["s"], "cores": lambda: 1})
    assert found.training.over is over and len(book.started_once()) == 1 and book.trials()[0][6] == 1_799_000  # mark and cost kept
    if over:
        assert (found.valid, found.reason, found.update_text, found.report) == (False, "training:over_limit", None, None)
        assert judge.groups == [] and len(book.trials()) == 1
    else:
        assert found.valid and len(judge.groups) == 180
    book.close()


def test_what_the_training_spent_after_its_last_reading_is_in_the_evaluation_s_measure(path, fixture, monkeypatch):
    late = {"s": 0.0}
    book = TrialBook(path)
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    at_the_end(monkeypatch, "settle", "run-1", lambda: late.update(s=0.007))  # marking itself settled cost 7 ms

    def one_meter(sim):
        return lambda: (sim.meter()[0] + late["s"], sim.meter()[1])

    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge,
                           training={"meter": one_meter(train), "clock": train.clock, "cores": lambda: 1},
                           evaluating={"meter": one_meter(judge), "clock": judge.clock, "cores": lambda: 1})
    assert found.valid and found.training.outside_ms == 0
    assert [row[6] for row in book.trials()] == [2000, 1807]  # the 7 ms are the evaluation's, once
    assert book._db.execute("SELECT run_id, ms, held FROM tail ORDER BY run_id").fetchall() == [("run-1", 0, 0), ("run-1-evaluation", 0, 2)]
    book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("ahead", [[0], [1], [0, 2], [1, 3]])
@pytest.mark.parametrize("part", [0, 1])
def test_an_evaluation_whose_meter_goes_back_is_given_no_permit_and_no_score(path, fixture, journal, ahead, part):
    """Review 8136035430: the evaluation's readings at the door, under the lock and after are the training's last
    reading - but those in `ahead`, which show one millisecond more, in the meter's own number or its children's."""
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    judge, asked = Seen(*[hand(0.01)] * 180), []
    one = continued(path, judge.meter)  # the judge's sim as a stretch of the book's one meter, and then the fault on top

    lift = []

    def meter():
        if not lift:  # where the stretch begins is settled once: a reading the book has kept since must not move it
            lift.extend(high - raw for high, raw in zip(one(), judge.meter()))
        got = [raw + up for raw, up in zip(judge.meter(), lift)]
        asked.append(len(asked))
        got[part] += 0.001 if asked[-1] in ahead else 0.0
        return tuple(got)

    found, _, _ = rehearse(path, fixture, book, judge=judge, evaluating={"meter": meter, "clock": judge.clock, "cores": lambda: 1})
    assert found.valid is False and found.report is None and judge.groups == [] and found.reason.startswith("evaluation:")
    assert len(book.started_once()) == 1 and book.trials()[0][6] == 2000  # the training's mark and cost are kept
    book.close()


def test_an_evaluation_that_went_over_after_its_trial_gives_no_score(path, fixture):
    for tail_ms, over in ((598_200, False), (598_201, True)):  # 600 s in all, of which the 180 hands took 1.8
        book = TrialBook(path + str(tail_ms))
        judge = Seen(*[hand(0.01)] * 180)
        found, _, _ = rehearse(path + str(tail_ms), fixture, book, judge=judge,
                               evaluating=with_tail(book, judge, tail_ms, "cash:a-evaluation"))
        assert found.evaluation.over is over and found.valid is (not over) and (found.report is None) is over
        assert found.reason == ("evaluation:over_limit" if over else None)
        book.close()


BUDGETS = {
    "one hand short": (Budget(600, 179), "evaluation:budget_short"),
    "no hands": (Budget(600, 0), "evaluation:bad_budget"),
    "False for hands": (Budget(600, False), "evaluation:bad_budget"),
    "two cores": (Budget(600, 180, 2), "evaluation:bad_budget"),
    "True for cores": (Budget(600, 180, True), "evaluation:bad_budget"),
    "no seconds": (Budget(0, 180), "evaluation:bad_budget"),
    "half seconds": (Budget(600.5, 180), "evaluation:bad_budget"),
    "a float for hands": (Budget(600, 180.0), "evaluation:bad_budget"),
    "not a budget": ((600, 180), "evaluation:bad_budget"),
}


@pytest.mark.parametrize("how", list(BUDGETS))
def test_an_evaluation_budget_that_is_wrong_or_too_small_starts_nothing_and_is_not_mended(path, fixture, how):
    budget, reason = BUDGETS[how]
    book = TrialBook(path)
    found, train, judge = rehearse(path, fixture, book, evaluation_budget=budget)
    assert found == Drill(False, reason) and train.groups == [] and judge.groups == []
    assert book.trials() == [] and book.started_once() == []  # the first start is not taken
    book.close()


NOT_TO_RUN = {
    "one second for the evaluation": ({"evaluation_budget": Budget(1, 180)}, "evaluation:bad_budget"),
    "1802 seconds for the evaluation": ({"evaluation_budget": Budget(1802, 180)}, "evaluation:over_limit"),
    "1801 seconds for the evaluation": ({"evaluation_budget": Budget(1801, 180)}, "evaluation:over_limit"),
    "1001 hands for the evaluation": ({"evaluation_budget": Budget(600, 1001)}, "evaluation:over_limit"),
    "the evaluation's plan not enabled": ({"second": {"enabled": False}}, None),
    "the evaluation's run without an id": ({"second": {"run_id": ""}}, None),
    "the evaluation's supervisor labelled for another run": ({"judge_label": "run-7"}, "evaluation:version_mismatch"),
    "the training's supervisor labelled for another run": ({"train_label": "run-7"}, "training:version_mismatch"),
    "a name that is none": ({"name": "a b"}, "training:bad_name"),
}


@pytest.mark.parametrize("how", list(NOT_TO_RUN))
def test_a_rehearsal_whose_second_half_is_known_not_to_run_does_not_take_the_first_start(path, fixture, how):
    more, reason = copy.deepcopy(NOT_TO_RUN[how])
    labels = {key: more.pop(key) for key in ("judge_label", "train_label") if key in more}
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    first, after = plans(path, **more.get("second", {}))
    if "judge_label" in labels:
        more["evaluation_supervisor"] = supervisor(judge, task=after.task, version=after.version, run_id=labels["judge_label"])
    if "train_label" in labels:
        more["training_supervisor"] = supervisor(train, task=first.task, version=first.version, run_id=labels["train_label"])
    if more.get("second", {}).get("run_id") == "":
        more["evaluation"] = {"run_id": "", "runs": judged()}
    book = TrialBook(path)
    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge, **more)
    assert found.valid is False and found.training is None and (reason is None or found.reason == reason)
    assert train.groups == [] and judge.groups == [] and book.trials() == [] and book.started_once() == []
    book.close()
    book = TrialBook(path)  # and so the rehearsal can still be run, once, as it should be
    assert rehearse(path, fixture, book)[0].valid
    book.close()


def test_the_smallest_lawful_evaluation_budget_runs_and_one_that_is_met_in_the_running_is_another_matter(path, fixture):
    book = TrialBook(path)
    found, _, _ = rehearse(path, fixture, book, evaluation_budget=Budget(3, 180))  # 1.8 s of hands in the trial's two
    assert found.valid and book.trials()[1][3] == 2
    book.close()
    book = TrialBook(path + "2")
    found, _, _ = rehearse(path + "2", fixture, book, evaluation_budget=Budget(2, 180))  # lawful to ask; met while running
    assert found.valid is False and found.reason.startswith("evaluation:") and found.training is not None
    assert len(book.started_once()) == 1 and found.report is None  # started in earnest: the first start is taken
    book.close()


def an_old_run(path, run_id, name):
    """A cash run of an earlier day, not a first one, gone through the entry and cleared."""
    from .test_t0_host import (
        run_t0,  # with an outer start of the fixture's own: where the book's meter was left
    )

    sim = Seen(hand(0.5))
    old = Plan("cash", "CASH-02 first small trial", SHA, run_id, path, enabled=True)
    book = TrialBook(path)
    found = run_t0(old, book, name, Budget(3, 1), ROLES, empty_training, supervisor=supervisor(sim, task=old.task, version=SHA, run_id=run_id),
                   meter=continued(path, sim.meter), clock=sim.clock, cores=lambda: 1)
    kept = book.trials()
    book.close()
    assert found.halted is False and len(kept) == 1
    return kept


TAKEN = {
    "the evaluation's run id": (("run-1-evaluation", "old"), "evaluation:run_started_before"),
    "the evaluation's trial name": (("run-old", "a-evaluation"), "evaluation:trial_exists"),
    "the training's run id": (("run-1", "old"), "training:run_started_before"),
    "the training's trial name": (("run-old", "a"), "training:trial_exists"),
}


@pytest.mark.parametrize("how", list(TAKEN))
def test_a_run_id_or_trial_name_the_book_has_already_stops_both_halves_before_the_first_start(path, fixture, how):
    (run_id, name), reason = TAKEN[how]
    kept = an_old_run(path, run_id, name)
    book = TrialBook(path)
    found, train, judge = rehearse(path, fixture, book)
    assert found == Drill(False, reason) and train.groups == [] and judge.groups == []
    assert book.trials() == kept and book.started_once() == []  # the old record as it was, and no mark
    book.close()
    book = TrialBook(path)  # reopened and put right - other names, other ids - the first trial can still be run
    found, _, _ = rehearse(path, fixture, book, name="b", run="run-2", evaluation={"run_id": "run-2-evaluation", "runs": judged()})
    assert found.valid and len(book.started_once()) == 1
    book.close()


class Late(Seen):
    """A training system: once the rehearsal has looked at the book for both of its runs - and before the training
    asks for the book at all - another connection completes a run."""

    def __init__(self, monkeypatch, path, run_id, name, *scripts):
        import training.first_trial_drill as drill_module

        super().__init__(*scripts)
        self.kept, looks, look = None, [], drill_module.taken

        def looking(*args, **more):
            found = look(*args, **more)
            looks.append(1)
            if len(looks) == 2:
                self.kept = an_old_run(path, run_id, name)
            return found

        monkeypatch.setattr(drill_module, "taken", looking)


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("how", ["the evaluation's run id", "the evaluation's trial name", "the training's run id"])
def test_a_run_id_or_name_taken_between_the_look_and_the_registration_starts_nothing(path, fixture, monkeypatch, journal, how):
    (run_id, name), reason = TAKEN[how]
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    train = Late(monkeypatch, path, run_id, name, *[hand(0.25)] * 8)
    found, _, judge = rehearse(path, fixture, book, train=train)
    assert train.kept is not None and (found.valid, found.reason, found.update_text, found.report) == (False, reason, None, None)
    assert train.groups == [] and judge.groups == []  # no permit, no candidate
    assert book.trials() == train.kept and book.started_once() == []  # the other's record as it was, and no mark
    book.close()
    book = TrialBook(path)  # reopened and put right, the first trial can still be run
    found, _, _ = rehearse(path, fixture, book, name="b", run="run-2", evaluation={"run_id": "run-2-evaluation", "runs": judged()})
    assert found.valid and len(book.started_once()) == 1
    book.close()


def test_a_run_of_other_names_that_gets_in_between_is_in_nobody_s_way(path, fixture, monkeypatch):
    book = TrialBook(path)
    train = Late(monkeypatch, path, "run-old", "old", *[hand(0.25)] * 8)
    found, _, _ = rehearse(path, fixture, book, train=train)
    assert found.valid and len(book.trials()) == 3 and len(book.started_once()) == 1
    book.close()


def test_an_old_run_of_other_names_is_in_nobody_s_way(path, fixture):
    kept = an_old_run(path, "run-old", "old")
    book = TrialBook(path)
    found, _, _ = rehearse(path, fixture, book)
    assert found.valid and book.trials()[0] == kept[0] and len(book.trials()) == 3
    book.close()


def test_once_it_has_run_in_earnest_the_rehearsal_is_not_started_again_whatever_the_names(path, fixture):
    book = TrialBook(path)
    assert rehearse(path, fixture, book)[0].valid
    kept = book.trials()
    for again in ({}, {"name": "b"}, {"run": "run-2", "evaluation": {"run_id": "run-2-evaluation", "runs": judged()}},
                  {"name": "b", "run": "run-2", "evaluation": {"run_id": "run-2-evaluation", "runs": judged()}}):
        found, train, judge = rehearse(path, fixture, book, **again)
        assert found.valid is False and found.reason.startswith("training:") and train.groups == [] and judge.groups == []
    assert book.trials() == kept and len(book.started_once()) == 1
    book.close()


@pytest.mark.parametrize("hands", [180, 500])
def test_an_evaluation_budget_that_covers_the_evidence_is_drawn_in_to_it_and_never_widened(path, fixture, hands):
    book = TrialBook(path)
    found, _, judge = rehearse(path, fixture, book, evaluation_budget=Budget(600, hands))
    assert found.valid and book.trials()[1][3:6] == (599, 180, 180) and len(judge.groups) == 180
    book.close()


# ------------------------------------------------- the evaluation's opponents are made, and must be new


def test_the_opponents_of_every_evaluation_run_are_made_and_checked_before_the_evaluation_starts(path, fixture):
    made = []

    def counting(*where):
        made.append(where)
        return opponents(*where)

    book = TrialBook(path)
    found, _, _ = rehearse(path, fixture, book, make_opponents=counting)
    # ninety runs: three arms at each of thirty places. The arms share the places' streams - that is the pairing -
    # and each run is still given five agents of its own.
    assert found.valid and len(made) == 90 and len(set(made)) == 30 and all(where[:2] == (ROOT, "evaluation") for where in made)
    book.close()


def _kept():
    cache = {}
    return lambda *where: cache.setdefault(where[2], opponents(*where))  # one set a lineup, handed to every run of it


def _remembering(*where):
    five = opponents(*where)
    from .test_evaluation_report import a_view
    five[2].act(a_view(4))
    return five


def _shallow():
    cache = {}

    def make(*where):
        return [copy.copy(agent) for agent in cache.setdefault(where, opponents(*where))]  # new objects, old insides

    return make


def _sharing(part):
    def factory():
        first = {}

        def make(*where):
            five = opponents(*where)
            for n, agent in enumerate(five):
                setattr(agent, part, getattr(first.setdefault((where, n), agent), part))  # the arms share this one part
            return five

        return make

    return factory


def test_shallow_copies_are_what_the_review_says_they_are():
    made = [_shallow_once(arm) for arm in range(3)]
    agents = [agent for five in made for agent in five]
    assert len({id(a) for a in agents}) == 15 and len({id(a._stream) for a in agents}) == 5  # three arms, one stream each place
    from .test_evaluation_report import a_view

    made[0][0].act(a_view(4))
    assert made[1][0].memory() != {}  # an arm that did nothing remembers what another saw
    apart = [agent for _ in range(3) for agent in opponents(ROOT, "evaluation", "tight_weak", 0, 2)]
    assert len({id(a._stream) for a in apart}) == 15 == len({id(a) for a in apart})


_ONCE = {}


def _shallow_once(arm):
    kept = _ONCE.setdefault("five", opponents(ROOT, "evaluation", "tight_weak", 0, 2))
    return [copy.copy(agent) for agent in kept]


def _left_over(keep):
    """New opponents of which the first has seen a table and was then put right again - but for `keep`."""
    def factory():
        def make(*where):
            from .test_evaluation_report import a_view

            five = opponents(*where)
            fresh = vars(opponents(*where)[0])
            five[0].act(a_view(4))
            for name, part in fresh.items():
                if name not in keep:
                    setattr(five[0], name, part)
            return five

        return make

    return factory


def _marked(count):
    """New opponents of which one has `count` at one and is new in all else."""
    def factory():
        def make(*where):
            five = opponents(*where)
            assert getattr(five[3], count) == 0
            setattr(five[3], count, 1)
            return five

        return make

    return factory


def test_what_an_opponent_keeps_of_a_hand_shows_in_what_it_remembers_next():
    """The review's observation, on a fixed view: an agent left with the history of a hand counts the next one short."""
    from .test_evaluation_report import a_view

    stale, new = _left_over(("_seen",))()(ROOT, "evaluation", "tight_weak", 0, 2)[0], opponents(ROOT, "evaluation", "tight_weak", 0, 2)[0]
    stale.act(a_view(5))
    new.act(a_view(5))
    assert stale.memory() != new.memory()


NOT_NEW = {
    "only the history of a hand left": (_left_over(("_seen",)), "evaluation:opponents_not_new"),
    "only the counts left": (_left_over(("_acts",)), "evaluation:opponents_not_new"),
    "only one chance to raise left": (_marked("raise_opportunities"), "evaluation:opponents_not_new"),
    "only one raise left": (_marked("raises"), "evaluation:opponents_not_new"),
    "only the seat left": (_left_over(("seat",)), "evaluation:opponents_not_new"),
    "only the stream drawn from": (_left_over(("_stream",)), "evaluation:opponents_not_new"),
    "shallow copies of one set for the three arms": (_shallow, "evaluation:opponents_not_new"),
    "the arms share the stream": (_sharing("_stream"), "evaluation:opponents_not_new"),
    "the arms share the memory": (_sharing("_acts"), "evaluation:opponents_not_new"),
    "a deep copy that has seen a table": (lambda: lambda *where: copy.deepcopy(_remembering(*where)), "evaluation:opponents_not_new"),
    "kept and handed out again": (_kept, "evaluation:opponents_not_new"),
    "one that has seen a table": (lambda: _remembering, "evaluation:opponents_not_new"),
    "the streams of the training partition": (lambda: lambda root, purpose, *rest: opponents(root, "training", *rest),
                                              "evaluation:opponents_not_new"),
    "another lineup's": (lambda: lambda root, purpose, lineup, *rest: opponents(root, purpose, "strong_baseline", *rest),
                         "evaluation:opponents_not_the_lineup"),
    "four of them": (lambda: lambda *where: opponents(*where)[:4], "evaluation:opponents_not_the_lineup"),
    "none": (lambda: lambda *where: None, "evaluation:opponents_not_the_lineup"),
    "an allocation that fails": (lambda: lambda *where: 1 / 0, "evaluation:opponents_not_made"),
}


@pytest.mark.parametrize("how", list(NOT_NEW))
def test_opponents_that_are_not_new_for_each_run_stop_the_rehearsal_before_any_evaluation(path, fixture, how):
    make, reason = NOT_NEW[how]
    book = TrialBook(path)
    found, _, judge = rehearse(path, fixture, book, make_opponents=make())
    assert found.valid is False and found.reason == reason and found.report is None and judge.groups == []
    assert found.update_text is not None and len(book.trials()) == 1  # the training was whole; only it is in the book
    book.close()


def test_an_opponent_put_right_in_every_part_is_as_good_as_new(path, fixture):
    book = TrialBook(path)
    assert rehearse(path, fixture, book, make_opponents=_left_over(())())[0].valid
    book.close()


def test_deep_copies_of_new_opponents_are_as_good_as_new(path, fixture):
    book = TrialBook(path)
    found, _, _ = rehearse(path, fixture, book, make_opponents=lambda *where: copy.deepcopy(opponents(*where)))
    assert found.valid  # paired arms start alike; what must differ is whose state it is
    book.close()


# -------------------------------------------- review 8133506119, 3: nothing changes after the freeze


class Meddler(Seen):
    """A system whose clock, at its first reading in the evaluation, lets someone change what the rehearsal was handed."""

    def __init__(self, change, *scripts):
        super().__init__(*scripts)
        self.change, self.done = change, False

    def clock(self):
        if not self.done:
            self.done = True
            self.change()
        return super().clock()


def test_what_is_changed_outside_after_the_rehearsal_began_changes_nothing(path, fixture):
    rows, checked = copy.deepcopy(fixture[0]), copy.deepcopy(fixture[1])
    wanted, evidence = manifest(planned=PLANNED, ids=IDS), {"run_id": "run-1-evaluation", "runs": judged()}
    other = PRESSURE.changed("open_bps", 4800)

    def change():
        wanted["bb"] = 100  # would read +300 for +150
        wanted["snapshots"]["candidate"] = other.id  # another candidate, and its rows with it
        wanted["groups"]["tight_weak"].append(1)
        for row in evidence["runs"]:
            if row["arm"] == "candidate":
                row["snapshot"] = other.id
                row["hands"][0][1] = 10**6
        evidence["run_id"] = "run-9"
        rows[7]["net"] = 10**6
        checked[7]["net"] = 10**6
        SCHEDULE_COPY.pop()

    SCHEDULE_COPY = copy.deepcopy(SCHEDULE)
    book = TrialBook(path)
    found, _, _ = rehearse(path, (rows, checked), book, judge=Meddler(change, *[hand(0.01)] * 180), manifest=wanted,
                           evaluation=evidence, schedule=SCHEDULE_COPY)
    assert wanted["bb"] == 100 and len(SCHEDULE_COPY) == 3  # it was changed, outside
    assert found.valid and found.candidate == TRIAL.id  # the candidate that was frozen is the one that was scored
    assert found.report["versus"]["incumbent"]["bb100_planned"] == 150 and found.report["samples"] == 5
    assert '"trial_net":1,' in found.update_text
    book.close()


def test_a_change_during_the_training_changes_nothing_either(path, fixture):
    rows = copy.deepcopy(fixture[0])
    wanted = manifest(planned=PLANNED, ids=IDS)
    book = TrialBook(path)
    found, _, _ = rehearse(path, (rows, fixture[1]), book, manifest=wanted,
                           train=Meddler(lambda: (rows.clear(), wanted.clear()), *[hand(0.25)] * 8))
    assert rows == [] and wanted == {} and found.valid and found.report["versus"]["incumbent"]["bb100_planned"] == 150
    book.close()


# ----------------------------------------------------- review 8133506119, 4: one version for both runs


@pytest.mark.parametrize("second", [{"version": "b" * 40}, {"task": "another task"}, {"depends_on": ("d" * 40,)}])
def test_an_evaluation_planned_at_another_task_version_or_dependency_starts_nothing(path, fixture, second):
    book = TrialBook(path)
    found, train, judge = rehearse(path, fixture, book, second=second)
    assert found == Drill(False, "evaluation:another_version") and train.groups == [] and judge.groups == [] and book.trials() == []
    book.close()


def test_two_runs_at_one_version_are_booked_apart_under_their_two_run_ids(path, fixture):
    book = TrialBook(path)
    found, _, _ = rehearse(path, fixture, book)
    runs_ = book._db.execute("SELECT run_id, version, kind, first, trial_id, state FROM run").fetchall()
    assert found.valid and runs_ == [("run-1", SHA, "cash", 1, "cash:a", "cleared"),
                                     ("run-1-evaluation", SHA, "cash", 0, "cash:a-evaluation", "ended")]  # the last one: settled, held, nobody after it
    assert (found.training.plan.run_id, found.evaluation.plan.run_id) == ("run-1", "run-1-evaluation")
    book.close()


# ------------------------------------------------------------------------- stages that are not whole


STOPPED_AT = {
    "the training fails": ({"train": Seen(hand(0.25), [("ask",), ("spend", 0.5, 0.5), ("raise",)])}, "training:step_failed"),
    "the training's group is not seen to stop": ({"train": Seen([("ask",), ("child", True), ("spend", 9.0, 9.0)])},
                                                 "training:group_not_stopped"),
    "the training's use is not known": ({"train": Seen(hand(0.25), blind=True)}, "training:supervisor_failed"),
    "isolation not shown": ({"train": Seen(hand(0.25), lacking=("no_network",))}, "training:supervisor_missing"),
    "a checked row is missing": ({"checked": "drop"}, "snapshot:checked_incomplete"),
    "an evaluation record among the training": ({"partitions": "mix"}, "snapshot:not_training"),
    "the manifest names another candidate": ({"manifest": "other"}, "freeze:not_the_frozen_snapshot"),
    "the evaluation fails": ({"judge": Seen([("ask",), ("spend", 0.5, 0.5), ("raise",)])}, "evaluation:step_failed"),
    "the evaluation runs into its limit": ({"judge": Seen(*[[("ask",), ("spend", 400.0, 400.0), ("return", 1)]] * 3)},
                                           "evaluation:cpu_limit"),
    "an evaluation run is missing": ({"evaluation": "drop"}, "report:manifest_not_met"),
    "an evaluation run was cut short": ({"evaluation": "cut"}, "report:run_truncated"),
}


def prepared(how, fixture):
    more = copy.deepcopy(STOPPED_AT[how][0])
    rows, checked = fixture
    if more.get("partitions") == "mix":
        more["partitions"] = {"training": [*rows[:-1], {**rows[-1], "partition": "evaluation"}]}
    if more.get("checked") == "drop":
        more["checked"] = checked[:-1]
    if more.get("manifest") == "other":
        more["manifest"] = manifest(planned=PLANNED, ids={**IDS, "candidate": PRESSURE.changed("open_bps", 4800).id})
    if more.get("evaluation") == "drop":
        more["evaluation"] = {"run_id": "run-1-evaluation", "runs": judged()[:-1]}
        more["judge"] = Seen(*[hand(0.01)] * 178)
    if more.get("evaluation") == "cut":
        rows_ = judged()
        rows_[-1]["status"] = "truncated"
        more["evaluation"] = {"run_id": "run-1-evaluation", "runs": rows_}
    return more


@pytest.mark.parametrize("how", list(STOPPED_AT))
def test_a_stage_that_is_not_whole_stops_the_rehearsal_keeps_what_there_is_and_gives_no_score(path, fixture, how):
    book = TrialBook(path)
    found, _, judge = rehearse(path, fixture, book, **prepared(how, fixture))
    assert type(found) is Drill and found.valid is False and found.report is None and found.reason == STOPPED_AT[how][1]
    stage = found.reason.split(":")[0]
    assert (found.training is not None) and (found.update_text is not None) == (stage in ("freeze", "evaluation", "report"))
    assert (found.evaluation is not None) == (stage in ("evaluation", "report"))
    if stage in ("training", "snapshot", "freeze"):
        assert judge.groups == []  # nothing is evaluated that was not trained, updated and frozen whole
    book.close()


@pytest.mark.parametrize("first", ["the training fails", "the evaluation fails", "a checked row is missing", "it went through"])
@pytest.mark.parametrize("again", [{}, {"name": "b"}, {"run": "run-2"}, {"name": "b", "run": "run-2"}])
def test_after_a_failure_or_a_success_the_first_trial_is_not_started_again(path, fixture, first, again):
    book = TrialBook(path)
    rehearse(path, fixture, book, **({} if first == "it went through" else prepared(first, fixture)))
    kept, marks = book.trials(), book.started_once()
    book.close()
    book = TrialBook(path)  # reopened
    if "run" in again:
        again = {**again, "evaluation": {"run_id": "run-2-evaluation", "runs": judged()}}
    found, train, judge = rehearse(path, fixture, book, **again)
    assert found.valid is False and found.reason.startswith("training:") and found.report is None
    assert train.groups == [] and judge.groups == [] and book.trials() == kept and book.started_once() == marks and len(marks) == 1
    book.close()


def test_an_interruption_in_the_training_leaves_the_run_pending_and_nothing_starts_after_it(path, fixture):
    book = TrialBook(path)
    real = book.settle

    def settle(*args):
        real(*args)
        raise KeyboardInterrupt

    book.settle = settle
    with pytest.raises(KeyboardInterrupt):
        rehearse(path, fixture, book)
    book.close()
    book = TrialBook(path)
    found, train, judge = rehearse(path, fixture, book, name="b", run="run-2",
                                   evaluation={"run_id": "run-2-evaluation", "runs": judged()})
    assert found.reason == "training:halted" and train.groups == [] and judge.groups == [] and len(book.trials()) == 1
    book.close()


@pytest.mark.parametrize("change, reason", [
    (lambda first, second: (Plan(**{**first.__dict__, "first": False}), second), "training:not_first_cash"),
    (lambda first, second: (Plan(**{**first.__dict__, "kind": "speed"}), second), "training:not_first_cash"),
    (lambda first, second: (first, Plan(**{**second.__dict__, "kind": "mtt"})), "evaluation:bad_plan"),
    (lambda first, second: (first, Plan(**{**second.__dict__, "run_id": first.run_id})), "evaluation:bad_plan"),
    (lambda first, second: (first, Plan(**{**second.__dict__, "first": True})), "evaluation:bad_plan"),
    (lambda first, second: (first, Plan(**{**second.__dict__, "book_path": "/elsewhere.db"})), "evaluation:bad_plan"),
    (lambda first, second: (first, None), "evaluation:bad_plan"), (lambda first, second: (None, second), "training:not_first_cash"),
])
def test_plans_that_would_book_the_two_costs_wrongly_start_nothing(path, fixture, change, reason):
    rows, checked = fixture
    first, second = change(*plans(path))
    book = TrialBook(path)
    found = drill(first, book, "a", ROLES, parent=PRESSURE, parameter="open_bps", value=5000, schedule=SCHEDULE, checked=checked,
                  partitions={"training": rows}, manifest=manifest(planned=PLANNED, ids=IDS), evaluation_plan=second,
                  evaluation_budget=Budget(600, 500), evaluation={"run_id": "run-1-evaluation", "runs": []})
    assert found == Drill(False, reason) and book.trials() == []
    book.close()


class Raw(dict):
    """Guard keywords whose meter `rehearse` is to leave as it is."""


CROSSED = {  # what the other entry's meter would show beyond the evaluation's
    "own ahead": (0.001, 0.0),
    "children ahead": (0.0, 0.8),
    "the same": (0.0, 0.0),
}


@pytest.mark.parametrize("kind", ["cash", "mtt"])
@pytest.mark.parametrize("where", ["cores", "settle"])
@pytest.mark.parametrize("how", list(CROSSED))
def test_an_evaluation_crossed_by_another_entry_is_as_it_would_be_alone_and_the_other_reads_nothing(path, fixture, kind, where, how):
    """Reviews 8137424150 and 8138015175: another connection asks for another run on the same book, before the
    evaluation's first group or before it settles its trial. It is turned away before it reads its meter; the
    evaluation's own meter never goes down, and its report stands."""
    from .test_t0_host import (
        run_t0,  # with an outer start of the fixture's own: where the book's meter was left
    )

    ahead = CROSSED[how]
    book = TrialBook(path)
    judge, lift, seen, asked = Seen(*[hand(0.01)] * 180), [], {}, []
    one = continued(path, judge.meter)

    def meter():  # the judge's sim as a stretch of the book's one meter, begun once and not mended after that
        if not lift:
            lift.extend(high - raw for high, raw in zip(one(), judge.meter()))
        return tuple(raw + up for raw, up in zip(judge.meter(), lift))

    def other():
        if "b" in seen or not lift:
            return
        now = meter()
        theirs = TrialBook(path)

        def their_meter():
            asked.append(1)
            return now[0] + ahead[0], now[1] + ahead[1]

        wanted = Plan(kind, "CASH-02 first small trial", SHA, "run-x", path, enabled=True)
        late = Seen(hand(0.01))
        seen["b"] = run_t0(wanted, theirs, "x", Budget(2, 3), ROLES, lambda *a, **k: None, supervisor=supervisor(late, task=wanted.task, version=SHA, run_id="run-x"),
                           meter=their_meter, clock=late.clock, cores=lambda: 1)
        seen["started"] = list(late.groups)
        theirs.close()

    real, settled = book.settle, []

    def settle(*args, **more):
        settled.append(1)
        if where == "settle" and len(settled) == 2:  # the evaluation's trial
            other()
        return real(*args, **more)

    book.settle = settle

    def cores():
        if where == "cores":
            other()
        return 1

    found, _, _ = rehearse(path, fixture, book, judge=judge, evaluating=Raw(meter=meter, clock=judge.clock, cores=cores))
    assert seen["b"].outcome == Outcome("refused", "halted") and seen["started"] == [] and asked == []  # not one reading
    assert len(book.started_once()) == 1  # the first trial's mark is kept
    assert found.valid and found.report is not None and len(judge.groups) == 180
    assert book._db.execute("SELECT count(*) FROM anomaly").fetchall() == [(0,)]
    book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("behind", [(0.001, 0.0), (0.0, 0.001), (0.0, 0.0)])
def test_an_evaluation_whose_first_reading_is_behind_what_the_training_left_gives_no_permit_and_no_report(path, fixture, journal, behind):
    """Review 8138399911: the training has settled; the evaluation's first reading shows a millisecond less than it
    left, in either number, and the second has caught up. Nobody else is about."""
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    judge, lift, asked = Seen(*[hand(0.01)] * 180), [], []
    one = continued(path, judge.meter)

    def meter():
        if not lift:
            lift.extend(high - raw for high, raw in zip(one(), judge.meter()))
        asked.append(1)
        back = behind if len(asked) == 1 else (0.0, 0.0)
        return tuple(raw + up - less for raw, up, less in zip(judge.meter(), lift, back))

    found, _, _ = rehearse(path, fixture, book, judge=judge, evaluating=Raw(meter=meter, clock=judge.clock, cores=lambda: 1))
    assert len(book.started_once()) == 1 and book.trials()[0][5] == 8  # the training and its mark, as they were
    if behind == (0.0, 0.0):
        assert found.valid and found.report is not None and len(judge.groups) == 180
    else:
        assert found.valid is False and found.report is None and found.reason == "evaluation:meter_went_back"
        assert judge.groups == [] and len(book.trials()) == 1
        assert book._db.execute("SELECT count(*) FROM anomaly").fetchall() == [(1,)]
    book.close()


@pytest.mark.parametrize("kind", ["cash", "mtt"])
@pytest.mark.parametrize("ahead", [(0.001, 0.0), (0.0, 0.001)])
def test_an_entry_that_comes_as_the_evaluation_takes_its_first_reading_reads_nothing_and_the_report_stands(path, fixture, kind, ahead):
    """Review 8138646088: the training has settled. As the evaluation is about to take its first reading, another
    connection asks - the training's run id, a meter that would show a millisecond more."""
    from .test_t0_host import (
        run_t0,  # with an outer start of the fixture's own: where the book's meter was left
    )

    book = TrialBook(path)
    judge, lift, seen, asked = Seen(*[hand(0.01)] * 180), [], {}, []
    one = continued(path, judge.meter)

    def meter():
        if not lift:
            lift.extend(high - raw for high, raw in zip(one(), judge.meter()))
            now = tuple(raw + up for raw, up in zip(judge.meter(), lift))
            theirs = TrialBook(path)
            theirs._db.execute("PRAGMA busy_timeout = 0")
            wanted = Plan(kind, "CASH-02 first small trial", SHA, "run-1", path, enabled=True)
            late = Seen(hand(0.01))

            def their_meter():
                asked.append(1)
                return now[0] + ahead[0], now[1] + ahead[1]

            seen["b"] = run_t0(wanted, theirs, "b", Budget(2, 3), ROLES, lambda *a, **k: None,
                               supervisor=supervisor(late, task=wanted.task, version=SHA, run_id="run-1"), meter=their_meter,
                               clock=late.clock, cores=lambda: 1)
            seen["started"] = list(late.groups)
            theirs.close()
        return tuple(raw + up for raw, up in zip(judge.meter(), lift))

    found, _, _ = rehearse(path, fixture, book, judge=judge, evaluating=Raw(meter=meter, clock=judge.clock, cores=lambda: 1))
    assert seen["b"].outcome.status == "refused" and seen["started"] == [] and asked == []
    assert found.valid and found.report is not None and len(judge.groups) == 180
    assert book._db.execute("SELECT count(*) FROM anomaly").fetchall() == [(0,)] and len(book.started_once()) == 1
    book.close()


@pytest.mark.parametrize("late", [True, False])
def test_an_evaluation_that_is_over_its_time_while_it_looks_at_the_book_gets_no_permit_and_no_report(path, fixture, late):
    """Review 8139008778: the training has settled. At the evaluation's first query of the runs the clock gains 3.1 s."""
    book = TrialBook(path)
    judge, seen = Seen(*[hand(0.01)] * 180), {"left": False, "gain": 0.0}

    def traced(sql):
        if sql.startswith("INSERT INTO handover"):
            seen["settled"] = True
        elif seen.get("settled") and sql.startswith("BEGIN IMMEDIATE"):
            seen["left"] = True  # the evaluation's entry has the lock: its look at the book is next
        elif seen["left"] and sql.startswith("SELECT * FROM run ORDER BY rowid") and not seen.get("done"):
            seen["done"] = True
            seen["gain"] = 3.1 if late else 0.0

    book._db.set_trace_callback(traced)
    found, _, _ = rehearse(path, fixture, book, judge=judge, evaluation_budget=Budget(3, 180),
                           evaluating={"meter": continued(path, judge.meter), "clock": lambda: judge.clock() + seen["gain"], "cores": lambda: 1})
    book._db.set_trace_callback(None)
    assert seen.get("done")
    if late:
        assert not found.valid and found.report is None and judge.groups == [] and found.reason == "evaluation:wall_overrun"
    else:
        assert found.valid and found.report is not None and len(judge.groups) == 180
    book.close()


@pytest.mark.parametrize("phase", ["training", "evaluating"])
def test_what_an_entry_s_look_at_the_book_costs_is_in_that_run_s_cost(path, fixture, phase):
    """Review 8139405389: at the entry's first query of the runs its process has used 300 ms more, and the clock
    shows as much. Eight groups of 250 ms in the training: 2300, not 2000."""
    book = TrialBook(path)
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    seen = {"gain": 0.0, "stage": "training"}

    def traced(sql):
        if sql.startswith("INSERT INTO handover"):
            seen["stage"] = "evaluating"
            seen.pop("locked", None)
        elif sql.startswith("BEGIN IMMEDIATE") and seen["stage"] == phase and "done" not in seen:
            seen["locked"] = True
        elif seen.get("locked") and sql.startswith("SELECT * FROM run ORDER BY rowid") and "done" not in seen:
            seen["done"], seen["gain"] = True, 0.3

    def of(sim):
        return {"meter": lambda: (sim.meter()[0] + seen["gain"], sim.meter()[1]), "clock": lambda: sim.clock() + seen["gain"],
                "cores": lambda: 1}

    book._db.set_trace_callback(traced)
    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge, training=of(train), evaluating=of(judge))
    book._db.set_trace_callback(None)
    assert seen.get("done") and found.valid and found.report is not None
    plain = {"training": 2000, "evaluating": 1800}
    cost = {"training": found.training.outcome.cpu_ms, "evaluating": found.evaluation.outcome.cpu_ms}
    assert cost[phase] == plain[phase] + 300 and all(cost[other] == plain[other] for other in plain if other != phase)
    book.close()


@pytest.mark.parametrize("phase", ["training", "evaluating"])
@pytest.mark.parametrize("outer", ["left out", None, "something that is no reader"])
def test_a_phase_with_a_meter_of_its_own_and_no_outer_start_is_not_begun(path, fixture, phase, outer):
    book = TrialBook(path)
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    sim = train if phase == "training" else judge
    given = Raw(meter=sim.meter, clock=sim.clock, cores=lambda: 1)
    if outer != "left out":
        given["outer_meter"] = object() if outer else None
    rows, checked = fixture
    first, after = plans(path)
    asked = {"parent": PRESSURE, "parameter": "open_bps", "value": 5000, "schedule": SCHEDULE, "checked": checked,
             "partitions": {"training": rows}, "manifest": manifest(planned=PLANNED, ids=IDS), "evaluation_plan": after,
             "evaluation_budget": Budget(600, 500), "evaluation": {"run_id": after.run_id, "runs": judged()},
             "training_supervisor": supervisor(train, task=first.task, version=first.version, run_id=first.run_id),
             "evaluation_supervisor": supervisor(judge, task=after.task, version=after.version, run_id=after.run_id),
             "training": {"meter": train.meter, "outer_meter": train.meter, "clock": train.clock, "cores": lambda: 1},
             "evaluating": {"meter": judge.meter, "outer_meter": judge.meter, "clock": judge.clock, "cores": lambda: 1}}
    asked[phase] = dict(given)
    found = drill(first, book, "a", ROLES, **asked)
    assert not found.valid and found.report is None and train.groups == [] and judge.groups == [] and book.started_once() == []
    assert found.reason == ("training" if phase == "training" else "evaluation") + ":outer_start_missing"
    book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("ahead, valid", [(3.1, False), (0.5, False), (0.0, True)])
def test_an_evaluation_whose_clock_was_ahead_under_the_lock_and_then_shows_less_gets_no_permit(path, fixture, journal, ahead, valid):
    """Review 8139405389: an evaluation of three seconds. Its clock shows `ahead` seconds more under the lock than
    before the entry and after: over its time, or not - it has gone back."""
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    judge, calls = Seen(*[hand(0.01)] * 180), []

    def clock():
        calls.append(1)
        return judge.clock() + (ahead if len(calls) == 2 else 0.0)

    found, _, _ = rehearse(path, fixture, book, judge=judge, evaluation_budget=Budget(3, 180),
                           evaluating={"meter": judge.meter, "clock": clock, "cores": lambda: 1})
    assert found.valid is valid and (found.report is not None) is valid and len(judge.groups) == (180 if valid else 0)
    book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("where", ["the rehearsal's first look", "the entry's look under its lock"])
@pytest.mark.parametrize("gain", ["300 ms of processor and clock", "1800.1 s of clock"])
def test_the_training_is_charged_and_timed_from_before_the_rehearsal_first_looks_at_the_book(path, fixture, journal, where, gain):
    """Review 8139980842: the rehearsal asks the book whether its runs can be before the entry does."""
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    seen = {"own": 0.0, "wall": 0.0}

    def traced(sql):
        if sql.startswith("BEGIN IMMEDIATE"):
            seen["locked"] = True
        elif sql.startswith("SELECT * FROM run ORDER BY rowid") and "done" not in seen and (
                where == "the rehearsal's first look" or seen.get("locked")):
            seen["done"], seen["unlocked"] = True, "locked" not in seen
            seen.update({"own": 0.3, "wall": 0.3} if gain.startswith("300") else {"wall": 1800.1})

    def of(sim):
        return {"meter": lambda: (sim.meter()[0] + seen["own"], sim.meter()[1]), "clock": lambda: sim.clock() + seen["wall"],
                "cores": lambda: 1}

    book._db.set_trace_callback(traced)
    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge, training=of(train), evaluating=of(judge))
    book._db.set_trace_callback(None)
    assert seen.get("done") and seen["unlocked"] is (where == "the rehearsal's first look")
    if gain.startswith("300"):
        assert found.valid and found.training.outcome.cpu_ms == 2300 and found.evaluation.outcome.cpu_ms == 1800
    else:
        assert not found.valid and found.reason == "training:wall_overrun" and found.candidate is None and found.report is None
        assert train.groups == [] and judge.groups == []
    book.close()


BAD_MEASURES = {
    "outer meter None, no meter": ({"outer_meter": None}, "outer_start_missing"),
    "an outer meter that is no reader, no meter": ({"outer_meter": "NO_READER"}, "outer_start_missing"),
    "an outer meter, no meter": ({"outer_meter": lambda: (0.0, 0.0)}, "outer_start_missing"),
    "meter None with an outer meter": ({"meter": None, "outer_meter": lambda: (0.0, 0.0)}, "bad_measure"),
    "clock None": ({"clock": None}, "bad_measure"),
    "cores None": ({"cores": None}, "bad_measure"),
    "a start handed in": ({"outer_start": ((0.0, 0.0), 0.0)}, "bad_measure"),
    "a start handed in that is none": ({"outer_start": "bad"}, "bad_measure"),
    "a chunk of none": ({"chunk": 0}, "bad_chunk"),
    "a chunk that is a flag": ({"chunk": True}, "bad_chunk"),
    "a chunk that is no whole number": ({"chunk": 1.0}, "bad_chunk"),
    "a keyword that is not one": ({"chunks": 1}, "bad_measure"),
    "the guard's own keyword": ({"once": None}, "bad_measure"),
    "a key that is no name": ({1: 1}, "bad_measure"),
    "not keywords": ([("meter", None)], "bad_measure"),
}


@pytest.mark.parametrize("phase", ["training", "evaluating"])
@pytest.mark.parametrize("how", list(BAD_MEASURES))
def test_a_phase_whose_measuring_is_not_valid_is_refused_before_the_first_start_is_taken(path, fixture, phase, how):
    """Review 8139980842: also where the phase gives no meter of its own. And the same book then takes a valid rehearsal."""
    given, code = BAD_MEASURES[how]
    if type(given) is dict:
        given = Raw({key: object() if value == "NO_READER" else value for key, value in given.items()})
    book = TrialBook(path)
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge, **{phase: given})
    assert not found.valid and found.reason == ("training" if phase == "training" else "evaluation") + ":" + code
    assert found.candidate is None and found.report is None and train.groups == [] and judge.groups == [] and book.started_once() == []
    again, _, _ = rehearse(path, fixture, book)
    assert again.valid and again.report is not None and len(book.started_once()) == 1
    book.close()


@pytest.mark.parametrize("chunk", [1, 3])
def test_a_lawful_chunk_goes_through_both_phases(path, fixture, chunk):
    book = TrialBook(path)
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge,
                           training={"meter": train.meter, "clock": train.clock, "cores": lambda: 1, "chunk": chunk},
                           evaluating={"meter": judge.meter, "clock": judge.clock, "cores": lambda: 1, "chunk": chunk})
    assert found.valid and found.training.outcome.hands == 8 and found.evaluation.outcome.hands == 180
    book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("where", ["_fixed", "_played", "precheck"])
@pytest.mark.parametrize("gain", ["300 ms of processor and clock", "1800.1 s of clock"])
def test_what_the_rehearsal_s_own_checks_cost_before_it_looks_at_the_book_is_the_training_s(path, fixture, monkeypatch, journal, where, gain):
    """Review 8140394573: the time is used when the rehearsal first fixes its input, counts the evaluation's hands,
    or puts a run to the entry's static checks - before any query of the book."""
    import training.first_trial_drill as module

    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    seen = {"own": 0.0, "wall": 0.0}
    real = getattr(module, where)

    def costly(*args, **more):
        if "done" not in seen:
            seen["done"] = True
            seen.update({"own": 0.3, "wall": 0.3} if gain.startswith("300") else {"wall": 1800.1})
        return real(*args, **more)

    monkeypatch.setattr(module, where, costly)

    def of(sim):
        return {"meter": lambda: (sim.meter()[0] + seen["own"], sim.meter()[1]), "clock": lambda: sim.clock() + seen["wall"],
                "cores": lambda: 1}

    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge, training=of(train), evaluating=of(judge),
                           own=(lambda: (seen["own"], 0.0), lambda: seen["wall"]))  # the process's own show the same time passing
    assert seen.get("done")
    if gain.startswith("300"):
        assert found.valid and found.training.outcome.cpu_ms == 2300 and found.evaluation.outcome.cpu_ms == 1800
    else:
        assert not found.valid and found.reason == "training:wall_overrun" and found.candidate is None and found.report is None
        assert train.groups == [] and judge.groups == []
    book.close()


# ------------------------------------------------ review 8141363693: only the empty step; nothing called before the copies


def a_flow(seeds=(1, *range(60, 68))):
    from agents.seat_policy import STATION
    from training.cash_flow import FullFlow

    from .test_cash_flow import FUNDING, LINEUP, PLAN

    roles = Roles(seeds, (4, 5), (STATION.id,), ("another",))
    return FullFlow("T", FUNDING, 5, RULES, roles, LINEUP, (201, 202, 203, 204, 205, 206), 0, PLAN, None, None, None, run_id="run-1",
                    trial_id="cash:a", live=lambda run_id, trial_id: True)


NOT_EMPTY = {
    "a flow": lambda: a_flow(),
    "a flow of eight": lambda: a_flow((1, *range(60, 67))),
    "a flow's step": lambda: a_flow()._step,
    "a flow's step in a partial": lambda: functools.partial(a_flow()._step),
    "a flow's way in": lambda: a_flow().run,
    "the empty step in a partial": lambda: functools.partial(empty_training),
    "a function round the empty step": lambda: (lambda *args: empty_training(*args)),
    "another function": lambda: (lambda request, seeds, opponents, permit: 0),
    "no function": lambda: 0,
    "none, said outright": lambda: None,
    "a name": lambda: "empty_training",
}


@pytest.mark.parametrize("phase", ["step", "evaluation_step"])
@pytest.mark.parametrize("how", list(NOT_EMPTY))
def test_a_step_that_is_not_the_empty_callback_itself_is_refused_before_anything_is_registered(path, fixture, phase, how):
    """Reviews 8139590773, 8141363693: with a flow of nine seeds - or its bound method, or a partial of it - the
    training's eight permits were given, the flow stayed open with nothing stored, and a report was made."""
    book = TrialBook(path)
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    given = NOT_EMPTY[how]()
    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge, **{phase: given})
    assert found == Drill(False, ("training" if phase == "step" else "evaluation") + ":step_not_empty")
    assert train.groups == [] and judge.groups == [] and book.started_once() == []
    assert book._db.execute("SELECT name FROM sqlite_master WHERE name = 'run'").fetchall() == []  # nothing registered: no table yet
    flow = getattr(given, "__self__", None) or getattr(given, "func", None) or given
    if hasattr(flow, "permits"):
        assert flow.permits == () and flow.state == "open"
    again, _, _ = rehearse(path, fixture, book, **{phase: empty_training})
    assert again.valid and len(book.started_once()) == 1
    book.close()


FIRST_READ = ("clock", "outer_clock", "outer_meter")
CHANGED = ("the big blind", "the evidence's run, set right", "the evidence's run, set wrong")


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("reader", FIRST_READ)
@pytest.mark.parametrize("what", CHANGED)
def test_what_a_reader_changes_at_its_first_reading_is_not_what_is_scored(path, fixture, journal, reader, what):
    """Review 8141363693: the training's readers were asked before the copies were made; one of them changed the
    manifest's big blind (+300 for +150), another set right an evidence handed in under a wrong run."""
    wanted = manifest(planned=PLANNED, ids=IDS)
    evidence = {"run_id": "wrong" if what == CHANGED[1] else "run-1-evaluation", "runs": judged()}
    done = []

    def change():
        if not done:
            done.append(1)
            if what == CHANGED[0]:
                wanted["bb"] = 100
            else:
                evidence["run_id"] = "run-1-evaluation" if what == CHANGED[1] else "wrong"

    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    meter = continued(path, train.meter)
    readers = {"meter": train.meter, "clock": train.clock, "cores": lambda: 1}
    if reader == "clock":
        readers["clock"] = lambda: (change(), train.clock())[1]
    elif reader == "outer_clock":
        readers["outer_clock"] = lambda: (change(), train.clock())[1]
    else:
        readers.update(meter=meter, outer_meter=lambda: (change(), meter())[1])
    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge, training=readers, manifest=wanted, evaluation=evidence)
    if what == CHANGED[1]:  # handed in wrong: wrong it stays, and nothing is begun
        assert found == Drill(False, "evaluation:evidence_of_another_run") and evidence["run_id"] == "run-1-evaluation"  # set right outside, too late
        assert train.groups == [] and judge.groups == [] and book.started_once() == []
        assert book._db.execute("SELECT name FROM sqlite_master WHERE name = 'run'").fetchall() == []
        evidence["run_id"] = "run-1-evaluation"
        again, _, _ = rehearse(path, fixture, book, manifest=wanted, evaluation=evidence)
        assert again.valid and len(book.started_once()) == 1  # the same names, the same book: nothing of them was spent
    else:
        assert done == [1] and found.valid and found.report["versus"]["incumbent"]["bb100_planned"] == 150
        assert found.training.outcome.hands == 8 and found.evaluation.outcome.hands == 180
    book.close()


def test_no_reader_handed_in_is_asked_before_the_copies_are_made(path, fixture, monkeypatch):
    order = []
    real = drill_module._fixed
    monkeypatch.setattr(drill_module, "_fixed", lambda *args: order.append("copied") or real(*args))
    book = TrialBook(path)
    train = Seen(*[hand(0.25)] * 8)
    meter = continued(path, train.meter)

    def told(name, read):
        return lambda: (order.append(name), read())[1]

    found, _, _ = rehearse(path, fixture, book, train=train,
                           training={"meter": told("meter", meter), "outer_meter": told("outer_meter", meter),
                                     "clock": told("clock", train.clock), "outer_clock": told("outer_clock", train.clock),
                                     "cores": told("cores", lambda: 1)},
                           own=(lambda: (order.append("own meter"), (0.0, 0.0))[1], lambda: (order.append("own clock"), 0.0)[1]))
    assert found.valid and order[:3] == ["own meter", "own clock", "copied"] and set(order[3:7]) == {"outer_meter", "own meter", "outer_clock", "own clock"}
    book.close()


@pytest.mark.parametrize("where", ["_fixed", "_played", "precheck"])
def test_with_the_process_s_own_readers_alone_the_start_is_the_reading_at_the_entry(path, fixture, monkeypatch, where):
    """The lawful default: no meter handed in for the training - the module's own, here a simulated one of the same source."""
    import training.t0_entry as entry_module

    book = TrialBook(path)
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    seen = {"own": 0.0}
    real = getattr(drill_module, where)

    def costly(*args, **more):
        seen.setdefault("done", seen.update(own=0.3))
        return real(*args, **more)

    monkeypatch.setattr(drill_module, where, costly)
    shared = continued(path, lambda: (train.meter()[0] + seen["own"], train.meter()[1]))
    for module in (drill_module, entry_module):
        monkeypatch.setattr(module, "process_meter", shared)
    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge, own=None,
                           training={"clock": train.clock, "cores": lambda: 1})
    assert found.valid and found.training.outcome.cpu_ms == 2300
    book.close()


GONE_BACK = {  # what the training's readers show at their first reading, and after - and how the rehearsal ends
    "the clock, seen 1800.1 s on and then back": ("clock", "training:quota_unknown"),
    "the processor count, seen 0.3 s on and then back": ("meter", "training:meter_went_back"),
    "the children's count, seen 0.3 s on and then back": ("children", "training:meter_went_back"),
    "neither gone back": (None, None),
}


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("how", list(GONE_BACK))
def test_a_reading_gone_back_since_the_rehearsal_first_read_it_is_not_hidden_by_the_reckoned_start(path, fixture, monkeypatch, journal, how):
    """Review 8141967673: the start is the first reading set back by what the process's own show was spent - and a
    reader that then showed less than at first was taken for one that had stood still."""
    back, reason = GONE_BACK[how]
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    spent = {"own": 0.0, "children": 0.0, "wall": 0.0}
    real, first = drill_module._fixed, {"meter": True, "clock": True}

    def costly(*args):
        spent.update({"wall": 1800.1} if back == "clock" else {"own": 0.3, "wall": 0.3})
        return real(*args)

    monkeypatch.setattr(drill_module, "_fixed", costly)

    def meter():
        own, children = train.meter()
        if first["meter"] or back is None:  # as the process's own show it; and after, when gone back, as if nothing had been spent
            first["meter"] = False
            return own + spent["own"], children
        return (own, children) if back == "meter" else (own + spent["own"], children - 0.3) if back == "children" \
            else (own + spent["own"], children)

    def clock():
        if first["clock"] or back != "clock":
            first["clock"] = False
            return train.clock() + spent["wall"]
        return train.clock()

    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge, training={"meter": meter, "clock": clock, "cores": lambda: 1},
                           own=(lambda: (spent["own"], 0.0), lambda: spent["wall"]))
    if reason is None:
        assert found.valid and found.training.outcome.cpu_ms == 2300
    else:
        assert not found.valid and found.reason == reason and found.candidate is None and found.report is None
        assert train.groups == [] and judge.groups == [] and book.started_once() == [] and book.trials() == []
    book.close()


RAW = {
    "a list for the pair": lambda pair: list(pair),
    "a flag for the processor count": lambda pair: (True, pair[1]),
    "a flag for the children's": lambda pair: (pair[0], False),
    "a text": lambda pair: "5.0",
    "three numbers": lambda pair: (*pair, 0.0),
    "nothing": lambda pair: None,
}


@pytest.mark.parametrize("how", [*RAW, "a flag for the clock", "a text for the clock"])
def test_a_first_reading_that_is_no_reading_is_not_reckoned_into_one(path, fixture, how):
    """Review 8141967673: `[5.0, 2.0]` came out of the reckoning as a pair, and a flag as a number."""
    book = TrialBook(path)
    train, judge = Seen(*[hand(0.25)] * 8), Seen(*[hand(0.01)] * 180)
    kept = continued(path, train.meter)
    first = {"meter": how in RAW, "clock": how not in RAW}

    def outer_meter():
        if first["meter"]:
            first["meter"] = False
            return RAW[how](kept())
        return kept()

    def outer_clock():
        if first["clock"]:
            first["clock"] = False
            return True if "flag" in how else "1000.0"
        return train.clock()

    found, _, _ = rehearse(path, fixture, book, train=train, judge=judge,
                           training={"meter": kept, "outer_meter": outer_meter, "clock": train.clock, "outer_clock": outer_clock,
                                     "cores": lambda: 1})
    assert not found.valid and found.reason == "training:quota_unknown" and found.candidate is None and found.report is None
    assert train.groups == [] and judge.groups == [] and found.training.halted is False
    assert book.started_once() == [] and book.trials() == []
    again, _, _ = rehearse(path, fixture, book)
    assert again.valid and len(book.started_once()) == 1  # the same names: nothing of them was spent
    book.close()
