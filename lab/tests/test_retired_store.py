"""CASH-10C: the call chain itself takes its groups away - booked, then taken, then a result - on a machine that is
made up.

Issue #1, plan 8214497449 (10C). Needs what `test_joint_linux_store` needs, and the records of 10B; skipped without
them. Its `Machine` is every call and every reading: a group is an entry of two dicts, and is taken away by leaving
them. No process is started, nothing is timed, no group of any machine is looked at.
"""

import copy
import json
import os
import shutil
import sqlite3
from dataclasses import replace

import pytest

pytest.importorskip("training.call_record", reason="training/call_record.py of 10B is not in this branch")

from training import cash_trial, copy_evidence, t0_entry, t0_timing, trial_guard
from training.ledger_audit import audit
from training.trial_guard import TrialBook

from . import (
    test_joint_linux_store as joint,  # (skipped without what that needs, and this with it)
)
from . import test_table_handover_store as table_handover
from . import test_trial_chain_store as trial_chain
from .test_cash_trial import SHA
from .test_cgroup_system import CgroupSystem, S
from .test_joint_entries_store import source, used
from .test_t0_timing import SHA as TIMED_AT
from .test_table_handover_store import ran as timed
from .test_table_handover_store import written
from .test_trial_chain_store import Stored, cash_left

ROOT, OnLinux, Machine, Two, Loaded = joint.ROOT, joint.OnLinux, joint.Machine, joint.Two, joint.Loaded
_the_project_s_group, loaded = joint._the_project_s_group, joint.loaded  # fixtures

A, B = ROOT + "/speed-a-1", ROOT + "/speed-b-1"
JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])
HOSTS = pytest.mark.parametrize("made_with", ["one host", "a host each"])


def machine():
    return OnLinux(cost=S // 4, piece=4096)


def of_both(made_with, monkeypatch):
    """(what the timing is given, arm a's host, arm b's)."""
    if made_with == "one host":
        host = machine()
        return host, host, host
    Two.handed_out(monkeypatch, table_handover)
    host = Two("speed-a", "speed-b", cost=S // 4, piece=4096)
    return host, host.of["speed-a"], host.of["speed-b"]


def timing(tmp_path, host, journal="WAL", chunk=2, loaded=None, **more):
    evidence, path = source(tmp_path, TIMED_AT), str(tmp_path / "t0.db")
    if not os.path.exists(path):  # the trials' book too is kept as the row says, not only the arms' own files
        changed(path, (f"PRAGMA journal_mode = {journal}",))
    found = timed(tmp_path, journal, chunk, host=host, evidence=evidence if loaded is None else replace(evidence, loaded=loaded), **more)
    assert asked(path, "PRAGMA journal_mode") == [(journal.lower(),)]
    return found


def asked(path, sql):
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.text_factory = lambda text: text.decode("utf-8", "surrogateescape")  # (a test's look: also at what is no text)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


def lines(path):
    """The calls' lines: (run, number, trial, what the line says)."""
    if asked(path, "SELECT count(*) FROM sqlite_master WHERE name = 'call'") == [(0,)]:
        return []
    return [(*row[:3], json.loads(row[3])) for row in asked(path, "SELECT run_id, chunk, trial_id, line FROM call ORDER BY rowid")]


def account(path):
    """All the book says of what was used and what was called."""
    return [asked(path, sql) for sql in ("SELECT * FROM trial", "SELECT run_id, state, ended FROM run", "SELECT run_id, ms, over FROM tail",
                                         "SELECT * FROM unconfirmed")], lines(path)


def taken_away(*hosts):
    return [entry[1] for host in dict.fromkeys(hosts) for entry in host.sim.log if entry[0] == "rmdir"]


def before_the_taking(monkeypatch, act):
    """`act` when all is booked and read, and before anything is asked of the groups."""
    real = copy_evidence.Beside.retire

    def retire(beside, *given):
        act()
        return real(beside, *given)

    monkeypatch.setattr(copy_evidence.Beside, "retire", retire)


def as_it_is_taken(host, path, then, told=False):
    """`then` as `path` is about to be taken away - or, with `told`, when its line has been looked up and said to stand."""
    real = host.ops.retire

    def retire(asked_for, written_):
        if asked_for != path:
            return real(asked_for, written_)
        if not told:
            then()
            return real(asked_for, written_)

        def said(*given):
            found = written_(*given)
            then()
            return found

        return real(asked_for, said)

    host.ops.retire = retire


def nothing_on_the_same_operations(tmp_path, host, trials=True):
    """What said no need not have frozen them: another timing and another first trial, on books of their own and under
    names nobody had, register nothing and make nothing on them."""
    hosts = list(dict.fromkeys(host.of.values())) if type(host) is Two else [host]
    log = [list(one.sim.log) for one in hosts]
    for name, runs, begin in (("a timing", ("speed-y", "speed-z"), lambda *given: timing(*given, runs=("speed-y", "speed-z"))),
                              ("a trial", ("run-t2", "run-e2"), lambda *given: trial(*given, runs=("run-t2", "run-e2"))))[:1 + trials]:
        (tmp_path / name).mkdir()
        if type(host) is Two:  # each side's operations are the ones they were
            host.of.update(zip(runs, (hosts[0], hosts[-1]), strict=True))
        found, rows, *_ = begin(tmp_path / name, host)
        assert (found.valid, found.taken, rows) == (False, (), []) and found.reason in ("a:not_held_to", "training:not_held_to"), found.reason
        assert [one.sim.log for one in hosts] == log


def nothing_more(tmp_path, path, sim, reasons, journal="WAL"):
    """The same runs again, and the same case under other names: nothing is made, forked or taken away, and the book
    says what it said."""
    was, log = account(path), list(sim.log)
    for runs, reason in zip((("speed-a", "speed-b"), ("speed-x", "speed-y")), reasons, strict=True):
        again = OnLinux(sim)
        found, *_ = timing(tmp_path, again, journal, runs=runs)
        assert (found.valid, found.cost_ms, found.taken) == (False, (), ()) and found.reason.startswith(reason), found.reason
        assert sim.log == log and again.channels == [] and account(path) == was
    # ... and a book of its own, on the machine as it was left: a group that stands lets nobody begin beside it
    if sim.used:
        (tmp_path / "elsewhere").mkdir()
        found, trials, *_ = timing(tmp_path / "elsewhere", OnLinux(sim), journal)
        assert found.valid is False and "isolation" in found.reason and trials == [] and sim.log == log, found.reason


TAKEN = ("a:run_on_record", "a:trial_on_record")
HALTED = ("halted:", "halted:")


# ------------------------------------------------------------------------------------------------ as it should be


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
@HOSTS
def test_both_arms_groups_are_taken_away_once_booked_and_then_there_is_a_timing(tmp_path, monkeypatch, journal, chunk, made_with):
    """Every line committed; then the groups, in the order they were made; then the last reading, the same as before
    they went; then the judgment of the result, asked once, last."""
    host, a, b = of_both(made_with, monkeypatch)
    order, meters = [], []

    def noting(owner, name, word):
        real = getattr(owner, name)

        def call(*given, **more):
            found = real(*given, **more)
            order.append(word)
            return found

        monkeypatch.setattr(owner, name, call)

    noting(TrialBook, "settle", "settled")
    noting(t0_timing, "charge_after", "charged")
    noting(copy_evidence.Beside, "unfit", "judged")
    for one in dict.fromkeys((a, b)):
        noting(one.sim, "rmdir", "taken")

    def reading(on):
        meters.append((len(taken_away(a, b)), sum(on.used.values())))

    found, trials, files, path, _ = timing(tmp_path, host, journal, chunk, reading=reading)
    calls = 2 // chunk
    assert (found.valid, found.reason, found.cost_ms, found.used_ms, found.taken) == (True, None, (500, 500), 1000, (calls, calls))
    assert [row[5:7] for row in trials] == [(2, 500)] * 2 and written(files) == [(2, 26)] * 2
    assert order == ["settled", "charged", "settled", *["taken"] * 2 * calls, "charged", "judged"]
    paths = [ROOT + f"/speed-{arm}-{number}" for arm in "ab" for number in range(1, calls + 1)]
    assert taken_away(a, b) == paths and a.sim.used == b.sim.used == {} and a.ops.frozen is b.ops.frozen is None
    assert [(run, number, trial, said["group"], said["cpu_us"], said["exit"]) for run, number, trial, said in lines(path)] == \
        [(f"speed-{arm}", number, f"speed:t0-{arm}", ROOT + f"/speed-{arm}-{number}", chunk * S // 4, "waited")
         for arm in "ab" for number in range(1, calls + 1)]
    # The count of the children stays what it was, and is read again after the last group is gone.
    assert meters[-1] == (2 * calls, S) and all(total == S for gone, total in meters if gone)


def test_after_it_the_same_operations_take_another_timing_and_never_an_old_name(tmp_path):
    host = machine()
    assert timing(tmp_path, host)[0].valid is True
    (tmp_path / "later").mkdir()
    found, *_ = timing(tmp_path / "later", host, runs=("speed-c", "speed-d"))
    assert (found.valid, found.taken, found.cost_ms) == (True, (1, 1), (500, 500))
    assert taken_away(host) == [A, B, ROOT + "/speed-c-1", ROOT + "/speed-d-1"] and host.sim.used == {}
    (tmp_path / "same").mkdir()
    found, *_ = timing(tmp_path / "same", host)  # on another book, of the same names: the operations made those once
    assert found.valid is False and host.sim.count("mkdir") == 4 == host.sim.count("fork")


def test_what_was_taken_away_is_not_done_again_under_any_name(tmp_path):
    host = machine()
    *_, path, _ = timing(tmp_path, host)
    nothing_more(tmp_path, path, host.sim, TAKEN)


def test_a_group_that_was_there_before_is_not_touched(tmp_path):
    host = machine()
    group = joint.froze_before(host)
    host.sim.used[group] = 77
    assert host.ops.read_file(group + "/cpu.stat").startswith("usage_usec 77\n")
    found, *_, path, _ = timing(tmp_path, host)
    assert found.valid is True and taken_away(host) == [A, B] and host.sim.used == {group: 77}
    assert [row[0] for row in lines(path)] == ["speed-a", "speed-b"]


def test_a_group_somebody_else_made_is_not_touched_and_nothing_is_begun_beside_it(tmp_path):
    sim = Machine(cost=S // 4, piece=4096)
    sim.used[ROOT + "/speed-a-1"], sim.members[ROOT + "/speed-a-1"] = 500_000, []
    found, trials, *_ = timing(tmp_path, OnLinux(sim))
    assert found.valid is False and trials == [] and sim.log == [] and sim.used == {ROOT + "/speed-a-1": 500_000}


def test_a_stand_in_that_takes_no_group_away_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(table_handover, "GROUP_ROOT", joint.OLD_ROOT)  # the root that one's files are of
    found, *_, path, host = timed(tmp_path, "WAL", 2)
    assert (found.valid, found.cost_ms, found.taken) == (True, (500, 500), (None, None)) and len(host.used) == 2
    assert [row[:2] for row in lines(path)] == [("speed-a", 1), ("speed-b", 1)]  # what was handed out is written all the same


# ------------------------------------------------------------------------------------------------ before the commit


class Cut:
    """The book's own connection while a trial is settled: `at` is run in the place of the first COMMIT."""

    def __init__(self, db, at):
        self._db, self._at = db, at

    def execute(self, sql, *given):
        if sql == "COMMIT" and self._at is not None:
            at, self._at = self._at, None
            at(self._db)
        return self._db.execute(sql, *given)

    def __getattr__(self, name):
        return getattr(self._db, name)


def settling(monkeypatch, number, at):
    real, count = TrialBook.settle, []

    def settle(book, *given):
        count.append(given[0])
        if len(count) != number:
            return real(book, *given)
        db, book._db = book._db, Cut(book._db, at)
        try:
            return real(book, *given)
        finally:
            book._db = db

    monkeypatch.setattr(TrialBook, "settle", settle)
    return count


def cut(db):
    assert db.execute("SELECT count(*) FROM call").fetchone()[0] >= 1  # written, and not committed
    raise KeyboardInterrupt


@JOURNALS
@pytest.mark.parametrize("number", [1, 2])
def test_cut_off_before_the_lines_are_committed_no_group_is_taken_away_and_nothing_is_run_again(tmp_path, monkeypatch, journal, number):
    host = machine()
    with monkeypatch.context() as patch:
        settling(patch, number, cut)
        with pytest.raises(KeyboardInterrupt):
            timing(tmp_path, host, journal)
    path = str(tmp_path / "t0.db")
    rows, said = account(path)
    assert [row[1] for row in rows[0]] == ["stopped"] * (number - 1) + ["open"] and [row[1] for row in rows[1]][-1] == "pending"
    assert [row[0] for row in said] == ["speed-a"] * (number - 1)  # neither the line nor the use of the one that was cut
    assert taken_away(host) == [] and sorted(host.sim.used) == [A, B][:number]
    nothing_more(tmp_path, path, host.sim, HALTED, journal)


@pytest.mark.parametrize("number", [1, 2])
def test_cut_off_when_they_are_committed_and_not_yet_confirmed_the_book_waits_for_a_person(tmp_path, monkeypatch, number):
    def committed(db):
        db.execute("COMMIT")
        raise KeyboardInterrupt

    host = machine()
    with monkeypatch.context() as patch:
        settling(patch, number, committed)
        with pytest.raises(KeyboardInterrupt):
            timing(tmp_path, host)
    path = str(tmp_path / "t0.db")
    rows, said = account(path)
    assert [row[1] for row in rows[0]] == ["stopped"] * number and rows[3] == [(f"speed:t0-{'ab'[number - 1]}",)] and len(said) == number
    assert taken_away(host) == [] and sorted(host.sim.used) == [A, B][:number]
    nothing_more(tmp_path, path, host.sim, HALTED)


@pytest.mark.parametrize("number", [1, 2])
def test_lines_a_second_connection_does_not_find_leave_the_closing_unconfirmed(tmp_path, monkeypatch, number):
    host, real, count = machine(), trial_guard.call_lines, settling(monkeypatch, 0, None)

    def call_lines(db):
        found = real(db)
        return found[:-1] if len(count) == number and not db.in_transaction else found  # (the settling's own look is in one)

    monkeypatch.setattr(trial_guard, "call_lines", call_lines)
    found, trials, _files, path, _ = timing(tmp_path, host)
    monkeypatch.setattr(trial_guard, "call_lines", real)
    assert (found.valid, found.reason) == (False, f"{'ab'[number - 1]}:settle_unconfirmed") and [row[5:7] for row in trials] == [(2, 500)] * number
    assert account(path)[0][3] == [(f"speed:t0-{'ab'[number - 1]}",)] and len(lines(path)) == number  # committed, and on the list
    assert taken_away(host) == [] and host.ops.frozen is None
    nothing_more(tmp_path, path, host.sim, HALTED)


# ------------------------------------------------------------------------------------------------ the wrong ledger


def changed(path, *statements):
    db = sqlite3.connect(path, isolation_level=None)
    try:
        for sql, *given in statements:
            db.execute(sql, given)
    finally:
        db.close()


LEDGERS = {
    "the line is missing": lambda run: [("DELETE FROM call WHERE run_id = ?", run)],
    "one figure is another": lambda run: [("UPDATE call SET line = replace(line, '\"cpu_us\":500000', '\"cpu_us\":499999') WHERE run_id = ?", run)],
    "a time is another": lambda run: [("UPDATE call SET line = replace(line, '\"wall_us\":500000', '\"wall_us\":500001') WHERE run_id = ?", run)],
    "it is another trial's": lambda run: [("UPDATE call SET trial_id = 'speed:t0-x' WHERE run_id = ?", run)],
    "it is the other arm's trial's": lambda run: [("UPDATE call SET trial_id = ? WHERE run_id = ?", f"speed:t0-{'ba'['ab'.index(run[-1])]}", run)],
    "it is another run's": lambda run: [("UPDATE call SET run_id = 'speed-x' WHERE run_id = ?", run)],
    "it has another number": lambda run: [("UPDATE call SET chunk = 2 WHERE run_id = ?", run)],
    "there is one too many": lambda run: [("INSERT INTO call SELECT run_id, 2, trial_id, replace(line, '\"chunk\":1', '\"chunk\":2') FROM call WHERE run_id = ?", run)],
    "a closing waits": lambda run: [("INSERT INTO unconfirmed VALUES (?)", f"speed:t0-{run[-1]}")],
    "the trial used another sum": lambda run: [("UPDATE trial SET cpu_ms = 501 WHERE trial_id = ?", f"speed:t0-{run[-1]}")],
    "the table is gone": lambda run: [("DROP TABLE call",)],
}


@pytest.mark.parametrize("what", LEDGERS)
@pytest.mark.parametrize("arm", ["a", "b"])
def test_a_ledger_that_is_not_the_calls_own_takes_nothing_away_and_freezes_nothing(tmp_path, monkeypatch, what, arm):
    host = machine()
    path = str(tmp_path / "t0.db")
    before_the_taking(monkeypatch, lambda: changed(path, *LEDGERS[what]("speed-" + arm)))
    found, *_ = timing(tmp_path, host)
    both = what in ("a closing waits", "the table is gone", "it is another trial's", "it is the other arm's trial's", "it is another run's",
                    "it has another number", "there is one too many", "the trial used another sum")
    assert (found.valid, found.cost_ms, found.taken) == (False, (), ())
    assert found.reason == f"{'a' if both else arm}:group_kept:line_not_written"  # (a book amiss is no ledger for either arm)
    assert taken_away(host) == [] and sorted(host.sim.used) == [A, B] and host.ops.frozen is None
    assert [row[5] for row in asked(path, "SELECT * FROM trial")] == [2, 2]


@JOURNALS
def test_another_book_at_the_path_is_not_the_one_the_calls_are_booked_in(tmp_path, monkeypatch, journal):
    """Word for word the same, and not the file this process wrote to."""
    host, path = machine(), str(tmp_path / "t0.db")

    def another():
        shutil.copy(path, path + ".copy")
        os.replace(path + ".copy", path)

    before_the_taking(monkeypatch, another)
    found, *_ = timing(tmp_path, host, journal)
    assert (found.valid, found.reason) == (False, "a:group_kept:line_not_written") and taken_away(host) == [] and host.ops.frozen is None


@pytest.mark.parametrize("number", [1, 2])
def test_a_line_that_goes_between_the_two_lookings_keeps_the_group_and_those_after_it(tmp_path, number):
    host, path = machine(), str(tmp_path / "t0.db")
    as_it_is_taken(host, [A, B][number - 1], lambda: changed(path, *LEDGERS["the line is missing"]("speed-" + "ab"[number - 1])))
    found, *_ = timing(tmp_path, host)
    assert (found.valid, found.reason) == (False, f"{'ab'[number - 1]}:group_kept:line_not_written") and host.ops.frozen == "line_not_written"
    assert taken_away(host) == [A][:number - 1] and sorted(host.sim.used) == [A, B][number - 1:]


@pytest.mark.parametrize("where", ["before the timing", "as the arm is settled"])
def test_a_line_that_stands_already_under_a_call_s_name_is_not_written_twice(tmp_path, monkeypatch, where):
    """The very same text: whose it is cannot be told from it. It is no line of this call's, and nothing rests on it."""
    host, path = machine(), str(tmp_path / "t0.db")
    if where == "before the timing":
        TrialBook(path).close()
        changed(path, (trial_guard._CALLS,), ("INSERT INTO call VALUES ('speed-a', 1, 'speed:t0-a', '{}')",))
        found, trials, *_ = timing(tmp_path, host, "DELETE")
        assert (found.valid, found.reason) == (False, "halted:calls_in_doubt") and trials == [] and host.sim.log == []  # of no run: said by the account already (CASH-11A)
        return
    undo = named_before_it_is_settled(monkeypatch, host, 1)
    found, trials, *_ = timing(tmp_path, host)
    assert (found.valid, found.reason) == (False, "a:call_on_record") and [row[1:3] + row[5:7] for row in trials] == [("failed", "call_on_record", 2, 500)]
    assert len(lines(path)) == 1 and taken_away(host) == [] and host.ops.frozen is None
    undo()
    nothing_more(tmp_path, path, host.sim, HALTED)  # (somebody else wrote to the book while the run was on: review 8295017023)


def named_before_it_is_settled(monkeypatch, host, number):
    """The first call's own line, written by another connection as the `number`th trial's closing is about to begin -
    after all the guard asks beforehand."""
    real, count = TrialBook.settle, []

    def settle(book, trial_id, *given):
        count.append(trial_id)
        if len(count) == number:
            one = host.watch[number - 1].handed.records[0]
            changed(book._path, (trial_guard._CALLS,), ("INSERT INTO call VALUES (?, ?, ?, ?)", one.run_id, one.chunk, trial_id, one.text()))
        return real(book, trial_id, *given)

    monkeypatch.setattr(TrialBook, "settle", settle)
    return lambda: monkeypatch.setattr(TrialBook, "settle", real)


@JOURNALS
@pytest.mark.parametrize("number", [1, 2])
def test_a_line_written_by_another_as_the_closing_begins_loses_nothing_of_what_was_used(tmp_path, monkeypatch, journal, number):
    host, path = machine(), str(tmp_path / "t0.db")
    undo = named_before_it_is_settled(monkeypatch, host, number)
    found, trials, *_ = timing(tmp_path, host, journal)
    undo()
    assert (found.valid, found.reason) == (False, f"{'ab'[number - 1]}:call_on_record")
    assert [row[1:3] + row[5:7] for row in trials] == [("stopped", "hand_limit", 2, 500)] * (number - 1) + [("failed", "call_on_record", 2, 500)]
    assert len(lines(path)) == number and taken_away(host) == []
    assert [json.loads(one)[0] for (one,) in account(path)[0][3]] == ["account_differs"]  # ... and the book is stopped for it (review 8295017023)
    nothing_more(tmp_path, path, host.sim, HALTED, journal)


# What the project's own audit of a book stops at, beside what is above: put there by another connection, and taken back.
STOPS = {
    "a meter went back": lambda run: ([("INSERT INTO anomaly (run_id, own, children) VALUES (?, 1.0, 1.0)", run)],
                                                       [("DELETE FROM anomaly",)]),
    "a halt": lambda run: ([("CREATE TABLE halt (why TEXT)",), ("INSERT INTO halt VALUES ('x')",)], [("DROP TABLE halt",)]),
    "the run ended otherwise": lambda run: ([("UPDATE run SET ended = replace(ended, '\"hand_limit\"', '\"cpu_limit\"') WHERE run_id = ?", run)],
                                                             [("UPDATE run SET ended = replace(ended, '\"cpu_limit\"', '\"hand_limit\"') WHERE run_id = ?", run)]),
    "an account is missing": lambda run: ([("CREATE TABLE kept AS SELECT * FROM tail",), ("DELETE FROM tail WHERE run_id = ?", run)],
                                                           [("DELETE FROM tail",), ("INSERT INTO tail SELECT * FROM kept",), ("DROP TABLE kept",)]),
    "an account is held": lambda run: ([("CREATE TABLE kept AS SELECT * FROM tail",), ("UPDATE tail SET held = 1 WHERE run_id = ?", run)],
                                                        [("DELETE FROM tail",), ("INSERT INTO tail SELECT * FROM kept",), ("DROP TABLE kept",)]),
    "a first start of no run": lambda run: ([("INSERT INTO once VALUES ('x', 'cash:x', 't', 'v', 'r')",)], [("DELETE FROM once WHERE name = 'x'",)]),
    "an open trial of no run": lambda run: ([("INSERT INTO trial VALUES ('speed:x', 'open', 'open', 1, 1, 0, 0)",)],
                                                             [("DELETE FROM trial WHERE trial_id = 'speed:x'",)]),
    "a run that is no plan": lambda run: ([("CREATE TABLE kept AS SELECT inputs FROM run WHERE run_id = ?", run),
                                                            ("UPDATE run SET inputs = '5' WHERE run_id = ?", run)],
                                                           [("UPDATE run SET inputs = (SELECT inputs FROM kept) WHERE run_id = ?", run), ("DROP TABLE kept",)]),
    "a reading left by the other": lambda run: ([("INSERT OR IGNORE INTO handover VALUES ('x', 1.0, 1.0, 1)",)],
                                                                 [("DELETE FROM handover WHERE run_id = 'x'",)]),
}


@pytest.mark.parametrize("what", STOPS)
@pytest.mark.parametrize("arm", ["a", "b"])
@HOSTS
@JOURNALS
def test_a_book_the_project_s_own_audit_stops_at_is_no_ledger_to_take_a_group_away_on(tmp_path, monkeypatch, journal, made_with, arm, what):
    host, a, b = of_both(made_with, monkeypatch)
    path, stops = str(tmp_path / "t0.db"), []

    def act():
        changed(path, *STOPS[what]("speed-" + arm)[0])
        db = sqlite3.connect(path)
        stops.extend(audit(as_a_book(db), ()).stops)
        db.close()

    before_the_taking(monkeypatch, act)
    found, trials, *_ = timing(tmp_path, host, journal)
    assert stops and (found.valid, found.cost_ms, found.taken, found.reason) == (False, (), (), "a:group_kept:line_not_written")
    assert taken_away(a, b) == [] and sorted({**a.sim.used, **b.sim.used}) == [A, B] and a.ops.frozen is b.ops.frozen is None
    assert [row[5:7] for row in trials if row[0] != "speed:x"] == [(2, 500)] * 2 and len(lines(path)) == 2


def as_a_book(db):
    """What the audit reads of a book, by a connection of the test's own."""
    book = TrialBook.__new__(TrialBook)  # (made without its opening: that would write in it)
    book._db = db
    return book


@pytest.mark.parametrize("number", [1, 2])
def test_a_halt_that_comes_between_the_two_lookings_keeps_the_group_and_those_after_it(tmp_path, number):
    host, path = machine(), str(tmp_path / "t0.db")
    as_it_is_taken(host, [A, B][number - 1], lambda: changed(path, *STOPS["a halt"](None)[0]))
    found, *_ = timing(tmp_path, host)
    assert (found.valid, found.reason) == (False, f"{'ab'[number - 1]}:group_kept:line_not_written") and host.ops.frozen == "line_not_written"
    assert taken_away(host) == [A][:number - 1] and sorted(host.sim.used) == [A, B][number - 1:]


class Elsewhere:
    """`sqlite3` as the entry has it: while `on`, another file stands at the book's path as a connection that only reads
    is opened and reads its first page, and the book is put back before anybody looks at the path."""

    def __init__(self, path):
        self.path, self.on, self.read = path, False, []

    def __getattr__(self, name):
        return getattr(sqlite3, name)

    def connect(self, where, **more):
        if not (self.on and str(where).startswith("file:")):
            return sqlite3.connect(where, **more)
        os.rename(self.path, self.path + ".true")
        os.rename(self.path + ".copy", self.path)
        try:
            db = sqlite3.connect(where, **more)
            self.read.append(db.execute("SELECT count(*) FROM sqlite_master").fetchone())
            return db
        finally:
            os.rename(self.path, self.path + ".copy")
            os.rename(self.path + ".true", self.path)


@JOURNALS
@pytest.mark.parametrize("lost", ["the lines", "nothing but a halt", "the lines of the other"])
def test_what_another_file_says_that_stood_at_the_path_as_it_was_opened_is_not_the_book_s(tmp_path, monkeypatch, journal, lost):
    """Nor is the book's own connection believed alone: what the other one does not find is not known to be there."""
    host, path = machine(), str(tmp_path / "t0.db")
    there = Elsewhere(path)
    monkeypatch.setattr(t0_entry, "sqlite3", there)

    def act():
        changed(path, ("PRAGMA wal_checkpoint(TRUNCATE)",))
        shutil.copy(path, path + ".copy")
        changed(path + ".copy" if lost == "the lines of the other" else path, ("DELETE FROM call",) if lost.startswith("the lines") else ("CREATE TABLE halt AS SELECT 'x' AS why",))
        there.on = True

    before_the_taking(monkeypatch, act)
    found, *_ = timing(tmp_path, host, journal)
    assert there.read and (found.valid, found.reason) == (False, "a:group_kept:line_not_written") and taken_away(host) == []


GOES = {"the line is deleted": lambda run: ("DELETE FROM call WHERE run_id = ?", run),
        "the line is altered": lambda run: ("UPDATE call SET line = replace(line, '\"waited\"', '\"unsaid\"') WHERE run_id = ?", run),
        "the table is dropped": lambda run: ("DROP TABLE call",), "a halt": lambda run: ("CREATE TABLE halt AS SELECT 'x' AS why",)}


@pytest.mark.parametrize("what", GOES)
@pytest.mark.parametrize("arm", ["a", "b"])
@HOSTS
@JOURNALS
def test_a_line_that_goes_once_the_groups_are_gone_leaves_no_timing(tmp_path, monkeypatch, journal, made_with, arm, what):
    """What they were taken away on is to be in the book when there is a result - or a person is to look."""
    host, a, b = of_both(made_with, monkeypatch)
    path, real = str(tmp_path / "t0.db"), b.ops.retire

    def retire(group, written_):
        said = real(group, written_)
        if group == B:
            changed(path, GOES[what]("speed-" + arm))
        return said

    b.ops.retire = retire
    found, trials, *_ = timing(tmp_path, host, journal)
    whose = arm if what in ("the line is deleted", "the line is altered") else "a"
    assert (found.valid, found.cost_ms, found.taken, found.reason) == (False, (), (), f"{whose}:line_lost")
    assert taken_away(a, b) == [A, B] and [row[5:7] for row in trials] == [(2, 500)] * 2 and a.ops.frozen is b.ops.frozen is None
    b.ops.retire = real
    nothing_on_the_same_operations(tmp_path, host, trials=False)


# ------------------------------------------------------------------------------------------------ the group is not as it was


def somebody(host, path):
    host.sim.members[path] = [555]


def somebody_for_a_moment(host, path):
    """Seen in it by whoever read it, gone again by now, and nothing used: the figures are those of the line."""
    host.sim.members[path] = [555]
    assert "555" in host.ops.read_file(path + "/cgroup.procs")
    host.sim.members[path] = []


def more_used(host, path):
    host.sim.used[path] += 1


def less_used(host, path):
    host.sim.used[path] -= 1


def unread(host, path):
    real = host.sim.read

    def read(where, size=None):
        if where != path + "/cpu.stat":
            return real(where, size)
        host.sim.read = real  # once
        raise FileNotFoundError(where)

    host.sim.read = read


def no_rmdir(host, path):
    def rmdir(where):
        host.sim.log.append(("tried", where))
        raise OSError("busy")

    host.sim.rmdir = rmdir


def a_child(host, path):
    host.sim.workers.append(joint.Proc(999))  # forked for the group since, and not ended
    host.ops._children.append(joint._ops._Child(999, path))


def disowned(host, path):
    host.ops._made.remove(path)  # there, and not a group these operations made


# what is done, when the line has been looked up already or before, and what is said of it
GROUPS = [(somebody, False, "members_present"), (somebody, True, "changed_while_retired"),
          (somebody_for_a_moment, False, "changed_while_retired"), (somebody_for_a_moment, True, "changed_while_retired"),
          (more_used, False, "line_not_written"), (more_used, True, "changed_while_retired"), (less_used, False, "usage_went_back"), (unread, False, "usage_missing"),
          (unread, True, "usage_missing"), (no_rmdir, False, "retire_failed"), (a_child, False, "child_not_settled"),
          (disowned, False, "not_our_group")]
STAYS_OPEN = (a_child, disowned)  # these freeze nothing by themselves


@pytest.mark.parametrize("what, told, why", GROUPS, ids=[f"{one[0].__name__}-{'told' if one[1] else 'before'}" for one in GROUPS])
@pytest.mark.parametrize("number", [1, 2])
@HOSTS
def test_a_group_that_is_not_as_it_was_booked_stays_with_those_after_it(tmp_path, monkeypatch, made_with, number, what, told, why):
    host, a, b = of_both(made_with, monkeypatch)
    path, mine, arm = [A, B][number - 1], (a, b)[number - 1], "ab"[number - 1]
    as_it_is_taken(mine, path, lambda: what(mine, path), told)
    found, trials, files, book, _ = timing(tmp_path, host)
    assert (found.valid, found.cost_ms, found.used_ms, found.taken, found.reason) == (False, (), None, (), f"{arm}:group_kept:{why}")
    assert mine.ops.frozen == (None if what in STAYS_OPEN else why)
    assert taken_away(a, b) == [A][:number - 1] and sorted({**a.sim.used, **b.sim.used}) == [A, B][number - 1:]
    assert sum(1 for one in mine.sim.log if one[0] == "tried") == (1 if what is no_rmdir else 0)  # never a second time
    # booked once, and there to the letter: what was used, and the lines of both, the one's too that is gone
    assert [row[5:7] for row in trials] == [(2, 500)] * 2 and written(files) == [(2, 26)] * 2 and len(lines(book)) == 2
    if made_with == "one host":
        # (These meters count a group once it is empty: with somebody in it again, or less in its file, they show less than
        # they showed, and the book is stopped by that as well.)
        nothing_more(tmp_path, book, mine.sim, HALTED if what in (somebody, less_used) else TAKEN)


@pytest.mark.parametrize("number", [1, 2])
def test_cut_off_as_a_group_is_taken_away_there_is_no_result_and_nothing_is_run_again(tmp_path, number):
    host = machine()
    real = host.sim.rmdir

    def rmdir(path):
        if path == [A, B][number - 1]:
            raise KeyboardInterrupt
        return real(path)

    host.sim.rmdir = rmdir
    with pytest.raises(KeyboardInterrupt):
        timing(tmp_path, host)
    path = str(tmp_path / "t0.db")
    assert taken_away(host) == [A][:number - 1] and sorted(host.sim.used) == [A, B][number - 1:] and host.ops.frozen == "retire_failed"
    assert [row[6] for row in account(path)[0][0]] == [500, 500] and len(lines(path)) == 2
    nothing_more(tmp_path, path, host.sim, TAKEN)


def locked(monkeypatch, host, path):
    """Another connection keeps the book to itself while the groups are to be taken away, and lets it go again."""
    real = copy_evidence.Beside.retire

    def retire(beside, *given):
        db = sqlite3.connect(path, isolation_level=None)
        db.execute("PRAGMA locking_mode = EXCLUSIVE")
        db.execute("BEGIN EXCLUSIVE")
        try:
            return real(beside, *given)
        finally:
            db.execute("ROLLBACK")
            db.close()

    monkeypatch.setattr(copy_evidence.Beside, "retire", retire)


def looked_for(answer):
    def once(monkeypatch, host, path):
        """The look at a group that was just taken away: broken off, or no answer - once."""
        real = host.ops.exists

        def exists(group):
            if group not in taken_away(host):
                return real(group)
            host.ops.exists = real
            if answer is OSError:
                raise OSError(5, "io")
            return answer

        host.ops.exists = exists

    return once


# what says no and freezes nothing by itself; what is said of it, and how many groups of the side's had gone by then
OPEN = {"the book is locked": (locked, "line_not_written", 0), "the look at it breaks": (looked_for(OSError), "unknown", 1),
        "the look at it says nothing": (looked_for(None), "still_there", 1), "it stands": (looked_for(True), "still_there", 1)}


@pytest.mark.parametrize("arm, what", [("a", what) for what in OPEN] + [("b", what) for what in OPEN if what != "the book is locked"])  # (one for both)
@HOSTS
def test_operations_whose_groups_were_not_all_taken_away_begin_nothing_further(tmp_path, monkeypatch, made_with, arm, what):
    """Not what froze them alone: whatever the no was, and though all is as it should be again a moment later."""
    act, why, gone = OPEN[what]
    host, a, b = of_both(made_with, monkeypatch)
    mine = a if arm == "a" else b
    if arm == "b" and made_with == "one host":
        real = host.ops.retire
        host.ops.retire = lambda group, written_: (act(monkeypatch, host, None) if group == B else None, real(group, written_))[1]
    with monkeypatch.context() as patch:
        if not (arm == "b" and made_with == "one host"):
            act(patch, mine, str(tmp_path / "t0.db"))
        found, trials, *_ = timing(tmp_path, host, "DELETE")
    assert (found.valid, found.taken, found.reason) == (False, (), f"{arm}:group_kept:{why}") and [row[5:7] for row in trials] == [(2, 500)] * 2
    assert taken_away(a, b) == [A, B][:gone and (1 if arm == "a" else 2)] and a.ops.frozen is b.ops.frozen is None
    assert a.ops.holds() is b.ops.holds() is False
    if made_with == "a host each":
        Two.handed_out(monkeypatch, trial_chain)
    nothing_on_the_same_operations(tmp_path, host, trials=arm == "a" and what in ("the book is locked", "the look at it breaks"))


@pytest.mark.parametrize("what", STAYS_OPEN)
def test_nor_do_those_a_child_or_a_group_of_which_is_not_known(tmp_path, what):
    host = machine()
    as_it_is_taken(host, B, lambda: what(host, B))
    found, *_ = timing(tmp_path, host)
    assert found.valid is False and host.ops.frozen is None and host.ops.holds() is False and taken_away(host) == [A]


def test_an_interruption_in_the_looking_up_leaves_them_stopped_too(tmp_path, monkeypatch):
    host, real = machine(), t0_entry.Accounts.amiss

    def amiss(accounts):
        raise KeyboardInterrupt

    before_the_taking(monkeypatch, lambda: monkeypatch.setattr(t0_entry.Accounts, "amiss", amiss))
    with pytest.raises(KeyboardInterrupt):
        timing(tmp_path, host)
    monkeypatch.setattr(t0_entry.Accounts, "amiss", real)
    assert host.ops.frozen is None and taken_away(host) == []
    nothing_on_the_same_operations(tmp_path, host, trials=False)


class Asked:
    """`retire`, of which nobody can ask whether it is there."""

    def __get__(self, *given):
        raise RuntimeError("asked")


def unasked(host):
    host.ops.__class__ = type("Unasked", (type(host.ops),), {"retire": Asked()})


def without(host):
    host.ops.retire = None


@pytest.mark.parametrize("what", [unasked, without])
@pytest.mark.parametrize("side", ["a", "b", "both"])
@HOSTS
def test_operations_that_cannot_take_a_group_away_or_be_asked_whether_give_no_timing(tmp_path, monkeypatch, made_with, side, what):
    """On a fixture's records too: they keep word of what they made, and are no stand-in (`_words`)."""
    host, a, b = of_both(made_with, monkeypatch)
    for one in dict.fromkeys({"a": [a], "b": [b], "both": [a, b]}[side]):
        what(one)
    found, trials, *_ = timing(tmp_path, host)
    assert (found.valid, found.taken) == (False, ()) and [row[5:7] for row in trials] == [(2, 500)] * 2
    assert found.reason == f"{'b' if (made_with, side) == ('a host each', 'b') else 'a'}:group_kept:cannot_retire"
    assert taken_away(a, b) == [] and sorted({**a.sim.used, **b.sim.used}) == [A, B]


@pytest.mark.parametrize("arm", ["a", "b"])
@HOSTS
def test_a_supervisor_that_is_another_run_s_just_before_takes_nothing_away(tmp_path, monkeypatch, made_with, arm):
    host, a, b = of_both(made_with, monkeypatch)
    real, books = t0_timing.audit, []

    def audited(*given, **how_far):
        books.append(None)
        if len(books) == 2:  # the last look at the book, the last thing done before
            host.watch["ab".index(arm)]._inner.system = CgroupSystem(a, root=ROOT, run_id="speed-x", enabled=True)
        return real(*given, **how_far)

    monkeypatch.setattr(t0_timing, "audit", audited)
    found, *_ = timing(tmp_path, host)
    assert (found.valid, found.reason, found.taken) == (False, f"{arm}:run_id:system_of_another_run", ()) and taken_away(a, b) == []
    assert a.ops.holds() is b.ops.holds() is False


def test_what_was_amiss_before_the_lines_are_looked_up_is_said_for_what_it_is(tmp_path, monkeypatch):
    host, path = machine(), str(tmp_path / "t0.db")
    group = joint.froze_before(host)
    before_the_taking(monkeypatch, lambda: (joint.comes_to_nothing("frozen", host, group, None), changed(path, ("DELETE FROM call",))))
    found, *_ = timing(tmp_path, host)
    assert (found.valid, found.reason) == (False, "a:host_frozen:exit_evidence_missing") and taken_away(host) == []


# ------------------------------------------------------------------------------------------------ something else is amiss


@pytest.mark.parametrize("cause", ["frozen", "a refused load", "somebody back"])
@pytest.mark.parametrize("when", [0, 1, 2], ids=["before the first", "between the two", "after the last"])
@pytest.mark.parametrize("side", ["a", "b"])
@HOSTS
def test_what_comes_to_nothing_round_the_taking_away_ends_it_there(tmp_path, monkeypatch, loaded, made_with, side, when, cause):
    """Not one group more, no timing, and the reason the one an entry has for it anywhere."""
    host, a, b = of_both(made_with, monkeypatch)
    theirs = a if side == "a" else b
    group = joint.froze_before(theirs)
    act = lambda: joint.comes_to_nothing(cause, theirs, group, loaded)
    if when == 0:
        before_the_taking(monkeypatch, act)
    else:
        of = (a, b)[when - 1]
        real = of.ops.retire

        def retire(path, written_):
            said = real(path, written_)
            if path == [A, B][when - 1]:
                act()
            return said

        of.ops.retire = retire
    found, trials, _files, path, _ = timing(tmp_path, host, loaded=loaded)
    whose = "a" if made_with == "one host" else side
    assert (found.valid, found.cost_ms, found.taken) == (False, (), ())
    assert found.reason == {"frozen": f"{whose}:host_frozen:exit_evidence_missing", "a refused load": "both:copy_changed",
                            "somebody back": f"{whose}:group_back"}[cause]
    assert taken_away(a, b) == [A, B][:when] and [row[5:7] for row in trials] == [(2, 500)] * 2 and len(lines(path)) == 2


def test_a_file_of_the_copy_replaced_just_before_takes_nothing_away(tmp_path, monkeypatch):
    host, real, books = machine(), t0_timing.audit, []

    def audited(*given, **how_far):
        books.append(None)
        if len(books) == 2:  # the last look at the book, the last thing done before
            monkeypatch.setattr(t0_timing, "light", lambda evidence: ())
        return real(*given, **how_far)

    monkeypatch.setattr(t0_timing, "audit", audited)
    found, *_ = timing(tmp_path, host)
    assert (found.valid, found.reason) == (False, "both:copy_changed") and taken_away(host) == [] and len(host.sim.used) == 2


# ------------------------------------------------------------------------------------------------ the first trial


def trial(tmp_path, host, chunk=(4, 180), runs=("run-t", "run-e"), principal=40_000, journal="DELETE", **more):
    history = used()
    made = Stored(tmp_path, journal, given={"principal": principal})
    if runs[0] != "run-t":
        made.renamed(*runs)
    made.handed(host, runs)
    try:
        given = {"measures": {**made.measures(chunk[0]), "history": history}, "evaluating": {**made.measures(chunk[1]), "history": history}}
        found, trials = made.run(chunk=chunk, evidence=source(tmp_path, SHA), **given, **more)
        return found, trials, cash_left(made, history), made.path
    finally:
        made.close()


def opened(monkeypatch):
    """The path of every book opened from here on."""
    paths, real = [], TrialBook.__init__
    monkeypatch.setattr(TrialBook, "__init__", lambda self, path: (paths.append(path), real(self, path))[1])
    return paths


T, E = ROOT + "/run-t-1", ROOT + "/run-e-1"


def no_trial_more(tmp_path, path, sim):
    was, log = account(path), list(sim.log)
    for runs in (("run-t", "run-e"), ("run-t2", "run-e2")):
        found, *_ = trial(tmp_path, OnLinux(sim), runs=runs)
        assert (found.valid, found.report, found.taken) == (False, None, ()) and account(path) == was and sim.log == log, found.reason


@pytest.mark.parametrize("what, told, number, why", [(somebody, True, 1, "changed_while_retired"), (somebody, False, 2, "members_present"),
                                                     (somebody_for_a_moment, False, 1, "changed_while_retired"), (somebody_for_a_moment, True, 2, "changed_while_retired"),
                                                     (more_used, False, 2, "line_not_written"), (no_rmdir, False, 2, "retire_failed")])
def test_a_group_of_the_first_trial_that_is_not_as_it_was_booked_leaves_no_report(tmp_path, what, told, number, why):
    host = OnLinux(piece=4096)
    path = [T, E][number - 1]
    as_it_is_taken(host, path, lambda: what(host, path), told)
    found, trials, left, book = trial(tmp_path, host)
    assert (found.valid, found.report, found.taken, found.reason) == (False, None, (), f"{('training', 'evaluation')[number - 1]}:group_kept:{why}")
    assert host.ops.frozen == why and taken_away(host) == [T][:number - 1] and sorted(host.sim.used) == sorted([T, E][number - 1:])
    assert [row[5:7] for row in trials] == [(4, 40), (180, 1800)] and len(lines(book)) == 2
    # (these meters show less with somebody there, and the book is stopped; and what a group used since is charged, once)
    assert left == (True, None if what is somebody else 1_858_159 if what is more_used else 1_858_160)
    no_trial_more(tmp_path, book, host.sim)


@pytest.mark.parametrize("what", ["the line is missing", "one figure is another"])
def test_a_ledger_amiss_for_the_training_takes_neither_run_s_groups_away(tmp_path, monkeypatch, what):
    host = OnLinux(piece=4096)
    statement = {"the line is missing": "DELETE FROM call WHERE run_id = 'run-t'",
                 "one figure is another": "UPDATE call SET line = replace(line, '\"cpu_us\":40000', '\"cpu_us\":39999') WHERE run_id = 'run-t'"}[what]
    paths = opened(monkeypatch)
    before_the_taking(monkeypatch, lambda: changed(paths[0], (statement,)))
    found, trials, *_ = trial(tmp_path, host)
    assert (found.valid, found.report, found.reason) == (False, None, "training:group_kept:line_not_written")
    assert taken_away(host) == [] and sorted(host.sim.used) == sorted([T, E]) and host.ops.frozen is None
    assert [row[5:7] for row in trials] == [(4, 40), (180, 1800)]


@pytest.mark.parametrize("number", [1, 2])
def test_a_first_trial_cut_off_before_its_lines_are_committed_is_not_run_again(tmp_path, monkeypatch, number):
    host = OnLinux(piece=4096)
    paths = opened(monkeypatch)
    with monkeypatch.context() as patch:
        settling(patch, number, cut)
        with pytest.raises(KeyboardInterrupt):
            trial(tmp_path, host)
    rows, said = account(paths[0])
    assert [row[1] for row in rows[0]] == ["stopped"] * (number - 1) + ["open"] and [row[0] for row in said] == ["run-t"] * (number - 1)
    assert taken_away(host) == [] and sorted(host.sim.used) == sorted([T, E][:number])
    no_trial_more(tmp_path, paths[0], host.sim)


@pytest.mark.parametrize("cause", ["frozen", "somebody back"])
@pytest.mark.parametrize("when", [0, 1, 2], ids=["before the first", "between the two", "after the last"])
def test_what_comes_to_nothing_round_the_taking_away_leaves_no_report(tmp_path, monkeypatch, when, cause):
    Two.handed_out(monkeypatch, trial_chain)
    host = Two("run-t", "run-e", piece=4096)
    t, e = host.of["run-t"], host.of["run-e"]
    group = joint.froze_before(e)
    act = lambda: joint.comes_to_nothing(cause, e, group, None)
    if when == 0:
        before_the_taking(monkeypatch, act)
    else:
        of = (t, e)[when - 1]
        real = of.ops.retire
        of.ops.retire = lambda path, written_: (real(path, written_), act())[0]
    found, trials, left, _ = trial(tmp_path, host)
    said = "host_frozen:exit_evidence_missing" if cause == "frozen" else "group_back"
    assert (found.valid, found.report, found.reason) == (False, None, f"evaluation:{said}") and taken_away(t, e) == [T, E][:when]
    assert [row[5:7] for row in trials] == [(4, 40), (180, 1800)] and left == (True, 1_858_160)


@pytest.mark.parametrize("made_with, journal", [("one host", "WAL"), ("a host each", "DELETE")])
def test_the_first_trial_s_ledger_is_held_to_what_the_timing_s_is_before_a_group_goes(tmp_path, monkeypatch, made_with, journal):
    """One trial, asked again and again with one thing amiss and then put right - for either run, on either journal:
    each time nothing is taken away. Right again, the groups are, and there is a report."""
    host = OnLinux(piece=4096)
    if made_with == "a host each":
        Two.handed_out(monkeypatch, trial_chain)
        host = Two("run-t", "run-e", piece=4096)
    hosts = list(host.of.values()) if type(host) is Two else [host]
    paths, taking, tried = opened(monkeypatch), copy_evidence.Beside.retire, []

    def real(beside, source, accounts, *given):
        """Asked by accounts of its own each time: these would not forget (review of 717257a), nor would the book."""
        one = copy.copy(accounts)
        one._runs, one._marks, one._stopping = [list(run) for run in accounts._runs], [], lambda: None
        said = taking(beside, source, one, *given)
        changed(paths[0], ("DELETE FROM unconfirmed",))
        assert one.wrong is not None and accounts.wrong is None and len(one._marks) == 1
        return said

    def retire(beside, *given):
        assert asked(paths[0], "PRAGMA journal_mode") == [(journal.lower(),)]
        for run in ("run-t", "run-e"):
            for what, change in STOPS.items():
                done, undone = change(run)
                changed(paths[0], *done)
                assert real(beside, *given) == ((), "training:group_kept:line_not_written"), (what, run)
                changed(paths[0], *undone)
                tried.append((what, run))
        changed(paths[0], ("CREATE TABLE kept AS SELECT * FROM once",), ("DELETE FROM once",))  # the first start's mark gone
        assert real(beside, *given) == ((), "training:group_kept:line_not_written")
        changed(paths[0], ("INSERT INTO once SELECT * FROM kept",), ("DROP TABLE kept",))
        assert taken_away(*hosts) == [] and all(one.ops.frozen is None and one.ops.holds() is False for one in hosts)
        return taking(beside, *given)

    monkeypatch.setattr(copy_evidence.Beside, "retire", retire)
    found, trials, left, path = trial(tmp_path, host, journal=journal)
    assert len(tried) == 2 * len(STOPS) and (found.valid, found.reason, found.taken) == (True, None, (1, 1)) and taken_away(*hosts) == [T, E]
    assert [row[5:7] for row in trials] == [(4, 40), (180, 1800)] and left == (True, 1_858_160) and len(lines(path)) == 2
    assert all(one.ops.holds() is True for one in hosts)


@pytest.mark.parametrize("made_with, journal, what, run", [("one host", "WAL", "the line is deleted", "run-t"), ("a host each", "DELETE", "the line is altered", "run-e"),
                                                           ("a host each", "WAL", "a halt", "run-t")])
def test_a_line_that_goes_once_the_groups_are_gone_leaves_no_report(tmp_path, monkeypatch, made_with, journal, what, run):
    host = OnLinux(piece=4096)
    if made_with == "a host each":
        Two.handed_out(monkeypatch, trial_chain)
        host = Two("run-t", "run-e", piece=4096)
    hosts = list(host.of.values()) if type(host) is Two else [host]
    paths, last = opened(monkeypatch), hosts[-1]
    real = last.ops.retire
    last.ops.retire = lambda group, written_: (real(group, written_), changed(paths[0], GOES[what](run)) if group == E else None)[0]
    found, trials, *_ = trial(tmp_path, host, journal=journal)
    assert (found.valid, found.report, found.taken, found.reason) == (False, None, (), f"{'evaluation' if run == 'run-e' else 'training'}:line_lost")
    assert taken_away(*hosts) == [T, E] and [row[5:7] for row in trials] == [(4, 40), (180, 1800)]
    assert all(one.ops.frozen is None and one.ops.holds() is False for one in hosts)


@pytest.mark.parametrize("number, journal", [(1, "DELETE"), (2, "WAL")])
def test_a_line_written_by_another_as_a_run_of_the_trial_is_closed_loses_nothing_of_what_it_used(tmp_path, monkeypatch, number, journal):
    host = OnLinux(piece=4096)
    undo = named_before_it_is_settled(monkeypatch, host, number)
    monkeypatch.setattr(OnLinux, "watch", property(lambda self: self._watch), raising=False)
    real = Stored.handed
    monkeypatch.setattr(Stored, "handed", lambda made, *given: (real(made, *given), setattr(host, "_watch", made.watch))[0])
    found, trials, left, path = trial(tmp_path, host, journal=journal)
    undo()
    # (somebody else wrote to the book while the run was on, and that is said first: review 8295017023; the run's own record says the other)
    assert (found.valid, found.reason) == (False, "training:account_differs")
    assert [row[2:3] + row[5:7] for row in trials] == [[("call_on_record", 4, 40)], [("hand_limit", 4, 40), ("call_on_record", 180, 1800)]][number - 1]
    assert taken_away(host) == [] and len(lines(path)) == number and left[1] is None  # (a book that is stopped gives out nothing)


@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("what", [unasked, without])
def test_operations_that_cannot_take_a_group_away_or_be_asked_whether_give_no_report(tmp_path, monkeypatch, side, what):
    Two.handed_out(monkeypatch, trial_chain)
    host = Two("run-t", "run-e", piece=4096)
    hosts = list(host.of.values())
    what(hosts[side])
    found, trials, *_ = trial(tmp_path, host)
    assert (found.valid, found.report, found.reason) == (False, None, f"{('training', 'evaluation')[side]}:group_kept:cannot_retire")
    assert taken_away(*hosts) == [] and [row[5:7] for row in trials] == [(4, 40), (180, 1800)]


@pytest.mark.parametrize("side", [0, 1])
def test_a_supervisor_that_is_another_run_s_just_before_takes_nothing_of_the_trial_s_away(tmp_path, monkeypatch, side):
    host = OnLinux(piece=4096)
    real, handed, watch, reads = cash_trial.load_update, Stored.handed, [], []
    monkeypatch.setattr(Stored, "handed", lambda made, *given: (handed(made, *given), watch.extend(made.watch))[0])

    def load_update(text):
        reads.append(None)
        if len(reads) == 2:  # the last of the report's own looks
            watch[side]._inner.system = CgroupSystem(host, root=ROOT, run_id="run-x", enabled=True)
        return real(text)

    monkeypatch.setattr(cash_trial, "load_update", load_update)
    found, *_ = trial(tmp_path, host)
    assert len(reads) == 2 and (found.valid, found.report, found.reason) == \
        (False, None, f"{('training', 'evaluation')[side]}:run_id:system_of_another_run")
    assert taken_away(host) == [] and sorted(host.sim.used) == sorted([T, E]) and host.ops.holds() is False


def test_a_trial_s_operations_begin_no_timing_once_its_groups_were_not_all_taken_away(tmp_path, monkeypatch):
    host = OnLinux(cost=S // 100, piece=4096)
    looked_for(OSError)(monkeypatch, host, None)
    found, *_ = trial(tmp_path, host)
    assert (found.valid, found.reason) == (False, "training:group_kept:unknown") and taken_away(host) == [T] and host.ops.frozen is None
    nothing_on_the_same_operations(tmp_path, host)


def test_the_first_trial_on_a_stand_in_that_takes_no_group_away_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(trial_chain, "GROUP_ROOT", joint.OLD_ROOT)
    made = Stored(tmp_path).handed()
    try:
        found, _ = made.run(chunk=(4, 180))
    finally:
        made.close()
    assert found.valid is True and found.taken == (None, None) and len(made.host.used) == 2


def test_no_reading_of_what_a_group_was_is_charged_twice(tmp_path, monkeypatch):
    """The lines are no account: with every one of them there, the share is what the trials and the runs' own cost."""
    host = machine()
    found, *_, path, _ = timing(tmp_path, host)
    book = TrialBook(path)
    try:
        assert found.used_ms == 1000 == t0_entry._used(book, "speed")[0] == book.charged()[0] == sum(said["cpu_us"] for *_, said in lines(path)) // 1000
    finally:
        book.close()
