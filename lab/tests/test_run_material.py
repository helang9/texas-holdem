"""CASH-10D: what is gathered for the two undertakings, on made-up runs, a made-up host and temporary books.

Issue #1, plan 8214497449 (10D). Nothing is started, booked or taken away by what is tested here. The files, inputs and
hosts here are stand-ins; the real manifest, and what both entries make of the same, are in
`test_frozen_material_store`, which needs the joint copy.
"""

import hashlib
import json
import os
import sqlite3
from dataclasses import dataclass, replace
from types import SimpleNamespace

import pytest

from training import copy_evidence, run_material, t0_entry, trial_guard
from training.cgroup_system import CgroupSystem
from training.group_supervisor import GroupSupervisor
from training.ledger_audit import ON_RECORD, Earlier
from training.run_material import HEADINGS, UNDERTAKINGS, Material, Planned, material
from training.trial_guard import Budget, Supervised, TrialBook, call_lines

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
        db.execute("INSERT INTO handover VALUES ('late', 1.5, 0.5, 61000)")
        db.execute("INSERT INTO highest VALUES (1, 1.5, 0.5)")
        db.execute("INSERT INTO begun VALUES ('late', 1.5, 0.5)")  # (all of it was used by its groups)
    finally:
        db.close()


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


def beside(missing, word="calls_in_doubt"):
    """What is missing of one undertaking but for its calls, and that this is all that rests on the book: nothing of its
    names, its state or its sums is held, and there is no balance."""
    kind = next(item.split(":")[1] for item, _ in missing["history"] if item.endswith(":balance"))
    assert set(missing) == {"run_ids", "history", "taking_away"} and set(missing["run_ids"]) == {(item, word) for item in RESTS}, missing
    assert set(missing["history"]) == {(item, word) for item in OF_SUMS} | {(f"{number}:{kind}:balance", "not_known") for number in (0, 1)}, missing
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
        assert missing["taking_away"] == ((f"call:old:1:{item}", word),) and set(missing["run_ids"]) == {(f"{number}:entry", "use_in_doubt") for number in (0, 1)}
        assert set(missing["history"]) == {(item, "use_in_doubt") for item in OF_SUMS} | {(f"{number}:{kind}:balance", "not_known") for number in (0, 1)}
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
              for number, ended in enumerate(ends, 1)))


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
    "it failed by a step, and the last returned": (("failed", "step_failed", 2, "returned"), "late:1 another_end"),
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
    "not held any more, and a call more": (("failed", "not_held", 1, *("returned",) * 2), "late:2 more_than_hands"),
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
    return run, trial, {number: {"ended": ended, "cpu_us": used, "wall_us": took} for number, (ended, used, took) in enumerate(book.calls, 1)}


def amiss(book):
    """What the one table says of a closed trial, by itself: [] of one the guard can have left."""
    run, trial, lines = rows_of(book)
    word = run_material._account(run, trial, None, None)
    return [(None, word)] if word else run_material._closing(trial, book.hands, lines)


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
    calls: tuple = ()  # of each: (how it ended, the group's microseconds, how long it took)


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
    assert came == set(run_material._WAYS)


@dataclass(frozen=True)
class Turn:
    """One call of a `Script`: the permits it asks for, and one more that is refused; what is made of it; what its line says."""

    hands: int = 0
    how: str = "returned"  # or raised, stopped; bad, more: another answer than its hands; group, not_yet; mute, fails; no_group
    refused: bool = False
    says: str | None = None
    used: int = 0
    told: int | None = None  # what the guard is told of that, where it is not the same
    took: int = 0
    seen: bool = False  # what it used is in the children's count too


class Failed(Exception):
    def __init__(self, least):
        super().__init__()
        self.least_cpu_us = least


class Script:
    """A machine that does what it is told at each reading the guard takes: `costs` {number of the reading: (own, children's,
    clock's microseconds)}, those at which what it is held to does not stand (`loose`), at which the clock (`dumb`) or a count of
    the meter (`dead`) gives nothing."""

    task, version, run_id = "earlier", OTHER, "late"

    def __init__(self, turns=(), costs=(), loose=(), dumb=None, dead=None, first=-1):
        self.turns, self.costs, self.loose, self.dumb, self.dead, self.first = turns, dict(costs), loose, dumb, dead, first
        self.at, self.count, self.made, self.handed, self.records, self.was = None, [5_000_000, 2_000_000], [], self, (), {}
        self.now = 1_000_000_000

    def ready(self):
        self.at = self.first
        return True

    def meter(self):
        if self.at is not None:
            self.at += 1
            own, children, took = self.costs.get(self.at, (0, 0, 0)) if self.at >= 0 else (0, 0, 0)
            self.count, self.now = [self.count[0] + own, self.count[1] + children], self.now + took
        return self.count[0] / 1e6, None if self.at is not None and self.at == self.dead else self.count[1] / 1e6

    def clock(self):
        return None if self.at is not None and self.at == self.dumb else self.now / 1e6

    def held(self):
        return "gone" if self.at is not None and self.at in self.loose else None

    def step(self, _request, _seeds, _opponents, permit):
        turn, given = self.made[-1], 0
        while given < turn.hands and permit():
            given += 1
        if turn.refused:
            assert permit() is False
        return {"bad": "x", "more": given + 1}.get(turn.how, given)

    def call(self, step, args, _cpu_left, _wall_left):
        turn = self.turns[len(self.made)] if len(self.made) < len(self.turns) else Turn()
        self.made.append(turn)
        value, ended = step(*args), turn.how if turn.how in ("raised", "stopped") else "returned"
        if turn.how != "no_group":
            text_, number = their(self.run_id, len(self.made), ended=turn.says or ended, cpu_us=turn.used, wall_us=turn.took), len(self.made)
            self.records += (SimpleNamespace(run_id=self.run_id, chunk=number, cpu_us=turn.used, text=lambda: text_),)
        if turn.how in ("fails", "no_group"):
            raise Failed(turn.used if turn.told is None else turn.told)
        waited = "not_yet" if turn.how == "not_yet" else turn.used if turn.seen else None
        return None if turn.how == "mute" else Supervised(turn.says or ended, value, turn.how != "group", turn.used, waited)

    def amiss(self, _one):
        return None


def left_by(book, script, seconds, budget):
    """The closed trial the real guard leaves of a script, in a book that has nothing else in it."""
    for table in ("trial", "unconfirmed", "call"):
        book._db.execute(f"DELETE FROM {table}")
    script.first = -2  # its first reading is where the trial starts
    found = go(book, script, budget=Budget(seconds, budget), chunk=budget, held=script.held)
    (_, state, code, *_, booked, ms), = book.trials()
    lines = [json.loads(line) for *_, line in call_lines(book._db)]
    return Closed(state, code, found.hands, booked, ms, seconds, budget, tuple((said["ended"], said["cpu_us"], said["wall_us"]) for said in lines))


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
    trains = {(), (1,), (1, 1), (2,), (budget,), (1,) * budget, (budget - 1,), (1, budget - 1)}
    for hands in sorted(one for one in trains if sum(one) <= budget and 0 not in one):
        before = tuple(Turn(one, used=3, took=5) for one in hands)
        room, start = budget - sum(hands), 1 + sum(one + 2 for one in hands)  # readings: the one before the next call is `start - 1`
        lasts = [()] + [(Turn(how=how, says=says, used=3, took=5),) for how, says in (
            ("returned", None), ("raised", None), ("stopped", None), ("bad", None), ("more", None), ("group", "raised"), ("not_yet", None), ("mute", "stopped"),
            ("fails", "unknown"), ("fails", "not_started"), ("no_group", None))] * (room > 0) + [(Turn(1, "raised", used=3), ), (Turn(1, "stopped"), )] * (room > 0)
        for last in lasts:
            end = start - 1 + (last[0].hands + 1 if last else 0)
            for much in (0, limit // 2, limit // 2 + 1, limit - 1_000, limit, limit + 1):
                for which in (0, 1, 2):
                    for place in {0, end}:
                        yield Script((*before, *last), {place: tuple(max(much - 20, 0) if much < limit else much - 3 * len(before + last) * (which < 2)
                                                                     if one == which else 0 for one in range(3))})
            yield Script((*before, *last), dumb=end)
            yield Script((*before, *last), dead=end)
            yield Script((*before, *last), loose=(end,))
            yield Script((*before, *last), {number: (limit // (end + 3), 0, limit // (end + 3)) for number in range(end + 1)})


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
        for way in run_material._WAYS[book.state, book.code]:
            span = run_material._calls(way[0], book.hands, book.budget)
            if (not lines or book.calls[-1][0] in way[1]) and span and span[0] <= len(lines) <= span[1] \
                    and run_material._booked_so(way, trial, book.hands, [used for _, used, _ in book.calls]):
                came.add((book.state, book.code, way))
    of_all = {(*reason, way) for reason, ways in run_material._WAYS.items() for way in ways}
    never = of_all - came
    # (with one hand to train a call that trained is the last, whatever became of it: nothing else is not held any more)
    assert never == set(), (len(books), never)


def spread(much, room, costs, places, which):
    """So much of one count, laid on these readings, no more than `room` on any with what is there: whether it all went."""
    for place in places:
        part = min(much, max(room - costs[place][3 + (which == 2)], 0))
        costs[place][which] += part
        costs[place][3 + (which == 2)] += part
        much -= part
    return much == 0


def by_the_guard(ledger, book):
    """The closed trial the real guard leaves of a script made for this very one - its last call one that trained no hand that
    is counted, or not. Nothing of the summary's own is used: all that is asked is whether the two are the same."""
    found = None
    for idle in (False, True)[:1 + bool(book.calls)]:
        found = made_for(ledger, book, idle) or found
        if found == book:
            break
    return found


def made_for(ledger, book, idle):
    code, limit, calls, last = book.code, book.seconds * 1_000_000, len(book.calls), book.calls[-1][0] if book.calls else None
    used, took = [one[1] for one in book.calls], [max(one[2] - 1, 0) for one in book.calls]
    unsaid = code == "supervisor_failed" and not idle  # its last call had no group and has no line
    short = code in ("supervisor_failed", "usage_unknown") and idle and sum(used) > book.ms * 1000  # its call failed, and not all it used was said with that
    if short:
        used[-1] = 0
    spared = code in ("completed", "hand_limit", "not_held") or (code == "wall_limit" and last != "stopped")
    least = max(book.ms * 1000 - 999, sum(used), 0)
    if spared or code in ("step_failed", "wall_overrun") and last != "stopped":
        cost = least
    elif code in ("cpu_overrun", "cpu_limit"):
        cost = book.ms * 1000
    else:
        cost = sum(used) if book.ms == book.seconds * 1000 else book.ms * 1000
    room = limit - (cost if spared else sum(used if unsaid else used[:-1])), limit - (sum(took) if unsaid or (spared and code != "wall_limit") else sum(took[:-1]))
    trained = calls - idle
    if min(room) < 0 or (not trained and book.hands) or trained > book.hands or cost < sum(used):
        return None
    hands = [max([1] + [-(-much // max(most, 1)) - 2 + (number == calls and book.hands == book.budget) for much, most, free in ((used[number - 1], room[0], not spared), (took[number - 1], room[1], not spared or code == "wall_limit"))
                  if number < calls or unsaid or not free])
             for number in range(1, trained + 1)]
    if sum(hands) > book.hands:
        return None
    if hands:
        hands[0] += book.hands - sum(hands)
    turns, places, loose, at, done = [], [], [], 0, 0
    how = {"bad_step": "bad", "step_overran": "more", "group_not_stopped": "group", "supervisor_failed": "fails", "usage_unknown": "fails"}
    for number, (ended, *_) in enumerate(book.calls):
        mine, final = hands[number] if number < trained else 0, number == calls - 1
        refused = done + mine < book.budget and (spared or unsaid or not final)
        done += mine
        at += 1 + mine + refused
        places.append(list(range(at - mine - refused, at + 1)))
        if refused:
            loose.append(at - 1)
        turns.append(Turn(mine, how[code] if final and idle and code in how else ended, refused, ended, book.calls[number][1], used[number], book.calls[number][2],
                          not (final and idle and code == "usage_unknown")))
        at += 1  # the reading before the next call
    back = idle or last == "raised" or (code in ("cpu_overrun", "wall_overrun") and calls)
    end = at - bool(back)
    if unsaid:
        turns.append(Turn(how="no_group"))
        end += 1
    costs = {number: [0, 0, 0, 0, 0] for number in range(end + 1)}
    for number, where in enumerate(places):
        final = number == calls - 1
        free = final and not spared and not unsaid
        if turns[number].seen and not spread(used[number], 2**62 if free else room[0], costs, where[-1:] if free else where, 1):
            return None
        if not turns[number].seen:
            costs[where[-1]][3] += used[number]
        free = final and not unsaid and (not spared or code == "wall_limit")
        if not spread(took[number], 2**62 if free else room[1], costs, where[-1:] if free else where, 2):
            return None
    if not spread(cost - sum(used), room[0] if spared else 2**62, costs, range(end + 1) if spared else [end], 0):
        return None
    long = {"wall_limit": limit, "wall_overrun": max(limit + 1, sum(took) + 1)}.get(code, 0)
    costs[end][2] += max(long - sum(took), 0)
    if code == "not_held":
        loose.append(end)
    script = Script(turns, {number: tuple(one[:3]) for number, one in costs.items()}, tuple(loose), dumb=end if code == "meter_failed" else None,
                    dead=end if code == "usage_unknown" else None)
    try:
        return left_by(ledger, script, book.seconds, book.budget)
    except (AssertionError, ValueError):
        return None


def altered(book):
    """(what was altered, the closed trial with that one thing another) - where the run's row has it too, in both."""
    limit = book.seconds * 1000
    figures = {
        "hands": (book.hands - 1, book.hands + 1, 0, book.budget, book.budget - 1, book.budget + 1), "booked": (book.booked - 1, book.booked + 1, 0, book.budget, book.budget - 1, book.budget + 1),
        "ms": (book.ms - 1, book.ms + 1, 0, limit, limit - 1, limit + 1, limit // 2, limit // 2 + 1), "budget": (book.budget - 1, book.budget + 1, 0, 1, book.hands, book.hands + 1, 1000, 1001),
        "seconds": (book.seconds - 1, book.seconds + 1, 0, 1, 1799, 1800), "state": ("completed", "stopped", "failed", "unknown", "open", "other"),
        "code": (*{code for _, code in run_material._WAYS}, "other"),
    }
    for name, values in figures.items():
        yield from ((f"{name}: {value}", replace(book, **{name: value})) for value in dict.fromkeys(values) if value != getattr(book, name))
    for state, code in run_material._WAYS:  # a reason goes with its state: both
        if (state, code) != (book.state, book.code):
            yield f"reason: {code}", replace(book, state=state, code=code)
    for number, (ended, used, took) in enumerate(book.calls):
        for what, one in [*((f"end: {word}", (word, used, took)) for word in ("returned", "raised", "stopped", "not_started", "unknown") if word != ended),
                          *((f"used: {much}", (ended, much, took)) for much in dict.fromkeys((used - 1, used + 1, 0, book.ms * 1000, limit * 1000 - 1, limit * 1000, limit * 1000 + 1)) if much not in (used, -1)),
                          *((f"took: {much}", (ended, used, much)) for much in dict.fromkeys((took - 1, took + 1, 0, limit * 1000 // 2, limit * 1000, limit * 2000)) if much not in (took, -1))]:
            yield f"call {number + 1}, {what}", replace(book, calls=(*book.calls[:number], one, *book.calls[number + 1:]))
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
                                clock=script.clock, cores=lambda: 1, chunk=budget, with_held=script.held)
        (_, state, code, *_, booked, ms), = book.trials()
        (*_, run_state, ended), = book._db.execute("SELECT * FROM run").fetchall()
        lines = [json.loads(line) for *_, line in call_lines(book._db)]
    finally:
        book.close()
    return found, run_state, ended, Closed(state, code, found.outcome.hands, booked, ms, seconds, budget, tuple((said["ended"], said["cpu_us"], said["wall_us"]) for said in lines))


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
    assert {code for code, _ in came} == {code for _, code in run_material._WAYS}


def seen_of(made):
    """The one view of the book by itself."""
    return run_material._looked_at([(made.timing.stages, SimpleNamespace(joint=None))], SimpleNamespace(given=()), True)


def written(book):
    """The run `late`, its trial and its lines made to be this closed trial's, in one commit."""
    run = json.dumps([book.state, book.code, book.hands, book.ms, book.booked])
    return (("UPDATE trial SET state = ?, code = ?, budget_cpu_seconds = ?, budget_hands = ?, hands = ?, cpu_ms = ? WHERE trial_id = 'speed:late'",
             (book.state, book.code, book.seconds, book.budget, book.booked, book.ms)), ("UPDATE run SET ended = ? WHERE run_id = 'late'", (run,)),
            ("UPDATE handover SET limit_ms = ?", ((book.seconds + 1) * 1000,)), ("DELETE FROM call WHERE run_id = 'late'", ()),
            *(("INSERT INTO call VALUES ('late', ?, 'speed:late', ?)", (number, their("late", number, ended=ended, cpu_us=used, overlap_us=0, wall_us=took)))
              for number, (ended, used, took) in enumerate(book.calls, 1)))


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
    """Its limit is a second more than its trial's, and what was left of a second where an evaluation is given what is left."""
    earlier(made, journal)
    changed(made, ("UPDATE tail SET ms = ? WHERE run_id = 'late'", (61_000 - 500 + 999,)))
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


def in_turn(made, *runs, before=None):
    """These runs by the entry itself, one after the other, on one meter: (kind, run, script) of each."""
    book, out = TrialBook(made.path), []
    try:
        for kind, run, script in runs:
            script.run_id = run
            if before is not None:
                script.count, script.now = [before.count[0] + 2_000, before.count[1]], before.now + 2_000  # (what is used between two runs)
            plan = t0_entry.Plan(kind, "earlier", OTHER, run, made.path, (DEP,), ("x",), enabled=True)
            out.append(t0_entry.run_t0(plan, book, run, Budget(61, 3), ROLES, script.step, supervisor=script, meter=script.meter, outer_meter=script.meter,
                                       clock=script.clock, cores=lambda: 1, chunk=3, with_held=script.held))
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
    ("UPDATE begun SET own = 1.6", "not_its_reading"), ("UPDATE begun SET children = 0.6", "not_its_reading"), ("UPDATE begun SET own = -1", "not_its_reading"),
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


@pytest.mark.parametrize("sql", ["UPDATE begun SET own = 0.993", "UPDATE begun SET own = 0.9925", "UPDATE handover SET own = 1.6, children = 0.6"])
def test_as_much_as_was_booked_the_meter_may_have_gone_on_by(made, sql):
    """507 ms and what rounding makes of it; and the reading left is moved on with what is booked after (`charge_after`), which
    does not raise the highest one."""
    earlier(made)
    changed(made, (sql, ()))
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


# (accepted, and what of it is not) - each at the edge of one rule, by itself
def edge(state, code, hands, booked, ms, *calls):
    return Closed(state, code, hands, booked, ms, 60, 3, calls)


EDGES = {
    "an idle call is seen twice": (edge("completed", "completed", 0, 0, 40_000, ("returned", 40_000_000, 5)), {"calls": (("returned", 40_000_001, 5),), "ms": 40_001}, "not_its_charge"),
    "near by what was used after": (Closed("stopped", "cpu_limit", 3, 3, 40_001, 60, 5, (("returned", 40_000_000, 5), ("returned", 0, 5))), {"ms": 40_000}, "not_its_charge"),
    "a microsecond of each call": (edge("failed", "step_failed", 1, 1, 5, ("raised", 5, 60_000_001)), {"calls": (("raised", 5, 60_000_002),)}, "not_its_time"),
}


@pytest.mark.parametrize("what", EDGES)
def test_the_edge_of_a_rule_is_the_guard_s_own(ledger, what):
    book, change, word = EDGES[what]
    assert amiss(book) == [] and by_the_guard(ledger, book) == book
    assert amiss(replace(book, **change)) == [(None, word)] and by_the_guard(ledger, replace(book, **change)) != replace(book, **change)


@pytest.mark.parametrize("booked, ms", [(1, 0), (0, 1), (3, 60_000)])
def test_a_trial_that_is_open_has_nothing_booked(booked, ms):
    trial = lambda booked, ms: ("speed:late", "open", "open", 60, 3, booked, ms)
    assert run_material._closing(trial(0, 0), None, {}) == [] and run_material._closing(trial(booked, ms), None, {}) == [(None, "no_such_end")]


def test_what_a_run_says_is_what_its_own_state_and_its_trial_let_it_say():
    run = lambda state, ended: ("late", "earlier", OTHER, "speed", 0, "[]", "[]", "speed:late", state, ended)
    trial, done, off = ("speed:late", "stopped", "hand_limit", 60, 2, 2, 500), '["stopped","hand_limit",2,500,2]', '["refused","quota_exhausted",0,0,0]'
    account = run_material._account
    assert account(run("pending", ""), trial, None, None) is None and account(run("ended", done), trial, None, 61_000) is None
    for state, ended in (("pending", done), ("pending", " "), ("ended", ""), ("cleared", "")):
        assert account(run(state, ended), trial, None, None) == "run_says_another"
    assert account(run("ended", off), None, (7, 0, 2), 61_000) is None
    for figures in ("1,0,0", "0,1,0", "0,0,1"):
        assert account(run("ended", off.replace("0,0,0", figures)), None, None, None) == "no_trial"
    # what a refused run cost is held to the limit it left, as another's is
    assert account(run("ended", off), None, (61_999, 0, 2), 61_000) is None and account(run("ended", off), None, (62_000, 0, 2), 61_000) == "over_not_marked"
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


@pytest.mark.parametrize("budget", [3, 5])
@pytest.mark.parametrize("each", [(3,), (1, 2), (1, 1, 1)])
def test_the_most_that_can_be_used_with_no_limit_reached_is_what_the_guard_lets_be_used(ledger, each, budget):
    """The same at every reading there can be, as much as can be with one more like it left: the guard goes on, and a
    millisecond more it cannot have booked. With all the hands given a last call asks for no permit that is refused."""
    full = sum(each) == budget
    turns, loose, at = [], [], 0
    for number, hands in enumerate(each, 1):
        refused = not (full and number == len(each))
        at += hands + refused + 2
        turns.append(Turn(hands, refused=refused))
        if refused:
            loose.append(at - 2)  # the permit refused: what it is held to does not stand, for that one moment
    readings = at + 1
    script = Script(turns, {number: (1_000_000, 0, 0) for number in range(readings)}, (*loose, *(() if full else (at,))))
    book = left_by(ledger, script, readings + 1, budget)
    assert (book.code, book.hands, book.ms) == ("hand_limit" if full else "not_held", sum(each), readings * 1000) and amiss(book) == []
    assert amiss(replace(book, ms=book.ms + 1)) == [(None, "not_its_charge")]


def test_no_more_is_booked_than_the_guard_can_count():
    """Of what is not a number it can hold (`_MOST`) the guard makes no usage: and then it books the budget."""
    book = Closed("failed", "step_overran", 0, 3, trial_guard._MOST // 1000, 60, 3, (("returned", 3, 5),))
    assert amiss(book) == [] and amiss(replace(book, ms=book.ms + 1)) == [(None, "not_its_charge")]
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
    other, away, real = made.path + ".other", made.path + ".away", run_material.call_lines
    with open(made.path, "rb") as was, open(other, "wb") as copy:
        copy.write(was.read())
    keeper = TrialBook(made.path) if journal.endswith("open") else None  # (last: to close the file takes this process's locks on it away)

    def put_there(db):
        os.rename(made.path, away)
        os.rename(other, made.path)
        return real(db)

    monkeypatch.setattr(run_material, "call_lines", put_there)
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


@pytest.mark.parametrize("name", ["call_lines", "audit"])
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
    real, marks = run_material.call_lines, run_material._marks(made.path)
    monkeypatch.setattr(run_material, "_marks", lambda path: marks)
    monkeypatch.setattr(run_material, "call_lines", lambda db: (real(db), changed(made, UNSAID))[0])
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
    assert run_material.call_lines is call_lines
