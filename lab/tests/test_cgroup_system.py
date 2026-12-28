"""CASH-01 step 4: the control-group system on a made-up host. No file of the machine is read and no process is started."""

import pytest

from training.cgroup_system import CgroupSystem, NotStarted
from training.group_supervisor import REQUIRED, GroupSupervisor
from training.trial_guard import Allowance, Budget, Outcome, Roles, TrialBook, run_trial

ROOT, S = "/sys/fs/cgroup/trial", 1_000_000
ROLES = Roles((1, 2, 3), (101, 102), ("station-a",), ("station-b",))


class Channel:
    def __init__(self, host, path, script):
        self.host, self.path, self.script, self.answers = host, path, list(script), []

    def poll(self, timeout_us):
        if not self.script:
            self.host.now += timeout_us
            return ("idle",)
        act = self.script.pop(0)
        if act[0] == "spend":
            self.host.now += act[1]
            self.host.used[self.path] += act[1]
            return ("idle",)
        if act[0] == "return":
            self.host.members[self.path] = act[2] if len(act) > 2 else 0  # what it leaves running
            return ("done", "returned", act[1])
        return act

    def answer(self, yes):
        self.answers.append(yes)


class Host:
    """Control-group files as a dict, a clock, and workers that follow a script. Every call is kept."""

    def __init__(self, *scripts, cores=(0,), names=("PATH", "HOME", "LANG"), online=False, stubborn=False):
        self.files = {ROOT + "/cgroup.subtree_control": "cpu memory\n", ROOT + "/cgroup.procs": "", ROOT + "/cpu.stat":
                      "usage_usec 0\nuser_usec 0\n", ROOT + "/cgroup.kill": "", ROOT + "/cgroup.events": "populated 0\n"}
        self.scripts, self.cores, self.names, self.online, self.stubborn = list(scripts), cores, names, online, stubborn
        self.now, self.used, self.members, self.calls, self.channels, self.fail = 5 * S, {}, {}, [], [], None

    def read(self, path):
        self.calls.append(("read", path))
        folder, _, name = path.rpartition("/")
        if folder in self.used:
            if name == "cpu.stat":
                return f"usage_usec {self.used[folder]}\nuser_usec 1\nsystem_usec 1\n"
            if name == "cgroup.events":
                return f"populated {1 if self.members[folder] else 0}\nfrozen 0\n"
            if name == "cgroup.procs":
                return "".join(f"{100 + n}\n" for n in range(self.members[folder]))
        return self.files[path]

    def write(self, path, text):
        self.calls.append(("write", path, text))
        folder, _, name = path.rpartition("/")
        assert name == "cgroup.kill" and text == "1" and folder in self.used
        if not self.stubborn:
            self.members[folder] = 0

    def exists(self, path):
        return path in self.files or path in self.used

    def mkdir(self, path):
        self.calls.append(("mkdir", path))
        assert path not in self.used
        self.used[path], self.members[path] = 0, 0

    def start(self, path, step, args):
        self.calls.append(("start", path))
        if self.fail:
            self.members[path] = 1
            raise self.fail
        self.members[path] = 1
        self.channels.append(Channel(self, path, self.scripts.pop(0) if self.scripts else [("done", "returned", 0)]))
        return self.channels[-1]

    def waited(self, path):
        """CASH-04C: what of the group's time is in the children's count of the meter the test reads. `shown` is set
        by a test whose meter counts the groups that are gone; a meter of numbers written out shows none of it."""
        return self.used[path] if getattr(self, "shown", False) and not self.members[path] else 0

    def affinity(self):
        return self.cores

    def environ(self):
        return self.names

    def network(self):
        return self.online

    def clock_us(self):
        return self.now

    def started(self):
        return [call for call in self.calls if call[0] in ("start", "mkdir", "write")]


def system(host, **more):
    return CgroupSystem(host, **{"root": ROOT, "run_id": "run-1", "enabled": True, **more})


def test_it_is_off_unless_switched_on_and_then_lacks_nothing_on_a_host_that_has_it_all():
    host = Host()
    assert CgroupSystem(host, ROOT, "run-1").missing() == REQUIRED  # off by default
    for flag in (False, None, 1, "yes"):
        assert system(host, enabled=flag).missing() == REQUIRED
    assert system(host).missing() == () and host.started() == []
    assert system(None).missing() == REQUIRED and system(host, root="trial").missing() == REQUIRED
    for run_id in ("", "../x", "a/b", "A", None, "x" * 65):
        assert system(host, run_id=run_id).missing() == REQUIRED


@pytest.mark.parametrize("change, lacking", [
    (lambda h: h.files.update({ROOT + "/cgroup.subtree_control": "memory\n"}), "process_groups"),
    (lambda h: h.files.update({ROOT + "/cgroup.procs": "4242\n"}), "process_groups"),  # someone else's process is in it
    (lambda h: h.files.pop(ROOT + "/cgroup.subtree_control"), "process_groups"),
    (lambda h: h.files.update({ROOT + "/cpu.stat": "user_usec 3\n"}), "group_cpu"),
    (lambda h: h.files.update({ROOT + "/cpu.stat": "usage_usec 1\nusage_usec 2\n"}), "group_cpu"),
    (lambda h: h.files.update({ROOT + "/cpu.stat": "usage_usec -1\n"}), "group_cpu"),
    (lambda h: h.files.pop(ROOT + "/cgroup.kill"), "confirmed_kill"),
    (lambda h: h.files.pop(ROOT + "/cgroup.events"), "confirmed_kill"),
    (lambda h: setattr(h, "cores", (0, 1)), "one_core"), (lambda h: setattr(h, "cores", ()), "one_core"),
    (lambda h: setattr(h, "cores", [0]), "one_core"), (lambda h: setattr(h, "online", True), "no_network"),
    (lambda h: setattr(h, "online", None), "no_network"),
    (lambda h: setattr(h, "names", ("PATH", "GH_TOKEN")), "no_credentials"),
    (lambda h: setattr(h, "names", ("PATH", "HTTPS_PROXY")), "no_credentials"),
    (lambda h: setattr(h, "names", ("PATH", "openai_api_key")), "no_credentials"),
    (lambda h: setattr(h, "names", ("AWS_REGION",)), "no_credentials"), (lambda h: setattr(h, "names", None), "no_credentials"),
], ids=range(18))
def test_lacking_any_one_thing_is_said_and_nothing_is_started(tmp_path, change, lacking):
    host = Host([("ask",), ("return", 0)])
    change(host)
    made = system(host)
    assert made.missing() == (lacking,)
    with pytest.raises(NotStarted):
        made.spawn(None, ())
    watcher = GroupSupervisor(made, "CASH-01 guard test", "0" * 40, "run-1")
    assert watcher.ready() is False and watcher.missing() == (lacking,)
    book = TrialBook(str(tmp_path / "trials.db"))
    found = run_trial(book, "T1", Budget(1800, 1000), ROLES, Allowance(18000, 10000), lambda *a: 0, supervisor=watcher,
                      meter=lambda: (5.0, 2.0), clock=lambda: host.now / S, cores=lambda: 1)
    assert found == Outcome("refused", "supervisor_missing") and book.trials() == [] and host.started() == []
    book.close()


def test_a_group_of_the_trial_s_own_is_made_read_killed_and_confirmed_through_its_own_files():
    host = Host([("ask",), ("spend", 2 * S), ("return", 1)], [("spend", 9000 * S)])
    watcher = GroupSupervisor(system(host), "CASH-01 guard test", "0" * 40, "run-1")
    found = watcher.call(None, (1, (1,), ("a",), lambda: True), 1800 * S, 1800 * S)
    one = ROOT + "/run-1-1"
    assert (found.ended, found.value, found.group_gone, found.cpu_us) == ("returned", 1, True, 2 * S)
    assert host.started() == [("mkdir", one), ("start", one)] and host.channels[0].answers == [True]  # gone already: no kill
    found = watcher.call(None, (1, (1,), ("a",), lambda: True), 1800 * S, 1800 * S)
    two = ROOT + "/run-1-2"
    assert (found.ended, found.group_gone, found.cpu_us) == ("stopped", True, 9000 * S)  # one poll overshot: shown as it is
    assert host.started()[2:] == [("mkdir", two), ("start", two), ("write", two + "/cgroup.kill", "1")]
    assert all(call[1].startswith(ROOT + "/") for call in host.calls)  # nothing outside its own directory
    assert [line["group_gone"] for line in watcher.records] == [True, True]


def test_members_that_outlive_the_kill_or_are_left_behind_are_seen():
    host = Host([("spend", 9000 * S)], stubborn=True)
    watcher = GroupSupervisor(system(host), "t", "v", "run-1")
    assert watcher.call(None, (1, lambda: True), S, S).group_gone is False
    host = Host([("ask",), ("return", 1, 2)])  # returns with two members still in the group
    watcher = GroupSupervisor(system(host), "t", "v", "run-1")
    found = watcher.call(None, (1, lambda: True), 1800 * S, 1800 * S)
    assert (found.ended, found.value, found.group_gone) == ("raised", None, True) and host.started()[-1][0] == "write"


def test_a_group_that_is_there_already_or_a_start_that_fails_leaves_no_worker():
    host = Host()
    host.used[ROOT + "/run-1-1"], host.members[ROOT + "/run-1-1"] = 0, 1
    with pytest.raises(NotStarted):
        system(host).spawn(None, ())
    assert host.started() == []
    host = Host()
    host.fail = OSError("MARK-7")
    with pytest.raises(OSError):
        system(host).spawn(None, ())
    assert host.started()[-1] == ("write", ROOT + "/run-1-1/cgroup.kill", "1") and host.members[ROOT + "/run-1-1"] == 0


def test_a_usage_file_that_does_not_say_fails_the_call_and_kills_the_group():
    host = Host([("ask",), ("spend", S), ("return", 1)])
    made = system(host)
    watcher = GroupSupervisor(made, "t", "v", "run-1")
    real = host.read
    host.read = lambda path: "nr_periods 0\n" if path.endswith("run-1-1/cpu.stat") else real(path)
    with pytest.raises(Exception, match="group_unmeasured"):
        watcher.call(None, (1, lambda: True), 1800 * S, 1800 * S)
    assert ("write", ROOT + "/run-1-1/cgroup.kill", "1") in host.calls and watcher.records[0]["ended"] == "unknown"


# ----------------------------------------------------------------- review 8129850690


@pytest.mark.parametrize("cores", [(None,), (True,), (-1,), (0.0,), ("0",), (4096,), (0, None)])
def test_a_core_that_is_no_core_is_not_one_core(cores):
    host = Host(cores=cores)
    assert system(host).missing() == ("one_core",)


@pytest.mark.parametrize("how", ["plain", "stubborn", "cleanup fails"])
def test_a_start_that_fails_after_the_group_was_made_is_cleaned_up_asked_read_and_written_down(tmp_path, how):
    host = Host(stubborn=how == "stubborn")
    host.fail = OSError("MARK-7")
    old = ROOT + "/other-9"
    host.used[old], host.members[old] = 77, 3  # someone else's group: not to be touched
    if how == "cleanup fails":
        real = host.write

        def write(path, text):
            real(path, text)
            host.members[ROOT + "/run-1-1"] = 1  # the kill was asked for and did nothing
            raise OSError("MARK-8")

        host.write = write
    made = system(host)
    watcher = GroupSupervisor(made, "CASH-01 guard test", "0" * 40, "run-1")
    book = TrialBook(str(tmp_path / "trials.db"))
    found = run_trial(book, "T1", Budget(1800, 1000), ROLES, Allowance(18000, 10000), lambda *a: 0, supervisor=watcher,
                      meter=lambda: (5.0, 2.0), clock=lambda: host.now / S, cores=lambda: 1)
    gone = how == "plain"
    assert found == Outcome("failed", "supervisor_failed", 0, 1_800_000) and book.charged() is None
    assert watcher.records == [{"task": "CASH-01 guard test", "version": "0" * 40, "run_id": "run-1", "ended": "not_started",
                                "cpu_us": 0, "least_cpu_us": 0, "wall_us": 0, "group_gone": gone}]
    assert "MARK" not in repr(watcher.records) and (host.used[old], host.members[old]) == (77, 3)
    assert not any(old in str(call) for call in host.calls)
    # a group of this run that still has a member: nothing more is started, by this supervisor or through the system
    assert made.missing() == (() if gone else ("process_groups",)) and watcher.ready() is gone
    starts = len(host.started())
    if not gone:
        with pytest.raises(NotStarted):
            made.spawn(None, ())
        assert len(host.started()) == starts
    late = Host()
    again = run_trial(book, "T2", Budget(1800, 1000), ROLES, Allowance(18000, 10000), lambda *a: 0,
                      supervisor=GroupSupervisor(system(late), "t", "v", "run-1"), meter=lambda: (5.0, 2.0),
                      clock=lambda: late.now / S, cores=lambda: 1)
    assert again == Outcome("refused", "quota_unknown") and late.started() == []
    book.close()


def test_a_system_that_starts_nothing_at_all_still_leaves_a_line():
    host = Host()
    host.used[ROOT + "/run-1-1"], host.members[ROOT + "/run-1-1"] = 0, 1
    watcher = GroupSupervisor(system(host), "t", "v", "run-1")
    with pytest.raises(NotStarted):
        watcher.call(None, (1, lambda: True), S, S)
    assert watcher.records == [{"task": "t", "version": "v", "run_id": "run-1", "ended": "not_started", "cpu_us": None,
                                "least_cpu_us": 0, "wall_us": None, "group_gone": None}]


# ----------------------------------------------------------------- review 8130388448


@pytest.mark.parametrize("how", ["a member", "unreadable"])
def test_a_new_group_that_has_a_member_before_the_start_is_not_ours_to_kill(tmp_path, how):
    host = Host()
    made_dir = host.mkdir

    def mkdir(path):
        made_dir(path)
        host.members[path] = 1  # there before anything was started: whose it is is not known

    host.mkdir = mkdir
    if how == "unreadable":
        real = host.read

        def read(path):
            if path.endswith("run-1-1/cgroup.procs"):
                host.calls.append(("read", path))
                raise OSError("MARK-7")
            return real(path)

        host.read = read
    made = system(host)
    watcher = GroupSupervisor(made, "CASH-01 guard test", "0" * 40, "run-1")
    book = TrialBook(str(tmp_path / "trials.db"))
    found = run_trial(book, "T1", Budget(1800, 1000), ROLES, Allowance(18000, 10000), lambda *a: 0, supervisor=watcher,
                      meter=lambda: (5.0, 2.0), clock=lambda: host.now / S, cores=lambda: 1)
    assert found == Outcome("failed", "supervisor_failed", 0, 1_800_000) and book.charged() is None
    assert host.started() == [("mkdir", ROOT + "/run-1-1")]  # no start, no kill
    assert [(line["ended"], line["group_gone"]) for line in watcher.records] == [("not_started", False)]
    assert watcher.ready() is False and "process_groups" in made.missing()
    with pytest.raises(NotStarted):
        made.spawn(None, ())
    assert host.started() == [("mkdir", ROOT + "/run-1-1")]
    book.close()


def test_a_kill_that_raises_after_the_start_does_not_stop_the_group_from_being_asked_and_read():
    host = Host([("spend", 9000 * S)])

    def write(path, text):
        host.calls.append(("write", path, text))
        raise OSError("MARK-8")

    host.write = write
    watcher = GroupSupervisor(system(host), "t", "v", "run-1")
    found = watcher.call(None, (1, lambda: True), S, S)
    one = ROOT + "/run-1-1"
    after = host.calls[host.calls.index(("write", one + "/cgroup.kill", "1")) + 1:]
    assert ("read", one + "/cgroup.events") in after and ("read", one + "/cpu.stat") in after  # each tried for itself
    assert (found.ended, found.group_gone, found.cpu_us) == ("stopped", False, 9000 * S)
    assert watcher.records[0]["group_gone"] is False and watcher.records[0]["cpu_us"] == 9000 * S


# ----------------------------------------------------------------- review 8130576141


@pytest.mark.parametrize("started, cpu_ms", [(False, 2_000), (True, 3_000)], ids=["a stranger's time", "this call's own"])
def test_what_a_group_used_counts_for_the_trial_only_if_the_start_was_tried(tmp_path, started, cpu_ms):
    host = Host()
    made_dir = host.mkdir

    def mkdir(path):
        made_dir(path)
        if not started:
            host.members[path], host.used[path] = 1, 3 * S  # someone was in it, and had used three seconds

    host.mkdir = mkdir
    if started:
        def start(path, step, args):
            host.calls.append(("start", path))
            host.members[path], host.used[path] = 1, 3 * S  # the worker ran three seconds before the start failed
            raise OSError("MARK-7")

        host.start = start
    watcher = GroupSupervisor(system(host), "CASH-01 guard test", "0" * 40, "run-1")
    book = TrialBook(str(tmp_path / "trials.db"))
    found = run_trial(book, "T1", Budget(2, 1000), ROLES, Allowance(18000, 10000), lambda *a: 0, supervisor=watcher,
                      meter=lambda: (5.0, 2.0), clock=lambda: host.now / S, cores=lambda: 1)
    assert found == Outcome("failed", "supervisor_failed", 0, cpu_ms) and book.charged() is None
    kills = [call for call in host.calls if call[0] == "write"]
    assert len(kills) == (2 if started else 0) and [call for call in host.calls if call[0] == "start"] == [("start", ROOT + "/run-1-1")] * started
    assert watcher.records[0]["ended"] == "not_started" and watcher.records[0]["cpu_us"] == 3 * S  # what was read is written down
