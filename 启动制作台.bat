@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul || (
  echo 没有找到 Python。请先安装 Python 3.10 或更新版本，安装时勾选 "Add python.exe to PATH"。
  pause
  exit /b 1
)
python -c "import PIL" 2>nul || python -m pip install -r requirements.txt
powershell -NoProfile -Command "Start-Process -FilePath 'python' -ArgumentList '-B','-m','studio' -WorkingDirectory '%~dp0' -WindowStyle Hidden"
timeout /t 2 >nul
start "" "http://localhost:8765/"
