# Bot Submission Playbook

Operator runbook for processing new Camel Up Cup bot submissions end to end.
For the exact JSON schemas and cross-repo handoff requirements with
`tylerbarron.com`, see the [Site Data Contract](site-data-contract.md).

---

## End-to-End Flow

1. **Submit (website):** A contributor uploads a `.py` file on
   `tylerbarron.com/camel-up-cup` (`POST /api/camel-up-cup/submit`). The site runs
   fast checks, queues the submission in Redis (`camelup:pending`), and sends a
   notification email. **The site never executes submitted code.**
2. **Pending display (FE):** `/camel-up-cup` reads submission metadata from
   `camelup:pending` (stripping `code`) and automatically lists waiting bots at
   the bottom of the Standings table with a `pending calculation` badge. No FE
   code changes are needed for new submissions.
3. **Intake & review (local):** Pull waiting submissions with
   `npm run camel:queue`, read every file manually, keep submitted sources in a
   private directory outside git, and run static + smoke checks in an isolated
   container.
4. **Cup run (local):** Run the tournament at full Cup scale (200,000 games /
   800,000 seat results) in isolated containers using proportional matchup
   allocation, prior-checkpoint reuse, a 5% replay audit, and atomic batching.
5. **Review, publish & cleanup (manual):** Review errors, timeouts, and replay
   comparisons; strip any local-only metadata; validate `leaderboard.json`
   against the site contract; upload to the CDN bucket; verify the live page;
   and clear the played submission IDs from Redis.

Publication and queue cleanup are **always manual** separate steps. Tournament
workers never hold cloud or database credentials.

---

## Operational Decisions

### 1. Local containerized Cup instead of AWS Lambda

- The legacy auto-invoking AWS Lambda (`lambda/handler.py`) is retired from the
  live submission path: running untrusted code on AWS required extra locking and
  cost controls and played too few games for tight standings to stabilize.
- Submissions queue in Redis (`camelup:pending`) and are run manually in local
  isolated containers at **200,000 games**.

### 2. Proportional Sampling, Prior Checkpoint Reuse & 5% Replay Audit

When a verified 200,000-game checkpoint (`state.pkl`) already exists for the
incumbent roster, replaying all 200,000 games from scratch is unnecessary:

- **Preserve uniform 4-player matchup proportions:** For $N$ total bots there
  are $\binom{N}{4}$ four-bot combinations. Partition the 200,000-game budget
  proportionally across incumbent-only, single-entrant, and multi-entrant table
  types (rounding to 200,000 total so shared multi-entrant games count once):
  - **1 new bot ($N-1 \to N$):** fraction $4/N$ of tables include the entrant;
    $(N-4)/N$ are incumbent-only.
  - **$k$ new bots:** partition $\binom{N}{4}$ by how many entrants appear at
    the table so each entrant plays $\approx 200{,}000 \times 4/N$ games and
    multi-entrant tables count once.
- **Verify and reuse unchanged incumbent games without replacement:** Before
  sampling, verify that the prior checkpoint reproduces the current live
  `leaderboard.json` for every incumbent (accounting for any legacy bot-name
  aliases). Draw incumbent-only games without replacement, independent of
  scores.
- **5% replay audit:** Replay 5% of the sampled incumbent-only tables (same four
  bots and seat order, fresh dice). Only the **replayed** results enter the new
  standings; write paired old-vs-new aggregates to `replay_comparison.json` to
  spot environment or runtime drift.
- **Seat balance & authoritative logs:** Shuffle seats uniformly across
  positions 0–3 for every newly scheduled table and verify seat balance before
  launching. Treat saved game rows as the authoritative record (private bot RNGs
  and time limits can cause reruns to differ).

### 3. Mid-Run Handoff When Another Bot Arrives

If another submission arrives while a Cup run is already in progress:

- **Preserve completed work:** Stop and disable the in-flight run units (leaving
  the old run directory intact) and copy every complete atomic batch file
  byte-for-byte into the new run directory with a SHA-256 manifest.
- **Keep the schedule prefix:** Retain prior job assignments through the highest
  saved batch plus any unflushed in-flight gap slots; re-run only the unsaved
  gap batches. Never replay a saved batch twice.
- **Resample only the suffix:** Trim the retained-incumbent list and fill the
  remaining quotas without replacement from the prior suffix plus newly drawn
  tables for the additional entrant, then shuffle the suffix.

### 4. Validation, Namespace Isolation & Pre-Run Testing

- **Keep submissions verbatim and private:** Run submitted source unchanged and
  store it only in a private run directory outside this public repository.
- **Validate independently in the runner:**
  - Read every submitted `.py` file manually before executing it.
  - Run the Cup's full AST validator (`lambda/sandbox.py`) on every uploaded bot
    (allowlisted stdlib imports, banned builtins, no dunder attributes, class
    with `move(player, gamestate)`).
  - Explicitly check `botName` against reserved house/test names and existing
    board names; decide deliberately how to handle duplicate names.
- **Isolate module namespaces by submission name:** Different submissions may
  define the same Python class name. Load each file into its own namespace and
  identify bots strictly by submission `botName`, never by class name.
- **Test before live scoring:**
  1. Run a short smoke test (e.g. 3 games) under the 5-second per-move limit
     inside the target container image (zero errors, zero timeouts).
  2. When an author submits multiple entries, run a quick unscored check on
     matched positions to confirm they are distinct, working submissions.
  3. Before attaching any new or modified runner/helper worker to a live run,
     test it in an isolated temp/sandbox directory (assignment validation,
     wrong-seat / bad-hash / duplicate rejection, lease expiration and reclaim,
     and a read-only scoring check on copied data) so test artifacts can never
     enter live results.

### 5. Execution Consistency & Container Sandboxing

- **Pure-Python execution for new games:** Run all newly played games (including
  replays) on a pinned CPython image with pure-Python house bot implementations
  and startup checks confirming no optional accelerators are active. Do not
  describe retained historical games as pure-Python unless verified.
- **Container boundary:**
  - Pinned Python image digest.
  - Unprivileged user, `--network none`, read-only root filesystem, dropped
    Linux capabilities, read-only input mount, dedicated writable output path,
    explicit CPU and memory caps, and zero cloud/database credentials.
  - Enforce the 5-second per-move wall-clock limit (`SIGALRM`); track move
    errors and timeouts separately.
- **Batching & multi-worker hygiene:**
  - Write results in atomic multi-game batches so an interrupted worker never
    corrupts the tally; keep play and final scoring as separate guarded steps.
  - If using optional additional worker hosts, verify input manifest hashes,
    use expiring batch leases, validate every returned batch (schedule hash,
    seats, scores, bounds) before atomic single-write acceptance, and record
    per-host counts in local metadata.

### 6. Scoring, Telemetry & Frontend Reconciliation

- **Full-Cup metrics:** `wins` (ties split evenly), `games`, `winPct`,
  `avgCoins`, and batch winner-take-all Bradley-Terry `elo` (`_fit_elo` in
  `lambda/handler.py`) cover all 200,000 final games.
- **Current-run-only telemetry:** `avgMoveMs`, `maxMoveMs`, and `actions`
  percentages cover only newly played games in the current run when the prior
  checkpoint stored whole-run aggregates rather than per-game move stats. Keep
  telemetry coverage notes in local run artifacts (`complete.json`), **not** in
  the published CDN `leaderboard.json`. `avgMoveMs` and `actions` are private:
  they describe how a bot plays and the page doesn't show them.
- **FE pending-bot handoff:** Copy each submission's exact `botName` and
  `submitted` ISO-8601 UTC timestamp from Redis `camelup:pending` into
  `leaderboard.json`. The website automatically hides pending rows once the
  matching `(name, submitted)` entry appears on the published board.

---

## Future Submission Checklist

### A. Intake (in the website repo)

- [ ] Inspect waiting submissions and record each entry's `id`, `botName`,
      `author`, and exact `submitted` timestamp:
      ```bash
      npm run camel:queue
      ```
      *(Note: `camel:queue -- pull` writes `.py` files only, so keep the
      metadata from `list` or Redis for scoring and cleanup.)*
- [ ] Pull the `.py` files into a private staging directory outside git:
      ```bash
      npm run camel:queue -- pull /path/to/private-staging
      ```
- [ ] Confirm `/camel-up-cup` displays the waiting bot(s) as
      `pending calculation` (no FE edits needed).

### B. Review & Pre-Flight Checks

- [ ] Read every submitted `.py` file manually.
- [ ] Verify `botName` does not collide with reserved house/test names or
      existing leaderboard entries.
- [ ] Run the AST validator (`lambda/sandbox.py`) on all uploaded bots.
- [ ] Load each submission in an isolated namespace keyed by `botName`.
- [ ] Verify the prior 200,000-game `state.pkl` reproduces the current live
      `leaderboard.json` before sampling.
- [ ] Run the smoke test (5s per-move limit) inside the pinned, network-disabled
      container and confirm zero errors/timeouts.
- [ ] If using any new/changed worker or helper setup, pass isolated sandbox
      tests and a read-only scoring check first.

### C. Tournament Run

- [ ] Generate the $N$-bot 200,000-game schedule (proportional to
      $\binom{N}{4}$, 5% incumbent replay audit, balanced seat shuffling).
- [ ] Snapshot inputs and record SHA-256 manifests (plus a handoff manifest if
      carrying over batches from a prior interrupted run).
- [ ] Start play and verify a read-only scoring check passes after the first
      batches with zero errors/timeouts.
- [ ] Keep private run logs, bot sources, and raw game artifacts in the private
      run directory (never commit them to git).

### D. Review, Publish & Cleanup

- [ ] Inspect `complete.json` (200,000 total games, 800,000 seats, errors,
      timeouts) and `replay_comparison.json`.
- [ ] Confirm each new bot has `builtin: false` and the exact `name` and
      `submitted` timestamp from `camelup:pending`.
- [ ] Strip any local-only metadata fields (such as `localRun`) from the
      candidate `leaderboard.json`, and any field the page doesn't show, by
      making the public copy (this also validates it):
      ```bash
      python3 scripts/validate_leaderboard.py --public /path/to/full.json /path/to/leaderboard.json
      ```
- [ ] Upload to S3 key `images/camel-up/leaderboard.json` with
      `Content-Type: application/json` and `Cache-Control: public,max-age=30`.
      *(Never place a copy under `public/images/camel-up/` in the site repo.)*
- [ ] Wait ~30s for CloudFront TTL and verify `https://tylerbarron.com/camel-up-cup`
      shows the updated standings and hides the newly scored pending rows.
- [ ] Run live contract checks in the website repo:
      ```bash
      npm run check:live
      ```
- [ ] Remove only the played submission IDs from Redis (in the website repo):
      ```bash
      npm run camel:queue -- done <sub-id-1> <sub-id-2>
      ```
- [ ] Confirm `npm run camel:queue` lists only unplayed bots (if any).
