"""CASH-10A: what one process loads of the joint version, noted from before the first of it is there.

To be run by itself, in a process that has loaded nothing of the project's yet:

    python -B -m pytest -q -p no:cacheprovider tests/test_fresh_load.py

Among other tests the project's modules are there already, and what they were read from is proven by nothing: skipped,
and says so. So it is on a branch alone, without the files of #81, #51, #20 and #4. No process is started from here.
The machine is the made-up one of test_joint_linux_store, the judgment is simulated and says nothing of the project.
"""

import copy
import hashlib
import importlib
import importlib.metadata
import importlib.util
import os
import platform
import sqlite3
import sys
from dataclasses import replace

import pytest

LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDED = ("training/linux_ops.py", "training/linux_reads.py", "training/worker_gate.py")
WATCHER = "training/version_manifest.py"


def _name(path):
    return path[:-3].replace("/", ".")


@pytest.fixture(scope="module")
def fresh():
    """(the watching module, the record). The watcher is loaded by its path, under a name outside the packages."""
    spec = importlib.util.spec_from_file_location("the_watcher", os.path.join(LAB, *WATCHER.split("/")))
    vm = importlib.util.module_from_spec(spec)
    sys.modules["the_watcher"] = vm
    spec.loader.exec_module(vm)
    if any(name.partition(".")[0] in vm.PACKAGES for name in list(sys.modules)):
        pytest.skip("something of the project's was loaded before: to be run by itself")
    if not all(os.path.exists(os.path.join(LAB, *path.split("/"))) for path, _, _ in vm.MANIFEST):
        pytest.skip("this branch alone is not the joint copy")
    record = vm.watch(LAB)
    for name in (*(name for one in vm.ENTRIES for name in one), *vm.HANDOVER):
        importlib.import_module(name)
    yield vm, record
    vm.unwatch(record)


def versions():
    return {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version, "pokerkit": importlib.metadata.version("pokerkit")}


def apart():
    """The watcher's own digest, fixed beside it and not in it."""
    with open(os.path.join(LAB, "training", "version_manifest.sha256"), encoding="ascii") as file:
        digest, path = file.read().split()
    assert path == WATCHER
    return ((path, digest),)


def judged(vm, record, manifest=None, have=None, wanted=None):
    return vm.judged(record, vm.MANIFEST if manifest is None else manifest, sys.modules, versions() if have is None else have,
                     vm.VERSIONS if wanted is None else wanted, vm.ENTRIES, apart=apart(), simulated=True)


def test_all_that_both_entries_and_the_handover_load_is_the_manifest_s(fresh):
    vm, record = fresh
    found = judged(vm, record)
    assert (found.clear, found.checked, found.proven, found.project, found.amiss) == (True, True, True, False, ())
    paths = {path for _, path, _ in found.loaded}
    assert set(ADDED) <= paths and {_name(path) for path in ADDED} <= set(vm.HANDOVER)
    assert len(found.loaded) == len(record.history) and paths <= {path for one in vm.NEEDED for path in one}
    assert "training/version_manifest.py" not in paths and record.before == ()


@pytest.mark.parametrize("path", ADDED)
def test_one_that_is_not_listed_or_not_as_listed_is_said(fresh, path):
    vm, record = fresh
    found = judged(vm, record, tuple(one for one in vm.MANIFEST if one[0] != path))
    assert not found.clear and {("loaded", _name(path), "not_listed"), ("needed", path, "not_listed")} <= set(found.amiss)
    with open(os.path.join(LAB, *path.split("/")), "rb") as file:
        data = bytearray(file.read())
    data[-2] ^= 1  # one byte
    other = tuple((one, commit, hashlib.sha256(data).hexdigest() if one == path else digest) for one, commit, digest in vm.MANIFEST)
    found = judged(vm, record, other)
    assert not found.clear and {("loaded", _name(path), "bytes_differ"), ("needed", path, "bytes_differ")} <= set(found.amiss)
    assert (("needed", path, "gate_differs") in found.amiss) is (path == "training/worker_gate.py")


@pytest.mark.parametrize("path", ADDED)
def test_one_read_from_another_place_is_said(fresh, path):
    vm, record = fresh
    moved = copy.copy(record)  # (the record as it is, but for where this one was read from: the same bytes)
    moved.history = [(name, "/elsewhere/" + path if name == _name(path) else place, digest) for name, place, digest in record.history]
    found = judged(vm, moved)
    assert found.amiss == (("loaded", _name(path), "outside_copy"),)


@pytest.mark.parametrize("name", ["python", "sqlite", "pokerkit"])
def test_another_version_of_what_is_outside_or_none_is_said(fresh, name):
    vm, record = fresh
    have = versions()
    assert judged(vm, record, have={**have, name: have[name] + ".1"}).amiss == (("versions", name, "differs"),)
    assert judged(vm, record, have={one: text for one, text in have.items() if one != name}).amiss == (("versions", name, "unknown"),)


def test_the_entry_goes_by_that_judgment_and_lets_nobody_go_on_another(fresh, tmp_path, monkeypatch):
    """Each fault first: nothing registered, no group, no permit. Then the version as it is, everything the entries need
    loaded before it is judged: the two hands, 26 lines."""
    vm, record = fresh
    from tests import test_joint_linux_store as joint
    from tests import test_table_handover_store as table_handover

    monkeypatch.setattr(table_handover, "GROUP_ROOT", joint.ROOT)
    assert vm.load_all(record) > 0 and {path for one in vm.NEEDED for path in one} <= {path for _, path, _ in judged(vm, record).loaded}
    have = versions()
    faults = [(tuple(one for one in vm.MANIFEST if one[0] != path), have) for path in ADDED]
    faults += [(tuple((one, commit, "0" * 64 if one == path else digest) for one, commit, digest in vm.MANIFEST), have) for path in ADDED]
    faults += [(vm.MANIFEST, {**have, "sqlite": "3.0.0"})]
    for number, (manifest, said) in enumerate([*faults, (vm.MANIFEST, have)]):
        place = tmp_path / str(number)
        place.mkdir()
        host = joint.OnLinux(cost=joint.S // 4, piece=4096)
        asked = vm.standing(record, manifest, lambda said=said: said, vm.VERSIONS, vm.ENTRIES, apart=apart(), simulated=True)
        found, trials, files, _path, _ = joint.timed(place, "WAL", 2, host=host, evidence=replace(joint.source(place, joint.TIMED_AT), loaded=asked))
        if number < len(faults):
            assert found.valid is False and "loaded:" in found.reason, found.reason
            assert trials == [] and host.sim.log == [] and joint.written(files) == [(0, 0)] * 2
        else:
            assert (found.valid, found.reason) == (True, None) and joint.written(files) == [(2, 26)] * 2
            with pytest.raises(RuntimeError, match="sealed"):
                vm.load_all(record)
