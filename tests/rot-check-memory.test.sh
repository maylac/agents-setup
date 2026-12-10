#!/usr/bin/env bash
# rot_check の auto-memory 検査が、実在する projects/*/memory を見ること。
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
TMP=$(mktemp -d "${TMPDIR:-/tmp}/rot-check-memory.XXXXXX")
trap 'rm -r "$TMP"' EXIT

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  exit 1
}

run_check() {
  HOME="$TMP" python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
import rot_check
f = rot_check.Findings()
rot_check.check_memory(f)
for _sev, _sec, msg in f.items:
    print(msg)
' "$ROOT/selfimprove/scripts"
}

out=$(run_check)
grep -Fq 'auto-memory のディレクトリが1つも無い' <<<"$out" || fail 'no memory dir must be reported'

# セッションは ~/workspace などで動き、HOME 直下の projects/-Users-x/memory は存在しない。
work="$TMP/.claude/projects/-Users-x-workspace/memory"
mkdir -p "$work" "$TMP/.claude/projects/-Users-x-empty/memory"
printf -- '- [A](a.md) — a\n- [Gone](gone.md) — gone\n' >"$work/MEMORY.md"
printf 'a\n' >"$work/a.md"
printf 'b\n' >"$work/b.md"
out=$(run_check)
[ "$(wc -l <<<"$out" | tr -d ' ')" = 2 ] || fail "expected exactly 2 findings, got: $out"
grep -Fq -- '-Users-x-workspace: MEMORY.md が指すファイルが無い: gone.md' <<<"$out" || fail 'dangling index link missed'
grep -Fq -- '-Users-x-workspace: 索引に載っていないメモリ: b.md' <<<"$out" || fail 'unindexed memory missed'

printf 'x\n' >"$TMP/.claude/projects/-Users-x-empty/memory/x.md"
out=$(run_check)
grep -Fq 'MEMORY.md が無い' <<<"$out" || fail 'memory files without an index must be reported'

echo 'rot-check-memory: ok'
