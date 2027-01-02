"""CASH-10B, review of c274492: one moment for a call, held to by whoever makes its group, starts its worker and lets its hands
go - after the last reading each of them takes, and with nothing read after it. Every host is made up; no process is started.
"""

import pytest

from training.cgroup_system import CgroupSystem, NotStarted
from training.group_supervisor import GroupSupervisor, Supervised, Term, Unsupervisable
from training.host_adapter import HostAdapter, StartFailed
from training.linux_ops import SPOILT, Refused
from training.wire_handover import SupervisorEnd, encode, serve
from training.worker_gate import GO, WORK, gate

from .test_cgroup_system import Host
from .test_group_supervisor import Sim as Scripted
from .test_group_supervisor import supervisor
from .test_linux_ops import ROOT, ops_on
from .test_linux_ops import Sim as Calls
from .test_wire_handover import Slow

S = 1_000_000


@pytest.mark.parametrize("now, opens, late", [(0, True, False), (99, True, False), (100, False, True), (101, False, True), (S, False, True), (None, False, False), (1.5, False, False), (True, False, False)])
def test_at_the_moment_itself_nothing_is_open_any_more(now, opens, late):
    term = Term(100)
    assert (term.open(now), term.late) == (opens, late)
    assert term.open(100_000) is False and (opens or term.open(1) is False)  # once shut it stays so


def test_what_it_stands_on_is_asked_after_the_reading_and_a_clock_that_went_back_tells_no_time():
    asked = []
    term = Term(100, lambda: asked.append(None) or len(asked) < 3)
    assert [term.begins(lambda: (asked.append("clock"), 5)[1]) for _ in range(2)] == [True, False] and asked == ["clock", None, "clock", None] and term.late is False
    term = Term(100)
    assert term.open(50) and not term.open(49) and not term.open(51) and term.late is False
    for clock, stands in ((lambda: 1 / 0, None), (lambda: 5, lambda: 1 / 0), (lambda: 5, lambda: 1), (lambda: 5, lambda: None)):
        assert Term(100, stands).begins(clock) is False


# ------------------------------------------------------------------------------------------------- the wire's end


def asked(until, stands=None, takes=(), still=None):
    """An end with one question open, held to `until` by its own clock."""
    slow = Slow()
    term = Term(until, stands)
    end = slow.end(within=term.open, still=still)
    slow.coming = encode("run-t", 1, "ask", seq=1, word="w")
    while end.poll(1000) == ("idle",):
        pass
    slow.takes = list(takes)
    return slow, end, term


@pytest.mark.parametrize("early, goes", [(1, True), (0, False), (-1, False), (-1_000_002, False)])
def test_a_yes_is_counted_and_written_only_before_the_moment(early, goes):
    slow, end, term = asked(10**9)
    order = slow.out
    slow.now = 10**9 - early
    end.answer(True)
    assert end.permits == int(goes)
    assert slow.out == order + (encode("run-t", 1, "permit", seq=1, yes=True) if goes else b"")
    assert end.broken == (None if goes else "not_in_time") and term.late is not goes
    if not goes:
        end.answer(True)
        assert end.poll(7) == ("lost",) and slow.out == order


def test_the_moment_is_asked_of_the_very_reading_and_what_is_in_memory_after_it():
    """The reading of the answer is the last thing asked of the outside before the yes is counted and its first piece written."""
    told, slow = [], Slow()
    end = SupervisorEnd(slow.read, lambda data: (told.append("write"), slow.write(data))[1], slow.shut, "run-t", 1, "the order",
                        clock=lambda: (told.append("clock"), slow.now)[1], within=lambda now: told.append("within") is None, still=lambda: told.append("still") is None)
    slow.coming = encode("run-t", 1, "ask", seq=1, word="w")
    while end.poll(1000) == ("idle",):
        pass
    del told[:]
    end.answer(True)
    assert end.permits == 1 and told[:2] == ["clock", "within"] and told.count("clock") == 1 and told[-1] == "write" and "within" not in told[2:] and set(told[2:-1]) == {"still"}


@pytest.mark.parametrize("takes", [[1], [0], [30]])
@pytest.mark.parametrize("early, goes", [(3, True), (0, False)])
def test_the_rest_of_a_yes_is_written_only_before_the_moment(takes, early, goes):
    """One byte of it out, and the time is gone: the yes stays counted, and the line half."""
    slow, end, term = asked(10**9, takes=takes)
    order = slow.out
    end.answer(True)
    assert slow.out[len(order):] == encode("run-t", 1, "permit", seq=1, yes=True)[:takes[0]]
    slow.now = 10**9 - early
    event = end.poll(3)
    assert end.permits == 1 and (event == ("lost",)) is not goes and term.late is not goes
    assert (slow.out == order + encode("run-t", 1, "permit", seq=1, yes=True)) is goes and slow.out[len(order):].endswith(b"\n") is goes


@pytest.mark.parametrize("early, goes", [(1, True), (0, False)])
def test_an_order_is_written_only_before_the_moment(early, goes):
    slow = Slow(takes=[4])
    slow.now = 10
    end = slow.end(within=Term(100).open)
    slow.now = 100 - early
    end.poll(1)
    assert (end.broken is None) is goes and (len(slow.out) > 4) is goes
    slow = Slow()
    slow.now = 100
    assert slow.end(within=Term(100).open).broken == "not_in_time" and slow.offered == []


def test_what_ends_a_call_is_not_kept_by_it():
    """A no and the closing count are written after the moment, too."""
    slow, end, _ = asked(10**9)
    slow.now = 10**9 + 5
    end.answer(False)
    assert end.broken is None and slow.out.endswith(encode("run-t", 1, "permit", seq=1, yes=False))
    slow.coming = encode("run-t", 1, "receipt", text="the receipt")
    for _ in range(200):
        end.poll(5)
    assert slow.out.endswith(encode("run-t", 1, "end", asked=1, yes=0)) and slow.shuts == 1


def test_an_end_without_a_clock_is_held_to_no_moment():
    for more in ({"within": "yes"}, {"within": lambda now: True, "clock": None}):
        with pytest.raises(ValueError, match="bad_end"):
            SupervisorEnd(*[lambda *_: b""] * 3, "run-t", 1, "the order", **{"clock": lambda: 1, **more})


# ------------------------------------------------------------------------------------------ the group and the worker


@pytest.mark.parametrize("path, group", [("exists", False), ("read", True)])
@pytest.mark.parametrize("early, begun", [(1, True), (0, False)])
def test_no_group_is_made_and_no_worker_started_when_the_look_before_it_took_the_rest(path, group, early, begun):
    """`exists` before the making, the members' list before the start: each may take a while."""
    host = Host()
    until, real = host.now + 100, getattr(host, path)

    def takes(where):
        found = real(where)
        if where.startswith(root_of(host) + "/run-1-1") and (path == "exists" or where.endswith("cgroup.procs")):
            host.now = until - early
        return found

    setattr(host, path, takes)
    made = CgroupSystem(host, root_of(host), "run-1", enabled=True)
    made.within(Term(until))
    if begun:
        made.spawn(None, ())
    else:
        with pytest.raises(NotStarted) as failed:
            made.spawn(None, ())
        assert str(failed.value) == "not_in_time" and (getattr(failed.value, "group", None) is not None) is group
    assert [call[0] for call in host.started()] == ["mkdir", "start"][:2 if begun else int(group)]


def root_of(host):
    return next(iter(host.files)).rpartition("/")[0]


def begun(sim):
    """Where in the log something was begun or let go: a group, a child, its move, its binding, the gate's word, the order."""
    return [n for n, one in enumerate(sim.log) if one[0] in ("mkdir", "fork", "bind") or (one[0] == "write_text" and one[1].endswith("cgroup.procs"))
            or (one[0] == "write" and one[2] in (ENTRY, GO)) or (one[0] == "write" and b'"order"' in bytes(one[2]))
            or one[0] == "released"]


def lets_go(sim):
    """The log says `released` where a gate is closed on the entry's name and the leave, with somebody behind it: it is then that he is served.
    Whoever is behind it: each gate has its own, however many were forked since."""
    real, forks, behind = sim.close, sim.fork, {}

    def fork():
        pid = forks()
        behind[sim.gate_pipe] = pid
        return pid

    def close(fd):
        name, end = sim.end_of[fd]
        if name in behind and end == "w" and not sim.procs[behind[name]]["exited"] and gate(iter((sim.pipes[name], b"")).__next__, lambda: "served") == "served":
            sim._op("released", fd)
        real(fd)

    sim.fork, sim.close = fork, close
    return sim


@pytest.mark.parametrize("us", [-1, 0, 1, 1_000_002])
@pytest.mark.parametrize("what", ["the time", "what it stands on"])
def test_at_whatever_reading_of_a_start_it_is_gone_nothing_is_begun_after_it(us, what):
    """Every reading of the clock in a whole start through the operations, one after another: from then on no group, no child, no
    move, no binding, no word through the gate, no gate closed on it and no piece of the order - and the child that is there is ended and waited for."""
    nth, counts = 1, set()
    while True:
        sim = lets_go(Calls())
        ops, until, state = ops_on(sim), 10**12, {"n": 0, "at": None, "stands": True}
        clock = sim.clock_us

        def reading(state=state, sim=sim, clock=clock, nth=nth, until=until):
            state["n"] += 1
            if state["n"] == nth:
                state["at"] = len(sim.log)
                state["stands"] = what == "the time"
            return until + us if what == "the time" and state["at"] is not None else clock()

        sim.clock_us = reading
        system = CgroupSystem(HostAdapter(ops, enabled=True), ROOT, "run-t", enabled=True)
        term = Term(until, lambda state=state: state["stands"])
        system.within(term)
        try:
            system.spawn(WORK, ("the order",))
        except (NotStarted, Refused, StartFailed):
            assert state["at"] is not None and (us >= 0 or what != "the time")
        after = [n for n in begun(sim) if state["at"] is not None and n >= state["at"]]
        counts.add(len(begun(sim)))
        assert us < 0 and what == "the time" or after == [], (nth, sim.log[state["at"]:])
        if state["at"] is None:
            break
        nth += 1
    assert nth > 6 and (us < 0 and what == "the time" or len(counts) >= 6)


@pytest.mark.parametrize("take", [None, 7, 1])
@pytest.mark.parametrize("what", ["the time", "what it stands on", "what the operations are held to", "nothing"])
@pytest.mark.parametrize("kills, spoils", [(True, True), (False, True), (True, False), (False, False)])
def test_no_leave_is_said_when_the_last_byte_of_the_name_took_the_rest(take, what, kills, spoils):
    """The name lets nobody in (CASH-11C): what is gone by the write of its last byte, and the leave is not said. Then the gate is closed
    whatever becomes of the rest - no byte more is needed, nor that he was ended, nor that this process is there to see to it."""
    sim = lets_go(Calls())
    ops, until, state, real = ops_on(sim), 10**12, {"stands": True, "holds": None}, sim.write
    ops.hold(lambda: state["holds"])
    said, killed = [b""], sim.kill

    def write(fd, data):
        here = sim.procs and sim.end_of[fd] == (sim.gate_pipe, "w")
        if here and bytes(data) == SPOILT and not spoils:
            raise OSError("no byte more")
        sim.take = take if here else None
        took = real(fd, data)
        if here:
            said[0] += bytes(data[:took])
            if said[0] == ENTRY:
                sim._op("whole")
                if what == "the time":
                    sim.now = until
                elif what == "what it stands on":
                    state["stands"] = False
                elif what == "what the operations are held to":
                    state["holds"] = "refused_sealed"
        return took

    def kill(pid):
        if not kills:
            sim._op("kill", pid)
            raise PermissionError(pid)
        killed(pid)

    sim.write, sim.kill = write, kill
    system = CgroupSystem(HostAdapter(ops, enabled=True), ROOT, "run-t", enabled=True)
    system.within(Term(until, lambda: state["stands"]))
    if what == "nothing":
        system.spawn(WORK, ("the order",))
        assert sim.names().count("released") == 1 and "kill" not in sim.names()
        return
    with pytest.raises(StartFailed) as failed:
        system.spawn(WORK, ("the order",))
    after = sim.names()[sim.names().index("whole"):]
    assert after.index("kill") < after.index("close") and failed.value.started is True
    assert "released" not in after
    assert shut(sim) is True and sim.pipes[GATE] == ENTRY
    assert (sim.procs[101]["exited"], ops._owing()) == (True, 0) and shut(sim) is True and "released" not in sim.names()  # (by its group, where nothing else did)


def shut(sim):
    """Whether the first worker's gate is closed - and it is asked for once, whatever came of it."""
    times = sum(1 for one in sim.log if one[0] == "close" and sim.end_of[one[1]] == (GATE, "w"))
    assert times < 2
    return times == 1


GATE = 2  # the first worker's gate is the third pipe there is: the two ways come before it
ENTRY = (WORK + "\n").encode()
NAME = ENTRY + GO  # all that is said: the name, and the leave
SAID = {"raises": OSError("taken all the same"), "interrupted": KeyboardInterrupt(), "nothing": 0, "no word": None, "yes": True, "two": 2}  # ("one more": than it was given)


def at_the_gate(sim, name=None, spoil=None, take=None, until=None):
    """A machine whose write of the leave comes back with `name`, and that of what spoils it with `spoil` (`SAID`;
    None: as it was). The leave was taken whatever is said of it, and what spoils it was not: nobody who is told so knows. Without `name` the time is `until` once the entry's name is whole."""
    real, said = sim.write, [b""]

    def write(fd, data):
        if sim.end_of[fd] != (GATE, "w"):
            return real(fd, data)
        sim.take = take if bytes(data) != SPOILT else None
        try:
            took = real(fd, data)
        finally:
            sim.take = None
        said[0] += bytes(data[:took])
        how = spoil if bytes(data) == SPOILT else name if said[0] == NAME else None
        if said[0] == ENTRY and name is None:
            sim.now = until
        if how is not None and bytes(data) == SPOILT:
            sim.pipes[GATE] = sim.pipes[GATE][:-1]
        if isinstance(SAID.get(how), BaseException):
            raise SAID[how]
        return took if how is None else len(data) + 1 if how == "one more" else SAID[how]

    sim.write = write


def on_gate(**more):
    """(machine, operations, adapter, system held to 10**12, whoever is ended lives on)."""
    sim = lets_go(Calls())
    sim.lingers = True
    at_the_gate(sim, until=10**12, **more)
    ops = ops_on(sim)
    adapter = HostAdapter(ops, enabled=True)
    system = CgroupSystem(adapter, ROOT, "run-t", enabled=True)
    system.within(Term(10**12))
    return sim, ops, adapter, system


ONE = ROOT + "/run-t-1"
WAYS = {  # by which a worker that was left is found gone later
    "what is owed": lambda ops, adapter, system, group: ops.affinity(),
    "the reading before a trial": lambda ops, adapter, system, group: system.missing(),
    "the group's reaping": lambda ops, adapter, system, group: (group.kill(), group.waited_us()),
    "every child of the group": lambda ops, adapter, system, group: group.shared_us(),
    "a look at the group": lambda ops, adapter, system, group: (group.gone(), ops._unsettled()),
    "the group taken away": lambda ops, adapter, system, group: ops.retire(ONE, lambda *_: True),
    "another group": lambda ops, adapter, system, group: ops.mkdir(ROOT + "/run-t-9"),
}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("spoil", ["raises", "interrupted", "nothing", "no word", "yes", "two"])
@pytest.mark.parametrize("name, take", [("raises", None), ("raises", 7), ("interrupted", None), ("nothing", 1), ("no word", None), ("one more", None), ("one more", 7), ("one more", 1)])
def test_a_gate_that_may_hold_the_leave_is_open_as_long_as_somebody_may_be_behind_it(name, take, spoil, way):
    """P1 (review 8272800166): the leave not known to be unsaid, the byte that spoils it not known to be written, the worker not known to be gone, and the gate was
    closed - which let him in. It is kept, as he is: nothing is made beside him, whatever is asked; and it is closed once, by
    whoever finds him gone."""
    sim, ops, adapter, system = on_gate(name=name, spoil=spoil, take=take)
    with pytest.raises(StartFailed) as failed:
        system.spawn(WORK, ("the order",))
    system.within(None)
    group = failed.value.group
    for _ in range(2):
        for ask in WAYS.values():
            try:
                ask(ops, adapter, system, group)
            except (Refused, StartFailed):
                pass
        with pytest.raises(NotStarted, match="not_ready"):
            system.spawn(WORK, ("the order",))
    assert "released" not in sim.names() and shut(sim) is False and sim.names().count("mkdir") == sim.names().count("fork") == 1 and "rmdir" not in sim.names()
    assert ops.frozen == "child_left" and ops._owing() == 1 and failed.value.started is True
    with pytest.raises(Refused, match="released"):
        ops.discard(adapter._workers[ONE][0])
    assert set(sim.end_of) - sim.closed == {fd for fd, end in sim.end_of.items() if end == (GATE, "w")}  # that one, and no other
    sim._gone(101)
    assert shut(sim) is False
    WAYS[way](ops, adapter, system, group)
    assert shut(sim) is True and set(sim.end_of) == sim.closed and "released" not in sim.names()
    assert ops._owing() == 0 and ops.frozen is None
    sim.write = Calls.write.__get__(sim)
    system.spawn(WORK, ("the order",))
    assert sim.names().count("released") == 1 and sim.names().count("fork") == 2


@pytest.mark.parametrize("name, spoil, take, whole", [("raises", None, None, NAME + SPOILT), ("interrupted", None, 1, NAME + SPOILT), ("one more", None, None, NAME + SPOILT), ("one more", None, 1, NAME + SPOILT),
                                                     *((None, spoil, take, ENTRY) for spoil in (None, "raises", "nothing") for take in (None, 7, 1)), (None, "raises", 7, ENTRY[:7]), (None, "nothing", 1, ENTRY[:1])])
def test_a_gate_known_to_hold_no_leave_is_closed_though_somebody_is_behind_it(name, spoil, take, whole):
    """Spoilt, by a write that said it was: or the whole name and no leave, whatever becomes of what would spoil it: or only begun, where the
    time went with its first piece. What is in it is nobody's leave; its closing ends him, and he is owed for all the same."""
    sim, ops, _adapter, system = on_gate(name=name, spoil=spoil, take=take)
    if len(whole) < len(ENTRY):
        real = sim.write

        def write(fd, data):
            took = real(fd, data)
            if sim.end_of[fd] == (GATE, "w"):
                sim.now = 10**12
            return took

        sim.write = write
    with pytest.raises(StartFailed):
        system.spawn(WORK, ("the order",))
    assert sim.pipes[GATE] == whole and shut(sim) is True and "released" not in sim.names()
    assert set(sim.end_of) == sim.closed and ops._owing() == 1 and ops.frozen == "child_left"


@pytest.mark.parametrize("spoils", [True, False])
@pytest.mark.parametrize("piece, there, over", [*((ENTRY, there, over) for there, over in ((0, 1), (1, 1), (7, 1), (28, 1), (29, 1), (0, 100), (29, 100))), (GO, 0, 1), (GO, 1, 1), (GO, 1, 100)])
def test_a_write_that_says_it_took_more_than_it_was_given_says_nothing(piece, there, over, spoils):
    """Review 8277931751: 29 given and 30 said, whatever did get there. It is refused. Of the name that is all: it lets nobody in. Of the
    leave, the gate may hold it."""
    sim = lets_go(Calls())
    sim.lingers = True
    ops, real = ops_on(sim), sim.write

    def write(fd, data):
        if sim.end_of[fd] != (GATE, "w") or bytes(data) not in (piece, SPOILT):
            return real(fd, data)
        if bytes(data) == SPOILT:
            return real(fd, data) if spoils else 0
        sim.pipes[GATE] = sim.pipes.get(GATE, b"") + bytes(data[:there])
        return len(data) + over

    sim.write = write
    system = CgroupSystem(HostAdapter(ops, enabled=True), ROOT, "run-t", enabled=True)
    with pytest.raises(StartFailed) as failed:
        system.spawn(WORK, ("the order",))
    asked = piece == GO
    assert failed.value.started is True and sim.pipes[GATE] == (ENTRY if asked else b"") + piece[:there] + (SPOILT if asked and spoils else b"")
    assert shut(sim) is (spoils or not asked) and (ops.frozen, ops._owing()) == ("child_left", 1) and "released" not in sim.names()
    sim._gone(101)
    assert ops._owing() == 0 and ops.frozen is None and shut(sim) is True and set(sim.end_of) == sim.closed and "released" not in sim.names()


@pytest.mark.parametrize("at", ["kill", "wait", "close", "the clock"])
@pytest.mark.parametrize("spoil", [None, "raises", "interrupted"])
def test_an_interruption_on_the_way_out_lets_nobody_in(at, spoil):
    """In the ending, the waiting, the closing or the very look that refuses: he is owed for, and his gate is as it was or closed on no name."""
    sim, ops, _adapter, system = on_gate(name="raises", spoil=spoil)
    sim.lingers, hit = at != "close", []
    name = {"the clock": "clock_us"}.get(at, at)
    real = getattr(sim, name)

    def cut(*given):
        found = real(*given)
        if sim.pipes.get(GATE, b"").startswith(ENTRY if at == "the clock" else NAME) and not hit and (at != "close" or sim.end_of[given[0]] == (GATE, "w")):
            hit.append(None)
            raise KeyboardInterrupt
        return found

    setattr(sim, name, cut)
    with pytest.raises(StartFailed):
        system.spawn(WORK, ("the order",))
    assert hit and "released" not in sim.names()
    if at != "close":
        assert shut(sim) is (spoil is None or at == "the clock") and ops._owing() == 1  # (at the last look there is no leave yet)
        sim._gone(101)
    assert ops._owing() == 0 and ops.frozen is None and shut(sim) is True and set(sim.end_of) == sim.closed and "released" not in sim.names()


def test_a_wait_that_gives_nothing_to_go_by_leaves_the_gate_open():
    """He may be gone or not, and nobody will know: as the operations are, for good."""
    sim, ops, _adapter, system = on_gate(name="raises", spoil="raises")
    sim.wait = lambda pid: 1 / 0
    with pytest.raises(StartFailed):
        system.spawn(WORK, ("the order",))
    assert shut(sim) is False and ops.frozen == "wait_unknown" and ops._owing() == 1 and "released" not in sim.names()


@pytest.mark.parametrize("lingers", [False, True])
def test_a_call_whose_worker_is_left_at_his_gate_is_a_stopped_one(lingers):
    """Its group is killed, asked and read as ever. Where that ended him the next call is made; where it did not there is none
    until he is gone - and then there is, with nothing lost: every end closed, and the group his own."""
    sim = lets_go(Calls())
    ops, until = ops_on(sim), S
    at_the_gate(sim, spoil="raises", until=until)
    sim.kill = lambda pid: sim._op("kill", pid)
    sim.lingers = lingers
    system = CgroupSystem(HostAdapter(ops, enabled=True), ROOT, "run-t", enabled=True)
    watch = GroupSupervisor(system, "t", "v", "run-t")
    permit = Permit(until=until)
    said = watch.call(WORK, ("the order", permit), 10 * S, 10**12)
    assert (said.ended, said.group_gone, said.cpu_us, permit.told) == ("stopped", not lingers, 0, []) and ("write_text", ONE + "/cgroup.kill", "1") in sim.log
    assert shut(sim) is True and "released" not in sim.names()
    assert watch.handed.records[0].group == ONE and watch.records[0]["ended"] == "stopped"
    if lingers:
        with pytest.raises(NotStarted, match="not_ready"):
            watch.call(WORK, ("the order", lambda: True), S, S)
        assert ops.retire(ONE, lambda *_: True) == "child_left" and sim.names().count("mkdir") == 1
        sim._gone(101)
        assert system.missing() == () and shut(sim) is True
    assert ops.retire(ONE, lambda *_: True) is True and set(sim.end_of) == sim.closed and "released" not in sim.names()
    sim.write, sim.now = Calls.write.__get__(sim), 2 * S
    system.spawn(WORK, ("the order",))
    assert sim.names().count("released") == 1


def dies(sim):
    """This process is gone: nothing of it runs any more, and the system closes every end it held - the gates as they are."""
    for fd in [fd for fd in sim.end_of if fd not in sim.closed]:
        sim.close(fd)


def asks_and_works(sim, hands):
    """Whoever was let in, served on his order with nobody there to answer: what came of it, and what each of his questions was answered."""
    left, answers = [sim.pipes[0]] if sim.pipes.get(0) else [], []

    def write(data):
        raise BrokenPipeError

    def work(text, permit):
        for _ in range(2):
            answers.append(permit("w"))
            if answers[-1]:
                hands.append(text)

    return serve(lambda: left.pop() if left else None, write, "run-t", work), answers


@pytest.mark.parametrize("spoil", [None, "raises", "nothing"])
@pytest.mark.parametrize("take", [None, 7, 1])
@pytest.mark.parametrize("where", ["the last look", "the ending", "the leave not taken"])
def test_a_gate_closed_by_this_process_s_end_before_the_leave_lets_nobody_in(where, take, spoil):
    """11C (review 8301498767): the whole name in the gate, what would spoil it and what would end him both failed, and this process
    gone. Before there was a leave he was served by that close, and only his questions were answered no."""
    sim, _ops, _adapter, system = on_gate(name="raises" if where == "the leave not taken" else None, spoil=spoil, take=take)
    killed, gone = [], []

    def end_here():
        if not gone:
            gone.append(sim.pipes[GATE])
            dies(sim)
        raise SystemExit  # (nothing of what comes after this is done by a process that is gone: the closes below come to nothing)

    if where == "the last look":
        real = sim.clock_us
        sim.clock_us = lambda: end_here() if sim.pipes.get(GATE) == ENTRY else real()
    elif where == "the ending":
        sim.kill = lambda pid: (killed.append(pid), end_here())
    else:
        write = sim.write
        sim.write = lambda fd, data: end_here() if sim.end_of[fd] == (GATE, "w") and bytes(data) == GO else write(fd, data)
    with pytest.raises(BaseException):  # noqa: B017
        system.spawn(WORK, ("the order",))
    assert gone == [ENTRY] and sim.names().count("released") == 0
    assert gate(iter((ENTRY, b"")).__next__, lambda: pytest.fail("served")) == 2


@pytest.mark.parametrize("gives", [ENTRY[:n] for n in (0, 1, 7, 28)] + [ENTRY, ENTRY + b"\0", ENTRY + GO + GO, ENTRY + GO + b"\0", ENTRY + b"\x07", ENTRY + b"\x07" + GO, GO, GO + ENTRY, ENTRY[:-1] + GO, ENTRY + GO + ENTRY + GO, ENTRY + ENTRY + GO])
@pytest.mark.parametrize("size", [1, 2, 29, 300])
def test_nothing_but_the_name_and_one_leave_is_served(gives, size):
    """Nothing, the name short, whole with no leave, another word for it, the leave twice, first, or after half a name: cut anyhow."""
    left, served = [gives[n:n + size] for n in range(0, len(gives), size)], []
    assert gate(lambda: left.pop(0) if left else b"", lambda: served.append(1)) == (2 if gives else 0) and served == []


@pytest.mark.parametrize("size", [1, 7, 29, 30, 300])
def test_the_name_and_one_leave_are_served_once(size):
    left, served = [NAME[n:n + size] for n in range(0, len(NAME), size)], []
    assert gate(lambda: left.pop(0) if left else b"", lambda: served.append(1) or 7) == 7 and served == [1]


def test_whoever_was_let_go_before_this_process_was_gone_is_given_no_hand():
    """The other side of it: the leave was said, and then there is nobody. He is served once - by the order that was on its way - and
    that he has ended, or what he used, nobody here can say: each question is a no, and no receipt is out."""
    sim = lets_go(Calls())
    system = CgroupSystem(HostAdapter(ops_on(sim), enabled=True), ROOT, "run-t", enabled=True)
    system.spawn(WORK, ("the order",))
    assert sim.names().count("released") == 1 and sim.procs[101]["exited"] is False
    dies(sim)
    hands = []
    said, answers = asks_and_works(sim, hands)
    assert said is not None and answers == [False, False] and hands == [] and sim.names().count("released") == 1 and sim.procs[101]["exited"] is False


@pytest.mark.parametrize("name", ["raises", "interrupted", "nothing", "no word", "one more"])
def test_a_leave_nobody_knows_was_said_is_the_one_case_left_and_gives_no_hand(name):
    """What is still not kept from here: a write of that one byte which was taken and said otherwise, with no byte after it and nobody
    ended - and then this process gone. It was a leave. He is served, and his questions are answered no."""
    sim, ops, _adapter, system = on_gate(name=name, spoil="raises")
    with pytest.raises(StartFailed):
        system.spawn(WORK, ("the order",))
    assert shut(sim) is False and ops._owing() == 1 and "released" not in sim.names()
    dies(sim)
    hands = []
    said, answers = asks_and_works(sim, hands)
    assert sim.names().count("released") == 1 and said is not None and answers == [False, False] and hands == []


def test_a_call_made_inside_another_s_start_leaves_that_one_its_moment():
    """The same supervisor called in the look for the outer call's group: that one is over, and the outer start is held to its
    own moment again - by the system, by the operations and by the end its permits are written on."""
    sim = lets_go(Calls())
    ops = ops_on(sim)
    system = CgroupSystem(HostAdapter(ops, enabled=True), ROOT, "run-t", enabled=True)
    watch, real, inner, until = GroupSupervisor(system, "t", "v", "run-t"), sim.exists, [], 10**9

    def exists(path):
        found = real(path)
        if path.endswith("/run-t-1") and not inner:
            inner.append(None)
            with pytest.raises(NotStarted, match="not_in_time"):
                watch.call(WORK, ("another order", lambda: True), S, 0)
            inner.append(begun(sim))
            sim.now = until
        return found

    sim.exists = exists
    permit = Permit(until=until)
    said = watch.call(WORK, ("the order", permit), 10 * S, 10**12)
    assert inner == [None, []] and begun(sim) == [] and said.ended == "raised" and permit.told == [("unbegun", True)]
    assert system._terms == system._host._terms == ops._terms == ()


def test_the_term_is_for_one_call():
    """It is said before the start and taken back after it, and the end that writes the permits keeps the one it was made with."""
    sim = Scripted([("ask",), ("return", 1)], [("ask",), ("return", 1)])
    said, sim.within = [], lambda term: said.append(term)
    watch = supervisor(sim)
    for _ in range(2):
        assert watch.call(None, (1, (1,), ("a",), lambda: True), S, 5 * S).ended == "returned"
    assert [one is None for one in said] == [False, True, False, True] and said[0] is not said[2]
    assert said[0].until == round(1000.0 * S) + 5 * S
    sim.spawn = lambda *given: 1 / 0
    with pytest.raises(ZeroDivisionError):
        watch.call(None, (1, (1,), ("a",), lambda: True), S, S)
    assert said[-1] is None


# ----------------------------------------------------------------------------------------------- the supervisor's call


class Permit:
    """A permit that has more to it, and what it was told."""

    def __init__(self, sim=None, takes=0, says=True, **more):
        self.sim, self.takes, self.says, self.told = sim, takes, says, []
        self.__dict__.update(more)

    def __call__(self, *word):
        if self.takes:
            self.sim.now += self.takes
        return self.says

    def unbegun(self, late):
        self.told.append(("unbegun", late))


@pytest.mark.parametrize("takes, yes", [(4.999999, 1), (5, 0), (6.000002, 0)])
def test_what_the_asking_took_is_off_the_call_s_time(takes, yes):
    sim = Scripted([("ask",), ("return", 1)])
    permit = Permit(sim, takes)
    said = supervisor(sim).call(None, (1, (1,), ("a",), permit), S, 5 * S)
    assert sim.groups[0].answers == [True] * yes and permit.told == []
    assert said.ended == ("returned" if yes else "stopped") and sim.groups[0].kills == (0 if yes else 1)


def test_what_its_word_is_confirmed_on_is_asked_after_the_clock_was_read():
    sim, stands = Scripted([("ask",), ("return", 1)]), [True]
    permit = Permit(stands=lambda: stands[0])
    real, sim.clock_us = sim.clock_us, None

    def clock_us():
        if sim.groups and sim.groups[0].script == [("return", 1)]:
            stands[0] = False  # another's, at the reading that follows the yes
        return real()

    sim.clock_us = clock_us
    said = supervisor(sim).call(None, (1, (1,), ("a",), permit), S, 5 * S)
    assert (said.ended, sim.groups[0].answers, sim.groups[0].kills) == ("raised", [], 1)


@pytest.mark.parametrize("until, asked_for", [(3, 3), (5, 5), (9, 5)])
def test_the_permit_may_bring_an_earlier_moment_and_no_later_one(until, asked_for):
    sim = Scripted([("ask",)])
    began = sim.now
    permit = Permit(until=round((began + until) * S))
    said = supervisor(sim).call(None, (1, (1,), ("a",), permit), S * 100, 5 * S)
    assert said.ended == "stopped" and sim.now - began == asked_for
    for bad in (1.5, "5", True):
        with pytest.raises(Unsupervisable, match="bad_call"):
            supervisor(Scripted()).call(None, (1, (1,), ("a",), Permit(until=bad)), S, S)


@pytest.mark.parametrize("where, group", [("exists", False), ("read", True)])
@pytest.mark.parametrize("told", [True, False])
def test_a_call_whose_time_was_gone_before_its_worker_was_started_has_used_nothing(where, group, told):
    """With no group it is no call, and the permit is told; with one it is one that was stopped, its group seen gone, and written down."""
    host = Host()
    root, real = root_of(host), getattr(host, where)

    def takes(path):
        found = real(path)
        if path.startswith(root + "/run-1-1") and (where == "exists" or path.endswith("cgroup.procs")) and not host.channels:
            host.now += 5 * S if not getattr(host, "gone_by", False) else 0
            host.gone_by = True
        return found

    setattr(host, where, takes)
    watch = GroupSupervisor(CgroupSystem(host, root, "run-1", enabled=True), "t", "v", "run-1")
    permit = Permit() if told else (lambda: True)
    if not group and not told:
        with pytest.raises(NotStarted, match="not_in_time"):
            watch.call(None, (1, (1,), ("a",), permit), S, 5 * S)
    else:
        said = watch.call(None, (1, (1,), ("a",), permit), S, 5 * S)
        assert (said.ended, said.group_gone, said.cpu_us) == ("stopped" if group else "raised", True, 0) and isinstance(said, Supervised)
        assert not told or permit.told == ([] if group else [("unbegun", True)])
    assert [call[0] for call in host.started()] == ["mkdir"] * group and [one["ended"] for one in watch.records] == ["stopped" if group else "not_started"]
