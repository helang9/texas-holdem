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
from training.wire_handover import SupervisorEnd, WireFault, decode, encode, serve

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
        end.poll(1)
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
    more = {"late": EXTRA[extra](b"")} if pause and extra != "the end again" else {"change": after_the_end(EXTRA[extra])}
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
