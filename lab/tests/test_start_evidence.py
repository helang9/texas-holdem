"""CASH-07C: the list of what there is to show before two runs are begun - on a made-up list of files, made-up
records, a made-up host and temporary books.

Issue #1, plan 8181621703 (3). Nothing is started, measured, registered or permitted by what is tested here.
"""

from dataclasses import replace

import pytest

from training import prestart_check
from training.ledger_audit import ON_RECORD, Earlier
from training.prestart_check import CONFLICT, GAP, HELD
from training.start_evidence import (
    HOST,
    PROJECT,
    SECTIONS,
    SIMULATED,
    UNKNOWN,
    Files,
    Listing,
    Seen,
    listing,
)
from training.trial_guard import TrialBook

from .test_cgroup_system import Host
from .test_joint_prestart import pair
from .test_metering_gaps import HAND, Day
from .test_prestart_check import DEP, SHA, content

A, B, C = "1" * 64, "2" * 64, "3" * 64
CODE = (("training/cash_trial.py", A), ("training/t0_timing.py", B))
LIB = (("database/store.py", C),)
HELD_BY = ((SHA, CODE), (DEP, LIB))
GIVEN = (tuple((name, A) for name in ("schedule-t", "lineup-t", "snapshot-0", "stream-t")),
         tuple((name, B) for name in ("schedule-e", "lineup-e", "snapshot-1", "stream-e")))
FILES = Files(HELD_BY, (CODE + LIB, CODE + LIB), GIVEN)
ALL = Seen(True, True, True, True, True)


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "t0.db")


def listed(path, files=FILES, host=ALL, history=ON_RECORD, on_record=None, made_up=False, stages=None, **change):
    """The list, asked for on the one book: the book as it was, nothing registered, no group made, no call recorded,
    no question put to either supervisor's channel - whatever the answer."""
    made, hosts = pair(path, **change)
    stages = made if stages is None else stages(made)
    book = TrialBook(path)
    before = content(path)
    rows = "SELECT (SELECT count(*) FROM trial), (SELECT count(*) FROM once), (SELECT count(*) FROM unconfirmed)"
    counted = book._db.execute(rows).fetchall()
    try:
        with pytest.MonkeyPatch.context() as patched:
            if on_record is not None:
                patched.setattr(prestart_check, "ON_RECORD", on_record)
            found = listing(stages, book, history, files, host, made_up=made_up)
        assert content(path) == before and book._db.in_transaction is False and book._db.execute(rows).fetchall() == counted
    finally:
        book.close()
    assert all(one.supervisor.records == [] for one in made)
    assert not [call for host_ in hosts for call in host_.calls if call[0] != "read"] and all(host_.channels == [] for host_ in hosts)
    assert type(found) is Listing and (found.registered, found.permits) == (0, 0)
    assert found.gaps == tuple(one for one in found.lines if one[2] != HELD)
    assert [one[0] for one in found.lines] == sorted((one[0] for one in found.lines), key=SECTIONS.index)
    return found


def at(found, section=None):
    return {(one[0], one[1]): one[2:] for one in found.gaps if section in (None, one[0])}


def test_material_that_is_all_there_is_a_list_checked_and_nothing_is_registered_or_permitted(path):
    TrialBook(path).close()
    found = listed(path)
    assert found.complete is True and found.project is True and found.gaps == () and found.joint.clear is True
    assert {one[0] for one in found.lines} == set(SECTIONS) and all(one[4] == PROJECT for one in found.lines)
    assert listed(path) == found  # asked again: the same list, and still nothing done


def test_made_up_material_however_complete_says_nothing_about_the_project(path):
    """Plan 8181621703: complete simulated material gives a list checked - no registration, no permit, and not the
    project's. Marked simulated in any one of the three places it can be."""
    TrialBook(path).close()
    found = listed(path, made_up=True, history=())
    assert found.complete is True and found.project is False and {one[4] for one in found.lines} == {SIMULATED}
    found = listed(path, files=replace(FILES, simulated=True))
    assert found.complete is True and found.project is False
    assert {one[0] for one in found.lines if one[4] == SIMULATED} == {"files", "inputs"}  # the rest is the project's, and is shown apart
    found = listed(path, host=replace(ALL, simulated=True))
    assert found.complete is True and found.project is False and {one[0] for one in found.lines if one[4] == SIMULATED} == {"host"}
    found = listed(path, host=replace(ALL, simulated="no"), files=replace(FILES, simulated=None))  # not said to be the project's: not the project's
    assert found.project is False and {one[0] for one in found.lines if one[4] == SIMULATED} == {"files", "inputs", "host"}


@pytest.mark.parametrize("which", [0, 1])
def test_two_runs_that_name_one_commit_and_load_two_different_files_are_found(path, which):
    """Plan 8181621703: both say the one commit; one of them would load another file under the same path."""
    TrialBook(path).close()
    other = (("training/cash_trial.py", C), CODE[1]) + LIB
    loaded = (other, CODE + LIB) if which == 0 else (CODE + LIB, other)
    found = listed(path, files=replace(FILES, loaded=loaded))
    assert found.complete is False and found.joint.clear is True  # the names and the book are in order: the files are not
    assert at(found) == {("files", f"{which}:training/cash_trial.py"): (CONFLICT, "file_differs", PROJECT),
                         ("files", "both:training/cash_trial.py"): (CONFLICT, "ends_differ", PROJECT)}


def test_both_runs_loading_the_same_wrong_file_is_found_as_well(path):
    TrialBook(path).close()
    other = (("training/cash_trial.py", C), CODE[1]) + LIB
    found = listed(path, files=replace(FILES, loaded=(other, other)))
    assert at(found) == {("files", f"{n}:training/cash_trial.py"): (CONFLICT, "file_differs", PROJECT) for n in (0, 1)}


@pytest.mark.parametrize("files, wanted", [
    (replace(FILES, held=((SHA, CODE),)), {("files", f"{n}:{DEP}"): (GAP, "commit_not_listed", UNKNOWN) for n in (0, 1)}
     | {("files", f"{n}:database/store.py"): (CONFLICT, "file_of_no_commit", PROJECT) for n in (0, 1)}),
    (replace(FILES, loaded=(CODE + LIB,)), {("files", f"{n}:loaded"): (GAP, "not_shown", UNKNOWN) for n in (0, 1)}),
    (replace(FILES, loaded=(CODE + LIB, ())), {("files", "1:loaded"): (GAP, "not_shown", UNKNOWN)}),
    (replace(FILES, loaded=(CODE + LIB, CODE + LIB + (("extra.py", A),))), {("files", "1:extra.py"): (CONFLICT, "file_of_no_commit", PROJECT)}),
    (replace(FILES, held=((SHA, CODE), (DEP, LIB + (("training/t0_timing.py", C),)))),
     {("files", f"{n}:training/t0_timing.py"): (CONFLICT, "commits_differ", PROJECT) for n in (0, 1)}),
    (replace(FILES, held=((SHA, CODE), (DEP, LIB), (SHA, CODE))), {("files", "list"): (GAP, "bad_list", UNKNOWN)}),
    (replace(FILES, held=((SHA[:7], CODE), (SHA, CODE), (DEP, LIB))), {("files", "list"): (GAP, "bad_list", UNKNOWN)}),
    (replace(FILES, loaded=(CODE + LIB, CODE + CODE[:1] + LIB)), {("files", "1:loaded"): (GAP, "not_shown", UNKNOWN)}),
], ids=["a dependency with no list", "one run shown only", "a run that loads nothing", "a file of no commit", "two commits, one path",
        "a commit listed twice", "a short commit", "a path twice"])
def test_each_thing_missing_or_amiss_in_the_list_of_files_is_named(path, files, wanted):
    TrialBook(path).close()
    found = listed(path, files=files)
    assert found.complete is False and found.project is False and at(found) == wanted


@pytest.mark.parametrize("inputs, wanted", [
    ((GIVEN[0][:3], GIVEN[1]), {("inputs", "0:stream-t"): (GAP, "not_shown", UNKNOWN)}),
    ((GIVEN[0],), {("inputs", f"{n}:{name}"): (GAP, "not_shown", UNKNOWN) for n, names in enumerate(GIVEN) for name, _ in names}),
    ((GIVEN[0] + (("another", A),), GIVEN[1]), {("inputs", "0:another"): (CONFLICT, "not_named", PROJECT)}),
], ids=["a stream not shown", "one run's only", "one nobody named"])
def test_each_input_and_snapshot_is_shown_or_is_a_gap(path, inputs, wanted):
    TrialBook(path).close()
    found = listed(path, files=replace(FILES, inputs=inputs))
    assert found.complete is False and at(found) == wanted


def test_one_snapshot_given_to_both_runs_is_one_snapshot(path):
    TrialBook(path).close()
    names = ("schedule-e", "lineup-e", "snapshot-0", "stream-e")
    change = {"second": {"inputs": names}, "second_listed": {"inputs": names}}
    same = (GIVEN[0], tuple((name, A if name == "snapshot-0" else B) for name in names))
    assert listed(path, files=replace(FILES, inputs=same), **change).complete is True
    other = (GIVEN[0], tuple((name, B) for name in names))
    assert at(listed(path, files=replace(FILES, inputs=other), **change)) == {("inputs", "both:snapshot-0"): (CONFLICT, "ends_differ", PROJECT)}


def test_history_that_leaves_out_the_project_s_own_record_is_a_gap_and_nothing_is_worked_out_from_a_bound(path):
    """Plan 8181621703: history not whole. And of 8129000724 only a least use of the speed share is known - 64820 ms:
    shown as that, no balance made of it, no other share's balance touched by it."""
    TrialBook(path).close()
    found = listed(path, history=())
    assert found.complete is False and ("history", "0:records") in at(found) and ("history", "1:records") in at(found)
    found = listed(path)  # the record given: the cash share's balance is known, and the record is still only a bound
    record = [one for one in found.lines if one[1] == "record:scratch-2026-12-27T18:52Z"]
    assert len(record) == 1 and record[0][2] == HELD and record[0][3].startswith("speed:at_least:64820ms:Issue #1") and record[0][4] == PROJECT
    assert [one[3] for one in found.lines if one[1].endswith(":cash:balance")] == ["left:43200000ms"] * 2


def test_a_timing_has_no_balance_while_the_speed_share_s_use_is_only_partly_known(path):
    TrialBook(path).close()
    found = listed(path, kind="speed")
    assert found.complete is False
    gaps = at(found, "history")
    assert gaps[("history", "record:scratch-2026-12-27T18:52Z")][0] == GAP  # of this very share: a gap here
    assert gaps[("history", "0:speed:balance")] == (GAP, "not_known:used_at_least:64820ms", UNKNOWN)
    assert gaps[("history", "both:share")][:2] == (GAP, "balance_unknown")


def test_records_that_cannot_be_read_to_their_end_are_a_gap(path):
    TrialBook(path).close()

    def breaking():
        yield from ON_RECORD
        raise OSError("gone")

    found = listed(path, history=breaking())
    assert found.complete is False and at(found)[("history", "records")] == (GAP, "not_read_to_the_end", UNKNOWN)


def test_a_first_trial_already_on_the_book_and_a_name_taken_are_named(path):
    """Plan 8181621703: there is a first trial already; and a run of the same name."""
    entered, _ = Day(HAND, [("return", 0)]).enter(path, first=True)
    assert entered.state == "settled" if hasattr(entered, "state") else entered is not None
    found = listed(path)
    assert found.complete is False and any(key[0] == "names" for key in at(found))
    assert not any(key[0] in ("files", "inputs") for key in at(found))  # each gap under its own heading
    found = listed(path, on_record=(), history=(Earlier("cash", "earlier", SHA, "run-e", 5, True),), made_up=False)
    assert found.complete is False and any(key[0] == "names" and key[1].startswith("1:") for key in at(found))


@pytest.mark.parametrize("key", HOST)
@pytest.mark.parametrize("said, wanted", [(None, (GAP, "not_known", UNKNOWN)), (False, (GAP, "lacking", PROJECT)), ("yes", (GAP, "not_known", UNKNOWN)),
                                          (1, (GAP, "not_known", UNKNOWN))])
def test_what_is_not_known_of_the_host_is_a_gap_each_by_its_name(path, key, said, wanted):
    """Plan 8181621703: the whole group's end not known - and each of the others the same way."""
    TrialBook(path).close()
    found = listed(path, host=replace(ALL, **{key: said}))
    assert found.complete is False and found.project is False and at(found) == {("host", key): wanted}


def test_a_host_said_to_have_what_a_supervisor_s_system_lacks_is_a_conflict(path):
    TrialBook(path).close()

    def online(stages):
        stages[1].supervisor.system._host.online = True
        return stages

    found = listed(path, stages=online)
    gaps = at(found, "host")
    assert gaps[("host", "no_network")] == (CONFLICT, "supervisor_lacks_it", PROJECT) and gaps[("host", "1:isolation")][0] == GAP
    assert ("host", "0:isolation") not in gaps


@pytest.mark.parametrize("stages", [lambda made: made[:1], lambda made: (made[0], "x"), lambda made: None, lambda made: made + made[:1]])
def test_anything_that_is_not_two_runs_is_listed_as_nothing(path, stages):
    TrialBook(path).close()
    found = listed(path, stages=stages)
    assert found.complete is False and found.project is False and found.joint is None
    assert found.lines == tuple((section, "listed", GAP, "bad_input", UNKNOWN) for section in SECTIONS)


@pytest.mark.parametrize("change", [{"files": None}, {"files": (FILES,)}, {"host": None}, {"host": {"single_core": True}}])
def test_a_list_or_a_host_that_is_not_one_is_listed_as_nothing(path, change):
    TrialBook(path).close()
    found = listed(path, **change)
    assert found.complete is False and {one[3] for one in found.lines} == {"bad_input"}


def test_the_list_is_no_leave_an_entry_asks_again_itself(path):
    """What it rests on is `together`'s own answer, held as it was given: nothing here stands in for the entry's check."""
    TrialBook(path).close()
    found = listed(path)
    assert found.joint.clear is True and found.joint.made_up is False and not hasattr(found, "leave") and Host
