"""verify/ as a pytest suite, so mutmut can mutate camelup.py against it.

The oracle is the TLA+ spec: chaos games played in-process on the (possibly
mutated) engine must replay step for step in TraceCamelUp.tla. The fuzz checks
cover what the spec abstracts away (payload types, the real turn cap,
run_game). Model checking (MC_*) reads only the spec, so it is not here.

The unit tests below cover what neither can see, found as surviving mutants:
the spec is nondeterministic over dice and start squares (it cannot notice a
die that never shows 1), it never looks at player_view, and the scripted-dice
path (lab/evaluate.py) is never taken by trace_gen.

CAMELUP_TRACE_GAMES / CAMELUP_TRACE_SEED size the trace run (verify/run.py
uses 200 games and a random seed).
"""
import contextlib
import importlib.util
import io
import os
import random
import shutil
import sys

import pytest

import camelup

VERIFY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "verify")
TRACE_GAMES = int(os.environ.get("CAMELUP_TRACE_GAMES", "60"))
TRACE_SEED = int(os.environ.get("CAMELUP_TRACE_SEED", "7"))


def _load(name):
    spec = importlib.util.spec_from_file_location("verify_" + name, os.path.join(VERIFY, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


verify_run = _load("run")
trace_gen = _load("trace_gen")
fuzz_engine = _load("fuzz_engine")


@pytest.fixture(scope="session")
def java():
    try:
        java = verify_run.find_java()
        verify_run.ensure_jar()
    except SystemExit as e:  # run.py exits on a missing JVM/jar; a skip would let every mutant survive
        pytest.fail(str(e))
    return java


def test_trace_validation(java, tmp_path):
    with contextlib.redirect_stdout(io.StringIO()):  # engine prints noise
        text, states = trace_gen.generate(TRACE_GAMES, TRACE_SEED)
    for f in os.listdir(verify_run.TLA):
        if f.endswith((".tla", ".cfg")) and f != "TraceData.tla":
            shutil.copy(os.path.join(verify_run.TLA, f), tmp_path)
    (tmp_path / "TraceData.tla").write_text(text)
    got, detail, out = verify_run.validate_trace(java, str(tmp_path), states, workers=1)
    assert got == "pass", f"{detail} ({TRACE_GAMES} games, {states} states, seed {TRACE_SEED})\n{out[-3000:]}"


@pytest.mark.parametrize(
    "check",
    ["malformed_actions", "bounded_game", "run_game_survives", "rng_isolation", "sandbox_hardening"],
)
def test_fuzz(check):
    with contextlib.redirect_stdout(io.StringIO()):
        result = getattr(fuzz_engine, check)()
    assert result.startswith("PASS"), result


def _empty_board():
    g = camelup.GameState(rng=random.Random(0))
    g.camel_track = [[] for _ in range(29)]
    return g


def test_player_view_redacts_opponent_game_bets_and_is_isolated():
    g = camelup.GameState(rng=random.Random(0))
    camelup.PlaceGameWinnerBet(g, 1, 0)
    camelup.PlaceGameLoserBet(g, 2, 1)
    win0, lose1 = g.game_winner_bets[0][0], g.game_loser_bets[0][0]
    own0, own1 = g.player_game_bets[0], g.player_game_bets[1]  # salted separately from the bet lists

    v0 = camelup.player_view(g, 0)
    assert v0.game_winner_bets == [[win0, 0]]
    assert v0.game_loser_bets == [[None, 1]]
    assert v0.player_game_bets == [own0, [None], [], []]
    v1 = camelup.player_view(g, 1)
    assert v1.game_winner_bets == [[None, 0]]
    assert v1.game_loser_bets == [[lose1, 1]]
    assert v1.player_game_bets == [[None], own1, [], []]

    before = [list(stack) for stack in g.camel_track]
    for stack in v0.camel_track:  # a bot scribbling on its view must not reach the game
        stack.append(99)
    v0.trap_track[5].append(1)
    assert g.camel_track == before
    assert g.trap_track[5] == []


def test_start_squares_are_exactly_0_to_2():
    starts = set()
    for k in range(200):
        g = camelup.GameState(rng=random.Random(k))
        starts |= {s for s, stack in enumerate(g.camel_track) if stack}
    assert starts == {0, 1, 2}


def test_dice_show_1_2_and_3():
    random.seed(0)
    seen = set()
    for k in range(20):
        g = camelup.GameState(rng=random.Random(k))
        while g.active_game:
            pos = {c: s for s, stack in enumerate(g.camel_track) for c in stack}
            camelup.MoveCamel(g, 0)  # no traps on the board, so a camel moves exactly its roll
            moved = {s - pos[c] for s, stack in enumerate(g.camel_track) for c in stack if s != pos[c]}
            assert len(moved) == 1 and moved <= {1, 2, 3}, moved
            seen |= moved
    assert seen == {1, 2, 3}


def test_scripted_dice_drive_rolls_and_fallback_rolls():
    g = _empty_board()
    g.camel_track[0] = [0, 1, 2, 3, 4]
    calls = []

    def dice(state):
        calls.append(state)
        return (2, 3) if len(calls) == 1 else (0, 1)

    camelup.apply_action(g, [0], 0, 0, dice_fn=dice)
    assert g.camel_track[0] == [0, 1] and g.camel_track[3] == [2, 3, 4]
    camelup.apply_action(g, [2, 9], 1, 1, dice_fn=dice)  # invalid bet: the fallback roll is scripted too
    assert g.camel_track[0] == [] and g.camel_track[1] == [0, 1]
    assert calls == [g, g]
    assert g.player_money_values[:2] == [3, 3]


def test_game_bets_pay_8_5_3_1_in_bet_order_and_cost_1_when_wrong():
    g = _empty_board()
    g.camel_track[16] = [4, 3]     # camel 3 on top of the leading stack wins
    g.camel_track[5] = [2, 1, 0]   # camel 2 at the bottom of the rear stack is last
    for p in range(4):
        camelup.PlaceGameWinnerBet(g, 3, p)
    camelup.PlaceGameLoserBet(g, 2, 0)
    camelup.PlaceGameLoserBet(g, 4, 1)
    camelup.EndOfGame(g)
    assert g.player_money_values == [2 + 8 + 8, 2 + 5 - 1, 2 + 3, 2 + 1]
    assert g.game_winner == [0] and not g.active_game


def test_player_view_redacts_private_rng():
    g = camelup.GameState(rng=random.Random(0))
    v = camelup.player_view(g, 0)
    assert getattr(v, "_rng", None) is None
    assert g._rng is not None


def test_apply_action_rejects_extra_args_and_custom_index():
    called = False

    class EvilIndex:
        def __index__(self):
            nonlocal called
            called = True
            return 2

    g = _empty_board()
    g.camel_track[0] = [0, 1, 2, 3, 4]
    camelup.apply_action(g, [1, 1, 5, 9], 0, 0)  # extra 4th element -> falls back to roll
    assert g.trap_track[5] == []
    assert g.player_money_values[0] == 3

    camelup.apply_action(g, [2, EvilIndex()], 1, 1)  # hostile __index__ -> never invoked, rolls instead
    assert not called
    assert g.round_bets == []
    assert g.player_money_values[1] == 3


def test_checked_in_bots_pass_sandbox_validation():
    import glob
    import sys

    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    lambda_dir = os.path.join(repo, "lambda")
    if lambda_dir not in sys.path:
        sys.path.insert(0, lambda_dir)
    from sandbox import validate_bot_source

    bot_files = sorted(glob.glob(os.path.join(repo, "bots", "house", "*.py")) +
                       glob.glob(os.path.join(repo, "bots", "test", "*.py")))
    bot_files = [p for p in bot_files if os.path.basename(p) != "__init__.py"]
    assert len(bot_files) >= 6
    for path in bot_files:
        validate_bot_source(open(path, encoding="utf-8").read())


def _load_handler():
    lambda_dir = os.path.join(os.path.dirname(VERIFY), "lambda")
    if lambda_dir not in sys.path:
        sys.path.insert(0, lambda_dir)
    import handler
    return handler


def test_gemini_gerry_finishes_when_a_camel_jumps_past_square_18():
    from bots.house.GeminiGerry import simulate_round

    g = camelup.GameState()
    g.camel_track = [[] for _ in range(29)]
    g.camel_track[19] = [0]
    g.camel_track[0] = [1, 2, 3, 4]
    simulate_round(g)
    assert not g.active_game


def test_cup_roster_times_every_house_bot():
    handler = _load_handler()

    class NoUploads:
        def load_accepted_bots(self):
            return []

    bots, names, _, _, wrappers = handler._load_roster(NoUploads())
    assert set(wrappers) == set(names) == set(handler.HOUSE_ROSTER)
    assert all(wrappers[n] is b for n, b in zip(names, bots))
