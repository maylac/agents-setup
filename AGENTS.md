# Agent Guide

## Purpose

agents-setup is the canonical repo for shared Claude, Codex, skill, command, hook, and home-instruction configuration.

## Commands

- `scripts/validate.sh` runs the repo validation checks.
- `scripts/audit-sync.sh` checks live-home parity.
- `scripts/backup.sh` refreshes inventory snapshots.

## Guardrails

- `main` takes changes only through a pull request with the `validate` check passing; a direct push is rejected by the ruleset.
- Keep unrelated dirty state out of commits; this repo often has local config work in flight.
- Preserve symlink intent when changing shared files.
- Update live home files and repo snapshots together when the task changes runtime behavior.
