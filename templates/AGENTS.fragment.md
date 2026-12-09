<!-- acceptance-optimizer: generic rules. After `accept plan`, replace this block with
     .accept/AGENTS.snippet.md, which names this project's gate commands. -->
## Acceptance testing (accept.json)
- `accept` is `scripts/accept` in this repository unless it is on `PATH` (install: `curl -fsSL https://acceptance-optimizer.launchpa.dev/install.sh | bash -s -- --no-claude`).
- Prefer unit tests. Add an acceptance test only when no cheaper test can catch the bug, and add its item (cmd, tier, kind, paths) to accept.json in the same change. `accept check` fails otherwise.
- After a change run `accept run` and read its summary or `.accept/last/summary.md`. Do not open passing logs or transcripts.
- `accept run --tier full` is for promotion only. `INCONCLUSIVE` is not a verdict: report it, do not retry in a loop.
- No fixed sleeps in tests: poll with a deadline or assert the configuration.
- A test that starts a model session is `kind: eval` and never sits in the gate or smoke tier.
