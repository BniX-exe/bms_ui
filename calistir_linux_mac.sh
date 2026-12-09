#!/usr/bin/env bash
# BMS arayüzü - Linux/macOS başlatıcı. İlk çalıştırmada sanal ortam kurar.
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "Sanal ortam kuruluyor..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
fi
exec .venv/bin/python -m bms_ui "$@"
