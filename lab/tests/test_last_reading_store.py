"""CASH-10C, review of c274492: nothing is begun or let go when the time is gone or the binding is another at whatever reading
comes before it - down to the last one, by whoever does it - and what the last reading of the meter shows is booked, once.

Needs what `test_last_moment_store` needs, and is skipped without it. Every machine is made up, every book a temporary one.
"""

import json
import sqlite3
import sys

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

from training import cash_trial, chunk_handover, copy_evidence, t0_entry, t0_timing, trial_guard, wire_handover  # isort: skip
from training.wire_handover import decode  # isort: skip

from .test_joint_linux_store import OnLinux  # isort: skip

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
    assert stops != () and (held or done[0] > 0 or what in ("the lines' table taken away", "a table more", "what writes as another does"))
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
    assert said_of(paths[0])[0] == (("meter_went_back", ""),)
    assert now["tail"][-1][2] == 0 and [row[-2:] for row in now["anomaly"]] == [now["handover"][-1][2:4]]
    assert later(paths[0], 90.0, 90.0, ("cash", "run-9", "z", False))[:2] == ("refused", 0)
