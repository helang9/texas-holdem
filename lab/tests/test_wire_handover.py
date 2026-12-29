"""CASH-06D: the messages between a worker and its supervisor, over byte ends made up here.

Issue #1, plan 8174207159 item 4. No process is started and no pipe is opened: the two ends are lists of bytes in
this process, cut where a test says; the worker is `chunk_handover.work` or a stand-in for it, called here.
"""

import queue
import threading

import pytest

from training import wire_handover as wire
from training.chunk_handover import WORK
from training.chunk_handover import work as real_work
from training.wire_handover import (
    TRIES,
    SupervisorEnd,
    WireFault,
    decode,
    encode,
    serve,
)

from .test_cgroup_system import ROOT as ROOT_OF
from .test_chunk_handover import Working, handed

pytestmark = pytest.mark.usefixtures("stand_in_books")

CUTS = pytest.mark.parametrize("cut", ["whole", "a byte at a time", "seven bytes", "all at once"])


class Way:
    """Bytes one way. `cut` says how what was written is handed to the reader."""

    def __init__(self, cut="whole", change=None, late=None):
        self.cut, self.held, self.all, self.closed = cut, b"", b"", False
        self.change = change  # what is written, changed on its way
        self.late, self.shutting, self.empty = late, False, 0  # bytes that come a while after the writer shut, before the close

    def write(self, data):
        assert type(data) is bytes and not self.closed and not self.shutting
        data = data if self.change is None else self.change(data)
        self.held += data
        self.all += data

    def shut(self):
        if self.late is None:
            self.closed = True
        self.shutting = True

    def read(self):
        if not self.held and self.shutting and not self.closed:
            self.empty += 1  # nothing just now - and that is not the close
            if self.empty > 60:
                self.held, self.closed = self.held + self.late, True
            else:
                return b""
        if not self.held:
            return None if self.closed else b""
        size = {"a byte at a time": 1, "seven bytes": 7}.get(self.cut, len(self.held))
        if self.cut == "whole":
            size = self.held.index(b"\n") + 1 if b"\n" in self.held else len(self.held)
        out, self.held = self.held[:size], self.held[size:]
        return out


def worked(hands, receipt="the receipt", word="w", fails_at=None):
    """A stand-in for the worker's task: asks for `hands` hands, plays (notes) each it is permitted, answers."""
    played = []

    def work(text, permit):
        for number in range(1, hands + 1):
            if permit(word) is not True:
                break
            played.append(number)
            if number == fails_at:
                raise RuntimeError("the work failed")
        return receipt

    return work, played


def crossed(hands=3, cut="whole", says=lambda number: True, run=("run-t", "run-t"), chunk=1, spoil=None, change=None, late=None, **more):
    """One call across two made-up ways, in this thread: the supervisor's loop is turned whenever the worker has
    nothing to read. What the supervisor's end heard, what the worker's end answered, the hands it played, the ends."""
    down, up = Way(cut, change, late), Way(cut)  # to the worker, to the supervisor
    work, played = worked(hands, **more)
    end = SupervisorEnd(up.read, down.write, down.shut, run[0], chunk, "the order")
    heard, turns = [], [0]

    def turn():
        turns[0] += 1
        if spoil is not None:
            spoil(turns[0], down, up, end)
        event = end.poll(1)
        if event != ("idle",) and (not heard or heard[-1][0] not in ("done", "lost")):
            heard.append(event)
        if event[0] == "ask":
            end.answer(says(len([one for one in heard if one[0] == "ask"])))
        if event[0] in ("done", "lost") or turns[0] > 20_000:
            down.closed = True  # whatever happened: the supervisor's side is gone

    said = serve(down.read, up.write, run[1], work, idle=turn)
    up.closed = True  # the worker is done, however: its end is closed
    while (not heard or heard[-1][0] not in ("done", "lost")) and turns[0] < 40_000:
        turn()
    return heard, said, played, end, (down, up)


# ------------------------------------------------------------------------------------------------- one call, whole


@CUTS
def test_one_order_a_permit_a_hand_and_one_receipt(cut):
    heard, said, played, end, (down, up) = crossed(3, cut)
    assert heard == [("ask", "w")] * 3 + [("done", "returned", "the receipt")] and said is None and played == [1, 2, 3]
    assert (end.permits, end.broken) == (3, None)
    assert [decode(line)["kind"] for line in down.all.splitlines()] == ["order", "permit", "permit", "permit", "end"]
    assert [decode(line)["kind"] for line in up.all.splitlines()] == ["ask", "ask", "ask", "receipt", "ended"]
    assert decode(down.all.splitlines()[-1])["asked"] == decode(down.all.splitlines()[-1])["yes"] == 3
    assert all(decode(line)["run"] == "run-t" and decode(line)["chunk"] == 1 for line in (down.all + up.all).splitlines())
    assert [decode(line).get("seq") for line in down.all.splitlines()] == [None, 1, 2, 3, None]


@CUTS
@pytest.mark.parametrize("stop", [1, 2, 3])
def test_a_hand_refused_is_not_played_and_the_call_still_answers(cut, stop):
    heard, said, played, end, _ = crossed(3, cut, says=lambda number: number != stop)
    assert played == list(range(1, stop)) and said is None and end.permits == stop - 1
    assert heard == [("ask", "w")] * stop + [("done", "returned", "the receipt")]


@CUTS
def test_a_worker_that_fails_says_only_that(cut):
    heard, said, played, _end, (_, up) = crossed(3, cut, fails_at=2)
    assert heard == [("ask", "w")] * 2 + [("done", "raised", None)] and said == "work_failed" and played == [1, 2]
    assert decode(up.all.splitlines()[-1])["kind"] == "failed" and b"the work failed" not in up.all


@pytest.mark.parametrize("hands", [0, 1, 4])
def test_however_the_bytes_are_cut_what_crosses_and_what_is_done_are_the_same(hands):
    seen = []
    for cut in ("whole", "a byte at a time", "seven bytes", "all at once"):
        heard, said, played, end, (down, up) = crossed(hands, cut, says=lambda number: number != 4)
        seen.append((heard, said, played, end.permits, end.broken, down.all, up.all))
    assert all(one == seen[0] for one in seen)


@pytest.mark.parametrize("hands", [1, 3])
def test_everything_the_worker_wrote_arriving_at_once_is_the_same_call(hands):
    """Several messages at once - or all of them, and the close: the supervisor's end is given, before it does
    anything, every byte a worker wrote in a call that went well. It reads no further than the message it is
    waiting for: the same questions in the same order, the same permits, the same receipt."""
    heard, _, _, end, (down, up) = crossed(hands)
    again_up, sink = Way("all at once"), Way()
    again_up.write(up.all)
    again_up.closed = True
    fresh = SupervisorEnd(again_up.read, sink.write, sink.shut, "run-t", 1, "the order")
    events = []
    while not events or events[-1][0] != "done":
        events.append(fresh.poll(1))
        if events[-1][0] == "ask":
            assert fresh.poll(1) == ("idle",)  # nothing is read past a question that is open
            fresh.answer(True)
    assert [one for one in events if one != ("idle",)] == heard and sink.all == down.all and fresh.permits == end.permits


@pytest.mark.parametrize("hands", [1, 3])
def test_permits_that_are_there_before_they_are_asked_for_permit_nothing(hands):
    """... and not the other way round: every byte a supervisor wrote, there before the worker has asked anything,
    is permits no question asked for. No hand is played on them and nothing is asked."""
    _, _, _, _, (down, _) = crossed(hands)
    again_down, out = Way("all at once"), Way()
    again_down.write(down.all)
    work, replayed = worked(hands)
    assert serve(again_down.read, out.write, "run-t", work) == "unasked" and replayed == [] and out.all == b""


# ------------------------------------------------------------------------------------------ what is not as it should be


def cut_off(turn, down, up, end):
    """After the first question was answered: the second permit arrives as half a line, and then the end."""
    if turn == 2:
        end.poll(1)
        end.answer(True)
        down.held, down.closed = down.held[:len(down.held) // 2], True


def test_half_a_permit_and_then_the_end_is_no_permit():
    _heard, said, played, end, (_down, up) = crossed(3, spoil=cut_off)
    assert played == [1] and said == "cut_off"  # the second hand was asked for, half permitted, and not played
    assert [decode(line)["kind"] for line in up.all.splitlines()] == ["ask", "ask"]  # no question after, no receipt
    assert end.poll(1) == ("lost",) and end.broken in ("closed", "cut_off")


@pytest.mark.parametrize("cut", ["whole", "a byte at a time"])
@pytest.mark.parametrize("kept", [0, 1, 5, -1])
def test_half_a_message_from_the_worker_and_then_the_end_is_a_call_that_is_lost(cut, kept):
    _, _, _, _, (_down, up) = crossed(2)
    lines = up.all.splitlines(keepends=True)
    for whole in range(len(lines)):
        way, sink = Way(cut), Way()
        way.write(b"".join(lines[:whole]) + (lines[whole][:kept] if kept else b""))
        way.closed = True
        end = SupervisorEnd(way.read, sink.write, sink.shut, "run-t", 1, "the order")
        events = []
        while not events or events[-1][0] not in ("done", "lost"):
            events.append(end.poll(1))
            end.answer(True)
        assert events[-1] == ("lost",) and end.broken == ("cut_off" if kept else "closed")
        sent = [decode(one)["kind"] for one in sink.all.splitlines()]
        assert end.permits == min(whole, 2) == sent.count("permit")  # a permit for each whole question, and no more
        end.answer(True)
        assert end.poll(1) == ("lost",) and [decode(one)["kind"] for one in sink.all.splitlines()] == sent


def permit_twice(turn, down, up, end):
    if turn == 1:
        while end.poll(1) == ("idle",):
            pass
        end.answer(True)
        down.write(down.all.splitlines(keepends=True)[-1])  # the first permit, once more


@CUTS
def test_a_permit_sent_twice_permits_one_hand(cut):
    """P1 (review 8179943154): the second copy answers no question. It is there before the worker asks again, and
    that is the end of it: the second question is not sent - the supervisor's end was asked for, and gave, a second
    permit on it - and no hand is played. With one hand only: no receipt goes out over it, and the call is lost."""
    heard, said, played, end, (down, up) = crossed(3, cut, spoil=permit_twice)
    assert played == [1] and said == "unasked" and end.permits == 1 and heard[-1] == ("lost",)
    assert [decode(line)["kind"] for line in up.all.splitlines()] == ["ask"]
    assert [decode(line).get("seq") for line in down.all.splitlines()] == [None, 1, 1]
    heard, said, played, end, (down, up) = crossed(1, cut, spoil=permit_twice)
    assert played == [1] and said == "unasked" and end.permits == 1 and heard[-1] == ("lost",)
    assert [decode(line)["kind"] for line in up.all.splitlines()] == ["ask"]


@CUTS
def test_a_permit_come_twice_after_the_receipt_went_out_is_no_call_returned(cut):
    """... and when the copy comes later - the last hand played, the receipt on its way: the worker, waiting for the
    supervisor's count, reads a permit; it does not say `ended`, and the receipt is no call returned."""
    seen = []

    def late(turn, down, up, end):
        if b'"receipt"' in up.all and not seen:
            seen.append(turn)
            down.write(next(line for line in down.all.splitlines(keepends=True) if b'"permit"' in line))

    heard, said, played, end, (_, up) = crossed(2, cut, spoil=late)
    assert seen and played == [1, 2] and said == "out_of_turn" and end.permits == 2 and heard[-1] == ("lost",)
    assert [decode(line)["kind"] for line in up.all.splitlines()] == ["ask", "ask", "receipt"]


AFTER = {
    "failed": lambda: encode("run-t", 1, "failed"), "a second receipt": lambda: encode("run-t", 1, "receipt", text="another"),
    "the same receipt again": lambda: encode("run-t", 1, "receipt", text="the receipt"),
    "half a line": lambda: encode("run-t", 1, "failed")[:9], "a question": lambda: encode("run-t", 1, "ask", seq=2, word="w"),
    "ended, twice": lambda: encode("run-t", 1, "ended") * 2, "ended and failed": lambda: encode("run-t", 1, "ended") + encode("run-t", 1, "failed"),
    "ended and half a line": lambda: encode("run-t", 1, "ended") + b"{", "ended of another run": lambda: encode("run-x", 1, "ended"),
    "nothing": lambda: b"",
}


@CUTS
@pytest.mark.parametrize("after", sorted(AFTER))
@pytest.mark.parametrize("pause", [False, True], ids=["at once", "after a while of nothing"])
def test_a_receipt_is_a_call_returned_only_when_nothing_else_ends_it(cut, after, pause):
    """P1 (review 8179943154): a receipt and then `failed` - or a second receipt, or half a line and the close - was
    a call returned, on the first of them. Whatever comes after the receipt but the worker's one `ended` and its
    close is a call that is lost - come in one piece with the receipt, or after any number of polls that found
    nothing. And nothing having come yet is not the close: the end is idle, not lost, and not done."""
    way, sink = Way(cut), Way()
    way.write(encode("run-t", 1, "ask", seq=1, word="w") + encode("run-t", 1, "receipt", text="the receipt"))
    if not pause:
        way.write(AFTER[after]())
        way.closed = True
    end = SupervisorEnd(way.read, sink.write, sink.shut, "run-t", 1, "the order")
    events = []
    while not events or events[-1] == ("idle",):
        events.append(end.poll(1))
        if events[-1][0] == "ask":
            end.answer(True)
            events.append(("idle",))
        if pause and len(events) > 400 and not way.closed:
            assert not way.held and end.broken is None and events[-1] == ("idle",)  # nothing yet: neither done nor lost
            way.write(AFTER[after]())
            way.closed = True
    assert events[-1] == ("lost",) and end.poll(1) == ("lost",) and end.permits == 1
    assert [decode(line)["kind"] for line in sink.all.splitlines()] == ["order", "permit", "end"]


@CUTS
@pytest.mark.parametrize("pause", [False, True], ids=["at once", "after a while of nothing"])
def test_the_one_ending_is_the_receipt_the_worker_s_ended_and_its_close(cut, pause):
    way, sink = Way(cut), Way()
    way.write(encode("run-t", 1, "ask", seq=1, word="w") + encode("run-t", 1, "receipt", text="the receipt"))
    end = SupervisorEnd(way.read, sink.write, sink.shut, "run-t", 1, "the order")
    events, steps = [], [encode("run-t", 1, "ended"), None]
    if not pause:
        way.write(steps.pop(0))
        way.closed = steps.pop(0) is None
    while not events or events[-1] == ("idle",):
        events.append(end.poll(1))
        if events[-1][0] == "ask":
            end.answer(True)
            events.append(("idle",))
        if steps and len(events) % 300 == 0 and not way.held:
            assert events[-1] == ("idle",) and end.broken is None
            step = steps.pop(0)
            if step is None:
                way.closed = True
            else:
                way.write(step)
    assert events[-1] == ("done", "returned", "the receipt") and end.poll(1) == events[-1] and end.broken is None


@pytest.mark.parametrize("told, code", [((1, 0), "counts_differ"), ((2, 2), "counts_differ"), ((2, 1), "counts_differ"), ((1, 1), None)])
def test_the_worker_says_ended_only_to_the_count_of_what_it_was_given(told, code):
    """One question asked, one permit given. A supervisor's count that says otherwise - a permit this end never
    read, a question it never asked - is not answered `ended`: the receipt is then no call returned."""
    down, up = Way(), Way()
    down.write(encode("run-t", 1, "order", text="the order"))
    script = [encode("run-t", 1, "permit", seq=1, yes=True), encode("run-t", 1, "end", asked=told[0], yes=told[1])]
    work, played = worked(1)
    assert serve(down.read, up.write, "run-t", work, idle=lambda: down.write(script.pop(0)) if script else down.shut()) == code and played == [1]
    assert [decode(line)["kind"] for line in up.all.splitlines()] == ["ask", "receipt"] + ["ended"] * (code is None)


@CUTS
@pytest.mark.parametrize("what", ["run", "chunk"])
def test_a_permit_of_another_run_or_chunk_permits_nothing(cut, what):
    def other(turn, down, up, end):
        if turn == 1:
            end.poll(1)
            end._open = False
            down.write(encode("run-x" if what == "run" else "run-t", 1 if what == "run" else 2, "permit", seq=1, yes=True))

    _heard, said, played, _end, (_, up) = crossed(3, cut, spoil=other)
    assert played == [] and said == f"another_{what}" and [decode(line)["kind"] for line in up.all.splitlines()] == ["ask"]


@CUTS
def test_an_order_of_another_run_is_not_done(cut):
    heard, said, played, end, (_, up) = crossed(3, cut, run=("run-x", "run-t"))
    assert (said, played, up.all) == ("another_run", [], b"") and heard == [("lost",)] and end.permits == 0


@CUTS
@pytest.mark.parametrize("line, code", [
    (lambda: encode("run-x", 1, "ask", seq=1, word="w"), "another_run"), (lambda: encode("run-t", 2, "ask", seq=1, word="w"), "another_chunk"),
    (lambda: encode("run-t", 1, "ask", seq=2, word="w"), "out_of_turn"), (lambda: encode("run-t", 1, "permit", seq=1, yes=True), "out_of_turn"),
    (lambda: encode("run-t", 1, "order", text="x"), "out_of_turn"), (lambda: b"{}\n", "bad_message"), (lambda: b"\xff\n", "bad_message"),
    (lambda: encode("run-t", 1, "ask", seq=1, word="w").replace(b",", b", ", 1), "bad_message"),
    (lambda: b'{"chunk":1,"kind":"ask","run":"run-t","seq":1,"seq":1,"v":1,"word":"w"}\n', "bad_message"),
    (lambda: b'{"chunk":1,"kind":"ask","run":"run-t","seq":1.0,"v":1,"word":"w"}\n', "bad_message"),
    (lambda: b'{"chunk":1,"kind":"ask","run":"run-t","seq":true,"v":1,"word":"w"}\n', "bad_message"),
    (lambda: b'{"chunk":1,"kind":"receipt","run":"run-t","text":"r","v":1,"yes":true}\n', "bad_message"),
    (lambda: b'{"chunk":1,"kind":"receipt","run":"run-t","text":"r","v":2}\n', "bad_message"),
], ids=["another run", "another chunk", "the second question first", "a permit", "an order", "empty", "not text", "spaced",
        "a name twice", "a fraction", "a truth for a number", "a name too many", "another version"])
def test_a_message_that_is_not_the_next_of_this_call_loses_it(cut, line, code):
    way, sink = Way(cut), Way()
    way.write(line() + encode("run-t", 1, "ask", seq=1, word="w") + encode("run-t", 1, "receipt", text="r"))
    end = SupervisorEnd(way.read, sink.write, sink.shut, "run-t", 1, "the order")
    events = []
    while not events or events[-1] == ("idle",):
        events.append(end.poll(1))
    end.answer(True)
    assert events[-1] == ("lost",) and end.broken == code and end.permits == 0 and len(sink.all.splitlines()) == 1
    assert end.poll(1) == ("lost",)  # and what came after it is not read as if nothing had happened


@CUTS
@pytest.mark.parametrize("early", ["a receipt while a question is open", "a second question while one is open"])
def test_what_comes_while_a_question_is_open_is_not_read_until_it_is_answered(cut, early):
    way, sink = Way(cut), Way()
    more = encode("run-t", 1, "receipt", text="r") if early.startswith("a receipt") else encode("run-t", 1, "ask", seq=2, word="w")
    way.write(encode("run-t", 1, "ask", seq=1, word="w") + more)
    end = SupervisorEnd(way.read, sink.write, sink.shut, "run-t", 1, "the order")
    events = []
    while not events or events[-1] == ("idle",):
        events.append(end.poll(1))
    assert events[-1] == ("ask", "w") and [end.poll(1) for _ in range(40)] == [("idle",)] * 40 and end.permits == 0
    end.answer(False)
    end.answer(True)  # one question, one answer: the second is not written
    assert [decode(line)["kind"] for line in sink.all.splitlines()] == ["order", "permit"] and end.permits == 0


def test_no_receipt_is_a_call_that_is_lost():
    way, sink = Way(), Way()
    way.write(encode("run-t", 1, "ask", seq=1, word="w"))
    way.closed = True
    end = SupervisorEnd(way.read, sink.write, sink.shut, "run-t", 1, "the order")
    assert end.poll(1) == ("ask", "w")
    end.answer(True)
    assert end.poll(1) == ("lost",) and end.broken == "closed" and end.permits == 1


def test_a_message_longer_than_the_limit_is_none(monkeypatch):
    way, sink = Way("a byte at a time"), Way()
    way.write(b"x" * 100)
    end = SupervisorEnd(way.read, sink.write, sink.shut, "run-t", 1, "the order", limit=64)
    events = []
    while not events or events[-1] == ("idle",):
        events.append(end.poll(1))
    assert events[-1] == ("lost",) and end.broken == "too_long" and len(way.held) >= 30  # not read to its end
    monkeypatch.setattr(wire, "LIMIT", 64)
    with pytest.raises(ValueError):
        encode("run-t", 1, "receipt", text="r" * 64)


def test_a_write_that_fails_breaks_the_end():
    def no(data):
        raise OSError("closed")

    end = SupervisorEnd(Way().read, no, lambda: None, "run-t", 1, "the order")
    assert end.broken == "bad_write" and end.poll(1) == ("lost",)
    down = Way()
    down.write(encode("run-t", 1, "order", text="the order"))
    work, played = worked(2)
    assert serve(down.read, no, "run-t", work) == "bad_write" and played == []


def test_every_message_is_one_line_written_one_way():
    for line in (encode("run-t", 1, "order", text="a\nb\u00e9"), encode("r", 9, "ask", seq=3, word=None),
                 encode("r", 9, "permit", seq=3, yes=False), encode("r", 9, "failed")):
        assert line.count(b"\n") == 1 and line.endswith(b"\n") and line.isascii()
        message = decode(line[:-1])
        more = {key: value for key, value in message.items() if key not in ("v", "run", "chunk", "kind")}
        assert encode(message["run"], message["chunk"], message["kind"], **more) == line
    for bad in ({"run_id": "", "chunk": 1, "kind": "failed"}, {"run_id": "r", "chunk": 0, "kind": "failed"}, {"run_id": "r", "chunk": True, "kind": "failed"},
                {"run_id": "r", "chunk": 1, "kind": "other"}, {"run_id": "r", "chunk": 1, "kind": "ask", "seq": 0, "word": "w"},
                {"run_id": "r", "chunk": 1, "kind": "permit", "seq": 1, "yes": 1}, {"run_id": "r", "chunk": 1, "kind": "receipt", "text": b"r"},
                {"run_id": "r", "chunk": 1, "kind": "receipt", "text": "r", "more": 1}, {"run_id": "r", "chunk": 1, "kind": "order"}):
        with pytest.raises(ValueError):
            encode(**bad)
    with pytest.raises(WireFault):
        decode(b"[]")
    assert type(wire.MISSING) is tuple and len(wire.MISSING) >= 5


# ----------------------------------------------------------- the real task of a worker, across the made-up ways


SPOILED = []  # changes to what the next worker made writes, set by a host that spoils it


class Wired:
    """The channel of one worker whose every word crosses as bytes: `work`, run from the order it reads, in a thread."""

    def __init__(self, host, path, text, run_id, chunk, piece):
        self.host, self.path, self.answers, changes = host, path, [], list(SPOILED)
        down, up = queue.Queue(), queue.Queue()

        def writer(way):
            def write(data):
                for start in range(0, len(data), piece or len(data)):
                    way.put(data[start:start + (piece or len(data))])
            return write

        def reader(way, wait):
            # "none just now" is said at once, as a real end must say it: the worker looks before every question
            def read():
                try:
                    return way.get(timeout=wait)
                except queue.Empty:
                    return b""
            return read

        self.end = SupervisorEnd(reader(up, 0.002), writer(down), lambda: down.put(None), run_id, chunk, text)

        def spoiled(write):
            def through(data):
                for change in changes:
                    data = change(data)
                write(data)
            return through

        def run():
            failed = serve(reader(down, 0.002), spoiled(writer(up)), run_id, real_work)
            if failed is not None:
                host.failures.append(failed)
            up.put(None)

        threading.Thread(target=run, daemon=True).start()

    def poll(self, timeout_us):
        event = self.end.poll(timeout_us)
        if event[0] in ("done", "lost"):
            self.host.members[self.path] = 0
            if event[:2] == ("done", "returned"):
                self.host.receipts.append(event[2])
        return event

    def answer(self, yes):
        self.answers.append(yes)
        if yes is True:
            self.host.used[self.path] += self.host.cost
            self.host.now += self.host.cost
        self.end.answer(yes)


class Wiring(Working):
    def __init__(self, piece=0, **more):
        super().__init__(**more)
        self.piece, self.chunks = piece, {}

    def start(self, path, step, args):
        self.calls.append(("start", path))
        assert step == WORK and type(args) is tuple and len(args) == 1 and type(args[0]) is str
        run_id = next(name for name in ("run-t", "run-e") if f"/{name}-" in path)
        self.chunks[run_id] = self.chunks.get(run_id, 0) + 1
        self.members[path] = 1
        self.orders.append(args[0])
        self.channels.append(Wired(self, path, args[0], run_id, self.chunks[run_id], self.piece))
        return self.channels[-1]


@pytest.mark.parametrize("piece", [0, 4096, 5], ids=["whole", "4096 bytes", "five bytes"])
def test_the_trial_whose_every_word_crosses_as_bytes_is_the_trial_through_the_queue(tmp_path, piece):
    """The first trial on a made-up host (#61), once with the host's queue between worker and supervisor and once
    with every order, question, permit and receipt crossing as bytes, cut as said: the same permits, the same
    receipts to the letter, the same update and report."""
    (tmp_path / "queue").mkdir()
    (tmp_path / "wire").mkdir()
    plain = handed(tmp_path / "queue")
    wanted, trials = plain.run(chunk=(4, 30))
    wired = handed(tmp_path / "wire", host=Wiring(piece))
    found, again = wired.run(chunk=(4, 30))
    assert wanted.valid is True and found.valid is True and wired.host.failures == []
    assert (found.update_text, found.report) == (wanted.update_text, wanted.report)
    assert [row[5] for row in again] == [row[5] for row in trials] == [4, 180]
    assert wired.host.receipts == plain.host.receipts and len(wired.host.orders) == len(plain.host.orders)
    assert [channel.answers for channel in wired.host.channels] == [channel.answers for channel in plain.host.channels]
    assert sum(channel.end.permits for channel in wired.host.channels) == 184
    assert all(channel.end.broken is None for channel in wired.host.channels)


def twice_the_first_permit(data, state):
    if b'"kind":"permit"' in data and not state:
        state.append(1)
        return data + data
    return data


def failed_after_the_first_receipt(data, state):
    if b'"kind":"receipt"' in data and not state:
        state.append(1)
        return data + encode("run-t", 1, "failed")
    return data


class Spoiling(Wiring):
    """The first training chunk's bytes changed on their way: `down(data, state)` or `up(data, state)`."""

    def __init__(self, down=None, up=None, **more):
        super().__init__(**more)
        self.spoil, self.state = (down, up), []

    def start(self, path, step, args):
        first = not self.channels
        if first and self.spoil[1] is not None:
            SPOILED.append(lambda data: self.spoil[1](data, self.state))
        try:
            channel = super().start(path, step, args)
        finally:
            del SPOILED[:]
        if first and self.spoil[0] is not None:
            inner = channel.end._write
            channel.end._write = lambda data: inner(self.spoil[0](data, self.state))
        return channel


@pytest.mark.parametrize("piece", [0, 5], ids=["whole", "five bytes"])
@pytest.mark.parametrize("chunk", [1, 2])
@pytest.mark.parametrize("how", ["the first permit twice", "failed after the first receipt"])
def test_a_first_chunk_whose_bytes_end_two_ways_or_permit_twice_ends_the_trial_there(tmp_path, piece, chunk, how):
    """P1 (review 8179943154), through the whole chain: the first training chunk's first permit arriving twice, or
    its receipt with a `failed` after it in the same piece. The trial went on to 4 + 180 permits and a report. It
    ends there: no report, no chunk after it, no evaluation; what was permitted and used stays booked - one hand
    and its 10 ms where the chunk is one hand - and nothing is played again."""
    spoil = {"down": twice_the_first_permit} if how.startswith("the first permit") else {"up": failed_after_the_first_receipt}
    made = handed(tmp_path, host=Spoiling(piece=piece, **spoil))
    found, trials = made.run(chunk=(chunk, 30))
    assert (found.valid, found.report) == (False, None) and made.host.state == [1]
    assert len(made.host.channels) == 1 and made.host.receipts == []  # no chunk after the first, and it returned nothing
    permits = made.host.channels[0].answers.count(True)
    assert permits == made.host.channels[0].end.permits == (1 if how.startswith("the first permit") else chunk)
    assert [(row[0], row[5], row[6]) for row in trials] == [("cash:a", permits, 10 * permits)]


# ----------------------------------------------------------- the supervisor's last word, and its close (review 8180905858)


def after_the_end(extra):
    def change(data):
        return data + extra(data) if b'"kind":"end"' in data else data
    return change


EXTRA = {
    "the permit again": lambda data: encode("run-t", 1, "permit", seq=1, yes=True),
    "half a line": lambda data: b"{", "the end again": lambda data: data,
    "a permit of another chunk": lambda data: encode("run-t", 2, "permit", seq=1, yes=True),
}


@CUTS
@pytest.mark.parametrize("extra", sorted(EXTRA))
@pytest.mark.parametrize("pause", [False, True], ids=["in one piece", "after a while of nothing"])
def test_anything_after_the_supervisor_s_count_is_no_ending(cut, extra, pause):
    """P1 (review 8180905858): the worker said `ended` to the count as soon as it had read it, whatever had come with
    it - the first permit again, half a line, the count again, another chunk's permit: sixteen calls returned. It
    reads on to the close first, and anything between is a call that is lost - in one piece with the count, or
    after any number of looks that found nothing. One hand permitted, one played, none after."""
    # the count again, a while after the count: the bytes the supervisor's end wrote for it (review 8181621703)
    again = encode("run-t", 1, "end", asked=1, yes=1)
    more = {"late": again if extra == "the end again" else EXTRA[extra](b"")} if pause else {"change": after_the_end(EXTRA[extra])}
    heard, said, played, end, (down, up) = crossed(1, cut, **more)
    assert played == [1] and end.permits == 1 and heard[-1] == ("lost",) and said in ("out_of_turn", "cut_off", "another_chunk")
    assert [decode(line)["kind"] for line in up.all.splitlines()] == ["ask", "receipt"]  # no `ended`
    assert down.all.count(b'"kind":"permit"') in (1, 2) and down.empty == (61 if "late" in more else 0)


@CUTS
def test_a_while_of_nothing_after_the_count_is_not_the_close_and_then_the_close_is(cut):
    """... and with nothing after the count but a while in which nothing comes, and then the close: the worker waits
    through it, says `ended`, and the call is returned."""
    heard, said, played, end, (down, up) = crossed(2, cut, late=b"")
    assert heard[-1] == ("done", "returned", "the receipt") and said is None and played == [1, 2] and down.empty == 61
    assert [decode(line)["kind"] for line in up.all.splitlines()] == ["ask", "ask", "receipt", "ended"] and end.broken is None


@CUTS
def test_a_permit_that_comes_again_after_the_next_question_went_out_plays_no_hand(cut):
    """The other timing (review 8180905858): the copy of the first permit comes after the second question has gone
    out. The supervisor has answered that question by then - two permits given, and booked as given - but the
    worker reads the copy, a permit for a question that is not open: the second hand is not played, nothing more
    is asked, and the call is lost."""
    seen = []

    def late(turn, down, up, end):
        if up.all.count(b'"kind":"ask"') == 2 and not seen:
            seen.append(turn)
            down.held = next(line for line in down.all.splitlines(keepends=True) if b'"permit"' in line) + down.held

    heard, said, played, end, (_, up) = crossed(3, cut, spoil=late)
    assert seen and played == [1] and said == "out_of_turn" and end.permits == 2 and heard[-1] == ("lost",)
    assert [decode(line)["kind"] for line in up.all.splitlines()] == ["ask", "ask"]


def around_the_end(order):
    """The first training chunk's last piece down - the supervisor's count E - with the first permit P put before
    it, after it, or one byte after it."""
    def change(data, state):
        if b'"kind":"permit"' in data and "P" not in state:
            state.append("P")
            state.append(data)
        if b'"kind":"end"' in data and 1 not in state:
            state.append(1)
            return {"P + E": state[1] + data, "E + P": data + state[1], "E + a byte": data + b"{"}[order]
        return data
    return change


@pytest.mark.parametrize("piece", [0, 5], ids=["whole", "five bytes"])
@pytest.mark.parametrize("order", ["P + E", "E + P", "E + a byte"])
def test_a_first_chunk_with_anything_around_the_supervisor_s_count_ends_the_trial_there(tmp_path, piece, order):
    """P1 (review 8180905858), through the whole chain, chunks of one hand: with the first permit before the count
    the trial ended there; with it - or one byte - after the count it went on to 4 + 180 permits and a report. All
    three end there: one permit, its 10 ms, no chunk after it, no evaluation, no report."""
    made = handed(tmp_path, host=Spoiling(piece=piece, down=around_the_end(order)))
    found, trials = made.run(chunk=(1, 30))
    assert (found.valid, found.report) == (False, None) and 1 in made.host.state
    assert len(made.host.channels) == 1 and made.host.receipts == []
    assert made.host.channels[0].answers == [True] and made.host.channels[0].end.permits == 1
    assert [(row[0], row[5], row[6]) for row in trials] == [("cash:a", 1, 10)]


# ------------------------------------------- CASH-07A: neither call waits (plan 8181621703, item 1)


class Slow:
    """Two made-up ends that never wait, and a clock in microseconds. A read hands over one byte - whatever is there -
    and costs one microsecond; a write takes what its script says (a number of bytes, 0 for none just now, an
    exception to raise; all of it when the script is out) and costs one microsecond."""

    def __init__(self, takes=()):
        self.now, self.coming, self.closed, self.reads = 0, b"", False, 0
        self.takes, self.out, self.offered, self.shuts = list(takes), b"", [], 0

    def read(self):
        self.now += 1
        self.reads += 1
        if not self.coming:
            return None if self.closed else b""
        one, self.coming = self.coming[:1], self.coming[1:]
        return one

    def write(self, data):
        self.now += 1
        self.offered.append(bytes(data))
        take = self.takes.pop(0) if self.takes else len(data)
        if isinstance(take, Exception):
            raise take
        self.out += data[:take]
        return min(take, len(data))

    def shut(self):
        self.shuts += 1

    def end(self, **more):
        return SupervisorEnd(self.read, self.write, self.shut, "run-t", 1, "the order", clock=lambda: self.now, **more)


@pytest.mark.parametrize("word, length", [("w", 64), ("w" * 128, 191)])
def test_a_poll_reads_no_longer_than_it_was_given_and_the_question_is_handed_on_once(word, length):
    """Plan 8181621703: a question coming a byte at a time. One `poll(7)` read 64 times - 191 for a longer word. It
    reads while the clock says less than seven microseconds have gone by: seven times; says idle; and goes on where
    it was at the next. The question is handed on once, when its line is whole; every byte is read once and looked
    at once."""
    slow = Slow()
    end = slow.end()
    line = encode("run-t", 1, "ask", seq=1, word=word)
    assert len(line) == length
    slow.coming = line
    events, per = [], []
    while not events or events[-1] == ("idle",):
        before = slow.reads
        events.append(end.poll(7))
        per.append(slow.reads - before)
    assert max(per) <= 7 and per[:-1] == [7] * (len(per) - 1) and sum(per) == length == end._lines.looked
    assert events == [("idle",)] * (len(per) - 1) + [("ask", word)]
    assert [end.poll(7) for _ in range(5)] == [("idle",)] * 5 and end.permits == 0  # open: not handed on again


def test_bytes_that_keep_coming_and_are_no_line_never_hold_a_poll():
    slow = Slow()
    end = slow.end(limit=200)
    slow.coming = b"x" * 1000
    events, per = [], []
    while not events or events[-1] == ("idle",):
        before = slow.reads
        events.append(end.poll(7))
        per.append(slow.reads - before)
    assert max(per) <= 7 and events[-1] == ("lost",) and end.broken == "too_long" and slow.reads == 200 == end._lines.looked


@pytest.mark.parametrize("budget", [1, 7, 1000])
def test_a_poll_with_nothing_to_read_ends_when_its_time_is_up(budget):
    slow = Slow()
    end = slow.end()
    for _ in range(3):
        began = slow.now
        assert end.poll(budget) == ("idle",) and slow.now - began <= budget


@pytest.mark.parametrize("takes", [[3] * 40, [0, 0, 5, 0, 1] * 20, [1] * 200, [0] * 30 + [1000]], ids=["three bytes", "now and then", "a byte", "after a while"])
def test_a_permit_that_goes_out_in_pieces_is_one_permit(takes):
    """Plan 8181621703: a write that takes some of a permit, or none just now. The permit is counted when it is given,
    once; what was taken is not offered again; and the next question - there already - is not handed on while any
    of the permit is still to go out. No poll writes longer than it was given."""
    slow = Slow()
    end = slow.end()
    slow.coming = encode("run-t", 1, "ask", seq=1, word="w") + encode("run-t", 1, "ask", seq=2, word="w")
    while end.poll(1000) == ("idle",):
        pass
    order = slow.out
    slow.takes = list(takes)
    end.answer(True)
    permit = encode("run-t", 1, "permit", seq=1, yes=True)
    assert end.permits == 1 and len(slow.offered) == 2  # the order, and one try at the permit: `answer` does not wait
    events = []
    while not events or events[-1] == ("idle",):
        began, wrote = slow.now, len(slow.offered)
        events.append(end.poll(4))
        assert slow.now - began <= 5 and len(slow.offered) - wrote <= 4
        assert events[-1] == ("idle",) or slow.out == order + permit  # no question before the permit is out, whole
    assert events[-1] == ("ask", "w") and end.permits == 1 and slow.out == order + permit
    assert b"".join(one[:take] for one, take in zip(slow.offered[1:], takes, strict=False)) == permit[:sum(takes[:len(slow.offered) - 1])]
    assert all(permit.endswith(one) for one in slow.offered[1:])  # each try offers what is left, never from the start again


def test_an_end_that_takes_nothing_is_idle_for_as_long_as_it_is_asked_and_gives_no_second_permit():
    slow = Slow()
    end = slow.end()
    slow.coming = encode("run-t", 1, "ask", seq=1, word="w") + encode("run-t", 1, "ask", seq=2, word="w")
    while end.poll(1000) == ("idle",):
        pass
    slow.takes = [0] * 10_000
    end.answer(True)
    for _ in range(500):
        began = slow.now
        assert end.poll(7) == ("idle",) and slow.now - began <= 8
    end.answer(True)  # no question is open: nothing
    assert end.permits == 1 and slow.out.count(b'"permit"') == 0 and end.broken is None


@pytest.mark.parametrize("fails", [OSError("gone"), BrokenPipeError(), ValueError("x")], ids=lambda one: type(one).__name__)
@pytest.mark.parametrize("after", [0, 2])
def test_a_write_that_fails_part_way_loses_the_call_and_the_permit_stays_given(fails, after):
    slow = Slow()
    end = slow.end()
    slow.coming = encode("run-t", 1, "ask", seq=1, word="w") + encode("run-t", 1, "ask", seq=2, word="w")
    while end.poll(1000) == ("idle",):
        pass
    slow.takes = [3] * after + [fails]
    end.answer(True)
    events = [end.poll(7) for _ in range(5)]
    assert events[-1] == ("lost",) and end.broken == "bad_write" and end.permits == 1
    written = len(slow.offered)
    end.answer(True)
    assert [end.poll(7) for _ in range(3)] == [("lost",)] * 3 and len(slow.offered) == written  # and nothing more is written


@pytest.mark.parametrize("took", [-1, 10_000, True, "3", 2.0])
def test_a_write_that_says_it_took_what_it_cannot_have_is_a_write_that_failed(took):
    wrote = []

    def write(data):
        wrote.append(data)
        return took

    end = SupervisorEnd(lambda: b"", write, lambda: None, "run-t", 1, "the order")
    assert end.broken == "bad_write" and end.poll(7) == ("lost",) and len(wrote) == 1


@pytest.mark.parametrize("clock", [lambda: None, lambda: 1.5, lambda: True, lambda: 1 / 0], ids=["none", "a fraction", "a truth", "raises"])
def test_a_clock_that_tells_no_time_loses_the_call(clock):
    slow = Slow()
    end = SupervisorEnd(slow.read, slow.write, slow.shut, "run-t", 1, "the order", clock=clock)
    slow.coming = encode("run-t", 1, "ask", seq=1, word="w")
    assert end.poll(7) == ("lost",) and end.broken == "bad_clock" and slow.reads == 0


def test_a_clock_that_goes_back_loses_the_call():
    slow = Slow()
    times = iter([100, 50, 100, 100])
    end = SupervisorEnd(slow.read, slow.write, slow.shut, "run-t", 1, "the order", clock=lambda: next(times))
    slow.coming = encode("run-t", 1, "ask", seq=1, word="w")
    assert end.poll(7) == ("lost",) and end.broken == "bad_clock" and slow.reads == 0


def test_an_order_that_goes_out_in_pieces_is_one_order_and_the_call_goes_on():
    slow = Slow(takes=[0, 4, 0, 0, 9, 1])
    end = slow.end()
    assert len(slow.offered) == 1 and slow.out == b""  # making the end does not wait either
    line = encode("run-t", 1, "order", text="the order")
    slow.coming = encode("run-t", 1, "ask", seq=1, word="w")
    events = []
    while not events or events[-1] == ("idle",):
        events.append(end.poll(3))
        assert events[-1] == ("idle",) or slow.out == line  # nothing is read for before the order is out
    assert events[-1] == ("ask", "w") and slow.out == line


@pytest.mark.parametrize("takes", [[], [5] * 30, [0] * 9 + [1] * 100])
@pytest.mark.parametrize("ending", ["as it should be", "half closed and then nothing", "the worker closed on half a line"])
def test_the_count_goes_out_whole_before_this_end_shuts_and_the_call_ends_as_before(takes, ending):
    slow = Slow()
    end = slow.end()
    slow.coming = encode("run-t", 1, "ask", seq=1, word="w")
    while end.poll(1000) == ("idle",):
        pass
    end.answer(True)
    while end._out:
        end.poll(1000)
    slow.coming, slow.takes = encode("run-t", 1, "receipt", text="the receipt"), list(takes)
    count, events = encode("run-t", 1, "end", asked=1, yes=1), []
    for _ in range(400):
        events.append(end.poll(5))
        assert slow.shuts == (1 if slow.out.endswith(count) else 0)  # shut when the count is out, whole - and once
    assert slow.out.endswith(count) and set(events) == {("idle",)} and end.broken is None  # nothing yet is not the close
    if ending == "as it should be":
        slow.coming, slow.closed = encode("run-t", 1, "ended"), True
        wanted = ("done", "returned", "the receipt")
    elif ending == "half closed and then nothing":
        slow.closed, wanted = True, ("lost",)
    else:
        slow.coming, slow.closed, wanted = encode("run-t", 1, "ended")[:-1], True, ("lost",)
    while events[-1] == ("idle",):
        events.append(end.poll(5))
    assert events[-1] == wanted and end.poll(5) == wanted and slow.shuts == 1 and end.permits == 1


def test_the_supervisor_s_loop_gets_its_limits_back_from_a_worker_that_never_finishes_a_line():
    """Through the supervisor's own loop (`group_supervisor`), on the made-up host: a worker whose bytes keep coming
    and are never a line. Every poll comes back in the time it was given, the loop reads its limits in between, and
    the call is stopped at its wall-clock limit - 5000 microseconds - with the group killed."""
    from training.group_supervisor import GroupSupervisor

    from .test_cgroup_system import Host, system

    class Stuck(Host):
        def start(self, path, step, args):
            self.calls.append(("start", path))
            self.members[path] = 1
            host = self

            def read():
                host.now += 1
                return b"x"

            self.channels.append(SupervisorEnd(read, lambda data: None, lambda: None, "run-1", 1, "the order", clock=lambda: host.now))
            return self.channels[-1]

    host = Stuck()
    watcher = GroupSupervisor(system(host), "t", "v", "run-1", tick_us=100)
    began = host.now
    found = watcher.call(None, (1, lambda: True), 10**9, 5000)
    assert found.ended == "stopped" and 5000 <= host.now - began <= 5100
    assert host.channels[0].permits == 0 and host.channels[0]._lines.reads == host.now - began
    assert ("write", ROOT_OF + "/run-1-1/cgroup.kill", "1") in host.calls


def test_a_worker_s_message_goes_out_whole_through_an_end_that_takes_a_little_at_a_time():
    """The worker's end may wait - it is the one that is supervised: a question and a receipt through a write that
    takes three bytes, or none, a call. Each crosses whole, once."""
    down, up, waits = Way(), Way(), []
    takes = [0, 3, 3, 0, 0, 1] * 200

    def write(data):
        take = min(takes.pop(0), len(data))
        up.write(data[:take])
        return take

    def idle():
        waits.append(1)
        if b'"ask"' in up.all and up.all.endswith(b"\n") and b'"permit"' not in down.all:
            down.write(encode("run-t", 1, "permit", seq=1, yes=True))
        elif b'"receipt"' in up.all and up.all.endswith(b"\n") and b'"end"' not in down.all:
            down.write(encode("run-t", 1, "end", asked=1, yes=1))
            down.shut()

    down.write(encode("run-t", 1, "order", text="the order"))
    work, played = worked(1)
    assert serve(down.read, write, "run-t", work, idle=idle) is None and played == [1] and waits
    assert up.all == encode("run-t", 1, "ask", seq=1, word="w") + encode("run-t", 1, "receipt", text="the receipt") + encode("run-t", 1, "ended")


# ------------------------------------ one clock for the end's whole life, and a bound that no clock undoes (8182162803)


class Scripted:
    """An end whose clock says what a script says: `steps[n]` is added at the n-th read or write (1 where the script
    is out). A read hands over `first` bytes the first time and one after that; a write takes all it is offered."""

    def __init__(self, steps=(), first=1, start=100, takes=None):
        self.now, self.steps, self.first, self.coming, self.closed = start, list(steps), first, b"", False
        self.reads, self.out, self.writes, self.takes, self.seen = 0, b"", 0, takes, []

    def step(self):
        self.seen.append(self.now)
        self.now += self.steps.pop(0) if self.steps else 1

    def read(self):
        self.step()
        self.reads += 1
        if not self.coming:
            return None if self.closed else b""
        size = self.first if self.reads == 1 else 1
        out, self.coming = self.coming[:size], self.coming[size:]
        return out

    def write(self, data):
        self.step()
        self.writes += 1
        take = len(data) if self.takes is None else min(self.takes, len(data))
        self.out += data[:take]
        return take

    def end(self, **more):
        return SupervisorEnd(self.read, self.write, lambda: None, "run-1", 1, "the order", clock=lambda: self.now, **more)


def through_the_loop(steps):
    """Review 8182162803's case: the made-up host and `GroupSupervisor` on one clock that starts at 100; the tick and
    the wall-clock left both 7 microseconds, processor time enough. A 64-byte question, 57 bytes at the first read
    and a byte at each after it; then, were it ever permitted, a receipt and a clean end."""
    from training.group_supervisor import GroupSupervisor

    from .test_cgroup_system import Host, system

    wire = Scripted(steps, first=57, start=0)

    class Hosted(Host):
        def start(self, path, step, args):
            self.calls.append(("start", path))
            self.members[path] = 1
            host, wire.now = self, self.now

            class Clocked:
                def __init__(self):
                    self.end = SupervisorEnd(wire.read, lambda data: None, lambda: None, "run-1", 1, "the order", clock=lambda: wire.now)

                def poll(self, timeout_us):
                    event = self.end.poll(timeout_us)
                    host.now = max(host.now, wire.now)  # the supervisor's own clock is another, and does not go back
                    return event

                def answer(self, yes):
                    self.end.answer(yes)
                    if self.end.permits:
                        wire.coming += encode("run-1", 1, "receipt", text="the receipt") + encode("run-1", 1, "ended")
                        wire.closed, wire.steps = True, [0] * 1000  # the end of it takes no time

            self.channels.append(Clocked())
            return self.channels[-1]

    host = Hosted()
    host.now = 100
    host.clock_us = lambda: max(host.now, wire.now)
    wire.coming = encode("run-1", 1, "ask", seq=1, word="w")
    assert len(wire.coming) == 64
    watcher = GroupSupervisor(system(host), "t", "v", "run-1", tick_us=7)
    found = watcher.call(None, (1, lambda: True), 10**9, 7)
    return found, host, wire


def test_the_question_that_takes_eight_reads_is_not_answered_in_seven_microseconds():
    found, host, wire = through_the_loop([])
    assert found.ended == "stopped" and wire.reads == 7 and host.channels[0].end.permits == 0
    assert ("write", ROOT_OF + "/run-1-1/cgroup.kill", "1") in host.calls


@pytest.mark.parametrize("steps, seen", [([1, -1], [100, 101, 100]), ([1, 1, -2], [100, 101, 102, 100]), ([1, 1, 1, -1], [100, 101, 102, 103, 102]),
                                         ([3, -4], [100, 103, 99])],
                         ids=["back to where it began", "back to the start after two", "back and still past the start", "back before the start"])
def test_a_clock_that_goes_back_in_the_middle_of_a_question_gives_no_permit(steps, seen):
    """P1 (review 8182162803): the readings were held against the poll's first one only. 100, 101, 100, 101 ... 105
    read the question whole in eight reads, permitted it and gave back a call returned in six microseconds. A
    reading less than the one before it loses the call there: no question, no permit, nothing returned."""
    found, host, wire = through_the_loop(steps)
    end = host.channels[0].end
    assert wire.seen == seen[:-1] and wire.now == seen[-1]  # no read after the reading that went back
    assert end.broken == "bad_clock" and end.permits == 0 and found.ended != "returned" and found.value is None
    assert end.poll(7) == ("lost",) and wire.reads == len(seen) - 1


def test_a_clock_that_goes_back_between_two_polls_or_between_a_read_and_a_write_loses_the_call():
    wire = Scripted(takes=1)
    end = wire.end()
    assert end.poll(4) == ("idle",) and wire.writes == 5 and wire.now == 105  # the order going out a byte at a time: 1 + 4
    wire.now = 103  # past where the first poll began, and less than its last reading
    assert end.poll(4) == ("lost",) and end.broken == "bad_clock" and wire.writes == 5
    wire = Scripted([1] * 10_000, first=64)  # the order out, a question in - and the clock goes back before the permit's write
    end = wire.end()
    wire.coming = encode("run-1", 1, "ask", seq=1, word="w")
    events = [end.poll(1000) for _ in range(4)]
    assert ("ask", "w") in events and end.broken is None
    wire.now -= 1
    end.answer(True)
    assert end.broken == "bad_clock" and end.permits == 0 and b'"permit"' not in wire.out and end.poll(7) == ("lost",)


def test_a_clock_that_goes_back_as_a_call_s_end_is_read_gives_back_no_call_returned():
    wire = Scripted([0] * 10_000)
    end = wire.end(tries=1)
    wire.coming = encode("run-1", 1, "receipt", text="the receipt") + encode("run-1", 1, "ended")
    wire.closed = True
    events = []
    while not events or events[-1] == ("idle",):
        if len(wire.coming) == 1:
            wire.steps = [-1]  # at the last byte before the close is read
        events.append(end.poll(7))
    assert events[-1] == ("lost",) and end.broken == "bad_clock" and end.poll(7) == ("lost",)


def test_a_clock_that_stands_still_hands_control_back_all_the_same():
    """Review 8182162803: readings of 100 for ever. One poll(7) read a 256-byte limit's worth of bytes; an order
    taken a byte a write went out whole in one. A poll makes no more than `TRIES` reads and writes together."""
    wire = Scripted([0] * 10_000)
    end = wire.end(limit=256)
    wire.coming = b"x" * 1000
    events, per = [], []
    while not events or events[-1] == ("idle",):
        before = wire.reads + wire.writes
        events.append(end.poll(7))
        per.append(wire.reads + wire.writes - before)
    assert max(per) <= TRIES and events[-1] == ("lost",) and end.broken == "too_long" and wire.reads == 256 and len(per) >= 8
    wire = Scripted([0] * 10_000, takes=1)
    end = wire.end()
    line = encode("run-1", 1, "order", text="the order")
    assert wire.writes == 1 and len(line) > 1 + 2 * TRIES
    assert end.poll(7) == ("idle",) and wire.writes == 1 + TRIES and wire.reads == 0
    assert end.poll(7) == ("idle",) and wire.writes == 1 + 2 * TRIES and wire.reads == 0
    assert end.poll(7) == ("idle",) and wire.out == line and wire.writes == len(line)  # gone on where it was: nothing written twice
    wire = Scripted([0] * 10_000, takes=1)
    end = wire.end(tries=5)
    assert [end.poll(7) for _ in range(3)] == [("idle",)] * 3 and wire.writes + wire.reads == 16


def test_readings_of_one_moment_go_on_with_a_permit_that_is_one_permit():
    wire = Scripted([0] * 10_000, takes=3)
    end = wire.end()
    wire.coming = encode("run-1", 1, "ask", seq=1, word="w") + encode("run-1", 1, "ask", seq=2, word="w")
    events = []
    while ("ask", "w") not in events:
        events.append(end.poll(7))
    end.answer(True)
    while events[-1] != ("ask", "w") or events.count(("ask", "w")) < 2:
        events.append(end.poll(7))
    assert end.permits == 1 and wire.out == encode("run-1", 1, "order", text="the order") + encode("run-1", 1, "permit", seq=1, yes=True)
    assert set(wire.seen) == {100}


@pytest.mark.parametrize("tries", [0, -1, True, 1.5, None])
def test_a_bound_that_is_none_makes_no_end(tries):
    with pytest.raises(ValueError):
        SupervisorEnd(lambda: b"", lambda data: None, lambda: None, "run-t", 1, "the order", tries=tries)


# ------------------------------------------------------------- review 8202024399: a yes that may no longer be given


def asked_with(still, ask=1):
    """An end with one question open, held to `still`."""
    slow = Slow()
    end = slow.end(still=still)
    slow.coming = b"".join(encode("run-t", 1, "ask", seq=number + 1, word="w") for number in range(ask))
    while end.poll(1000) == ("idle",):
        pass
    return slow, end


@pytest.mark.parametrize("says", [False, None, 1, "yes", ValueError("x")], ids=repr)
def test_a_yes_that_may_no_longer_be_given_as_the_clock_was_read_for_it_is_not_counted_or_written(says):
    held = [True]

    def still():
        if isinstance(held[0], Exception):
            raise held[0]
        return held[0]

    slow, end = asked_with(still)
    before, clock = slow.out, end._clock

    def reading():
        held[0] = says
        return clock()

    end._clock = reading
    end.answer(True)
    assert end.permits == 0 and slow.out == before and end.broken == "not_held" and [end.poll(7) for _ in range(3)] == [("lost",)] * 3
    end.answer(True)
    assert end.permits == 0 and slow.out == before


@pytest.mark.parametrize("first", [0, 1, 3])
@pytest.mark.parametrize("falls", [True, False])
def test_the_rest_of_a_yes_is_not_written_once_it_may_not_be_given(first, falls):
    """Counted, and none or a few bytes of it taken. Then it falls as the clock is read: the count stays, not one
    byte more goes out, and no whole line of it is ever there. With nothing amiss it is gone on with, once."""
    held = [True]
    slow, end = asked_with(lambda: held[0], ask=2)
    before, permit = slow.out, encode("run-t", 1, "permit", seq=1, yes=True)
    slow.takes = [first]
    end.answer(True)
    assert end.permits == 1 and slow.out == before + permit[:first] and end.broken is None
    clock = end._clock

    def reading():
        held[0] = not falls
        return clock()

    end._clock = reading
    events = [end.poll(50)]
    while events[-1] == ("idle",):
        events.append(end.poll(50))
    if falls:
        assert events == [("lost",)] and end.broken == "not_held" and slow.out == before + permit[:first] and len(slow.offered) == 2
    else:
        assert events[-1] == ("ask", "w") and slow.out == before + permit and b"".join(slow.offered[2:]) == permit[first:]
    assert end.permits == 1
    end.answer(True)
    assert end.permits == (1 if falls else 2)


def test_an_order_is_held_to_it_from_its_first_piece_to_its_last_and_a_no_and_the_count_are_not():
    slow = Slow()
    end = slow.end(still=lambda: False)
    assert end.broken == "not_held" and slow.offered == []
    held, slow = [True], Slow(takes=[4])
    end = slow.end(still=lambda: held[0])
    held[0] = False
    assert end.poll(50) == ("lost",) and slow.out == encode("run-t", 1, "order", text="the order")[:4]
    held[0] = True
    slow, end = asked_with(lambda: held[0])
    held[0] = False
    end.answer(False)
    assert end.permits == 0 and end.broken is None and slow.out.endswith(encode("run-t", 1, "permit", seq=1, yes=False))
    slow.coming = encode("run-t", 1, "receipt", text="the receipt")
    for _ in range(200):
        end.poll(5)
    assert slow.out.endswith(encode("run-t", 1, "end", asked=1, yes=0)) and slow.shuts == 1
    slow.coming, slow.closed = encode("run-t", 1, "ended"), True
    events = [end.poll(50) for _ in range(5)]
    assert events[-1] == ("done", "returned", "the receipt")


def test_the_clock_and_a_half_closed_end_are_held_to_as_before():
    slow, end = asked_with(lambda: True)
    end._last = 10**9
    end.answer(True)
    assert end.broken == "bad_clock" and end.permits == 0
    slow, end = asked_with(lambda: True)
    slow.closed = True
    end.answer(True)
    assert end.permits == 1 and [end.poll(50) for _ in range(2)][-1] == ("lost",) and end.broken == "closed"
    with pytest.raises(ValueError, match="bad_end"):
        Slow().end(still="yes")
