"""CASH-03C on real books: the whole synthetic manifest - 90 tables, each with a store and a ledger of its own.

Review 8144974326. Skipped where the batch path's dependencies (#51, #20, #4)
are not in the branch. The entry and its book are real; the supervisor and
the meter are the stand-ins of test_cash_scenarios.py.
"""

import pytest

cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")
pytest.importorskip("database.hand_store", reason="database/hand_store.py of #51 is not in this branch")
FeedPlan = pytest.importorskip("database.cash_feed", reason="database/cash_feed.py of #20 is not in this branch").FeedPlan

from dataclasses import replace
from types import SimpleNamespace

from training.evaluation_run import EvaluationRun, evaluated, tables
from training.hand_evidence import BadEvidence, run_evidence
from training.t0_entry import run_in_progress
from training.trial_guard import Budget, TrialBook

from .test_cash_scenarios import Inside
from .test_evaluation_run import BUSTING, SNAPSHOTS, entry, manifest, plans, roles_of
from .test_referee_ledger_store import RULES as FEED_RULES
from .test_referee_rebuy_ledger_store import fresh
from .test_referee_record import RULES
from .test_referee_submit_store import opened


def feed_plans(given):
    laid = tables(given, SNAPSHOTS, RULES, plans())
    return [FeedPlan(f"E-{n}", one["table"], len(one["seeds"]), FEED_RULES, tuple((seat, f"E-{n}-P{seat}") for seat in range(6)), 2)
            for n, one in enumerate(laid)]


def ran(tmp_path, given, journal="DELETE", chunk=7):
    books = []
    for n in range(90):
        (tmp_path / f"books-{n}").mkdir()
        src, dst = fresh(tmp_path / f"books-{n}", journal)
        books.append((opened(src), cl.CashLedger(dst)))
    path, feeds = str(tmp_path / "t0.db"), feed_plans(given)
    made = EvaluationRun(given, SNAPSHOTS, RULES, feeds, roles_of(given), books, cl, run_id="run-e", trial_id="cash:e",
                         live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book, inside = TrialBook(path), Inside(0.01)
    inside.task, inside.run_id = "CASH-03 evaluation", "run-e"
    wanted = {"entry": entry(path), "run_id": "run-e", "trial_id": "cash:e", "manifest": given, "snapshots": SNAPSHOTS, "rules": RULES,
              "plans": feeds}
    try:
        record = made.run(entry(path), book, "e", Budget(60, 180), supervisor=inside, meter=inside.meter,
                          outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1, chunk=chunk)
        try:
            found = evaluated(made, wanted)
        except BadEvidence as failed:
            found = failed.code
        return record, made, found, wanted
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()


def test_the_whole_manifest_on_real_books_gives_its_records_with_the_real_ledger_s_numbering(tmp_path):
    """The reviewed case: 90 tables settled, 180 permits - and `settled_differs` at the first table with a rebuy."""
    record, made, found, _ = ran(tmp_path, manifest())
    assert record.outcome.hands == 180 and made.state == "settled" and len(made.permits) == 180
    report, records = found
    assert len(records) == 90 and report["scored"] is True and report["verdict"] == "insufficient_evidence"
    for at in range(0, 90, 3):  # the A/A inside the design, on real books
        assert records[at]["hands"] == records[at + 1]["hands"] and made.flows[at].evidence[1] == made.flows[at + 1].evidence[1]
    rebought = 0
    for at, flow in enumerate(made.flows):
        hands = flow.evidence[0]
        for seat, score in enumerate(flow.result.scores):
            again = hands[0]["report"]["stacks"][seat] == 0
            rebought += again
            assert [n for n, _ in score.equity_cents] == ([0, 2, 4] if again else [0, 2, 3]), (at, seat)
    assert rebought > 3  # several seats, the tested one among them: table 18's seat 0
    assert [n for n, _ in made.flows[18].result.scores[0].equity_cents] == [0, 2, 4]
    assert made.flows[18].result.scores[0].equity_cents[1:] == ((2, 480000), (4, 480000 + records[18]["hands"][1][1]))
    # The same answer with the seat's hands numbered in a row is not the ledger's.
    flow, one = made.flows[18], made.tables[18]
    plan = {"run_id": "run-e", "trial_id": "cash:e", "hero_may_bust": True, **{key: one[key] for key in (
        "table", "funding", "button", "rules", "seeds", "lineup", "streams", "hero", "plan")}}
    scores = (replace(flow.result.scores[0], equity_cents=tuple((min(n, 3), cents) for n, cents in flow.result.scores[0].equity_cents)),
              *flow.result.scores[1:])
    assert run_evidence(plan, *flow.evidence, flow.result, flow.built)
    with pytest.raises(BadEvidence) as raised:
        run_evidence(plan, *flow.evidence, SimpleNamespace(ok=True, scores=scores, rake_cents=flow.result.rake_cents), flow.built)
    assert raised.value.code == "settled_differs"


@pytest.mark.parametrize("journal, principal, busted", [("DELETE", 39999, True), ("WAL", 40000, False)])
def test_on_real_books_a_seat_with_19999_left_is_busted_and_one_with_a_buy_in_left_plays_on(tmp_path, journal, principal, busted):
    given = manifest(principal=principal)
    record, made, found, _ = ran(tmp_path, given, journal)
    report, records = found
    assert made.state == "settled" and report["scored"] is True and len(records) == 90
    out = [at for at, one in enumerate(records) if one["status"] == "busted"]
    assert record.outcome.hands == 180 - len(out) == len(made.permits)
    if not busted:
        assert out == [] and all(records[at]["hands"][1][0] == 20000 for at in BUSTING)
        return
    assert set(BUSTING) <= set(out) and len(out) == 10
    for at in out:  # settled as the one hand it had; frozen at 19999; the planned two stay the denominator
        flow = made.flows[at]
        seat = records[at]["start_seat"]
        assert records[at]["hands"] == [[20000, -20000]] and flow.busted == 1 and flow.permits == (1,)
        assert flow.result.scores[seat].equity_cents == ((0, 39999), (2, 19999)) and flow.result.scores[seat].net_cents == -20000
    assert report["arms"]["initial"]["bust"] > 0
