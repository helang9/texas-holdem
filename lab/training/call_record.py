"""CASH-10B: what a supervisor hands out of each call - how it was seen to end, and what of its time is counted where.

Issue #1, comment 8214497449. `GroupSupervisor.call` makes one `CallRecord` for every call that got as far as asking
for a start, however it ended, and keeps it in its `handed`. Nothing here reads a file, a clock or a process: a record
is what the supervisor was told, on the made-up interface it is driven with.

    whose        the task, the full version, the run, the number of the call and the group it was given. Two groups
                 that used the same are two records, and neither stands for the other. The number is the one the group
                 is named by, after this run - the one the call's order goes across with. A call without a group of
                 this run's has none: None, and the calls after it are numbered as if it had not been.
    exit         `waited`       the group is confirmed gone, and every child made for it was waited for - the worker,
                                another put in beside it, one that never became a worker; or there never was one
                 `not_waited`   gone, and one of them was still not waited for when the call was settled: it may have
                                ended or be running yet, outside the group
                 `unsaid`       gone, and whether they were waited for was not asked, not said, or not said as a count
                 `not_exited`   not confirmed gone
                 `no_group`     the start failed and no group came with the failure. Whether a directory was made
                                before it broke off is not known here
    cpu_us       what the group used, all of it. overlap_us: how much of that is in this process's children's count
                 as well. wall_us: how long the call lasted. Each is there only when it is final: of a group not known
                 to be gone, and of a call that failed while it was measured, there is no figure - None, which is not
                 nought. (The least such a group is known to have used is in the supervisor's `records`, as before.)

`amiss` is None only when all of it is known and agrees; else the first thing that is not, by a fixed word. A call
that was not settled in time stays so: a record is made once and is not mended by a wait that answers later - whose
time that is in the children's count is not known by then.

`Handed` answers for the records it was given and for no other: one made by hand, a copy, or one altered since is
none of its own. What it can NOT say is whether a line stands in a ledger: that is asked of `held`, handed in.

What the ledger must hold to, for nothing here can: a run id is supervised once and never again, by a new process
either, and (run_id, chunk) is written once - a second line is refused, also one of the very same text. A record says
nothing of which supervisor made it: the same run started anew gives the same names, and with the same readings the
same text to the letter, and the line of the first call would then speak for the second one's group.
"""

import json
import re
from dataclasses import asdict, dataclass

_INT64 = 2**63 - 1
_SHA = re.compile(r"[0-9a-f]{40}")
_NUMBER = re.compile(r"[1-9][0-9]{0,17}")
ENDED = ("returned", "raised", "stopped", "not_started")


def _whole(value, low=0):
    return type(value) is int and low <= value <= _INT64


def _label(value):
    return type(value) is str and 0 < len(value) <= 200 and value.isprintable()


def numbered(run_id, group):
    """The number a group's path names it by in this run, `<run_id>-<number>`; None when it is not named so."""
    if type(run_id) is not str or type(group) is not str or not group.startswith("/"):
        return None
    run, _, number = group.rpartition("/")[2].rpartition("-")
    return int(number) if run == run_id and _NUMBER.fullmatch(number) else None


class Unsettled(Exception):
    """A record nothing can be charged by. Carries a fixed code only."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class CallRecord:
    """One call, as it was settled. See the module."""

    task: str
    version: str  # the full commit
    run_id: str
    chunk: int | None  # the number of the call in its run, from 1: the one its order goes across with
    group: str | None  # the path of this call's own group
    ended: str  # returned | raised | stopped | not_started | unknown
    exit: str  # waited | not_waited | unsaid | not_exited | no_group
    cpu_us: int | None
    overlap_us: int | None
    wall_us: int | None

    @property
    def amiss(self):
        """Why this call is not settled, or None. Asked of the values as they are now, whoever made them."""
        if not (_label(self.task) and _label(self.run_id) and type(self.version) is str and _SHA.fullmatch(self.version)):
            return "unlabelled"
        if self.exit == "no_group":
            return "no_group"
        named = numbered(self.run_id, self.group)
        if named is not None and not _whole(self.chunk, 1):
            return "bad_chunk"
        if named is None or named != self.chunk:
            return "not_its_group"
        if self.exit != "waited":
            return self.exit if self.exit in ("not_waited", "not_exited") else "wait_unknown"
        if self.ended not in ENDED:
            return "end_unknown"
        if not (_whole(self.cpu_us) and _whole(self.wall_us)):
            return "usage_unknown"
        return None if _whole(self.overlap_us) and self.overlap_us <= self.cpu_us else "overlap_unknown"

    def text(self):
        """The record as one line of text, always the same for the same values: what a ledger can hold, and what one
        holds is compared with. To the letter: 1 is not True there, and 500000 not 500000.0, though each equals the
        other here."""
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))


class _Kept:
    def __init__(self, record, again):
        self.record, self.text, self.again, self.spent = record, record.text(), again, False


def issuing():
    """(what a supervisor's records are asked of, the way it adds one). They are apart (review 8215869520): whoever is
    given the first to ask cannot have a record of their own taken for one of the supervisor's - a copy of one that
    is spent among them. And one more of a group, or of a number, that was handed out before is kept, but never
    speaks for it: `handed_before`."""
    kept = []

    def issue(record):
        kept.append(_Kept(record, any(one.record.group == record.group or one.record.chunk == record.chunk for one in kept)
                          if record.group is not None else False))

    return Handed(kept), issue


class Handed:
    """The records one supervisor handed out, each as it was then. Made by `issuing`; it takes none itself."""

    def __init__(self, kept=()):
        self._kept = kept

    @property
    def records(self):
        """All of them, in the order of the calls."""
        return tuple(kept.record for kept in self._kept)

    def _own(self, record):
        """What is kept of this very record while it is as it was handed out, else None."""
        kept = next((kept for kept in self._kept if kept.record is record), None)
        try:
            return kept if kept is not None and record.text() == kept.text else None
        except Exception:  # noqa: BLE001 - altered into something that has no text
            return None

    def amiss(self, record):
        """Why nothing can be made of this record, or None: `not_handed_out` when it is none of these, or no longer
        as it was; else what the record says of itself; `handed_before` when its group or number had one already."""
        kept = self._own(record)
        return "not_handed_out" if kept is None else record.amiss or ("handed_before" if kept.again else None)

    def charged_us(self, record, own_us, children_us):
        """What the call cost, each time counted once: this process's own, its children's and the group's, less what
        the last two share. Parent 100, children 300, group 500, 200 of it the children's too: 700.

        `own_us` and `children_us` are what the two counts of this process rose by over this call. Raises `Unsettled`
        where the record is not settled, a count is none, or more is shared than the children's count rose by: there
        is no sum then, and none is made up. (The trial's account is the guard's, `trial_guard._Watch`; this is the
        same sum for one call, to be held against it.)"""
        if why := self.amiss(record):
            raise Unsettled(why)
        if not (_whole(own_us) and _whole(children_us)):
            raise Unsettled("usage_unknown")
        if record.overlap_us > children_us:
            raise Unsettled("overlap_unknown")
        total = own_us + children_us + record.cpu_us - record.overlap_us
        if not _whole(total):
            raise Unsettled("usage_unknown")
        return total

    def written(self, record, held):
        """The `written` that `LinuxOps.retire(path, written)` asks, for this record and no other group.

        It says True once at the most, and only when the record is this supervisor's, as it was handed out, and
        settled; the group asked about is the record's; what it used by its last reading is what the record says, no
        more and no less; and `held(record)` - the caller's, from its committed ledger - gives the very text of the
        record. The record is spent as the ledger is asked, whatever comes of it: asked again, by this function or
        by another made of the same record, the answer is no and the ledger is not asked. A failure of `held` is
        passed on: `retire` keeps the group then, and freezes. A no, too, freezes it - `amiss` can be asked before."""

        def told(path, used):
            kept = self._own(record)
            if kept is None or kept.spent or self.amiss(record) is not None or type(used) is not int:
                return False
            if (path, used) != (record.group, record.cpu_us):
                return False
            kept.spent = True
            said = held(record)
            return type(said) is str and said == kept.text and self._own(record) is kept

        return told
