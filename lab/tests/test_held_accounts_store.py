"""CASH-10C, review of ce6713f: the book altered by somebody else round the taking away of the groups - every column
that says something of the entry's two runs, at every moment there is - and what of it is still a result: nothing.

Needs what `test_retired_store` needs, and is skipped without it. Every machine is made up, every book a temporary one.
"""

import copy
import json
import sqlite3
from types import SimpleNamespace

import pytest

from . import (
    test_retired_store as retired,  # (skipped without what that needs, and this with it)
)
from .test_retired_store import (
    HALTED,
    JOURNALS,
    ROOT,
    A,
    B,
    E,
    T,
    asked,
    changed,
    lines,
    machine,
    nothing_more,
    nothing_on_the_same_operations,
    opened,
    taken_away,
    timing,
    trial,
)

from training import cash_trial, copy_evidence, t0_entry, t0_timing  # isort: skip
from training.ledger_audit import audit  # isort: skip

from .test_t0_timing import taken_over  # isort: skip

_the_project_s_group = retired._the_project_s_group  # a fixture

OTHER = "b" * 40


ENDED_AS_THE_TRIAL = ("UPDATE run SET ended = (SELECT json_array(t.state, t.code, t.hands, t.cpu_ms, t.hands) FROM trial t WHERE t.trial_id = run.trial_id)"
                      " WHERE run_id = ?")


RENAMED = [("run", "inputs"), ("run", "state"), ("trial", "cpu_ms"), ("tail", "ms"), ("tail", "over"), ("handover", "children"), ("handover", "limit_ms"),
           ("begun", "own"), ("once", "name"), ("call", "line"), ("call", "chunk"), ("highest", "own")]


def renamed(table, column, name):
    return (f"ALTER TABLE {table} RENAME COLUMN {column} TO {name}",)


def alterations(run, trial_id, waits):
    """{what is altered: the statements} of one run's record in the book, each alone. `waits`: it has a reading left."""
    of = lambda table, change, key="run_id", name=run: [(f"UPDATE {table} SET {change} WHERE {key} = ?", name)]
    begun = [("begun, a claim", [("CREATE TABLE IF NOT EXISTS begun (run_id TEXT PRIMARY KEY, own REAL NOT NULL, children REAL NOT NULL) STRICT",),
                                 ("INSERT INTO begun VALUES (?, 1.0, 0.0)", run)])] if not waits else [("begun.own", of("begun", "own = own + 1")), ("begun.children", of("begun", "children = children + 0.001")),
                                  ("begun.gone", [("DELETE FROM begun WHERE run_id = ?", run)]), ("begun.run_id", of("begun", "run_id = 'x'"))]
    left = [] if not waits else [("handover.own", of("handover", "own = 0")), ("handover.children", of("handover", "children = 0")),
                                 ("handover.children more", of("handover", "children = children + 1")),
                                 ("handover.limit_ms", of("handover", "limit_ms = limit_ms + 1")), ("handover.run_id", of("handover", "run_id = 'x'")),
                                 ("handover.gone", [("DELETE FROM handover WHERE run_id = ?", run)])]
    unread = lambda table, *columns, key="run_id", name=run: [(f"{table}.{column} unreadable", of(table, f"{column} = CAST(x'ff' AS TEXT)", key, name))
                                                              for column in columns]
    return dict([
        ("run.run_id", of("run", "run_id = 'x'")), ("run.task", of("run", "task = 'another'")), ("run.version", of("run", f"version = '{OTHER}'")),
        ("run.kind", of("run", "kind = 'mtt'")), ("run.first", of("run", "first = 1 - first")), ("run.depends_on", of("run", f"depends_on = '[\"{OTHER}\"]'")),
        ("run.inputs", of("run", "inputs = replace(replace(inputs, 'seeds:60-61', 'seeds:60-62'), 'phase:', 'other-')")),
        ("run.inputs, a space", of("run", "inputs = replace(inputs, '\", \"', '\",\"')")),
        ("run.trial_id", of("run", "trial_id = trial_id || 'x'")), ("run.state", of("run", f"state = '{'cleared' if waits else 'ended'}'")),
        ("run.ended", of("run", "ended = replace(ended, ', ', ',')")),
        ("trial.trial_id", of("trial", "trial_id = trial_id || 'x'", "trial_id", trial_id)), ("trial.state", of("trial", "state = 'failed'", "trial_id", trial_id)),
        ("trial.code", of("trial", "code = 'cpu_limit'", "trial_id", trial_id)),
        ("trial.budget_cpu_seconds", of("trial", "budget_cpu_seconds = budget_cpu_seconds + 1", "trial_id", trial_id)),
        ("trial.budget_hands", of("trial", "budget_hands = budget_hands + 1", "trial_id", trial_id)),
        ("trial.hands", of("trial", "hands = hands + 1", "trial_id", trial_id)), ("trial.cpu_ms", of("trial", "cpu_ms = cpu_ms + 1", "trial_id", trial_id)),
        ("trial and run, used less", [*of("trial", "cpu_ms = cpu_ms + 1", "trial_id", trial_id),
                                      (ENDED_AS_THE_TRIAL, run)]),
        ("tail.ms", of("tail", "ms = ms + 1")), ("tail.over", of("tail", "over = 1 - over")), ("tail.held", of("tail", "held = 2 - held")),
        ("tail.run_id", of("tail", "run_id = 'x'")), ("tail.gone", [("DELETE FROM tail WHERE run_id = ?", run)]),
        ("call.run_id", of("call", "run_id = 'x'")), ("call.chunk", of("call", "chunk = chunk + 7")), ("call.trial_id", of("call", "trial_id = 'x'")),
        ("call.line", of("call", "line = replace(line, '\"waited\"', '\"unsaid\"')")), ("call.line, a space", of("call", "line = line || ' '")),
        ("call.gone", [("DELETE FROM call WHERE run_id = ?", run)]),
        ("once", [("INSERT INTO once VALUES ('x', ?, 't', 'v', ?)", trial_id, run)]), *begun, *left,
        *((f"highest.{name} {way}", [(f"UPDATE highest SET {name} = {name} {way} 0.001",)]) for name in ("own", "children") for way in "+-"),
        ("highest.gone", [("DELETE FROM highest",)]), ("highest.own unreadable", [("UPDATE highest SET own = CAST(x'ff' AS TEXT)",)]),
        *unread("run", "task", "inputs", "ended"), *unread("trial", "code", key="trial_id", name=trial_id), *unread("tail", "ms", "over", "held"),
        *unread("call", "line", "trial_id"), *(unread("handover", "own", "limit_ms") if waits else ()),
        # the same number, and no whole one any more: in a table that was made again, for the one there is takes none such
        ("tail.ms, a REAL", [("CREATE TABLE made (run_id PRIMARY KEY, ms, over, held)",),
                             ("INSERT INTO made SELECT run_id, CASE run_id WHEN ? THEN ms + 0.0 ELSE ms END, over, held FROM tail", run),
                             ("DROP TABLE tail",), ("ALTER TABLE made RENAME TO tail",)]),
        *((f"{table}.{column} renamed", [renamed(table, column, "x")]) for table, column in (RENAMED if waits else ())),
        ("anomaly", [("INSERT INTO anomaly (run_id, own, children) VALUES (?, 1.0, 1.0)", run)]), ("unconfirmed", [("INSERT INTO unconfirmed VALUES (?)", trial_id)]),
    ])


ARM = {"a": alterations("speed-a", "speed:t0-a", False), "b": alterations("speed-b", "speed:t0-b", True)}
RUN = {"t": {**alterations("run-t", "cash:a", False),  # (the first start's mark is the training's)
             **{f"once.{column}": [(f"UPDATE once SET {column} = 'x'",)] for column in ("name", "trial_id", "task", "version", "run_id")}},
        "e": alterations("run-e", "cash:a-evaluation", True)}


def rows(path):
    """Every table of the book, whole."""
    return {name: asked(path, f"SELECT rowid, * FROM {name}") for name, in asked(path, "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name") if name != "sqlite_sequence"}


def looked_at_anyway(monkeypatch):
    """The tests' own last look at the trials reads what is no text too. (An entry asks for them so before its first run only.)"""
    monkeypatch.setattr(retired.TrialBook, "trials", lambda self: asked(self._path, "SELECT * FROM trial ORDER BY rowid"))


MOMENTS = ["before the first look", "between the groups", "after the last group", "after the last look", "after the last charge"]


def at_moment(monkeypatch, hosts, last_group, module, moment, act):
    """`act`, once, at that moment of the entry of `module`: its last charge is the second of a run's that settled."""
    done = []

    def once():
        if not done:
            done.append(moment)
            act()

    real = copy_evidence.Beside.retire
    if moment == MOMENTS[0]:
        monkeypatch.setattr(copy_evidence.Beside, "retire", lambda beside, *given: (once(), real(beside, *given))[1])
    elif moment in MOMENTS[1:3]:
        for host in dict.fromkeys(hosts):
            def retire(path, written, real=host.ops.retire):
                if path == last_group and moment == MOMENTS[1]:
                    once()
                said = real(path, written)
                if path == last_group and moment == MOMENTS[2]:
                    once()
                return said

            host.ops.retire = retire
    else:
        charge, gone = module.charge_after, []
        monkeypatch.setattr(copy_evidence.Beside, "retire", lambda beside, *given: (real(beside, *given), gone.append(None))[0])

        def charge_after(*given, **more):
            if gone and moment == MOMENTS[3]:
                once()
            said = charge(*given, **more)
            if gone and moment == MOMENTS[4]:
                once()
            return said

        monkeypatch.setattr(module, "charge_after", charge_after)
    return done


def refused(found, path, was, taken, hosts, wanted_taken):
    """No result of any kind; no group more than had gone; what was altered as it was altered; nothing charged on it."""
    assert (found.valid, found.taken) == (False, ()) and taken == wanted_taken, (found.reason, taken)
    assert all(one.ops.holds() is False for one in hosts), found.reason
    now = rows(path)
    assert {name: kept for name, kept in now.items() if name not in ("unconfirmed", "tail", "handover")} == \
        {name: kept for name, kept in was.items() if name not in ("unconfirmed", "tail", "handover")}
    assert [row[1:3] for row in now["tail"]] == [row[1:3] for row in was["tail"]], found.reason  # (nothing was used since)
    assert now["handover"] == was["handover"]


# ------------------------------------------------------------------------------------------------ the review's own cases

CASES = {"b's children's count": ("UPDATE handover SET children = 0 WHERE run_id = 'speed-b'",), "a's tail": ("UPDATE tail SET ms = ms + 1 WHERE run_id = 'speed-a'",),
         "a's seeds": ("UPDATE run SET inputs = replace(inputs, 'seeds:60-61', 'seeds:60-62') WHERE run_id = 'speed-a'",),
         "a's dependencies": (f"UPDATE run SET depends_on = '[\"{OTHER}\"]' WHERE run_id = 'speed-a'",)}


@JOURNALS
@pytest.mark.parametrize("what", CASES)
def test_a_book_altered_before_the_groups_are_asked_for_takes_none_away(tmp_path, monkeypatch, journal, what):
    host, path, was = machine(), str(tmp_path / "t0.db"), []
    at_moment(monkeypatch, [host], B, t0_timing, MOMENTS[0], lambda: (changed(path, CASES[what]), was.append(rows(path))))
    found, *_ = timing(tmp_path, host, journal)
    assert (found.cost_ms, found.used_ms) == ((), None)
    refused(found, path, was[0], taken_away(host), [host], [])


def test_the_trial_s_plan_altered_before_the_groups_are_asked_for_takes_none_away(tmp_path, monkeypatch):
    host, paths, was = retired.OnLinux(piece=4096), opened(monkeypatch), []
    at_moment(monkeypatch, [host], E, cash_trial, MOMENTS[0],
              lambda: (changed(paths[0], ("UPDATE run SET inputs = replace(inputs, 'phase:training', 'other-input') WHERE run_id = 'run-t'",)), was.append(rows(paths[0]))))
    found, trials, *_ = trial(tmp_path, host)
    assert found.report is None and [row[5:7] for row in trials] == [(4, 40), (180, 1800)]
    refused(found, paths[0], was[0], taken_away(host), [host], [])


class Between:
    """`sqlite3` as the entry has it: `acts`, one after the other, each before a connection that can only read is opened,
    once `on` - as whoever has another connection to the book may write to it."""

    def __init__(self):
        self.on, self.acts, self.opened = False, [], 0

    def __getattr__(self, name):
        return getattr(sqlite3, name)

    def connect(self, where, **more):
        if self.on and str(where).startswith("file:"):
            self.opened += 1
            if self.acts:
                self.acts.pop(0)()
        return sqlite3.connect(where, **more)


BAD = "UPDATE call SET line = replace(line, '\"exit\":\"waited\"', '\"exit\":\"unsaid\"') WHERE run_id = ?"
SWAP = ("UPDATE call SET line = CASE run_id WHEN ? THEN replace(line, '\"exit\":\"unsaid\"', '\"exit\":\"waited\"')"
        " ELSE replace(line, '\"exit\":\"waited\"', '\"exit\":\"unsaid\"') END")


def in_the_last_look(monkeypatch, hosts, last_group, acts):
    """`acts` once the last group is gone, each before one of the entry's readings of the book by the other connection."""
    there = Between()
    monkeypatch.setattr(t0_entry, "sqlite3", there)
    there.acts = list(acts)
    for host in dict.fromkeys(hosts):
        def retire(path, written, real=host.ops.retire):
            said = real(path, written)
            there.on = there.on or path == last_group
            return said

        host.ops.retire = retire
    return there


@JOURNALS
def test_a_line_that_goes_when_its_side_was_read_is_missed_by_no_look(tmp_path, monkeypatch, journal):
    host, path = machine(), str(tmp_path / "t0.db")
    gone = lambda: changed(path, ("DELETE FROM call WHERE run_id = 'speed-a'",))
    in_the_last_look(monkeypatch, [host], B, [lambda: None, gone])
    found, *_ = timing(tmp_path, host, journal)
    assert (found.valid, found.cost_ms, found.taken) == (False, (), ()) and host.ops.holds() is False and [row[0] for row in lines(path)] == ["speed-b"]


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
def test_two_sides_that_are_wrong_in_turn_are_wrong(tmp_path, monkeypatch, journal, chunk):
    host, path = machine(), str(tmp_path / "t0.db")
    in_the_last_look(monkeypatch, [host], B if chunk == 2 else B[:-1] + "2", [lambda: changed(path, (BAD, "speed-b")), lambda: changed(path, (SWAP, "speed-b"))] * 4)
    found, *_ = timing(tmp_path, host, journal, chunk)
    assert (found.valid, found.cost_ms, found.taken) == (False, (), ()) and host.ops.holds() is False
    assert taken_away(host) == list(dict.fromkeys(taken_away(host))) and host.sim.used == {}


def test_two_runs_of_the_trial_that_are_wrong_in_turn_are_wrong(tmp_path, monkeypatch):
    host, paths = retired.OnLinux(piece=4096), opened(monkeypatch)
    in_the_last_look(monkeypatch, [host], E, [lambda: changed(paths[0], (BAD, "run-e")), lambda: changed(paths[0], (SWAP, "run-e"))])
    found, trials, *_ = trial(tmp_path, host)
    assert (found.valid, found.report, found.taken) == (False, None, ()) and host.ops.holds() is False
    assert taken_away(host) == [T, E] and [row[5:7] for row in trials] == [(4, 40), (180, 1800)]


# ------------------------------------------------------------------------------------------------ every row, every moment


def put_back(path, was):
    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.execute("BEGIN IMMEDIATE")
        for name, kept in was.items():
            db.execute(f"DELETE FROM {name}")
            columns = ", ".join(["rowid", *(row[1] for row in db.execute(f"PRAGMA table_info({name})"))])
            for row in kept:
                db.execute(f"INSERT INTO {name} ({columns}) VALUES ({', '.join('?' * len(row))})", row)
        db.execute("COMMIT")
    finally:
        db.close()


def kept_accounts(monkeypatch):
    """The accounts the entry makes for itself, as it makes them."""
    made, real = [], t0_entry.Accounts.__init__
    monkeypatch.setattr(t0_entry.Accounts, "__init__", lambda self, *given: (made.append(self), real(self, *given))[1])
    return made


def another_of(accounts):
    """The same accounts, to be asked and changed without the entry's own being so."""
    one = copy.copy(accounts)
    one._runs, one._marks, one._stopping = [list(run) for run in accounts._runs], [], lambda: None
    return one


UNMARKED = ("DELETE FROM unconfirmed WHERE trial_id LIKE '[\"account_differs\"%'",)


CHARGED_BY = ("run.", "trial.", "trial and", "tail.", "handover.")


def every_row(book, path, accounts, last_run, sides):
    """With the book as it stands and the entry in the midst of its work: each alteration of either run alone is seen by
    the look at the whole; put right, it is right; and the last run is charged from no base that was altered. (On the
    connection as it was handed in: what fails on it now is no doubt of the entry's own.)"""
    heard, book._db = book._db, book._db._inner
    try:
        return each_row(book, path, accounts, last_run, sides)
    finally:
        book._db = heard


def each_row(book, path, accounts, last_run, sides):
    was, tried = rows(path), []
    assert accounts.amiss() is None
    for number, side in enumerate(sides):
        for what, statements in side.items():
            if number == 0 and what.startswith(("highest", "anomaly", "unconfirmed")):
                continue  # (of the book, and not of a side)
            changed(path, *statements)
            altered = rows(path)
            assert repr(altered) != repr(was) or what.endswith("renamed"), what  # (0 and 0.0 are not the same here)
            assert (probe := another_of(accounts)).amiss() is not None and probe.wrong is not None, (number, what)
            changed(path, *([UNMARKED] if altered.get("unconfirmed", []) != rows(path)["unconfirmed"] else []))
            assert repr(rows(path)) == repr(altered), (number, what)  # but for the mark it is as it was found
            probe = another_of(accounts)
            (own, children, _), = probe._runs[1][1].left
            charged = t0_entry.charge_after(book, last_run, lambda own=own, children=children: (own + 0.125, children), accounts=probe, whole=True)
            now = rows(path)
            if number == 1 and what.startswith(CHARGED_BY):
                assert charged is None and {**now, "unconfirmed": 0} == {**altered, "unconfirmed": 0}, what  # as it was found, and marked
                assert len(now["unconfirmed"]) == 1 and json.loads(now["unconfirmed"][0][-1])[-1] == [own + 0.125, children], what
            else:
                assert charged == (125, False), (number, what)  # its own rows are right: it is charged what it cost, once
                assert probe._runs[1][1].tail[0][0] == accounts._runs[1][1].tail[0][0] + 125
            assert probe.last() is not None and probe.wrong is not None, (number, what)
            put_back(path, was)
            if what == "tail.ms, a REAL":  # the table is made again too, as the entry makes it: one that takes anything is none of a book's (CASH-11A)
                changed(path, ("ALTER TABLE tail RENAME TO made",), (t0_entry._TAIL,), ("INSERT INTO tail SELECT * FROM made ORDER BY rowid",), ("DROP TABLE made",))
            if what.endswith(" renamed"):
                table, column = what.removesuffix(" renamed").split(".")
                changed(path, renamed(table, "x", column))
            assert repr(rows(path)) == repr(was) and accounts.amiss() is None and accounts.wrong is None, (number, what)
            tried.append(what)
    return tried


@JOURNALS
@pytest.mark.parametrize("moment", [0, 2, 3])
def test_no_row_of_either_arm_is_another_without_being_seen(tmp_path, monkeypatch, journal, moment):
    """One timing, asked again and again with one thing altered and put right. Right again, there is a timing."""
    host, path, made, books, tried = machine(), str(tmp_path / "t0.db"), kept_accounts(monkeypatch), [], []
    real = retired.TrialBook.__init__
    monkeypatch.setattr(retired.TrialBook, "__init__", lambda self, where: (books.append(self), real(self, where))[1])
    act = lambda: tried.extend(every_row(books[-1], path, made[0], "speed-b", (ARM["a"], ARM["b"])))
    at_moment(monkeypatch, [host], B, t0_timing, MOMENTS[moment], act)
    found, *_ = timing(tmp_path, host, journal)
    assert (found.valid, found.reason, found.cost_ms, found.taken) == (True, None, (500, 500), (1, 1)) and len(tried) > 75


@pytest.mark.parametrize("journal, moment", [("DELETE", 0), ("WAL", 2)])
def test_no_row_of_either_run_of_the_trial_is_another_without_being_seen(tmp_path, monkeypatch, journal, moment):
    host, paths, made, books, tried = retired.OnLinux(piece=4096), opened(monkeypatch), kept_accounts(monkeypatch), [], []
    real = retired.TrialBook.__init__
    monkeypatch.setattr(retired.TrialBook, "__init__", lambda self, where: (books.append(self), real(self, where))[1])
    act = lambda: tried.extend(every_row(books[0], paths[0], made[0], "run-e", (RUN["t"], RUN["e"])))
    at_moment(monkeypatch, [host], E, cash_trial, MOMENTS[moment], act)
    found, trials, left, _ = trial(tmp_path, host, journal=journal)
    assert (found.valid, found.reason, found.taken) == (True, None, (1, 1)) and len(tried) > 75 and left == (True, 1_858_160)
    assert [row[5:7] for row in trials] == [(4, 40), (180, 1800)]


SOME = ["run.inputs", "run.depends_on", "trial.hands", "trial and run, used less", "tail.ms", "tail.over", "call.line", "call.gone", "once", "begun.children",
        "handover.children", "handover.own", "handover.limit_ms", "highest.own +"]
PLACES = [(arm, what, moment, ("DELETE", "WAL")[(number + moment) % 2]) for arm in "ab" for number, what in enumerate(SOME) if what in ARM[arm]
          for moment in range(5)]


@pytest.mark.parametrize("arm, what, moment, journal", PLACES)
def test_a_book_altered_at_any_moment_gives_no_timing(tmp_path, monkeypatch, arm, what, moment, journal):
    """... and no group goes after it, nothing is charged on it, what makes the groups stays stopped, and so does the book."""
    host, path, was = machine(), str(tmp_path / "t0.db"), []
    at_moment(monkeypatch, [host], B, t0_timing, MOMENTS[moment], lambda: (changed(path, *ARM[arm][what]), was.append(rows(path))))
    found, *_ = timing(tmp_path, host, journal)
    assert (found.cost_ms, found.used_ms) == ((), None)
    refused(found, path, was[0], taken_away(host), [host], [[], [A], [A, B], [A, B], [A, B]][moment])
    book = retired.TrialBook(path)
    assert audit(book, ()).stops != ()
    book.close()


@pytest.mark.parametrize("what, moment, journal", [("handover.children", 3, "DELETE"), ("tail.ms", 4, "WAL"), ("run.inputs", 1, "WAL")])
def test_a_book_altered_at_any_moment_gives_no_report(tmp_path, monkeypatch, what, moment, journal):
    host, paths, was = retired.OnLinux(piece=4096), opened(monkeypatch), []
    side = "e" if what in RUN["e"] and what != "run.inputs" else "t"
    at_moment(monkeypatch, [host], E, cash_trial, MOMENTS[moment], lambda: (changed(paths[0], *RUN[side][what]), was.append(rows(paths[0]))))
    found, *_ = trial(tmp_path, host, journal=journal)
    assert found.report is None
    refused(found, paths[0], was[0], taken_away(host), [host], [[], [T], [T, E], [T, E], [T, E]][moment])


# ------------------------------------------------------------------------------------------------ between the two runs

WAITING = {what: statements for what, statements in alterations("speed-a", "speed:t0-a", True).items() if not what.startswith("begun")}
SPENT = {"call.line": 125, "call.line unreadable": 125, "call.line renamed": 125}  # (these: it is charged by what is right, once)


@pytest.mark.parametrize("what, journal, when", [(what, ("DELETE", "WAL")[(number + late) % 2], late) for number, what in enumerate(WAITING) for late in (0, 1)
                                                 if not (late and what.startswith(("highest", "handover.limit_ms")))])
def test_arm_b_is_not_begun_from_an_account_of_arm_a_s_that_is_another(tmp_path, monkeypatch, what, journal, when):
    """Altered once arm a is charged, or (`when` 1) as arm b's entry is called, after this entry's own look. (Not then: the
    highest reading, which that entry raises itself and holds its meter to what it has seen of it; and arm a's limit in the
    row that entry takes away, by which it decides nothing.)"""
    host, path, was = machine(), str(tmp_path / "t0.db"), []

    def act():
        if not was:
            changed(path, *WAITING[what])
            was.append(rows(path))

    owner, name = ((t0_timing, "charge_after"), (t0_timing, "pair_mark"))[when]
    real = getattr(owner, name)
    monkeypatch.setattr(owner, name, lambda *given, **more: (real(*given, **more), act())[0])
    looked_at_anyway(monkeypatch)
    found, *_ = timing(tmp_path, host, journal)
    assert (found.valid, found.cost_ms, found.taken) == (False, (), ()) and found.reason.startswith(("a:", "b:") if when else "a:"), found.reason
    assert (host.ops.holds() is False or what in ("anomaly", "unconfirmed")) and host.sim.count("mkdir") == 1 and taken_away(host) == [] and rows(path).get("begun", []) == []
    now = rows(path)
    assert [now[name] for name in ("run", "trial", "handover", "call")] == [was[0][name] for name in ("run", "trial", "handover", "call")]
    assert [row[:3] for row in now["tail"]] == [row[:3] for row in was[0]["tail"]] and len(now["unconfirmed"]) >= 1  # stopped


@JOURNALS
@pytest.mark.parametrize("what", ["handover.own unreadable", "handover.children renamed"])
def test_what_was_used_is_not_lost_when_arm_a_s_account_cannot_be_handed_on(tmp_path, monkeypatch, journal, what):
    """Altered between the look before arm b and the mark that hands arm a's account to it, with 125 ms used by then."""
    host, path, real = machine(), str(tmp_path / "t0.db"), t0_timing.pair_mark
    monkeypatch.setattr(t0_timing, "pair_mark", lambda *given: (changed(path, *WAITING[what]), more_time(host, 125_000), real(*given))[-1])
    found, *_ = timing(tmp_path, host, journal)
    assert (found.valid, found.cost_ms, found.reason) == (False, (), "a:line_lost") and host.ops.holds() is False and host.sim.count("mkdir") == 1  # (not to be read)
    mark, = rows(path)["unconfirmed"]
    assert json.loads(mark[-1]) == ["account_differs", "speed-a", 0, 1.0, 0.5, [1.0, 0.625]] and [row[2] for row in rows(path)["tail"]] == [0]


@JOURNALS
@pytest.mark.parametrize("what", ["tail.ms", "handover.children", "handover.gone", "run.inputs", "trial.budget_cpu_seconds", "tail.ms unreadable", "tail.over unreadable",
                                  "run.task unreadable", "run.ended unreadable", "trial.code unreadable", "tail.ms renamed", "handover.children renamed", *SPENT])
def test_arm_a_is_not_charged_from_an_account_that_is_another_as_it_is_closed(tmp_path, monkeypatch, journal, what):
    """Altered between its settling and the charge of what its evidence cost, 125 ms: before anybody has looked again."""
    host, path, was, real = machine(), str(tmp_path / "t0.db"), [], t0_timing.charge_after

    def charge_after(*given, **more):
        if not was:
            changed(path, *WAITING[what])
            was.append(rows(path))
            more_time(host, 125_000)
        return real(*given, **more)

    monkeypatch.setattr(t0_timing, "charge_after", charge_after)
    looked_at_anyway(monkeypatch)
    found, *_ = timing(tmp_path, host, journal)
    now, own = rows(path), what in SPENT
    assert (found.valid, found.cost_ms, found.reason) == (False, (), "a:line_lost" if own or " " in what else "a:account_differs") and host.sim.count("mkdir") == 1
    assert (now["tail"], now["handover"]) == (was[0]["tail"], was[0]["handover"]) or own and [row[2] for row in now["tail"]] == [125]
    assert len(now["run"]) == 1 and now["unconfirmed"] != [] and host.ops.holds() is False
    assert json.loads(now["unconfirmed"][0][-1]) == ["account_differs", "speed-a", *((125, 1.0, 0.625, None) if own else (0, 1.0, 0.5, [1.0, 0.625]))]


@pytest.mark.parametrize("what, when", [("tail.ms", 0), ("handover.children", 1), ("handover.limit_ms", 0), ("highest.own +", 0), ("tail.ms unreadable", 0),
                                        ("handover.children renamed", 1), ("run.ended unreadable", 1)])
def test_the_evaluation_is_not_begun_from_an_account_of_the_training_s_that_is_another(tmp_path, monkeypatch, what, when):
    host, paths, was = retired.OnLinux(piece=4096), opened(monkeypatch), []

    def act():
        if not was:
            changed(paths[0], *alterations("run-t", "cash:a", True)[what])
            was.append(rows(paths[0]))

    if when:
        real = t0_entry.Accounts.entered
        monkeypatch.setattr(t0_entry.Accounts, "entered", lambda self: (real(self), act() if self._runs else None)[0])
    else:
        real = cash_trial.charge_after
        monkeypatch.setattr(cash_trial, "charge_after", lambda *given, **more: (real(*given, **more), act())[0])
    found, trials, *_ = trial(tmp_path, host)
    assert (found.valid, found.report) == (False, None) and host.ops.holds() is False
    # (what cannot be read may be met by the entry's own reading of the book before this one)
    assert found.reason in (("training:line_lost", "evaluation:halted") if "unread" in what or "renamed" in what
                            # (the mark the book is held open by names the reading the training left: it is no longer that one's)
                            # (a limit that is none is told by the book's own rows, to whoever asks before the account does: CASH-11A)
                            else ("evaluation:halted",) if what == "handover.limit_ms" else ("evaluation:settle_unconfirmed",) if when else ("training:account_differs",))
    assert [row[5:7] for row in trials] == [(4, 40)] and host.sim.count("mkdir") == 1 and taken_away(host) == []
    now = rows(paths[0])
    assert (now["tail"], now["handover"], len(now["run"])) == (was[0]["tail"], was[0]["handover"], 1) and now["unconfirmed"] != []


# ------------------------------------------------------------------------------------------------ what it does itself


def more_time(host, us):
    """What this process's other children used by now: the meter shows it, and no group."""
    host.sim.gone[f"/elsewhere-{len(host.sim.gone)}"] = us


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
def test_what_is_charged_as_it_should_be_is_counted_once_and_is_no_change_from_outside(tmp_path, monkeypatch, journal, chunk):
    """125 ms as arm a is closed, 250 between the arms, 500 while the groups are taken away: arm a's, arm b's, arm b's."""
    host, path = machine(), str(tmp_path / "t0.db")
    evidence, mark, retire = t0_timing._reads_again, t0_timing.pair_mark, copy_evidence.Beside.retire
    first = []
    monkeypatch.setattr(t0_timing, "_reads_again", lambda *given: (None if first else (first.append(None), more_time(host, 125_000)), evidence(*given))[1])
    monkeypatch.setattr(t0_timing, "pair_mark", lambda *given: (more_time(host, 250_000), mark(*given))[1])
    monkeypatch.setattr(copy_evidence.Beside, "retire", lambda *given: (more_time(host, 500_000), retire(*given))[1])
    found, *_ = timing(tmp_path, host, journal, chunk)
    assert (found.valid, found.reason, found.cost_ms, found.used_ms, found.taken) == (True, None, (625, 1250), 1875, (2 // chunk,) * 2)
    now = rows(path)
    assert [row[1:] for row in now["tail"]] == [("speed-a", 125, 0, 0), ("speed-b", now["tail"][1][2], 0, 2)] and sum(row[-1] for row in now["trial"]) + sum(
        row[2] for row in now["tail"]) == 1875 and [row[3] for row in now["handover"]] == [1.875]
    assert [(one.outcome.cpu_ms + one.outside_ms, one.kind_left_ms) for one in found.records] == [(625, 7_200_000 - 625), (1250, 7_200_000 - 1875)]
    book = retired.TrialBook(path)
    assert (audit(book, ()).stops, audit(book, ()).used_ms["speed"], audit(book, ()).left_ms["speed"]) == ((), 1875, 7_200_000 - 1875)
    book.close()


@JOURNALS
@pytest.mark.parametrize("arm, charged", [("a", 125), ("b", 0)])
def test_time_used_beside_an_account_that_is_another_is_charged_only_to_a_run_whose_own_stands(tmp_path, monkeypatch, journal, arm, charged):
    host, path = machine(), str(tmp_path / "t0.db")
    before = lambda: (changed(path, *ARM[arm]["run.inputs"]), more_time(host, 125_000))
    at_moment(monkeypatch, [host], B, t0_timing, MOMENTS[0], before)
    found, *_ = timing(tmp_path, host, journal)
    assert (found.valid, found.cost_ms, found.reason) == (False, (), f"{arm}:group_kept:account_differs") and taken_away(host) == []
    now = rows(path)
    assert [row[2] for row in now["tail"]] == [0, charged] and [row[-1] for row in now["trial"]] == [500, 500]
    mark, = now["unconfirmed"]  # (what it cost is there for a person, whichever it was)
    assert json.loads(mark[-1]) == ["account_differs", "speed-b", charged, 1.0, 1.0 + charged / 1000, None if charged else [1.0, 1.125]]


UNREAD = ["tail.ms unreadable", "tail.over unreadable", "run.task unreadable", "run.ended unreadable", "trial.code unreadable", "call.line unreadable",
          "handover.children renamed", "tail.ms renamed", "call.line renamed"]
WAITS = {"b": ARM["b"], "e": RUN["e"], "a": {**ARM["b"], **ARM["a"]}, "t": {**RUN["e"], **RUN["t"]}}  # (a column has one name for both sides)


def charged_all_the_same(side, what):
    """Whether the run charged last has its own rows as they were."""
    return what.startswith("call") or side in "at" and not what.endswith("renamed")


def known(path, run, ms, left, run_was, books):
    """500 ms were used beside that account: they are charged to `run`, once, or all that is known of them is in the mark."""
    now, (own, kids) = rows(path), left
    tail, = (row[2] for row in now["tail"] if row[1] == run)
    mark, = now["unconfirmed"]
    assert json.loads(mark[-1]) == ["account_differs", run, *((ms, own, kids + ms / 1000, None) if books else (0, own, kids, [own, kids + ms / 1000]))]
    assert tail == (ms if books else run_was)
    return True


@JOURNALS
@pytest.mark.parametrize("moment", range(4))
@pytest.mark.parametrize("arm, what", [(arm, what) for arm in "ab" for what in UNREAD if arm == "b" or not what.endswith("renamed")])
def test_what_was_used_is_not_lost_on_a_book_of_which_a_row_cannot_be_read(tmp_path, monkeypatch, journal, moment, arm, what):
    """Review of ce6713f, once more: no value of a kind that is known, no column of that name. It is an account that is
    another like any, and what is right beside it is charged. Read again, the book is stopped all the same."""
    host, path, was = machine(), str(tmp_path / "t0.db"), []

    def act():
        was.append(rows(path))
        changed(path, *WAITS[arm][what])
        was.append(rows(path))
        more_time(host, 500_000)

    at_moment(monkeypatch, [host], B, t0_timing, MOMENTS[moment], act)
    looked_at_anyway(monkeypatch)
    found, *_ = timing(tmp_path, host, journal)
    assert (found.valid, found.cost_ms, found.taken) == (False, (), ()) and host.ops.holds() is False and taken_away(host) == [[], [A], [A, B], [A, B]][moment]
    books = charged_all_the_same(arm, what)
    assert known(path, "speed-b", 500, (1.0, 1.0), was[1]["tail"][1][2], books)
    if not books:
        assert {**rows(path), "unconfirmed": 0} == {**was[1], "unconfirmed": 0}  # as it was found
    if what.endswith("renamed"):
        table, column = what.removesuffix(" renamed").split(".")
        changed(path, renamed(table, "x", column))
    else:  # by hand, that one value
        table, column = what.removesuffix(" unreadable").split(".")
        kept = {row[1]: row for row in was[0][table]}
        place = [row[1] for row in asked(path, f"PRAGMA table_info({table})")].index(column) + 1
        name = f"speed:t0-{arm}" if table == "trial" else f"speed-{arm}"
        changed(path, (f"UPDATE {table} SET {column} = ? WHERE {'trial_id' if table == 'trial' else 'run_id'} = ?", kept[name][place], name))
    book = retired.TrialBook(path)
    assert audit(book, ()).stops == (("settle_unconfirmed", ""),) and audit(book, ()).used_ms["speed"] == (1500 if books else 1000)
    book.close()
    if moment >= 2:  # (before that a group stands, and that lets nobody begin either)
        nothing_on_the_same_operations(tmp_path, host, trials=False)


@pytest.mark.parametrize("moment, side, what, journal", [
    (3, side, what, ("DELETE", "WAL")[(number + (side == "e")) % 2]) for side in "te" for number, what in enumerate(UNREAD) if side == "e" or not what.endswith("renamed")]
    + [(3, side, "tail.ms unreadable", journal) for side, journal in (("t", "WAL"), ("e", "DELETE"))]
    + [(moment, side, "tail.ms unreadable", ("DELETE", "WAL")[(moment + (side == "e")) % 2]) for moment in range(3) for side in "te"])
def test_what_the_trial_used_is_not_lost_on_a_book_of_which_a_row_cannot_be_read(tmp_path, monkeypatch, moment, side, what, journal):
    host, paths, was = retired.OnLinux(piece=4096), opened(monkeypatch), []

    def act():
        changed(paths[0], *WAITS[side][what])
        was.append(rows(paths[0]))
        more_time(host, 500_000)

    at_moment(monkeypatch, [host], E, cash_trial, MOMENTS[moment], act)
    looked_at_anyway(monkeypatch)
    found, *_ = trial(tmp_path, host, journal=journal)
    assert (found.valid, found.report, found.taken) == (False, None, ()) and host.ops.holds() is False and taken_away(host) == [[], [T], [T, E], [T, E]][moment]
    left = next(row[2:4] for row in was[0]["handover"])
    assert known(paths[0], "run-e", 500, left, was[0]["tail"][1][2], charged_all_the_same(side, what))


# ------------------------------------------------------------------------------------------------ a run of some day before


def a_run_before(tmp_path, host, journal):
    """The book as another day's timing run left it, on the same meter: speed-0 waits, and what it cost was 250 ms."""
    path = str(tmp_path / "t0.db")
    changed(path, (f"PRAGMA journal_mode = {journal}",))
    record, *_ = taken_over(path, SimpleNamespace(own=0.5, kids=0.0, late=0.0), who=("speed", "speed-0", "early", False))
    assert record.outcome.status == "completed" and record.halted is False
    more_time(host, 250_000)
    return path, record.outcome.cpu_ms + record.outside_ms


EARLIER = {"more": "UPDATE tail SET ms = ms + 1000 WHERE run_id = 'speed-0'", "unreadable": "UPDATE tail SET ms = CAST(x'ff' AS TEXT) WHERE run_id = 'speed-0'"}


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
@pytest.mark.parametrize("moment, what", [(0, None), *((moment, what) for moment in range(5) for what in EARLIER)])
def test_what_the_kind_had_used_before_is_what_it_had_used(tmp_path, monkeypatch, journal, moment, what):
    """A run of the same kind that arm a took over: of its rows nothing is kept, and what its kind had used by it is. With
    500 ms used meanwhile: arm b's own rows are right, so they are its, once."""
    host = machine()
    path, before = a_run_before(tmp_path, host, journal)
    at_moment(monkeypatch, [host], B, t0_timing, MOMENTS[moment], lambda: (what and changed(path, (EARLIER[what],)), moment < 4 and more_time(host, 500_000)))
    found, *_ = timing(tmp_path, host, journal)
    now = {row[1]: row[2] for row in rows(path)["tail"]}
    spent = 500 if moment < 4 else 0
    assert now["speed-b"] == spent and len(now) == 3
    if what is None:
        assert (found.valid, found.reason, found.taken) == (True, None, (1, 1)) and found.cost_ms[1] == 1000 and host.ops.holds() is not False
        assert [one.kind_left_ms for one in found.records][1] == 7_200_000 - before - found.used_ms
        return
    assert (found.valid, found.cost_ms, found.taken) == (False, (), ()) and host.ops.holds() is False and taken_away(host) == [[], [A], [A, B], [A, B], [A, B]][moment]
    mark, = rows(path)["unconfirmed"]
    assert json.loads(mark[-1])[:3] == ["account_differs", "speed-b", spent]


def test_the_trial_s_records_say_what_the_book_has_when_time_was_used_on_the_way(tmp_path, monkeypatch):
    """125 ms before the evaluation, 500 while the groups are taken away: each record is the account's, figure for figure."""
    host, paths, made = retired.OnLinux(piece=4096), opened(monkeypatch), kept_accounts(monkeypatch)
    last, retire, first = t0_entry.Accounts.last, copy_evidence.Beside.retire, []
    monkeypatch.setattr(t0_entry.Accounts, "last", lambda self: (None if first else (first.append(None), more_time(host, 125_000)), last(self))[1])
    monkeypatch.setattr(copy_evidence.Beside, "retire", lambda *given: (more_time(host, 500_000), retire(*given))[1])
    found, *_ = trial(tmp_path, host)
    assert (found.valid, found.reason, found.pending_ms) == (True, None, 500)
    for number, record in enumerate((found.training, found.evaluation)):
        assert record == made[0].brought(number, record)
    now = rows(paths[0])
    assert [row[2:4] for row in now["tail"]] == [(one.outside_ms, int(one.over)) for one in (found.training, found.evaluation)]


def test_a_stand_in_s_book_too_is_what_the_timing_says_or_there_is_none(tmp_path, monkeypatch):
    monkeypatch.setattr(retired.table_handover, "GROUP_ROOT", retired.joint.OLD_ROOT)
    path = str(tmp_path / "t0.db")
    at_moment(monkeypatch, [], None, t0_timing, MOMENTS[4], lambda: changed(path, *ARM["a"]["tail.ms"]))
    found, *_ = retired.timed(tmp_path, "WAL", 2)
    assert (found.valid, found.cost_ms, found.taken, found.reason) == (False, (), (), "a:account_differs")


@pytest.mark.parametrize("moment", [0, 2, 3, 4])
def test_another_process_that_takes_arm_b_s_run_over_meanwhile_leaves_no_timing(tmp_path, monkeypatch, moment):
    """By the rules, by a meter that shows as much, and all the same not this entry's doing: nothing is charged to arm b."""
    host, path, came = machine(), str(tmp_path / "t0.db"), []
    clock = SimpleNamespace(own=1.0, kids=1.0, late=1000.0)
    at_moment(monkeypatch, [host], B, t0_timing, MOMENTS[moment], lambda: came.append((taken_over(path, clock)[0].outcome.status, rows(path))))
    found, *_ = timing(tmp_path, host)
    (status, was), = came
    assert status == "completed" and (found.valid, found.cost_ms, found.taken) == (False, (), ()) and found.reason.startswith(("a:", "b:"))
    now = rows(path)
    assert (now["tail"], now["handover"], now["run"]) == (was["tail"], was["handover"], was["run"]) and taken_away(host) == ([A, B] if moment else [])


# ------------------------------------------------------------------------------------------------ afterwards

LAST = {"one side, then the other": lambda path: [(BAD, "speed-b"), (SWAP, "speed-b"), (SWAP, "speed-a")],
        "a line of a side that was read": lambda path: [None, ("DELETE FROM call WHERE run_id = 'speed-a'",)],
        "a line of the other": lambda path: [("DELETE FROM call WHERE run_id = 'speed-b'",)],
        "one call of a side, then the other": lambda path: [
            ("UPDATE call SET line = line || ' ' WHERE run_id = 'speed-a' AND chunk = 2",),
            ("UPDATE call SET line = CASE chunk WHEN 1 THEN line || ' ' ELSE rtrim(line) END WHERE run_id = 'speed-a'",)]}


@JOURNALS
@pytest.mark.parametrize("what", LAST)
def test_what_is_found_wrong_when_the_groups_are_gone_is_not_run_charged_or_taken_away_again(tmp_path, monkeypatch, journal, what):
    """Two calls a side: whatever is right by the time it is read, one state of the book is asked for all of it. Under the
    same names or others nothing begins on that book again."""
    host, path = machine(), str(tmp_path / "t0.db")
    acts = [(lambda one=one: changed(path, one)) if one else lambda: None for one in LAST[what](path)]
    with monkeypatch.context() as patch:
        in_the_last_look(patch, [host], B[:-1] + "2", acts)
        found, trials, files, *_ = timing(tmp_path, host, journal, 1)
    groups = [ROOT + f"/speed-{arm}-{number}" for arm in "ab" for number in (1, 2)]
    assert (found.valid, found.cost_ms, found.taken) == (False, (), ()) and found.reason in ("a:line_lost", "b:line_lost")
    assert taken_away(host) == groups and host.ops.holds() is False
    now = rows(path)
    assert [row[5:7] for row in trials] == [(2, 500)] * 2 and [row[2] for row in now["tail"]] == [0, 0] and retired.written(files) == [(2, 26)] * 2
    nothing_more(tmp_path, path, host.sim, HALTED, journal)
