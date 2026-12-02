@echo off
cd /d "%~dp0"
python -m pip install -r backend\requirements.txt
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8765
pause
