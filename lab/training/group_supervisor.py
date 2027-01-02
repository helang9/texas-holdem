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
  the time   what is left is one moment on the system's clock (`Term`), handed down to what makes the group, starts the
             worker and writes its permits: each looks at the clock and holds it to that moment before it does so. The
             permit may bring an earlier moment (`until`), and what it was confirmed on (`stands`). A call that had no
             time left before there was a group is none: said to a permit that can be told so (`unbegun`), and to no other.
             A yes that did not go out stays said: whoever gave it has counted it.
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
  handed     beside that line, one `call_record.CallRecord` of the call: whose
             it was, its own group, whether that is gone and every child made
             for it was waited for, what it used and how much of it is in the
             children's count too.

`ready()` is True only if the system says it lacks nothing: process groups
of its own, a reading of a whole group's processor time, a kill that can be
confirmed, one core, no network, no credentials in reach. `missing()` names what is lacking.

What is NOT here: a `system` for real processes. `system` is an object with
`missing()`, `clock_us()` and `spawn(step, args) -> group`; a group has
`poll(timeout_us)`, `answer(bool)`, `cpu_us()`, `kill()` and `gone()`. The
tests drive this module with made-up groups on a made-up clock. Without a
system `ready()` is False and `run_trial` refuses every trial
(`supervisor_missing`). Nothing has been started through this module.
"""

from .call_record import CallRecord, issuing, numbered
from .trial_guard import Supervised

_INT64 = 2**63 - 1
REQUIRED = ("process_groups", "group_cpu", "confirmed_kill", "one_core", "no_network", "no_credentials")


def _whole(value):
    return type(value) is int and 0 <= value <= _INT64


def _label(value):
    return type(value) is str and 0 < len(value) <= 200 and value.isprintable()


def _note(failed, least):
    try:
        failed.least_cpu_us = least
    except Exception:  # noqa: BLE001, S110 - a failure that takes no note
        pass


NOT_YET = "not_yet"  # what a host says of a worker's time while its one wait has not been answered yet
WAITS = 64  # how many times it is asked again, without waiting, at the end of a call


class Term:
    """What one call is held to wherever something is begun or let go for it: `until`, the moment on the system's clock from
    which on nothing is, and `stands`, whether what the call was confirmed for still does. That one is asked from memory.

    One is made for a call and handed down as it is - to what makes the group, to what starts the worker, to the end its
    permits are written on - so that all of them go by the same moment. Each asks it right before the thing is done, with a
    reading of the clock taken for that, and nothing else is read in between: the reading, the moment, the memory, the act.
    At `until` nothing is let go any more. Once it said no it goes on saying no; `late`: the time was why. What ends
    something - a kill, a wait, a close, a no - does not ask it."""

    def __init__(self, until, stands=None):
        self.until, self._stands, self._last, self.shut, self.late = until, stands, None, False, False

    def open(self, now):
        """Whether something may still be begun or let go, by `now`, which was read for this asking."""
        if self.shut or not _whole(now) or (self._last is not None and now < self._last):
            self.shut = True  # (a clock that says nothing or went back tells no time to begin anything in)
            return False
        self._last = now
        self.late = now >= self.until
        try:
            self.shut = self.late or not (self._stands is None or self._stands() is True)
        except Exception:  # noqa: BLE001 - not known to stand
            self.shut = True
        return not self.shut

    def begins(self, clock):
        """`open`, by a reading of `clock` taken now."""
        try:
            now = clock()
        except Exception:  # noqa: BLE001
            now = None
        return self.open(now)


class Unsupervisable(Exception):
    """The group could not be measured or understood; it was killed. Carries a fixed code only."""


class GroupSupervisor:
    def __init__(self, system, task, version, run_id, tick_us=1_000_000):
        self.system, self.task, self.version, self.run_id, self.tick_us = system, task, version, run_id, tick_us
        self.records, self._last = [], None
        self._counts = None  # whether the system's groups answer for all their children; once they did, they do
        self._shares()
        self.handed, self._issue = issuing()  # the calls' records, to be asked of; and the one way another gets among them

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
        permit, until = args[-1], getattr(args[-1], "until", None)
        if until is not None and not _whole(until):
            raise Unsupervisable("bad_call")
        # This call's own, as it was written: a call made inside this one has another (review 8215869520). Whose it is
        # is fixed here, before anything outside is asked: what a permit or a system makes of the supervisor's names
        # while the call runs moves nothing that was used to another task, version or run (review 8216539558).
        line = {"task": self.task, "version": self.version, "run_id": self.run_id}
        self._shares()
        self._last = None
        began = self._clock()
        until = began + wall_left if until is None else min(until, began + wall_left)
        term, wall_left = Term(until, getattr(permit, "stands", None)), until - began
        try:
            group = self._spawn(step, tuple(args[:-1]), term)
        except BaseException as failed:
            if term.shut and isinstance(failed, Exception) and getattr(failed, "code", None) != "worker_left":
                return self._held_back(failed, permit, term, began, line)
            # Nothing runs the step. A group that was made before the start failed is still this call's
            # to kill, to ask and to read; with or without one, the call leaves its line.
            made = getattr(failed, "group", None)
            if made is not None:
                # killed only if the start was tried: members that were there before it are not known to be ours
                tried = getattr(failed, "started", False) is True
                self._break_off(failed, made, "not_started", 0, began, line, ours=tried)
            else:
                self._write(line, ended="not_started", cpu_us=None, least_cpu_us=0, wall_us=None, group_gone=None)
                self._hand_out(None, None, line)
            raise
        # From here on there is a group, and every way out goes through `_end`: it is killed unless it
        # is known to be gone already, it is asked whether it is gone, and the call leaves its line.
        ended, value, used = "stopped", None, 0
        try:
            self._answers(group)  # (in here: it is an asking of the group as any other - review 8217881047)
            while True:
                # The group's count first, and kept when it is one (review 8154846407): a clock that then fails
                # does not take what the group is known to have used with it.
                last = group.cpu_us()
                if not _whole(last) or last < used:
                    raise Unsupervisable("group_unmeasured")
                used = last
                spent = self._clock() - began
                if not _whole(spent):
                    raise Unsupervisable("group_unmeasured")
                if used >= cpu_left or spent >= wall_left:
                    break
                event = group.poll(min(cpu_left - used, wall_left - spent, self.tick_us))
                if event == ("idle",):
                    continue
                if event == ("ask",) or (type(event) is tuple and len(event) == 2 and event[0] == "ask" and type(event[1]) is str):
                    # Asked again before a permit (review 8153211340): what the group has used by now and how long
                    # it has run. A group that waited its way to a limit is stopped, not given another hand.
                    last = group.cpu_us()
                    if not _whole(last) or last < used:
                        raise Unsupervisable("group_unmeasured")
                    used = last
                    spent = self._clock() - began
                    if not _whole(spent):
                        raise Unsupervisable("group_unmeasured")
                    if used >= cpu_left or spent >= wall_left:
                        break
                    # CASH-04B (review 8155082574): a worker that says what it stands on as it asks - the word
                    # goes to the permit as it came, and a permit that takes no word is not asked this way.
                    yes = permit(*event[1:]) is True
                    if yes and not term.open(self._clock()):  # what the asking took is gone too
                        ended = "stopped" if term.late else "raised"
                        break
                    group.answer(yes)
                elif type(event) is tuple and len(event) == 3 and event[0] == "done" and event[1] in ("returned", "raised"):
                    ended, value = event[1], event[2] if event[1] == "returned" else None
                    break
                elif event == ("lost",):
                    ended = "stopped" if term.late else "raised"  # (the end writes nothing more once the time is gone)
                    break
                else:
                    raise Unsupervisable("bad_event")
            clean = ended != "stopped" and group.gone() is True
        except BaseException as failed:
            self._break_off(failed, group, "unknown", used, began, line)
            raise
        if not clean and ended == "returned":  # it came back and left something running: not a return to build on
            ended, value = "raised", None
        return self._over(group, ended, value, used, began, line, kill=not clean)

    def _over(self, group, ended, value, used, began, line, kill):
        """The end of a call that was watched to it: its group ended if asked, measured, and settled."""
        try:
            gone, used = self._end(group, ended, used, began, line, kill=kill)
        except BaseException as failed:
            # the last reading was none: the call fails, and its worker is waited for all the same
            self._break_off(failed, group, None, used, began, line, over=True)
            raise
        try:
            waited = self._settle(group, used, line)
        except BaseException as failed:
            _note(failed, used)
            raise
        # (of a group that is not gone, which is said by itself, nothing has been waited for)
        return Supervised(ended, value, gone, used, waited if gone or waited != NOT_YET else 0)

    def _spawn(self, step, args, term):
        """The group with the worker in it, made and started by a system that was told what the call is held to, if it takes
        that - for as long as this takes, and no other call's."""
        within = getattr(self.system, "within", None)
        if not callable(within):
            return self.system.spawn(step, args)
        within(term)
        try:
            return self.system.spawn(step, args)
        finally:
            within(None)

    def _held_back(self, failed, permit, term, began, line):
        """What becomes of a call that something was not begun for, because its time was gone or what it was confirmed on no
        longer stood. Without a group it is no call: the permit is told so - one that cannot be told has the failure. With
        one it is a call that was stopped (raised, where it was not the time), its group ended like any other's."""
        group = getattr(failed, "group", None)
        if group is not None:
            started = getattr(failed, "started", False) is True  # (else it is not known to have anybody of ours in it)
            try:
                self._answers(group)
            except BaseException as broke:
                self._break_off(broke, group, "not_started", 0, began, line, ours=started)
                raise
            return self._over(group, "stopped" if term.late else "raised", None, 0, began, line, kill=started)
        self._write(line, ended="not_started", cpu_us=None, least_cpu_us=0, wall_us=None, group_gone=None)
        self._hand_out(None, None, line)
        tell = getattr(permit, "unbegun", None)
        if not callable(tell):
            raise failed
        tell(term.late)
        return Supervised("raised", None, True, 0, 0)

    def _write(self, line, **said):
        """The call's line - and in `line`, for its record, what it said as it was written: `records` is anybody's to
        change, and another call's line may be the last there by the time this one's record is made."""
        line.update(said)
        self.records.append(dict(line))

    def _break_off(self, failed, group, ended, used, began, line, ours=True, over=False):
        """What is owed to a group whose call failed (review 8217881047): it is ended (unless that is `over`), its worker
        is waited for, and the call leaves its line and its record. Each is tried whatever became of the one before, and
        what goes wrong here takes the place of nothing: `failed` is what the call fails with, and it takes the least
        the group is known to have used with it, for the trial's account. The worker is this process's to wait for here
        too (review 8203185368); what it says is in no account, and one that has not ended stays the system's to answer
        for. Of a group that is not known to be this call's (`ours`) nobody is killed, waited for or charged."""
        if not over:
            try:
                if ended == "not_started":
                    self._answers(group)
            except BaseException:  # noqa: BLE001, S110 - noted as one that answers
                pass
            try:
                self._end(group, ended, used, began, line, kill=ours, failing=True)
            except BaseException:  # noqa: BLE001, S110 - the line is written all the same, and says what is known
                pass
        try:
            if ours:
                self._settle(group, used, line)
            else:
                self._hand_out(group, None, line)
        except BaseException:  # noqa: BLE001, S110 - the record is handed out all the same, and is not a settled one
            pass
        if ours:
            _note(failed, line["least_cpu_us"])

    def _shares(self):
        """Note whether the system says its groups answer for all their children: before a call, when nothing of it is
        there yet. True stays True. What was there and cannot be asked any more is not known - and is not taken for
        a system that never had it (review 8216539558). None: the system does not say, and the group is gone by (`_answers`)."""
        if self._counts is True:
            return
        try:
            ask = getattr(self.system, "shares", None)
            if ask is not None:
                self._counts = ask() is not False
        except Exception:  # noqa: BLE001 - no clear no
            self._counts = True

    def _answers(self, group):
        """Of a system that does not say, a group that has the question as it is had is one that answers (review
        8217453495) - and so is one that cannot be asked whether it has it. The system is not asked again: it said, or
        did not, before there was a group (review 8217881047)."""
        if self._counts is not None:
            return
        there = True
        try:
            there = hasattr(group, "shared_us") or hasattr(type(group), "shared_us")
        except Exception:  # noqa: BLE001, S110 - no clear no
            pass
        finally:
            if there:
                self._counts = True

    def _settle(self, group, used, line):
        """How much of the group's time is in the children's count, by all its children, and the call's record handed out
        with the same - also when the asking was cut short: then nothing is known of the wait. One answer for the
        guard and for the record (review 8215869520): a child that is late, or whose time does not agree, is so for
        both. Only of a group that never could answer for the others (`_shares`) is the worker's own count returned as
        before, while the record says it is not known: what makes such groups starts one worker in each, and takes
        none away. Of one that could, or that has the question and gives no answer, it is known to neither."""
        known = None
        try:
            waited = known = self._waited(group, used)
            if line["group_gone"] is True and _whole(waited):
                known = None
                known = self._shared(group, waited)
                if known is None and self._counts:
                    known = -1  # asked, and no answer: not the same as not said
            elif line["group_gone"] is True and waited is None and self._counts:
                # The worker is not answered for, where all are: that nobody was waited for is not what is said (review
                # 8217453495). They are asked for all the same - who is late is waited for by that - and it is not known.
                known = None
                known = NOT_YET if self._shared(group, 0) == NOT_YET else -1
            return waited if known is None else known
        finally:
            self._hand_out(group, known, line)

    @classmethod
    def _shared(cls, group, waited):
        """What of the group's time is in the children's count, by every child there was for it (CASH-10B). `waited`
        is the one worker's, and nought where no worker was made: a fork that made none may have left a child all the
        same. So the group is asked for all of them, and only a count that holds the worker's is one (-1 else). None
        when the group cannot answer for the others: that there are none is not known."""
        said = cls._told(group, "shared_us")
        return -1 if _whole(said) and said < waited else said

    def _hand_out(self, group, waited, line):
        """The record of the call that wrote `line` (CASH-10B). A figure goes into it only when it is final:
        none of a group that is not known to be gone or a call that failed as it was measured, and no overlap that
        was not said as a count or is more than the group used. The number is the one the group is named by - the one
        the order went across with - and not a count of the calls: a start refused before there was a group has none
        and moves nobody else's. One group is one call's: named a second time, it has no number."""
        path = cut = None
        try:
            path = getattr(group, "path", None)
        except Exception:  # noqa: BLE001, S110 - a group that cannot say which it is
            pass
        except BaseException as broke:  # noqa: BLE001 - nor one that was being asked: passed on once the record is out
            cut = broke
        names = (value if type(value) is str else "" for value in (line["task"], line["version"], line["run_id"], path))
        task, version, run_id, path = names
        gone, counted = line["group_gone"] is True, _whole(waited)
        if group is None:
            seen = "no_group"
        elif not gone:
            seen = "not_exited"
        else:
            seen = "waited" if counted else "not_waited" if waited == NOT_YET else "unsaid"
        chunk = None if group is None or any(one.group == path for one in self.handed.records) else numbered(run_id, path)
        final = gone and line["ended"] != "unknown"
        cpu = line["cpu_us"] if final else None
        overlap = waited if counted and cpu is not None and waited <= cpu else None
        self._issue(CallRecord(task, version, run_id, chunk, path or None, line["ended"], seen, cpu, overlap,
                               line["wall_us"] if final else None))
        if cut is not None:
            raise cut

    @staticmethod
    def _waited(group, used):
        """How much of the group's time this process waited for, as the group says it. None only when the group
        does not say: has no such count, or gives none. What it does say is passed on as it was said (review
        8154846407) - more than the group used, or no count at all (-1 here, for an answer that failed): the
        guard holds it against the counts it is a part of.

        A worker whose group is empty may not have been waited for yet (review 8204409884): that is `NOT_YET`, and no
        count - not a time of nought. It is asked again here, WAITS times at the most and without waiting, before the
        call is settled: waited for later, its time would come into the children's count when some other call, or
        nobody's, is measured. Still not then, `NOT_YET` is what is passed on, and the guard ends the trial on it."""
        return GroupSupervisor._told(group, "waited_us")

    @staticmethod
    def _told(group, name):
        for _ in range(WAITS):
            try:
                ask = getattr(group, name, None)
                if ask is None:
                    return None
                waited = ask()
            except Exception:  # noqa: BLE001 - asked, and no answer: not the same as not said
                return -1
            if waited != NOT_YET:
                break
        else:
            return NOT_YET
        return waited if waited is None or (type(waited) is int and waited >= 0) else -1

    def _clock(self):
        """The system's clock, which only goes forward: one that gives nothing or steps back is not waited on."""
        now = self.system.clock_us()
        if not _whole(now) or (self._last is not None and now < self._last):
            raise Unsupervisable("clock_unread")
        self._last = now
        return now

    def _end(self, group, ended, used, began, line, kill, failing=False):
        """Kill this call's group if asked, ask whether it is gone, read what it used once more, write the call's line.

        Each of the three is tried whatever became of the one before. A group that cannot be asked
        is not gone. A last reading that gives nothing, or less than an earlier one, is no measure:
        the line says so and the call fails (`group_unmeasured`) - unless it is failing already.
        """
        gone, last, spent = False, None, None
        try:
            try:
                if kill:
                    group.kill()
            finally:
                try:  # asked whatever became of the kill: what the group says of itself is what counts
                    gone = group.gone() is True
                finally:
                    try:
                        last = group.cpu_us()
                    finally:
                        now = self.system.clock_us()
                        spent = now - began if _whole(now) and now >= (self._last or began) else None
        except Exception:  # noqa: BLE001, S110 - what the system said is not passed on; the line below tells what is known
            pass
        finally:
            read = _whole(last) and last >= used  # the group's time, kept though the clock may have failed
            least = last if read else used
            measured = read and spent is not None  # how long it ran is part of the measure
            self._write(line, ended=ended if measured or failing else "unknown", cpu_us=last if read else None, least_cpu_us=least,
                        wall_us=spent, group_gone=gone)
        if not measured and not failing:
            failed = Unsupervisable("group_unmeasured")
            failed.least_cpu_us = least
            raise failed
        return gone, least
