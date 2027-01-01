"""Share advisory Git presence locally or across clones using an opt-in board."""

from contextlib import closing
import argparse
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit


TTL = 15 * 60
LIMIT = 3
CAPACITY = 2048
PORT = 8765
MAX_MESSAGE = 8192
UNAVAILABLE = (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,
               sqlite3.Error, subprocess.SubprocessError, http.client.HTTPException)


def git(*args, cwd=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    return subprocess.check_output(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
        cwd=cwd, env=env, timeout=2, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def label(value):
    """Keep short, ordinary labels only. Callers should still use public aliases."""
    return (isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./+-]{0,63}", value)
            and not re.search(r"(?i)/\.|secret|credential|password|token|\.pem$|\.key$|[a-z0-9]{32}", value))


def snapshot(cwd=None):
    status = git("status", "--porcelain=v2", "--branch", "--no-ahead-behind",
                 "--untracked-files=no", "--no-renames", "--ignore-submodules=all", "-z", cwd=cwd)
    branch, revision, files = "detached", "unborn", []
    for row in status.decode("utf-8", "replace").split("\0"):
        if row.startswith("# branch.head "):
            name = row.removeprefix("# branch.head ")
            if name != "(detached)":
                branch = name if label(name) else "hidden"
        elif row.startswith("# branch.oid ") and not row.endswith("(initial)"):
            revision = row.removeprefix("# branch.oid ")[:12]
        elif row.startswith(("1 ", "u ")):
            path = row.split(" ", 8 if row.startswith("1 ") else 10)[-1]
            if label(path):
                files.append(path)
    return dict(branch=branch, revision=revision, files=sorted(files)[:LIMIT])


def exchange(board, agent, current):
    """Replace our own observation atomically. Passing None withdraws it."""
    if not label(agent):
        raise ValueError("use a short agent alias")
    with closing(sqlite3.connect(board, timeout=1)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS presence "
                   "(agent TEXT PRIMARY KEY, seen REAL, branch TEXT, revision TEXT, files TEXT)")
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        db.execute("DELETE FROM presence WHERE agent = ? OR seen <= ? OR seen > ?",
                   (agent, now - TTL, now))
        if current is None:
            return dict(status="left")
        peers = []
        for name, branch, revision, files in db.execute(
                "SELECT agent, branch, revision, files FROM presence ORDER BY seen DESC, agent"):
            files = json.loads(files)
            overlap = sorted(set(current["files"]).intersection(files))
            peers.append(dict(agent=name, branch=branch, revision=revision,
                              files=files, overlap=overlap))
        peers.sort(key=lambda peer: (not peer["overlap"], peer["branch"] != current["branch"]))
        db.execute("INSERT INTO presence VALUES (?, ?, ?, ?, ?)",
                   (agent, now, current["branch"], current["revision"], json.dumps(current["files"])))
        db.execute("DELETE FROM presence WHERE agent IN "
                   "(SELECT agent FROM presence ORDER BY seen DESC LIMIT -1 OFFSET ?)", (CAPACITY,))
    return dict(status="advisory", peers=peers[:LIMIT], more=max(0, len(peers) - LIMIT))


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def identity(remote):
    """Match SSH, scp and HTTP(S) remotes without transmitting the URL."""
    if "://" not in remote:
        match = re.fullmatch(r"(?:[^/@:]+@)?([^/:\\]+):(.+)", remote)
        if not match or len(match[1]) == 1:
            raise ValueError("a network Git remote is required")
        remote = f"ssh://{match[1]}/{match[2]}"
    url = urlsplit(remote)
    ports = {"ssh": 22, "https": 443, "http": 80, "git": 9418}
    path = url.path.strip("/").removesuffix(".git")
    if (url.scheme not in ports or not url.hostname or not path
            or any(part in ("", ".", "..") for part in path.split("/"))):
        raise ValueError("invalid project remote")
    host = url.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    if url.port is not None and url.port != ports[url.scheme]:
        host += ":" + str(url.port)
    if host == "github.com":
        path = path.lower()
    return digest(host + "/" + path)


def project_id(remote, cwd):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}", remote):
        raise ValueError("invalid remote name")
    urls = git("config", "--local", "-z", "--get-all", f"remote.{remote}.url", cwd=cwd)
    projects = {identity(raw.decode()) for raw in urls.split(b"\0") if raw}
    if len(projects) != 1:
        raise ValueError("ambiguous project")
    return projects.pop()


def valid_peer(machine, client, branch, files, revision):
    return (all(label(s) for s in (machine, client, branch))
            and "/" not in machine and "/" not in client
            and re.fullmatch(r"[0-9a-f]{7,12}|unborn", revision)
            and isinstance(files, list) and len(files) <= LIMIT and all(map(label, files)))


class Presence:
    """Short leases keyed by project and session. Only peer labels leave the board."""
    def __init__(self):
        self.lock = threading.Lock()
        self.rows = {}

    def exchange(self, project, session, machine, client, branch, files, revision, leave=False):
        if not (all(re.fullmatch("[a-f0-9]{64}", s) for s in (project, session))
                and valid_peer(machine, client, branch, files, revision) and isinstance(leave, bool)):
            raise ValueError("invalid project metadata")
        key = (project, session)
        with self.lock:
            now = time.monotonic()
            self.rows = {k: v for k, v in self.rows.items() if now - v[0] < TTL and k != key}
            if leave:
                return {}
            peers = [(k, row) for k, (_, row) in self.rows.items() if k[0] == project]
            peers.sort(key=lambda item: (not set(item[1]["files"]).intersection(files),
                                         item[1]["branch"] != branch, item[0][1]))
            if len(self.rows) >= CAPACITY:
                del self.rows[next(iter(self.rows))]
            self.rows[key] = (now, dict(machine=machine, client=client, branch=branch,
                                       files=files, revision=revision))
            return {"peers": [v for _, v in peers[:LIMIT]], "more": max(0, len(peers) - LIMIT)}


def access_key(path, *, create=False):
    if create and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
            out.write(secrets.token_urlsafe(32))
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size > 512
            or os.name == "posix" and (info.st_mode & 0o077 or info.st_uid != os.getuid())):
        raise ValueError("expected a private token file")
    key = path.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[a-zA-Z0-9._~-]{32,256}", key):
        raise ValueError("invalid token file")
    return key


def server(token_file, port):
    """Only the project_presence action is exposed. Bind to loopback for SSH forwarding."""
    key = access_key(token_file, create=True)
    board = Presence()

    class Handler(BaseHTTPRequestHandler):
        timeout = 3

        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/api":
                self.send_error(404)
                return
            auth = self.headers.get("Authorization", "")
            if not hmac.compare_digest(auth.encode(), ("Bearer " + key).encode()):
                self.send_error(401)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_MESSAGE:
                    raise ValueError
                message = json.loads(self.rfile.read(size))
                if message["action"] != "project_presence":
                    raise ValueError
                payload = {"result": board.exchange(**message["arguments"])}
                code = 200
            except (KeyError, ValueError, TypeError, RecursionError):
                payload, code = {"error": "Invalid project presence request"}, 400
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def request(endpoint, token_file, metadata):
    url = urlsplit(endpoint)
    if (not url.hostname or url.username is not None or url.query or url.fragment
            or url.path not in ("", "/")):
        raise ValueError("expected a server origin")
    if url.scheme == "https":
        connection = http.client.HTTPSConnection
    elif url.scheme == "http" and url.hostname == "127.0.0.1":
        connection = http.client.HTTPConnection
    else:
        raise ValueError("use HTTPS or a loopback SSH tunnel")
    body = json.dumps({"action": "project_presence", "arguments": metadata}).encode()
    # Use an explicit connection, without environment proxies or automatic redirects.
    with closing(connection(url.hostname, url.port, timeout=2)) as conn:
        conn.request("POST", "/api", body, {"Authorization": "Bearer " + access_key(token_file),
                                            "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("board unavailable")
        data = response.read(MAX_MESSAGE + 1)
        if len(data) > MAX_MESSAGE:
            raise ValueError("oversize board reply")
    return json.loads(data)["result"]


def shared(args, client, session, cwd=None, leave=False):
    project = project_id(args.remote or "origin", cwd)
    current = dict(branch="detached", revision="unborn", files=[]) if leave else snapshot(cwd)
    if not valid_peer(args.machine, client, **current):
        raise ValueError("invalid sharing label")
    metadata = dict(project=project, session=digest(f"{args.machine}/{client}/{session}"),
                    machine=args.machine, client=client, leave=leave, **current)
    result = request(args.url or f"http://127.0.0.1:{PORT}", args.token_file, metadata)
    if leave and result == {}:
        return {"status": "left"}
    peers, more = result["peers"], result["more"]
    if (not isinstance(peers, list) or len(peers) > LIMIT or type(more) is not int
            or not 0 <= more <= CAPACITY or not all(valid_peer(**row) for row in peers)):
        raise ValueError("invalid board reply")
    for row in peers:
        row["agent"] = row.pop("client")
        row["overlap"] = sorted(set(current["files"]).intersection(row["files"]))
    return dict(status="advisory", peers=peers, more=more)


def notice(result):
    parts = []
    for row in result["peers"]:
        paths = row["overlap"] or row["files"]
        detail = (" overlap=" if row["overlap"] else " dirty=") + ",".join(paths[:2]) if paths else ""
        parts.append(f'{row["agent"]}@{row["machine"]} {row["branch"]}#{row["revision"]}{detail}')
    if not parts:
        return ""
    text = "Recent Git peers (15m, advisory, metadata only) " + " | ".join(parts)
    if result["more"]:
        text += f' +{result["more"]} more'
    return text if len(text) <= 440 else text[:437] + "..."


def hook(args, message):
    """Emit changed summaries only. Never forward a hook event or its tool input."""
    agy = args.hook == "antigravity"
    event = message.get("hookEventName" if agy else "hook_event_name")
    session = (message.get("rootConversationId") or message.get("conversationId")
               if agy else message.get("session_id"))
    if not session or event not in ("UserPromptSubmit", "PreToolUse", "BeforeAgent",
                                    "PreInvocation", "SessionStart", "SessionEnd"):
        return {}
    roots = message.get("workspacePaths") or []
    cwd = message.get("cwd") or (roots[0] if roots else None)
    if not cwd or not Path(cwd).is_absolute() or str(cwd).startswith(("\\\\", "//")):
        return {}
    if event == "PreToolUse":
        tool = message.get("tool_input") or {}
        directory = tool.get("workdir") or tool.get("cwd")
        if not directory and tool.get("file_path"):
            directory = Path(tool["file_path"]).parent
        if directory:
            active = Path(cwd) / directory
            if str(active).startswith(("\\\\", "//")):
                return {}
            remote = args.remote or "origin"
            if project_id(remote, active) != project_id(remote, cwd):
                return {}
            cwd = active
    folder = git("rev-parse", "--absolute-git-dir", cwd=cwd)
    cache = Path(os.fsdecode(folder.rstrip(b"\n"))) / "agent-notices.sqlite3"
    key = digest(f"{args.machine}/{args.hook}/{session}/{args.url}/{args.remote}")
    with closing(sqlite3.connect(cache, timeout=0.1)) as db:
        now = time.time()
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS seen "
                       "(id TEXT PRIMARY KEY, stamp REAL, fingerprint TEXT)")
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM seen WHERE stamp <= ?", (now - TTL,))
            prior = db.execute("SELECT stamp FROM seen WHERE id=?", (key,)).fetchone()
            if prior and event in ("PreToolUse", "PreInvocation") and 0 <= now - prior[0] < 45:
                return {}
            db.execute("INSERT INTO seen VALUES (?,?,?) ON CONFLICT(id) "
                       "DO UPDATE SET stamp=excluded.stamp", (key, now, ""))
        result = shared(args, args.hook, session, cwd, leave=event == "SessionEnd")
        with db:
            if event == "SessionEnd":
                db.execute("DELETE FROM seen WHERE id=?", (key,))
                return {}
            text = notice(result)
            changed = db.execute("UPDATE seen SET fingerprint=? WHERE id=? AND stamp=? "
                                 "AND fingerprint<>?", (digest(text), key, now, digest(text))).rowcount
        if not text or not changed:
            return {}
        if agy:
            return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False,
        epilog="Reports up to three peers. Entries expire after 15 minutes. Exit 2 if unavailable.")
    parser.add_argument("agent", nargs="?", help="short public alias for this session")
    parser.add_argument("--leave", action="store_true", help="remove this agent's entry")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true", help="run the in-memory loopback board")
    mode.add_argument("--shared", action="store_true", help="check in across clones")
    mode.add_argument("--hook", choices=("codex", "claude", "gemini", "antigravity"),
                      help="read a client event on stdin and check in across clones")
    parser.add_argument("--machine", help="short public machine alias")
    parser.add_argument("--token-file", type=Path, help="absolute path to a private board token file")
    parser.add_argument("--port", type=int, help=f"server port (default {PORT}, 0 picks a free port)")
    parser.add_argument("--url", help=f"shared endpoint (default http://127.0.0.1:{PORT})")
    parser.add_argument("--remote", help="Git remote identifying the project (default origin)")
    args = parser.parse_args()
    if args.serve or args.hook:
        if args.agent or args.leave:
            parser.error("an alias and --leave apply to manual check-ins only")
    elif not label(args.agent):
        parser.error("provide a short public alias")
    if args.serve or args.shared or args.hook:
        if not args.token_file or not args.token_file.is_absolute():
            parser.error("provide an absolute --token-file outside your repository")
    elif args.token_file:
        parser.error("choose --serve, --shared or --hook with --token-file")
    if args.port is not None and not args.serve:
        parser.error("--port is for --serve only")
    if args.shared or args.hook:
        if not label(args.machine) or "/" in args.machine:
            parser.error("provide a short --machine alias")
    elif any(v is not None for v in (args.machine, args.url, args.remote)):
        parser.error("choose --shared or --hook to use a board")
    if args.hook:
        try:
            payload = sys.stdin.buffer.read(1024 * 1024 + 1)
            print(json.dumps(hook(args, json.loads(payload)) if len(payload) <= 1024 * 1024 else {}))
        except (AttributeError, IndexError, *UNAVAILABLE):
            print("{}")
        return 0
    try:
        if args.serve:
            with server(args.token_file, PORT if args.port is None else args.port) as board:
                print(json.dumps({"listening": f"http://127.0.0.1:{board.server_port}"}), flush=True)
                try:
                    board.serve_forever()
                except KeyboardInterrupt:
                    pass
                return 0
        if args.shared:
            result = shared(args, args.agent, args.agent, leave=args.leave)
        else:
            common = git("rev-parse", "--path-format=absolute", "--git-common-dir")
            path = Path(os.fsdecode(common.rstrip(b"\n"))) / "agent-coordination.sqlite3"
            result = exchange(path, args.agent, None if args.leave else snapshot())
    except UNAVAILABLE:
        reason = ("Check the loopback port and private token file." if args.serve else
                  "Check the remote, board URL and private token file." if args.shared else
                  "Check the alias, worktree and board.")
        print(json.dumps(dict(status="unavailable", reason=reason)))
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
