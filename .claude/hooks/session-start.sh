#!/bin/bash
set -euo pipefail

# Only run in Claude Code on the web (remote) sessions
if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ]; then
  exit 0
fi

cd "$CLAUDE_PROJECT_DIR"

# Install Python dependencies for all services.
# The root requirements.txt covers producer/ and consumer/;
# data-service/ additionally needs pyproj.
# --user avoids clashing with Debian-managed system packages (e.g. wheel)
python3 -m pip install --user \
  -r requirements.txt \
  -r data-service/requirements.txt

echo "Session start hook completed: Python dependencies installed."
