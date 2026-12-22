#!/usr/bin/env python3
"""
Validate a candidate leaderboard.json against the tylerbarron.com data contract
(CuLeaderboard / CuLeaderboardBot in tylerbarron-dot-com/app/contracts/camelUpCup.ts).

Usage:
    python3 scripts/validate_leaderboard.py path/to/leaderboard.json

Exit code 0 if valid; 1 with a list of contract violations otherwise.
"""

from datetime import datetime
import json
import math
import sys

ALLOWED_TOP = {"updated", "totalGames", "lastSubmission", "bots"}
REQUIRED_TOP = {"updated", "totalGames", "bots"}

ALLOWED_LAST_SUB = {"id", "botName", "author"}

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
    "avgMoveMs",
    "maxMoveMs",
    "actions",
}
REQUIRED_BOT = {
    "name",
    "author",
    "builtin",
    "wins",
    "games",
    "winPct",
    "avgCoins",
    "avgMoveMs",
    "maxMoveMs",
    "actions",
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

    if "lastSubmission" in board:
        ls = board["lastSubmission"]
        if not isinstance(ls, dict):
            errors.append("'lastSubmission' must be an object")
        else:
            missing_ls = ALLOWED_LAST_SUB - ls.keys()
            extra_ls = ls.keys() - ALLOWED_LAST_SUB
            if missing_ls:
                errors.append(f"lastSubmission missing keys: {sorted(missing_ls)}")
            if extra_ls:
                errors.append(f"lastSubmission unexpected keys: {sorted(extra_ls)}")
            if "id" in ls and not isinstance(ls["id"], str):
                errors.append("lastSubmission.id must be a string")
            if "botName" in ls and not isinstance(ls["botName"], str):
                errors.append("lastSubmission.botName must be a string")
            if "author" in ls and ls["author"] is not None and not isinstance(ls["author"], str):
                errors.append("lastSubmission.author must be a string or null")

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

        if "elo" in bot and bot["elo"] is not None and not _is_finite_number(bot["elo"]):
            errors.append(f"{label}.elo must be a finite number or null, got {bot['elo']!r}")

        if "games" in bot and (not _is_int(bot["games"]) or bot["games"] < 0):
            errors.append(f"{label}.games must be a non-negative int, got {bot['games']!r}")

        for num_field in ("wins", "winPct", "avgCoins", "avgMoveMs", "maxMoveMs"):
            if num_field in bot and not _is_finite_number(bot[num_field]):
                errors.append(f"{label}.{num_field} must be a finite number, got {bot[num_field]!r}")

        if "actions" in bot:
            actions = bot["actions"]
            if not isinstance(actions, dict):
                errors.append(f"{label}.actions must be an object")
            else:
                for k, v in actions.items():
                    if not isinstance(k, str) or not _is_finite_number(v):
                        errors.append(f"{label}.actions[{k!r}] must map string -> finite number")

    return errors


def main(argv):
    if len(argv) != 2:
        print(f"usage: {argv[0]} path/to/leaderboard.json", file=sys.stderr)
        return 2

    try:
        with open(argv[1], encoding="utf-8") as f:
            board = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"FAIL: could not read JSON ({e})", file=sys.stderr)
        return 1

    errors = validate_leaderboard(board)
    if errors:
        print(f"FAIL: {len(errors)} contract violation(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"OK: {len(board['bots'])} bots, {board['totalGames']} games")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
