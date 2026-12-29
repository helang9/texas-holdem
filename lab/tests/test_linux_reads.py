"""CASH-09B: the read-only survey and meter, on made-up readings only. Nothing of this machine is read."""

import pytest

from training.host_adapter import OPS, HostAdapter
from training.host_adapter import NotEnabled as AdapterOff
from training.linux_reads import (
    CONDITIONS,
    DEDICATED,
    HERE,
    LIMIT,
    Blocked,
    LinuxReads,
    NotEnabled,
    SystemReads,
    field,
    placed,
)

ROOT = "/sys/fs/cgroup/user.slice/" + DEDICATED
MOUNTS = "24 1 0:22 / /sys rw - sysfs sysfs rw\n31 24 0:27 / /sys/fs/cgroup rw,nosuid - cgroup2 cgroup2 rw,nsdelegate\n"


class Made:
    """A machine that is as it should be, made up; `files` and the rest are changed by each test."""

    def __init__(self):
        self.asked = []
        self.files = {
            "/proc/self/mountinfo": MOUNTS,
            "/proc/self/cgroup": "0::/user.slice/session-1.scope\n",
            ROOT: None,
            ROOT + "/cgroup.controllers": "cpu memory pids\n",
            ROOT + "/cgroup.subtree_control": "cpu\n",
            ROOT + "/cgroup.procs": "",
            ROOT + "/cgroup.events": "populated 0\nfrozen 0\n",
            ROOT + "/cgroup.kill": "",
            "/sys/fs/cgroup/user.slice/cgroup.procs": "1\n",
            ROOT + "/cpu.stat": ["usage_usec 500\nuser_usec 300\n", "usage_usec 500\nuser_usec 300\n"],
        }
        self.owners, self.unwritable, self.me = {}, set(), 1000
        self.cores, self.nets, self.names = (3,), ("lo",), ("PATH", "HOME", "LANG")
        self.broken = set()

    def read(self, path):
        self.asked.append(("read", path))
        if path in self.broken:
            raise PermissionError(path)
        if path not in self.files or self.files[path] is None:
            raise FileNotFoundError(path)
        text = self.files[path]
        if type(text) is list:
            return text.pop(0) if len(text) > 1 else text[0]
        return text

    def exists(self, path):
        self.asked.append(("exists", path))
        if path in self.broken:
            raise PermissionError(path)
        return path in self.files

    def owner(self, path):
        self.asked.append(("owner", path))
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.owners.get(path, self.me)

    def writable(self, path):
        self.asked.append(("writable", path))
        return path not in self.unwritable

    def uid(self):
        return self.me

    def affinity(self):
        return self.cores

    def interfaces(self):
        return self.nets

    def environ_names(self):
        self.asked.append(("names",))
        return self.names

    def clock_us(self):
        return 7


def found(made, root=ROOT):
    return {name: (state, code) for name, state, code in LinuxReads(made, enabled=True).survey(root).items}


def test_off_by_default_it_asks_nothing_and_says_nothing():
    made = Made()
    for reads in (LinuxReads(made), LinuxReads(made, enabled=1), LinuxReads(None, enabled=True)):
        for call in (lambda r=reads: r.survey(ROOT), lambda r=reads: r.meter(ROOT), lambda r=reads: r.read_file(ROOT + "/cpu.stat"),
                     lambda r=reads: r.exists(ROOT), reads.affinity, reads.environ, reads.network, reads.clock_us):
            with pytest.raises(NotEnabled):
                call()
    assert made.asked == []


def test_only_the_six_readings_are_here_so_an_adapter_on_it_is_off():
    """Thirteen of the nineteen operations write, start, signal or wait: none of them is in this module, and an
    adapter made on it - enabled or not - does nothing."""
    reads = LinuxReads(Made(), enabled=True)
    assert [name for name in OPS if callable(getattr(reads, name, None))] == list(HERE)
    assert not any(hasattr(SystemReads, name) for name in ("write", "mkdir", "fork", "kill", "join", "release", "discard", "reap"))
    with pytest.raises(AdapterOff):
        HostAdapter(reads, enabled=True).affinity()


def test_a_machine_that_is_as_it_should_be_is_ready_and_nothing_but_readings_were_asked():
    made = Made()
    survey = LinuxReads(made, enabled=True).survey(ROOT)
    assert survey.ready and survey.blocking == () and [item[0] for item in survey.items] == list(CONDITIONS)
    assert {asked[0] for asked in made.asked} <= {"read", "exists", "owner", "writable", "names"}


def one(change, condition, state, code):
    made = Made()
    change(made)
    survey = LinuxReads(made, enabled=True).survey(ROOT)
    all_found = {name: (said, why) for name, said, why in survey.items}
    assert all_found[condition] == (state, code), all_found
    assert survey.ready is False and (condition, state, code) in survey.blocking
    return all_found


def put(path, text):
    return lambda made: made.files.__setitem__(path, text)


def drop(path):
    return lambda made: made.files.pop(path)


def breaks(path):
    return lambda made: made.broken.add(path)


@pytest.mark.parametrize("change, condition, state, code", [
    (put("/proc/self/mountinfo", "31 24 0:27 / /sys/fs/cgroup rw - tmpfs tmpfs rw\n"), "cgroup_v2", "no", "not_cgroup_v2"),
    (put("/proc/self/mountinfo", MOUNTS + "40 31 0:30 / /sys/fs/cgroup/user.slice rw - cgroup cgroup rw,cpu\n"), "cgroup_v2", "no", "not_cgroup_v2"),
    (breaks("/proc/self/mountinfo"), "cgroup_v2", "unknown", "mounts_unreadable"),
    (drop(ROOT), "dedicated_group", "no", "no_dedicated_group"),
    (drop(ROOT + "/cgroup.controllers"), "dedicated_group", "no", "no_dedicated_group"),
    (breaks(ROOT), "dedicated_group", "unknown", "group_unreadable"),
    (put("/proc/self/cgroup", "0::/user.slice/" + DEDICATED + "\n"), "apart", "no", "supervisor_inside"),
    (put("/proc/self/cgroup", "0::/user.slice/" + DEDICATED + "/run-1\n"), "apart", "no", "supervisor_inside"),
    (put("/proc/self/cgroup", "1:cpu:/x\n"), "apart", "unknown", "own_group_unreadable"),
    (breaks("/proc/self/cgroup"), "apart", "unknown", "own_group_unreadable"),
    (lambda made: made.owners.__setitem__(ROOT + "/cgroup.procs", 0), "delegated", "no", "not_delegated"),
    (lambda made: made.owners.__setitem__(ROOT + "/cgroup.subtree_control", 0), "delegated", "no", "not_delegated"),
    (lambda made: made.owners.__setitem__(ROOT, 0), "delegated", "no", "not_delegated"),
    (lambda made: made.unwritable.add(ROOT + "/cgroup.subtree_control"), "delegated", "no", "not_delegated"),
    (lambda made: setattr(made, "me", "1000"), "delegated", "unknown", "owner_unreadable"),
    (put(ROOT + "/cgroup.controllers", "memory pids\n"), "cpu_handed_down", "no", "no_cpu_controller"),
    (put(ROOT + "/cgroup.controllers", "cpuset memory\n"), "cpu_handed_down", "no", "no_cpu_controller"),
    (put(ROOT + "/cgroup.subtree_control", "memory\n"), "cpu_handed_down", "no", "cpu_not_handed_down"),
    (put(ROOT + "/cgroup.subtree_control", "\n"), "cpu_handed_down", "no", "cpu_not_handed_down"),
    (breaks(ROOT + "/cgroup.subtree_control"), "cpu_handed_down", "unknown", "controllers_unreadable"),
    (drop(ROOT + "/cpu.stat"), "group_usage", "no", "usage_missing"),
    (put(ROOT + "/cpu.stat", "user_usec 3\n"), "group_usage", "no", "usage_missing"),
    (put(ROOT + "/cpu.stat", "usage_usec 5\nusage_usec 5\n"), "group_usage", "no", "usage_missing"),
    (put(ROOT + "/cpu.stat", ["usage_usec 500\n", "usage_usec 499\n"]), "group_usage", "no", "usage_went_back"),
    (put(ROOT + "/cpu.stat", ["usage_usec 500\n", "user_usec 1\n"]), "group_usage", "no", "usage_missing"),
    (breaks(ROOT + "/cpu.stat"), "group_usage", "unknown", "usage_unreadable"),
    (lambda made: made.files.update({ROOT + "/cgroup.procs": "41\n", ROOT + "/cgroup.events": "populated 1\nfrozen 0\n"}), "no_member", "no", "members_present"),
    (put(ROOT + "/cgroup.procs", "41\n"), "no_member", "no", "exit_evidence_conflict"),
    (put(ROOT + "/cgroup.events", "populated 1\nfrozen 0\n"), "no_member", "no", "exit_evidence_conflict"),
    (put(ROOT + "/cgroup.events", "populated 0\npopulated 1\n"), "no_member", "no", "exit_evidence_conflict"),
    (put(ROOT + "/cgroup.events", "frozen 0\n"), "no_member", "no", "exit_evidence_missing"),
    (drop(ROOT + "/cgroup.events"), "no_member", "no", "exit_evidence_missing"),
    (breaks(ROOT + "/cgroup.procs"), "no_member", "unknown", "members_unreadable"),
    (drop(ROOT + "/cgroup.kill"), "group_kill", "no", "no_group_kill"),
    (lambda made: setattr(made, "cores", (0, 1)), "one_core", "no", "not_one_core"),
    (lambda made: setattr(made, "cores", ()), "one_core", "no", "not_one_core"),
    (lambda made: setattr(made, "cores", [3]), "one_core", "unknown", "affinity_unreadable"),
    (lambda made: setattr(made, "cores", (True,)), "one_core", "unknown", "affinity_unreadable"),
    (lambda made: setattr(made, "nets", ("eth0", "lo")), "no_network", "no", "network"),
    (lambda made: setattr(made, "nets", ("eth0",)), "no_network", "no", "network"),
    (lambda made: setattr(made, "nets", ()), "no_network", "unknown", "network_unreadable"),
    (lambda made: setattr(made, "nets", None), "no_network", "unknown", "network_unreadable"),
    (lambda made: setattr(made, "names", ("PATH", "GH_TOKEN")), "no_credentials", "no", "credential_names"),
    (lambda made: setattr(made, "names", ("PATH", "https_proxy")), "no_credentials", "no", "credential_names"),
    (lambda made: setattr(made, "names", None), "no_credentials", "unknown", "environment_unreadable"),
])
def test_one_thing_amiss_blocks_under_its_own_code(change, condition, state, code):
    """Each of these is the machine as it should be with one thing otherwise: the condition it belongs to says
    so under a fixed code, the survey is not ready, and what could not be read is unknown rather than fine."""
    all_found = one(change, condition, state, code)
    apart_from = {name: said for name, said in all_found.items() if said[0] != "yes"}
    assert condition in apart_from and len(apart_from) <= 3, apart_from


def test_a_controller_that_is_there_and_not_handed_down_blocks_alone():
    all_found = one(put(ROOT + "/cgroup.subtree_control", "memory pids\n"), "cpu_handed_down", "no", "cpu_not_handed_down")
    assert [name for name, said in all_found.items() if said[0] != "yes"] == ["cpu_handed_down"]


@pytest.mark.parametrize("root", ["/sys/fs/cgroup/user.slice/other", "/sys/fs/cgroup", "/sys/fs/cgroup/" + DEDICATED + "x"])
def test_a_group_that_does_not_bear_the_project_s_name_is_no_group_of_its(root):
    made = Made()
    for name in list(made.files):
        if name.startswith(ROOT):
            made.files[root + name[len(ROOT):]] = made.files[name]
    assert found(made, root)["dedicated_group"] == ("no", "no_dedicated_group")


@pytest.mark.parametrize("root", [None, "", "sys/fs/cgroup/" + DEDICATED, ROOT + "/", ROOT + "/../x", "/sys/fs/cgroup/a b/" + DEDICATED, 5])
def test_a_root_that_is_no_plain_path_is_refused_before_anything_is_read(root):
    made = Made()
    survey = LinuxReads(made, enabled=True).survey(root)
    assert survey.ready is False and all(item[1:] == ("no", "bad_root") for item in survey.items) and made.asked == []


def test_nothing_of_the_environment_but_its_names_is_asked_and_none_is_given_out():
    made = Made()
    made.names = ("PATH", "MY_SECRET_THING", "AWS_ACCESS_KEY_ID")
    survey = LinuxReads(made, enabled=True).survey(ROOT)
    assert {item[0]: item[1:] for item in survey.items}["no_credentials"] == ("no", "credential_names")
    assert "SECRET" not in repr(survey) and "AWS" not in repr(survey)
    assert not hasattr(SystemReads, "environ") and not hasattr(Made, "environ")


# ------------------------------------------------------------- the meter


def test_the_meter_reads_what_the_group_used_and_whether_it_is_gone():
    made = Made()
    made.files[ROOT + "/cpu.stat"] = ["usage_usec 500\n", "usage_usec 500\n", "usage_usec 730\n"]
    meter = LinuxReads(made, enabled=True).meter(ROOT)
    assert [meter.usage_us(), meter.usage_us(), meter.usage_us()] == [500, 500, 730] and meter.gone() is True
    made.files.update({ROOT + "/cgroup.procs": "41\n42\n", ROOT + "/cgroup.events": "populated 1\n"})
    assert meter.gone() is False


def test_a_usage_that_went_back_blocks_and_the_meter_gives_none_after_it():
    made = Made()
    made.files[ROOT + "/cpu.stat"] = ["usage_usec 500\n", "usage_usec 499\n", "usage_usec 900\n"]
    meter = LinuxReads(made, enabled=True).meter(ROOT)
    assert meter.usage_us() == 500
    for _ in range(2):
        with pytest.raises(Blocked) as blocked:
            meter.usage_us()
        assert blocked.value.code == "usage_went_back"


@pytest.mark.parametrize("change", [drop(ROOT + "/cpu.stat"), breaks(ROOT + "/cpu.stat"), put(ROOT + "/cpu.stat", "user_usec 1\n"),
                                    put(ROOT + "/cpu.stat", "usage_usec 1\nusage_usec 2\n"), put(ROOT + "/cpu.stat", "usage_usec -1\n"),
                                    put(ROOT + "/cpu.stat", 500)])
def test_a_usage_that_is_missing_blocks(change):
    made = Made()
    change(made)
    with pytest.raises(Blocked) as blocked:
        LinuxReads(made, enabled=True).meter(ROOT).usage_us()
    assert blocked.value.code == "usage_missing"


@pytest.mark.parametrize("change, code", [
    (put(ROOT + "/cgroup.procs", "41\n"), "exit_evidence_conflict"),
    (put(ROOT + "/cgroup.events", "populated 1\n"), "exit_evidence_conflict"),
    (put(ROOT + "/cgroup.events", "populated 0\npopulated 1\n"), "exit_evidence_conflict"),
    (put(ROOT + "/cgroup.events", "frozen 0\n"), "exit_evidence_missing"),
    (drop(ROOT + "/cgroup.procs"), "exit_evidence_missing"),
    (breaks(ROOT + "/cgroup.events"), "exit_evidence_missing"),
])
def test_two_exit_evidences_that_disagree_or_one_that_is_missing_block(change, code):
    made = Made()
    change(made)
    with pytest.raises(Blocked) as blocked:
        LinuxReads(made, enabled=True).meter(ROOT).gone()
    assert blocked.value.code == code


def test_the_real_readings_read_files_and_change_none(tmp_path):
    """`SystemReads` on files of the test's own: reads, sees and stats - and the folder is as it was. Its readings
    of the machine itself (affinity, interfaces, environment) are not called here or anywhere."""
    file = tmp_path / "cpu.stat"
    file.write_text("usage_usec 12\n", encoding="ascii")
    before = sorted((path.name, path.stat().st_mtime_ns, path.read_bytes()) for path in tmp_path.iterdir())
    reads = SystemReads()
    assert reads.read(str(file)) == "usage_usec 12\n" and reads.exists(str(file)) is True and reads.exists(str(tmp_path / "none")) is False
    assert reads.owner(str(file)) == reads.uid() and reads.writable(str(file)) is True
    assert sorted((path.name, path.stat().st_mtime_ns, path.read_bytes()) for path in tmp_path.iterdir()) == before


# ------------------------------------------------------------- review 8197417560

ABOVE = "/sys/fs/cgroup/user.slice/cgroup.procs"


def moved(made):
    """This process is in another group the last time it is asked."""
    made.files["/proc/self/cgroup"] = ["0::/user.slice/session-1.scope\n", "0::/user.slice/session-2.scope\n"]


def writable_breaks(made):
    own = made.writable

    def writable(path):
        if path == ABOVE:
            raise PermissionError(path)
        return own(path)

    made.writable = writable


@pytest.mark.parametrize("change, state, code", [
    (lambda made: None, "yes", None),
    (lambda made: made.unwritable.add(ABOVE), "no", "not_delegated"),
    (writable_breaks, "unknown", "owner_unreadable"),
    (moved, "unknown", "source_changed"),
    (put("/proc/self/cgroup", "0::/\n"), "yes", None),  # at the top: the nearest group above both is the mount itself
])
def test_moving_a_worker_in_needs_the_nearest_group_above_both_to_be_writable(change, state, code):
    """The worker is made where this process is and moved under the root: `cgroup.procs` of the nearest group
    above both is asked - read only - besides the root's own three."""
    made = Made()
    made.files["/sys/fs/cgroup/cgroup.procs"] = ""
    change(made)
    survey = LinuxReads(made, enabled=True).survey(ROOT)
    assert {name: (said, why) for name, said, why in survey.items}["delegated"] == (state, code) and survey.ready is (state == "yes")
    assert not any(asked[0] not in ("read", "exists", "owner", "writable", "names") for asked in made.asked)
    if state == "no":
        assert ("writable", ABOVE) in made.asked


@pytest.mark.parametrize("events, state, code", [
    ("populated 0\nfrozen 0\n", "yes", None),
    ("frozen 0\npopulated 0\n", "yes", None),
    ("populated 0\nfrozen 1\n", "no", "frozen"),
    ("populated 0\n", "unknown", "frozen_unreadable"),
    ("populated 0\nfrozen 0\nfrozen 0\n", "unknown", "frozen_unreadable"),
    ("populated 0\nfrozen 2\n", "unknown", "frozen_unreadable"),
    ("populated 0\nfrozen\n", "unknown", "frozen_unreadable"),
])
def test_a_frozen_group_has_nobody_in_it_and_cannot_be_run_in(events, state, code):
    made = Made()
    made.files[ROOT + "/cgroup.events"] = events
    found_all = found(made)
    assert found_all["not_frozen"] == (state, code) and found_all["no_member"] == ("yes", None)
    assert LinuxReads(made, enabled=True).survey(ROOT).ready is (state == "yes")


BAD_USAGE = ["usage_usec 500\nusage_usec -1\n", "usage_usec -1\nusage_usec 500\n", "usage_usec 500\nusage_usec 500\n", "usage_usec 500\nusage_usec\n",
             "usage_usec 500 \n", "usage_usec  500\n", "usage_usec 0500\n", "usage_usec 5e2\n", "usage_usec\t500\n", "usage_usec 500\nusage_usec x\n",
             "usage_usec 9223372036854775808\n", "usage_usec +5\n", "usage_usec \u0665\n"]
GOOD_USAGE = [("usage_usec 500\n", 500), ("user_usec 1\nusage_usec 500\nsystem_usec 2\n", 500), ("usage_usec 0\n", 0),
              ("nr_usage_usec 7\nusage_usec 500\nusage_usec_more 9\n", 500), ("usage_usec 9223372036854775807\n", 2**63 - 1)]


@pytest.mark.parametrize("text", BAD_USAGE)
def test_a_usage_said_twice_or_not_whole_is_no_usage_whichever_line_comes_first(text):
    made = Made()
    made.files[ROOT + "/cpu.stat"] = text
    assert found(made)["group_usage"] == ("no", "usage_missing")
    with pytest.raises(Blocked) as blocked:
        LinuxReads(made, enabled=True).meter(ROOT).usage_us()
    assert blocked.value.code == "usage_missing"


@pytest.mark.parametrize("text, used", GOOD_USAGE)
def test_a_usage_said_once_among_lines_of_other_names_is_read(text, used):
    made = Made()
    made.files[ROOT + "/cpu.stat"] = text
    assert found(made)["group_usage"] == ("yes", None) and LinuxReads(made, enabled=True).meter(ROOT).usage_us() == used


BAD_EVENTS = [("populated 0\npopulated 2\nfrozen 0\n", "exit_evidence_conflict"), ("populated 2\npopulated 0\nfrozen 0\n", "exit_evidence_conflict"),
              ("populated 0\npopulated 0\nfrozen 0\n", "exit_evidence_conflict"), ("populated 2\nfrozen 0\n", "exit_evidence_conflict"),
              ("populated\nfrozen 0\n", "exit_evidence_conflict"), ("populated 0 \nfrozen 0\n", "exit_evidence_conflict"),
              ("populated 00\nfrozen 0\n", "exit_evidence_conflict"), ("frozen 0\n", "exit_evidence_missing")]


@pytest.mark.parametrize("events, code", BAD_EVENTS)
def test_an_exit_said_twice_or_not_whole_is_no_exit(events, code):
    made = Made()
    made.files[ROOT + "/cgroup.events"] = events
    assert found(made)["no_member"] == ("no", code)
    with pytest.raises(Blocked) as blocked:
        LinuxReads(made, enabled=True).meter(ROOT).gone()
    assert blocked.value.code == code


@pytest.mark.parametrize("procs", ["41 42\n", "x\n", "\n\n", " \n", "41\n\n"])
def test_a_list_of_members_that_is_no_list_of_numbers_is_a_conflict(procs):
    made = Made()
    made.files.update({ROOT + "/cgroup.procs": procs, ROOT + "/cgroup.events": "populated 1\nfrozen 0\n"})
    with pytest.raises(Blocked) as blocked:
        LinuxReads(made, enabled=True).meter(ROOT).gone()
    assert blocked.value.code == "exit_evidence_conflict"


def test_the_one_field_is_read_strictly():
    assert field("a 1\nb 2\n", "b", 9) == 2 and field("a 1\n", "b", 9) is None and field("b 2\nb 2\n", "b", 9) is False
    assert field("b 10\n", "b", 9) is False and field("bb 2\n", "b", 9) is None and field(None, "b", 9) is False and field("b 2", "b", 9) == 2


SUB = "31 24 0:27 /slice/abc /sys/fs/cgroup rw,nosuid - cgroup2 cgroup2 rw\n"


@pytest.mark.parametrize("mounts, own, state, code", [
    (MOUNTS, "0::/user.slice/session-1.scope\n", "yes", None),
    (MOUNTS, "0::/user.slice/" + DEDICATED + "/run-1\n", "no", "supervisor_inside"),
    (SUB, "0::/slice/abc/user.slice/session-1.scope\n", "yes", None),
    (SUB, "0::/slice/abc/user.slice/" + DEDICATED + "/run-1\n", "no", "supervisor_inside"),
    (SUB, "0::/slice/abc/user.slice/" + DEDICATED + "\n", "no", "supervisor_inside"),
    (SUB, "0::/user.slice/" + DEDICATED + "/run-1\n", "unknown", "own_group_unreadable"),  # not under what the mount shows
    (SUB, "0::/slice/abcd/user.slice/x\n", "unknown", "own_group_unreadable"),
    (SUB, "0::/slice/abc/../abc/user.slice/x\n", "unknown", "own_group_unreadable"),
])
def test_where_this_process_is_is_worked_out_through_the_root_of_the_mount(mounts, own, state, code):
    made = Made()
    made.files.update({"/proc/self/mountinfo": mounts, "/proc/self/cgroup": own})
    assert found(made)["apart"] == (state, code)


@pytest.mark.parametrize("mounts, state, code", [
    (MOUNTS + "40 31 0:30 / /sys/fs/cgroup rw - cgroup2 cgroup2 rw\n", "unknown", "mounts_ambiguous"),
    (MOUNTS + "40 31 0:30 / /sys/fs/cgroup rw - tmpfs tmpfs rw\n", "unknown", "mounts_ambiguous"),
    (MOUNTS + "40 31 0:30 / /sys/fs/cgroup/user.slice rw - tmpfs tmpfs rw\n", "no", "not_cgroup_v2"),
    (MOUNTS.rstrip("\n"), "unknown", "mounts_unreadable"),
    (MOUNTS + "garbage\n", "unknown", "mounts_unreadable"),
    (MOUNTS + "50 24 0:40 / /mnt/other rw - ext4 /dev/x rw\n", "yes", None),
])
def test_two_mounts_at_the_one_place_or_a_table_cut_short_are_not_judged(mounts, state, code):
    made = Made()
    made.files["/proc/self/mountinfo"] = mounts
    assert found(made)["cgroup_v2"] == (state, code)


def test_a_table_longer_than_a_reading_is_not_taken_for_whole(tmp_path):
    """A tmpfs over the group, on the last line of a table of more than LIMIT characters: read whole it is refused.
    `SystemReads.read` does not hand back the beginning as if it were the file, and a reading of LIMIT characters or
    more is not judged."""
    filler = "50 24 0:40 / /mnt/other rw - ext4 /dev/x rw\n" * (LIMIT // 44 + 2)
    whole = MOUNTS + filler + "40 31 0:30 / /sys/fs/cgroup/user.slice rw - tmpfs tmpfs rw\n"
    file = tmp_path / "mountinfo"
    file.write_text(whole, encoding="ascii")
    with pytest.raises(OverflowError):
        SystemReads().read(str(file))
    for text in (whole[:LIMIT], whole[:LIMIT + 5], whole):
        made = Made()
        made.files["/proc/self/mountinfo"] = text
        assert found(made)["cgroup_v2"][0] != "yes" and LinuxReads(made, enabled=True).survey(ROOT).ready is False
    short = tmp_path / "short"
    short.write_text("x" * LIMIT, encoding="ascii")
    assert len(SystemReads().read(str(short))) == LIMIT


def test_a_group_is_placed_through_the_mount_s_root():
    assert placed("/", "/sys/fs/cgroup", "/a/b") == "/sys/fs/cgroup/a/b" and placed("/a", "/sys/fs/cgroup", "/a/b") == "/sys/fs/cgroup/b"
    assert placed("/a", "/sys/fs/cgroup", "/a") == "/sys/fs/cgroup" and placed("/a", "/m", "/ab") is None and placed("/a/b", "/m", "/a") is None


# ------------------------------------------------------------- review 8197950186

EVENTS = ROOT + "/cgroup.events"


@pytest.mark.parametrize("events, member, frozen, ready", [
    ("populated 0\nfrozen 0\n", ("yes", None), ("yes", None), True),
    ("frozen 0\npopulated 0\n", ("yes", None), ("yes", None), True),
    (["populated 0\nfrozen 0\n"] * 4, ("yes", None), ("yes", None), True),
    (["populated 0\nfrozen 1\n", "populated 1\nfrozen 0\n"], ("unknown", "changed_while_read"), ("unknown", "changed_while_read"), False),
    (["populated 0\n", "frozen 0\n"], ("unknown", "changed_while_read"), ("unknown", "changed_while_read"), False),
    (["populated 0\nfrozen 0\n", "populated 1\nfrozen 0\n"], ("unknown", "changed_while_read"), ("unknown", "changed_while_read"), False),
    (["populated 0\nfrozen 0\n", "frozen 0\npopulated 0\n"], ("unknown", "changed_while_read"), ("unknown", "changed_while_read"), False),
    ("populated 0\nfrozen 1\n", ("yes", None), ("no", "frozen"), False),
    ("populated 1\nfrozen 0\n", ("no", "exit_evidence_conflict"), ("yes", None), False),
])
def test_a_group_s_state_is_one_whole_reading_and_not_two_put_together(events, member, frozen, ready):
    made = Made()
    made.files[EVENTS] = events
    survey = LinuxReads(made, enabled=True).survey(ROOT)
    said = {name: (state, code) for name, state, code in survey.items}
    assert (said["no_member"], said["not_frozen"], survey.ready) == (member, frozen, ready)


def test_a_member_that_appears_while_it_is_asked_is_seen():
    made = Made()
    made.files[ROOT + "/cgroup.procs"] = ["", "41\n"]
    survey = LinuxReads(made, enabled=True).survey(ROOT)
    assert {name: (state, code) for name, state, code in survey.items}["no_member"] == ("unknown", "changed_while_read") and survey.ready is False


OUT, OTHER, IN = "0::/user.slice/session-1.scope\n", "0::/user.slice/session-2.scope\n", "0::/user.slice/" + DEDICATED + "/new-group\n"


@pytest.mark.parametrize("own, apart, delegated, ready", [
    (OUT, ("yes", None), ("yes", None), True),
    ([OUT, OUT, OUT, OUT], ("yes", None), ("yes", None), True),
    ([OUT, IN], ("unknown", "source_changed"), ("unknown", "source_changed"), False),
    ([OUT, OTHER], ("unknown", "source_changed"), ("unknown", "source_changed"), False),
    ([OUT, OUT.rstrip("\n")], ("unknown", "source_changed"), ("unknown", "source_changed"), False),
    (IN, ("no", "supervisor_inside"), ("yes", None), False),
    ([IN, OUT], ("unknown", "source_changed"), ("unknown", "source_changed"), False),
])
def test_where_this_process_is_and_what_it_may_write_are_judged_from_one_reading_that_must_still_hold(own, apart, delegated, ready):
    """Moved right after the first reading - into the project's group or to another outside it - or only by the
    last: it is not where it was found, and nothing said of its place or its rights stands."""
    made = Made()
    made.files["/proc/self/cgroup"] = own
    survey = LinuxReads(made, enabled=True).survey(ROOT)
    said = {name: (state, code) for name, state, code in survey.items}
    assert (said["apart"], said["delegated"], survey.ready) == (apart, delegated, ready)
    assert [asked for asked in made.asked if asked == ("read", "/proc/self/cgroup")] == [("read", "/proc/self/cgroup")] * 2


def test_a_last_reading_that_breaks_is_a_change():
    made = Made()
    own = made.read

    def read(path):
        if path == EVENTS and ("read", EVENTS) in made.asked:
            raise PermissionError(path)
        return own(path)

    made.read = read
    survey = LinuxReads(made, enabled=True).survey(ROOT)
    assert {name: state for name, state, _ in survey.items}["not_frozen"] == "unknown" and survey.ready is False


# ------------------------------------------------------------- review 8198421806


@pytest.mark.parametrize("name, text, asks, code", [
    ("cpu.stat", "usage_usec 3\n", "usage_us", "usage_missing"), ("cgroup.events", "populated 0\nfrozen 0\n", "gone", "exit_evidence_missing"),
    ("cgroup.procs", "", "gone", "exit_evidence_missing"),
])
def test_a_reading_handed_in_longer_than_the_limit_is_no_count_and_no_exit_for_the_meter_either(name, text, asks, code):
    """At the limit it is read; one more and the survey does not know - and the meter gives no usage and no exit."""
    pad = "x" if text else "\n"
    made = Made()
    made.files[ROOT + "/" + name] = text + pad * (LIMIT - len(text))
    if text:
        assert getattr(LinuxReads(made, enabled=True).meter(ROOT), asks)() in (3, True)
    made.files[ROOT + "/" + name] = text + pad * (LIMIT + 1 - len(text))
    with pytest.raises(Blocked) as blocked:
        getattr(LinuxReads(made, enabled=True).meter(ROOT), asks)()
    assert blocked.value.code == code and LinuxReads(made, enabled=True).survey(ROOT).ready is False
