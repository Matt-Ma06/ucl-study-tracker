@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul

python --version >nul 2>&1
if errorlevel 1 goto :no_python

if not exist ".venv\NUL" (
  echo Creating a virtual environment...
  python -m venv .venv
  if errorlevel 1 goto :venv_fail
)

if not exist ".venv\Scripts\python.exe" goto :venv_broken

".venv\Scripts\python.exe" -c "import fastapi" >nul 2>&1
if errorlevel 1 (
  echo Installing dependencies...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto :pip_fail
)

start "" cmd /c "ping 127.0.0.1 -n 3 >nul && start http://127.0.0.1:8000"
".venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8000
echo.
echo 服务已停止。 / The server has stopped.
pause
exit /b 0

:no_python
echo 未检测到 Python。请先安装 Python 3.11 或更高版本，并在安装时勾选 "Add python.exe to PATH"。
echo Python was not found. Install Python 3.11 or newer and tick "Add python.exe to PATH".
pause
exit /b 1

:venv_fail
echo 创建虚拟环境失败。 / Failed to create the virtual environment.
pause
exit /b 1

:venv_broken
echo 找不到 .venv\Scripts\python.exe。请删除 .venv 文件夹后重新双击本脚本。
echo .venv\Scripts\python.exe was not found. Delete the .venv folder and run this script again.
pause
exit /b 1

:pip_fail
echo 安装依赖失败。 / Failed to install dependencies.
pause
exit /b 1
