"""D02-04G with D02-04F: hands dealt in memory, then written through the checked cash-game entry.

`database/hand_store.py` and `database/cash_continuity.py` of the cash-game
chain (#20) are not part of this branch. Without them this module is skipped;
in a throw-away copy with both added it runs the cases of Issue #1, comment
8090963445, on temporary files, in both journal modes.
"""

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
cash_continuity = pytest.importorskip("database.cash_continuity",
                                      reason="database/cash_continuity.py of #20 is not in this branch")

from database.referee_cash import advance_cash_session
from database.referee_deal import Dealt
from database.referee_resume import Step

from .test_referee_cash_store import advance
from .test_referee_deal import SHORT, SIX, THREE, run, texts
from .test_referee_lookup_store import filled
from .test_referee_resume import MATCHED, advanced
from .test_referee_resume_store import texts as stored
from .test_referee_submit_store import JOURNALS, opened, rows

RUNS = pytest.mark.parametrize("case, net, rake", [(SIX, (-100, 0, 100, 0, 0, 0), 0), (SHORT, (36, -50), 14),
                                                   (THREE, (0, 0, 0), 0)], ids=["six", "short", "three"])


@pytest.fixture
def file(tmp_path):
    return str(tmp_path / "hands.db")


@JOURNALS
@RUNS
def test_a_dealt_run_is_written_a_hand_at_a_call_and_then_matches(file, journal, case, net, rake):
    found, _ = run(*case)
    hands, wanted = list(found.hands), texts(found)
    assert found.status == "complete"
    filled(file, journal)
    for number in range(1, len(hands) + 1):  # the file is opened anew for every call
        assert advance(file, hands, entry=advance_cash_session) == (advanced(number), 2, 1)
        assert stored(file) == wanted[:number]
    before = rows(file)
    assert advance(file, hands, entry=advance_cash_session) == (MATCHED, 1, 0) and rows(file) == before
    store = opened(file)
    whole = cash_continuity.check_session(store, "S")
    store.close()
    assert (whole.ok, whole.hands, whole.net, whole.rake) == (True, len(hands), net, rake)


@JOURNALS
def test_the_hands_before_a_boundary_are_a_run_that_can_be_written(file, journal):
    found, _ = run([500, 50], 0, (9, 11, 13), {})
    assert (found.status, found.hand_no) == ("segment_boundary", 3)
    filled(file, journal)
    assert advance(file, found.hands)[0] == advanced(1) and advance(file, found.hands)[0] == advanced(2)
    assert advance(file, found.hands) == (MATCHED, 1, 0) and stored(file) == texts(found)


@JOURNALS
def test_a_run_that_was_refused_leaves_nothing_that_could_be_written(file, journal):
    def shifted(report):
        stacks = list(report["stacks"])
        stacks[0], stacks[1] = stacks[0] + 1, stacks[1] - 1
        return {**report, "stacks": tuple(stacks)}

    found, _ = run(*THREE, spoil={2: shifted})
    assert (found.status, found.hand_no, found.hands) == ("rejected", 2, ())
    filled(file, journal)
    before = rows(file)
    assert advance(file, found.hands) == (MATCHED, 1, 0) and rows(file) == before  # an empty list on an empty file


@JOURNALS
def test_a_dealt_run_against_a_file_holding_another_first_hand_is_a_conflict(file, journal):
    other, _ = run([500, 50], 0, (1,), {})
    found, _ = run(*SHORT)
    filled(file, journal, *other.hands)
    before = rows(file)
    assert advance(file, found.hands) == (Step("conflict", "hand_conflict", 1), 1, 0) and rows(file) == before


# first review (comment 8092010003)


@JOURNALS
@pytest.mark.parametrize("table", ["一号桌", "桌\U0001F0A1"], ids=["chinese", "card"])
def test_a_run_at_a_table_named_beyond_ascii_is_written_and_matches_on_reopening(file, journal, table):
    found, _ = run(*SHORT, table=table)
    filled(file, journal)
    assert advance(file, found.hands) == (advanced(1), 2, 1) and advance(file, found.hands) == (advanced(2), 2, 1)
    assert advance(file, found.hands) == (MATCHED, 1, 0) and stored(file) == texts(found)


@JOURNALS
@pytest.mark.parametrize("table, code", [("", "bad_value"), (chr(0xD800), "unencodable")], ids=["empty", "surrogate"])
def test_hands_at_a_table_the_generator_refuses_would_have_been_refused_by_the_session_too(file, journal, table, code):
    assert run([500, 50], 0, (9,), {}, table=table)[0] == Dealt("rejected", code)
    by_hand = [{**hand, "table": table} for hand in run([500, 50], 0, (9,), {})[0].hands]
    filled(file, journal)
    before = rows(file)
    assert advance(file, by_hand) == (Step("rejected", code), 0, 0) and rows(file) == before
