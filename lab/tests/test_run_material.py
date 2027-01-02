"""CASH-10D: what is gathered for the two undertakings, on made-up runs, a made-up host and temporary books.

Issue #1, plan 8214497449 (10D). Nothing is started, booked or taken away by what is tested here. The files, inputs and
hosts here are stand-ins; the real manifest, and what both entries make of the same, are in
`test_frozen_material_store`, which needs the joint copy.
"""

import functools
import hashlib
import itertools
import json
import os
import random
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from training import (
    book_judgment,
    cash_trial,
    copy_evidence,
    evaluation_report,
    evaluation_run,
    run_material,
    t0_entry,
    trial_guard,
)
from training.cgroup_system import CgroupSystem
from training.group_supervisor import GroupSupervisor
from training.ledger_audit import ON_RECORD, Earlier
from training.run_material import HEADINGS, UNDERTAKINGS, Material, Planned, material
from training.trial_guard import Budget, Supervised, TrialBook, call_lines

from . import test_cash_trial
from .test_cgroup_system import ROOT, Host
from .test_joint_prestart import pair
from .test_prestart_check import DEP, SHA
from .test_trial_guard import ROLES, HandsOut, go

A_FILE, B_FILE, OF_A = "training/a.py", "training/b.py", hashlib.sha256(b"A = 1\n").hexdigest()


def said(**change):
    """A judgment as `version_manifest.judged` gives it, of a process that loaded the one file."""
    return SimpleNamespace(**{"clear": True, "project": False, "amiss": (), "loaded": (("training.a", A_FILE, OF_A),), **change})


CLEAR = said()
WATCHER = ("training.version_manifest", "training/version_manifest.py", "2" * 64)


class Able(Host):
    """A made-up host whose groups can be taken away - none is, here."""

    def __init__(self, frozen=None, left=0):
        super().__init__()
        self.word, self.owed = frozen, left

    def retire(self, *_):
        raise AssertionError("nothing is taken away by looking")

    def frozen(self):
        return self.word

    def left(self):
        return self.owed

    def turned(self):
        return 0


class Made:
    """Both undertakings on one book, with all that is asked for; each test takes one thing away."""

    def __init__(self, tmp_path, simulated=True):
        self.path = str(tmp_path / "t0.db")
        TrialBook(self.path).close()
        (tmp_path / "copy" / "training").mkdir(parents=True)
        self.file = tmp_path / "copy" / A_FILE
        self.file.write_text("A = 1\n")
        held = ((SHA, ((A_FILE, OF_A),)), (DEP, ((B_FILE, "0" * 64),)))
        seen = copy_evidence.Seen(True, True, True, True, True, simulated=simulated)
        self.source = copy_evidence.Source(copy_evidence.Expected(held, ((A_FILE,), (A_FILE,)), simulated), copy_evidence.Copy(str(tmp_path / "copy"), simulated), seen)
        self.history, self.judgment, self.made_up, self.hosts = (), CLEAR, simulated, []
        self.timing = self.planned("speed", ("speed-a", "speed-b"))
        self.trial = self.planned("cash", ("run-t", "run-e"))

    def planned(self, kind, runs):
        stages, given = [], []
        for run, stage in zip(runs, pair(self.path, kind=kind)[0], strict=True):
            plan, host = replace(stage.plan, run_id=run), Able()
            self.hosts.append(host)
            watcher = GroupSupervisor(CgroupSystem(host, root=ROOT, run_id=run, enabled=True), plan.task, plan.version, run)
            stages.append(replace(stage, plan=plan, listed=replace(stage.listed, run_id=run), supervisor=watcher))
            given.append(plan.inputs)
        return Planned(tuple(stages), tuple(given))

    def asked(self):
        """What is found - with the book, its folder, the files and the hosts as they were."""
        was = self.all_of_it()
        found = material(self.timing, self.trial, self.history, self.source, self.judgment, self.made_up)
        assert self.all_of_it() == was and type(found) is Material and (found.registered, found.permits) == (0, 0)
        assert {(one[0], one[1]) for one in found.lines} == {(which, heading) for which in UNDERTAKINGS for heading in HEADINGS}  # none left out
        assert found.gaps == tuple(one for one in found.lines if one[3] != "held") and not (found.complete and found.gaps)
        return found

    def all_of_it(self):
        there = {}
        for folder, _, names in os.walk(os.path.dirname(self.path)):
            for name in names:
                place = os.path.join(folder, name)
                with open(place, "rb") as file:
                    there[place] = os.stat(place).st_mtime_ns, file.read()
        return there, [(dict(host.used), dict(host.members), [call for call in host.calls if call[0] != "read"]) for host in self.hosts]

    def needing(self, *paths):
        self.source = replace(self.source, expected=replace(self.source.expected, needed=(paths, paths)))

    def booked(self, *lines, runs=()):
        book = TrialBook(self.path)
        try:
            book._db.execute(t0_entry._RUN)
            book._db.execute(trial_guard._CALLS)
            for run in runs:
                book._db.execute("INSERT INTO run VALUES (?, 't', ?, 'speed', 0, '[]', '[]', ?, 'ended', ?)", (run[0], SHA, f"speed:{run[0]}", json.dumps(run[1])))
            for run, number, line in lines:
                book._db.execute("INSERT INTO call VALUES (?, ?, 'x', ?)", (run, number, line))
        finally:
            book.close()


@pytest.fixture
def made(tmp_path, monkeypatch):
    monkeypatch.setattr(copy_evidence, "named", lambda given: given)  # the names of what is given are handed in as they are
    return Made(tmp_path)


def test_with_everything_there_every_line_is_held_and_it_is_still_no_leave(made):
    found = made.asked()
    assert (found.complete, found.project, found.gaps) == (True, False, ()) and {one[5] for one in found.lines} == {"simulated"}


def another(which, **change):
    """One thing of an undertaking's second run is another, in its plan and in its list."""
    def act(made):
        planned = getattr(made, which)
        stage = planned.stages[1]
        setattr(made, which, replace(planned, stages=(planned.stages[0], replace(stage, plan=replace(stage.plan, **change)))))
    return act


def put(name, value):
    return lambda made: setattr(made, name, value)


def source(**change):
    return lambda made: setattr(made, "source", replace(made.source, **change))


def without(place):
    return lambda made: source(host=replace(made.source.host, **{place: None}))(made)


def maker(which, host):
    """What makes the groups of an undertaking's second run is another."""
    def act(made):
        made.__dict__[which].stages[1].supervisor.system._host = host() if host is not None else None
    return act


def crossed(made):
    made.trial = made.planned("cash", ("speed-a", "run-e"))


def text(**change):
    """What the book has of one call: `call_record.CallRecord.text`."""
    return json.dumps({"task": "t", "version": SHA, "run_id": "old", "chunk": 1, "group": f"{ROOT}/old-1", "ended": "returned", "exit": "waited",
                       "cpu_us": 5, "overlap_us": 0, "wall_us": 7, **change}, sort_keys=True, separators=(",", ":"))


def a_line(there=(), group=f"{ROOT}/old-1", **change):
    """The line of run `old`'s first call; its own group stands with the makers in `there`, whatever the line names."""
    def act(made):
        made.booked(("old", 1, text(group=group, **change)))
        for number in there:
            made.hosts[number].used[f"{ROOT}/old-1"], made.hosts[number].members[f"{ROOT}/old-1"] = 5, 0
    return act


def with_line(act):
    """A call that is booked, and `act` as well."""
    def both(made):
        a_line()(made)
        act(made)
    return both


def no_makers(made):
    for stage in (*made.timing.stages, *made.trial.stages):
        stage.supervisor.system._host = None


class Mute(Able):
    """Cannot say whether a group is there."""

    def exists(self, path):
        if path.endswith("/old-1"):
            raise OSError
        return super().exists(path)


class Done(Host):
    """Says of itself that nothing more may be done with it, and keeps no word of a freeze."""

    def retire(self, *_):
        raise AssertionError("nothing is taken away by looking")

    def holds(self):
        return False


def tables(*makes):
    """A book whose tables are of another shape."""
    def act(made):
        book = TrialBook(made.path)
        try:
            for sql in makes:
                book._db.execute(sql)
        finally:
            book.close()
    return act


def swapped(made):
    made.timing, made.trial = made.trial, made.timing


def timing_twice(made):
    made.trial = made.planned("speed", ("run-t", "run-e"))
    made.trial = replace(made.trial, stages=tuple(replace(stage, name=f"other-{number}") for number, stage in enumerate(made.trial.stages)))


def broken_off():
    yield Earlier("speed", "earlier", SHA, "speed-b", 5, False, source="a fixture")
    raise OSError


def history(make):
    return lambda made: setattr(made, "history", make())


NOT_CLEAR = SimpleNamespace(clear=False, project=False, amiss=(("loaded", A_FILE, "not_as_listed"), ("needed", "training/b.py", "not_loaded")), loaded=())
UNLISTED = said(loaded=(("training.a", A_FILE, "1" * 64), ("training.x", "training/x.py", "1" * 64)))
MISSING = {
    "no judgment": (put("judgment", None), "timing", "version", "loaded", "not_judged"),
    "a file loaded that is another": (put("judgment", NOT_CLEAR), "trial", "version", f"loaded:{A_FILE}", "not_as_listed"),
    "a file needed and not loaded": (put("judgment", NOT_CLEAR), "trial", "dependencies", "needed:training/b.py", "not_loaded"),
    "a file of the version changed since": (put("judgment", said(clear=False, amiss=(("disk", A_FILE, "changed_since_load"),))), "trial", "version", f"disk:{A_FILE}",
                                           "changed_since_load"),
    "a judgment that is not clear": (put("judgment", said(clear=False)), "timing", "version", "loaded", "not_clear"),
    "a judgment clear by another word": (put("judgment", said(clear=1)), "timing", "version", "loaded", "not_clear"),
    "a judgment clear with something amiss": (put("judgment", said(amiss=(("loaded", "x", "not_listed"),))), "timing", "version", "loaded:x", "not_listed"),
    "a judgment of nothing loaded": (put("judgment", said(loaded=())), "timing", "version", "loaded", "nothing_loaded"),
    "a judgment of the watcher alone": (put("judgment", said(loaded=(WATCHER,))), "trial", "version", "loaded", "nothing_loaded"),
    "a judgment of another file": (put("judgment", UNLISTED), "trial", "version", f"loaded:{A_FILE}", "file_differs"),
    "a judgment of a file of nobody's": (put("judgment", UNLISTED), "timing", "dependencies", "loaded:training/x.py", "file_of_no_commit"),
    "a judgment of a load that has no file": (put("judgment", said(loaded=(("training.x", None, None),))), "timing", "dependencies", "loaded:None", "file_of_no_commit"),
    "lists that are none": (lambda made: source(expected=replace(made.source.expected, held=(1,)))(made), "timing", "dependencies", "list", "bad_list"),
    "a judgment that is none": (put("judgment", "x"), "timing", "version", "loaded", "bad_input"),
    "other dependencies": (another("trial", depends_on=(DEP, "e" * 40)), "timing", "version", "between:version", "another_version"),
    "another version": (another("trial", version="e" * 40), "timing", "version", "between:version", "another_version"),
    "the file gone": (lambda made: made.file.unlink(), "timing", "version", f"0:read:{A_FILE}", "not_there"),
    "the file needed and gone": (lambda made: made.file.unlink(), "trial", "version", f"1:needed:{A_FILE}", "not_loaded"),
    "a file of another commit gone": (lambda made: made.needing(A_FILE, B_FILE), "timing", "dependencies", f"0:read:{B_FILE}", "not_there"),
    "the file another": (lambda made: made.file.write_text("A = 2\n"), "trial", "version", f"0:{A_FILE}", "file_differs"),
    "other inputs": (another("timing", inputs=("other",)), "timing", "inputs", "1:other", "not_shown"),
    "a name of both": (crossed, "timing", "run_ids", "between:names", "names_cross"),
    "a trial's name of both": (lambda made: setattr(made, "trial", made.planned("speed", ("run-t", "run-e"))), "timing", "run_ids", "between:names", "names_cross"),
    "the two swapped": (swapped, "timing", "run_ids", "0:undertaking", "another_undertaking"),
    "the two swapped, the other": (swapped, "trial", "run_ids", "1:undertaking", "another_undertaking"),
    "a timing twice and no trial": (timing_twice, "trial", "run_ids", "0:undertaking", "another_undertaking"),
    "a trial that is no plan": (put("trial", 1), "timing", "run_ids", "between:names", "not_shown"),
    "a trial of one run": (lambda made: setattr(made, "trial", replace(made.trial, stages=made.trial.stages[:1])), "timing", "run_ids", "between:names", "not_shown"),
    "another book": (another("trial", book_path="/nowhere/other.db"), "timing", "run_ids", "between:book", "another_book"),
    "no trial planned": (put("trial", None), "timing", "run_ids", "between:names", "not_shown"),
    "no balance": (put("history", ON_RECORD), "timing", "history", "0:speed:balance", "not_known:used_at_least:64820ms"),
    "a record of nowhere": (put("history", (Earlier("cash", "earlier", SHA, "old", 5, True),)), "trial", "history", "record:old", "cash:all:5ms:no_source"),
    "records that break off": (put("history", None), "trial", "history", "0:records", "bad_history"),
    "records that break off later": (history(broken_off), "timing", "history", "records", "not_read_to_the_end"),
    "the use read before that": (history(broken_off), "timing", "history", "0:speed:balance", "not_known:used_at_least:5ms"),
    "the name read before that": (history(broken_off), "timing", "run_ids", "1:run_id", "run_on_record"),
    "records that can be read once": (history(lambda: iter((Earlier("cash", "earlier", SHA, "run-e", 5, True, source="a fixture"),))), "trial", "run_ids", "1:run_id",
                                      "run_on_record"),
    "the network not looked at": (without("no_network"), "trial", "isolation", "no_network", "not_known"),
    "no maker": (maker("timing", None), "timing", "taking_away", "1:maker", "no_maker"),
    "a maker that takes none away": (maker("trial", Host), "trial", "taking_away", "1:maker", "cannot_retire"),
    "a maker that is frozen": (maker("trial", lambda: Able("exit_evidence_missing")), "trial", "taking_away", "1:maker", "host_frozen:exit_evidence_missing"),
    "a maker that may do nothing more": (maker("trial", Done), "trial", "taking_away", "1:maker", "stopped"),
    "a group that stands": (a_line(there=range(4)), "timing", "taking_away", "call:old:1", "group_stands"),
    "a group only the second maker sees": (a_line(there=(1,)), "timing", "taking_away", "call:old:1", "group_stands"),
    "a group nobody can look for": (with_line(no_makers), "timing", "taking_away", "call:old:1", "not_known"),
    "a group one maker cannot look for": (with_line(maker("trial", Mute)), "trial", "taking_away", "call:old:1", "not_known"),
    "a group made elsewhere": (a_line(group="/elsewhere/old-1"), "trial", "taking_away", "call:old:1", "not_known"),
    "an exit not known": (a_line(exit="not_exited", cpu_us=None), "trial", "taking_away", "call:old:1:exit", "exit_not_exited"),
    "an exit of no such word": (a_line(exit=["gone"]), "trial", "taking_away", "call:old:1:exit", "exit_unknown"),
    "a call without a group": (a_line(exit="no_group", group=None), "trial", "taking_away", "call:old:1:exit", "exit_no_group"),
    "a group nothing is known of": (a_line(exit="no_group", group=None), "trial", "taking_away", "call:old:1", "not_known"),
    "an end not known": (a_line(ended="unknown", cpu_us=None, overlap_us=None, wall_us=None), "timing", "taking_away", "call:old:1:use", "end_unknown"),
    "a use not known": (a_line(cpu_us=None), "timing", "taking_away", "call:old:1:use", "usage_unknown"),
    "a time not known": (a_line(wall_us=1.0), "timing", "taking_away", "call:old:1:use", "usage_unknown"),
    "more shared than used": (a_line(overlap_us=6), "trial", "taking_away", "call:old:1:use", "overlap_unknown"),
    "another number's group": (a_line(group=f"{ROOT}/old-9", there=range(4)), "timing", "taking_away", "call:old:1", "not_its_group"),
    "another run's group": (a_line(group=f"{ROOT}/zzz-1"), "trial", "taking_away", "call:old:1", "not_its_group"),
    "another call's whole line": (a_line(chunk=9, group=f"{ROOT}/old-9"), "trial", "taking_away", "call:old:1", "not_its_group"),
    "another run's whole line": (a_line(run_id="zzz", group=f"{ROOT}/zzz-1"), "trial", "taking_away", "call:old:1", "not_its_group"),
    "another number, this one's group": (a_line(chunk=9), "timing", "taking_away", "call:old:1", "not_its_group"),
    "another run's line of no group": (a_line(run_id="zzz", exit="no_group", group=None), "timing", "taking_away", "call:old:1", "not_its_group"),
    "a number that is none": (a_line(chunk=True), "trial", "taking_away", "call:old:1", "bad_chunk"),
    "a line of no version": (a_line(version="main"), "trial", "taking_away", "call:old:1", "unlabelled"),
    "a line that is none": (lambda made: made.booked(("old", 1, "{")), "timing", "taking_away", "call:old:1", "bad_line"),
    "a line that says more": (a_line(more=1), "timing", "taking_away", "call:old:1", "bad_line"),
    "a line not to the letter": (lambda made: made.booked(("old", 1, text() + " ")), "timing", "taking_away", "call:old:1", "bad_line"),
    "calls of another shape": (tables("CREATE TABLE call (x)"), "trial", "taking_away", "book", "book_unverifiable"),
    "runs of another shape": (tables("CREATE TABLE run (x)"), "trial", "taking_away", "book", "book_unverifiable"),
    "a run with no line": (lambda made: made.booked(runs=(("old", ("stopped", "hand_limit")),)), "timing", "taking_away", "call:old", "no_line"),
}


@pytest.mark.parametrize("what", MISSING)
def test_what_is_missing_is_named_in_its_place(made, what):
    act, which, heading, item, word = MISSING[what]
    act(made)
    found = made.asked()
    assert found.complete is False and found.project is False
    assert (item, word) in found.missing(which)[heading], found.missing(which)


def test_a_call_that_is_booked_and_whose_group_is_gone_is_nothing_missing(made):
    earlier(made)
    found = made.asked()
    assert found.complete is True and [one[2:5] for one in found.lines if one[0] == "timing" and one[2].startswith("call:")] == ALL_GONE


def test_the_manifest_s_own_file_is_for_the_judgment_to_hold(made):
    """No list of the manifest has a digest of the manifest: where it was loaded too, that is nothing amiss here."""
    made.judgment = said(loaded=(*CLEAR.loaded, WATCHER))
    assert made.asked().complete is True


def test_a_run_refused_as_it_was_registered_had_no_call(made):
    earlier(made)
    changed(made, ("INSERT INTO run VALUES ('no', 'earlier', ?, 'speed', 0, '[]', '[]', 'speed:no', 'cleared', ?)", (OTHER, json.dumps(["refused", "share_exhausted", 0, 0, 0]))),
            ("INSERT INTO tail VALUES ('no', 3, 0, 0)", ()), ("UPDATE run SET rowid = 9 WHERE run_id = 'late'", ()))
    found = made.asked()
    assert found.complete is True and ("timing", "taking_away", "book", "held", "runs:3:lines:3", "simulated") in found.lines


def test_a_book_that_is_not_there_is_not_made(made):
    os.remove(made.path)
    found = made.asked()
    assert not os.path.exists(made.path) and ("book", "book_unverifiable") in found.missing("trial")["taking_away"]


def test_a_maker_with_no_account_of_its_own_calls_is_named_where_its_groups_are(made):
    """What a supervisor has on record of its calls is under the taking away, not under the machine."""
    stage = made.trial.stages[1]
    stage.supervisor.records = None
    missing = made.asked().missing("trial")
    assert any(item == "1:reclaimed" for item, _ in missing["taking_away"]) and not any("reclaimed" in item for item, _ in missing.get("isolation", ()))


def test_the_one_that_is_no_plan_is_no_gap_of_the_other_s(made):
    """Beside something that is no undertaking, all else of the other is said as it is."""
    made.trial = 1
    found = made.asked()
    assert found.missing("timing") == {"run_ids": (("between:names", "not_shown"),)}
    assert found.missing("trial") == {heading: (("planned", "bad_input"),) for heading in HEADINGS}


@pytest.mark.parametrize("name, value", [("made_up", lambda _: 1), ("source", lambda _: None), ("source", lambda source: SimpleNamespace(**vars(source)))])
def test_a_mark_or_a_source_that_is_none_is_not_gone_by(made, name, value):
    setattr(made, name, value(made.source))
    assert made.asked().missing("timing") == {heading: (("planned", "bad_input"),) for heading in HEADINGS}


def test_a_source_that_is_made_up_makes_all_that_rests_on_it_so(made):
    """Though nobody said so of the asking: neither the judgment nor the source is taken for the project's."""
    made.made_up = False
    found = made.asked()
    assert {one[5] for one in found.lines if one[2] in ("loaded", "source", "between:version")} == {"simulated"} and found.project is False


def test_the_book_is_read_in_one_go_and_let_go_of(made, monkeypatch):
    a_line()(made)
    views, real = [], run_material._opened
    monkeypatch.setattr(run_material, "_opened", lambda *given: views.append(real(*given)) or views[-1])
    made.asked()
    assert len(views) == 2  # the one it is read in, for both undertakings, and one that finds the same bytes after it
    for view, _ in views:
        with pytest.raises(sqlite3.ProgrammingError):
            view._db.execute("SELECT 1")


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
def test_a_book_somebody_has_not_done_writing_is_no_account_of_the_calls(made, journal):
    """In a book with a log the lines before can be read while somebody writes: they are not all of it."""
    a_line()(made)
    book = TrialBook(made.path)
    try:
        book._db.execute(f"PRAGMA journal_mode={journal}").fetchall()
        book._db.execute("INSERT INTO call VALUES ('r', 1, 'x', '{}')")
        book._db.execute("BEGIN IMMEDIATE")
        book._db.execute("INSERT INTO call VALUES ('r', 2, 'x', '{}')")
        found = material(made.timing, made.trial, (), made.source, CLEAR, True)
        book._db.execute("ROLLBACK")
    finally:
        book.close()
    away = [one for one in found.lines if one[:2] == ("timing", "taking_away") and one[2].partition(":")[0] in ("book", "call")]
    assert [one[2:4] for one in away] == [("book", "gap")] and away[0][4] == "book_being_written"


def test_a_book_somebody_is_writing_is_left_alone(made):
    a_line()(made)
    book = TrialBook(made.path)
    try:
        book._db.execute("BEGIN IMMEDIATE")
        book._db.execute("INSERT INTO call VALUES ('r', 1, 'x', '{}')")
        found = made.asked()
        assert found.complete is False and "taking_away" in found.missing("timing") and "run_ids" in found.missing("timing")
        book._db.execute("ROLLBACK")
    finally:
        book.close()


def test_the_project_s_own_material_is_not_complete_whatever_the_caller_says_of_it(tmp_path, monkeypatch):
    """All of it said to be the project's: nobody vouches for the source or for the watcher, and the share of the
    timing has no balance. The least that was used of it is shown, and nothing made of it."""
    monkeypatch.setattr(copy_evidence, "named", lambda given: given)
    made = Made(tmp_path, simulated=False)
    made.history = ON_RECORD
    found = made.asked()
    assert copy_evidence.VERIFIED == () and (found.complete, found.project) == (False, False)
    for which in UNDERTAKINGS:
        assert found.missing(which)["version"] == (("loaded", "not_attested"), ("source", "not_verified"))
    assert {one[5] for one in found.lines if one[2] in ("loaded", "source")} == {"unknown"}
    assert ("0:speed:balance", "not_known:used_at_least:64820ms") in found.missing("timing")["history"] and "history" not in found.missing("trial")
    assert not any("left:" in one[4] for one in found.lines if one[2].endswith("speed:balance"))


def test_a_judgment_said_to_be_the_project_s_is_a_word_and_rests_on_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(copy_evidence, "named", lambda given: given)
    made = Made(tmp_path, simulated=False)
    made.judgment = said(project=True)
    found = made.asked()
    assert [one[3:] for one in found.lines if one[2] == "loaded"] == [("held", "modules:1", "unknown")] * 2 and found.project is False
    made.judgment = said(project=True, amiss=(("loaded", "x", "not_as_listed"),), loaded=())
    assert ("loaded:x", "not_as_listed") in made.asked().missing("timing")["version"]


def test_a_maker_that_keeps_no_word_of_a_freeze_is_let_by_only_when_made_up(tmp_path, monkeypatch):
    monkeypatch.setattr(copy_evidence, "named", lambda given: given)
    for simulated, wanted in ((True, "stopped"), (False, "host_frozen:unsaid")):
        (tmp_path / str(simulated)).mkdir()
        made = Made(tmp_path / str(simulated), simulated=simulated)
        maker("trial", Done)(made)
        assert ("1:maker", wanted) in made.asked().missing("trial")["taking_away"]


def test_with_no_book_the_least_of_a_share_is_not_worked_out(made):
    """The record says its own least; of the share, with no book read, there is only that it is not known."""
    os.remove(made.path)
    made.history = ON_RECORD
    found = made.asked()
    assert ("0:speed:balance", "not_known") in found.missing("timing")["history"] and any("at_least:64820ms" in one[4] for one in found.lines)
    assert not any("None" in one[4] for one in found.lines)


@pytest.mark.parametrize("given", [(None, None, (), None), ("x", 1, None, "x"), (Planned((), ()), Planned(None, None), (), None)])
def test_what_is_nothing_of_the_kind_is_a_gap_under_every_heading(given):
    found = material(*given)
    assert found.complete is False and {one[:2] for one in found.gaps} == {(which, heading) for which in UNDERTAKINGS for heading in HEADINGS}


# ---------------------------------------------------- a book with a history, and what of it a line of a call is held to


OTHER = "b" * 40  # the version the earlier runs were made at: neither of the two undertakings' that are planned
ALL_GONE = [(f"call:{call}", "held", "gone") for call in ("old:1", "old:2", "late:1")]
JOURNALS = ("DELETE", "WAL")


def their(run, chunk, /, **change):
    return text(**{"task": "earlier", "version": OTHER, "run_id": run, "chunk": chunk, "group": f"{ROOT}/{run}-{chunk}", **change})


def changed(made, *statements):
    """One commit of somebody else's: a connection of its own, opened, and closed again."""
    db = sqlite3.connect(made.path, isolation_level=None)
    try:
        db.execute("BEGIN IMMEDIATE")
        for sql, args in statements:
            count = db.execute(sql, args).rowcount
            assert count == 1 or sql.startswith("DELETE"), sql
        db.execute("COMMIT")
    finally:
        db.close()


def earlier(made, journal="DELETE"):
    """Two runs of a timing that is over, as an entry leaves them: the one cleared, the other waiting to be taken over."""
    db = sqlite3.connect(made.path, isolation_level=None)
    try:
        assert db.execute(f"PRAGMA journal_mode = {journal}").fetchall() == [(journal.lower(),)]
        for sql in (t0_entry._RUN, t0_entry._TAIL, t0_entry._OVER, t0_entry._ODD, t0_entry._TOP, t0_entry._BEGUN, trial_guard._CALLS):
            db.execute(sql)
        for run, state, held, calls in (("old", "cleared", 0, 2), ("late", "ended", 2, 1)):
            db.execute("INSERT INTO run VALUES (?, 'earlier', ?, 'speed', 0, ?, '[\"x\"]', ?, ?, ?)",
                       (run, OTHER, json.dumps([DEP]), f"speed:{run}", state, json.dumps(["stopped", "hand_limit", 2, 500, 2])))
            db.execute("INSERT INTO trial VALUES (?, 'stopped', 'hand_limit', 60, 2, 2, 500)", (f"speed:{run}",))
            db.execute("INSERT INTO tail VALUES (?, 7, 0, ?)", (run, held))
            for chunk in range(1, calls + 1):
                db.execute("INSERT INTO call VALUES (?, ?, ?, ?)", (run, chunk, f"speed:{run}", their(run, chunk)))
        db.execute("INSERT INTO handover VALUES ('late', 2.006995, 0.5, 61000)")
        db.execute("INSERT INTO highest VALUES (1, 2.006995, 0.5)")
        db.execute("INSERT INTO begun VALUES ('late', 1.5, 0.5)")  # (507 ms, and 5 microseconds of it a group's)
    finally:
        db.close()


# What the meter showed says no more of `late` than that it used no more than a hundred million seconds: as where a person cleared the
# run before it, so that it took over nothing. (What the meter says is altered further below.)
UNSEEN = (("DELETE FROM begun", ()), ("UPDATE handover SET own = 1e8", ()), ("UPDATE highest SET own = 1e8", ()))


def line_of(run, chunk, /, **change):
    return ("UPDATE call SET line = ? WHERE run_id = ? AND chunk = ?", (their(run, chunk, **change), run, chunk))


def orphan(trial_id="speed:zzz"):
    return ("INSERT INTO call VALUES ('zzz', 1, ?, ?)", (trial_id, their("zzz", 1)))


def exchanged():
    """Each arm's first line under the other's name, the row's own columns as well: whole lines, of the other run."""
    return tuple(("UPDATE call SET line = ? WHERE run_id = ? AND chunk = 1", (their(other, 1), run)) for run, other in (("old", "late"), ("late", "old")))


def of_the_other_trial():
    return tuple(("UPDATE call SET trial_id = ? WHERE run_id = ? AND chunk = 1", (f"speed:{other}", run)) for run, other in (("old", "late"), ("late", "old")))


ASTRAY = {
    "another task": ((line_of("old", 1, task="other"),), "old:1", "another_task"),
    "another version": ((line_of("old", 1, version="e" * 40),), "old:1", "another_version"),
    "the version that is planned now": ((line_of("late", 1, version=SHA),), "late:1", "another_version"),
    "the run's version another": ((("UPDATE run SET version = ? WHERE run_id = 'late'", (SHA,)),), "late:1", "another_version"),
    "the run's task another": ((("UPDATE run SET task = 't' WHERE run_id = 'late'", ()),), "late:1", "another_task"),
    "the first line gone": ((("DELETE FROM call WHERE run_id = 'old' AND chunk = 1", ()),), "old:1", "no_line"),
    "the line after one that is gone": ((("DELETE FROM call WHERE run_id = 'old' AND chunk = 1", ()),), "old:2", "not_in_order"),
    "a number left out": ((("INSERT INTO call VALUES ('old', 5, 'speed:old', ?)", (their("old", 5),)),), "old:3", "no_line"),
    "no line at all": ((("DELETE FROM call WHERE run_id = 'late'", ()),), "late", "no_line"),
    "a line of no run": ((orphan(),), "zzz:1", "no_run"),
    "a line of no run, of a trial that is": ((orphan("speed:old"),), "zzz:1", "no_run"),
    "a line of another trial": ((("UPDATE call SET trial_id = 'speed:late' WHERE run_id = 'old' AND chunk = 2", ()),), "old:2", "another_trial"),
    "a line of a trial that is none": ((("UPDATE call SET trial_id = 'speed:zzz' WHERE run_id = 'old' AND chunk = 2", ()),), "old:2", "another_trial"),
    "a line of a trial that is gone": ((("DELETE FROM trial WHERE trial_id = 'speed:old'", ()),), "old:1", "no_trial"),
    "the arms' lines exchanged": (exchanged(), "old:1", "not_its_group"),
    "the arms' trials exchanged": (of_the_other_trial(), "late:1", "another_trial"),
    "more used than the trial": ((line_of("old", 2, cpu_us=499_996),), "old:2", "more_than_charged"),
    "a call that did not return, of a trial that ended well": ((line_of("late", 1, ended="stopped"),), "late:1", "another_end"),
    "a call that did not return, with one after it": ((line_of("old", 1, ended="raised"),), "old:1", "another_end"),
}


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("what", ASTRAY)
def test_a_line_is_held_to_the_run_and_the_trial_it_was_booked_for(made, journal, what):
    """And to no plan of today's. That the group of such a line is gone is no evidence, and is not given out."""
    statements, call, word = ASTRAY[what]
    earlier(made, journal)
    before = made.asked()
    assert before.complete is True and ("trial", "taking_away", "book", "held", "runs:2:lines:3", "simulated") in before.lines
    changed(made, *statements)
    found = made.asked()
    assert found.complete is False
    for which in UNDERTAKINGS:
        assert (f"call:{call}", word) in found.missing(which)["taking_away"]
        assert not [one for one in found.lines if one[0] == which and one[2] == f"call:{call}" and one[3] == "held"]


RESTS = {"0:run_id", "1:run_id", "0:book", "1:book", "0:entry", "1:entry", "both:state"}  # what is held of a book that is well, and ...
OF_SUMS = {"0:share", "1:share", "both:share"}  # ... of what is left in it, beside each run's balance


def as_an_entry_says(item, word):
    """An entry asks the same of the book (CASH-11A), and says in its own way that it will not have it."""
    if word not in ("calls_in_doubt", "use_in_doubt"):
        return word
    return {"entry": f"halted:{word}", "share": "balance_unknown" if item.startswith("both") else "balance_not_told"}.get(item.split(":")[1], word)


def beside(missing, word="calls_in_doubt"):
    """What is missing of one undertaking but for its calls, and that this is all that rests on the book: nothing of its
    names, its state or its sums is held, and there is no balance."""
    kind = next(item.split(":")[1] for item, _ in missing["history"] if item.endswith(":balance"))
    assert set(missing) == {"run_ids", "history", "taking_away"} and set(missing["run_ids"]) == {(item, as_an_entry_says(item, word)) for item in RESTS}, missing
    assert set(missing["history"]) == {(item, as_an_entry_says(item, word)) for item in OF_SUMS} | {(f"{number}:{kind}:balance", "not_known") for number in (0, 1)}, missing
    assert missing["taking_away"][0] == ("book", word)
    return missing["taking_away"][1:]


def in_doubt(found, word="calls_in_doubt"):
    """What is said of the calls, the same to both undertakings, where the rest is taken back for it."""
    assert found.complete is False and not [one for one in found.lines if "left:" in one[4] or "at_least" in one[4]]
    first, second = (beside(found.missing(which), word) for which in UNDERTAKINGS)
    assert first == second
    return first


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("name", ["speed-a", "run-e", "old"])
def test_a_line_alone_in_a_book_is_of_no_run_and_nothing_of_the_book_is_gone_by(made, journal, name):
    """Nothing else of the book says so: it has no run, no trial and no account, and nothing stops it. Whose the name is -
    one that is planned, or another's - and what is left is to be looked into. Nothing is charged for it."""
    made.booked()
    changed_to(made, journal)
    assert made.asked().gaps == ()  # tables, and nothing in them
    changed(made, ("INSERT INTO call VALUES (?, 1, 'speed:zz', ?)", (name, their(name, 1, cpu_us=250_000, wall_us=300_000))))
    assert in_doubt(made.asked()) == ((f"call:{name}:1", "no_run"),)
    changed(made, ("DELETE FROM call", ()))
    assert made.asked().gaps == ()


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("change, item, word", [({"exit": "unsaid"}, "exit", "exit_unsaid"), ({"exit": "not_exited"}, "exit", "exit_not_exited"), ({"cpu_us": None}, "use", "usage_unknown"),
                                                ({"overlap_us": 9}, "use", "overlap_unknown")])
def test_where_a_call_s_exit_or_use_is_not_made_out_there_is_no_sum(made, journal, change, item, word):
    """The names and the state of the book are as they were; what was used, and what is left, rests on that call too."""
    earlier(made, journal)
    changed(made, line_of("old", 1, **change))
    found = made.asked()
    for which, kind in (("timing", "speed"), ("trial", "cash")):
        missing = found.missing(which)
        assert missing["taking_away"] == ((f"call:old:1:{item}", word),) and set(missing["run_ids"]) == {(f"{number}:{what}", said) for number in (0, 1) for what, said in (("entry", "halted:use_in_doubt"), ("book", "use_in_doubt"))}
        assert set(missing["history"]) == {(item, as_an_entry_says(item, "use_in_doubt")) for item in OF_SUMS} | {(f"{number}:{kind}:balance", "not_known") for number in (0, 1)}
    assert not [one for one in found.lines if "left:" in one[4]]


def changed_to(made, journal):
    db = sqlite3.connect(made.path, isolation_level=None)
    try:
        assert db.execute(f"PRAGMA journal_mode = {journal}").fetchall() == [(journal.lower(),)]
    finally:
        db.close()


def test_that_the_last_line_was_taken_out_cannot_be_told(made):
    """Nothing in this book says that the run had a second call - the first may have trained both hands: what is there is
    whole, and no more than that is said."""
    earlier(made)
    changed(made, ("DELETE FROM call WHERE run_id = 'old' AND chunk = 2", ()))
    found = made.asked()
    assert found.complete is True and ("trial", "taking_away", "book", "held", "runs:2:lines:2", "simulated") in found.lines


LIMIT_MS = 60_000  # of the trial of `earlier`'s runs
WHOLE = ("step_overran", "bad_step", "supervisor_stopped", "meter_failed", "supervisor_failed", "group_not_stopped", "usage_unknown")


def closed_as(state, code, hands, *ends, cpu_ms=None, booked=None, budget=None, first=5):
    """The run `late` and its trial, both rewritten to have ended so, with a line for each of `ends`. What is not said is as
    the guard would have it: one hand more to go but at the limit of hands, and the whole budget booked where it books that."""
    whole = code in WHOLE or ends[-1:] == ("stopped",)
    budget = hands + (code != "hand_limit") if budget is None else budget
    booked = (budget if whole else hands) if booked is None else booked
    if cpu_ms is None:
        cpu_ms = LIMIT_MS + 1 if code == "cpu_overrun" else LIMIT_MS if whole else 39_000 if code == "cpu_limit" else 500
    return (("UPDATE trial SET state = ?, code = ?, budget_hands = ?, hands = ?, cpu_ms = ? WHERE trial_id = 'speed:late'", (state, code, budget, booked, cpu_ms)),
            ("UPDATE run SET ended = ? WHERE run_id = 'late'", (json.dumps([state, code, hands, cpu_ms, booked]),)), ("DELETE FROM call WHERE run_id = 'late'", ()),
            *(("INSERT INTO call VALUES ('late', ?, 'speed:late', ?)", (number, their("late", number, ended=ended, cpu_us=first if number == 1 else 5)))
              for number, ended in enumerate(ends, 1)), *UNSEEN)


def over_marked():
    return ("UPDATE tail SET over = 1 WHERE run_id = 'late'", ())


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("code, ms", [("cpu_limit", 39_000), ("wall_limit", 500)])
def test_a_trial_whose_last_call_was_cut_off_is_booked_its_whole_budget_and_no_less(made, journal, code, ms):
    """Review 8232: the two ways to one reason. The call came back, and the next would have gone over: as measured. It was
    cut off: all the hands and all the milliseconds. Less than that is no such trial's, and is not put right here."""
    earlier(made, journal)
    left = lambda found: {one[4] for one in found.lines if one[2] == "0:speed:balance"}
    changed(made, *closed_as("stopped", code, 2, "returned", "returned", cpu_ms=ms, budget=3))
    found = made.asked()
    assert found.gaps == () and left(found) == {f"left:{7_200_000 - 500 - 14 - ms}ms"}
    changed(made, line_of("late", 2, ended="stopped"))  # the review's first two books
    assert in_doubt(made.asked()) == (("call:late:1", "run_in_doubt"), ("call:late:2", "run_in_doubt"), ("call:late", "not_its_charge"))
    changed(made, *closed_as("stopped", code, 1, "returned", "stopped", cpu_ms=60_000, booked=3, budget=3))
    found = made.asked()
    assert found.gaps == () and left(found) == {"left:7139486ms"}
    for less in ({"cpu_ms": 59_999, "booked": 3}, {"cpu_ms": 60_000, "booked": 2}):  # one millisecond, one hand
        changed(made, *closed_as("stopped", code, 1, "returned", "stopped", budget=3, **less))
        assert ("call:late", "not_its_charge") in in_doubt(made.asked())


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_trial_that_had_trained_all_its_hands_began_no_further_call(made, journal):
    """Review 8232: two hands, three calls, its own end - of a budget of three. Of two, or of one, there was no third."""
    earlier(made, journal)
    changed(made, *closed_as("completed", "completed", 2, *("returned",) * 3, budget=3))
    assert made.asked().gaps == ()
    for budget in (2, 1):
        changed(made, ("UPDATE trial SET budget_hands = ? WHERE trial_id = 'speed:late'", (budget,)))
        assert ("call:late", "not_its_hands") in in_doubt(made.asked())


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("ends", [("returned",), ("returned", "returned"), ()], ids=["one line", "two", "none"])
@pytest.mark.parametrize("code", ["call_unrecorded", "call_on_record"])
def test_a_trial_that_was_closed_because_its_records_were_not_its_calls_is_named_by_that(made, journal, code, ends):
    """The book's own word that a line is missing, or not that call's: which one is not known, so none of them is evidence."""
    earlier(made, journal)
    changed(made, *closed_as("failed", code, 2, *ends))
    found = made.asked()
    assert found.complete is False
    for which in UNDERTAKINGS:
        wanted = [*((f"call:late:{number}", code) for number in range(1, len(ends) + 1)), *([] if ends else [("call:late", "no_line")]), ("call:late", code)]
        assert in_doubt(found) == tuple(wanted)  # (whether its last call was cut off, and the whole budget due, is in the records only)
        assert [one[2:5] for one in found.lines if one[0] == which and one[2].startswith("call:") and one[3] == "held"] == ALL_GONE[:2]


ENDINGS = {  # (state, code, hands trained, how each call ended ...) -> what is said of which call, or None
    "it failed by a step that did not return": (("failed", "step_failed", 1, "returned", "raised"), None),
    "it failed by a step, and the last returned": (("failed", "step_failed", 2, "returned"), None),  # (it was not taken for that, or one more was not begun)
    "it failed by a step, and the last returned with no hand": (("failed", "step_failed", 0, "returned"), None),
    "... after others that had some": (("failed", "step_failed", 2, *("returned",) * 3), None),
    "... and one more than that": (("failed", "step_failed", 2, *("returned",) * 4), "late:4 more_than_hands"),
    "a step was not its call's, and the last returned": (("failed", "bad_step", 2, "returned", "raised"), "late:2 another_end"),
    "it failed by a step, and one came after": (("failed", "step_failed", 2, "raised", "raised"), "late:1 another_end"),
    "its own end, and the last call is not there": (("completed", "completed", 2, "returned"), "late:2 no_line"),
    "its own end, and no hand at all": (("completed", "completed", 0, "returned"), None),
    "a hand trained, and the only call was cut off": (("stopped", "cpu_limit", 1, "stopped"), "late:2 no_line"),
    "a hand trained, and the only call was no good": (("failed", "bad_step", 1, "returned"), "late:2 no_line"),
    "it failed over its time, and one came after": (("failed", "cpu_overrun", 2, "stopped", "raised"), "late:1 another_end"),
    "over its time however the last ended": (("failed", "cpu_overrun", 2, "returned", "raised"), None),
    "a limit, and the last raised": (("stopped", "cpu_limit", 2, "raised"), "late:1 another_end"),
    "a limit, and the last never started": (("stopped", "cpu_limit", 2, "not_started"), "late:1 another_end"),
    "a limit, and the last was stopped": (("stopped", "wall_limit", 2, "returned", "stopped"), None),
    "a limit before a call": (("stopped", "cpu_limit", 2, "returned"), None),
    "a limit before any call": (("stopped", "cpu_limit", 0), None),
    "not held any more before any call": (("failed", "not_held", 0), None),
    "its own end before any call": (("completed", "completed", 0), "late no_line"),
    "a limit, a hand trained and no call": (("stopped", "cpu_limit", 1), "late no_line"),
    "its own end, and the last was stopped": (("completed", "completed", 2, "returned", "stopped"), "late:2 another_end"),
    "stopped by the supervisor, and the last returned": (("failed", "supervisor_stopped", 0, "returned"), "late:1 another_end"),
    "a reason the guard never gives": (("failed", "other", 2, "returned"), "late no_such_end"),
    "a reason of another state": (("stopped", "step_failed", 2, "raised"), "late no_such_end"),
    "a use that is not known, and a balance": (("failed", "usage_unknown", 0, "returned"), "late no_such_end"),
    "its own end, by a last call of no hand": (("completed", "completed", 2, *("returned",) * 3), None),
    "one more than that": (("completed", "completed", 2, *("returned",) * 4), "late:4 more_than_hands"),
    "all its hands, a call each": (("stopped", "hand_limit", 2, *("returned",) * 2), None),
    "all its hands, and a call more": (("stopped", "hand_limit", 2, *("returned",) * 3), "late:3 more_than_hands"),
    "not held any more, and a call more": (("failed", "not_held", 1, *("returned",) * 2), None),  # (it asked for a hand, and was refused)
    "... and a call more than that": (("failed", "not_held", 1, *("returned",) * 3), "late:3 more_than_hands"),
}


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("what", ENDINGS)
def test_the_calls_are_as_many_and_ended_as_the_trial_s_own_reason_allows(made, journal, what):
    ended, said = ENDINGS[what]
    earlier(made, journal)
    changed(made, *closed_as(*ended), over_marked())
    found = made.asked()
    if said is None:
        assert (found.complete, found.gaps) == (True, ())
    else:
        call, word = said.split()
        rest = [one for one in in_doubt(found) if one[1] != "run_in_doubt"]
        assert rest == [(f"call:{call}", word)]
        assert [one[2:5] for one in found.lines if one[0] == "trial" and one[2].startswith("call:") and one[3] == "held"] == ALL_GONE[:2]  # the other run's


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_step_that_failed_as_what_came_back_was_not_taken_is_a_call_that_returned(made, journal):
    """The supervisor's line is of the group: it returned. Whoever hands calls on holds what came back to the files, and tells the guard
    of one that is no receipt that it raised. All the hands may be trained by then. It is measured like any: no use is made up."""
    earlier(made, journal)
    for hands, ends in ((2, 1), (2, 2), (1, 1), (0, 0)):
        changed(made, *closed_as("failed", "step_failed", hands, *("returned",) * ends, budget=2))
        found = made.asked()
        assert (found.complete, found.gaps) == (True, ()) and {one[4] for one in found.lines if one[2] == "0:speed:balance"} == {f"left:{7_200_000 - 500 - 14 - 500}ms"}
    changed(made, *closed_as("failed", "step_failed", 2, *("returned",) * 3, budget=2))
    assert ("call:late:3", "more_than_hands") in in_doubt(made.asked())
    changed(made, *closed_as("failed", "step_failed", 2, "returned", "returned", budget=2), line_of("late", 2, ended="stopped"))
    assert ("call:late:2", "another_end") in in_doubt(made.asked())
    changed(made, *closed_as("failed", "step_failed", 0, "returned", budget=2, booked=2))  # (nor is the budget booked for it)
    assert ("call:late", "not_its_charge") in in_doubt(made.asked())


@pytest.mark.parametrize("journal", JOURNALS)
def test_all_the_hands_and_not_held_any_more_is_a_last_call_that_was_not_let_go(made, journal):
    """The guard counted its last hand and said yes; and the sender, which asks once more whose it is, let none of it go: it raised. One that
    returned had them all, and then the trial is at its hands - unless what it is held to was gone by the look after it."""
    earlier(made, journal)
    for ends, budget, word in ((("returned", "raised"), 2, None), (("raised",), 2, None), (("raised", "raised"), 2, ("call:late:1", "another_end")), (("returned", "stopped"), 2, ("call:late:2", "another_end")),
                               (("returned",) * 2, 2, ("call:late", "not_its_hands")), (("returned",) * 2, 3, None)):
        changed(made, *closed_as("failed", "not_held", 2, *ends, budget=budget))
        found = made.asked()
        assert found.gaps == () if word is None else [word] == [one for one in in_doubt(found) if one[1] != "run_in_doubt"], (ends, budget, in_doubt(found) if word else found.gaps)
    changed(made, *closed_as("failed", "not_held", 2, "returned", "raised", budget=2, booked=3))
    assert made.asked().complete is False


@pytest.mark.parametrize("hands, before", [(3, ()), (1, (2,)), (1, (1, 1)), (0, ()), (0, (1,)), (0, (1, 1))])
def test_the_guard_s_own_book_of_a_call_whose_receipt_was_not_taken_is_in_no_doubt(ledger, hands, before):
    """The last hand of the budget, and no hand at all: the two that a call which was not begun is no account of."""
    book = left_by(ledger, Script((*(Turn(one, used=3) for one in before), Turn(hands, "not_taken", used=3))), 60, 3)
    assert (book.state, book.code, book.hands, book.booked, [one[0] for one in book.calls]) == ("failed", "step_failed", *(sum(before) + hands,) * 2, ["returned"] * (len(before) + 1))
    assert amiss(book) == [] and by_the_guard(ledger, book) == book


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_trial_cut_off_is_booked_its_budget_and_had_no_more_calls_for_that(made, journal):
    """No hand trained, two booked: the one call that was cut off, and none after it."""
    earlier(made, journal)
    changed(made, *closed_as("stopped", "cpu_limit", 0, "stopped", booked=2, budget=2))
    assert made.asked().gaps == ()
    changed(made, *closed_as("stopped", "cpu_limit", 0, "returned", "returned", booked=2)[2:])
    assert ("call:late:2", "more_than_hands") in in_doubt(made.asked())


@pytest.mark.parametrize("ended", ["returned", "not_started", "unknown"])
def test_of_a_trial_whose_use_is_not_known_the_lines_are_held_to_no_sum_and_no_end(made, ended):
    """Charged what could be told, which may be less than its lines say. The book has no balance after it, and says so."""
    earlier(made)
    changed(made, *closed_as("unknown", "supervisor_failed", 0, ended, first=60_000_005))
    found = made.asked()
    assert found.complete is False and "0:speed:balance" in dict(found.missing("timing")["history"])
    use = [("call:late:1:use", "gap", "end_unknown")] if ended == "unknown" else []
    assert [one[2:5] for one in found.lines if one[0] == "timing" and one[2].startswith("call:late")] == [*use, ("call:late:1", "held", "gone")]
    changed(made, *closed_as("failed", "cpu_overrun", 2, "returned", first=60_002_000), over_marked())
    assert ("call:late:1", "more_than_charged") in made.asked().missing("timing")["taking_away"]


class Closing(HandsOut):
    """The guard's made-up machine, that notes how each call was said to end, and may say another thing than was."""

    def __init__(self, says=None, **more):
        super().__init__(**more)
        self.says, self.ends = says, []

    def call(self, *given):
        try:
            said = super().call(*given)
            said = self.says(said) if self.says else said
        except Exception:
            self.ends.append("not_started")
            raise
        self.ends.append(said.ended)
        return said


class Late(Closing):
    """Says of its second call that it trained what it was given no leave for."""

    def step(self, request, *given):
        return super().step(request, *given) if not self.ends else "x"


def broken():
    """A clock that gives nothing once a call was made. (A meter that does leaves the use unknown.)"""
    machine = Closing()
    real = machine.clock
    machine.clock = lambda: None if machine.ends else real()
    return machine


WAYS = [  # the ways out of `trial_guard.run_trial` once a trial is open: a machine, and the budget of hands
    (lambda: Closing(), 2), (lambda: Closing(stop_after=1), 9), (lambda: Closing(fail_at=2), 9), (lambda: Closing(own=600.0), 9), (lambda: Closing(own=600.0, dear={3: 900.0}), 9),
    (lambda: Closing(own=1.0, wall=600.0), 9), (lambda: Closing(own=1.0, wall=600.0, dear={1: 1.0, 2: 2.0}), 9), (lambda: Closing(own=1800.0), 9),
    (lambda: Closing(own=1.0, wall=1800.0), 9), (lambda: Closing(own=1900.0, hard=False), 9), (lambda: Closing(own=1.0, wall=1900.0, hard=False), 9),
    (lambda: Closing(own=1900.0, hard=False, fail_at=1), 9), (lambda: Closing(claim=7), 9), (lambda: Closing(claim="x"), 9), (broken, 9),
    (lambda: Closing(says=lambda said: replace(said, ended="stopped")), 9), (lambda: Closing(own=1900.0, says=lambda said: said), 9),
    (lambda: Closing(own=1.0, dear={2: 1900.0}), 9), (lambda: Late(own=1.0), 9),
    (lambda: Closing(own=1900.0, hard=False, says=lambda said: replace(said, ended="stopped")), 9),
    (lambda: Closing(gone=False), 9), (lambda: Closing(says=lambda said: 1 / 0), 9), (lambda: Closing(says=lambda said: replace(said, waited_us="not_yet")), 9),
]


def rows_of(book):
    """(the run's row, the trial's, what each call's line says) of a closed trial, as `Closed` has it."""
    trial = ("speed:late", book.state, book.code, book.seconds, book.budget, book.booked, book.ms)
    run = ("late", "earlier", OTHER, "speed", 0, "[]", "[]", "speed:late", "cleared", json.dumps([book.state, book.code, book.hands, book.ms, book.booked]))
    return run, trial, {number: {"ended": ended, "cpu_us": used, "overlap_us": shared, "wall_us": took} for number, (ended, used, took, shared) in enumerate(book.calls, 1)}


def amiss(book):
    """What the one table says of a closed trial, by itself: [] of one the guard can have left."""
    run, trial, lines = rows_of(book)
    word = book_judgment._account(run, trial, None, None)
    return [(None, word)] if word else book_judgment._closing(trial, book.hands, lines)


@dataclass(frozen=True)
class Closed:
    """A closed trial, all of it that its row, its run and its calls' lines have."""

    state: str
    code: str
    hands: int  # trained, as the run says
    booked: int
    ms: int
    seconds: int
    budget: int
    calls: tuple = ()  # of each: (how it ended, the group's microseconds, how long it took, how much is the children's count's too)

    def __post_init__(self):
        object.__setattr__(self, "calls", tuple((*one, 0, 0)[:4] for one in self.calls))


def test_every_way_out_of_the_guard_as_its_own_tests_have_them_is_in_the_table(tmp_path):
    came = set()
    for number, (make, hands) in enumerate(WAYS):
        for held in (None, lambda: "gone" if machine.ends else None):  # noqa: B023 - asked within this very turn
            machine, book = make(), TrialBook(str(tmp_path / f"{number}{held is None}"))
            found = go(book, machine, budget=Budget(1799, hands), held=held)
            (_, state, code, *_, booked, ms), = book.trials()
            book.close()
            closed = Closed(state, code, found.hands, booked, ms, 1799, hands, tuple((ended, 0, 0) for ended in machine.ends))
            assert found.status != "refused" and machine.ends and amiss(closed) == [], (number, closed, amiss(closed))
            came.add((state, code))
    assert came == set(book_judgment._WAYS)


@dataclass(frozen=True)
class Turn:
    """One call of a `Script`: the permits it asks for, and one more that is refused; what is made of it; what its line says."""

    hands: int = 0
    how: str = "returned"  # or raised, stopped; bad, more: another answer than its hands; group, not_yet; mute, fails; no_group; not_made, not_gone, too_late, unbound; not_taken; not_let_go
    refused: bool = False
    says: str | None = None
    used: int = 0
    told: int | None = None  # what the guard is told of that, where it is not the same
    took: int = 0
    seen: bool = False  # what it used is in the children's count too
    shared: int = 0  # ... or this much of it is


NO_CALL = ("not_made", "not_gone", "too_late", "unbound")  # no group was made for it, and what is left was asked before


class Failed(Exception):
    def __init__(self, least):
        super().__init__()
        self.least_cpu_us = least


class Script:
    """A machine that does what it is told at each reading the guard takes: `costs` {number of the reading: (own, children's,
    clock's microseconds, to the thousandth)}, those at which what it is held to does not stand (`loose`), at which the clock (`dumb`)
    or a count of the meter (`dead`) gives nothing. To be asked what it is held to takes it so long (`waits` {number: microseconds}), and then the
    guard looks at the clock once more: that gives nothing where it is in `mute`.

    It hands calls on as `chunk_handover.Handing` does: before a group is made it can ask what is left (`permit.left`), which is a reading. A call
    `not_made` it answers so without a group and without a record, whatever is left; one that is `not_gone` too, but says that something may run.
    One that is `too_late`, or `unbound`, it tells the guard of: the time was gone, or whose it is was another, as the group was to be made.
    What came back of a call `not_taken` it takes for no receipt: the call returned, and its line says so, and the guard is told that it raised.
    In one that is `not_let_go` whose it is was another as its last leave was to be sent, or its worker to be started: it raised. That is
    asked of the guard, which asks this (`bound`): so too after the looks at the clock of the readings that are in `untied`.

    It has ONE clock (`now`, in nanoseconds as the machine's), and starts `phase` of them into a microsecond. The guard is given that
    clock's seconds. What a call's line says of its time is given (`Turn.took`), and held to the same clock at the reading as the call is
    back: such a call there can have been between the guard's reading before it and that one, if so many of the whole microseconds that the
    supervisor reads went by between the two. One for which there was no room is noted (`torn`), and no test goes by a script that has any."""

    task, version, run_id, cores = "earlier", OTHER, "late", 1

    def __init__(self, turns=(), costs=(), loose=(), dumb=None, dead=None, first=-1, last=None, phase=0, waits=(), mute=None, untied=()):
        self.untied, self.void = untied, False
        self.turns, self.costs, self.loose, self.dumb, self.dead, self.first = turns, dict(costs), loose, dumb, dead, first
        self.waits, self.mute, self.asked = dict(waits), mute, False
        self.last = last  # the last reading the guard is to take, where whoever made this knows
        self.at, self.count, self.made, self.handed, self.records, self.was = None, [5_000_000, 2_000_000], [], self, (), {}
        self.now, self.phase, self.due, self.torn = 10**12 + phase, phase, None, []

    def ready(self):
        self.at = self.first
        return True

    def meter(self):
        if self.at is not None:
            self.at, self.asked = self.at + 1, False
            own, children, took = self.costs.get(self.at, (0, 0, 0)) if self.at >= 0 else (0, 0, 0)
            self.count, self.now = [self.count[0] + own, self.count[1] + children], self.now + round(took * 1000)
            self.came_back()
        return self.count[0] / 1e6, None if self.at is not None and self.at == self.dead else self.count[1] / 1e6

    def came_back(self):
        """The reading after a call: whether what its line says of its time went by on this clock since the reading before it."""
        if self.due is not None:
            (began, took), self.due = self.due, None
            if not 0 <= took <= self.now // 1000 - began // 1000:
                self.torn.append((len(self.made), took, began, self.now))

    def clock(self):
        return None if self.at is not None and self.at == (self.mute if self.asked else self.dumb) else self.now / 1e9

    def held(self):
        self.asked, self.now = True, self.now + round(self.waits.get(self.at, 0) * 1000)
        return "gone" if self.at is not None and self.at in self.loose else None

    def bound(self):
        return "gone" if self.void or (self.at is not None and self.at in self.untied) else None

    def step(self, _request, _seeds, _opponents, permit):
        turn, given = self.made[-1], 0
        while given < turn.hands and permit():
            given += 1
        if turn.refused:
            assert permit() is False
        if turn.how == "not_let_go":
            self.void = True
            assert permit.stands() is False
        return {"bad": "x", "more": given + 1}.get(turn.how, given)

    def call(self, step, args, _cpu_left, _wall_left):
        turn = self.turns[len(self.made)] if len(self.made) < len(self.turns) else Turn()
        self.made.append(turn)
        if turn.how in NO_CALL:
            args[3].left()
            if turn.how in ("too_late", "unbound"):
                args[3].unbegun(turn.how == "too_late", False)
            return Supervised("raised", None, turn.how != "not_gone", 0)
        began = self.now
        value, ended = step(*args), turn.how if turn.how in ("raised", "stopped") else "raised" if turn.how == "not_let_go" else "returned"
        if turn.how != "no_group":
            self.due = began, turn.took
            text_, number = their(self.run_id, len(self.made), ended=turn.says or ended, cpu_us=turn.used, overlap_us=turn.used if turn.seen else turn.shared, wall_us=turn.took), len(self.made)
            self.records += (SimpleNamespace(run_id=self.run_id, chunk=number, cpu_us=turn.used, text=lambda: text_),)
        if turn.how in ("fails", "no_group"):
            raise Failed(turn.used if turn.told is None else turn.told)
        waited = "not_yet" if turn.how == "not_yet" else turn.used if turn.seen else turn.shared
        if turn.how == "not_taken":
            return Supervised("raised", None, True, turn.used, waited)
        return None if turn.how == "mute" else Supervised(turn.says or ended, value, turn.how != "group", turn.used, waited)

    def amiss(self, _one):
        return None


def left_by(book, script, seconds, budget):
    """The closed trial the real guard leaves of a script, in a book that has nothing else in it."""
    for table in ("trial", "unconfirmed", "call"):
        book._db.execute(f"DELETE FROM {table}")
    script.first = -2  # its first reading is where the trial starts
    found = go(book, script, budget=Budget(seconds, budget), chunk=budget, held=script.held, bound=script.bound)
    assert script.torn == []
    (_, state, code, *_, booked, ms), = book.trials()
    lines = [json.loads(line) for *_, line in call_lines(book._db)]
    return Closed(state, code, found.hands, booked, ms, seconds, budget, tuple((said["ended"], said["cpu_us"], said["wall_us"], said["overlap_us"]) for said in lines))


@pytest.fixture
def ledger(tmp_path):
    """A book for `left_by`."""
    book = TrialBook(str(tmp_path / "one.db"))
    book._db.execute(trial_guard._CALLS)
    book._db.execute("PRAGMA synchronous = OFF")  # (nothing in it is to last)
    yield book
    book.close()


def scripts(seconds, budget):
    """Scripts of every kind for one budget: calls that train, then a last one that ends in each way there is, with what is
    used at the first reading, at the last or a little at each - nothing, about half of the limit, all of it, a little more."""
    limit = seconds * 1_000_000

    def lasting(turns, costs):
        """With the time of each call, as it is back."""
        at, costs = 0, dict(costs)
        for turn in turns:
            at += turn.hands + 1
            own, children, took = costs.get(at, (0, 0, 0))
            costs[at] = own, children, took + turn.took * (turn.how not in NO_CALL)
            at += 1
        return Script(turns, costs)

    trains = {(), (1,), (1, 1), (2,), (budget,), (1,) * budget, (budget - 1,), (1, budget - 1)}
    for hands in sorted(one for one in trains if sum(one) <= budget and 0 not in one):
        before = tuple(Turn(one, used=3, took=5) for one in hands)
        room, start = budget - sum(hands), 1 + sum(one + 2 for one in hands)  # readings: the one before the next call is `start - 1`
        lasts = [()] + [(Turn(how=how, says=says, used=3, took=5),) for how, says in (
            ("returned", None), ("raised", None), ("not_taken", None), ("stopped", None), ("bad", None), ("more", None), ("group", "raised"), ("not_yet", None), ("mute", "stopped"),
            ("fails", "unknown"), ("fails", "not_started"), ("no_group", None), ("not_let_go", None), *((how, None) for how in NO_CALL))] * (room > 0) \
            + [(Turn(1, "raised", used=3), ), (Turn(1, "not_taken", used=3), ), (Turn(1, "stopped"), ), (Turn(1, "not_let_go", used=3), )] * (room > 0)
        for last in lasts:
            asks = bool(last) and last[0].how in NO_CALL
            end = start - 1 + (last[0].hands + 1 + asks if last else 0)
            for much in (0, limit // 2, limit // 2 + 1, limit - 1_000, limit, limit + 1):
                for which in (0, 1, 2):
                    for place in {0, end, end - asks}:
                        spent = sum(turn.took if which == 2 else 3 for turn in before + last * (not asks))
                        yield lasting((*before, *last), {place: tuple(max(much - 20, 0) if much < limit else much - spent if one == which else 0 for one in range(3))})
            script = lasting((*before, *last), {})
            script.dumb = end
            yield script
            script = lasting((*before, *last), {})
            script.dead = end
            yield script
            script = lasting((*before, *last), {})
            script.loose = (end - asks,)
            yield script
            for wait in (limit // 2, limit - 5 * len(before), limit + 1) * (not last or asks):  # as long as it took to ask what it is held to
                script = lasting((*before, *last), {0: (0, 0, 7)} if before else {})
                script.waits = {end - asks: wait}
                yield script
            script = lasting((*before, *last), {})
            script.mute = end - asks
            yield script
            script = lasting((*before, *last), {})
            script.untied = (end - asks,)
            yield script
            yield Script((*before, *last), {number: (limit // (end + 3), 0, limit // (end + 3)) for number in range(end + 1)})
        for more in (0, 1) * (room > 0):  # a hand is refused as whose it is was another by then - and what the call used after that
            for much in (0, limit // 2 + 1, limit - 1_000, limit, limit + 1) * (more < room):
                for which in (0, 1, 2):
                    script = lasting((*before, Turn(more, refused=True, used=3)), {start + more + 1: tuple(max(much - 20, 0) if much < limit else much - 5 * len(before) if one == which else 0 for one in range(3))})
                    script.untied = (start + more,)
                    yield script


BUDGETS = [(1, 1), (60, 3), (31, 2), (1799, 5)]


def left(ledger, seconds, budget):
    """Every closed trial the guard leaves of those scripts, each once."""
    return list(dict.fromkeys(left_by(ledger, script, seconds, budget) for script in scripts(seconds, budget)))


@pytest.mark.parametrize("seconds, budget", BUDGETS)
def test_whatever_the_guard_leaves_is_in_the_table_and_every_way_of_the_table_is_come_by(ledger, seconds, budget):
    came, books = set(), left(ledger, seconds, budget)
    for book in books:
        assert amiss(book) == [], (book, amiss(book))
        _, trial, lines = rows_of(book)
        for way in book_judgment._WAYS[book.state, book.code]:
            span = book_judgment._calls(way[0], book.hands, book.budget)
            if (not lines or book.calls[-1][0] in way[1]) and span and span[0] <= len(lines) <= span[1] \
                    and book_judgment._course(way, trial, book.hands, [(used - shared, used, took) for _, used, took, shared in book.calls], (0, trial_guard._MOST)):
                came.add((book.state, book.code, way))
    of_all = {(*reason, way) for reason, ways in book_judgment._WAYS.items() for way in ways}
    never = of_all - came
    # (with one hand to train a call that trained is the last, whatever became of it: nothing else is not held any more)
    assert never == set(), (len(books), never)



class Drawn(Script):
    """A machine that draws at each reading what was used since the last, and at each call what becomes of it: nothing, a little, as
    much as makes the sum and a stretch like it just the limit, the limit, a microsecond beside them - or anything between. What a
    group used of the children's count comes at the readings of its call, in as many parts as it likes. Its clock starts anywhere in a
    microsecond and goes on by any part of one. It asks what is left before it makes a group, or does not; and now and then it makes none; and
    now and then what the trial is held to takes long to say, or whose it is is another from there on."""

    def __init__(self, rng, seconds, budget, wild=0.1, scale=None):
        super().__init__()
        self.rng, self.limit, self.budget, self.wild = rng, seconds * 1_000_000, budget, wild
        self.scale = scale or rng.choice((1, 2, 3, 4, 6, 9, 30))
        self.owed, self.back, self.sums, self.begun, self.start = 0, False, [0, 0], None, None
        self.now += rng.choice((0, 0, 1, 499, 500, 501, 999))

    def ready(self):
        self.start = self.now
        return super().ready()

    def much(self, which):
        """So much of one count: of the processor's (0) or the clock's (1)."""
        rng, left = self.rng, self.limit - self.sums[which]
        if rng.random() < 0.55:
            return rng.choice((0, 0, 0, 1, 3, 999, 1000))
        near = rng.choice((left // 2, left // 2 + 1, left, left + 1, left - 1, left // 3, left // self.scale, self.limit // self.scale, self.limit // self.scale, 1000, 1001))
        return max(near + rng.choice((0, 0, 0, -1, 1)) if rng.random() < 0.6 else rng.randrange(max(self.limit // self.scale, 1)), 0)

    def meter(self):
        if self.at is not None:
            self.at, self.asked = self.at + 1, False
            if self.at >= 0 and self.last is None:
                own, children, took = (self.much(0) if self.rng.random() < 0.3 else 0), (self.much(0) if self.rng.random() < 0.1 else 0), self.rng.choice((0, 5, self.much(1))) * 1000 + self.rng.choice((0, 0, 0, 1, 499, 500, 999))
                mine = self.owed if self.back else self.rng.choice((0, self.owed, self.owed // 2)) if self.begun is not None else 0
                self.owed -= mine
                if self.back:
                    took = max(took, (self.begun // 1000 + self.turns[-1].took) * 1000 - self.now)  # as little as there must have been
                    self.sums[0] += self.turns[-1].used - self.turns[-1].shared
                self.count, self.now = [self.count[0] + own, self.count[1] + children + mine], self.now + took
                self.sums = [self.sums[0] + own + children + mine, round((self.now - self.start) / 1000)]
                self.came_back()
                if self.back:
                    self.back, self.begun = False, None
        return self.count[0] / 1e6, self.count[1] / 1e6

    def held(self):
        if self.at is None or self.at < 0:  # (as it is registered)
            return None
        if self.rng.random() < 0.1:
            self.waits[self.at] = self.much(1)
        super().held()
        self.sums[1] = round((self.now - self.start) / 1000)
        return "gone" if self.rng.random() < 0.06 else None

    def bound(self):
        self.void = self.void or (self.at is not None and self.at >= 0 and self.rng.random() < 0.01)
        return super().bound()

    def call(self, *given):
        rng = self.rng
        if (none := rng.random() < 0.04) or (rng.random() < 0.5 and given[1][3].left() is None):
            how = rng.choice(("not_made", "too_late", "unbound")) if none and given[1][3].left() is not None else "not_made"
            if how != "not_made":
                given[1][3].unbegun(how == "too_late", False)
            self.turns = (*self.turns, Turn(how=how))
            self.made.append(self.turns[-1])
            return Supervised("raised", None, True, 0)
        room = max(self.limit - self.sums[0], 0)
        used = self.much(0)
        shared = rng.choice((0, 0, used, used // 2, rng.randint(0, used)))
        how = rng.choice(("raised", "not_taken", "not_let_go", "stopped", "bad", "more")) if rng.random() < self.wild else "stopped" if room <= used and rng.random() < 0.7 else "returned"
        self.turns = (*self.turns, Turn(rng.choice((0, 1, 1, 1, 2, self.budget)), how, False, None, used, None, max(self.much(1), 0), shared=shared))
        self.owed, self.begun = shared, self.now
        said = super().call(*given)
        self.back = True
        return said


def drawn(ledger, rng, seconds, budget, **more):
    return left_by(ledger, Drawn(rng, seconds, budget, **more), seconds, budget)


@pytest.mark.parametrize("seed", range(4))
def test_whatever_happens_between_the_readings_the_guard_leaves_no_doubt(ledger, seed):
    """Many calls, what they used in one stretch or in many, shared or not, at the edge of every limit: a true trial is well."""
    rng, came = random.Random(seed), {}
    for _ in range(1500):
        book = drawn(ledger, rng, rng.choice((1, 2, 60, 1799)), rng.choice((1, 2, 3, 5, 12)))
        assert amiss(book) == [], (seed, book, amiss(book))
        came[book.code] = came.get(book.code, 0) + 1
    assert set(came) >= {"completed", "hand_limit", "cpu_limit", "wall_limit", "not_held", "step_failed", "cpu_overrun", "wall_overrun", "supervisor_stopped"}, came


@pytest.mark.parametrize("seed", range(4))
def test_whatever_is_altered_in_what_happened_is_told_or_can_have_happened(ledger, seed):
    """As above for the scripts that are written out: of these too, each that is accepted the real guard leaves."""
    rng, tried, refused = random.Random(100 + seed), set(), 0
    for _ in range(60):
        book = drawn(ledger, rng, rng.choice((1, 60, 1799)), rng.choice((2, 3, 5)), wild=0.03)
        for what, other in altered(book):
            if amiss(other):
                refused += 1
            elif other not in tried:
                tried.add(other)
                assert by_the_guard(ledger, other) == other, (what, book, other, by_the_guard(ledger, other))
    assert len(tried) > 300 and refused > 3000


def spread(much, room, there, places):
    """{reading: so much of it} with no more than `room` at any, with what is `there`; or None: it does not all go in."""
    laid = {}
    for place in places:
        laid[place] = min(much, max(room - there.get(place, 0), 0))
        much -= laid[place]
    return None if much else laid


def room_for(calls, clear, limit, total, rule, between=0):
    """(the most one stretch may cost where the guard is to go on, what must go with the dearest call before, which that is)."""
    room = limit - (total if rule == "spared" else sum(whole for _, whole in calls[:clear]) + between)
    if rule != "near":
        return room, 0, None
    short, dear = limit - total + 1, max(range(clear), key=lambda number: calls[number][1], default=None)
    dearest = 0 if dear is None else calls[dear][1]
    more = short - dearest if short > max(total - (limit - room), dearest) else 0
    return room - more, more, dear


def laid_out(calls, places, clear, free, limit, total, rule, between=()):
    """One count of a trial - the processor's or the clock's - laid on the readings the guard takes, so that it goes on where it is
    to go on and ends where it is to end: ({reading: what is no call's}, {reading: what is of a call and in the children's count too}).
    `calls`: of each (what comes at once as it is back, its use). `places`: the readings of each, the last as it is back. `clear`: how
    many of them went before the last time no limit was found; `free`: the reading for all that may be used after that; `between`: those
    at which one is to go by between two calls. Where no limit was found to the end, `free` is not asked: it is all before the first call."""
    own, seen, there = {}, {}, {}

    def put(where, laid):
        for place, much in (laid or {}).items():
            where[place], there[place] = where.get(place, 0) + much, there.get(place, 0) + much
        return laid is not None

    rest, (room, more, dear) = total - sum(whole for _, whole in calls) - len(between), room_for(calls, clear, limit, total, rule, len(between))
    if rest < more or room < 1 or (more and dear is None):
        return None
    put(own, dict.fromkeys(between, 1))
    for number, ((apart, whole), where) in enumerate(zip(calls, places, strict=True)):
        bound = room if number < clear or rule == "spared" else 2**62
        there[where[-1]] = there.get(where[-1], 0) + apart
        if there[where[-1]] > bound or not put(seen, spread(whole - apart, bound, there, where[::-1])):
            return None
    if more and not put(own, spread(more, room, there, places[dear][-1:])):
        return None
    put(own, {0 if rule == "spared" else free: rest - more})  # (before the first call it is no stretch that is expected once more)
    return own, seen


def by_the_clock(took, places, clear, rule):
    """By how much the guard's clock is to go on for calls that took so long by their lines, where as little as can be is wanted:
    ([(0, so much) of each call], the readings before a call at which one more goes by). It starts at the very end of a microsecond, and
    each call ends at the very beginning of one: then it was there for one less than its line says. The microsecond the next call begins in
    has begun by then; so the guard's count is one behind the lines until it goes on by one: as well before the next call, where
    what one stretch may cost is short, as in a last one, where that is not asked any more."""
    parts, between, went = [], [], False
    for number, (lasted, where) in enumerate(zip(took, places, strict=True)):
        bound = number < clear or rule == "spared"
        if lasted and went and bound:
            between.append(where[0] - 1)
        parts.append((0, lasted if went and not bound else max(lasted - 1, 0)))
        went = went or lasted > 0
    return parts, between


def ticking(went, took, places):
    """{reading: how far that clock goes on}, in microseconds, for the guard to count so many at each (`went`)."""
    back, counted, now, on = {where[-1] for lasted, where in zip(took, places, strict=True) if lasted}, 0, 0, {}
    for at in range(max([*went, *back], default=0) + 1):
        counted += went.get(at, 0)
        then = max(counted * 1000 + (at in back), now)
        on[at], now = (then - now) / 1000, then
    return on


def months(lasting, after=0):
    """The end of a microsecond on a clock that has gone on for more than 97 days: so many microseconds and a thousandth later its seconds
    say that it was no more than so many. (Of a number of seconds that large a thousandth of a microsecond is less than the last place.)"""
    start = max(2**23 * 10**9, after // 10**9 * 10**9) + 999
    while ((start + lasting * 1000 + 1) / 1e9 - start / 1e9) * 1000 > lasting / 1000:
        start += 1000
    return start


def by_the_guard(ledger, book, total=None):
    """The closed trial the real guard leaves of a script made for this very one. Nothing of the summary's own is used: all that is asked is whether the two are the same."""
    found = None
    for script in made_for(book, total):
        try:
            found = left_by(ledger, script, book.seconds, book.budget)
        except (AssertionError, ValueError):
            continue
        if found == book:
            break
    return found


# how a last call that has no line was not begun, for each reason a trial ends by then
NOT_BEGUN = {"supervisor_failed": "no_group", "group_not_stopped": "not_gone", **dict.fromkeys(("cpu_limit", "wall_limit", "not_held", "step_failed", "cpu_overrun", "wall_overrun", "meter_failed", "usage_unknown"), "not_made")}


def made_for(book, total=None):
    """Scripts by which the guard may leave this closed trial: its last call one that trained no hand that is counted, or not; with
    as much used in all (`total`) as is said, or as little, or as much, as its milliseconds let be."""
    whole = book.ms == book.seconds * 1000 and book.booked == book.budget
    least = 0 if whole else book.ms * 1000 - 999
    totals = (total,) if total is not None else (max(least, used := sum(one[1] for one in book.calls)), max(book.ms * 1000 - 999, used), book.ms * 1000)
    for last in ("trained", "none", "idle", "untied")[:2 + 2 * bool(book.calls)]:
        for much in dict.fromkeys(totals):
            if (script := one_for(book, last, much)) is not None:
                yield script


def one_for(book, which, total):
    """The one of these whose last call is one that trained (or there was none, or none after it), one whose hands are not counted (`idle`), or
    one that had no group (`none`): there is no line of it; or the last is one in which it was seen that whose it is was another (`untied`)."""
    idle, unseen, untied = which == "idle", which == "none", which == "untied"
    code, limit, calls, last = book.code, book.seconds * 1_000_000, len(book.calls), book.calls[-1][0] if book.calls else None
    told, took = [one[1] for one in book.calls], [one[2] for one in book.calls]
    if code in ("supervisor_failed", "usage_unknown") and idle:  # its call failed, and not all it used was said with that
        told[-1] = 0
    cut, fine = last == "stopped", code in ("completed", "hand_limit", "not_held") and not unseen and not untied
    if untied and (code != "not_held" or last not in ("returned", "raised")):
        return None
    if unseen and code not in NOT_BEGUN or (code == "supervisor_failed" and which == "trained"):
        return None
    rules = "spared" if fine or (code == "wall_limit" and not cut and not unseen) else "near" if code == "cpu_limit" and not cut else "", "spared" if fine else "near" if code == "wall_limit" and not cut else ""
    lasted = max(sum(took) - 1, 0, {"wall_limit": limit, "wall_overrun": limit + 1}.get(code, 0))
    trained, full, final = calls - idle, book.hands == book.budget, calls - 1
    clear = calls if unseen else max(calls - 1, 0)
    failed = last == "raised" or untied or (code == "step_failed" and bool(calls) and not unseen)  # (it returned, and was not taken for that)
    if (total < sum(told) or trained > book.hands or (not trained and book.hands)) and not (failed and not idle and trained - 1 <= book.hands):
        return None
    of_use = [(0 if idle and number == final and code in ("supervisor_failed", "usage_unknown") else one[1] - one[3], much) for number, (one, much) in enumerate(zip(book.calls, told, strict=True))]
    of_time, between = by_the_clock(took, [[0]] * calls, clear, rules[1])  # (where in the readings is known once the hands are)
    # the hands each must have been given, for what it used to go in bit by bit
    rooms = [room_for(parts, clear, limit, much, rule, more)[0] for rule, much, parts, more in ((rules[0], total, of_use, 0), (rules[1], lasted, of_time, len(between)))]
    hands = []
    for number in range(trained):
        bound = [rule == "spared" or number < clear for rule in rules]
        needs = [-(-parts[number][1] // max(room, 1)) - 2 + (number == final and full and rule == "spared") for parts, room, rule, on in zip((of_use, of_time), rooms, rules, bound, strict=True) if on]
        hands.append(max(needs + [0 if number == final and failed and not full else 1]))
    if sum(hands) > book.hands:
        return None
    if hands:
        hands[0] += book.hands - sum(hands)
    turns, places, loose, gone, at, done = [], [], [], [], 0, 0
    how = {"bad_step": "bad", "step_overran": "more", "group_not_stopped": "group", "supervisor_failed": "fails", "usage_unknown": "fails"}
    for number, (ended, used, lasted_, shared) in enumerate(book.calls):
        mine = hands[number] if number < trained else 0
        refused = done + mine < book.budget and ("spared" in rules or number < clear or (untied and ended == "returned"))
        done += mine
        at += 1 + mine + refused
        places.append(list(range(at - mine - refused, at + 1)))
        if refused:
            (gone if untied and number == final else loose).append(at - 1)
        turns.append(Turn(mine, "not_let_go" if untied and number == final and ended == "raised" else "returned" if untied else "not_taken" if number == final and failed and ended == "returned" else how[code] if number == final and idle and code in how else ended, refused, ended, used, told[number], lasted_, shared=shared))
        at += 1  # the reading before the next call
    back = not unseen and (idle or failed or (code in ("cpu_overrun", "wall_overrun") and calls))
    end = at - bool(back)
    if unseen:
        turns.append(Turn(how=NOT_BEGUN[code]))
        end += 1 + (code != "supervisor_failed")  # what is left is asked, and it is back
    free = [end - 1 if rule == "near" and unseen else places[-1][-1] if rule == "near" and calls else end for rule in rules]
    _, between = by_the_clock(took, places, clear, rules[1])
    laid = [laid_out(parts, places, clear, one, limit, much, rule, more) for parts, one, much, rule, more in ((of_use, free[0], total, rules[0], ()), (of_time, free[1], lasted, rules[1], between))]
    if None in laid:
        return None
    (own, children), (idle_time, of_calls) = laid
    clock = ticking({at: idle_time.get(at, 0) + of_calls.get(at, 0) for at in (*idle_time, *of_calls)}, took, places)
    if code == "not_held" and not untied:
        loose.append(end - unseen)
    return Script(turns, {number: (own.get(number, 0), children.get(number, 0), clock.get(number, 0)) for number in range(end + 1)}, tuple(loose), phase=999,
                  dumb=end if code == "meter_failed" else None, dead=end if code == "usage_unknown" else None, last=end, untied=tuple(gone))


def altered(book):
    """(what was altered, the closed trial with that one thing another) - where the run's row has it too, in both. A number is made
    one more or less, nothing, the limit, half of it, and more and less by as much as each other number there is."""
    limit = book.seconds * 1000
    sizes = {1, *(one * by for one in (book.ms, limit) for by in (1, 1000)), *(much for call in book.calls for much in call[1:])}
    about = lambda now, most, *more: dict.fromkeys(one for one in (0, most, most - 1, most + 1, most // 2, most // 2 + 1, *more, *(now + by * size for size in sizes for by in (1, -1))) if one != now and one >= 0)
    hands = lambda now, *more: dict.fromkeys(one for one in (now - 1, now + 1, 0, book.budget, book.budget - 1, book.budget + 1, *more) if one != now)
    figures = {"hands": hands(book.hands), "booked": hands(book.booked), "ms": about(book.ms, limit), "budget": hands(book.budget, 1, book.hands, book.hands + 1, 1000, 1001),
               "seconds": (book.seconds - 1, book.seconds + 1, 0, 1, 1799, 1800), "state": ("completed", "stopped", "failed", "unknown", "open", "other"),
               "code": (*{code for _, code in book_judgment._WAYS}, "other")}
    for name, values in figures.items():
        yield from ((f"{name}: {value}", replace(book, **{name: value})) for value in values if value != getattr(book, name))
    for state, code in book_judgment._WAYS:  # a reason goes with its state: both
        if (state, code) != (book.state, book.code):
            yield f"reason: {code}", replace(book, state=state, code=code)
    for number, call in enumerate(book.calls):
        together = [much - sum(one[2] for one in book.calls) + call[2] + more for much in (limit * 1000, limit * 1000 + S) for more in (0, 1, 2)]  # with the others at a limit, or just beyond
        for what, place, values in (("end", 0, ("returned", "raised", "stopped", "not_started", "unknown")), ("used", 1, about(call[1], limit * 1000, book.ms * 1000)),
                                    ("took", 2, about(call[2], limit * 1000, *together)), ("shared", 3, about(call[3], call[1]))):
            for value in values:
                one = (*call[:place], value, *call[place + 1:])
                if one != call and one[3] <= one[1]:  # (more shared than used is no count of it: `overlap_unknown`)
                    yield f"call {number + 1}, {what}: {value}", replace(book, calls=(*book.calls[:number], one, *book.calls[number + 1:]))
    if book.calls:
        yield "the last line taken out", replace(book, calls=book.calls[:-1])
    for word in ("returned", "raised", "stopped"):
        yield f"a line more: {word}", replace(book, calls=(*book.calls, (word, 3, 5)))


@pytest.mark.parametrize("seconds, budget", BUDGETS)
def test_what_is_altered_is_no_book_of_the_guard_s_or_it_is_another_the_guard_leaves(ledger, seconds, budget):
    """From each book the guard leaves, one number or word another: it is refused, or the real guard, by a script made for
    it, leaves that very book. Then nothing in it says that it was altered, and nothing can be said."""
    alike, refused, tried = {}, 0, {}
    for book in left(ledger, seconds, budget):
        for what, other in altered(book):
            if amiss(other):
                refused += 1
                continue
            if other not in tried:
                tried[other] = by_the_guard(ledger, other)
            assert tried[other] == other, (what, book, other, tried[other])
            alike[what.partition(", ")[2].partition(":")[0] or what.partition(":")[0]] = alike.get(what.partition(", ")[2].partition(":")[0] or what.partition(":")[0], 0) + 1
    print(f"\n{seconds} s, {budget} hands: refused {refused}, as good as another {alike}")
    assert refused > 1000


def one_of_each(ledger, seconds=60, budget=3):
    """[(the number of a script, what the guard leaves of it), ...]: one of each reason with each end of its last call, and
    of those where that call was cut off or came back."""
    found = {}
    for number, script in enumerate(scripts(seconds, budget)):
        book = left_by(ledger, script, seconds, budget)
        found.setdefault((book.state, book.code, book.calls[-1][0] if book.calls else None, len(book.calls) > book.hands), (number, book))
    return list(found.values())


def entered(made, journal, script, seconds, budget):
    """The run `late`, by the entry itself: its trial is given a second less than it (`RESERVE_SECONDS`)."""
    changed_to(made, journal)
    book = TrialBook(made.path)
    try:
        plan = t0_entry.Plan("speed", "earlier", OTHER, "late", made.path, (DEP,), ("x",), enabled=True)
        found = t0_entry.run_t0(plan, book, "late", Budget(seconds + 1, budget), ROLES, script.step, supervisor=script, meter=script.meter, outer_meter=script.meter,
                                clock=script.clock, cores=lambda: 1, chunk=budget, with_held=script.held, with_bound=script.bound)
        (_, state, code, *_, booked, ms), = book.trials()
        (*_, run_state, ended), = book._db.execute("SELECT * FROM run").fetchall()
        lines = [json.loads(line) for *_, line in call_lines(book._db)]
        assert script.torn == []
    finally:
        book.close()
    return found, run_state, ended, Closed(state, code, found.outcome.hands, booked, ms, seconds, budget, tuple((said["ended"], said["cpu_us"], said["wall_us"], said["overlap_us"]) for said in lines))


@pytest.mark.parametrize("journal", JOURNALS)
def test_each_book_the_entry_leaves_after_each_way_out_of_the_guard_is_well_or_stopped_by_its_own_word(ledger, tmp_path, monkeypatch, journal):
    """The whole of it, by both: a run that is ended is a book with nothing missing and its balance. One of which something is
    not known is left as it is, and the book is stopped by that - and by nothing the table would say of it."""
    monkeypatch.setattr(copy_evidence, "named", lambda given: given)
    came = set()
    for number, book in one_of_each(ledger):
        (tmp_path / str(number)).mkdir()
        made = Made(tmp_path / str(number))
        ran, state, ended, left = entered(made, journal, list(scripts(60, 3))[number], 60, 3)
        assert left == book, (left, book)
        found = made.asked()
        came.add((book.code, state))
        if ended:
            assert (state, found.gaps) == ("ended", ()) and {one[4] for one in found.lines if one[2] == "0:speed:balance"} == {f"left:{ran.kind_left_ms}ms"}, (book, found.gaps)
        else:
            assert state == "pending" and ran.halted and not [one for one in found.lines if "left:" in one[4]]
            assert seen_of(made).doubts == [], (book, seen_of(made).doubts)
    assert {code for code, state in came if state == "pending"} == {"supervisor_failed", "group_not_stopped", "usage_unknown", "meter_failed"}
    assert {code for code, _ in came} == {code for _, code in book_judgment._WAYS}


def seen_of(made):
    """The one view of the book by itself."""
    return run_material._looked_at([(made.timing.stages, SimpleNamespace(joint=None))], SimpleNamespace(given=()), True)


def written(book):
    """The run `late`, its trial and its lines made to be this closed trial's, in one commit."""
    run = json.dumps([book.state, book.code, book.hands, book.ms, book.booked])
    return (("UPDATE trial SET state = ?, code = ?, budget_cpu_seconds = ?, budget_hands = ?, hands = ?, cpu_ms = ? WHERE trial_id = 'speed:late'",
             (book.state, book.code, book.seconds, book.budget, book.booked, book.ms)), ("UPDATE run SET ended = ? WHERE run_id = 'late'", (run,)),
            ("UPDATE handover SET limit_ms = ?", ((book.seconds + 1) * 1000,)), ("DELETE FROM call WHERE run_id = 'late'", ()),
            *(("INSERT INTO call VALUES ('late', ?, 'speed:late', ?)", (number, their("late", number, ended=ended, cpu_us=used, overlap_us=shared, wall_us=took)))
              for number, (ended, used, took, shared) in enumerate(book.calls, 1)), *UNSEEN)


@pytest.mark.parametrize("journal", JOURNALS)
def test_each_of_them_altered_is_told_in_the_book_itself(ledger, made, journal):
    """The same alterations, committed: what is said of the book is what the table says of it - and for one of each reason that
    is refused, and one that is not, all of what is said to both undertakings."""
    earlier(made, journal)
    changed(made, over_marked())
    whole = set()
    for _, book in one_of_each(ledger):
        for what, other in altered(book):
            if other.state == "other" or min(other.hands, other.booked, other.ms, other.seconds, other.budget) < 0:
                continue  # (no trial's at all: the book itself cannot be read as one, or its audit says so)
            changed(made, *written(other))
            seen, wrong = seen_of(made), amiss(other)
            assert seen.why is None and bool(seen.doubts) is bool(wrong), (what, other, wrong, seen.doubts, seen.why)
            if (book.state, book.code, bool(wrong)) not in whole:
                whole.add((book.state, book.code, bool(wrong)))
                found = made.asked()
                known = other.state != "unknown"
                assert bool([one for one in found.lines if "left:" in one[4] and "speed" in one[2]]) is (known and not wrong), (what, other)
                assert not wrong or not [one for one in found.lines if "left:" in one[4] or (one[3] == "held" and (one[2] in RESTS | OF_SUMS or one[2].startswith("call:late")))]
                assert (found.gaps == ()) is (known and not wrong), (what, other, found.gaps)


@pytest.mark.parametrize("journal", JOURNALS)
def test_what_a_run_cost_after_its_trial_is_within_its_limit_or_it_is_marked_over(made, journal):
    """Its limit is a second more than its trial's, to the millisecond (but for an evaluation's: below)."""
    earlier(made, journal)
    changed(made, ("UPDATE tail SET ms = ? WHERE run_id = 'late'", (61_000 - 500,)), *UNSEEN)
    assert made.asked().gaps == ()
    changed(made, ("UPDATE tail SET ms = ms + 1 WHERE run_id = 'late'", ()))
    assert ("call:late", "over_not_marked") in in_doubt(made.asked())
    changed(made, over_marked())
    assert made.asked().gaps == ()
    for limit in (60_999, 61_001, 60_000, 62_000):  # and it is the limit its trial's budget was taken from
        changed(made, ("UPDATE handover SET limit_ms = ?", (limit,)))
        assert ("call:late", "not_its_budget") in in_doubt(made.asked())


def taken_out(run, *left):
    """Every row of a run, but for those of the tables named."""
    return tuple((f"DELETE FROM {table} WHERE {'trial_id' if table == 'trial' else 'run_id'} = ?", (f"speed:{run}" if table == "trial" else run,))
                 for table in ("call", "run", "trial", "tail", "handover", "begun") if table not in left)


def balances(found):
    return [one[4] for one in found.lines if "left:" in one[4]]


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("name", ["speed-b", "run-t", "old", "zzz"])
def test_a_start_of_no_run_is_a_name_that_may_be_used_and_nothing_of_the_book_is_gone_by(made, journal, name):
    """Where a run took over another's account is written with the run's own row: without that something is gone. Alone in a
    book, and beside two runs that are well."""
    start = ("INSERT INTO begun VALUES (?, 1.5, 0.5)", (name,))
    made.booked()
    db = sqlite3.connect(made.path, isolation_level=None)
    db.execute(t0_entry._BEGUN)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    assert made.asked().gaps == ()
    changed(made, start)
    assert in_doubt(made.asked()) == ((f"call:{name}", "no_run"),)
    changed(made, ("DELETE FROM begun", ()))
    assert made.asked().gaps == ()
    earlier(made, journal)
    assert made.asked().gaps == ()
    if name != "old":
        changed(made, start)
        assert (f"call:{name}", "no_run") in in_doubt(made.asked())


def in_turn(made, *runs, before=None, seconds=61):
    """These runs by the entry itself, one after the other, on one meter: (kind, run, script) of each."""
    book, out = TrialBook(made.path), []
    try:
        for kind, run, script in runs:
            script.run_id = run
            if before is not None:
                script.count, script.now = [before.count[0] + 2_000, before.count[1]], before.now + 2_000_000  # (what is used between two runs)
            plan = t0_entry.Plan(kind, "earlier", OTHER, run, made.path, (DEP,), ("x",), enabled=True)
            out.append(t0_entry.run_t0(plan, book, run, Budget(seconds, 3), ROLES, script.step, supervisor=script, meter=script.meter, outer_meter=script.meter,
                                       clock=script.clock, cores=lambda script=script: script.cores, chunk=3, with_held=script.held))
            assert script.torn == []
            before = script
    finally:
        book.close()
    return out


def using(own=0, children=0, group=0):
    return Script((Turn(3, used=group, took=5),), {2: (own, children, 5)})


KINDS = ("speed", "speed", "cash", "speed", "speed")


@pytest.mark.parametrize("journal", JOURNALS)
def test_what_the_entry_leaves_of_runs_that_take_each_other_over_is_a_book_that_is_well(made, journal):
    """Of one share and of another, by this process's use, its children's and a group's: after
    each run nothing is missing. And none of the accounts it leaves can be of less than the meter showed."""
    changed_to(made, journal)
    runs = [(kind, f"r{number}", using(*use)) for number, (kind, use) in enumerate(zip(KINDS, ((9_000_000,), (0, 7_000_000), (5_000_000,), (3, 0, 8_000_000), (6_000_000, 1)), strict=True))]
    before = None
    for count, (_, _, script) in enumerate(runs):
        ran, = in_turn(made, runs[count], before=before)
        before, found = script, made.asked()
        assert not ran.halted and found.gaps == (), (count, ran, found.gaps)
        assert f"left:{ran.kind_left_ms}ms" in balances(found)
    seen = seen_of(made)
    assert set(seen.begun) == {"r1", "r4"} and seen.doubts == []
    booked = {run[0]: json.loads(run[9])[3] + seen.tails[run[0]][0] for run in seen.runs.values()}
    changed(made, ("UPDATE run SET ended = json_set(ended, '$[3]', 5) WHERE run_id = 'r4'", ()), ("UPDATE trial SET cpu_ms = 5 WHERE trial_id = 'speed:r4'", ()))
    assert booked["r4"] > 5_000 and ("call:r4", "less_than_measured") in in_doubt(made.asked())


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("run, left, of, word", [("d", ("begun",), "d", "no_run"), ("a", (), "b", "not_taken_over"), ("c", (), "b", "less_than_measured")])
def test_a_run_taken_out_is_told_by_what_the_runs_beside_it_say(made, journal, run, left, of, word):
    """Four runs of the entry's, of one share. The last taken out but for where it began; the first, whose account the second
    says it took over; and one between, which
    leaves the meter gone on by more than the one before was booked. Of the second that is not told: the first says no start."""
    changed_to(made, journal)
    ran = in_turn(made, *(("speed", name, using(9_000_000)) for name in "abcd"))
    assert made.asked().gaps == () and balances(made.asked())[0] == f"left:{ran[-1].kind_left_ms}ms"
    if run == "c":
        changed_to(made, "DELETE")
        with open(made.path, "rb") as file:
            whole = file.read()
        changed(made, *taken_out("b"))
        assert made.asked().gaps == ()
        with open(made.path, "wb") as file:
            file.write(whole)
        changed_to(made, journal)
    changed(made, *taken_out(run, *left))
    assert (f"call:{of}", word) in in_doubt(made.asked())


def standing(made, sql):
    changed(made, (sql, ()))
    return [one for one in in_doubt(made.asked()) if one[1] != "run_in_doubt"]


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("sql, word", [
    ("UPDATE run SET kind = 'cash', trial_id = 'cash:old' WHERE run_id = 'old'", "not_taken_over"),
    ("INSERT INTO begun VALUES ('old', 1.0, 0.25)", "not_taken_over"),
    ("UPDATE begun SET own = 1.6", "more_than_measured"), ("UPDATE begun SET own = 2.1", "not_its_reading"), ("UPDATE highest SET own = 1.9, children = 0.6", "not_its_reading"),
    ("UPDATE begun SET children = 0.6", "not_its_reading"), ("UPDATE begun SET own = -1", "not_its_reading"),
    ("UPDATE begun SET own = 9e999", "not_its_reading"), ("UPDATE highest SET own = 1.4", "not_its_reading"), ("DELETE FROM highest", "not_its_reading"),
    ("UPDATE handover SET own = 1.4", "not_its_reading"), ("UPDATE begun SET own = 0.992", "less_than_measured"), ("UPDATE begun SET own = 1.2, children = 0.29", "less_than_measured"),
])
def test_where_a_run_began_is_held_to_the_run_before_it_and_to_the_meter(made, journal, sql, word):
    earlier(made, journal)
    of = "old" if "'old', 1.0" in sql else "late"
    if "trial_id" in sql:
        changed(made, ("UPDATE trial SET trial_id = 'cash:old' WHERE trial_id = 'speed:old'", ()), ("UPDATE call SET trial_id = 'cash:old' WHERE run_id = 'old' AND chunk = 1", ()),
                ("UPDATE call SET trial_id = 'cash:old' WHERE run_id = 'old' AND chunk = 2", ()))
    assert standing(made, sql) == [(f"call:{of}", word)]


@pytest.mark.parametrize("journal", JOURNALS)
def test_what_was_booked_is_what_the_meter_went_on_by_but_for_the_rounding(made, journal):
    """A run booked 500 ms and 7 after, 5 microseconds of it by a group alone: each of the three is rounded up for itself. And the
    reading left is moved on with what is booked after (`charge_after`), which raises the highest one as well: it is never above that."""
    earlier(made, journal)
    for own, word in ((1.5, None), (1.499999, "less_than_measured"), (1.507992, None), (1.507993, "more_than_measured")):
        changed(made, ("UPDATE begun SET own = ?", (own,)))
        assert [one[1] for one in in_doubt(made.asked()) if one[1] != "run_in_doubt"] == [word] if word else made.asked().gaps == (), own
    changed(made, ("UPDATE begun SET own = 1.5", ()), ("UPDATE handover SET own = 2.106995", ()))
    assert ("call:late", "not_its_reading") in in_doubt(made.asked())
    changed(made, ("UPDATE tail SET ms = 107 WHERE run_id = 'late'", ()))
    assert ("call:late", "not_its_reading") in in_doubt(made.asked())
    changed(made, ("UPDATE highest SET own = 2.106995", ()))
    assert made.asked().gaps == ()


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("sql", ["UPDATE highest SET own = -1", "DELETE FROM begun; UPDATE highest SET own = -1", "DROP TABLE begun", "CREATE TABLE begun (run_id TEXT)"])
def test_a_meter_or_a_start_that_cannot_be_read_is_no_book_that_was_read(made, journal, sql):
    earlier(made, journal)
    if sql.startswith("CREATE"):
        changed_by(made, "DROP TABLE begun")
    changed_by(made, sql)
    found = made.asked()
    if sql.startswith("DROP"):  # as before there was such a table, or as a person who cleared the run before it leaves it
        assert found.gaps == ()
    else:
        assert not balances(found) and ("book", "book_unverifiable") in found.missing("timing")["taking_away"]


def changed_by(made, sql):
    db = sqlite3.connect(made.path, isolation_level=None)
    try:
        db.executescript(sql)
    finally:
        db.close()


@pytest.mark.parametrize("journal", JOURNALS)
def test_that_the_last_run_was_taken_out_whole_cannot_be_told(made, journal):
    """What is then there is what a person leaves who has cleared the last run (`t0_entry`): a book that is well, on which the
    entry goes on. The balance is of the runs that are there - more than there was."""
    earlier(made, journal)
    assert set(balances(made.asked())) >= {"left:7198986ms"}
    changed(made, *taken_out("late"))
    found = made.asked()
    assert found.gaps == () and "left:7199493ms" in balances(found)
    ran, = in_turn(made, ("speed", "next", using()))
    assert not ran.halted and made.asked().gaps == () and seen_of(made).begun == {}  # and the next run took over nothing


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("lost", [2, 1])
def test_a_cost_that_was_held_and_never_measured_is_not_said_to_go_over(made, journal, lost):
    """The reading after a trial is had, and what is held for it is more than the limit; the one after that is not. Whether it
    went over was never written: the book is stopped by the run that is left, and that is all that is said of it."""
    changed_to(made, journal)
    script = using(19_000_000)
    real, seen = script.meter, []

    def meter():
        got = real()
        if script.at is not None and script.at > 5:
            seen.append(got)
            return (None, None) if len(seen) >= lost else (got[0] + 45, got[1])
        return got

    script.meter = meter
    ran, = in_turn(made, ("speed", "late", script))
    seen = seen_of(made)
    assert ran.halted and seen.tails["late"][1:] == (0, 1) and (seen.tails["late"][0] == 45_000 or lost == 1)
    assert seen.doubts == [] and set(seen.stops) == {"run_left", "halted"}
    found = made.asked()
    assert not found.complete and not balances(found) and not [one for one in found.gaps if one[4] in ("calls_in_doubt", "run_in_doubt", "over_not_marked")]


def left_unread(script, last=5):
    """The machine, but that the first reading after its trial, whose last is this, is the last its meter gives."""
    real, seen = script.meter, []

    def meter():
        got = real()
        if script.at is not None and script.at > last:
            seen.append(got)
            return (None, None) if len(seen) > 1 else got
        return got

    script.meter = meter
    return script


# What a person does who clears a run that is held: what is held is kept (or `ms`), and the notes go.
def cleared_by_hand(run, over=0):
    return (("UPDATE run SET state = 'cleared' WHERE run_id = ?", (run,)), ("UPDATE tail SET held = 0, over = ? WHERE run_id = ?", (over, run)), ("DELETE FROM handover", ()), ("DELETE FROM anomaly", ()))


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("kinds", [("speed", "speed", "speed"), ("cash", "speed", "speed"), ("cash", "cash", "speed")], ids="-".join)
@pytest.mark.parametrize("use", [(9 * 10**6,), (0, 0, 9 * 10**6), (0,)], ids=["own", "group", "none"])
def test_what_was_held_for_a_run_and_kept_by_the_person_who_cleared_it_is_no_measure(made, journal, kinds, use):
    """All that was left of its limit is charged; that the meter shows less is no contradiction, whatever runs come after. By any other
    number it was measured, and is held to that."""
    changed_to(made, journal)
    first, second = using(3_000_000), left_unread(using(*use))
    _, ran = in_turn(made, ("speed", "r0", first), ("speed", "r1", second))
    kept = 61_000 - ran.outcome.cpu_ms
    assert ran.halted and seen_of(made).tails["r1"] == (kept, 0, 1)
    changed(made, *cleared_by_hand("r1"))
    assert made.asked().gaps == () and balances(made.asked())[0] == "left:7136000ms"
    before = second
    for number, kind in enumerate(kinds, 2):
        script = using(500)
        ran, = in_turn(made, (kind, f"r{number}", script), before=before)
        found, before = made.asked(), script
        assert not ran.halted and found.gaps == () and f"left:{ran.kind_left_ms}ms" in balances(found), in_doubt(found)
    tail = lambda ms, over=0: (("UPDATE tail SET ms = ?, over = ? WHERE run_id = 'r1'", (ms, over)),)
    for ms, over in ((kept - 1, 0), (kept + 1, 1)):
        assert ("call:r1", "more_than_measured") in both_ways(made, tail(ms, over), *tail(kept))
    assert ("call:r1", "over_not_marked") in both_ways(made, tail(kept + 1), *tail(kept))


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_run_that_was_taken_over_was_measured_whatever_is_booked_for_it(made, journal):
    changed_to(made, journal)
    in_turn(made, ("speed", "r0", using(3_000_000)), ("speed", "r1", using(9_000_000)), ("speed", "r2", using(500)))
    tail = lambda run, ms: (("UPDATE tail SET ms = ? WHERE run_id = ?", (ms, run)),)
    assert made.asked().gaps == ()
    for run, ms in (("r1", 9_002), ("r2", 3)):  # (and so was the last, by the reading it left)
        assert both_ways(made, tail(run, 61_000 - ms), *tail(run, 0)) == [(f"call:{run}", "more_than_measured")]


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_run_refused_that_was_only_held_is_no_measure_either(made, journal):
    """No trial says its limit, and no reading left does: it is whole seconds."""
    changed_to(made, journal)
    script = using()
    script.cores, script.dead = None, 1
    _, ran = in_turn(made, ("speed", "r0", using(3_000)), ("speed", "r1", script))
    assert (ran.outcome.code, ran.halted, seen_of(made).tails["r1"]) == ("cores_unbound", True, (61_000, 0, 1))
    changed(made, *cleared_by_hand("r1"))
    script.dead = None
    in_turn(made, ("cash", "r2", using(500)), ("cash", "r3", using(500)), before=script)
    assert made.asked().gaps == () and balances(made.asked())[0] == "left:7138997ms"
    tail = lambda ms: (("UPDATE tail SET ms = ? WHERE run_id = 'r1'", (ms,)),)
    for ms in (60_999, 61_001, 9_999):
        assert ("call:r1", "more_than_measured") in both_ways(made, tail(ms), *tail(61_000)), ms


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_run_whose_own_numbers_go_over_is_to_be_marked_so_by_who_clears_it(made, journal):
    """Where only something is held the entry says nothing of that. In the cleared row it is said, or it is missing."""
    changed_to(made, journal)
    ran, = in_turn(made, ("speed", "r0", left_unread(using(62_000_000), 3)))
    assert (ran.outcome.code, ran.outcome.cpu_ms, seen_of(made).tails["r0"]) == ("cpu_overrun", 62_000, (0, 0, 1))
    changed(made, *cleared_by_hand("r0"))
    assert in_doubt(made.asked()) == (("call:r0:1", "run_in_doubt"), ("call:r0", "over_not_marked"))
    changed(made, ("UPDATE tail SET over = 1", ()))
    assert made.asked().gaps == ()


def refused_run(made, journal):
    """A run of three seconds whose cores were not bound: it was refused before it had a trial, and cost two."""
    changed_to(made, journal)
    script = Script(costs={0: (2_000_000, 0, 5)})
    script.cores = None
    ran, = in_turn(made, ("speed", "r0", script), seconds=3)
    assert (ran.outcome.code, ran.halted, seen_of(made).left["r0"][1], seen_of(made).tails["r0"]) == ("cores_unbound", False, 3_000, (2_000, 0, 2)) and made.asked().gaps == ()
    return script


@pytest.mark.parametrize("journal", JOURNALS)
def test_the_limit_a_refused_run_leaves_is_one_that_a_run_is_given(made, journal):
    script, limit = refused_run(made, journal), lambda ms: (("UPDATE handover SET limit_ms = ?", (ms,)),)
    for ms in (1, 1_000, 1_999, 2_001, 2_500, 3_001, 1_800_001, 1_801_000):
        assert both_ways(made, limit(ms), *limit(3_000)) == [("call:r0", "not_its_budget"), ("call:r0", "no_line")], ms
    for ms in (2_000, 1_800_000):  # (as many others can have been given)
        changed(made, *limit(ms))
        assert made.asked().gaps == ()
    changed(made, *limit(3_000))
    book = TrialBook(made.path)
    try:
        assert t0_entry.charge_after(book, "r0", lambda: ((script.count[0] + 5_000_000) / 1e6, script.count[1] / 1e6)) == (5_000, True)
    finally:
        book.close()
    over = lambda now, ms: (("UPDATE tail SET over = ?", (now,)), *limit(ms))
    assert both_ways(made, over(0, 3_000), *over(1, 3_000))[0] == ("call:r0", "over_not_marked")
    assert both_ways(made, over(0, 7_001), *over(1, 3_000))[0] == ("call:r0", "not_its_budget")


# (accepted, and what of it is not) - each at the edge of one rule, by itself
def edge(state, code, hands, booked, ms, *calls):
    return Closed(state, code, hands, booked, ms, 60, 3, calls)


EDGES = {
    "an idle call is seen twice": (edge("completed", "completed", 0, 0, 40_000, ("returned", 40_000_000, 5, 40_000_000)), {"calls": (("returned", 40_000_001, 5, 40_000_001),), "ms": 40_001}, "not_its_charge"),
    "near by what was used after": (Closed("stopped", "cpu_limit", 3, 3, 40_001, 60, 5, (("returned", 40_000_000, 5, 40_000_000), ("returned", 0, 5))), {"ms": 40_000}, "not_its_charge"),
    "nothing at the last reading": (edge("stopped", "cpu_limit", 2, 2, 30_001, ("returned", 15_000_000), ("returned", 1_998), ("returned", 0)),
                                    {"calls": (("returned", 15_000_000), ("returned", 1_999), ("returned", 0))}, "not_its_charge"),
    "a microsecond of each call": (edge("failed", "step_failed", 1, 1, 5, ("raised", 5, 60_000_001)), {"calls": (("raised", 5, 60_000_002),)}, "not_its_time"),
    # the calls of one clock: a microsecond for all of them, whichever has it, and as a trial ends in each way there is
    "a microsecond of two calls": (edge("stopped", "cpu_limit", 2, 2, 60_000, ("returned", 20_000_000, 20_000_000), ("returned", 40_000_000, 40_000_001)),
                                   {"calls": (("returned", 20_000_000, 20_000_001), ("returned", 40_000_000, 40_000_001))}, "not_its_time"),
    "a microsecond of three": (edge("stopped", "cpu_limit", 3, 3, 60_000, ("returned", 18_000_000, 18_000_001), ("returned", 18_000_000, 18_000_000), ("returned", 24_000_000, 24_000_000)),
                               {"calls": (("returned", 18_000_000, 18_000_001), ("returned", 18_000_000, 18_000_000), ("returned", 24_000_000, 24_000_001))}, "not_its_time"),
    "by the clock's own limit": (edge("stopped", "wall_limit", 2, 2, 5, ("returned", 0, 20_000_000), ("returned", 0, 40_000_001)), {"calls": (("returned", 0, 20_000_000), ("returned", 0, 40_000_002))}, "not_its_time"),
    "cut off at the limit": (edge("stopped", "wall_limit", 1, 3, 60_000, ("returned", 0, 20_000_000), ("stopped", 0, 40_000_001)), {"calls": (("returned", 0, 20_000_001), ("stopped", 0, 40_000_001))}, "not_its_time"),
    "cut off before it": (edge("failed", "supervisor_stopped", 1, 3, 60_000, ("returned", 0, 20_000_000), ("stopped", 0, 40_000_000)), {"calls": (("returned", 0, 20_000_001), ("stopped", 0, 40_000_000))}, "not_its_time"),
    # three stretches of the one call, of no more than was left at the end: a microsecond of another leaves less
    "what one stretch may cost": (edge("completed", "completed", 1, 1, 5, ("returned", 0, 45_000_000), ("returned", 0, 1)), {"calls": (("returned", 0, 45_000_001), ("returned", 0, 1))}, "not_its_time"),
    "and that before a last call": (edge("failed", "wall_overrun", 3, 3, 5, ("returned", 0, 25_714_286), ("returned", 0, 25_714_286), ("returned", 0, 60_000_000)),
                                    {"calls": (("returned", 0, 25_714_286), ("returned", 0, 25_714_287), ("returned", 0, 60_000_000))}, "not_its_time"),
    "a call of no time has none": (edge("stopped", "cpu_limit", 3, 3, 60_000, ("returned", 20_000_000, 20_000_000), ("returned", 0, 0), ("returned", 40_000_000, 40_000_001)),
                                   {"calls": (("returned", 20_000_000, 20_000_000), ("returned", 0, 1), ("returned", 40_000_000, 40_000_001))}, "not_its_time"),
    # each clock alone would do with four hands - three to the one call, one to the other - but not with the same four
    "the same hands by both clocks": (Closed("completed", "completed", 6, 6, 50_000, 60, 10, (("returned", 50_000_000, 5, 50_000_000), ("returned", 0, 49_900_000), ("returned", 0, 5))),
                                      {"hands": 5, "booked": 5}, "not_its_time"),
}


@pytest.mark.parametrize("what", EDGES)
def test_the_edge_of_a_rule_is_the_guard_s_own(ledger, what):
    book, change, word = EDGES[what]
    assert amiss(book) == [] and by_the_guard(ledger, book) == book
    assert amiss(replace(book, **change)) == [(None, word)] and by_the_guard(ledger, replace(book, **change)) != replace(book, **change)


@pytest.mark.parametrize("booked, ms", [(1, 0), (0, 1), (3, 60_000)])
def test_a_trial_that_is_open_has_nothing_booked(booked, ms):
    trial = lambda booked, ms: ("speed:late", "open", "open", 60, 3, booked, ms)
    assert book_judgment._closing(trial(0, 0), None, {}) == [] and book_judgment._closing(trial(booked, ms), None, {}) == [(None, "no_such_end")]


def test_what_a_run_says_is_what_its_own_state_and_its_trial_let_it_say():
    run = lambda state, ended: ("late", "earlier", OTHER, "speed", 0, "[]", "[]", "speed:late", state, ended)
    trial, done, off = ("speed:late", "stopped", "hand_limit", 60, 2, 2, 500), '["stopped","hand_limit",2,500,2]', '["refused","quota_exhausted",0,0,0]'
    account = book_judgment._account
    assert account(run("pending", ""), trial, None, None) is None and account(run("ended", done), trial, None, 61_000) is None
    for state, ended in (("pending", done), ("pending", " "), ("ended", ""), ("cleared", "")):
        assert account(run(state, ended), trial, None, None) == "run_says_another"
    assert account(run("ended", off), None, (7, 0, 2), 61_000) is None
    for figures in ("1,0,0", "0,1,0", "0,0,1"):
        assert account(run("ended", off.replace("0,0,0", figures)), None, None, None) == "no_trial"
    # what a refused run cost is held to the limit it left, as another's is
    for spare in (0, 999):
        assert account(run("ended", off), None, (61_000 + spare, 0, 2), 61_000, spare) is None and account(run("ended", off), None, (61_001 + spare, 0, 2), 61_000, spare) == "over_not_marked"
    assert account(run("ended", off), None, (1_800_000, 0, 2), 1_800_000) is None and account(run("ended", off), None, (1_800_001, 0, 2), 1_800_000) == "over_not_marked"
    assert account(run("ended", off), None, (62_000, 1, 2), 61_000) is account(run("ended", off), None, (62_000, 0, 1), 61_000) is None
    for seconds, word in ((1799, None), (1800, "not_its_budget"), (0, "not_its_budget")):  # of the most a run is given, one second is not its trial's
        assert account(run("ended", done), (*trial[:3], seconds, *trial[4:]), None, None) == word


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("code", ["call_unrecorded", "call_on_record"])
def test_a_trial_whose_records_were_not_its_calls_is_still_charged_as_one_that_ended_well(made, journal, code):
    earlier(made, journal)
    for ms, wrong in ((500, False), (60_000, False), (60_001, True)):
        changed(made, *closed_as("failed", code, 2, "returned", cpu_ms=ms, budget=3, booked=3 if ms == 60_000 else 2), over_marked())
        assert (("call:late", "not_its_charge") in in_doubt(made.asked())) is wrong, ms


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("code", ["call_unrecorded", "call_on_record"])
def test_such_a_trial_is_held_to_the_meter_and_its_lines_are_not(made, journal, code):
    """What its records say is not known to be of its calls. What this process and its children used is: 499995 microseconds and more."""
    earlier(made, journal)
    closed = lambda ms: closed_as("failed", code, 2, "returned", cpu_ms=ms, budget=3, booked=2)[:-len(UNSEEN)]
    only = {("call:late", code), ("call:late:1", code)}
    changed(made, *closed(500))
    assert set(in_doubt(made.asked())) == only
    changed(made, line_of("late", 1, cpu_us=400_000, overlap_us=400_000))  # (more than the children's count rose by, were it one of its calls)
    assert set(in_doubt(made.asked())) == only
    changed(made, *closed(499))
    assert set(in_doubt(made.asked())) == only | {("call:late", "not_its_charge")}


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("statement, word", [(line_of("late", 1, ended="stopped"), "calls_in_doubt"), (line_of("old", 1, exit="unsaid"), "use_in_doubt")])
def test_what_is_booked_of_a_call_on_record_is_not_gone_by_where_the_book_is_in_doubt(made, journal, statement, word):
    stage = made.timing.stages[0]
    stage.supervisor.records.append({"task": stage.plan.task, "version": stage.plan.version, "run_id": "speed-a", "ended": "returned", "cpu_us": 5, "least_cpu_us": 5, "wall_us": 7,
                                     "group_gone": True})
    earlier(made, journal)
    given = (Earlier("speed", stage.plan.task, stage.plan.version, "speed-a", 5, True, stage.plan.depends_on, stage.plan.inputs, source="a fixture"),)
    said = lambda: {one[2]: one[3:5] for one in material(made.timing, made.trial, given, made.source, CLEAR, True).lines if one[0] == "timing" and one[2].endswith(":reclaimed")}
    assert said()["0:reclaimed"][0] == said()["1:reclaimed"][0] == "held"
    changed(made, statement)
    assert said()["0:reclaimed"] == ("gap", word) and said()["1:reclaimed"][0] == "held"  # (of no call no book was asked)


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("left", [("trial",), ("trial", "tail"), ("tail",), ("handover",), ("tail", "handover"), ("run",), ("run", "trial", "handover")], ids="-".join)
def test_what_is_left_of_a_run_without_the_rest_of_it_leaves_no_balance(made, journal, left):
    """Not only a line of a call: a trial, a cost or a reading of a run that is not there, or a run without its own."""
    earlier(made, journal)
    changed(made, *((f"DELETE FROM {table} WHERE {'trial_id' if table == 'trial' else 'run_id'} = ?", ("speed:late" if table == "trial" else "late",))
                    for table in ("call", "run", "trial", "tail", "handover") if table not in left))
    found = made.asked()
    assert not found.complete and not [one for one in found.lines if "left:" in one[4]]
    assert not [one for one in found.lines if one[3] == "held" and one[2] in RESTS | OF_SUMS], left


def test_what_is_used_after_the_clock_left_no_room_for_a_call_may_come_to_the_whole_limit(ledger):
    """What is left is asked, and the clock leaves none: no group is made. By the reading after it the processor's time is at its limit, and it is the
    clock's all the same. Of a call that was begun with so little left the use would not have gone into its two stretches."""
    turns = Turn(1, used=5_000, took=5, seen=True), Turn(how="not_made")
    book = left_by(ledger, Script(turns, {2: (0, 5_000, 5), 4: (0, 0, 40 * S), 5: (60 * S - 5_000, 0, 3)}), 60, 3)
    assert (book.code, book.ms, len(book.calls)) == ("wall_limit", 60_000, 1) and amiss(book) == []
    assert amiss(replace(book, code="not_held", state="failed")) == [] and amiss(replace(book, code="hand_limit")) != []


@pytest.mark.parametrize("which", [book_judgment.NO_MORE, book_judgment.UNSEEN])
def test_before_any_call_only_the_limit_itself_is_near(which):
    """There was no stretch yet that is expected once more: none is stopped a microsecond before it - but for a call that is not made, whose
    stretch began as it was asked for."""
    near = lambda most, which=which: book_judgment._reached(book_judgment.NEAR, 0, most, [], (which,), False, S)
    assert near(S) == [] and near(S - 1) == (None if which == book_judgment.NO_MORE else [])


@pytest.mark.parametrize("budget", [3, 5])
@pytest.mark.parametrize("each", [(3,), (1, 2), (1, 1, 1)])
def test_the_most_that_can_be_used_with_no_limit_reached_is_what_the_guard_lets_be_used(ledger, each, budget):
    """The same at every reading there can be of a call, as much as can be with one more like it left: the guard goes on, and a
    millisecond more it cannot have booked. With all the hands given a last call asks for no permit that is refused. What went by before the
    first call is no such stretch, and can be all but the last microsecond; after it began it is one."""
    full = sum(each) == budget
    turns, loose, inside, at = [], [], [], 0
    for number, hands in enumerate(each, 1):
        refused = not (full and number == len(each))
        inside += range(at + 1, at + hands + refused + 2)
        turns.append(Turn(hands, refused=refused, used=(hands + refused + 1) * S, seen=True))
        at += hands + refused + 2
        if refused:
            loose.append(at - 2)  # the permit refused: what it is held to does not stand, for that one moment
    last = () if full else (at,)
    book = left_by(ledger, Script(turns, {number: (0, S, 0) for number in inside}, (*loose, *last)), len(inside) + 1, budget)
    assert (book.code, book.hands, book.ms) == ("hand_limit" if full else "not_held", sum(each), len(inside) * 1000) and amiss(book) == []
    dearer = [replace(book, ms=book.ms + 1, calls=tuple((ended, used + (number == at), took, shared + (number == at)) for number, (ended, used, took, shared) in enumerate(book.calls))) for at in range(len(each))]
    if full:
        assert [amiss(one) for one in dearer] == [[(None, "not_its_charge")]] * len(each)
    else:  # (unless whose it is was another as the last permit was asked for: that is no limit's matter, and no other stretch is waited for)
        assert [amiss(one) for one in dearer] == [[]] * len(each) and all(by_the_guard(ledger, one) == one for one in dearer)
        assert amiss(replace(book, ms=book.seconds * 1000 + 1000)) == [(None, "not_its_charge")]  # (it is within the limit all the same)
    more = replace(book, ms=book.ms + 1)  # (by what is no call's: where one more was not begun, after it was seen that it was not to be)
    assert amiss(more) == [(None, "not_its_charge")] if full else by_the_guard(ledger, more) == more and amiss(more) == []
    for at, code in ((0, book.code), (1, "cpu_limit")):
        book = left_by(ledger, Script([replace(turn, used=0) for turn in turns], {at: (60 * S - 1, 0, 0)}, (*loose, *last)), 60, budget)
        assert (book.code, book.ms) == (code, 60_000) and amiss(book) == []


def test_no_more_is_booked_than_the_guard_can_count():
    """Of what is not a number it can hold (`_MOST`) the guard makes no usage: and then it books the budget."""
    book = Closed("failed", "step_overran", 0, 3, trial_guard._MOST // 1000, 60, 3, (("returned", 3, 5),))
    assert amiss(book) == [] and amiss(replace(book, ms=book.ms + 1)) == [(None, "not_its_charge")]


# ------------------------------------------------------ what the meter, the lines and the charge are to each other


S = 1_000_000


def both_ways(made, change, *back):
    """What is said of the book with the change, and with it taken back again: a doubt, the same to both undertakings, and no
    balance; and nothing missing."""
    changed(made, *change)
    found = [one for one in in_doubt(made.asked()) if one[1] != "run_in_doubt"]
    changed(made, *back)
    assert made.asked().gaps == ()
    return found


def charged(run, now):
    """The milliseconds of a trial, in its row and in its run's word for it."""
    return tuple((sql, (now, *((run,) if "json" in sql else (f"speed:{run}",)))) for sql in (
        "UPDATE run SET ended = json_set(ended, '$[3]', ?) WHERE run_id = ?", "UPDATE trial SET cpu_ms = ? WHERE trial_id = ?"))


@pytest.mark.parametrize("journal", JOURNALS)
def test_two_calls_that_shared_the_use_leave_no_stretch_dear_enough_for_a_stop(made, journal):
    """39751 ms and once more the 20251 that the one stretch can have cost are more than the limit; 39750 and 20250 are not:
    the same script with a millisecond less goes on to a third call."""
    script = lambda first, own: Script((Turn(1, used=first, took=20 * S), Turn(1, used=19_500_000, took=20 * S)), {2: (0, 0, 20 * S), 5: (own, 0, 20 * S)})
    ran, *_, book = entered(made, journal, script(19_500_000, 751_000), 60, 3)
    assert (book.code, book.hands, book.ms, len(book.calls), ran.outside_ms) == ("cpu_limit", 2, 39_751, 2, 0) and made.asked().gaps == ()
    assert balances(made.asked())[0] == "left:7160249ms"
    for ms in (39_750, 39_000):
        assert both_ways(made, charged("late", ms), *charged("late", 39_751)) == [("call:late", "not_its_charge")]


@pytest.mark.parametrize("journal", JOURNALS)
def test_the_same_with_a_first_call_that_used_less_is_a_stop_and_its_line_alone_altered_is_told(made, journal, tmp_path, monkeypatch):
    turns = lambda first: (Turn(1, used=first, took=20 * S), Turn(1, used=19_500_000, took=20 * S))
    _, _, _, book = entered(made, journal, Script(turns(19_499_000), {2: (0, 0, 20 * S), 5: (751_000, 0, 20 * S)}), 60, 3)
    assert (book.code, book.hands, book.ms) == ("cpu_limit", 2, 39_750) and made.asked().gaps == ()
    line = lambda used: (("UPDATE call SET line = ? WHERE run_id = 'late' AND chunk = 1", (their("late", 1, cpu_us=used, wall_us=20 * S),)),)
    assert both_ways(made, line(19_500_000), *line(19_499_000)) == [("call:late", "not_its_charge")]
    (tmp_path / "again").mkdir()
    made = Made(tmp_path / "again")
    *_, book = entered(made, journal, Script(turns(19_500_000), {2: (0, 0, 20 * S), 5: (750_000, 0, 20 * S)}), 60, 3)
    assert (book.code, book.hands, book.ms, len(book.calls)) == ("completed", 2, 39_750, 3)


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_use_that_reached_the_limit_stops_whatever_one_stretch_cost(made, journal):
    """By many small ones, each of which would have gone in once more until the last: the sum itself is there."""
    *_, book = entered(made, journal, Script((Turn(1, used=29 * S, took=5), Turn(1, used=29 * S, took=5)), {2: (0, 0, 5), 5: (2 * S, 0, 5)}), 60, 3)
    assert (book.code, book.ms) == ("cpu_limit", 60_000) and made.asked().gaps == ()


def handed_over(made, journal):
    """Two runs of one share, the second by what its own process used a little and its group the most: 9000 ms, and 9002."""
    changed_to(made, journal)
    script = lambda own, group: Script((Turn(3, used=group, took=10 * S),), {2: (own, 0, 10 * S)})
    first, second = in_turn(made, ("speed", "old", script(9 * S, 0)), ("speed", "late", script(S, 8 * S)))
    assert (first.outcome.cpu_ms, second.outcome.cpu_ms, second.outside_ms, second.kind_left_ms) == (9_000, 9_002, 0, 7_181_998)
    return second


@pytest.mark.parametrize("journal", JOURNALS)
def test_what_the_meter_and_the_groups_show_together_is_what_was_charged(made, journal):
    handed_over(made, journal)
    assert made.asked().gaps == () and "left:7181998ms" in balances(made.asked())
    line = lambda used: ("UPDATE call SET line = ? WHERE run_id = 'late'", (their("late", 1, cpu_us=used, wall_us=10 * S),))
    assert both_ways(made, (line(8_001_000),), line(8 * S)) == [("call:late", "less_than_measured")]
    for ms in (9_001, 8_000):
        assert both_ways(made, charged("late", ms), *charged("late", 9_002)) == [("call:late", "less_than_measured")]
    for change in ((line(7_999_000),), charged("late", 9_003)):  # and no less was charged than that either
        assert both_ways(made, change, line(8 * S), *charged("late", 9_002)) == [("call:late", "more_than_measured")]


def shared_out(own, children, group, shared):
    """A run whose process used so many milliseconds of its own, its children so many, and its group so many, of which
    so many are in the children's count too. Two of its own are gone by as it begins (`in_turn`), but for the first run."""
    return Script((Turn(3, used=group * 1000, shared=shared * 1000, took=S),), {2: (own * 1000 - 2000, children * 1000, S)})


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("own, children, group, shared, ms", [(100, 300, 500, 200, 700), (100, 300, 500, 0, 900), (100, 500, 500, 500, 600), (2, 0, 500, 0, 502), (100, 300, 0, 0, 400)])
def test_what_both_counts_have_is_charged_once(made, journal, own, children, group, shared, ms):
    """None of a group's use in the children's count, a part of it, all of it: the charge is the two counts and what the line says
    that neither shows - in the last run by what it left, and in the one before by where the last began."""
    changed_to(made, journal)
    part = own, children, group, shared
    _, one, two = in_turn(made, ("speed", "old", shared_out(7, 0, 0, 0)), ("speed", "mid", shared_out(*part)), ("speed", "late", shared_out(*part)))
    assert (one.outcome.cpu_ms, two.outcome.cpu_ms) == (ms, ms) and made.asked().gaps == () and balances(made.asked())[0] == f"left:{7_200_000 - 5 - 2 * ms}ms"
    line = lambda run, used, over: (("UPDATE call SET line = ? WHERE run_id = ?", (their(run, 1, cpu_us=used, overlap_us=over, wall_us=S), run)),)
    for run in ("mid", "late"):
        was = line(run, group * 1000, shared * 1000)
        assert both_ways(made, charged(run, ms - 1), *charged(run, ms)) == [(f"call:{run}", "less_than_measured")]
        assert both_ways(made, charged(run, ms + 1), *charged(run, ms)) == [(f"call:{run}", "more_than_measured")]
        assert both_ways(made, line(run, group * 1000 + 1000, shared * 1000), *was)[0][0] == f"call:{run}"
        if shared:
            assert both_ways(made, line(run, group * 1000, shared * 1000 - 1000), *was) == [(f"call:{run}", "less_than_measured")]
        if shared < group and children > shared:
            assert both_ways(made, line(run, group * 1000, shared * 1000 + 1000), *was) == [(f"call:{run}", "more_than_measured")]
        if children < group:  # more of it than that count rose by
            assert both_ways(made, line(run, group * 1000, children * 1000 + 1), *was) == [(f"call:{run}", "more_shared_than_measured")]


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_group_that_shares_more_than_the_children_s_count_rose_by_has_no_use_that_is_known(made, journal):
    """The guard makes no sum of it: the budget is booked, the run waits for a person, and the book is stopped by its own word."""
    changed_to(made, journal)
    ran, = in_turn(made, ("speed", "late", shared_out(100, 300, 500, 301)))
    assert (ran.outcome.code, ran.outcome.cpu_ms, ran.halted) == ("usage_unknown", LIMIT_MS, True)
    found = made.asked()
    assert found.complete is False and balances(found) == [] and not [one for one in found.gaps if one[4] in ("more_shared_than_measured", "less_than_measured", "more_than_measured")]


@pytest.mark.parametrize("journal", JOURNALS)
def test_what_is_booked_after_a_trial_is_not_the_trial_s(made, journal):
    """The meter goes on after the trial, and `charge_after` books that - each time rounded up: the trial's part is what is left. As
    long as it is only held, or not known, or a run is not ended, nothing is worked out by it."""
    changed_to(made, journal)
    script = shared_out(100, 300, 500, 200)
    in_turn(made, ("speed", "old", shared_out(7, 0, 0, 0)), ("speed", "late", script))
    book = TrialBook(made.path)
    try:
        for own, children in ((1_500, 0), (0, 1), (2_000, 3_000)):  # 2 ms, 1 ms, 5 ms
            script.count = [script.count[0] + own, script.count[1] + children]
            assert t0_entry.charge_after(book, "late", lambda: (script.count[0] / 1e6, script.count[1] / 1e6)) is not None
    finally:
        book.close()
    tail = lambda ms, held=2: (("UPDATE tail SET ms = ?, held = ? WHERE run_id = 'late'", (ms, held)),)
    assert made.asked().gaps == () and balances(made.asked())[0] == f"left:{7_200_000 - 5 - 700 - 8}ms"
    assert both_ways(made, tail(6), *tail(8)) == [("call:late", "less_than_measured")]
    changed(made, *tail(7_500))  # (it can have been that many bookings of a microsecond, and the trial's part 699001 microseconds)
    assert made.asked().gaps == ()
    assert both_ways(made, tail(7_501), *tail(8)) == [("call:late", "more_than_measured")]
    changed(made, *charged("late", 699))  # (and 699 and 8 milliseconds are as much as the 706501 microseconds there are)
    assert made.asked().gaps == ()
    assert both_ways(made, charged("late", 698), *charged("late", 700)) == [("call:late", "less_than_measured")]
    changed(made, *charged("late", 707))  # (or with eight bookings of a microsecond the trial had all but those)
    assert made.asked().gaps == ()
    assert both_ways(made, charged("late", 708), *charged("late", 700)) == [("call:late", "more_than_measured")]
    changed(made, *tail(6, 1), *charged("late", 698))  # only held: it is the book itself that says no more is known
    assert not [one for one in made.asked().gaps if "measured" in one[4] or one[4] == "not_its_reading"] and balances(made.asked()) == []


@pytest.mark.parametrize("journal", JOURNALS)
def test_runs_that_are_not_measured_each_for_itself_used_no_more_than_the_meter_shows_for_all(made, journal):
    """Between two readings of one share a run of another that took nothing over: which of them used what is not known, but together it was
    no more. Less is no contradiction there: what a person clears is not always booked."""
    changed_to(made, journal)
    part = 100, 300, 500, 200
    in_turn(made, ("speed", "old", shared_out(102, *part[1:])), ("cash", "other", shared_out(*part)), ("cash", "late", shared_out(*part)))
    assert made.asked().gaps == ()
    assert whole_of(made, "SELECT own, children FROM begun") == [(5.2, 2.6)]  # (from 5 and 2 seconds: that these were there before the first is not written)
    moved = lambda own, children: tuple((f"UPDATE {table} SET own = ?, children = ?", (own + more, children + 3 * more)) for table, more in (("begun", 0), ("handover", 0.1), ("highest", 0.1)))
    assert both_ways(made, moved(0.2, 0.41), *moved(5.2, 2.6)) == [("call:old", "more_than_measured"), ("call:other", "more_than_measured")]
    assert both_ways(made, moved(5.2, 0.39), *moved(5.2, 2.6)) == [("call:old", "more_shared_than_measured"), ("call:other", "more_shared_than_measured")]


@pytest.mark.parametrize("journal", JOURNALS)
def test_what_was_used_before_a_last_run_that_was_cleared_is_held_to_the_highest_reading(made, journal):
    """It left no reading of its own; but the highest was raised as it was registered."""
    changed_to(made, journal)
    in_turn(made, ("speed", "r0", using(3_000_000)), ("speed", "r1", using(6_000_000)), ("cash", "r2", using(1_000)))
    changed(made, *cleared_by_hand("r2"))
    assert made.asked().gaps == () and seen_of(made).left == {}
    for ms in (6_006, 9_000):  # (three milliseconds can have been what was used in `r2`, and before it)
        assert both_ways(made, charged("r1", ms), *charged("r1", 6_002)) == [("call:r1", "more_than_measured")]


def one_after_another(*took, early=0, **more):
    """Calls of a hand each that use a minute together and took so long by their lines, with nothing between them. `early`: 1 where the
    guard's clock starts at the end of a microsecond and the last call ends as another begins: it counts one less than the lines."""
    used = (*(one * S for one in {2: (20, 40), 3: (18, 18, 24)}[len(took)]),)
    costs = {2 + 3 * number: (0, 0, one - (0.999 if early and number == 0 else 0)) for number, one in enumerate(took)}
    return Script(tuple(Turn(1, used=much, took=one) for much, one in zip(used, took, strict=True)), costs, phase=999 * early, **more)


def lines_of(book, *took):
    return tuple(("UPDATE call SET line = ? WHERE run_id = 'late' AND chunk = ?", (their("late", number, cpu_us=one[1], wall_us=much), number))
                 for number, (one, much) in enumerate(zip(book.calls, took, strict=True), 1))


def the_book(made):
    return [whole_of(made, f"SELECT * FROM {table} ORDER BY rowid") for table in ("run", "trial", "call", "tail", "handover", "highest")]


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("took", [(20 * S, 40 * S), (18 * S, 18 * S, 24 * S)], ids=["two", "three"])
def test_the_calls_of_a_trial_are_a_microsecond_more_than_its_time_once_and_not_each(made, journal, took, tmp_path, monkeypatch):
    """Review of 726d215. They come one after the other on one clock: with their lines a microsecond over the limit together the guard may
    have been at it, and stop; with two it was past it, and would have failed. So it is by whichever line, or by a little of each."""
    *_, book = entered(made, journal, one_after_another(*took), 60, 3)
    assert (book.state, book.code, book.ms, [one[2] for one in book.calls]) == ("stopped", "cpu_limit", 60_000, list(took)) and made.asked().gaps == ()
    assert balances(made.asked())[0] == "left:7140000ms"
    more = lambda *by: [one + much for one, much in itertools.zip_longest(took, by, fillvalue=0)]
    for by in ((1,), (0, 1), (0,) * (len(took) - 1) + (1,)):
        changed(made, *lines_of(book, *more(*by)))
        assert made.asked().gaps == ()
    changed(made, *lines_of(book, *took))
    for by in ((2,), (1, 1), (0, 2), (0,) * (len(took) - 1) + (2,), (1,) * len(took), (0,) * (len(took) - 1) + (len(took),)):
        changed(made, *lines_of(book, *more(*by)))
        there = the_book(made)
        assert [one for one in in_doubt(made.asked()) if one[1] != "run_in_doubt"] == [("call:late", "not_its_time")], by
        assert the_book(made) == there  # nothing of it was put right
        changed(made, *lines_of(book, *took))
    monkeypatch.setattr(copy_evidence, "named", lambda given: given)
    for number, (last, early, code) in enumerate(((1, 1, "cpu_limit"), (1, 0, "wall_overrun"), (2, 1, "wall_overrun"), (2, 0, "wall_overrun"))):  # and from the start
        (tmp_path / str(number)).mkdir()
        again = Made(tmp_path / str(number))
        *_, other = entered(again, journal, one_after_another(*took[:-1], took[-1] + last, early=early), 60, 3)
        assert (other.code, other.ms, other.calls[-1][2]) == (code, 60_000, took[-1] + last) and again.asked().gaps == (), (last, early)


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("took", [(20 * S, 41 * S), (18 * S, 18 * S, 25 * S)], ids=["two", "three"])
def test_the_calls_of_a_run_are_a_microsecond_more_than_its_time_once_and_not_each(made, journal, took, tmp_path, monkeypatch):
    """The same of the whole run, a second more than its trial. The entry rounds nothing: by a clock that tells a thousandth of a microsecond
    a run with one more is over; by one that has gone on for months it may be at its limit still, and never with two."""
    ran, state, _, book = entered(made, journal, one_after_another(*took), 60, 3)
    assert (book.code, state, ran.over, [one[2] for one in book.calls]) == ("wall_overrun", "ended", False, list(took)) and made.asked().gaps == ()
    changed(made, *lines_of(book, *took[:-1], took[-1] + 1))
    assert made.asked().gaps == ()
    for by in ((2, 0), (1, 1), (0, 2), (0, len(took))):
        assert both_ways(made, lines_of(book, took[0] + by[0], *took[1:-1], took[-1] + by[1]), *lines_of(book, *took)) == [("call:late", "over_not_marked")]
    changed(made, *lines_of(book, *took[:-1], took[-1] + len(took)), ("UPDATE tail SET over = 1", ()))
    assert made.asked().gaps == ()
    monkeypatch.setattr(copy_evidence, "named", lambda given: given)
    for number, (last, old, over) in enumerate(((1, False, True), (1, True, False), (2, True, True))):
        (tmp_path / str(number)).mkdir()
        script = one_after_another(*took[:-1], took[-1] + last, early=1)
        if old:
            script.now = months(61 * S)
        ran, *_, other = entered(Made(tmp_path / str(number)), journal, script, 60, 3)
        assert (other.code, ran.over, other.calls[-1][2]) == ("wall_overrun", over, took[-1] + last), (last, old)


@pytest.mark.parametrize("journal", JOURNALS)
def test_what_a_script_says_of_a_call_s_time_is_held_to_its_one_clock(made, journal):
    """The case the review came by: a line of its own beside a clock of its own. No machine of these tests has two."""
    script = Script((Turn(1, took=1), Turn(1, took=61 * S + 1)), {5: (0, 0, 61 * S)})
    with pytest.raises(AssertionError):
        entered(made, journal, script, 60, 3)
    assert [one[:2] for one in script.torn] == [(1, 1), (2, 61 * S + 1)]


def courses(limit, budget, most):
    """All that can become of a trial by its clock, for a limit of so few microseconds: (which call was the last, how it stood to the limit, of each
    call the most its line can say, the hands trained), of every course of readings there is on ONE clock that goes by quarters of a
    microsecond - from each of the four it may start at, and with up to `most` calls. By the guard's rules, written out again: a stretch is
    from one reading to the next, or from where a call is begun; there is none before the first call; and at each reading that finds no limit the
    clock is looked at once more, when it was asked what the trial is held to."""
    came = set()
    for start in range(4):
        wall = lambda now: round((now - start) / 4)  # noqa: B023 - the guard's
        at_it = lambda count, worst: count >= limit or count + worst > limit
        first = ("between", start, None, 0, (), 0, 0, 0, False)  # (`since`: where the open stretch began, none before a call)
        seen, left = {first}, [first]
        while left:
            where, was, since, worst, took, hands, began, given, refused = left.pop()
            then = []
            for now in range(was, start + 4 * (limit + 3) + 1):
                much = wall(now)
                dear = worst if since is None or where.endswith("asked") else max(worst, much - since)  # (in the midst of a reading: no stretch ends)
                here = lambda what, mark=0, more=0, no=False, since=much: (what, now, since, dear, took, hands, mark or began, given + more, no)  # noqa: B023
                if where in ("between", "between asked"):
                    if much > limit or at_it(much, dear):
                        came.add(("no_more", "over" if much > limit else "near", took, hands))
                    elif where == "between" and hands == budget:
                        came.add(("all_hands", "spared", took, hands))
                    elif where == "between":
                        came.add(("not_all", "spared", took, hands))
                        then.append(here("between asked", since=since if since is None else much))
                    else:
                        then += [here("within", now)] * (len(took) < most) + [here("left")]
                elif where in ("left", "left asked"):  # a call that is not begun: what is left is asked, and then it is back
                    if much <= limit and at_it(much, dear):
                        then.append(here("near"))
                    elif much <= limit:
                        then += [here("unseen"), *([here("left asked")] if where == "left" else [])]
                    came.update({("unseen", "over", took, hands)} if much > limit else ())
                elif where in ("unseen", "near"):
                    came.update(("unseen", one, took, hands) for one in (("over",) if much > limit else ("within", "near") if where == "near" else ("within",)))
                elif where == "permit asked":
                    then.append(here("within", 0, 0 if at_it(much, dear) else 1, at_it(much, dear), since))
                else:
                    if not refused and hands + given < budget:  # a permit
                        then += [here("permit asked")] * (not at_it(much, dear)) + [here("within", no=True)]
                    lines = (*took, now // 4 - began // 4)  # it is back
                    came.update((("counted", "over" if much > limit else "within", lines, hands + given), ("idle", "over" if much > limit else "all" if much == limit else "short", lines, hands)))
                    if much <= limit and not given:
                        came.add(("idle", "near" if at_it(much, dear) else "spared", lines, hands))
                    elif much <= limit:
                        then.append(("between", now, much, dear, lines, hands + given, 0, 0, False))
            for one in then:
                if one not in seen:
                    seen.add(one)
                    left.append(one)
    return came


@pytest.mark.parametrize("limit, budget, most", [(1, 2, 2), (2, 3, 3), (3, 2, 2), (4, 3, 3)])
def test_the_times_that_are_let_by_are_those_of_all_the_courses_there_are_on_one_clock(limit, budget, most):
    """For a few microseconds all of them can be gone through. What the lines may say then is just what is accepted: nothing more, nothing less."""
    came, asked = {}, 0
    for which, rule, took, hands in courses(limit, budget, most):
        came.setdefault((which, rule, hands, len(took)), set()).update(itertools.product(*(range(one + 1) for one in took)))
    ways = {(way[0], way[4]) for ways in book_judgment._WAYS.values() for way in ways if way[4] not in ("any", "unread") and (way[4] != "within" or way[0] in ("counted", "unseen"))}
    for (which, rule), hands in itertools.product(ways, range(budget + 1)):
        fewest, last = book_judgment._calls(which, hands, budget) or (1, 0)
        for calls in range(fewest, min(last, most) + 1):
            for took in itertools.product(range(limit + 3), repeat=calls):
                if sum(took) <= limit + 2:  # (as far as the clock went)
                    needs = book_judgment._reached(rule, 0, trial_guard._MOST, [(0, one) for one in took], (which, None, None, "any", rule), hands == budget, limit, 1)
                    asked += 1
                    assert (needs is not None and sum(needs) <= hands) is (took in came.get((which, rule, hands, calls), ())), (which, rule, hands, took, needs)
    assert asked > 100


def test_a_millisecond_booked_was_begun_and_no_more(ledger):
    """999 microseconds of a trial's last millisecond need not have been used: where just one of it was the most that the guard lets a call use in as
    many stretches as it has, that is booked, and a millisecond more is not."""
    seconds, budget, much = 2, 665, 1_997_001
    stretches = budget + 1
    each = [much // stretches + (number < much % stretches) for number in range(stretches)]
    assert much % 1000 == 1 and max(each) <= seconds * S - much < max(each) + 1
    book = left_by(ledger, Script((Turn(budget, used=much, seen=True),), {number: (0, one, 0) for number, one in enumerate(each, 1)}), seconds, budget)
    assert (book.code, book.ms) == ("hand_limit", much // 1000 + 1) and amiss(book) == []
    assert amiss(replace(book, ms=book.ms + 1)) == [(None, "not_its_charge")]


A_LONG_ONE = {"seconds": 1799, "hands": 2, "script": lambda: Script((Turn(2, took=5),), {2: (3_000_000, 0, 5)}), "after": 1, "over": False}
TRAININGS = {  # of a run that is named as the training of an evaluation: what is another, how it ends, and whether `cash_trial` goes on from it
    "all its hands": ({}, ("stopped", "hand_limit", 2, 0), True),
    "... and no more would fit": ({"script": lambda: Script((Turn(2, used=1_000 * S, took=5),), {2: (0, 0, 5)})}, ("stopped", "cpu_limit", 2, 0), True),
    "... by the clock": ({"script": lambda: Script((Turn(2, took=1_000 * S),), {3: (0, 0, 1_000 * S)})}, ("stopped", "wall_limit", 2, 0), True),
    "over": ({"over": True}, ("stopped", "hand_limit", 2, 1), False),
    "over by what the freeze used": ({"after": 1_797_001_000}, ("stopped", "hand_limit", 2, 1), False),
    "a call that failed": ({"script": lambda: Script((Turn(2, "raised", took=5),), {2: (3_000_000, 0, 5)})}, ("failed", "step_failed", 2, 0), False),
    "a hand and a call that failed": ({"script": lambda: Script((Turn(1, "raised", took=5),), {2: (3_000_000, 0, 5)})}, ("failed", "step_failed", 1, 0), False),
    "no hand": ({"script": lambda: Script((Turn(0, took=5),), {1: (3_000_000, 0, 5)})}, ("completed", "completed", 0, 0), False),
    "a hand short": ({"script": lambda: Script((Turn(1, took=5), Turn(0)), {2: (3_000_000, 0, 5)})}, ("completed", "completed", 1, 0), False),
    "stopped before its last hand": ({"script": lambda: Script((Turn(1, used=1_000 * S, took=5),), {2: (0, 0, 5)})}, ("stopped", "cpu_limit", 1, 0), False),
    "stopped in its last call, all its hands booked": ({"script": lambda: Script((Turn(1, "stopped", used=1_799 * S, took=5),), {2: (0, 0, 5)})}, ("stopped", "cpu_limit", 0, 0), False),
    "a hand of no pair": ({"hands": 3, "script": lambda: Script((Turn(3, took=5),), {2: (3_000_000, 0, 5)})}, ("stopped", "hand_limit", 3, 0), False),
    "less than the first budget": ({"seconds": 1798}, ("stopped", "hand_limit", 2, 0), False),
}


@functools.cache
def of_a_trial():
    """What the training and the evaluation of a first trial are given, by the names `cash_trial` has for it. (Nothing is opened.)"""
    made = test_cash_trial.Made(Path("/nowhere"))
    return made.plan.inputs, made.evaluation_plan.inputs


def trained(machine, seconds, hands, script, after, over):
    """A first cash run, and so many microseconds of it that were booked after it."""
    ran = machine.run("cash", "t0", seconds, hands, script(), first=True, inputs=of_a_trial()[0])
    machine.went(after)
    machine.charge("t0", over=over)
    return ran


def evaluated(machine, seconds=58, hands=90, had=90, cores=1, used=5_000_000):
    """The run that is named as its evaluation, of so many planned hands, and so many that were had: 5000 ms."""
    turns = (Turn(had, took=5), *((Turn(0),) if had < hands else ()))
    return machine.run("cash", "t1", seconds, hands, Script(turns, {2: (used, 0, 5)}), cores=cores, name="t0-evaluation", inputs=of_a_trial()[1])


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("what", TRAININGS)
def test_only_an_evaluation_that_cash_trial_goes_on_to_is_let_go_over_its_seconds(made, journal, what):
    """`cash_trial` gives the entry the whole seconds that the freeze left of its budget, and lets the rest of a second by as it books its
    end: 999 ms are the most. It gives none where it would not have gone on from the training: that run of that name was begun by another,
    and is over as any is."""
    change, end, goes_on = TRAININGS[what]
    machine = Clockwork(made.path)
    try:
        ran, after = trained(machine, **{**A_LONG_ONE, **change}), up(change.get("after", 1))
        assert (ran.outcome.status, ran.outcome.code, ran.outcome.hands) == end[:3]
        ran = evaluated(machine)  # of a minute: 59 seconds, and 999 ms
        assert (ran.outcome.code, ran.outcome.cpu_ms, ran.outside_ms, ran.trial_id) == ("hand_limit", 5_000, 0, "cash:t0-evaluation")
        more = 999 if goes_on else 0
        machine.went((59_000 + more - 5_000) * 1000)
        machine.charge("t1", also=-more)
    finally:
        machine.book.close()
    changed_to(made, journal)
    told = lambda: [one[1:] for one in seen_of(made).doubts]
    assert seen_of(made).tails == {"t0": (after, end[3], 0), "t1": (54_000 + more, 0, 2)} and told() == [] and balances(made.asked())
    there = the_book(made)
    for much in {more + 1, 999, 1_000} - {more}:
        changed(made, ("UPDATE tail SET ms = ? WHERE run_id = 't1'", (54_000 + much,)))
        altered = the_book(made)
        assert told() == [(None, "over_not_marked")]
        found = made.asked()
        assert all(("call:t1", "over_not_marked") in found.missing(which)["taking_away"] for which in UNDERTAKINGS) and not balances(found)
        assert the_book(made) == altered != there  # nothing of it was put right
    changed(made, ("UPDATE tail SET ms = ? WHERE run_id = 't1'", (54_000 + more,)))
    assert the_book(made) == there


@pytest.mark.parametrize("journal", JOURNALS)
def test_an_evaluation_is_let_go_over_only_beside_its_own_training(made, journal):
    """What a row alone can say: of both, that they are of one task, one version and what that depends on; of the training, that it was a first
    run and something was booked to it; of the evaluation, that it is none."""
    machine = Clockwork(made.path)
    try:
        trained(machine, **A_LONG_ONE)
        evaluated(machine)
        machine.went(54_999_000)
        machine.charge("t1", also=-999)
    finally:
        machine.book.close()
    changed_to(made, journal)
    over = lambda: ("t1", None, "over_not_marked") in seen_of(made).doubts
    assert not over() and balances(made.asked())
    for table, run, column, value in (("tail", "t0", "ms", 0), ("tail", "t0", "over", 1), ("run", "t0", "first", 0), ("run", "t0", "trial_id", "cash:t9"), ("run", "t0", "kind", "mtt"), ("run", "t1", "first", 1),
                                      *(("run", which, *one) for which in ("t0", "t1") for one in (("task", "other"), ("version", "e" * 40), ("depends_on", "[]")))):
        was, = whole_of(made, f"SELECT {column} FROM {table} WHERE run_id = '{run}'")
        changed(made, (f"UPDATE {table} SET {column} = ? WHERE run_id = ?", (value, run)))
        assert over(), (table, run, column)
        assert not balances(made.asked())
        changed(made, (f"UPDATE {table} SET {column} = ? WHERE run_id = ?", (*was, run)))
        assert not over()


@pytest.mark.parametrize("journal", JOURNALS)
def test_an_ordinary_run_beside_a_first_one_is_over_by_a_millisecond(made, journal):
    """Review of c6563bd. It is named as an evaluation, and its three hands and what it was given say that it is none: the entry marked it
    over, and nothing lets it be unmarked."""
    machine = Clockwork(made.path)
    try:
        trained(machine, **A_LONG_ONE)
        machine.run("cash", "t1", 58, 3, using(5_000_000), name="t0-evaluation")
        machine.went(54_001_000)
        machine.charge("t1")
        assert machine.rows()["tail"][-1] == ("t1", 54_001, 1, 2)
    finally:
        machine.book.close()
    changed_to(made, journal)
    assert seen_of(made).doubts == [] and balances(made.asked())
    for much, told in ((0, False), (1, True), (999, True), (1_000, True)):
        changed(made, *over_by(much))
        there = the_book(made)
        found = made.asked()
        assert seen_of(made).doubts == ([("t1", None, "over_not_marked")] if told else []), much
        assert bool(balances(found)) is not told and all((("call:t1", "over_not_marked") in found.missing(which).get("taking_away", ())) is told for which in UNDERTAKINGS)
        assert (found.registered, found.permits) == (0, 0) and the_book(made) == there


def over_by(much):
    """The evaluation's cost and the reading it left, as if it was charged so much more than its 59 seconds, and not marked over for it."""
    return ("UPDATE tail SET ms = ?, over = 0 WHERE run_id = 't1'", (54_000 + much,)), *((f"UPDATE {table} SET own = 62.000001 + ?", (much / 1000,)) for table in ("handover", "highest"))


def said_as(change):
    """What a run was given, said in another way."""
    return lambda names: json.dumps(change(list(names)))


def with_another(at, text):
    return said_as(lambda names: [text if number == at else one for number, one in enumerate(names)])


NONE_OF_ITS = {  # what each run may be written to have been given: not what `cash_trial` names, or not the two together
    "the other run's": lambda _: json.dumps(of_a_trial()[1]), "another thing": with_another(1, "x"), "none": lambda _: "[]", "one missing": said_as(lambda names: names[:-1]), "one more": said_as(lambda names: [*names, "x"]),
    "another order": said_as(lambda names: [*names[:1], names[2], names[1], *names[3:]]), "the stage last": said_as(lambda names: names[1:] + names[:1]), "one twice": said_as(lambda names: [*names[:2], names[1], *names[3:]]),
    "another stage": with_another(0, "phase:screening"), "no digest": with_another(4, "lineup:"), "a digest cut": with_another(4, "lineup:" + "a" * 15), "too long": with_another(4, "lineup:" + "a" * 17), "in capitals": with_another(6, "streams:" + "A" * 16),
    "the rules' digest for the schedule": said_as(lambda names: [names[0], "rules:" + names[3].partition(":")[2], *names[2:]]), "the rules' digest for the streams": said_as(lambda names: [names[0], "rules:" + names[6].partition(":")[2], *names[2:]]),
    "two of one digest": said_as(lambda names: [*names[:5], "snapshot:" + names[6].partition(":")[2], names[6]]), "written otherwise": lambda names: json.dumps(names, separators=(",", ":")),
}
RULED_OUT = {  # one thing of a first trial's rows made another that it cannot have left - (table, row, column, what it is made)
    **{f"the training was given {what}": ("run", "t0", "inputs", lambda names=names: names(of_a_trial()[0])) for what, names in NONE_OF_ITS.items()},
    **{f"the evaluation was given {what}": ("run", "t1", "inputs", lambda names=names: names(of_a_trial()[1])) for what, names in NONE_OF_ITS.items() if what != "the other run's"},
    "the evaluation was given the training's": ("run", "t1", "inputs", lambda: json.dumps(of_a_trial()[0])),
    "the evaluation shares a digest": ("run", "t1", "inputs", lambda: with_another(3, "schedule:" + of_a_trial()[0][1].partition(":")[2])(of_a_trial()[1])),
    **{f"{hands} hands planned": ("trial", "cash:t0-evaluation", "budget_hands", lambda hands=hands: hands) for hands in (179, 181, 188, 1_000)},
}


def a_whole_trial(made, had=171):
    """A first trial's two runs as `cash_trial` books them: the evaluation of 180 planned hands had so many, and is over its 59 seconds by the 999 ms
    that a freeze of one leaves."""
    machine = Clockwork(made.path)
    try:
        ran = trained(machine, **{**A_LONG_ONE, "hands": 4, "script": lambda: Script((Turn(4, took=5),), {2: (3_000_000, 0, 5)})})
        ran = ran, evaluated(machine, hands=180, had=had)
        machine.went(54_999_000)
        machine.charge("t1", also=-999)
        assert [one.outcome.hands for one in ran] == [4, had] and machine.rows()["tail"] == [("t0", 1, 0, 0), ("t1", 54_999, 0, 2)]
    finally:
        machine.book.close()


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("what", RULED_OUT)
def test_what_is_written_of_the_two_runs_can_rule_a_first_trial_out(made, journal, what):
    """Then the evaluation is held to its whole seconds, to the millisecond. (Of the hands it is what was planned: fewer may have been had.)"""
    a_whole_trial(made)
    changed_to(made, journal)
    assert seen_of(made).doubts == [] and balances(made.asked())
    table, row, column, value = RULED_OUT[what]
    changed(made, (f"UPDATE {table} SET {column} = ? WHERE {ROWS[table]} = ?", (value(), row)))
    for much, told in ((999, True), (1_000, True), (1, True), (0, False)):
        changed(made, *over_by(much))
        found = made.asked()
        assert seen_of(made).doubts == ([("t1", None, "over_not_marked")] if told else []), much
        assert bool(balances(found)) is not told and all((("call:t1", "over_not_marked") in found.missing(which).get("taking_away", ())) is told for which in UNDERTAKINGS)


@pytest.mark.parametrize("journal", JOURNALS)
def test_what_is_written_that_a_first_trial_can_have_left_is_let_by(made, journal):
    """Another digest, and another number of groups, are another trial's. And so are the names of the two runs, their hands and their marks."""
    a_whole_trial(made, had=90)
    changed_to(made, journal)
    let = lambda: ("t1", None, "over_not_marked") not in seen_of(made).doubts
    assert let()
    for hands, fine in ((90, True), (108, True), (198, True), (990, True), (91, False), (72, False), (18, False)):
        changed(made, ("UPDATE trial SET budget_hands = ? WHERE trial_id = 'cash:t0-evaluation'", (hands,)))
        assert let() is fine, hands
    changed(made, ("UPDATE trial SET budget_hands = 180 WHERE trial_id = 'cash:t0-evaluation'", ()))
    for run, at in itertools.product((0, 1), range(1, 7)):
        name = of_a_trial()[run][at].partition(":")[0]
        changed(made, ("UPDATE run SET inputs = ? WHERE run_id = ?", (with_another(at, f"{name}:{'0' * 15}{run}")(of_a_trial()[run]), f"t{run}")))
        assert let(), (run, at)
        changed(made, ("UPDATE run SET inputs = ? WHERE run_id = ?", (json.dumps(of_a_trial()[run]), f"t{run}")))


def test_the_rows_of_a_first_trial_are_held_each_by_itself(made):
    """What the rest of the summary says of too: the names, that the training is cleared and nothing of it held."""
    a_whole_trial(made)
    rows = {table: whole_of(made, f"SELECT * FROM {table} ORDER BY rowid") for table in TABLES}
    over = lambda rows: ("t1", None, "over_not_marked") in doubts_of(rows)
    put = lambda table, at, place, value: {**rows, table: [(*one[:place], value, *one[place + 1:]) if number == at else one for number, one in enumerate(rows[table])]}
    assert not over(rows) and doubts_of(rows) == []
    assert over(put("run", 0, 8, "ended")) and over(put("tail", 0, 3, 2)) and over(put("tail", 0, 3, 1))
    for seconds, told in ((1_798, False), (1_799, True)):  # (what the freeze left is less than all a run is given)
        assert over({**put("trial", 1, 3, seconds), "tail": [rows["tail"][0], ("t1", (seconds + 1) * 1000 - 5_000 + 999, 0, 2)], "handover": []}) is told
    refused = lambda ms: {**rows, "run": [rows["run"][0], (*rows["run"][1][:9], '["refused", "quota_exhausted", 0, 0, 0]')], "trial": rows["trial"][:1], "call": [one for one in rows["call"] if one[0] == "t0"],
                          "tail": [rows["tail"][0], ("t1", ms, 0, 0)], "handover": [], "highest": [(1, 9_999.0, 9_999.0)]}
    assert not over(refused(1_799_999)) and not over(refused(1_800_000)) and over(refused(1_800_001)) and over(refused(1_800_999))
    named = lambda first, later: {**rows, "run": [(*run[:7], name, *run[8:]) for run, name in zip(rows["run"], (first, later), strict=True)], "trial": [(name, *one[1:]) for one, name in zip(rows["trial"], (first, later), strict=True)],
                                  "call": [(run, chunk, first if run == "t0" else later, line) for run, chunk, _, line in rows["call"]]}
    assert not over(named("cash:" + "a" * 53, "cash:" + "a" * 53 + "-evaluation")) and over(named("cash:" + "a" * 54, "cash:" + "a" * 54 + "-evaluation"))
    assert over(named("cash:A", "cash:A-evaluation")) and over(named("mtt:a", "mtt:a-evaluation")) and over(named("cash:a", "cash:b-evaluation"))
    assert over({**rows, "run": [("cash:t0-evaluation", *rows["run"][0][1:]), rows["run"][1]], "tail": [("cash:t0-evaluation", *rows["tail"][0][1:]), rows["tail"][1]]})


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("more", [0, 1])
def test_before_a_first_trial_there_was_room_for_both_its_runs(made, journal, more):
    """The training is registered only where all that the evaluation is planned with is left beside its own: a second more than it was given then."""
    machine = Clockwork(made.path)
    try:
        machine.run("cash", "c", 60, 3, using())
        machine.went((43_200_000 - 1_800_000 - 60_000 + more) * 1000)
        machine.charge("c")
        trained(machine, **A_LONG_ONE)
        evaluated(machine)
        machine.went(54_999_000)
        machine.charge("t1", also=-999)
    finally:
        machine.book.close()
    changed_to(made, journal)
    assert seen_of(made).doubts == ([("t1", None, "over_not_marked")] if more else [])


def test_what_other_shares_used_before_a_first_trial_leaves_it_the_room_it_had(made):
    """Each share is counted for itself: the one of cash was full to the millisecond with both its runs, and what speed had used is no part of it."""
    machine = Clockwork(made.path)
    try:
        for kind, used in (("speed", 2_000_000), ("cash", 43_200_000 - 1_800_000 - 60_000)):
            machine.run(kind, f"{kind}-before", 60, 3, using())
            machine.went(used * 1000)
            machine.charge(f"{kind}-before")
        trained(machine, **A_LONG_ONE)
        evaluated(machine)
        machine.went(54_999_000)
        machine.charge("t1", also=-999)
    finally:
        machine.book.close()
    assert seen_of(made).doubts == []


@pytest.mark.parametrize("journal", JOURNALS)
def test_an_evaluation_that_stopped_the_book_was_never_let_go_over(made, journal):
    """It did not settle: what was left of its limit is held for it until a person has looked into it, and nobody books its end."""
    machine = Clockwork(made.path)
    try:
        trained(machine, **A_LONG_ONE)
        ran = machine.run("cash", "t1", 58, 90, Script((Turn(90, took=5),), {2: (5_000_000, 0, 5)}, dumb=91), name="t0-evaluation", inputs=of_a_trial()[1])
        assert (ran.halted, ran.outcome.code, ran.outcome.cpu_ms) == (True, "meter_failed", 58_000)
        machine.looked_into(ran, 1_000)
        assert machine.rows()["tail"][-1] == ("t1", 1_000, 0, 0)
    finally:
        machine.book.close()
    changed_to(made, journal)
    told = lambda: ("t1", None, "over_not_marked") in seen_of(made).doubts
    assert not told()
    for much in (1, 999, 1_000):
        changed(made, ("UPDATE tail SET ms = ? WHERE run_id = 't1'", (1_000 + much,)))
        assert told(), much


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("which, own, children, over, stands", [("t0", 3, 0, 999, True), ("t0", 4, 0, 1, False), ("t0", 3, 2, 998, True), ("t0", 3, 2, 999, False), ("t0", 4, 2, 1, False),
                                                                 ("t1", 1, 0, 999, True), ("t1", 1, 6, 999, True), ("t1", 1, 7, 999, False), ("t1", 6, 0, 1, False)])
def test_a_first_trial_books_to_its_training_twice_and_to_its_evaluation_three_times_and_no_more(made, journal, which, own, children, over, stands):
    """As it ended, and what came after in one, and of the evaluation what the last reading showed: so by the meter there are no more milliseconds than each of two
    counts is rounded up by twice, or three times.
    And over by all of the 999 only where the freeze was of one, that one count alone shows. Here they are booked one by one, a microsecond each."""
    machine = Clockwork(made.path)

    def one_by_one(run):
        machine.the_same(run, own - 1, 1, 0)
        machine.the_same(run, children, 0, 1)

    try:
        machine.run("cash", "c", 60, 3, using(3_000))  # (from it the training takes over: so what the meter shows is its own)
        trained(machine, **A_LONG_ONE)
        if which == "t0":
            one_by_one("t0")
        evaluated(machine)
        machine.went((54_000 + over) * 1000 if which == "t0" else (54_000 + over - own - children) * 1000 + 1)
        machine.charge("t1", also=-over)
        if which == "t1":
            one_by_one("t1")
        assert [one[1:3] for one in machine.rows()["tail"]] == [(0, 0), (own + children if which == "t0" else 1, 0), (54_000 + over, 0)]
    finally:
        machine.book.close()
    changed_to(made, journal)
    assert seen_of(made).doubts == ([] if stands else [("t1", None, "over_not_marked")])
    assert bool(balances(made.asked())) is stands
    changed(made, ("UPDATE tail SET over = 1 WHERE run_id = 't1'", ()))
    assert seen_of(made).doubts == []


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("freeze, over, ms", [((999_001, 1), 999, 1_003), ((1, 1), 998, 4)])
def test_all_that_is_rounded_up_of_a_training_is_let_by(made, journal, freeze, over, ms):
    """Each time two counts rose by a microsecond of a millisecond: as it ended, and by its freeze - one of whole seconds and a millisecond leaves 999
    too. And its trial used no more than its last millisecond had to be begun."""
    machine = Clockwork(made.path)
    try:
        machine.run("cash", "c", 60, 3, using(3_000))
        ran = machine.run("cash", "t0", 1799, 2, Script((Turn(2, took=5),), {2: (2_999_001, 0, 5), 5: (1, 1, 0)}), first=True, inputs=of_a_trial()[0])
        assert (ran.outcome.cpu_ms, ran.outside_ms) == (3_000, 2)
        machine.went(*freeze)
        machine.charge("t0")
        evaluated(machine)
        machine.went((54_000 + over) * 1000)
        machine.charge("t1", also=-over)
        assert [one[1:3] for one in machine.rows()["tail"]] == [(0, 0), (ms, 0), (54_000 + over, 0)]
    finally:
        machine.book.close()
    changed_to(made, journal)
    assert seen_of(made).doubts == [] and balances(made.asked())


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("own, children, ms, seconds, room, stands", [
    (999_001, 1, 1_001, 59, 60, True), (998_002, 2, 1_002, 59, 61, False), (998_002, 3, 1_002, 59, 61, False),
    (999_002, 2, 1_003, 59, 61, True), (999_002, 2, 1_003, 59, 60, False), (999_002, 2, 1_003, 1_798, 1_801, True), (999_002, 2, 1_003, 1_799, 1_801, False)])
def test_a_freeze_left_so_much_of_a_second_however_much_it_was(made, journal, own, children, ms, seconds, room, stands):
    """Over by 999 ms: so the freeze was one millisecond, of one count, or a second and one, of both - and that only where the evaluation
    was planned with two seconds more than it was given then, which is no more than a run is given and than there was room for."""
    machine = Clockwork(made.path)
    try:
        machine.run("cash", "c", 60, 3, using())
        machine.went((43_200 - 1_800 - room) * S)
        machine.charge("c")
        machine.run("cash", "t0", 1_799, 2, Script((Turn(2, took=5),), {2: (2_999_001, 0, 5)}), first=True, inputs=of_a_trial()[0])
        machine.went(own, children)
        machine.charge("t0")
        evaluated(machine, seconds - 1)
        machine.went((seconds * 1000 - 5_000 + 999) * 1000)
        machine.charge("t1", also=-999)
    finally:
        machine.book.close()
    changed_to(made, journal)
    changed(made, ("UPDATE tail SET ms = ? WHERE run_id = 't0'", (ms,)))
    assert seen_of(made).doubts == ([] if stands else [("t1", None, "over_not_marked")])
    assert bool(balances(made.asked())) is stands


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("between", ["speed", "mtt", "cash", "a person"])
@pytest.mark.parametrize("much", [0, 1_797_000_000], ids=["", "and over by then"])
def test_an_evaluation_that_did_not_take_its_training_over_as_it_was_left_is_none_of_a_first_trial_s(made, journal, between, much):
    """`cash_trial` registers it only on the book as it confirmed it after the freeze (`t0_entry.Accounts.rests`; the case below). So where another run came between
    the two, of whichever share, or a person cleared the training, it was begun by another, and is over as any run is - and so it is where a run
    of another share booked to the training what made it go over."""
    machine = Clockwork(made.path)
    try:
        trained(machine, **A_LONG_ONE)  # 3000 ms, and one
        machine.went(much)
        if between == "a person":
            machine.cleared()
        else:
            machine.run(between, "s", 1799, 3, using())
        evaluated(machine)
        machine.went(54_999_000)
        machine.charge("t1", also=-999)
        assert machine.rows()["tail"][-1] == ("t1", 54_999, 0, 2) and machine.rows()["tail"][0][2] == (much > 0 and between in ("speed", "mtt"))
        assert ("t1" in [one[0] for one in machine.rows()["begun"]]) is (between == "cash")
    finally:
        machine.book.close()
    changed_to(made, journal)
    for more, told in ((999, True), (1, True), (0, False)):
        changed(made, *over_by(more))
        assert [one for one in seen_of(made).doubts if one[2] == "over_not_marked"] == ([("t1", None, "over_not_marked")] if told else []), more
        assert not told or balances(made.asked()) == []


def bookings(ms, most, short, others):
    """{(this process's milliseconds, the fewest microseconds of it, and of its children)} of all the ways to book so many, one booking after the other."""
    least, found = lambda part: max(part * 1000 - 999, 0), set()
    for own, theirs, *rest in itertools.product(range(ms + 1), repeat=2 + 2 * others):
        if own + theirs + sum(rest) == ms and own + theirs <= most and -(own + theirs) % 1000 >= short:
            found.add((own + sum(rest[::2]), least(own) + sum(map(least, rest[::2])), least(theirs) + sum(map(least, rest[1::2]))))
    return found


@pytest.mark.parametrize("others", [1, 2])
def test_the_ways_a_tail_is_booked_are_all_there_are(others):
    """The fewest microseconds of the two counts by which so many milliseconds are come by, and none by which they are not."""
    for ms, most, short in itertools.product(range(6), (0, 2, 5), (0, 997, 998, 999)):
        there = {one[1:] for one in bookings(ms, most, short, others)}
        found = {(own * 1000 - less, (ms - own) * 1000 - fewer) for low, high, less, fewer in book_judgment._booked_so(ms, most, short, others) for own in range(low, high + 1)}
        front = {one for one in there if not any(other != one and other[0] <= one[0] and other[1] <= one[1] for other in there)}
        assert front <= found <= there, (ms, most, short)


def test_a_freeze_of_one_count_is_of_one_second_or_another_and_not_of_what_lies_between():
    """2002 ms, of which the freeze rounded one count up and the end of the run the other: so the one has the freeze, a millisecond over whole seconds."""
    ways = book_judgment._booked_so(2_002, 5_000, 999, 1)
    assert {own for low, high, *less in ways if less == [999, 999] for own in range(low, high + 1)} == {1, 1_001, 2_001}


@pytest.mark.parametrize("loose", [0, 1, 2])
@pytest.mark.parametrize("run", [(3, 5, 998, 1), (2, 1, 0, 1), (5, 5, 0, 1), (5, 1, 0, 2), (4, 0, 0, 2)])
def test_what_a_run_can_have_been_booked_beside_others_is_all_there_is(loose, run):
    """The fewest microseconds after them all, for each that the counts can have risen by: by all the ways there are for the one, or there is none."""
    needs = {(own, theirs) for _, own, theirs in bookings(*run)}
    for counts in itertools.product((*range(8), 1_000, 1_003, 2_005, 6_000), repeat=2):
        there = [own + theirs + loose for own, theirs in needs if own <= counts[0] and theirs <= counts[1] and own + theirs + loose <= sum(counts)]
        found = book_judgment._at_once(book_judgment._booked_so(*run), run[0], loose, counts)
        assert (found and found[0]) == (min(there) if there else None), counts


@pytest.mark.parametrize("times, stands", [(1, True), (2, True), (3, False)])
def test_an_evaluation_that_failed_over_all_its_seconds_was_booked_to_once(made, times, stands):
    """On the way out: of a trial that did not come to its own end no report is made, and there is no last reading of one. More as it ended, and the entry would have
    marked it over. (Two milliseconds are one booking of 1001 microseconds: it can have used so much less in its trial.)"""
    machine = Clockwork(made.path)
    try:
        trained(machine, **A_LONG_ONE)
        ran = machine.run("cash", "t1", 58, 90, Script((Turn(90, took=5),), {91: (59_000_000, 0, 5)}), name="t0-evaluation", inputs=of_a_trial()[1])
        assert (ran.outcome.code, ran.outcome.cpu_ms, ran.outside_ms, ran.over) == ("cpu_overrun", 59_000, 0, False)
        machine.went(1)
        machine.charge("t1", also=-999)
        machine.the_same("t1", times - 1, 1, 0)
        assert machine.rows()["tail"][-1] == ("t1", times, 0, 2)
        assert machine.rows()["handover"][0][1:3] == machine.rows()["highest"][0][1:]
    finally:
        machine.book.close()
    assert seen_of(made).doubts == ([] if stands else [("t1", None, "over_not_marked")])


STOPPED_SHORT = {  # an evaluation that had all its hands, and that was stopped all the same: 30 of its 58 seconds were gone in one stretch. What its trial used
    "cpu_limit": (30, lambda: Script((Turn(90, used=30 * S, took=5),), {2: (0, 0, 5), 93: (1, 0, 0)})),
    "wall_limit": (5, lambda: Script((Turn(90, used=5 * S, took=30 * S),), {91: (0, 0, 30 * S), 93: (1, 0, 0)})),
}


@pytest.mark.parametrize("times, stands", [(0, True), (1, False)])
@pytest.mark.parametrize("code", STOPPED_SHORT)
def test_an_evaluation_that_was_stopped_at_a_limit_is_booked_to_twice_and_no_more(made, code, times, stands):
    """`cash_trial` makes no report of one that was stopped by anything but its hands (`evaluation:cpu_limit`, `evaluation:wall_limit`): it is booked to as it ended
    and on the way out. 59001 ms in all, of the 59 seconds and 999 ms that it is let: a third booking there is not, where the readings leave no room for it."""
    machine, (used, script) = Clockwork(made.path), STOPPED_SHORT[code]
    try:
        trained(machine, **A_LONG_ONE)
        ran = machine.run("cash", "t1", 58, 90, script(), name="t0-evaluation", inputs=of_a_trial()[1])
        assert (ran.outcome.status, ran.outcome.code, ran.outcome.hands, ran.outcome.cpu_ms, ran.outside_ms, ran.over) == ("stopped", code, 90, used * 1000, 1, False)
        for own in ((59 - used) * S - 999, *[1] * times):
            machine.went(own)
            machine.charge("t1", also=-999)
        assert machine.rows()["tail"][-1] == ("t1", (59 - used) * 1000 + 1 + times, 0, 2)
        assert machine.rows()["handover"][0][1:3] == machine.rows()["highest"][0][1:]
    finally:
        machine.book.close()
    assert seen_of(made).doubts == ([] if stands else [("t1", None, "over_not_marked")])


@pytest.mark.parametrize("had, end", [(90, ("stopped", "hand_limit")), (89, ("completed", "completed"))])  # (a seat that was busted leaves hands over)
@pytest.mark.parametrize("rises, stands", [((1,), True), ((1, 1), False), ((999,), True), ((1000,), True), ((999, 999), True)])
@pytest.mark.parametrize("journal", JOURNALS)
def test_a_true_evaluation_is_booked_to_three_times_and_no_more(made, journal, rises, stands, had, end):
    """A microsecond as it ended, 53998001 by the end's charge, and what the last reading showed: 1 + 53999 + 1 ms, and 59001 in all of the 59 seconds and 999 ms
    that it is let. A fourth booking there is not, where it is one that the readings leave no room for. It came to its own end with all its hands, or with
    fewer where there were no more. In a book opened again; and what is left of the share is what those three leave."""
    changed_to(made, journal)
    machine = Clockwork(made.path)
    try:
        trained(machine, **A_LONG_ONE)
        turns = (Turn(had, took=5), *[Turn(0)] * (had < 90))
        ran = machine.run("cash", "t1", 58, 90, Script(turns, {2: (4_999_001, 0, 5), 93: (1, 0, 0)}), name="t0-evaluation", inputs=of_a_trial()[1])
        assert (ran.outcome.status, ran.outcome.code) == end and machine.rows()["trial"][-1][5:] == (had, 5_000) and machine.rows()["tail"][-1] == ("t1", 1, 0, 2)
        machine.went(53_998_001)
        machine.charge("t1", also=-999)
        assert machine.rows()["tail"][-1] == ("t1", 54_000, 0, 2) and doubts_of(machine.rows()) == []
        for own in rises:
            machine.went(own)
            machine.charge("t1", also=-999)
        rows = machine.rows()
    finally:
        machine.book.close()
    assert rows["tail"][-1] == ("t1", 54_000 + len(rises), 0, 2) and rows["handover"][0][1:3] == rows["highest"][0][1:]
    changed_to(made, journal)
    assert seen_of(made).doubts == ([] if stands else [("t1", None, "over_not_marked")])
    assert set(balances(made.asked())) == ({"left:7200000ms", f"left:{43_200_000 - 3_001 - 59_000 - len(rises)}ms"} if stands else set())
    if stands:  # what no reading shows used was not booked to it
        changed(made, ("UPDATE tail SET ms = ms + 4 WHERE run_id = 't1'", ()))
        assert seen_of(made).doubts != [] and balances(made.asked()) == []


@pytest.mark.parametrize("more, stands", [(0, True), (1, True), (2, True), (3, True), (4, True), (5, True), (6, False)])
def test_what_a_run_that_came_next_used_since_its_end_is_not_an_evaluation_s(made, more, stands):
    """The only two microseconds of the children's there are: one is of the run that came next, for the millisecond that was booked to it. That it had both is not
    written: the highest reading kept is the one that was left."""
    machine = Clockwork(made.path)
    try:
        trained(machine, **A_LONG_ONE)
        evaluated(machine)
        machine.went(54_000_001)
        machine.charge("t1", also=-990)
        assert machine.rows()["tail"][1:] == [("t1", 54_001, 0, 2)]
        machine.run("speed", "s", 60, 3, using(3_000))
        machine.went(0, 2)
        machine.charge("s")
    finally:
        machine.book.close()
    changed(made, ("UPDATE tail SET ms = ms + ? WHERE run_id = 't1'", (more,)))  # (three bookings of this process's and two of its children's, and of two trials each a millisecond less by 999)
    assert seen_of(made).doubts == ([] if stands else [("t1", None, "over_not_marked")])


def test_a_training_that_was_gone_on_from_was_measured(made):
    """What is booked to it is not taken to be what was only held for it, though it is just what was left of its limit."""
    machine = Clockwork(made.path)
    try:
        trained(machine, **A_LONG_ONE)
        machine.run("speed", "s", 60, 3, using())
        evaluated(machine)
        machine.went(54_000_000)
        machine.charge("t1")
    finally:
        machine.book.close()
    changed(made, ("UPDATE tail SET ms = 1797000 WHERE run_id = 't0'", ()))  # (as a person might have left it)
    assert seen_of(made).doubts == []
    changed(made, *over_by(1))
    assert seen_of(made).doubts == [("t1", None, "over_not_marked")]


def test_what_is_repeated_of_a_first_trial_is_as_its_entry_has_it():
    """`run_material` imports no entry for it. How many hands an evaluation is planned with is what its own tables come to."""
    for form, names, stage in zip(book_judgment._GIVEN, of_a_trial(), ("training", "evaluation"), strict=True):
        assert form.fullmatch(json.dumps(names)) and names[0] == f"phase:{stage}" and len(names) == 7
    assert len({name.partition(":")[2] for names in of_a_trial() for name in names}) == 14  # (each of another thing)
    assert (book_judgment._A_GROUP, book_judgment._LINEUPS) == (evaluation_report.SEATS * len(evaluation_report.ARMS), len(evaluation_report.LINEUPS))
    assert cash_trial.FIRST_BUDGET == Budget(trial_guard.CPU_LIMIT_SECONDS, trial_guard.HAND_LIMIT)
    manifest, snapshots = test_cash_trial.locked(planned_hands=1, groups={name: [1] for name in evaluation_report.LINEUPS})
    laid = evaluation_run.tables(manifest, snapshots, test_cash_trial.RULES, [SimpleNamespace()] * 90)
    assert sum(len(one["seeds"]) for one in laid) == book_judgment._A_GROUP * book_judgment._LINEUPS


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_refused_evaluation_was_given_the_seconds_its_cost_shows_but_for_the_part_of_one(made, journal):
    """It is let what the freeze left of a second beside its limit, as long as that is written; and once it is not, 59999 ms unmarked are of 59 seconds as
    well - where there was room for it. A run of that cost that is no evaluation was given 60."""
    machine = Clockwork(made.path)
    try:
        machine.run("cash", "much", 1799, 3, using())
        machine.went((43_200_000 - 1_800_000 - 60_000) * 1000)
        machine.charge("much")
        trained(machine, **A_LONG_ONE)  # 3001 ms
        assert evaluated(machine, cores=None, used=0).outcome.code == "cores_unbound"
        machine.went(59_999_000)
        machine.charge("t1", also=-999)
        assert machine.rows()["tail"][-1] == ("t1", 59_999, 0, 2) and machine.rows()["handover"][0][3] == 59_000
        written = doubts_of(machine.rows()), doubts_of({**machine.rows(), "tail": [*machine.rows()["tail"][:-1], ("t1", 60_000, 0, 2)]})
        machine.run("speed", "late", 60, 3, using())
        left = machine.rows()
    finally:
        machine.book.close()
    assert written[0] == [] and ("t1", None, "over_not_marked") in written[1]
    changed_to(made, journal)
    assert left["handover"][0][0] == "late" and seen_of(made).doubts == [] and balances(made.asked())
    assert let_by(left, "t1") == 999 and book_judgment._asked(left["run"][2], SimpleNamespace(trials={}, tails={"t1": (59_999, 0, 0)}, left={}), 0) == 60_000


def costing(clock, much, real):
    """The same, and so many seconds of this process gone by as it is done."""
    def doing(*given):
        clock.own += much
        return real(*given)
    return doing


@pytest.mark.usefixtures("stand_in_books", "stand_in_calls_here")
@pytest.mark.parametrize("freeze, left, spare", [(1, 59, 999), (250, 59, 750), (999, 59, 1), (1_000, 59, 0), (1_001, 58, 999)])
@pytest.mark.parametrize("more", [0, 1])
def test_cash_trial_itself_lets_an_evaluation_go_over_by_what_the_freeze_left_of_a_second(tmp_path, monkeypatch, freeze, left, spare, more):
    """The first small trial as it is, on the made-up machine of its own tests: so many milliseconds for the freeze, and so much for the evidence
    that its evaluation comes to its whole seconds and the rest of one, or a millisecond more. What it leaves is let by; and one thing of
    its rows another, it is not. That the freeze left less than 999 ms is not written, and cannot be told."""
    whole_trial = test_cash_trial.Made(tmp_path)
    for name, much in (("paired_update", freeze / 1000 - 0.0005), ("evaluated", left + (spare + more) / 1000 - 26 * 0.25 - 0.0005)):  # (26 calls of its own)
        monkeypatch.setattr(cash_trial, name, costing(whole_trial.clock, much, getattr(cash_trial, name)))
    found, _ = whole_trial.run()
    assert (found.valid, found.reason) == ((False, "report:over_limit") if more else (True, None))
    book = TrialBook(whole_trial.path)
    try:
        rows = {table: book._db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() for table in TABLES if table != "call"}
    finally:
        book.close()
    (_, frozen, *_), (_, ms, over, _) = rows["tail"]
    assert (frozen, rows["trial"][1][3:5], rows["trial"][1][6] + ms, over) == (freeze, (left - 1, 180), left * 1000 + spare + more, more)
    marked = lambda **change: ("run-e", None, "over_not_marked") in doubts_of({**rows, "call": [], **change})
    assert not marked() and let_by(rows, "run-e") == 999
    at = lambda much: {"tail": [rows["tail"][0], ("run-e", left * 1000 + much - rows["trial"][1][6], 0, 2)]}
    assert [marked(**at(much)) for much in (0, 1, 999, 1_000)] == [False, False, False, True]
    first, later = rows["run"]
    for change in ({"run": [first, (*later[:6], first[6], *later[7:])]}, {"run": [(*first[:6], later[6], *first[7:]), later]}, {"run": [first, (*later[:6], '["x"]', *later[7:])]},
                   {"trial": [rows["trial"][0], (*rows["trial"][1][:4], 179, *rows["trial"][1][5:])]}):
        assert [marked(**at(much), **change) for much in (0, 1, 999, 1_000)] == [False, True, True, True]


def after_the_last_charge(clock, much, real):
    """`Accounts.last`, that takes so much of this process as it looks at the book after the evaluation's last charge."""
    def last(accounts):
        if len(accounts._runs) == 2:
            clock.own += much
        return real(accounts)
    return last


@pytest.mark.usefixtures("stand_in_books", "stand_in_calls_here")
@pytest.mark.parametrize("much, end, late, over", [(59.9975, 0, 0, 0), (59.9975, 0, 0.001, 0), (59.9975, 0, 0.002, 1),  # up to what it is let, and a millisecond more
                                                   *((59.997001 - (end > 0) / 1000, end, late, over) for end in (0, 0.000001) for late, over in ((0.000001, 0), (0.000999, 0), (0.001, 0), (0.001001, 1)))])
def test_what_the_last_reading_of_a_trial_shows_used_is_booked_to_its_evaluation_once_more(tmp_path, monkeypatch, much, end, late, over):
    """Of 59 seconds and 999 ms it came to 59998 ms, and the last look at the book takes one more, or two: what it takes is booked, rounded up for itself, and
    marked only past what it is let. And the same where the charge before was rounded up by a millisecond less one; and where a microsecond went by as its trial
    was closed, which is booked for itself as the run ends: that is three bookings, and what the three round up no two of them can."""
    whole_trial, often = test_cash_trial.Made(tmp_path), []
    whole_trial.watch[1].cost = 6.499001 / 26  # (as many calls of its own: of 6500 ms, so that no more of what was used can be its trial's)
    for name, some in (("paired_update", 0.0005), ("evaluated", much - 26 * 0.25)):
        monkeypatch.setattr(cash_trial, name, costing(whole_trial.clock, some, getattr(cash_trial, name)))
    settle = TrialBook.settle

    def settled(book, trial_id, *given, **more):
        whole_trial.clock.own += end * (trial_id == "cash:a-evaluation")
        return settle(book, trial_id, *given, **more)

    monkeypatch.setattr(TrialBook, "settle", settled)
    monkeypatch.setattr(t0_entry.Accounts, "last", after_the_last_charge(whole_trial.clock, late, t0_entry.Accounts.last))
    for module in (cash_trial, t0_entry):
        real = module.charge_after
        monkeypatch.setattr(module, "charge_after", lambda book, run_id, *given, real=real, **more: (often.append(run_id), real(book, run_id, *given, **more))[1])
    found, _ = whole_trial.run()
    rows = rows_at(whole_trial.path)
    cost = rows["trial"][1][6] + rows["tail"][1][1]
    assert (found.valid, found.reason) == ((False, "report:over_limit") if over else (True, None))
    assert (cost, rows["tail"][1][2]) == (59_998 + up(late * 1e6 - 1e-3), over)
    assert often == ["run-t", "run-e", "run-e"]  # (with nothing more used too: what says that a charge is under way is taken out by it, review 8285079439)
    assert rows["call"] == []  # the stand-in supervisors keep no lines: with none nothing would be asked of how the runs were booked to
    rows["call"] = [(run[0], number, run[7], their(run[0], number, task=run[1], version=run[2], cpu_us=0, overlap_us=0, wall_us=0))
                    for run, watch in zip(rows["run"], whole_trial.watch, strict=True) for number in range(1, len(watch.calls) + 1)]
    assert doubts_of(rows) == []
    assert doubts_of({**rows, "tail": [rows["tail"][0], ("run-e", 60_000 - rows["trial"][1][6], 0, 2)]}) == [("run-e", None, "over_not_marked")]


@pytest.mark.usefixtures("stand_in_books", "stand_in_calls_here")
@pytest.mark.parametrize("act", ["another run", "a person"])
def test_cash_trial_itself_begins_no_evaluation_on_a_book_that_somebody_wrote_to_after_the_freeze(tmp_path, monkeypatch, act):
    """What rules a run between the two out (`_spare`): the training is charged its freeze, and then somebody else comes."""
    whole_trial = test_cash_trial.Made(tmp_path)
    real, came = cash_trial.charge_after, []

    def charge_after(book, run_id, *given, **more):
        found = real(book, run_id, *given, **more)
        if not came:
            came.append(run_id)
            other = TrialBook(whole_trial.path)
            try:
                if act == "a person":
                    other._db.executescript("UPDATE run SET state = 'cleared'; UPDATE tail SET held = 0; DELETE FROM handover")
                else:
                    script = using()
                    script.count, script.run_id = [round(whole_trial.clock.own * S), 0], "s"
                    plan = t0_entry.Plan("speed", "earlier", OTHER, "s", whole_trial.path, (DEP,), ("x",), enabled=True)
                    ran = t0_entry.run_t0(plan, other, "s", Budget(60, 3), ROLES, script.step, supervisor=script, meter=script.meter, outer_meter=script.meter, clock=script.clock, cores=lambda: 1, chunk=3)
                    assert (ran.outcome.code, ran.halted) == ("hand_limit", False)
            finally:
                other.close()
        return found

    monkeypatch.setattr(cash_trial, "charge_after", charge_after)
    found, _ = whole_trial.run()
    assert not found.valid and found.evaluation is None and came == ["run-t"], found.reason
    assert [run[0] for run in rows_at(whole_trial.path)["run"]] == ["run-t", *(["s"] if act == "another run" else [])]


def rows_at(path):
    book = TrialBook(path)
    try:
        names = {name for name, in book._db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        return {table: book._db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() if table in names else [] for table in TABLES}
    finally:
        book.close()


def whole_of(made, sql):
    db = sqlite3.connect(made.path)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_run_that_was_begun_with_less_left_of_its_share_than_it_was_given_is_none_of_the_entry_s(made, journal):
    """And one that cost more than the whole of what it was given is marked over, by its trial alone as well."""
    changed_to(made, journal)
    in_turn(made, ("speed", "old", shared_out(3, 0, 0, 0)), ("speed", "late", shared_out(3, 0, 0, 0)))
    tail = lambda ms, over: (("UPDATE tail SET ms = ?, over = ? WHERE run_id = 'old'", (ms, over)), *UNSEEN[:1])
    assert made.asked().gaps == ()
    changed(made, *tail(7_200_000 - 1 - 61_000, 1), *UNSEEN[1:])
    assert not [one for one in made.asked().gaps if one[2].startswith("call:")]  # (there is no more left for those that are planned)
    changed(made, *tail(7_200_000 - 61_000, 1))
    assert ("call:late", "share_exhausted") in {(one[2], one[4]) for one in made.asked().gaps} and balances(made.asked()) == []


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_refused_run_was_given_at_least_what_it_cost_and_so_much_was_left(made, journal):
    """Its limit is not written any more once a run came after it; but it is not marked over."""
    changed_to(made, journal)
    off = using()
    off.cores = None
    in_turn(made, ("speed", "old", using(3_000)), ("speed", "mid", off), ("cash", "late", using(3_000)))
    tails = lambda old, mid, over: (*(("UPDATE tail SET ms = ?, over = ? WHERE run_id = ?", one) for one in ((old, 1, "old"), (mid, over, "mid"))), *UNSEEN)
    said = lambda: {(one[2], one[4]) for one in made.asked().gaps if one[2].startswith("call:")}
    assert made.asked().gaps == ()
    changed(made, *tails(6_200_001 - 3, 999_000, 0))  # (`old`'s trial is 3 ms: a millisecond less than 1000 seconds were left, and 999 are certain)
    assert not said()
    changed(made, *tails(6_200_001 - 3, 999_001, 0))
    assert ("call:mid", "share_exhausted") in said()
    changed(made, *tails(6_200_001 - 3, 1_000_000, 1))  # (it can have been given two)
    assert not said()


@pytest.mark.parametrize("journal", JOURNALS)
def test_the_limit_a_refused_run_left_is_what_there_was_room_for(made, journal):
    """As long as it is written, it is that and not what the run cost."""
    changed_to(made, journal)
    off = using()
    off.cores = None
    in_turn(made, ("speed", "old", using(3_000)), ("speed", "mid", off))
    limit = lambda ms: ("UPDATE handover SET limit_ms = ?", (ms,))
    changed(made, ("UPDATE tail SET ms = 6200000 - 2, over = 1 WHERE run_id = 'old'", ()), *UNSEEN, limit(999_000))
    said = lambda: {(one[2], one[4]) for one in made.asked().gaps if one[2].startswith("call:")}
    assert not said()
    changed(made, limit(1_000_000))
    assert ("call:mid", "share_exhausted") in said()


# Whole books: runs of every share one after the other by the entry itself, on one meter, and what is done between them.


class Told(TrialBook):
    """A book that tells the machine when a trial is closed: what is used from there on is after it."""

    script = None

    def settle(self, *given, **more):
        self.script.done = True
        return super().settle(*given, **more)


class Went(Drawn):
    """`Drawn` for a run: and after its trial a little more, seldom at more readings than one, and seldom none that can be read."""

    done = False

    def meter(self):
        if not self.done:
            return super().meter()
        if self.rng.random() < 0.02:
            return None, None
        if self.rng.random() < 0.3:
            some = self.rng.choice((1, 2, 999, 1000, 1001, 2500, 45_000))
            self.count = [self.count[0] + some, self.count[1]] if self.rng.random() < 0.7 else [self.count[0], self.count[1] + some]
        return self.count[0] / 1e6, self.count[1] / 1e6

    def clock(self):
        return None if self.at is not None and self.at >= 0 and self.rng.random() < 0.01 else super().clock()


class Clockwork:
    """One machine's meter and clock, and what was done on it with one book: each run, what was booked to it after, an entry that was turned away
    - which keeps what the meter showed it - and a person who cleared the run that waits."""

    def __init__(self, path):
        self.book, self.count, self.now, self.halted = Told(path), [0, 0], 10**12, False
        for sql in ("PRAGMA synchronous = OFF", "PRAGMA journal_mode = MEMORY"):  # (nothing in it is to last)
            self.book._db.execute(sql)

    def went(self, own=0, children=0):
        self.count = [self.count[0] + own, self.count[1] + children]

    def run(self, kind, run_id, seconds, budget, script, cores=1, first=False, name=None, inputs=("x",)):
        self.now += (script.phase - self.now) % 1000 if script.phase else 0
        script.run_id, script.count, script.now, self.book.script = run_id, self.count, self.now, script
        plan = t0_entry.Plan(kind, "earlier", OTHER, run_id, self.book._path, (DEP,), inputs, first=first, enabled=True)
        found = t0_entry.run_t0(plan, self.book, name or run_id, Budget(seconds + 1, budget), ROLES, script.step, supervisor=script, meter=script.meter, outer_meter=script.meter,
                                clock=script.clock, cores=lambda: cores, chunk=budget, with_held=script.held, with_bound=script.bound)
        assert script.torn == []
        self.count, self.now, self.halted = script.count, script.now, self.halted or found.halted
        return found

    def charge(self, run_id, over=False, also=0):
        assert t0_entry.charge_after(self.book, run_id, lambda: (self.count[0] / 1e6, self.count[1] / 1e6), over=over, also=also) is not None

    def the_same(self, run_id, often, own, children):
        """What the charge before leaves if it is made so many times more: a microsecond more, and a millisecond; and that is the highest reading, or there was one."""
        if often > 0:
            self.went(often * own, often * children)
            self.book._db.execute("UPDATE tail SET ms = ms + ? WHERE run_id = ?", (often, run_id))
            self.book._db.execute("UPDATE handover SET own = ?, children = ? WHERE run_id = ?", (self.count[0] / 1e6, self.count[1] / 1e6, run_id))
            self.book._db.execute("UPDATE highest SET own = max(own, ?), children = max(children, ?)", (self.count[0] / 1e6, self.count[1] / 1e6))

    def turned_away(self, kind, run_id):
        assert self.run(kind, run_id, 1, 1, Script()).outcome.code == "run_started_before"

    def cleared(self):
        for sql in ("UPDATE run SET state = 'cleared'", "UPDATE tail SET held = 0", "DELETE FROM handover"):
            self.book._db.execute(sql)

    def looked_into(self, ran, ms=None, over=None):
        """A person clears a run that stopped the book: it ended as its outcome says, what is held for it is kept - or where nothing was,
        so much is written - and it is marked over where the book shows it, or as is said."""
        db, run_id = self.book._db, ran.plan.run_id
        trial = db.execute("SELECT cpu_ms, hands, budget_cpu_seconds FROM trial WHERE trial_id = ?", (ran.trial_id,)).fetchone()
        db.execute("UPDATE run SET ended = ? WHERE run_id = ? AND ended = ''", (json.dumps([ran.outcome.status, ran.outcome.code, ran.outcome.hands, trial[0], trial[1]] if trial else ["refused", ran.outcome.code, 0, 0, 0]), run_id))
        if not db.execute("SELECT * FROM tail WHERE run_id = ?", (run_id,)).fetchall():
            db.execute("INSERT INTO tail VALUES (?, ?, 0, 0)", (run_id, ms))
        took = sum(json.loads(line)["wall_us"] for one, *_, line in call_lines(db) if one == run_id) - 1
        if trial:
            db.execute("UPDATE tail SET over = max(over, ms + ? > ? OR ? > ?) WHERE run_id = ?", (trial[0], (trial[2] + 1) * 1000, took, (trial[2] + 1) * S, run_id))
        else:  # (what its limit was is not written: it is over for certain by more than the most there is)
            db.execute("UPDATE tail SET over = 1 WHERE run_id = ? AND ms > 1800000", (run_id,))
        if over is not None:
            db.execute("UPDATE tail SET over = ? WHERE run_id = ?", (over, run_id))
        self.cleared()
        self.halted = False

    def rows(self):
        names = {name for name, in self.book._db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        return {table: self.book._db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() if table in names else [] for table in TABLES}


TABLES = ("run", "trial", "call", "tail", "handover", "begun", "highest")


def doubts_of(rows):
    """What the summary makes of these rows, as it does of a book that has them (`_looked_at`)."""
    calls = {}
    for run_id, chunk, trial_id, line in rows["call"]:
        calls.setdefault(run_id, {})[chunk] = (trial_id, *book_judgment._read_line(run_id, chunk, line))
    return book_judgment.doubts(SimpleNamespace(
        runs={run[0]: run for run in rows["run"]}, trials={trial[0]: trial for trial in rows["trial"]}, calls=calls, tails={run: (ms, over, held) for run, ms, over, held in rows["tail"]},
        left={run: ((own, children), limit) for run, own, children, limit in rows["handover"]}, begun={run: (own, children) for run, own, children in rows["begun"]},
        top=rows["highest"][0][1:] if rows["highest"] else (0.0, 0.0)))


def let_by(rows, run_id):
    """How many milliseconds `cash_trial` can let a run go over its whole seconds: the evaluation of a first trial, by whose freeze
    something was booked to the training - all but those of a second - where that and its own seconds are no more than a run is given.
    What it asks of the training before it goes on, one after the other as it does; what it and the entry ask of both before; and how the
    entry writes down what each was given. (How often each was booked to: `retold`.)"""
    at = next(number for number, one in enumerate(rows["run"]) if one[0] == run_id)
    run, before = rows["run"][at], [one for one in rows["run"][:at][-1:] if f"{one[7]}-evaluation" == rows["run"][at][7]]
    if run[3:5] != ("cash", 0) or not before or run_id not in [one[0] for one in rows["begun"]]:
        return 0  # (it goes on from the book as it left it: from its training, that it takes over)
    (name, task, version, kind, first, depends_on, _, trial_id, state, ended), = before
    digests = []
    for stage, text in (("training", before[0][6]), ("evaluation", run[6])):
        names = json.loads(text)
        if json.dumps(names) != text or [one.partition(":")[0] for one in names] != ["phase", "rules", "feed", "schedule", "lineup", "snapshot", "streams"] or names[0] != f"phase:{stage}":
            return 0
        digests += [one.partition(":")[2] for one in names[1:]]
    if not all(len(one) == 16 and set(one) <= set("0123456789abcdef") for one in digests) or len(set(digests)) < 12:
        return 0  # (no two of these tests' are of the same thing)
    mine = [one for one in rows["trial"] if one[0] == run[7]]
    if mine and mine[0][4] not in [6 * 3 * groups * hands for groups in range(5, 56) for hands in range(1, 12)]:
        return 0
    if run[9] and json.loads(run[9])[1] in ("meter_failed", "usage_unknown", "supervisor_failed", "group_not_stopped"):  # never settled
        return 0
    costs = {one[0]: json.loads(one[9] or "[0, 0, 0, 0]")[3] + sum(tail[1] for tail in rows["tail"] if tail[0] == one[0]) for one in rows["run"]}
    cost, marked, limits = costs[run_id], [one[2] for one in rows["tail"] if one[0] == run_id] == [1], [one[3] for one in rows["handover"] if one[0] == run_id]
    seconds = mine[0][3] + 1 if mine else limits[0] // 1000 if limits else max(2, up(cost - 999) if not marked else 0)
    earlier_ = sum(costs[one[0]] for one in rows["run"][:rows["run"].index(before[0])] if one[3] == "cash")
    if seconds > 1799 or earlier_ + 1_800_000 + (seconds + 1) * 1000 > 43_200_000 or state != "cleared" or not run[7].startswith("cash:"):
        return 0  # (of the evaluation's budget the freeze took a millisecond at the least: it was a second more)
    trials, tails = [one for one in rows["trial"] if one[0] == trial_id], [one for one in rows["tail"] if one[0] == name]
    if (kind, first) != ("cash", 1) or (task, version, depends_on) != (run[1], run[2], run[5]) or not trials or not tails:
        return 0
    (status, _, hands, _, booked), (_, _, _, seconds, wanted, *_), (_, after, over, held) = json.loads(ended), *trials, *tails
    if seconds + 1 != cash_trial.FIRST_BUDGET.cpu_seconds or wanted % 2 or status not in ("completed", "stopped"):
        return 0
    return 999 if hands == wanted == booked and after and not held and not over else 0


def lived(path, rng, most=7):
    """A book that was written by the entry and what is done beside it, whatever the machine did."""
    machine, runs, first, freeze = Clockwork(path), [], None, None
    machine.went(rng.choice((0, 3, 5_000_000)), rng.choice((0, 0, 2_000_000)))
    kinds = rng.choice((("speed",), ("speed", "cash"), ("speed", "cash", "mtt")))
    for number in range(rng.randint(1, most)):
        kind, seconds = "cash" if first and rng.random() < 0.6 else rng.choice(kinds), rng.choice((1, 2, 60, 60, 1799))
        budget = rng.choice((1, 2, 3, 5))
        script = Went(rng, seconds, budget, wild=0.05)
        named = {}
        if kind == "cash" and first is None and rng.random() < 0.7:  # a first trial's training, and later its evaluation
            first, named = f"r{number}", {"first": True, "inputs": of_a_trial()[0] if rng.random() < 0.9 else ("x",)}
            if rng.random() < 0.8:  # as `cash_trial` trains, and well more often than not
                seconds, budget = 1799, 2
                script = Went(rng, seconds, budget, wild=0.05) if rng.random() < 0.4 else Script((Turn(2, took=5),), {2: (rng.choice((1, 999, 3_000_000)), 0, 5)})
        elif kind == "cash" and first and rng.random() < 0.8:
            named = {"name": f"{first}-evaluation", "inputs": of_a_trial()[1] if rng.random() < 0.9 else ("x",)}
            first = ""
            if rng.random() < 0.9:
                budget = rng.choice((90, 90, 108, 180))
                script = Went(rng, seconds, budget, wild=0.05) if rng.random() < 0.6 else Script((Turn(budget, took=5),), {2: (rng.choice((0, 1, 700_000)), rng.choice((0, 0, 1000)), 5)})
        ran = machine.run(kind, f"r{number}", seconds, budget, script, cores=None if rng.random() < 0.05 else 1, **named)
        if ran.halted:
            had = machine.book._db.execute("SELECT state FROM trial WHERE trial_id = ?", (ran.trial_id,)).fetchone()
            if had == ("unknown",) or not machine.book._db.execute("SELECT * FROM run WHERE run_id = ?", (f"r{number}",)).fetchall():
                break  # (no person can say what it used)
            machine.looked_into(ran, rng.choice((0, max((seconds + 1) * 1000 - ran.outcome.cpu_ms, 0))))
            continue
        if machine.book._db.execute("SELECT count(*) FROM run WHERE run_id = ?", (f"r{number}",)).fetchall() == [(0,)]:
            continue  # its share was used up: it was turned away
        runs.append((kind, f"r{number}"))
        if named.get("first") and rng.random() < 0.8:  # as `cash_trial` books its freeze: once
            was, = machine.book._db.execute("SELECT ms FROM tail WHERE run_id = ?", (f"r{number}",)).fetchone()
            machine.went(rng.choice((1, 1, 700, 1000, 1001, 2000, 2_345_678)), rng.choice((0, 0, 0, 1, 1500)))
            machine.charge(f"r{number}", over=rng.random() < 0.1)
            freeze = machine.book._db.execute("SELECT ms FROM tail WHERE run_id = ?", (f"r{number}",)).fetchone()[0] - was
            continue
        spare = -freeze % 1000 if freeze is not None and seconds < 1799 and let_by(machine.rows(), f"r{number}") else 0
        if spare and rng.random() < 0.8:  # ... and the evaluation's end
            cost = ran.outcome.cpu_ms + ran.outside_ms
            machine.went(max((seconds + 1) * 1000 - cost + rng.choice((0, 1, spare // 2, spare - 1, spare, spare + 1)), 1) * 1000 - rng.choice((0, 0, 999)), rng.choice((0, 0, 0, 1)))
            machine.charge(f"r{number}", also=-spare)
            if ran.outcome.code in ("completed", "hand_limit") and rng.random() < 0.6:  # ... and what the last reading shows after that
                cost, over = machine.book._db.execute("SELECT trial.cpu_ms + tail.ms, tail.over FROM run JOIN trial USING (trial_id) JOIN tail USING (run_id) WHERE run_id = ?", (f"r{number}",)).fetchone()
                machine.went(*rng.choice(((1, 0), (0, 1), (1, 1), (999, 0), (1000, 0), (1001, 0), (max((seconds + 1) * 1000 + spare - cost, 1) * 1000, 0))))
                machine.charge(f"r{number}", over=bool(over), also=-spare)
            continue
        for _ in range(rng.choice((0, 0, 1, 3))):
            done = rng.random()
            machine.went(rng.choice((0, 0, 1, 700, 1000, 2_000_000)), rng.choice((0, 0, 0, 1, 1500)))
            if done < 0.6:
                machine.charge(f"r{number}", rng.random() < 0.1, rng.choice((0, 0, 500)))
            elif done < 0.8:
                machine.turned_away(kind, runs[0][1])
            elif done < 0.85:
                machine.cleared()
                break
    return machine


def whole(us):
    return round(us * 1_000_000)


def up(us):
    return -(-us // 1000)


def turned_about(all_, turned):
    """As they are; or the other way around, or in any order."""
    all_ = list(all_)
    return all_ if turned is None else all_[::-1] if turned == 0 else random.Random(turned).sample(all_, len(all_))


def halves(much, own, children, ms, fine=lambda part: True, turned=None):
    """So many microseconds after a trial of the two counts, no more than there are, for no more than `ms` to be booked at once:
    as many of its children's as there can be, or as `turned` has it."""
    low, high = max(0, much - children), min(own, much)
    tries = {low, high, *(near // 1000 * 1000 + more for near in (low, high) for more in (0, 1, 2, 3, 1000, *(much % 1000 - less for less in (0, 1, 2, 3, 1000))))}
    return next(((one, much - one) for one in turned_about(sorted(tries), turned) if low <= one <= high and up(one) + up(much - one) <= ms and fine((one, much - one))), None)


def after_it(part, ms, used, limit, over):
    """(what there was as the run ended, what was booked after it: [(how often, a pair)], for `ms` in all) or None."""
    chunk, small, booked = list(part), [0, 0], sum(map(up, part))
    for place in (0, 1):  # a microsecond at a time, each booked as a millisecond, for as many as are wanted
        while booked < ms and (some := min(ms - booked, chunk[place])):
            booked += some - up(chunk[place]) + up(chunk[place] - some)
            chunk[place] -= some
            small[place] += some
    if booked != ms:
        return None
    later = [(count, pair) for count, pair in zip(small, ((1, 0), (0, 1)), strict=True) if count]
    if over or used + sum(map(up, chunk)) <= limit:
        return tuple(chunk), later
    return (0, 0), [(1, tuple(chunk)), *later]  # more than there was room for as it ended: it came after


def in_so_many(part, ms, times, fine):
    """([(own, children) microseconds of each booking], the milliseconds of the second) for so many bookings to be so many milliseconds and all of
    the microseconds, where they are `fine` - or None. The first is as much as there can be."""
    def split(much, each):
        low, high = [max((one - 1) * 1000 + 1, 0) for one in each], [one * 1000 for one in each]
        if not sum(low) <= much <= sum(high):
            return None
        for at in range(len(each)):
            low[at] += (some := min(high[at] - low[at], much - sum(low)))
            assert some >= 0
        return low

    def ways(all_, much, times):
        if times == 1:
            yield (all_,)
            return
        near = {0, 1, 2, all_, all_ - 1, all_ - 2, up(much), up(much) + 1}
        yield from ((one, *rest) for one in sorted(near) if 0 <= one <= all_ for rest in ways(all_ - one, max(much - one * 1000, 0), times - 1))

    if not ms * 1000 - 999 * 2 * times <= sum(part) <= ms * 1000:
        return None
    for own in range(up(part[0]), min(up(part[0]) + times, ms + 1)):
        mine = [(one, laid) for one in ways(own, part[0], times) if (laid := split(part[0], one))]
        theirs = [(one, laid) for one in ways(ms - own, part[1], times) if (laid := split(part[1], one))]
        for (one, laid), (two, beside) in itertools.product(mine, theirs):
            if fine(*(a + b for a, b in zip(one, two, strict=True))):
                return list(zip(laid, beside, strict=True)), one[1] + two[1]
    return None


def retold(path, ledger, rows):
    """`told_by`, where an evaluation used what it is let of a second, or where none did: what is shared by several runs is laid out in some ways."""
    for let, turned in ((True, None), (False, None), *((True, number) for number in range(60))):
        if (found := told_by(path, ledger, rows, let, turned)) == rows:
            break
    return found


def told_by(path, ledger, rows, let, turned):
    """The rows a course of readings leaves that was made for these very ones - by the real entry, guard and `charge_after` - or None
    where none was found. Nothing of the summary's own is used."""
    runs, calls, tails = [], {}, {run: one for run, *one in rows["tail"]}
    for run_id, _, _, line in rows["call"]:
        calls.setdefault(run_id, []).append(json.loads(line))
    trials, begun, left = {one[0]: one for one in rows["trial"]}, {run: one for run, *one in rows["begun"]}, {run: one for run, *one in rows["handover"]}
    top = [whole(one) for one in rows["highest"][0][1:]]
    for run_id, _, _, kind, *_, trial_id, _, ended in rows["run"]:
        state, code, hands, ms, booked = json.loads(ended)
        trial = trials.get(trial_id)
        book = trial and Closed(state, code, hands, booked, ms, trial[3], trial[4], tuple((one["ended"], one["cpu_us"], one["wall_us"], one["overlap_us"]) for one in calls.get(run_id, ())))
        spare = let_by(rows, run_id) if let else 0
        limit = (trial[3] + 1) * 1000 if trial else left[run_id][2] if run_id in left else min(max(2000, up(tails[run_id][0] - spare * (not tails[run_id][1])) * 1000), 1_800_000)
        named = {"first": rows["run"][len(runs)][4] == 1, "name": trial_id.partition(":")[2], "inputs": tuple(json.loads(rows["run"][len(runs)][6]))}
        runs.append(SimpleNamespace(run_id=run_id, named=named, spare=spare if limit < 1_800_000 else 0, kind=kind, book=book, limit=limit, tail=tails[run_id][0], over=tails[run_id][1], ms=ms, gap=(0, 0), code=code, held=False,
                                    groups=sum(one[1] for one in book.calls) if book else 0, shared=sum(one[3] for one in book.calls) if book else 0))
    fits = lambda run, total: total == 0 if run.book is None else by_the_guard(ledger, run.book, total) == run.book
    bounds = lambda run: (0, 0) if run.book is None else (max(run.groups, 0 if run.ms == run.book.seconds * 1000 and run.book.booked == run.book.budget else run.ms * 1000 - 999), run.ms * 1000)
    for at, run in enumerate(runs):  # an evaluation that is over by what it is let, and its training: that is booked to twice, and it once more
        run.times = None
        if run.spare and not run.over and (more := run.ms + run.tail - run.limit) > 0:
            first = next(one for one in runs if f"{one.named['name']}-evaluation" == run.named["name"])
            run.times, run.fine = 3, lambda end, *_, run=run: run.ms + end <= run.limit
            first.times, first.fine = 2, lambda end, freeze, first=first, more=more: -freeze % 1000 >= more and first.ms + end + freeze <= 1_800_000
            run.of = first
    laid_so = lambda run, part: in_so_many(part, run.tail, run.times, run.fine)
    for run, then in itertools.pairwise(runs):  # by a meter that gave nothing after the trial, and a person: just what was left of the limit; or a trial it failed in
        run.held = run.times is None and then.run_id not in begun and (run.code == "meter_failed" or (run.ms + run.tail == run.limit and (run.book is not None or 2000 <= run.tail)))
    start, known, some = (0, 0), False, []
    for number, run in enumerate(runs):
        some.append(run)
        after = runs[number + 1].run_id if number + 1 < len(runs) else None
        end = [whole(one) for one in (begun[after] if after in begun else left[run.run_id][:2] if after is None else ())]
        if not end:
            continue
        own, children = end[0] - start[0], end[1] - start[1]
        free = children - sum(one.shared for one in some)
        if min(own, free) < 0:
            return None
        apart = sum(one.groups - one.shared for one in some)
        if known and len(some) == 1:
            least, most = bounds(run)
            totals = own + children + apart
            lows = (total for total in range(max(least, totals - 1000 * run.tail, run.groups), most + 1))
            highs = (total for total in range(min(most, totals - run.tail), least - 1, -1))
            found = None
            for one_way in (lows, highs):
                tried = 0
                for total in itertools.islice(one_way, 2100):
                    if (part := halves(totals - total, own, free, run.tail, lambda part, run=run: run.times is None or laid_so(run, part))) and totals - total >= run.tail:
                        tried += 1
                        if fits(run, total):
                            found = total, part
                            break
                        if tried == 3:
                            break
                if found:
                    break
            if not found:
                return None
            run.total, run.part = found
            run.own = own - run.part[0]
        else:
            for one in some:
                least, most = bounds(one)
                if not fits(one, least):
                    if not fits(one, most):
                        return None
                    while least + 1 < most:
                        middle = (least + most) // 2
                        least, most = (least, middle) if fits(one, middle) else (middle, most)
                    least = most
                one.total, one.after = least, 0 if one.held else one.tail
                if one.times:  # the least that is so many milliseconds in so few bookings
                    lows = sorted({max(one.after, one.tail * 1000 - 999 * rounds) + more for rounds in range(7) for more in range(4)})
                    one.after = next((much for much in lows if halves(much, own, free, one.tail, lambda part, one=one: laid_so(one, part), turned)), None)
                    if one.after is None:
                        return None
            spare = own + children + apart - sum(one.total + one.after for one in some)
            if spare < 0:
                return None
            own_left, free_left = own, free
            for one in some:
                its = one.total - one.groups
                one.own = turned_about([most := min(its, own_left), *range(least := min(max(its - free_left, 0), most), most, (most - least) // 16 + 1)], turned)[0]
                own_left, free_left = own_left - one.own, free_left - (one.total - one.groups - one.own)
            for one in some:
                room = (own_left, free_left)
                needed = sum(two.after for two in some[some.index(one) + 1:])
                one.part = (0, 0) if one.held else next((part for much in (min(some, sum(room) - needed) for some in turned_about((*(1000 * one.tail - 1000 * less for less in range(3)), *((one.after + near + more for near in (999, 1998, 2997, 3996, 4995, 5994, 0) for more in range(4)) if one.times or turned else ())), turned)) if much >= one.after and (part := halves(much, *room, one.tail, lambda part, one=one: one.times is None or laid_so(one, part), turned))), None) \
                    or (None if one.times else halves(one.after, *room, one.tail, turned=turned))
                if one.part is None:
                    return None
                own_left, free_left = room[0] - one.part[0], room[1] - one.part[1]
            place = 0 if not known else 1
            some[place].gap, some[place].lost = (own_left, free_left), known and (own_left or free_left)
        start, known, some = end, after in begun, []
    if os.path.exists(path):
        os.remove(path)
    machine = Clockwork(path)
    for number, run in enumerate(runs):
        if number and ((run.kind == runs[number - 1].kind and run.run_id not in begun) or getattr(run, "lost", False)):
            machine.cleared()
        machine.went(*run.gap)
        if run.times:
            if (so := laid_so(run, run.part)) is None:
                return None
            (end, *then), run.freeze = so
            laid = end, [(1, one) for one in then if any(one)]
        elif (laid := ((0, 0), []) if run.held else after_it(run.part, run.tail, run.ms, run.limit, run.over)) is None:
            return None
        ended, later = laid
        if run.book is None:
            script = Script(costs={0: (*ended, 0)})
            script.last, script.dead = -1, 0 if run.held else None
            ran = machine.run(run.kind, run.run_id, run.limit // 1000 - 1, 1, script, cores=None, **run.named)
        else:
            for script in made_for(run.book, run.total):
                if left_by(ledger, script, run.book.seconds, run.book.budget) == run.book:
                    break
            again, own = Script(script.turns, script.costs, script.loose, script.dumb, script.dead, last=script.last, phase=script.phase, untied=script.untied), run.own
            for place in sorted(again.costs):  # what is no call's is this process's own as far as that goes, and its children's
                free, seen, took = again.costs[place]
                again.costs[place] = min(free, own), seen + free - min(free, own), took
                own -= min(free, own)
            again.costs[again.last + 1] = (*ended, 0)
            if run.held and again.dead is None:
                again.dead = again.last + 1
            if not run.over and sum(one[2] for one in run.book.calls) - 1 == run.limit * 1000:
                machine.now = months(run.limit * 1000, machine.now)
            ran = machine.run(run.kind, run.run_id, run.book.seconds, run.book.budget, again, **run.named)
        if run.held:
            machine.looked_into(ran, run.tail, run.over)
        for often, (own, children) in later:
            for _ in range(min(often, 40)):
                machine.went(own, children)
                machine.charge(run.run_id, also=-(-run.of.freeze % 1000) if run.times and hasattr(run, "of") else 0)
            machine.the_same(run.run_id, often - 40, own, children)
        if run.over and not machine.book._db.execute("SELECT over FROM tail WHERE run_id = ?", (run.run_id,)).fetchone()[0]:
            machine.charge(run.run_id, over=True)
    if tuple(top) != tuple(machine.count) and all(was >= is_ for was, is_ in zip(top, machine.count, strict=True)):
        machine.count = list(top)
        machine.turned_away(runs[-1].kind, runs[0].run_id)
    found = machine.rows()
    machine.book.close()
    return found


# (table, column, and where the same number is once more: table, column) of every number of a book, but for those of a line
NUMBERS = (("trial", 6, "run"), ("trial", 5, "run"), ("trial", 3, "handover"), ("trial", 4, None), ("tail", 1, None), ("tail", 2, None), ("begun", 1, None), ("begun", 2, None),
           ("handover", 1, None), ("handover", 2, None), ("handover", 3, None), ("handover", 1, "highest"), ("handover", 2, "highest"), ("highest", 1, None), ("highest", 2, None))


def other_books(rows):
    """(what was altered, the rows with one number another, or one and its copy in the other row): one more or less, nothing, the limit, and
    more or less by as much as each other number there is, in whole milliseconds or microseconds."""
    sizes = {1, 999, 1000, *(one * by for table, place in (("trial", 6), ("tail", 1)) for row in rows[table] for one in row[place:place + 1] for by in (1, 1000)),
             *(json.loads(line)[key] for *_, line in rows["call"] for key in ("cpu_us", "wall_us", "overlap_us")),
             *(abs(whole(one[place]) - whole(two[place])) for one, two in itertools.combinations([*rows["begun"], *rows["handover"], *rows["highest"]], 2) for place in (1, 2))}

    of = {run[0]: run[7] for run in rows["run"]}

    def about(now, *more):
        return sorted({one for one in (0, *more, *(now + by * size for size in sizes for by in (1, -1))) if one >= 0 and one != now})

    def put(table, at, row):
        return {**rows, table: [*rows[table][:at], tuple(row), *rows[table][at + 1:]]}

    for table, place, copy in NUMBERS:
        for at, row in enumerate(rows[table]):
            exact = table in ("begun", "handover", "highest") and place != 3
            was = whole(row[place]) if exact else row[place]
            trial = next((one for one in rows["trial"] if one[0] == of.get(row[0])), None)
            values = (1 - was,) if (table, place) == ("tail", 2) else (was - 1, was + 1, was - 1000, was + 1000, 1, 1999, 2500, 1_800_000, 1_801_000) if (table, place) == ("handover", 3) \
                else (was - 1, was + 1, 1, was + 18, was - 18, 90) if place == 4 else (was - 1, was + 1, 1) if place in (3, 5) else about(was, *((row[3] * 1000,) if table == "trial" else ((trial[3] + 1) * 1000 - trial[6] if trial else 2000,) if table == "tail" else ()))
            for value in values:
                if value < 0 or (place in (3, 4) and value == 0):
                    continue
                kept = value / 1e6 if exact else value
                found = put(table, at, (*row[:place], kept, *row[place + 1:]))
                if copy == "run":
                    ended = json.loads(rows["run"][at_run := next(number for number, run in enumerate(rows["run"]) if run[7] == row[0])][9])
                    ended[3 if place == 6 else 4] = value
                    found["run"] = put("run", at_run, (*rows["run"][at_run][:9], json.dumps(ended)))["run"]
                elif copy == "handover":
                    found["handover"] = [(*one[:3], (value + 1) * 1000) if of[one[0]] == row[0] else one for one in rows["handover"]]
                elif copy == "highest":
                    found["highest"] = [(*one[:place], kept, *one[place + 1:]) for one in rows["highest"]]
                yield f"{table}.{place}{copy or ''} of {at}: {was} -> {value}", found
    for at, run in enumerate(rows["run"]):
        for value in {'["x"]', *map(json.dumps, of_a_trial())} - {run[6]}:
            yield f"inputs of {at}: {value[:20]}", put("run", at, (*run[:6], value, *run[7:]))
        ended = json.loads(run[9])
        for value in {ended[2] - 1, ended[2] + 1, 0} - {ended[2], -1}:
            yield f"hands of {at}: {value}", put("run", at, (*run[:9], json.dumps([*ended[:2], value, *ended[3:]])))
    for at, (*row, line) in enumerate(rows["call"]):
        said = json.loads(line)
        for key in ("cpu_us", "wall_us", "overlap_us"):
            beside = sum(json.loads(one[3])["wall_us"] for one in rows["call"] if one[0] == row[0]) - said["wall_us"]
            given = next((one[3] for one in rows["trial"] if one[0] == row[2]), 0) * S - beside
            for value in about(said[key], said["cpu_us"], *((given + more + much for more in (0, S) for much in (0, 1, 2)) if key == "wall_us" else ())):
                if key == "wall_us" or (value if key == "overlap_us" else said["overlap_us"]) <= (said["cpu_us"] if key == "overlap_us" else value):
                    yield f"{key} of {row[:2]}: {said[key]} -> {value}", put("call", at, (*row, json.dumps({**said, key: value}, sort_keys=True, separators=(",", ":"))))



@pytest.mark.parametrize("seed", range(4))
def test_whatever_is_run_one_after_the_other_the_entry_leaves_no_doubt(tmp_path, seed):
    """Up to seven runs of three shares, whatever they use and share, whatever is booked after them, who is turned away, what is cleared."""
    halted = 0
    for number in range(120):
        machine = lived(str(tmp_path / f"{number}.db"), random.Random(seed * 1_000_000 + number))
        rows = machine.rows()
        machine.book.close()
        halted += machine.halted
        assert doubts_of(rows) == [], (seed, number)
    assert halted < 30


@pytest.mark.parametrize("seed", range(4))
def test_whatever_is_altered_in_a_whole_book_is_told_or_the_entry_leaves_it_so(ledger, tmp_path, seed):
    """One number another, or one and its copy: what is accepted, the real entry, guard and `charge_after` leave to the letter - every
    row of every table - for a machine that was made for it. (It is not all that is accepted: so many of each book as are drawn.)"""
    refused, left = 0, 0
    for number in range(12):
        rng = random.Random(7_000_000 + seed * 1_000_000 + number)
        machine = lived(str(tmp_path / f"{number}.db"), rng, 3)
        rows, halted = machine.rows(), machine.halted
        machine.book.close()
        if halted or not rows["handover"]:
            continue
        accepted = [("itself", rows)]
        for one in other_books(rows):
            if doubts_of(one[1]):
                refused += 1
            else:
                accepted.append(one)
        for what, other in [accepted[0], *rng.sample(accepted[1:], min(12, len(accepted) - 1))]:
            assert retold(str(tmp_path / "again.db"), ledger, other) == other, (seed, number, what)
            left += 1
    assert refused > 500 and left > 60


# every column the summary could rest on, altered alone: what it is made -> (table, row, column, value)
ROWS = {"run": "run_id", "trial": "trial_id", "tail": "run_id", "handover": "run_id", "call": "run_id"}
COLUMNS = {
    "run": {"run_id": "zz", "task": "other", "version": "e" * 40, "kind": "mtt", "first": 1, "depends_on": "[1]", "inputs": "{", "trial_id": "speed:zz", "state": "pending",
            "ended": '["completed","completed",2,500,2]'},
    "trial": {"trial_id": "speed:zz", "state": "failed", "code": "other", "budget_cpu_seconds": 61, "budget_hands": 3, "hands": 3, "cpu_ms": 501},
    "tail": {"run_id": "zz", "ms": -1, "over": 2, "held": 1},
    "handover": {"run_id": "zz", "own": -1.0, "children": "x", "limit_ms": 0},
    "call": {"run_id": "zz", "chunk": 7, "trial_id": "speed:zz", "line": "{}"},
}
ANOTHER = [(table, column, value) for table, columns in COLUMNS.items() for column, value in columns.items()]
@pytest.mark.parametrize("table, column, value", ANOTHER, ids=[f"{table}.{column}" for table, column, _ in ANOTHER])
def test_each_column_altered_alone_is_a_gap_and_leaves_no_balance(made, table, column, value):
    earlier(made)
    assert made.asked().gaps == ()
    row = "late" if table != "trial" else "speed:late"
    changed(made, (f"UPDATE {table} SET {column} = ? WHERE {ROWS[table]} = ?", (value, row)))
    found = made.asked()
    for which in UNDERTAKINGS:
        missing = found.missing(which)
        assert missing["run_ids"] and missing["taking_away"] and not [one for one in found.lines if "left:" in one[4]]


SAID = {"task": "other", "version": "e" * 40, "run_id": "zz", "chunk": 2, "group": f"{ROOT}/zz-1", "ended": "raised", "exit": "unsaid", "cpu_us": None, "overlap_us": 6, "wall_us": None}


@pytest.mark.parametrize("key", SAID)
def test_each_thing_a_line_says_altered_alone_is_a_gap(made, key):
    earlier(made)
    changed(made, line_of("late", 1, **{key: SAID[key]}))
    found = made.asked()
    assert found.complete is False and any(item.startswith("call:late:1") for item, _ in found.missing("trial")["taking_away"])


NOTES = {
    "a closing not confirmed": ("INSERT INTO unconfirmed VALUES ('speed:old')", "settle_unconfirmed"),
    "a meter that went back": ("INSERT INTO anomaly (run_id, own, children) VALUES ('old', 1, 1)", "meter_went_back"),
    "a first start of nobody's": ("INSERT INTO once VALUES ('first_trial', 'cash:x', 't', 'v', 'r')", "book_inconsistent"),
    "a trial of no run": ("INSERT INTO trial VALUES ('speed:zz', 'completed', 'completed', 60, 2, 2, 5)", "book_inconsistent"),
    "a use of no run": ("INSERT INTO tail VALUES ('zz', 5, 0, 0)", "book_inconsistent"),
    "a reading left by no run": ("INSERT INTO handover VALUES ('zz', 1, 1, 5)", "run_left"),
}


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("what", NOTES)
def test_a_note_or_a_row_of_nobody_s_stops_the_book_and_there_is_no_account_of_the_calls(made, journal, what):
    earlier(made, journal)
    sql, word = NOTES[what]
    changed(made, (sql, ()))
    found = made.asked()
    for which in UNDERTAKINGS:
        assert any(item == "book" and word in said.split(",") for item, said in found.missing(which)["taking_away"])
    assert not [one for one in found.lines if "left:" in one[4]]


# ------------------------------------------------------------------ one committed view under all that is said of the book


UNSAID, SOUND = line_of("old", 1, exit="unsaid"), line_of("old", 1)
MARK, NO_MARK = ("INSERT INTO unconfirmed VALUES ('speed:old')", ()), ("DELETE FROM unconfirmed", ())


def taking(run):
    """The name of a run that is planned, taken by a run that was refused as it was registered; and the same undone."""
    trial_id = {"speed-b": "speed:zz", "run-e": "cash:zz"}[run]
    kind = trial_id.partition(":")[0]
    return ((("INSERT INTO run VALUES (?, 'earlier', ?, ?, 0, '[]', '[]', ?, 'cleared', ?)", (run, OTHER, kind, trial_id, json.dumps(["refused", "bad_plan", 0, 0, 0]))),
             ("INSERT INTO tail VALUES (?, 0, 0, 0)", (run,)), ("UPDATE run SET rowid = 99 WHERE run_id = 'late'", ())),
            (("DELETE FROM run WHERE run_id = ?", (run,)), ("DELETE FROM tail WHERE run_id = ?", (run,))))


class Between:
    """Somebody else's commits at fixed moments of one asking: as one of the undertakings is gathered, and after it."""

    def __init__(self, made, monkeypatch, states, now=None, before=None, after=None):
        self.made, self.states, self.now, self.commits = made, states, now, 0
        self.before, self.after = before or {}, after or {}
        real, count = run_material.gathered, []

        def gathered(*given, **more):
            count.append(1)
            self.to(self.before.get(len(count)))
            found = real(*given, **more)
            self.to(self.after.get(len(count)))
            return found

        monkeypatch.setattr(run_material, "gathered", gathered)

    def to(self, name):
        if name is None or name == self.now:
            return
        if self.now is not None:
            changed(self.made, *self.states[self.now][1])
            self.commits += 1
        changed(self.made, *self.states[name][0])
        self.now = name

    def asked(self):
        return material(self.made.timing, self.made.trial, (), self.made.source, CLEAR, True)


UNFINISHED = {"A": ((UNSAID,), (SOUND,)), "B": ((MARK,), (NO_MARK,))}  # an exit not said; a closing not confirmed
NAMED = {"A": taking("run-e"), "B": taking("speed-b")}  # each fits the one undertaking, and has a name of the other's
SWITCHES = {  # the two states, the moments of each - before and after what is gathered of the first and of the second
    "to and fro at each": (UNFINISHED, {1: "A", 2: "A"}, {1: "B", 2: "B"}),
    "between the two": (NAMED, {1: "A", 2: "B"}, {}),
    "between the two, and back": (NAMED, {1: "A", 2: "B"}, {2: "A"}),
}


@pytest.fixture(params=["DELETE", "WAL", "WAL kept open"])
def booked(made, request):
    """`made` on a book with a history: and with a log, also while this process keeps the book open."""
    earlier(made, request.param.split()[0])
    book = TrialBook(made.path) if request.param.endswith("open") else None
    yield made
    if book is not None:
        book.close()


@pytest.mark.parametrize("what", SWITCHES)
def test_two_states_neither_of_which_would_do_are_not_put_together(booked, monkeypatch, what):
    states, before, after = SWITCHES[what]
    with monkeypatch.context() as patched:
        between = Between(booked, patched, states)
        for name in ("A", "B"):  # each of them, standing still, is refused
            between.to(name)
            assert between.asked().complete is False
    between = Between(booked, monkeypatch, states, "B", before, after)
    found = between.asked()
    assert between.commits >= 1 and found.complete is False
    held = [one for one in found.lines if one[3] == "held" and (one[2] in ("both:state", "both:share") or one[2].startswith("call:") or one[2] in ("0:book", "1:book", "0:run_id", "0:entry"))]
    assert held == [] and not [one for one in found.lines if "ms" in one[4]]  # what was given of it before is taken back, for both
    for which in UNDERTAKINGS:
        assert ("book", "book_changed_between") in found.missing(which)["taking_away"]


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_use_booked_after_it_was_gathered_takes_the_balance_back(made, monkeypatch, journal):
    """A state that would do before, and one that would do after, each with a balance of its own: neither is given."""
    earlier(made, journal)
    more = {"A": ((), ()), "B": ((("UPDATE tail SET ms = 93 WHERE run_id = 'old'", ()),), ())}
    found = Between(made, monkeypatch, more, "A", after={2: "B"}).asked()
    assert found.complete is False and not [one for one in found.lines if "ms" in one[4]]
    assert ("0:speed:balance", "not_known") in found.missing("timing")["history"] and ("0:cash:balance", "not_known") in found.missing("trial")["history"]
    monkeypatch.undo()
    monkeypatch.setattr(copy_evidence, "named", lambda given: given)
    assert [one[4] for one in made.asked().lines if one[2] == "0:speed:balance"] == [f"left:{7_200_000 - 2 * 507 - 86}ms"]


SAYS = {"used_ms": (("speed", 6),), "left_ms": (("speed", 6),), "unknown": (("speed", ("x",)),), "stops": (("halted", ""),), "waiting": "old", "names": ("old",), "first_taken": True,
        "calls": (1, 0, 5, 8)}


@pytest.mark.parametrize("key", SAYS)
def test_each_answer_from_the_book_is_held_to_the_one_view_by_itself(monkeypatch, key):
    account = SimpleNamespace(used_ms={"speed": 5}, left_ms={"speed": 5}, unknown={"speed": ()}, stops=(), waiting=None, names=(), first_taken=False)
    answer = {"used_ms": (("speed", 5),), "left_ms": (("speed", 5),), "unknown": (("speed", ()),), "stops": (), "waiting": None, "names": (), "first_taken": False, "calls": (1, 0, 5, 7)}
    monkeypatch.setattr(run_material.prestart_check, "_booked", lambda *_: (7, None))
    stage, asked = SimpleNamespace(plan=None, supervisor=SimpleNamespace(run_id="x")), lambda said: SimpleNamespace(evidence=tuple(said.items()))
    assert run_material._same(None, account, (), asked(answer), stage) is True
    assert run_material._same(None, account, (), asked({**answer, key: SAYS[key]}), stage) is False


def test_what_is_booked_of_a_call_on_record_is_taken_back_with_the_rest(made, monkeypatch):
    """A supervisor that has made a call already: that it is booked was read in the book too, and so were the shares."""
    stage = made.timing.stages[0]
    stage.supervisor.records.append({"task": stage.plan.task, "version": stage.plan.version, "run_id": "speed-a", "ended": "returned", "cpu_us": 5, "least_cpu_us": 5, "wall_us": 7,
                                     "group_gone": True})
    earlier(made)
    given = (Earlier("speed", stage.plan.task, stage.plan.version, "speed-a", 5, True, stage.plan.depends_on, stage.plan.inputs, source="a fixture"),)
    asked = lambda: material(made.timing, made.trial, given, made.source, CLEAR, True)
    of_book = lambda found: {one[2]: one[3:5] for one in found.lines if one[0] == "timing" and one[2].rpartition(":")[2] in ("reclaimed", "share")}
    was = of_book(asked())
    assert was["0:reclaimed"][0] == was["1:reclaimed"][0] == was["1:share"][0] == "held"
    Between(made, monkeypatch, {"A": ((), ()), "B": ((MARK,), ())}, "A", after={2: "B"})
    now = of_book(asked())
    assert now["0:reclaimed"] == now["1:share"] == ("gap", "book_changed_between") and now["1:reclaimed"][0] == "held"  # (of no call no book was asked)


@pytest.mark.parametrize("journal", ["DELETE", "WAL", "WAL kept open"])
def test_another_file_in_the_book_s_place_while_the_one_view_is_read(made, monkeypatch, journal):
    """Byte for byte the same, and not the file that was read: also with a log, where nothing else is asked of it."""
    earlier(made, journal.split()[0])
    other, away, real = made.path + ".other", made.path + ".away", run_material.read
    with open(made.path, "rb") as was, open(other, "wb") as copy:
        copy.write(was.read())
    keeper = TrialBook(made.path) if journal.endswith("open") else None  # (last: to close the file takes this process's locks on it away)

    def put_there(view):
        os.rename(made.path, away)
        os.rename(other, made.path)
        return real(view)

    monkeypatch.setattr(run_material, "read", put_there)
    try:
        found = material(made.timing, made.trial, (), made.source, CLEAR, True)
    finally:
        os.rename(away, made.path)
        if keeper is not None:
            keeper.close()
    assert found.complete is False and ("book", "book_changed_between") in found.missing("trial")["taking_away"] and not [one for one in found.lines if "left:" in one[4]]


def test_a_view_that_is_in_doubt_is_let_go_of(made, monkeypatch):
    views, real = [], run_material._opened
    monkeypatch.setattr(run_material, "_opened", lambda *given: views.append((real(*given)[0], "book_mismatch")) or views[-1])
    assert run_material._view(made.path) == (None, "book_mismatch")
    with pytest.raises(sqlite3.ProgrammingError):
        views[0][0]._db.execute("SELECT 1")


def test_a_book_that_stands_still_is_said_whole(booked, monkeypatch):
    between = Between(booked, monkeypatch, {})
    found = between.asked()
    assert (found.complete, found.gaps, between.commits) == (True, (), 0)
    assert [one[4] for one in found.lines if one[2] == "0:speed:balance"] == [f"left:{7_200_000 - 2 * 507}ms"]


@pytest.mark.parametrize("name", ["read", "audit"])
def test_a_commit_while_the_one_view_is_read(booked, monkeypatch, name):
    """A book that is kept open with a log is read in a transaction: what is committed meanwhile is not in it, and what
    is said is true of what was. One that is read as a file that does not change must not have."""
    real = getattr(run_material, name)

    def after(*given):
        found = real(*given)
        changed(booked, UNSAID)
        return found

    monkeypatch.setattr(run_material, name, after)
    kept = os.path.exists(booked.path + "-shm")
    found = material(booked.timing, booked.trial, (), booked.source, CLEAR, True)
    assert found.complete is kept
    if not kept:
        assert found.missing("trial")["taking_away"] == (("book", "book_changed_between"),) and not [one for one in found.lines if "left:" in one[4]]


@pytest.mark.parametrize("journal", JOURNALS)
def test_changes_too_near_each_other_for_the_clock_are_found_by_the_bytes(made, monkeypatch, journal):
    earlier(made, journal)
    real, marks = run_material.read, run_material._marks(made.path)
    monkeypatch.setattr(run_material, "_marks", lambda path: marks)
    monkeypatch.setattr(run_material, "read", lambda view: (real(view), changed(made, UNSAID))[0])
    assert ("book", "book_changed_between") in material(made.timing, made.trial, (), made.source, CLEAR, True).missing("timing")["taking_away"]


def test_a_file_put_in_the_book_s_place_and_taken_away_again(booked, monkeypatch):
    """Another book stood at the path while the first undertaking was gathered - one that would have done."""
    if os.path.exists(booked.path + "-shm"):
        pytest.skip("a book that is open with a log is not moved about")
    other, away = booked.path + ".other", booked.path + ".away"
    TrialBook(other).close()
    real, count = run_material.gathered, []

    def gathered(*given, **more):
        count.append(1)
        if len(count) == 1:
            os.rename(booked.path, away)
            os.rename(other, booked.path)
        found = real(*given, **more)
        if len(count) == 1:
            os.rename(booked.path, other)
            os.rename(away, booked.path)
        return found

    monkeypatch.setattr(run_material, "gathered", gathered)
    found = material(booked.timing, booked.trial, (), booked.source, CLEAR, True)
    assert found.complete is False and ("book", "book_changed_between") in found.missing("trial")["taking_away"]


def gone_away(made):
    os.remove(made.path)


def being_written(made):
    with open(made.path + "-journal", "wb") as file:
        file.write(b"x")


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("act, word", [(gone_away, "book_unverifiable"), (being_written, "book_being_written")])
def test_a_book_that_cannot_be_read_any_more_leaves_nothing_said_of_it(made, monkeypatch, journal, act, word):
    """It was read for both undertakings, and all of it was well. What it says now nobody knows."""
    earlier(made, journal)
    real, count = run_material.gathered, []

    def gathered(*given, **more):
        found = real(*given, **more)
        count.append(found.complete)
        if len(count) == 2:
            act(made)
        return found

    monkeypatch.setattr(run_material, "gathered", gathered)
    found = material(made.timing, made.trial, (), made.source, CLEAR, True)
    assert count == [True, True] and found.complete is False
    for which, kind in (("timing", "speed"), ("trial", "cash")):
        missing = found.missing(which)
        assert missing["taking_away"][-1] == ("book", word) and (f"0:{kind}:balance", "not_known") in missing["history"] and ("0:book", word) in missing["run_ids"]


def test_two_books_are_not_one_view(made, tmp_path):
    """Each undertaking on a book of its own that is well: there is no balance of either, for a share is one."""
    (tmp_path / "other").mkdir()
    path = str(tmp_path / "other" / "t0.db")
    TrialBook(path).close()
    made.trial = replace(made.trial, stages=tuple(replace(stage, plan=replace(stage.plan, book_path=path)) for stage in made.trial.stages))
    found = made.asked()
    for which, kind in (("timing", "speed"), ("trial", "cash")):
        assert (f"0:{kind}:balance", "not_known") in found.missing(which)["history"] and ("book", "another_book") in found.missing(which)["taking_away"]


def test_the_records_beside_the_book_are_counted_in_the_one_view_too(made):
    earlier(made)
    made.history = (Earlier("speed", "before", SHA, "before", 93, True, source="a fixture"), Earlier("speed", "before", SHA, "before", 93, True, source="a fixture"))
    found = made.asked()
    assert found.complete is True and [one[4] for one in found.lines if one[2] == "1:speed:balance"] == [f"left:{7_200_000 - 2 * 507 - 93}ms"]
    assert book_judgment.call_lines is call_lines
