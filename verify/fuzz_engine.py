"""Engine-hardening checks the TLA+ model deliberately abstracts away.

The spec assumes well-typed int actions and says nothing about game length.
A submitted bot controls both, so check them on the real engine:

  malformed_actions  any payload a bot returns leaves the game well-formed
                     (all 5 camels on the track, int coordinates, no
                     exception escaping the action handler)
  bounded_game       a game ends soon after camelup.MAX_TURNS whatever the bots return
  run_game_survives  tournament_core.run_game completes with hostile bots

Prints one line per check: "<name> PASS" or "<name> FAIL <evidence>".
Exit code is 0; verify/run.sh compares the results to expectations.
"""
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from camelup import MAX_TURNS, GameState, apply_action  # noqa: E402
from playerinterface import PlayerInterface  # noqa: E402
from tournament_core import init_stats, run_game  # noqa: E402

# After the cap only rolls happen; every roll after the first round of the
# cap moves a camel >= 1, so 5 camels * 16 squares bounds the tail.
GAME_LENGTH_BOUND = MAX_TURNS + 5 + 5 * 16

# Payloads that are wrong in type or shape (well-typed illegal moves are
# covered by trace validation).
MALFORMED = [
    [1, 1.0, 5], [1, -1.0, 5], [1, True, 5], [1, 1, 5.0], [1, 1, True],
    [2, 1.0], [2, True], [3, 2.0], [4, 2.0], [3, True],
    [0.0], [True], [], [1], [1, 1], ["0"], None, "0", [1, 1, 5, 9],
    [[0]], [1, [1], 5], {0: 1}, [2, None], [3, "2"], [1, 1, 10 ** 30],
]


def well_formed(g):
    cells = [c for stack in g.camel_track for c in stack]
    if sorted(cells) != [0, 1, 2, 3, 4] or any(type(c) is not int for c in cells):
        return "camels on track: %r" % sorted(cells, key=str)
    for s, t in enumerate(g.trap_track):
        if t and (type(t[0]) is not int or t[0] not in (-1, 1)):
            return "trap of type %r on square %d" % (t[0], s)
    return None


def malformed_actions(trials=300):
    rng = random.Random(1)
    for i in range(trials):
        random.seed(i)
        g = GameState()
        bad = rng.choice(MALFORMED)
        bad_seat = rng.randrange(4)
        turn = 0
        try:
            while g.active_game and turn < 400:
                seat = turn % 4
                move = bad if (seat == bad_seat and rng.random() < 0.5) else [0]
                apply_action(g, move, seat, turn)
                turn += 1
                problem = well_formed(g)
                if problem:
                    return "FAIL payload %r -> %s (game %d, turn %d)" % (bad, problem, i, turn)
        except Exception as e:  # escaped apply_action: would abort run_game
            return "FAIL payload %r -> %s: %s escaped (game %d, turn %d)" % (
                bad, type(e).__name__, e, i, turn)
    return "PASS"


def bounded_game():
    random.seed(0)
    g = GameState()
    turn = 0
    while g.active_game and turn <= GAME_LENGTH_BOUND:
        apply_action(g, [2, 0], turn % 4, turn)  # four bots that never roll
        turn += 1
    if g.active_game:
        return "FAIL still running after %d turns (no turn cap)" % turn
    return "PASS ended at turn %d" % turn


class Hostile(PlayerInterface):
    """Returns a malformed payload aimed at the leading stack half the time."""
    def __init__(self, payload):
        self.payload = payload

    def move(self, player, g):
        if random.random() < 0.5:
            return [0]
        if isinstance(self.payload, list) and self.payload[:1] == [1] and len(self.payload) == 3:
            front = max(s for s, st in enumerate(g.camel_track) if st)
            return [1, self.payload[1], front + 1]
        return self.payload


def run_game_survives(games=60):
    names = ["h%d" % i for i in range(4)]
    stats = init_stats(names)
    seat_stats = [{"wins": 0, "games": 0, "coins_total": 0} for _ in range(4)]
    for i in range(games):
        random.seed(i)
        bots = [Hostile(MALFORMED[(i + k) % len(MALFORMED)]) for k in range(4)]
        try:
            run_game(bots, names, stats, seat_stats)
        except Exception as e:
            return "FAIL game %d: %s: %s" % (i, type(e).__name__, e)
    return "PASS"


if __name__ == "__main__":
    import io
    import contextlib
    for name, fn in [("malformed_actions", malformed_actions), ("bounded_game", bounded_game),
                     ("run_game_survives", run_game_survives)]:
        with contextlib.redirect_stdout(io.StringIO()):  # engine prints noise
            result = fn()
        print(name, result)
