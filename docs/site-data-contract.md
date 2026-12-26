# Site Data Contract (`Camel_Up_Cup_2K18` ↔ `tylerbarron.com`)

Cross-repository data contract and handoff invariants between the tournament
runner in `Camel_Up_Cup_2K18` and the website in `tylerbarron-dot-com`.

> **Authoritative source of truth:** The Zod schemas in
> `tylerbarron-dot-com/app/contracts/camelUpCup.ts`, which generate:
> - `tylerbarron-dot-com/docs/api/data/camel-up-cup-leaderboard.schema.json` (JSON Schema 2020-12)
> - `tylerbarron-dot-com/docs/api.md`
> - `tylerbarron-dot-com/docs/api/openapi.json`
>
> This document mirrors that contract for the producer side and supersedes the
> older July 2026 handoff memos (`SITE_HANDOFF_ELO.md`, `SITE_HANDOFF_SUBMITTED.md`).

---

## 1. Inbound Contract: Pending Queue (`FE → Runner`)

**Store:** Redis hash `camelup:pending` (no expiry; max 25 entries).  
**Producer:** `POST /api/camelUpCup/submit` in `tylerbarron-dot-com`.  
**Consumers:**
- `npm run camel:queue` (`tylerbarron-dot-com/scripts/camel-queue.mjs`) — lists,
  pulls `.py` files, and deletes played IDs (`done`).
- `/camel-up-cup` page loader (`fetchPendingSubmissions()`) — reads metadata
  only and **strips `code`** before sending anything to the browser.

### Schema: `CuPendingSubmission`

Each hash key is the submission `id`, and its value is JSON:

```json
{
  "id": "sub-00000000-0000-4000-8000-000000000001",
  "botName": "ExampleBot",
  "author": "PlayerName",
  "code": "class ExampleBot:\n    def move(self, player, gamestate):\n        return [0]\n",
  "submitted": "2026-12-21T12:00:00.000Z"
}
```

| Field | Type | Constraints | Notes |
| --- | --- | --- | --- |
| `id` | `string` | `/^sub-[0-9a-f-]{36}$/` | `sub-<uuid>`; Redis hash key |
| `botName` | `string` | `/^[A-Za-z][A-Za-z0-9_-]{2,23}$/` | 3–24 chars; starts with a letter |
| `author` | `string` | non-empty, ≤ 40 chars | Stored trimmed |
| `code` | `string` | ≤ 65,536 bytes (64 KB) | Python source; never exposed to browser |
| `submitted` | `string` | ISO-8601 UTC (`Date#toISOString()`) | Preserve verbatim into `leaderboard.json` |

### Producer / consumer alignment notes

1. **Independent runner validation:** The site performs fast-fail checks only.
   The tournament runner must independently enforce reserved/existing bot names
   (including house-bot prefixes) and run full AST validation
   (`lambda/sandbox.py`).
2. **Duplicate names:** If two queued entries share a `botName`,
   `camel-queue.mjs` appends the ID tail to the filename. Handle duplicate bot
   names explicitly before starting a run.
3. **Namespace isolation:** Load each submission in its own namespace and key
   standings by `botName`, not by Python class name.
4. **Allowed imports parity:** Keep `lambda/sandbox.py` (`ALLOWED_IMPORTS`) and
   `tylerbarron-dot-com/app/utils/camelUpCup/validation.server.ts`
   (`ALLOWED_IMPORTS`) aligned on the same 22 modules:
   `array`, `bisect`, `camelup`, `collections`, `copy`, `dataclasses`,
   `decimal`, `enum`, `fractions`, `functools`, `hashlib`, `heapq`,
   `itertools`, `math`, `operator`, `playerinterface`, `random`, `statistics`,
   `string`, `time`, `typing`, `uuid`.
5. **Queue metadata:** `npm run camel:queue -- pull` writes `.py` files only.
   Capture `id`, `botName`, `author`, and `submitted` from `npm run camel:queue`
   (or Redis) at intake.

---

## 2. Outbound Contract: Leaderboard (`Runner → FE`)

**Store:** S3 CDN bucket, key `images/camel-up/leaderboard.json`.  
**Served at:** `GET https://tylerbarron.com/images/camel-up/leaderboard.json`
(CloudFront `/images/*`, same-origin).  
**Headers:** `Content-Type: application/json`, `Cache-Control: public,max-age=30`.  
**Consumer:** `/camel-up-cup` loader (`fetchLeaderboard()`), validated via
`readStored(Leaderboard, text, 'camel-up/leaderboard.json')`.  
**Nightly check:** `npm run check:live` (`tylerbarron-dot-com/tests/live/contracts.test.ts`)
fetches the live CDN file and asserts `Leaderboard.safeParse(json).success`.

### Failure mode on contract mismatch

If **any** required field is missing or has the wrong type, `readStored()` logs
the Zod error and returns `null`, causing `/camel-up-cup` to hide the entire
standings table ("No tournament results yet"). Always run
`scripts/validate_leaderboard.py` before uploading.

### Schema: `CuLeaderboard`

Matches `tylerbarron-dot-com/docs/api/data/camel-up-cup-leaderboard.schema.json`
(`additionalProperties: false` on every object).

```json
{
  "updated": "2026-12-23T18:00:00+00:00",
  "totalGames": 200000,
  "lastSubmission": {
    "id": "sub-00000000-0000-4000-8000-000000000001",
    "botName": "ExampleBot",
    "author": "PlayerName"
  },
  "bots": [
    {
      "name": "tb-FabelFelix",
      "author": "Tyler Barron",
      "model": "Claude Fable 5",
      "note": null,
      "year": 2026,
      "builtin": true,
      "submitted": null,
      "elo": 1621.4,
      "wins": 14820.5,
      "games": 53333,
      "winPct": 27.8,
      "avgCoins": 24.6,
      "avgMoveMs": 12.4,
      "maxMoveMs": 184.2,
      "actions": {
        "game_lose": 4.2,
        "game_win": 6.8,
        "roll": 28.5,
        "round_bet": 51.3,
        "trap": 9.2
      }
    },
    {
      "name": "ExampleBot",
      "author": "PlayerName",
      "model": null,
      "note": null,
      "year": null,
      "builtin": false,
      "submitted": "2026-12-21T12:00:00.000Z",
      "elo": 1650.0,
      "wins": 16000.0,
      "games": 53333,
      "winPct": 30.0,
      "avgCoins": 26.2,
      "avgMoveMs": 45.0,
      "maxMoveMs": 850.0,
      "actions": {
        "game_lose": 4.0,
        "game_win": 7.0,
        "roll": 26.0,
        "round_bet": 53.0,
        "trap": 10.0
      }
    }
  ]
}
```

#### Top-level fields (`CuLeaderboard`)

| Field | Type | Required | Description |
| --- | --- | :---: | --- |
| `updated` | `string` | yes | ISO-8601 UTC timestamp when the board was generated |
| `totalGames` | `integer` | yes | Total games in the tournament (e.g. `200000`) |
| `lastSubmission` | `object` | no | Newest bot in the tournament: `{ id: string, botName: string, author: string \| null }` (all three required when present; no extra keys) |
| `bots` | `CuLeaderboardBot[]` | yes | Array of standings rows |
| `headToHead` | `CuHeadToHead[]` | no | One entry per pair of bots, for the Head to head table; the FE hides the table without it |

#### Bot entry fields (`CuLeaderboardBot`)

| Field | Type | Required | Description |
| --- | --- | :---: | --- |
| `name` | `string` | yes | Bot display name (must match `PendingSubmission.botName` for uploads) |
| `author` | `string \| null` | yes | Author name |
| `model` | `string \| null` | no | LLM that wrote the bot (house bots only; `null` or omit for uploads) |
| `note` | `string \| null` | no | Free-text provenance (house bots only; `null` or omit for uploads) |
| `year` | `integer \| null` | no | Year introduced (house bots only; `null` or omit for uploads) |
| `builtin` | `boolean` | yes | `true` for house bots, `false` for uploaded bots |
| `submitted` | `string \| null` | no | ISO-8601 UTC submission timestamp; `null` for house bots |
| `elo` | `number \| null` | no | Batch winner-take-all Bradley-Terry Elo (anchored at 1500), or `null` if unrated |
| `eloLow`, `eloHigh` | `number \| null` | no | 95% range for `elo`, for the Rating ranges chart; the FE hides the chart without them |
| `wins` | `number` | yes | Total wins (may be fractional when games tie) |
| `games` | `integer` | yes | Whole number of games played |
| `winPct` | `number` | yes | `0`–`100` percentage (e.g. `30.0`, rendered as `30.0%`) |
| `avgCoins` | `number` | yes | Average final coins per game |
| `avgMoveMs` | `number` | yes | Average move latency in ms |
| `maxMoveMs` | `number` | yes | Maximum move latency in ms |
| `actions` | `Record<string, number>` | yes | Action-type percentage map (`roll`, `trap`, `round_bet`, `game_win`, `game_lose`, etc.) |

#### Head-to-head fields (`CuHeadToHead`)

List each pair once, in either order. Leave out pairs with too few recorded games.

| Field | Type | Required | Description |
| --- | --- | :---: | --- |
| `bot`, `opponent` | `string` | yes | Two different `bots[].name` values |
| `games` | `integer` | yes | Recorded games with both bots at the table |
| `aheadPct` | `number` | yes | `0`–`100`: share of those games `bot` finished with more coins; ties count half |

---

## 3. Handoff Invariants

1. **No extra keys in the published `leaderboard.json`:**
   - The generated JSON Schema (`camel-up-cup-leaderboard.schema.json`) sets
     `"additionalProperties": false` on `CuLeaderboard`, `lastSubmission`, and
     `CuLeaderboardBot`.
   - Strip any local-only runner metadata (e.g. `localRun`) before uploading to
     S3; keep full run diagnostics in local `complete.json`.
2. **Exact `(name, submitted)` pairing for pending reconciliation:**
   - The FE hides a pending entry once `leaderboard.json` contains a bot with
     matching `name === PendingSubmission.botName` and matching `submitted`
     timestamp (same UTC second).
   - Copy `PendingSubmission.botName` and `PendingSubmission.submitted` verbatim
     into the scored bot's row rather than substituting tournament finish time.
3. **Integer fields stay JSON integers:**
   - `totalGames`, `bot.games`, and non-null `bot.year` must serialize as
     integers, not floats.
4. **S3/CDN deploy safety:**
   - Upload only to `images/camel-up/leaderboard.json` in the CDN bucket with
     `Cache-Control: public,max-age=30` and `Content-Type: application/json`.
   - Never commit a sample under `public/images/camel-up/` in the site repo
     (site deploys sync `public/images/` and would overwrite the live board).
   - Never move the board under `assets/` (asset sync prunes unknown keys).
5. **Display sorting:**
   - The FE computes rank, medals, and the Champion card by `elo` descending
     (ties broken by `winPct`, unrated last), independent of `bots[]` order.

---

## 4. Verification

Before uploading a candidate `leaderboard.json` to S3:

```bash
python3 scripts/validate_leaderboard.py /path/to/leaderboard.json
```

After uploading to S3 and waiting ~30s for CloudFront, run in the website repo:

```bash
npm run check:live
```
