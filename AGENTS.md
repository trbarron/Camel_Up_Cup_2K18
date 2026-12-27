# Repository Guide for Agents

`Camel_Up_Cup_2K18` is a **public** repository.

## Key references

- **Processing new bot submissions:** [docs/submission-playbook.md](docs/submission-playbook.md)
- **Website data contract & handoff (`tylerbarron.com`):** [docs/site-data-contract.md](docs/site-data-contract.md)
- **Pre-upload leaderboard check:** `python3 scripts/validate_leaderboard.py <path/to/leaderboard.json>`
- **Bot layout & isolation rules:** [bots/README.md](bots/README.md)
- **Engine TLA+ & mutation verification:** [verify/README.md](verify/README.md)

## Rules to keep in mind

1. **Keep private data out of git.** Never commit submitted bot source code,
   `bots/contenders/`, `lab/`, private run logs, raw game artifacts, personal
   hostnames/paths, RNG seed formulas, strategy and experiment notes, or notes
   about unreleased competitors' implementations.
2. **Validate before publishing.** The published `leaderboard.json` is public,
   so it may hold only fields the page shows. Make it with
   `scripts/validate_leaderboard.py --public full.json leaderboard.json`, which
   strips everything else (e.g. `localRun`, `actions`) and validates the result.
3. **Preserve submission timestamps.** Copy `botName` and `submitted` verbatim
   from the site's pending queue into `leaderboard.json` so the frontend
   reconciles `pending calculation` rows cleanly.
4. **Never publish or clear the queue automatically.** Uploading
   `leaderboard.json` and running `npm run camel:queue -- done` are always
   explicit manual steps.
