#!/bin/bash
# SessionStart hook: inject the global brain index (brainmaxxing) so the agent knows what knowledge exists.
BRAIN_INDEX="${BRAIN_DIR:-$HOME/brain}/index.md"
cat > /dev/null
if [ -f "$BRAIN_INDEX" ]; then
  echo "Brain vault index (~/brain) — read the relevant files before acting:"
  echo ""
  cat "$BRAIN_INDEX"
fi
