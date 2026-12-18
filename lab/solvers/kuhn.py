import pyspiel


def benchmark(iterations: int = 10000) -> dict:
    if iterations < 1:
        raise ValueError("positive iterations required")
    game = pyspiel.load_game("kuhn_poker")
    solver = pyspiel.CFRPlusSolver(game)
    for _ in range(iterations):
        solver.evaluate_and_update_policy()
    avg = solver.average_policy()
    return {
        "iterations": iterations,
        "first_player_ev": pyspiel.expected_returns(
            game.new_initial_state(), avg, -1, True
        )[0],
        "exploitability": pyspiel.exploitability(game, avg),
    }


if __name__ == "__main__":
    print(benchmark())
