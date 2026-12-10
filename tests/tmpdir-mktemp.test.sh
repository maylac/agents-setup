#!/usr/bin/env bash
# macOS mktemp without a template ignores $TMPDIR and writes to the per-user
# confstr directory under /var/folders, which sandboxed agent sessions cannot
# write (EPERM). Scripts and tests must pass an explicit "${TMPDIR:-/tmp}/..." template.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_TMP="$(/usr/bin/mktemp -d "${TMPDIR:-/tmp}/tmpdir-mktemp-test.XXXXXX")"
cleanup() { rm -rf "$TEST_TMP"; }
trap cleanup EXIT

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  exit 1
}

# 1. Static: no template-less mktemp call in repo scripts or tests.
if /usr/bin/grep -nE 'mktemp( -d)?[[:space:]]*\)' "$ROOT"/scripts/*.sh "$ROOT"/tests/*.sh; then
  fail "mktemp called without a \${TMPDIR:-/tmp} template"
fi

# 2. Behavior: a shim that refuses anything outside $TMPDIR, like the sandbox does.
SANDBOX_TMP="$TEST_TMP/tmp"
mkdir -p "$TEST_TMP/bin" "$SANDBOX_TMP"
cat > "$TEST_TMP/bin/mktemp" <<'SHIM'
#!/usr/bin/env bash
last="${!#}"
case "$#:$last" in
  0:*|1:-d) echo "mktemp: mkstemp failed: Operation not permitted" >&2; exit 1 ;;
esac
case "$last" in
  "$TMPDIR"/*) exec /usr/bin/mktemp "$@" ;;
  *) echo "mktemp: $last: Operation not permitted" >&2; exit 1 ;;
esac
SHIM
chmod +x "$TEST_TMP/bin/mktemp"

HOME_FIXTURE="$TEST_TMP/home"
mkdir -p "$HOME_FIXTURE/.agents/skills/demo" "$HOME_FIXTURE/.hermes/skills" \
  "$HOME_FIXTURE/.claude/skills" "$HOME_FIXTURE/.codex/skills"
printf -- '---\nname: demo\n---\n' > "$HOME_FIXTURE/.agents/skills/demo/SKILL.md"

HOME="$HOME_FIXTURE" TMPDIR="$SANDBOX_TMP" PATH="$TEST_TMP/bin:$PATH" \
  bash "$ROOT/scripts/sync-skills.local.sh" >/dev/null 2>"$TEST_TMP/err" ||
  fail "sync-skills.local.sh failed under a TMPDIR-only sandbox: $(cat "$TEST_TMP/err")"
[ -L "$HOME_FIXTURE/.claude/skills/demo" ] || fail "sync-skills.local.sh did not link demo"

printf 'tmpdir-mktemp test passed\n'
