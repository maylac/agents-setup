# Workflow

- Home-wide principles and safety rules are single-sourced in `~/AGENTS.md` and loaded through the `~/CLAUDE.md` symlink. Claude Code's project `AGENTS.md` loading depends on the active version and memory mode; check the loaded instructions and explicitly read the applicable project `AGENTS.md` if it is absent. If cwd is outside `$HOME` (for example, a temp worktree), read `~/AGENTS.md` before side-effectful work.
- When the active session supports plan mode, use it for ambiguous requirements, architectural work, or decisions that need user review before edits. For ordinary multi-step work, state a brief plan and proceed. For bug reports, inspect evidence, fix the root cause, and verify without unnecessary hand-holding.
- Route recurring workflow lessons through the `self-improve` skill. Technical solutions that required a real pivot go through `extract-approach`.
- For routine authorized Bash work, execute safe compound commands directly. Separate read-only checks, builds, and tests from a command that matches a native `ask` rule so those checks can run without waiting for its approval. Prefer direct commands and native filters (for example, `gh pr checks --watch` and `gh pr view --json ...`) to unnecessary shell wrappers, polling loops, and pipelines. Preserve command order and failure handling, and honor native permission prompts and Hard Stops.
- When the user has already approved a concrete set of routine PR merges, avoid a second conversational approval. Verify each repository, PR number, head/base, and required checks first. Group independent approved merge commands with the same scope in one reviewable Bash request when feasible, keeping verification commands separate from the merge request. Keep production deployment, human-only boundaries, and the dedicated ops lane governed by their existing requirements.
- Follow shared model-routing and cross-harness collaboration policy in `~/AGENTS.md`. In Claude Code, see the Claude agent and performance rules for native routing and bounded delegation. Check Codex quota there before any Codex dispatch.

# Design Quality

Before user-facing UI work, load `~/.claude/DESIGN.md` when it exists. Otherwise resolve `~/.claude/CLAUDE.md` and read the sibling `DESIGN.md`. Follow its pre-ship process and use a task-relevant design skill available in the current session.

# Memory System

Use auto-memory proactively, but verify paths, names, and state against current files before acting.

# Model Routing

Use Claude's configured model for Claude-owned execution; the current main-session default is Opus 5.5 at medium effort unless the user chooses otherwise. Use one high-effort Opus review for a material risky change; reserve xhigh for exceptional tasks. Fable agents are opt-in. For ordinary actionable work with a useful division, delegate a bounded task to an external harness while advancing a separate part locally, following the shared policy below.

## Token Efficiency

Prefer deterministic tools and focused reads over broad context gathering. Request concise worker evidence. Stop when relevant checks pass, and rerun broader checks only after a change, failure, or specific unresolved risk. Use a short plan for complex work; reassess after two identical failed approaches.

# Cross-Harness Collaboration

Follow the default cross-harness collaboration policy in `~/AGENTS.md`. Use Antigravity and Grok Build proactively in interactive work when a task admits useful independent parts.

- Antigravity is the first choice for bounded lookup, inventory, extraction, documentation drafts, and test enumeration. From the task working directory, confirm `command -v agy` and run `CROSS_HARNESS_WORKER=1 agy --print "$brief" --model gemini-helium-low --mode accept-edits --print-timeout 30m --output-format text`.
- Grok Build is an independent worker for bounded coding, debugging, or analysis with explicit acceptance checks. Confirm `command -v grok` and run `CROSS_HARNESS_WORKER=1 grok -p "$brief" --permission-mode acceptEdits` within the task's time budget.
- Use the `cross-harness-collab` skill for Codex work or consultation, after the Codex quota check in `~/AGENTS.md`. For direct read-only consultation, mark the peer `CROSS_HARNESS_PEER=1`, specify read-only scope, and use plan mode. Each brief carries the goal, working directory, exclusive owned paths or read-only scope, acceptance checks, and the time budget. Require no further delegation and no external side effects beyond the task's authorization. Verify the returned output and changed files before claiming completion. Direct interactive work stays out of the GitHub dispatch queue.

# Mobile Completion Reporting

Use mobile completion notifications only when the hook is registered and its target script exists. Do not claim a notification was delivered without success evidence. Preserve any installed hook wiring; when it is absent, report completion in the current task.
