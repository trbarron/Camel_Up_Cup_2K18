------------------------------ MODULE CamelUp ------------------------------
(***************************************************************************)
(* Executable model of camelup.py AS IMPLEMENTED (not the board-game       *)
(* rulebook). Every quirk of the engine is modelled on purpose so that     *)
(* trace validation (TraceCamelUp.tla) can replay real engine games        *)
(* step-for-step. Properties then say what the engine SHOULD guarantee.    *)
(*                                                                         *)
(* Abstractions:                                                           *)
(*  - Game bets are stored as plain camels (the engine's salted hashes are *)
(*    an information-hiding device, irrelevant to the rules).              *)
(*  - Actions are well-typed ints. Malformed payloads (floats, bools, ...) *)
(*    are outside the model; verify/fuzz_engine.py covers them.            *)
(*  - An invalid action is a plain roll on the unchanged state, so it is   *)
(*    just Roll below (camelup.apply_action).                              *)
(*  - From turn MaxTurns on, every action is a roll (camelup.MAX_TURNS).   *)
(***************************************************************************)
EXTENDS Integers, Sequences, FiniteSets

CONSTANTS NumCamels, NumPlayers, Finish, TrackLen,
          MaxRoundBets, MaxGameBets,  \* bet-list caps (model checking only; huge for traces)
          MoneyBound,                 \* coin bound for the CONSTRAINT (model checking only)
          AllowTraps,                             \* FALSE shrinks bet-focused models
          MaxTurns                                \* camelup.MAX_TURNS

Camels    == 0..NumCamels-1
Players   == 0..NumPlayers-1
Squares   == 0..TrackLen-1
TrapTypes == {-1, 1}
NoTrap    == <<>>
StartMoney == 2
RoundFirstPay  == <<5, 3, 2, 0>>   \* k-th correct bet on the round leader
RoundSecondPay == <<1, 1, 1, 0>>   \* k-th bet on the round runner-up
GamePay        == <<8, 5, 3, 1>>   \* k-th correct game bet; 1 beyond the table

\* Max landing square = (Finish-1) + 3 + 1 (a +1 trap), so the track must hold it.
ASSUME NumCamels >= 2 /\ NumPlayers >= 1 /\ Finish >= 3 /\ TrackLen >= Finish + 4
ASSUME MaxTurns \in Nat

VARIABLES
  track,      \* [Squares -> Seq(Camels)], each stack listed bottom -> top
  traps,      \* [Squares -> NoTrap \cup (TrapTypes \X Players)]
  hasTrap,    \* [Players -> BOOLEAN]   (engine: player_has_placed_trap)
  roundBets,  \* Seq(<<camel, player>>) in placement order
  winBets,    \* Seq(<<camel, player>>) game-winner bets
  loseBets,   \* Seq(<<camel, player>>) game-loser bets
  money,      \* [Players -> Int]
  yet,        \* SUBSET Camels not yet moved this round (engine: camel_yet_to_move)
  active,     \* BOOLEAN
  turn,       \* seat to act next
  turns,      \* turns taken, saturating at MaxTurns (only Capped matters)
  winners,    \* SUBSET Players, set when the game ends
  lastAct,    \* ghost: kind of the last transition
  lastCamel   \* ghost: <<camel>> moved by the last roll, else <<>>

phys == <<track, traps, hasTrap, roundBets, winBets, loseBets, money, yet, active, turn, turns, winners>>
vars == <<phys, lastAct, lastCamel>>

---------------------------------------------------------------------------
(* Board geometry *)

OnTrack(tr, c) == \E s \in Squares : \E k \in 1..Len(tr[s]) : tr[s][k] = c
Pos(tr, c)    == CHOOSE s \in Squares : \E k \in 1..Len(tr[s]) : tr[s][k] = c
Height(tr, c) == CHOOSE k \in 1..Len(tr[Pos(tr, c)]) : tr[Pos(tr, c)][k] = c

Reverse(s) == [k \in 1..Len(s) |-> s[Len(s) - k + 1]]
RECURSIVE RankFrom(_, _)
RankFrom(tr, s) == IF s < 0 THEN <<>> ELSE Reverse(tr[s]) \o RankFrom(tr, s - 1)
\* Leader first: furthest square, top of stack first (FindCamelInNthPlace).
Ranking(tr) == RankFrom(tr, TrackLen - 1)

Finished(tr) == \E s \in Finish..TrackLen-1 : tr[s] # <<>>

---------------------------------------------------------------------------
(* Settlement, iterating bets in placement order like the engine *)

At(seq, i, dflt) == IF i <= Len(seq) THEN seq[i] ELSE dflt

RECURSIVE SettleRound(_, _, _, _, _, _)
SettleRound(bets, first, second, m, n1, n2) ==
  IF bets = <<>> THEN m
  ELSE LET b == Head(bets) IN
    IF b[1] = first THEN
      SettleRound(Tail(bets), first, second,
                  [m EXCEPT ![b[2]] = @ + At(RoundFirstPay, n1 + 1, 0)], n1 + 1, n2)
    ELSE IF b[1] = second THEN
      SettleRound(Tail(bets), first, second,
                  [m EXCEPT ![b[2]] = @ + At(RoundSecondPay, n2 + 1, 0)], n1, n2 + 1)
    ELSE SettleRound(Tail(bets), first, second, [m EXCEPT ![b[2]] = @ - 1], n1, n2)

RECURSIVE SettleGame(_, _, _, _)
SettleGame(bets, target, m, n) ==
  IF bets = <<>> THEN m
  ELSE LET b == Head(bets) IN
    IF b[1] = target
    THEN SettleGame(Tail(bets), target, [m EXCEPT ![b[2]] = @ + At(GamePay, n + 1, 1)], n + 1)
    ELSE SettleGame(Tail(bets), target, [m EXCEPT ![b[2]] = @ - 1], n)

ArgMax(m) == {q \in Players : \A r \in Players : m[q] >= m[r]}

---------------------------------------------------------------------------
(* Initial state: camels drawn in random order, each dropped on square 0..2, *)
(* stacking in draw order.                                                   *)

Perms == {f \in [1..NumCamels -> Camels] : \A i, j \in 1..NumCamels : i # j => f[i] # f[j]}

Init ==
  /\ \E order \in Perms, start \in [Camels -> 0..2] :
        track = [s \in Squares |-> SelectSeq(order, LAMBDA c : start[c] = s)]
  /\ traps     = [s \in Squares |-> NoTrap]
  /\ hasTrap   = [p \in Players |-> FALSE]
  /\ roundBets = <<>>
  /\ winBets   = <<>>
  /\ loseBets  = <<>>
  /\ money     = [p \in Players |-> StartMoney]
  /\ yet       = Camels
  /\ active    = TRUE
  /\ turn      = 0
  /\ turns     = 0
  /\ winners   = {}
  /\ lastAct   = "init"
  /\ lastCamel = <<>>

\* Same set of tracks as Init's, as a cheap test (any stacking order on 0..2
\* is some draw order). Used to check recorded engine starts.
IsStartTrack(tr) ==
  /\ tr \in [Squares -> Seq(Camels)]
  /\ \A s \in Squares : s > 2 => tr[s] = <<>>
  /\ Len(tr[0]) + Len(tr[1]) + Len(tr[2]) = NumCamels
  /\ \A c \in Camels : OnTrack(tr, c)

---------------------------------------------------------------------------
(* MoveCamel(g, player): camel c rolls d, carrying everything above it.   *)
(* trs/ht are the trap state the roll sees (differs only for the botched  *)
(* MoveTrap path).                                                         *)

RollWith(p, c, d, trs, ht, kind) ==
  LET from   == Pos(track, c)
      h      == Height(track, c)
      land   == from + d
      hit    == trs[land] # NoTrap
      dest   == IF hit THEN land + trs[land][1] ELSE land
      moving == SubSeq(track[from], h, Len(track[from]))
      tr1    == [track EXCEPT ![from] = SubSeq(track[from], 1, h - 1)]
      tr2    == [tr1 EXCEPT ![dest] = IF hit /\ trs[land][1] = -1
                                       THEN moving \o tr1[dest]   \* -1: slide UNDER
                                       ELSE tr1[dest] \o moving]  \* else stack on top
      m1     == IF hit THEN [money EXCEPT ![trs[land][2]] = @ + 1] ELSE money
      m2     == [m1 EXCEPT ![p] = @ + 1]
      done   == Finished(tr2)
      settle == (yet \ {c}) = {} \/ done
      rank   == Ranking(tr2)
      m3     == IF settle THEN SettleRound(roundBets, rank[1], rank[2], m2, 0, 0) ELSE m2
      m4     == IF done
                THEN SettleGame(loseBets, rank[NumCamels], SettleGame(winBets, rank[1], m3, 0), 0)
                ELSE m3
  IN /\ track'     = tr2
     /\ money'     = m4
     /\ yet'       = IF settle THEN Camels ELSE yet \ {c}
     /\ roundBets' = IF settle THEN <<>> ELSE roundBets
     /\ traps'     = IF settle THEN [s \in Squares |-> NoTrap] ELSE trs
     /\ hasTrap'   = IF settle THEN [q \in Players |-> FALSE] ELSE ht
     /\ active'    = ~done
     /\ winners'   = IF done THEN ArgMax(m4) ELSE {}
     /\ lastAct'   = kind
     /\ lastCamel' = <<c>>
     /\ UNCHANGED <<winBets, loseBets>>

Roll(p) == \E c \in yet, d \in 1..3 : RollWith(p, c, d, traps, hasTrap, "roll")

OwnTrapCleared(p) == [s \in Squares |-> IF traps[s] # NoTrap /\ traps[s][2] = p
                                        THEN NoTrap ELSE traps[s]]

CanPlace(trs, sq) ==
  /\ sq \in 1..TrackLen-2
  /\ track[sq] = <<>>
  /\ trs[sq - 1] = NoTrap /\ trs[sq] = NoTrap /\ trs[sq + 1] = NoTrap

\* Fresh placement, or a valid MoveTrap (old trap removed first, so the new
\* square may neighbour the old one).
SetTrap(p) ==
  LET base == IF hasTrap[p] THEN OwnTrapCleared(p) ELSE traps IN
  AllowTraps /\
  \E t \in TrapTypes, sq \in 1..TrackLen-2 :
    /\ CanPlace(base, sq)
    /\ traps'   = [base EXCEPT ![sq] = <<t, p>>]
    /\ hasTrap' = [hasTrap EXCEPT ![p] = TRUE]
    /\ lastAct' = "trap" /\ lastCamel' = <<>>
    /\ UNCHANGED <<track, roundBets, winBets, loseBets, money, yet, active, winners>>

RoundBet(p) ==
  Len(roundBets) < MaxRoundBets /\
  \E c \in Camels :
    /\ roundBets' = Append(roundBets, <<c, p>>)
    /\ lastAct' = "round_bet" /\ lastCamel' = <<>>
    /\ UNCHANGED <<track, traps, hasTrap, winBets, loseBets, money, yet, active, winners>>

GameCamelsOf(p) ==
  {winBets[i][1]  : i \in {i \in 1..Len(winBets)  : winBets[i][2]  = p}} \cup
  {loseBets[i][1] : i \in {i \in 1..Len(loseBets) : loseBets[i][2] = p}}

WinBet(p) ==
  Len(winBets) + Len(loseBets) < MaxGameBets /\
  \E c \in Camels \ GameCamelsOf(p) :
    /\ winBets' = Append(winBets, <<c, p>>)
    /\ lastAct' = "win_bet" /\ lastCamel' = <<>>
    /\ UNCHANGED <<track, traps, hasTrap, roundBets, loseBets, money, yet, active, winners>>

LoseBet(p) ==
  Len(winBets) + Len(loseBets) < MaxGameBets /\
  \E c \in Camels \ GameCamelsOf(p) :
    /\ loseBets' = Append(loseBets, <<c, p>>)
    /\ lastAct' = "lose_bet" /\ lastCamel' = <<>>
    /\ UNCHANGED <<track, traps, hasTrap, roundBets, winBets, money, yet, active, winners>>

Capped == turns >= MaxTurns   \* past the cap only rolls are allowed

Next ==
  \/ /\ active
     /\ IF Capped THEN Roll(turn)
        ELSE \/ Roll(turn) \/ SetTrap(turn)
             \/ RoundBet(turn) \/ WinBet(turn) \/ LoseBet(turn)
     /\ turn' = (turn + 1) % NumPlayers
     /\ turns' = IF turns < MaxTurns THEN turns + 1 ELSE turns
  \/ ~active /\ UNCHANGED vars          \* game over: terminal stutter

Spec == Init /\ [][Next]_vars

\* Weak fairness only says the game keeps taking turns; it does NOT force
\* anyone to roll. Termination must come from the turn cap.
LiveSpec == Spec /\ WF_vars(Next)

---------------------------------------------------------------------------
(* Bounds that keep model checking finite (bets and coins are unbounded) *)

StateBound == \A p \in Players : money[p] \in -MoneyBound..MoneyBound

\* Board-level view: identify states that differ only in coins. Exhaustive
\* for every board/trap/bet property; coin arithmetic is checked by trace
\* validation against the real engine instead.
\* Merging states that differ only in `turns` (below the cap) is sound for
\* safety: BFS keeps the earliest one, whose future includes every move the
\* later one can make (any free step may be a roll).
BoardView == <<track, traps, hasTrap, roundBets, winBets, loseBets, yet, active, turn, Capped, lastCamel>>
FullView  == <<track, traps, hasTrap, roundBets, winBets, loseBets, money, yet, active, turn, winners, Capped, lastCamel>> \* only `turns` itself is folded away


---------------------------------------------------------------------------
(* Invariants *)

TypeOK ==
  /\ track \in [Squares -> Seq(Camels)]
  /\ \A s \in Squares : traps[s] = NoTrap \/ (traps[s][1] \in TrapTypes /\ traps[s][2] \in Players)
  /\ hasTrap \in [Players -> BOOLEAN]
  /\ money \in [Players -> Int]
  /\ yet \subseteq Camels /\ yet # {}
  /\ active \in BOOLEAN /\ turn \in Players /\ winners \subseteq Players

\* Every camel is on the track exactly once.
CamelsConserved ==
  /\ \A c \in Camels : OnTrack(track, c)
  /\ \A s \in Squares : \A i, j \in 1..Len(track[s]) : i # j => track[s][i] # track[s][j]
  /\ \A s, s2 \in Squares : s # s2 => \A i \in 1..Len(track[s]), j \in 1..Len(track[s2]) :
                                         track[s][i] # track[s2][j]

\* Camels only ever leave a trap square, so no camel rests on a trap.
NoCamelOnTrap == \A s \in Squares : traps[s] # NoTrap => track[s] = <<>>

TrapsLegal ==
  \A s \in Squares : traps[s] # NoTrap =>
     /\ s \in 1..TrackLen-2
     /\ traps[s - 1] = NoTrap /\ traps[s + 1] = NoTrap

TrapFlagConsistent ==
  \A p \in Players :
     /\ hasTrap[p] <=> \E s \in Squares : traps[s] # NoTrap /\ traps[s][2] = p
     /\ \A s, s2 \in Squares : (traps[s] # NoTrap /\ traps[s2] # NoTrap /\
                                traps[s][2] = p /\ traps[s2][2] = p) => s = s2

GameBetsUnique ==
  \A p \in Players :
    LET mine == [i \in 1..Len(winBets) + Len(loseBets) |->
                   IF i <= Len(winBets) THEN winBets[i] ELSE loseBets[i - Len(winBets)]]
        idx  == {i \in DOMAIN mine : mine[i][2] = p}
    IN \A i, j \in idx : i # j => mine[i][1] # mine[j][1]

\* A new round starts clean.
FreshRoundIsClean ==
  (lastCamel # <<>> /\ yet = Camels) => (roundBets = <<>> /\ \A s \in Squares : traps[s] = NoTrap)

GameOverIffFinished == active <=> ~Finished(track)

WinnersCorrect ==
  /\ active => winners = {}
  /\ ~active => winners = ArgMax(money) /\ winners # {}

GameOverOnlyAtFinish == ~active => \E s \in Finish..TrackLen-1 : track[s] # <<>>

---------------------------------------------------------------------------
(* Liveness *)

\* Every game ends, whatever the players do (F3 fix). Checked under LiveSpec.
Termination == <>(~active)

---------------------------------------------------------------------------
(* Action properties *)

NoCamelMovesBackward ==
  [][\A c \in Camels : Pos(track', c) >= Pos(track, c)]_vars

\* Exactly the rolled camel and the camels above it move, together, by the
\* same amount; everyone else stays put.
StackCarry ==
  [][lastCamel' # <<>> =>
       LET c == lastCamel'[1] IN
       \A x \in Camels :
         IF Pos(track, x) = Pos(track, c) /\ Height(track, x) >= Height(track, c)
         THEN Pos(track', x) = Pos(track', c)
         ELSE Pos(track', x) = Pos(track, x)]_vars

\* Coins only change when dice are rolled (bets settle on rolls).
CoinsChangeOnlyOnRolls == [][(lastCamel' = <<>>) => money' = money]_vars

\* A player's trap disappears only at a round boundary (moving it keeps the
\* flag set). Was violated before camelup.MoveTrap validated first (F1).
TrapNotLostMidRound ==
  [][\A p \in Players : (hasTrap[p] /\ ~hasTrap'[p]) => yet' = Camels]_vars

=============================================================================
