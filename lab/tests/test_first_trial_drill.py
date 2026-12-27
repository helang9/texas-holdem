"""CASH-02D: the rehearsal, on a made-up clock, simulated supervisors, a small fixture and an empty training callback.

Issue #1, comment 8132134110. Nothing is trained and no number here is a result.
"""

import copy

import pytest

from agents.seat_policy import PRESSURE
from training.first_trial_drill import FIRST_BUDGET, Drill, drill, empty_training
from training.t0_entry import Plan
from training.trial_guard import Budget, Outcome, TrialBook

from .test_candidate_update import SCHEDULE, TRIAL, checked_of, training
from .test_evaluation_report import LEVEL, first_hand, manifest, runs
from .test_group_supervisor import ROLES, Sim, hand, supervisor

SHA = "c" * 40
BASE = (-200, 300, -100, 0)


@pytest.fixture(scope="module")
def fixture():
    """Four training hands in which the trial is one chip better, and the referee's rows of them, written apart."""
    rows = training(BASE, (-200, 300, -100, 1))
    return rows, checked_of(copy.deepcopy(rows))


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "first.db")


def plans(path, run="run-1"):
    first = Plan("cash", "CASH-02 first small trial", SHA, run, path, first=True, enabled=True)
    return first, Plan("cash", "CASH-02 first small trial", SHA, run + "-evaluation", path, enabled=True)


def rehearse(path, fixture, book, *, train=None, judge=None, name="a", run="run-1", ids=None, evaluation_runs=None, **more):
    rows, checked = fixture
    first, second = plans(path, run)
    train = train if train is not None else Sim(hand(0.5), hand(0.5))
    judge = judge if judge is not None else Sim(hand(2.0))
    ids = ids or {"initial": PRESSURE.changed("open_bps", 5600).id, "incumbent": PRESSURE.id, "candidate": TRIAL.id}
    given = {"parent": PRESSURE, "parameter": "open_bps", "value": 5000, "schedule": SCHEDULE, "checked": checked,
             "partitions": {"training": rows}, "manifest": manifest(ids=ids), "evaluation_plan": second,
             "evaluation_budget": Budget(60, 30),
             "evaluation_runs": evaluation_runs if evaluation_runs is not None
             else runs(first_hand(initial=-800, incumbent=-800, candidate=-200), ids=ids),
             "training_supervisor": supervisor(train, task=first.task, version=SHA, run_id=first.run_id),
             "evaluation_supervisor": supervisor(judge, task=second.task, version=SHA, run_id=second.run_id),
             "training": {"meter": train.meter, "clock": train.clock, "cores": lambda: 1},
             "evaluating": {"meter": judge.meter, "clock": judge.clock, "cores": lambda: 1}, **more}
    return drill(first, book, name, ROLES, **given), train, judge


def test_the_first_trial_is_1800_seconds_of_one_core_or_1000_hands():
    assert FIRST_BUDGET == Budget(1800, 1000) and FIRST_BUDGET.cores == 1


def test_the_empty_callback_asks_before_every_hand_and_trains_none_it_was_not_allowed():
    answers = iter([True, True, False, True])
    assert empty_training(5, (), (), lambda: next(answers)) == 2 and empty_training(0, (), (), lambda: 1 / 0) == 0


def test_a_whole_rehearsal_can_be_followed_from_the_training_to_the_report(path, fixture):
    book = TrialBook(path)
    found, train, judge = rehearse(path, fixture, book)
    assert found.valid and found.reason is None
    assert found.training.outcome == Outcome("completed", "completed", 2, 1000) and found.training.trial_id == "cash:a"
    assert found.candidate == TRIAL.id and '"kept":true' in found.update_text and PRESSURE.id in found.update_text
    assert found.evaluation.outcome == Outcome("completed", "completed", 1, 2000)
    assert found.report["versus"]["incumbent"]["bb100_planned"] == 3 and found.report["verdict"] == "insufficient_evidence"
    # training and evaluation are two runs, both cash, each with its own cost, and one first-trial mark
    assert [(row[0], row[1], row[6]) for row in book.trials()] == [("cash:a", "completed", 1000), ("cash:a-evaluation", "completed", 2000)]
    assert [row[:5] for row in book._db.execute("SELECT * FROM run")] == [
        ("run-1", "CASH-02 first small trial", SHA, "cash", 1), ("run-1-evaluation", "CASH-02 first small trial", SHA, "cash", 0)]
    assert len(book.started_once()) == 1 and found.evaluation.kind_left_ms == 43_200_000 - 3000
    assert len(train.groups) == 3 and len(judge.groups) == 2  # a group for every call, and every hand asked for its permit
    book.close()


def test_the_training_stops_at_a_thousand_hands_or_at_1800_seconds_whichever_comes_first(path, fixture, tmp_path):
    book = TrialBook(path)
    found, train, _ = rehearse(path, fixture, book, train=Sim(*[hand(0.5)] * 1200))
    assert found.valid and found.training.outcome == Outcome("stopped", "hand_limit", 1000, 500_000) and len(train.groups) == 1000
    book.close()
    other = str(tmp_path / "other.db")
    book = TrialBook(other)
    found, train, _ = rehearse(other, fixture, book, train=Sim(*[hand(4.0)] * 1200))
    assert found.valid and found.training.outcome.code == "cpu_limit" and found.training.outcome.cpu_ms <= 1_800_000
    assert found.training.outcome.hands < 1000 and len(train.groups) == found.training.outcome.hands
    book.close()


STOPPED_AT = {
    "the training fails": ({"train": Sim(hand(0.5), [("ask",), ("spend", 0.5, 0.5), ("raise",)])}, "training:step_failed"),
    "the training's group is not seen to stop": ({"train": Sim([("ask",), ("child", True), ("spend", 9.0, 9.0)])},
                                                 "training:group_not_stopped"),
    "the training's use is not known": ({"train": Sim(hand(0.5), blind=True)}, "training:supervisor_failed"),
    "isolation not shown": ({"train": Sim(hand(0.5), lacking=("no_network",))}, "training:supervisor_missing"),
    "two cores": ({"training": {"cores": lambda: 2}}, None),
    "a training record is missing": ({"partitions": "drop"}, "snapshot:record_incomplete"),
    "a checked row is missing": ({"checked": "drop"}, "snapshot:checked_incomplete"),
    "an evaluation record among the training": ({"partitions": "mix"}, "snapshot:not_training"),
    "the manifest names another candidate": ({"ids": "other"}, "freeze:not_the_frozen_snapshot"),
    "the evaluation fails": ({"judge": Sim([("ask",), ("spend", 0.5, 0.5), ("raise",)])}, "evaluation:step_failed"),
    "the evaluation runs into its limit": ({"judge": Sim(*[[("ask",), ("spend", 100.0, 100.0), ("return", 1)]] * 3)},
                                           "evaluation:cpu_limit"),
    "an evaluation run is missing": ({"evaluation_runs": "drop"}, "report:manifest_not_met"),
    "an evaluation run was cut short": ({"evaluation_runs": "cut"}, "report:run_truncated"),
}


@pytest.mark.parametrize("how", list(STOPPED_AT))
def test_a_stage_that_is_not_whole_stops_the_rehearsal_keeps_what_there_is_and_gives_no_score(path, fixture, how):
    more, reason = copy.copy(STOPPED_AT[how][0]), STOPPED_AT[how][1]
    rows, checked = fixture
    ids = {"initial": PRESSURE.changed("open_bps", 5600).id, "incumbent": PRESSURE.id, "candidate": TRIAL.id}
    if more.get("partitions") == "drop":
        more["partitions"] = {"training": rows[:-1]}
    elif more.get("partitions") == "mix":
        more["partitions"] = {"training": [*rows[:-1], {**rows[-1], "partition": "evaluation"}]}
    if more.get("checked") == "drop":
        more["checked"] = checked[:-1]
    if more.get("ids") == "other":
        more["ids"] = {**ids, "candidate": PRESSURE.changed("open_bps", 4800).id}
    if more.get("evaluation_runs") in ("drop", "cut"):
        judged = runs(LEVEL, ids=ids)
        more["evaluation_runs"] = judged[:-1] if more["evaluation_runs"] == "drop" else [*judged[:-1], {**judged[-1], "status": "truncated"}]
    if "training" in more:
        sim = Sim(hand(0.5))
        more = {"train": sim, "training": {"meter": sim.meter, "clock": sim.clock, **more["training"]}}
    book = TrialBook(path)
    found, _, judge = rehearse(path, fixture, book, **more)
    assert type(found) is Drill and found.valid is False and found.report is None  # never a score
    assert reason is None or found.reason == reason
    stage = found.reason.split(":")[0]
    assert (found.training is not None) and (found.update_text is not None) == (stage in ("freeze", "evaluation", "report"))
    assert (found.evaluation is not None) == (stage in ("evaluation", "report"))
    if stage in ("training", "snapshot", "freeze"):
        assert judge.groups == []  # nothing is evaluated that was not trained, updated and frozen whole
    book.close()


@pytest.mark.parametrize("first", ["the training fails", "the evaluation fails", "a training record is missing", "it went through"])
@pytest.mark.parametrize("again", [{}, {"name": "b"}, {"run": "run-2"}, {"name": "b", "run": "run-2"}])
def test_after_a_failure_an_interruption_or_a_success_the_first_trial_is_not_started_again(path, fixture, first, again):
    book = TrialBook(path)
    rehearse(path, fixture, book, **({} if first == "it went through" else copy.copy(STOPPED_AT[first][0])
                                     if "record" not in first else {"partitions": {"training": fixture[0][:-1]}}))
    kept, marks = book.trials(), book.started_once()
    book.close()
    book = TrialBook(path)  # reopened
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
    found, train, judge = rehearse(path, fixture, book, name="b", run="run-2")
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
                  partitions={"training": rows}, manifest=manifest(), evaluation_plan=second, evaluation_budget=Budget(60, 30),
                  evaluation_runs=[])
    assert found == Drill(False, reason) and book.trials() == []
    book.close()
