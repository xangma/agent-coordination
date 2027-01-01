# Working on Agent Coordination

For a user check-in follow [the manual example](README.md#use-two-linked-worktrees).
For separate clones read [SHARED.md](SHARED.md). Preserve the user's alias,
board choice and hook settings. Check for existing aliases before reusing one.

## Local development

Use Python 3.9+ with SQLite and Git. Run these from the repository root.

```sh
python3 -B agent_coordination.py --help
python3 -B -m unittest discover -s tests
```

- `agent_coordination.py` is the standalone command. `snapshot` filters Git
  data. `exchange` handles the local database. `Presence.exchange` handles
  the shared in-memory board. Keep the two modes explicit.
- `tests/test_coordination.py` uses temporary worktrees, clones, a loopback
  board and synthetic hook events. It needs no external host or real key.
- Preserve short leases, path filtering, bounded replies and quiet hooks.
  A failed check-in or missing peer leaves the actual Git state unknown.
  Keep board keys, file contents and prompts out of check-ins and logs.
