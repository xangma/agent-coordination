# Share check-ins across clones

[Back to Agent Coordination](README.md) · [What is shared](README.md#what-is-shared) ·
[Agent hooks](#optional-agent-hooks)

Install the [command](README.md#use-the-command-in-another-project) on
each machine. The shell examples use POSIX paths. On Windows pass absolute
paths for the token file and executable.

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
