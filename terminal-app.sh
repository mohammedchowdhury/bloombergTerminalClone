#!/bin/zsh
# Open the terminal as a standalone desktop window (Chrome app mode, no tabs/URL bar).
# Fallback: any default browser in a normal tab.
PORT="${PORT:-8337}"
if [[ "$(uname)" == "Darwin" ]] && open -a "Google Chrome" --version >/dev/null 2>&1; then
  open -na "Google Chrome" --args --app="http://localhost:${PORT}/"
else
  open "http://localhost:${PORT}/"
fi
