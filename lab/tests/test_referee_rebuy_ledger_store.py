"""D02-04J on the files of the cash-game chain: six seats, five rebuys, stored, booked and settled.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not
part of this branch; without them this module is skipped. In a throw-away
copy with them added it runs the cases of Issue #1, comment 8126962273, step
2, on temporary files opened anew for every call, in both journal modes.
Virtual cents; session S, table T, trajectories P0.., first hand at sequence 2.
"""

from dataclasses import replace
from fractions import Fraction

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
chain = pytest.importorskip("database.cash_rebuy_resume", reason="the cash-game chain of #20 is not in this branch")
cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")

from database.cash_feed import FeedPlan

from database.referee_cash import advance_cash_session
from database.referee_ledger import resume_checked
from database.referee_rebuy_deal import deal_rebuy_session
from database.referee_rebuy_ledger import (
    Settled,
    advance_rebuy_session,
    resume_rebuy_checked,
    settle_rebuy_session,
)

from .test_referee_deal import Referee
from .test_referee_ledger_store import books, ledger_of, plan_of
from .test_referee_rebuy_ledger import (
    FUNDING,
    NET,
    OTHER,
    RUN,
    SCRIPT,
    dealt_of,
    with_bank,
)
from .test_referee_record import RULES
from .test_referee_submit_store import JOURNALS, journal_of, opened, rows

PLAN = plan_of(6)
DRAWDOWN = (Fraction(2, 25), Fraction(100, 2997), Fraction(2, 25), Fraction(2, 25), Fraction(1, 25), Fraction(2, 25))


MODE = {}  # the journal mode of each settled source


def fresh(folder, journal):
    """An empty source and an empty ledger."""
    src, dst = str(folder / "hands.db"), str(folder / "ledger.db")
    journal_of(src, journal)
    opened(src).close()
    ledger_of(dst, journal)
    return src, dst


@pytest.fixture
def files(tmp_path, journal):
    return fresh(tmp_path, journal)


ENTRIES = ("register_table", "submit", "submit_hand")


def boom(*_):
    raise RuntimeError("MARK-7 987654")


def settle(src, dst, dealt=RUN, plan=PLAN, funding=FUNDING, seam=None, at=None, hook=None):
    """One call of the whole entry on both files freshly opened.

    `seam` fails the ledger around the commit of the `at`-th thing it is sent;
    `hook` fails the store around the commit of the `at`-th hand submitted.
    """
    store, ledger, sent = opened(src), cl.CashLedger(dst), []

    def counting(owner, name, arm):
        honest = getattr(owner, name)

        def counted(*args):
            sent.append(name)
            if len(sent) == at:
                arm()
            return honest(*args)

        setattr(owner, name, counted)

    if seam:
        for name in ENTRIES:
            counting(ledger, name, lambda: setattr(ledger, seam, boom))
    if hook:
        counting(store, "submit", lambda: store.hooks.__setitem__(hook, boom))
    try:
        found = settle_rebuy_session(dealt, plan, funding, store, ledger, cl)
        assert not store._db.in_transaction and "MARK" not in repr(found)
        return found
    finally:
        store.close()
        ledger.close()


@pytest.fixture(scope="module", params=["DELETE", "WAL"])
def settled(request, tmp_path_factory):
    """Both files after the run was settled once, with that answer; the tests that use it must leave them as they are."""
    src, dst = fresh(tmp_path_factory.mktemp(request.param), request.param)
    MODE[src] = request.param
    return src, dst, settle(src, dst)


def figures(found):
    return ([s.net_cents for s in found.scores], [s.bb_per_100_planned for s in found.scores],
            [s.max_drawdown for s in found.scores], found.rake_cents)


@JOURNALS
def test_six_seats_two_hands_stored_twenty_six_things_booked_and_the_figures_of_the_run(files):
    src, dst = files
    found = settle(src, dst)
    assert (found.ok, found.code, found.stored, found.booked) == (True, "complete", 2, 26)
    assert figures(found) == (list(NET), [Fraction(n, 4) for n in NET], list(DRAWDOWN), 1200)
    before, source = books(dst), rows(src)
    again = settle(src, dst)  # only reads: nothing stored, nothing sent, the same figures
    assert again == replace(found, stored=0, booked=0) and books(dst) == before and rows(src) == source


def test_a_second_run_dealt_apart_is_taken_as_the_same_and_changes_nothing(settled):
    src, dst, first = settled
    before, source = books(dst), rows(src)
    twin, _ = dealt_of()
    assert twin is not RUN and settle(src, dst, twin) == replace(first, stored=0, booked=0)
    assert books(dst) == before and rows(src) == source


@JOURNALS
def test_step_by_step_one_write_a_call_and_figures_only_from_the_call_that_reads(files):
    src, dst = files
    store = opened(src)
    steps = [advance_rebuy_session(RUN, FUNDING, store, "S") for _ in range(3)]
    store.close()
    assert [(s.status, s.hand_no, s.submitted) for s in steps] == [("advanced", 1, True), ("advanced", 2, True),
                                                                   ("matched", None, False)]
    history = []
    for _ in range(40):
        store, ledger = opened(src), cl.CashLedger(dst)
        found = resume_rebuy_checked(RUN, PLAN, FUNDING, store, ledger, cl)
        store.close()
        ledger.close()
        history.append((found.code, found.stage, found.sent))
        if found.code == "complete":
            break
        assert found.ok and found.sent and found.scores == () and found.rake_cents is None
    assert len(history) == 27 and history[-1] == ("complete", "complete", False)
    assert [s.net_cents for s in found.scores] == list(NET) and found.rake_cents == 1200


@JOURNALS
def test_the_old_entries_still_refuse_a_run_with_rebuys(files):
    src, dst = files
    before = books(dst)
    store, ledger = opened(src), cl.CashLedger(dst)
    assert resume_checked(RUN, PLAN, FUNDING, store, ledger, cl).code == "bad_type"
    plain = advance_cash_session(store, "S", list(RUN.hands))
    assert (plain.status, plain.code, plain.hand_no, plain.submitted) == ("rejected", "segment_boundary", 2, False)
    store.close()
    ledger.close()
    assert books(dst) == before and not any(rows(src).values())


@JOURNALS
def test_a_source_whose_second_hand_was_dealt_from_seed_62_is_a_conflict_and_reaches_no_ledger(files, tmp_path):
    src, dst = files
    store = opened(src)
    for _ in range(2):
        assert advance_rebuy_session(OTHER, FUNDING, store, "S").status == "advanced"
    store.close()
    before, source = books(dst), rows(src)
    found = settle(src, dst)
    assert found == Settled(False, "hand_conflict", "source", 2) and books(dst) == before and rows(src) == source
    store, ledger = opened(src), cl.CashLedger(dst)
    step = resume_rebuy_checked(RUN, PLAN, FUNDING, store, ledger, cl)
    store.close()
    ledger.close()
    assert (step.ok, step.code, step.path, step.hand_no, step.scores) == (False, "hand_conflict", "source", 2, ())
    assert books(dst) == before
    # the other run is a session of its own: settled from its own source it gives its own winners
    other = settle(src, dst, OTHER)
    assert other.ok and (other.scores[0].net_cents, other.scores[4].net_cents) == (79400, -40000)
    # and once it is settled, the first run still gets no figure from these books
    assert settle(src, dst) == Settled(False, "hand_conflict", "source", 2)


@JOURNALS
def test_seat_five_one_cent_short_stores_and_books_nothing_and_exactly_enough_settles(files):
    src, dst = files
    before, source = books(dst), rows(src)
    short, referee = dealt_of(with_bank(5, 39999))
    found = settle(src, dst, short, funding=with_bank(5, 39999))
    assert found == Settled(False, "batch_rejected", "batch", 2) and len(referee.calls) == 1
    assert books(dst) == before and rows(src) == source
    enough, _ = dealt_of(with_bank(5, 40000))
    done = settle(src, dst, enough, funding=with_bank(5, 40000))
    assert done.ok and [s.net_cents for s in done.scores] == list(NET)


def _less(rebuy):
    return replace(rebuy, amount_cents=rebuy.amount_cents - 1, bank_after_cents=rebuy.bank_after_cents + 1)


NO_FIGURE = pytest.mark.parametrize("dealt, plan, code", [
    (replace(RUN, rebuys=RUN.rebuys[1:]), PLAN, "run_differs"),
    (replace(RUN, rebuys=(_less(RUN.rebuys[0]), *RUN.rebuys[1:])), PLAN, "run_differs"),
    (replace(RUN, hands=RUN.hands[:1]), PLAN, "run_differs"),
    (dealt_of(seeds=(60,))[0], PLAN, "hands_not_planned"),
    (RUN, plan_of(6, 3), "hands_not_planned"),
    (RUN, plan_of(6, 1), "hands_not_planned"),
    (replace(RUN, status="rejected", code="rebuy_unaffordable", hand_no=2, seat=5), PLAN, "batch_rejected"),
], ids=["a rebuy short", "a cent off", "cut short", "one hand dealt", "three planned", "one planned", "refused"])


@JOURNALS
@NO_FIGURE
def test_a_run_a_rebuy_short_a_cent_off_cut_short_or_refused_writes_and_books_nothing(files, dealt, plan, code):
    src, dst = files
    empty, nothing = books(dst), rows(src)
    found = settle(src, dst, dealt, plan)
    assert (found.ok, found.code, found.path, found.scores, found.rake_cents) == (False, code, "batch", (), None)
    assert books(dst) == empty and rows(src) == nothing


@NO_FIGURE
def test_such_a_run_gets_no_figure_from_books_already_settled(settled, dealt, plan, code):
    src, dst, _ = settled
    before, source = books(dst), rows(src)
    found = settle(src, dst, dealt, plan)
    assert (found.ok, found.code, found.scores, found.rake_cents) == (False, code, (), None)
    assert books(dst) == before and rows(src) == source


def test_funding_a_cent_richer_than_the_run_was_dealt_from_gives_no_figure(settled):
    src, dst, _ = settled
    before = books(dst)
    found = settle(src, dst, funding=with_bank(1, 500001))
    assert not found.ok and found.scores == () and books(dst) == before


@JOURNALS
def test_a_source_holding_one_hand_is_filled_and_one_holding_a_third_is_refused(files, tmp_path):
    src, dst = files
    store = opened(src)
    assert advance_rebuy_session(RUN, FUNDING, store, "S").hand_no == 1
    store.close()
    found = settle(src, dst)
    assert (found.ok, found.stored, found.booked) == (True, 1, 26)
    longer, _ = dealt_of(seeds=(60, 61, 63), script={**SCRIPT, 3: [(s, "fold") for s in (4, 5, 0, 1, 2)]})
    assert longer.hands[:2] == RUN.hands
    more = str(tmp_path / "more.db")
    journal_of(more, "DELETE")
    store = opened(more)
    for _ in range(3):
        assert advance_rebuy_session(longer, FUNDING, store, "S").status == "advanced"
    store.close()
    before = books(dst)
    assert settle(more, dst) == Settled(False, "hand_extra", "source", 3) and books(dst) == before


# ------------------------------------------ review 8127794620: nothing written under a plan that cannot be booked


def other_table(table="U"):
    return deal_rebuy_session(table, FUNDING, 5, RULES, (60, 61), Referee(SCRIPT))


CAP_601 = FeedPlan("S", "T", 2, (("sb", 100), ("bb", 200), ("ante", 0), ("rake_bps", 500), ("cap", 601)), PLAN.seats, 2)
WRONG_PLANS = pytest.mark.parametrize("dealt, plan, code", [
    (other_table(), PLAN, "table_mismatch"),
    (RUN, replace(PLAN, table_id="U"), "table_mismatch"),
    (RUN, CAP_601, "rules_mismatch"),
    (RUN, replace(PLAN, rules=PLAN.rules[:4]), "bad_plan"),
    (RUN, replace(PLAN, seats=PLAN.seats[:5]), "bad_funding"),
    (RUN, replace(PLAN, seats=tuple((i, "P0") for i in range(6))), "bad_plan"),
    (RUN, replace(PLAN, session_id=""), "bad_plan"),
    (RUN, replace(PLAN, first_hand_seq=1), "bad_plan"),
    (RUN, replace(PLAN, first_hand_seq=3), "bad_plan"),
    (OTHER, replace(PLAN, first_hand_seq=3), "bad_plan"),
    (RUN, replace(PLAN, planned_hands=True), "bad_plan"),
    (RUN, None, "bad_plan"),
    (RUN, ("S", "T", 2, PLAN.rules, PLAN.seats, 2), "bad_plan"),
], ids=["run at U", "plan at U", "cap 601", "a rule short", "a seat short", "one owner for all", "no session", "sequence 1",
        "sequence 3", "another run at sequence 3",
        "hands True", "no plan", "a tuple"])


@JOURNALS
@WRONG_PLANS
def test_a_plan_that_is_not_the_run_s_writes_nothing_and_the_right_run_then_settles_in_the_same_files(files, dealt, plan, code):
    src, dst = files
    empty, nothing = books(dst), rows(src)
    found = settle(src, dst, dealt, plan)
    assert found == Settled(False, code, "batch") and books(dst) == empty and rows(src) == nothing
    store, ledger = opened(src), cl.CashLedger(dst)
    step = resume_rebuy_checked(dealt, plan, FUNDING, store, ledger, cl)
    store.close()
    ledger.close()
    assert (step.ok, step.code, step.path, step.sent, step.scores) == (False, code, "batch", False, ())
    assert books(dst) == empty and rows(src) == nothing
    done = settle(src, dst)  # session S was not spoilt: no clearing, no other file
    assert done.ok and (done.stored, done.booked) == (2, 26) and [s.net_cents for s in done.scores] == list(NET)


@WRONG_PLANS
def test_such_a_plan_gets_no_figure_from_books_already_settled(settled, dealt, plan, code):
    src, dst, _ = settled
    before, source = books(dst), rows(src)
    assert settle(src, dst, dealt, plan) == Settled(False, code, "batch") and books(dst) == before and rows(src) == source


@JOURNALS
@pytest.mark.parametrize("funding", [list(FUNDING), [list(pair) for pair in FUNDING], tuple(list(pair) for pair in FUNDING)],
                         ids=["a list", "lists in a list", "lists in a tuple"])
def test_funding_in_lists_settles_as_funding_in_tuples(files, settled, funding):
    src, dst = files
    found = settle(src, dst, funding=funding)
    assert found == settled[2] and settle(settled[0], settled[1], funding=funding) == replace(found, stored=0, booked=0)


MALFORMED = pytest.mark.parametrize("dealt, number", [
    (replace(RUN, rebuys=(replace(RUN.rebuys[0], seat=False), *RUN.rebuys[1:])), None),
    (replace(RUN, rebuys=(replace(RUN.rebuys[0], amount_cents=20000.0), *RUN.rebuys[1:])), None),
    (replace(RUN, rake_cents=1200.0), None),
    (replace(RUN, table_cents=(False, *RUN.table_cents[1:])), None),
    (replace(RUN, bank_cents=list(RUN.bank_cents)), None),
    (replace(RUN, hands=({**RUN.hands[0], "stacks": None}, RUN.hands[1])), 1),
    (replace(RUN, hands=(RUN.hands[0], {**RUN.hands[1], "button": 0.0})), 2),
], ids=["seat False", "amount a float", "rake a float", "chips False", "balances in a list", "stacks None", "button a float"])


@JOURNALS
@MALFORMED
def test_a_run_of_figures_that_only_compare_equal_is_refused_by_every_entry_on_empty_files(files, dealt, number):
    src, dst = files
    empty, nothing = books(dst), rows(src)
    store, ledger = opened(src), cl.CashLedger(dst)
    step = advance_rebuy_session(dealt, FUNDING, store, "S")
    booked = resume_rebuy_checked(dealt, PLAN, FUNDING, store, ledger, cl)
    store.close()
    ledger.close()
    assert (step.status, step.code, step.hand_no, step.submitted) == ("rejected", "bad_type", number, False)
    assert (booked.ok, booked.code, booked.path, booked.hand_no, booked.sent, booked.scores) == (False, "bad_type", "batch", number, False, ())
    assert settle(src, dst, dealt) == Settled(False, "bad_type", "batch", number)
    assert books(dst) == empty and rows(src) == nothing


@MALFORMED
def test_such_a_run_gets_no_figure_from_books_already_settled_either(settled, dealt, number):
    src, dst, _ = settled
    before, source = books(dst), rows(src)
    assert settle(src, dst, dealt) == Settled(False, "bad_type", "batch", number)
    assert books(dst) == before and rows(src) == source


# --------------------------------------------------------------------- interruptions


@pytest.mark.parametrize("seam", ["before_commit", "after_commit"])
@pytest.mark.parametrize("at", [1, 8, 26], ids=lambda n: f"sending-{n}")
def test_a_fault_while_booking_stops_the_call_and_the_next_one_finishes_as_if_it_had_not_happened(tmp_path, seam, at, settled):
    clean_src, clean, wanted = settled
    src, dst = fresh(tmp_path, MODE[clean_src])
    found = settle(src, dst, seam=seam, at=at)
    source = rows(src)
    assert not found.ok and found.scores == () and found.rake_cents is None and found.booked == at
    done = settle(src, dst)
    assert done.ok and figures(done) == figures(wanted) and done.stored == 0
    assert done.booked == 26 - at + (seam == "before_commit")  # only what was missing
    assert rows(src) == source == rows(clean_src) and books(dst) == books(clean)
    assert settle(src, dst) == replace(wanted, stored=0, booked=0)


@pytest.mark.parametrize("seam", ["before_commit", "after_commit"])
@pytest.mark.parametrize("at", [1, 2], ids=["hand-1", "hand-2"])
def test_a_fault_while_a_hand_is_written_stops_before_any_booking_and_is_made_good_on_reopening(tmp_path, seam, at, settled):
    clean_src, clean_dst, wanted = settled
    src, dst = fresh(tmp_path, MODE[clean_src])
    empty = books(dst)
    found = settle(src, dst, hook=seam, at=at)
    assert not found.ok and found.path == "source" and found.booked == 0 and found.stored == at - 1
    assert found.scores == () and books(dst) == empty
    done = settle(src, dst)
    assert done.ok and figures(done) == figures(wanted) and done.booked == 26
    assert done.stored == 2 - at + (seam == "before_commit")
    assert rows(src) == rows(clean_src) and books(dst) == books(clean_dst)
