@echo off
setlocal
cd /d "%~dp0"
echo Starting Crypto Scalping AI dashboard on http://127.0.0.1:5173
echo Backend API expected at http://127.0.0.1:8000
python -m http.server 5173 --bind 127.0.0.1 --directory frontend
