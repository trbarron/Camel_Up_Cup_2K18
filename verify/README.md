# Engine verification (TLA+)

`python3 verify/run.py` checks `camelup.py`, the game engine every Cup game
runs on. It does not check bot strategy: bot quality is statistical, and
`evaluate.py` measures it. The checks here make sure the engine plays the
rules it claims to play, so that the bot results mean something.

## Why TLA+ and not Lean

The engine is a turn-based state machine with nondeterministic dice. TLA+
fits that shape directly, and TLC adds two things:

- exhaustive model checking on small boards, and
- **trace validation.** TLC replays real engine games step by step against
  the spec, so the spec cannot drift away from the Python code.

Lean would let us prove properties for every board size. But each property
would need a proof written by hand, and nothing would cheaply tie the Lean
model back to the Python. Here, the risk is that the engine differs from
the model, not that the model is subtly wrong. So we spend the effort on
trace validation.

## The loop

| Stage | What | Bounds |
|---|---|---|
| 1. Model checking | `tla/CamelUp.tla`, every reachable state | `MC_Board`: 3 camels, 2 seats, finish 4, traps, no bets. `MC_Bets`: 2 camels, finish 3, bets plus exact coins, no traps. `MC_Live`: every game terminates even if nobody chooses to roll |
| 2. Trace validation | `trace_gen.py` plays chaos games (legal plus well-typed illegal moves, and about 10% stalling games that never roll) through `camelup.apply_action`. `TraceCamelUp.tla` must reproduce every step, and the step must be the one the spec says the attempted move produces (two-way: the engine may not reject a move the spec accepts) | Real constants (5 camels, 4 seats, finish 16, 29 squares), except a turn cap of 60 instead of 400 so stalling games stay short |
| 3. Mutation self-test | 11 seeded spec bugs. Each must break stage 2 (`no_turn_cap` must also break `MC_Live`) | Shows that the checks really exercise -1 stacking, payouts, trap rules, the fallback path and the cap |
| 4. Fuzzing (`fuzz_engine.py`) | What the spec leaves out: payload types, the real 400-turn cap, and `run_game` against hostile bots | |
| 5. Engine mutation testing (`uv run mutation-agent --no-llm`, ~15 min) | mutmut mutates `camelup.py` and runs `tests/test_engine.py`: stages 2 and 4 in-process, plus unit tests for what the spec cannot see | Shows the checks have teeth against engine bugs, not only spec bugs |

`expectations.txt` lists the expected result of each check. A `fail` line is
either a mutant (which must be killed) or a known finding. Today there are
no known findings, so the loop is green only if the engine is clean.

Requirements: Java (`brew install openjdk`). The first run downloads a
pinned `tla2tools.jar` (v1.7.4, sha256 checked) into `verify/.tools/`. Use
`--fast` to skip the mutants, and `--seed N` to replay a trace run.

## Findings (all fixed 2026-12-11)

Every bot decision now goes through one function, `camelup.apply_action`.
`PlayGame`, `tournament_core.run_game` and `lab/evaluate.py` all call it.
For well-formed moves the behaviour is identical: 40 seeded games with the
house bots gave bit-for-bit the same turns, coins and boards before and
after the change.

- **F1. An invalid trap move deleted your own trap.** `MoveTrap` cleared
  the old trap before `PlaceTrap` validated the new square, so a failed
  move left the player without a trap mid-round. Fix: `MoveTrap` restores
  the old trap before re-raising. Locked in by `TrapNotLostMidRound`
  (`MC_Board`) and by trace validation, where an invalid move must be a
  plain roll.
- **F2. Malformed payloads corrupted or crashed games.** `1.0` and `True`
  passed the trap-type check. A float trap made the next roll that hit it
  delete the moving stack before raising `TypeError`, and the unguarded
  fallback roll could then abort `run_game`. Separately, `run_game`'s stats
  line (`ACTION_MAP.get(result[0])`) crashed on `[]`, `None` or `[[0]]`.
  Fix: every action field goes through `_as_int`, which accepts ints and
  numpy-style ints, normalizes them to `int`, and rejects floats, bools,
  strings and `None`. The stats line is guarded. `apply_action` validates
  before it changes anything and rolls outside the `try`, so an engine
  error surfaces instead of rolling twice. Locked in by
  `fuzz:malformed_actions` and `fuzz:run_game_survives`.
- **F3. Games had no turn cap.** Bets and trap moves never advance the game,
  so bots that never roll stalled `run_game` forever. Fix: `MAX_TURNS = 400`
  (real games take 13–31 turns). From that turn on, every action is a roll.
  After the cap, traps can no longer be placed and the current round's
  traps clear at its end, so every later roll moves a camel at least one
  square and the game must end. Locked in by `Termination` (`MC_Live`). The
  `no_turn_cap` mutant shows the check has teeth: without the cap, TLC
  finds a loop of endless trap moves.

The engine fixes reach the live Cup only after a Lambda redeploy
(`lambda/deploy.sh` bundles `camelup.py` and `tournament_core.py`).

## Engine mutation testing (2026-12-19)

Stage 3 mutates the spec. Stage 5 mutates the engine, using
[mutation-agent](https://github.com/trbarron/mutation-agent) (mutmut 3.10, pinned in
`uv.lock`; settings in `pyproject.toml`). `tests/test_engine.py` runs trace
validation (60 games, seed 7, `CAMELUP_TRACE_GAMES` / `CAMELUP_TRACE_SEED`)
and the fuzz checks in-process, so every engine mutant is replayed against
the spec. Reports land in `.mutation_agent_cache/runs/`.

First run: 430 of 725 mutants killed, 149 survived. The display code and
`PlayGame` (142) have no tests by design.

- **F4. Trace validation passed vacuously on a bad start.** `TraceInit`
  required a legal start. A trace whose first state broke that rule had no
  initial state, so TLC skipped the game and still reported "No error has
  been found". Mutants that started every game with 3 coins, a trap flag
  set, a camel already moved, or `active_game = False` (no game played at
  all) passed with "0 distinct states". Production runs were not affected:
  every clean trace was checked. Fix: the start rules are now the
  `StartLegal` invariant, and `run.validate_trace` fails unless TLC checked
  every recorded state. `run.py` also parsed the state count from a progress
  line rather than the final summary.
- **Gaps the spec cannot see, now unit-tested.** The spec allows any die
  in 1..3 and any start in 0..2, so it accepted a die that never showed 1 and
  starts that never used square 0. It also never looks at `player_view`
  (opponents' bets were leakable and a shallow copy let bots write to the
  real game), or at the scripted-dice path that `lab/evaluate.py` relies
  on. Also covered: the 3rd and 4th correct game-winner bets (pay 3, 1),
  which the chaos games rarely reach.

Second run: 468 killed, 111 survived, and every survivor is equivalent:

| Survivors | Why no test can kill them |
|---:|---|
| 71 | Text of `ValueError`/`TypeError` messages. `apply_action` catches any exception and rolls |
| 9 | Return values of engine functions. No caller reads them |
| 6 | `EndOfRound` sets `g.camel_bet_values`, which nothing reads (dead state) |
| 6 | `range(0, n)` becomes `range(n)` |
| 6 | Game-bet payouts past the 4th correct bet. Each player may back a camel only once, so a camel can have at most 4 bets |
| 13 | Unreachable or no-op: falsy `None` vs `False`, the unused `stack` variable in `MoveCamel`, trap rows always of length 2, square 28 never holds a camel, the "no camel left to move" branch, `apply_action`'s default `turn`, `copy` vs `deepcopy` of a list of ints, `game_winner` before the game ends |

Rerun after any engine change and compare against this table. To have
Codex triage survivors and propose tests, see the mutation-agent README.
`MUTATION_HINTS.md` is its hints file.
