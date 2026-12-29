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

    def __init__(self, cut="whole"):
        self.cut, self.held, self.all, self.closed = cut, b"", b"", False

    def write(self, data):
        assert type(data) is bytes and not self.closed
        self.held += data
        self.all += data

    def read(self):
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


def crossed(hands=3, cut="whole", says=lambda number: True, run=("run-t", "run-t"), chunk=1, spoil=None, **more):
    """One call across two made-up ways, in this thread: the supervisor's loop is turned whenever the worker has
    nothing to read. What the supervisor's end heard, what the worker's end answered, the hands it played, the ends."""
    down, up = Way(cut), Way(cut)  # to the worker, to the supervisor
    work, played = worked(hands, **more)
    end = SupervisorEnd(up.read, down.write, run[0], chunk, "the order")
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
            down.closed = True

    said = serve(down.read, up.write, run[1], work, idle=turn)
    up.closed = True
    for _ in range(3):
        turn()
    return heard, said, played, end, (down, up)


# ------------------------------------------------------------------------------------------------- one call, whole


@CUTS
def test_one_order_a_permit_a_hand_and_one_receipt(cut):
    heard, said, played, end, (down, up) = crossed(3, cut)
    assert heard == [("ask", "w")] * 3 + [("done", "returned", "the receipt")] and said is None and played == [1, 2, 3]
    assert (end.permits, end.broken) == (3, None)
    assert [decode(line)["kind"] for line in down.all.splitlines()] == ["order", "permit", "permit", "permit"]
    assert [decode(line)["kind"] for line in up.all.splitlines()] == ["ask", "ask", "ask", "receipt"]
    assert all(decode(line)["run"] == "run-t" and decode(line)["chunk"] == 1 for line in (down.all + up.all).splitlines())
    assert [decode(line).get("seq") for line in down.all.splitlines()] == [None, 1, 2, 3]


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
def test_everything_one_end_wrote_arriving_at_once_is_the_same_call(hands):
    """Two messages at once - or all of them: each end is given, before it does anything, every byte the other
    wrote in a call that went well. It reads no further than the message it is waiting for: the same questions in
    the same order, the same permits, the same hands, the same receipt."""
    heard, _said, played, end, (down, up) = crossed(hands)
    again_up, sink = Way("all at once"), Way()
    again_up.write(up.all)
    fresh = SupervisorEnd(again_up.read, sink.write, "run-t", 1, "the order")
    events = []
    while not events or events[-1][0] != "done":
        events.append(fresh.poll(1))
        if events[-1][0] == "ask":
            assert fresh.poll(1) == ("idle",)  # nothing is read past a question that is open
            fresh.answer(True)
    assert events == heard and sink.all == down.all and fresh.permits == end.permits
    again_down, out = Way("all at once"), Way()
    again_down.write(down.all)
    work, replayed = worked(hands)
    assert serve(again_down.read, out.write, "run-t", work) is None and replayed == played and out.all == up.all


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
        end = SupervisorEnd(way.read, sink.write, "run-t", 1, "the order")
        events = []
        while not events or events[-1][0] not in ("done", "lost"):
            events.append(end.poll(1))
            end.answer(True)
        assert events[-1] == ("lost",) and end.broken == ("cut_off" if kept else "closed")
        assert end.permits == whole == len(sink.all.splitlines()) - 1  # a permit for each whole question, and no more
        end.answer(True)
        assert end.poll(1) == ("lost",) and len(sink.all.splitlines()) - 1 == whole


def permit_twice(turn, down, up, end):
    if turn == 1:
        end.poll(1)
        end.answer(True)
        down.write(down.all.splitlines(keepends=True)[-1])  # the first permit, once more


@CUTS
def test_a_permit_sent_twice_permits_one_hand(cut):
    """The second copy answers no question: the worker's second question finds a permit for the first, and that is
    the end of it - the second hand is not played on it, and nothing more is asked."""
    heard, said, played, _end, (_, up) = crossed(3, cut, spoil=permit_twice)
    assert played == [1] and said == "out_of_turn"
    assert [decode(line)["kind"] for line in up.all.splitlines()] == ["ask", "ask"] and heard[-1] == ("lost",)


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
    end = SupervisorEnd(way.read, sink.write, "run-t", 1, "the order")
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
    end = SupervisorEnd(way.read, sink.write, "run-t", 1, "the order")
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
    end = SupervisorEnd(way.read, sink.write, "run-t", 1, "the order")
    assert end.poll(1) == ("ask", "w")
    end.answer(True)
    assert end.poll(1) == ("lost",) and end.broken == "closed" and end.permits == 1


def test_a_message_longer_than_the_limit_is_none(monkeypatch):
    way, sink = Way("a byte at a time"), Way()
    way.write(b"x" * 100)
    end = SupervisorEnd(way.read, sink.write, "run-t", 1, "the order", limit=64)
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

    end = SupervisorEnd(Way().read, no, "run-t", 1, "the order")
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


class Wired:
    """The channel of one worker whose every word crosses as bytes: `work`, run from the order it reads, in a thread."""

    def __init__(self, host, path, text, run_id, chunk, piece):
        self.host, self.path, self.answers = host, path, []
        down, up = queue.Queue(), queue.Queue()

        def writer(way):
            def write(data):
                for start in range(0, len(data), piece or len(data)):
                    way.put(data[start:start + (piece or len(data))])
            return write

        def reader(way, wait):
            def read():
                try:
                    return way.get(timeout=wait)
                except queue.Empty:
                    return b""
            return read

        self.end = SupervisorEnd(reader(up, 30), writer(down), run_id, chunk, text)

        def run():
            failed = serve(reader(down, 30), writer(up), run_id, real_work)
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
