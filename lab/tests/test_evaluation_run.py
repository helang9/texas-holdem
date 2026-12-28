"""CASH-03C: the locked evaluation really played - a made-up manifest, 90 runs of two hands, one registration.

Issue #1, plan 8142605557. One group for each of the five lineups, three
arms, six starting seats, two hands a run: 90 tables, 180 hands, 180 permits.
The settling is the stand-in of test_cash_scenarios.py; the entry and its
book are real. The figures are what these fixed hands give and mean nothing
about any snapshot's worth.
"""

import copy
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agents.seat_policy import PRESSURE
from training import cash_flow
from training.cash_flow import FlowError
from training.cash_sources import derive
from training.evaluation_report import ARMS, LINEUPS, report
from training.evaluation_run import EvaluationRun, evaluated, tables
from training.hand_evidence import BadEvidence
from training.t0_entry import Plan, run_in_progress
from training.trial_guard import Budget, Roles, TrialBook

from .test_cash_scenarios import SHA, Inside, check, settle
from .test_referee_record import RULES

pytestmark = pytest.mark.usefixtures("stand_in_books")

ROOT = 11
CANDIDATE = PRESSURE.changed("open_bps", 2000)  # 5000 plays these 180 hands exactly as its parent does: no check of the arms
SNAPSHOTS = {"initial": PRESSURE, "incumbent": PRESSURE, "candidate": CANDIDATE}  # initial and incumbent alike: an A/A inside
TRAINING = (4, 5)  # the other partition's seeds, which the evaluation keeps clear of


def manifest(hands=2, **change):
    return {"root": ROOT, "bb": 200, "buy_in": 20000, "principal": 500000, "planned_hands": hands,
            "snapshots": {arm: one.id for arm, one in SNAPSHOTS.items()}, "groups": {lineup: [0] for lineup in LINEUPS}, **change}


def plans(count=90):
    return [SimpleNamespace(session_id=f"E-{n}", seats=tuple((seat, f"E-{n}-P{seat}") for seat in range(6)), first_hand_seq=2)
            for n in range(count)]


def roles_of(given=None, snapshots=SNAPSHOTS):
    laid = tables(given or manifest(), snapshots, RULES, plans())
    seeds = tuple(dict.fromkeys(seed for one in laid for seed in one["seeds"]))
    beside = tuple(sorted({frozen.id for five in LINEUPS.values() for frozen in five}))
    return Roles(seeds, TRAINING, beside, ("trained-against",))


def entry(path):
    return Plan("cash", "CASH-03 evaluation", SHA, "run-e", path, enabled=True)


def ran(tmp_path, given=None, roles=None, chunk=180, cost=0.01, budget=None, name="t0.db", snapshots=SNAPSHOTS, given_plans=None):
    given = manifest() if given is None else given
    path = str(tmp_path / name)
    made = EvaluationRun(given, snapshots, RULES, plans() if given_plans is None else given_plans,
                         roles_of(given, snapshots) if roles is None else roles, [(None, None)] * 90, None, run_id="run-e",
                         trial_id="cash:e", live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book, inside = TrialBook(path), Inside(cost)
    inside.task, inside.run_id = "CASH-03 evaluation", "run-e"
    try:
        with patch.object(cash_flow, "settle_run", settle), patch.object(cash_flow, "check_session", check):
            record = made.run(entry(path), book, "e", budget or Budget(60, 180), supervisor=inside, meter=inside.meter,
                              outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1, chunk=chunk)
    finally:
        book.close()
    return record, made, inside, path


def expected(path, **change):
    return {"entry": entry(path), "run_id": "run-e", "trial_id": "cash:e", "manifest": manifest(), "snapshots": SNAPSHOTS, "rules": RULES,
            "plans": plans(), **change}


@pytest.fixture(scope="module")
def whole(tmp_path_factory):
    record, made, inside, path = ran(tmp_path_factory.mktemp("evaluation"))
    return record, made, inside, path, evaluated(made, expected(path))


def test_the_locked_design_is_ninety_tables_of_two_hands_in_a_fixed_order():
    laid = tables(manifest(), SNAPSHOTS, RULES, plans())
    assert len(laid) == 90 and sum(len(one["seeds"]) for one in laid) == 180
    assert [one["key"] for one in laid[:4]] == [("tight_weak", 0, 0, "initial"), ("tight_weak", 0, 0, "incumbent"),
                                                ("tight_weak", 0, 0, "candidate"), ("tight_weak", 0, 1, "initial")]
    assert len({one["table"] for one in laid}) == 90 and len({seed for one in laid for seed in one["seeds"]}) == 10
    for lineup in LINEUPS:
        group = [one for one in laid if one["key"][0] == lineup]
        assert len(group) == 18 and len({one["seeds"] for one in group}) == 1  # one order of deals for a whole group
        assert group[0]["seeds"] == tuple(derive(ROOT, "evaluation", lineup, 0, "deal", n).seed for n in (1, 2))
        for one in group:
            _, _, seat, arm = one["key"]
            assert one["lineup"][seat] == SNAPSHOTS[arm] and one["hero"] == seat
            assert [frozen for number, frozen in enumerate(one["lineup"]) if number != seat] == list(LINEUPS[lineup])
            assert one["streams"][seat] == derive(ROOT, "evaluation", lineup, 0, "tested", seat).seed
        for seat in range(6):  # the arms of a starting seat: the same streams, the same opponents
            arms = [one for one in group if one["key"][2] == seat]
            assert len({one["streams"] for one in arms}) == 1 and [one["key"][3] for one in arms] == list(ARMS)
    every = [seed for one in laid[::3] for seed in one["streams"]] + [seed for one in laid[::18] for seed in one["seeds"]]
    assert len(set(every)) == len(every) == 30 * 6 + 10  # no source's seed twice


def test_the_whole_evaluation_is_one_registration_and_one_permit_a_hand(whole):
    record, made, _, path, _ = whole
    assert record.outcome.hands == 180 and record.halted is False and record.over is False and made.state == "settled"
    assert made.permits == tuple(number for number in range(1, 91) for _ in range(2)) and made.done == 90
    book = TrialBook(path)
    try:
        assert [row[0] for row in book.trials()] == ["cash:e"]
    finally:
        book.close()


def test_the_records_are_the_tables_own_and_the_report_scores_them(whole):
    _, made, _, _, (found, records) = whole
    assert len(records) == 90 and found["calibrated"] is False and found["verdict"] == "insufficient_evidence"
    assert report(manifest(), copy.deepcopy(records)) == found
    for record, flow, one in zip(records, made.flows, made.tables, strict=True):
        hands, _ = flow.evidence
        seat = record["start_seat"]
        assert (record["lineup"], record["group"], seat, record["arm"]) == one["key"] and record["status"] == "complete"
        assert [net for _, net in record["hands"]] == [hand["report"]["net"][seat] for hand in hands]
        assert record["hands"][0][0] == 20000 and [hand["seed"] for hand in hands] == list(one["seeds"])
        assert hands[0]["stacks"] == [20000] * 6 and flow.built["marks"][seat] != ""  # a new table, new agents
        assert record["tested_stream"] >> 1 == one["streams"][seat] and record["deal_source"] == one["group_source"].derived


def test_two_arms_that_hold_one_snapshot_play_hand_for_hand_alike(whole):
    """A/A inside the design: the initial and the incumbent are the same snapshot here."""
    _, made, _, _, (found, records) = whole
    for at in range(0, 90, 3):
        initial, incumbent = records[at], records[at + 1]
        assert initial["hands"] == incumbent["hands"] and (initial["raises"], initial["raise_opportunities"]) == (
            incumbent["raises"], incumbent["raise_opportunities"])
        (a, talk_a), (b, talk_b) = made.flows[at].evidence, made.flows[at + 1].evidence
        assert talk_a == talk_b and [hand["report"] for hand in a] == [hand["report"] for hand in b]
    assert found["arms"]["initial"] == found["arms"]["incumbent"]


def test_the_six_starting_seats_of_a_group_are_dealt_the_same_cards(whole):
    _, made, _, _, _ = whole
    """The same deck for the six starting seats and three arms of a group. A hand that ends sooner shows less of
    its board: what each table saw is the beginning of the longest one seen."""
    shown = 0
    for at in range(0, 90, 18):
        for hand in range(2):
            boards = [made.flows[at + n].evidence[0][hand]["report"]["board"] for n in range(18)]
            longest = max(boards, key=len)
            assert all(board == longest[:len(board)] for board in boards)
            shown += len(longest) > 0
    assert shown >= 5  # and boards were seen: the comparison is not of nothing


def test_the_same_evaluation_run_again_gives_the_same_records_and_report(tmp_path, whole):
    _, made, _, path = ran(tmp_path, chunk=7)
    assert evaluated(made, expected(path)) == whole[4]


PLANS = {
    "another root": lambda path: expected(path, manifest=manifest(root=12)),
    "another candidate": lambda path: expected(path, snapshots={**SNAPSHOTS, "candidate": PRESSURE.changed("open_bps", 5100)},
                                               manifest=manifest(snapshots={**manifest()["snapshots"],
                                                                            "candidate": PRESSURE.changed("open_bps", 5100).id})),
    "another principal": lambda path: expected(path, manifest=manifest(principal=40000)),
    "another group": lambda path: expected(path, manifest=manifest(groups={**manifest()["groups"], "tight_weak": [1]})),
    "three hands planned": lambda path: expected(path, manifest=manifest(hands=3)),
    "a snapshot that is not the manifest's": lambda path: expected(path, snapshots={**SNAPSHOTS, "candidate": PRESSURE}),
    "another entry plan": lambda path: expected(str(path) + "x"),
    "another run": lambda path: expected(path, run_id="run-f"),
    "the plans the other way round": lambda path: expected(path, plans=plans()[::-1]),
    "a plan short": lambda path: expected(path, plans=plans(89)),
}


@pytest.mark.parametrize("how", list(PLANS))
def test_the_records_are_given_only_under_the_plan_the_run_was_made_with(whole, how):
    _, made, _, path, _ = whole
    with pytest.raises(BadEvidence):
        made.verified_records(PLANS[how](path))


def test_a_talk_or_a_hand_changed_after_the_run_gives_no_records(tmp_path):
    _, made, _, path = ran(tmp_path)
    assert made.flows[0]._talks[0] != made.flows[18]._talks[0]  # two lineups: two conversations
    kept = made.flows[18]._talks[0]
    made.flows[18]._talks[0] = made.flows[0]._talks[0]
    with pytest.raises(BadEvidence):
        made.verified_records(expected(path))
    made.flows[18]._talks[0] = kept
    assert len(made.verified_records(expected(path))[0]) == 90
    made.flows[0]._hands[0], made.flows[18]._hands[0] = made.flows[18]._hands[0], made.flows[0]._hands[0]
    with pytest.raises(BadEvidence):
        made.verified_records(expected(path))


def test_an_evaluation_stopped_short_or_gone_over_gives_no_records(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    record, made, _, path = ran(tmp_path / "a", budget=Budget(60, 179))
    assert record.outcome.hands == 179 and made.done == 89 and len(made.permits) == 179
    with pytest.raises(BadEvidence) as raised:
        made.verified_records(expected(path))
    assert raised.value.code == "run_not_settled"
    record, made, _, path = ran(tmp_path / "b", cost=61.0)
    assert made.state == "settled" and record.outcome.code == "cpu_overrun"
    with pytest.raises(BadEvidence) as raised:
        made.verified_records(expected(path))
    assert raised.value.code == "run_not_whole"


def refused(tmp_path, code, **how):
    record, made, inside, _ = ran(tmp_path, **how)
    assert made.permits == () and made.done == 0 and record.outcome.hands == 0 and inside.calls == [code]


def test_a_design_that_is_not_the_locked_one_starts_nothing(tmp_path):
    for n, (code, how) in enumerate((
            ("bad_manifest", {"given": manifest(groups={"tight_weak": [0]}), "roles": roles_of()}),
            ("bad_manifest", {"snapshots": {**SNAPSHOTS, "candidate": PRESSURE}, "roles": roles_of()}),
            ("bad_manifest", {"given": manifest(bb=100), "roles": roles_of()}),
            ("bad_manifest", {"given_plans": plans(89)}),
            ("schedule_differs", {"roles": Roles(roles_of().train_seeds[::-1], TRAINING, roles_of().train_opponents, ("x",))}),
            ("opponents_differ", {"roles": Roles(roles_of().train_seeds, TRAINING, roles_of().train_opponents[:-1], ("x",))}),
            ("bad_books", {"given_plans": [plans()[0]] * 90}))):
        refused(tmp_path, code, name=f"{n}.db", **how)


def test_a_seed_the_training_uses_or_two_seeds_alike_start_nothing(tmp_path, monkeypatch):
    from training import cash_sources

    laid = tables(manifest(), SNAPSHOTS, RULES, plans())
    stream = laid[40]["streams"][2]
    refused(tmp_path, "source_shared", roles=Roles(roles_of().train_seeds, (4, stream), roles_of().train_opponents, ("x",)), name="a.db")
    real = cash_sources.source
    pairs = {("evaluation", ("tight_weak", 0, "deal", 2)): 2, ("evaluation", ("strong_baseline", 0, "opponent", 3, 1)): 3}
    monkeypatch.setattr(cash_sources, "source", lambda root, purpose, *path: pairs.get((purpose, path), real(root, purpose, *path)))
    made = EvaluationRun(manifest(), SNAPSHOTS, RULES, plans(), roles_of(), [(None, None)] * 90, None, run_id="run-e", trial_id="cash:e",
                         live=lambda *_: True)
    asked = []
    with pytest.raises(FlowError) as raised:
        made._step(1, roles_of().train_seeds, roles_of().train_opponents, lambda: asked.append(1) or True)
    assert raised.value.code == "source_collision" and asked == []


def test_an_evaluation_gives_records_and_not_training_evidence(whole):
    _, made, _, path, _ = whole
    with pytest.raises(FlowError):
        made.verified_evidence(expected(path))


def test_the_candidate_really_plays_otherwise_somewhere_and_the_report_shows_what_was_observed(whole):
    """Not a claim about the snapshot: only that the arms are not one arm thrice, and that nothing is called a result."""
    _, _, _, _, (found, records) = whole
    differing = [at for at in range(0, 90, 3) if records[at + 2]["hands"] != records[at]["hands"]]
    assert len(differing) == 23, "a candidate that never plays otherwise shows nothing of the wiring between the arms"
    assert set(found["arms"]) == set(ARMS) and found["versus"]["incumbent"] == found["versus"]["initial"]
    assert found["calibrated"] is False and found["verdict"] == "insufficient_evidence"


# ------------------------------------------------------------------ the tested seat runs out (review 8144974326)

BUSTING = (18, 19, 20)  # loose_aggressive / 0 / seat 0, the three arms: the tested seat loses its 20000 in the first hand


@pytest.fixture(scope="module")
def short_of_one(tmp_path_factory):
    """The same design on a principal of 39999: a seat that loses its buy-in has 19999 off the table."""
    given = manifest(principal=39999)
    record, made, inside, path = ran(tmp_path_factory.mktemp("short"), given=given)
    return record, made, inside, path, given, evaluated(made, expected(path, manifest=given))


def test_a_tested_seat_that_runs_out_is_busted_with_its_net_frozen_and_no_permit_for_a_hand_never_dealt(short_of_one):
    record, made, inside, _, given, (found, records) = short_of_one
    busted = [at for at, one in enumerate(records) if one["status"] == "busted"]
    assert len(busted) == 10 and set(BUSTING) <= set(busted)
    assert record.outcome.status == "completed" and record.outcome.hands == 170 and len(made.permits) == 170 and made.done == 90
    assert inside.calls == [170, 0] and record.over is False and record.halted is False
    for at, (one, flow) in enumerate(zip(records, made.flows, strict=True)):
        if at in busted:
            assert one["hands"] == [[20000, -20000]] and flow.busted == 1 and flow.permits == (1,)
            assert len(flow.evidence[0]) == 1 and flow.state == "settled"  # frozen: 19999 off the table, nothing on it
        else:  # every other trajectory as planned
            assert one["status"] == "complete" and len(one["hands"]) == 2 and flow.busted is None and flow.permits == (1, 2)
    assert found["scored"] is True and report(given, copy.deepcopy(records)) == found
    assert found["arms"]["initial"]["bust"] == found["arms"]["incumbent"]["bust"] > 0
    assert found["arms"]["initial"]["completion"] < 1
    # The planned hands stay the denominator: the same net over more hands than were played.
    assert found["arms"]["initial"]["bb100_planned"] != found["arms"]["initial"]["bb100_played"]


def test_the_busted_table_is_the_reviewed_one(short_of_one):
    _, made, _, _, _, (_, records) = short_of_one
    one, flow = records[18], made.flows[18]
    assert (one["lineup"], one["group"], one["start_seat"], one["arm"]) == ("loose_aggressive", 0, 0, "initial")
    hand = flow.evidence[0][0]
    assert (hand["seed"], hand["button"]) == (432334119252509067, 5) and made.tables[18]["seeds"][1] == 1825242794715062172
    assert hand["report"]["net"][0] == -20000 and made.tables[18]["funding"][0] == (39999, 20000)
    assert all(pair == (40000, 20000) for pair in made.tables[18]["funding"][1:])  # an opponent has a buy-in for every hand


def test_with_exactly_a_buy_in_left_the_seat_buys_in_again_and_the_run_is_complete(tmp_path):
    given = manifest(principal=40000)
    record, made, _, path = ran(tmp_path, given=given)
    found, records = evaluated(made, expected(path, manifest=given))
    assert record.outcome.hands == 180 and all(one["status"] == "complete" for one in records) and found["arms"]["initial"]["bust"] == 0
    for at in BUSTING:
        assert records[at]["hands"][0] == [20000, -20000] and records[at]["hands"][1][0] == 20000  # it brought another buy-in
        assert made.flows[at].evidence[0][1]["stacks"][0] == 20000 and made.flows[at].busted is None


def test_a_last_hand_that_leaves_nothing_is_a_complete_run(tmp_path):
    """One hand planned, on a principal of one buy-in: the seat loses it all in the hand that was the last anyway."""
    given = manifest(hands=1, principal=20000)
    record, made, _, path = ran(tmp_path, given=given, budget=Budget(60, 90))
    found, records = evaluated(made, expected(path, manifest=given))
    assert record.outcome.hands == 90 and len(made.permits) == 90
    for at in BUSTING:
        assert records[at]["status"] == "complete" and records[at]["hands"] == [[20000, -20000]] and made.flows[at].busted is None
    assert found["arms"]["initial"]["bust"] == 0 and found["arms"]["initial"]["completion"] == 1


def test_a_table_cut_short_where_the_tested_seat_had_not_run_out_gives_no_records(short_of_one, tmp_path):
    """The difference between running out and being cut short is in the chips, not in the count of hands."""
    given = manifest(principal=39999)
    _, made, _, path = ran(tmp_path, given=given)
    assert len(made.verified_records(expected(path, manifest=given))[0]) == 90
    flow = made.flows[0]  # a table whose tested seat had chips after its first hand
    assert flow.busted is None and flow.evidence[0][0]["report"]["stacks"][0] > 0
    kept = flow._hands.pop(), flow._talks.pop(), flow._permits.pop()
    with pytest.raises(BadEvidence):
        made.verified_records(expected(path, manifest=given))
    flow._hands.append(kept[0])
    flow._talks.append(kept[1])
    flow._permits.append(kept[2])
    assert len(made.verified_records(expected(path, manifest=given))[0]) == 90
    # And a busted table said to have had its second hand: the hand of another table put after its first.
    made.flows[18]._hands.append(made.flows[21].evidence[0][1])
    made.flows[18]._talks.append(made.flows[21].evidence[1][1])
    with pytest.raises(BadEvidence):
        made.verified_records(expected(path, manifest=given))


def test_run_evidence_takes_a_short_run_only_where_the_tested_seat_alone_could_not_pay(short_of_one):
    from training.hand_evidence import run_evidence

    _, made, _, _, _, _ = short_of_one
    one, flow = made.tables[18], made.flows[18]
    wanted = {"run_id": "run-e", "trial_id": "cash:e", **{key: one[key] for key in (
        "table", "funding", "button", "rules", "seeds", "lineup", "streams", "hero", "plan")}}
    assert len(run_evidence({**wanted, "hero_may_bust": True}, *flow.evidence, flow.result, flow.built)[0]) == 1
    for plan in (wanted, {**wanted, "hero_may_bust": 1}):  # not said to be an evaluation: a short run is not whole
        with pytest.raises(BadEvidence) as raised:
            run_evidence(plan, *flow.evidence, flow.result, flow.built)
        assert raised.value.code == "run_not_whole"


def test_a_table_s_permits_changed_after_the_settling_give_no_records(tmp_path):
    """Review 8145483454: table 19's (1, 2) made (1, 1) with all else as it was - the very same report."""
    _, made, _, path = ran(tmp_path)
    assert len(made.verified_records(expected(path))[0]) == 90
    for forged in ([1, 1], [2, 1], [True, 2], [1], [1, 2, 3], []):
        kept, made.flows[18]._permits = made.flows[18]._permits, forged
        with pytest.raises(BadEvidence) as raised:
            made.verified_records(expected(path))
        assert raised.value.code == "permits_differ", forged
        made.flows[18]._permits = kept
    for change in (lambda: made._permits.__setitem__(0, True), lambda: made._permits.__setitem__(slice(0, 2), [2, 1]),
                   lambda: setattr(made, "_done", 89)):
        kept, done = list(made._permits), made._done
        change()
        with pytest.raises(BadEvidence):
            made.verified_records(expected(path))
        made._permits, made._done = kept, done
    assert len(made.verified_records(expected(path))[0]) == 90


def test_a_busted_table_s_one_permit_is_one_and_a_second_is_a_permit_too_many(short_of_one, tmp_path):
    given = manifest(principal=39999)
    _, made, _, path = ran(tmp_path, given=given)
    assert made.flows[18].permits == (1,) and len(made.verified_records(expected(path, manifest=given))[0]) == 90
    made.flows[18]._permits.append(2)
    with pytest.raises(BadEvidence) as raised:
        made.verified_records(expected(path, manifest=given))
    assert raised.value.code == "permits_differ"


def test_a_trial_nobody_ran_in_the_book_gives_no_report(tmp_path):
    """Review 8145483454: cash:e's row copied under another name - 180 more hands charged that no run had."""
    import shutil
    import sqlite3

    _, made, _, path = ran(tmp_path)
    found = evaluated(made, expected(path))
    shutil.copy(path, path + ".kept")
    for sql in ("INSERT INTO trial SELECT 'cash:z', state, code, budget_cpu_seconds, budget_hands, hands, cpu_ms FROM trial",
                "INSERT INTO trial SELECT 'cash:z', 'unknown', code, budget_cpu_seconds, budget_hands, hands, cpu_ms FROM trial",
                "INSERT INTO tail VALUES ('run-9', 0, 0, 0)", "INSERT INTO handover VALUES ('run-9', 1.25, 0, 60000)"):
        db = sqlite3.connect(path)
        assert db.execute(sql).rowcount == 1
        db.commit()
        db.close()
        with pytest.raises(BadEvidence):
            evaluated(made, expected(path))
        shutil.copy(path + ".kept", path)
        assert evaluated(made, expected(path)) == found
