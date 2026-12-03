#!/bin/sh
set -eu
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
if [ ! -e .env ]; then
    (umask 077 && cp .env.example .env)
fi
printf '%s\n' 'Offline demo: .venv/bin/python main.py --demo'
printf '%s\n' 'Live research: fill .env and run .venv/bin/python main.py'
