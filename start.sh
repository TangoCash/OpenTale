#!/bin/bash
#
# Start script for OpenTale (Linux/macOS)
# ========================================
# Creates .venv if needed, installs dependencies when requirements.txt
# changed, starts the web app and opens it in the browser.
# Extra arguments are passed on, e.g.:  ./start.sh --port 8080
#

set -e

# Run from the folder this script is in (also when started from elsewhere).
cd "$(dirname "$0")"

VENV_DIR=".venv"
REQ_STAMP="$VENV_DIR/requirements.installed"

if [ ! -x "$VENV_DIR/bin/python" ]; then
    if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        echo "Python 3.10 or newer was not found (python3). Please install it first."
        exit 1
    fi
    echo "Creating virtual environment..."
    python3 -m venv "$VENV_DIR"
fi

# Install dependencies only when requirements.txt changed.
if ! cmp -s requirements.txt "$REQ_STAMP"; then
    echo "Installing dependencies..."
    "$VENV_DIR/bin/python" -m pip install --upgrade pip -q
    "$VENV_DIR/bin/python" -m pip install -r requirements.txt
    cp requirements.txt "$REQ_STAMP"
fi

echo "Starting OpenTale..."
exec "$VENV_DIR/bin/python" web_app.py --open "$@"
