#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
trial="$(mktemp -d "${TMPDIR:-/tmp}/backup-inventory.XXXXXX")"
trap 'rm -rf "$trial"' EXIT
repo="$trial/repo"
mkdir -p "$repo/scripts" "$repo/manifests" "$repo/skills/one" "$repo/skills/.scratch" "$trial/home"
git -C "$repo" init -q
cp "$root/scripts/validate.sh" "$repo/scripts/"
touch "$repo/skills/one/SKILL.md"
printf '## Skill snapshot\n\n- one\n' > "$repo/manifests/inventory.md"
HOME="$trial/home" bash "$repo/scripts/validate.sh" > "$trial/log" 2>&1
for entries in '- missing' $'- one\n- one'; do
  printf '## Skill snapshot\n\n%s\n' "$entries" > "$repo/manifests/inventory.md"
  if HOME="$trial/home" bash "$repo/scripts/validate.sh" > "$trial/log" 2>&1; then
    echo 'validator accepted stale or duplicate skill inventory' >&2
    exit 1
  fi
  grep -q 'skill inventory' "$trial/log"
done
