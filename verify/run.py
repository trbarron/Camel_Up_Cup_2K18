"""Verification loop for the Camel Up engine (camelup.py).

  python3 verify/run.py            full loop (~4 min)
  python3 verify/run.py --fast     skip mutation self-tests
  python3 verify/run.py --games 500 --seed 42

Stages, each compared against verify/expectations.txt:
  1. TLC model checking of CamelUp.tla on small boards (exhaustive).
  2. Trace validation: chaos games on the real engine replayed by TLC
     against the spec with the real constants (5 camels, 4 seats, 29 squares).
  3. Mutation self-test: seeded bugs in the spec MUST break trace
     validation (or the named model check), proving the checks have teeth.
  4. Engine fuzzing for what the spec abstracts (payload types, game length).

Exit 0 iff every result matches its expectation. A known finding that
starts passing also exits 1: flip its line in expectations.txt to `pass`
so the fix is locked in.
"""
import argparse
import hashlib
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TLA = os.path.join(HERE, "tla")
JAR = os.path.join(HERE, ".tools", "tla2tools.jar")
JAR_URL = "https://github.com/tlaplus/tlaplus/releases/download/v1.7.4/tla2tools.jar"
JAR_SHA256 = "936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88"

MODEL_CHECKS = ["MC_Board", "MC_Bets", "MC_Live"]

# (name, exact text in CamelUp.tla, replacement[, killer]). Each must be caught
# by its killer: "trace" (default) or a model-check config.
MUTANTS = [
    ("minus_trap_stacks_on_top",
     "THEN moving \\o tr1[dest]   \\* -1: slide UNDER", "THEN tr1[dest] \\o moving"),
    ("rolling_drops_own_trap",  # F1-style: a roll must leave the roller's trap alone
     "Roll(p) == \\E c \\in yet, d \\in 1..3 : RollWith(p, c, d, traps, hasTrap, \"roll\")",
     "Roll(p) == \\E c \\in yet, d \\in 1..3 : RollWith(p, c, d, [s \\in Squares |-> IF traps[s] # NoTrap "
     "/\\ traps[s][2] = p THEN NoTrap ELSE traps[s]], [hasTrap EXCEPT ![p] = FALSE], \"roll\")"),
    ("no_turn_cap", "Capped == turns >= MaxTurns", "Capped == FALSE"),
    ("no_turn_cap", "Capped == turns >= MaxTurns", "Capped == FALSE", "MC_Live"),
    ("roller_unpaid", "m2     == [m1 EXCEPT ![p] = @ + 1]", "m2     == [m1 EXCEPT ![p] = @ + 0]"),
    ("trap_owner_unpaid", "[money EXCEPT ![trs[land][2]] = @ + 1]", "money"),
    ("round_leader_pays_4", "RoundFirstPay  == <<5, 3, 2, 0>>", "RoundFirstPay  == <<4, 3, 2, 0>>"),
    ("wrong_round_bet_free", "[m EXCEPT ![b[2]] = @ - 1], n1, n2)", "m, n1, n2)"),
    ("game_winner_pays_7", "GamePay        == <<8, 5, 3, 1>>", "GamePay        == <<7, 5, 3, 1>>"),
    ("can_trap_next_to_trap", "/\\ trs[sq - 1] = NoTrap /\\ trs[sq] = NoTrap /\\ trs[sq + 1] = NoTrap",
     "/\\ trs[sq] = NoTrap"),
    ("rebet_same_winner_allowed",
     "{winBets[i][1]  : i \\in {i \\in 1..Len(winBets)  : winBets[i][2]  = p}} \\cup", "{} \\cup"),
]


def find_java():
    candidates = [os.environ.get("JAVA"),
                  os.path.join(os.environ.get("JAVA_HOME", "/nonexistent"), "bin", "java"),
                  "/opt/homebrew/opt/openjdk/bin/java", "/usr/local/opt/openjdk/bin/java",
                  shutil.which("java")]
    for c in candidates:
        if c and os.path.exists(c) and subprocess.run([c, "-version"], capture_output=True).returncode == 0:
            return c
    sys.exit("No working Java runtime. Install one (macOS: brew install openjdk) or set JAVA=/path/to/java.")


def ensure_jar():
    if not os.path.exists(JAR):
        os.makedirs(os.path.dirname(JAR), exist_ok=True)
        print("downloading", JAR_URL)
        urllib.request.urlretrieve(JAR_URL, JAR)
    digest = hashlib.sha256(open(JAR, "rb").read()).hexdigest()
    if digest != JAR_SHA256:
        sys.exit(f"{JAR} sha256 {digest} != pinned {JAR_SHA256}; delete it to re-download.")


def tlc(java, srcdir, module, cfg, workers="auto"):
    # Run in a scratch copy: TLC drops *_TTrace_* files next to the spec on errors.
    meta = tempfile.mkdtemp(prefix="tlc-")
    workdir = os.path.join(meta, "spec")
    shutil.copytree(srcdir, workdir, ignore=shutil.ignore_patterns("*_TTrace_*", "states"))
    try:
        out = subprocess.run(
            [java, "-XX:+UseParallelGC", "-cp", JAR, "tlc2.TLC", "-workers", str(workers),
             "-config", cfg + ".cfg", "-metadir", meta, module + ".tla"],
            cwd=workdir, capture_output=True, text=True).stdout
    finally:
        shutil.rmtree(meta, ignore_errors=True)
    if "Model checking completed. No error has been found." in out:
        n = distinct_states(out)
        return "pass", f"{n if n is not None else '?'} distinct states", out
    if "Parsing or semantic analysis failed" in out or "Could not find or load main class" in out:
        return "error", "TLC could not run the spec (parse/semantic error)", out
    errors = [l for l in out.splitlines() if l.startswith("Error")]
    return "fail", (errors[0] if errors else out.strip().splitlines()[-1]), out


def distinct_states(out):
    # The final summary reads "N distinct states found, M states left"; progress
    # lines read "N distinct states found (R ds/min)" and must not match.
    m = re.search(r"([\d,]+) distinct states found, ", out)
    return int(m.group(1).replace(",", "")) if m else None


def validate_trace(java, workdir, n_states, workers="auto"):
    """TLC replay of workdir/TraceData.tla. A trace TLC never starts is skipped
    without an error, so a pass must also have checked every recorded state."""
    got, detail, out = tlc(java, workdir, "TraceCamelUp", "TraceCamelUp", workers)
    checked = distinct_states(out)
    if got == "pass" and checked != n_states:
        return "fail", f"only {checked} of {n_states} trace states checked: a trace was skipped", out
    return got, detail, out


def load_expectations():
    exp = {}
    for line in open(os.path.join(HERE, "expectations.txt")):
        line = line.split("#")[0].strip()
        if line:
            key, val = line.split()
            exp[key] = val
    return exp


def expected(exp, key):
    if key in exp:
        return exp[key]
    prefix = key.split(":")[0] + ":*"
    return exp.get(prefix, "pass")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", type=int, default=200)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--fast", action="store_true", help="skip mutation self-tests")
    ap.add_argument("-v", "--verbose", action="store_true", help="print TLC output of mismatches")
    args = ap.parse_args()
    seed = args.seed if args.seed is not None else random.randrange(10**6)

    java = find_java()
    ensure_jar()
    exp = load_expectations()
    results = []  # (key, got, detail, tlc_output)

    def record(key, got, detail, out=""):
        want = expected(exp, key)
        ok = got == want
        results.append((key, ok))
        tag = "ok " if ok else "MISMATCH"
        print(f"[{tag}] {key:<34} {got:<4} (expected {want})  {detail}", flush=True)
        if not ok and args.verbose and out:
            print(out)

    print(f"== 1. model checking ({TLA})")
    for cfg in MODEL_CHECKS:
        got, detail, out = tlc(java, TLA, "CamelUp", cfg)
        record("tlc:" + cfg, got, detail, out)

    print(f"== 2. trace validation: {args.games} chaos games on the real engine, seed {seed}")
    gen = subprocess.run([sys.executable, os.path.join(HERE, "trace_gen.py"), str(args.games), str(seed)],
                         capture_output=True, text=True)
    if gen.returncode != 0:
        record("trace", "fail", "trace_gen crashed: " + gen.stderr.strip().splitlines()[-1])
    else:
        work = tempfile.mkdtemp(prefix="camelup-trace-")
        for f in os.listdir(TLA):
            if f.endswith((".tla", ".cfg")) and f != "TraceData.tla":
                shutil.copy(os.path.join(TLA, f), work)
        with open(os.path.join(work, "TraceData.tla"), "w") as fh:
            fh.write(gen.stdout)
        n_states = int(re.search(r"(\d+) states", gen.stderr).group(1))
        got, detail, out = validate_trace(java, work, n_states)
        record("trace", got, gen.stderr.strip() + "; " + detail, out)

        if not args.fast:
            print("== 3. mutation self-test (each seeded spec bug must break trace validation)")
            pristine = open(os.path.join(TLA, "CamelUp.tla")).read()
            for name, old, new, *killer in MUTANTS:
                killer = killer[0] if killer else "trace"
                key = "mutant:" + name + ("" if killer == "trace" else "@" + killer)
                if pristine.count(old) != 1:
                    record(key, "stale", "mutation anchor not found once in CamelUp.tla")
                    continue
                with open(os.path.join(work, "CamelUp.tla"), "w") as fh:
                    fh.write(pristine.replace(old, new))
                if killer == "trace":
                    got, detail, _ = validate_trace(java, work, n_states)
                else:
                    got, detail, _ = tlc(java, work, "CamelUp", killer)
                record(key, got, ("killed: " + detail) if got == "fail" else "SURVIVED: check misses this rule")
            with open(os.path.join(work, "CamelUp.tla"), "w") as fh:
                fh.write(pristine)
        shutil.rmtree(work, ignore_errors=True)

    print("== 4. engine fuzzing (outside the spec's typed-action abstraction)")
    fz = subprocess.run([sys.executable, os.path.join(HERE, "fuzz_engine.py")], capture_output=True, text=True)
    for line in fz.stdout.splitlines():
        name, status, *rest = line.split(" ", 2)
        record("fuzz:" + name, status.lower(), rest[0] if rest else "")
    if fz.returncode != 0:
        record("fuzz", "fail", fz.stderr.strip().splitlines()[-1])

    bad = [k for k, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} match expectations (seed {seed})")
    if bad:
        print("mismatched: " + ", ".join(bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
