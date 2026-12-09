"""Shared harness for every dispatched agent: one preamble, one routing policy.

The bridge asks this module (a) what to prepend to every task so Claude Code,
Codex and Antigravity follow the same rules, (b) which agent/model routes to
try, in order, and (c) whether a failed run means "route unavailable" (fall
back to the next route) or "task failed" (stop and report). Fallbacks are never
silent: the bridge lists every hop in the result comment.
"""
import json
import os
import re
import selectors
import signal
import subprocess
import time

PREAMBLE = """\
[dispatched run] Follow ~/AGENTS.md (Hard Stops, Core Principles) and this repo's AGENTS.md.
- Stay inside the owned files; do not re-scope. Do not delegate to another harness.
- Hard Stop (force push, irreversible deletion, payments/credentials, publishing, prod deploy, daemon restart): do not do it; print one line starting with NEEDS-APPROVAL: and the exact action, then stop.
- Approved action only authorizes the exact action in the `Approved action:` preamble, once. Never bypass a denied operation; report the denied line and stop.
- Commit on the current branch. Run the acceptance checks; stop when they pass; after two failed approaches stop and report blocked.
- Final message: status, changed files, each check command pass/fail, commit/PR link, notes (max 5 lines). No transcripts or full diffs.

Task:
"""

CURSOR_PREAMBLE = """\
[dispatched read-only review] Analyze the assigned source and return findings in text.
- Read files and source only. Do not edit, create, delete, commit, or publish files.
- Do not delegate or perform actions outside this bounded review.
- Report concrete findings with file and line references, or say none were found.

Task:
"""

# Order matters: the first matching kind wins. Applied to the output tail of a non-zero exit only.
UNAVAILABLE = (
    ("rate_limit", re.compile(r"(?i)(\b429\b|rate.?limit|session limit|usage limit|quota|resets? at)")),
    ("auth", re.compile(r"(?i)(not logged in|not signed in|grok login|/login\b|\b401\b|unauthori[sz]ed|invalid api key|authentication (failed|required))")),
    ("model_unavailable", re.compile(r"(?i)(overloaded|\b529\b|\b503\b|model.{0,40}(not found|not available|does not exist|unsupported)|no access to model)")),
)
TAIL_LINES = 30
# Only the reset time and time-zone name are lifted out of a raw CLI line, so a
# public comment can carry the reset time without the rest of the line.
# An ISO 8601 timestamp is taken whole; a clock time must not run on into other digits.
RESET_RE = re.compile(r"(?i:\bresets?(?: at)?) (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?(?![\w:+-]|\.\w)"
                      r"|\d{1,2}(?::\d{2})?(?: ?(?i:[ap]m))?(?![\w:/-]|\.\w))"
                      r"(?: \(([A-Za-z_]+(?:/[A-Za-z0-9_+-]+)+)\)| ([A-Z]{2,5})\b)?")
DEFAULT_COOLDOWN = {"rate_limit": 1800, "auth": 3600, "model_unavailable": 900, "binary_missing": 3600}
CODEX_RESERVE_PERCENT = 10


def quota_block_from_result(result, now, model=""):
    """Return a safe skip reason, or None when every reported Codex window has headroom."""
    if not isinstance(result, dict) or result.get("ordinaryUsageAllowed") is not True:
        return "Codex ordinary usage denied or unverified"
    by_id = result.get("rateLimitsByLimitId")
    if by_id is not None and not isinstance(by_id, dict):
        return "Codex quota pools unverified"
    snapshots = [("codex", result.get("rateLimits"))]
    for pool_id, snapshot in (by_id or {}).items():
        if pool_id == "codex":
            snapshots.append(("codex", snapshot))
        elif model and (pool_id == model or isinstance(snapshot, dict) and snapshot.get("limitId") == model):
            # normalModelSlug identifies an alias's base; it does not make
            # the alias pool applicable to a run of the base model.
            snapshots.append((model, snapshot))
    for expected_id, snapshot in snapshots:
        if not isinstance(snapshot, dict) or snapshot.get("limitId") not in (None, expected_id):
            return "Codex quota snapshot unverified"
        if snapshot.get("spendControlReached") is not False or snapshot.get("rateLimitReachedType") is not None:
            return "Codex quota restricted or unverified"
        individual = snapshot.get("individualLimit")
        if individual is not None:
            if not isinstance(individual, dict):
                return "Codex individual limit unverified"
            remaining, reset = individual.get("remainingPercent"), individual.get("resetsAt")
            if (type(remaining) is not int or not 0 <= remaining <= 100
                    or type(reset) is not int or reset <= now):
                return "Codex individual limit invalid or stale"
            if remaining <= CODEX_RESERVE_PERCENT:
                return "Codex individual limit %d%% remaining (reserve %d%%)" % (remaining, CODEX_RESERVE_PERCENT)
        # The protocol allows additional metadata. A new window, however, needs
        # to be understood before we can assert headroom across all windows.
        for key, value in snapshot.items():
            if key in ("primary", "secondary") or value is None:
                continue
            if (key in ("tertiary", "quaternary") or key.lower().endswith(("window", "windows"))
                    or isinstance(value, dict) and ("windowDurationMins" in value or "usedPercent" in value)):
                return "Codex quota window unsupported"
        windows = [snapshot.get(k) for k in ("primary", "secondary") if snapshot.get(k) is not None]
        if not windows:
            return "Codex quota windows missing"
        for window in windows:
            if not isinstance(window, dict):
                return "Codex quota window unverified"
            used, minutes, reset = (window.get(k) for k in ("usedPercent", "windowDurationMins", "resetsAt"))
            if (type(used) is not int or not 0 <= used <= 100 or type(minutes) is not int or minutes <= 0
                    or type(reset) is not int or reset <= now):
                return "Codex quota window invalid or stale"
            remaining = 100 - used
            if remaining <= CODEX_RESERVE_PERCENT:
                return "Codex quota %d%% remaining in %d-min window (reserve %d%%)" % (
                    remaining, minutes, CODEX_RESERVE_PERCENT)
    return None


def _rpc_replies(pipe, deadline):
    """Yield bounded JSON lines from the pipe using a single handshake deadline."""
    pending = b""
    with selectors.DefaultSelector() as selector:
        selector.register(pipe, selectors.EVENT_READ)
        while True:
            seconds = deadline - time.monotonic()
            if seconds <= 0 or not selector.select(seconds):
                raise TimeoutError()
            chunk = os.read(pipe.fileno(), 8192)
            if not chunk:
                raise ValueError()
            *lines, pending = (pending + chunk).split(b"\n")
            if len(pending) > 65536:
                raise ValueError()
            for line in lines:
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError()
                yield message


def _read_codex_limits(binary, timeout):
    env = {key: os.environ[key] for key in ("HOME", "PATH", "CODEX_HOME", "TMPDIR", "USER", "LOGNAME")
           if key in os.environ}
    with subprocess.Popen([binary, "app-server", "--stdio"], cwd="/", env=env, start_new_session=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        replies = _rpc_replies(proc.stdout, time.monotonic() + timeout)

        def send(message):
            proc.stdin.write(json.dumps(message).encode() + b"\n")
            proc.stdin.flush()

        def result_for(request_id):
            for message in replies:
                if type(message.get("id")) is int and message["id"] == request_id and "method" not in message:
                    if "error" in message or not isinstance(message.get("result"), dict):
                        raise ValueError()
                    return message["result"]

        try:
            send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "bridge_quota", "version": "1"}}})
            result_for(1)
            send({"method": "initialized", "params": {}})
            send({"id": 2, "method": "account/rateLimits/read", "params": {}})
            return result_for(2)
        finally:
            replies.close()
            # The configured executable can be a wrapper whose child still holds the pipe.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def codex_quota_block(binary, timeout=8, *, model=""):
    """Probe on demand, never using a cached result or returning private RPC data."""
    try:
        result = _read_codex_limits(binary, timeout)
    except TimeoutError:
        return "Codex quota probe timed out"
    except (OSError, ValueError, RecursionError):
        return "Codex quota probe unavailable"
    return quota_block_from_result(result, time.time(), model)


def route_id(route):
    return "%s:%s" % route if route[1] else route[0]


def parse_route(text):
    agent, _, model = text.partition(":")
    return agent.strip(), model.strip()


def load_policy(path):
    with open(path) as f:
        raw = json.load(f)
    chains = {}
    for agent, routes in raw["chains"].items():
        chain = [parse_route(r) for r in routes]
        if not chain or chain[0][0] != agent:
            raise SystemExit("harness: chain for %r must start with an %r route" % (agent, agent))
        chains[agent] = chain
    return {"chains": chains, "cooldown": dict(DEFAULT_COOLDOWN, **raw.get("cooldown_seconds", {}))}


def plan_routes(policy, header):
    """Ordered routes to try. An explicit `model:` or `fallback: off` pins the run to one route."""
    agent = header["agent"]
    chain = list(policy["chains"][agent])
    allow = header.get("fallback", "").lower()
    if header.get("model"):
        chain[0] = (agent, header["model"])
    if allow == "off" or (header.get("model") and allow != "allow"):
        return chain[:1]
    seen, routes = set(), []
    for r in chain:
        if r not in seen:
            seen.add(r)
            routes.append(r)
    return routes


def unavailable_kind(returncode, output):
    """Return (kind, matching line) when a non-zero exit means the route itself is unusable."""
    if returncode == 0:
        return None
    for line in reversed(output.splitlines()[-TAIL_LINES:]):
        for kind, rx in UNAVAILABLE:
            if rx.search(line):
                return kind, line.strip()[:200]
    return None


def reset_time(text):
    """Return "resets <time> (<zone>)" lifted from a CLI line, or "" when none is found."""
    m = RESET_RE.search(text)
    if not m:
        return ""
    zone = m.group(2) or m.group(3)
    return "resets %s%s" % (m.group(1), " (%s)" % zone if zone else "")


class Cooldowns:
    """Routes that recently reported themselves unavailable; skipped until `until` (epoch)."""

    def __init__(self, path, clock=time.time):
        self.path, self.clock = path, clock

    def _load(self):
        try:
            with open(self.path) as f:
                return json.load(f)
        except (FileNotFoundError, ValueError):
            return {}

    def active(self, route):
        entry = self._load().get(route_id(route))
        if entry and entry["until"] > self.clock():
            return entry
        return None

    def mark(self, route, kind, seconds, detail=""):
        data = {k: v for k, v in self._load().items() if v["until"] > self.clock()}
        data[route_id(route)] = {"until": self.clock() + seconds, "kind": kind, "detail": detail}
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, self.path)
