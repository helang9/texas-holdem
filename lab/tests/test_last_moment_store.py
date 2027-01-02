"""CASH-10C, review of f0d9629: a call's record that is changed after the last charge is found, whatever is changed in it, and
no hand is permitted in time that is gone - what is waited for between two runs is taken off before the first group.

Needs what `test_retired_store` needs, and is skipped without it. Every machine is made up, every book a temporary one.
"""

import sqlite3
import sys
from types import SimpleNamespace

import pytest

from . import (
    test_last_look_store as last_look,  # (skipped without what that needs, and this with it)
)
from .test_retired_store import (
    JOURNALS,
    A,
    B,
    E,
    T,
    machine,
    opened,
    taken_away,
    timing,
    trial,
)
from .test_t0_entry import settled

from training import cash_trial, chunk_handover, copy_evidence, t0_entry, t0_timing  # isort: skip
from training.group_supervisor import GroupSupervisor  # isort: skip
from training.trial_guard import HAND_LIMIT  # isort: skip

from .test_joint_linux_store import OnLinux  # isort: skip

_the_project_s_group = last_look._the_project_s_group  # a fixture
rows, said_of = last_look.rows, last_look.said_of
MODULE = {"the timing": t0_timing, "the trial": cash_trial}
LAST = {"the timing": "speed-b", "the trial": "run-e"}
SECOND = 1_000_000


def handed_out(monkeypatch):
    """Every `Handing` that is made from here on, in order: arm a's (or the training's), then arm b's (or the evaluation's)."""
    kept, made = [], chunk_handover.Handing.__init__
    monkeypatch.setattr(chunk_handover.Handing, "__init__", lambda one, *given: (made(one, *given), kept.append(one))[0])
    return kept


def once_charged(monkeypatch, entry, act, run_id=None):
    """`act` when the charge of `run_id` (the last run's) has been made, before the entry goes on."""
    module, done, run_id = MODULE[entry], [], run_id or LAST[entry]
    real = module.charge_after

    def charge_after(book, of, meter, **more):
        found = real(book, of, meter, **more)
        if of == run_id and not done:
            done.append(found)
            act()
        return found

    monkeypatch.setattr(module, "charge_after", charge_after)
    return done


# ------------------------------------------------------------------------------------------------ the calls' records


def one_word(name, value):
    return lambda records: records[0].update({name: value})


def in_place_of(change):
    """Another record where the first was; there are as many as before."""
    return lambda records: records.__setitem__(0, {**records[0], **change})


def out_and_another_in(records):
    records.append({**records.pop(0), "cpu_us": 1})


CHANGES = {
    "one microsecond more": lambda records: records[0].update(cpu_us=records[0]["cpu_us"] + 1),
    "another run's": one_word("run_id", "run-x"),
    "its group not gone": one_word("group_gone", False),
    "1 for True": one_word("group_gone", 1),
    "a word more": one_word("more", None),
    "a word less": lambda records: records[0].pop("wall_us"),
    "a word called otherwise": lambda records: records[0].update(more=records[0].pop("wall_us")),
    "another in its place": in_place_of({"wall_us": 7}),
    "taken out and another put in": out_and_another_in,
    "taken out": lambda records: records.pop(),
    "one more": lambda records: records.append(dict(records[0])),
}


def no_result(found, entry):
    return found.valid is False and (found.nets == found.difference == found.cost_ms == () and found.used_ms is None if entry == "the timing" else found.report is None)


@pytest.mark.parametrize("journal, side", [("DELETE", 0), ("WAL", 1)])
@pytest.mark.parametrize("what", CHANGES)
def test_a_record_that_is_changed_after_the_last_charge_leaves_no_timing(tmp_path, monkeypatch, what, side, journal):
    """P1: a's 500000 us read 500001, its run another's, b's group not gone - and the timing was valid, (500, 500)."""
    host, kept, path = machine(), handed_out(monkeypatch), str(tmp_path / "t0.db")
    done = once_charged(monkeypatch, "the timing", lambda: CHANGES[what](kept[side]._inner.records))
    found, trials, *_ = timing(tmp_path, host, journal)
    assert done and no_result(found, "the timing") and found.reason == "ab"[side] + ":files_differ" and found.taken == ()
    # what was used stays used, what is gone stays gone, and nothing is dealt again
    assert [row[5:7] for row in trials] == [(2, 500), (2, 500)] and taken_away(host) == [A, B] and said_of(path) == ((), 1000, 0)
    log = list(host.sim.log)
    again, trials, *_ = timing(tmp_path, OnLinux(host.sim), journal)
    assert again.valid is False and len(trials) == 2 and host.sim.log == log


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
def test_two_records_changed_about_are_found(tmp_path, monkeypatch, chunk, journal):
    """(chunks of 1: two calls an arm, whose records differ; of 2 there is one, and nothing to change about.)"""
    host, kept = machine(), handed_out(monkeypatch)
    if chunk == 1:  # as the calls of an arm of this machine are alike to the letter, one of them lasted a little longer
        real = host.sim.write
        host.sim.write = lambda fd, data: (real(fd, data), setattr(host.sim, "now", host.sim.now + (b'"yes":true' in data) * len(host.sim.workers)))[0]
    once_charged(monkeypatch, "the timing", lambda: kept[1]._inner.records.reverse())
    found, *_ = timing(tmp_path, host, journal, chunk)
    assert (found.valid, found.reason) == ((False, "b:files_differ") if chunk == 1 else (True, None))
    assert chunk == 2 or kept[1]._inner.records[0] != kept[1]._inner.records[1]


@pytest.mark.parametrize("journal, side, what", [("DELETE", 0, "one microsecond more"), ("WAL", 1, "its group not gone"), ("DELETE", 1, "taken out and another put in"),
                                                 ("WAL", 0, "another in its place"), ("WAL", 0, "one more"), ("DELETE", 1, "another run's")])
def test_and_so_at_the_trial(tmp_path, monkeypatch, journal, side, what):
    """P1: valid and with a report, 4 + 180 hands."""
    host, kept, paths = OnLinux(piece=4096), handed_out(monkeypatch), opened(monkeypatch)
    done = once_charged(monkeypatch, "the trial", lambda: CHANGES[what](kept[side]._inner.records))
    found, trials, *_ = trial(tmp_path, host, journal=journal)
    assert done and no_result(found, "the trial") and found.reason == "report:files_differ" and found.taken == ()
    assert [row[5:7] for row in trials] == [(4, 40), (180, 1800)] and taken_away(host) == [T, E] and said_of(paths[0]) == ((), 0, 1840)
    log = list(host.sim.log)
    again, trials, *_ = trial(tmp_path, OnLinux(host.sim), journal=journal)
    assert (again.valid, again.report) == (False, None) and len(trials) == 2 and host.sim.log == log


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("name, value", [("cpu_us", 7), ("exit", "unsaid"), ("overlap_us", None)])
def test_nor_is_there_one_when_what_was_handed_out_of_a_call_is_altered(tmp_path, monkeypatch, entry, side, name, value):
    """The other record of the same call (10B's): frozen, and altered all the same."""
    host, kept = machine() if entry == "the timing" else OnLinux(piece=4096), handed_out(monkeypatch)
    once_charged(monkeypatch, entry, lambda: object.__setattr__(kept[side]._inner.handed.records[0], name, value))
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host)
    assert no_result(found, entry) and found.reason.endswith(":files_differ")


def at_the_last_reading(monkeypatch, entry, act):
    """`act` as the meter and the clock have been read for the last time: after all that is looked at when the last run is charged."""
    real, done = t0_entry.Accounts.past, []

    def past(*given):
        found = real(*given)
        done.append(found)
        act()
        return found

    monkeypatch.setattr(t0_entry.Accounts, "past", past)
    return done


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("name", ["run_id", "task", "version", "the system's run"])
@pytest.mark.parametrize("moment", ["the last reading", "the makers"])
def test_whose_a_supervisor_is_is_asked_as_late_as_its_records(tmp_path, monkeypatch, entry, side, name, moment):
    """It was asked before the makers of the groups were: another's by then, and the result was given."""
    host, kept, state = machine() if entry == "the timing" else OnLinux(piece=4096), handed_out(monkeypatch), []

    def act():
        inner = kept[side]._inner
        setattr(*((inner.system, "_run") if name == "the system's run" else (inner, name)), "x")

    if moment == "the last reading":
        state = at_the_last_reading(monkeypatch, entry, act)
    else:
        real = copy_evidence.Beside.unfit
        monkeypatch.setattr(copy_evidence.Beside, "unfit", lambda *given: (real(*given), state.append(None), act())[0])
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host)
    assert len(state) == 1 and no_result(found, entry) and (["ab", ("training", "evaluation")][entry == "the trial"][side] in found.reason or found.reason == "report:files_differ")


def by_another(path):
    db = sqlite3.connect(path, timeout=1)
    db.execute("UPDATE tail SET ms = ms + 1")
    db.commit()
    db.close()


@JOURNALS
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("who", ["another", "another, and put back", "its own", "left open"])
def test_what_is_written_to_the_book_at_the_last_reading_is_found_without_reading_it(tmp_path, monkeypatch, entry, who, journal):
    """After it no connection is opened and no row read. The book's own word of whether anybody wrote to it is enough."""
    host, paths, books = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch), []
    keep = t0_entry.Accounts.__init__
    monkeypatch.setattr(t0_entry.Accounts, "__init__", lambda one, book, *more: (books.append(book), keep(one, book, *more))[1])

    def write():
        if who.startswith("another"):
            by_another(paths[0])
            if "back" in who:
                db = sqlite3.connect(paths[0])
                db.execute("UPDATE tail SET ms = ms - 1")
                db.commit()
                db.close()
        else:
            if who == "left open":
                books[0]._db.execute("BEGIN")
            else:
                books[0]._db.execute("UPDATE tail SET ms = ms + 1")

    done = at_the_last_reading(monkeypatch, entry, write)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    assert done == [False] and no_result(found, entry) and found.reason.endswith(":account_differs")
    assert len(rows(paths[0])["unconfirmed"]) == 1  # ... and the book is stopped on it


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_nothing_is_opened_or_read_through_after_the_last_reading(tmp_path, monkeypatch, entry):
    """What is looked at then is in nobody's figure, so it has a fixed most to it: which files, what is in memory, and once the rows that were written
    last, for what was used since the last charge is booked then (review 8285079439)."""
    host, opens, state = machine() if entry == "the timing" else OnLinux(piece=4096), [], []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *given, **more: (opens.append(len(state)), real(*given, **more))[1])
    end = t0_entry.Accounts.end
    monkeypatch.setattr(t0_entry.Accounts, "end", lambda one: (state.clear(), end(one))[1])  # (the result is made; what follows is a test's)
    names = ("_reads_again", "_mark", "_intact")
    for name in names:
        was = getattr(t0_timing, name)
        monkeypatch.setattr(t0_timing, name, lambda *given, was=was, **more: (opens.append(len(state)), was(*given, **more))[1])
    last = t0_entry.Accounts.last
    monkeypatch.setattr(t0_entry.Accounts, "last", lambda one: (opens.append(len(state)), last(one))[1])
    done = at_the_last_reading(monkeypatch, entry, lambda: state.append(None))
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host)
    assert found.valid is True and done == [False] and opens and set(opens) == {0, 1} and opens.count(1) == 2  # (`last`, and its connection)


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("which", [0, 1, -1])
def test_a_file_that_is_written_to_at_the_last_reading_is_found(tmp_path, monkeypatch, entry, which):
    host, pairs = machine() if entry == "the timing" else OnLinux(piece=4096), []
    real = t0_timing._light_mark
    monkeypatch.setattr(t0_timing, "_light_mark", lambda pair: (pairs.append(pair), real(pair))[1])

    def write():
        path = chunk_handover._path_of(pairs[which][which % 2])
        with open(path, "ab") as there:
            there.write(b"x")

    done = at_the_last_reading(monkeypatch, entry, write)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host)
    assert done == [False] and no_result(found, entry) and found.reason.endswith(":files_differ")


MOMENTS = {"as the book is looked at last": (t0_entry.Accounts, "last"), "as the makers are asked last": (copy_evidence.Beside, "unfit"),
           "as the files are": (t0_timing, "_light_mark")}


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("moment", MOMENTS)
def test_whenever_it_is_until_the_result_is_given(tmp_path, monkeypatch, entry, moment):
    """Not only right after the charge: at each thing that is asked after it, the last of them too."""
    host, kept, state = machine() if entry == "the timing" else OnLinux(piece=4096), handed_out(monkeypatch), []
    done = once_charged(monkeypatch, entry, lambda: state.append(None))
    owner, name = MOMENTS[moment]
    real = getattr(owner, name)

    def asked(*given):
        found = real(*given)
        if done:
            kept[0]._inner.records[0]["cpu_us"] = 1
        return found

    monkeypatch.setattr(owner, name, asked)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host)
    assert state and no_result(found, entry) and found.reason.endswith(":files_differ")


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_what_is_given_is_the_entry_s_own_copy(tmp_path, monkeypatch, entry):
    """What is altered of the runs' own objects after the last charge is not in what is given out: the records of both runs, and
    the report."""
    host, made, theirs = machine() if entry == "the timing" else OnLinux(piece=4096), [], []
    real, keep = cash_trial.evaluated, t0_entry.run_t0

    def evaluated(*given):
        found = real(*given)
        theirs.append(found[0])
        return found

    monkeypatch.setattr(cash_trial, "evaluated", evaluated)
    monkeypatch.setattr(t0_entry, "run_t0", lambda *given, **more: (made.append(keep(*given, **more)), made[-1])[1])

    def alter():
        for one in made:
            object.__setattr__(one.outcome, "cpu_ms", 1)
            object.__setattr__(one.outcome, "hands", 1)
            object.__setattr__(one, "over", 77)
        for one in theirs:
            one.clear()

    once_charged(monkeypatch, entry, alter)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host)
    assert len(made) == 2 and found.valid is True, found.reason
    both = found.records if entry == "the timing" else (found.training, found.evaluation)
    assert [(one.outcome.hands, one.outcome.cpu_ms, one.over) for one in both] == ([(2, 500, False)] * 2 if entry == "the timing" else [(4, 40, False), (180, 1800, False)])
    assert entry == "the timing" and (found.hands, found.trial_ms) == ((2, 2), (500, 500)) or found.report["scored"] is True


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("of", ["the clock", "the meter"])
@pytest.mark.parametrize("seconds, good", [(20, True), (61, False)])
def test_the_time_the_last_looks_take_hides_no_overrun(tmp_path, monkeypatch, entry, of, seconds, good):
    """What is looked at after the last charge is as long as there may be calls, and is counted to the last run by nothing. So the
    clock and the meter are looked at once more when it is done: past the limit there is no result, and what was used is booked. Within it that reading's processor time is the last run's like all before
    it (review of c274492: 20 s of it were in nothing), and what only the clock showed is none."""
    host, paths, done = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch), []
    charged, real = once_charged(monkeypatch, entry, lambda: None), chunk_handover.Handing.still

    def still(one):
        if charged and not done:
            done.append(None)
            if of == "the clock":
                host.sim.now += seconds * 1_000_000
            else:
                last_look.more_time(host, seconds * 1_000_000)
        return real(one)

    monkeypatch.setattr(chunk_handover.Handing, "still", still)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host)
    assert done and found.valid is good and (good or no_result(found, entry))
    assert found.reason == (None if good else "b:over" if entry == "the timing" else "report:over_limit")
    tail = rows(paths[0])["tail"][-1]
    assert (tail[1], tail[3]) == (LAST[entry], int(not good)) and tail[2] == (seconds * 1000 if of == "the meter" else 0)
    if entry == "the timing" and good:
        assert found.cost_ms == (500, 500 + tail[2])


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("of", ["the clock", "the meter"])
@pytest.mark.parametrize("look", ["the book", "the marks", "the copy"])
def test_whichever_of_the_looks_before_the_last_reading_it_is(tmp_path, monkeypatch, entry, of, look):
    """All that opens anything or reads a row after the last charge is before that reading: 61 s in any of it are seen, and booked."""
    host, paths, done = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch), []
    charged = once_charged(monkeypatch, entry, lambda: None)
    owner, name = {"the book": (t0_entry.Accounts, "last"), "the marks": (t0_timing, "_light_mark"), "the copy": (MODULE[entry], "light")}[look]
    real = getattr(owner, name)

    def asked(*given):
        found = real(*given)
        if charged:
            if not done:
                last_look.more_time(host, 61 * SECOND) if of == "the meter" else setattr(host.sim, "now", host.sim.now + 61 * SECOND)
            done.append(None)
        return found

    monkeypatch.setattr(owner, name, asked)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host)
    assert done and no_result(found, entry) and found.reason == ("b:over" if entry == "the timing" else "report:over_limit")
    tail = rows(paths[0])["tail"][-1]
    assert (tail[1], tail[3], tail[2]) == (LAST[entry], 1, 61_000 if of == "the meter" else 0)


@pytest.mark.parametrize("ms, good", [(-1, True), (0, False)])
def test_what_is_left_of_the_evaluation_s_last_second_is_reckoned_in_at_the_last_reading(tmp_path, monkeypatch, ms, good):
    """250 ms of the freeze's are booked to the training and count against the evaluation: its 60 s less those, less its 1.8. The
    last reading goes by the same sum as the last charge."""
    host, real = OnLinux(piece=4096), cash_trial.load_update
    first, looks = [], []

    def load_update(text):
        if not first:
            first.append(None)
            last_look.more_time(host, 250_000)
        return real(text)

    monkeypatch.setattr(cash_trial, "load_update", load_update)
    charged, last = once_charged(monkeypatch, "the trial", lambda: None), t0_entry.Accounts.last

    def asked(one):
        found = last(one)
        if charged and not looks:
            looks.append(None)
            last_look.more_time(host, (60_000 - 250 - 1_800 + 1 + ms) * 1000)
        return found

    monkeypatch.setattr(t0_entry.Accounts, "last", asked)
    found, *_ = trial(tmp_path, host)
    assert looks and found.training.outside_ms == 250 and (found.valid, found.reason) == ((True, None) if good else (False, "report:over_limit"))


@pytest.mark.parametrize("shown, clock, also, past", [
    ((1.0, 1.0), False, 0, False), ((1.5, 1.4), False, 0, False), ((1.5, 1.401), False, 0, True), ((1.5, 1.4), False, 1, True), ((1.5, 1.401), False, -1, False),
    ((0.999, 1.0), False, 0, True), ((1.0, 0.999), False, 0, True), (None, False, 0, True), ((1.0, float("nan")), False, 0, True), ((1.0, 1.0), True, 0, True)])
def test_what_is_past_the_limit_at_the_last_reading(tmp_path, shown, clock, also, past):
    """100 ms of 1000 used in the trial, none after it; the reading left was (1.0, 1.0)."""
    book, _, one, _ = settled(str(tmp_path / "t0.db"))
    one.waiting = lambda run_id: ((1.0, 1.0), 1000, 100, (0, 0))
    assert one.past(lambda: shown, lambda: clock, also) is past
    book.close()


def test_how_long_the_records_are_looked_at_has_a_bound(monkeypatch):
    """No more calls than the hands of a budget and one: more are none of a run's, and are not gone through."""
    looked = []

    class Told(str):
        __slots__ = ()
        __hash__ = str.__hash__

        def __eq__(self, other):
            looked.append(None)
            return str.__eq__(self, other)

    def handing(number):
        one = chunk_handover.Handing(SimpleNamespace(task="t", version="v", run_id="r", records=[]), "/book", ())
        one._inner.records.extend({"task": Told("t"), "cpu_us": n} for n in range(number))  # the same words, and other objects
        one._held = chunk_handover._pinned(SimpleNamespace(records=[{"task": Told("t"), "cpu_us": n} for n in range(number)]))
        return one

    most = handing(HAND_LIMIT + 1)
    assert most.still() is True and len(looked) == HAND_LIMIT + 1  # each word of each record once
    looked.clear()
    most._inner.records.append({"task": Told("t"), "cpu_us": 0})
    assert most.still() is False and looked == []  # another number of them: not one is looked at
    assert handing(HAND_LIMIT + 2).still() is False and looked == []


# --------------------------------------------------------------------------------------------- the time that is left


def watched(monkeypatch, host):
    """(what every call was given of the clock, when every hand was permitted): each with the run, in microseconds."""
    given, permitted, call, write = [], [], chunk_handover.Handing.call, host.sim.write

    def called(one, step, args, cpu_left, wall_left):
        given.append((one.run_id, wall_left, host.sim.now))
        return call(one, step, args, cpu_left, wall_left)

    def written(fd, data):
        was, cost = host.sim.now, host.sim.cost
        found = write(fd, data)
        if host.sim.now - was >= cost:
            permitted.extend((given[-1][0], was + cost * n) for n in range((host.sim.now - was) // cost))
        return found

    monkeypatch.setattr(chunk_handover.Handing, "call", called)
    host.sim.write = written
    return given, permitted


def waits(monkeypatch, host, us, then=None):
    """The time stands `us` further when the training has been charged for the last time; `at`: where it stood before."""
    at = []

    def wait():
        at.append(host.sim.now)
        host.sim.now += us
        if then is not None:
            raise then

    once_charged(monkeypatch, "the trial", wait, "run-t")
    return at


# The guard gives no permit once 59 s are gone since the evaluation's start, nor one for a hand that would not end by then if
# it is as long as the longest before it; a hand lasts 10 ms.
LEFT = [(57_190_000, 180), (57_200_000, 180), (57_200_001, 179), (58 * SECOND - 1, 100), (58 * SECOND, 100), (58 * SECOND + 1, 99), (58_990_001, 1),
        (59 * SECOND - 1, 1), (59 * SECOND, 0), (59 * SECOND + 1, 0), (60 * SECOND - 1, 0), (60 * SECOND, 0), (60 * SECOND + 1, 0)]


@pytest.mark.parametrize("us, hands, journal", [(*one, journal) for at, one in enumerate(LEFT) for journal in (("DELETE", "WAL") if one[0] % SECOND == 0 else (("DELETE", "WAL")[at % 2],))])
def test_what_is_waited_for_before_the_evaluation_is_taken_off_what_it_may_deal_in(tmp_path, monkeypatch, us, hands, journal):
    """P1: 59 s waited, and the call was given 59 s: 180 permits, the last at 60.79 s. 58 s: 180, 80 of them in the second kept
    for the closing - and a report."""
    host, paths = OnLinux(piece=4096), opened(monkeypatch)
    (given, permitted), at = watched(monkeypatch, host), waits(monkeypatch, host, us)
    found, *_ = trial(tmp_path, host, journal=journal)
    opened_at, theirs = at[0], [when for run_id, when in permitted if run_id == "run-e"]
    assert [(left, when - opened_at) for run_id, left, when in given if run_id == "run-e"] == ([(59 * SECOND - us, us)] if us < 59 * SECOND else [])
    assert len(theirs) == hands and all(when - opened_at < 59 * SECOND for when in theirs)
    good = us == 57_190_000  # (10 ms more, and all hands are dealt and end at the guard's limit: stopped there, and no whole run)
    assert (found.valid, found.report is not None) == (good, good) and host.sim.count("mkdir") == 1 + (us < 59 * SECOND)
    # (one hand that ends after it: a call that lasted longer than it was given is not known to be over - review 8167235565)
    assert found.reason == (None if good else "evaluation:wall_overrun" if hands == 0 else "evaluation:group_not_stopped" if hands == 1 else "evaluation:wall_limit")
    # what was used is there, once, and opened again nothing is dealt
    used = said_of(paths[0])[2]
    assert (used >= 40 + 10 * hands or (hands == 1 and found.evaluation.outcome.cpu_ms == 59_000)) and [row[1] for row in rows(paths[0])["run"]] == ["run-t", "run-e"][:1 + (us < 59 * SECOND)]
    log = list(host.sim.log)
    again, *_ = trial(tmp_path, OnLinux(host.sim), journal=journal)
    assert (again.valid, again.report) == (False, None) and host.sim.log == log and said_of(paths[0])[2] == used


@pytest.mark.parametrize("chunk, journal", [(1, "DELETE"), (7, "WAL"), (180, "DELETE")])
def test_whatever_the_chunks_are(tmp_path, monkeypatch, chunk, journal):
    host = OnLinux(piece=4096)
    (given, permitted), at = watched(monkeypatch, host), waits(monkeypatch, host, 58_900_000)
    found, *_ = trial(tmp_path, host, chunk=(4, chunk), journal=journal)
    theirs = [when - at[0] for run_id, when in permitted if run_id == "run-e"]
    assert len(theirs) == 10 and max(theirs) == 58_990_000 and (found.valid, found.report) == (False, None)
    assert all(left == 59 * SECOND - (when - at[0]) for run_id, left, when in given if run_id == "run-e")


@JOURNALS
@pytest.mark.parametrize("us", [SECOND, 59 * SECOND])
def test_a_wait_that_is_broken_off_begins_no_evaluation_then_or_later(tmp_path, monkeypatch, us, journal):
    host, paths = OnLinux(piece=4096), opened(monkeypatch)
    with monkeypatch.context() as patch:
        waits(patch, host, us, KeyboardInterrupt())
        with pytest.raises(KeyboardInterrupt):
            trial(tmp_path, host, journal=journal)
    assert host.sim.count("mkdir") == 1 and said_of(paths[0])[2] == 40 and [row[1] for row in rows(paths[0])["run"]] == ["run-t"]
    log = list(host.sim.log)
    again, *_ = trial(tmp_path, OnLinux(host.sim), journal=journal)
    assert (again.valid, again.report) == (False, None) and host.sim.log == log and said_of(paths[0])[2] == 40


STEPS = {"the names": (cash_trial, "precheck"), "the audit": (cash_trial, "audit"), "the accounts": (t0_entry.Accounts, "last"), "the claim": (t0_entry, "_top"),
         "the registration": (t0_entry.Accounts, "rests"), "what it is held to": (t0_entry.Accounts, "taken_over")}


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("seconds", [58, 59])
def test_wherever_the_time_goes_before_the_first_group(tmp_path, monkeypatch, step, seconds):
    """The handing over, the accounts, the registration, what the guard asks before a call: all of it is off what is left."""
    host = OnLinux(piece=4096)
    (given, permitted), at = watched(monkeypatch, host), waits(monkeypatch, host, 0)
    owner, name = STEPS[step]
    real, done = getattr(owner, name), []

    def slow(*more, **words):
        found = real(*more, **words)
        db = more[0]._book._db if step == "what it is held to" else None
        if at and not done and (db is None or not db.in_transaction):  # (`taken_over`: as the guard asks it, before the call)
            done.append(None)
            host.sim.now += seconds * SECOND
        return found

    monkeypatch.setattr(owner, name, slow)
    found, *_ = trial(tmp_path, host)
    theirs = [when - at[0] for run_id, when in permitted if run_id == "run-e"]
    assert done and found.valid is False and found.report is None
    assert len(theirs) == (100 if seconds == 58 else 0) and all(when < 59 * SECOND for when in theirs)
    assert [left for run_id, left, _ in given if run_id == "run-e"] == ([SECOND] if seconds == 58 else []) and host.sim.count("mkdir") == (2 if seconds == 58 else 1)


@pytest.mark.parametrize("seconds", [0, 3])
def test_what_the_call_is_made_ready_in_is_off_what_it_is_given(tmp_path, monkeypatch, seconds):
    """Its files looked up, its order written: the supervisor measures from when it is called, and was given all of it."""
    host, real, seen = OnLinux(piece=4096), chunk_handover.Handing._counts, []
    call = GroupSupervisor.call

    def counts(one, run):
        if one.run_id == "run-e" and not seen:
            host.sim.now += seconds * SECOND
        return real(one, run)

    monkeypatch.setattr(chunk_handover.Handing, "_counts", counts)
    monkeypatch.setattr(GroupSupervisor, "call", lambda one, step, args, cpu, wall: (seen.append(wall) if one.run_id == "run-e" else None, call(one, step, args, cpu, wall))[1])
    found, *_ = trial(tmp_path, host)
    assert found.valid is True and seen == [(59 - seconds) * SECOND]


@JOURNALS
@pytest.mark.parametrize("us, permits", [(58 * SECOND, 2), (58_500_000 - 1, 2), (58_500_001, 1), (58_750_000, 1), (59 * SECOND - 1, 1), (59 * SECOND, 0), (59 * SECOND + 1, 0), (60 * SECOND, 0)])
def test_what_is_waited_for_between_the_arms_is_off_arm_b_s(tmp_path, monkeypatch, us, permits, journal):
    """The same of the timing: arm b's time begins where arm a's ended. A hand lasts 250 ms."""
    host = machine()
    given, permitted = watched(monkeypatch, host)
    at = []
    once_charged(monkeypatch, "the timing", lambda: (at.append(host.sim.now), setattr(host.sim, "now", host.sim.now + us)), "speed-a")
    found, *_ = timing(tmp_path, host, journal)
    theirs = [when - at[0] for run_id, when in permitted if run_id == "speed-b"]
    assert len(theirs) == permits and all(when < 59 * SECOND for when in theirs) and found.valid is (us == 58 * SECOND)  # (else with no room for another like it: at its limit)
    assert [left for run_id, left, _ in given if run_id == "speed-b"] == ([59 * SECOND - us] if us < 59 * SECOND else [])


@pytest.mark.parametrize("ms, good", [(0, True), (125, True), (55_000, True), (57_500, False), (58_990, False), (59_000, False)])
def test_the_processor_s_time_that_is_used_before_the_evaluation_is_off_it_too(tmp_path, monkeypatch, ms, good):
    """What is used after the training's last charge and before the evaluation is at its own door: the guard has it off what it gives."""
    host, seen, call = OnLinux(piece=4096), [], chunk_handover.Handing.call
    monkeypatch.setattr(chunk_handover.Handing, "call", lambda one, step, args, cpu, wall: (seen.append((one.run_id, cpu)), call(one, step, args, cpu, wall))[1])
    once_charged(monkeypatch, "the trial", lambda: last_look.more_time(host, ms * 1000), "run-t")
    found, *_ = trial(tmp_path, host)
    assert [cpu for run_id, cpu in seen if run_id == "run-e"] == ([59 * SECOND - ms * 1000] if ms < 59_000 else [])
    assert (found.valid, found.report is not None) == (good, good)


# ------------------------------------------------------------------------- the time the asking takes, and the making ready


def in_the_nth_asking(monkeypatch, entry, since, nth, act):
    """`act` in the `nth` asking the guard makes of what the last run is held to, once `since` is not empty."""
    asked, real = [], copy_evidence.Beside.last

    def last(*given):
        found, frame = real(*given), sys._getframe(1)
        while frame is not None and frame.f_code.co_name not in ("barred", "_run_t0", "call"):
            frame = frame.f_back
        if since and frame is not None and frame.f_code.co_name == "barred":
            asked.append(None)
            if len(asked) == nth:
                act()
        return found

    monkeypatch.setattr(copy_evidence.Beside, "last", last)
    return asked


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("nth", [1, 2, 3, 4, 5, 6])
@pytest.mark.parametrize("seconds, journal", [(59, "DELETE"), (59, "WAL"), (61, "WAL")])
def test_whichever_asking_the_time_goes_in_no_hand_and_no_group_comes_after_it(tmp_path, monkeypatch, entry, nth, seconds, journal):
    """The first is before the call, the second when it is ready to be made, the others before a hand each. A permit was given at
    59 s and at 61 s: the last asking came after the last look at the clock."""
    host = machine() if entry == "the timing" else OnLinux(piece=4096)
    _, permitted = watched(monkeypatch, host)
    at, groups, make = [], [], host.sim.mkdir
    once_charged(monkeypatch, entry, lambda: at.append(host.sim.now), {"the timing": "speed-a", "the trial": "run-t"}[entry])
    host.sim.mkdir = lambda path: (groups.append(host.sim.now), make(path))[1]
    asked = in_the_nth_asking(monkeypatch, entry, at, nth, lambda: setattr(host.sim, "now", host.sim.now + seconds * SECOND))
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    theirs = [when - at[0] for run_id, when in permitted if run_id == LAST[entry]]
    hands = max(nth - 3 if entry == "the trial" else (nth - 1) // 2 - 1, 0)  # (the timing's guard asks two things before a hand)
    assert len(asked) in (nth, nth + 1) and len(theirs) == hands and all(when < 59 * SECOND for when in theirs) and no_result(found, entry)
    assert len(groups) == (2 if nth > 2 else 1) and all(when - at[0] < 59 * SECOND for when in groups)


@pytest.mark.parametrize("where", ["asked before the call", "made ready"])
@pytest.mark.parametrize("cost, journal", [(170_000, "DELETE"), (200_000, "WAL"), (200_000, "DELETE")])
def test_the_processor_s_time_before_a_group_is_made_is_off_what_it_is_given(tmp_path, monkeypatch, where, cost, journal):
    """P1/P2: 29 s used, 30 left, and 59 given: 25 hands of the evaluation's lay past its 60 s."""
    host, at, given, permits, call = OnLinux(piece=4096), [], [], [], GroupSupervisor.call
    _, permitted = watched(monkeypatch, host)
    once_charged(monkeypatch, "the trial", lambda: at.append(None), "run-t")

    def called(one, step, args, cpu, wall):
        if one.run_id == "run-e":
            given.append((cpu, wall))
            host.sim.cost = cost
        return call(one, step, args, cpu, wall)

    monkeypatch.setattr(GroupSupervisor, "call", called)
    if where == "made ready":
        real = chunk_handover.Handing._counts
        monkeypatch.setattr(chunk_handover.Handing, "_counts", lambda one, run: (last_look.more_time(host, 29 * SECOND) if one.run_id == "run-e" and not permits else None,
                                                                                 permits.append(None) if one.run_id == "run-e" else None, real(one, run))[2])
    else:
        in_the_nth_asking(monkeypatch, "the trial", at, 1, lambda: last_look.more_time(host, 29 * SECOND))
    found, trials, *_ = trial(tmp_path, host, journal=journal)
    hands = len([None for run_id, _ in permitted if run_id == "run-e"])
    assert given == [(30 * SECOND, 59 * SECOND)] and no_result(found, "the trial") and found.reason == ("evaluation:cpu_limit" if cost == 200_000 else "evaluation:cpu_overrun")  # (30 s, or 30.09)
    assert (hands - 1) * cost < 30 * SECOND <= hands * cost and trials[-1][6] <= 59_000 + cost // 1000


@pytest.mark.parametrize("seconds, reason", [(58, "evaluation:wall_limit"), (59, "evaluation:wall_limit"), (60, "evaluation:wall_overrun")])
def test_a_call_that_there_is_no_time_left_for_when_it_is_ready_is_said_to_be_ended_by_that(tmp_path, monkeypatch, seconds, reason):
    """No group is made, and no step has failed."""
    host, seen, real = OnLinux(piece=4096), [], chunk_handover.Handing._counts

    def counts(one, run):
        if one.run_id == "run-e" and not seen:
            seen.append(None)
            host.sim.now += seconds * SECOND
        return real(one, run)

    monkeypatch.setattr(chunk_handover.Handing, "_counts", counts)
    found, trials, *_ = trial(tmp_path, host)
    assert (found.valid, found.reason, found.report) == (False, reason, None) and host.sim.count("mkdir") == 1 and trials[-1][5:7] == (0, 0)


@pytest.mark.parametrize("moves, groups, given", [((0, 0), 1, 50), ((0, 49), 1, 1), ((0, 50), 0, None), ((0, 51), 0, None), ((1, 0), 0, None), ((None, 0), 1, 50),
                                                  ((0, None), 0, None)])
def test_the_supervisor_s_own_clock_while_a_call_is_made_ready(monkeypatch, moves, groups, given):
    """With exactly nothing left, or a clock that went back or stopped answering meanwhile, no group is made. (A clock that cannot
    be read at the start is the supervisor's to find out.)"""
    calls, shown = [], list(moves)
    inner = SimpleNamespace(task="t", version="v", run_id="r", records=[], system=SimpleNamespace(run_id="r", clock_us=lambda: shown.pop(0)),
                            call=lambda step, args, cpu, wall: (calls.append((cpu, wall)), chunk_handover.Supervised("stopped", None, False))[1])
    one = chunk_handover.Handing(inner, "/book", ())
    for name, value in {"_bound": (), "_needed": ((0, ()), ()), "_counts": []}.items():
        monkeypatch.setattr(one, name, lambda run, value=value: value)
    monkeypatch.setattr(one, "_pinned", ())
    monkeypatch.setattr(chunk_handover, "made_of", lambda run: ("table", {}))
    run = type("Run", (), {"_run_id": "r", "_trial_id": "x", "_confirmed": (0, 0), "step": lambda self: None})()
    said = one.call(run.step, (1, (1,), ("a",), lambda: True), 70, 50)
    assert len(calls) == groups and (calls == [(70, given)] if groups else said == chunk_handover.Supervised("raised", None, True, 0))


@pytest.mark.parametrize("what", ["the line as it is read", "another kind of record"])
def test_what_is_taken_down_of_a_call_is_what_it_was(what):
    """A line that is another by the time it has been read twice is no record; and a record of the same words and another kind is not
    the one that was handed out."""
    import dataclasses

    First, Second = (dataclasses.make_dataclass(name, [("run_id", str)]) for name in ("First", "Second"))
    line = {"task": "t", "version": "v", "run_id": "r", "ended": "returned", "group_gone": True, "cpu_us": 1, "least_cpu_us": 1, "wall_us": 1}
    inner = SimpleNamespace(task="t", version="v", run_id="r", records=[], handed=SimpleNamespace(records=[First("r")]))
    one, said = chunk_handover.Handing(inner, "/book", ()), chunk_handover.Supervised("returned", 1, True, 1)

    class Told(list):
        def __iter__(self):
            found = list(list.__iter__(self))
            self[0] = {**self[0], "wall_us": self[0]["wall_us"] + 1}
            return iter(found)

    inner.records = Told([line]) if what == "the line as it is read" else [line]
    assert one._recorded(said, 10) is (what != "the line as it is read")
    if what != "the line as it is read":
        assert one.still() is True
        inner.handed.records[0] = Second("r")
        assert one.still() is False
