#!/bin/sh
set -e
cd "$(dirname "$0")"
if [ ! -f .venv/ready ]; then
  echo "First start: installing. This takes a few minutes."
  python3 -m venv .venv
  .venv/bin/python -m pip install -q -r requirements.txt
  .venv/bin/python -m playwright install chromium
  touch .venv/ready
fi
.venv/bin/python -m ronthon signin
exec .venv/bin/python -m ronthon "$@"
