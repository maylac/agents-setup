# Review guide

This repo is live configuration: `home/AGENTS.md`, `claude/`, `codex/` and `skills/` are symlinked into the home directory of the Mac mini, so a merged change takes effect in the next agent session without a deploy step.

## What counts as severe

- A change that widens what an agent may do without asking: permission allow rules, sandbox exclusions, hook removal, or weaker wording in the Hard Stops section of `home/AGENTS.md`.
- A change to `slack-bridge/` that can run a contract from a sender outside the allowlist, drop the worktree isolation, or close an issue without a result comment.
- A secret, token, private path or hostname committed to this public repo (`scripts/validate.sh` checks known patterns; new kinds are not covered).
- A broken symlink target or generated file drift (`claude/CLAUDE.md` is generated from `home/claude-header.md`).
- A launchd template change that restarts shared workloads.

## How to report

- Give `file:line` for every behavioural finding, and the range when the same problem repeats.
- Check the areas that broke before: hook parity between `claude/hooks` and `codex/hooks`, the install and audit-sync fixtures, and bridge routing fallbacks.
- Do not repeat what CI already reports (`scripts/validate.sh` and `tests/`).
- Style and naming findings are minor; list at most five.
