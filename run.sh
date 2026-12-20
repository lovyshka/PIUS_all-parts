#!/bin/bash
set -eu
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
  for py in python3.12 python3.11 python3; do
    if command -v "$py" >/dev/null && "$py" -c 'import sys; assert sys.version_info[:2] in ((3,11),(3,12))' 2>/dev/null; then
      "$py" -m venv .venv
      break
    fi
  done
fi
if [[ ! -x .venv/bin/python ]]; then
  echo "Установите Python 3.12 и повторите запуск."
  exit 1
fi
source .venv/bin/activate
if ! cmp -s requirements.txt .venv/installed.txt; then
  python -m pip install -r requirements.txt
  cp requirements.txt .venv/installed.txt
fi
python scripts/init_db.py
exec python -m streamlit run app/main.py
