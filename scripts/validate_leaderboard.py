#!/usr/bin/env python3
"""
Validate a candidate leaderboard.json against the tylerbarron.com data contract
(CuLeaderboard / CuLeaderboardBot in tylerbarron-dot-com/app/contracts/camel-up-cup.ts).

Usage:
    python3 scripts/validate_leaderboard.py path/to/leaderboard.json
    python3 scripts/validate_leaderboard.py --public full.json leaderboard.json

The second form keeps only the fields the page shows, checks that, and writes it.
Exit code 0 if valid; 1 with a list of contract violations otherwise.
"""

from datetime import datetime
import json
import math
import sys

# The published file is public: these are the fields the page shows, and nothing else.
ALLOWED_TOP = {"updated", "totalGames", "bots", "headToHead"}
REQUIRED_TOP = {"updated", "totalGames", "bots"}

ALLOWED_BOT = {
    "name",
    "author",
    "model",
    "note",
    "year",
    "builtin",
    "submitted",
    "elo",
    "wins",
    "games",
    "winPct",
    "avgCoins",
    "maxMoveMs",
}
HEAD_TO_HEAD = {"bot", "opponent", "games", "aheadPct"}
REQUIRED_BOT = {
    "name",
    "author",
    "builtin",
    "wins",
    "games",
    "winPct",
    "avgCoins",
    "maxMoveMs",
}


def _is_int(value):
    return type(value) is int


def _is_finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _is_iso_timestamp(value):
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def public_board(board):
    """A copy of a runner's board with only the fields the page shows."""
    public = {k: v for k, v in board.items() if k in ALLOWED_TOP}
    public["bots"] = [{k: v for k, v in bot.items() if k in ALLOWED_BOT} for bot in board["bots"]]
    return public


def validate_leaderboard(board):
    """Return a list of human-readable contract violations (empty = valid)."""
    errors = []

    if not isinstance(board, dict):
        return ["top-level JSON value must be an object"]

    missing_top = REQUIRED_TOP - board.keys()
    extra_top = board.keys() - ALLOWED_TOP
    if missing_top:
        errors.append(f"missing top-level keys: {sorted(missing_top)}")
    if extra_top:
        errors.append(
            f"unexpected top-level keys (additionalProperties: false): {sorted(extra_top)}"
        )

    if "updated" in board and not _is_iso_timestamp(board["updated"]):
        errors.append(f"'updated' must be an ISO-8601 timestamp string, got {board['updated']!r}")

    if "totalGames" in board and (not _is_int(board["totalGames"]) or board["totalGames"] < 0):
        errors.append(f"'totalGames' must be a non-negative int, got {board['totalGames']!r}")

    bots = board.get("bots")
    if not isinstance(bots, list):
        errors.append("'bots' must be a list")
        return errors

    seen_names = set()
    for i, bot in enumerate(bots):
        label = f"bots[{i}]"
        if not isinstance(bot, dict):
            errors.append(f"{label} must be an object")
            continue

        name = bot.get("name")
        if isinstance(name, str) and name:
            label = f"bots[{i}] ({name})"
            if name in seen_names:
                errors.append(f"{label}: duplicate bot name")
            seen_names.add(name)
        else:
            errors.append(f"{label}: 'name' must be a non-empty string")

        missing_bot = REQUIRED_BOT - bot.keys()
        extra_bot = bot.keys() - ALLOWED_BOT
        if missing_bot:
            errors.append(f"{label}: missing keys: {sorted(missing_bot)}")
        if extra_bot:
            errors.append(
                f"{label}: unexpected keys (additionalProperties: false): {sorted(extra_bot)}"
            )

        for str_or_null in ("author", "model", "note"):
            if str_or_null in bot and bot[str_or_null] is not None and not isinstance(bot[str_or_null], str):
                errors.append(f"{label}.{str_or_null} must be a string or null")

        if "year" in bot and bot["year"] is not None and not _is_int(bot["year"]):
            errors.append(f"{label}.year must be an int or null, got {bot['year']!r}")

        if "builtin" in bot and type(bot["builtin"]) is not bool:
            errors.append(f"{label}.builtin must be a bool, got {bot['builtin']!r}")

        if "submitted" in bot and bot["submitted"] is not None:
            if not _is_iso_timestamp(bot["submitted"]):
                errors.append(f"{label}.submitted must be ISO-8601 or null, got {bot['submitted']!r}")

        if bot.get("elo") is not None and not _is_finite_number(bot["elo"]):
            errors.append(f"{label}.elo must be a finite number or null, got {bot['elo']!r}")

        if "games" in bot and (not _is_int(bot["games"]) or bot["games"] < 0):
            errors.append(f"{label}.games must be a non-negative int, got {bot['games']!r}")

        for num_field in ("wins", "winPct", "avgCoins", "maxMoveMs"):
            if num_field in bot and not _is_finite_number(bot[num_field]):
                errors.append(f"{label}.{num_field} must be a finite number, got {bot[num_field]!r}")

    if "headToHead" in board:
        errors.extend(_check_head_to_head(board["headToHead"], seen_names))

    return errors


def _check_head_to_head(pairs, names):
    if not isinstance(pairs, list):
        return ["'headToHead' must be a list"]
    errors, seen = [], set()
    for i, pair in enumerate(pairs):
        label = f"headToHead[{i}]"
        if not isinstance(pair, dict) or pair.keys() != HEAD_TO_HEAD:
            errors.append(f"{label} must be an object with exactly the keys {sorted(HEAD_TO_HEAD)}")
            continue
        bots = (pair["bot"], pair["opponent"])
        if not all(isinstance(b, str) and b in names for b in bots) or bots[0] == bots[1]:
            errors.append(f"{label} must name two different bots on the board, got {bots!r}")
            continue
        if frozenset(bots) in seen:
            errors.append(f"{label}: duplicate pair {bots!r}")
        seen.add(frozenset(bots))
        if not _is_int(pair["games"]) or pair["games"] < 1:
            errors.append(f"{label}.games must be a positive int, got {pair['games']!r}")
        if not _is_finite_number(pair["aheadPct"]) or not 0 <= pair["aheadPct"] <= 100:
            errors.append(f"{label}.aheadPct must be 0-100, got {pair['aheadPct']!r}")
    return errors


def main(argv):
    make_public = len(argv) == 4 and argv[1] == "--public"
    if len(argv) != 2 and not make_public:
        print(f"usage: {argv[0]} [--public full.json] leaderboard.json", file=sys.stderr)
        return 2

    try:
        with open(argv[2] if make_public else argv[1], encoding="utf-8") as f:
            board = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"FAIL: could not read JSON ({e})", file=sys.stderr)
        return 1

    if make_public:
        board = public_board(board)
    errors = validate_leaderboard(board)
    if errors:
        print(f"FAIL: {len(errors)} contract violation(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    if make_public:
        with open(argv[3], "w", encoding="utf-8") as f:
            json.dump(board, f)
    print(f"OK: {len(board['bots'])} bots, {board['totalGames']} games")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
