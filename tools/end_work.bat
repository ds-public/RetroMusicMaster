@echo off
rem Called from the hooks of AI apps. See end_work.py.
setlocal
set "RMM_PYTHON=%~dp0..\.venv\Scripts\python.exe"
rem Nothing can be locked before setup.bat has been run.
if not exist "%RMM_PYTHON%" exit /b 0
"%RMM_PYTHON%" -I -X utf8 "%~dp0end_work.py" %*
if not errorlevel 1 exit /b 0
rem Never return 2, because AI apps treat it as a request to continue.
exit /b 1
