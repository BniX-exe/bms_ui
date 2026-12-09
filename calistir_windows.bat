@echo off
REM BMS arayuzu - Windows baslatici. Ilk calistirmada sanal ortam kurar.
cd /d "%~dp0"
if not exist .venv (
    echo Sanal ortam kuruluyor...
    py -3 -m venv .venv || python -m venv .venv
    .venv\Scripts\python -m pip install --upgrade pip
    .venv\Scripts\python -m pip install -r requirements.txt
)
.venv\Scripts\python -m bms_ui %*
