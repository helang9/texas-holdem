from solvers.kuhn import benchmark


def test_kuhn():
    result = benchmark()
    assert abs(result["first_player_ev"] + 1 / 18) < 1e-5
    assert 0 <= result["exploitability"] < 0.0001
