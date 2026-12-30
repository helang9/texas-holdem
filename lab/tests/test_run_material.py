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
from training.trial_guard import TrialBook

from .test_cgroup_system import ROOT, Host
from .test_joint_prestart import pair
from .test_prestart_check import DEP, SHA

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
    a_line()(made)
    assert "taking_away" not in made.asked().missing("timing")


def test_the_manifest_s_own_file_is_for_the_judgment_to_hold(made):
    """No list of the manifest has a digest of the manifest: where it was loaded too, that is nothing amiss here."""
    made.judgment = said(loaded=(*CLEAR.loaded, WATCHER))
    assert made.asked().complete is True


def test_a_run_refused_as_it_was_registered_had_no_call(made):
    made.booked(runs=(("old", ("refused", "share_exhausted")),))
    assert "taking_away" not in made.asked().missing("timing")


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
    assert len(views) == 2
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
