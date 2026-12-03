@echo off
cd /d "%~dp0"
echo ============================================
echo  ADS Backend
echo  Ctrl+C or close this window to stop.
echo ============================================
python start_server.py %*
pause
