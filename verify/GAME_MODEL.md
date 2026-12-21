# Camel Up Cup: the game as the engine plays it

This describes `camelup.py` as it is implemented. Where it departs from the
board game, the engine wins, because the engine is what the Cup runs. The
formal version is `verify/tla/CamelUp.tla`.

## State

| Part | Engine field | Notes |
|---|---|---|
| Track | `camel_track[0..28]` | Each square holds a stack, listed bottom to top. The finish is at square 16, and squares 16–28 are overflow |
| Traps | `trap_track[s] = [type, owner]` | Type is +1 or -1. A player has at most one trap. Traps cannot go on square 0, on camels, or next to another trap |
| Round | `camel_yet_to_move` | Each camel moves exactly once per round |
| Round bets | `round_bets` | Public and unlimited, settled in the order they were placed |
| Game bets | `game_winner_bets`, `game_loser_bets` | Hidden: other players see who bet, not which camel. One bet per camel per player, across both lists |
| Coins | `player_money_values` | Every player starts with 2. Coins can go negative |

## Turn

Seats act in order 0, 1, 2, 3, then repeat. A bot returns one action:

| Action | Effect |
|---|---|
| `[0]` roll | The engine picks a random camel that has not moved yet and a die of 1–3. That camel moves and carries every camel above it. Landing on a trap: the trap owner gets +1 coin, and the stack moves ±1 more. On a -1 trap the stack slides **under** the camels already on the destination square. The roller gets +1 coin |
| `[1, t, s]` trap | Places your trap. If you already have one, it moves (the old trap is removed first) |
| `[2, c]` round bet | In bet order, the k-th bet on the round leader pays 5/3/2/0. The k-th bet on the runner-up pays 1/1/1/0. Any other camel costs -1 |
| `[3, c]` / `[4, c]` game bet | At game end, in bet order, the k-th correct bet pays 8/5/3/1/1/…. A wrong bet costs -1 |
| anything invalid, malformed, or a crash | Treated as a roll; the invalid move changes nothing first |
| any action from turn 400 on | Treated as a roll (`MAX_TURNS`), so every game ends |

Ranking: the camel furthest along leads. On the same square, the higher
camel in the stack is ahead.

## Statechart

```mermaid
stateDiagram-v2
    [*] --> Setup
    Setup --> Round: 5 camels dropped on squares 0–2,\nstacked in draw order; 2 coins each

    state Round {
        [*] --> AwaitAction
        AwaitAction --> AwaitAction: trap / round bet / game bet\n(turn < 400; no coins move, seat += 1)
        AwaitAction --> Rolling: roll, any invalid action,\nor any action at turn ≥ 400
        Rolling --> AwaitAction: camels still to move\n(seat += 1)
        Rolling --> [*]: last camel moved, or a camel at ≥16
    }

    Round --> SettleRound
    SettleRound --> Round: no camel at ≥16\n(clear round bets and all traps, reset camels)
    SettleRound --> SettleGame: a camel at ≥16
    SettleGame --> Over: pay winner bets, then loser bets;\nwinners = all seats tied for most coins
    Over --> [*]
```

Each player's trap follows its own small machine. A round boundary resets it:

```mermaid
stateDiagram-v2
    [*] --> NoTrap
    NoTrap --> Placed: valid [1,t,s]
    Placed --> Placed: valid [1,t,s] (move; the new square may neighbour the old one)
    Placed --> NoTrap: round ends
    Placed --> Placed: invalid [1,t,s], then a roll (trap kept)
    NoTrap --> NoTrap: invalid [1,t,s], then a roll
```

## What holds (machine-checked)

The checks run against the spec on small boards (exhaustive) and against
real-engine traces (full size):

- Every camel is on the track exactly once. Camels never move backward.
- A roll moves exactly the rolled camel and the camels above it, together.
  Every other camel stays where it is.
- No camel ever rests on a trap square. Traps are never adjacent, never on
  square 0, and each player has at most one, which matches
  `player_has_placed_trap`.
- A player never holds two game bets on the same camel.
- Coins change only on rolls. Round bets settle when the 5th camel moves,
  or early, on the roll that ends the game.
- The game is over exactly when a camel is at or past 16. The winners are
  exactly the seats tied for the most coins.
- Every game ends, whatever the players choose to do.

## Strategic structure (for bot authors)

- **Dice are the only randomness.** Each round moves every camel once, so a
  round is one of 5!·3⁵ = 29,160 equally likely orderings. You can
  enumerate the round winner exactly; Monte Carlo is not needed.
- **Hidden information is narrow.** The only hidden state is which camel
  each opponent's game bet is on. The player, the order, and the timing are
  public. That is the inference DESIGN.md §1 relies on.
- **Ladder order matters.** Every payout depends on how many correct bets
  came before yours. That makes betting a race, which rewards betting
  early.
- **Tempo is free, up to the cap.** Betting and trapping never advance the
  game, and only rolls pay a guaranteed +1. A bot can wait as long as it
  likes until turn 400, after which every action is a roll.
