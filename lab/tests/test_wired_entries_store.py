"""CASH-07B: the timing's two arms and the first trial with every word of every call crossing the bounded wire.

Issue #1, plan 8181621703 (2). Needs `training/cash_trial.py` and `training/t0_timing.py` of #71 with their tests,
and `lab/database/*.py` of #20 and #4 - none of them part of this branch; without them this module is skipped. It is
run on a copy that has both chains. The host is made up, the clock is the host's number, the files are temporary,
the cents virtual. Nothing is timed: a worker is a thread of this process doing its order, and what a call "costs"
is what the host is told to count.
"""

import queue
import sqlite3
import threading

import pytest

pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")
pytest.importorskip("database.cash_feed", reason="database/cash_feed.py of #20 is not in this branch")
if not hasattr(pytest.importorskip("training.cash_trial", reason="training/cash_trial.py is not in this branch"), "simulated_first_trial"):
    pytest.skip("training/cash_trial.py of #71 is not in this branch", allow_module_level=True)

from training.chunk_handover import WORK
from training.chunk_handover import work as real_work
from training.t0_timing import CASE
from training.wire_handover import SupervisorEnd, encode, serve

from .test_cgroup_system import S
from .test_chunk_handover import Working
from .test_referee_rebuy_ledger import NET
from .test_table_handover_store import ran as timed
from .test_table_handover_store import written
from .test_trial_chain_store import (
    TRAINED,
    Stored,
    cash_left,
    figures,
    given,
)

RUNS = ("run-t", "run-e", "speed-a", "speed-b")


class Bounded:
    """The channel of one worker over two made-up ways that never wait, the supervisor's end bounded by the host's
    clock. Down - supervisor to worker - takes `take(n)` bytes of what it is offered: all, some, or none just now.
    Up hands the supervisor what the worker wrote, `piece` bytes a read. A read with nothing there costs no time
    while the worker is at its work - the made-up worker's work takes none - and `wait` microseconds once the
    channel is `held` up: a worker that will say no more."""

    def __init__(self, host, path, text, run_id, chunk):
        self.host, self.path, self.answers, self.run_id, self.chunk = host, path, [], run_id, chunk
        self.down, self.up, self.held, self.shuts, self.sent = queue.Queue(), queue.Queue(), False, 0, b""
        self.until = host.now
        self.take = lambda data: len(data)  # how much of what the supervisor's end offers goes down
        self.said = lambda data: data  # what the worker writes, as it comes up
        self.stuck = 0  # writes that took nothing
        host.made(self)

        def write(data):
            took = self.take(data)
            if took == 0:
                self.stuck += 1
                self.waited()
            for start in range(0, took, host.piece or took):
                self.down.put(data[start:min(took, start + (host.piece or took))])
            self.sent += data[:took]
            return took

        def read():
            try:
                return self.up.get(timeout=0.002)
            except queue.Empty:
                if self.held:
                    self.waited()
                return b""

        def shut():
            self.shuts += 1
            self.down.put(None)

        self.end = SupervisorEnd(read, write, shut, run_id, chunk, text, clock=lambda: host.now)

        def worker_read():
            try:
                return self.down.get(timeout=0.002)
            except queue.Empty:
                return b""

        def worker_write(data):
            data = self.said(data)
            for start in range(0, len(data), host.piece or len(data) or 1):
                self.up.put(data[start:start + (host.piece or len(data))])

        def run():
            failed = serve(worker_read, worker_write, run_id, real_work)
            if failed is not None:
                host.failures.append(failed)
            self.up.put(None)

        threading.Thread(target=run, daemon=True).start()

    def waited(self):
        """A try that got nothing waits as a real end would: `wait` microseconds, and never past the poll's own time."""
        self.host.now += max(1, min(self.host.wait, self.until - self.host.now))

    def poll(self, timeout_us):
        began, self.until = self.host.now, self.host.now + timeout_us
        event = self.end.poll(timeout_us)
        assert self.host.now - began <= timeout_us  # no poll outlasts what it was given
        if event[0] in ("done", "lost"):
            self.host.members[self.path] = 0
            self.down.put(None)  # the made-up group is gone: its worker with it
            if event[:2] == ("done", "returned"):
                self.host.receipts.append(event[2])
        return event

    def answer(self, yes):
        self.answers.append(yes)
        if yes is True and self.host.per == "hand":
            self.host.used[self.path] += self.host.cost
            self.host.now += self.host.cost
        self.end.answer(yes)


class Wire(Working):
    """The made-up host with every worker on a bounded wire. `per`: what a cost is counted for - each hand permitted,
    or each call. `at(channel)` is called as each channel is made, to set what happens to it."""

    def __init__(self, piece=0, per="hand", wait=S, at=None, **more):
        super().__init__(**more)
        self.piece, self.per, self.wait, self.at, self.chunks = piece, per, wait, at, {}

    def made(self, channel):
        if self.at is not None:
            self.at(channel)

    def start(self, path, step, args):
        self.calls.append(("start", path))
        assert step == WORK and type(args) is tuple and len(args) == 1 and type(args[0]) is str
        run_id = next(name for name in RUNS if f"/{name}-" in path)
        self.chunks[run_id] = self.chunks.get(run_id, 0) + 1
        self.members[path] = 1
        self.orders.append(args[0])
        if self.per == "call":
            self.used[path] += self.cost
            self.now += self.cost
        self.channels.append(Bounded(self, path, args[0], run_id, self.chunks[run_id]))
        return self.channels[-1]

    def write(self, path, text):
        super().write(path, text)
        for channel in self.channels:
            if channel.path == path.rpartition("/")[0]:
                channel.down.put(None)  # killed: the worker reads its end closed


def permits(host, run_id=None):
    return sum(channel.end.permits for channel in host.channels if run_id is None or channel.run_id == run_id)


# --------------------------------------------------------------------------------------- the timing's two arms

B, H = "BUYIN", "HAND_RESULT"
# The case as a ledger holds it, a seat's buy-ins and hand results in order: (hand, what, off the table, on it) after
# each. Every seat buys in for 20000 of its 500000; seat 1 wins the first hand, the other five buy in again for the
# second, which seat 4 wins. 1200 of rake: the six nets sum to -1200.
LOSER = ((1, B, 480_000, 20_000), (1, H, 480_000, 0), (2, B, 460_000, 20_000), (2, H, 460_000, 0))
SEATS = {0: LOSER, 2: LOSER, 3: LOSER, 5: LOSER,
         1: ((1, B, 480_000, 20_000), (1, H, 480_000, 119_400), (2, H, 480_000, 99_400)),
         4: (*LOSER[:3], (2, H, 460_000, 119_400))}


def amiss(files):
    """Where an arm's ledger is not the case: (arm, seat, what is there, what should be). Read from the files."""
    found, arms = [], {}
    for arm, (_, ledger) in zip("ab", files, strict=True):
        db = sqlite3.connect(ledger)
        try:
            rows = db.execute("SELECT trajectory_id, unit_index, type, bank_after_cents, table_after_cents FROM events"
                              " WHERE type IN ('BUYIN', 'HAND_RESULT') ORDER BY trajectory_id, seq").fetchall()
            closed = dict(db.execute("SELECT trajectory_id, bank_after_cents + table_after_cents FROM events WHERE type = 'CLOSE'"))
        finally:
            db.close()
        arms[arm] = {seat: tuple(row[1:] for row in rows if row[0] == f"T0-{arm}-{seat}") for seat in range(6)}
        for seat in range(6):
            if arms[arm][seat] != SEATS[seat]:
                found.append((arm, seat, arms[arm][seat], SEATS[seat]))
            if closed.get(f"T0-{arm}-{seat}", 0) - 500_000 != NET[seat]:
                found.append((arm, seat, "net", closed.get(f"T0-{arm}-{seat}")))
        if len(rows) != sum(len(one) for one in SEATS.values()):
            found.append((arm, None, len(rows), "rows"))
    found += [("a/b", seat, arms["a"][seat], arms["b"][seat]) for seat in range(6) if arms["a"][seat] != arms["b"][seat]]
    return found


def test_the_case_is_five_seats_buying_in_again_and_two_winners():
    assert NET == (-40_000, 79_400, -40_000, -40_000, 79_400, -40_000)
    assert [seat for seat, events in SEATS.items() if sum(1 for one in events if one[1] == B) == 2] == [0, 2, 3, 5, 4]
    assert all(events[-1][2] + events[-1][3] - 500_000 == NET[seat] for seat, events in SEATS.items())


@pytest.mark.parametrize("change, seat", [
    ("UPDATE events SET table_after_cents = 119399 WHERE trajectory_id = 'T0-b-1' AND type = 'HAND_RESULT' AND unit_index = 1", 1),
    ("UPDATE events SET bank_after_cents = 460001 WHERE trajectory_id = 'T0-b-3' AND type = 'BUYIN' AND unit_index = 2", 3),
    ("UPDATE events SET table_after_cents = 1 WHERE trajectory_id = 'T0-a-0' AND type = 'HAND_RESULT' AND unit_index = 2", 0),
    ("DELETE FROM events WHERE trajectory_id = 'T0-a-5' AND type = 'BUYIN' AND unit_index = 2", 5),
    ("UPDATE events SET unit_index = 7 WHERE trajectory_id = 'T0-b-4' AND type = 'HAND_RESULT' AND unit_index = 2", 4),
], ids=["a cent on the table", "a cent off it", "a loser left a cent", "a buy-in gone", "another hand's number"])
def test_a_ledger_a_cent_off_in_one_hand_of_one_seat_is_not_the_case(tmp_path, change, seat):
    """P2 (review 8182759620): after a run that went well, `T0-b-1`'s first hand set to 119399 on the table - the
    last hand, the counts and every assertion there was stayed as they were. Read hand by hand and seat by seat it
    is found, in the arm and at the seat it is in, and the two arms no longer alike."""
    found, _trials, files, _path, _host = timed(tmp_path, "WAL", 1, host=Wire(4096, per="call", cost=S // 4))
    assert found.valid is True and amiss(files) == []
    arm = "a" if "'T0-a-" in change else "b"
    db = sqlite3.connect(files["ab".index(arm)][1])
    db.execute("PRAGMA foreign_keys = OFF")
    assert db.execute(change).rowcount == 1
    db.commit()
    db.close()
    wrong = amiss(files)
    assert written(files) == [(2, 26), (2, 26)] or "DELETE" in change  # the counts alone do not tell
    assert (arm, seat) in {one[:2] for one in wrong} and ("a/b", seat) in {one[:2] for one in wrong}
    assert {one[1] for one in wrong} <= {seat, None}


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("piece", [0, 4096, 5], ids=["whole", "4096 bytes", "five bytes"])
@pytest.mark.parametrize("chunk, total", [(1, 1000), (2, 500)])
def test_the_case_of_hands_60_and_61_over_the_bounded_wire_is_the_case(tmp_path, journal, piece, chunk, total):
    """Plan 8181621703 (2): the A/A case - five seats buying in again, 1200 of rake an arm, no seat differing in any
    hand - with each call's order, questions, permits and receipt crossing as bytes; a made-up 250 ms counted for
    each call: 1000 ms for both arms a hand a call, 500 two hands a call."""
    found, trials, files, _path, host = timed(tmp_path, journal, chunk, host=Wire(piece, per="call", cost=S // 4))
    assert host.failures == [] and (found.valid, found.reason) == (True, None)
    assert found.nets == (NET, NET) == (CASE.nets, CASE.nets) and found.difference == (0,) * 6 and found.hands == (2, 2)
    assert sum(NET) == -1200 and amiss(files) == []  # each arm's own ledger, hand by hand and seat by seat
    assert found.cost_ms == (total // 2, total // 2) == (trials[0][6], trials[1][6]) and found.used_ms == total
    assert len(host.channels) == 2 * (2 // chunk) and permits(host, "speed-a") == permits(host, "speed-b") == 2
    assert [channel.shuts for channel in host.channels] == [1] * len(host.channels) and written(files) == [(2, 26), (2, 26)]
    count = [encode(one.run_id, one.chunk, "end", asked=chunk, yes=chunk) for one in host.channels]
    assert all(one.sent.endswith(last) for one, last in zip(host.channels, count, strict=True))  # each call ended by both counts


# --------------------------------------------------------------------------------------------- the first trial


@pytest.mark.parametrize("principal, journal, chunk, evaluated, left", [(39_999, "WAL", (4, 7), 171, 1_858_250),
                                                                         (40_000, "DELETE", (4, 180), 180, 1_858_160)])
def test_the_trial_of_review_8181621703_over_the_bounded_wire(tmp_path, principal, journal, chunk, evaluated, left):
    """The two rows of review 8181621703's table, with 41340000 ms of the cash share on fixture records: the permits,
    what is left to begin again with, each version's net, hands played of hands planned, bb/100, and how many tables
    were played out and how many ran out - the same for the three versions, and no verdict."""
    from fractions import Fraction

    from training.ledger_audit import ON_RECORD, Earlier

    from .test_cash_trial import SHA

    history = (*ON_RECORD, Earlier("cash", "earlier", SHA, "old", 41_340_000, True))
    made = Stored(tmp_path, journal, given={"principal": principal}).handed(Wire(4096))
    try:
        more = {"measures": {**made.measures(chunk[0]), "history": history}, "evaluating": {**made.measures(chunk[1]), "history": history}}
        found, trials = made.run(chunk=chunk, **more)
        assert (found.valid, found.reason) == (True, None) and [row[5] for row in trials] == [4, evaluated] and made.host.failures == []
        assert (permits(made.host, "run-t"), permits(made.host, "run-e")) == (4, evaluated) == (given(made.host, "run-t"), given(made.host, "run-e"))
        assert cash_left(made, history) == (True, left) and left == 43_200_000 - 41_340_000 - 10 * (4 + evaluated)
        short = [n for n, (stored, _) in enumerate(made.booked()[TRAINED:]) if len(stored) == 1]
        assert short == ([18, 19, 20, 72, 73, 74, 87, 88, 89] if principal == 39_999 else [])
        report = found.report
        assert (report["scored"], report["verdict"]) == (True, "insufficient_evidence")
        bust = principal == 39_999
        for arm in report["arms"].values():
            assert arm["bb100_planned"] == (Fraction(10382, 15) if bust else Fraction(27427, 40))
            assert (arm["completion"], arm["bust"]) == ((Fraction(9, 10), Fraction(1, 10)) if bust else (1, 0))
            # the net: bb/100 over the hands planned - 60 a version - at a big blind of 200
            assert arm["bb100_planned"] * 200 * 60 / 100 == (83056 if bust else 82281)
        # the calls: the training's one; the evaluation's 171 hands seven a call - 24 of seven, one of three and a
        # last that finds nothing left to play - or its 180 in one
        calls = [one.end.permits for one in made.host.channels if one.run_id == "run-e"]
        assert [one.end.permits for one in made.host.channels if one.run_id == "run-t"] == [4]
        assert calls == ([7] * 24 + [3, 0] if bust else [180]) and len(made.host.channels) == (1 + 26 if bust else 1 + 1)
    finally:
        made.close()


# ------------------------------------------- the first evaluation chunk, its hands settled, and then no clean end


def first_evaluation(how):
    def at(channel):
        if (channel.run_id, channel.chunk) == ("run-e", 1):
            how(channel)
    return at


def receipt_dropped(channel):
    def said(data):
        if b'"kind":"receipt"' in data:
            channel.held = True  # the worker has said its last: from here on waiting is all there is
            return b""
        return data
    channel.said = said


def a_byte_after_the_end(extra):
    def how(channel):
        channel.said = lambda data: data + extra if b'"kind":"ended"' in data else data
    return how


def write_end_stuck(channel):
    def said(data):
        if b'"kind":"receipt"' in data:
            channel.take = lambda offered: 0  # the supervisor's count of the call cannot go out
        return data
    channel.said = said


HOWS = {"the receipt lost": receipt_dropped, "an empty line after the end": a_byte_after_the_end(b"\n"),
        "a byte after the end": a_byte_after_the_end(b"x"), "the write end stuck": write_end_stuck}


# what: (the reason, the evaluation's row, whether the group had to be killed)
ENDS = {"the receipt lost": ("evaluation:wall_limit", ("cash:a-evaluation", "stopped", 180, 59_000), True),
        "the write end stuck": ("evaluation:wall_limit", ("cash:a-evaluation", "stopped", 180, 59_000), True),
        "an empty line after the end": ("evaluation:step_failed", ("cash:a-evaluation", "failed", 7, 875), False),
        "a byte after the end": ("evaluation:step_failed", ("cash:a-evaluation", "failed", 7, 875), False)}
TRAINING = ("cash:a", "stopped", 4, 500)


def left_of(made):
    return cash_left(made, ())[1]


@pytest.fixture(scope="module")
def reference(tmp_path_factory):
    """The same trial on the host's queue, its first evaluation receipt lost: what seven hands leave in the books."""
    from .test_trial_chain_store import receipt_lost

    booked = {}
    for journal in ("DELETE", "WAL"):
        made = Stored(tmp_path_factory.mktemp(f"reference-{journal}"), journal).handed(Working(cost=S // 8))
        receipt_lost(made.host, 2)
        try:
            found, trials = made.run(chunk=(4, 7))
            assert (found.valid, found.reason, figures(trials)) == (False, "evaluation:step_failed", [TRAINING, ENDS["a byte after the end"][1]])
            booked[journal] = made.booked()
        finally:
            made.close()
    return booked


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("what", sorted(HOWS))
def test_a_first_evaluation_chunk_that_does_not_end_cleanly_ends_the_trial_and_nothing_is_played_again(tmp_path, journal, what, reference):
    """Plan 8181621703 (2): the first evaluation chunk - seven hands, settled and written - and then its receipt
    lost, a byte after its last word, or the supervisor's count unable to go out for as long as the made-up clock
    runs. Seven permits were given and stay given; the hands written stay written, as the queue's host left them;
    what was used is booked once - 875 ms for seven hands where the call is known to have ended, all the run could
    still have used where it was stopped at its wall-clock limit; the group is gone, killed where it had not gone
    by itself; no chunk follows, there is no report, and no run under these names or others is begun again."""
    reason, row, killed = ENDS[what]
    made = Stored(tmp_path, journal).handed(Wire(4096, cost=S // 8, at=first_evaluation(HOWS[what])))
    try:
        found, trials = made.run(chunk=(4, 7))
        booked, left = made.booked(), left_of(made)
    finally:
        made.close()
    host = made.host
    assert (found.valid, found.reason, found.report) == (False, reason, None) and figures(trials) == [TRAINING, row]
    assert (permits(host, "run-t"), permits(host, "run-e")) == (4, 7) == (given(host, "run-t"), given(host, "run-e"))
    assert [(one.run_id, one.chunk) for one in host.channels] == [("run-t", 1), ("run-e", 1)]  # no chunk after it
    assert booked == reference[journal] and sum(len(hands) for hands, _ in booked[TRAINED:]) == 6  # three tables whole; the seventh hand's is not
    assert left == 43_200_000 - 500 - row[3]  # the parent's count and the groups' in it: each millisecond once
    kills = [call for call in host.calls if call[0] == "write"]
    assert kills == ([("write", host.channels[1].path + "/cgroup.kill", "1")] if killed else []) and host.members[host.channels[1].path] == 0
    last = host.channels[1]
    if what == "the write end stuck":
        assert last.stuck >= 59 and last.shuts == 0 and not last.sent.endswith(encode("run-e", 1, "end", asked=7, yes=7))
        assert last.end.permits == 7 and last.end.broken is None  # idle to the last: stopped by the supervisor's clock, not by a fault
    elif killed:
        assert last.stuck == 0 and last.end.broken is None
    else:
        assert last.end.broken == ("out_of_turn" if what.startswith("an empty line") else "cut_off") and last.shuts == 1
    for runs, refused in ((("run-t", "run-e"), "training:run_started_before"), (("run-t2", "run-e2"), "training:trial_exists")):
        again = Stored(tmp_path, journal)
        if runs[0] != "run-t":
            again.renamed(*runs)
        again.handed(Wire(4096, cost=S // 8), runs)
        try:
            once_more, rows_again = again.run(chunk=(4, 7))
            assert (once_more.valid, once_more.reason, once_more.report) == (False, refused, None)
            assert again.host.channels == [] and figures(rows_again) == [TRAINING, row] and again.booked() == booked and left_of(again) == left
        finally:
            again.close()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("what", ["the receipt lost", "the write end stuck"])
def test_a_group_not_known_to_be_gone_after_that_leaves_the_trial_unknown_and_the_book_stopped(tmp_path, journal, what):
    """And where the kill is not known to have emptied the group: the evaluation is `unknown`, charged all it could
    still have used, and stays so - nothing is begun on the book afterwards, by any name."""
    made = Stored(tmp_path, journal).handed(Wire(4096, cost=S // 8, at=first_evaluation(HOWS[what]), stubborn=True))
    try:
        found, trials = made.run(chunk=(4, 7))
        booked = made.booked()
    finally:
        made.close()
    row = ("cash:a-evaluation", "unknown", 180, 59_000)
    assert (found.valid, found.reason, found.report) == (False, "evaluation:group_not_stopped", None) and figures(trials) == [TRAINING, row]
    assert permits(made.host, "run-e") == 7 and len(made.host.channels) == 2
    for runs in (("run-t", "run-e"), ("run-t2", "run-e2")):
        again = Stored(tmp_path, journal)
        if runs[0] != "run-t":
            again.renamed(*runs)
        again.handed(Wire(4096, cost=S // 8), runs)
        try:
            once_more, rows_again = again.run(chunk=(4, 7))
            assert (once_more.valid, once_more.report) == (False, None) and again.host.channels == []
            assert figures(rows_again) == [TRAINING, row] and again.booked() == booked
        finally:
            again.close()
