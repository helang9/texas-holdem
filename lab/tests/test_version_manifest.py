"""CASH-09A: the manifest, the record of what is loaded and the judgment - on made-up copies in temporary folders.

Every copy here is a fixture and is judged as simulated. Nothing of the project's own modules is loaded anew.
"""

import hashlib
import importlib
import itertools
import os
import py_compile
import subprocess
import sys
import threading

import pytest

from training import version_manifest as vm
from training.copy_evidence import VERIFIED, Expected, Source
from training.start_evidence import Seen

COMMIT = "c" * 40
_numbers = itertools.count()

FILES = {
    "__init__.py": "",
    "entry.py": "from . import core\nimport {dep}\n\n\ndef late():\n    import importlib\n\n    return importlib.import_module('{pk}.lazy')\n",
    "core.py": "VALUE = 1\n",
    "lazy.py": "VALUE = 2\n",
    "hand.py": "from .core import VALUE\n\nSEEN = VALUE\n",
}


class Made:
    """A copy with one package, and a dependency outside it. Each has names no other test has."""

    def __init__(self, tmp_path, files=FILES):
        number = next(_numbers)
        self.pk, self.dep = f"zq{number}pk", f"zq{number}dep"
        self.root, self.outside = tmp_path / "copy", tmp_path / "site"
        (self.root / self.pk).mkdir(parents=True)
        self.outside.mkdir()
        (self.outside / (self.dep + ".py")).write_text("VERSION = '1.0'\n")
        self.texts = {f"{self.pk}/{name}": text.format(pk=self.pk, dep=self.dep) for name, text in files.items()}
        for path, text in self.texts.items():
            (self.root / path).write_text(text)
        self.manifest = tuple((path, COMMIT, hashlib.sha256(text.encode()).hexdigest()) for path, text in sorted(self.texts.items()))
        self.entries, self.handover = ((self.pk + ".entry",),), (self.pk + ".hand",)
        self.wanted, self.versions = ((self.dep, "1.0.*"),), {self.dep: "1.0.3"}
        self.paths, self.record = [str(self.root), str(self.outside)], None

    def write(self, name, text):
        (self.root / self.pk / name).write_text(text)

    def watch(self):
        sys.path[:0] = self.paths
        self.record = vm.watch(str(self.root), (self.pk,))
        return self.record

    def load(self, late=True):
        entry = importlib.import_module(self.pk + ".entry")
        importlib.import_module(self.pk + ".hand")
        if late:
            entry.late()
        return entry

    def judged(self, **more):
        given = {"versions": self.versions, "wanted": self.wanted, "handover": self.handover, "simulated": True, **more}
        return vm.judged(self.record, self.manifest, sys.modules, given.pop("versions"), given.pop("wanted"), self.entries, **given)

    def close(self):
        if self.record is not None:
            vm.unwatch(self.record)
        for path in self.paths:
            while path in sys.path:
                sys.path.remove(path)
        for name in [name for name in sys.modules if name.partition(".")[0] in (self.pk, self.dep)]:
            del sys.modules[name]
        importlib.invalidate_caches()


@pytest.fixture
def made(tmp_path):
    one = Made(tmp_path)
    yield one
    one.close()


def amiss(found, section=None):
    return [(part, item.rpartition("/")[2].rpartition(".")[2] if part == "loaded" else item.rpartition("/")[2], why)
            for part, item, why in found.amiss if section in (None, part)]


def test_a_copy_loaded_whole_under_the_watch_is_clear_and_says_nothing_of_the_project(made):
    made.watch()
    made.load()
    found = made.judged()
    assert found.clear is True and found.amiss == () and found.project is False
    assert sorted(path for _, path, _ in found.loaded) == sorted(made.texts)
    assert {path: digest for _, path, digest in found.loaded} == {path: digest for path, _, digest in made.manifest}


def test_a_module_that_is_only_imported_inside_a_function_is_needed_before_it_is_loaded(made):
    made.watch()
    made.load(late=False)
    assert made.pk + ".lazy" not in sys.modules and made.judged().clear is True
    os.remove(made.root / made.pk / "lazy.py")
    assert amiss(made.judged()) == [("needed", "lazy.py", "not_there")]


def test_the_same_names_loaded_from_outside_the_copy_are_not_the_copy_s_though_the_bytes_are_the_same(made, tmp_path):
    other = tmp_path / "elsewhere"
    (other / made.pk).mkdir(parents=True)
    for path, text in made.texts.items():
        (other / path).write_text(text)
    made.paths.insert(0, str(other))
    made.watch()
    made.load()
    found = made.judged()
    assert found.clear is False and {why for _, _, why in amiss(found, "loaded")} == {"outside_copy"}
    assert len(amiss(found, "loaded")) == 5 and all(path is None for _, path, _ in found.loaded)


def test_one_byte_changed_in_the_copy_is_said_of_what_was_loaded_and_of_what_is_needed(made):
    made.write("core.py", "VALUE = 7\n")
    made.watch()
    made.load()
    assert amiss(made.judged()) == [("loaded", "core", "bytes_differ"), ("needed", "core.py", "bytes_differ")]


def test_a_file_the_manifest_does_not_have_is_not_listed(made):
    made.write("extra.py", "X = 1\n")
    made.watch()
    made.load()
    importlib.import_module(made.pk + ".extra")
    assert amiss(made.judged()) == [("loaded", "extra", "not_listed")]


@pytest.mark.parametrize("versions, wanted, why", [
    ({"dep": "1.1"}, (("dep", "1.0"),), "differs"),
    ({"dep": "1.01"}, (("dep", "1.0"),), "differs"),
    ({"dep": "1"}, (("dep", "1.0"),), "differs"),
    ({}, (("dep", "1.0"),), "unknown"),
    ({"dep": None}, (("dep", "1.0"),), "unknown"),
    ({"dep": 1.0}, (("dep", "1.0"),), "differs"),
    ({"dep": "1.0"}, (), "not_fixed"),
    ({"dep": "1.0"}, (("dep", None),), "not_fixed"),
])
def test_a_dependency_outside_the_copy_whose_version_is_another_unknown_or_fixed_nowhere(made, versions, wanted, why):
    made.watch()
    made.load()
    found = made.judged(versions={made.dep if name == "dep" else name: have for name, have in versions.items()},
                        wanted=tuple((made.dep, want) for _, want in wanted))
    assert found.amiss == (("versions", made.dep, why),)


def test_a_version_given_with_fewer_parts_holds_for_those_that_begin_with_them(made):
    made.watch()
    made.load()
    for have in ("1.0", "1.0.0", "1.0.14"):
        assert made.judged(versions={made.dep: have}).clear is True


def test_an_old_file_loaded_and_the_right_one_put_on_the_disk_after_is_not_clear(made):
    """What ran is the old bytes. The disk, read afterwards, is the manifest's to the letter - and says nothing
    for the module that was loaded before: it is judged by what was noted when it was read."""
    made.write("core.py", "VALUE = 7\n")
    made.watch()
    entry = made.load()
    assert sys.modules[made.pk + ".core"].VALUE == 7 and entry is not None
    made.write("core.py", made.texts[made.pk + "/core.py"])
    found = made.judged()
    assert amiss(found) == [("disk", "core.py", "changed_since_load"), ("loaded", "core", "bytes_differ")]
    assert {path: digest for _, path, digest in found.loaded}[made.pk + "/core.py"] == hashlib.sha256(b"VALUE = 7\n").hexdigest()


def test_the_right_file_loaded_and_another_put_on_the_disk_after_is_not_clear(made):
    made.watch()
    made.load()
    assert made.judged().clear is True
    made.write("core.py", "VALUE = 7\n")
    assert amiss(made.judged()) == [("disk", "core.py", "changed_since_load"), ("needed", "core.py", "bytes_differ")]


def test_modules_loaded_before_the_watch_have_no_note(made):
    sys.path[:0] = made.paths
    made.load()
    made.record = vm.watch(str(made.root), (made.pk,))
    found = made.judged()
    assert found.clear is False and found.proven is False and found.loaded == ()
    names = (made.pk, *(f"{made.pk}.{one}" for one in ("core", "entry", "hand", "lazy")))
    assert set(found.amiss) == {("loaded", name, "before_watch") for name in names} | {("loaded", f"{made.pk}.{one}", "not_loaded") for one in ("entry", "hand")}


def test_stale_cached_bytecode_does_not_stand_in_for_the_bytes_read(made):
    """A cache made from another source, with the source's size and time set to match: the ordinary loader would
    run the cache. The watch's loader compiles what it read, and that is what is noted."""
    core = made.root / made.pk / "core.py"
    core.write_text("VALUE = 7\n")
    py_compile.compile(str(core), cfile=importlib.util.cache_from_source(str(core)), doraise=True)
    times = os.stat(core)
    core.write_text("VALUE = 1\n")
    os.utime(core, ns=(times.st_atime_ns, times.st_mtime_ns))
    made.watch()
    made.load()
    assert sys.modules[made.pk + ".core"].VALUE == 1 and made.judged().clear is True


def test_an_import_by_a_name_that_is_worked_out_is_said(tmp_path):
    files = dict(FILES, **{"entry.py": FILES["entry.py"] + "\n\ndef other(name):\n    import importlib\n\n    return importlib.import_module(name)\n"})
    made = Made(tmp_path, files)
    try:
        made.watch()
        made.load()
        assert amiss(made.judged()) == [("imports", "entry.py", "not_literal")]
    finally:
        made.close()


def test_an_entry_the_manifest_does_not_have_and_input_that_is_none_are_not_clear(made):
    made.watch()
    made.load()
    made.entries = ((made.pk + ".nowhere",),)
    assert amiss(made.judged()) == [("loaded", "nowhere", "not_loaded"), ("needed", "nowhere.py", "not_listed")]
    assert vm.judged(None, made.manifest, sys.modules, {}, (), made.entries).amiss == (("judgment", "", "bad_input"),)


# ------------------------------------------------------------------------------------- reading imports


def test_imports_are_read_wherever_they_stand_and_none_is_run():
    source = (
        "import os, json\nimport training.cash_flow as flow\nfrom . import table_run\nfrom .cash_trial import run\nfrom .. import engine\n"
        "from database.hand_store import HandStore\nimport pokerkit\n\n\ndef late():\n    import importlib\n"
        "    from agents import seat_policy\n    importlib.import_module('database.cash_feed')\n    __import__('solvers')\n"
        "    importlib.import_module('.sibling', __package__)\n    raise SystemExit('never run')\n"
    )
    mine, other, loose = vm.imports_of(source, "training.t0_timing", False)
    assert {"training", "training.cash_flow", "training.table_run", "training.cash_trial", "training.cash_trial.run",
            "database", "database.hand_store", "database.hand_store.HandStore", "agents", "agents.seat_policy", "database.cash_feed",
            "solvers"} == mine
    assert other == {"pokerkit"} and loose == 2  # the import above the top package, and the relative one by name


def test_what_an_entry_needs_is_followed_through_the_sources_given_and_no_further():
    sources = {"training/__init__.py": b"", "training/a.py": b"from .b import thing\nimport numpy\n", "training/b.py": b"def f():\n    from database import c\n",
               "database/__init__.py": b"", "database/c.py": b"import sqlite3\n", "training/unused.py": b"import training.a\n"}
    assert vm.needs(("training.a",), sources) == (("database/__init__.py", "database/c.py", "training/__init__.py", "training/a.py", "training/b.py"), ("numpy",), ())
    assert vm.needs(("training.zz",), sources)[2] == (("training/zz.py", "not_listed"),)
    assert vm.needs(("training.a",), dict(sources, **{"training/b.py": b"def f(:\n"}))[2] == (("training/b.py", "not_read"),)


# ------------------------------------------------------------------------------------- the manifest itself


def test_the_rules_take_all_of_the_first_replace_what_is_named_and_add_only_what_is_missing():
    trees = {
        vm.MAIN: {"training/a.py": b"main a", "training/cgroup_system.py": b"main group", "database/x.py": b"main x", "tests/test_a.py": b"t",
                  "training/tests/test_b.py": b"t", "docs/a.md": b"d", "training/data.json": b"{}", "training/t0_entry.py": b"main e",
                  "training/chunk_handover.py": b"main h"},
        vm.WIRE: {"training/wire_handover.py": b"wire", "training/group_supervisor.py": b"wire sup", "training/host_adapter.py": b"wire host", "training/a.py": b"wire a",
                  "training/linux_ops.py": b"wire ops", "training/linux_reads.py": b"wire reads", "training/worker_gate.py": b"wire gate",
                  "training/cgroup_system.py": b"wire group", "training/call_record.py": b"wire record"},
        vm.BOOKING: {"database/x.py": b"booking x", "database/y.py": b"booking y"},
        vm.RESUME: {"database/y.py": b"resume y", "database/z.py": b"resume z"},
        vm.LEDGER: {"database/cash_ledger.py": b"ledger", "database/z.py": b"ledger z"},
        vm.ASKED: {"training/copy_evidence.py": b"asked", "training/t0_timing.py": b"asked t", "training/cash_trial.py": b"asked c", "training/a.py": b"asked a",
                   "training/trial_guard.py": b"asked g", "training/prestart_check.py": b"asked p", "training/t0_entry.py": b"asked e",
                   "training/chunk_handover.py": b"asked h"},
    }
    said = {path: (commit, digest) for path, commit, digest in vm.rebuilt(trees.__getitem__)}
    want = {"training/a.py": (vm.MAIN, b"main a"), "training/cgroup_system.py": (vm.WIRE, b"wire group"), "training/call_record.py": (vm.WIRE, b"wire record"), "training/host_adapter.py": (vm.WIRE, b"wire host"),
            "training/wire_handover.py": (vm.WIRE, b"wire"), "training/group_supervisor.py": (vm.WIRE, b"wire sup"), "database/x.py": (vm.MAIN, b"main x"), "database/y.py": (vm.BOOKING, b"booking y"),
            "database/z.py": (vm.RESUME, b"resume z"), "database/cash_ledger.py": (vm.LEDGER, b"ledger"),
            "training/copy_evidence.py": (vm.ASKED, b"asked"), "training/t0_timing.py": (vm.ASKED, b"asked t"),
            "training/cash_trial.py": (vm.ASKED, b"asked c"), "training/trial_guard.py": (vm.ASKED, b"asked g"), "training/prestart_check.py": (vm.ASKED, b"asked p"),
            "training/t0_entry.py": (vm.ASKED, b"asked e"), "training/chunk_handover.py": (vm.ASKED, b"asked h"),
            "training/linux_ops.py": (vm.WIRE, b"wire ops"), "training/linux_reads.py": (vm.WIRE, b"wire reads"), "training/worker_gate.py": (vm.WIRE, b"wire gate")}
    assert said == {path: (commit, hashlib.sha256(data).hexdigest()) for path, (commit, data) in want.items()}
    with pytest.raises(KeyError):
        vm.rebuilt(lambda commit: {} if commit == vm.WIRE else trees[commit])
    with pytest.raises(KeyError):  # what a rule names is not taken from an earlier commit where its own lacks it
        vm.rebuilt(lambda commit: {path: data for path, data in trees[commit].items() if (commit, path) != (vm.ASKED, "training/t0_entry.py")})


def test_the_manifest_written_out_is_whole_and_of_full_commits():
    paths = [path for path, _, _ in vm.MANIFEST]
    assert paths == sorted(set(paths)) and all(vm._ours(path) for path in paths)
    assert all(len(commit) == 40 and len(digest) == 64 and set(commit + digest) <= set("0123456789abcdef") for _, commit, digest in vm.MANIFEST)
    by = {path: commit for path, commit, _ in vm.MANIFEST}
    assert by["training/cgroup_system.py"] == by["training/call_record.py"] == by["training/host_adapter.py"] == by["training/wire_handover.py"] == by["training/group_supervisor.py"] == vm.WIRE
    assert by["database/cash_ledger.py"] == vm.LEDGER and by["database/hand_store.py"] == vm.BOOKING and by["training/start_evidence.py"] == vm.MAIN
    assert by["training/copy_evidence.py"] == by["training/t0_timing.py"] == by["training/cash_trial.py"] == by["training/trial_guard.py"] == by["training/prestart_check.py"] == by["training/t0_entry.py"] == by["training/chunk_handover.py"] == vm.ASKED
    assert {path: digest for path, _, digest in vm.MANIFEST}["engine/game_engine.py"] == dict(vm.D01[1])["engine/game_engine.py"]
    assert len(vm.NEEDED) == 2 and all(set(one) <= set(paths) for one in vm.NEEDED)
    for names, one in zip(vm.ENTRIES, vm.NEEDED, strict=True):
        assert {name.replace(".", "/") + ".py" for name in (*names, *vm.HANDOVER)} <= set(one)
    assert by["training/linux_ops.py"] == by["training/linux_reads.py"] == by["training/worker_gate.py"] == vm.WIRE
    assert all({holder, gate} <= set(paths) for holder, _, gate in vm.GATES)
    assert "training/version_manifest.py" not in paths and not any("test" in path.rpartition("/")[2] for path in paths)


def test_the_files_here_that_the_manifest_takes_from_this_branch_s_base_are_those():
    """The working tree is #78's for every path the manifest takes from it, and this branch's own for those it takes from that -
    or the manifest is not this version's."""
    lab = os.path.dirname(os.path.dirname(os.path.abspath(vm.__file__)))
    for path, commit, digest in vm.MANIFEST:
        if commit in (vm.MAIN, vm.ASKED):
            with open(os.path.join(lab, *path.split("/")), "rb") as file:
                assert hashlib.sha256(file.read()).hexdigest() == digest, path


def test_the_manifest_made_again_from_the_commits_is_the_one_written_out():
    """Where the commits can be read (a full clone with the branches fetched); skipped where they cannot."""
    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(vm.__file__))))
    cache = {}

    def tree(commit):
        if commit not in cache:
            listed = subprocess.run(["git", "-C", repo, "ls-tree", "-r", "--name-only", commit, "--", "lab"], capture_output=True, check=False)
            if listed.returncode != 0:
                pytest.skip("the commits are not here to be read")
            names = [name for name in listed.stdout.decode().split("\n") if name.endswith(".py")]
            cache[commit] = {name[4:]: subprocess.run(["git", "-C", repo, "show", f"{commit}:{name}"], capture_output=True, check=True).stdout
                             for name in names}
        return cache[commit]

    assert vm.rebuilt(tree) == vm.MANIFEST
    sources = {path: cache[commit][path] for path, commit, _ in vm.MANIFEST}
    for one, written in zip(vm.ENTRIES, vm.NEEDED, strict=True):
        paths, other, wrong = vm.needs((*one, *vm.HANDOVER), sources)
        assert paths == written and other == ("pokerkit",) and wrong == ()
    assert {name for name, _ in vm.VERSIONS} >= {"pokerkit"}


def test_a_clear_judgment_of_anything_but_this_module_s_own_constants_says_nothing_of_the_project(made):
    assert dict(vm.VERSIONS) == {"python": "3.12.14", "pokerkit": "0.7.8", "sqlite": "3.53.1"}
    made.watch()
    made.load()
    found = made.judged(simulated=False)
    assert (found.clear, found.checked, found.proven, found.project) == (True, True, True, False)


def test_the_manifest_as_an_expectation_and_a_source_nobody_verified(tmp_path):
    want = vm.expected()
    assert type(want) is Expected and want.simulated is False and want.needed == vm.NEEDED
    assert {commit for commit, _ in want.held} == {vm.MAIN, vm.WIRE, vm.BOOKING, vm.LEDGER, vm.ASKED}
    assert sorted((path, digest) for _, files in want.held for path, digest in files) == sorted((path, digest) for path, _, digest in vm.MANIFEST)
    source = vm.source_of(str(tmp_path), Seen(*[None] * len(Seen.__dataclass_fields__)), simulated=True)
    assert type(source) is Source and source.copy.simulated is True and source.expected.simulated is True and VERIFIED == ()


# ------------------------------------------------------------------------------------- review 8197417560


def old_core_then_the_disk_put_right(made):
    made.write("core.py", "VALUE = 7\n")
    made.watch()
    made.load()
    made.write("core.py", made.texts[made.pk + "/core.py"])
    return sys.modules[made.pk + ".core"], sys.modules[made.pk + ".hand"]


def test_a_reload_after_the_disk_was_put_right_does_not_take_the_old_load_away(made):
    """The old core ran and `hand` took its 7. Loaded again from the mended disk the core says 1 - and `hand` still
    holds 7. The first load stays in the record, and stays amiss; and a name loaded twice is amiss by that alone."""
    core, hand = old_core_then_the_disk_put_right(made)
    importlib.reload(core)
    assert (core.VALUE, hand.SEEN) == (1, 7)
    found = made.judged()
    assert (found.clear, found.proven) == (False, False)
    assert {("loaded", "core", "bytes_differ"), ("loaded", "core", "loaded_twice")} <= set(amiss(found))
    assert [digest for name, _, digest in found.loaded if name == made.pk + ".core"] == [
        hashlib.sha256(b"VALUE = 7\n").hexdigest(), hashlib.sha256(b"VALUE = 1\n").hexdigest()]


def test_an_old_module_dropped_from_the_table_is_still_what_was_loaded(made):
    _core, hand = old_core_then_the_disk_put_right(made)
    del sys.modules[made.pk + ".core"]
    assert hand.SEEN == 7
    found = made.judged()
    assert found.clear is False and {("loaded", "core", "bytes_differ"), ("loaded", "core", "dropped")} <= set(amiss(found))
    importlib.import_module(made.pk + ".core")  # ... and loaded anew from the mended disk: still not clear
    assert sys.modules[made.pk + ".core"].VALUE == 1
    found = made.judged()
    assert found.clear is False and {("loaded", "core", "bytes_differ"), ("loaded", "core", "loaded_twice")} <= set(amiss(found))


def test_a_module_reloaded_though_its_bytes_are_the_manifest_s_both_times_is_not_clear(made):
    made.watch()
    made.load()
    importlib.reload(sys.modules[made.pk + ".core"])
    assert amiss(made.judged()) == [("loaded", "core", "loaded_twice")]


def test_another_object_under_a_loaded_name_is_seen(made):
    import types

    made.watch()
    made.load()
    real = sys.modules[made.pk + ".core"]
    for other in (types.ModuleType(made.pk + ".core"), object(), None):
        sys.modules[made.pk + ".core"] = other
        assert amiss(made.judged()) == [("loaded", "core", "object_replaced")]
    sys.modules[made.pk + ".core"] = real
    assert made.judged().clear is True


def test_importing_again_what_is_loaded_is_one_load_and_clear(made):
    made.watch()
    made.load()
    for _ in range(3):
        made.load()
        importlib.import_module(made.pk + ".core")
    found = made.judged()
    assert found.clear is True and len(found.loaded) == 5 and len(made.record.history) == 5


def test_a_table_with_nothing_loaded_is_checked_and_proves_nothing(made):
    """The files, imports and versions are the manifest's - and nothing was loaded. Checked; not proven; not clear."""
    made.watch()
    found = vm.judged(made.record, made.manifest, {}, made.versions, made.wanted, made.entries, handover=made.handover, simulated=True)
    assert (found.clear, found.checked, found.proven, found.project, found.loaded) == (False, True, False, False, ())
    assert amiss(found) == [("loaded", "entry", "not_loaded"), ("loaded", "hand", "not_loaded")]
    made.load()  # loaded, and an empty table handed in all the same: every load is in the record, none in the table
    found = vm.judged(made.record, made.manifest, {}, made.versions, made.wanted, made.entries, handover=made.handover, simulated=True)
    assert found.clear is False and ("loaded", "entry", "not_loaded") in amiss(found) and ("loaded", "core", "dropped") in amiss(found)


def test_no_entry_or_an_entry_not_loaded_is_not_clear(made):
    made.watch()
    made.load()
    assert made.judged().clear is True
    for entries in ((), ((),), [], ((made.pk + ".entry",), ())):
        made.entries = entries
        found = made.judged()
        assert found.clear is False and ("judgment", "entries", "none") in found.amiss, entries
    made.entries = ((made.pk + ".entry",),)
    del sys.modules[made.pk + ".entry"]
    assert {("loaded", "entry", "not_loaded"), ("loaded", "entry", "dropped")} <= set(amiss(made.judged()))


def test_no_version_fixed_and_none_read_is_not_clear(made):
    made.watch()
    made.load()
    assert amiss(made.judged(wanted=())) == [("versions", made.dep, "not_fixed")]
    assert amiss(made.judged(versions={})) == [("versions", made.dep, "unknown")]


def test_what_was_loaded_before_the_watch_is_not_proven_by_dropping_it(made):
    sys.path[:0] = made.paths
    made.load()
    made.record = vm.watch(str(made.root), (made.pk,))
    names = (made.pk, *(f"{made.pk}.{one}" for one in ("core", "entry", "hand", "lazy")))
    assert made.record.before == tuple(sorted(names))
    for name in names:
        del sys.modules[name]  # dropped, and loaded anew under the watch: what was there first was there first
    made.load()
    found = made.judged()
    assert found.clear is False and found.proven is False and {("loaded", name, "before_watch") for name in names} <= set(found.amiss)


def test_no_name_is_let_off_for_having_been_there_first_though_the_disk_is_right_now(made):
    """Core is loaded as 7, the disk put right, then the watch begun and the rest loaded: what runs is 7 (review
    8198421806). The files are the manifest's - checked - and what was loaded is not proven."""
    sys.path[:0] = made.paths
    made.write("core.py", "VALUE = 7\n")
    core = importlib.import_module(made.pk + ".core")
    made.write("core.py", made.texts[made.pk + "/core.py"])
    made.record = vm.watch(str(made.root), (made.pk,))
    made.load()
    assert (core.VALUE, sys.modules[made.pk + ".hand"].SEEN) == (7, 7)
    found = made.judged()
    assert (found.checked, found.proven, found.clear) == (True, False, False) and ("loaded", "core", "before_watch") in amiss(found)


def test_a_digest_fixed_elsewhere_is_taken_only_for_a_path_named_as_outside_and_not_listed(made):
    """`apart` cannot stand in for the manifest: core loaded as 7 and its path handed in with the digest of 7 is
    refused, and the load is still other bytes than the manifest's."""
    seven = hashlib.sha256(b"VALUE = 7\n").hexdigest()
    made.write("core.py", "VALUE = 7\n")
    made.watch()
    made.load()
    path = made.pk + "/core.py"
    found = made.judged(apart=((path, seven),))
    assert found.clear is False and ("apart", "core.py", "not_allowed") in amiss(found) and ("loaded", "core", "bytes_differ") in amiss(found)
    found = made.judged(apart=((path, seven),), outside=(path,))
    assert found.clear is False and ("apart", "core.py", "listed_twice") in amiss(found) and ("loaded", "core", "bytes_differ") in amiss(found)
    for apart in ([(path, seven)], {path: seven}, None):
        assert made.judged(apart=apart).amiss == (("judgment", "", "bad_input"),)


@pytest.fixture
def with_extra(tmp_path):
    """A copy with one file more than its manifest lists - the one whose digest is fixed elsewhere."""
    one = Made(tmp_path, {**FILES, "extra.py": "VALUE = 3\n", "hand.py": "from . import extra\nfrom .core import VALUE\n\nSEEN = VALUE\n"})
    one.extra = one.pk + "/extra.py"
    one.digest = hashlib.sha256(b"VALUE = 3\n").hexdigest()
    one.manifest = tuple(row for row in one.manifest if row[0] != one.extra)
    yield one
    one.close()


def test_the_one_path_fixed_elsewhere_is_taken_once_with_a_whole_digest(with_extra):
    made = with_extra
    made.watch()
    made.load()
    assert ("loaded", "extra", "not_listed") in amiss(made.judged())
    good = ((made.extra, made.digest),)
    assert made.judged(apart=good, outside=(made.extra,)).clear is True
    for apart, why in ((good * 2, "listed_twice"), (((made.extra, made.digest), (made.extra, "0" * 64)), "listed_twice"),
                       (((made.extra, made.digest[:-1]),), "no_digest"), (((made.extra, made.digest.upper()),), "no_digest"),
                       (((made.extra, None),), "no_digest"), (((made.extra,),), "not_allowed"), (((made.extra, "0" * 64),), None)):
        found = made.judged(apart=apart, outside=(made.extra,))
        assert found.clear is False and (why is None or ("apart", "extra.py" if why != "not_allowed" else found.amiss[0][1], why) in
                                         [(part, item.rpartition("/")[2] if why != "not_allowed" else item, said) for part, item, said in found.amiss]), apart
    assert made.judged(apart=good).clear is False  # named as outside by nobody


@pytest.mark.parametrize("want, have, fits", [
    ("0.7.8", "0.7.8", True), ("0.7.8", "0.7.8.post1", False), ("0.7.8", "0.7.80", False), ("0.7.8", "0.7", False), ("0.7.8", "0.7.8 ", False),
    ("3.12.14", "3.12.14", True), ("3.12.14", "3.12.3", False), ("3.53.1", "3.53.1", True), ("3.53.1", "3.53.10", False),
    ("0.7.*", "0.7.8", True), ("0.7.*", "0.7", True), ("0.7.*", "0.7.8.post1", True), ("0.7.*", "0.70", False), ("0.7.*", "0.8.0", False),
    ("0.7.*", "0.7x", False), ("0.7.8", None, False),
])
def test_a_version_fixed_exactly_is_that_text_and_a_rule_by_prefix_is_written_as_one(made, want, have, fits):
    made.watch()
    made.load()
    found = made.judged(wanted=((made.dep, want),), versions={made.dep: have})
    assert found.clear is fits and (fits or amiss(found) == [("versions", made.dep, "differs" if have is not None else "unknown")])


def test_a_module_named_for_a_late_import_and_in_neither_the_manifest_nor_the_copy_is_needed(made):
    """`import_module('<pk>.lazy')` in a function nobody has called: taken from the manifest and from the copy
    both, it is still needed - and not listed. (Review 8197417560: it was taken for a name in a module.)"""
    made.watch()
    entry = made.load(late=False)
    lazy = made.pk + "/lazy.py"
    whole = made.manifest
    made.manifest = tuple(row for row in whole if row[0] != lazy)
    os.remove(made.root / lazy)
    assert amiss(made.judged()) == [("needed", "lazy.py", "not_listed")]
    with pytest.raises(ModuleNotFoundError):
        entry.late()
    made.manifest = whole  # only the disk lacks it
    assert amiss(made.judged()) == [("needed", "lazy.py", "not_there")]


@pytest.mark.parametrize("line", ["import {pk}.gone\n", "from {pk}.gone import thing\n", "from {pk} import gone, core\nimport {pk}.gone\n",
                                  "def f():\n    import {pk}.gone.deeper\n", "def f():\n    __import__('{pk}.gone')\n"])
def test_a_module_named_as_one_and_listed_nowhere_is_needed(tmp_path, line):
    made = Made(tmp_path, {**FILES, "hand.py": "from .core import VALUE\n\nSEEN = VALUE\n" + line})
    try:
        paths, _other, wrong = vm.needs((made.pk + ".hand",), {path: text.encode() for path, text in made.texts.items()}, (made.pk,))
        assert (made.pk + "/gone.py", "no_such_module") in wrong and made.pk + "/hand.py" in paths
        made.watch()
        importlib.import_module(made.pk + ".entry")
        assert ("needed", "gone.py", "not_listed") in amiss(vm.judged(made.record, made.manifest, sys.modules, made.versions, made.wanted, made.entries,
                                                                      handover=made.handover, simulated=True))
    finally:
        made.close()


@pytest.mark.parametrize("line", ["from {pk} import NAME\n", "from {pk}.core import VALUE as other\n", "from . import NAME\n", "from .core import VALUE as more\n"])
def test_a_name_taken_from_a_module_is_not_taken_for_a_module(tmp_path, line):
    made = Made(tmp_path, {**FILES, "__init__.py": "NAME = 1\n", "hand.py": "from .core import VALUE\n\nSEEN = VALUE\n" + line})
    try:
        _paths, _other, wrong = vm.needs((made.pk + ".hand",), {path: text.encode() for path, text in made.texts.items()}, (made.pk,))
        assert wrong == ()
        made.watch()
        made.load()
        assert made.judged().clear is True
    finally:
        made.close()


# ------------------------------------------------------------------------------------- review 8198421806


def changed_and_put_back(made):
    """Core run again as 7 in the same module, and the disk put right after."""
    core = sys.modules[made.pk + ".core"]
    made.write("core.py", "VALUE = 7\n")
    importlib.reload(core)
    made.write("core.py", made.texts[made.pk + "/core.py"])
    assert core.VALUE == 7


def test_a_record_that_was_stopped_proves_nothing_more(made):
    made.watch()
    made.load()
    assert made.judged().clear is True
    vm.unwatch(made.record)
    assert ("loaded", "record", "stopped") in made.judged().amiss  # stopped, and nothing even changed yet
    changed_and_put_back(made)
    found = made.judged()
    assert found.clear is False and {("loaded", "record", "stopped"), ("loaded", made.pk + ".core", "loaded_elsewhere")} <= set(found.amiss)


def test_a_record_another_watch_took_over_from_proves_nothing_more_though_the_other_is_over(made):
    made.watch()
    made.load()
    second = vm.watch(str(made.root), (made.pk,))
    changed_and_put_back(made)
    vm.unwatch(second)
    found = made.judged()
    assert found.clear is False and {("loaded", "record", "overtaken"), ("loaded", made.pk + ".core", "loaded_elsewhere")} <= set(found.amiss)
    other = vm.watch(str(made.root), (made.pk + "x",))  # of other packages: takes nothing over
    vm.unwatch(other)
    assert second.ended == "stopped" and made.record.ended == "overtaken"


def test_a_finder_put_before_the_record_s_or_the_record_s_taken_out_is_seen(made):
    made.watch()
    made.load()
    before = object.__new__(type("Before", (), {"find_spec": lambda self, name, path=None, target=None: None}))
    sys.meta_path.insert(0, before)
    try:
        assert ("loaded", "record", "not_asked_first") in made.judged().amiss
    finally:
        sys.meta_path.remove(before)
    assert made.judged().clear is True
    sys.meta_path.remove(made.record._finder)
    assert ("loaded", "record", "not_asked_first") in made.judged().amiss


@pytest.mark.parametrize("handover_first", [False, True])
def test_a_module_met_first_as_a_name_and_then_named_for_certain_is_needed_in_either_order(tmp_path, handover_first):
    """`from . import lazy` in one module - lazy may be only a name - and `import_module('<pk>.lazy')` in another."""
    made = Made(tmp_path, {**FILES, "hand.py": FILES["hand.py"] + "\n\ndef maybe():\n    from . import lazy\n\n    return lazy\n"})
    try:
        made.watch()
        entry = made.load(late=False)
        lazy = made.pk + "/lazy.py"
        assert made.judged().clear is True
        made.manifest = tuple(row for row in made.manifest if row[0] != lazy)
        os.remove(made.root / lazy)
        if handover_first:
            made.entries, made.handover = ((made.pk + ".hand",),), (made.pk + ".entry",)
        assert amiss(made.judged()) == [("needed", "lazy.py", "not_listed")]
        with pytest.raises(ModuleNotFoundError):
            entry.late()
    finally:
        made.close()


def test_a_name_in_a_package_asked_for_by_one_and_no_module_to_any_is_not_needed(tmp_path):
    made = Made(tmp_path, {**FILES, "__init__.py": "NAME = 1\n", "hand.py": FILES["hand.py"] + "\n\ndef maybe():\n    from . import NAME\n\n    return NAME\n"})
    try:
        made.watch()
        made.load()
        assert made.judged().clear is True
    finally:
        made.close()


def test_the_two_entries_and_the_handover_loaded_from_nothing_are_all_under_the_watch():
    """The manifest's file loaded by its path, under a name of no package: nothing of the project is there yet. Then
    the watch, then the two entries and the handover as they are imported anywhere - and every module of the
    project's, `training` itself too, is in the record, once. (In this process: what was loaded is set aside and
    put back. The files are this tree's; whether they are the manifest's is said by `checked`, not asked here.)"""
    root = os.path.dirname(os.path.dirname(os.path.realpath(vm.__file__)))
    names = [name for one in vm.ENTRIES for name in one] + list(vm.HANDOVER)
    if any(not os.path.exists(os.path.join(root, *name.split(".")) + ".py") for name in (*names, "database.cash_ledger")):
        pytest.skip("the parts of the joint copy are not all here")
    aside = {name: sys.modules.pop(name) for name in list(sys.modules) if name.partition(".")[0] in vm.PACKAGES}
    record = None
    try:
        spec = importlib.util.spec_from_file_location("zq_watcher", vm.__file__)
        watcher = importlib.util.module_from_spec(spec)
        sys.modules["zq_watcher"] = watcher  # a dataclass looks its module up
        spec.loader.exec_module(watcher)
        assert not [name for name in sys.modules if name.partition(".")[0] in vm.PACKAGES]
        record = watcher.watch(root)
        for name in names:
            importlib.import_module(name)
        found = watcher.judged(record, watcher.MANIFEST, sys.modules, dict(vm.VERSIONS), vm.VERSIONS, vm.ENTRIES, simulated=True)
        said = [row for row in found.amiss if row[0] == "loaded" and row[2] not in ("bytes_differ", "not_listed")]
        assert record.before == () and said == [] and len(found.loaded) >= 40 and found.project is False
        assert {"training", "training.copy_evidence", "training.trial_guard", "training.t0_entry"} <= {name for name, _, _ in found.loaded}
        ours = {path: digest for path, _, digest in vm.MANIFEST}
        if all(ours.get(path) == digest for _, path, digest in found.loaded):
            assert found.proven is True
        assert watcher.judged(record, watcher.MANIFEST, sys.modules, dict(vm.VERSIONS), vm.VERSIONS, vm.ENTRIES).project is False  # the watcher is vouched for by nobody
    finally:
        if record is not None:
            watcher.unwatch(record)
        sys.modules.pop("zq_watcher", None)
        for name in [name for name in sys.modules if name.partition(".")[0] in vm.PACKAGES]:
            del sys.modules[name]
        sys.modules.update(aside)


def test_the_manifest_s_own_way_into_the_copy_is_copy_evidence_s(tmp_path):
    from training import copy_evidence

    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b.py").write_text("")
    (tmp_path / "out").symlink_to("/")
    for path in ("a/b.py", "a", "", ".", "..", "a/../a/b.py", "/a/b.py", "a//b.py", "a\\b.py", "a\0", "out", "out/etc", "a/none.py", "a/b.py/c", None, 5):
        said = []
        for asked in (vm._inside, copy_evidence._inside):
            try:
                said.append(asked(str(tmp_path), path))
            except OSError as broke:
                said.append(type(broke))
        assert said[0] == said[1], path


# ------------------------------------------------------------------------------------- review 8198938959


@pytest.mark.parametrize("swapped", [False, True])
def test_a_name_loaded_from_another_listed_file_is_not_that_module(tmp_path, swapped):
    """`<pk>/core.py` is 1 and `<pk>/old/core.py` is 7, both listed and both right on the disk. With `old` put first
    on the package's own path, `<pk>.core` is loaded from the other: a listed file, and not that name's."""
    made = Made(tmp_path)
    try:
        old = made.root / made.pk / "old"
        old.mkdir()
        (old / "core.py").write_text("VALUE = 7\n")
        made.manifest = (*made.manifest, (made.pk + "/old/core.py", COMMIT, hashlib.sha256(b"VALUE = 7\n").hexdigest()))
        made.watch()
        if swapped:
            importlib.import_module(made.pk).__path__.insert(0, str(old))
        made.load()
        assert sys.modules[made.pk + ".hand"].SEEN == (7 if swapped else 1)
        found = made.judged()
        assert (found.clear, found.proven, found.checked) == (not swapped, not swapped, True)
        assert amiss(found) == ([("loaded", "core", "other_module_s_file")] if swapped else [])
    finally:
        made.close()


LATE = "from . import core\nimport {dep}\n\n\ndef late():\n    "


@pytest.mark.parametrize("body", [
    "from importlib import import_module as im\n\n    return im('{pk}.lazy')\n",
    "from importlib import import_module\n\n    return import_module('{pk}.lazy')\n",
    "import importlib as il\n\n    return il.import_module('{pk}.lazy')\n",
])
def test_a_late_import_under_another_name_is_read_as_one(tmp_path, body):
    made = Made(tmp_path, {**FILES, "entry.py": LATE + body})
    try:
        made.watch()
        entry = made.load(late=False)
        assert made.judged().clear is True
        lazy = made.pk + "/lazy.py"
        made.manifest = tuple(row for row in made.manifest if row[0] != lazy)
        os.remove(made.root / lazy)
        assert amiss(made.judged()) == [("needed", "lazy.py", "not_listed")]
        with pytest.raises(ModuleNotFoundError):
            entry.late()
    finally:
        made.close()


@pytest.mark.parametrize("body", [
    "import importlib\n\n    im = importlib.import_module\n    return im('{pk}.lazy')\n",
    "import importlib\n\n    return getattr(importlib, 'import_module')('{pk}.lazy')\n",
    "import importlib\n\n    return list(map(importlib.import_module, ['{pk}.lazy']))[0]\n",
    "from importlib import import_module as im\n\n    other = im\n    return other('{pk}.lazy')\n",
    "from importlib import import_module as im\n\n    return im('{pk}.' + 'lazy')\n",
])
def test_an_importer_handed_on_or_given_a_name_worked_out_is_said_and_not_passed_over(tmp_path, body):
    made = Made(tmp_path, {**FILES, "entry.py": LATE + body})
    try:
        made.watch()
        made.load()
        assert amiss(made.judged()) == [("imports", "entry.py", "not_literal")]
    finally:
        made.close()


# ------------------------------------------------------------- sealed once judged (review 8199644533)


def sealed(made):
    made.watch()
    made.load(late=False)
    asked = vm.standing(made.record, made.manifest, lambda: made.versions, made.wanted, made.entries, handover=made.handover, simulated=True)
    assert asked() is None and asked.light() is None
    return asked


def test_a_sealed_record_lets_the_first_load_of_a_listed_file_by_and_asks_for_a_judgment_again(made):
    asked = sealed(made)
    assert importlib.import_module(made.pk + ".lazy").VALUE == 2
    assert asked.light() == "loaded_changed" and asked() is None and asked.light() is None and made.record.odd == {}


@pytest.mark.parametrize("how", ["reload", "other bytes", "from elsewhere", "again from its place", "not listed", "not source", "stopped first"])
def test_a_sealed_record_runs_nothing_else(made, tmp_path, how):
    asked = sealed(made)
    pk, package = made.pk, sys.modules[made.pk]
    core, name = sys.modules[pk + ".core"], pk + ".core"
    if how == "stopped first":
        vm.unwatch(made.record)
    if how in ("reload", "stopped first"):
        with pytest.raises(vm.Sealed):
            importlib.reload(core)
        assert sys.modules[name] is core and core.VALUE == 1 and made.record.objects[name] is core
    else:
        if how == "other bytes":
            name = pk + ".lazy"
            made.write("lazy.py", "VALUE = 9\n")
        if how == "from elsewhere":
            (tmp_path / "elsewhere").mkdir()
            (tmp_path / "elsewhere" / "core.py").write_text(made.texts[pk + "/core.py"])
            package.__path__.insert(0, str(tmp_path / "elsewhere"))
        if how in ("from elsewhere", "again from its place"):
            del sys.modules[name]
        if how == "not listed":
            name = pk + ".more"
            made.write("more.py", "VALUE = 9\n")
        if how == "not source":
            name = pk + ".bare"
            (made.root / pk / "bare").mkdir()
        importlib.invalidate_caches()
        with pytest.raises(vm.Sealed):
            importlib.import_module(name)
        assert name not in sys.modules
    assert made.record.odd == {name: "refused_sealed" if how != "not source" else "not_source"}
    assert asked.light() is not None and asked() is not None
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(pk + ".nowhere")  # what is not there is not there, as ever
    with pytest.raises(RuntimeError):
        vm.watch(str(made.root), (pk,))


# ------------------------------------------------------------- sealed once, to one manifest (review 8200492309)


@pytest.mark.parametrize("versions", ["the right ones", "none"])
def test_a_second_manifest_neither_judges_nor_opens_a_sealed_record(made, versions):
    asked = sealed(made)
    made.write("lazy.py", "VALUE = 9\n")
    other = tuple((path, commit, hashlib.sha256(b"VALUE = 9\n").hexdigest() if path.endswith("/lazy.py") else digest)
                  for path, commit, digest in made.manifest)
    given = made.versions if versions == "the right ones" else {}
    second = vm.standing(made.record, other, lambda: given, made.wanted, made.entries, handover=made.handover, simulated=True)
    assert second() == "manifest_differs" and second.light() == "loaded_not_judged" and vm.seal(made.record, other) is False
    assert asked.light() is None and asked.void() is None
    with pytest.raises(vm.Sealed):
        sys.modules[made.pk + ".entry"].late()
    assert made.pk + ".lazy" not in sys.modules and asked.void() == second.void() == "refused_sealed"


@pytest.mark.parametrize("fails", [False, True])
def test_the_same_manifest_asked_by_again_changes_nothing(made, fails):
    asked = sealed(made)
    held = made.record.sealed
    second = vm.standing(made.record, made.manifest, lambda: {} if fails else made.versions, made.wanted, made.entries, handover=made.handover, simulated=True)
    assert (second() is None) is (not fails) and made.record.sealed is held and asked.light() is None and asked() is None
    assert sys.modules[made.pk + ".entry"].late().VALUE == 2 and asked.void() is None
    with pytest.raises(TypeError):
        made.record.sealed[made.pk + "/lazy.py"] = "0" * 64


def test_a_first_manifest_that_does_not_stand_seals_to_nothing_and_the_right_one_after_it_does(made):
    """While it is judged nothing is loaded; not clear, it opens nothing and holds nothing."""
    made.watch()
    made.load(late=False)
    entry, tried = sys.modules[made.pk + ".entry"], []

    def versions():
        tried.append(dict(made.record.sealed))
        return {}

    wrong = vm.standing(made.record, made.manifest, versions, made.wanted, made.entries, handover=made.handover, simulated=True)
    assert wrong() == "versions_unknown" and tried == [{}] and made.record.sealed is None
    right = vm.standing(made.record, made.manifest, lambda: made.versions, made.wanted, made.entries, handover=made.handover, simulated=True)
    assert right() is None and dict(made.record.sealed) == {path: digest for path, _, digest in made.manifest}
    assert entry.late().VALUE == 2 and right() is None and right.void() is None


def test_nothing_is_loaded_while_the_first_judgment_is_made(made):
    made.watch()
    entry = made.load(late=False)

    def versions():
        with pytest.raises(vm.Sealed):
            entry.late()
        return made.versions

    asked = vm.standing(made.record, made.manifest, versions, made.wanted, made.entries, handover=made.handover, simulated=True)
    assert asked() is not None and asked.void() == "refused_sealed" and made.pk + ".lazy" not in sys.modules


# ------------------------------------------------------------- found on the way to answering review 8200492309


def standing_of(made, versions, manifest=None):
    return vm.standing(made.record, manifest or made.manifest, versions, made.wanted, made.entries, handover=made.handover, simulated=True)


@pytest.mark.parametrize("how", ["inside", "beside"])
def test_an_asking_during_another_answers_nothing_and_neither_lifts_the_other_s_seal(made, how):
    made.watch()
    made.load(late=False)
    second, said = standing_of(made, lambda: made.versions), []

    def versions():
        if how == "inside":
            said.append(second())
        else:
            other = threading.Thread(target=lambda: said.append(second()))
            other.start()
            other.join()
        return {}

    first = standing_of(made, versions)
    assert first() == "versions_unknown" and said == ["being_judged"] and made.record.sealed is None
    assert second() is None and first() == "versions_unknown" and said == ["being_judged"] * 2
    assert dict(made.record.sealed) == {path: digest for path, _, digest in made.manifest} and second.light() is not None
    assert second() is None and second.light() is None
    with pytest.raises(vm.Sealed):
        importlib.reload(sys.modules[made.pk + ".core"])


def test_the_record_is_never_open_between_the_judgment_and_the_seal(made, monkeypatch):
    made.watch()
    made.load(late=False)
    made.write("more.py", "VALUE = 9\n")
    importlib.invalidate_caches()
    real, seen = vm.judged, []

    def judged(*given, **more):
        found = real(*given, **more)
        with pytest.raises(vm.Sealed):
            importlib.import_module(made.pk + ".more")
        seen.append(found.clear)
        return found

    monkeypatch.setattr(vm, "judged", judged)
    asked = standing_of(made, lambda: made.versions)
    assert asked() == "loaded_changed" and seen == [True] and asked.light() == "loaded_not_judged" and asked.void() == "refused_sealed"


def test_a_listed_name_that_is_a_link_to_another_file_is_refused_as_it_is_judged(made):
    asked = sealed(made)
    lazy = made.root / made.pk / "lazy.py"
    (made.root / "data.txt").write_text(lazy.read_text())
    lazy.unlink()
    lazy.symlink_to(made.root / "data.txt")
    with pytest.raises(vm.Sealed):
        sys.modules[made.pk + ".entry"].late()
    assert asked.void() == "refused_sealed"


@pytest.mark.parametrize("line, loose", [("from training import *", 1), ("from json import *", 0), ("__import__('training', fromlist=['copy_evidence'])", 1),
                                         ("__import__('training', None, None, ['copy_evidence'])", 1), ("__import__('training.copy_evidence')", 0)])
def test_an_import_of_more_than_it_names_is_said(line, loose):
    assert vm.imports_of(line, "training.x", False)[2] == loose


# ------------------------------------------------------------------------------------- CASH-10A


GATED = dict(FILES, **{"gate.py": "WORK = 1\n"})


@pytest.mark.parametrize("holds, why", [
    ("the gate's", None), ("another's", "gate_differs"), ("none", "gate_not_said"), ("two", "gate_not_said"), ("worked out", "gate_not_said"),
    ("given again inside", "gate_not_said"), ("the gate's, and the gate another", "gate_differs"),
])
def test_the_gate_a_worker_becomes_is_the_one_the_operations_go_by(tmp_path, monkeypatch, holds, why):
    gate = GATED["gate.py"]
    mine = hashlib.sha256(gate.encode()).hexdigest()
    line = {"another's": f'GATE = "{"0" * 64}"', "none": "", "two": f'GATE = "{mine}"\nGATE = "{mine}"', "worked out": f'GATE = "{mine}" + ""',
            "given again inside": f'GATE = "{mine}"\n\n\ndef f():\n    global GATE\n    GATE = "x"'}.get(holds, f'GATE = "{mine}"')
    files = dict(GATED, **{"hand.py": "from .core import VALUE\n\nSEEN = VALUE\n" + line + "\n"})
    if holds.endswith("another"):
        files["gate.py"] = "WORK = 2\n"
    made = Made(tmp_path, files)
    made.handover = (*made.handover, made.pk + ".gate")
    monkeypatch.setattr(vm, "GATES", ((made.pk + "/hand.py", "GATE", made.pk + "/gate.py"),))
    try:
        made.watch()
        made.load()
        importlib.import_module(made.pk + ".gate")
        found = made.judged()
        assert found.amiss == (() if why is None else (("needed", made.pk + "/gate.py", why),)) and found.clear is (why is None)
    finally:
        made.close()


def test_the_watcher_s_own_digest_is_fixed_beside_it():
    lab = os.path.dirname(os.path.dirname(os.path.abspath(vm.__file__)))
    with open(vm.__file__, "rb") as file, open(os.path.join(lab, "training", "version_manifest.sha256"), encoding="ascii") as fixed:
        assert fixed.read() == hashlib.sha256(file.read()).hexdigest() + "  training/version_manifest.py\n"


def test_what_is_only_imported_where_it_is_used_is_loaded_before_the_judgment_or_changes_it(tmp_path):
    for first in (False, True):
        (tmp_path / str(first)).mkdir()
        made = Made(tmp_path / str(first))
        try:
            made.watch()
            entry = made.load(late=False)
            if first:
                assert vm.load_all(made.record, (tuple(sorted(made.texts)),)) == 1
            asked = vm.standing(made.record, made.manifest, lambda made=made: made.versions, made.wanted, made.entries, handover=made.handover, simulated=True)
            assert asked() is None and asked.light() is None
            entry.late()
            assert asked.light() == (None if first else "loaded_changed") and asked() is None and asked.void() is None
            with pytest.raises(RuntimeError, match="sealed"):
                vm.load_all(made.record, (tuple(sorted(made.texts)),))
        finally:
            made.close()
