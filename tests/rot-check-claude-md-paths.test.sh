#!/usr/bin/env bash
# rot_check の CLAUDE.md 参照検査: ファイル名だけの言及は agents-setup の追跡ファイルにあれば実在扱い。
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
TMP=$(mktemp -d "${TMPDIR:-/tmp}/rot-check-claude-md.XXXXXX")
trap 'rm -rf "$TMP"' EXIT

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  exit 1
}

repo="$TMP/workspace/maylac/agents-setup"
mkdir -p "$repo/slack-bridge" "$repo/claude" "$repo/a" "$repo/b" "$TMP/.claude"
printf '#\n' >"$repo/slack-bridge/doctor.py"
printf '#\n' >"$repo/slack-bridge/untracked.py"
printf '#\n' >"$repo/slack-bridge/deleted.py"
printf '#\n' >"$repo/a/twice.py"
printf '#\n' >"$repo/b/twice.py"
git -C "$repo" init -q
git -C "$repo" add slack-bridge/doctor.py slack-bridge/deleted.py a/twice.py b/twice.py
rm "$repo/slack-bridge/deleted.py"
printf '%s\n' 'run `doctor.py`, `untracked.py`, `missing.py`, `deleted.py`, `twice.py` and `nope/doctor.py`' >"$TMP/CLAUDE.md"
printf '# global\n' >"$TMP/.claude/CLAUDE.md"

out=$(HOME="$TMP" python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
import rot_check
f = rot_check.Findings()
rot_check.check_claude_md(f)
for _sev, _sec, msg in f.items:
    print(msg)
' "$ROOT/selfimprove/scripts")

if grep -Fq ': doctor.py' <<<"$out"; then fail 'tracked bare filename reported as missing'; fi
grep -Fq ': untracked.py' <<<"$out" || fail 'untracked bare filename must still be reported'
grep -Fq ': missing.py' <<<"$out" || fail 'missing bare filename must still be reported'
grep -Fq ': nope/doctor.py' <<<"$out" || fail 'a path with a directory must still be checked as a path'
grep -Fq ': deleted.py' <<<"$out" || fail 'a tracked file deleted from disk must be reported'
grep -Fq ': twice.py' <<<"$out" || fail 'a name tracked more than once is ambiguous and must be reported'

echo 'rot-check-claude-md-paths: ok'
