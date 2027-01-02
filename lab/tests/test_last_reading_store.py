"""CASH-10C, review of c274492: nothing is begun or let go when the time is gone or the binding is another at whatever reading
comes before it - down to the last one, by whoever does it - and what the last reading of the meter shows is booked, once.

Needs what `test_last_moment_store` needs, and is skipped without it. Every machine is made up, every book a temporary one.
"""

import contextlib
import json
import math
import os
import sqlite3
import sys
import time
from types import SimpleNamespace

import pytest

from . import (
    test_last_look_store as last_look,  # (skipped without what that needs, and this with it)
)
from .test_last_moment_store import (
    LAST,
    SECOND,
    handed_out,
    no_result,
    once_charged,
    waits,
    watched,
)
from .test_retired_store import (
    JOURNALS,
    A,
    B,
    E,
    T,
    machine,
    opened,
    timing,
    trial,
)
from .test_t0_entry import NOT_TAKEN, enter, no_clock, one_read_fails

from training import cash_trial, chunk_handover, copy_evidence, t0_entry, t0_timing, trial_guard, wire_handover  # isort: skip
from training.wire_handover import decode  # isort: skip

from . import test_joint_linux_store as joint  # isort: skip
from .test_joint_linux_store import WORK, OnLinux  # isort: skip

_the_project_s_group = last_look._the_project_s_group  # a fixture
later, more_time, rows, said_of = last_look.later, last_look.more_time, last_look.rows, last_look.said_of
FIRST = {"the timing": "speed-a", "the trial": "run-t"}
EVERY = 12  # how far apart the readings are that a test goes through where there are hundreds; each begins at another
KEPT = 59 * SECOND  # the guard's: the last of a budget's 60 s is for the closing


def begun(host):
    """Everything that begins or lets go something on this machine, as it is done: (what, when)."""
    sim, seen, op = host.sim, [], host.sim._op

    def noticed(name, *more):  # the gate closed on the entry's name: the worker is served from then on
        if name == "released":
            seen.append((name, sim.now))
        return op(name, *more)
    mkdir, fork, bind, write, write_text = sim.mkdir, sim.fork, sim.bind, sim.write, sim.write_text

    def noted(what, real, unless=lambda *given: False):
        def done(*given):
            if not unless(*given):
                seen.append((what, sim.now))
            return real(*given)
        return done

    def no_leave(fd, data):
        """A no and the closing count let nothing go, nor what spoils a gate; all else that is written to a worker or its gate does."""
        if bytes(data) == b"\0":
            return True
        try:
            said = decode(bytes(data).rstrip(b"\n"))
        except Exception:  # noqa: BLE001 - a piece of a line, or the gate's
            return False
        return said["kind"] == "end" or said.get("yes") is False

    sim._op = noticed
    sim.mkdir, sim.fork, sim.bind = noted("group", mkdir), noted("fork", fork), noted("bound", bind)
    sim.write = noted("written", write, no_leave)
    sim.write_text = noted("moved in", write_text, lambda path, text: not path.endswith("/cgroup.procs"))
    return seen


def not_told(found, tries):
    """Whether a book was opened of which it could not be said which file it is, with those of the tries before still about in
    this process: that is refused at the door (`trial_guard._file_of`), says nothing of what is looked at, and is tried again."""
    if found.reason != "a:book:book_mismatch":
        tries.clear()
        return False
    tries.append(None)
    assert len(tries) < 40
    return True


def readings(monkeypatch, host, since):
    """Everything that is read of this machine from the moment `since` is not empty on - the system's clock, the guard's, the
    meter, the group's files - with `act(n)` in the n-th of them, before it answers."""
    sim, at = host.sim, {"n": 0, "act": lambda n: None}

    def asked(real):
        def reading(*given):
            if since:
                at["n"] += 1
                at["act"](at["n"])
            return real(*given)
        return reading

    now, used, read, exists, clock_us = OnLinux.now.fget, OnLinux.used.fget, sim.read, sim.exists, sim.clock_us
    looked = asked(read)
    monkeypatch.setattr(OnLinux, "now", property(asked(now)))
    monkeypatch.setattr(OnLinux, "used", property(asked(used)))
    sim.clock_us, sim.exists = asked(clock_us), asked(exists)
    sim.read = lambda where, size=None: read(where, size) if size is not None else looked(where)
    return at


# ---------------------------------------------------------------------------------------------- the time, at the sender


def in_the_sender(monkeypatch, host, since, act, nth=1):
    """`act` in the reading of the clock with which the wire's end answers the `nth` question after `since`."""
    real, asked = wire_handover.SupervisorEnd.answer, []

    def answer(one, yes):
        if not since:
            return real(one, yes)
        asked.append(yes)
        clock = one._clock
        if len(asked) == nth:
            one._clock = lambda: (act(), clock())[1]
        try:
            return real(one, yes)
        finally:
            one._clock = clock

    monkeypatch.setattr(wire_handover.SupervisorEnd, "answer", answer)
    return asked


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("us, hands", [(-1, 1), (0, 1), (1, 0), (1_000_002, 0)])
def test_a_permit_is_not_counted_or_written_when_the_sender_s_own_reading_shows_the_time_gone(tmp_path, monkeypatch, us, hands, journal):
    """P1: 1 us left as the evaluation begins; at the look at the clock with which the end answers the first question it is
    gone - and the permit went out, at 59000000 and at 60000001."""
    host, paths = OnLinux(piece=4096), opened(monkeypatch)
    (_, permitted), at = watched(monkeypatch, host), waits(monkeypatch, host, KEPT - 2)

    def moves():
        host.sim.now += 1 + us
    in_the_sender(monkeypatch, host, at, moves)
    found, *_ = trial(tmp_path, host, journal=journal)
    theirs = [when - at[0] for run_id, when in permitted if run_id == "run-e"]
    assert theirs == [KEPT - 1 + us] * hands and no_result(found, "the trial")
    assert host.sim.used == {} or host.sim.used.get(E, 0) == hands * 10_000
    # (what lasted longer than it was given is not known to be over, and has its whole budget booked - review 8167235565)
    assert found.reason == ("evaluation:wall_limit" if us == 1 else "evaluation:group_not_stopped")
    was, log = rows(paths[0]), list(host.sim.log)
    again, *_ = trial(tmp_path, OnLinux(host.sim), journal=journal)
    assert sum(row[-1] for row in was["trial"]) == (40 + 59_000) and (again.valid, again.report, host.sim.log, rows(paths[0])) == (False, None, log, was)


def test_no_group_is_made_when_the_look_for_one_took_what_was_left(tmp_path, monkeypatch):
    """P1: 1 us in `exists`, and the group was made at 59000000."""
    host, paths = OnLinux(piece=4096), opened(monkeypatch)
    at, seen, real, taken = waits(monkeypatch, host, KEPT - 1), begun(host), host.sim.exists, []

    def exists(path):
        found = real(path)
        if at and path == E and not taken:
            taken.append(None)
            host.sim.now += 1
        return found

    host.sim.exists = exists
    found, *_ = trial(tmp_path, host)
    assert taken and all(when - at[0] < KEPT for _, when in seen if when >= at[0]) and host.sim.count("mkdir") == 1
    assert found.reason == "evaluation:wall_limit" and found.evaluation.outcome.hands == 0 and said_of(paths[0])[2] == 40


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_permit_of_which_one_byte_was_out_at_the_deadline_is_no_leave(tmp_path, monkeypatch, entry, journal):
    """The rest of it is not written. The worker has half a line, and plays nothing on it; the hand counts as let go as
    far as anybody here can tell: the call is ended as one that was stopped, and the whole budget is booked for it."""
    host, paths, at = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch), []
    once_charged(monkeypatch, entry, lambda: at.append(host.sim.now), FIRST[entry])
    real, out = host.sim.write, []

    def write(fd, data):
        if at and b'"permit"' in bytes(data) and not out:
            out.append(real(fd, data[:1]))
            host.sim.now = at[0] + KEPT
            return 1
        assert not out or b'"yes"' not in bytes(data)
        return real(fd, data)

    host.sim.write = write
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    group = B if entry == "the timing" else E
    assert out == [1] and no_result(found, entry) and {**host.sim.gone, **host.sim.used}[group] == 0  # not a hand was played
    record = found.records[1] if entry == "the timing" else found.evaluation
    assert (record.outcome.status, record.outcome.code, record.outcome.cpu_ms) == ("stopped", "wall_limit", 59_000)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    was, log = said_of(path), list(host.sim.log)
    again, *_ = (timing if entry == "the timing" else trial)(tmp_path, OnLinux(host.sim), journal=journal)
    assert no_result(again, entry) and host.sim.log == log and said_of(path) == was


@pytest.mark.parametrize("us, journal, chunk, part", [(0, "DELETE", 1, 0), (0, "WAL", 2, 3), (1, "WAL", 2, 6), (-1, "WAL", 1, 9), (1_000_002, "DELETE", 2, 11)])
def test_at_whatever_reading_the_time_is_gone_nothing_is_begun_after_it(tmp_path, monkeypatch, us, journal, chunk, part):
    """All of arm b's run, reading by reading: the time jumps to its end (less one, on it, past it) in each of them, and no
    group is made, no worker started, moved or bound, nothing of an order or a permit written from that moment on."""
    n, reached, tries = part % EVERY + 1, True, []
    while reached:
        with monkeypatch.context() as patch:
            host, at = machine(), []
            once_charged(patch, "the timing", lambda at=at, host=host: at.append(host.sim.now), "speed-a")
            seen, point = begun(host), readings(patch, host, at)

            def act(nth, n=n, host=host, at=at):
                if nth == n:
                    host.sim.now = max(host.sim.now, at[0] + KEPT + us)

            point["act"] = act
            folder = tmp_path / f"{n}-{len(tries)}"
            folder.mkdir()
            found, *_ = timing(folder, host, journal, chunk)
        if not_told(found, tries) and point["n"] < n:
            continue
        late = [(what, when - at[0]) for what, when in seen if when - at[0] >= KEPT]
        assert late == [], (n, late, found.reason)
        assert point["n"] >= n or found.valid is True
        assert all(record.over or record.outcome.hands <= 2 for record in found.records)
        reached = point["n"] >= n
        n += EVERY
    assert n > 40


# ------------------------------------------------------------------------------------------------- the binding, at the sender


NAMES = [("run_id", "another"), ("task", "another's task"), ("version", "b" * 40), ("the system's run", "another")]


def another_s(handing, name, value):
    if name == "the system's run":
        handing._inner.system._run = value
    else:
        setattr(handing._inner, name, value)


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("during", [0, 1])
@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("name, value", NAMES)
@pytest.mark.parametrize("who", ["the guard", "the sender"])
def test_what_is_another_s_at_the_last_look_at_a_clock_before_a_permit_lets_none_go(tmp_path, monkeypatch, entry, during, side, name, value, who):
    """P1: b's supervisor became another version's in the reading of the clock that comes last before a's first permit - and a
    hand was played on it. The same in the reading the sender itself takes."""
    if entry == "the trial" and (name, who) not in (("version", "the guard"), ("the system's run", "the sender"), ("task", "the guard")):
        pytest.skip("the same way as the timing's, and each of these takes long")
    host, kept, run_id = machine() if entry == "the timing" else OnLinux(piece=4096), handed_out(monkeypatch), (FIRST, LAST)[during][entry]
    _, permitted = watched(monkeypatch, host)
    since, done, real = [], [], trial_guard._Watch.tick
    if during:
        once_charged(monkeypatch, entry, lambda: since.append(None), FIRST[entry])
    else:
        since.append(None)

    def change():
        if not done:
            done.append(None)
            another_s(kept[side], name, value)

    if who == "the sender":
        in_the_sender(monkeypatch, host, since, change)
    else:
        asked, call = [], chunk_call(monkeypatch, run_id)

        def tick(watch):
            found = real(watch)
            if call and since:
                asked.append(None)
                if in_a_permit():
                    change()
            return found

        monkeypatch.setattr(trial_guard._Watch, "tick", tick)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host)
    assert done and no_result(found, entry) and [when for run, when in permitted if run == run_id] == []
    assert {**host.sim.gone, **host.sim.used}.get({"speed-a": A, "speed-b": B, "run-t": T, "run-e": E}[run_id], 0) == 0


def chunk_call(monkeypatch, run_id):
    """Not empty from the moment on `run_id` has a call."""
    made, call = [], chunk_handover.Handing.call

    def called(one, *given):
        if one.run_id == run_id:
            made.append(None)
        return call(one, *given)

    monkeypatch.setattr(chunk_handover.Handing, "call", called)
    return made


def in_a_permit():
    frame = sys._getframe(2)
    while frame is not None and frame.f_code.co_name not in ("permit", "left", "run_trial"):
        frame = frame.f_back
    return frame is not None and frame.f_code.co_name == "permit"


@pytest.mark.parametrize("during, journal, chunk, part", [(0, "DELETE", 1, 0), (0, "WAL", 2, 4), (1, "WAL", 1, 7), (1, "DELETE", 2, 10)])
def test_at_whatever_reading_a_binding_changes_nothing_is_begun_after_it(tmp_path, monkeypatch, during, journal, chunk, part):
    """Reading by reading, over all of an arm's run: whose a supervisor is changes in each of them, one name after another, of
    one side and of the other, and from then on nothing is begun or let go for either."""
    n, reached, tries = part % EVERY + 1, True, []
    while reached:
        with monkeypatch.context() as patch:
            host, kept, since, at = machine(), handed_out(patch), [], []
            once_charged(patch, "the timing", lambda since=since, host=host: since.append(None), "speed-a")
            seen, name = begun(host), NAMES[n // EVERY % 4]
            of = since if during else kept
            point = readings(patch, host, of)

            def act(nth, n=n, seen=seen, at=at, kept=kept, name=name):
                if nth == n:
                    another_s(kept[-1 if len(kept) < 2 else (n // EVERY // 4 + n) % 2], *name)
                    at.append(len(seen))

            point["act"] = act
            folder = tmp_path / f"{n}-{len(tries)}"
            folder.mkdir()
            found, *_ = timing(folder, host, journal, chunk)
        if not_told(found, tries) and not at:
            continue
        if at:
            assert no_result(found, "the timing") and len(seen) == at[0], (n, seen[at[0]:], found.reason)
        reached = point["n"] >= n
        n += EVERY
    assert n > 40


@pytest.mark.parametrize("n, journal", [(1, "DELETE"), (9, "WAL"), (30, "DELETE"), (60, "WAL"), (75, "DELETE"), (90, "WAL"), (120, "DELETE"), (400, "WAL")])
@pytest.mark.parametrize("what", ["the time", "the binding"])
def test_and_so_at_the_trial_s_evaluation(tmp_path, monkeypatch, n, journal, what):
    """(4, 180): the readings from the training's last charge on, some of them - each trial takes long."""
    host, kept, at, hit = OnLinux(piece=4096), handed_out(monkeypatch), [], []
    once_charged(monkeypatch, "the trial", lambda: at.append(host.sim.now), "run-t")
    seen, point = begun(host), readings(monkeypatch, host, at)

    def act(nth):
        if nth == n:
            hit.append(len(seen))
            if what == "the time":
                host.sim.now = max(host.sim.now, at[0] + KEPT)
            else:
                another_s(kept[n % 2], *NAMES[n % 4])

    point["act"] = act
    found, *_ = trial(tmp_path, host, journal=journal)
    assert hit and seen[hit[0]:] == [] and no_result(found, "the trial"), (seen[hit[0]:], found.reason)


# ------------------------------------------------------------------------- what takes the time, or the binding, is an act itself


def in_an_act(sim, since, act, *names):
    """`act(n, name, what)` when the n-th of the calls of this machine after `since` was done, before it is come back from."""
    seen = []
    reals = {name: getattr(sim, name) for name in names or ("mkdir", "fork", "bind", "write", "write_text", "pipe", "close", "affinity", "exists", "read", "digest", "cpu_ns", "readable", "groups", "wait")}
    for name, real in reals.items():
        def done(*given, real=real, name=name, **more):
            found = real(*given, **more)
            if since and not (name == "read" and len(given) > 1):  # (how often a pipe is looked into is the worker's thread's)
                seen.append(None)
                act(len(seen), name, given)
            return found
        setattr(sim, name, done)
    return seen


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("what", ["the time", "the binding"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_worker_is_not_let_go_when_the_write_of_its_entry_s_name_took_the_rest(tmp_path, monkeypatch, entry, what, journal):
    """The name is whole in the gate, and the time gone or the binding another with its last byte: the gate was closed on it, and
    the worker served."""
    host, kept, at, hit = machine() if entry == "the timing" else OnLinux(piece=4096), handed_out(monkeypatch), [], []
    opened(monkeypatch)
    once_charged(monkeypatch, entry, lambda: at.append(host.sim.now), FIRST[entry])
    seen = begun(host)

    def act(_, name, given):
        if not hit and b"chunk_handover:work\n" in bytes(given[1]):
            hit.append(len(seen))
            if what == "the time":
                host.sim.now = at[0] + KEPT
            else:
                another_s(kept[0], "version", "b" * 40)

    in_an_act(host.sim, at, act, "write")
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    record = found.records[1] if entry == "the timing" else found.evaluation
    assert hit and seen[hit[0]:] == [] and no_result(found, entry) and record.outcome.hands == 0
    if what == "the time":
        assert found.reason == ("b:" if entry == "the timing" else "evaluation:") + "wall_limit"


def neither_way(sim, kills, spoils, group):
    """From here on: the ending of one worker fails, the byte after his entry's name is not taken, his group's kill ends nobody."""
    kill, write, write_text = sim.kill, sim.write, sim.write_text

    def killing(pid):
        if kills:
            return kill(pid)
        sim._op("kill", pid)
        raise PermissionError(pid)

    def writing(fd, data):
        if bytes(data) == b"\0" and spoils != "yes":
            if spoils == "nothing":
                return 0
            raise OSError("no byte more")
        return write(fd, data)

    def killing_all(path, text):
        if path.endswith("/cgroup.kill") and not group:
            return sim._op("write_text", "cgroup.kill", path.rpartition("/")[0])
        return write_text(path, text)

    sim.kill, sim.write, sim.write_text = killing, writing, killing_all


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("what", ["the time", "one more than given"])
@pytest.mark.parametrize("kills, spoils, group", [(False, "raises", True), (False, "nothing", True), (False, "raises", False), (True, "nothing", True), (False, "yes", True)])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_worker_who_could_not_be_ended_is_not_let_in_by_the_closing_of_his_gate(tmp_path, monkeypatch, entry, kills, spoils, group, what, journal):
    """P1 (review 8272800166): the entry's name whole in the second run's gate at 59000000, or said to be longer than it is, and neither
    the byte that spoils it written nor its worker ended: the log said kill, released, cgroup.kill. He is waited for first."""
    host, at, hit, order, served = machine() if entry == "the timing" else OnLinux(piece=4096), [], [], [], []
    sim, paths, serve, run = host.sim, opened(monkeypatch), joint.serve, timing if entry == "the timing" else trial
    more = {"chunk": 2} if entry == "the timing" else {}
    monkeypatch.setattr(joint, "serve", lambda *given: served.append(given[2]) or serve(*given))
    once_charged(monkeypatch, entry, lambda: at.append(sim.now), FIRST[entry])
    seen = begun(host)
    neither_way(sim, kills, spoils, group)
    wait, write, close = sim.wait, sim.write, sim.close

    def waited(pid):
        found = wait(pid)
        order.append(("waited for", pid, found is not None))
        return found

    def writing(fd, data):
        took = write(fd, data)
        if at and not hit and b"chunk_handover:work\n" in bytes(data):
            hit.append((len(seen), len(sim.log), len(order), len(served)))
            if what == "the time":
                sim.now = at[0] + KEPT
            else:
                return took + 1
        return took

    def closing(fd):
        order.extend(("gate", one.pid, one.exited) for one in sim.workers if one.gate == fd)
        return close(fd)

    sim.wait, sim.write, sim.close = waited, writing, closing
    found, *_ = run(tmp_path, host, journal=journal, **more)
    assert hit, found.reason
    begun_by, logged, ordered, calls = hit[0]
    him, after = sim.workers[-1], [one[:2] for one in sim.log[logged:]]
    record, path = (found.records[1], str(tmp_path / "t0.db")) if entry == "the timing" else (found.evaluation, paths[0])
    # the one before was let go, and served once; he neither - and his gate was closed once he was known gone, or held no name
    assert calls == len(served) >= 1 and len(sim.workers) == calls + 1 and sim.count("released") == calls and seen[begun_by:] == []
    assert ("kill", him.pid) in after and ("write_text", "cgroup.kill") in after
    gate = [n for n, one in enumerate(order) if n >= ordered and one[0] == "gate" and one[1] == him.pid]
    assert len(gate) == sim.closed.count(him.gate) == (1 if group else 0)
    if group and spoils != "yes":
        assert order[gate[0]][2] is True and ("waited for", him.pid, True) in order[ordered:gate[0]]
    assert no_result(found, entry) and record.outcome.hands == 0 and {**sim.gone, **sim.used}[B if entry == "the timing" else E] == 0
    assert record.outcome.cpu_ms == 59_000 and [row[-1] for row in rows(path)["trial"]] == [500 if entry == "the timing" else 40, 59_000]
    why = "supervisor_failed" if what != "the time" else "wall_limit" if group else "group_not_stopped"
    assert found.reason == ("b:" if entry == "the timing" else "evaluation:") + why
    was, log = said_of(path), list(sim.log)
    assert bool(was[0]) is (not group or what != "the time")  # (not known to be over, or broken off: the book is stopped)
    for names in ({}, {"runs": ("speed-c", "speed-d") if entry == "the timing" else ("run-t2", "run-e2")}):
        again, *_ = run(tmp_path, OnLinux(sim), journal=journal, **more, **names)
        assert no_result(again, entry) and sim.log == log and said_of(path) == was and len(served) == calls
    if not group:  # gone by himself later: whoever asks the same operations again finds it, and his gate is closed - once, on nobody
        assert host.ops.frozen == "child_left" and him.exited is False
        sim._gone(him)
        assert host.ops._owing() == 0 and host.ops.frozen is None and order[-1] == ("gate", him.pid, True)
    assert sorted(sim.closed) == list(range(10, sim.fd)) and sim.count("released") == len(served) == calls


@pytest.mark.parametrize("name, gone, lets", [("the entry's", False, True), ("the entry's", True, False), ("half of it", False, False)])
def test_the_made_up_machine_serves_who_is_there_and_was_told_his_entry(monkeypatch, name, gone, lets):
    """Review 8277931751: a gate closed after its worker had ended was logged as letting him go, and his work begun."""
    served = []
    monkeypatch.setattr(joint, "serve", lambda *given: served.append(given[2]))
    sim = joint.Machine()
    (down, _), (_, up), (_, gate), _ = sim.pipe(), sim.pipe(), sim.pipe(), sim.pipe()
    pid = sim.fork()
    him = sim.workers[0]
    him.ends, him.group, sim.members[E], sim.used[E] = (down, up), E, [pid], 0
    assert him.gate == gate
    sim.write(gate, (WORK + "\n").encode()[:None if name == "the entry's" else 7])
    if gone:
        sim.kill(pid)
    sim.close(gate)
    for _ in range(200):
        if served or not lets:
            break
        time.sleep(0.005)
    assert (sim.count("released"), len(served), sim.closed) == (int(lets), int(lets), [gate])


@pytest.mark.parametrize("what, journal, chunk, part", [("the time", "DELETE", 1, 0), ("the time", "WAL", 2, 5), ("the binding", "WAL", 1, 8), ("the binding", "DELETE", 2, 3)])
def test_at_whatever_call_of_the_machine_it_is_gone_nothing_is_begun_after_it(tmp_path, monkeypatch, what, journal, chunk, part):
    """The same in every call but the clock's, not in the readings alone: whatever takes long comes back too late. (What goes by
    once the clock was read nobody can see: the readings of it are gone through above.)"""
    n, reached, tries = part % EVERY + 1, True, []
    while reached:
        with monkeypatch.context() as patch:
            host, kept, at, hit = machine(), handed_out(patch), [], []
            once_charged(patch, "the timing", lambda at=at, host=host: at.append(host.sim.now), "speed-a")
            seen = begun(host)

            def act(nth, name, given, n=n, host=host, at=at, hit=hit, seen=seen, kept=kept):
                if nth == n:
                    hit.append((len(seen), name))
                    if what == "the time":
                        host.sim.now = max(host.sim.now, at[0] + KEPT)
                    else:
                        another_s(kept[n % 2], *NAMES[n // 2 % 4])

            in_an_act(host.sim, at, act)
            folder = tmp_path / f"{n}-{len(tries)}"
            folder.mkdir()
            found, *_ = timing(folder, host, journal, chunk)
        if not_told(found, tries) and not hit:
            continue
        if hit:
            assert seen[hit[0][0]:] == [] and (what == "the time" or no_result(found, "the timing")), (n, hit, seen[hit[0][0]:], found.reason)
        reached = bool(hit)
        n += EVERY
    assert n > 40


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("what", ["the time", "the binding"])
@pytest.mark.parametrize("entry, call", [("the timing", 1), ("the timing", 2), ("the trial", 1), ("the trial", 2)])
def test_a_call_no_group_was_made_for_is_no_mark_on_a_book_nobody_touched(tmp_path, monkeypatch, entry, call, what, journal):
    """In the look for its group the time went, or the binding: 0 ms, no group, and all of it known. Its record has no number and
    so no line in the book - which was looked for there, and the book stopped for good by it."""
    host, kept, paths, at, hit = machine() if entry == "the timing" else OnLinux(piece=4096), handed_out(monkeypatch), opened(monkeypatch), [], []
    once_charged(monkeypatch, entry, lambda: at.append(host.sim.now), FIRST[entry])
    real, group = host.sim.exists, (B if entry == "the timing" else E)[:-1] + str(call)

    def exists(path):
        found = real(path)
        if at and path == group and not hit:
            hit.append(None)
            if what == "the time":
                host.sim.now = max(host.sim.now, at[0] + KEPT)
            else:
                another_s(kept[1], "version", "b" * 40)
        return found

    host.sim.exists = exists
    found, *_ = timing(tmp_path, host, journal, 1) if entry == "the timing" else trial(tmp_path, host, chunk=(4, 90), journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    assert hit and no_result(found, entry) and said_of(path)[0] == ()
    side, used = ("b", 500) if entry == "the timing" else ("evaluation", 40)
    if what == "the time":
        assert found.reason == f"{side}:wall_limit" and sum(said_of(path)[1:]) == used + (250 if entry == "the timing" else 900) * (call - 1)
        assert later(path, *([max(rows(path)["handover"][-1][2:4]) + 1] * 2), *([] if entry == "the timing" else [("cash", "run-9", "z", False)]))[0] == "completed"


def test_two_waits_together_are_as_long_as_one(tmp_path, monkeypatch):
    """2 us left; 1 goes by before the call's first look at the supervisor's clock and 1 at the sender's: the moment is the one the
    guard's reading gave, not one reckoned from that look on."""
    host = OnLinux(piece=4096)
    (_, permitted), at = watched(monkeypatch, host), waits(monkeypatch, host, KEPT - 2)
    real, once = chunk_handover.Handing._clock, []

    def clock(one):
        if at and not once:
            once.append(None)
            host.sim.now += 1
        return real(one)

    monkeypatch.setattr(chunk_handover.Handing, "_clock", clock)

    def moves():
        host.sim.now += 1
    asked = in_the_sender(monkeypatch, host, at, moves)
    found, *_ = trial(tmp_path, host)
    assert once and asked and [when for run_id, when in permitted if run_id == "run-e"] == [] and found.reason == "evaluation:wall_limit"


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("name, value", NAMES)
@pytest.mark.parametrize("run", [FIRST, LAST])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_binding_that_changes_in_the_last_look_before_a_run_is_registered_registers_none(tmp_path, monkeypatch, entry, run, name, value, side, journal):
    """Under the lock the run is registered in, in the last reading of the book there: what is asked last is whose both are."""
    if entry == "the trial" and run is LAST and (name == "run_id" or side == (journal == "WAL")):
        pytest.skip("the same way as the timing's, and each of these takes long")
    host, kept, paths, done, real = machine() if entry == "the timing" else OnLinux(piece=4096), handed_out(monkeypatch), opened(monkeypatch), [], copy_evidence.Beside.last
    began = once_charged(monkeypatch, entry, lambda: None, FIRST[entry]) if run is LAST else [None]

    def last(one, source):
        found = real(one, source)
        if began and not done and sys._getframe(2).f_code.co_name == "_run_t0":  # (what the run is held to, asked by its entry)
            done.append(None)
            another_s(kept[side], name, value)
        return found

    monkeypatch.setattr(copy_evidence.Beside, "last", last)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    assert done and no_result(found, entry) and run[entry] not in [row[1] for row in rows(path).get("run", ())] and host.sim.count("mkdir") == (run is LAST)


# --------------------------------------------------------------------------------------------- what the last reading shows


def before_the_last_reading(monkeypatch, entry, act, reads=None):
    """`act` once, between the last charge and the last reading of the meter."""
    charged, done, real = once_charged(monkeypatch, entry, lambda: None), [], t0_entry.Accounts.last

    def last(one):
        if charged and not done:
            done.append(None)
            act()
        return real(one)

    monkeypatch.setattr(t0_entry.Accounts, "last", last)
    return done


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
@pytest.mark.parametrize("ms, good", [(0, True), (1, True), (125, True), (59_500, True), (59_501, False), (70_000, False)])
def test_what_the_last_reading_shows_is_arm_b_s_once(tmp_path, monkeypatch, ms, good, journal):
    """P1: 125 ms more at the reading the timing ends with, within the limit: (500, 500) was said, 1000 booked, and the reading
    that is left the one before it."""
    host, path = machine(), str(tmp_path / "t0.db")
    done = before_the_last_reading(monkeypatch, "the timing", lambda: more_time(host, ms * 1000))
    found, trials, *_ = timing(tmp_path, host, journal)
    now = rows(path)
    assert done and found.valid is good and [row[6] for row in trials] == [500, 500]
    assert (found.reason, found.cost_ms, found.used_ms) == ((None, (500, 500 + ms), 1000 + ms) if good else ("b:over", (), None))
    assert [record.outcome.cpu_ms + record.outside_ms for record in found.records] == [500, 500 + ms] and found.records[1].over is not good
    assert not good or [float(one) for one in found.per_hand_ms] == [250, (500 + ms) / 2]
    assert [row[1:] for row in now["tail"]] == [("speed-a", 0, 0, 0), ("speed-b", ms, int(not good), 2)]
    assert [row[2:4] for row in now["handover"]] == [(1.0, 1.0 + ms / 1000)] and said_of(path) == ((), 1000 + ms, 0)
    if good:  # whoever comes next is charged from there on, and nothing twice
        status, calls, record = later(path, 1.25, 1.0 + ms / 1000)
        assert (status, calls) == ("completed", 1) and said_of(path) == ((), 1250 + ms, record.outcome.cpu_ms + record.outside_ms)


@JOURNALS
@pytest.mark.parametrize("ms", [1, 125])
def test_a_meter_below_what_the_last_reading_showed_starts_nothing(tmp_path, monkeypatch, ms, journal):
    """P1: 1.125 shown, 1.0 left: a meter that shows 1.0 when the book is opened again was taken for one that never went back."""
    host, path = machine(), str(tmp_path / "t0.db")
    before_the_last_reading(monkeypatch, "the timing", lambda: more_time(host, ms * 1000))
    assert timing(tmp_path, host, journal)[0].valid is True
    status, calls, record = later(path, 1.0, 1.0)
    assert (status, calls, record.outcome.code) == ("refused", 0, "meter_went_back")
    assert said_of(path)[0] != () and rows(path)["tail"][-1][1:3] == ("speed-b", ms)
    status, calls, _ = later(path, 9.0, 9.0)  # and it stays so, whatever is shown then
    assert (status, calls) == ("refused", 0)


@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("what", ["fails", "shows less", "shows less, and the other count more"])
def test_a_last_reading_that_is_none_stops_the_book_and_keeps_what_is_known(tmp_path, monkeypatch, entry, what):
    host, paths, real, on = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch), t0_entry.Accounts.past, []

    def past(one, meter, *given):
        def shown():
            on.append(None)
            own, kids = meter()
            if what == "fails":
                raise OSError("no meter")
            return (own - 0.5, kids + (0.125 if "more" in what else 0.0))
        return real(one, shown, *given)

    monkeypatch.setattr(t0_entry.Accounts, "past", past)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    more, known = 125 if "more" in what else 0, 1000 if entry == "the timing" else 1840
    assert on and no_result(found, entry) and rows(path)["tail"][-1][2:4] == (more, 1)
    stops, *used = said_of(path)
    assert stops != () and used[entry == "the trial"] == known + more
    log = list(host.sim.log)
    again, *_ = (timing if entry == "the timing" else trial)(tmp_path, OnLinux(host.sim))
    assert no_result(again, entry) and host.sim.log == log
    status, calls, _ = later(path, 90.0, 90.0, ("cash", "run-9", "z", False))
    assert (status, calls) == ("refused", 0)


@JOURNALS
@pytest.mark.parametrize("ms, good", [(0, True), (1, True), (125, True), (58_200, True), (58_201, False)])
def test_what_the_last_reading_shows_is_the_evaluation_s_once(tmp_path, monkeypatch, ms, good, journal):
    """P1: 125 ms more at the reading the trial ends with: `pending_ms` said 0 and the book 1840, where 1965 was used."""
    if journal == "WAL" and ms not in (1, 125):
        pytest.skip("each of these takes long")
    host, paths = OnLinux(piece=4096), opened(monkeypatch)
    done = before_the_last_reading(monkeypatch, "the trial", lambda: more_time(host, ms * 1000))
    found, trials, *_ = trial(tmp_path, host, journal=journal)
    now = rows(paths[0])
    assert done and [row[5:7] for row in trials] == [(4, 40), (180, 1800)]
    assert (found.valid, found.reason, found.report is not None, found.pending_ms) == ((True, None, True, ms) if good else (False, "report:over_limit", False, ms))
    assert found.evaluation.outcome.cpu_ms + found.evaluation.outside_ms == 1800 + ms and found.evaluation.over is not good
    assert [row[1:] for row in now["tail"]] == [("run-t", 0, 0, 0), ("run-e", ms, int(not good), 2)] and now["handover"][0][2:4] == pytest.approx((1.0, 1.84 + ms / 1000), abs=1e-9)
    assert said_of(paths[0]) == ((), 0, 1840 + ms)
    if ms == 125:
        assert later(paths[0], 1.0, 1.84, ("cash", "run-9", "z", False))[:2] == ("refused", 0) and said_of(paths[0])[0] != ()


@pytest.mark.parametrize("journal, chunk", [("DELETE", 1), ("WAL", 2)])
@pytest.mark.parametrize("what", ["more", "less", "none"])
def test_at_whatever_reading_of_the_meter_it_is_seen_it_is_booked_once(tmp_path, monkeypatch, journal, chunk, what):
    """125 ms more in each reading of the meter, one after another, from the first to the last there is: all that was shown is
    booked when the timing is done, once, and is what is left. One that shows less, or fails, gives no timing, takes nothing
    away that was known, and lets nobody start on the book."""
    n, reached, tries = 2, True, []
    while reached:
        with monkeypatch.context() as patch:
            host, kids, reads = machine(), OnLinux.used.fget, []

            def used(one, reads=reads, n=n, kids=kids, host=host):
                reads.append(None)
                if len(reads) == n and what == "more":
                    more_time(host, 125_000)
                if len(reads) == n and what == "none":
                    raise OSError("no meter")
                return {name: us - (250_000 if len(reads) == n and what == "less" else 0) for name, us in kids(one).items()}

            patch.setattr(OnLinux, "used", property(used))
            folder = tmp_path / f"{n}-{len(tries)}"
            folder.mkdir()
            found, *_ = timing(folder, host, journal, chunk)
        if not_told(found, tries) and len(reads) < n:
            continue
        path, reached = str(folder / "t0.db"), len(reads) >= n
        stops, speed, _ = said_of(path)
        if what == "more" and len(reads) >= n:
            kids = sum(host.sim.gone.values())
            assert found.valid is True and found.used_ms == speed == sum(found.cost_ms) and stops == (), (n, found.reason)
            left = rows(path)["handover"][-1][2:4]
            assert (left[0] - 1.0 + left[1]) * 1000 == speed == 1125, (n, left, kids)
        elif what != "more" and rows(path).get("run"):
            began = {row[1] for row in rows(path)["run"]}
            if len(reads) >= n and found.valid is False:
                # (of a run that is not known to be over the book sums nothing, and has its trial's whole budget in its row)
                assert "speed-b" not in began or sum(row[-1] for row in rows(path)["trial"]) >= 500, (n, speed)
                assert later(path, 90.0, 90.0)[:2] == ("refused", 0), (n, found.reason, stops)
            else:
                assert (found.valid, speed) == (True, 1000), (n, found.reason, speed)
        n += 1
    assert n > 10


@pytest.mark.parametrize("journal, n", [("DELETE", 1), ("WAL", 2), ("DELETE", 4), ("WAL", 7), ("DELETE", 12)])
@pytest.mark.parametrize("what", ["more", "none after more", "less after more"])
def test_and_so_from_the_training_s_last_charge_on(tmp_path, monkeypatch, journal, n, what):
    """(4, 180): 125 ms more at a reading of the meter; or that, and at the next one nothing, or less than it showed: what was
    seen of it stays booked, nobody is told a result, and nobody starts on the book while any of it may be unknown."""
    host, paths, at, reads, kids = OnLinux(piece=4096), opened(monkeypatch), [], [], OnLinux.used.fget
    once_charged(monkeypatch, "the trial", lambda: at.append(None), "run-t")

    def used(one):
        if not at:
            return kids(one)
        reads.append(None)
        if len(reads) == n:
            more_time(host, 125_000)
        if len(reads) == n + 1 and "none" in what:
            raise OSError("no meter")
        return {name: us for name, us in kids(one).items() if not (len(reads) == n + 1 and "less" in what and "elsewhere" in name)}

    monkeypatch.setattr(OnLinux, "used", property(used))
    found, *_ = trial(tmp_path, host, journal=journal)
    stops, _, cash = said_of(paths[0])
    if what == "more" or len(reads) <= n:
        assert found.valid is True and (stops, cash) == ((), 1965) and found.pending_ms is not None
        return
    booked = sum(row[-1] for row in rows(paths[0])["trial"]) + sum(row[2] for row in rows(paths[0])["tail"])
    assert no_result(found, "the trial") and booked >= 165, (found.reason, booked)
    if (n, what) == (1, "none after more"):  # the meter told all of it again as the trial was closed: booked - and it stops the book
        assert (stops, cash) != ((), 165) and [row[2] for row in rows(paths[0])["tail"]] == [125]
    assert later(paths[0], 90.0, 90.0, ("cash", "run-9", "z", False))[:2] == ("refused", 0), (found.reason, stops)


WRITTEN = {"the first run's cost": "UPDATE tail SET ms = ms + 7 WHERE run_id = '{first}'",
           "the first run's trial": "UPDATE trial SET cpu_ms = cpu_ms - 40 WHERE rowid = 1",
           "a line gone": "DELETE FROM call WHERE run_id = '{first}'",
           "a mark": "INSERT INTO unconfirmed VALUES ('zz')",
           "the highest reading": "UPDATE highest SET own = 0, children = 0",
           "the highest reading gone": "DELETE FROM highest",
           "the highest reading's table taken away": "DROP TABLE highest",
           "the last run's own cost": "UPDATE tail SET ms = ms + 7 WHERE run_id = '{last}'",
           "the lines' table taken away": "DROP TABLE call",
           "a table more": "CREATE TABLE more (one)",
           "what writes as another does": "CREATE TRIGGER also AFTER UPDATE ON tail BEGIN UPDATE trial SET cpu_ms = 1; END",
           "nothing, but begun": "BEGIN IMMEDIATE",
           "not committed": "UPDATE tail SET ms = ms + 7 WHERE run_id = '{first}'"}


@pytest.mark.parametrize("entry, journal", [("the timing", "DELETE"), ("the timing", "WAL"), ("the trial", "DELETE"), ("the trial", "WAL")])
@pytest.mark.parametrize("whose", ["the entry's own", "another"])
@pytest.mark.parametrize("ms", [0, 1])
@pytest.mark.parametrize("what", WRITTEN)
def test_what_else_was_written_at_the_last_reading_is_found_whatever_that_showed(tmp_path, monkeypatch, entry, journal, whose, ms, what):
    """The entry's own connection writes to the book in the reading of the meter that comes last: with 1 ms more shown there that
    was taken in with what is booked, and the result was good. The run is charged what is known, and the book is stopped."""
    held = what in ("nothing, but begun", "not committed")
    if entry == "the trial" and (whose == "another" or ms == 0) and (journal, what) != ("DELETE", "the first run's cost") or held and whose == "another":
        pytest.skip("each trial takes long; and what another holds open is in nobody's book")
    host, paths, done, real = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch), [], t0_entry.Accounts.past

    def past(one, meter, *given):
        def shown():
            if not done:
                more_time(host, ms * 1000)
                path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
                db = one._book._db if whose != "another" else sqlite3.connect(path, isolation_level=None)
                if what == "not committed":
                    db.execute("BEGIN")
                done.append(db.execute(WRITTEN[what].format(first=FIRST[entry], last=LAST[entry])).rowcount)
            return meter()
        return real(one, shown, *given)

    monkeypatch.setattr(t0_entry.Accounts, "past", past)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    assert done and no_result(found, entry) and found.reason.endswith(":account_differs"), found.reason
    stops, now = said_of(path)[0], rows(path)
    assert stops != () and (held or done[0] > 0 or what in ("the lines' table taken away", "the highest reading's table taken away", "a table more", "what writes as another does"))
    first, last = now["tail"][-2:]
    assert first[2] == 7 * (what == "the first run's cost")
    if what == "the last run's own cost":  # from rows that are another's nothing is charged: what is known is in the mark
        assert last[2] == 7 and any('"account_differs"' in row[-1] for row in now["unconfirmed"])
    elif what == "what writes as another does" and ms:  # nor is it where the book does not take it as it is written
        (_, _, _, own, kids, shown), = (json.loads(row[-1]) for row in now["unconfirmed"])
        assert last[2] == 0 and shown == pytest.approx([own, kids + ms / 1000])
    else:
        assert last[2] == ms
    assert later(path, 90.0, 90.0, ("cash", "run-9", "z", False))[:2] == ("refused", 0)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("where", ["the last charge's meter", "the look after the charge", "the look after what was booked"])
def test_and_so_at_the_readings_beside_it(tmp_path, monkeypatch, where, journal):
    """The entry's own connection writes in the meter's reading of the last charge itself, in that transaction, or as the book is
    looked at once more by another: neither is taken for the entry's own rows."""
    host, path, done = machine(), str(tmp_path / "t0.db"), []
    before_the_last_reading(monkeypatch, "the timing", lambda: more_time(host, 1000))
    charge, beside, looks = t0_timing.charge_after, t0_entry.Accounts.beside, []

    def write(db):
        done.append(db.execute(WRITTEN["the first run's cost"].format(first="speed-a")).rowcount)

    def charged(book, run_id, meter, *given, **more):
        def shown():
            if where == "the last charge's meter" and run_id == "speed-b" and not done:
                write(book._db)
            return meter()
        return charge(book, run_id, shown, *given, **more)

    def another(one):
        if sys._getframe(1).f_code.co_name == "last" and len(one._runs) == 2:
            looks.append(None)
            if not done and len(looks) == {"the look after the charge": 1, "the look after what was booked": 2}.get(where):
                write(one._book._db)
        return beside(one)

    monkeypatch.setattr(t0_timing, "charge_after", charged)
    monkeypatch.setattr(t0_entry.Accounts, "beside", another)
    found, *_ = timing(tmp_path, host, journal)
    assert done == [1] and (found.valid, found.used_ms, found.cost_ms) == (False, None, ()) and found.reason == "b:account_differs" and said_of(path)[0] != ()
    assert rows(path)["tail"][-1][1:3] == ("speed-b", int(where == "the look after what was booked"))


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("where", ["at the training's last charge", "at the evaluation's door", "at the evaluation's last charge"])
def test_a_meter_that_failed_once_stops_the_book_whatever_it_shows_afterwards(tmp_path, monkeypatch, where, journal):
    """As at the timing: what is known is booked, and nobody starts on it before it has been looked into."""
    host, paths, at, reads, kids = OnLinux(piece=4096), opened(monkeypatch), [], [], OnLinux.used.fget
    if where == "at the evaluation's door":
        once_charged(monkeypatch, "the trial", lambda: at.append(None), "run-t")
    else:
        charge, of = cash_trial.charge_after, LAST["the trial"] if "evaluation" in where else FIRST["the trial"]
        monkeypatch.setattr(cash_trial, "charge_after", lambda book, run_id, meter, **more: (run_id == of and at.append(None), charge(book, run_id, meter, **more))[1])

    def used(one):
        if at:
            reads.append(None)
            if len(reads) == 1:
                raise OSError("no meter")
        return kids(one)

    monkeypatch.setattr(OnLinux, "used", property(used))
    found, *_ = trial(tmp_path, host, journal=journal)
    now = rows(paths[0])
    assert reads and no_result(found, "the trial") and [row[-1] for row in now["trial"]] == [40, 1800][:2 if "evaluation's last" in where else 1]
    assert notes_of(paths[0])[0] == (("meter_went_back", ""),)
    assert now["tail"][-1][2] == 0 and [row[-2:] for row in now["anomaly"]] == [now["handover"][-1][2:4]]
    assert later(paths[0], 90.0, 90.0, ("cash", "run-9", "z", False))[:2] == ("refused", 0)


# ------------------------------------------------------------------------------------ the highest reading, once it is raised

BASE = {"the timing": 1.0, "the trial": 1.84}  # what the children have used when all is charged; this process's own is 1.0
ALL = {"the timing": 1000, "the trial": 1840}
RISES = {"its own": (0.125, 0.0), "its children's": (0.0, 0.125), "both": (0.125, 0.25)}
LOST = {  # what becomes of the one row, by what stood in the book before the entry came; the other writings are as ever
    "left out": "BEFORE UPDATE ON highest WHEN {when} BEGIN SELECT RAISE(IGNORE); END",
    "less put in its place": "AFTER UPDATE ON highest WHEN {when} BEGIN UPDATE highest SET own = OLD.own, children = OLD.children; END",
    "the row gone": "AFTER UPDATE ON highest WHEN {when} BEGIN DELETE FROM highest; END",
    "one count only": "AFTER UPDATE ON highest WHEN {when} BEGIN UPDATE highest SET own = NEW.own - 0.001; END"}
NO_MARK = ("CREATE TRIGGER nomark BEFORE INSERT ON unconfirmed WHEN NEW.trial_id LIKE '[\"account_differs\"%' BEGIN SELECT RAISE(IGNORE); END",)
NO_NOTE = ("CREATE TRIGGER nonote BEFORE INSERT ON anomaly WHEN NEW.own + NEW.children > 2.1 BEGIN SELECT RAISE(IGNORE); END",)


def notes_of(path):
    """`said_of`, without what the audit says since CASH-11A of the book's own rows as well (`calls_in_doubt`: a reading that is not its own, and
    the like): what the entry wrote in it to stop it is asked here. That it is stopped by either is asked of whoever comes next."""
    stops, *used = said_of(path)
    return (tuple(one for one in stops if one[0] != "calls_in_doubt"), *used)


def made_before(monkeypatch, tmp_path, entry, journal, *statements):
    """The book of `entry` as it stands before that comes: with the table of the highest reading, and what is said."""
    given = (f"PRAGMA journal_mode = {journal}",), (t0_entry._TOP,), (t0_entry._ODD,), *statements

    def make(path):
        last_look.TrialBook(path).close()  # its own tables first, as they are in any book
        last_look.changed(path, *given)

    if entry == "the timing":
        make(str(tmp_path / "t0.db"))
        return
    stored = last_look.held.retired.Stored
    monkeypatch.setattr(stored, "handed", lambda made, *more, real=stored.handed: (make(made.path), real(made, *more))[1])


def shown_last(monkeypatch, own, kids):
    """So much more of each count at the last reading, and at no other."""
    real = t0_entry.Accounts.past
    monkeypatch.setattr(t0_entry.Accounts, "past", lambda one, meter, *given: real(one, lambda: tuple(x + y for x, y in zip(meter(), (own, kids))), *given))


def nobody_ever(path, base, own, kids):
    """Lower, as it was shown and higher, by whatever name and for whichever share: nothing is called, and the book stays stopped."""
    for n, (mine, theirs) in enumerate(((1.0, base), (1.0 + own, base + kids), (2.0, 2.0), (90.0, 90.0))):
        for who in (last_look.WHO, ("cash", "run-9", "z", False), ("speed", "speed-b", "t0-b", False), ("mtt", f"other-{n}", "z", False)):
            assert later(path, mine, theirs, who)[:2] == ("refused", 0), (mine, theirs, who)
    assert said_of(path)[0] != ()


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
def test_a_highest_reading_that_was_left_out_is_no_timing_and_stays_so(tmp_path, monkeypatch, journal):
    """Review 8272: 125 ms at the last reading, and the one raising of the highest to it changed no row. Both arms were given out,
    (1.0, 1.0) was left as the highest, and the second of two entries under another name played a hand."""
    made_before(monkeypatch, tmp_path, "the timing", journal,
                ("CREATE TRIGGER omit BEFORE UPDATE ON highest WHEN NEW.children=1.125 BEGIN SELECT RAISE(IGNORE); END",))
    host, path = machine(), str(tmp_path / "t0.db")
    before_the_last_reading(monkeypatch, "the timing", lambda: more_time(host, 125_000))
    found, *_ = timing(tmp_path, host, journal)
    told = found.valid, found.cost_ms, found.used_ms, rows(path)["highest"], rows(path)["handover"][0][2:4], said_of(path)
    first, second = (later(path, now, now)[::2] for now in (1.0, 2.0))
    again = [(status, record.outcome.code) for status, record in (first, second)], len(rows(path)["trial"])
    assert (*told, *again) == (False, (), None, [(1, 1, 1.0, 1.0)], (1.0, 1.125), ((("settle_unconfirmed", ""), ("calls_in_doubt", "speed-b:not_its_reading")), 1125, 0),
                               [("refused", "settle_unconfirmed"), ("refused", "halted")], 2)  # (by the note of the first as well)
    assert found.reason == "b:account_differs"


@JOURNALS
@pytest.mark.parametrize("fault", LOST)
@pytest.mark.parametrize("rise", RISES)
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_highest_reading_that_is_not_what_was_shown_gives_nothing_out(tmp_path, monkeypatch, entry, rise, fault, journal):
    (own, kids), base = RISES[rise], BASE[entry]
    if fault == "one count only" and not own:
        pytest.skip("as where nothing is put in its place")
    if entry == "the trial" and (list(RISES).index(rise) + list(LOST).index(fault) + (journal == "WAL")) % 3:
        pytest.skip("the same way as the timing's, and each of these takes long")
    made_before(monkeypatch, tmp_path, entry, journal, ("CREATE TRIGGER lost " + LOST[fault].format(when=f"NEW.own > 1.05 OR NEW.children > {base + 0.05}"),))
    shown_last(monkeypatch, own, kids)
    host, paths = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    path, ms = str(tmp_path / "t0.db") if entry == "the timing" else paths[0], round(1000 * (own + kids))
    assert no_result(found, entry) and found.reason.endswith("account_differs"), found.reason
    assert said_of(path)[1:] == ((ALL[entry] + ms, 0) if entry == "the timing" else (0, ALL[entry] + ms))  # what is known is booked
    assert notes_of(path)[0] == (("settle_unconfirmed", ""),) and len(rows(path)["unconfirmed"]) == 1
    nobody_ever(path, base, own, kids)


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
@pytest.mark.parametrize("rise", RISES)
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_highest_reading_that_is_what_was_shown_lets_the_next_go_on_from_there(tmp_path, monkeypatch, entry, rise, journal):
    (own, kids), base = RISES[rise], BASE[entry]
    if entry == "the trial" and (rise == "both") != (journal == "WAL"):
        pytest.skip("each of these takes long")
    shown_last(monkeypatch, own, kids)
    host, paths = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    assert found.valid is True and rows(path)["highest"][0][2:] == pytest.approx((1.0 + own, base + kids)) and said_of(path)[0] == ()
    top = rows(path)["highest"][0][2:]
    assert later(path, *top, ("cash", "run-9", "z", False))[:2] == ("completed", 1) and said_of(path)[0] == ()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("fault", list(LOST)[:3])
@pytest.mark.parametrize("entry, when, kids", [("the timing", "as arm a is begun", 0.0), ("the timing", "as arm a is settled", 0.5), ("the timing", "as arm b is charged", 1.0),
                                               ("the trial", "as the training is settled", 0.04)])
def test_nor_is_it_gone_on_with_wherever_else_the_highest_is_raised(tmp_path, monkeypatch, entry, when, kids, fault, journal):
    """As a run is registered, as it is settled and as it is charged: nothing is begun on it and nothing given out."""
    if entry == "the trial" and (fault == "the row gone") != (journal == "WAL"):
        pytest.skip("each of these takes long")
    if when == "as arm a is begun":  # (the first raising there is puts the row in)
        made_before(monkeypatch, tmp_path, entry, journal, ("INSERT INTO highest VALUES (1, 0.25, 0.0)",),
                    ("CREATE TRIGGER lost " + LOST[fault].format(when="NEW.own > 0.25"),))
    else:
        made_before(monkeypatch, tmp_path, entry, journal, ("CREATE TRIGGER lost " + LOST[fault].format(when=f"abs(NEW.children - {kids}) < 0.0001"),))
    host, paths = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    groups = {"as arm a is begun": 0, "as arm b is charged": 2}.get(when, 1)
    assert no_result(found, entry) and host.sim.count("mkdir") == groups, found.reason
    nobody_ever(path, 2.0, 0.0, 0.0)


@JOURNALS
@pytest.mark.parametrize("no_note", [False, True])
def test_a_book_that_takes_no_mark_is_stopped_by_a_note_and_if_it_takes_none_by_what_it_says(tmp_path, monkeypatch, journal, no_note):
    """What was used is booked and the reading it leaves is above the highest there is: no book of an entry's says that."""
    made_before(monkeypatch, tmp_path, "the timing", journal, ("CREATE TRIGGER lost " + LOST["left out"].format(when="NEW.children > 1.05"),), NO_MARK, *[NO_NOTE][:no_note])
    host, path = machine(), str(tmp_path / "t0.db")
    before_the_last_reading(monkeypatch, "the timing", lambda: more_time(host, 125_000))
    found, *_ = timing(tmp_path, host, journal)
    now = rows(path)
    assert no_result(found, "the timing") and found.reason == "b:account_differs" and now["unconfirmed"] == [] and said_of(path)[1] == 1125
    assert [row[2:] for row in now["anomaly"]] == ([] if no_note else [("speed-b", 1.0, 1.125)])
    if no_note:  # the fault is over, and the first to come is turned away by its clock: that does not put the highest right
        last_look.changed(path, *((f"DROP TRIGGER {name}",) for name in ("lost", "nomark", "nonote")))
        assert enter(path, (2.0, 2.0), "run-9", "mtt", clock=no_clock)[1] == 0
    for one in ((2.0, 2.0), (1.0, 1.0), (90.0, 90.0)):
        assert later(path, *one)[:2] == ("refused", 0)
    # By the note; or, where none was taken, by the halt that is there in its place; and the first who came by then has left his own.
    assert notes_of(path)[0] == (*[("halted", "")][:no_note], ("meter_went_back", "")) and said_of(path)[1] == 1125


LATER_LOST = {  # the highest is raised, and what is written after it in the same transaction costs the book that row
    "gone with the reading left": "CREATE TRIGGER lost AFTER UPDATE ON handover WHEN NEW.own + NEW.children > {most} BEGIN DELETE FROM highest; END",
    "gone with the cost": "CREATE TRIGGER lost AFTER UPDATE ON tail WHEN NEW.ms > OLD.ms AND (SELECT own + children FROM highest) > {most} BEGIN DELETE FROM highest; END"}
NO_HALT = (t0_entry._HALT, "CREATE TRIGGER nohalt BEFORE INSERT ON halt BEGIN SELECT RAISE(IGNORE); END")
NO_HOLD = ("CREATE TRIGGER nohold BEFORE UPDATE ON tail WHEN OLD.held = 2 AND NEW.held = 1 BEGIN SELECT RAISE(IGNORE); END",)
TAKES = {  # what the book does not take, and what it is then stopped by
    "all": ((), "unconfirmed"), "no mark": (NO_MARK, "anomaly"), "no note": (NO_NOTE, "unconfirmed"), "no mark nor note": ((*NO_MARK, *NO_NOTE), "halt"),
    "no halt either": ((*NO_MARK, *NO_NOTE, *NO_HALT), "held"), "and no run held again": ((*NO_MARK, *NO_NOTE, *NO_HALT, *NO_HOLD), "highest")}


def asked_of(path, sql):
    with sqlite3.connect(path) as db:
        return db.execute(sql).fetchall()


def each_from_as_it_was_left(path, base, kids, *undone, told=True):
    """A copy of the book for each who comes: by the same name, another and for another task; lower, as shown, and straight away higher.
    Each goes to one of two copies, entered with groups of its own or called: no one's being turned away is the other's doing."""
    journal = asked_of(path, "PRAGMA journal_mode")[0][0]
    n = 0
    for own, theirs in ((1.0, base), (1.0, base + kids), (2.0, 2.0), (90.0, 90.0)):
        for who in (last_look.WHO, ("speed", "speed-b", "t0-b", False), ("speed", "run-9", "z", False), ("cash", "run-e", "z", False), ("cash", "run-9", "z", False), ("mtt", "run-9", "z", False)):
            for way in (lambda copy, own=own, theirs=theirs, who=who: later(copy, own, theirs, who)[:2] == ("refused", 0),
                        lambda copy, own=own, theirs=theirs, who=who: enter(copy, (own, theirs), who[1], who[0])[1] == 0):
                copy, n = f"{path}.{len(undone)}.{n}", n + 1
                with sqlite3.connect(path) as db, sqlite3.connect(copy) as to:
                    db.backup(to)
                last_look.changed(copy, (f"PRAGMA journal_mode = {journal}",), *((f"DROP TRIGGER IF EXISTS {name}",) for name in undone))
                was = rows(copy)["trial"]
                assert way(copy), (own, theirs, who)
                assert rows(copy)["trial"] == was and (said_of(copy)[0] != () or not told)


@JOURNALS
@pytest.mark.parametrize("takes", TAKES)
@pytest.mark.parametrize("fault", [*LOST, *LATER_LOST])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_raising_that_cost_the_highest_reading_leaves_the_book_stopped_from_the_commit_on(tmp_path, monkeypatch, entry, fault, takes, journal):
    """Reviews 8280583570 and 8281168983: the one row was gone by the entry's own writing, and the book was then like one from before
    the highest was kept: another task's run was begun on it. What was used is booked, and what stops the book is there by the same commit
    - seen in a copy made right after it, before the entry writes anything more - and is there when the entry is over."""
    base, (refused, by) = BASE[entry], TAKES[takes]
    if fault == "one count only":
        pytest.skip("nothing of this process's own is shown more here")
    if entry == "the trial" and ([*LOST, *LATER_LOST].index(fault) + list(TAKES).index(takes) + (journal == "WAL")) % 4 and (
            takes not in ("no mark", "and no run held again") or not fault.startswith(("the row gone", "gone with the reading"))):
        pytest.skip("the same way as the timing's, and each of these takes long")
    lost = ("CREATE TRIGGER lost " + LOST[fault].format(when=f"NEW.children > {base + 0.05}"),) if fault in LOST else (LATER_LOST[fault].format(most=1.0 + base + 0.05),)
    made_before(monkeypatch, tmp_path, entry, journal, (t0_entry._OVER,), (t0_entry._TAIL,), lost, *[(one,) for one in refused])
    shown_last(monkeypatch, 0.0, 0.125)
    host, paths = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch)
    at, charge = str(tmp_path / "as-committed.db"), t0_entry.charge_after

    def charged(book, *given, **more):  # the last reading's: nothing of the entry's comes between its commit and the copy
        found = charge(book, *given, **more)
        with sqlite3.connect(book._path) as db, sqlite3.connect(at) as to:
            db.backup(to)
        return found

    monkeypatch.setattr(t0_entry, "charge_after", charged)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    monkeypatch.setattr(t0_entry, "charge_after", charge)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    last_look.changed(at, (f"PRAGMA journal_mode = {journal}",))
    assert no_result(found, entry) and found.reason.endswith("account_differs"), found.reason
    for one in (at, path):
        now, (stops, *used) = rows(one), said_of(one)
        halts = asked_of(one, "SELECT * FROM halt") if by == "halt" else []
        assert used == ([ALL[entry] + 125, 0] if entry == "the timing" else [0, ALL[entry] + 125])
        assert now["handover"][-1][2:4] == pytest.approx((1.0, base + 0.125))
        rest = tuple(one for one in stops if one[0] != "calls_in_doubt")
        assert (rest != ()) == (by != "highest") and stops != ()  # (of that one the account says it by the book's own rows: CASH-11A)
        assert (len(now["unconfirmed"]), len(now["anomaly"]), len(halts), now["tail"][-1][-1]) == (by == "unconfirmed", by == "anomaly", by == "halt", 1 if by == "held" else 2)
        if by in ("unconfirmed", "anomaly", "halt"):
            assert rest == ({"unconfirmed": ("settle_unconfirmed", ""), "anomaly": ("meter_went_back", ""), "halt": ("halted", "")}[by],)
        if fault in LOST or by == "highest":  # the raising that was none is taken back; the row that was lost is there again, as it was
            assert now["highest"][0][2:] == pytest.approx((1.0, base))
        each_from_as_it_was_left(one, base, 0.125)
    each_from_as_it_was_left(at, base, 0.125, "lost", "nomark", "nonote", "nohalt", "nohold")  # and with what was wrong put right


@JOURNALS
@pytest.mark.parametrize("how", ["ROLLBACK, 'no'", "ABORT, 'no'", "IGNORE"])
@pytest.mark.parametrize("where", ["the mark", "the mark and the note", "the highest", "the cost", "the reading left"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_last_charge_that_is_taken_back_whole_leaves_the_book_stopped_by_what_was_there_before_it(tmp_path, monkeypatch, entry, where, how, journal):
    """Review 8282097902: what one refusal took back, the stop with it, was tried again and taken back again, and the book was as it had
    been before the reading. Seen in a copy made as the charge has failed, before anything is written for that, and at the end. What was
    shown is in the cost, or it is said by what stops the book: not both."""
    base = BASE[entry]
    if entry == "the trial" and where not in ("the mark", "the highest") or entry == "the trial" and how != "ROLLBACK, 'no'" and (journal == "WAL") != (where == "the mark"):
        pytest.skip("the same way as the timing's, and each of these takes long")
    lost = LATER_LOST["gone with the reading left"].format(most=1.0 + base + 0.05)
    nomark, nonote = (one.replace("IGNORE", how) for one in (*NO_MARK, *NO_NOTE))
    faults = {"the mark": (lost, nomark), "the mark and the note": (lost, nomark, nonote),
              "the highest": (f"CREATE TRIGGER lost BEFORE UPDATE ON highest WHEN NEW.children > {base + 0.05} BEGIN SELECT RAISE({how}); END",),
              "the cost": (f"CREATE TRIGGER lost BEFORE UPDATE ON tail WHEN NEW.ms > OLD.ms AND (SELECT children FROM highest) > {base + 0.05} BEGIN SELECT RAISE({how}); END",),
              "the reading left": (f"CREATE TRIGGER lost BEFORE UPDATE ON handover WHEN NEW.children > {base + 0.05} BEGIN SELECT RAISE({how}); END",)}[where]
    made_before(monkeypatch, tmp_path, entry, journal, (t0_entry._OVER,), (t0_entry._TAIL,), *[(one,) for one in faults])
    shown_last(monkeypatch, 0.0, 0.125)
    host, paths = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch)
    at, stop, charge, on = str(tmp_path / "as-it-failed.db"), t0_entry.Accounts.stop, t0_entry.charge_after, []

    def copied(book):
        if on and not on[1:]:
            on.append(None)
            with sqlite3.connect(book._path) as db, sqlite3.connect(at) as to:
                db.backup(to)

    def stopped(one, *given, **more):
        if not one._book._db.in_transaction:
            copied(one._book)
        return stop(one, *given, **more)

    def charged(book, *given, **more):
        on[:] = [None]
        found = charge(book, *given, **more)
        copied(book)
        return found

    monkeypatch.setattr(t0_entry, "charge_after", charged)
    monkeypatch.setattr(t0_entry.Accounts, "stop", stopped)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    monkeypatch.setattr(t0_entry, "charge_after", charge)
    monkeypatch.setattr(t0_entry.Accounts, "stop", stop)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    last_look.changed(at, (f"PRAGMA journal_mode = {journal}",))
    assert no_result(found, entry) and found.reason.endswith(("account_differs", "line_lost")), found.reason
    for one in (at, path):
        now, (stops, *used) = rows(one), said_of(one)
        more = sum(used) - ALL[entry]
        halts = asked_of(one, "SELECT reason FROM halt") if asked_of(one, "SELECT count(*) FROM sqlite_master WHERE name = 'halt'") == [(1,)] else []
        said = [json.loads(text)[-1] for text, in (*[row[-1:] for row in now["unconfirmed"]], *halts)] + [list(row[-2:]) for row in now["anomaly"]]
        assert more in (0, 125) and now["handover"][-1][2:4] == pytest.approx((1.0, base + more / 1000)) and stops != ()
        if one == path and not more:
            assert any(type(pair) is list and pair == pytest.approx([1.0, base + 0.125]) for pair in said), said
        each_from_as_it_was_left(one, base, 0.125)
        each_from_as_it_was_left(one, base, 0.125, "lost", "nomark", "nonote")


BUMP = """CREATE TRIGGER bump AFTER INSERT ON unconfirmed WHEN NEW.trial_id LIKE '%charge_open%' AND NEW.trial_id LIKE '%{last}%'
BEGIN UPDATE hits SET n = n + 1; UPDATE tail SET ms = ms + 7 WHERE run_id = '{first}' AND (SELECT n FROM hits) = {nth}; END"""
HITS = ("CREATE TABLE hits (n INTEGER NOT NULL)", "INSERT INTO hits VALUES (0)")


@JOURNALS
@pytest.mark.parametrize("nth", [1, 2, "the last alone", None])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_another_run_that_is_changed_as_a_charge_is_put_under_way_is_no_valid_result(tmp_path, monkeypatch, entry, nth, journal):
    """Review 8283595865: all that was changed with the record was taken for this entry's own, and the last charge has no look at the other
    runs. 7 ms more of the first run's than were ever reported. (The counter is a change too, and is found at the first.) `the last alone`:
    nothing is changed at the first. Without any of it, it is a result."""
    if entry == "the trial" and (nth in (1, 2) or nth is None and journal == "DELETE"):
        pytest.skip("the same way as the timing's, and each of these takes long")
    first = "speed-a" if entry == "the timing" else "run-t"
    made_before(monkeypatch, tmp_path, entry, journal, (t0_entry._OVER,), (t0_entry._TAIL,), *[(one,) for one in HITS], *[(BUMP.format(last=LAST[entry], first=first, nth=nth),)][:type(nth) is int])
    shown_last(monkeypatch, 0.0, 0.125)
    puts, put_there = [], t0_entry._Open._put

    def more(one, way):
        there = put_there(one, way)
        puts.append(one.run_id)
        if puts.count(LAST[entry]) == 2 and one.run_id == LAST[entry]:
            one.db.execute("UPDATE tail SET ms = ms + 7 WHERE run_id = ?", (first,))  # as a trigger does, in the same transaction
        return there

    if nth == "the last alone":
        monkeypatch.setattr(t0_entry._Open, "_put", more)
    host, paths = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    stops, *used = said_of(path)
    if nth is None:
        assert not no_result(found, entry) and stops == () and sum(used) == ALL[entry] + 125
        return
    assert (asked_of(path, "SELECT n FROM hits")[0][0] >= 1 or puts.count(LAST[entry]) == 2) and no_result(found, entry) and found.reason.endswith("account_differs"), found.reason
    assert stops != () and sum(used) in (ALL[entry] + (0 if nth == 2 else 7), ALL[entry] + (125 if nth == 2 else 132))
    each_from_as_it_was_left(path, BASE[entry], 0.125)
    each_from_as_it_was_left(path, BASE[entry], 0.125, "bump")


def at_its_last(monkeypatch, entry, where):
    """125 ms more in the first reading of the machine's own count after the entry came to `where`: [what that showed] from then on."""
    module, last, on, hit, kids = t0_timing if entry == "the timing" else cash_trial, LAST[entry], [], [], OnLinux.used.fget
    charge, past = module.charge_after, t0_entry.Accounts.past

    def charged(book, run_id, *given, **more):
        on.extend([1] if run_id == last and where == "the last charge" else [])
        found = charge(book, run_id, *given, **more)
        on.extend([1] if where == "the evaluation's door" else [])
        return found

    def used(one):
        if on and not hit:
            more_time(host_of[0], 125_000)
            hit.append(sum(kids(one).values()) / 1e6)
        return kids(one)

    host_of = [machine() if entry == "the timing" else OnLinux(piece=4096)]
    monkeypatch.setattr(module, "charge_after", charged)
    monkeypatch.setattr(OnLinux, "used", property(used))
    if where == "the last reading":
        monkeypatch.setattr(t0_entry.Accounts, "past", lambda *given: (on.append(1), past(*given))[1])
    return host_of[0], hit


def costs_nobody(path, base):
    """Whoever comes, by a meter that shows what was booked, more, or much more: nothing is begun. The book is not changed by asking."""
    for n, kids in enumerate((base, base + 0.0625, base + 0.125, 9.0)):
        for who in (last_look.WHO, ("cash", "run-9", "z", False), ("mtt", f"other-{n}", "z", False)):
            assert later(path, 1.0, kids, who)[:2] == ("refused", 0), (kids, who)


@JOURNALS
@pytest.mark.parametrize("where", ["the last charge", "the last reading"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_an_entry_that_is_broken_off_in_its_own_reader_once_the_meter_has_answered_says_it(tmp_path, monkeypatch, entry, where, journal):
    """Found beside review 8285079439: to the charge that was a meter that had not come back, and the record was taken out."""
    if entry == "the trial" and journal == "DELETE":
        pytest.skip("the same way as the timing's, and each of these takes long")
    module, paths = t0_timing if entry == "the timing" else cash_trial, opened(monkeypatch)
    (host, hit), finite = at_its_last(monkeypatch, entry, where), module._finite

    def broken(x):
        if len(hit) == 1:
            hit.append(None)
            raise KeyboardInterrupt
        return finite(x)

    monkeypatch.setattr(module, "_finite", broken)
    with pytest.raises(KeyboardInterrupt):
        (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    path, base = str(tmp_path / "t0.db") if entry == "the timing" else paths[0], BASE[entry]
    last_look.changed(path, (f"PRAGMA journal_mode = {journal}",))
    assert hit[0] == pytest.approx(base + 0.125) and [json.loads(row[-1])[-1] for row in rows(path)["unconfirmed"]] == [pytest.approx([1.0, base + 0.125])]
    costs_nobody(path, base)


@JOURNALS
@pytest.mark.parametrize("off", [True, False])
@pytest.mark.parametrize("lost", [0, 1])
@pytest.mark.parametrize("none", [float("nan"), None, -1.0])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_one_count_that_is_none_at_the_last_reading_takes_nothing_of_the_other_with_it(tmp_path, monkeypatch, entry, none, lost, off, journal):
    """Review 8287718664: 125 ms more by the one count and no number by the other are booked, with a note; broken off then, they are said."""
    if entry == "the trial" and (none is None or none == -1.0 or lost == 1 or journal == "DELETE"):
        pytest.skip("the same way as the timing's, and each of these takes long")
    made_before(monkeypatch, tmp_path, entry, journal, (t0_entry._OVER,))
    real, base = t0_entry.Accounts.past, BASE[entry]

    def cut():
        raise KeyboardInterrupt

    def past(one, meter, late, *given):
        def shown():
            now = meter()
            return (none, now[1] + 0.125) if lost == 0 else (now[0] + 0.125, none)
        return real(one, shown, cut if off else late, *given)

    monkeypatch.setattr(t0_entry.Accounts, "past", past)
    host, paths, go = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch), timing if entry == "the timing" else trial
    if off:
        with pytest.raises(KeyboardInterrupt):
            go(tmp_path, host, journal=journal)
    else:
        found, *_ = go(tmp_path, host, journal=journal)
        assert no_result(found, entry)
    path, known = str(tmp_path / "t0.db") if entry == "the timing" else paths[0], [1.0 + 0.125 * lost, base + 0.125 * (1 - lost)]
    last_look.changed(path, (f"PRAGMA journal_mode = {journal}",))
    stops, *used = said_of(path)
    said = [json.loads(row[-1])[-1] for row in rows(path)["unconfirmed"]] if off else [list(row[-2:]) for row in rows(path)["anomaly"]]
    assert stops != () and sum(used) == ALL[entry] + (0 if off else 125) and said == [pytest.approx(known)]
    costs_nobody(path, base)


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@pytest.mark.parametrize("how", ["gone then", "broken off as it is charged", "turned away"])
def test_what_is_shown_at_the_evaluation_s_door_is_booked_or_stops_the_book(tmp_path, monkeypatch, how):
    """The trial's process gone between its own reading before the evaluation and that run's claim: 125 ms more were known of the training's
    than anybody was charged, and the next began. As between the timing's arms the book is held open by then. An evaluation that is turned
    away by the clock costs the training what was shown, once, and leaves the book to others."""
    paths, at, since, left = opened(monkeypatch), str(tmp_path / "then.db"), cash_trial._since, cash_trial._left
    (host, hit), copies = at_its_last(monkeypatch, "the trial", "the evaluation's door"), []

    def then(*given):
        if hit and not copies:
            copies.append(at)
            with sqlite3.connect(paths[0]) as db, sqlite3.connect(at) as to:
                db.backup(to)
            if how != "gone then":
                host.sim.now += 60_000_000
        return since(*given)

    def broken(*given):
        if copies:
            raise KeyboardInterrupt
        return left(*given)

    monkeypatch.setattr(cash_trial, "_since", then)
    if how == "broken off as it is charged":
        monkeypatch.setattr(cash_trial, "_left", broken)
        with pytest.raises(KeyboardInterrupt):
            trial(tmp_path, host, journal="WAL")
    else:
        found, *_ = trial(tmp_path, host, journal="WAL")
        assert no_result(found, "the trial") is (how == "turned away")
    path = paths[0]
    last_look.changed(path, ("PRAGMA journal_mode = WAL",))
    assert notes_of(at)[0] == (("settle_unconfirmed", ""),) and rows(at)["handover"][0][3] == pytest.approx(0.04)
    costs_nobody(at, 0.04)
    if how == "broken off as it is charged":
        costs_nobody(path, 0.04)
    elif how == "turned away":
        assert found.reason == "evaluation:wall_overrun" and said_of(path) == ((), 0, 165)
        assert later(path, 1.0, 0.165, ("cash", "run-9", "z", False))[0] == "completed"


AS_REGISTERED = {"its row": "AFTER INSERT ON run WHEN NEW.run_id = '{new}'",
                 "the other cleared": "AFTER UPDATE OF state ON run WHEN NEW.state = 'cleared' AND (SELECT count(*) FROM run WHERE run_id = '{last}')",
                 "the reading taken": "AFTER DELETE ON handover WHEN OLD.run_id = '{last}'", "the note out": "AFTER DELETE ON anomaly WHEN OLD.run_id = '{new}'",
                 "where it begins": "AFTER INSERT ON begun WHEN NEW.run_id = '{new}'", "the first run's row": "AFTER INSERT ON run WHEN NEW.run_id = '{last}'",
                 "the first run's note": "AFTER INSERT ON anomaly WHEN NEW.run_id = '{last}'", "its note": "AFTER INSERT ON anomaly WHEN NEW.run_id = '{new}'", "nothing": None}


@pytest.mark.usefixtures("stand_in_calls_here")  # the runs before it were called here, by no supervisor: no record of any
@JOURNALS
@pytest.mark.parametrize("old", ["speed-0", "cash-0"])
@pytest.mark.parametrize("on", AS_REGISTERED)
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_another_run_that_is_changed_as_one_is_registered_is_no_valid_result(tmp_path, monkeypatch, entry, on, old, journal):
    """Found beside review 8285079439: 7 ms more of an old run, written with what registers the next and takes the last one over, were from
    there on what that old run was held to - a result, and nothing said so."""
    if entry == "the trial" and (on not in ("its row", "the first run's note", "nothing") or old == "speed-0" or journal == "DELETE"):
        pytest.skip("the same way as the timing's, and each of these takes long")
    last, new = ("speed-a", "speed-b") if entry == "the timing" else ("run-t", "run-e")
    was = []

    def make(path):
        last_look.TrialBook(path).close()
        last_look.changed(path, (f"PRAGMA journal_mode = {journal}",))
        last_look.days_before(path, SimpleNamespace(own=0.0), ("cash", "cash-0", "c"), ("speed", "speed-0", "s"))
        last_look.changed(path, (t0_entry._BEGUN,))
        if AS_REGISTERED[on]:
            last_look.changed(path, (f"CREATE TRIGGER seven {AS_REGISTERED[on].format(new=new, last=last)} BEGIN UPDATE tail SET ms = ms + 7 WHERE run_id = '{old}'; END",))
        was.append(costs(path))

    costs = lambda path: {row[1]: row[2] for row in rows(path)["tail"]}
    if entry == "the timing":
        host, path = machine(), str(tmp_path / "t0.db")
        make(path)
        more_time(host, 500_000)
        found, *_ = timing(tmp_path, host, journal)
    else:
        host, paths, stored = OnLinux(piece=4096), opened(monkeypatch), last_look.held.retired.Stored
        last_look.room(monkeypatch)
        monkeypatch.setattr(stored, "handed", lambda made, *more, real=stored.handed: (make(made.path), real(made, *more))[1])
        found, *_ = trial(tmp_path, host, journal=journal)
        path = paths[0]
    assert costs(path)[old] == was[0][old]  # (what was written with the registration is taken back with it)
    assert no_result(found, entry) is (on != "nothing")
    stopped = said_of(path)[0] != ()
    assert stopped or on in ("nothing", "the first run's note", "its note")  # (what never came into the book left it as it was)
    if stopped:
        last_look.changed(path, ("DROP TRIGGER seven",))
        for who in (last_look.WHO, ("cash", "run-9", "z", False), ("mtt", "other", "z", False)):
            assert later(path, 9.0, 9.0, who)[:2] == ("refused", 0), who


@JOURNALS
@pytest.mark.parametrize("where", ["at the clock right after it", "before it is booked", "as it is booked"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_an_entry_that_is_broken_off_once_its_last_reading_is_known_leaves_the_book_stopped_and_says_it(tmp_path, monkeypatch, entry, where, journal):
    """Review 8283595865: what was known to be used was in no account, and nothing said so. Nor from the reading to where it is booked
    (review 8285079439). In a copy made then and there - the process is gone - and as the entry has ended."""
    made_before(monkeypatch, tmp_path, entry, journal, (t0_entry._OVER,))
    shown_last(monkeypatch, 0.0, 0.125)
    host, paths, real, base = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch), t0_entry.Accounts.booked, BASE[entry]

    def booked(one, over=False, also=0):
        if where == "before it is booked":
            broken()
        return real(one, broken, also)

    def broken():
        with sqlite3.connect(one_book()) as db, sqlite3.connect(at) as to:
            db.backup(to)
        raise KeyboardInterrupt

    past, at = t0_entry.Accounts.past, str(tmp_path / "then.db")
    one_book = lambda: str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    monkeypatch.setattr(t0_entry.Accounts, "booked", booked)
    if where == "at the clock right after it":
        monkeypatch.setattr(t0_entry.Accounts, "past", lambda one, meter, late, *given: past(one, meter, broken, *given))
    with pytest.raises(KeyboardInterrupt):
        (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    stops, *used = said_of(path)
    assert stops == (("settle_unconfirmed", ""),) and sum(used) == ALL[entry]
    assert [json.loads(row[-1])[-1] for row in rows(path)["unconfirmed"]] == [pytest.approx([1.0, base + 0.125])]
    last_look.changed(at, (f"PRAGMA journal_mode = {journal}",))
    assert notes_of(at) == (stops, *used) and [json.loads(row[-1])[0] for row in rows(at)["unconfirmed"]] == ["charge_open"]
    for one in (at, path):
        each_from_as_it_was_left(one, base, 0.125)


@JOURNALS
@pytest.mark.parametrize("rise", RISES)
def test_a_note_in_the_place_of_the_mark_says_what_was_shown_and_not_booked(tmp_path, monkeypatch, journal, rise):
    (own, kids) = RISES[rise]
    made_before(monkeypatch, tmp_path, "the timing", journal, NO_MARK, (t0_entry._OVER,),
                ("CREATE TRIGGER nomove BEFORE UPDATE ON handover WHEN NEW.own > 1.05 OR NEW.children > 1.05 BEGIN SELECT RAISE(ABORT, 'no'); END",))
    shown_last(monkeypatch, own, kids)
    found, *_ = timing(tmp_path, machine(), journal)
    path = str(tmp_path / "t0.db")
    now = rows(path)
    assert no_result(found, "the timing") and said_of(path)[1] == 1000
    assert [json.loads(row[-1])[:2] for row in now["unconfirmed"]] == [["charge_open", "speed-b"]]  # (that the charge did not end: it says no more)
    assert [row[2:] for row in now["anomaly"]] == [("speed-b", 1.0 + own, 1.0 + kids)]
    nobody_ever(path, 1.0, own, kids)


@JOURNALS
@pytest.mark.parametrize("what, nth", [("FROM run WHERE", 0), ("FROM trial WHERE", 0), ("FROM tail WHERE", 0), ("FROM handover WHERE", 0), ("FROM tail WHERE", 1)])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_rows_that_cannot_be_read_as_the_second_run_takes_over_end_the_entry_and_the_first_is_charged(tmp_path, monkeypatch, entry, what, nth, journal):
    """Once, with 125 ms more used by then. (It came out of both entries as an exception, and the timing had not booked them.)"""
    host, paths = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch)
    failed = one_read_fails(monkeypatch, what, nth, lambda db: (more_time(host, 125_000), getattr(db, "_told", lambda: None)()))
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    assert len(failed) == nth + 1 and no_result(found, entry) and found.reason == ("a:line_lost" if entry == "the timing" else "training:line_lost")
    assert notes_of(path) == ((("settle_unconfirmed", ""),), *((625, 0) if entry == "the timing" else (0, 165)))
    nobody_ever(path, 2.0, 0.0, 0.0)


@pytest.mark.parametrize("entry, journal", [("the timing", "DELETE"), ("the timing", "WAL"), ("the trial", "DELETE")])
def test_a_note_of_a_meter_that_failed_which_the_book_does_not_take_is_a_mark(tmp_path, monkeypatch, entry, journal):
    made_before(monkeypatch, tmp_path, entry, journal, (t0_entry._OVER,),
                (f"CREATE TRIGGER nonote BEFORE INSERT ON anomaly WHEN (SELECT count(*) FROM handover WHERE run_id = '{LAST[entry]}') BEGIN SELECT RAISE(IGNORE); END",))
    real, on = t0_entry.Accounts.past, []

    def past(one, meter, *given):
        def shown():
            on.append(None)
            raise OSError("no meter")
        return real(one, shown, *given)

    monkeypatch.setattr(t0_entry.Accounts, "past", past)
    host, paths = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch)
    found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    assert on and no_result(found, entry) and rows(path)["anomaly"] == [] and notes_of(path)[0] == (("settle_unconfirmed", ""),)
    nobody_ever(path, BASE[entry], 0.0, 0.0)


@JOURNALS
@pytest.mark.parametrize("then", ["in the meter", "lower", "no number", "at the clock", "not at all"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_what_was_shown_between_the_runs_is_said_whatever_breaks_off_the_charge_of_it(tmp_path, monkeypatch, entry, then, journal):
    """125 ms more by the one count as the second run was to begin, and the charge of them to the first broken off: as the meter is asked, or as
    it has shown less, or no number, since. What a reader was shown is said, and not only its last word."""
    if entry == "the trial" and (journal == "DELETE" or then == "no number"):
        pytest.skip("the same way as the timing's, and each of these takes long")
    timed, state = entry == "the timing", {"at": 0, "asked": 0}
    module, first = (t0_timing, "speed-a") if timed else (cash_trial, "run-t")
    charge, finite, tick = module.charge_after, module._finite, t0_timing._tick if timed else cash_trial._first

    def charged(book, run_id, meter, *args, **kw):
        state["at"] += state["at"] == 1
        found = charge(book, run_id, meter, *args, **kw)
        state["at"] += state["at"] == 0 and run_id == first
        return found

    def changed(meter):
        def read():
            own, children = meter()
            if state["at"] == 1:
                state["door"] = own + 0.125, children if then == "at the clock" else float("nan")
                return state["door"]
            if state["at"] == 2:
                state["asked"] += 1
                if state["asked"] == 1 and then == "in the meter":
                    raise KeyboardInterrupt
                if state["asked"] == 1 and then in ("lower", "no number"):
                    state["cut"] = True
                    return (own + 0.0625 if then == "lower" else float("nan")), children
                return own + 0.125, children
            return own, children
        return read

    def judged(x):
        if state.pop("cut", False):
            raise KeyboardInterrupt
        return finite(x)

    def ticked(read, *args):
        if then == "at the clock" and "door" in state and state.setdefault("once", True):
            state["once"] = False
            raise KeyboardInterrupt
        return tick(read, *args)

    monkeypatch.setattr(module, "charge_after", charged)
    monkeypatch.setattr(module, "_finite", judged)
    monkeypatch.setattr(module, "_tick" if timed else "_first", ticked)
    if timed:
        of = t0_timing._OrderedCounts.of
        monkeypatch.setattr(t0_timing._OrderedCounts, "of", lambda one, meter: of(one, changed(meter)))
    else:
        meters, made = cash_trial._Seen.meters, {}
        monkeypatch.setattr(cash_trial._Seen, "meters", lambda one, readers: meters(one, [made.setdefault(read, changed(read)) for read in readers]))
    host, paths = machine() if timed else OnLinux(piece=4096), opened(monkeypatch)
    with contextlib.suppress(KeyboardInterrupt) if then == "not at all" else pytest.raises(KeyboardInterrupt):
        (timing if timed else trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if timed else paths[0]
    last_look.changed(path, (f"PRAGMA journal_mode = {journal}",))
    there = rows(path)
    left, ms = {row[1]: row[2] for row in there["handover"]}[first], {row[1]: row[2] for row in there["tail"]}[first]
    said = [one[-1][0] for one in (json.loads(row[-1]) for row in there["unconfirmed"]) if one[0] == "account_differs" and one[-1]]
    if timed and then == "at the clock":  # before anything was charged: left to the run the mark names, by this meter, and to no other
        assert ms == 0 and said == [] and len(there["unconfirmed"]) == 1
        said = [state["door"][0]]
    assert left == state["door"][0] and ms == 125 or ms == 0 and said == [state["door"][0]], (there, state)
    charged = ms == 125 and then == "at the clock" and not timed  # (both counts could be told, and the whole was charged: nothing is left to be said)
    for now in ((left, 9.0), (9.0, 9.0)):
        for run in (("mtt", "run-9", "z", False), ("cash", "run-8", "z", False)):
            assert charged or later(path, *now, run)[1] == 0


class Turned:
    """The entry's own connection, on which one statement fails or is broken off, once, where `who` asks it: before it is done, or `after`."""

    def __init__(self, db, sql, who, error, after=False):
        self._db, self._sql, self._who, self._error, self._after = db, sql, who, error, after

    def __getattr__(self, name):
        return getattr(self._db, name)

    def execute(self, sql, *given):
        if sql == self._sql and self._error is not None:
            frame, names = sys._getframe(1), []
            while frame and len(names) < 12:
                names.append(frame.f_code.co_name)
                frame = frame.f_back
            if self._who in names:
                error, self._error = self._error, None
                if self._after:
                    self._db.execute(sql, *given)
                raise error
        return self._db.execute(sql, *given)


WRONG_ONCE = {"broken off before it": ("last", "COMMIT", "stop", KeyboardInterrupt(), False), "broken off after it": ("last", "COMMIT", "stop", KeyboardInterrupt(), True),
              "not at all": ("last", "COMMIT", "stop", None, False), "failed": ("rested", "BEGIN IMMEDIATE", "end", sqlite3.OperationalError("disk I/O error"), False)}


def found_and_written_once(tmp_path, monkeypatch, entry, runs, how, journal):
    """The book after an entry of which 7 ms were written to the first run by another, which it found with `runs` of its own settled, and the
    writing of the stop went wrong once, as `how` says (`WRONG_ONCE`)."""
    look, sql, who, error, after = WRONG_ONCE[how]
    host, paths, looks = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch), []
    at = lambda: str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    real = getattr(t0_entry.Accounts, look)

    def asked(one):
        if not looks and len(one._runs) == runs:
            last_look.changed(at(), ("UPDATE tail SET ms = ms + 7 WHERE run_id = ?", FIRST[entry]))
            looks.append([list(row) for row in rows(at())["tail"]])
            one._book._db._inner = Turned(one._book._db._inner, sql, who, error, after)
            looks.append(one._book._db._inner)
        return real(one)

    monkeypatch.setattr(t0_entry.Accounts, look, asked)
    with pytest.raises(KeyboardInterrupt) if type(error) is KeyboardInterrupt else contextlib.nullcontext():
        found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
        assert not found.valid
    assert looks and looks[1]._error is None and [list(row) for row in rows(at())["tail"]] == looks[0]  # (what was charged is, once)
    return at()


@JOURNALS
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("runs, how", [*[(runs, how) for runs in (1, 2) for how in WRONG_ONCE if how != "failed"], (2, "failed")])
def test_a_change_an_entry_has_found_stops_the_book_though_the_writing_of_that_went_wrong_once(tmp_path, monkeypatch, entry, runs, how, journal):
    """Reviews 8291232821, 8292611662: what was written of it and not committed was taken for a stop by the connection that had it open; and where the
    one try failed there was none. By another connection, once the book is closed, it is there."""
    path = found_and_written_once(tmp_path, monkeypatch, entry, runs, how, journal)
    assert notes_of(path)[0] == (("settle_unconfirmed", ""),)
    for who in (("mtt", "run-9", "z", False), ("speed", FIRST[entry], "z", False), ("cash", FIRST[entry], "z", False)):
        assert later(path, 9.0, 9.0, who)[:2] == ("refused", 0)


@JOURNALS
def test_a_meter_seen_to_go_back_between_the_charges_is_noted_though_the_note_was_broken_off(tmp_path, monkeypatch, journal):
    """It showed less and then more again: there is nothing of it but the note."""
    of, charge, dips = t0_timing._OrderedCounts.of, t0_timing.charge_after, []

    def dipped(one, meter):
        return of(one, lambda: (meter()[0] - 0.125, meter()[1]) if dips == [1] else meter())

    def charged(book, run_id, meter, *given, **more):
        if run_id == LAST["the timing"] and not dips:
            dips.append(1)
            meter()
            dips.append(2)
            book._db._inner = Turned(book._db._inner, "COMMIT", "note_back", KeyboardInterrupt())
        return charge(book, run_id, meter, *given, **more)

    monkeypatch.setattr(t0_timing._OrderedCounts, "of", dipped)
    monkeypatch.setattr(t0_timing, "charge_after", charged)
    with pytest.raises(KeyboardInterrupt):
        timing(tmp_path, machine(), journal=journal)
    path = str(tmp_path / "t0.db")
    assert dips == [1, 2] and len(rows(path)["anomaly"]) == 1 and ("meter_went_back", "") in said_of(path)[0]
    assert later(path, 9.0, 9.0, ("mtt", "run-9", "z", False))[:2] == ("refused", 0)


@JOURNALS
@pytest.mark.parametrize("how", ["nothing is read", "nothing is taken"])
def test_between_the_arms_the_meter_is_not_asked_where_nothing_would_stop_the_book(tmp_path, monkeypatch, how, journal):
    """Arm a's closing was refused for that, and then its counts were read all the same: 125 ms that were in no charge and nowhere said."""
    path, on, asked, last, end, of = str(tmp_path / "t0.db"), [], [], t0_entry.Accounts.last, t0_entry.Accounts.end, t0_timing._OrderedCounts.of
    triggers = [sql for sql in NOT_TAKEN if sql.startswith("CREATE TRIGGER")]

    def failing(one):
        db = one._book._db._inner
        if how == "nothing is read":
            db.set_authorizer(lambda action, *_: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_READ else sqlite3.SQLITE_OK)
        else:
            last_look.changed(path, (t0_entry._HALT,), *((sql,) for sql in triggers))
        on.append(db)
        return last(one)

    def ended(one):
        end(one)
        for db in on:
            db.set_authorizer(None)

    monkeypatch.setattr(t0_entry.Accounts, "last", failing)
    monkeypatch.setattr(t0_entry.Accounts, "end", ended)
    monkeypatch.setattr(t0_timing._OrderedCounts, "of", lambda one, meter: of(one, lambda: (on and asked.append(1), meter())[1]))
    found, *_ = timing(tmp_path, machine(), journal=journal)
    assert on and not found.valid and asked == [] and rows(path)["tail"][0][2] == 0


class Nth(Turned):
    """The same on the `nth` statement of all, from when it is put there."""

    def __init__(self, db, nth, error, after=False):
        super().__init__(db, None, None, error, after)
        self.left = nth

    def execute(self, sql, *given):
        self.left -= 1
        if self.left == 0:
            error, self._error = self._error, None
            if self._after:
                self._db.execute(sql, *given)
            raise error
        return self._db.execute(sql, *given)


@JOURNALS
@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("arm", ["speed-a", "speed-b"])
def test_a_meter_seen_to_go_back_stops_the_book_wherever_the_closing_before_the_note_is_broken_off(tmp_path, monkeypatch, arm, after, journal):
    """The note was kept from being lost where it was written, and the way to it was not: the charge before it was broken off, and nobody knew."""
    of, charge, state = t0_timing._OrderedCounts.of, t0_timing.charge_after, {}

    def dipped(one, meter):
        return of(one, lambda: (meter()[0] - 0.125, meter()[1]) if state.get("dip") == 1 else meter())

    def charged(book, run_id, meter, *given, **more):
        if run_id == arm and "dip" not in state:
            state["dip"] = 1
            meter()
            state["dip"], inner = 2, book._db._inner
            state["at"] = book._db._inner = Nth(inner, state["n"], KeyboardInterrupt(), after)
            try:
                return charge(book, run_id, meter, *given, **more)
            finally:
                book._db._inner = inner
        return charge(book, run_id, meter, *given, **more)

    monkeypatch.setattr(t0_timing._OrderedCounts, "of", dipped)
    monkeypatch.setattr(t0_timing, "charge_after", charged)
    for n in range(1, 400, 5):
        state.clear()
        state["n"] = n
        here = tmp_path / str(n)
        here.mkdir()
        cut = True
        try:
            timing(here, machine(), journal=journal)
            cut = False
        except KeyboardInterrupt:
            pass
        path = str(here / "t0.db")
        assert said_of(path)[0] != (), n
        for reading in ((1.0, 1.0), (9.0, 9.0)):
            with sqlite3.connect(path) as one, sqlite3.connect(f"{path}{reading[0]}") as other:
                one.backup(other)
            assert later(f"{path}{reading[0]}", *reading, ("mtt", "run-9", "z", False))[:2] == ("refused", 0), n
        if not cut:
            assert n > 20
            return
    raise AssertionError("there is no end to it")


@JOURNALS
@pytest.mark.parametrize("error", [KeyboardInterrupt(), None], ids=["cut", "not at all"])
def test_and_so_on_the_trial_s_way_out(tmp_path, monkeypatch, error, journal):
    paths, real, seen = opened(monkeypatch), cash_trial._close, []

    def close(book, waiting, found):
        waiting["seen"].behind = waiting["seen"].stepped = True  # (as a count that showed less, and then more again, leaves it)
        seen.append(Turned(book._db._inner, "BEGIN IMMEDIATE", "charge_after", error))
        book._db._inner = seen[0]
        return real(book, waiting, found)

    def last(one):
        raise RuntimeError("no")

    monkeypatch.setattr(cash_trial, "_close", close)
    monkeypatch.setattr(t0_entry.Accounts, "last", last)
    with pytest.raises(KeyboardInterrupt if error else RuntimeError):
        trial(tmp_path, OnLinux(piece=4096), journal=journal)
    assert seen and seen[0]._error is None and ("meter_went_back", "") in said_of(paths[0])[0]
    assert later(paths[0], 9.0, 9.0, ("mtt", "run-9", "z", False))[:2] == ("refused", 0)


@JOURNALS
def test_a_book_found_amiss_is_not_read_for_when_its_charge_was_never_begun(tmp_path, monkeypatch, journal):
    """The mark was in the book, without a reading, and then the meter was asked: what that showed was nowhere."""
    path, state, last, made, of = str(tmp_path / "t0.db"), [], t0_entry.Accounts.last, t0_entry._Open.__init__, t0_timing._OrderedCounts.of
    asked = []

    def found(one):
        if not state:
            state.append(1)
            last_look.changed(path, ("UPDATE tail SET ms = ms + 7",))
        return last(one)

    def opens(one, *given):
        if state == [1]:
            state.append(2)
            raise sqlite3.OperationalError("disk I/O error")
        made(one, *given)

    monkeypatch.setattr(t0_entry.Accounts, "last", found)
    monkeypatch.setattr(t0_entry._Open, "__init__", opens)
    monkeypatch.setattr(t0_timing._OrderedCounts, "of", lambda one, meter: of(one, lambda: (state == [1, 2] and asked.append(1), meter())[1]))
    found_, *_ = timing(tmp_path, machine(), journal=journal)
    assert state == [1, 2] and not found_.valid and asked == [] and said_of(path)[0] != ()


class AtItsCommit(Turned):
    """The same, on which `then` is done as the commit of a charge comes back, the first time."""

    def __init__(self, db, then):
        super().__init__(db, None, None, None)
        self.then = then

    def execute(self, sql, *given):
        found = self._db.execute(sql, *given)
        if sql == "COMMIT" and sys._getframe(2).f_code.co_name == "charge_after" and self.then is not None:  # (by `_Heard`)
            then, self.then = self.then, None
            then()
        return found


STEPS = {"raises": OSError("no meter"), "less": None, "less, and then more": None, "sound": None}


def charged_by_a_meter_that(what, tmp_path, monkeypatch, entry, cut, journal, amiss=()):
    """(the book as the commit of the first charge left it, the book as the entry did): of a meter that at that charge `what`. The copy is another
    connection's. With `cut` the entry is broken off there. `amiss`: put into the
    book as its first run is settled."""
    host, paths, state = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch), {}
    at, as_it_was = lambda: str(tmp_path / "t0.db") if entry == "the timing" else paths[0], str(tmp_path / "at-the-commit.db")
    module = t0_timing if entry == "the timing" else cash_trial
    charge = module.charge_after

    def copied():
        with sqlite3.connect(at()) as one, sqlite3.connect(as_it_was) as other:
            one.backup(other)
        last_look.changed(as_it_was, (f"PRAGMA journal_mode = {journal}",))
        if cut:
            raise KeyboardInterrupt

    def changed(meter):
        def read():
            own, kids = meter()
            if state.get("on"):
                state["asked"] = state.get("asked", 0) + 1
                if what == "raises":
                    raise STEPS[what]
                return own - 0.001 * (what != "sound" and (what == "less" or state["asked"] == 1)), kids + 0.125
            return own, kids + 0.125 * ("on" in state)
        return read

    def charged(book, run_id, meter, *given, **more):
        if state:
            return charge(book, run_id, meter, *given, **more)
        book._db._inner = AtItsCommit(book._db._inner, copied)
        state["on"] = True
        if what == "less, and then more":
            meter()
        try:
            return charge(book, run_id, meter, *given, **more)
        finally:
            state["on"] = False

    run_t0, runs = t0_entry._run_t0, []

    def ran(*given):
        found = run_t0(*given)
        runs.append(found)
        if amiss and len(runs) == 1:
            last_look.changed(at(), *((sql,) for sql in amiss))
        return found

    monkeypatch.setattr(t0_entry, "_run_t0", ran)
    monkeypatch.setattr(module, "charge_after", charged)
    made = {}
    if entry == "the timing":
        of = t0_timing._OrderedCounts.of
        monkeypatch.setattr(t0_timing._OrderedCounts, "of", lambda one, meter: of(one, changed(meter)))
    else:
        meters = cash_trial._Seen.meters
        monkeypatch.setattr(cash_trial._Seen, "meters", lambda one, readers: meters(one, [made.setdefault(read, changed(read)) for read in readers]))
        monkeypatch.setattr(cash_trial, "_whole", lambda *given: False)
    with pytest.raises(KeyboardInterrupt) if cut else contextlib.nullcontext():
        found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
        assert found.valid is (what == "sound" and entry == "the timing")
    last_look.changed(at(), (f"PRAGMA journal_mode = {journal}",))
    return as_it_was, at()


BY_METER = pytest.mark.parametrize("what, cut", [("raises", False), ("raises", True), ("less", False), ("less", True), ("less, and then more", False), ("less, and then more", True), ("sound", False)])


@JOURNALS
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@BY_METER
def test_a_charge_by_a_meter_that_is_not_to_be_trusted_stops_the_book_with_its_own_commit(tmp_path, monkeypatch, entry, what, cut, journal):
    """Review 8293711602: the charge was there, over, and what stopped the book for the meter was a note that came after it: read at that commit, or
    cut off there, the book let another name in. What is known is charged, once, in both."""
    for path in charged_by_a_meter_that(what, tmp_path, monkeypatch, entry, cut, journal):
        ms, over = next(row[2:4] for row in rows(path)["tail"] if row[1] == FIRST[entry])
        assert ms == (0 if what == "raises" else 125)
        if what == "sound":
            assert over == (entry == "the trial" and over) and said_of(path)[0] == () and len(rows(path)["anomaly"]) == 0
            continue
        assert over == 1 and ("meter_went_back", "") in said_of(path)[0] and len(rows(path)["anomaly"]) == 1
        for who in (("mtt", "run-9", "z", False), ("speed", FIRST[entry], "z", False), ("cash", FIRST[entry], "z", False)):
            assert later(path, 9.0, 9.0, who)[:2] == ("refused", 0)


class AtEachCommit:
    """The entry's own connection, after each commit of which `then` is done with how many there were by then."""

    def __init__(self, db, then, before):
        self._db, self._then, self._before = db, then, before

    def execute(self, sql, *given):
        if sql == "COMMIT":
            self._before()
        found = self._db.execute(sql, *given)
        if sql == "COMMIT":
            self._then()
        return found

    def __getattr__(self, name):
        return getattr(self._db, name)


# (what the meter shows once the update came back: as the freeze is charged, and on the way out; the milliseconds that is from (1.0, 0.04) on, of each count's most)
RISEN = pytest.mark.parametrize("shown, used", [
    (((0.999, 0.04), (1.125, 0.04)), 125), (((1.0, 0.039), (1.0, 0.165)), 125), (((0.999, 0.04), (1.125, 0.165)), 250), (((0.999, 0.04), (0.999, 0.165)), 125),
    (((0.999, 0.04), (0.999, 0.04)), 0), (((0.999, 0.04), (1.0, 0.04)), 0), (((1.0, 0.039), (1.0, 0.04)), 0), (((0.999, 0.165), (1.125, 0.04)), 250),
    (((0.999, 0.165), (1.125, 0.29)), 375), (((0.999, 0.04), (1e9, 0.165)), 125), (((0.999, 0.165), (1e9, 0.04)), 125), (((1e9, 0.04), (1.125, 0.04)), 125),
    (((1.0, 0.039), (1.125, 1e300)), 125), (((0.999, 0.165), (float("inf"), float("nan"))), 125)])  # (what no run could come to is no count's most)


def charged_after_it_rose(tmp_path, monkeypatch, shown, cut, journal, reason="freeze:usage_unknown", began=0.0):
    """The trial's book, by another connection: as each commit made after the last of these readings left it, and as the entry did. `cut`: the entry is
    broken off "before" the first of those commits is made, or "after" it. `began`: so much less the own count showed at the trial's first reading."""
    paths, left, copies, state = opened(monkeypatch), list(shown), [], {"on": False, "began": began}
    meters, close, update, made = cash_trial._Seen.meters, cash_trial._close, cash_trial.paired_update, {}

    def changed(read):
        def reading():
            own, kids = read()
            return left.pop(0) if state["on"] and left else shown[-1] if state["on"] else (own - state.pop("began", 0.0), kids)
        return reading

    def updated(*given, **more):
        found = update(*given, **more)
        state["on"] = True
        return found

    def at_it(when):
        if not left and cut == when and not state.get("cut"):
            state["cut"] = True
            raise KeyboardInterrupt

    def copied():
        at_it("after")
        if not left:
            copies.append(str(tmp_path / f"copy-{len(copies)}.db"))
            with sqlite3.connect(paths[0]) as one, sqlite3.connect(copies[-1]) as other:
                one.backup(other)
            last_look.changed(copies[-1], (f"PRAGMA journal_mode = {journal}",))

    def closed(book, *given):
        book._db._inner = AtEachCommit(book._db._inner, copied, lambda: at_it("before"))
        return close(book, *given)

    monkeypatch.setattr(cash_trial._Seen, "meters", lambda one, readers: meters(one, [made.setdefault(read, changed(read)) for read in readers]))
    monkeypatch.setattr(cash_trial, "paired_update", updated)
    monkeypatch.setattr(cash_trial, "_close", closed)
    host = OnLinux(piece=4096)
    with pytest.raises(KeyboardInterrupt) if cut else contextlib.nullcontext():
        found, *_ = trial(tmp_path, host, journal=journal)
        assert (found.valid, found.reason, found.report) == (False, reason, None)
    assert left == [] and host.sim.count("mkdir") == 1 and (cut is None) == (not state.get("cut")) and (copies or cut)
    last_look.changed(paths[0], (f"PRAGMA journal_mode = {journal}",))
    return [*copies, paths[0]]


@JOURNALS
@pytest.mark.parametrize("cut", [None, "before", "after"])
@RISEN
def test_what_a_count_shows_beyond_its_most_is_known_though_it_went_back_before(tmp_path, monkeypatch, shown, used, cut, journal):
    """Review 8297579398: one that had gone back was held to its least from there on, and what it then showed beyond its most was in no charge and nowhere
    said. Each count's most is charged, once; where that is not committed it is in what stops the book. That it went back stops it all the same."""
    most = [max(was, *(one[i] for one in shown if one[i] < 1e6)) for i, was in enumerate((1.0, 0.04))]
    for number, path in enumerate(charged_after_it_rose(tmp_path, monkeypatch, shown, cut, journal)):
        now = rows(path)
        (left,), (ms, over), marks = [row[2:4] for row in now["handover"]], now["tail"][0][2:4], [json.loads(row[-1]) for row in now["unconfirmed"]]
        said = [list(one[-1]) for one in marks if one[0] == "account_differs" and one[-1]] + [list(row[3:5]) for row in now["anomaly"]]
        assert over == 1 and ms == round(1000 * (sum(left) - 1.04)) and ("meter_went_back", "") in said_of(path)[0], number
        if cut != "before":
            assert ms == used and list(left) == most, number
        assert [max(one) for one in zip(left, *said)] == most, number
        for who in (("mtt", "run-9", "z", False), ("cash", "run-9", "z", False), ("cash", "run-t", "first", True)):
            assert later(path, 9.0, 9.0, who)[:2] == ("refused", 0)


MOST = t0_entry._MOST_AFTER
JUST = 0.04 + MOST if 0.04 + MOST - 0.04 <= MOST else math.nextafter(0.04 + MOST, 0)  # the most the children's count can show from (1.0, 0.04) on
# (which count, what it shows, the milliseconds that is from there on, or None: more than a run can be charged with), in what order, and what the trial says
BOUND = pytest.mark.parametrize("i, high, more", [
    (0, MOST + 0.875, 31622399875), (0, MOST + 1.0, 31622400000), (0, MOST + 1.125, None),
    (1, MOST + 0.03125, 31622399992), (1, JUST, 31622400000), (1, MOST + 0.125, None)], ids=["own-below", "own-at", "own-past", "kids-below", "kids-at", "kids-past"])
ORDER = pytest.mark.parametrize("first", ["less", "more"])


def at_the_bound(i, high, more, first):
    """(what is shown, what the trial says): the count `i` less than it was, and so much - in this order; the other 125 ms more the second time."""
    was = (1.0, 0.04)
    other = was[1 - i] + 0.125
    pairs = [(was[i] - 0.001, was[1 - i]), (high, other)] if first == "less" else [(high, was[1 - i]), (was[i] - 0.001, other)]
    return tuple(pair if i == 0 else pair[::-1] for pair in pairs), "freeze:over_limit" if first == "more" and more is not None else "freeze:usage_unknown"


@JOURNALS
@pytest.mark.parametrize("began", [0.0, 0.25])
@pytest.mark.parametrize("cut", [None, "before", "after"])
@ORDER
@BOUND
def test_the_most_a_count_can_come_to_is_reckoned_from_where_it_is_charged_from(tmp_path, monkeypatch, i, high, more, first, cut, began, journal):
    """Review 8298778576: it was from the trial's first reading, 40 ms before the run's: of the same two readings one was charged in one order
    and not in the other. What is past it takes nothing of the other count's with it, nor of what was known."""
    shown, reason = at_the_bound(i, high, more, first)
    most = [1.0, 0.04]
    most[i], most[1 - i] = most[i] if more is None else high, most[1 - i] + 0.125
    for number, path in enumerate(charged_after_it_rose(tmp_path, monkeypatch, shown, cut, journal, reason, began)):
        now = rows(path)
        (left,), (ms, over) = [row[2:4] for row in now["handover"]], now["tail"][0][2:4]
        said = [list(one[-1]) for one in (json.loads(row[-1]) for row in now["unconfirmed"]) if one[0] == "account_differs" and one[-1]]
        said += [list(row[3:5]) for row in now["anomaly"]]
        assert over == 1 and (said_of(path)[0] if cut == "before" and first == "more" else ("meter_went_back", "") in said_of(path)[0]), number
        if cut != "before":
            assert (ms, list(left)) == (125 + (more or 0), most), number
        assert [max(one) for one in zip(left, *said)] == most, number
        for who in (("mtt", "run-9", "z", False), ("cash", "run-t", "first", True)):
            assert later(path, 9.0, 9.0, who)[:2] == ("refused", 0)


@JOURNALS
@pytest.mark.parametrize("arm", [1, 2])
@pytest.mark.parametrize("i", [0, 1])
@pytest.mark.parametrize("over", [-0.25, 0.0, 0.25])
def test_so_it_is_of_either_arm_of_the_timing(tmp_path, monkeypatch, arm, i, over, journal):
    """After arm a's closing a count that showed less, and then so much from what that had left. And so much at arm b's closing, which is one reading: it
    was held to what arm a had left, 500 ms before, and what arm b could be charged with was noted as a meter that went back."""
    of, run_t0, state = t0_timing._OrderedCounts.of, t0_entry._run_t0, {"runs": 0, "asked": 0}
    far = tuple(MOST + over if count == i else 0.125 for count in (0, 1))
    steps = [(0.0, 0.0), tuple(-0.001 * (count == i) for count in (0, 1)), far] if arm == 1 else [far]

    def ran(*given):
        found = run_t0(*given)
        state["runs"] += 1
        return found

    def changed(meter):
        def read():
            now = meter()
            if state["runs"] < arm:
                return now
            state["asked"] += 1
            return tuple(was + more for was, more in zip(now, steps[min(state["asked"], len(steps)) - 1]))
        return read

    monkeypatch.setattr(t0_entry, "_run_t0", ran)
    monkeypatch.setattr(t0_timing._OrderedCounts, "of", lambda one, meter: of(one, changed(meter)))
    found, trials, *_ = timing(tmp_path, machine(), journal=journal)
    path = str(tmp_path / "t0.db")
    assert found.valid is False and state["runs"] == arm == len(trials) and state["asked"] == len(steps)
    assert rows(path)["tail"][-1][2:4] == (125 + (0 if over > 0 else round((MOST + over) * 1000)), 1)
    assert (("meter_went_back", "") in said_of(path)[0]) is (len(rows(path)["anomaly"]) == 1) is (arm == 1 or over > 0)
    for who in (("speed", "speed-9", "z", False), ("speed", "speed-a", "z", False)):
        assert later(path, 9.0, 9.0, who)[:2] == ("refused", 0)


def books_with_a_change_found(tmp_path, monkeypatch, entry, during, amiss, journal, late=False, cut=None):
    """The book as each commit of the entry left it from the one on by which a change was found - 7 ms more in the run before, or a table more, by another
    connection, as the entry's run `during` was under way - and as the entry left it. `late`: it was made after the last permit, as the run was
    about to be settled, and nobody had looked since. `cut`: the entry is broken off "before" that commit is made, or "after" it, and nothing copied."""
    host, paths, state = machine() if entry == "the timing" else OnLinux(piece=4096), opened(monkeypatch), {"runs": 0, "copies": []}
    at = lambda: str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    accounts, run_t0 = t0_entry.Accounts, t0_entry._run_t0
    made, registered = accounts.__init__, accounts.taken_over

    change = t0_entry._change

    def settling(book, *statements):
        if late and state["runs"] == during and any("INSERT INTO handover" in sql for sql, *_ in statements):
            assert state["of"].wrong is None
            last_look.changed(at(), ("UPDATE tail SET ms = ms + 7" if during == 2 else "CREATE TABLE beside (one)",), *((sql,) for sql in amiss))
            state["settling"] = True
        return change(book, *statements)

    def before():
        if cut == "before" and state.get("settling") and not state.setdefault("cut", False):
            state["cut"] = True
            raise KeyboardInterrupt

    def copied():
        if cut == "after" and state.get("settling") and not state.setdefault("cut", False):
            state["cut"] = True
            raise KeyboardInterrupt
        if not late and state["runs"] == during and state.pop("registered", False):  # it is registered by this commit, and no permit was asked for yet
            last_look.changed(at(), ("UPDATE tail SET ms = ms + 7" if during == 2 else "CREATE TABLE beside (one)",))
        if state["of"].wrong is not None or state.get("settling"):
            state["copies"].append(str(tmp_path / f"copy-{len(state['copies'])}.db"))
            with sqlite3.connect(at()) as one, sqlite3.connect(state["copies"][-1]) as other:
                one.backup(other)
            last_look.changed(state["copies"][-1], (f"PRAGMA journal_mode = {journal}",))
            if amiss and not late and len(state["copies"]) == 1:  # (from there on)
                last_look.changed(at(), *((sql,) for sql in amiss))

    def known(one, *given, **more):
        made(one, *given, **more)
        state["of"] = one

    def begun(one, run_id):
        state["registered"] = one._book._db.in_transaction or state.get("registered")
        return registered(one, run_id)

    def ran(plan, book, *given):
        state["runs"] += 1
        state.pop("registered", None)
        real = book._db
        book._db = AtEachCommit(real, copied, before)
        try:
            return run_t0(plan, book, *given)
        finally:
            book._db = real

    with monkeypatch.context() as patched:  # (and not for whoever looks at the books afterwards)
        patched.setattr(t0_entry, "_change", settling)
        patched.setattr(accounts, "__init__", known)
        patched.setattr(accounts, "taken_over", begun)
        patched.setattr(t0_entry, "_run_t0", ran)
        with pytest.raises(KeyboardInterrupt) if cut else contextlib.nullcontext():
            found, *_ = (timing if entry == "the timing" else trial)(tmp_path, host, journal=journal)
            assert not found.valid
        assert state["of"].wrong is not None and (cut or state["copies"])
    last_look.changed(at(), (f"PRAGMA journal_mode = {journal}",))
    return [*state["copies"], at()]


@JOURNALS
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("during", [1, 2])
@pytest.mark.parametrize("amiss", [(), NOT_TAKEN[:1], NOT_TAKEN[:4]], ids=["as it is", "no mark", "only held"])
def test_a_change_found_while_a_run_is_on_stops_the_book_with_the_commit_that_settles_that_run(tmp_path, monkeypatch, entry, during, amiss, journal):
    """Found at the run's own permits, it was in this process alone until the charge that came after the run was settled: read at that commit, or cut
    off there, the book let another name in."""
    for path in books_with_a_change_found(tmp_path, monkeypatch, entry, during, amiss, journal):
        for who in (("mtt", "run-9", "z", False), ("speed", FIRST[entry], "z", False), ("cash", FIRST[entry], "z", False)):
            assert later(path, 99.0, 99.0, who)[:2] == ("refused", 0), rows(path)


@JOURNALS
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("what", ["raises", "less", "less, and then more"])
@pytest.mark.parametrize("taken", ["a mark", "a halt", "the run held again"])
def test_what_was_shown_is_charged_or_said_also_where_no_note_of_the_step_back_is_taken(tmp_path, monkeypatch, entry, what, taken, journal):
    """Without a note the whole charge was taken back: the 125 ms shown were in no row where only the run could be held again, and no mark or halt said it."""
    amiss = {"a mark": NOT_TAKEN[1:4], "a halt": NOT_TAKEN[:2], "the run held again": NOT_TAKEN[:4]}[taken]
    copy, book = charged_by_a_meter_that(what, tmp_path, monkeypatch, entry, False, journal, amiss)
    for path in (copy, book)[not os.path.exists(copy):]:  # (where it is said and not charged, the charge has no commit)
        there = rows(path)
        ms, over = next(row[2:4] for row in there["tail"] if row[1] == FIRST[entry])
        said = [one[-1] for one in map(json.loads, (row[-1] for name in ("unconfirmed", "halt") for row in there.get(name, ()))) if one[0] != "charge_open" and one[-1]]
        assert len(there["anomaly"]) == 0 and (what == "raises" or (ms, over) == (125, 1) or ms == 0 and taken != "the run held again" and said), (there, said)
        for who in (("mtt", "run-9", "z", False), ("speed", FIRST[entry], "z", False), ("cash", FIRST[entry], "z", False)):
            assert later(path, 9.0, 9.0, who)[:2] == ("refused", 0)


@JOURNALS
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("during", [1, 2])
@pytest.mark.parametrize("amiss, cut", [((), None), (NOT_TAKEN[:1], None), (NOT_TAKEN[:4], None), ((), "before"), ((), "after")],
                         ids=["as it is", "no mark", "only held", "cut off before", "cut off after"])
def test_a_change_made_after_the_last_permit_stops_the_book_with_the_commit_that_settles_the_run(tmp_path, monkeypatch, entry, during, amiss, cut, journal):
    """Review 8295017023: nobody had looked between the last permit and the lock the run was settled under. What was used before is there, once."""
    for path in books_with_a_change_found(tmp_path, monkeypatch, entry, during, amiss, journal, True, cut):
        if during == 2:
            assert next(row[2] for row in rows(path)["tail"] if row[1] == FIRST[entry]) == 7
        for who in (("mtt", "run-9", "z", False), ("speed", FIRST[entry], "z", False), ("cash", FIRST[entry], "z", False)):
            assert later(path, 99.0, 99.0, who)[:2] == ("refused", 0), rows(path)
