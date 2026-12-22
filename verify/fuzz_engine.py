"""Engine-hardening checks the TLA+ model deliberately abstracts away.

The spec assumes well-typed int actions and says nothing about game length or
hostile in-process bots. A submitted bot controls all of these, so check them
on the real engine and sandbox:

  malformed_actions  any payload a bot returns leaves the game well-formed
                     (all 5 camels on the track, int coordinates, no
                     exception escaping the action handler, no custom __index__)
  bounded_game       a game ends soon after camelup.MAX_TURNS whatever the bots return
  run_game_survives  tournament_core.run_game completes with hostile bots
  rng_isolation      bots calling random.seed() cannot steer dice or seating
  sandbox_hardening  lambda/sandbox blocks getattr dunder escapes, engine module
                     tampering, timeout swallowing, and BaseException crashes

Prints one line per check: "<name> PASS" or "<name> FAIL <evidence>".
Exit code is 0; verify/run.py compares the results to expectations.
"""
import os
import random
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "lambda"))

import camelup  # noqa: E402
from camelup import MAX_TURNS, GameState, apply_action, player_view  # noqa: E402
from playerinterface import PlayerInterface  # noqa: E402
from sandbox import TimedBot, load_bot_class, validate_bot_source  # noqa: E402
from tournament_core import init_stats, run_game  # noqa: E402

# After the cap only rolls happen; every roll after the first round of the
# cap moves a camel >= 1, so 5 camels * 16 squares bounds the tail.
GAME_LENGTH_BOUND = MAX_TURNS + 5 + 5 * 16


class _EvilIndex:
    """Fails if apply_action ever invokes custom __index__."""
    called = False

    def __index__(self):
        _EvilIndex.called = True
        return 0


class _EvilInt(int):
    pass


# Payloads that are wrong in type or shape (well-typed illegal moves are
# covered by trace validation).
MALFORMED = [
    [1, 1.0, 5], [1, -1.0, 5], [1, True, 5], [1, 1, 5.0], [1, 1, True],
    [2, 1.0], [2, True], [3, 2.0], [4, 2.0], [3, True],
    [0.0], [True], [], [1], [1, 1], ["0"], None, "0", [1, 1, 5, 9],
    [[0]], [1, [1], 5], {0: 1}, [2, None], [3, "2"], [1, 1, 10 ** 30],
    [_EvilIndex()], [2, _EvilIndex()], [_EvilInt(0)], [2, _EvilInt(1)],
    [0] * 1000,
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
    _EvilIndex.called = False
    rng = random.Random(1)
    for i in range(trials):
        g = GameState(rng=random.Random(i))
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
    if _EvilIndex.called:
        return "FAIL custom __index__ was executed inside apply_action"
    return "PASS"


def bounded_game():
    g = GameState(rng=random.Random(0))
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
        bots = [Hostile(MALFORMED[(i + k) % len(MALFORMED)]) for k in range(4)]
        try:
            run_game(bots, names, stats, seat_stats, rng=random.Random(i))
        except Exception as e:
            return "FAIL game %d: %s: %s" % (i, type(e).__name__, e)
    return "PASS"


class _SeedTamperBot(PlayerInterface):
    def __init__(self, tamper):
        self.tamper = tamper

    def move(self, player, g):
        if self.tamper:
            random.seed(0)
        return [0]


def rng_isolation(games=30):
    """Global random.seed() inside move() must not change seating or dice."""
    names = ["b0", "b1", "b2", "b3"]
    for i in range(games):
        clean_bots = [_SeedTamperBot(False) for _ in range(4)]
        dirty_bots = [_SeedTamperBot(True) for _ in range(4)]
        s1, ss1, glog1 = init_stats(names), [{"wins": 0, "games": 0, "coins_total": 0} for _ in range(4)], []
        s2, ss2, glog2 = init_stats(names), [{"wins": 0, "games": 0, "coins_total": 0} for _ in range(4)], []
        w1, t1 = run_game(clean_bots, names, s1, ss1, game_log=glog1, rng=random.Random(i))
        w2, t2 = run_game(dirty_bots, names, s2, ss2, game_log=glog2, rng=random.Random(i))
        if (w1, t1, glog1) != (w2, t2, glog2):
            return "FAIL game %d diverged under random.seed(): %r vs %r" % (i, glog1, glog2)
    return "PASS"


def sandbox_hardening():
    g = GameState(rng=random.Random(0))
    view = player_view(g, 0)
    if getattr(view, "_rng", None) is not None:
        return "FAIL player_view leaked _rng"

    # 1. Dynamic getattr dunder escape must fail.
    code_getattr = (
        "class B:\n"
        "    def move(player, g):\n"
        "        getattr((), '__' + 'class__')\n"
        "        return [0]\n"
    )
    bot = TimedBot(load_bot_class(code_getattr, validate_bot_source(code_getattr)), limit_s=0.5)
    try:
        bot.move(0, view)
        return "FAIL dynamic getattr(__class__) succeeded"
    except RuntimeError:
        pass

    # 2. Mutating camelup module globals must fail and leave camelup untouched.
    code_tamper = (
        "import camelup\n"
        "class B:\n"
        "    def move(player, g):\n"
        "        camelup.MAX_TURNS = 0\n"
        "        return [0]\n"
    )
    saved_max = camelup.MAX_TURNS
    bot = TimedBot(load_bot_class(code_tamper, validate_bot_source(code_tamper)), limit_s=0.5)
    try:
        bot.move(0, view)
        return "FAIL camelup.MAX_TURNS mutation succeeded"
    except RuntimeError:
        pass
    if camelup.MAX_TURNS != saved_max:
        camelup.MAX_TURNS = saved_max
        return "FAIL camelup.MAX_TURNS was mutated"

    # 3. Legitimate read-only camelup helper import still works.
    code_legit = (
        "from camelup import check_bet, hash_bet\n"
        "class B:\n"
        "    def move(player, g):\n"
        "        h = hash_bet('2')\n"
        "        return [2, 2] if check_bet(h, '2') else [0]\n"
    )
    bot = TimedBot(load_bot_class(code_legit, validate_bot_source(code_legit)), limit_s=0.5)
    if bot.move(0, view) != [2, 2]:
        return "FAIL legitimate camelup.check_bet helper broken"

    # 4. Catching Exception cannot swallow MoveTimeout.
    code_swallow = (
        "import time\n"
        "class B:\n"
        "    def move(player, g):\n"
        "        try:\n"
        "            time.sleep(0.3)\n"
        "        except Exception:\n"
        "            return [0]\n"
        "        return [0]\n"
    )
    bot = TimedBot(load_bot_class(code_swallow, validate_bot_source(code_swallow)), limit_s=0.05)
    try:
        bot.move(0, view)
        return "FAIL except Exception swallowed MoveTimeout"
    except RuntimeError:
        if bot.timeouts < 1:
            return "FAIL MoveTimeout did not increment timeouts"

    # 5. Bare except catching repeating alarm still records timeout.
    code_bare = (
        "import time\n"
        "class B:\n"
        "    def move(player, g):\n"
        "        try:\n"
        "            time.sleep(0.3)\n"
        "        except:\n"
        "            return [0]\n"
        "        return [0]\n"
    )
    bot = TimedBot(load_bot_class(code_bare, validate_bot_source(code_bare)), limit_s=0.05)
    try:
        bot.move(0, view)
        return "FAIL bare except hid MoveTimeout"
    except RuntimeError:
        if bot.timeouts < 1:
            return "FAIL bare except timeout not recorded"

    # 6. KeyboardInterrupt / BaseException are not available in sandbox builtins.
    code_kb = (
        "class B:\n"
        "    def move(player, g):\n"
        "        raise KeyboardInterrupt()\n"
    )
    bot = TimedBot(load_bot_class(code_kb, validate_bot_source(code_kb)), limit_s=0.5)
    try:
        bot.move(0, view)
        return "FAIL KeyboardInterrupt bot did not raise"
    except RuntimeError:
        pass

    return "PASS"


if __name__ == "__main__":
    import io
    import contextlib
    checks = [
        ("malformed_actions", malformed_actions),
        ("bounded_game", bounded_game),
        ("run_game_survives", run_game_survives),
        ("rng_isolation", rng_isolation),
        ("sandbox_hardening", sandbox_hardening),
    ]
    for name, fn in checks:
        with contextlib.redirect_stdout(io.StringIO()):  # engine prints noise
            result = fn()
        print(name, result)
