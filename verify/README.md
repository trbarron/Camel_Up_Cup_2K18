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
