#!/bin/bash
# PostToolUse hook (Write|Edit|MultiEdit): regenerate ~/brain/index.md when brain files are added or removed.
# Adapted from poteto/brainmaxxing for a global vault; emits bare wikilinks only.
set -euo pipefail

BRAIN_DIR="${BRAIN_DIR:-$HOME/brain}"
input="$(cat)"
file="$(printf '%s' "$input" | jq -r '.tool_input.file_path // empty' 2>/dev/null || true)"
case "$file" in
  "$BRAIN_DIR"/*|"$(cd "$BRAIN_DIR" 2>/dev/null && pwd -P)"/*) ;;
  *) exit 0 ;;
esac

INDEX="${BRAIN_DIR}/index.md"
[ -f "$INDEX" ] || exit 0

disk=$(find -L "$BRAIN_DIR" -name "*.md" ! -path "$BRAIN_DIR/index.md" -type f -not -path '*/.git/*' -not -path '*/.obsidian/*' \
    | sed "s|^${BRAIN_DIR}/||; s|\.md$||" | sort)
indexed=$(sed -n 's/.*\[\[\([^]]*\)\]\].*/\1/p' "$INDEX" | sort)
[ "$disk" = "$indexed" ] && exit 0

emit_files() { while IFS= read -r f; do [ -n "$f" ] && echo "- [[$f]]"; done; }
dirs=$(echo "$disk" | grep '/' | sed 's|/.*||' | sort -u || true)

{
  echo "# Brain"
  for section in $dirs; do
    files=$(echo "$disk" | grep -E "^${section}(/|$)" || true)
    [ -z "$files" ] && continue
    header="$(printf '%s' "$section" | awk '{print toupper(substr($0,1,1)) substr($0,2)}')"
    printf '\n## %s\n' "$header"
    echo "$files" | emit_files
  done
  standalone=$(echo "$disk" | grep -v '/' || true)
  for section in $dirs; do standalone=$(echo "$standalone" | grep -vx "$section" || true); done
  if [ -n "$standalone" ]; then printf '\n## Other\n'; echo "$standalone" | emit_files; fi
  echo ""
} > "$INDEX"
