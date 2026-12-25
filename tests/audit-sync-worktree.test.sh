#!/usr/bin/env bash
# The live symlinks (~/AGENTS.md, ~/.claude/CLAUDE.md, rules, ...) point into the
# main checkout. Running audit-sync.sh from a linked worktree, as every bridge run
# does, must not report them as mismatched just because $ROOT is the worktree.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_TMP="$(cd "$(/usr/bin/mktemp -d "${TMPDIR:-/tmp}/audit-sync-worktree.XXXXXX")" && pwd -P)"
cleanup() { rm -rf "$TEST_TMP"; }
trap cleanup EXIT

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  exit 1
}

MAIN="$TEST_TMP/main"
WT="$TEST_TMP/wt"
HOME_FIXTURE="$TEST_TMP/home"
mkdir -p "$MAIN/scripts" "$MAIN/manifests" "$MAIN/codex/hooks" "$MAIN/templates" "$MAIN/home" \
  "$MAIN/claude/hooks" "$MAIN/claude/rules/common" "$MAIN/claude/rules/typescript" \
  "$MAIN/claude/rules/python" "$MAIN/claude/rules/swift" "$MAIN/claude/rules/kotlin" \
  "$HOME_FIXTURE/.claude/rules" "$HOME_FIXTURE/.codex"

cp "$ROOT/scripts/audit-sync.sh" "$ROOT/scripts/portable-codex-hooks.jq" "$MAIN/scripts/"
printf '{"version":1}\n' > "$MAIN/manifests/ai-config-sync.json"
printf '{"version":1,"exceptions":[]}\n' > "$MAIN/manifests/skill-store-exceptions.json"
printf '{"hooks":{}}\n' > "$MAIN/codex/hooks.json"
printf '{"hooks":{}}\n' > "$MAIN/templates/claude-settings.public.json"
printf 'home agents\n' > "$MAIN/home/AGENTS.md"
for f in CLAUDE.md AGENTS.md RTK.md; do printf '%s\n' "$f" > "$MAIN/claude/$f"; done
for d in common typescript python swift kotlin; do printf 'rule\n' > "$MAIN/claude/rules/$d/rule.md"; done

git -C "$MAIN" init -q
git -C "$MAIN" add -A
git -C "$MAIN" -c user.name=test -c user.email=test@example.invalid commit -q -m fixture
git -C "$MAIN" worktree add -q "$WT" -b wt-branch

# Live home wired to the main checkout, as install.sh does.
ln -s "$MAIN/home/AGENTS.md" "$HOME_FIXTURE/AGENTS.md"
ln -s "$MAIN/home/AGENTS.md" "$HOME_FIXTURE/CLAUDE.md"
ln -s ../AGENTS.md "$HOME_FIXTURE/.codex/AGENTS.md"
mkdir -p "$HOME_FIXTURE/.grok/rules" "$HOME_FIXTURE/.gemini"
ln -s "$HOME_FIXTURE/AGENTS.md" "$HOME_FIXTURE/.grok/rules/AGENTS.md"
ln -s ../AGENTS.md "$HOME_FIXTURE/.gemini/AGENTS.md"
for f in CLAUDE.md AGENTS.md RTK.md; do ln -s "$MAIN/claude/$f" "$HOME_FIXTURE/.claude/$f"; done
for d in common typescript python swift kotlin; do ln -s "$MAIN/claude/rules/$d" "$HOME_FIXTURE/.claude/rules/$d"; done
printf '{}\n' > "$HOME_FIXTURE/.claude/settings.json"
printf '{"hooks":{}}\n' > "$HOME_FIXTURE/.codex/hooks.json"

for checkout in "$MAIN" "$WT"; do
  # Other checks fail against this sparse fixture; only the symlink results matter here.
  output="$(HOME="$HOME_FIXTURE" bash "$checkout/scripts/audit-sync.sh" 2>&1 || true)"
  if grep -F 'symlink mismatch' <<<"$output"; then
    fail "audit-sync.sh from $checkout reported a symlink mismatch"
  fi
  for label in '~/AGENTS.md' '~/.claude/CLAUDE.md' '~/.claude/rules/kotlin' '~/.grok/rules/AGENTS.md' '~/.gemini/AGENTS.md'; do
    grep -Fxq "ok: $label symlink" <<<"$output" || {
      printf '%s\n' "$output" >&2
      fail "audit-sync.sh from $checkout did not accept $label"
    }
  done
done

# A home wired to the worktree is still wrong: it must point at the main checkout.
rm "$HOME_FIXTURE/AGENTS.md"
ln -s "$WT/home/AGENTS.md" "$HOME_FIXTURE/AGENTS.md"
output="$(HOME="$HOME_FIXTURE" bash "$WT/scripts/audit-sync.sh" 2>&1 || true)"
grep -Fq '~/AGENTS.md symlink mismatch' <<<"$output" || fail 'a link into the worktree was accepted'

printf 'audit-sync worktree test passed\n'
