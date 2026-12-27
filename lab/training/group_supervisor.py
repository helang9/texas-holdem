"""CASH-01 step 4: the supervisor `run_trial` hands the hard stop to - the part that decides, without the part that forks.

Issue #1, comments 8128712270 and 8129000724. `run_trial` cannot stop its own
callback in the middle of a hand, and its meter does not show children that
still run. `GroupSupervisor.call` has the step run as a worker in a process
group of its own and stays outside it:

  limits     before every wait it reads the processor time of the whole group -
             the worker and everything it started, running or not - and the
             clock. Once either is at what the guard said was left, the group
             is killed. It never waits longer than what is left of either, nor
             longer than `tick_us`.
  permits    the worker cannot reach the guard's permit across the process
             boundary. It asks through the group's channel; the supervisor
             calls the guard's permit here, in the guard's process, where it
             is counted, and sends the answer back.
  the end    a worker that returns or raises ends the call. Anything it left
             running is killed, and a call that left something is reported as
             raised, not returned. A worker that disappears is `raised`.
  exit       `group_gone` is what the system says after the kill, not what is
             hoped: a group that cannot be confirmed gone is said not to be.
  unknown    a group whose processor time cannot be read, a clock that gives
             nothing, an event that is none: the group is killed and the
             error goes to `run_trial`, which fails the trial and stops its
             book.
  record     every call leaves a line in `records`: the task, the version and
             the run this supervisor was made for, how the call ended, what
             the group used, and whether it was confirmed gone.

`ready()` is True only if the system says it lacks nothing: process groups
of its own, a reading of a whole group's processor time, a kill that can be
confirmed, one core, no network. `missing()` names what is lacking.

What is NOT here: a `system` for real processes. `system` is an object with
`missing()`, `clock_us()` and `spawn(step, args) -> group`; a group has
`poll(timeout_us)`, `answer(bool)`, `cpu_us()`, `kill()` and `gone()`. The
tests drive this module with made-up groups on a made-up clock. Without a
system `ready()` is False and `run_trial` refuses every trial
(`supervisor_missing`). Nothing has been started through this module.
"""

from .trial_guard import Supervised

_INT64 = 2**63 - 1
REQUIRED = ("process_groups", "group_cpu", "confirmed_kill", "one_core", "no_network")


def _whole(value):
    return type(value) is int and 0 <= value <= _INT64


def _label(value):
    return type(value) is str and 0 < len(value) <= 200 and value.isprintable()


class Unsupervisable(Exception):
    """The group could not be measured or understood; it was killed. Carries a fixed code only."""


class GroupSupervisor:
    def __init__(self, system, task, version, run_id, tick_us=1_000_000):
        self.system, self.task, self.version, self.run_id, self.tick_us = system, task, version, run_id, tick_us
        self.records = []

    def missing(self):
        """What stands in the way of supervising, by fixed names; empty when nothing does."""
        lacking = []
        if not all(_label(value) for value in (self.task, self.version, self.run_id)):
            lacking.append("labels")
        if type(self.tick_us) is not int or not 0 < self.tick_us <= 60_000_000:
            lacking.append("tick")
        if self.system is None:
            return (*lacking, "system")
        try:
            said = self.system.missing()
        except Exception:  # noqa: BLE001 - a system that cannot say what it lacks lacks all of it
            return (*lacking, *REQUIRED)
        if type(said) is not tuple or any(name not in REQUIRED for name in said):
            return (*lacking, *REQUIRED)
        return (*lacking, *said)

    def ready(self):
        return self.missing() == ()

    def call(self, step, args, cpu_left, wall_left) -> Supervised:
        if not (_whole(cpu_left) and _whole(wall_left)) or len(args) < 1 or not callable(args[-1]):
            raise Unsupervisable("bad_call")
        permit = args[-1]
        began = self._clock()
        group = self.system.spawn(step, tuple(args[:-1]))
        ended, value, used, spent = "stopped", None, None, None
        try:
            while True:
                used, spent = group.cpu_us(), self._clock() - began
                if not _whole(used) or not _whole(spent):
                    raise Unsupervisable("group_unmeasured")
                if used >= cpu_left or spent >= wall_left:
                    break
                event = group.poll(min(cpu_left - used, wall_left - spent, self.tick_us))
                if event == ("idle",):
                    continue
                if event == ("ask",):
                    group.answer(permit() is True)
                elif type(event) is tuple and len(event) == 3 and event[0] == "done" and event[1] in ("returned", "raised"):
                    ended, value = event[1], event[2] if event[1] == "returned" else None
                    break
                elif event == ("lost",):
                    ended = "raised"
                    break
                else:
                    raise Unsupervisable("bad_event")
        except BaseException:
            self._end(group, "unknown", used, began, kill=True)
            raise
        clean = ended != "stopped" and group.gone() is True
        if not clean and ended == "returned":  # it came back and left something running: not a return to build on
            ended, value = "raised", None
        return Supervised(ended, value, self._end(group, ended, used, began, kill=not clean))

    def _clock(self):
        now = self.system.clock_us()
        if not _whole(now):
            raise Unsupervisable("clock_unread")
        return now

    def _end(self, group, ended, used, began, kill):
        """Kill if asked, ask whether the group is gone, read what it used once more, and write the line of this call."""
        gone, spent = False, None
        try:
            if kill:
                group.kill()
            gone = group.gone() is True
            last = group.cpu_us()
            used = last if _whole(last) else used
            now = self.system.clock_us()
            spent = now - began if _whole(now) and now >= began else None
        finally:
            self.records.append({"task": self.task, "version": self.version, "run_id": self.run_id, "ended": ended,
                                 "cpu_us": used if _whole(used) else None, "wall_us": spent, "group_gone": gone})
        return gone
