"""CASH-06D: the messages between a worker and its supervisor, over two byte ends that are handed in.

Between the supervisor's loop (`poll` / `answer` of `cgroup_system._Group`) and the worker's whole task
(`chunk_handover.work(text, permit)`) there was, so far, a made-up host's queue. This is what goes across instead:
one order, a question and a permit for every hand, one receipt - each a line of text, each naming the run and the
chunk it belongs to.

Nothing here starts a process, opens a pipe, or waits: both ends are given `read()` and `write(data)`.

    read()       bytes that have arrived - any number, cut anywhere; b"" for none just now; None when the other
                 end is closed
    write(data)  all of `data`, or it raises

What arrives is the same whether it arrives whole, a byte at a time, or two messages at once: an end reads no
further than the one message it is asked for, and what it does never depends on where the bytes were cut.

A call ends in one way only (reviews 8179943154, 8180905858). After its receipt the worker is told how many
questions were answered and how many with yes (`end`), and the supervisor's end closes what it writes on (`shut`),
going on reading. The worker says `ended` when that count is its own, hand for hand, and it has read that close
with nothing between the two - a permit after the `end`, half a line, a second `end` are none of them an ending -
and closes. The supervisor's end calls the call returned when it has read that and then the close, with nothing after: a
second receipt, a `failed` after the receipt, half a line and then the close are a call that is lost. Nothing
having come yet is not the close: the end goes on being asked.

A permit is read only for the question that is open. Bytes that are there before the worker asks - a permit come
twice - break the worker's end before the next question is sent: nothing asks for the next permit.

Once anything is not as it should be - half a message and then the end, a message that is none, another run's or
another chunk's, a permit for another hand than the one asked for, a second answer to one question, bytes no one
asked for - the end is `broken` for good: the supervisor's end says `("lost",)` and writes no
permit again; the worker's end asks nothing again, so no further hand is played, and sends no receipt. Hands
already committed stay as they are: nothing here plays, writes or reads a hand.

What a real host still needs is listed in `MISSING`.
"""

from __future__ import annotations

import json

VERSION = 1
LIMIT = 64 * 1024 * 1024  # bytes of one message, its newline with it

KINDS = {
    "order": {"text": str},
    "ask": {"seq": int, "word": (str, type(None))},
    "permit": {"seq": int, "yes": bool},
    "receipt": {"text": str},
    "failed": {},
    "end": {"asked": int, "yes": int},  # the supervisor's count, after the receipt: questions answered, and with yes
    "ended": {},  # the worker's last word: that is what it was told
}

MISSING = (
    "the two byte ends: real pipes or a socket pair, made before the worker is started and closed on every other process",
    "closing one direction and reading on: the supervisor's `shut` after its count, the worker's close after `ended`",
    "starting the worker inside its control group, with the run and nothing else of the environment handed to it",
    "the real `read`, `write` and clock behind the ones handed in: non-blocking descriptors, and a monotonic clock in microseconds",
    "telling a closed end from a worker that is gone: the group's own `populated` file stays the judge of that",
    "the processor time the messages themselves cost, on the supervisor's side: counted by the trial's meter, not here",
    "killing the group when an end breaks: the supervisor's `_end` does it; nothing here can",
    "a measured limit on message size and on waiting, in place of the constants here",
)


class WireFault(Exception):
    """An end is broken. Carries a fixed code only."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _once(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a key twice")
    return found


def _no(text):
    raise ValueError(text)


def encode(run_id, chunk, kind, **more) -> bytes:
    """One message as its line. Raises ValueError for one that is none."""
    message = {"v": VERSION, "run": run_id, "chunk": chunk, "kind": kind, **more}
    if _bad(message):
        raise ValueError("bad_message")
    line = json.dumps(message, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n"
    if len(line) > LIMIT:
        raise ValueError("too_long")
    return line


def _bad(message):
    if type(message) is not dict or message.get("v") != VERSION or type(message.get("v")) is not int:
        return True
    fields = KINDS.get(message.get("kind")) if type(message.get("kind")) is str else None
    if fields is None or set(message) != {"v", "run", "chunk", "kind", *fields}:
        return True
    if type(message["run"]) is not str or not message["run"] or type(message["chunk"]) is not int or message["chunk"] < 1:
        return True
    for name, kinds in fields.items():
        if type(message[name]) not in (kinds if type(kinds) is tuple else (kinds,)):
            return True
    if "asked" in fields and not 0 <= message["yes"] <= message["asked"]:
        return True
    return "seq" in fields and message["seq"] < 1


def decode(line: bytes) -> dict:
    """The message of one line, its newline taken off. Raises WireFault("bad_message") for anything else - and for
    a message written any other way than `encode` writes it: one message, one line."""
    try:
        message = json.loads(line.decode("ascii"), object_pairs_hook=_once, parse_float=_no, parse_constant=_no)
        if _bad(message):
            raise ValueError
        more = {key: value for key, value in message.items() if key not in ("v", "run", "chunk", "kind")}
        if encode(message["run"], message["chunk"], message["kind"], **more) != line + b"\n":
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        raise WireFault("bad_message") from None
    return message


PIECE = 64 * 1024  # bytes handed to one `write` at the most
TRIES = 32  # reads and writes together that one `poll` makes at the most, whatever its clock says


class _Lines:
    """Whole lines out of bytes that come cut anywhere. Never reads past the line asked for, and looks at every
    byte for its newline once (CASH-07A): `looked` counts them."""

    def __init__(self, read, limit):
        self._read, self._limit, self.closed = read, limit, False
        self._held, self._seen, self.looked, self.reads = bytearray(), 0, 0, 0

    def _more(self):
        self.reads += 1
        try:
            more = self._read()
        except Exception:  # noqa: BLE001
            raise WireFault("bad_read") from None
        if more is None:
            self.closed = True
            return None
        if type(more) is not bytes:
            raise WireFault("bad_read")
        self._held += more
        return len(more)

    def next(self, may=None):
        """The next line without its newline; None when none is whole yet - nothing has come, or `may()` said no
        more is to be read just now. Raises WireFault: "cut_off" when the other end closed on half a line,
        "closed" when it closed on none, "too_long", "bad_read"."""
        while True:
            at = self._held.find(b"\n", self._seen)
            self.looked += (len(self._held) if at < 0 else at + 1) - self._seen
            if at >= 0:
                break
            self._seen = len(self._held)
            if len(self._held) >= self._limit:
                raise WireFault("too_long")
            if self.closed:
                raise WireFault("cut_off" if self._held else "closed")
            if may is not None and not may():
                return None
            if self._more() == 0:
                return None
        line = bytes(self._held[:at])
        del self._held[:at + 1]
        self._seen = 0
        if len(line) + 1 > self._limit:
            raise WireFault("too_long")
        return line

    def quiet(self):
        """Whether nothing is there that was not read: nothing held, and nothing come just now. Raises WireFault
        "unasked" for bytes that are, "closed" for an end that is closed."""
        if not self._held and not self.closed:
            self._more()
        if self._held:
            raise WireFault("unasked")
        if self.closed:
            raise WireFault("closed")
        return True


class _End:
    def __init__(self, read, write, limit):
        if not callable(read) or not callable(write) or type(limit) is not int or limit < 2:
            raise ValueError("bad_end")
        self._lines, self._write, self.broken = _Lines(read, limit), write, None
        self._out, self._sent, self.writes = b"", 0, 0  # what is still to be written, how much of it was, the calls made
        self._wait, self._leave, self._still = lambda: None, False, None  # is what waits a leave; may it still be given

    def _break(self, code):
        if self.broken is None:
            self.broken = code
        return self.broken

    def _queue(self, run_id, chunk, kind, **more):
        """One more message to be written, after what is still waiting to be. Nothing is written here."""
        self._out = self._out[self._sent:] + encode(run_id, chunk, kind, **more)
        self._leave = self._leave or kind == "order" or (kind == "permit" and more["yes"] is True)
        self._sent = 0

    def _put(self):
        """One call of `write`, with what comes next of what is waiting - a piece of it at the most. How many bytes
        it took: all of the piece (it said nothing), some, or none just now. What it took is not offered again."""
        piece = self._out[self._sent:self._sent + PIECE]
        if self._leave:
            self._stands()
        self.writes += 1
        try:
            took = self._write(piece)
        except Exception:  # noqa: BLE001
            raise WireFault("bad_write") from None
        took = len(piece) if took is None else took
        if type(took) is not int or not 0 <= took <= len(piece):
            raise WireFault("bad_write")
        self._sent += took
        if self._sent == len(self._out):
            self._out, self._sent, self._leave = b"", 0, False
        return took

    def _stands(self):
        """Raise unless what is about to be let go - an order, a yes, the rest of one - may be, by `still`: asked
        last, after every reading of the clock. What was written of it stays half a line, which nobody reads."""
        if self._still is None:
            return
        try:
            may = self._still() is True
        except Exception:  # noqa: BLE001
            may = False
        if not may:
            raise WireFault("not_held")

    def _flush(self, may):
        """Write what is waiting, while `may()` and while the other end takes any. Whether none is left."""
        while self._out:
            if not may() or self._put() == 0:
                return False
        return True

    def _send(self, run_id, chunk, kind, **more):
        """The worker's way: the message, whole, however long the other end takes to take it."""
        self._queue(run_id, chunk, kind, **more)
        while self._out:
            if self._put() == 0:
                self._wait()

    def _next(self, run_id, chunk, kinds, may=None):
        """The next message, of this run and chunk and one of `kinds`; None when none is whole yet."""
        line = self._lines.next(may)
        if line is None:
            return None
        message = decode(line)
        if message["run"] != run_id:
            raise WireFault("another_run")
        if chunk is not None and message["chunk"] != chunk:
            raise WireFault("another_chunk")
        if message["kind"] not in kinds:
            raise WireFault("out_of_turn")
        return message


class SupervisorEnd(_End):
    """The supervisor's end for one call: what `host.start` hands back, with `poll` and `answer` as the supervisor's
    loop uses them. Making it queues the order. One question is open at a time; `answer` answers that one, once.

    Neither call waits (CASH-07A). `read` and `write` are asked what they can do just now; `poll(timeout_us)` goes
    on asking only while `clock()` - microseconds, handed in - says less than `timeout_us` have gone by since it
    was called, and with no clock asks each once. A line that has not all come, a message that could not all be
    written: `("idle",)`, and the supervisor's loop looks at its limits before it polls again. What was written of
    a message is not written again, a permit is counted when it is given and once, and no question is handed on
    while a permit is still on its way out.

    The clock is one clock for the end's whole life (review 8182162803): every reading of it - before each read,
    before each write, as a message is handed on, as an answer is taken, in this poll or the next - is held against
    the last one, and a reading less than that is a clock that tells no time: `bad_clock`, the call lost, no
    question handed on, no permit, no call returned. Readings that stand still are a clock all the same; then it is
    `tries` that hands control back: a poll reads and writes no more than that many times together.

    `still()` - True while an order or a yes may still be let go - is asked before a yes is counted and before every
    piece of either is written, after the clock was read (review 8202024399). Anything else, and the end is broken
    (`not_held`): a yes not yet counted is not, one that was counted stays so, and what is left of it is never sent.
    A no and the closing count let nothing go, and are not held to it.

    `within(now)` - True while the call's time is not gone by a reading of this clock - is asked right before `still`, of a
    reading taken for it: before a yes is counted, and before each piece of an order or a yes but the one that goes out as
    it is counted, for which nothing is read in between. Anything else, and the end is broken (`not_in_time`): a yes not yet
    counted is not, and what is left of one that is stays half a line. The other end reads a line whole or not at all, so
    that is no leave: it finds the way closed on it, and plays nothing."""

    def __init__(self, read, write, shut, run_id, chunk, text, limit=LIMIT, clock=None, tries=TRIES, still=None, within=None):
        super().__init__(read, write, limit)
        if type(run_id) is not str or not run_id or type(chunk) is not int or chunk < 1 or type(text) is not str or not callable(shut) \
                or not (clock is None or callable(clock)) or not (still is None or callable(still)) or type(tries) is not int or tries < 1 \
                or not (within is None or (callable(within) and clock is not None)):
            raise ValueError("bad_end")
        self._within, self._judged = within, False  # `_judged`: what goes out next was asked after just now, as it was counted
        self._still = still
        self._shut, self._clock = shut, clock  # `shut` closes what this end writes on, and nothing else: it goes on reading
        self._tries, self._last = tries, None  # the clock's last reading: no reading after it is less
        self._run_id, self._chunk, self._asked, self._open, self._done = run_id, chunk, 0, False, None
        self._closing = None  # the receipt, held until the call is known to have ended with it; then how far that is
        self._to_shut = False  # the count is queued: what this end writes on is closed when it has all gone out
        self.permits = 0  # how many times this end said yes
        try:
            self._queue(run_id, chunk, "order", text=text)
            self._flush(self._bound(None)[1])
        except (WireFault, ValueError) as failed:
            self._break(getattr(failed, "code", "bad_message"))

    def _now(self):
        try:
            now = self._clock()
        except Exception:  # noqa: BLE001
            raise WireFault("bad_clock") from None
        if type(now) is not int or (self._last is not None and now < self._last):
            raise WireFault("bad_clock")
        self._last = now
        return now

    def _stands(self):
        """The clock, the moment, and then what is asked from memory: nothing is read after that before the piece goes out."""
        judged, self._judged = self._judged, False
        if self._within is not None and not judged:
            self._in_time(self._now())
        super()._stands()

    def _in_time(self, now):
        try:
            may = self._within is None or self._within(now) is True
        except Exception:  # noqa: BLE001
            may = False
        if not may:
            raise WireFault("not_in_time")

    def _bound(self, timeout_us):
        """(may read, may write) for one call: by the clock while less than `timeout_us` have gone by, `tries` times
        together at the most; with no clock or no time, once each."""
        if self._clock is not None and type(timeout_us) is int and timeout_us > 0:
            began, left = self._now(), [self._tries]

            def within():
                if left[0] < 1 or self._now() - began >= timeout_us:
                    return False
                left[0] -= 1
                return True
            return within, within

        def once():
            left = [1]

            def may():
                left[0] -= 1
                return left[0] >= 0
            return may
        return once(), once()

    def poll(self, timeout_us=None):
        """("idle",) | ("ask", word) | ("ask",) | ("done", "returned", text) | ("done", "raised", None) | ("lost",).
        After the call is done, the same answer again; after anything amiss, ("lost",) for good. A receipt is not
        a call returned until the worker has said `ended` to this end's count and closed, with nothing after."""
        if self.broken is not None:
            return ("lost",)
        if self._done is not None:
            return self._done
        try:
            event = self._turn(*self._bound(timeout_us))
            if self._clock is not None:
                self._now()  # once more as it is handed on: a clock that went back meanwhile hands nothing on
            return event
        except WireFault as failed:
            self._break(failed.code)
            return ("lost",)

    def _turn(self, may_read, may_write):
        if not self._flush(may_write):
            return ("idle",)  # something is still on its way out - a permit, the count: nothing is handed on before it
        if self._to_shut:
            self._to_shut = False
            try:
                self._shut()  # this end's last word has gone out: the worker reads the close after it, and nothing else
            except Exception:  # noqa: BLE001
                raise WireFault("bad_write") from None
        if self._open:
            return ("idle",)  # the question is the supervisor's to answer: nothing is read past it
        if self._closing is not None:
            return self._close(may_read)
        message = self._next(self._run_id, self._chunk, ("ask", "receipt", "failed"), may_read)
        if message is None:
            return ("idle",)
        if message["kind"] == "ask":
            if message["seq"] != self._asked + 1:
                raise WireFault("out_of_turn")
            self._asked, self._open = message["seq"], True
            return ("ask",) if message["word"] is None else ("ask", message["word"])
        if message["kind"] == "failed":
            self._done = ("done", "raised", None)
            return self._done
        self._closing = [message["text"], False]
        self._queue(self._run_id, self._chunk, "end", asked=self._asked, yes=self.permits)
        self._to_shut = True
        return self._turn(may_read, may_write)

    def _close(self, may_read):
        """After the receipt: the worker's `ended`, and then its close with nothing after. ("idle",) until then."""
        try:
            if self._closing[1] is False:
                if self._next(self._run_id, self._chunk, ("ended",), may_read) is None:
                    return ("idle",)
                self._closing[1] = True
            if self._lines.next(may_read) is None:
                return ("idle",)  # nothing has come: not the same as closed
            raise WireFault("out_of_turn")  # a line after the last word
        except WireFault as failed:
            if failed.code == "closed" and self._closing[1] is True:
                self._done = ("done", "returned", self._closing[0])
                return self._done
            raise

    def answer(self, yes):
        """Answer the open question, once. With none open, or the end broken, nothing is written. The permit is
        this end's from here on: counted now, written as far as the other end takes it now, and the rest by the
        polls that follow - never from its beginning again."""
        if self.broken is not None or not self._open:
            return
        self._open = False
        try:
            now = None if self._clock is None else self._now()  # one that went back since the question: no permit, counted or written
            if yes is True:
                self._in_time(now)
                self._judged = True
                self._stands()
                self._judged = True  # (of its first piece, which goes out on the same reading)
            self.permits += yes is True
            self._queue(self._run_id, self._chunk, "permit", seq=self._asked, yes=yes is True)
            self._flush(self._bound(None)[1])
            self._judged = False  # what is left of it is asked after again, piece by piece
        except WireFault as failed:
            self._break(failed.code)


def serve(read, write, run_id, work, idle=None, limit=LIMIT):
    """The worker's end, whole: read the one order of `run_id`, do it with `work(text, permit)`, send the receipt.

    `permit(word)` sends one question and reads one permit - for this run, this chunk, this very question. `idle()`
    is called whenever nothing has arrived yet (a real host waits there). Returns None when the receipt was sent
    and the supervisor's count of the call was this end's - the caller then closes its end;
    otherwise the code of what went wrong, having sent `failed` where the end still stood. Once the end is broken
    `permit` answers False without asking, whoever calls it: no further hand is played."""
    if type(run_id) is not str or not run_id or not callable(work):
        raise ValueError("bad_end")
    end = _End(read, write, limit)
    wait = idle if callable(idle) else (lambda: None)
    end._wait = wait
    chunk, asked, yes = [None], [0], [0]

    def take(kinds):
        while True:
            message = end._next(run_id, chunk[0], kinds)
            if message is not None:
                return message
            wait()

    def permit(word=None):
        if end.broken is not None:
            return False
        try:
            if word is not None and type(word) is not str:
                raise WireFault("bad_message")
            end._lines.quiet()  # nothing was asked: anything that is there - a permit come twice - asks for no other
            asked[0] += 1
            end._send(run_id, chunk[0], "ask", seq=asked[0], word=word)
            said = take(("permit",))
            if said["seq"] != asked[0]:
                raise WireFault("out_of_turn")
            yes[0] += said["yes"]
            return said["yes"]
        except WireFault as failed:
            end._break(failed.code)
            return False

    try:
        order = take(("order",))
        chunk[0] = order["chunk"]
    except WireFault as failed:
        return end._break(failed.code)  # no order: nothing is done, and nothing is said to an end that is not ours
    try:
        done = work(order["text"], permit)
        if type(done) is not str:
            raise TypeError
    except BaseException as failed:
        code = end.broken or getattr(failed, "code", None) or "work_failed"
        if end.broken is None:
            try:
                end._send(run_id, chunk[0], "failed")
            except WireFault:
                end._break("bad_write")
        if not isinstance(failed, Exception):
            raise
        return code if type(code) is str else "work_failed"
    if end.broken is not None:
        return end.broken  # the receipt of a call whose end broke is not sent: the supervisor has it as lost
    try:
        end._lines.quiet()
        end._send(run_id, chunk[0], "receipt", text=done)
        told = take(("end",))  # the supervisor's count: the questions this end asked, the permits it was given
        if (told["asked"], told["yes"]) != (asked[0], yes[0]):
            raise WireFault("counts_differ")
        # ... and its last word (review 8180905858): after it the close, and nothing between - not a permit come
        # again, not half a line. Nothing having come yet is not the close: this end waits.
        while True:
            try:
                if end._lines.next() is not None:
                    raise WireFault("out_of_turn")
            except WireFault as failed:
                if failed.code != "closed":
                    raise
                break
            wait()
        end._send(run_id, chunk[0], "ended")
    except (WireFault, ValueError) as failed:
        return end._break(getattr(failed, "code", "too_long"))
    return None
