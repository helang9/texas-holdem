"""CASH-02A: the full flow on the files of the cash-game chain, as the step of a metered run.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not part
of this branch; without them this module is skipped. Temporary files, virtual
cents, the stand-in table; the supervisor is a stand-in that calls the step in
this process, the meter and the clock are numbers.
"""

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
chain = pytest.importorskip("database.cash_rebuy_resume", reason="the cash-game chain of #20 is not in this branch")
cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")

from agents.seat_policy import STATION
from database.referee_batch import settle_run
from training import cash_flow
from training.cash_flow import FlowError, FullFlow
from training.t0_entry import Plan, run_in_progress
from training.t0_entry import run_t0 as entry_t0
from training.trial_guard import Budget, Roles, Supervised, TrialBook

from .test_referee_batch import RUNS
from .test_referee_ledger_store import books, plan_of
from .test_referee_rebuy_ledger import FUNDING
from .test_referee_rebuy_ledger_store import fresh
from .test_referee_record import RULES
from .test_referee_submit_store import opened, rows
from .test_seat_table import LINEUP


def run_t0(*args, **more):
    """`run_t0` as these tests ask it. A test that gives a meter and says nothing of the outer start is given one
    of this fixture's own, apart from the meter - which is not asked for it: where the book's meter was left
    (the highest reading kept there, or handed over), and nothing in a book that has none."""
    if "meter" in more and "outer_meter" not in more and "outer_start" not in more:
        left = where_the_book_stands(getattr(args[0], "book_path", None))
        more["outer_meter"] = lambda: left
    return entry_t0(*args, **more)


def where_the_book_stands(path):
    import sqlite3

    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            left = db.execute("SELECT max(own), max(children) FROM (SELECT own, children FROM handover UNION ALL "
                              "SELECT own, children FROM highest)").fetchone()
        finally:
            db.close()
    except (sqlite3.Error, TypeError):
        return (0.0, 0.0)
    return (0.0, 0.0) if None in left else (float(left[0]), float(left[1]))


SHA = "e" * 40
HANDS = 8
SEEDS = tuple(range(60, 60 + HANDS))
STREAMS = (101, 102, 103, 104, 105, 106)
ROLES = Roles(SEEDS, (4, 5), (STATION.id,), ("station-b",))  # the training's opponents are who sits beside the hero


class Inside:
    """A supervisor that calls the step here, and a meter that shows `cost` seconds more of this process for each call."""

    def __init__(self, run_id, cost=0.25):
        self.task, self.version, self.run_id = "CASH-02 full flow", SHA, run_id
        self.own, self.cost, self.calls = 1.0, cost, []

    def ready(self):
        return True

    def call(self, step, args, cpu_left, wall_left):
        try:
            value = step(*args)
        except Exception:  # noqa: BLE001
            self.own += self.cost
            self.calls.append("raised")
            return Supervised("raised", None, True, 0)
        self.own += self.cost
        self.calls.append(value)
        return Supervised("returned", value, True, 0)

    def meter(self):
        return self.own, 0.0


def metered(tmp_path, budget, chunk=HANDS, cost=0.25, funding=FUNDING, feed=None, seeds=SEEDS, journal="DELETE", **more):
    src, dst = fresh(tmp_path, journal)
    store, ledger = opened(src), cl.CashLedger(dst)
    path = str(tmp_path / "t0.db")
    roles = ROLES if seeds == SEEDS else Roles(seeds, (4, 5), (STATION.id,), ("station-b",))
    step = FullFlow("T", funding, 5, RULES, roles, LINEUP, STREAMS, 0, feed or plan_of(6, len(seeds)), store, ledger, cl, run_id="run-1",
                    trial_id="cash:a", live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id), **more)
    book, inside = TrialBook(path), Inside("run-1", cost)
    wanted = Plan("cash", inside.task, SHA, "run-1", path, enabled=True, first=True)
    try:
        found = step.run(wanted, book, "a", budget, supervisor=inside, meter=inside.meter, outer_meter=lambda: (inside.own, 0.0),
                       clock=lambda: inside.own,
                       cores=lambda: 1, chunk=chunk)
        return found, step, inside, book.trials(), src, dst
    finally:
        book.close()
        store.close()
        ledger.close()


@pytest.mark.parametrize("chunk", [HANDS, 3, 1])
def test_a_whole_run_inside_the_meter_leaves_the_files_of_the_batch_path_and_one_permit_a_hand(tmp_path, chunk):
    found, step, inside, trials, src, dst = metered(tmp_path, Budget(60, HANDS), chunk)
    assert found.outcome.status in ("completed", "stopped") and found.outcome.hands == HANDS and found.halted is False
    assert step.permits == tuple(range(1, HANDS + 1)) and step.state == "settled" and step.result.ok and step.result.stored == HANDS
    assert sum(n for n in inside.calls if type(n) is int) == HANDS and trials[-1][5] == HANDS  # permits, hands, the book
    assert trials[-1][6] == found.outcome.cpu_ms == 250 * len(inside.calls)  # every call of the flow is inside the measure
    folder = tmp_path / "plain"
    folder.mkdir()
    plain_src, plain_dst = fresh(folder, "DELETE")
    store, ledger = opened(plain_src), cl.CashLedger(plain_dst)
    wanted = settle_run(RUNS[HANDS], plan_of(6, HANDS), FUNDING, store, ledger, cl)
    store.close()
    ledger.close()
    assert step.result == wanted and rows(src) == rows(plain_src) and books(dst) == books(plain_dst)


@pytest.mark.parametrize("hands", [1, 5, 7])
def test_a_run_cut_short_by_its_budget_of_hands_stores_nothing_and_has_no_result(tmp_path, hands):
    found, step, _, trials, src, dst = metered(tmp_path, Budget(60, hands))
    assert found.outcome.hands == hands == trials[-1][5] and step.permits == tuple(range(1, hands + 1))
    assert step.state == "open" and step.result is None  # never asked for the rest: not settled
    assert all(table == [] for table in rows(src).values())  # what was dealt was paid for; no part of the run is in the files
    empty = tmp_path / "empty"
    empty.mkdir()
    assert books(dst) == books(fresh(empty, "DELETE")[1])


def test_a_flow_that_fails_while_it_settles_is_a_failed_trial_with_its_hands_counted_and_no_result(tmp_path, monkeypatch):
    def broken(*args):
        settle_run(*args)  # the books are written, and then the answer is lost
        raise OSError("MARK")

    monkeypatch.setattr(cash_flow, "settle_run", broken)  # the module's own, replaced for this test: a flow takes none
    found, step, inside, trials, _, _ = metered(tmp_path, Budget(60, HANDS))
    assert found.outcome.status == "failed" and found.outcome.code == "step_failed" and "MARK" not in repr(found)
    assert step.state == "failed" and step.result is None and step.permits == tuple(range(1, HANDS + 1))
    assert inside.calls == ["raised"] and trials[-1][5] == HANDS and trials[-1][6] == 250  # the hands and the time are booked


@pytest.mark.usefixtures("stand_in_calls_here")  # calls made here, by no supervisor: no record of any
def test_a_flow_cut_short_under_one_run_is_not_carried_on_under_the_next(tmp_path):
    """Review 8138265718: run-1 is given one hand of the eight and ends. The same flow as run-2's step: refused at
    its first call - no hand, no permit, nothing in the source or the ledger; run-1's row and the first mark stay."""
    found, step, inside, trials, src, dst = metered(tmp_path, Budget(60, 1))
    assert found.outcome.hands == 1 and step.state == "open" and step.permits == (1,)
    before = rows(src), books(dst)
    path = str(tmp_path / "t0.db")
    book, later = TrialBook(path), Inside("run-2")
    later.own = inside.own  # the one meter, where the first run left it
    wanted = Plan("cash", later.task, SHA, "run-2", path, enabled=True)
    marks = book.started_once()
    try:
        with pytest.raises(FlowError):
            step.run(wanted, book, "b", Budget(60, HANDS), supervisor=later)  # not this flow's run: nothing begun
        assert book.trials() == trials and later.calls == []
        again = run_t0(wanted, book, "b", Budget(60, HANDS), ROLES, step._step, supervisor=later, meter=later.meter, outer_meter=lambda: (later.own, 0.0),
                       clock=lambda: later.own,
                       cores=lambda: 1)
        after = book.trials()
        assert book.started_once() == marks and after[:len(trials)] == trials
    finally:
        book.close()
    assert again.outcome.hands == 0 and again.outcome.status != "completed" and later.calls == ["raised"]
    assert step.state == "failed" and step.result is None and step.permits == (1,) and (rows(src), books(dst)) == before


def test_the_public_permit_record_cleared_between_two_calls_changes_nothing(tmp_path):
    """Review 8138646088: 1 + 7 hands, and what the flow shows of its permits is emptied in between."""
    src, dst = fresh(tmp_path, "DELETE")
    store, ledger = opened(src), cl.CashLedger(dst)
    try:
        step = FullFlow("T", FUNDING, 5, RULES, ROLES, LINEUP, STREAMS, 0, plan_of(6, HANDS), store, ledger, cl, run_id="run-1",
                        trial_id="cash:a", live=lambda run_id, trial_id: True)
        assert step._step(1, SEEDS, ROLES.train_opponents, lambda: True) == 1
        shown = step.permits
        assert shown == (1,) and not hasattr(shown, "clear")
        assert step._step(7, SEEDS, ROLES.train_opponents, lambda: True) == 7
        assert step.state == "settled" and step.result.ok and step.permits == tuple(range(1, HANDS + 1))
    finally:
        store.close()
        ledger.close()
    assert len(rows(src)["hands"]) == HANDS


def test_a_flow_is_not_carried_on_under_another_trial_of_a_run_whose_end_was_not_written(tmp_path):
    """Review 8139590773: run-1's trial closed after one hand of eight, but the run's own row was left as it was -
    the write that ends it failed. The same flow handed to the guard as another trial's step deals nothing."""
    from training.trial_guard import Allowance, run_trial

    found, step, inside, _, src, dst = metered(tmp_path, Budget(60, 1))
    assert found.outcome.hands == 1 and step.state == "open"
    before = rows(src), books(dst)
    path = str(tmp_path / "t0.db")
    book, later = TrialBook(path), Inside("run-1")
    later.own = inside.own
    book._db.execute("UPDATE run SET state = 'pending'")  # as the failed write would have left it
    assert run_in_progress(path, "run-1", "cash:a") is False and run_in_progress(path, "run-1", "cash:b") is False
    try:
        again = run_trial(book, "cash:b", Budget(60, HANDS), ROLES, Allowance(43200, 1_000_000), step._step, supervisor=later,
                          meter=later.meter, clock=lambda: later.own, cores=lambda: 1)
    finally:
        book.close()
    assert again.hands == 0 and again.status == "failed" and later.calls == ["raised"]
    assert step.state == "failed" and step.result is None and step.permits == (1,) and (rows(src), books(dst)) == before


MISMATCHED = {  # the roles someone hands the entry beside the flow, whose own are ROLES: training SEEDS, evaluation (4, 5)
    "the hero's stream as an evaluation seed": Roles(SEEDS, (101, 5), (STATION.id,), ("station-b",)),
    "an opponent's stream as an evaluation seed": Roles(SEEDS, (102, 5), (STATION.id,), ("station-b",)),
    "no evaluation seeds": Roles(SEEDS, (), (STATION.id,), ("station-b",)),
    "the same content, a copy": Roles(tuple(SEEDS), (4, 5), (STATION.id,), ("station-b",)),
}


@pytest.mark.parametrize("how", list(MISMATCHED))
def test_the_entry_cannot_be_handed_the_flow_with_other_partitions_beside_it(tmp_path, how):
    """Review 8141635027: handed to the entry as its step with roles whose evaluation seeds were the streams 101 or
    102, the flow was given its permits and settled. The flow itself is no step now - whatever the roles beside it."""
    src, dst = fresh(tmp_path, "DELETE")
    store, ledger = opened(src), cl.CashLedger(dst)
    path = str(tmp_path / "t0.db")
    step = FullFlow("T", FUNDING, 5, RULES, ROLES, LINEUP, STREAMS, 0, plan_of(6, HANDS), store, ledger, cl, run_id="run-1",
                    trial_id="cash:a", live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book, inside = TrialBook(path), Inside("run-1")
    wanted = Plan("cash", inside.task, SHA, "run-1", path, enabled=True, first=True)
    try:
        found = run_t0(wanted, book, "a", Budget(60, HANDS), MISMATCHED[how], step, supervisor=inside, meter=inside.meter,
                       outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1)
        assert found.outcome.hands == 0 and found.outcome.status != "completed" and inside.calls == [] and book.started_once() == []
        assert step.permits == () and step.state == "open" and all(table == [] for table in rows(src).values())
        lawful = step.run(wanted, book, "a", Budget(60, HANDS), supervisor=inside, meter=inside.meter,
                          outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1)
        assert lawful.outcome.hands == HANDS and step.state == "settled" and step.result.ok
    finally:
        book.close()
        store.close()
        ledger.close()


@pytest.mark.parametrize("change", [{"streams": (4, 102, 103, 104, 105, 106)}, {"roles": Roles(SEEDS, (), (STATION.id,), ("station-b",))},
                                    {"roles": Roles(SEEDS, (101, 5), (STATION.id,), ("station-b",))}])
def test_a_flow_whose_own_partitions_and_streams_meet_is_started_and_deals_nothing(tmp_path, change):
    src, dst = fresh(tmp_path, "DELETE")
    store, ledger = opened(src), cl.CashLedger(dst)
    path = str(tmp_path / "t0.db")
    step = FullFlow("T", FUNDING, 5, RULES, change.get("roles", ROLES), LINEUP, change.get("streams", STREAMS), 0, plan_of(6, HANDS), store,
                    ledger, cl, run_id="run-1", trial_id="cash:a", live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book, inside = TrialBook(path), Inside("run-1")
    wanted = Plan("cash", inside.task, SHA, "run-1", path, enabled=True, first=True)
    try:
        found = step.run(wanted, book, "a", Budget(60, HANDS), supervisor=inside, meter=inside.meter,
                         outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1)
        assert found.outcome.hands == 0 and found.outcome.status != "completed"
        assert step.permits == () and step.result is None and all(table == [] for table in rows(src).values())
    finally:
        book.close()
        store.close()
        ledger.close()


@pytest.mark.parametrize("more", [{"chunks": 1}, {"once": None}])
def test_a_keyword_misspelt_at_the_flow_s_way_in_registers_nothing(tmp_path, more):
    """Review 8141967673: `chunks=1` left run-1 pending and the whole book halted."""
    src, dst = fresh(tmp_path, "DELETE")
    store, ledger = opened(src), cl.CashLedger(dst)
    path = str(tmp_path / "t0.db")
    step = FullFlow("T", FUNDING, 5, RULES, ROLES, LINEUP, STREAMS, 0, plan_of(6, HANDS), store, ledger, cl, run_id="run-1",
                    trial_id="cash:a", live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book, inside = TrialBook(path), Inside("run-1")
    wanted = Plan("cash", inside.task, SHA, "run-1", path, enabled=True, first=True)
    measures = {"supervisor": inside, "meter": inside.meter, "outer_meter": lambda: (inside.own, 0.0), "clock": lambda: inside.own,
                "cores": lambda: 1}
    try:
        found = step.run(wanted, book, "a", Budget(60, HANDS), **measures, **more)
        assert (found.outcome.status, found.outcome.code) == ("refused", "bad_keyword") and found.halted is False
        assert inside.calls == [] and step.permits == () and book.trials() == [] and book.started_once() == []
        assert book._db.execute("SELECT name FROM sqlite_master WHERE name = 'run'").fetchall() == []
        lawful = step.run(wanted, book, "a", Budget(60, HANDS), **measures, chunk=1)
        assert lawful.outcome.hands == HANDS and step.state == "settled" and step.result.ok
    finally:
        book.close()
        store.close()
        ledger.close()


def test_the_flow_takes_no_settling_or_reading_back_from_outside(tmp_path):
    """Review 8142318106: a settling handed in called the real one and then turned seat 0's loss of 3775 into a
    gain of 225; another wrote the source and no ledger and answered as if it had settled. Neither can be handed in."""
    import inspect

    assert not {"settle", "check"} & set(inspect.signature(FullFlow.__init__).parameters)
    for extra in ({"settle": settle_run}, {"check": lambda *a: None}):
        with pytest.raises(TypeError):
            FullFlow("T", FUNDING, 5, RULES, ROLES, LINEUP, STREAMS, 0, plan_of(6, HANDS), None, None, cl, run_id="run-1",
                     trial_id="cash:a", live=lambda *a: True, **extra)
    found, step, _, _, src, dst = metered(tmp_path, Budget(60, HANDS))
    folder = tmp_path / "plain"
    folder.mkdir()
    plain_src, plain_dst = fresh(folder, "DELETE")
    store, ledger = opened(plain_src), cl.CashLedger(plain_dst)
    wanted = settle_run(RUNS[HANDS], plan_of(6, HANDS), FUNDING, store, ledger, cl)
    store.close()
    ledger.close()
    assert found.outcome.hands == HANDS and step.result == wanted  # seat by seat: the batch path's own figures
    assert rows(src) == rows(plain_src) and books(dst) == books(plain_dst)  # and its own source and ledger


def planned(tmp_path, **change):
    entry = Plan("cash", "CASH-02 full flow", SHA, "run-1", str(tmp_path / "t0.db"), enabled=True, first=True)
    return {"entry": entry, "run_id": "run-1", "trial_id": "cash:a", "table": "T", "funding": FUNDING, "button": 5, "rules": RULES,
            "seeds": SEEDS, "lineup": LINEUP, "streams": STREAMS, "hero": 0, "plan": plan_of(6, HANDS), **change}


def test_a_settled_flow_s_evidence_is_verified_against_its_plan_its_own_record_and_book_and_the_batch_path_s_answer(tmp_path):
    """CASH-03A: the eight hands rebuilt on the engine alone give, seat by seat, the nets the batch path booked."""
    from training.hand_evidence import BadEvidence

    found, step, _, _, _, _ = metered(tmp_path, Budget(60, HANDS), 3)
    rebuilt, totals = step.verified_evidence(planned(tmp_path))
    assert found.outcome.hands == HANDS == len(rebuilt) and totals["net"] == tuple(score.net_cents for score in step.result.scores)
    assert totals["rake"] == step.result.rake_cents and sum(totals["net"]) == -totals["rake"]
    for change in ({"funding": ((20000, 20000), *FUNDING[1:])}, {"streams": (8, *STREAMS[1:])}, {"run_id": "run-2"},
                   {"plan": plan_of(6, HANDS + 1)}, {"hero": 1}):
        with pytest.raises(BadEvidence) as raised:
            step.verified_evidence(planned(tmp_path, **change))
        assert raised.value.code == "run_differs"
    step._talks[3] = step._talks[4]  # damaged inside: no evidence
    with pytest.raises(BadEvidence):
        step.verified_evidence(planned(tmp_path))


def test_a_flow_that_settled_under_a_run_that_went_over_gives_no_evidence_and_cannot_borrow_another_book_s(tmp_path):
    """Reviews 8143441762, 8143915667: `Inside(cost=61.0)` - failed/cpu_overrun, the hands and 61000 ms booked. A
    whole run of the same name in another book lends it nothing."""
    from training.hand_evidence import BadEvidence

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    whole, good, _, _, _, _ = metered(tmp_path / "a", Budget(60, HANDS))
    found, step, _, trials, _, _ = metered(tmp_path / "b", Budget(60, HANDS), cost=61.0)
    assert (found.outcome.status, found.outcome.code) == ("failed", "cpu_overrun") and trials[-1][5] == HANDS and trials[-1][6] == 61000
    assert step.state == "settled" and step.result.ok  # the books are written: kept for the accounts
    assert whole.over is False and len(good.verified_evidence(planned(tmp_path / "a"))[0]) == HANDS
    for plan, code in ((planned(tmp_path / "b"), "run_not_whole"), (planned(tmp_path / "a"), "another_run")):
        with pytest.raises(BadEvidence) as raised:
            step.verified_evidence(plan)
        assert raised.value.code == code


def test_a_real_settlement_of_another_book_with_other_accounts_or_bankrolls_is_not_this_run_s(tmp_path):
    """Review 8143915667: plan, built, hands and talk of the planned run - and only the batch path's answer taken
    from a run with P0 and P1 exchanged, or with every bankroll 20000: the same hands, the same nets."""
    from dataclasses import replace

    from training.hand_evidence import BadEvidence, run_evidence

    for name in "abc":
        (tmp_path / name).mkdir()
    two = SEEDS[:2]
    roles = Roles(two, (4, 5), (STATION.id,), ("station-b",))
    base = plan_of(6, 2)
    swapped = replace(base, seats=((0, "P1"), (1, "P0"), *base.seats[2:]))
    low = ((20000, 20000),) * 6
    runs = {}
    for name, funding, feed in (("a", FUNDING, base), ("b", FUNDING, swapped), ("c", low, base)):
        src, dst = fresh(tmp_path / name, "DELETE")
        store, ledger = opened(src), cl.CashLedger(dst)
        path = str(tmp_path / name / "t0.db")
        step = FullFlow("T", funding, 5, RULES, roles, LINEUP, STREAMS, 0, feed, store, ledger, cl, run_id="run-1", trial_id="cash:a",
                        live=lambda run_id, trial_id, path=path: run_in_progress(path, run_id, trial_id))
        book, inside = TrialBook(path), Inside("run-1")
        try:
            step.run(Plan("cash", inside.task, SHA, "run-1", path, enabled=True, first=True), book, "a", Budget(60, 2), supervisor=inside,
                     meter=inside.meter, outer_meter=lambda inside=inside: (inside.own, 0.0), clock=lambda inside=inside: inside.own,
                     cores=lambda: 1, chunk=2)
        finally:
            book.close()
            store.close()
            ledger.close()
        assert step.state == "settled"
        runs[name] = step
    mine = {**planned(tmp_path / "a"), "seeds": two, "plan": base}
    a, b, c = runs["a"], runs["b"], runs["c"]
    assert a.evidence == b.evidence and [score.net_cents for score in a.result.scores] == [score.net_cents for score in c.result.scores]
    assert run_evidence(mine, *a.evidence, a.result, a.built)[1]["net"][0] == -3775
    assert (a.result.scores[0].max_drawdown, c.result.scores[0].max_drawdown) != (c.result.scores[0].max_drawdown,) * 2
    for other in (b.result, c.result):
        with pytest.raises(BadEvidence) as raised:
            run_evidence(mine, *a.evidence, other, a.built)
        assert raised.value.code == "settled_differs"
    assert run_evidence({**mine, "plan": swapped}, *b.evidence, b.result, b.built)  # each under its own plan stands
    assert run_evidence({**mine, "funding": low}, *c.evidence, c.result, c.built)


@pytest.mark.parametrize("seeds, lost", [((28, 60), {0}), ((57, 60), {0, 1, 5})], ids=["one seat", "three seats"])
def test_the_real_ledger_numbers_a_hand_after_a_second_buy_in_and_the_evidence_follows_it(tmp_path, seeds, lost):
    """Review 8144974326: the real answer for a seat that bought in again is (0, .), (2, .), (4, .) - 3 is its
    BUYIN - and was refused as settled_differs."""
    from dataclasses import replace
    from types import SimpleNamespace

    from training.hand_evidence import BadEvidence, run_evidence

    found, step, _, _, _, _ = metered(tmp_path, Budget(60, 2), 2, seeds=seeds)
    assert found.outcome.hands == 2 and step.state == "settled"
    for seat, score in enumerate(step.result.scores):
        assert [at for at, _ in score.equity_cents] == ([0, 2, 4] if seat in lost else [0, 2, 3])
        assert score.equity_cents[1][1] == (480000 if seat in lost else 500000 + step.evidence[0][0]["report"]["net"][seat])
    wanted = planned(tmp_path, seeds=seeds, plan=plan_of(6, 2))
    rebuilt, totals = step.verified_evidence(wanted)
    assert len(rebuilt) == 2 and totals["net"] == tuple(score.net_cents for score in step.result.scores)
    # The same answer with the hands numbered in a row is not the ledger's.
    scores = tuple(replace(score, equity_cents=tuple((min(3, n), cents) for n, cents in score.equity_cents))
                   if seat in lost else score for seat, score in enumerate(step.result.scores))
    forged = SimpleNamespace(ok=True, scores=scores, rake_cents=step.result.rake_cents)
    plain = {key: value for key, value in wanted.items() if key != "entry"}
    assert run_evidence(plain, *step.evidence, step.result, step.built)
    with pytest.raises(BadEvidence) as raised:
        run_evidence(plain, *step.evidence, forged, step.built)
    assert raised.value.code == "settled_differs"


OUT = (57, 60)  # seats 0, 1 and 5 lose their 20000 in the first hand


def short_funded(hero):
    return (hero, *[(500000, 20000)] * 5)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
def test_a_flow_whose_tested_seat_ran_out_gives_its_evidence_for_the_hand_it_had(tmp_path, journal):
    """Review 8145483454 (P2): settled with one hand, one permit, the book at one hand - and `verified_evidence`
    said hands_differ, asking the book for the two that were planned."""
    from training.hand_evidence import BadEvidence

    funding = short_funded((39999, 20000))
    found, step, _, trials, _, _ = metered(tmp_path, Budget(60, 2), 1, funding=funding, seeds=OUT, journal=journal, hero_may_bust=True)
    assert (found.outcome.status, found.outcome.hands) == ("completed", 1) and trials[0][5] == 1
    assert (step.state, step.busted, step.permits) == ("settled", 1, (1,))
    assert step.result.scores[0].equity_cents == ((0, 39999), (2, 19999)) and step.result.scores[0].net_cents == -20000
    wanted = planned(tmp_path, seeds=OUT, funding=funding, plan=plan_of(6, 2))  # the plan as it was: two hands
    rebuilt, totals = step.verified_evidence(wanted)
    assert len(rebuilt) == 1 and totals["net"][0] == -20000
    for change in ({"seeds": OUT[:1]}, {"funding": short_funded((40000, 20000))}, {"plan": plan_of(6, 1)}):
        with pytest.raises(BadEvidence):  # not the plan it ran under
            step.verified_evidence(planned(tmp_path, **{"seeds": OUT, "funding": funding, "plan": plan_of(6, 2), **change}))
    step._permits.append(2)  # a permit for the hand that was never dealt
    with pytest.raises(BadEvidence) as raised:
        step.verified_evidence(wanted)
    assert raised.value.code == "permits_differ"


def test_a_flow_cut_short_otherwise_is_still_no_evidence_whatever_it_was_made_to_allow(tmp_path):
    from training.hand_evidence import BadEvidence

    found, step, _, _, _, _ = metered(tmp_path, Budget(60, 1), 1, seeds=OUT, hero_may_bust=True)  # deep funding: nobody runs out
    assert found.outcome.hands == 1 and step.state != "settled" and step.busted is None
    with pytest.raises(BadEvidence) as raised:
        step.verified_evidence(planned(tmp_path, seeds=OUT, plan=plan_of(6, 2)))
    assert raised.value.code == "run_not_settled"


@pytest.mark.parametrize("hero, second, equity", [
    ((39999, 20037), 37, (39999, 19999, None)),  # 37 left on the table: it plays on with them and brings nothing
    ((40000, 20000), 20000, (40000, 20000, None)),  # exactly a buy-in left off the table: it buys in again
], ids=["37 on the table", "a buy-in left"])
def test_a_seat_with_anything_on_the_table_or_a_buy_in_off_it_plays_its_second_hand(tmp_path, hero, second, equity):
    """Review 8145483454: (39999, 20037) loses 20000, opens the second hand with 37, no buy-in, two permits."""
    funding = short_funded(hero)
    found, step, _, _, _, _ = metered(tmp_path, Budget(60, 2), 1, funding=funding, seeds=OUT, hero_may_bust=True)
    hands = step.evidence[0]
    assert found.outcome.hands == 2 and (step.state, step.busted, step.permits) == ("settled", None, (1, 2))
    assert hands[0]["report"]["net"][0] == -20000 and hands[1]["stacks"][0] == second
    score = step.result.scores[0]
    numbers = [n for n, _ in score.equity_cents]
    assert numbers == ([0, 2, 3] if second == 37 else [0, 2, 4])  # no buy-in: no number taken by one
    assert [cents for _, cents in score.equity_cents][:2] == list(equity[:2])
    assert score.equity_cents[2][1] == equity[1] + hands[1]["report"]["net"][0]
    if second == 37:
        assert hands[1]["report"]["net"][0] == -37 and score.equity_cents[2] == (3, 19962)
    rebuilt, _ = step.verified_evidence(planned(tmp_path, seeds=OUT, funding=funding, plan=plan_of(6, 2)))
    assert len(rebuilt) == 2


def test_a_seat_that_loses_everything_in_the_only_hand_planned_has_finished_its_run(tmp_path):
    funding = short_funded((20000, 20000))
    found, step, _, _, _, _ = metered(tmp_path, Budget(60, 1), 1, funding=funding, seeds=OUT[:1], hero_may_bust=True)
    assert found.outcome.hands == 1 and (step.state, step.busted, step.permits) == ("settled", None, (1,))
    assert step.result.scores[0].equity_cents == ((0, 20000), (2, 0))
    assert len(step.verified_evidence(planned(tmp_path, seeds=OUT[:1], funding=funding, plan=plan_of(6, 1)))[0]) == 1
