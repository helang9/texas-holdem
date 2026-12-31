"""CASH-08A: files really read from a frozen copy in a temporary directory, inputs really named by the entries'
own functions - on made-up records, a made-up host and a temporary book.

Issue #1, plan 8183214286 (1). Nothing is started, measured, registered or permitted by what is tested here.
"""

import hashlib
import os
import pathlib
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from training.cash_trial import ENDS, evaluation_inputs, training_inputs
from training.copy_evidence import Beside, Copy, Expected, gathered, named, read_copy
from training.evaluation_run import tables
from training.ledger_audit import ON_RECORD
from training.prestart_check import CONFLICT, GAP, HELD
from training.start_evidence import PROJECT, SIMULATED, UNKNOWN, Listing, Seen
from training.t0_timing import arm_inputs
from training.trial_guard import TrialBook

from .test_cash_trial import PRESSURE, ROOT, Made
from .test_joint_prestart import pair
from .test_prestart_check import DEP, SHA, content
from .test_t0_timing import FEED

CODE = {"training/cash_trial.py": b"the trial\n", "training/t0_timing.py": b"the timing\n" * 40_000}
LIB = {"database/store.py": b"the store\n"}
sha = lambda data: hashlib.sha256(data).hexdigest()
HELD_BY = ((SHA, tuple((path, sha(data)) for path, data in CODE.items())), (DEP, tuple((path, sha(data)) for path, data in LIB.items())))
PATHS = (*CODE, *LIB)
EXPECTED = Expected(HELD_BY, (PATHS, PATHS))
ALL = Seen(True, True, True, True, True)
OTHER = SimpleNamespace(**{**vars(FEED), "session_id": "S-other"})
NAMES = (arm_inputs("a", FEED), arm_inputs("b", FEED))
GIVEN = (("arm", "a", FEED), ("arm", "b", FEED))


@pytest.fixture
def copy(tmp_path):
    root = tmp_path / "copy"
    for path, data in {**CODE, **LIB, "training/not_needed.py": b"never read\n"}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)
    return Copy(str(root))


def snapshot(root):
    return sorted((str(one.relative_to(root)), one.read_bytes(), one.stat().st_mtime_ns) for one in pathlib.Path(root).rglob("*") if one.is_file())


def asked(tmp_path, copy, expected=EXPECTED, given=GIVEN, history=ON_RECORD, host=ALL, made_up=False, opened=None, **more):
    """The list, gathered on a book of its own: the book and the copy as they were, nothing registered, no group made,
    no call recorded - whatever the answer. `opened` collects the places really read."""
    path = str(tmp_path / "t0.db")
    TrialBook(path).close()
    change = {"first": {"inputs": NAMES[0]}, "first_listed": {"inputs": NAMES[0]}, "second": {"inputs": NAMES[1]}, "second_listed": {"inputs": NAMES[1]}}
    stages, hosts = pair(path, **change)
    book, before, files = TrialBook(path), content(path), snapshot(copy.root) if os.path.isdir(copy.root) else None
    from training import copy_evidence

    real = copy_evidence._bytes

    def spied(place):  # the module's own reading, watched: which places it opens
        if opened is not None:
            opened.append(os.path.relpath(place, os.path.realpath(copy.root)))
        return real(place)

    try:
        with patch.object(copy_evidence, "_bytes", spied):
            found = gathered(stages, book, history, expected, copy, given, host, made_up=made_up, **more)
        assert content(path) == before and book._db.in_transaction is False
        assert book._db.execute("SELECT (SELECT count(*) FROM trial), (SELECT count(*) FROM once)").fetchall() == [(0, 0)]
    finally:
        book.close()
    assert files is None or snapshot(copy.root) == files
    assert all(one.supervisor.records == [] for one in stages) and all(host_.channels == [] for host_ in hosts)
    assert not [call for host_ in hosts for call in host_.calls if call[0] != "read"]
    assert type(found) is Listing and (found.registered, found.permits) == (0, 0)
    return found


def at(found, section=None):
    return {(one[0], one[1]): one[2:] for one in found.gaps if section in (None, one[0])}


def test_a_copy_that_is_what_was_expected_is_a_list_checked_and_only_what_is_needed_is_read(tmp_path, copy):
    opened = []
    found = asked(tmp_path, copy, opened=opened)
    assert found.complete is True and found.project is True and found.gaps == () and found.joint.clear is True
    assert sorted(opened) == sorted(PATHS)  # each once, whichever runs need it; the file nobody needs is not opened
    assert ("files", "0:loaded:training/t0_timing.py", HELD, f"{sha(CODE['training/t0_timing.py'])}:of:{SHA}", PROJECT) in found.lines
    assert ("files", "copy", HELD, "read:3", PROJECT) in found.lines
    assert ("inputs", f"1:{NAMES[1][-1]}", HELD, NAMES[1][-1], PROJECT) in found.lines
    assert asked(tmp_path, copy) == found


def test_one_byte_changed_under_the_same_path_is_found(tmp_path, copy):
    place = os.path.join(copy.root, "training/t0_timing.py")
    data = bytearray(pathlib.Path(place).read_bytes())
    data[200_000] ^= 1
    pathlib.Path(place).write_bytes(bytes(data))
    found = asked(tmp_path, copy)
    assert found.complete is False and found.joint.clear is True
    assert at(found) == {("files", f"{n}:training/t0_timing.py"): (CONFLICT, "file_differs", PROJECT) for n in (0, 1)}


def test_what_is_expected_is_not_taken_from_what_is_read(tmp_path, copy):
    """The two sides are apart: a file the copy has and no entry needs is not read and not listed; a digest the
    expectation does not give is not supplied by the copy; a path needed that the copy lacks is not dropped."""
    found = asked(tmp_path, copy, expected=replace(EXPECTED, held=((SHA, HELD_BY[0][1][:1]), HELD_BY[1])))
    assert at(found)[("files", "0:training/t0_timing.py")] == (CONFLICT, "file_of_no_commit", PROJECT) and found.complete is False
    assert not [line for line in found.lines if "not_needed" in line[1]]
    more = replace(EXPECTED, needed=(PATHS, (*PATHS, "training/absent.py")))
    assert at(asked(tmp_path, copy, expected=more)) == {("files", "1:needed:training/absent.py"): (GAP, "not_loaded", UNKNOWN),
                                                        ("files", "1:read:training/absent.py"): (GAP, "not_there", UNKNOWN)}


def test_a_dependency_s_file_missing_from_the_copy_is_a_gap(tmp_path, copy):
    os.remove(os.path.join(copy.root, "database/store.py"))
    found = asked(tmp_path, copy)
    assert found.complete is False and at(found) == {("files", f"{n}:{what}:database/store.py"): (GAP, why, UNKNOWN)
                                                     for n in (0, 1) for what, why in (("needed", "not_loaded"), ("read", "not_there"))}
    assert at(asked(tmp_path, copy, expected=replace(EXPECTED, held=HELD_BY[:1])))[("files", f"0:depends_on:{DEP}")] == (GAP, "commit_not_listed", UNKNOWN)


def flipped(copy):
    place = pathlib.Path(copy.root, "training/t0_timing.py")
    data = bytearray(place.read_bytes())
    data[200_000] ^= 1
    place.write_bytes(bytes(data))


def remembered(place):
    """A reading that is none: what each path held before, by its name, without opening anything."""
    return {os.path.basename(path): sha(data) for path, data in {**CODE, **LIB}.items()}[os.path.basename(place)]


def test_a_reading_that_is_not_one_is_refused_for_the_project_s_copy(tmp_path, copy):
    """Review 8183637132 (1): one byte changed, and a reader that answers from memory. For a copy said to be the
    project's it is not taken at all; the bytes, read, give the difference; for a copy marked simulated it is
    taken, and the list is no project evidence."""
    whole = asked(tmp_path, copy)
    assert whole.complete is True and whole.project is True
    flipped(copy)
    opened = []
    refused = asked(tmp_path, copy, stand_in=remembered, opened=opened)
    assert (refused.complete, refused.project) == (False, False) and {line[3] for line in refused.lines} == {"bad_input"} and opened == []
    read = asked(tmp_path, copy, opened=opened)
    assert read.complete is False and sorted(opened) == sorted(PATHS)
    assert at(read) == {("files", f"{n}:training/t0_timing.py"): (CONFLICT, "file_differs", PROJECT) for n in (0, 1)}
    told = asked(tmp_path, replace(copy, simulated=True), stand_in=remembered)
    assert told.complete is True and told.project is False and ("files", "copy", HELD, "read:3", SIMULATED) in told.lines
    assert not [line for line in told.lines if line[0] == "files" and (":loaded:" in line[1] or line[1] == "copy") and line[4] != SIMULATED]
    assert {line[3] for line in asked(tmp_path, replace(copy, simulated=True), stand_in="digest").lines} == {"bad_input"}
    assert read_copy(copy, (PATHS,), remembered)[0][0][1][1] != sha(CODE["training/t0_timing.py"])  # read for itself, too


@pytest.mark.parametrize("how", ["raises", "says nothing", "a short digest"])
def test_a_simulated_reading_that_breaks_off_is_a_file_not_read(tmp_path, copy, how):
    def stand_in(place):
        if place.endswith("t0_timing.py"):
            if how == "raises":
                raise OSError("gone")
            return None if how == "says nothing" else "ab" * 8
        return remembered(place)

    found = asked(tmp_path, replace(copy, simulated=True), stand_in=stand_in)
    assert found.complete is False and found.project is False
    assert at(found) == {("files", f"{n}:{what}:training/t0_timing.py"): (GAP, why, SIMULATED)
                         for n in (0, 1) for what, why in (("needed", "not_loaded"), ("read", "read_failed"))}


@pytest.mark.parametrize("link, there", [("missing/../data.py", False), ("data.py/../data.py", False), ("./missing/../data.py", False),
                                         ("data.py", True), (None, True)],
                         ids=["through a name that is not there", "through a file", "dot and a name not there", "a plain link", "the file itself"])
def test_a_declared_path_is_walked_as_it_is_written(tmp_path, copy, link, there):
    """Review 8183637132 (2): `database/store.py` renamed `data.py`, and a link in its place whose words go through
    a name that is not there, or through the file as if it were a directory. Tidied, the words come to the file;
    walked, they come to nothing: not there, not loaded. A plain link, and the file put back, are read."""
    opened = []
    if link is not None:
        os.rename(os.path.join(copy.root, "database/store.py"), os.path.join(copy.root, "database/data.py"))
        os.symlink(link, os.path.join(copy.root, "database/store.py"))
        assert os.path.isfile(os.path.join(copy.root, "database/store.py")) is there
    found = asked(tmp_path, copy, opened=opened)
    if there:
        assert found.complete is True and found.project is True and ("files", "copy", HELD, "read:3", PROJECT) in found.lines
        assert sorted(opened) == sorted(PATHS)
    else:
        assert found.complete is False and found.project is False and sorted(opened) == sorted(CODE)
        assert ("files", "copy", HELD, "read:2", PROJECT) in found.lines
        assert at(found) == {("files", f"{n}:{what}:database/store.py"): (GAP, why, UNKNOWN)
                             for n in (0, 1) for what, why in (("needed", "not_loaded"), ("read", "not_there"))}
    if link is not None:  # and with the file put back, it is as it was
        os.remove(os.path.join(copy.root, "database/store.py"))
        os.rename(os.path.join(copy.root, "database/data.py"), os.path.join(copy.root, "database/store.py"))
        assert asked(tmp_path, copy).complete is True


def test_a_path_that_cannot_be_resolved_is_not_opened(tmp_path, copy, monkeypatch):
    """Review 8184309218: the three files as they were; resolving `database/store.py` alone fails (EIO), the root
    and the others resolve. Where it comes to is then not known to be inside the copy: it is not opened, a reading
    that failed, not loaded - and with the resolving mended the list is whole again."""
    import errno

    from training import copy_evidence

    real, broken = os.path.realpath, [True]

    def resolving(path, *more, **strict):
        if broken[0] and str(path).endswith("database/store.py"):
            raise OSError(errno.EIO, "Input/output error")
        return real(path, *more, **strict)

    monkeypatch.setattr(copy_evidence.os.path, "realpath", resolving)
    opened = []
    found = asked(tmp_path, copy, opened=opened)
    assert found.complete is False and found.project is False and sorted(opened) == sorted(CODE)
    assert ("files", "copy", HELD, "read:2", PROJECT) in found.lines
    assert at(found) == {("files", f"{n}:{what}:database/store.py"): (GAP, why, UNKNOWN)
                         for n in (0, 1) for what, why in (("needed", "not_loaded"), ("read", "read_failed"))}
    broken[0], opened[:] = False, []
    again = asked(tmp_path, copy, opened=opened)
    assert again.complete is True and again.project is True and sorted(opened) == sorted(PATHS)


def test_a_file_cut_short_as_it_is_read_is_not_the_file(tmp_path, copy, monkeypatch):
    """Through the real reading: the second piece of the file fails."""
    import builtins

    real = builtins.open

    class Breaking:
        def __init__(self, file):
            self.file, self.reads = file, 0

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.file.close()

        def read(self, size):
            self.reads += 1
            if self.reads == 2:
                raise OSError("gone")
            return self.file.read(size)

    def opening(place, mode="r", *more, **named_):
        file = real(place, mode, *more, **named_)
        return Breaking(file) if str(place).endswith("t0_timing.py") and mode == "rb" else file

    monkeypatch.setattr("builtins.open", opening)
    loaded, faults = read_copy(copy, (PATHS,))
    monkeypatch.undo()
    assert faults == ((("training/t0_timing.py", "read_failed"),),) and [path for path, _ in loaded[0]] == ["training/cash_trial.py", "database/store.py"]


def test_another_snapshot_or_feed_given_is_another_name(tmp_path, copy):
    """Plan 8183214286: the inputs are named from what is really given. Arm b given another feed: its plan's feed is
    not shown, and the one given is one nobody named."""
    found = asked(tmp_path, copy, given=(GIVEN[0], ("arm", "b", OTHER)))
    theirs, given = NAMES[1][-1], arm_inputs("b", OTHER)[-1]
    assert theirs != given and found.complete is False
    assert at(found) == {("inputs", f"1:{theirs}"): (GAP, "not_shown", UNKNOWN), ("inputs", f"1:{given}"): (CONFLICT, "not_named", PROJECT)}
    found = asked(tmp_path, copy, given=(GIVEN[0], ("arm", "a", FEED)))  # arm a's material in arm b's place
    assert found.complete is False and ("inputs", "1:arm:a") in at(found)


@pytest.mark.parametrize("given", [(GIVEN[0], ("arm", "b")), (GIVEN[0], ("other", 1)), (GIVEN[0], None), (GIVEN[0], ("training", None, None, None, None, None)),
                                   (GIVEN[0], ("evaluation", {}, {}))])
def test_inputs_that_cannot_be_named_are_a_gap(tmp_path, copy, given):
    found = asked(tmp_path, copy, given=given)
    assert found.complete is False and at(found)[("inputs", "1:given")] == (GAP, "not_named", UNKNOWN)


def test_the_trial_s_inputs_are_named_by_the_trial_s_own_functions(tmp_path):
    made = Made(tmp_path)
    wanted = made.wanted()
    lays = {end: tables(wanted[end]["manifest"], wanted[end]["snapshots"], wanted[end]["rules"], wanted[end]["plans"]) for end in ENDS}
    manifests = {end: wanted[end]["manifest"] for end in ENDS}
    assert named(("training", ROOT, made.scenarios, PRESSURE, "open_bps", 5000)) == training_inputs(ROOT, made.scenarios, PRESSURE, "open_bps", 5000)
    assert named(("evaluation", manifests, lays)) == evaluation_inputs(manifests, lays)
    assert named(("training", ROOT, made.scenarios, PRESSURE, "open_bps", 5001)) != named(("training", ROOT, made.scenarios, PRESSURE, "open_bps", 5000))


@pytest.mark.parametrize("path", ["../outside.py", "/etc/hostname", "training/../../outside.py", "link/secret.py", "linked.py", "training//cash_trial.py",
                                  "./training/cash_trial.py", "training\\cash_trial.py", " ", "training", ""])
def test_a_path_that_leaves_the_copy_is_not_read(tmp_path, copy, path):
    """Plan 8183214286: out of the copy. Absolute, `..`, or a link that leads out: not opened, a gap."""
    (tmp_path / "outside.py").write_bytes(b"outside\n")
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "secret.py").write_bytes(b"secret\n")
    os.symlink(tmp_path / "elsewhere", os.path.join(copy.root, "link"))
    os.symlink(tmp_path / "outside.py", os.path.join(copy.root, "linked.py"))
    opened = []
    expected = Expected(HELD_BY, (PATHS, (*PATHS, path)))
    found = asked(tmp_path, copy, expected=expected, opened=opened)
    assert found.complete is False and sorted(opened) == sorted(PATHS)
    gaps = at(found)
    if path.strip():
        assert gaps[("files", f"1:read:{path}")] == (GAP, "not_there" if path == "training" else "outside_copy", UNKNOWN)
    else:
        assert gaps[("files", "1:needed")] == (GAP, "not_said", UNKNOWN)


def test_a_link_inside_the_copy_to_a_file_inside_it_is_the_copy_s(tmp_path, copy):
    os.symlink(os.path.join(copy.root, "database/store.py"), os.path.join(copy.root, "database/again.py"))
    expected = Expected((HELD_BY[0], (DEP, (*HELD_BY[1][1], ("database/again.py", sha(LIB["database/store.py"]))))), ((*PATHS, "database/again.py"), PATHS))
    assert asked(tmp_path, copy, expected=expected).complete is True


@pytest.mark.parametrize("where", ["expected", "copy", "made_up"])
def test_a_simulated_source_is_not_the_project_s_however_complete(tmp_path, copy, where):
    change = {"expected": {"expected": replace(EXPECTED, simulated=True)}, "copy": {}, "made_up": {"made_up": True, "history": ()}}[where]
    found = asked(tmp_path, replace(copy, simulated=True) if where == "copy" else copy, **change)
    assert found.complete is True and found.project is False
    rests = [line for line in found.lines if line[1] == "copy" or ":loaded:" in line[1] or ":needed:" in line[1] or line[1].startswith("1:feed:")]
    assert len(rests) == 14 and {line[4] for line in rests} == {SIMULATED}  # what was read, what was needed, what was given


@pytest.mark.parametrize("mark", [1, "true", None, 0, ""])
@pytest.mark.parametrize("where", ["expected", "copy", "made_up"])
def test_a_mark_that_is_neither_yes_nor_no_gathers_nothing(tmp_path, copy, where, mark):
    opened = []
    change = {"expected": {"expected": replace(EXPECTED, simulated=mark)}, "copy": {}, "made_up": {"made_up": mark}}[where]
    found = asked(tmp_path, replace(copy, simulated=mark) if where == "copy" else copy, opened=opened, **change)
    assert (found.complete, found.project, found.joint) == (False, False, None) and {line[3] for line in found.lines} == {"bad_input"}
    assert opened == [] or where == "made_up"  # a mark of the records' is found by the list itself, after the reading


@pytest.mark.parametrize("change", [{"expected": None}, {"given": GIVEN[:1]}, {"given": None}, {"host": None}])
def test_what_is_not_what_it_should_be_gathers_nothing(tmp_path, copy, change):
    found = asked(tmp_path, copy, **change)
    assert found.complete is False and {line[3] for line in found.lines} == {"bad_input"}


def test_a_copy_that_is_not_there_is_no_copy(tmp_path, copy):
    found = asked(tmp_path, Copy(str(tmp_path / "nowhere")))
    assert found.complete is False and at(found)[("files", "0:read:")] == (GAP, "no_copy", UNKNOWN)
    assert at(found)[("files", "0:needed:database/store.py")] == (GAP, "not_loaded", UNKNOWN)
    assert asked(tmp_path, None if False else Copy("")).complete is False


# ------------------------------------------------------------- CASH-10C: which groups are taken away, and by whom


class Takes:
    """What makes the groups, and takes one away."""

    def __init__(self):
        self.gone, self.says, self.stays = [], True, ()

    def retire(self, path, written):
        assert written(path) == path  # the one's own line is asked for, and no other's
        self.gone.append(path)
        if isinstance(self.says, Exception):
            raise self.says
        return self.says

    def exists(self, path):
        return path in self.stays


def hands_out(*paths, amiss=lambda call: None):
    calls = tuple(SimpleNamespace(group=path, text=lambda path=path: "line " + path) for path in paths)
    return SimpleNamespace(records=calls, amiss=amiss, written=lambda call, held: lambda path: held(call).removeprefix("line "))


def sides(*of, made_up=True):
    """An entry's two supervisors, each (what makes its groups, what it hands out)."""
    both = tuple(SimpleNamespace(system=SimpleNamespace(_host=maker), **({} if handed is None else {"handed": handed})) for maker, handed in of)
    return Beside(both, made_up, [])


class Held:
    """The accounts of both sides, and a book that holds them - but for what `wrong` says of it when it is asked."""

    def __init__(self, *of, wrong=lambda: None):
        self.of, self.amiss, self.asked = of, wrong, 0

    def lines(self, number):
        return tuple("line " + path for path in self.of[number])

    def line(self, call):
        self.asked += 1
        return "line " + call.group if self.amiss() is None else None


HELD_TO = Held(("/a-1",), ("/b-1",))


def test_every_group_of_both_sides_is_taken_away_once_in_the_order_it_was_made():
    one, other = Takes(), Takes()
    both = sides((one, hands_out("/a-1", "/a-2")), (other, hands_out("/b-1")))
    assert both.retire(None, held := Held(("/a-1", "/a-2"), ("/b-1",)), ("a", "b"), "x:y") == ((2, 1), None) and held.asked == 3 and (one.gone, other.gone) == (["/a-1", "/a-2"], ["/b-1"])


@pytest.mark.parametrize("first, second, made_up, said", [
    (False, False, True, ((None, None), None)), (False, False, False, ((), "a:group_kept:cannot_retire")),
    (True, False, True, ((), "b:group_kept:cannot_retire")), (False, True, True, ((), "a:group_kept:cannot_retire"))])
def test_a_maker_that_takes_no_group_away_is_let_by_on_a_fixture_where_neither_can(first, second, made_up, said):
    makers = [Takes() if able else SimpleNamespace() for able in (first, second)]
    both = sides((makers[0], hands_out("/a-1")), (makers[1], hands_out("/b-1")), made_up=made_up)
    assert both.retire(None, HELD_TO, ("a", "b"), "x:y") == said and all(getattr(one, "gone", []) == [] for one in makers)


@pytest.mark.parametrize("sides_so", [(0,), (1,), (0, 1)])
def test_a_maker_nobody_can_ask_whether_it_takes_one_away_is_not_let_by(sides_so):
    class Unasked:
        @property
        def retire(self):
            raise RuntimeError("asked")

    both = sides(*((Unasked() if number in sides_so else SimpleNamespace(), hands_out(f"/{number}-1")) for number in (0, 1)))
    assert both.retire(None, HELD_TO, ("a", "b"), "x:y") == ((), "a:group_kept:cannot_retire")


@pytest.mark.parametrize("handed, held, why", [
    (None, None, "not_handed_out"), (hands_out(), None, "not_handed_out"), (SimpleNamespace(records=5), None, "not_handed_out"),
    (hands_out("/b-1", amiss=lambda call: "not_waited"), None, "not_waited"), (hands_out("/b-1", amiss=lambda call: 7), None, "unknown"),
    (hands_out("/b-1"), Held(("/a-1",), ("/b-1",), wrong=lambda: (1, "line_lost")), "line_not_written"),
    (hands_out("/b-1"), Held(("/a-1",), ("/b-1",), wrong=lambda: (1, "account_differs")), "account_differs"),
    (hands_out("/b-1"), Held(("/a-1",), ("/b-2",)), "line_not_written"), (hands_out("/b-1", "/b-2"), None, "line_not_written")])
def test_one_call_of_either_that_does_not_stand_as_it_was_handed_out_keeps_every_group(handed, held, why):
    one, other = Takes(), Takes()
    found = sides((one, hands_out("/a-1")), (other, handed)).retire(None, held or HELD_TO, ("a", "b"), "x:y")
    assert found == ((), f"b:group_kept:{why}") and one.gone == other.gone == []


def test_one_that_does_not_say_whether_it_is_there_is_not_gone():
    one, other = Takes(), Takes()
    one.exists = lambda path: None
    found = sides((one, hands_out("/a-1")), (other, hands_out("/b-1"))).retire(None, HELD_TO, ("a", "b"), "x:y")
    assert found == ((), "a:group_kept:still_there") and other.gone == []


@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("why", ["line_lost", "account_differs"])
def test_a_book_that_is_another_when_the_groups_are_gone_leaves_no_yes(side, why):
    one, other = Takes(), Takes()
    held = Held(("/a-1",), ("/b-1",), wrong=lambda: (side, why) if other.gone else None)
    both = sides((one, hands_out("/a-1")), (other, hands_out("/b-1")))
    assert both.retire(None, held, ("a", "b"), "x:y") == ((), f"{'ab'[side]}:{why}") and (one.gone, other.gone) == (["/a-1"], ["/b-1"])


class Holds(Takes):
    """... that goes by what it is held to, for good."""

    def __init__(self):
        super().__init__()
        self.voids = []

    def hold(self, void):
        self.voids.append(void)
        return True

    def holds(self):
        return all(void() is None for void in self.voids)


@pytest.mark.parametrize("ends", ["taken", "a no", "why not before", "broken off", "a line lost", "found another later"])
def test_what_makes_the_groups_is_stopped_for_good_unless_all_of_them_went(ends):
    one, other = Holds(), Holds()
    both, unless = sides((one, hands_out("/a-1")), (other, hands_out("/b-1"))), lambda: "a:why" if ends == "why not before" else None
    held = HELD_TO
    if ends == "a no":
        other.says = "members_present"
    elif ends == "broken off":
        other.says = KeyboardInterrupt()
        other.retire = lambda path, written: (_ for _ in ()).throw(other.says)
    elif ends == "a line lost":
        held = Held(("/a-1",), ("/b-1",), wrong=lambda: (0, "line_lost") if other.gone else None)
    assert both.untaken() is None and one.holds() is other.holds() is True
    try:
        both.retire(None, held, ("a", "b"), "x:y", unless)
    except KeyboardInterrupt:
        assert ends == "broken off"
    if ends == "found another later":
        both.stays()  # (the book, once the groups were gone and it had been well)
    both.end()
    stands = ends == "taken"
    assert one.holds() is other.holds() is stands and all({void() for void in it.voids} == {None if stands else "group_kept"} for it in (one, other))
    assert sides((one, hands_out("/a-2")), (other, hands_out("/b-2"))).untaken() == (None if stands else 0)
    assert sides((Holds(), None), (other, None)).untaken() == (None if stands else 1)  # the side it is said of


@pytest.mark.parametrize("says, stays, why", [("members_present", (), "members_present"), (None, (), "unknown"), (False, (), "unknown"), (1, (), "unknown"),
                                              ("a b", (), "unknown"), (OSError("text"), (), "unknown"), (True, ("/a-1",), "still_there")])
def test_the_first_group_that_is_not_known_gone_is_the_last_that_is_tried(says, stays, why):
    one, other = Takes(), Takes()
    one.says, one.stays = says, stays
    found = sides((one, hands_out("/a-1", "/a-2")), (other, hands_out("/b-1"))).retire(None, Held(("/a-1", "/a-2"), ("/b-1",)), ("a", "b"), "x:y")
    assert found == ((), f"a:group_kept:{why}") and one.gone == ["/a-1"] and other.gone == []
