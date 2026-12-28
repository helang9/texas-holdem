"""CASH-02D: the rehearsal, on a made-up clock, simulated supervisors, small fixtures and callbacks that do nothing.

Issue #1, comments 8132134110 and 8133506119. Nothing is trained and no number here is a result.
"""

import copy
import json

import pytest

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


def rehearse(path, fixture, book, *, train=None, judge=None, name="a", run="run-1", second=None, roles=ROLES, **more):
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
        book = TrialBook(path + str(len(str(change))) + str(abs(hash(str(change)))))
        found, train, judge = rehearse(path, given, book, schedule=schedule)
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
        found, train, _ = rehearse(path, fixture, book, roles=Roles((1, 2, 3), (ROOT, seed), ("station-a",), ("station-b",)))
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
    found, train, _ = rehearse(path, fixture, book, train=Seen(*[hand(225.0)] * 8))  # 8 x 225 s: the 1800 seconds to the last
    assert found.training.outcome.hands == 8 and book.trials()[0][5] == 8 and book.trials()[0][6] == 1_800_000
    assert found.training.outcome.status in ("completed", "stopped") and found.valid and found.reason is None
    assert all(group.answers == [True] for group in train.groups[:8])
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


NOT_NEW = {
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
                                     ("run-1-evaluation", SHA, "cash", 0, "cash:a-evaluation", "cleared")]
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
