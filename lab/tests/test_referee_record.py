"""D02-04A: a referee's hand report turned into a checked audit record, in memory.

Cases from Issue #1, comment 8079227273. Button 0, blinds 100/200, rake 500
basis points capped at 600, no ante unless said. The reports below are
written out by hand, as `dataclasses.asdict` of the referee's report gives
them; virtual cents throughout.
"""

import copy

import pytest

from database.hand_record import dumps, loads, verify, verify_text
from database.referee_record import Conversion, audit_record
from engine.game_engine import Hand, Rules

from .test_hand_record import CASES, shuffled

RULES = Rules(100, 200, 0, 500, 600)
ANTE = Rules(100, 200, 25, 500, 600)

# 1. three seats of 1000; seat 0 raises all in to 1000 and the blinds fold: 800 back, 500 won, no flop, no rake
FOLDS = {
    "history": (
        (0, 1, "sb", 100, 100, 100), (0, 2, "bb", 200, 200, 300),
        (0, 0, "raise_to", 1000, 1000, 1300), (0, 1, "fold", 0, 100, 1300), (0, 2, "fold", 0, 200, 1300),
    ),
    "board": (), "rake": 0,
    "stacks": (1300, 900, 800), "awards": (500, 0, 0), "refunds": (800, 0, 0), "net": (300, -100, -200),
    "raise_opportunities": (1, 0, 0), "raises": (1, 0, 0),
}
# 2. two seats of 1000, ante 25 each; seat 0 (small blind) raises all in to 975 and seat 1 folds
HEADS_UP = {
    "history": (
        (0, 0, "ante", 25, 0, 25), (0, 1, "ante", 25, 0, 50),
        (0, 0, "sb", 100, 100, 150), (0, 1, "bb", 200, 200, 350),
        (0, 0, "raise_to", 875, 975, 1225), (0, 1, "fold", 0, 200, 1225),
    ),
    "board": (), "rake": 0,
    "stacks": (1225, 775), "awards": (450, 0), "refunds": (775, 0), "net": (225, -225),
    "raise_opportunities": (1, 0), "raises": (1, 0),
}
# 3. 500 against 50: the blinds alone, the big blind all in for 50, five cards dealt, 5 raked from a pot of 100
BLINDS = {
    "history": ((0, 0, "sb", 100, 100, 100), (0, 1, "bb", 50, 50, 150)),
    "board": ("Ks", "6s", "5h", "9h", "Jd"), "rake": 5,
    "stacks": (450, 95), "awards": (0, 95), "refunds": (50, 0), "net": (-50, 45),
    "raise_opportunities": (0, 0), "raises": (0, 0),
}
# a longer hand of #5's tests: a call, a check, a bet of 800 on the flop and a fold; rake 20
FLOP = {
    "history": (
        (0, 0, "sb", 100, 100, 100), (0, 1, "bb", 200, 200, 300),
        (0, 0, "call", 100, 200, 400), (0, 1, "check", 0, 200, 400),
        (1, 1, "raise_to", 800, 800, 1200), (1, 0, "fold", 0, 0, 1200),
    ),
    "board": ("Jh", "6c", "Js"), "rake": 20,
    "stacks": (800, 1180), "awards": (0, 380), "refunds": (0, 800), "net": (-200, 180),
    "raise_opportunities": (1, 2), "raises": (0, 1),  # seat 0 ends with 800 against a bet of 800: call or fold
}
OPENINGS = {
    "folds": (("t1", 7, [1000, 1000, 1000], 0, RULES, 1), FOLDS),
    "heads_up": (("t1", 8, [1000, 1000], 0, ANTE, 1), HEADS_UP),
    "blinds": (("t1", 9, [500, 50], 0, RULES, 9), BLINDS),
    "flop": (("t1", 10, [1000, 1000], 0, RULES, 42), FLOP),
}
NAMES = pytest.mark.parametrize("name", list(OPENINGS))


WRITTEN = object()


def convert(name, report=WRITTEN, **opening):
    """One conversion; whatever is given must come back unchanged."""
    given, written = OPENINGS[name]
    fields = dict(zip(("table", "hand_no", "stacks", "button", "rules", "seed"), given))
    fields.update(opening)
    report = copy.deepcopy(written) if report is WRITTEN else report
    kept = copy.deepcopy((fields, report))
    found = audit_record(report=report, **fields)
    assert (fields, report) == kept
    return found


def changed(name, **items):
    return {**copy.deepcopy(OPENINGS[name][1]), **items}


def lines(name, edit):
    history = [list(line) for line in OPENINGS[name][1]["history"]]
    edit(history)
    return changed(name, history=tuple(tuple(line) for line in history))


def refused(found, code, path):
    assert found == Conversion(False, code, path) and found.record is None


# ---------------------------------------------------------------- acceptance


@NAMES
def test_a_true_report_gives_a_record_that_passes_the_replay(name):
    found = convert(name)
    assert found.ok and (found.code, found.path) == ("ok", "")
    record = found.record
    assert verify(record).ok and verify_text(dumps(record)).ok
    given, report = OPENINGS[name]
    assert (record["table"], record["hand_no"], record["stacks"], record["button"], record["seed"]) == (
        given[0], given[1], given[2], given[3], given[5])
    assert record["deck"] == shuffled(given[5])
    assert record["board"] == list(report["board"]) and record["rake"] == report["rake"]
    assert [row["stack_after"] for row in record["seats"]] == list(report["stacks"])
    assert [row["won"] for row in record["seats"]] == list(report["awards"])
    assert [row["refunded"] for row in record["seats"]] == list(report["refunds"])
    assert len(record["forced"]) + len(record["actions"]) == len(report["history"])


@NAMES
def test_the_same_inputs_give_the_same_text_twice(name):
    first, second = dumps(convert(name).record), dumps(convert(name).record)
    assert first == second and loads(first) == convert(name).record


def test_the_records_of_the_older_tests_are_the_ones_made_here():
    for name, case in (("folds", "raise_and_folds"), ("flop", "flop_bet_and_fold"), ("blinds", "blinds_only_all_in")):
        record = convert(name).record
        for key in ("forced", "actions", "board", "seats", "rake"):
            assert record[key] == CASES[case][key]


def test_the_ante_hand_as_the_task_gives_it():
    record = convert("heads_up").record
    assert record["rules"] == {"sb": 100, "bb": 200, "ante": 25, "rake_bps": 500, "cap": 600}
    assert [step["action"] for step in record["forced"]] == ["ante", "ante", "sb", "bb"]
    assert record["actions"][0] == {"street": 0, "seat": 0, "action": "raise_to", "target": 975, "amount": 875,
                                    "street_total": 975, "pot": 1225}
    assert [(row["contributed"], row["refunded"], row["won"], row["stack_after"]) for row in record["seats"]] == [
        (1000, 775, 450, 1225), (225, 0, 0, 775)]


def test_lists_in_place_of_tuples_are_read_the_same():
    as_lists = {key: [list(line) for line in value] if key == "history" else list(value) if type(value) is tuple
                else value for key, value in FOLDS.items()}
    assert convert("folds", report=as_lists).record == convert("folds").record


# ------------------------------------------------- the seed is given, not found


def test_a_hand_without_a_flop_reads_the_same_under_another_seed():
    """The nine items are the same; the two records differ in the seed and the deck and in nothing else."""
    one, two = convert("folds"), convert("folds", seed=2)
    assert one.ok and two.ok and verify(one.record).ok and verify(two.record).ok
    differing = sorted(key for key in one.record if one.record[key] != two.record[key])
    assert differing == ["deck", "seed"]
    assert (one.record["deck"], two.record["deck"]) == (shuffled(1), shuffled(2))


def test_a_hand_with_a_board_does_not_pass_under_another_seed():
    refused(convert("flop", seed=43), "result_mismatch", "report.board[0]")
    refused(convert("blinds", seed=10), "result_mismatch", "report.board[0]")


@pytest.mark.parametrize("seed, code", [(None, "bad_type"), (True, "bad_type"), ("1", "bad_type"), (1.0, "bad_type"),
                                        (-1, "bad_value")])
def test_without_the_seed_dealt_from_nothing_is_made(seed, code):
    refused(convert("folds", seed=seed), code, "seed")


# ------------------------------------------------------------ the opening


OPENING_FAULTS = [
    ({"table": 7}, "bad_type", "table"),
    ({"hand_no": True}, "bad_type", "hand_no"),
    ({"hand_no": -1}, "bad_value", "hand_no"),
    ({"stacks": 1000}, "bad_type", "stacks"),
    ({"stacks": [1000, True, 1000]}, "bad_type", "stacks[1]"),
    ({"stacks": [1000, 1000, 0]}, "invalid_table", "stacks[2]"),
    ({"stacks": [1000] * 10}, "invalid_table", "stacks"),
    ({"stacks": [1000]}, "invalid_table", "stacks"),
    ({"button": False}, "bad_type", "button"),
    ({"button": 3}, "invalid_table", "button"),
    ({"rules": {"sb": 100, "bb": 200, "ante": 0, "rake_bps": 500, "cap": 600}}, "bad_type", "rules"),
    ({"rules": None}, "bad_type", "rules"),
]


@pytest.mark.parametrize("opening, code, path", OPENING_FAULTS, ids=[str(n) for n in range(len(OPENING_FAULTS))])
def test_an_opening_that_cannot_be_dealt(opening, code, path):
    refused(convert("folds", **opening), code, path)


def test_rules_changed_behind_their_own_check_are_checked_again():
    bent = Rules(100, 200, 0, 500, 600)
    object.__setattr__(bent, "cap", True)
    refused(convert("folds", rules=bent), "invalid_rules", "rules")


def test_other_rules_or_another_table_are_another_hand():
    refused(convert("folds", rules=ANTE), "forced_mismatch", "report.history[0].seat")
    refused(convert("folds", stacks=[1000, 1000, 999]), "result_mismatch", "report.stacks[2]")
    refused(convert("folds", button=1), "forced_mismatch", "report.history[0].seat")
    refused(convert("heads_up", rules=RULES), "forced_mismatch", "report.history[0].action")


# ------------------------------------------------------------ the nine items


@pytest.mark.parametrize("name", list(FOLDS))
def test_each_of_the_nine_items_must_be_there(name):
    report = changed("folds")
    del report[name]
    refused(convert("folds", report=report), "missing_field", f"report.{name}")


def test_a_tenth_item_or_another_kind_of_report():
    refused(convert("folds", report=changed("folds", holes=())), "unknown_field", "report")
    for report in (None, [], "report", tuple(FOLDS.items())):
        refused(convert("folds", report=report), "bad_type", "report")


PLACES = [
    (lambda r: r.update(rake=False), "report.rake"),
    (lambda r: r.update(stacks=(1300, 900, True)), "report.stacks[2]"),
    (lambda r: r.update(awards=(500, False, 0)), "report.awards[1]"),
    (lambda r: r.update(refunds=(800, 0, False)), "report.refunds[2]"),
    (lambda r: r.update(net=(300, -100, -200.0)), "report.net[2]"),
    (lambda r: r.update(raise_opportunities=(True, 0, 0)), "report.raise_opportunities[0]"),
    (lambda r: r.update(raises=(True, 0, 0)), "report.raises[0]"),
    (lambda r: r.update(board=(7,)), "report.board[0]"),
    (lambda r: r.update(board="KsQs"), "report.board"),
    (lambda r: r.update(history=None), "report.history"),
    (lambda r: r.update(stacks=None), "report.stacks"),
]


@pytest.mark.parametrize("edit, path", PLACES, ids=[path for _, path in PLACES])
def test_a_truth_value_or_another_kind_where_a_whole_number_belongs(edit, path):
    report = changed("folds")
    edit(report)
    refused(convert("folds", report=report), "bad_type", path)


@pytest.mark.parametrize("index, field", [(0, "street"), (1, "seat"), (2, "amount"), (3, "street_total"), (4, "pot")])
def test_a_truth_value_in_a_line_of_the_history(index, field):
    position = {"street": 0, "seat": 1, "amount": 3, "street_total": 4, "pot": 5}[field]
    report = lines("folds", lambda h: h[index].__setitem__(position, bool(h[index][position])))
    refused(convert("folds", report=report), "bad_type", f"report.history[{index}].{field}")


def test_lines_and_rows_of_the_wrong_length_or_an_unknown_action():
    refused(convert("folds", report=lines("folds", lambda h: h[2].append(0))), "bad_value", "report.history[2]")
    refused(convert("folds", report=lines("folds", lambda h: h[2].pop())), "bad_value", "report.history[2]")
    refused(convert("folds", report=changed("folds", raises=(1, 0))), "bad_value", "report.raises")
    refused(convert("folds", report=changed("folds", net=(300, -100, -200, 0))), "bad_value", "report.net")
    refused(convert("folds", report=lines("folds", lambda h: h[3].__setitem__(2, "muck"))), "bad_value",
            "report.history[3].action")
    refused(convert("folds", report=lines("folds", lambda h: h[3].__setitem__(2, None))), "bad_type",
            "report.history[3].action")


# ------------------------------------------------------------- the history


def test_forced_bets_out_of_the_engines_order():
    def swap(h):
        h[0], h[1] = h[1], h[0]

    refused(convert("folds", report=lines("folds", swap)), "forced_mismatch", "report.history[0].seat")

    def blinds_first(h):
        h[0], h[2] = h[2], h[0]  # the small blind before the antes

    refused(convert("heads_up", report=lines("heads_up", blinds_first)), "forced_mismatch",
            "report.history[0].action")

    def antes_swapped(h):
        h[0], h[1] = h[1], h[0]

    refused(convert("heads_up", report=lines("heads_up", antes_swapped)), "forced_mismatch", "report.history[0].seat")


def test_forced_bets_missing_added_or_of_another_size():
    refused(convert("blinds", report=lines("blinds", lambda h: h.pop())), "forced_mismatch", "report.history[1]")
    refused(convert("blinds", report=lines("blinds", lambda h: h[1].__setitem__(3, 200))), "forced_mismatch",
            "report.history[1].amount")
    refused(convert("folds", report=lines("folds", lambda h: h.insert(2, [0, 0, "ante", 0, 0, 300]))),
            "forced_after_prefix", "report.history[2].action")
    refused(convert("folds", report=lines("folds", lambda h: h.pop(0))), "forced_mismatch", "report.history[0].seat")


def test_an_action_left_out_in_the_middle_or_at_the_end():
    refused(convert("folds", report=lines("folds", lambda h: h.pop(3))), "wrong_actor", "report.history[3].seat")
    refused(convert("folds", report=lines("folds", lambda h: h.pop())), "not_finished", "report.history[4]")
    refused(convert("flop", report=lines("flop", lambda h: h.pop(3))), "wrong_street", "report.history[3].street")
    refused(convert("flop", report=lines("flop", lambda h: h.pop(2))), "wrong_actor", "report.history[2].seat")


def test_a_line_after_the_hand_is_over():
    refused(convert("folds", report=lines("folds", lambda h: h.append([0, 0, "check", 0, 1000, 1300]))),
            "action_after_end", "report.history[5]")
    refused(convert("blinds", report=lines("blinds", lambda h: h.append([0, 0, "call", 0, 100, 150]))),
            "action_after_end", "report.history[2]")
    refused(convert("blinds", report=lines("blinds", lambda h: h.append([0, 0, "sb", 100, 100, 100]))),
            "action_after_end", "report.history[2]")


def test_lines_that_the_engine_does_not_play_that_way():
    refused(convert("flop", report=lines("flop", lambda h: h[4].__setitem__(0, 0))), "wrong_street",
            "report.history[4].street")
    refused(convert("flop", report=lines("flop", lambda h: h[3].__setitem__(2, "call"))), "illegal_action",
            "report.history[3]")
    refused(convert("flop", report=lines("flop", lambda h: h[4].__setitem__(4, 100))), "illegal_action",
            "report.history[4]")  # a bet of 100 where the least is 200
    refused(convert("flop", report=lines("flop", lambda h: h[4].__setitem__(3, 801))), "history_mismatch",
            "report.history[4].amount")
    refused(convert("flop", report=lines("flop", lambda h: h[2].__setitem__(5, 401))), "history_mismatch",
            "report.history[2].pot")
    refused(convert("folds", report=lines("folds", lambda h: h[3].__setitem__(4, 0))), "history_mismatch",
            "report.history[3].street_total")


def test_only_the_street_total_of_a_raise_is_its_target():
    """A call whose line carries another total is not replayed as a raise to that total."""
    refused(convert("flop", report=lines("flop", lambda h: h[2].__setitem__(4, 400))), "history_mismatch",
            "report.history[2].street_total")


# -------------------------------------------------------------- the result


RESULTS = [
    ({"raise_opportunities": (1, 1)}, "report.raise_opportunities[1]", "flop"),
    ({"raise_opportunities": (2, 2)}, "report.raise_opportunities[0]", "flop"),
    ({"raises": (1, 1)}, "report.raises[0]", "flop"),
    ({"raises": (0, 0)}, "report.raises[1]", "flop"),
    ({"rake": 19}, "report.rake", "flop"),
    ({"board": ("Jh", "6c")}, "report.board[2]", "flop"),
    ({"board": ("Jh", "6c", "Js", "2d")}, "report.board[3]", "flop"),
    ({"board": ("Jh", "6c", "Jd")}, "report.board[2]", "flop"),
    ({"net": (-200, 181)}, "report.net[1]", "flop"),
    ({"refunds": (0, 799)}, "report.refunds[1]", "flop"),
]


@pytest.mark.parametrize("items, path, name", [r for r in RESULTS if r[2] == "flop"],
                         ids=[r[1] for r in RESULTS if r[2] == "flop"])
def test_one_item_of_the_result_changed_by_itself(items, path, name):
    refused(convert(name, report=changed(name, **items)), "result_mismatch", path)


def test_the_raise_counts_of_each_example_changed_alone():
    refused(convert("folds", report=changed("folds", raise_opportunities=(1, 1, 0))), "result_mismatch",
            "report.raise_opportunities[1]")  # seat 1 could only call or fold: all in for less than the price
    refused(convert("folds", report=changed("folds", raise_opportunities=(0, 0, 0))), "result_mismatch",
            "report.raise_opportunities[0]")
    refused(convert("heads_up", report=changed("heads_up", raise_opportunities=(1, 1))), "result_mismatch",
            "report.raise_opportunities[1]")
    refused(convert("blinds", report=changed("blinds", raise_opportunities=(1, 0))), "result_mismatch",
            "report.raise_opportunities[0]")
    refused(convert("blinds", report=changed("blinds", raises=(0, 1))), "result_mismatch", "report.raises[1]")


def test_one_cent_paid_to_the_wrong_seat_while_the_total_still_balances():
    report = changed("flop", stacks=(801, 1179), awards=(1, 379), net=(-199, 179))  # 1981 + rake 20 = 2000 still
    assert sum(report["stacks"]) + report["rake"] == 2000 and sum(report["net"]) == -report["rake"]
    refused(convert("flop", report=report), "result_mismatch", "report.stacks[0]")
    report = changed("folds", stacks=(1299, 901, 800), awards=(499, 1, 0), net=(299, -99, -200))
    assert sum(report["stacks"]) == 3000
    refused(convert("folds", report=report), "result_mismatch", "report.stacks[0]")
    report = changed("blinds", awards=(1, 94), refunds=(49, 0))  # the stacks left as they were
    refused(convert("blinds", report=report), "result_mismatch", "report.awards[0]")


# ------------------------------------------------------- what a refusal holds


def every_refusal():
    yield convert("folds", seed=None)
    yield convert("flop", seed=43)
    yield convert("flop", report=changed("flop", rake=19))
    yield convert("flop", report=lines("flop", lambda h: h[4].__setitem__(3, 801)))
    yield convert("folds", report=changed("folds", holes=("As", "Ah")))
    yield convert("folds", stacks=[1000, 1000, 987654])
    yield convert("folds", report=lines("folds", lambda h: h[3].__setitem__(2, "muck")))
    yield convert("blinds", report=changed("blinds", board=("Ks", "6s", "5h", "9h", "Qd")))


def test_a_refusal_names_a_place_and_quotes_nothing():
    for found in every_refusal():
        assert not found.ok and found.record is None
        text = repr(found) + str(found)
        for value in ("987654", "801", "muck", "holes", "As", "Qd", "Ks", "43", "19", *shuffled(43)[:9]):
            assert value not in text
        assert set(found.path) <= set("abcdefghijklmnopqrstuvwxyz_.[]0123456789")
        assert found.code.replace("_", "").isalpha()


def test_a_record_that_passed_is_not_printed_with_its_result():
    found = convert("flop")
    text = repr(found) + str(found)
    assert "seed" not in text and "deck" not in text and shuffled(42)[0] not in text
    assert found.record["seed"] == 42 and found.record["deck"] == shuffled(42)


def test_nothing_is_kept_between_calls_and_no_file_is_touched(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    first = convert("flop").record
    refused(convert("flop", report=changed("flop", rake=19)), "result_mismatch", "report.rake")
    second = convert("flop").record
    assert first == second and first is not second
    first["rake"] = 0  # the caller's copy: the next conversion is not touched by it
    assert convert("flop").record["rake"] == 20
    assert list(tmp_path.iterdir()) == []


def played(stacks, seed, rules, moves, button=0):
    """A report made the referee's way on the engine: raise chances counted before each voluntary action."""
    hand, could, did = Hand(list(stacks), button, seed, rules), [0] * len(stacks), [0] * len(stacks)
    for seat, action, *target in moves:
        could[seat] += hand.legal().minimum is not None
        hand.act(seat, action, *target)
        did[seat] += action == "raise_to"
    return {"history": tuple(hand.history), "board": hand.board, "rake": hand.rake,
            "stacks": tuple(hand.stacks), "awards": tuple(hand.awards), "refunds": tuple(hand.refunds),
            "net": tuple(a - b for a, b in zip(hand.stacks, hand.start)),
            "raise_opportunities": tuple(could), "raises": tuple(did)}


def test_the_report_of_an_engine_hand_is_the_one_written_by_hand():
    assert played([1000] * 3, 1, RULES, [(0, "raise_to", 1000), (1, "fold"), (2, "fold")]) == FOLDS
    assert played([1000] * 3, 2, RULES, [(0, "raise_to", 1000), (1, "fold"), (2, "fold")]) == FOLDS
    assert played([1000] * 2, 1, ANTE, [(0, "raise_to", 975), (1, "fold")]) == HEADS_UP
    assert played([500, 50], 9, RULES, []) == BLINDS
    assert played([1000] * 2, 42, RULES, [(0, "call"), (1, "check"), (1, "raise_to", 800), (0, "fold")]) == FLOP
    assert played([1000] * 3, 1, RULES, [(2, "raise_to", 1000), (0, "fold"), (1, "fold")], button=2) == BUTTON_TWO


# ------------------------------------------ first review (comment 8080333947)

# three seats of 1000 with the button at seat 2: seat 0 is the small blind, seat 1 the big, seat 2 acts first
BUTTON_TWO = {
    "history": (
        (0, 0, "sb", 100, 100, 100), (0, 1, "bb", 200, 200, 300),
        (0, 2, "raise_to", 1000, 1000, 1300), (0, 0, "fold", 0, 100, 1300), (0, 1, "fold", 0, 200, 1300),
    ),
    "board": (), "rake": 0,
    "stacks": (900, 800, 1300), "awards": (0, 0, 500), "refunds": (0, 0, 800), "net": (-100, -200, 300),
    "raise_opportunities": (0, 0, 1), "raises": (0, 0, 1),
}


def test_the_button_and_the_stacks_are_named_apart():
    found = convert("folds", report=copy.deepcopy(BUTTON_TWO), button=2)
    assert found.ok and found.record["button"] == 2 and verify_text(dumps(found.record)).ok
    refused(convert("folds", report=copy.deepcopy(BUTTON_TWO), button=3), "invalid_table", "button")
    refused(convert("folds", stacks=[1000, 1000, 0]), "invalid_table", "stacks[2]")
    refused(convert("folds", stacks=[1000]), "invalid_table", "stacks")
    refused(convert("folds", stacks=[0], button=5), "invalid_table", "stacks")  # too few seats comes first


SPLIT = chr(0xD83D) + chr(0xDE00)  # two halves that the text would join into one character
WHOLE = chr(0x1F600)


def round_trip(found):
    assert found.ok
    text = dumps(found.record)
    assert loads(text) == found.record and verify_text(text).ok
    return text


def test_a_table_name_the_text_would_turn_into_another_is_refused():
    assert SPLIT != WHOLE and len(SPLIT) == 2 and len(WHOLE) == 1
    refused(convert("folds", table=SPLIT), "unwritable", "table")
    refused(convert("folds", table="t" + SPLIT + "1"), "unwritable", "table")
    texts = {name: round_trip(convert("folds", table=name)) for name in (WHOLE, "一号桌", "t1", "", "é\"\\\n")}
    assert len(set(texts.values())) == len(texts)
    assert loads(texts[WHOLE])["table"] == WHOLE and loads(texts["一号桌"])["table"] == "一号桌"


LONGEST = 10 ** 4300 - 1  # 4300 digits: the longest whole number the text can hold
TOO_LONG = 10 ** 4300


def test_a_number_too_long_for_the_text_is_refused_where_it_stands():
    refused(convert("folds", hand_no=TOO_LONG), "unwritable", "hand_no")
    refused(convert("folds", seed=TOO_LONG), "unwritable", "seed")
    refused(convert("folds", stacks=[1000, 1000, TOO_LONG]), "unwritable", "stacks[2]")
    assert loads(round_trip(convert("folds", hand_no=LONGEST)))["hand_no"] == LONGEST
    assert loads(round_trip(convert("folds", seed=LONGEST)))["seed"] == LONGEST


def all_in_blinds(chips):
    """Two seats of `chips` with both blinds `chips`: the two forced bets put everything in."""
    rules = Rules(chips, chips, 0, 500, 600)
    return {"stacks": [chips, chips], "rules": rules, "seed": 1, "report": played([chips, chips], 1, rules, [])}


def test_a_figure_the_hand_itself_makes_too_long_is_refused_at_its_first_place():
    half = 5 * 10 ** 4299  # 4300 digits and writable; the pot after the second blind is 10 ** 4300
    how = all_in_blinds(half)
    assert how["report"]["history"][1][5] == TOO_LONG and len(how["report"]["board"]) == 5
    refused(convert("heads_up", **how), "unwritable", "report.history[1].pot")
    below = all_in_blinds(4 * 10 ** 4299)  # the pot is 8 * 10 ** 4299: still 4300 digits
    record = loads(round_trip(convert("heads_up", **below)))
    assert record["forced"][1]["pot"] == 8 * 10 ** 4299 and record["rake"] == 600


def test_the_number_limit_of_the_interpreter_is_left_as_it_was():
    import sys

    before = sys.get_int_max_str_digits()
    refused(convert("folds", seed=TOO_LONG), "unwritable", "seed")
    round_trip(convert("folds", seed=LONGEST))
    assert sys.get_int_max_str_digits() == before == 4300


def mend(report, index, position, value):
    history = [list(line) for line in report["history"]]
    history[index][position] = value
    return {**report, "history": tuple(tuple(line) for line in history)}


def test_the_earlier_difference_is_named_before_a_later_wrong_kind():
    report = mend(mend(changed("folds"), 2, 5, 1301), 3, 3, False)
    refused(convert("folds", report=report), "history_mismatch", "report.history[2].pot")
    report = mend(report, 2, 5, 1300)
    refused(convert("folds", report=report), "bad_type", "report.history[3].amount")
    assert convert("folds", report=mend(report, 3, 3, 0)).ok

    report = {**mend(changed("folds"), 2, 5, 1301), "raises": (True, 0, 0)}
    refused(convert("folds", report=report), "history_mismatch", "report.history[2].pot")
    report = mend(report, 2, 5, 1300)
    refused(convert("folds", report=report), "bad_type", "report.raises[0]")
    assert convert("folds", report={**report, "raises": (1, 0, 0)}).ok


def test_the_first_forced_bet_is_named_before_a_wrong_kind_in_the_second():
    report = mend(mend(changed("folds"), 0, 5, 101), 1, 5, True)
    refused(convert("folds", report=report), "forced_mismatch", "report.history[0].pot")
    report = mend(report, 0, 5, 100)
    refused(convert("folds", report=report), "bad_type", "report.history[1].pot")
    assert convert("folds", report=mend(report, 1, 5, 300)).ok


def test_the_result_is_read_in_its_own_order_too():
    report = changed("flop", stacks=(801, 1180), rake=False)
    refused(convert("flop", report=report), "result_mismatch", "report.stacks[0]")
    report = changed("flop", board=("Jh", "6c", 7), rake=19)
    refused(convert("flop", report=report), "bad_type", "report.board[2]")
    report = changed("flop", awards=(0, 380.0), raises=(0, 2))
    refused(convert("flop", report=report), "bad_type", "report.awards[1]")
    report = changed("flop", net=(-200, 181), raises=None)
    refused(convert("flop", report=report), "result_mismatch", "report.net[1]")
