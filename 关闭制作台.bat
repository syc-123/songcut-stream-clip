@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -B -m studio.close
timeout /t 3 >nul
