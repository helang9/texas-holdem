"""CASH-09C: what a worker is before it is released, and the one thing it may become. NOT RELEASED.

Issue #1, plan 8196768765 (3). `linux_ops.LinuxOps.fork` leaves a child that has become this file, run by path with
an empty environment: it holds three descriptors - the order's way down, the answers' way up, and the gate - and
does nothing but read the gate. The gate closed with nothing said: it ends, having run nothing. One line said, that
line the one entry a host may start (`chunk_handover.WORK`), then the one byte that lets it go (`GO`), and the gate then
closed: it serves that entry on its two ways, and ends. Anything else said, before or after: it ends, having run nothing.

The name alone is no leave (CASH-11C, review 8301498767). A gate is closed by the system too, as the process that held it
is gone: then what is in it is what had been said so far, and whoever said the name may have been about to refuse. So the
leave is a word of its own, said last, once all that it depends on was asked; and a close is only the end of what is said.
What a close cannot say either way: whether whoever let this go is still there. The first question asked says it.

No test runs this file as a process and nothing in the project starts one; `gate` is called by the tests with
made-up readings, and `main` is not called at all.
"""

WORK = "training.chunk_handover:work"
GO = b"\x06"  # said once, after the whole name: one byte, so that it is there or is not
LINE = 256


def gate(read, serve):
    """Read the gate to its end - `read()` gives bytes, b"" once it is closed - and only then judge all that was
    said, however it came in pieces: 0 when nothing was said, `serve()`'s answer when it was the entry's name, a line
    end and `GO`, each once and nothing else, else 2. A reading that breaks off is 2. Nothing is served before the gate is closed."""
    said = b""
    try:
        while True:
            more = read()
            if not more:
                break
            said += more
            if len(said) > LINE:
                return 2
    except Exception:  # noqa: BLE001
        return 2
    if said == b"":
        return 0
    return serve() if said == WORK.encode() + b"\n" + GO else 2


def main(argv):  # pragma: no cover - a process's entry: never run by a test, and by nothing in the project
    import os
    import sys

    down, up, gate_fd, run_id = int(argv[1]), int(argv[2]), int(argv[3]), argv[4]

    def serve():
        os.close(gate_fd)
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the copy this file is in, and no other
        from training.chunk_handover import work
        from training.wire_handover import serve as served

        def read():
            return os.read(down, 65536) or None

        return 0 if served(read, lambda data: os.write(up, data), run_id, work) is None else 1

    return gate(lambda: os.read(gate_fd, LINE), serve)


if __name__ == "__main__":  # pragma: no cover
    import sys

    raise SystemExit(main(sys.argv))
