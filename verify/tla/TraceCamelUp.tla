---------------------------- MODULE TraceCamelUp ----------------------------
(* Trace validation: each recorded engine game must be a behaviour of Spec. *)
(* A step the spec cannot reproduce leaves TraceNext disabled before the end *)
(* of the trace, which TLC reports as a deadlock (with the offending trace). *)
EXTENDS CamelUp, TraceData

VARIABLES ti, tj   \* which trace, which step

Fn(seq) == [s \in 0..Len(seq) - 1 |-> seq[s + 1]]

Matches(st) ==
  /\ track = Fn(st.track) /\ traps = Fn(st.traps) /\ hasTrap = Fn(st.hasTrap)
  /\ roundBets = st.roundBets /\ winBets = st.winBets /\ loseBets = st.loseBets
  /\ money = Fn(st.money) /\ yet = st.yet /\ active = st.active
  /\ turn = st.turn /\ winners = st.winners
  /\ turns = IF st.turns < MaxTurns THEN st.turns ELSE MaxTurns

MatchesNext(st) ==
  /\ track' = Fn(st.track) /\ traps' = Fn(st.traps) /\ hasTrap' = Fn(st.hasTrap)
  /\ roundBets' = st.roundBets /\ winBets' = st.winBets /\ loseBets' = st.loseBets
  /\ money' = Fn(st.money) /\ yet' = st.yet /\ active' = st.active
  /\ turn' = st.turn /\ winners' = st.winners
  /\ turns' = IF st.turns < MaxTurns THEN st.turns ELSE MaxTurns

\* What the spec says the attempted move must do from the current state.
\* Checking it makes validation two-way: the engine may not reject a move the
\* spec accepts (e.g. a legal trap turned into a roll) or vice versa.
ExpectedKind(mv) ==
  LET p == turn
      base == IF hasTrap[p] THEN OwnTrapCleared(p) ELSE traps
  IN CASE Capped -> "roll"                  \* turn cap: everything rolls
       [] mv.code = 0 -> "roll"
       [] mv.code = 1 -> IF mv.a \in TrapTypes /\ mv.b \in 1..TrackLen-2 /\ CanPlace(base, mv.b)
                         THEN "trap"
                         ELSE "roll"
       [] mv.code = 2 -> IF mv.a \in Camels THEN "round_bet" ELSE "roll"
       [] mv.code = 3 -> IF mv.a \in Camels \ GameCamelsOf(p) THEN "win_bet" ELSE "roll"
       [] mv.code = 4 -> IF mv.a \in Camels \ GameCamelsOf(p) THEN "lose_bet" ELSE "roll"
       [] OTHER -> "roll"

\* ...and with the attempted arguments, not some other legal ones.
ArgsHonoured(mv) ==
  /\ lastAct' = "trap"      => traps'[mv.b] = <<mv.a, turn>>
  /\ lastAct' = "round_bet" => roundBets'[Len(roundBets')] = <<mv.a, turn>>
  /\ lastAct' = "win_bet"   => winBets'[Len(winBets')] = <<mv.a, turn>>
  /\ lastAct' = "lose_bet"  => loseBets'[Len(loseBets')] = <<mv.a, turn>>

TraceInit ==
  /\ ti \in 1..Len(Traces) /\ tj = 1
  /\ Matches(Traces[ti][1])
  /\ lastAct = "init" /\ lastCamel = <<>>

\* The engine's start must be a legal start. This is an INVARIANT, not part of
\* TraceInit: a TraceInit conjunct that fails yields no initial state for that
\* trace, so TLC would drop the game and still report success (a corrupted
\* GameState() in every game gave "0 distinct states ... No error").
StartLegal ==
  tj = 1 =>
    /\ IsStartTrack(track)
    /\ traps = [s \in Squares |-> NoTrap] /\ hasTrap = [p \in Players |-> FALSE]
    /\ roundBets = <<>> /\ winBets = <<>> /\ loseBets = <<>>
    /\ money = [p \in Players |-> StartMoney] /\ yet = Camels
    /\ active /\ turn = 0 /\ turns = 0 /\ winners = {}

TraceNext ==
  \/ /\ tj < Len(Traces[ti])
     /\ active                               \* only a live game takes steps
     /\ Next
     /\ MatchesNext(Traces[ti][tj + 1])
     /\ lastAct' = ExpectedKind(Traces[ti][tj + 1].move)
     /\ ArgsHonoured(Traces[ti][tj + 1].move)
     /\ tj' = tj + 1 /\ ti' = ti
  \/ /\ tj = Len(Traces[ti]) /\ ~active      \* trace fully consumed at game end
     /\ UNCHANGED <<vars, ti, tj>>

TraceSpec == TraceInit /\ [][TraceNext]_<<vars, ti, tj>>
=============================================================================
