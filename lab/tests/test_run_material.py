"""CASH-10D: what is gathered for the two undertakings, on made-up runs, a made-up host and temporary books.

Issue #1, plan 8214497449 (10D). Nothing is started, booked or taken away by what is tested here. The files, inputs and
hosts here are stand-ins; the real manifest, and what both entries make of the same, are in
`test_frozen_material_store`, which needs the joint copy.
"""

import hashlib
import json
import os
import sqlite3
from dataclasses import replace
from types import SimpleNamespace

import pytest

from training import copy_evidence, run_material, t0_entry, trial_guard
from training.cgroup_system import CgroupSystem
from training.group_supervisor import GroupSupervisor
from training.ledger_audit import ON_RECORD, Earlier
from training.run_material import HEADINGS, UNDERTAKINGS, Material, Planned, material
from training.trial_guard import TrialBook, call_lines

from .test_cgroup_system import ROOT, Host
from .test_joint_prestart import pair
from .test_prestart_check import DEP, SHA
from .test_trial_guard import Call, HandsOut, go
from .test_trial_guard import book as a_guard_s_book  # noqa: F401 - a fixture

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
            assert db.execute(sql, args).rowcount == 1, sql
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
        db.execute("INSERT INTO handover VALUES ('late', 1.5, 0.5, 60000)")
        db.execute("INSERT INTO highest VALUES (1, 1.5, 0.5)")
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


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_line_alone_in_a_book_is_of_no_run(made, journal):
    """Nothing else of the book says so: it has no run, no trial and no account, and nothing stops it."""
    made.booked(("old", 1, text()))
    changed_to(made, journal)
    found = made.asked()
    assert found.complete is False and found.missing("trial") == found.missing("timing") == {"taking_away": (("call:old:1", "no_run"),)}
    assert [one[4] for one in found.lines if one[2] == "0:speed:balance"] == ["left:7200000ms"]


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


def closed_as(state, code, hands, *ends, cpu_ms=500, booked=None, first=5):
    """The run `late` and its trial, both rewritten to have ended so, with a line for each of `ends`."""
    booked = hands if booked is None else booked
    return (("UPDATE trial SET state = ?, code = ?, budget_hands = 2, hands = ?, cpu_ms = ? WHERE trial_id = 'speed:late'", (state, code, booked, cpu_ms)),
            ("UPDATE run SET ended = ? WHERE run_id = 'late'", (json.dumps([state, code, hands, cpu_ms, booked]),)), ("DELETE FROM call WHERE run_id = 'late'", ()),
            *(("INSERT INTO call VALUES ('late', ?, 'speed:late', ?)", (number, their("late", number, ended=ended, cpu_us=first if number == 1 else 5)))
              for number, ended in enumerate(ends, 1)))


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
        assert found.missing(which) == {"taking_away": tuple(wanted)}  # (the other run's are as they were, and the balance is)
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
    "its own end, and the last was stopped": (("completed", "completed", 2, "returned", "stopped"), "late:2 another_end"),
    "stopped by the supervisor, and the last returned": (("failed", "supervisor_stopped", 0, "returned"), "late:1 another_end"),
    "a reason the guard never gives": (("failed", "other", 2, "returned"), "late:1 another_end"),
    "a reason of another state": (("stopped", "step_failed", 2, "raised"), "late:1 another_end"),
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
    changed(made, *closed_as(*ended))
    found = made.asked()
    if said is None:
        assert (found.complete, found.gaps) == (True, ())
    else:
        call, word = said.split()
        assert found.complete is False and found.missing("timing") == found.missing("trial") == {"taking_away": ((f"call:{call}", word),)}


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_trial_cut_off_is_booked_its_budget_and_had_no_more_calls_for_that(made, journal):
    """No hand trained, two booked: the one call that was cut off, and none after it."""
    earlier(made, journal)
    changed(made, *closed_as("stopped", "cpu_limit", 0, "stopped", booked=2))
    assert made.asked().gaps == ()
    changed(made, *closed_as("stopped", "cpu_limit", 0, "returned", "returned", booked=2)[2:])
    assert made.asked().missing("timing") == {"taking_away": (("call:late:2", "more_than_hands"),)}


@pytest.mark.parametrize("ended", ["returned", "not_started", "unknown"])
def test_of_a_trial_whose_use_is_not_known_the_lines_are_held_to_no_sum_and_no_end(made, ended):
    """Charged what could be told, which may be less than its lines say. The book has no balance after it, and says so."""
    earlier(made)
    changed(made, *closed_as("unknown", "supervisor_failed", 2, ended, first=600_000))
    found = made.asked()
    assert found.complete is False and "0:speed:balance" in dict(found.missing("timing")["history"])
    use = [("call:late:1:use", "gap", "end_unknown")] if ended == "unknown" else []
    assert [one[2:5] for one in found.lines if one[0] == "timing" and one[2].startswith("call:late")] == [*use, ("call:late:1", "held", "gone")]
    changed(made, *closed_as("failed", "cpu_overrun", 2, "returned", first=600_000))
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
]


def test_how_a_last_call_can_have_ended_and_how_many_there_are_is_what_the_guard_makes_of_it(a_guard_s_book):  # noqa: F811
    """Each way a trial is closed, by the guard itself: its reason is one that is told here, with this end and this number
    of calls. A reason the guard gives and that is not told here is refused as no reason of its own."""
    came, fewest = {}, set()
    for number, (make, hands) in enumerate(WAYS):
        for held in (None, lambda: "gone" if machine.ends else None):  # noqa: B023 - asked within this very turn
            machine, name = make(), f"T{number}{held is None}"
            machine._makes = lambda chunk, name=name: [Call(chunk, run_id=name)]
            found = go(a_guard_s_book, machine, trial_id=name, budget=trial_guard.Budget(1800, hands), allowance=trial_guard.Allowance(10**6, 10**6), held=held)
            assert found.status != "refused" and machine.ends, (number, found)
            came.setdefault((found.status, found.code), set()).add(machine.ends[-1])
            run, trial = (*(None,) * 9, json.dumps([found.status, found.code, found.hands])), a_guard_s_book.trials()[-1]
            assert run_material._fewest(run, trial, machine.ends[-1]) <= len(machine.ends) <= run_material._hands(run, trial) + (found.code not in run_material._NONE_MORE), (number, found)
            fewest.add((found.code, run_material._fewest(run, trial, machine.ends[-1]), len(machine.ends)))
    assert all(ends <= set(run_material._LAST[reason]) for reason, ends in came.items()) and set(came) == set(run_material._LAST), came
    assert {code for code, least, there in fewest if least == there == 2} >= {"completed", "bad_step", "cpu_limit"}, fewest  # as few as is asked for there can be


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
# ... and what it does not rest on, or cannot tell: another value that would do as well. Nothing is said of any of these
OF_NO_ACCOUNT = {("trial", "budget_cpu_seconds")}


@pytest.mark.parametrize("table, column, value", ANOTHER, ids=[f"{table}.{column}" for table, column, _ in ANOTHER])
def test_each_column_altered_alone_is_a_gap_or_nothing_rests_on_it(made, table, column, value):
    earlier(made)
    was = made.asked()
    row = "late" if table != "trial" else "speed:late"
    changed(made, (f"UPDATE {table} SET {column} = ? WHERE {ROWS[table]} = ?", (value, row)))
    found = made.asked()
    if (table, column) in OF_NO_ACCOUNT:
        assert found == was
    else:
        assert found.complete is False and any(found.missing("timing").get(heading) for heading in ("run_ids", "taking_away"))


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
