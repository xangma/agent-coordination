# Agent Coordination

See who else is editing a Git project before your changes collide.
Check in from a terminal or let your coding agent report changed files.

**Try two agents together.** [Agent Workflows](https://github.com/xangma/agent-workflows)
has a guided installer and a [replay](https://xangma.github.io/agent-workflows/)
showing how [Agent Handoff](https://github.com/xangma/agent-handoff)
checks the proposed merge and [HTCondor Agent](https://github.com/xangma/htcondor-agent)
runs the tests.

| Mode | Where it works | State |
| --- | --- | --- |
| Default | Linked worktrees of one clone | Local SQLite file |
| `--shared` | Independent clones on one or more machines | Authenticated, in-memory board |
| `--hook` | Codex, Claude Code, Gemini CLI and Antigravity | Same shared board, with local notice deduplication |

## Quick start

Use Python 3.9+ with SQLite and Git supporting `git rev-parse
--path-format=absolute --git-common-dir`. From the extracted project,
install in a virtual environment.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
agent-coordination --help
```

To skip installation, use `python3 /path/to/agent_coordination.py` in
place of `agent-coordination`. Local mode needs no server or account. Run
`python3 -B -m unittest discover -s tests` from this directory to check
the source package.

## Use two linked worktrees

Run the command in each worktree of the same trusted local clone. Choose
a different short alias per session. For example, run `agent-coordination
ada` in the first and `agent-coordination ben` in the second. After editing
a tracked file, repeat each check-in. A peer editing the same path appears
first. A response for Ben might look like this.

```json
{
  "status": "advisory",
  "peers": [
    {
      "agent": "ada",
      "branch": "feature/shipping",
      "revision": "0123456789ab",
      "files": ["shipping.py"],
      "overlap": ["shipping.py"]
    }
  ],
  "more": 0
}
```

Use `agent-coordination ada --leave` and `agent-coordination ben --leave`
to withdraw the two entries. Each alias owns one row. Reusing an alias
replaces its previous observation.

| Exit | Status | Meaning |
| --- | --- | --- |
| 0 | `advisory` | Check-in succeeded. `more` counts peers omitted from the reply. |
| 0 | `left` | The alias has no active row. |
| 2 | `unavailable` | Check the alias, Git worktree and board permissions. |

Invalid syntax exits 2 with usage text on stderr. An outage or empty
response leaves ownership uncertain. Check the actual Git state.

## Connect two machines

These steps connect two trusted machines over SSH. The first, called
`desk` below, hosts the board. Both machines need the command and a
clone with a Git remote for the same project. Only the board needs a
long-running process. It listens on `127.0.0.1` only.

### 1. Start the board on the desk machine

Run in a terminal and leave it open. The server creates a random bearer
token if the file does not exist. Keep the file outside all repositories.

```sh
key="$HOME/.config/agent-coordination/board.key"
agent-coordination --serve --token-file "$key"
```

The server reports its listening address. In another terminal, from
the project checkout on that machine, register the first agent.

```sh
agent-coordination ada --shared --machine desk \
  --token-file "$HOME/.config/agent-coordination/board.key"
```

### 2. Connect the laptop

Use the same token on both machines. Transfer it using your normal
private secret-sharing method. Store it in the same home-relative path
and set mode `0600` on Unix. On Windows restrict the file to your account.
Use a dedicated token per trusted group. Every holder can submit labels
and see peers for projects they can identify.

From the laptop, replace `desk` with your SSH destination and keep this
forward open. There is no need to expose the board on a network interface.

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8765:127.0.0.1:8765 desk
```

In the laptop clone, run the following command. Ben should see Ada.
Repeat Ada's check-in on the desk machine to see Ben.

```sh
agent-coordination ben --shared --machine laptop \
  --token-file "$HOME/.config/agent-coordination/board.key"
```

Add `--leave` to the same command to withdraw. Use Ctrl-C to stop the
tunnel or server. Restarting the server clears all rows. To rotate the
token, stop the board, start it with a fresh file and update the clients.

### Matching projects and troubleshooting

- The default project is the configured `origin` URL. Select another with
  `--remote upstream`. The client reads Git configuration locally.
  `git@example.test:team/widget.git` and `https://example.test/team/widget`
  match. Non-default ports, host aliases and forks can form distinct
  projects. Select remotes that resolve to the same host and project path.
- Local paths, missing remotes and ambiguous remote URLs fail the shared
  check. A failed shared request reports `unavailable` without switching
  to a local board. Check the SSH forward, token permissions and URL.
- To use another port, set `--port` on the server and update the forward.
  Clients accept `--url http://127.0.0.1:PORT` or a trusted HTTPS origin
  fronting the server. The client sends `POST /api` with the
  `project_presence` action and never follows redirects.

## Optional agent hooks

Configure a command hook only for projects whose metadata you want to
share. Use absolute paths for the executable and key file and a different
machine label per host. No client settings are changed by installation.

```sh
/path/to/agent-coordination --hook codex --machine laptop \
  --token-file /path/to/private/board.key
```

The command reads one JSON event from stdin. Configure the hook runner
with the appropriate selector and events for your client.

| Selector | Events | Output |
| --- | --- | --- |
| `codex`, `claude` | `UserPromptSubmit` and optionally `PreToolUse` | `hookSpecificOutput.additionalContext` |
| `gemini` | `BeforeAgent` | `hookSpecificOutput.additionalContext` |
| `antigravity` | `PreInvocation` | `injectSteps` |

The first three use `session_id`, `cwd` and `hook_event_name`. Antigravity
uses `rootConversationId` or `conversationId`, `workspacePaths` and
`hookEventName`. Where supported, send `SessionEnd` for early withdrawal.
Choose either automatic or manual check-ins per session to avoid duplicates.

Hooks emit only a changed, nonempty summary up to 440 characters.
Repeated tool or inference events have a 45-second cooldown. A cache
in the worktree's Git directory holds timestamps and hashes. Missing
context or an unreachable board gives `{}` so the agent can continue.

## What is shared

The default local board lives at `agent-coordination.sqlite3` under the
common Git directory. Separate clones have separate local boards.
Entries expire on the next exchange after 15 minutes. Each board
holds up to 2,048 entries and returns up to three peers.

The shared board receives hashed project and session identifiers, machine
and agent labels, a filtered branch, short commit ID and up to three
filtered tracked paths. The server timestamps each observation. Git URLs,
absolute paths, untracked files, file contents, prompts and commands stay
local. Labels can reveal project details and predictable hashes can be
recognised. This is an advisory system for trusted collaborators.

## Instructions for a coding agent

Add this paragraph to project guidance when the command is installed.

> Choose a unique public alias. Run `agent-coordination ALIAS` at the
> start of a task, after substantial edits and before handoff. Review
> reported overlaps with Git. Preserve other agents' work and continue
> ordinary Git checks if the board is unavailable. Run
> `agent-coordination ALIAS --leave` when finished.

With Agent Handoff installed, pipe a check-in into
`agent-handoff feature main --peers` to compare the branch against recent
work. Neither tool reserves files or grants permission to integrate changes.

Released under the [MIT licence](LICENSE).
