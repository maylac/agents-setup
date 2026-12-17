#!/usr/bin/env bash
# Stop hook: block the end of a turn while repo validation fails.
# Exit 0 lets the turn end; exit 2 returns stderr to Claude so it keeps working.
set -u

input="$(cat)"
# One forced retry only: a second consecutive stop is let through so an
# environment-caused failure cannot loop. CI remains the final gate.
if printf '%s' "$input" | /usr/bin/grep -q '"stop_hook_active"[[:space:]]*:[[:space:]]*true'; then
  exit 0
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root" || exit 0

base="$(git merge-base HEAD origin/main 2>/dev/null || true)"
if [ -z "$(git status --porcelain 2>/dev/null)" ] &&
   { [ -z "$base" ] || [ "$base" = "$(git rev-parse HEAD)" ]; }; then
  exit 0
fi

# An empty HOME makes validate.sh skip the live-home parity audit, as in CI.
# That audit compares ~ against the live checkout and always fails in a worktree.
empty_home="$(mktemp -d "${TMPDIR:-/tmp}/stop-check-home.XXXXXX")"
trap 'rm -rf "$empty_home"' EXIT
if ! output="$(HOME="$empty_home" bash scripts/validate.sh 2>&1)"; then
  {
    echo "scripts/validate.sh failed; fix it before finishing:"
    printf '%s\n' "$output" | /usr/bin/grep -v '^ok:' | tail -20
  } >&2
  exit 2
fi
exit 0
