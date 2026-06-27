#!/usr/bin/env bash
# Reads CLAUDE_TOOL_INPUT env var (set by Claude CLI PostToolUse hook) to extract
# the bd close command, then ticks the matching checkbox in the active tasks.md.
#
# Claude CLI injects: CLAUDE_TOOL_INPUT (JSON with "command" field)
# Example input: {"command": "bd close SmartCope-2w4"}

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

# Extract issue ID from the bd close command
# CLAUDE_TOOL_INPUT is JSON like: {"command":"bd close SmartCope-2w4 --reason=\"done\""}
if [ -z "${CLAUDE_TOOL_INPUT:-}" ]; then
  exit 0
fi

COMMAND=$(echo "$CLAUDE_TOOL_INPUT" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('command',''))" 2>/dev/null || echo "")

# Must be a bd close command
if ! echo "$COMMAND" | grep -qE "^bd close "; then
  exit 0
fi

# Extract issue ID (e.g. SmartCope-2w4)
ISSUE_ID=$(echo "$COMMAND" | grep -oE '[A-Za-z]+-[a-z0-9]+' | head -1)
if [ -z "$ISSUE_ID" ]; then
  exit 0
fi

# Find active tasks.md files (in openspec/changes/, excluding archive)
TASKS_FILES=$(find "$REPO_ROOT/openspec/changes" -name "tasks.md" \
  -not -path "*/archive/*" 2>/dev/null || true)

if [ -z "$TASKS_FILES" ]; then
  exit 0
fi

# Get the issue title from bd to match against tasks.md checkbox text
ISSUE_TITLE=$(bd show "$ISSUE_ID" 2>/dev/null | grep -E "^Title:" | sed 's/^Title:[[:space:]]*//' || echo "")

TICKED=0
for TASKS_FILE in $TASKS_FILES; do
  # Strategy 1: tick any checkbox that contains the issue ID
  if grep -q "\- \[ \].*$ISSUE_ID" "$TASKS_FILE" 2>/dev/null; then
    if [[ "$OSTYPE" == "msys"* ]] || [[ "$OSTYPE" == "cygwin"* ]] || command -v sed.exe &>/dev/null; then
      # Windows: use python3 for in-place edit
      python3 -c "
import re, sys
path = sys.argv[1]
issue_id = sys.argv[2]
with open(path, 'r', encoding='utf-8') as f:
    content = f.read()
pattern = r'(- \[ \])(.*)(' + re.escape(issue_id) + r')(.*)'
new_content = re.sub(pattern, lambda m: '- [x]' + m.group(2) + m.group(3) + m.group(4), content)
if new_content != content:
    with open(path, 'w', encoding='utf-8') as f:
        f.write(new_content)
    print(f'Ticked {issue_id} in {path}')
" "$TASKS_FILE" "$ISSUE_ID"
      TICKED=1
    fi
  fi
done

if [ "$TICKED" -eq 0 ] && [ -n "$ISSUE_TITLE" ]; then
  # Strategy 2: partial match on issue title keywords in checkbox text
  KEYWORD=$(echo "$ISSUE_TITLE" | awk '{print $1}' | tr '[:upper:]' '[:lower:]')
  for TASKS_FILE in $TASKS_FILES; do
    if grep -qi "\- \[ \].*$KEYWORD" "$TASKS_FILE" 2>/dev/null; then
      echo "Note: Could not auto-tick tasks.md for $ISSUE_ID — title match ambiguous. Tick manually: $TASKS_FILE"
    fi
  done
fi

exit 0
