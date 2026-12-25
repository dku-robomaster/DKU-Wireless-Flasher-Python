@echo off
setlocal
cd /d "%~dp0"
if not defined DKU_BRIDGE_PYTHON if exist "E:\anaconda\envs\game\python.exe" set "DKU_BRIDGE_PYTHON=E:\anaconda\envs\game\python.exe"
python "%~dp0flasher.py" %*
if errorlevel 1 pause
endlocal
