"""Exercise the standalone command with two linked local worktrees."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "agent_coordination.py"
sys.path.insert(0, str(SCRIPT.parent))
import agent_coordination as api  # noqa: E402
sys.path.pop(0)


class CoordinationTests(unittest.TestCase):
    def test_local_board(self):
        with tempfile.TemporaryDirectory() as home:
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update(HOME=home, USERPROFILE=home, XDG_CONFIG_HOME=home,
                       GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="")
            ada, ben = Path(home) / "ada", Path(home) / "ben"
            ada.mkdir()

            def git(*args):
                subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.test",
                                *args], cwd=ada, env=env, check=True)

            def update(path, *args):
                return json.loads(subprocess.check_output(
                    [sys.executable, "-I", "-B", SCRIPT, path.name, *args], cwd=path, env=env))

            git("init", "-q", "-b", "main")
            (ada / "price.py").write_text("price = 1")
            git("add", "price.py")
            git("commit", "-qm", "Start")
            git("worktree", "add", "-qb", "feature", str(ben))
            for root in (ada, ben):
                (root / "price.py").write_text("price = 2")
                (root / "untracked.py").write_text("local")
            self.assertFalse(update(ada)["peers"])
            peer, = update(ben)["peers"]
            self.assertEqual(peer["agent"], "ada")
            self.assertEqual(peer["files"], ["price.py"])
            self.assertEqual(peer["overlap"], ["price.py"])
            self.assertEqual(update(ada, "--leave")["status"], "left")
            self.assertFalse(update(ben)["peers"])


class SharedTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(HOME=str(self.root), USERPROFILE=str(self.root),
                        XDG_CONFIG_HOME=str(self.root), GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="")
        for name, remote in (("laptop", "git@example.test:team/widget.git"),
                             ("desk", "https://example.test/team/widget"),
                             ("other", "https://example.test/fork/widget")):
            repo = self.root / name
            repo.mkdir()
            for args in (("init", "-q", "-b", "dev"), ("remote", "add", "origin", remote)):
                subprocess.run(["git", *args], cwd=repo, env=self.env, check=True)
            for path in ("app.py", ".env", "secret.txt"):
                (repo / path).write_text("private contents")
            subprocess.run(["git", "add", "."], cwd=repo, env=self.env, check=True)
        self.key = self.root / "board.key"
        board = api.server(self.key, 0)
        self.addCleanup(board.server_close)
        thread = threading.Thread(target=board.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(board.shutdown)
        self.url = f"http://127.0.0.1:{board.server_port}"

    def call(self, machine, *args, event=None, key=None, code=0):
        result = subprocess.run(
            [sys.executable, "-I", "-B", SCRIPT, "--machine", machine, "--url", self.url,
             "--token-file", key or self.key, *args], env=self.env, cwd=self.root / machine,
            input=json.dumps(event), text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        self.assertNotIn(self.key.read_text(), result.stderr + result.stdout)
        return json.loads(result.stdout)

    def test_project_identity_advisory_and_leave(self):
        self.assertFalse(self.call("laptop", "--shared", "ada")["peers"])
        peer, = self.call("desk", "--shared", "ben")["peers"]
        self.assertEqual(peer["machine"], "laptop")
        self.assertEqual(peer["files"], ["app.py"])
        self.assertEqual(peer["overlap"], ["app.py"])
        self.assertFalse(self.call("other", "--shared", "ada")["peers"])
        self.call("desk", "--shared", "ben", "--leave")
        self.assertFalse(self.call("laptop", "--shared", "ada")["peers"])
        self.assertFalse((self.root / "laptop/.git/agent-coordination.sqlite3").exists())

    def test_wrong_key_and_transport_errors_do_not_fall_back(self):
        wrong = self.root / "other.key"
        api.access_key(wrong, create=True)
        result = self.call("desk", "--shared", "ben", key=wrong, code=2)
        self.assertEqual(result["status"], "unavailable")
        self.assertFalse(self.call("laptop", "--shared", "ada")["peers"])
        self.assertFalse((self.root / "desk/.git/agent-coordination.sqlite3").exists())
        for origin in ("http://example.test", "http://127.0.0.1@example.test", "file:///local"):
            with self.assertRaises(ValueError):
                api.request(origin, self.key, {})
        with self.assertRaises(ValueError):
            api.request(self.url, self.key, {"unexpected": 1})
        if os.name == "posix":
            self.key.chmod(0o644)
            with self.assertRaises(ValueError):
                api.access_key(self.key)

    def test_hook_context_dedup_and_private_fields(self):
        self.call("laptop", "--shared", "ada")
        event = dict(cwd=str(self.root / "desk"), session_id="raw-session-id",
                     hook_event_name="UserPromptSubmit", prompt="private prompt")
        result = self.call("desk", "--hook", "codex", event=event)
        self.assertIn("ada@laptop", result["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.call("desk", "--hook", "codex", event=event), {})
        self.assertEqual(self.call("desk", "--hook", "claude", event=event,
                                   key=self.root / "missing.key"), {})
        with patch.object(api, "request", return_value={"peers": [], "more": 0}) as send:
            args = SimpleNamespace(hook="gemini", remote=None, machine="desk",
                                   url=self.url, token_file=self.key)
            api.hook(args, dict(event, hook_event_name="BeforeAgent"))
            data = send.call_args.args[2]
            self.assertEqual(set(data), {"machine", "client", "project", "session", "revision",
                                         "branch", "files", "leave"})
            self.assertEqual(data["files"], ["app.py"])
            for value in (event["cwd"], event["prompt"], event["session_id"],
                          "example.test", "private contents"):
                self.assertNotIn(value, json.dumps(data))
            args.hook = "claude"
            tool = dict(event, hook_event_name="PreToolUse",
                        tool_input={"workdir": str(self.root / "other")})
            self.assertEqual(api.hook(args, tool), {})
            self.assertEqual(send.call_count, 1)
            args.hook = "antigravity"
            agy = dict(workspacePaths=[event["cwd"]], hookEventName="PreInvocation",
                       conversationId="raw-conversation")
            send.return_value = {"peers": [dict(machine="desk", client="claude", files=["app.py"],
                                                branch="dev", revision="unborn")], "more": 0}
            text = api.hook(args, agy)["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("overlap=app.py", text)
            self.assertEqual(api.hook(args, agy), {})
            self.assertEqual(send.call_count, 2)
        self.call("desk", "--hook", "codex", event=dict(event, hook_event_name="SessionEnd"))
        self.assertFalse(self.call("laptop", "--shared", "ada")["peers"])

    def test_presence_limits_and_expiry(self):
        board = api.Presence()
        row = dict(project=api.digest("repo"), client="ada", machine="desk", revision="abcdef01",
                   files=["app.py"], branch="feature")
        with patch.object(api.time, "monotonic", return_value=0):
            board.exchange(**row, session=api.digest("first"))
            for i in range(6):
                board.exchange(**dict(row, files=[]), session=api.digest(str(i)))
            result = board.exchange(**row, session=api.digest("last"))
            self.assertEqual(len(result["peers"]), 3)
            self.assertEqual(result["peers"][0]["files"], ["app.py"])
            self.assertEqual(result["more"], 4)
        with patch.object(api.time, "monotonic", return_value=api.TTL):
            self.assertFalse(board.exchange(**row, session=api.digest("last"))["peers"])
        for remote in ("/tmp/repo", "file:///tmp/project", "C:/repo"):
            with self.assertRaises(ValueError):
                api.identity(remote)
