#!/usr/bin/env bash
# The instruction symlinks (~/AGENTS.md, ~/CLAUDE.md, ~/.claude/CLAUDE.md) point
# into the main checkout. Running sync-instructions.sh --check from a linked
# worktree, as every bridge run does, must not report them as broken just
# because $ROOT is the worktree.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_TMP="$(cd "$(/usr/bin/mktemp -d "${TMPDIR:-/tmp}/sync-instructions-worktree.XXXXXX")" && pwd -P)"
cleanup() { rm -rf "$TEST_TMP"; }
trap cleanup EXIT

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  exit 1
}

MAIN="$TEST_TMP/main"
WT="$TEST_TMP/wt"
HOME_FIXTURE="$TEST_TMP/home"
mkdir -p "$MAIN/scripts" "$MAIN/home" "$MAIN/claude" "$HOME_FIXTURE/.claude" "$HOME_FIXTURE/.codex"

cp "$ROOT/scripts/sync-instructions.sh" "$MAIN/scripts/"
printf 'core\n' > "$MAIN/home/AGENTS.md"
printf 'claude header\n' > "$MAIN/home/claude-header.md"
printf 'soul core\n' > "$MAIN/home/soul-core.md"
# Generate claude/CLAUDE.md so the fixture has no content drift.
HOME="$HOME_FIXTURE" bash "$MAIN/scripts/sync-instructions.sh" >/dev/null 2>&1 || true

git -C "$MAIN" init -q
git -C "$MAIN" add -A
git -C "$MAIN" -c user.name=test -c user.email=test@example.invalid commit -q -m fixture
git -C "$MAIN" worktree add -q "$WT" -b wt-branch

# Live home wired to the main checkout, as install.sh does.
ln -s "$MAIN/home/AGENTS.md" "$HOME_FIXTURE/AGENTS.md"
ln -s "$MAIN/home/AGENTS.md" "$HOME_FIXTURE/CLAUDE.md"
ln -s "$MAIN/claude/CLAUDE.md" "$HOME_FIXTURE/.claude/CLAUDE.md"
ln -s ../AGENTS.md "$HOME_FIXTURE/.codex/AGENTS.md"
mkdir -p "$HOME_FIXTURE/.grok/rules" "$HOME_FIXTURE/.gemini"
ln -s "$HOME_FIXTURE/AGENTS.md" "$HOME_FIXTURE/.grok/rules/AGENTS.md"
ln -s ../AGENTS.md "$HOME_FIXTURE/.gemini/AGENTS.md"

for checkout in "$MAIN" "$WT"; do
  if ! output="$(HOME="$HOME_FIXTURE" bash "$checkout/scripts/sync-instructions.sh" --check 2>&1)"; then
    printf '%s\n' "$output" >&2
    fail "sync-instructions.sh --check from $checkout reported drift"
  fi
done

rm "$HOME_FIXTURE/.gemini/AGENTS.md"
if output="$(HOME="$HOME_FIXTURE" bash "$WT/scripts/sync-instructions.sh" --check 2>&1)"; then
  fail 'missing Antigravity global rules link was accepted'
fi
grep -Fq "LINK BROKEN: $HOME_FIXTURE/.gemini/AGENTS.md" <<<"$output" || fail 'expected Antigravity link failure'
ln -s ../AGENTS.md "$HOME_FIXTURE/.gemini/AGENTS.md"

# A home wired to the worktree is still wrong: it must point at the main checkout.
rm "$HOME_FIXTURE/AGENTS.md"
ln -s "$WT/home/AGENTS.md" "$HOME_FIXTURE/AGENTS.md"
if output="$(HOME="$HOME_FIXTURE" bash "$WT/scripts/sync-instructions.sh" --check 2>&1)"; then
  fail 'a link into the worktree was accepted'
fi
grep -Fq "LINK BROKEN: $HOME_FIXTURE/AGENTS.md" <<<"$output" || {
  printf '%s\n' "$output" >&2
  fail 'expected LINK BROKEN for ~/AGENTS.md'
}

printf 'sync-instructions worktree test passed\n'
