"""CASH-08B: the two entries read their files from the frozen copy and name what they are really given.

Issue #1, plan 8183214286 (2). Temporary copies and books, made-up supervisors and clocks; the only trials and
timings that go are the fixtures' (`simulated_first_trial`, `simulated_timing`), and every answer of theirs says so.
"""

import hashlib
import os
import pathlib
from dataclasses import is_dataclass, replace

import pytest

from training import cash_trial, copy_evidence
from training.copy_evidence import Copy, Expected, Source
from training.group_supervisor import Supervised
from training.ledger_audit import Earlier
from training.start_evidence import Listing, Seen

from .test_cash_trial import SHA, Made, Watch

pytestmark = pytest.mark.usefixtures("stand_in_books", "stand_in_calls")  # `Made`'s stand-in plans and settling, as in test_cash_trial.py

FILES = {"training/cash_trial.py": b"the trial\n" * 30_000, "training/evaluation_run.py": b"the evaluation\n", "database/store.py": b"the store\n"}
sha = lambda data: hashlib.sha256(data).hexdigest()
FIRST, LATER = ("training/cash_trial.py", "database/store.py"), ("training/evaluation_run.py", "database/store.py")
SEEN = Seen(True, True, True, True, True, simulated=True)


def source(tmp_path, simulated=True, host=SEEN, name="copy", needed=(FIRST, LATER), version=SHA):
    root = tmp_path / name
    for path, data in FILES.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)
    return Source(Expected(((version, tuple((path, sha(data)) for path, data in FILES.items())),), needed), Copy(str(root), simulated), host)


def flip(one, path="database/store.py"):
    place = pathlib.Path(one.copy.root, path)
    data = bytearray(place.read_bytes())
    data[3] ^= 1
    place.write_bytes(bytes(data))


def rows(trials):
    return [(row[0], row[1], row[2], row[5]) for row in trials]


def used(ms=41_340_000):
    """A fixture's record of cash used, with where it would be looked up: the list takes none that says nothing of that."""
    return (Earlier("cash", "earlier", SHA, "old", ms, True, source="a fixture"),)


def went(made, evidence, history=None, **more):
    history = used() if history is None else history
    return made.run(chunk=(4, 180), measures={**made.measures(4), "history": history}, evaluating={**made.measures(180), "history": history},
                    evidence=evidence, **more)


# ------------------------------------------------------------------------------------------- the project's entry


class Untouched(Watch):
    """A supervisor that only notes that it was called (review 8186328298): no step is run."""

    def call(self, step, args, cpu_left, wall_left):
        self.calls.append("called")
        return Supervised("raised", None, True, 0)


WHAT = ["nothing", "a list that was complete", "a simulated copy", "a simulated host", "a simulated expectation",
        "all said to be the project's", "all said to be the project's, one file needed"]


@pytest.mark.parametrize("history", ["the project's own records", "a fixture's records"])
@pytest.mark.parametrize("what", WHAT)
def test_the_project_s_entry_begins_nothing_whatever_it_is_handed(tmp_path, what, history):
    """Missing material, a pass from before, simulated material - and material that says of itself that it is the
    project's: an expectation, a temporary copy and five marks set True are all a caller's to make (review
    8186328298). No source of the project's is verified apart from its caller, so nothing is registered, no
    supervisor called, no permit asked for - on the project's own records as on a fixture's."""
    made = Made(tmp_path)
    made.watch = tuple(Untouched(made.clock, run_id) for run_id in ("run-t", "run-e"))
    one = source(tmp_path)
    real = Source(one.expected, replace(one.copy, simulated=False), replace(SEEN, simulated=False))
    evidence, reason = {
        "nothing": (None, "both:no_evidence"),
        "a list that was complete": (Listing(True, True, (), (), None), "both:no_evidence"),
        "a simulated copy": (replace(real, copy=one.copy), "both:evidence:not_verified"),
        "a simulated host": (replace(real, host=SEEN), "both:evidence:not_verified"),
        "a simulated expectation": (replace(real, expected=replace(one.expected, simulated=True)), "both:evidence:not_verified"),
        "all said to be the project's": (real, "both:evidence:not_verified"),
        "all said to be the project's, one file needed": (
            replace(real, expected=replace(one.expected, needed=(("database/store.py",),) * 2)), "both:evidence:not_verified"),
    }[what]
    records = used()
    more = {} if history.startswith("the project's") else {"measures": {**made.measures(4), "history": records},
                                                           "evaluating": {**made.measures(180), "history": records}}
    found, trials = made.run(chunk=(4, 180), made_up=False, evidence=evidence, **more)
    assert (found.valid, found.report, found.made_up) == (False, None, False) and trials == [] and made.watch[0].calls == made.watch[1].calls == []
    assert found.reason == (reason if history.startswith("the project's") else found.reason) and found.reason.startswith(("both:", "training:")), found.reason


def test_nothing_is_named_as_a_verified_source_of_the_project_s():
    assert copy_evidence.VERIFIED == ()


# ------------------------------------------------------------------------------------------- the fixtures' entry


def test_with_41340000_ms_used_the_trial_with_its_files_read_goes_and_with_one_more_nothing_is_registered(tmp_path):
    (tmp_path / "fits").mkdir()
    made, one = Made(tmp_path / "fits"), source(tmp_path)
    found, trials = went(made, one)
    assert found.valid is True and found.made_up is True and found.report["scored"] is True
    assert rows(trials) == [("cash:a", "stopped", "", 4), ("cash:a-evaluation", "stopped", "", 180)] or [row[5] for row in trials] == [4, 180]
    (tmp_path / "short").mkdir()
    made = Made(tmp_path / "short")
    found, trials = went(made, one, history=used(41_340_001))
    assert (found.valid, found.report) == (False, None) and trials == [] and made.watch[0].calls == []
    assert found.reason.endswith(("share_exhausted", "share_short", "share_short_for_both")), found.reason


@pytest.mark.parametrize("what, reason", [
    ("a byte", "both:files:0:database/store.py:file_differs"), ("a file gone", "both:files:0:needed:database/store.py:not_loaded"),
    ("no copy", None), ("another parameter value", None), ("a file needed that no commit holds", None), ("the host not seen whole", None)])
def test_what_is_amiss_before_the_first_run_registers_nothing(tmp_path, what, reason):
    made, one, more = Made(tmp_path), source(tmp_path), {}
    if what == "a byte":
        flip(one)
    elif what == "a file gone":
        os.remove(os.path.join(one.copy.root, "database/store.py"))
    elif what == "no copy":
        one = replace(one, copy=Copy(str(tmp_path / "nowhere"), True))
    elif what == "another parameter value":
        more = {"value": 5001}
    elif what == "a file needed that no commit holds":
        one = replace(one, expected=replace(one.expected, needed=((*FIRST, "training/other.py"), LATER)))
    else:
        one = replace(one, host=replace(SEEN, group_exit=None))
    found, trials = went(made, one, **more)
    assert (found.valid, found.report) == (False, None) and trials == [] and made.watch[0].calls == made.watch[1].calls == [], found.reason
    assert reason is None or found.reason == reason, found.reason


def after_training(made, then):
    """`then()` once the training's one call has come back - before the entry has looked at anything again."""
    call = made.watch[0].call

    def called(*args):
        said = call(*args)
        then()
        return said

    made.watch[0].call = called


@pytest.mark.parametrize("what", ["a file of the evaluation's", "a file of the training's only", "the same bytes written again"])
def test_a_file_replaced_after_the_training_keeps_what_was_used_and_starts_no_evaluation(tmp_path, what):
    made, one = Made(tmp_path), source(tmp_path)
    path = "training/cash_trial.py" if what == "a file of the training's only" else "training/evaluation_run.py"
    after_training(made, (lambda: pathlib.Path(one.copy.root, path).write_bytes(FILES[path])) if what.startswith("the same") else (lambda: flip(one, path)))
    found, trials = went(made, one)
    assert (found.valid, found.report, found.reason) == (False, None, "training:copy_changed")
    assert len(trials) == 1 and trials[0][5] == 4 and trials[0][6] > 0 and made.watch[1].calls == []  # booked and kept; no permit after


def test_the_evaluation_s_files_are_read_whole_again_whatever_their_marks_say(tmp_path, monkeypatch):
    """The marks made blind: the bytes, read again before the evaluation, are what stops it."""
    made, one = Made(tmp_path), source(tmp_path)
    monkeypatch.setattr(copy_evidence, "light", lambda source: "the same")
    monkeypatch.setattr(cash_trial, "light", lambda source: "the same")
    after_training(made, lambda: flip(one, "training/evaluation_run.py"))
    found, trials = went(made, one)
    assert (found.valid, found.report, found.reason) == (False, None, "evaluation:copy_differs")
    assert len(trials) == 1 and trials[0][5] == 4 and trials[0][6] > 0 and made.watch[1].calls == []


SWAPS = ["the caller's expectation", "what the run lays its tables from", "two tables in another order", "the first table's deals turned round",
         "another snapshot at a seat", "another stream", "another seat tested",
         "a draw taken from the tested seat's stream", "the tested seat deciding by another snapshot", "the button where it was not"]
ACCOUNTS = "two seats settled to each other's accounts"
REALLY = [*SWAPS[-3:], ACCOUNTS]


def other_accounts(flow):
    """The table settles seats 0 and 1 to each other's accounts (review 8189376659): the plan it really writes by,
    changed where the table holds it; the seats, the stores and all that was noted of its making as they were."""
    plan = flow._books[0]
    seats = list(plan.seats)
    seats[0], seats[1] = (seats[0][0], seats[1][1]), (seats[1][0], seats[0][1])
    changed = replace(plan, seats=tuple(seats)) if is_dataclass(plan) else type(plan)(**{**vars(plan), "seats": tuple(seats)})
    flow._books = (changed, *flow._books[1:])


def really(flow, what):
    """What the table really plays from, changed, and all that was noted of its making left as it was (review
    8187398016): the agent that sits at the tested seat, and the table's own state."""
    if what == ACCOUNTS:
        return other_accounts(flow)
    agent = flow._deal.agents[flow._hero]
    if what.startswith("a draw"):
        agent._stream.random()
    elif what.startswith("the tested seat deciding"):
        name = next(iter(dict(agent.snapshot.params)))
        agent.snapshot = agent.snapshot.changed(name, agent.snapshot.get(name) + 1)
    else:
        flow._at["button"] = (flow._at["button"] + 1) % len(flow._lineup)


@pytest.mark.parametrize("what", SWAPS)
def test_the_evaluation_given_something_else_after_the_training_is_not_another_evaluation(tmp_path, what):
    """What the evaluation is held to was fixed, as the entry's own copy, before the training: a caller's
    expectation changed afterwards changes nothing - the trial goes as it was listed. The run it is handed, made to
    play something else - its tables in another order, a table's deals, a snapshot, a stream, the seat tested, all
    as the flows hold them that the hands are really taken from (review 8186328298) - is not begun: the
    training's use stays as it was, the evaluation is not registered, no permit, no report."""
    (tmp_path / "plain").mkdir()
    plain, rows_ = went(Made(tmp_path / "plain"), source(tmp_path / "plain"))
    made, one = Made(tmp_path), source(tmp_path)
    wanted = made.wanted()

    def swap():
        flows = made.evaluation._flows
        if what == "the caller's expectation":
            for end in wanted:
                wanted[end]["manifest"]["root"] = "another-root"
        elif what == "what the run lays its tables from":
            for run in made.evaluations.values():
                run._given[0]["root"] = "another-root"
                run._tables = run._flows = None
        elif what == "two tables in another order":
            flows[0], flows[1] = flows[1], flows[0]
        elif what == "the first table's deals turned round":
            flows[0]._seeds = tuple(reversed(flows[0]._seeds))
        elif what == "another snapshot at a seat":
            seats = list(flows[0]._lineup)
            seats[(flows[0]._hero + 1) % len(seats)] = seats[flows[0]._hero]
            flows[0]._lineup = tuple(seats)
        elif what == "another stream":
            flows[0]._streams = tuple(reversed(flows[0]._streams))
        elif what == "another seat tested":
            flows[0]._hero = (flows[0]._hero + 1) % len(flows[0]._lineup)
        else:
            built = flows[0].built
            really(flows[0], what)
            assert flows[0].built == built and flows[0]._streams == built["streams"]  # nothing of its making says so

    after_training(made, swap)
    found, trials = went(made, one, evaluation_expected=wanted)
    if what == "the caller's expectation":
        assert found.valid is True and [row[5] for row in trials] == [4, 180]
    else:
        assert plain.valid is True
        assert (found.valid, found.report, found.reason) == (False, None, "evaluation:inputs_changed"), found.reason
        assert len(trials) == 1 and trials[0][5:7] == rows_[0][5:7] and made.watch[1].calls == []  # the training's use, as it was


@pytest.mark.parametrize("where", ["a table not yet begun", "the table whose turn it is"])
@pytest.mark.parametrize("what", SWAPS[2:])
def test_the_evaluation_s_flows_changed_under_a_permit_get_no_further_permit(tmp_path, what, where):
    """The same, done as a call of the evaluation comes back: asked again before the next permit, it gets none."""
    made, one = Made(tmp_path), source(tmp_path)
    call, done = made.watch[1].call, []

    def called(*args):
        said = call(*args)
        if not done:
            done.append(1)
            flows = made.evaluation._flows
            at = 4 if where == "a table not yet begun" else made.evaluation.done  # (review 8187961024: each of them at either place)
            one = flows[at]
            if what == "two tables in another order":
                flows[at], flows[at + 1] = flows[at + 1], flows[at]
            elif what == "the first table's deals turned round":
                one._seeds = tuple(reversed(one._seeds))
            elif what == "another snapshot at a seat":
                seats = list(one._lineup)
                seats[(one._hero + 1) % len(seats)] = seats[one._hero]
                one._lineup = tuple(seats)
            elif what == "another stream":
                one._streams = tuple(reversed(one._streams))
            elif what == "another seat tested":
                one._hero = (one._hero + 1) % len(one._lineup)
            else:
                really(one, what)
        return said

    made.watch[1].call = called
    history = used()
    found, trials = made.run(chunk=(4, 7), measures={**made.measures(4), "history": history}, evaluating={**made.measures(7), "history": history},
                             evidence=one)
    assert (found.valid, found.report) == (False, None) and [row[5] for row in trials] == [4, 7], (found.reason, [row[5] for row in trials])
    assert made.watch[1].calls == [7]  # the one call that was under way; none after it


def test_the_files_are_not_read_whole_at_every_hand(tmp_path, monkeypatch):
    """Whole readings: once before the training, once before the evaluation - of each file, not one per hand."""
    made, one, read = Made(tmp_path), source(tmp_path), []
    real = copy_evidence._bytes
    monkeypatch.setattr(copy_evidence, "_bytes", lambda place: read.append(os.path.basename(place)) or real(place))
    found, trials = went(made, one)
    assert found.valid is True and [row[5] for row in trials] == [4, 180]
    assert sorted(read) == sorted(["cash_trial.py", "evaluation_run.py", "store.py"] * 2), read


# ------------------------------------------------------------------------------------------------ the T0 timing


def timed(tmp_path, evidence, at=None, then=None, **more):
    """The fixture's two arms (test_t0_timing.py), with `evidence`; `then(clock)` at the meter's `at`-th reading."""
    from .test_t0_timing import ran

    def before(clock, book):
        if at is not None:
            clock.shown[at] = lambda clock: then() or (clock.own, clock.kids)

    return ran(str(tmp_path / "t0.db"), before=before, evidence=evidence, **more)


def t0_source(tmp_path):
    from .test_t0_timing import SHA as timed_at

    return source(tmp_path, needed=(("training/cash_trial.py", "database/store.py"),) * 2, version=timed_at)


def test_the_two_arms_with_their_files_read_are_the_two_arms(tmp_path):
    (tmp_path / "plain").mkdir()
    wanted, rows_, *_ = timed(tmp_path / "plain", None)
    found, trials, *_ = timed(tmp_path, t0_source(tmp_path))
    assert wanted.valid is True and found.valid is True and found.made_up is True
    assert (found.nets, found.hands, found.difference) == (wanted.nets, wanted.hands, wanted.difference)
    assert [row[5] for row in trials] == [row[5] for row in rows_] == [2, 2]


@pytest.mark.parametrize("what", ["a byte", "a file gone", "the host not seen whole", "a list from before"])
def test_a_timing_whose_files_are_not_what_was_expected_registers_neither_arm(tmp_path, what):
    one = t0_source(tmp_path)
    if what == "a byte":
        flip(one)
    elif what == "a file gone":
        os.remove(os.path.join(one.copy.root, "database/store.py"))
    elif what == "the host not seen whole":
        one = replace(one, host=replace(SEEN, no_network=False))
    else:
        one = Listing(True, True, (), (), None)
    found, trials, watch, _ = timed(tmp_path, one)
    assert found.valid is False and trials == [] and watch[0].calls == watch[1].calls == [] and found.reason.startswith("both:"), found.reason


def test_the_project_s_timing_is_begun_by_no_evidence_at_all(tmp_path):
    """On the project's own records the speed share has no balance: nothing a caller hands in begins it."""
    one = t0_source(tmp_path)
    for evidence in (None, one, Source(one.expected, replace(one.copy, simulated=False), replace(SEEN, simulated=False))):
        found, trials, watch, _ = timed(tmp_path, evidence, made_up=False)
        assert (found.valid, found.made_up) == (False, False) and trials == [] and watch[0].calls == watch[1].calls == [], found.reason


def test_a_file_replaced_between_the_arms_keeps_arm_a_s_use_and_starts_no_arm_b(tmp_path):
    (tmp_path / "count").mkdir()
    _, _, _, clock = timed(tmp_path / "count", t0_source(tmp_path / "count"))
    seen = []
    for at in range(1, clock.counted + 1):  # at every reading of the meter in turn: wherever the file is replaced
        (tmp_path / str(at)).mkdir()
        one = t0_source(tmp_path / str(at))
        found, trials, watch, _ = timed(tmp_path / str(at), one, at=at, then=lambda one=one: flip(one))
        assert found.valid is False and not found.cost_ms, (at, found.reason)
        seen.append((len(trials), [row[5] for row in trials], len(watch[1].calls)))
        if trials and trials[0][5] == 2 and watch[1].calls == []:
            assert trials[0][6] > 0  # arm a played and booked; arm b given no hand
    assert (0, [], 0) in seen and any(hands[:1] == [2] and calls == 0 for _, hands, calls in seen), seen


def test_a_file_replaced_at_any_reading_of_the_trial_s_meter_leaves_no_valid_trial(tmp_path):
    """Wherever on the way a file of the copy is replaced - before the training, in it, between the runs, in the
    evaluation, on the way out: no report; and what was booked by then stays booked."""
    from .test_cash_trial import counted

    (tmp_path / "count").mkdir()
    read, more = counted(Made(tmp_path / "count"), (4, 180), used())
    whole, _ = Made(tmp_path / "count", name="again.db").run(chunk=(4, 180), evidence=source(tmp_path / "count"), **more)
    assert whole.valid is True and len(read) > 8
    seen = set()
    for at in sorted({*range(1, len(read) + 1, 9), *range(len(read) - 3, len(read) + 1)}):  # every ninth, and the last four
        (tmp_path / str(at)).mkdir()
        made, one = Made(tmp_path / str(at)), source(tmp_path / str(at))
        _, more = counted(made, (4, 180), used(), at=at, then=lambda one=one: flip(one))
        found, trials = made.run(chunk=(4, 180), evidence=one, **more)
        assert (found.valid, found.report) == (False, None), (at, found.reason)
        seen.add((len(trials), found.reason.split(":")[0]))
    assert (0, "both") in seen and any(count == 2 for count, _ in seen), seen


def test_streams_drawn_from_and_buttons_moved_by_the_hands_themselves_are_what_was_noted(tmp_path):
    """The control: 26 calls of the evaluation, each going on where the last one's hands left every stream, memory
    and button. Nothing but the run's own hands moved them, and the trial is whole."""
    made, one = Made(tmp_path), source(tmp_path)
    history = used()
    found, trials = made.run(chunk=(4, 7), measures={**made.measures(4), "history": history}, evaluating={**made.measures(7), "history": history},
                             evidence=one)
    assert found.valid is True and found.report is not None and [row[5] for row in trials] == [4, 180]
    assert made.watch[1].calls == [7] * 25 + [5]
    assert any(len(flow._hands) > 1 for flow in made.evaluation.flows) or len(made.evaluation.flows) == 180


@pytest.mark.parametrize("what", [None, *REALLY])
def test_hands_dealt_by_workers_and_taken_over_from_their_receipts_move_the_note_on_and_nothing_else_does(tmp_path, what):
    """The evaluation's hands dealt by workers, each on a run of its own made from an order, and taken over here
    receipt by receipt: this run's tables go on as the receipts' hands are dealt again on them, and the note with
    them - the trial is whole. A seat of this run's changed between two calls is found before the next begins."""
    from .test_chunk_handover import handed

    made, one = handed(tmp_path), source(tmp_path)
    call, done = made.watch[1].call, []

    def called(*args):
        said = call(*args)
        if what is not None and not done:
            done.append(1)
            really(made.evaluation._flows[4], what)
        return said

    made.watch[1].call = called
    history = used()
    found, trials = made.run(chunk=(4, 7), measures={**made.measures(4), "history": history}, evaluating={**made.measures(7), "history": history},
                             evidence=one)
    if what is None:
        assert found.valid is True and found.report is not None and [row[5] for row in trials] == [4, 180], found.reason
    else:
        assert (found.valid, found.report) == (False, None) and [row[5] for row in trials] == [4, 7], (found.reason, trials)
        assert len(done) == 1 and len([call for call in made.host.calls if call[0] == "start" and "/run-e-" in call[1]]) == 1


def test_all_the_tables_are_gone_through_once_a_call_and_only_the_one_whose_turn_it_is_at_each_permit(tmp_path, monkeypatch):
    """Review 8187961024 (P2): in a call of seven hands the last table - nowhere near its turn - is looked at once,
    when the call begins, not at each of the seven permits; in the whole trial once a call, and once when the
    evaluation is registered."""
    from training import cash_trial

    made, one = Made(tmp_path), source(tmp_path)
    seen, own = [], cash_trial._seated
    monkeypatch.setattr(cash_trial, "_seated", lambda flow: seen.append(flow) or own(flow))
    history = used()
    found, trials = made.run(chunk=(4, 7), measures={**made.measures(4), "history": history}, evaluating={**made.measures(7), "history": history},
                             evidence=one)
    assert found.valid is True and [row[5] for row in trials] == [4, 180] and made.watch[1].calls == [7] * 25 + [5]
    flows = made.evaluation._flows
    hands = [len(flow._hands) for flow in flows]
    looked = [sum(flow is one for flow in seen) for one in flows]
    # the last table: once when the evaluation is registered, once for each call that begins before its turn - 26
    # in all - and at its own hands (before each, after it, at its permit, and before and after its receipt is
    # taken over); not at each of the 180 permits
    # (and, since review 8190219840, before the training is registered and when its one call begins)
    assert 26 <= looked[-1] <= 3 + 26 + 5 * hands[-1], (looked[-1], hands[-1])
    # the first: when it is registered, when the first call begins, and at its own hands - whatever comes after it
    assert looked[0] <= 4 + 5 * hands[0], (looked[0], hands[0])
    assert sum(looked) < 180 * len(flows) // 4, sum(looked)


@pytest.mark.parametrize("chunk", [1, 7, 180])
def test_the_evaluation_cut_into_calls_of_one_hand_of_seven_or_whole_is_the_same_trial_through_workers(tmp_path, chunk):
    """The controls of review 8187961024: nothing changed, the hands dealt by workers and taken over receipt by
    receipt - a hand a call, seven, all at once: 4 + 180 hands and a report."""
    from .test_chunk_handover import handed

    made, one = handed(tmp_path), source(tmp_path)
    history = used()
    found, trials = made.run(chunk=(4, chunk), measures={**made.measures(4), "history": history},
                             evaluating={**made.measures(chunk), "history": history}, evidence=one)
    assert found.valid is True and found.report is not None and [row[5] for row in trials] == [4, 180], found.reason
    assert len([call for call in made.host.calls if call[0] == "start" and "/run-e-" in call[1]]) == -(-180 // chunk)


@pytest.mark.parametrize("what", ["lost", "the receipt before, again", "forged"])
def test_a_receipt_lost_out_of_order_or_not_what_is_dealt_again_ends_the_trial_with_the_files_read_too(tmp_path, what):
    """... and with the seats noted, a receipt that does not come, comes a second time or does not hold what this
    run deals again is what it was: no further call, no report, what was used stays, nothing started again."""
    from .test_chunk_handover import FORGED, handed, pack, unpack

    made, one = handed(tmp_path), source(tmp_path)
    host, heard = made.host, []

    def back(event):
        if len(host.receipts) != 3 or heard:  # the training's, the evaluation's first, and this one
            return event
        heard.append(event)
        if what == "lost":
            return ("lost",)
        if what == "the receipt before, again":
            return ("done", "returned", host.receipts[1])
        return ("done", "returned", pack(next(iter(FORGED.values()))(unpack(event[2]))))

    host.back = back
    history = used()
    found, trials = made.run(chunk=(4, 7), measures={**made.measures(4), "history": history}, evaluating={**made.measures(7), "history": history},
                             evidence=one)
    started = len([call for call in host.calls if call[0] == "start" and "/run-e-" in call[1]])
    assert (found.valid, found.report) == (False, None) and len(heard) == 1 and found.reason.startswith("evaluation:"), found.reason
    assert started == 2 and len(trials) == 2 and trials[0][5] == 4, (started, trials)
    again, _ = made.run(chunk=(4, 7), measures={**made.measures(4), "history": history}, evaluating={**made.measures(7), "history": history},
                        evidence=one)
    assert again.valid is False and len([call for call in host.calls if call[0] == "start" and "/run-e-" in call[1]]) == started


# ------------------------------------------------------------------------------- the training's seats (8188489259)


@pytest.mark.parametrize("what", REALLY)
def test_a_training_table_changed_before_the_entry_begins_nothing(tmp_path, what):
    """Review 8188489259: the tables are made, and one seat of the training's first really plays from something
    else - a draw taken, another snapshot, the button elsewhere - with all that was noted of its making as it was.
    Nothing is registered, no permit asked, no update and no report."""
    made, one = Made(tmp_path), source(tmp_path)
    assert made.training.prepared() is None
    flow = made.training.flows[0]
    built = flow.built
    really(flow, what)
    assert flow.built == built
    found, trials = went(made, one)
    assert (found.valid, found.report, found.update_text, found.reason) == (False, None, None, "training:inputs_changed"), found.reason
    assert trials == [] and made.watch[0].calls == made.watch[1].calls == []


@pytest.mark.parametrize("path", ["called here", "through workers"])
@pytest.mark.parametrize("what", [None, *REALLY])
def test_a_training_table_changed_after_the_first_hand_gets_no_second_call(tmp_path, what, path):
    """... and changed when the training's first call has come back - a table not yet dealt on: the one hand and
    what it used stay; no second call, no update, the evaluation not registered. Nothing changed, it is whole -
    called here or dealt by workers and taken over from their receipts."""
    from .test_chunk_handover import handed

    made, one = (Made(tmp_path) if path == "called here" else handed(tmp_path)), source(tmp_path)
    call, done = made.watch[0].call, []

    def called(*args):
        said = call(*args)
        if what is not None and not done:
            done.append(1)
            really(made.training._flows[1], what)
        return said

    made.watch[0].call = called
    history = used()
    found, trials = made.run(chunk=(1, 180), measures={**made.measures(1), "history": history},
                             evaluating={**made.measures(180), "history": history}, evidence=one)
    started = (lambda run: len(made.watch[0 if run == "run-t" else 1].calls)) if path == "called here" else \
        (lambda run: len([call for call in made.host.calls if call[0] == "start" and f"/{run}-" in call[1]]))
    if what is None:
        assert found.valid is True and found.report is not None and [row[5] for row in trials] == [4, 180], found.reason
        assert (started("run-t"), started("run-e")) == (4, 1)
    else:
        assert (found.valid, found.report, found.update_text) == (False, None, None) and found.reason.startswith("training:"), found.reason
        assert [row[5] for row in trials] == [1] and (started("run-t"), started("run-e")) == (1, 0), (trials, started("run-t"))


def test_the_evaluation_settling_to_other_accounts_after_the_training_is_not_begun(tmp_path):
    """Review 8189376659: the training done, the evaluation's first table would settle two seats to each other's
    accounts. The training's use stays; the evaluation is not registered, not called, and there is no report."""
    made, one = Made(tmp_path), source(tmp_path)
    after_training(made, lambda: other_accounts(made.evaluation._flows[0]))
    found, trials = went(made, one)
    assert (found.valid, found.report, found.reason) == (False, None, "evaluation:inputs_changed"), found.reason
    assert [row[5] for row in trials] == [4] and made.watch[1].calls == []


# ------------------------------------------------------------------- at the writing itself (review 8190219840)


def under_permit(watch, nth, change):
    """The supervisor's call, its permit wrapped: when the nth permit of this stage has been given, `change()` -
    after the hand was asked about and before it is dealt and written."""
    call, given = watch.call, []

    def called(step, args, *more):
        permit = args[-1]

        def asked(*said):
            answer = permit(*said)
            if answer is True:
                given.append(1)
                if len(given) == nth:
                    change()
            return answer

        return call(step, (*args[:-1], asked), *more)

    watch.call = called
    return given


@pytest.mark.parametrize("chunk", [1, 4])
def test_accounts_changed_when_the_permit_is_given_are_found_at_the_writing(tmp_path, chunk):
    """The first hand's permit given - and then the table's accounts are others. The permit and its use stay; the
    table settles nothing; no further permit, whatever the call's length; no update, no evaluation."""
    made, one = Made(tmp_path), source(tmp_path)
    given = under_permit(made.watch[0], 1, lambda: other_accounts(made.training._flows[0]))
    history = used()
    found, trials = made.run(chunk=(chunk, 2), measures={**made.measures(chunk), "history": history},
                             evaluating={**made.measures(2), "history": history}, evidence=one)
    assert (found.valid, found.report, found.update_text) == (False, None, None) and found.reason.startswith("training:"), found.reason
    assert len(given) == 1 and [row[5] for row in trials] == [1] and made.watch[1].calls == []
    assert made.training.flows[0].state != "settled" and made.training.flows[0].result is None


def test_accounts_changed_at_the_evaluation_s_second_permit_leave_its_table_unsettled(tmp_path):
    made, one = Made(tmp_path), source(tmp_path)
    given = under_permit(made.watch[1], 2, lambda: other_accounts(made.evaluation._flows[0]))
    history = used()
    found, trials = made.run(chunk=(4, 2), measures={**made.measures(4), "history": history},
                             evaluating={**made.measures(2), "history": history}, evidence=one)
    assert (found.valid, found.report) == (False, None) and found.reason.startswith("evaluation:"), found.reason
    assert len(given) == 2 and [row[5] for row in trials] == [4, 2]
    assert made.evaluation.flows[0].state != "settled" and made.evaluation.flows[0].result is None


# ------------------------------------------------------------------ the worker's own tables (review 8191179345)


def workers_runs(monkeypatch):
    """Every run a worker makes from its order, as it is made: the newest last. Nothing of it is changed here."""
    from training import chunk_handover

    seen, own = [], chunk_handover._run_of

    def made(order, opened):
        seen.append(own(order, opened))
        return seen[-1]

    monkeypatch.setattr(chunk_handover, "_run_of", made)
    return seen


@pytest.mark.parametrize("stage, nth, hands", [(0, 1, [1]), (1, 1, [4, 1]), (1, 2, [4, 2])])
def test_a_worker_s_table_changed_when_its_permit_is_given_settles_nothing_and_gets_no_further_permit(tmp_path, monkeypatch, stage, nth, hands):
    """The table that really writes when a call is handed over is the worker's, made from the order. Its accounts
    changed when a permit has been given - the order, the receipt and this end's tables as they were: the permit
    stays used, the table is not settled, no permit follows; no update or no report."""
    from .test_chunk_handover import handed

    made, one = handed(tmp_path), source(tmp_path)
    runs = workers_runs(monkeypatch)
    given = under_permit(made.watch[stage], nth, lambda: other_accounts(runs[-1].flows[0]))
    history = used()
    found, trials = made.run(chunk=(4, 2), measures={**made.measures(4), "history": history},
                             evaluating={**made.measures(2), "history": history}, evidence=one)
    assert (found.valid, found.report) == (False, None) and found.reason.startswith(("training:", "evaluation:")[stage]), found.reason
    assert len(given) == nth and [row[5] for row in trials] == hands and (stage == 1 or found.update_text is None)
    assert runs[-1].flows[0].state != "settled" and runs[-1].flows[0].result is None


def test_a_worker_s_tables_as_the_order_made_them_settle_as_before(tmp_path, monkeypatch):
    from .test_chunk_handover import handed

    made, one = handed(tmp_path), source(tmp_path)
    runs = workers_runs(monkeypatch)
    history = used()
    found, trials = made.run(chunk=(4, 7), measures={**made.measures(4), "history": history},
                             evaluating={**made.measures(7), "history": history}, evidence=one)
    assert found.valid is True and found.report is not None and [row[5] for row in trials] == [4, 180] and len(runs) == 27
    assert all(callable(getattr(flow, "_bound", None)) for run in runs for flow in run.flows)  # the tables gone on with too


# ------------------------------------------------------------------ what is sent (review 8191996874)


def other_plan(plan):
    """A plan anew, the same but that the accounts of seats 0 and 1 are each other's; the seats stay."""
    import dataclasses
    import types

    seats = list(plan.seats)
    (first, mine), (second, yours) = seats[0], seats[1]
    seats[0], seats[1] = type(seats[0])((first, yours)), type(seats[1])((second, mine))
    seats = type(plan.seats)(seats)
    if dataclasses.is_dataclass(plan):
        return dataclasses.replace(plan, seats=seats)
    return types.SimpleNamespace(**{**vars(plan), "seats": seats})


def evaluation_sent_otherwise(run, at=0):
    given = run._given
    plans = list(given[3])
    plans[at] = other_plan(plans[at])
    run._given = (*given[:3], type(given[3])(plans))


def training_sent_otherwise(run, at=1):
    import dataclasses

    scenarios = list(run._scenarios)
    scenarios[at] = dataclasses.replace(scenarios[at], plan=other_plan(scenarios[at].plan))
    run._scenarios = type(run._scenarios)(scenarios)


def at_return(watch, nth, change):
    """`change` is done when the watch's nth call has returned, before its answer is handed back."""
    real, count = watch.call, []

    def call(*args, **kwargs):
        answer = real(*args, **kwargs)
        count.append(1)
        if len(count) == nth:
            change()
        return answer

    watch.call = call
    return count


@pytest.mark.parametrize("end", ["trial", "parent"])
def test_an_evaluation_that_would_be_sent_with_other_accounts_before_the_entry_begins_nothing(tmp_path, end):
    from .test_chunk_handover import handed

    made, one = handed(tmp_path), source(tmp_path)
    assert made.training.prepared() is None and all(run.prepared() is None for run in made.evaluations.values())
    evaluation_sent_otherwise(made.evaluations[end])
    history = used()
    found, trials = made.run(chunk=(4, 2), measures={**made.measures(4), "history": history},
                             evaluating={**made.measures(2), "history": history}, evidence=one)
    assert (found.valid, found.report, found.update_text, found.reason) == (False, None, None, "evaluation:inputs_changed") and trials == []


@pytest.mark.parametrize("chunk, stage, nth, hands", [((4, 2), 0, 1, [4]), ((2, 2), 0, 2, [4]), ((4, 1), 1, 1, [4, 1])])
def test_an_evaluation_that_would_be_sent_with_other_accounts_later_gets_no_further_call(tmp_path, chunk, stage, nth, hands):
    from .test_chunk_handover import handed

    made, one = handed(tmp_path), source(tmp_path)
    at_return(made.watch[stage], nth, lambda: evaluation_sent_otherwise(made.evaluation))
    history = used()
    found, trials = made.run(chunk=chunk, measures={**made.measures(chunk[0]), "history": history},
                             evaluating={**made.measures(chunk[1]), "history": history}, evidence=one)
    assert (found.valid, found.report) == (False, None), found.reason
    assert found.reason.startswith("evaluation:" if stage else ("training:", "evaluation:")), found.reason
    assert [row[5] for row in trials] == hands


def test_a_training_that_would_be_sent_with_other_accounts_gets_no_further_call(tmp_path):
    from .test_chunk_handover import handed

    made, one = handed(tmp_path), source(tmp_path)
    at_return(made.watch[0], 1, lambda: training_sent_otherwise(made.training))
    history = used()
    found, trials = made.run(chunk=(1, 2), measures={**made.measures(1), "history": history},
                             evaluating={**made.measures(2), "history": history}, evidence=one)
    assert (found.valid, found.report, found.update_text) == (False, None, None) and found.reason.startswith("training:"), found.reason
    assert [row[5] for row in trials] == [1]


# ------------------------------------------------------------------ after the permit (review 8193721090)


def drawn_from(flow):
    """The stream the first seat really decides by, drawn from once more: nothing else of the table is other."""
    flow._deal.agents[0]._stream.random()


@pytest.mark.parametrize("path", ["called here", "through workers"])
@pytest.mark.parametrize("stage, hands", [(0, [1]), (1, [4, 1])])
def test_a_seat_s_stream_drawn_from_when_the_permit_is_given_deals_no_hand(tmp_path, monkeypatch, path, stage, hands):
    """The permit asked, the table as noted; given, and a seat's stream is then not where it was. The hand is not
    dealt from it: the permit stays used, no other follows, the table is not settled - called here, or at the
    worker's own table."""
    if path == "called here":
        made = Made(tmp_path)
        flow = lambda: (made.training, made.evaluation)[stage].flows[0]
    else:
        from .test_chunk_handover import handed

        made = handed(tmp_path)
        runs = workers_runs(monkeypatch)
        flow = lambda: runs[-1].flows[0]
    given = under_permit(made.watch[stage], 1, lambda: drawn_from(flow()))
    history = used()
    found, trials = made.run(chunk=(4, 2), measures={**made.measures(4), "history": history},
                             evaluating={**made.measures(2), "history": history}, evidence=source(tmp_path))
    assert (found.valid, found.report) == (False, None) and found.reason.startswith(("training:", "evaluation:")[stage]), found.reason
    assert len(given) == 1 and [row[5] for row in trials] == hands and (found.update_text is None) == (stage == 0)
    assert flow().state != "settled" and flow().result is None
