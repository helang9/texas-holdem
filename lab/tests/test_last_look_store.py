"""CASH-10C, review of 717257a: what looking at the book costs is somebody's, nothing is begun on a book that was altered
since it was confirmed, and a look that did not come out well once is not forgotten.

Needs what `test_held_accounts_store` needs, and is skipped without it. Every machine is made up, every book a temporary one.
"""

import contextlib
import json
import os
import shutil
import sqlite3
import sys
import traceback
from dataclasses import replace
from types import SimpleNamespace

import pytest

from . import (
    test_held_accounts_store as held,  # (skipped without what that needs, and this with it)
)
from .test_retired_store import (
    HALTED,
    JOURNALS,
    A,
    B,
    E,
    T,
    asked,
    changed,
    machine,
    nothing_more,
    nothing_on_the_same_operations,
    opened,
    taken_away,
    timing,
    trial,
)

from training import cash_trial, chunk_handover, copy_evidence, t0_entry, t0_timing  # isort: skip
from training.ledger_audit import audit  # isort: skip
from training.trial_guard import TrialBook  # isort: skip

from .test_joint_linux_store import OnLinux  # isort: skip
from .test_t0_timing import taken_over  # isort: skip

_the_project_s_group = held._the_project_s_group  # a fixture

BAD, a_run_before, more_time, rows = held.BAD, held.a_run_before, held.more_time, held.rows
A_S_LINE = "UPDATE call SET line = replace(line, '\"unsaid\"', '\"waited\"')"
WHO = ("cash", "run-9", "z", True)


def said_of(path):
    """(what stops the book, what its speed runs used, what its cash runs used) as whoever opens it now finds it."""
    book = TrialBook(path)
    try:
        found = audit(book, ())
        return found.stops, found.used_ms["speed"], found.used_ms["cash"]
    finally:
        book.close()


def room(monkeypatch):
    """Less of the cash share used beside the book, so that there is some for another day's runs in it."""
    monkeypatch.setattr(held.retired, "used", lambda real=held.retired.used: real(41_000_000))


def later(path, own, kids, who=WHO, **more):
    """Another task's run, entered afterwards by a meter that shows so much: (its status, how often it was called, its record)."""
    record, calls, _ = taken_over(path, SimpleNamespace(own=own, kids=kids, late=1000.0), who=who, **more)
    return record.outcome.status, len(calls), record


def nobody_goes_on(tmp_path, path, host, journal, own=1.0, kids=1.0):
    """The book is stopped for the same names, for others, and for another task's run - and nothing is asked of a group."""
    was, log = rows(path), list(host.sim.log)
    assert said_of(path)[0] == (("settle_unconfirmed", ""),)
    nothing_more(tmp_path, path, host.sim, HALTED, journal)
    for who in (WHO, ("speed", "speed-9", "z", False)):
        status, calls, _ = later(path, own, kids, who)
        assert (status, calls) == ("refused", 0)
    now = rows(path)
    assert {name: now[name] for name in was if name != "highest"} == {name: was[name] for name in was if name != "highest"} and host.sim.log == log


# ------------------------------------------------------------------------------------------------ what the look costs


def once_all_is_gone(monkeypatch, act):
    """`act` as the book is read the first time after the groups were gone and that was looked at - the last whole look there
    is, wherever it is done - before it says what it has read."""
    gone, done = [], []
    retire, seen = copy_evidence.Beside.retire, t0_entry.Accounts._seen
    monkeypatch.setattr(copy_evidence.Beside, "retire", lambda *given: (retire(*given), gone.append(None))[0])

    def _seen(*given, **more):
        found = seen(*given, **more)
        if gone and not done:
            done.append(None)
            act()
        return found

    monkeypatch.setattr(t0_entry.Accounts, "_seen", _seen)
    return done


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
@pytest.mark.parametrize("ms", [0, 125, 59_500, 59_501, 60_000])
def test_what_the_last_look_at_the_book_takes_is_the_last_arm_s(tmp_path, monkeypatch, journal, ms):
    """P1: 60000 ms there, and the timing was valid at (500, 500); 125, and they were in no figure."""
    host, path = machine(), str(tmp_path / "t0.db")
    done = once_all_is_gone(monkeypatch, lambda: more_time(host, ms * 1000))
    found, trials, *_ = timing(tmp_path, host, journal)
    now, good = rows(path), ms <= 59_500
    assert done and found.valid is good and [row[6] for row in trials] == [500, 500] and taken_away(host) == [A, B]
    assert (found.reason, found.cost_ms, found.used_ms) == ((None, (500, 500 + ms), 1000 + ms) if good else ("b:over", (), None))
    assert [row[1:] for row in now["tail"]] == [("speed-a", 0, 0, 0), ("speed-b", ms, int(not good), 2)]
    assert [row[2:4] for row in now["handover"]] == [(1.0, 1.0 + ms / 1000)] and now["unconfirmed"] == []
    # opened again: it is there, once, and what comes next is charged from where that ends
    assert said_of(path) == ((), 1000 + ms, 0) and host.ops.holds() is True
    status, calls, record = later(path, 1.25, 1.0 + ms / 1000)
    assert (status, calls) == ("completed", 1) and said_of(path) == ((), 1250 + ms, record.outcome.cpu_ms + record.outside_ms)


@JOURNALS
@pytest.mark.parametrize("ms", [58_000, 61_000])
def test_and_so_by_the_clock(tmp_path, monkeypatch, journal, ms):
    host, path = machine(), str(tmp_path / "t0.db")

    def waits():
        host.sim.now += ms * 1000

    once_all_is_gone(monkeypatch, waits)
    found, *_ = timing(tmp_path, host, journal)
    good = ms == 58_000
    assert (found.valid, found.reason) == ((True, None) if good else (False, "b:over")) and [row[2:4] for row in rows(path)["tail"]] == [(0, 0), (0, int(not good))]


@JOURNALS
def test_what_is_waited_for_between_the_arms_is_in_arm_b_s_time(tmp_path, monkeypatch, journal):
    """Between arm a's last reading of the clock and arm b's first: it was in neither's sixty seconds."""
    host, real = machine(), t0_timing.pair_mark

    def pair_mark(*given):
        host.sim.now += 61_000_000
        return real(*given)

    monkeypatch.setattr(t0_timing, "pair_mark", pair_mark)
    found, trials, *_ = timing(tmp_path, host, journal)
    assert found.valid is False and found.reason.startswith("b:") and [row[5] for row in trials[1:]] in ([], [0]) and host.sim.count("mkdir") == 1


@pytest.mark.parametrize("journal, ms", [("DELETE", 125), ("WAL", 125), ("DELETE", 60_000)])
def test_what_the_last_look_at_the_book_takes_is_the_evaluation_s(tmp_path, monkeypatch, journal, ms):
    host, paths = OnLinux(piece=4096), opened(monkeypatch)
    done = once_all_is_gone(monkeypatch, lambda: more_time(host, ms * 1000))
    found, trials, *_ = trial(tmp_path, host, journal=journal)
    now, good = rows(paths[0]), ms == 125
    assert done and [row[5:7] for row in trials] == [(4, 40), (180, 1800)] and taken_away(host) == [T, E]
    assert (found.valid, found.reason, found.report is not None, found.pending_ms) == ((True, None, True, ms) if good else (False, "report:over_limit", False, ms))
    assert found.evaluation.outcome.cpu_ms + found.evaluation.outside_ms == 1800 + ms
    assert [row[1:] for row in now["tail"]] == [("run-t", 0, 0, 0), ("run-e", ms, int(not good), 2)] and now["handover"][0][2:4] == (1.0, 1.84 + ms / 1000)
    assert said_of(paths[0]) == ((), 0, 1840 + ms)
    status, calls, _ = later(paths[0], 1.25, 1.84 + ms / 1000, ("cash", "run-9", "z", False))
    assert (status, calls) == ("completed", 1) and [row[2] for row in rows(paths[0])["tail"]][:2] == [0, ms]


def test_and_what_the_training_s_takes_is_the_training_s(tmp_path, monkeypatch):
    """The look the update and the freeze are charged on: with them, and out of the evaluation's budget."""
    host, paths, seen, done = OnLinux(piece=4096), opened(monkeypatch), t0_entry.Accounts._seen, []

    def _seen(*given, **more):
        found = seen(*given, **more)
        if not done:
            done.append(more_time(host, 125_000))
        return found

    monkeypatch.setattr(t0_entry.Accounts, "_seen", _seen)
    found, *_ = trial(tmp_path, host)
    assert found.valid is True and [row[2] for row in rows(paths[0])["tail"]] == [125, 0] and found.training.outside_ms == 125


class Children:
    """A meter by which other days' runs were the time of children: of its own this process has 0.5 s throughout."""

    kids, late = 0.0, 0.0

    @property
    def own(self):
        return 0.5

    @own.setter
    def own(self, now):
        self.kids += now - 0.5


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_after_the_last_reading_there_is_as_much_to_do_for_any_book(tmp_path, monkeypatch, entry, journal):
    """Counted in statements: with thirty earlier runs in the book, and with none; and no whole look, no audit."""
    counts, whole = [], []
    room(monkeypatch)
    for name, earlier in (("short", 0), ("long", 30)):
        (tmp_path / name).mkdir()
        with monkeypatch.context() as patch:
            host, said = machine() if entry == "the timing" else OnLinux(piece=4096), []

            class Told:
                """`sqlite3` as the entry has it, telling every statement of the connections that are opened by it."""

                def __getattr__(self, name):
                    return getattr(sqlite3, name)

                def connect(self, *given, said=said, **more):
                    db = sqlite3.connect(*given, **more)
                    db.set_trace_callback(said.append)
                    return db

            made = held.retired.TrialBook.__init__
            patch.setattr(t0_entry, "sqlite3", Told())
            patch.setattr(held.retired.TrialBook, "__init__", lambda self, path, made=made, said=said: (made(self, path), self._db.set_trace_callback(said.append))[0])
            for owner, at in ((t0_entry.Accounts, "_seen"), (t0_entry, "_used"), (t0_timing, "audit"), (cash_trial, "audit")):
                whole_one = getattr(owner, at)
                patch.setattr(owner, at, lambda *given, real=whole_one, at=at, said=said, **more: (said.append("whole: " + at), real(*given, **more))[1])
            clock = Children()

            def earlier_runs(path, earlier=earlier, said=said, clock=clock, host=host):
                for n in range(earlier):
                    record, *_ = taken_over(path, clock, who=("speed" if entry == "the timing" else "cash", f"old-{n}", f"old-{n}", False))
                    assert record.outcome.status == "completed"
                more_time(host, int(clock.kids * 1_000_000))
                said.clear()

            real = t0_entry.charge_after

            def charge_after(book, run_id, meter, said=said, real=real, **more):
                def read():
                    now = meter()
                    said.clear()
                    return now

                return real(book, run_id, read, **more)

            patch.setattr(t0_timing if entry == "the timing" else cash_trial, "charge_after", charge_after)
            if entry == "the timing":
                path = str(tmp_path / name / "t0.db")
                changed(path, (f"PRAGMA journal_mode = {journal}",))
                earlier_runs(path)
                found, *_ = timing(tmp_path / name, host, journal)
            else:
                with_runs = held.retired.Stored.handed
                patch.setattr(held.retired.Stored, "handed", lambda made, *given, with_runs=with_runs, run=earlier_runs: (run(made.path), with_runs(made, *given))[1])
                found, *_ = trial(tmp_path / name, host, journal=journal)
            assert found.valid is True, found.reason
            asked_last = [one for one in said if not one.startswith("SELECT * FROM trial ORDER BY rowid")] if entry == "the trial" else said
            counts.append(len(asked_last))
            whole.extend(one for one in asked_last if one.startswith("whole: "))
    assert whole == [] and counts[0] == counts[1] and 0 < counts[0] < 200, counts  # (the same for any book; what says that a charge is under way, and each stop by itself, are in it)


# ------------------------------------------------------------------------------------------------ what a run is begun on


EARLIER = {"+1": "ms = ms + 1", "+1000": "ms = ms + 1000", "less": "ms = ms - 1"}


def between(monkeypatch, entry, moment, act):
    """`act` between the first run's charge and the next one's registration: as it is charged, as the next is about to be
    marked for (or, at the trial, called), and when the book has been marked and that entry has made its own claim."""
    done = []

    def once():
        if not done:
            done.append(None)
            act()

    module = t0_timing if entry == "the timing" else cash_trial
    if moment == "charged":
        real = module.charge_after
        monkeypatch.setattr(module, "charge_after", lambda *given, **more: (real(*given, **more), once())[0])
    elif moment == "about to be begun":
        owner, name = (t0_timing, "pair_mark") if entry == "the timing" else (t0_entry.Accounts, "entered")
        real = getattr(owner, name)

        def noted(*given):
            found = real(*given)
            if entry == "the timing" or given[0]._runs:
                once()
            return found

        monkeypatch.setattr(owner, name, noted)
    else:  # between that entry's claim, which is a transaction of its own, and the one it registers in
        real, readings, entered = t0_entry._Kept, [None] * 3, t0_entry.Accounts.entered

        class Kept(real):
            def __init__(self, *given):
                super().__init__(*given)
                readings.append(None)
                if len(readings) == 2:  # its meter, and its clock
                    once()

        def noted(accounts):
            entered(accounts)
            readings.clear()
            if not accounts._runs:
                readings.extend([None] * 3)

        monkeypatch.setattr(t0_entry, "_Kept", Kept)
        monkeypatch.setattr(t0_entry.Accounts, "entered", noted)
    return done


MOMENTS = ["charged", "about to be begun", "claimed"]


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
@pytest.mark.parametrize("moment", MOMENTS)
@pytest.mark.parametrize("what", ["+1", "+1000", "less"])
def test_arm_b_is_not_begun_on_a_history_that_was_altered(tmp_path, monkeypatch, journal, moment, what):
    """P1: another day's run said to have used 1 ms more, and arm b was registered, had two permits and a group of its own."""
    host = machine()
    path, before = a_run_before(tmp_path, host, journal)
    changed(path, ("UPDATE tail SET ms = ms + 7",))  # (so that it can be less, too)
    was = []
    done = between(monkeypatch, "the timing", moment, lambda: (changed(path, (f"UPDATE tail SET {EARLIER[what]} WHERE run_id = 'speed-0'",)), was.append(rows(path))))
    found, trials, *_ = timing(tmp_path, host, journal)
    now = rows(path)
    assert done and (found.valid, found.cost_ms, found.taken, found.reason) == (False, (), (), "a:account_differs")
    assert host.sim.count("mkdir") == 1 == host.sim.count("fork") and taken_away(host) == [] and host.ops.holds() is False
    assert [row[0] for row in trials] == ["speed:early", "speed:t0-a"] and [row[1] for row in now["run"]] == ["speed-0", "speed-a"] and now["begun"] == was[0]["begun"]
    assert (now["tail"], now["handover"], now["trial"], now["call"]) == tuple(was[0][name] for name in ("tail", "handover", "trial", "call"))  # as it was found
    mark = [json.loads(row[-1]) for row in now["unconfirmed"]]
    assert ["account_differs", "speed-a"] in [one[:2] for one in mark] and said_of(path)[0] == (("settle_unconfirmed", ""),)
    assert before == 250
    nothing_more(tmp_path, path, host.sim, HALTED, journal)


@JOURNALS
@pytest.mark.parametrize("moment", MOMENTS)
@pytest.mark.parametrize("what", ["UPDATE highest SET own = own + 0.001", "UPDATE highest SET children = children - 0.001", "UPDATE handover SET limit_ms = limit_ms + 1",
                                  "UPDATE handover SET children = 0", "UPDATE run SET inputs = '[]' WHERE run_id = 'speed-a'", "INSERT INTO unconfirmed VALUES ('x')"])
def test_nor_on_anything_else_that_was(tmp_path, monkeypatch, journal, moment, what):
    """The highest reading and the limit among them, which its entry raises and takes away itself: read before it does. (A
    highest that is more than it was may be another's entry's; this meter is behind it, and is said to have gone back.)"""
    host, path = machine(), str(tmp_path / "t0.db")
    done = between(monkeypatch, "the timing", moment, lambda: changed(path, (what,)))
    found, trials, *_ = timing(tmp_path, host, journal)
    assert done and found.valid is False and [row[0] for row in trials] == ["speed:t0-a"] and host.sim.count("mkdir") == 1
    assert [row[1] for row in rows(path)["run"]] == ["speed-a"] and rows(path).get("begun", []) == [] and said_of(path)[0] != ()
    now = rows(path)
    assert any(json.loads(row[-1])[0] == "account_differs" for row in now["unconfirmed"] if row[-1] != "x") or what.startswith("INSERT") or \
        ("own + 0.001" in what and moment != "charged" and len(now["anomaly"]) == 1)


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
@pytest.mark.parametrize("moment", MOMENTS)
@pytest.mark.parametrize("what", ["+1", "less"])
def test_the_evaluation_is_not_begun_on_a_history_that_was_altered(tmp_path, monkeypatch, journal, moment, what):
    host, paths, handed, was = OnLinux(piece=4096), opened(monkeypatch), held.retired.Stored.handed, []
    room(monkeypatch)

    def earlier(made, *given):
        assert later(made.path, 0.5, 0.0, ("cash", "run-0", "early", False))[0] == "completed"
        changed(made.path, ("UPDATE tail SET ms = ms + 7",))
        return handed(made, *given)

    monkeypatch.setattr(held.retired.Stored, "handed", earlier)
    done = between(monkeypatch, "the trial", moment, lambda: (
        changed(paths[-1], (f"UPDATE tail SET {EARLIER[what]} WHERE run_id = 'run-0'",)), was.append(rows(paths[-1]))))
    found, trials, *_ = trial(tmp_path, host, journal=journal)
    now = rows(paths[-1])
    assert done and (found.valid, found.report, found.taken, found.reason) == (False, None, (), "training:account_differs")
    assert host.sim.count("mkdir") == 1 and taken_away(host) == [] and host.ops.holds() is False
    assert [row[0] for row in trials] == ["cash:early", "cash:a"] and [row[1] for row in now["run"]] == ["run-0", "run-t"]
    assert (now["tail"], now["handover"], now["trial"]) == tuple(was[0][name] for name in ("tail", "handover", "trial")) and now["unconfirmed"] != []


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
@pytest.mark.parametrize("ms", [0, 125])
def test_what_is_used_meanwhile_by_the_entry_itself_is_no_alteration(tmp_path, monkeypatch, journal, ms):
    """The same history, and 125 ms before the look, at the mark and as the claim is made: arm b's or arm a's, once."""
    host = machine()
    path, before = a_run_before(tmp_path, host, journal)
    for moment in MOMENTS:
        between(monkeypatch, "the timing", moment, lambda: more_time(host, ms * 1000))
    found, *_ = timing(tmp_path, host, journal)
    assert (found.valid, found.reason, found.cost_ms[1]) == (True, None, 500 + 3 * ms) and said_of(path)[:2] == ((), before + found.used_ms)


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
@pytest.mark.parametrize("arm", ["a", "b"])
def test_no_permit_is_given_once_somebody_has_written_to_the_book(tmp_path, monkeypatch, journal, arm):
    """After its registration, before its first permit: one millisecond of another day's run. Its arm has not a hand, and
    what stood before stands; the next arm is not begun."""
    host, count, real = machine(), [], t0_entry.Accounts.taken_over
    path, _ = a_run_before(tmp_path, host, journal)

    def asked_again(accounts, run_id):
        if not accounts._book._db.in_transaction and len(accounts._runs) == "ab".index(arm) and not count:
            count.append(changed(path, (f"UPDATE tail SET {EARLIER['+1']} WHERE run_id = 'speed-0'",)))
        return real(accounts, run_id)

    monkeypatch.setattr(t0_entry.Accounts, "taken_over", asked_again)
    found, trials, *_ = timing(tmp_path, host, journal)
    assert count and (found.valid, found.cost_ms, found.reason) == (False, (), "a:account_differs") and host.ops.holds() is False
    assert [row[5] for row in trials][1:] == [2, 0][:"ab".index(arm)] + [0] and host.sim.count("fork") == "ab".index(arm)
    assert said_of(path)[0] != ()


@JOURNALS
@pytest.mark.parametrize("moment", ["about to be begun", "claimed"])
def test_another_s_entry_that_is_turned_away_is_no_alteration(tmp_path, monkeypatch, journal, moment):
    """It leaves the highest reading its meter has shown, and nothing else: arm b goes on. (Its meter is the same one's.
    Once a run is on it leaves nothing at all: `test_an_entry_that_comes_while_an_arm_runs_...`.)"""
    host, path, came = machine(), str(tmp_path / "t0.db"), []

    def comes():
        more_time(host, 125_000)
        changed(path, ("UPDATE highest SET children = children + 0.125",))
        came.append(None)

    between(monkeypatch, "the timing", moment, comes)
    found, *_ = timing(tmp_path, host, journal)
    assert came == [None] and (found.valid, found.reason, found.cost_ms) == (True, None, (500, 625)) and said_of(path) == ((), 1125, 0)


# ------------------------------------------------------------------------------------------------ what was seen once


class Once:
    """`sqlite3` as the entry has it: the `number`th connection that can only read, of those opened for a look once `on`,
    is not to be had - or `act` is done before it is opened."""

    def __init__(self, number, act=None):
        self.number, self.act, self.on, self.opened = number, act, True, 0

    def __getattr__(self, name):
        return getattr(sqlite3, name)

    def connect(self, where, **more):
        if self.on and str(where).startswith("file:"):
            self.opened += 1
            if self.opened == self.number:
                if self.act is None:
                    raise sqlite3.OperationalError("unable to open database file")
                self.act()
        return sqlite3.connect(where, **more)


def after_the_groups(monkeypatch, there, host, last_group):
    there.on = False
    real = host.ops.retire

    def retire(path, written):
        said = real(path, written)
        there.on = there.on or path == last_group
        return said

    host.ops.retire = retire
    monkeypatch.setattr(t0_entry, "sqlite3", there)


@JOURNALS
@pytest.mark.parametrize("what", ["not opened", "altered and put back"])
def test_a_look_that_fails_once_when_the_groups_are_gone_stops_the_book(tmp_path, monkeypatch, journal, what):
    """P1: the result was refused and the operations stopped - and the book, opened again, stood clean, and another task's
    run was completed on it."""
    host, path = machine(), str(tmp_path / "t0.db")
    with monkeypatch.context() as patch:
        after_the_groups(patch, Once(1, None if what == "not opened" else lambda: changed(path, (BAD, "speed-b"))), host, B)
        real = copy_evidence.Beside.retire
        patch.setattr(copy_evidence.Beside, "retire", lambda *given: (real(*given), changed(path, (A_S_LINE,)))[0])
        found, trials, *_ = timing(tmp_path, host, journal)
    assert (found.valid, found.cost_ms, found.taken) == (False, (), ()) and found.reason in ("a:line_lost", "b:line_lost") and host.ops.holds() is False
    assert taken_away(host) == [A, B] and [row[6] for row in trials] == [500, 500] and '"unsaid"' not in str(rows(path)["call"])
    mark, = rows(path)["unconfirmed"]
    assert json.loads(mark[-1]) == ["account_differs", "speed-b", 0, 1.0, 1.0, None]
    nobody_goes_on(tmp_path, path, host, journal)
    nothing_on_the_same_operations(tmp_path, host, trials=False)


@JOURNALS
@pytest.mark.parametrize("what", ["not opened", "altered and put back"])
def test_and_so_at_the_trial(tmp_path, monkeypatch, journal, what):
    host, paths = OnLinux(piece=4096), opened(monkeypatch)
    with monkeypatch.context() as patch:
        after_the_groups(patch, Once(1, None if what == "not opened" else lambda: changed(paths[0], (BAD, "run-e"))), host, E)
        real = copy_evidence.Beside.retire
        patch.setattr(copy_evidence.Beside, "retire", lambda *given: (real(*given), changed(paths[0], (A_S_LINE,)))[0])
        found, trials, *_ = trial(tmp_path, host, journal=journal)
    path = paths[0]
    assert (found.valid, found.report, found.taken) == (False, None, ()) and found.reason.endswith(":line_lost") and host.ops.holds() is False
    assert taken_away(host) == [T, E] and [row[6] for row in trials] == [40, 1800] and len(rows(path)["unconfirmed"]) == 1
    log = list(host.sim.log)
    held.retired.no_trial_more(tmp_path, path, host.sim)
    assert later(path, 1.0, 2.0, ("cash", "run-9", "z", False))[:2] == later(path, 1.0, 2.0, ("speed", "speed-9", "z", False))[:2] == ("refused", 0)
    assert host.sim.log == log and said_of(path)[0] == (("settle_unconfirmed", ""),) and said_of(path)[2] == 1840


def looks(monkeypatch, number, how):
    """The `number`th look of the entry - of every kind that opens a connection for it - does not come out: the connection
    is not to be had, or what is read by it breaks off. (how many there were)."""
    count, real = [], t0_entry.Accounts.beside

    class Breaks:
        def __init__(self, db):
            self._db = db

        def execute(self, sql, *given):
            if "SELECT" in sql:
                raise sqlite3.OperationalError("disk I/O error")
            return self._db.execute(sql, *given)

        def close(self):
            self._db.close()

    def beside(accounts):
        count.append(len(accounts._runs))
        db = real(accounts)
        if len(count) != number:
            return db
        if how == "breaks off":
            return Breaks(db)
        db.close()
        return None

    monkeypatch.setattr(t0_entry.Accounts, "beside", beside)
    return count


HOW = [("not opened", "DELETE"), ("breaks off", "WAL")]
OF_THE_TIMING = ["arm a is charged", "before arm b", "before the groups", "arm a's group", "arm b's group", "the groups are gone", "arm b is charged", "last",
                 "what was looked at since is charged"]
OF_THE_TRIAL = ["the training is charged", "before the evaluation", *OF_THE_TIMING[2:]]


@pytest.mark.parametrize("how, journal", HOW)
@pytest.mark.parametrize("number", range(len(OF_THE_TIMING) + 1))
def test_whichever_look_of_a_timing_fails_once_is_not_forgotten(tmp_path, monkeypatch, number, how, journal):
    """Every one there is, one at a time; the rest come out well. No timing, not one group asked for after it, what was
    used is there, and nobody goes on with the book. (With none that fails there is a timing, after so many looks.)"""
    host, path = machine(), str(tmp_path / "t0.db")
    with monkeypatch.context() as patch:
        count = looks(patch, number, how)
        found, trials, *_ = timing(tmp_path, host, journal)
    if not number:
        assert found.valid is True and len(count) == len(OF_THE_TIMING)
        return
    at = OF_THE_TIMING[number - 1]
    arms = 1 if number <= 2 else 2
    assert (found.valid, found.cost_ms, found.taken) == (False, (), ()) and host.ops.holds() is False, at
    assert taken_away(host) == [[], [], [], [], [A], *[[A, B]] * 4][number - 1] and host.sim.count("mkdir") == arms == len(trials), at
    now = rows(path)
    assert [row[6] for row in trials] == [500] * arms and len(now["unconfirmed"]) == 1 and [row[2] for row in now["tail"]] == [0] * arms, at
    assert json.loads(now["unconfirmed"][0][-1])[:2] == ["account_differs", ["speed-a", "speed-b"][arms - 1]]
    nobody_goes_on(tmp_path, path, host, journal)


@pytest.mark.parametrize("how, journal", HOW)
@pytest.mark.parametrize("number", range(len(OF_THE_TRIAL) + 1))
def test_whichever_look_of_a_trial_fails_once_is_not_forgotten(tmp_path, monkeypatch, number, how, journal):
    host, paths = OnLinux(piece=4096), opened(monkeypatch)
    with monkeypatch.context() as patch:
        count = looks(patch, number, how)
        found, trials, *_ = trial(tmp_path, host, journal=journal)
    if not number:
        assert found.valid is True and len(count) == len(OF_THE_TRIAL)
        return
    path, at, runs = paths[0], OF_THE_TRIAL[number - 1], 1 if number <= 2 else 2
    assert (found.valid, found.report, found.taken) == (False, None, ()) and host.ops.holds() is False, at
    assert taken_away(host) == [[], [], [], [], [T], *[[T, E]] * 4][number - 1] and [row[6] for row in trials] == [40, 1800][:runs], at
    assert len(rows(path)["unconfirmed"]) == 1 and said_of(path) == ((("settle_unconfirmed", ""),), 0, [40, 1840][runs - 1]), at
    log = list(host.sim.log)
    assert later(path, 1.0, 2.0, ("cash", "run-9", "z", False))[:2] == ("refused", 0) and host.sim.log == log


@JOURNALS
@pytest.mark.parametrize("what", ["altered", "altered and put back", "another file"])
def test_what_is_done_to_the_book_between_the_last_writing_and_the_last_look_is_seen(tmp_path, monkeypatch, journal, what):
    """That look reads the one run's rows: of arm a's line it knows by nobody else having any business in the book."""
    host, path, done = machine(), str(tmp_path / "t0.db"), []

    def act():
        changed(path, (BAD, "speed-a"))
        if what == "altered and put back":
            changed(path, (A_S_LINE,))

    real = t0_entry.Accounts.last

    def last(accounts):
        if len(accounts._runs) == 2:
            done.append(None)
            if what == "another file":
                changed(path, ("PRAGMA wal_checkpoint(TRUNCATE)",))
                shutil.copy(path, path + ".copy")
                os.replace(path + ".copy", path)
            else:
                act()
        return real(accounts)

    monkeypatch.setattr(t0_entry.Accounts, "last", last)
    found, trials, *_ = timing(tmp_path, host, journal)
    assert done and (found.valid, found.cost_ms, found.reason) == (False, (), "a:account_differs" if what != "another file" else found.reason)
    assert host.ops.holds() is False and [row[6] for row in trials] == [500, 500]
    if what != "another file":
        assert len(rows(path)["unconfirmed"]) == 1


@JOURNALS
@pytest.mark.parametrize("lost", ["the last writing", "a commit that says nothing"])
def test_a_last_writing_that_is_not_there_is_no_timing(tmp_path, monkeypatch, journal, lost):
    """125 ms were used; the commit was let pass, and nothing of it is in the file."""
    host, real = machine(), t0_timing.charge_after

    class Passed:
        def __init__(self, db):
            self._db = db

        def execute(self, sql, *given):
            return self._db.execute("ROLLBACK" if sql == "COMMIT" else sql, *given)

        def __getattr__(self, name):
            return getattr(self._db, name)

    def charge_after(book, run_id, meter, **more):
        if run_id != "speed-b":
            return real(book, run_id, meter, **more)
        more_time(host, 125_000)
        db, book._db = book._db, Passed(book._db)
        try:
            if lost == "the last writing":
                book._db.execute = lambda sql, *given: db.execute("SELECT 1" if sql == "COMMIT" else sql, *given)
            return real(book, run_id, meter, **more)
        finally:
            book._db = db

    monkeypatch.setattr(t0_timing, "charge_after", charge_after)
    found, *_ = timing(tmp_path, host, journal)
    assert (found.valid, found.cost_ms, found.reason) == (False, (), "a:line_lost") and host.ops.holds() is False  # (said of the book: that it was under way is there yet)


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_book_that_is_locked_as_the_last_run_is_charged_is_marked_when_it_is_let_go(tmp_path, monkeypatch, entry):
    """Neither looked at nor written to, then: what was used since is not booked, and is left to be measured by the reading
    that stands. The mark is put there as the entry ends."""
    host, paths = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch)
    module, last = (t0_timing, "speed-b") if entry == "the timing" else (cash_trial, "run-e")
    real, kept, gone, end = module.charge_after, [], [], t0_entry.Accounts.end
    retire = copy_evidence.Beside.retire
    monkeypatch.setattr(copy_evidence.Beside, "retire", lambda *given: (retire(*given), gone.append(None))[0])

    def charge_after(book, run_id, *given, **more):
        if gone and run_id == last:
            book._db.execute("PRAGMA busy_timeout = 1")
            kept.append(sqlite3.connect(book._path, isolation_level=None))
            kept[0].execute("BEGIN IMMEDIATE")
        return real(book, run_id, *given, **more)

    def ended(accounts):
        for db in kept:
            db.close()
        end(accounts)

    monkeypatch.setattr(module, "charge_after", charge_after)
    monkeypatch.setattr(t0_entry.Accounts, "end", ended)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host)
    assert found.valid is False and found.taken == () and host.ops.holds() is False and len(kept) == 1
    assert len(rows(paths[0])["unconfirmed"]) == 1 and [row[2] for row in rows(paths[0])["tail"]] == [0, 0]


@JOURNALS
def test_what_was_found_amiss_is_in_the_book_when_the_charge_is_broken_off(tmp_path, monkeypatch, journal):
    host, path, real = machine(), str(tmp_path / "t0.db"), t0_entry.Accounts.waiting

    def waiting(accounts, run_id):
        if run_id == "speed-b":
            raise KeyboardInterrupt
        return real(accounts, run_id)

    monkeypatch.setattr(t0_entry.Accounts, "waiting", waiting)
    count = looks(monkeypatch, OF_THE_TIMING.index("arm b is charged") + 1, "not opened")
    with pytest.raises(KeyboardInterrupt):
        timing(tmp_path, host, journal)
    assert len(count) == OF_THE_TIMING.index("arm b is charged") + 1 and len(rows(path)["unconfirmed"]) == 1 and host.ops.holds() is False
    assert taken_away(host) == [A, B]


# ------------------------------------------------------------------------------------------------ what is not the book's fault


@pytest.mark.parametrize("what", ["a group that stays", "a record that is another", "no answer whether it is there"])
def test_a_group_that_stays_for_a_reason_of_the_machine_s_leaves_the_book_as_it_is(tmp_path, monkeypatch, what):
    """No timing, and those operations begin nothing more. But the book holds what was used, to the letter, and says nothing
    that is not so: another task's run is measured on from it as from any."""
    host, path = machine(), str(tmp_path / "t0.db")
    if what == "a group that stays":
        held.retired.no_rmdir(host, B)
    elif what == "a record that is another":
        real = copy_evidence.Beside.retire
        monkeypatch.setattr(copy_evidence.Beside, "retire", lambda beside, *given: (
            setattr(beside._supervisors[0].handed, "amiss", lambda call: "altered"), real(beside, *given))[1])
    else:
        held.retired.looked_for(OSError)(monkeypatch, host, None)
    found, *_ = timing(tmp_path, host)
    assert (found.valid, found.taken) == (False, ()) and ":group_kept:" in found.reason and host.ops.holds() is False
    assert asked(path, "SELECT * FROM unconfirmed") == [] and said_of(path) == ((), 1000, 0)
    assert later(path, 1.0, 1.0)[:2] == ("completed", 1)


# ------------------------------------------------------------------------------------------------ review of the repair


OTHERS = {  # every column of an earlier run, whichever kind it was of, but the name the rest hangs on
    "run": {"task": "'another'", "version": f"'{'b' * 40}'", "depends_on": f"'[\"{'c' * 40}\"]'", "inputs": "'[\"x\"]'", "ended": "replace(ended, '0', '1')"},
    "tail": {"ms": "ms + 1", "over": "1 - over"},
    "trial": {"code": "'x'", "budget_cpu_seconds": "budget_cpu_seconds + 1", "budget_hands": "budget_hands + 1", "hands": "hands + 1", "cpu_ms": "cpu_ms + 1"}}
COLUMNS = [(table, column) for table, columns in OTHERS.items() for column in columns]
WHEN = [("about to be begun", "DELETE"), ("claimed", "WAL")]


def altered_of(table, column, run_id):
    whose = f"(SELECT trial_id FROM run WHERE run_id = '{run_id}')" if table == "trial" else f"'{run_id}'"
    return f"UPDATE {table} SET {column} = {OTHERS[table][column]} WHERE {'trial_id' if table == 'trial' else 'run_id'} = {whose}"


def days_before(path, clock, *who):
    for kind, run_id, name in who:
        clock.own += 0.25
        assert later(path, clock.own, 0.0, (kind, run_id, name, False), change={"inputs": ("seeds",)})[0] == "completed"


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@pytest.mark.parametrize("moment, journal", WHEN)
@pytest.mark.parametrize("run_id", ["speed-0", "cash-0"])
@pytest.mark.parametrize("table, column", COLUMNS)
def test_arm_b_is_not_begun_when_anything_of_an_earlier_run_is_another(tmp_path, monkeypatch, table, column, run_id, moment, journal):
    """Not the sum of the kind alone: what the run was, what it was given, how it ended - and of any kind."""
    host, path, was = machine(), str(tmp_path / "t0.db"), []
    changed(path, (f"PRAGMA journal_mode = {journal}",))
    days_before(path, SimpleNamespace(own=0.0), ("cash", "cash-0", "c"), ("speed", "speed-0", "early"))
    more_time(host, 500_000)
    done = between(monkeypatch, "the timing", moment, lambda: (changed(path, (altered_of(table, column, run_id),)), was.append(rows(path))))
    found, *_ = timing(tmp_path, host, journal)
    now = rows(path)
    assert done and (found.valid, found.cost_ms, found.taken) == (False, (), ()) and found.reason in ("a:account_differs", "a:line_lost"), (table, column)
    assert host.sim.count("mkdir") == 1 and [row[1] for row in now["run"]] == ["cash-0", "speed-0", "speed-a"] and host.ops.holds() is False
    assert all(now[name] == was[0][name] for name in ("run", "tail", "trial", "handover", "begun")) and [
        json.loads(row[-1])[0] for row in now["unconfirmed"]].count("account_differs") == 1


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@pytest.mark.parametrize("what, moment, journal", [(("run", "inputs", "run-0"), *WHEN[0]), (("tail", "ms", "speed-0"), *WHEN[1])])
def test_nor_is_the_evaluation(tmp_path, monkeypatch, what, moment, journal):
    host, paths, handed = OnLinux(piece=4096), opened(monkeypatch), held.retired.Stored.handed
    room(monkeypatch)

    def earlier(made, *given):
        days_before(made.path, SimpleNamespace(own=0.0), ("speed", "speed-0", "s"), ("cash", "run-0", "early"))
        return handed(made, *given)

    monkeypatch.setattr(held.retired.Stored, "handed", earlier)
    done = between(monkeypatch, "the trial", moment, lambda: changed(paths[-1], (altered_of(*what),)))
    found, *_ = trial(tmp_path, host, journal=journal)
    now = rows(paths[-1])
    assert done and (found.valid, found.report, found.taken, found.reason) == (False, None, (), "training:account_differs")
    assert host.sim.count("mkdir") == 1 and [row[1] for row in now["run"]] == ["speed-0", "run-0", "run-t"] and len(now["unconfirmed"]) == 1


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
@pytest.mark.parametrize("what", ["one millisecond more", "another run, as it should be"])
def test_arm_a_is_not_begun_on_a_book_that_is_not_the_one_that_was_looked_at(tmp_path, monkeypatch, journal, what):
    """Its shares were read, and then it was begun on others: both arms ran, and there was no timing at the end. Nothing of
    the timing's is in the book by then: nothing is registered, nothing marked, and what is in it may be gone on from."""
    host, real, was = machine(), t0_timing._apart_and_empty, []
    path, _ = a_run_before(tmp_path, host, journal)

    def meanwhile(*given):
        if what == "one millisecond more":
            changed(path, ("UPDATE tail SET ms = ms + 1",))
        else:
            assert later(path, 0.75, 0.0, ("speed", "speed-1", "other", False))[0] == "completed"
        was.append(rows(path))
        return real(*given)

    monkeypatch.setattr(t0_timing, "_apart_and_empty", meanwhile)
    found, *_ = timing(tmp_path, host, journal)
    now = rows(path)
    assert (found.valid, found.reason) == (False, "a:base_moved") and host.sim.count("mkdir") == 0
    assert {name: now[name] for name in was[0] if name != "highest"} == {name: was[0][name] for name in was[0] if name != "highest"} and now["unconfirmed"] == []
    assert later(path, 2.0, 1.0)[:2] == ("completed", 1)


OWN = {"its registration": "UPDATE run SET inputs = '[\"x\"]' WHERE run_id = '{run}'", "where it begins": "UPDATE begun SET own = own - 0.5",
       "its trial": "UPDATE trial SET budget_hands = 1 WHERE trial_id LIKE '%-{arm}'", "a mark": "INSERT INTO unconfirmed VALUES ('zz')",
       "a start": "INSERT INTO once VALUES ('x', 'y', 't', 'v', 'z')", "a reading left": "INSERT INTO handover VALUES ('q', 1.0, 1.0, 1)",
       "the highest": "UPDATE highest SET children = children - 0.001"}


@JOURNALS
@pytest.mark.parametrize("arm", ["a", "b"])
@pytest.mark.parametrize("what", OWN)
def test_no_permit_is_given_on_a_book_in_which_anything_was_written_since_the_run_was_registered(tmp_path, monkeypatch, what, arm, journal):
    """Its own rows, the marks, the notes, the readings: while a run is on nobody else has anything to write there."""
    if arm == "a" and what in ("where it begins", "the highest"):
        pytest.skip("arm a took nobody over, and there is no lower reading than none")
    host, path, count, real = machine(), str(tmp_path / "t0.db"), [], t0_entry.Accounts.taken_over

    def asked_again(accounts, run_id):
        if not accounts._book._db.in_transaction and len(accounts._runs) == "ab".index(arm) and not count:
            count.append(changed(path, (OWN[what].format(run=run_id, arm=arm),)))
        return real(accounts, run_id)

    monkeypatch.setattr(t0_entry.Accounts, "taken_over", asked_again)
    found = held.retired.timed(tmp_path, journal, 1, host=host, evidence=held.retired.source(tmp_path, held.retired.TIMED_AT))[0]
    assert count and (found.valid, found.reason) == (False, "a:account_differs") and host.sim.count("fork") == 2 * "ab".index(arm)
    assert host.ops.holds() is False and any("account_differs" in row[-1] for row in rows(path)["unconfirmed"]) and taken_away(host) == []


@JOURNALS
def test_an_entry_that_comes_while_an_arm_runs_is_turned_away_and_writes_nothing(tmp_path, monkeypatch, journal):
    """So that any commit there can be told for what it is."""
    host, path, came, real = machine(), str(tmp_path / "t0.db"), [], t0_entry.Accounts.taken_over
    monkeypatch.setattr(t0_entry.Accounts, "taken_over", lambda accounts, run_id: (
        came.append(later(path, 9.0, 9.0)[:2]) if not accounts._book._db.in_transaction else None, real(accounts, run_id))[1])
    found, *_ = timing(tmp_path, host, journal)
    assert came == [("refused", 0)] * len(came) and len(came) > 1 and (found.valid, found.cost_ms) == (True, (500, 500))


class Slip:
    """The book's connection under the entry's own: from when its first run is settled, the `number`th statement fails, once
    - or the reading of what it gives (`late`). What every one was, and who asked, is kept."""

    def __init__(self, db, state):
        self._db, self._state = db, state

    def execute(self, sql, *given):
        state = self._state
        if not state["on"]:
            return self._db.execute(sql, *given)
        state["asked"].append((sql.split(" WHERE ")[0], *[frame.name for frame in traceback.extract_stack(limit=9)[:-1] if "/training/" in frame.filename][-3:]))
        if len(state["asked"]) != state["number"]:
            return self._db.execute(sql, *given)
        if not state["late"] or not sql.startswith(("SELECT", "PRAGMA")):
            raise sqlite3.OperationalError("disk I/O error")

        def fetchall():
            raise sqlite3.OperationalError("disk I/O error")

        return SimpleNamespace(fetchall=fetchall, fetchone=fetchall)

    def __getattr__(self, name):
        return getattr(self._db, name)


def slipping(monkeypatch, number, late=False):
    state = {"on": False, "number": number, "late": late, "asked": []}
    made, keep, end, first = held.retired.TrialBook.__init__, t0_entry.Accounts.keep, t0_entry.Accounts.end, []

    def init(book, path):
        made(book, path)
        if not first:
            first.append(book)
            book._db = Slip(book._db, state)

    monkeypatch.setattr(held.retired.TrialBook, "__init__", init)
    monkeypatch.setattr(t0_entry.Accounts, "keep", lambda accounts, *given: (state.update(on=True), keep(accounts, *given))[1])
    monkeypatch.setattr(t0_entry.Accounts, "end", lambda accounts: (end(accounts), state.update(on=False))[0])
    return state


def of_each_kind(asked):
    """The number of the first statement of each kind there was - what is asked, and by whom."""
    return [number for number, one in enumerate(asked, 1) if asked.index(one) == number - 1]


SLICES = 6


@pytest.mark.parametrize("part", range(SLICES))
@pytest.mark.parametrize("late, journal", [(False, "DELETE"), (True, "WAL")])
def test_no_statement_of_a_timing_s_fails_once_and_is_forgotten(tmp_path, monkeypatch, late, journal, part):
    """One statement of each kind on the book's own connection, by each that asks it, from arm a's settling to the end: there
    is no timing, and the book is stopped for everybody - not only where the look by a second connection failed."""
    (tmp_path / "0").mkdir()
    with monkeypatch.context() as patch:
        state = slipping(patch, None)
        found, *_ = timing(tmp_path / "0", machine(), journal)
        assert found.valid is True
    numbers = of_each_kind(state["asked"])
    assert len(numbers) > 100
    for number in numbers[part::SLICES]:
        at = tmp_path / str(number)
        at.mkdir()
        host = machine()
        with monkeypatch.context() as patch:
            state = slipping(patch, number, late)
            found, *_ = timing(at, host, journal)
        what = number, state["asked"][number - 1], found.reason
        assert (found.valid, found.cost_ms, found.taken) == (False, (), ()) and said_of(str(at / "t0.db"))[0] != () and host.ops.holds() is False, what
        assert later(str(at / "t0.db"), 5.0, 5.0)[:2] == ("refused", 0), what


OF_THE_TRIAL_S = {  # (what is asked, by whom - which of those there are)
    "the training is charged, its first look": ("SELECT count(*) FROM sqlite_master", "base"),
    "the audit before the evaluation, the trials": ("SELECT * FROM trial ORDER BY rowid", "_history", "_used"),
    "the audit before the evaluation, the costs": ("SELECT run_id, ms, over, held FROM tail", "_tails", "_used"),
    "the evaluation is registered, the audit of the records": ("SELECT count(*), count(DISTINCT run_id) FROM run", "_runs", "_judged"),
    "the evaluation is registered, where it begins": ("INSERT INTO begun VALUES (?, ?, ?)", "_run_t0"),
    "the evaluation is registered, its row": ("INSERT INTO run VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", "_run_t0"),
    "the evaluation is charged, its first look": ("SELECT count(*) FROM sqlite_master", "base", "retired")}


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("what", OF_THE_TRIAL_S)
def test_nor_does_one_of_a_trial_s(tmp_path, monkeypatch, what, journal):
    host, paths, gone = OnLinux(piece=4096), opened(monkeypatch), []
    room(monkeypatch)
    sql, *whose = OF_THE_TRIAL_S[what]
    retired = whose[-1] == "retired"
    whose = whose[:1] if retired else whose
    real = copy_evidence.Beside.retire
    monkeypatch.setattr(copy_evidence.Beside, "retire", lambda *given: (real(*given), gone.append(None))[0])
    done = []

    class Slips(Slip):
        def execute(self, asked, *given):
            if self._state["on"] and not done and bool(gone) is retired and asked.startswith(sql):
                names = [frame.name for frame in traceback.extract_stack(limit=14) if "/training/" in frame.filename]
                if all(name in names for name in whose):
                    done.append(names)
                    raise sqlite3.OperationalError("disk I/O error")
            return self._db.execute(asked, *given)

    monkeypatch.setattr(sys.modules[__name__], "Slip", Slips)
    with monkeypatch.context() as patch:
        slipping(patch, None)
        found, *_ = trial(tmp_path, host, journal=journal)
    assert done and (found.valid, found.report, found.taken) == (False, None, ()) and host.ops.holds() is False, found.reason
    assert taken_away(host) == ([T, E] if retired else []) and said_of(paths[0])[0] == (("settle_unconfirmed", ""),)
    assert later(paths[0], 5.0, 5.0, ("cash", "run-9", "z", False))[:2] == ("refused", 0)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_first_reading_that_fails_as_the_last_run_is_charged_keeps_what_was_used(tmp_path, monkeypatch, entry, journal):
    """The groups are gone, 125 ms were used since, and the rows it is to be charged by cannot be read: it is not, and what
    the meter shows is in the mark. That they are read well the next moment changes nothing."""
    host, paths = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch)
    real, last, done, children = t0_entry._standing, "speed-b" if entry == "the timing" else "run-e", [], 1.0 if entry == "the timing" else 1.84
    base = t0_entry.Accounts.base

    def fails(db, *given):
        monkeypatch.setattr(t0_entry, "_standing", real)
        with contextlib.suppress(sqlite3.Error):
            db.execute("SELECT 1 FROM no_such_table")
        return t0_entry.Account(None, None, None, None, None, None)

    def charged(accounts, db, run_id, *given):
        if run_id == last and not done:
            done.append(more_time(host, 125_000))
            monkeypatch.setattr(t0_entry, "_standing", fails)
        return base(accounts, db, run_id, *given)

    monkeypatch.setattr(t0_entry.Accounts, "base", charged)
    found, *_ = (timing(tmp_path, host, journal) if entry == "the timing" else trial(tmp_path, host, journal=journal))
    now = rows(paths[0])
    assert done and found.valid is False and [row[2] for row in now["tail"]] == [0, 0] and len(taken_away(host)) == 2
    assert [json.loads(row[-1]) for row in now["unconfirmed"]] == [["account_differs", last, 0, 1.0, children, [1.0, children + 0.125]]]


@pytest.mark.parametrize("what", ["SELECT * FROM trial", "SELECT count(*) FROM once", "SELECT chunk, trial_id, line FROM call", "SELECT own, children FROM highest"])
@pytest.mark.parametrize("number", [3, 6])
def test_nothing_read_by_the_second_connection_fails_once_and_is_passed_over(tmp_path, monkeypatch, number, what):
    """Also what it reads of another kind's use, or of whether the first start was taken: of the look before the groups and
    of the one after them, on which the timing was given out all the same."""
    host, path, count, done, real = machine(), str(tmp_path / "t0.db"), [], [], t0_entry.Accounts.beside

    class Breaks:
        def __init__(self, db):
            self._db = db

        def execute(self, sql, *given):
            if sql.startswith(what):
                done.append(sql)
                if len(done) == (3 if what == "SELECT * FROM trial" else 1):  # (as it reckons the other kind)
                    raise sqlite3.OperationalError("disk I/O error")
            return self._db.execute(sql, *given)

        def __getattr__(self, name):
            return getattr(self._db, name)

    def beside(accounts):
        count.append(None)
        db = real(accounts)
        if len(count) == number:
            db._inner = Breaks(db._inner)
        return db

    monkeypatch.setattr(t0_entry.Accounts, "beside", beside)
    found, *_ = timing(tmp_path, host)
    assert done and (found.valid, found.taken) == (False, ()) and host.ops.holds() is False and len(rows(path)["unconfirmed"]) == 1


@pytest.mark.parametrize("when", ["as it is written", "once it is"])
@pytest.mark.parametrize("seconds, reason, groups", [(20, None, 2), (35, "report:over_limit", 2), (4000, "evaluation:wall_overrun", 1)])
def test_the_time_the_training_s_last_charge_is_written_in_is_the_evaluation_s(tmp_path, monkeypatch, when, seconds, reason, groups):
    """Read before the commit and again after it, that time was in neither's: 4000 s there, and the trial was valid."""
    host, paths, real, done = OnLinux(piece=4096), opened(monkeypatch), cash_trial.charge_after, []

    class Slow(Slip):
        charged = False  # (that the charge is under way is committed before the meter is read, and that time is the training's)

        def execute(self, sql, *given):
            found = self._db.execute(sql, *given)
            self.charged = self.charged or sql.startswith("UPDATE handover")
            if sql == "COMMIT" and self.charged and when == "as it is written":
                host.sim.now += seconds * 1_000_000
            return found

    def charge_after(book, run_id, meter, **more):
        if done:
            if len(done) == 1 and run_id == "run-e" and reason == "report:over_limit":
                host.sim.now += seconds * 1_000_000  # 35 s and 35 s: more than its 60
            done.append(run_id)
            return real(book, run_id, meter, **more)
        db, book._db = book._db, Slow(book._db, None)
        done.append(run_id)
        try:
            return real(book, run_id, meter, **more)
        finally:
            book._db = db
            if when != "as it is written":
                host.sim.now += seconds * 1_000_000

    monkeypatch.setattr(cash_trial, "charge_after", charge_after)
    found, *_ = trial(tmp_path, host)
    assert (found.valid, found.reason, host.sim.count("mkdir")) == (reason is None, reason, groups)
    assert [row[1] for row in rows(paths[0])["run"]] == ["run-t", "run-e"][:groups] and said_of(paths[0])[0] == ()


@pytest.mark.parametrize("entry, chunk", [("the timing", 1), ("the timing", 2), ("the trial", (4, 180))])
def test_the_calls_records_are_gone_through_before_the_last_reading_and_not_after_it(tmp_path, monkeypatch, entry, chunk):
    """125 ms used as they are: the last run's. Afterwards none is written down again: they are compared in memory, with a most
    to it (`test_last_moment_store`)."""
    host, module = machine() if entry == "the timing" else OnLinux(piece=4096), t0_timing if entry == "the timing" else cash_trial
    last, state, real, letters = "speed-b" if entry == "the timing" else "run-e", {"gone": False, "read": False}, module.charge_after, chunk_handover._to_the_letter
    retire, after = copy_evidence.Beside.retire, []

    def charge_after(book, run_id, meter, **more):
        def read():
            state["read"] = run_id == last
            return meter()

        return real(book, run_id, read, **more)

    def went_through(records):
        if state["read"]:
            after.append(len(records))
        elif state["gone"]:
            state["gone"] = False
            more_time(host, 125_000)
        return letters(records)

    monkeypatch.setattr(module, "charge_after", charge_after)
    monkeypatch.setattr(copy_evidence.Beside, "retire", lambda *given: (retire(*given), state.update(gone=True))[0])
    monkeypatch.setattr(chunk_handover, "_to_the_letter", went_through)
    if entry == "the timing":
        found = held.retired.timed(tmp_path, "WAL", chunk, host=host, evidence=held.retired.source(tmp_path, held.retired.TIMED_AT))[0]
        assert (found.valid, found.cost_ms) == (True, (500, 625))
    else:
        found, *_ = trial(tmp_path, host, chunk=chunk)
        assert (found.valid, found.pending_ms) == (True, 125)
    assert after == [] and state == {"gone": False, "read": True}


@JOURNALS
def test_a_record_more_after_the_last_reading_is_no_timing(tmp_path, monkeypatch, journal):
    host, seen, kept, handed = machine(), [], [], chunk_handover.Handing.__init__
    monkeypatch.setattr(chunk_handover.Handing, "__init__", lambda one, *given: (handed(one, *given), kept.append(one))[0])
    charge = t0_timing.charge_after

    def charge_after(book, run_id, meter, **more):
        found = charge(book, run_id, meter, **more)
        if run_id == "speed-b":
            seen.append(kept[0]._inner.records.append(dict(kept[0]._inner.records[0])))
        return found

    monkeypatch.setattr(t0_timing, "charge_after", charge_after)
    found, *_ = timing(tmp_path, host, journal)
    assert seen and (found.valid, found.reason) == (False, "a:files_differ")


@JOURNALS
def test_a_look_that_could_not_be_ended_is_ended_and_marked(tmp_path, monkeypatch, journal):
    """The ROLLBACK after a good look, as arm b's group is asked for, fails: the transaction stood open, and no mark was put."""
    host, path = machine(), str(tmp_path / "t0.db")
    with monkeypatch.context() as patch:
        state = slipping(patch, None)
        found, *_ = timing(tmp_path, host, journal)
    number = [at for at, (sql, *whose) in enumerate(state["asked"], 1) if sql == "ROLLBACK" and "amiss" in whose][2]
    (tmp_path / "again").mkdir()
    host, path = machine(), str(tmp_path / "again" / "t0.db")
    slipping(monkeypatch, number)
    found, *_ = timing(tmp_path / "again", host, journal)
    assert (found.valid, found.taken) == (False, ()) and taken_away(host) == [A] and len(rows(path)["unconfirmed"]) == 1
    assert later(path, 5.0, 5.0)[:2] == ("refused", 0)


@JOURNALS
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("what", ["a stop", "an unknown sum", "no answer"])
def test_what_an_entry_s_own_audit_finds_for_a_moment_is_not_forgotten(tmp_path, monkeypatch, entry, what, journal):
    """There while that audit looks, and put back when it has: by no look of the accounts'."""
    host, paths = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch)
    module, count = t0_timing if entry == "the timing" else cash_trial, []
    real = module.audit

    def looked(book, history, **how_far):
        count.append(None)
        if len(count) != (2 if entry == "the timing" else 1):
            return real(book, history, **how_far)
        if what == "no answer":
            raise ValueError
        if what == "an unknown sum":
            return replace(real(book, history, **how_far), unknown={"speed": (), "cash": ("",), "mtt": ()}, left_ms=dict.fromkeys(("speed", "cash", "mtt")))
        return replace(real(book, history, **how_far), stops=(("halted", ""),))

    with monkeypatch.context() as patch:
        patch.setattr(module, "audit", looked)
        found, *_ = timing(tmp_path, host, journal) if entry == "the timing" else trial(tmp_path, host, journal=journal)
    assert found.valid is False and taken_away(host) == [] and host.ops.holds() is False and len(rows(paths[0])["unconfirmed"]) == 1
    assert later(paths[0], 5.0, 5.0, ("cash", "run-9", "z", entry == "the timing"))[:2] == ("refused", 0)


@JOURNALS
def test_a_sum_that_is_not_the_arms_stops_the_book(tmp_path, monkeypatch, journal):
    """Read for a moment as one millisecond more, where arm b is closed: whichever of the two it was, one is not right."""
    host, path, count, real = machine(), str(tmp_path / "t0.db"), [], t0_timing.audit

    def looked(book, history, **how_far):
        count.append(None)
        found = real(book, history, **how_far)
        return found if len(count) != 2 else replace(found, used_ms={**found.used_ms, "speed": found.used_ms["speed"] + 1})

    with monkeypatch.context() as patch:
        patch.setattr(t0_timing, "audit", looked)
        found, *_ = timing(tmp_path, host, journal)
    assert (found.valid, found.reason, len(count)) == (False, "book_differs", 2) and host.ops.holds() is False and len(rows(path)["unconfirmed"]) == 1


@JOURNALS
def test_an_evaluation_that_is_turned_away_for_the_book_leaves_it_stopped(tmp_path, monkeypatch, journal):
    """A note of another's stands there as it comes, and is gone afterwards: nothing failed, and no account was altered."""
    host, paths = OnLinux(piece=4096), opened(monkeypatch)
    room(monkeypatch)
    done = between(monkeypatch, "the trial", "about to be begun", lambda: changed(paths[0], ("INSERT INTO anomaly (run_id, own, children) VALUES ('q', 0.0, 0.0)",)))
    found, *_ = trial(tmp_path, host, journal=journal)
    changed(paths[0], ("DELETE FROM anomaly",))
    assert done and (found.valid, host.sim.count("mkdir")) == (False, 1) and host.ops.holds() is False
    assert said_of(paths[0])[0] == (("settle_unconfirmed", ""),) and later(paths[0], 5.0, 5.0, ("cash", "run-9", "z", False))[:2] == ("refused", 0)


@pytest.mark.parametrize("run_id", ["run-t", "run-e"])
def test_hands_the_book_has_not_as_many_of_stop_it(tmp_path, monkeypatch, run_id):
    host, paths, real = OnLinux(piece=4096), opened(monkeypatch), cash_trial._booked
    monkeypatch.setattr(cash_trial, "_booked", lambda book, record: real(book, record) - (record.plan.run_id == run_id))
    found, *_ = trial(tmp_path, host)
    assert found.valid is False and found.reason.endswith(":permit_not_finished") and host.ops.holds() is False and len(rows(paths[0])["unconfirmed"]) == 1


@JOURNALS
@pytest.mark.parametrize("when", ["registered", "permitted"])
def test_another_file_at_the_path_begins_nothing_and_gives_no_permit(tmp_path, monkeypatch, journal, when):
    """The book itself, copied and put in its own place: to the letter the same, and nothing written is in it any more."""
    host, path, done = machine(), str(tmp_path / "t0.db"), []
    name = "rests" if when == "registered" else "taken_over"
    real = getattr(t0_entry.Accounts, name)

    def asked_again(accounts, *given):
        if len(accounts._runs) == 1 and not done and (when == "registered" or not accounts._book._db.in_transaction):
            changed(path, ("PRAGMA wal_checkpoint",))
            done.append(shutil.copy(path, path + ".copy"))
            os.replace(path + ".copy", path)
        return real(accounts, *given)

    monkeypatch.setattr(t0_entry.Accounts, name, asked_again)
    found, *_ = timing(tmp_path, host, journal)
    assert done and (found.valid, found.taken, host.sim.count("fork")) == (False, (), 1) and host.ops.holds() is False
    assert found.reason in (("a:line_lost",) if when == "registered" else ("a:account_differs", "b:settle_unconfirmed"))  # (as it could be charged)


def test_a_book_that_another_file_stands_in_the_place_of_at_the_very_end_stops_the_operations(tmp_path):
    """Whatever the entry came to: nothing asked for it, and nothing it wrote is at the path."""
    path, stopped = str(tmp_path / "book.db"), []
    assert later(path, 0.5, 0.0)[0] == "completed"
    book = TrialBook(path)
    accounts = t0_entry.Accounts(book, path, lambda: stopped.append(None))
    account = t0_entry.Account((), (), ((0, 0, 2),), ((0.0, 0.0, 1),), (), ())
    accounts.keep(SimpleNamespace(account=account, plan=SimpleNamespace(run_id="run-9", kind="cash"), trial_id="cash:z"), SimpleNamespace())
    shutil.copy(path, path + ".copy")
    os.replace(path + ".copy", path)
    accounts.end()
    assert stopped == [None] and accounts.wrong == (0, "account_differs") and type(book._db) is sqlite3.Connection
    book.close()


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_the_book_s_connection_is_its_own_again_when_the_entry_is_over(tmp_path, monkeypatch, entry):
    books, made = [], held.retired.TrialBook.__init__
    monkeypatch.setattr(held.retired.TrialBook, "__init__", lambda book, path: (made(book, path), books.append((book, book._db)))[0])
    (timing if entry == "the timing" else trial)(tmp_path, machine() if entry == "the timing" else OnLinux(piece=4096))
    assert books and all(book._db is db for book, db in books)


@JOURNALS
def test_another_s_run_that_gets_in_before_the_last_look_leaves_no_result_and_a_mark(tmp_path, monkeypatch, journal):
    """A limit, and not a change of anybody's: it takes arm b's run over as it should, after the last charge. It is not told
    apart from one that alters the book - that would be to read all of it, after the last reading. What it did stays."""
    host, path, came, real = machine(), str(tmp_path / "t0.db"), [], t0_entry.Accounts.last

    def last(accounts):
        if len(accounts._runs) == 2 and not came:
            came.append(later(path, 1.5, 2.5)[:2])
        return real(accounts)

    monkeypatch.setattr(t0_entry.Accounts, "last", last)
    found, *_ = timing(tmp_path, host, journal)
    now = rows(path)
    assert came == [("completed", 1)] and (found.valid, found.reason, found.cost_ms) == (False, "b:account_differs", ())
    assert [row[1] for row in now["run"]][:2] == ["speed-a", "speed-b"] and len(now["run"]) == 3 and len(now["unconfirmed"]) == 1
    assert later(path, 5.0, 5.0)[:2] == ("refused", 0)
