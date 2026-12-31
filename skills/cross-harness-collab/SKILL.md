---
name: cross-harness-collab
description: Delegate one bounded owned-path task or request read-only judgment when a task needs another harness. Check Codex capacity before selecting it for fallback, independent review, or an explicit request.
---

# Cross-harness collaboration

Follow the default split in `~/AGENTS.md`: from Claude, ordinary bounded splits go to Antigravity or Grok Build first, and this skill covers Codex when it fits, as a fallback, for an independent review, or on explicit request. From Codex, this skill is the route to Claude. Before invoking `--target codex`, apply the Codex quota check in `~/AGENTS.md`. The caller makes this check before launching the helper, against the same Codex CLI the helper runs (`codex` on PATH, symlinks resolved), the same `CODEX_HOME`, and the model passed to the helper; a bridge-side reading does not apply (`agents-setup/docs/post-pro-harness-routing.md`). Skip Codex when the reading is unknown or any applicable window has 10% or less remaining. If Codex was pinned, report the block. If review is required, choose a permitted independent reviewer or leave the review pending.

The main session owns planning, integration, and final decisions. Within Codex, Luna executes and Astra judges; Claude execution defaults to Opus 5.5 at medium effort. When splitting work, use one external worker with explicit disjoint file ownership and acceptance checks. Do not duplicate work between owner and worker. Task authorization covers bounded local edits and tests, not unrelated external side effects.

## Modes

Run `scripts/consult.py` from this skill directory, selecting the other harness with `--target claude|codex` and `--cwd`. The brief is read from stdin; the helper prints one JSON receipt.

- `--mode work`: the worker may edit its assigned files and run scoped tests. Requires at least one `--owned-path` (repeatable, relative to `--cwd`). Defaults: Codex `gpt-6-luna` high (`workspace-write` sandbox), Claude `claude-opus-5-5` medium (Read/Glob/Grep/Edit/Write/Bash, `acceptEdits`, $5 budget); timeout 600 s.
- `--mode consult` (default, backward compatible): read-only judgment. Defaults: Codex `gpt-6-astra` low (`read-only` sandbox), Claude `claude-opus-5-5` medium (Read/Glob/Grep only, $1 budget); timeout 120 s. `--owned-path` is rejected.

`--model`/`--effort` overrides win. Missing CLIs, auth failures, or model errors are reported, never silently rerouted; if a route is unavailable, say so and continue authorized work locally without claiming the other harness participated. Both routes use the installed CLI and its existing auth. The Claude route runs in safe mode with no setting sources or session persistence; the Codex route ignores user config and rules, disables hooks, and sets `project_doc_max_bytes=0`. Codex resolves the CLI through symlinks and prepends the real executable's bundle directory to the child `PATH`, without changing global shell configuration. Put any needed repo rules in the brief.

## Briefs and ownership

Send the goal, acceptance checks, relevant paths or diff, applicable repo rules, and evidence. Omit the transcript and your preferred conclusion. For work, list the owned paths and say what others concurrently own.

Owned paths are a coordination contract stated in the prompt, not an OS per-file sandbox; the helper validates that they stay inside `--cwd` but does not enforce which files the worker edits. A work receipt with `status: "returned"` and `task_verified: false` records a response, not task success; the owner inspects artifacts and runs acceptance checks before reporting completion. Preflight errors set `partial_changes_possible: false`; failures after launch set it true, so inspect owned paths before retrying.

Workers and peers are marked (`CROSS_HARNESS_WORKER=1` / `CROSS_HARNESS_PEER=1`) and must not spawn peers, native agents, or another harness; the helper refuses nested calls.

## Bounds

Consultation: one pass, then at most one focused follow-up as a fresh session with a delta brief; then decide rather than looping for agreement. This is not a cap on actual work: the owner may issue further distinct scoped tasks or revisions when needed.

If an outer runner imposes a timeout, set it about 15 seconds longer than `--timeout` so the helper can stop and reap its child. `SIGKILL` cannot be intercepted, so avoid externally killing the helper. Treat session IDs and model self-statements as metadata; `model_verified: false` means serving identity is unverified (the current Codex JSON stream omits it).

## Examples

```sh
printf '%s\n' 'Goal: ...' 'Acceptance: ...' 'Others own: ...' | \
  python3 /path/to/cross-harness-collab/scripts/consult.py \
  --target codex --cwd /path/to/repo --mode work \
  --owned-path src/foo.py --owned-path tests/test_foo.py --timeout 900

printf '%s\n' 'Question: ...' 'Evidence: ...' | \
  python3 /path/to/cross-harness-collab/scripts/consult.py \
  --target codex --cwd /path/to/repo
```
