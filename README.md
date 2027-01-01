# Agent Coordination

Find out when another person or coding agent is editing the same tracked
file. Each check-in reports recent peers as JSON. An overlap is a reason
to compare changes. It gives neither editor a lock.

[Quick start](#quick-start) · [Two worktrees](#use-two-linked-worktrees) ·
[Two machines](#connect-two-machines) · [Agent instructions](#instructions-for-a-coding-agent)

![Two worktrees of one clone share a local SQLite board. Two independent clones can use a private in-memory board through an SSH tunnel.](docs/boards.svg)

| Mode | Where it works | State |
| --- | --- | --- |
| Default | Linked worktrees of one clone | Local SQLite file |
| `--shared` | Independent clones on one or more machines | Authenticated, in-memory board |
| `--hook` | Codex, Claude Code, Gemini CLI and Antigravity | Same shared board, with local notice deduplication |

## Quick start

Use Python 3.9+ with SQLite and Git supporting `git rev-parse
--path-format=absolute --git-common-dir`. Try both sides of a local
check-in in a new clone. No installation, accounts or services required.

```sh
git clone https://github.com/xangma/agent-coordination.git
cd agent-coordination
python3 -B agent_coordination.py ada
python3 -B agent_coordination.py ben
python3 -B agent_coordination.py ben --leave
python3 -B agent_coordination.py ada --leave
```

On Windows use `py -3` for `python3`. Ada sees an empty `peers` list.
Ben sees Ada with an empty `overlap` because neither has edited a file.
Both leave commands return `{"status": "left"}`. The local database stays
in the Git common directory. To see real overlapping edits in disposable
worktrees, [watch the replay](https://xangma.github.io/agent-workflows/)
or run the [Agent Workflows demo](https://github.com/xangma/agent-workflows#quick-start).

### Use the command in another project

Run `python3 /absolute/path/to/agent_coordination.py` from the project
you want to check. For an installed command, create a virtual
environment in this repository. These commands use a POSIX shell.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
agent-coordination --help
```

In PowerShell use `py -3 -m venv .venv` and `.\.venv\Scripts\Activate.ps1`
for the first two lines. Keep the environment active when you change
into the project you want to check.

## Use two linked worktrees

A Git worktree is a working directory with its own checkout. Linked
worktrees share a clone. Run `git worktree list` to see them. Choose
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

Separate clones need a shared board, even on the same computer. Use
matching remotes for the same Git project on both sides.

### 1. Start the board on the desk machine

[Start the loopback server](SHARED.md#1-start-the-board-on-the-desk-machine)
and check in from the first clone. Keep the token outside the repository.

### 2. Connect the laptop

[Forward the board over SSH](SHARED.md#2-connect-the-laptop) and check
in from the second clone. Verify both peers before enabling hooks.

### Matching projects and troubleshooting

If a peer is missing, check the [remote names, ports and tunnel](SHARED.md#matching-projects-and-troubleshooting).
A shared check-in never falls back to a local board.

## Optional agent hooks

[Configure a hook](SHARED.md#optional-agent-hooks) after checking that
manual shared check-ins work. Hooks use the shared board. They can stay
silent when there is no new information or a check fails.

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

For two branches with local commits, pipe a check-in into
[Agent Handoff](https://github.com/xangma/agent-handoff). Substitute your
alias and your actual source and target branches.

```sh
agent-coordination ben | agent-handoff feature main --peers
```

The Git preview checks committed changes. To test the combination on a
workstation, see [HTCondor Agent](https://github.com/xangma/htcondor-agent).
For checks and code layout in this repository, see [AGENTS.md](AGENTS.md).

Released under the [MIT licence](LICENSE).
