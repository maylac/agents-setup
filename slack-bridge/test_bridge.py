import contextlib
import io
import json
import os
import re
from pathlib import Path
import shlex
import stat
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import harness

import bridge

ENV = {
    "SLACK_BOT_TOKEN": "xoxb-test",
    "SLACK_CHANNEL_ID": "C1",
    "BRIDGE_ALLOWED_SENDERS": "U_ME, B_DOTS",
    "BRIDGE_ALLOWED_REPOS": "/tmp",
}


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.cfg = bridge.load_config(ENV)

    def test_missing_config_fails_closed(self):
        with self.assertRaises(SystemExit):
            bridge.load_config({"SLACK_BOT_TOKEN": "x"})

    def test_parse_contract(self):
        header, body = bridge.parse_contract("agent: agy\nrepo: /tmp\n\nlist files")
        self.assertEqual(header, {"agent": "agy", "repo": "/tmp"})
        self.assertEqual(body, "list files")

    def test_parse_rejects_bad_agent_and_missing_body(self):
        for text in ["agent: bash\nrepo: /tmp\n\nx", "agent: claude\nrepo: /tmp", "agent: claude\n\nx"]:
            with self.assertRaises(ValueError):
                bridge.parse_contract(text)

    def test_only_allowlisted_top_level_messages(self):
        self.assertTrue(bridge.is_task({"ts": "1", "user": "U_ME"}, self.cfg))
        self.assertTrue(bridge.is_task({"ts": "1", "bot_id": "B_DOTS", "subtype": "bot_message"}, self.cfg))
        self.assertFalse(bridge.is_task({"ts": "1", "user": "U_OTHER"}, self.cfg))
        self.assertFalse(bridge.is_task({"ts": "2", "thread_ts": "1", "user": "U_ME"}, self.cfg))
        self.assertFalse(bridge.is_task({"ts": "1", "user": "U_ME", "subtype": "channel_join"}, self.cfg))

    def test_build_command_never_bypasses_permissions(self):
        claude = bridge.build_command({"agent": "claude"}, "task", self.cfg)
        codex = bridge.build_command({"agent": "codex", "model": "gpt-6-luna"}, "task", self.cfg)
        agy = bridge.build_command({"agent": "agy"}, "task", self.cfg)
        self.assertEqual(claude[:5], ["claude", "-p", "task", "--permission-mode", "auto"])
        self.assertEqual(codex, ["codex", "exec", "task", "--sandbox", "workspace-write", "-m", "gpt-6-luna"])
        self.assertIn("gemini-helium-low", agy)
        self.assertEqual(agy[-2:], ["--output-format", "text"])
        self.assertEqual(harness.plan_routes(self.cfg["policy"], {"agent": "agy"})[0], ("agy", "gemini-helium-low"))
        for cmd in (claude, codex, agy):
            self.assertNotIn("bypassPermissions", cmd)
            self.assertNotIn("--dangerously-skip-permissions", cmd)
            self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", cmd)
            self.assertNotIn("danger-full-access", cmd)

    def test_codex_binary_override(self):
        cfg = bridge.load_config(dict(ENV, BRIDGE_CODEX_BIN="/opt/codex-cli/bin/codex"))
        self.assertEqual(bridge.build_command({"agent": "codex"}, "t", cfg)[0], "/opt/codex-cli/bin/codex")
        self.assertEqual(bridge.parse_contract("agent: codex\nrepo: /tmp\n\nx")[0]["agent"], "codex")

    def test_classify_output(self):
        self.assertEqual(bridge.classify_output(0, "all good"), ("done", ""))
        self.assertEqual(bridge.classify_output(0, "\n")[0], "failed (empty output)")
        self.assertEqual(bridge.classify_output(1, "boom")[0], "failed (exit 1)")
        status, detail = bridge.classify_output(1, "error: 429 rate limit, resets at 17:10 JST")
        self.assertEqual(status, "blocked (rate limit)")
        self.assertIn("17:10", detail)
        status, detail = bridge.classify_output(1, "You've hit your session limit · resets 2:50pm (Asia/Tokyo)")
        self.assertEqual(status, "blocked (rate limit)")
        self.assertIn("resets 2:50pm", detail)
        with contextlib.redirect_stderr(io.StringIO()):
            status, detail = bridge.classify_output(1, "usage limit reached for alice@example.com resets 2:50pm (Asia/Tokyo)")
        self.assertEqual((status, detail), ("blocked (rate limit)", "resets 2:50pm (Asia/Tokyo)"))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(bridge.classify_output(1, "rate limit hit by alice token=sk-abc"),
                             ("blocked (rate limit)", ""))
        status, detail = bridge.classify_output(0, "did work\nNEEDS-APPROVAL: force push to master\n")
        self.assertEqual((status, detail), ("needs-approval", "NEEDS-APPROVAL: force push to master"))

    def test_github_transport_config(self):
        env = {"BRIDGE_TRANSPORT": "github", "BRIDGE_ALLOWED_SENDERS": "maylac", "BRIDGE_ALLOWED_REPOS": "/tmp"}
        with self.assertRaises(SystemExit):
            bridge.load_config(env)
        cfg = bridge.load_config(dict(env, BRIDGE_GITHUB_REPO="maylac/agent-tasks"))
        self.assertEqual((cfg["transport"], cfg["github_label"]), ("github", "agent-task"))

    def test_gh_timeout_is_bounded_and_configurable(self):
        bridge.load_config(dict(ENV, BRIDGE_GH_TIMEOUT_SECONDS="7"))
        with mock.patch.dict(os.environ, {"BRIDGE_GH_TIMEOUT_SECONDS": "7"}), \
                mock.patch("bridge.subprocess.run", return_value=mock.Mock(stdout="ok")) as run:
            self.assertEqual(bridge.gh("api", "user"), "ok")
        self.assertEqual(run.call_args.kwargs["timeout"], 7)

    def test_fake_gh_timeout_retries_and_only_success_advances_heartbeat(self):
        with tempfile.TemporaryDirectory() as directory:
            bindir = Path(directory) / "bin"
            bindir.mkdir()
            calls = Path(directory) / "calls"
            gh = bindir / "gh"
            gh.write_text("#!/usr/bin/env python3\n"
                          "import os, pathlib, sys, time\n"
                          "p=pathlib.Path(os.environ['FAKE_GH_CALLS'])\n"
                          "n=int(p.read_text()) if p.exists() else 0\n"
                          "p.write_text(str(n+1))\n"
                          "if n == 1: assert pathlib.Path(os.environ['FAKE_HEARTBEAT']).read_text().strip() == '123'\n"
                          "if n == 0: time.sleep(2)\n"
                          "print('[]')\n", encoding="utf-8")
            gh.chmod(0o755)
            heartbeat = Path(directory) / "last_poll"
            heartbeat.write_text("123\n", encoding="utf-8")
            cfg = dict(self.cfg, transport="github", interval=0, heartbeat=str(heartbeat),
                       github_repo="org/tasks", github_label="agent-task", approvers=[], scope_file=str(Path(directory) / "scopes.json"))
            stderr = io.StringIO()
            env = dict(os.environ, PATH=str(bindir) + os.pathsep + os.environ["PATH"],
                       FAKE_GH_CALLS=str(calls), FAKE_HEARTBEAT=str(heartbeat),
                       BRIDGE_GH_TIMEOUT_SECONDS="1")
            with mock.patch("bridge.load_config", return_value=cfg), \
                    mock.patch.dict(os.environ, env), mock.patch("sys.stderr", stderr), \
                    mock.patch("bridge.time.sleep", side_effect=[None, KeyboardInterrupt]):
                with self.assertRaises(KeyboardInterrupt):
                    bridge.main()
            self.assertGreaterEqual(int(calls.read_text()), 3)
            self.assertGreater(int(heartbeat.read_text()), 123)
            log = stderr.getvalue()
            self.assertIn("TimeoutExpired after 1 seconds", log)
            self.assertNotIn("--body", log)

    def test_poll_error_log_names_failed_command_and_stderr_without_arguments(self):
        failure = subprocess.CalledProcessError(
            1, ["gh", "issue", "comment", "5", "-R", "org/tasks", "--body", "SECRET BODY"],
            output="", stderr="\nHTTP 502: Bad Gateway (https://api.github.com/graphql)\nretry later\n")
        stderr = io.StringIO()
        with mock.patch("bridge.load_config", return_value=dict(self.cfg, transport="github", interval=0)), \
                mock.patch("bridge.poll_github_once", side_effect=failure), mock.patch("sys.stderr", stderr), \
                mock.patch("bridge.time.sleep", side_effect=[KeyboardInterrupt]):
            with self.assertRaises(KeyboardInterrupt):
                bridge.main()
        log = stderr.getvalue()
        self.assertRegex(log, r"^slack-bridge: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d{4} CalledProcessError: "
                              r"gh issue comment exit 1: HTTP 502: Bad Gateway \(https://api.github.com/graphql\)\n$")
        self.assertNotIn("SECRET", log)
        self.assertNotIn("--body", log)

    def test_poll_error_description_stops_at_options_and_paths(self):
        git = subprocess.CalledProcessError(128, ["git", "-C", "/private/repo", "worktree", "list"], stderr=b"fatal: not a git repository\n")
        self.assertEqual(bridge.describe_poll_error(git), "CalledProcessError: git exit 128: fatal: not a git repository")
        self.assertEqual(bridge.describe_poll_error(ValueError("contract body text")), "ValueError")

    def test_successful_empty_github_poll_writes_atomic_heartbeat(self):
        with tempfile.TemporaryDirectory() as directory:
            heartbeat = os.path.join(directory, "last_poll")
            cfg = bridge.load_config(dict(ENV, BRIDGE_TRANSPORT="github", BRIDGE_GITHUB_REPO="org/tasks",
                                          BRIDGE_HEARTBEAT_FILE=heartbeat,
                                          BRIDGE_SCOPE_FILE=os.path.join(directory, "scopes.json")))
            with mock.patch("bridge.gh", return_value="[]"):
                bridge.poll_github_once(cfg)
            value = Path(heartbeat).read_text().strip()
            self.assertGreaterEqual(int(value), int(time.time()) - 2)
            self.assertFalse(os.path.exists(heartbeat + ".tmp"))

    def test_heartbeat_replaces_symlink_and_cleans_unique_temp_file(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            target.write_text("keep", encoding="utf-8")
            heartbeat = Path(directory) / "last_poll"
            heartbeat.symlink_to(target.name)
            bridge.write_heartbeat(str(heartbeat))
            self.assertFalse(heartbeat.is_symlink())
            self.assertEqual(target.read_text(encoding="utf-8"), "keep")
            self.assertRegex(heartbeat.read_text(encoding="utf-8"), r"^\d+\n$")
            self.assertEqual(list(Path(directory).glob("last_poll.*.tmp")), [])

    def test_failed_github_poll_does_not_advance_heartbeat(self):
        with tempfile.TemporaryDirectory() as directory:
            heartbeat = os.path.join(directory, "last_poll")
            cfg = bridge.load_config(dict(ENV, BRIDGE_TRANSPORT="github", BRIDGE_GITHUB_REPO="org/tasks",
                                          BRIDGE_HEARTBEAT_FILE=heartbeat,
                                          BRIDGE_SCOPE_FILE=os.path.join(directory, "scopes.json")))
            with mock.patch("bridge.gh", side_effect=subprocess.TimeoutExpired("gh", 60)):
                with self.assertRaises(subprocess.TimeoutExpired):
                    bridge.poll_github_once(cfg)
            self.assertFalse(os.path.exists(heartbeat))

    def test_completed_worktree_removal_preserves_branch_and_dirty_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = self.setup_git_repo(directory)
            Path(repo, ".gitignore").write_text("evidence/\n", encoding="utf-8")
            subprocess.run(["git", "-C", repo, "add", ".gitignore"], check=True)
            subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t",
                            "commit", "-q", "-m", "ignore fixture"], check=True)
            worktrees = os.path.join(directory, "worktrees")
            os.makedirs(worktrees)
            clean = os.path.join(worktrees, "clean")
            subprocess.run(["git", "-C", repo, "worktree", "add", "-qb", "keep-clean", clean], check=True)
            self.assertEqual(bridge.finish_worktree(repo, clean, worktrees), "worktree removed; branch retained: clean")
            self.assertFalse(os.path.exists(clean))
            branches = subprocess.run(["git", "-C", repo, "branch", "--list", "keep-clean"], capture_output=True, text=True, check=True).stdout
            self.assertIn("keep-clean", branches)

            dirty = os.path.join(worktrees, "dirty")
            subprocess.run(["git", "-C", repo, "worktree", "add", "-qb", "keep-dirty", dirty], check=True)
            ignored_dir = os.path.join(dirty, "evidence")
            os.makedirs(ignored_dir)
            Path(ignored_dir, "payload.txt").write_text("local payload", encoding="utf-8")
            result = bridge.finish_worktree(repo, dirty, worktrees)
            self.assertIn("worktree retained (dirty):", result)
            self.assertTrue(os.path.exists(Path(ignored_dir, "payload.txt")))

    def test_github_tasks_only_from_allowlisted_authors(self):
        issues = [{"number": 1, "author": {"login": "U_ME"}}, {"number": 2, "author": {"login": "stranger"}},
                  {"number": 3, "author": None}]
        self.assertEqual([i["number"] for i in bridge.github_tasks(issues, self.cfg)], [1])

    def test_repo_allowlist_uses_realpath(self):
        self.assertIn(os.path.realpath("/tmp"), self.cfg["repos"])

    def test_owned_scope_parses_until_next_key_and_rejects_escape(self):
        with tempfile.TemporaryDirectory() as root:
            got = bridge.owned_scopes("Goal: x\nOwned files: src/a.py, docs/\ncontinued.md\nAcceptance: test\n", root)
            self.assertEqual([p for _, p in got], ["src/a.py", "docs", "continued.md"])
            self.assertEqual([p for _, p in bridge.owned_scopes("Owned files: src/*.py\nAcceptance: x", root)], ["src"])
            self.assertEqual(bridge.owned_scopes("Owned files: ../outside\nAcceptance: x", root), [])

    def test_scope_parent_overlap(self):
        root = os.path.realpath("/tmp/repo")
        self.assertTrue(bridge.scopes_overlap([(root, "docs")], [(root, "docs/a.md")]))
        self.assertTrue(bridge.scopes_overlap([(root, ".")], [(root, "docs/a.md")]))
        self.assertFalse(bridge.scopes_overlap([(root, "docs")], [(root, "src/a.py")]))

    def test_empty_owned_files_does_not_consume_next_header(self):
        self.assertEqual(bridge.owned_scopes("Owned files:\nAcceptance: run tests\n", "/tmp/repo"), [])

    def test_source_comment_hashes_exact_utf8_body(self):
        import hashlib
        body = "行1\n\n行2\n"
        digest = hashlib.sha256(body.encode()).hexdigest()
        contract = "source: https://github.com/org/repo/issues/3#issuecomment-9 sha256:%s" % digest
        with mock.patch("bridge.subprocess.run", return_value=mock.Mock(returncode=0, stdout=json.dumps({"body": body}).encode())) as api:
            self.assertEqual(bridge.source_comment(self.cfg, contract), body)
            self.assertEqual(api.call_args.args[0], ["gh", "api", "repos/org/repo/issues/comments/9"])
        bad = contract.replace(digest, "0" * 64)
        with mock.patch("bridge.subprocess.run", return_value=mock.Mock(returncode=0, stdout=json.dumps({"body": body}).encode())):
            self.assertIs(bridge.source_comment(self.cfg, bad), False)

    def test_resume_requires_enabled_approvers_and_latest_bridge_marker(self):
        cfg = bridge.load_config(dict(ENV, BRIDGE_TRANSPORT="github", BRIDGE_GITHUB_REPO="org/tasks",
                                      BRIDGE_APPROVERS="human", BRIDGE_WORKTREE_DIR="/tmp/wt"))
        issue = {"number": 7, "body": "agent: claude\nrepo: /tmp\n\nGoal: x\nOwned files: a.py"}
        comments = [
            {"user": {"login": "bridge"}, "body": "NEEDS-APPROVAL: old\nworktree: /tmp/wt/x\nbranch: x"},
            {"user": {"login": "human"}, "body": "APPROVED: old"},
            {"user": {"login": "bridge"}, "body": "NEEDS-APPROVAL: latest\nworktree: /tmp/wt/x\nbranch: x"},
            {"user": {"login": "other"}, "body": "APPROVED: wrong author"},
        ]
        calls = []
        def fake_gh(*args):
            calls.append(args)
            if args[:1] == ("api",) and "comments" in args[-1]:
                return json.dumps([comments])
            if args[:1] == ("api",) and "user" in args:
                return "bridge\n"
            if args[:1] == ("api",) and "issues?state=open" in args[-1]:
                return json.dumps([[]])
            return ""
        with mock.patch("bridge.gh", side_effect=fake_gh), mock.patch("bridge.subprocess.run") as run, \
                mock.patch("bridge.run_task") as task:
            run.return_value = mock.Mock(returncode=0, stdout="worktree /tmp/wt/x\nbranch refs/heads/x\n")
            bridge.resume_approved_issue(cfg, issue)
            task.assert_not_called()
        self.assertFalse(any("--remove-label" in call for call in calls))

    def test_approved_top_level_comment_reuses_recorded_worktree_once(self):
        with tempfile.TemporaryDirectory() as d:
            repo = os.path.join(d, "repo")
            os.makedirs(repo)
            subprocess.run(["git", "-C", repo, "init", "-q"], check=True)
            subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t",
                            "commit", "-q", "--allow-empty", "-m", "init"], check=True)
            worktrees = os.path.join(d, "worktrees")
            os.makedirs(worktrees)
            wt = os.path.join(worktrees, "approval")
            subprocess.run(["git", "-C", repo, "worktree", "add", "-qb", "approval", wt], check=True)
            cfg = bridge.load_config(dict(ENV, BRIDGE_TRANSPORT="github", BRIDGE_GITHUB_REPO="org/tasks",
                                          BRIDGE_ALLOWED_REPOS=repo, BRIDGE_APPROVERS="human",
                                          BRIDGE_WORKTREE_DIR=worktrees))
            issue = {"number": 8, "body": "agent: claude\nrepo: %s\n\nGoal: x\nOwned files: a.py" % repo}
            comments = [{"user": {"login": "bridge"}, "body": "NEEDS-APPROVAL: reboot\nworktree: %s\nbranch: approval" % wt},
                        {"user": {"login": "human"}, "body": "APPROVED: reboot once"}]
            order = []
            def fake_gh(*args):
                order.append(args)
                if args[:1] == ("api",) and "comments" in args[-1]:
                    return json.dumps([comments])
                if args[:1] == ("api",) and "user" in args:
                    return "bridge\n"
                if args[:1] == ("api",) and "issues?state=open" in args[-1]:
                    return json.dumps([[]])
                return ""
            with mock.patch("bridge.gh", side_effect=fake_gh), mock.patch("bridge.run_task", return_value="done") as task:
                bridge.resume_approved_issue(cfg, issue)
            task.assert_called_once()
            self.assertEqual(task.call_args.kwargs["existing_workdir"], os.path.realpath(wt))
            self.assertIn("Approved action: reboot once", task.call_args.args[1])
            self.assertLess(next(i for i, c in enumerate(order) if "--remove-label" in c), len(order))

    def test_missing_recorded_worktree_blocks_and_closes(self):
        cfg = bridge.load_config(dict(ENV, BRIDGE_TRANSPORT="github", BRIDGE_GITHUB_REPO="org/tasks",
                                      BRIDGE_ALLOWED_REPOS="/tmp", BRIDGE_APPROVERS="human"))
        issue = {"number": 9, "body": "agent: claude\nrepo: /tmp\n\nGoal: x"}
        comments = [{"user": {"login": "bridge"}, "body": "NEEDS-APPROVAL: x\nworktree: /missing/wt\nbranch: b"},
                    {"user": {"login": "human"}, "body": "APPROVED: x"}]
        calls = []
        def fake_gh(*args):
            calls.append(args)
            if args[:1] == ("api",) and "comments" in args[-1]: return json.dumps([comments])
            if args[:1] == ("api",) and "user" in args: return "bridge\n"
            return ""
        with mock.patch("bridge.gh", side_effect=fake_gh), mock.patch("bridge.run_task") as task:
            bridge.resume_approved_issue(cfg, issue)
        task.assert_not_called()
        self.assertTrue(any("blocked (worktree missing)" in c for c in calls))
        self.assertTrue(any(c[:2] == ("issue", "close") for c in calls))

    def test_worktree_path_and_branch_must_share_one_record(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_git_repo(d)
            worktrees = os.path.join(d, "worktrees")
            os.makedirs(worktrees)
            wt = os.path.join(worktrees, "recorded")
            subprocess.run(["git", "-C", repo, "worktree", "add", "-qb", "real-branch", wt], check=True)
            cfg = bridge.load_config(dict(ENV, BRIDGE_TRANSPORT="github", BRIDGE_GITHUB_REPO="org/tasks",
                                          BRIDGE_ALLOWED_REPOS=repo, BRIDGE_APPROVERS="human",
                                          BRIDGE_WORKTREE_DIR=worktrees))
            issue = {"number": 15, "body": "agent: claude\nrepo: %s\n\nGoal: x\nOwned files: a.py" % repo}
            comments = [{"user": {"login": "bridge"}, "body": "NEEDS-APPROVAL: x\nworktree: %s\nbranch: expected" % wt},
                        {"user": {"login": "human"}, "body": "APPROVED: do x"}]
            calls=[]
            def fake_gh(*args):
                calls.append(args)
                if args[:1] == ("api",) and "comments" in args[-1]: return json.dumps([comments])
                if args[:1] == ("api",) and "user" in args: return "bridge\n"
                return ""
            with mock.patch("bridge.gh", side_effect=fake_gh), mock.patch("bridge.run_task") as task, \
                    mock.patch("bridge.subprocess.run", return_value=mock.Mock(returncode=0, text=True,
                         stdout="worktree %s\nHEAD abc\n\nworktree /somewhere\nbranch refs/heads/expected\n" % os.path.realpath(wt))):
                bridge.resume_approved_issue(cfg, issue)
            task.assert_not_called()
            self.assertTrue(any("blocked (worktree missing)" in c for c in calls))

    def test_unset_assignee_does_not_call_add_assignee(self):
        with tempfile.TemporaryDirectory() as d:
            repo = os.path.join(d, "repo")
            os.makedirs(repo)
            cfg = bridge.load_config(dict(ENV, BRIDGE_TRANSPORT="github", BRIDGE_GITHUB_REPO="org/tasks",
                                          BRIDGE_ALLOWED_REPOS=repo, BRIDGE_SCOPE_FILE=os.path.join(d, "scopes.json"),
                                          BRIDGE_HEARTBEAT_FILE=os.path.join(d, "last_poll")))
            issue = {"number": 12, "author": {"login": "maylac"},
                     "body": "agent: claude\nrepo: %s\n\nGoal: x\nOwned files: src/a.py" % repo}
            calls = []
            def fake_gh(*args):
                calls.append(args)
                if args[0:2] == ("api", "--paginate") and "issues?state=open" in args[-1]:
                    return json.dumps([[issue] if "agent-task" in args[-1] else []])
                return ""
            with mock.patch("bridge.gh", side_effect=fake_gh), mock.patch("bridge.run_task", return_value="needs-approval"):
                bridge.poll_github_once(cfg)
            self.assertFalse(any("--add-assignee" in c for c in calls))

    def test_fake_gh_full_source_approval_resume_and_scope_flow(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_git_repo(d)
            bindir = os.path.join(d, "bin")
            os.makedirs(bindir)
            state_path = os.path.join(d, "gh-state.json")
            count_path = os.path.join(d, "agent-count")
            exact_source = "First line\n\n日本語 source\n\n"
            import hashlib
            digest = hashlib.sha256(exact_source.encode("utf-8")).hexdigest()
            issue = {"number": 41, "state": "open", "labels": ["agent-task"],
                     "user": {"login": "dispatcher"},
                     "body": "agent: claude\nrepo: %s\nsource: https://github.com/acme/project/issues/3#issuecomment-7 sha256:%s\n\nGoal: inspect source\nOwned files: docs/a.md" % (repo, digest)}
            duplicate_issue = {"number": 42, "state": "open", "labels": ["agent-task"],
                               "user": {"login": "dispatcher"},
                               "body": "agent: claude\nrepo: %s\n\nGoal: conflicting same-poll task\nOwned files: docs/" % repo}
            with open(state_path, "w", encoding="utf-8") as f:
                json.dump({"issues": [issue, duplicate_issue], "comments": {"41": [], "42": []}, "source": exact_source}, f)
            self.write_fake_gh(bindir)
            agent = os.path.join(bindir, "claude")
            Path(agent).write_text(r'''#!/usr/bin/env python3
import json, os, sys
f=os.environ["FAKE_AGENT_COUNT"]
try: n=int(open(f).read())
except OSError: n=0
open(f,"w").write(str(n+1))
assert "GH_TOKEN" not in os.environ
task=sys.argv[sys.argv.index("-p")+1]
assert task.endswith("Source comment:\nFirst line\n\n日本語 source\n\n")
if n:
 assert "Approved action: reboot once and retain evidence" in task
 assert os.path.exists("dirty.txt")
if n < 2:
 if n==0: open("dirty.txt","w").write("preserve")
 print("NEEDS-APPROVAL: reboot host")
else: print("completed")
''', encoding="utf-8")
            os.chmod(agent, 0o755)
            scope_file = os.path.join(d, "scopes.json")
            cfg = bridge.load_config(dict(ENV, BRIDGE_TRANSPORT="github", BRIDGE_GITHUB_REPO="acme/tasks",
                                          BRIDGE_ALLOWED_SENDERS="dispatcher", BRIDGE_ALLOWED_REPOS=repo,
                                          BRIDGE_APPROVERS="human", BRIDGE_APPROVAL_ASSIGNEE="human",
                                          BRIDGE_WORKTREE_DIR=os.path.join(d, "worktrees"),
                                          BRIDGE_SCOPE_FILE=scope_file, BRIDGE_COOLDOWN_FILE=os.path.join(d, "cooldowns.json"),
                                          BRIDGE_HEARTBEAT_FILE=os.path.join(d, "last_poll")))
            env_before = dict(os.environ)
            os.environ.update({"PATH": bindir + os.pathsep + os.environ["PATH"], "FAKE_GH_STATE": state_path,
                               "GH_TOKEN": "fixture-gh-token",
                               "FAKE_AGENT_COUNT": count_path})
            self.addCleanup(lambda: (os.environ.clear(), os.environ.update(env_before)))

            def read_json(path):
                with open(path, encoding="utf-8") as f:
                    return json.load(f)

            def write_json(path, value):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(value, f)

            def read_text(path):
                with open(path, encoding="utf-8") as f:
                    return f.read()

            def approve():
                data = read_json(state_path)
                data["comments"]["41"].append({"user": {"login": "human"},
                                                "body": "APPROVED: reboot once\nand retain evidence"})
                write_json(state_path, data)
            bridge.poll_github_once(cfg)
            data = read_json(state_path)
            self.assertIn("needs-approval", data["issues"][0]["labels"], data)
            self.assertEqual(data["issues"][0]["assignees"], ["human"])
            self.assertEqual(data["issues"][1]["state"], "closed")
            self.assertTrue(any("duplicate scope #41" in c["body"] for c in data["comments"]["42"]))
            markers = [c for c in data["comments"]["41"] if c["body"].startswith("NEEDS-APPROVAL:")]
            recorded = re.search(r"(?m)^worktree: (.+)$", markers[-1]["body"]).group(1)
            self.assertTrue(os.path.exists(os.path.join(recorded, "dirty.txt")))
            approve()
            bridge.poll_github_once(cfg)
            data = read_json(state_path)
            self.assertEqual(read_text(count_path), "2")
            self.assertIn("needs-approval", data["issues"][0]["labels"])
            self.assertEqual(data["issues"][0]["assignees"], ["human", "human"])
            bridge.poll_github_once(cfg)  # the prior approval cannot approve the later stop
            self.assertEqual(read_text(count_path), "2")
            approve()
            state = read_json(state_path)
            state["issues"].append({"number": 44, "state": "open", "labels": ["agent-task"],
                                    "user": {"login": "dispatcher"},
                                    "body": "agent: claude\nrepo: %s\n\nGoal: later same-poll conflict\nOwned files: docs/a.md" % repo})
            state["comments"]["44"] = []
            write_json(state_path, state)
            bridge.poll_github_once(cfg)
            data = read_json(state_path)
            self.assertEqual(data["issues"][0]["state"], "closed")
            self.assertEqual(read_text(count_path), "3")
            self.assertEqual(data["issues"][2]["state"], "closed")
            self.assertTrue(any("duplicate scope #41" in c["body"] for c in data["comments"]["44"]))
            self.assertEqual(read_json(scope_file)[0]["number"], 41)
            self.assertTrue(os.path.exists(os.path.join(recorded, "dirty.txt")))
            self.assertTrue(any("worktree retained (dirty): %s" % os.path.realpath(recorded) in c["body"]
                                for c in data["comments"]["41"]), data["comments"]["41"])

    def test_fake_gh_negative_poll_cases(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_git_repo(d)
            bindir = os.path.join(d, "bin")
            os.makedirs(bindir)
            self.write_fake_gh(bindir)
            agent = os.path.join(bindir, "claude")
            Path(agent).write_text('''#!/usr/bin/env python3
import os
p=os.environ["FAKE_AGENT_COUNT"]
try:
 with open(p) as f: n=int(f.read())
except OSError: n=0
with open(p,"w") as f: f.write(str(n+1))
print(os.environ.get("FAKE_AGENT_OUTPUT","unexpected agent run"))
''', encoding="utf-8")
            os.chmod(agent, 0o755)
            before = dict(os.environ)
            os.environ.update({"PATH": bindir + os.pathsep + os.environ["PATH"],
                               "FAKE_GH_STATE": os.path.join(d, "gh-state.json")})
            self.addCleanup(lambda: (os.environ.clear(), os.environ.update(before)))
            body_base = "agent: claude\nrepo: %s\n\nGoal: verify negative case\n" % repo
            cases = [
                ("missing-owned", "agent-task", body_base + "Owned files:\nAcceptance: check\n", None),
                ("source-mismatch", "agent-task",
                 "agent: claude\nrepo: %s\nsource: https://github.com/acme/project/issues/3#issuecomment-7 sha256:%s\n\n"
                 "Goal: mismatch\nOwned files: docs/a.md\n" % (repo, "0" * 64), None),
                ("missing-worktree", "needs-approval", body_base + "Owned files: docs/a.md\n",
                 [{"user": {"login": "bridge-bot"}, "body": "NEEDS-APPROVAL: x\nworktree: %s\nbranch: gone" %
                   os.path.join(d, "worktrees", "missing")},
                  {"user": {"login": "human"}, "body": "APPROVED: do x"}]),
                ("assignee-unset", "agent-task", body_base + "Owned files: docs/a.md\n", None),
            ]
            for offset, (name, label, body, comments) in enumerate(cases):
                number = 51 + offset
                state_path = os.environ["FAKE_GH_STATE"]
                issue = {"number": number, "state": "open", "labels": [label],
                         "user": {"login": "dispatcher"}, "body": body}
                with open(state_path, "w", encoding="utf-8") as f:
                    json.dump({"issues": [issue], "comments": {str(number): comments or []},
                               "source": "exact source"}, f)
                count_path = os.path.join(d, name + ".count")
                os.environ["FAKE_AGENT_COUNT"] = count_path
                os.environ["FAKE_AGENT_OUTPUT"] = "NEEDS-APPROVAL: do x" if name == "assignee-unset" else "unexpected agent run"
                cfg_env = dict(ENV, BRIDGE_TRANSPORT="github", BRIDGE_GITHUB_REPO="acme/tasks",
                               BRIDGE_ALLOWED_SENDERS="dispatcher", BRIDGE_ALLOWED_REPOS=repo,
                               BRIDGE_APPROVERS="human", BRIDGE_WORKTREE_DIR=os.path.join(d, "worktrees"),
                               BRIDGE_SCOPE_FILE=os.path.join(d, name + ".scopes.json"),
                               BRIDGE_COOLDOWN_FILE=os.path.join(d, name + ".cooldowns.json"),
                               BRIDGE_HEARTBEAT_FILE=os.path.join(d, name + ".last_poll"))
                cfg = bridge.load_config(cfg_env)
                bridge.poll_github_once(cfg)
                with open(state_path, encoding="utf-8") as f:
                    result = json.load(f)
                issue_result = result["issues"][0]
                calls = result["calls"]
                if name == "assignee-unset":
                    self.assertEqual(issue_result["state"], "open")
                    self.assertIn("needs-approval", issue_result["labels"])
                    self.assertFalse(any("--add-assignee" in call for call in calls))
                    self.assertEqual(Path(count_path).read_text(encoding="utf-8"), "1")
                else:
                    self.assertEqual(issue_result["state"], "closed")
                    self.assertFalse(os.path.exists(count_path), name)
                    expected = {"missing-owned": "failed (no owned files)",
                                "source-mismatch": "failed (source mismatch)",
                                "missing-worktree": "blocked (worktree missing)"}[name]
                    self.assertTrue(any(expected in c["body"] for c in result["comments"][str(number)]), name)

    def setup_git_repo(self, root):
        repo = os.path.join(root, "repo")
        os.makedirs(repo)
        subprocess.run(["git", "-C", repo, "init", "-q"], check=True)
        subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t",
                        "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        return repo

    def write_fake_gh(self, bindir):
        ghbin = os.path.join(bindir, "gh")
        Path(ghbin).write_text(r'''#!/usr/bin/env python3
import json, os, sys, urllib.parse
p=os.environ["FAKE_GH_STATE"]
with open(p) as f: s=json.load(f)
a=sys.argv[1:]
def save():
 with open(p,"w") as f: json.dump(s,f)
s.setdefault("calls",[]).append(a)
if a[:2]==["api","user"]: print("bridge-bot"); save(); raise SystemExit
if a and a[0]=="api":
 path=a[-1]
 if "issues?state=open" in path:
  label=urllib.parse.parse_qs(urllib.parse.urlparse(path).query).get("labels",[""])[0]
  print(json.dumps([[i for i in s["issues"] if i["state"]=="open" and label in i["labels"]]])); save(); raise SystemExit
 if path.endswith("/comments"):
  n=path.split("/")[-2]
  print(json.dumps([s["comments"].get(n,[])])); save(); raise SystemExit
 if path.endswith("/issues/comments/7"):
  print(json.dumps({"body":s.get("source","")})); save(); raise SystemExit
if a[:2]==["issue","edit"]:
 i=next(x for x in s["issues"] if str(x["number"])==a[2])
 if "--remove-label" in a:
  v=a[a.index("--remove-label")+1]
  if v in i["labels"]: i["labels"].remove(v)
 if "--add-label" in a:
  v=a[a.index("--add-label")+1]
  if v not in i["labels"]: i["labels"].append(v)
 if "--add-assignee" in a: i.setdefault("assignees",[]).append(a[a.index("--add-assignee")+1])
 save(); raise SystemExit
if a[:2]==["issue","comment"]:
 n=a[2]; body=a[a.index("--body")+1]
 s["comments"].setdefault(n,[]).append({"user":{"login":"bridge-bot"},"body":body}); save(); raise SystemExit
if a[:2]==["issue","close"]:
 i=next(x for x in s["issues"] if str(x["number"])==a[2]); i["state"]="closed"; save(); raise SystemExit
raise SystemExit("unexpected fake gh arguments")
''', encoding="utf-8")
        os.chmod(ghbin, 0o755)


class RoutingTest(unittest.TestCase):
    def setUp(self):
        self.cfg = bridge.load_config(ENV)

    def test_plan_routes_default_and_pinned(self):
        pol = self.cfg["policy"]
        self.assertEqual([r[0] for r in harness.plan_routes(pol, {"agent": "claude"})], ["claude", "claude", "codex", "grok"])
        self.assertEqual([r[0] for r in harness.plan_routes(pol, {"agent": "agy"})], ["agy", "claude", "codex", "grok"])
        self.assertEqual([r[0] for r in harness.plan_routes(pol, {"agent": "grok"})], ["grok", "claude", "codex"])
        self.assertEqual(harness.plan_routes(pol, {"agent": "claude", "model": "x"}), [("claude", "x")])
        self.assertEqual(len(harness.plan_routes(pol, {"agent": "claude", "fallback": "off"})), 1)
        self.assertEqual(harness.plan_routes(pol, {"agent": "claude", "model": "x", "fallback": "allow"})[0], ("claude", "x"))
        self.assertGreater(len(harness.plan_routes(pol, {"agent": "claude", "model": "x", "fallback": "allow"})), 1)

    def test_grok_is_last_resort_and_gated(self):
        pol = self.cfg["policy"]
        self.assertEqual(harness.plan_routes(pol, {"agent": "claude"})[-1], ("grok", ""))
        self.assertEqual(harness.plan_routes(pol, {"agent": "grok"})[0], ("grok", ""))
        self.assertFalse(self.cfg["grok_enabled"])
        cfg = bridge.load_config(dict(ENV, BRIDGE_GROK_ENABLED="1", BRIDGE_GROK_ARGS="--foo bar"))
        self.assertEqual(bridge.build_command({"agent": "grok"}, "t", bridge.load_config(dict(ENV)))[3:], ["--permission-mode", "acceptEdits"])
        self.assertEqual(bridge.build_command({"agent": "grok"}, "t", cfg), ["grok", "-p", "t", "--foo", "bar"])
        said = []
        self.assertEqual(bridge.run_task(self.cfg, "agent: grok\nrepo: /tmp\n\nx", "g1", said.append), "rejected")

    def test_cursor_route_is_isolated_and_gated(self):
        pol = self.cfg["policy"]
        self.assertEqual(harness.plan_routes(pol, {"agent": "cursor"}), [("cursor", "")])
        self.assertFalse(self.cfg["cursor_enabled"])
        self.assertEqual(bridge.build_command({"agent": "cursor", "model": "m"}, "task",
                                              bridge.load_config(dict(ENV, BRIDGE_CURSOR_ENABLED="1"))),
                         ["cursor-agent", "-p", "task", "--output-format", "text", "--model", "m"])
        cursor_cmd = bridge.build_command({"agent": "cursor"}, "task",
                                          bridge.load_config(dict(ENV, BRIDGE_CURSOR_ENABLED="1")))
        self.assertFalse(set(cursor_cmd) & {"--force", "--yolo", "--dangerously-skip-permissions",
                                           "--dangerously-bypass-approvals-and-sandbox"})
        self.assertEqual(harness.plan_routes(pol, {"agent": "claude"})[-1], ("grok", ""))


class CursorRunTest(unittest.TestCase):
    def setup_repo(self, root):
        repo = os.path.join(root, "repo")
        os.makedirs(repo)
        subprocess.run(["git", "-C", repo, "init", "-q"], check=True)
        subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t",
                        "commit", "-q", "--allow-empty", "-m", "i"], check=True)
        return repo

    def config(self, root, repo, binary, enabled="1"):
        return bridge.load_config(dict(ENV, BRIDGE_ALLOWED_REPOS=repo,
                                      BRIDGE_WORKTREE_DIR=os.path.join(root, "worktrees"),
                                      BRIDGE_COOLDOWN_FILE=os.path.join(root, "cooldowns.json"),
                                      BRIDGE_CURSOR_ENABLED=enabled, BRIDGE_CURSOR_BIN=binary))

    def config_with_policy(self, root, repo, binary, chains):
        policy = os.path.join(root, "routing.json")
        with open(policy, "w") as f:
            json.dump({"chains": chains}, f)
        cfg = self.config(root, repo, binary)
        cfg["policy"] = harness.load_policy(policy)
        return cfg

    def fake_cursor(self, path, exit_code=0):
        code = """#!/usr/bin/env python3
import json, os, sys
if '--help' in sys.argv:
    print('Usage: agent\\nStart the Cursor Agent\\n  -p, --print\\n  --output-format <text|json>\\n'
          '  --mode <mode>  ask: Q&A style (read-only). (choices: "plan", "ask")')
    raise SystemExit(0)
if os.environ.get('BRIDGE_TEST_CAPTURE'):
    with open(os.environ['BRIDGE_TEST_CAPTURE'], 'w') as f:
        json.dump(sys.argv[1:], f)
print('review complete')
raise SystemExit(%d)
""" % exit_code
        with open(path, "w") as f:
            f.write(code)
        os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)

    def test_disabled_gate_precedes_worktree_creation(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_repo(d)
            cfg = self.config(d, repo, "/missing/cursor-agent", enabled="0")
            said = []
            status = bridge.run_task(cfg, "agent: cursor\nrepo: %s\n\nreview" % repo, "disabled", said.append)
            self.assertEqual(status, "rejected")
            self.assertIn("BRIDGE_CURSOR_ENABLED=1", said[0])
            self.assertFalse(os.path.exists(cfg["worktrees"]))

    def test_missing_binary_is_blocked_before_worktree_creation(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_repo(d)
            cfg = self.config(d, repo, os.path.join(d, "missing"))
            said = []
            status = bridge.run_task(cfg, "agent: cursor\nrepo: %s\n\nreview" % repo, "missing", said.append)
            self.assertEqual(status, "blocked (no route)")
            self.assertIn("binary not found", said[0])
            self.assertFalse(os.path.exists(cfg["worktrees"]))

    def test_custom_cursor_chain_cannot_fall_back_to_codex(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_repo(d)
            binary = os.path.join(d, "cursor-agent")
            self.fake_cursor(binary)
            cfg = self.config_with_policy(d, repo, binary, {"cursor": ["cursor", "codex"]})
            said = []
            status = bridge.run_task(cfg, "agent: cursor\nrepo: %s\nfallback: allow\n\nReview." % repo,
                                     "cursor-isolated", said.append)
            self.assertEqual(status, "done")
            self.assertIn("started: cursor", said[0])
            self.assertNotIn("codex", said[-1])

    def test_non_cursor_custom_chain_cannot_reach_unverified_cursor(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_repo(d)
            binary = os.path.join(d, "missing-cursor-agent")
            cfg = self.config_with_policy(d, repo, binary, {"claude": ["claude", "cursor"]})
            bin_dir = os.path.join(d, "bin")
            os.makedirs(bin_dir)
            claude = os.path.join(bin_dir, "claude")
            with open(claude, "w") as f:
                f.write("#!/bin/sh\necho '429 rate limit'\nexit 1\n")
            os.chmod(claude, os.stat(claude).st_mode | stat.S_IEXEC)
            old_path = os.environ["PATH"]
            os.environ["PATH"] = bin_dir + os.pathsep + old_path
            self.addCleanup(os.environ.__setitem__, "PATH", old_path)
            said = []
            status = bridge.run_task(cfg, "agent: claude\nrepo: %s\n\nReview." % repo,
                                     "cursor-filtered", said.append)
            self.assertEqual(status, "blocked (no route)")
            self.assertNotIn("cursor:", said[-1])
            self.assertNotIn("cursor-agent", said[-1])
            self.assertIn("claude unavailable (rate_limit)", said[-1])

    def test_grok_build_named_agent_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_repo(d)
            binary = os.path.join(d, "agent")
            with open(binary, "w") as f:
                f.write("#!/bin/sh\necho 'Grok Build TUI command line options -p --output-format text'\n")
            os.chmod(binary, os.stat(binary).st_mode | stat.S_IEXEC)
            cfg = self.config(d, repo, binary)
            said = []
            status = bridge.run_task(cfg, "agent: cursor\nrepo: %s\n\nreview" % repo, "grok-alias", said.append)
            self.assertEqual(status, "rejected")
            self.assertIn("did not identify itself as Cursor", said[0])
            self.assertFalse(os.path.exists(cfg["worktrees"]))

    def test_cursor_help_without_required_options_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_repo(d)
            binary = os.path.join(d, "cursor-agent")
            with open(binary, "w") as f:
                f.write("#!/bin/sh\necho 'Cursor CLI but no supported print mode'\n")
            os.chmod(binary, os.stat(binary).st_mode | stat.S_IEXEC)
            cfg = self.config(d, repo, binary)
            said = []
            status = bridge.run_task(cfg, "agent: cursor\nrepo: %s\n\nReview." % repo,
                                     "cursor-unsupported", said.append)
            self.assertEqual(status, "rejected")
            self.assertIn("does not advertise required", said[0])
            self.assertFalse(os.path.exists(cfg["worktrees"]))

    def test_cursor_help_without_ask_mode_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_repo(d)
            binary = os.path.join(d, "cursor-agent")
            with open(binary, "w") as f:
                f.write("#!/bin/sh\necho 'Cursor Agent -p --print --output-format text'\n")
            os.chmod(binary, os.stat(binary).st_mode | stat.S_IEXEC)
            cfg = self.config(d, repo, binary)
            said = []
            status = bridge.run_task(cfg, "agent: cursor\nrepo: %s\n\nReview." % repo, "no-ask", said.append)
            self.assertEqual(status, "rejected")
            self.assertIn("--mode ask", said[0])
            self.assertFalse(os.path.exists(cfg["worktrees"]))

    def test_cursor_run_argv_has_no_write_or_bypass_flags(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_repo(d)
            binary = os.path.join(d, "cursor-agent")
            self.fake_cursor(binary)
            capture = os.path.join(d, "argv.json")
            os.environ["BRIDGE_TEST_CAPTURE"] = capture
            self.addCleanup(os.environ.pop, "BRIDGE_TEST_CAPTURE", None)
            said = []
            status = bridge.run_task(self.config(d, repo, binary), "agent: cursor\nrepo: %s\n\nReview." % repo,
                                     "argv", said.append)
            self.assertEqual(status, "done")
            with open(capture) as f:
                argv = json.load(f)
            self.assertEqual(argv[0], "-p")
            self.assertTrue(argv[1].startswith(harness.CURSOR_PREAMBLE))
            self.assertEqual(argv[2:], ["--output-format", "text"])
            self.assertFalse(set(argv) & {"--force", "-f", "--yolo", "--sandbox", "--approve-mcps",
                                          "--auto-review", "--api-key", "--endpoint", "--worktree"})

    def test_cursor_help_failure_is_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_repo(d)
            binary = os.path.join(d, "cursor-agent")
            with open(binary, "w") as f:
                f.write("#!/bin/sh\necho 'Cursor CLI'\nexit 2\n")
            os.chmod(binary, os.stat(binary).st_mode | stat.S_IEXEC)
            cfg = self.config(d, repo, binary)
            said = []
            status = bridge.run_task(cfg, "agent: cursor\nrepo: %s\n\nReview." % repo,
                                     "cursor-help-failed", said.append)
            self.assertEqual(status, "blocked (no route)")
            self.assertIn("--help failed", said[0])
            self.assertFalse(os.path.exists(cfg["worktrees"]))

    def test_cursor_contract_runs_read_only_command_without_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_repo(d)
            binary, capture = os.path.join(d, "cursor-agent"), os.path.join(d, "args.json")
            self.fake_cursor(binary)
            cfg = self.config(d, repo, binary)
            old_capture = os.environ.get("BRIDGE_TEST_CAPTURE")
            os.environ["BRIDGE_TEST_CAPTURE"] = capture
            self.addCleanup(lambda: os.environ.pop("BRIDGE_TEST_CAPTURE", None) if old_capture is None else os.environ.__setitem__("BRIDGE_TEST_CAPTURE", old_capture))
            said = []
            status = bridge.run_task(cfg, "agent: cursor\nrepo: %s\nmodel: gpt-test\n\nReview source." % repo,
                                     "cursor-ok", said.append)
            self.assertEqual(status, "done")
            with open(capture) as f:
                args = json.load(f)
            self.assertEqual(args[:1], ["-p"])
            self.assertIn("--output-format", args)
            self.assertIn("text", args)
            self.assertEqual(args[-2:], ["--model", "gpt-test"])
            self.assertIn("read-only review", args[1])
            self.assertIn("Do not edit, create, delete, commit, or publish files.", args[1])
            self.assertIn("started: cursor", said[0])

    def test_cursor_task_failure_does_not_fall_back(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.setup_repo(d)
            binary = os.path.join(d, "cursor-agent")
            self.fake_cursor(binary, exit_code=1)
            cfg = self.config(d, repo, binary)
            said = []
            status = bridge.run_task(cfg, "agent: cursor\nrepo: %s\n\nReview source." % repo,
                                     "cursor-fail", said.append)
            self.assertEqual(status, "failed (exit 1)")
            self.assertIn("review complete", said[-1])
            self.assertNotIn("route:", said[-1])
            self.assertNotIn("codex", said[-1])

    def test_unavailable_kind_only_on_failure(self):
        self.assertIsNone(harness.unavailable_kind(0, "429 rate limit"))
        self.assertEqual(harness.unavailable_kind(1, "x\nusage limit, resets at 5pm")[0], "rate_limit")
        self.assertEqual(harness.unavailable_kind(1, "Not logged in")[0], "auth")
        self.assertEqual(harness.unavailable_kind(1, "Error: Not signed in. run grok login")[0], "auth")
        self.assertEqual(harness.unavailable_kind(1, "You've hit your session limit · resets 2:50pm (Asia/Tokyo)"),
                         ("rate_limit", "You've hit your session limit · resets 2:50pm (Asia/Tokyo)"))
        self.assertEqual(harness.unavailable_kind(1, "API Error 529 overloaded")[0], "model_unavailable")
        self.assertIsNone(harness.unavailable_kind(1, "assertion failed"))

    def test_cooldown_expires(self):
        now = [1000.0]
        with tempfile.TemporaryDirectory() as d:
            c = harness.Cooldowns(os.path.join(d, "c.json"), clock=lambda: now[0])
            c.mark(("claude", "m"), "rate_limit", 60)
            self.assertTrue(c.active(("claude", "m")))
            now[0] = 1061
            self.assertIsNone(c.active(("claude", "m")))


def codex_snapshot(used=20):
    return {"limitId": "codex", "primary": {"usedPercent": used, "windowDurationMins": 10080,
                                           "resetsAt": int(time.time()) + 600},
            "secondary": None, "spendControlReached": False, "rateLimitReachedType": None,
            "individualLimit": None}


def write_fake_codex(path, result):
    path = Path(path)
    path.write_text("""#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
log = Path(__file__).with_suffix(".calls")
def record(text):
    with log.open("a") as f:
        print(text, file=f)
if sys.argv[1] == "exec":
    record("exec")
    print("codex ok")
    sys.exit(0)
assert sys.argv[1:] == ["app-server", "--stdio"]
assert os.getcwd() == "/"
assert "GH_TOKEN" not in os.environ
for method in ("initialize", "initialized", "account/rateLimits/read"):
    request = json.loads(sys.stdin.readline())
    assert request["method"] == method
    record(method)
    if method == "initialize":
        print(json.dumps({"method": "notification", "params": {}}), flush=True)
        print(json.dumps({"id": request["id"], "result": {"userAgent": "fake"}}), flush=True)
    if method == "account/rateLimits/read":
        assert request["params"] == {}
        wire = json.dumps({"id": request["id"], "result": %r})
        print(wire[:12], end="", flush=True)
        time.sleep(0.01)
        print(wire[12:], flush=True)
""" % result, encoding="utf-8")
    path.chmod(0o755)


class CodexQuotaTest(unittest.TestCase):
    def test_single_and_multiple_windows_and_unrelated_pools(self):
        snapshot = codex_snapshot(89)
        result = {"ordinaryUsageAllowed": True, "rateLimits": snapshot,
                  "rateLimitsByLimitId": {"codex": snapshot.copy(), "unrelated": codex_snapshot(100)}}
        now = time.time()
        self.assertIsNone(harness.quota_block_from_result(result, now))
        result["rateLimitsByLimitId"]["codex"]["secondary"] = dict(snapshot["primary"], usedPercent=90)
        self.assertIn("10% remaining", harness.quota_block_from_result(result, now))

    def test_individual_limit_and_new_metadata(self):
        now = time.time()
        for remaining in (0, 10, 11, 100):
            with self.subTest(remaining=remaining):
                cap = {"remainingPercent": remaining, "resetsAt": int(now) + 60, "limit": "10", "used": "2"}
                snapshot = dict(codex_snapshot(), individualLimit=cap, displayMetadata={"label": "ordinary"})
                result = {"ordinaryUsageAllowed": True, "rateLimits": snapshot}
                if remaining > 10:
                    self.assertIsNone(harness.quota_block_from_result(result, now))
                else:
                    self.assertIn("%d%% remaining" % remaining, harness.quota_block_from_result(result, now))
        for cap in ({"remainingPercent": 100, "resetsAt": int(now)},
                    {"remainingPercent": True, "resetsAt": int(now) + 60},
                    {"remainingPercent": 101, "resetsAt": int(now) + 60}):
            with self.subTest(cap=cap):
                result = {"ordinaryUsageAllowed": True, "rateLimits": dict(codex_snapshot(), individualLimit=cap)}
                self.assertIn("invalid or stale", harness.quota_block_from_result(result, now))

    def test_selected_model_pool_and_alias_base_model(self):
        alias = dict(codex_snapshot(100), limitId="alias", normalModelSlug="base")
        for pool_key in ("alias", "pool-id-for-alias"):
            with self.subTest(pool_key=pool_key):
                result = {"ordinaryUsageAllowed": True, "rateLimits": codex_snapshot(),
                          "rateLimitsByLimitId": {pool_key: alias}}
                self.assertIn("0% remaining", harness.quota_block_from_result(result, time.time(), "alias"))
                self.assertIsNone(harness.quota_block_from_result(result, time.time(), "base"))
                self.assertIsNone(harness.quota_block_from_result(result, time.time()))
        keyed = {"ordinaryUsageAllowed": True, "rateLimits": codex_snapshot(),
                 "rateLimitsByLimitId": {"selected": dict(codex_snapshot(95), limitId=None)}}
        self.assertIn("5% remaining", harness.quota_block_from_result(keyed, time.time(), "selected"))

    def test_missing_stale_invalid_or_restricted_quota_blocks(self):
        snapshot = codex_snapshot()
        window = snapshot["primary"]
        result = {"ordinaryUsageAllowed": True, "rateLimits": snapshot}
        now = time.time()
        for patch in ({"primary": None}, {"primary": dict(window, usedPercent=True)},
                      {"primary": dict(window, usedPercent=101)}, {"primary": dict(window, usedPercent=-1)},
                      {"primary": dict(window, usedPercent="20")}, {"primary": dict(window, resetsAt=int(now))},
                      {"secondary": {}}, {"primary": dict(window, windowDurationMins=0)},
                      {"tertiary": window}, {"spendControlReached": True}, {"rateLimitReachedType": "other"},
                      {"individualLimit": {}}, {"limitId": "unrelated"}):
            with self.subTest(patch=patch):
                self.assertTrue(harness.quota_block_from_result(dict(result, rateLimits=dict(snapshot, **patch)), now))
        for patch in ({"ordinaryUsageAllowed": False}, {"ordinaryUsageAllowed": None},
                      {"rateLimits": None, "rateLimitsByLimitId": {"codex": snapshot}},
                      {"rateLimitsByLimitId": []}, {"rateLimitsByLimitId": {"codex": None}},
                      {"rateLimits": {"credits": {"unlimited": True}}}):
            with self.subTest(patch=patch):
                self.assertTrue(harness.quota_block_from_result(dict(result, **patch), now))

    def test_failed_protocol_never_discloses_raw_output(self):
        with tempfile.TemporaryDirectory() as d:
            binary = Path(d) / "codex"
            for line in ("not JSON with private text", '[1,2]', '{"id":1,"error":{"message":"private"}}'):
                with self.subTest(line=line):
                    binary.write_text("#!/bin/sh\necho " + shlex.quote(line) + "\n", encoding="utf-8")
                    binary.chmod(0o755)
                    reason = harness.codex_quota_block(str(binary))
                    self.assertIn("unavailable", reason)
                    self.assertNotIn("private", reason)
            self.assertIn("unavailable", harness.codex_quota_block(str(binary) + ".missing"))

    def test_rate_limit_rpc_error_after_successful_initialize(self):
        with tempfile.TemporaryDirectory() as d:
            binary = Path(d) / "codex"
            binary.write_text("""#!/bin/sh
read -r initialize
echo '{"id":1,"result":{}}'
read -r initialized
read -r request
echo '{"method":"account/rateLimits/updated","params":{}}'
echo '{"id":2,"error":{"message":"private"}}'
""", encoding="utf-8")
            binary.chmod(0o755)
            reason = harness.codex_quota_block(str(binary))
            self.assertIn("unavailable", reason)
            self.assertNotIn("private", reason)

    def test_every_attempt_reads_fresh_limits_with_fragmented_replies(self):
        with tempfile.TemporaryDirectory() as d:
            binary = Path(d) / "codex"
            for used in (89, 90):
                write_fake_codex(binary, {"ordinaryUsageAllowed": True, "rateLimits": codex_snapshot(used)})
                reason = harness.codex_quota_block(str(binary))
                if used == 89:
                    self.assertIsNone(reason)
                else:
                    self.assertIn("10% remaining", reason)
            methods = binary.with_suffix(".calls").read_text().splitlines()
            self.assertEqual(methods, ["initialize", "initialized", "account/rateLimits/read"] * 2)

    def test_partial_pipe_times_out_and_wrapper_child_is_stopped(self):
        with tempfile.TemporaryDirectory() as d:
            binary = Path(d) / "codex"
            leaked = Path(d) / "child-survived"
            binary.write_text("#!/bin/sh\n(sleep 0.5; touch " + shlex.quote(str(leaked)) + ") &\n"
                              "printf '{'\nwait\n", encoding="utf-8")
            binary.chmod(0o755)
            self.assertIn("timed out", harness.codex_quota_block(str(binary), timeout=0.10))
            time.sleep(0.6)
            self.assertFalse(leaked.exists())


class FallbackRunTest(unittest.TestCase):
    """End-to-end run_task with fake agent binaries on PATH."""

    def fake(self, d, name, code, text):
        path = os.path.join(d, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\necho %s\nexit %d\n" % (shlex.quote(text), code))
        os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)

    def run_contract(self, header, claude=(1, "You've hit your session limit · resets 2:50pm (Asia/Tokyo)"),
                     agent="claude", quota_used=20):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        d = directory.name
        repo = os.path.join(d, "repo")
        os.makedirs(repo)
        for cmd in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"]):
            subprocess.run(["git", "-C", repo] + cmd, check=True)
        bin_dir = os.path.join(d, "bin")
        os.makedirs(bin_dir)
        self.fake(bin_dir, "claude", *claude)
        write_fake_codex(os.path.join(bin_dir, "codex"),
                         {"ordinaryUsageAllowed": True, "rateLimits": codex_snapshot(quota_used)})
        cfg = bridge.load_config(dict(ENV, BRIDGE_ALLOWED_REPOS=repo, BRIDGE_WORKTREE_DIR=os.path.join(d, "wt"),
                                      BRIDGE_COOLDOWN_FILE=os.path.join(d, "cd.json")))
        old = os.environ["PATH"]
        os.environ["PATH"] = bin_dir + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        said = []
        status = bridge.run_task(cfg, "agent: %s\nrepo: %s\n%s\n\ndo it" % (agent, repo, header), "t1", said.append)
        return status, said, cfg

    def test_rate_limited_claude_falls_back_visibly(self):
        status, said, cfg = self.run_contract("")
        self.assertEqual(status, "done")
        self.assertIn("route:", said[-1])
        self.assertIn("claude:claude-opus-5-5 unavailable (rate_limit)", said[-1])
        self.assertIn("ran codex:gpt-6-luna", said[-1])
        # the cooldown means a second task skips the dead routes without running them
        self.assertTrue(harness.Cooldowns(cfg["cooldowns"]).active(("claude", "claude-opus-5-5")))

    def test_reserve_blocks_pinned_codex_without_invoking_agent(self):
        for header in ("fallback: off", "model: explicit"):
            with self.subTest(header=header):
                status, said, cfg = self.run_contract(header, agent="codex", quota_used=90)
                self.assertEqual(status, "blocked (no route)")
                self.assertIn("10% remaining", said[-1])
                self.assertFalse(cfg["_last_run_invoked"])
                calls = Path(cfg["worktrees"]).parent / "bin/codex.calls"
                self.assertEqual(calls.read_text().splitlines(), ["initialize", "initialized", "account/rateLimits/read"])

    def test_quota_skip_visible_when_claude_requires_approval(self):
        status, said, _ = self.run_contract("", agent="codex", quota_used=100, claude=(0, "NEEDS-APPROVAL: reboot"))
        self.assertEqual(status, "needs-approval")
        marker = next(item for item in said if item.startswith("NEEDS-APPROVAL:"))
        self.assertIn("0% remaining", marker)
        self.assertIn("ran claude:claude-sonnet-5-5", marker)

    def test_approval_marker_omits_raw_cli_error_of_earlier_route(self):
        # opus fails with a raw auth line naming an account and a local path; sonnet asks for approval
        raw = "Error: not logged in as alice@example.com (/Users/alice/.claude/creds)"
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        d = directory.name
        repo = os.path.join(d, "repo")
        os.makedirs(repo)
        for cmd in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"]):
            subprocess.run(["git", "-C", repo] + cmd, check=True)
        bin_dir = os.path.join(d, "bin")
        os.makedirs(bin_dir)
        claude = os.path.join(bin_dir, "claude")
        with open(claude, "w") as f:
            f.write('#!/bin/sh\ncase "$*" in *opus*) echo %s; exit 1;; esac\necho "NEEDS-APPROVAL: reboot"\n'
                    % shlex.quote(raw))
        os.chmod(claude, 0o755)
        cfg = bridge.load_config(dict(ENV, BRIDGE_ALLOWED_REPOS=repo, BRIDGE_WORKTREE_DIR=os.path.join(d, "wt"),
                                      BRIDGE_COOLDOWN_FILE=os.path.join(d, "cd.json")))
        old = os.environ["PATH"]
        os.environ["PATH"] = bin_dir + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        said = []
        status = bridge.run_task(cfg, "agent: claude\nrepo: %s\n\ndo it" % repo, "t1", said.append)
        self.assertEqual(status, "needs-approval")
        marker = next(item for item in said if item.startswith("NEEDS-APPROVAL:"))
        self.assertIn("claude:claude-opus-5-5 unavailable (auth)", marker)
        self.assertIn("ran claude:claude-sonnet-5-5", marker)
        self.assertNotIn("alice", marker)
        self.assertNotIn("not logged in", marker)

    def run_with_fake_claude(self, script):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        d = directory.name
        repo = os.path.join(d, "repo")
        os.makedirs(repo)
        for cmd in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"]):
            subprocess.run(["git", "-C", repo] + cmd, check=True)
        bin_dir = os.path.join(d, "bin")
        os.makedirs(bin_dir)
        claude = os.path.join(bin_dir, "claude")
        with open(claude, "w") as f:
            f.write("#!/bin/sh\n" + script)
        os.chmod(claude, 0o755)
        cfg = bridge.load_config(dict(ENV, BRIDGE_ALLOWED_REPOS=repo, BRIDGE_WORKTREE_DIR=os.path.join(d, "wt"),
                                      BRIDGE_COOLDOWN_FILE=os.path.join(d, "cd.json")))
        old = os.environ["PATH"]
        os.environ["PATH"] = bin_dir + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        said = []
        with contextlib.redirect_stderr(io.StringIO()) as log:
            status = bridge.run_task(cfg, "agent: claude\nrepo: %s\n\ndo it" % repo, "t1", said.append)
        return status, "\n".join(said), log.getvalue()

    def test_result_comment_omits_raw_cli_error_of_earlier_route(self):
        raw = "Error: not logged in as alice@example.com (/Users/alice/.claude/creds)"
        status, comment, log = self.run_with_fake_claude(
            'case "$*" in *opus*) echo %s; exit 1;; esac\necho finished\n' % shlex.quote(raw))
        self.assertEqual(status, "done")
        self.assertIn("claude:claude-opus-5-5 unavailable (auth)", comment)
        self.assertIn("ran claude:claude-sonnet-5-5", comment)
        self.assertNotIn("alice", comment)
        self.assertNotIn("not logged in", comment)
        self.assertIn("not logged in as alice", log)  # detail stays in the local log

    def test_no_route_comment_omits_raw_cli_errors(self):
        raw = "Error: not logged in as alice@example.com (/Users/alice/.claude/creds)"
        status, comment, log = self.run_with_fake_claude("echo %s; exit 1\n" % shlex.quote(raw))
        self.assertEqual(status, "blocked (no route)")
        self.assertIn("unavailable (auth)", comment)
        self.assertNotIn("alice", comment)
        self.assertNotIn("not logged in", comment)
        self.assertIn("not logged in as alice", log)

    def test_failed_run_comment_omits_cli_stderr(self):
        status, comment, log = self.run_with_fake_claude(
            'echo "partial work"\necho "Error: crash reading /Users/alice/.claude/creds token=sk-abc" >&2\nexit 1\n')
        self.assertEqual(status, "failed (exit 1)")
        self.assertIn("partial work", comment)
        self.assertNotIn("alice", comment)
        self.assertNotIn("sk-abc", comment)
        self.assertIn("sk-abc", log)

    def test_early_rate_limit_line_is_reduced_to_reset_time(self):
        # the rate-limit line sits before the last TAIL_LINES lines, so classify_output catches it
        status, comment, log = self.run_with_fake_claude(
            'echo "usage limit reached for alice@example.com resets 2:50pm (Asia/Tokyo)"\n'
            'i=0; while [ $i -lt 40 ]; do echo "line $i"; i=$((i+1)); done\nexit 1\n')
        self.assertEqual(status, "blocked (rate limit)")
        self.assertIn("resets 2:50pm (Asia/Tokyo)", comment)
        self.assertNotIn("alice", comment)
        self.assertIn("alice", log)

    def test_reset_time_keeps_only_time_and_zone(self):
        self.assertEqual(harness.reset_time("You've hit your session limit · resets 2:50pm (Asia/Tokyo)"),
                         "resets 2:50pm (Asia/Tokyo)")
        self.assertEqual(harness.reset_time("error: 429 rate limit, resets at 17:10 JST"), "resets 17:10 (JST)")
        self.assertEqual(harness.reset_time("quota exhausted for alice (/Users/alice)"), "")
        self.assertEqual(harness.reset_time("usage limit; resets 2026-12-10T14:50:00+09:00"),
                         "resets 2026-12-10T14:50:00+09:00")
        self.assertEqual(harness.reset_time("resets 2026-12-10 14:50 for alice"), "")  # unparsed form: no time
        self.assertEqual(harness.reset_time("resets 12/10 2:50pm"), "")
        self.assertEqual(harness.reset_time("Limit hit. It resets 14:50."), "resets 14:50")

    def test_healthy_claude_never_probes_codex(self):
        status, _, cfg = self.run_contract("", claude=(0, "ok"))
        self.assertEqual(status, "done")
        self.assertFalse((Path(cfg["worktrees"]).parent / "bin/codex.calls").exists())

    def test_codex_cooldown_skips_the_quota_probe(self):
        _, _, cfg = self.run_contract("", claude=(0, "ok"))
        harness.Cooldowns(cfg["cooldowns"]).mark(("codex", "gpt-6-luna"), "rate_limit", 60)
        repo, = cfg["repos"]
        said = []
        status = bridge.run_task(cfg, "agent: codex\nfallback: off\nrepo: %s\n\nwork" % repo, "t2", said.append)
        self.assertEqual(status, "blocked (no route)")
        self.assertIn("rate_limit until", said[-1])
        self.assertFalse((Path(cfg["worktrees"]).parent / "bin/codex.calls").exists())

    def test_pinned_model_never_falls_back(self):
        status, said, _ = self.run_contract("model: claude-opus-5-5")
        self.assertEqual(status, "blocked (no route)")
        self.assertIn("claude:claude-opus-5-5 unavailable (rate_limit), resets 2:50pm (Asia/Tokyo), retry after", said[-1])
        self.assertNotIn("session limit", said[-1])  # raw CLI line stays in the local log
        self.assertNotIn("codex", said[-1].split("```")[0].replace("fallback", ""))

    def test_real_failure_does_not_fall_back(self):
        status, said, _ = self.run_contract("", claude=(1, "AssertionError in test"))
        self.assertEqual(status, "failed (exit 1)")


if __name__ == "__main__":
    unittest.main()
