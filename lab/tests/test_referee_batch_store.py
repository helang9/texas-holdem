"""CASH-01 step 4 on the files of the cash-game chain: the batch path against the step path, row for row.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not
part of this branch; without them this module is skipped. Temporary files,
both journal modes, virtual cents.
"""

from dataclasses import replace

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
chain = pytest.importorskip("database.cash_rebuy_resume", reason="the cash-game chain of #20 is not in this branch")
cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")

import database.referee_session as session
from database import cash_rebuy, referee_batch
from database.referee_batch import settle_run
from database.referee_rebuy_deal import deal_rebuy_session
from database.referee_rebuy_ledger import Settled, settle_rebuy_session

from .test_referee_batch import RUNS
from .test_referee_deal import Referee
from .test_referee_ledger_store import books, plan_of
from .test_referee_rebuy_ledger import FUNDING, NET, OTHER, RUN, SCRIPT
from .test_referee_rebuy_ledger_store import DRAWDOWN, MODE, boom, figures, fresh
from .test_referee_rebuy_ledger_store import settled as settled  # noqa: PLC0414 - the module's settled books, by steps
from .test_referee_record import RULES
from .test_referee_submit_store import JOURNALS, opened, rows

PLAN = plan_of(6)


def batch(src, dst, dealt=RUN, plan=PLAN, arm=None):
    store, ledger = opened(src), cl.CashLedger(dst)
    if arm:
        arm(store, ledger)
    try:
        found = settle_run(dealt, plan, FUNDING, store, ledger, cl)
        assert not store._db.in_transaction and "MARK" not in repr(found)
        return found
    finally:
        store.close()
        ledger.close()


def test_the_batch_path_leaves_the_files_and_the_figures_of_the_step_path(settled, tmp_path):
    old_src, old_dst, wanted = settled
    src, dst = fresh(tmp_path, MODE[old_src])
    found = batch(src, dst)
    assert found == wanted and (found.stored, found.booked) == (2, 26)
    assert figures(found) == (list(NET), [n / 4 for n in NET], list(DRAWDOWN), 1200)
    assert rows(src) == rows(old_src) and books(dst) == books(old_dst)
    before, source = books(dst), rows(src)
    assert batch(src, dst) == replace(wanted, stored=0, booked=0) and books(dst) == before and rows(src) == source


def test_either_path_reads_the_books_the_other_settled(settled):
    src, dst, wanted = settled
    before = books(dst)
    assert batch(src, dst) == replace(wanted, stored=0, booked=0) and books(dst) == before


@JOURNALS
def test_a_longer_run_of_the_policies_settles_the_same_both_ways(tmp_path, journal):
    dealt, plan = RUNS[4], plan_of(6, 4)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    old, new = fresh(tmp_path / "a", journal), fresh(tmp_path / "b", journal)
    store, ledger = opened(old[0]), cl.CashLedger(old[1])
    wanted = settle_rebuy_session(dealt, plan, FUNDING, store, ledger, cl)
    store.close()
    ledger.close()
    found = batch(*new, dealt, plan)
    assert wanted.ok and found == wanted and rows(new[0]) == rows(old[0]) and books(new[1]) == books(old[1])
    net = tuple(a + t - 500000 for a, t in zip(dealt.bank_cents, dealt.table_cents, strict=True))
    assert tuple(s.net_cents for s in found.scores) == net and found.rake_cents == dealt.rake_cents


@JOURNALS
def test_the_batch_is_checked_against_the_source_twice_however_many_steps_the_books_take(files_of, journal, monkeypatch):
    src, dst = files_of(journal)
    seen = {"session": 0, "rebuys": 0}
    for name, module, attr in (("session", session, "check_session"), ("rebuys", cash_rebuy, "check_rebuys")):
        honest = getattr(module, attr)

        def counted(*args, _name=name, _honest=honest, **kwargs):
            seen[_name] += 1
            return _honest(*args, **kwargs)

        monkeypatch.setattr(module, attr, counted)
    monkeypatch.setattr(referee_batch, "check_session", session.check_session)
    assert batch(src, dst).booked == 26
    assert seen["session"] == 4  # two for the writing, one before the books, one after
    assert seen["rebuys"] >= 2  # ours twice; the chain's own entries call it besides


def test_the_real_store_and_ledger_are_read_a_fixed_number_of_times_and_the_rows_grow_with_the_hands(tmp_path, monkeypatch):
    """Review 8128229048: counted where the reading is done - the store's own walk and hand numbers, the trial ledgers."""
    pytest.importorskip("database.cash_rebuy_batch", reason="the batch entries of CASH-01e are not in this checkout")
    store_type = hand_store.HandStore
    walk, numbers = store_type._walk, store_type._hand_numbers
    seen = {}

    class Api:
        def __getattr__(self, name):
            return getattr(cl, name)

        def CashLedger(self, path):
            ledger = cl.CashLedger(path)
            count["trials"] += 1
            for name in ("register_table", "submit", "submit_hand"):
                honest = getattr(ledger, name)

                def entry(step, _honest=honest):
                    count["replayed"] += 1
                    return _honest(step)

                setattr(ledger, name, entry)
            return ledger

    def walking(self, session_id):
        count["walks"] += 1
        for item in walk(self, session_id):
            count["hands"] += 1
            yield item

    def numbered(self, session_id):
        found = numbers(self, session_id)
        count["scans"] += 1
        count["numbers"] += len(found)
        return found

    monkeypatch.setattr(store_type, "_walk", walking)
    monkeypatch.setattr(store_type, "_hand_numbers", numbered)
    for hands, dealt in RUNS.items():
        count = seen[hands] = dict.fromkeys(("walks", "hands", "scans", "numbers", "trials", "replayed"), 0)
        folder = tmp_path / str(hands)
        folder.mkdir()
        src, dst = fresh(folder, "DELETE")
        store, ledger = opened(src), cl.CashLedger(dst)
        found = settle_run(dealt, plan_of(6, hands), FUNDING, store, ledger, Api())
        store.close()
        ledger.close()
        assert found.ok and found.stored == hands
    for name in ("walks", "scans", "trials"):  # the same for 4, 8 and 16 hands
        assert seen[4][name] == seen[8][name] == seen[16][name] > 0, name
    assert [seen[n]["scans"] for n in RUNS] == [1, 1, 1] and [seen[n]["numbers"] for n in RUNS] == [0, 0, 0]
    assert seen[16]["hands"] - seen[8]["hands"] == 2 * (seen[8]["hands"] - seen[4]["hands"]) > 0  # so much a hand
    assert seen[8]["hands"] == 2 * seen[4]["hands"] and seen[16]["hands"] == 4 * seen[4]["hands"]


@pytest.fixture
def files_of(tmp_path):
    return lambda journal: fresh(tmp_path, journal)


# ------------------------------------------------------------------------------ refusals


@JOURNALS
def test_a_source_dealt_from_seed_62_is_a_conflict_before_any_booking(files_of, journal):
    src, dst = files_of(journal)
    assert batch(src, dst, OTHER).ok  # the other run, settled as a session of its own
    before, source = books(dst), rows(src)
    assert batch(src, dst) == Settled(False, "hand_conflict", "source", 2) and books(dst) == before and rows(src) == source


@JOURNALS
@pytest.mark.parametrize("dealt, plan, code", [
    (replace(RUN, rebuys=RUN.rebuys[1:]), PLAN, "run_differs"), (replace(RUN, hands=RUN.hands[:1]), PLAN, "run_differs"),
    (RUN, plan_of(6, 3), "hands_not_planned"),
    (replace(RUN, status="rejected", code="rebuy_unaffordable", hand_no=2, seat=5), PLAN, "batch_rejected"),
], ids=["a rebuy short", "cut short", "three planned", "refused"])
def test_a_run_not_to_be_settled_writes_and_books_nothing(files_of, journal, dealt, plan, code):
    src, dst = files_of(journal)
    before, source = books(dst), rows(src)
    found = batch(src, dst, dealt, plan)
    assert (found.ok, found.code, found.path, found.scores) == (False, code, "batch", ())
    assert books(dst) == before and rows(src) == source


@JOURNALS
@pytest.mark.parametrize("dealt, plan, code", [
    (deal_rebuy_session("U", FUNDING, 5, RULES, (60, 61), Referee(SCRIPT)), PLAN, "table_mismatch"),
    (RUN, replace(PLAN, rules=(*PLAN.rules[:4], ("cap", 601))), "rules_mismatch"),
    (RUN, None, "bad_plan"),
    (replace(RUN, rebuys=(replace(RUN.rebuys[0], seat=False), *RUN.rebuys[1:])), PLAN, "bad_type"),
    (replace(RUN, rake_cents=1200.0), PLAN, "bad_type"),
], ids=["run at U", "cap 601", "no plan", "seat False", "rake a float"])
def test_a_wrong_plan_or_a_malformed_run_writes_nothing_and_the_right_run_then_settles(files_of, journal, dealt, plan, code):
    src, dst = files_of(journal)
    before, source = books(dst), rows(src)
    assert batch(src, dst, dealt, plan) == Settled(False, code, "batch") and books(dst) == before and rows(src) == source
    assert batch(src, dst).ok


@JOURNALS
@pytest.mark.parametrize("dealt", [RUN, OTHER], ids=["60,61", "60,62"])
@pytest.mark.parametrize("seq", [3, 1, 0, -1, True, 2.0, 2**63])
def test_a_plan_the_rebuy_chain_cannot_book_writes_nothing_and_the_session_is_free_for_the_right_one(files_of, journal, dealt, seq):
    """Review 8128712270: sequence 3 used to store both hands and then be refused, leaving S taken."""
    src, dst = files_of(journal)
    before, source = books(dst), rows(src)
    wrong = replace(PLAN, first_hand_seq=seq)
    assert batch(src, dst, dealt, wrong) == Settled(False, "bad_plan", "batch")
    assert books(dst) == before and rows(src) == source
    done = batch(src, dst)  # the same S, not cleared, with the plan and the run that belong to it
    assert done.ok and (done.stored, done.booked) == (2, 26) and [s.net_cents for s in done.scores] == list(NET)


@pytest.mark.parametrize("dealt", [RUN, OTHER], ids=["60,61", "60,62"])
def test_such_a_plan_gets_no_figure_from_settled_books_and_changes_nothing(settled, dealt):
    src, dst, wanted = settled
    before, source = books(dst), rows(src)
    assert batch(src, dst, dealt, replace(PLAN, first_hand_seq=3)) == Settled(False, "bad_plan", "batch")
    assert books(dst) == before and rows(src) == source
    assert batch(src, dst) == replace(wanted, stored=0, booked=0)


@JOURNALS
def test_funding_in_lists_settles_as_funding_in_tuples(files_of, journal, settled):
    src, dst = files_of(journal)
    store, ledger = opened(src), cl.CashLedger(dst)
    found = settle_run(RUN, PLAN, [list(pair) for pair in FUNDING], store, ledger, cl)
    store.close()
    ledger.close()
    assert found == settled[2]


GIVEN = {  # what the store may say of the run's first hand, which has ten steps: its code, or None
    ("rejected", "as_kd", "hands[0].deck[0]"): None, ("rejected", "accepted", ""): None,
    ("rejected", "hand_number_gap", "hands[2].hand_no"): None, ("rejected", "deck_mismatch", "hands[0].deck[52]"): None,
    ("rejected", "result_mismatch", "hands[0].seats[9].won"): None, ("rejected", "wrong_actor", "hands[0].actions[999].seat"): None,
    ("rejected", "wrong_actor", "hands[0].actions[10].seat"): None, ("rejected", "not_finished", "hands[0].actions[9]"): None,
    ("rejected", "wrong_actor", "hands[0].actions[9].seat"): 1, ("rejected", "not_finished", "hands[0].actions[10]"): 1,
    ("rejected", "hand_number_gap", "hands[1].hand_no"): 2,
}


@JOURNALS
@pytest.mark.parametrize("said", list(GIVEN), ids=[f"{code} {path}" for _, code, path in GIVEN])
def test_a_batch_answer_the_store_cannot_give_books_nothing_and_gives_no_figure(files_of, journal, monkeypatch, said):
    """Reviews 8129000724 to 8130388448: only what the store can say of the record it was sent is passed on."""
    pytest.importorskip("database.cash_rebuy_batch", reason="the batch entries of CASH-01e are not in this checkout")
    src, dst = files_of(journal)
    before, source = books(dst), rows(src)
    monkeypatch.setattr(hand_store.HandStore, "submit_many", lambda self, session_id, records: hand_store.Result(*said))
    found = batch(src, dst)
    hand_no = GIVEN[said]
    assert found == Settled(False, said[1] if hand_no else "outcome_unknown", "source", hand_no)
    assert "as_kd" not in repr(found) and found.scores == () and books(dst) == before and rows(src) == source
    monkeypatch.undo()
    assert batch(src, dst).ok


# -------------------------------------------------------------------------- interruptions


def _fail_ledger(at, seam):
    def arm(store, ledger):
        sent = []
        for name in ("register_table", "submit", "submit_hand"):
            honest = getattr(ledger, name)

            def counted(*args, _honest=honest):
                sent.append(1)
                if len(sent) == at:
                    setattr(ledger, seam, boom)
                return _honest(*args)

            setattr(ledger, name, counted)
    return arm


def _fail_store(at, hook):
    """The store fails at the first commit seam reached once its hand `at` is being written - a hand's or the run's."""
    def arm(store, ledger):
        seen = []

        def writing():
            seen.append(1)
            if len(seen) == at:
                store.hooks[hook] = boom

        store.hooks["partial"] = writing
    return arm


@pytest.mark.parametrize("seam", ["before_commit", "after_commit"])
@pytest.mark.parametrize("arm, at", [(_fail_store, 1), (_fail_store, 2), (_fail_ledger, 1), (_fail_ledger, 9), (_fail_ledger, 26)],
                         ids=["hand-1", "hand-2", "sending-1", "sending-9", "sending-26"])
@pytest.mark.parametrize("again", ["batch", "steps"])
def test_after_a_fault_either_path_finishes_with_the_files_of_a_run_never_interrupted(settled, tmp_path, seam, arm, at, again):
    clean_src, clean_dst, wanted = settled
    src, dst = fresh(tmp_path, MODE[clean_src])
    found = batch(src, dst, arm=arm(at, seam))
    assert not found.ok and found.scores == () and found.rake_cents is None
    if again == "batch":
        done = batch(src, dst)
    else:
        store, ledger = opened(src), cl.CashLedger(dst)
        done = settle_rebuy_session(RUN, PLAN, FUNDING, store, ledger, cl)
        store.close()
        ledger.close()
    assert done.ok and figures(done) == figures(wanted)
    assert rows(src) == rows(clean_src) and books(dst) == books(clean_dst)
