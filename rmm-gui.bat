@echo off
setlocal
set "RMM_PYTHON=%~dp0.venv\Scripts\python.exe"
set "RMM_WINDOW=%~dp0.venv\Scripts\pythonw.exe"
set "RMM_FOUND="
for /f "delims=" %%P in ('%SystemRoot%\System32\where.exe $PATH:python 2^>nul') do if not defined RMM_FOUND set "RMM_FOUND=%%P"
if not exist "%RMM_WINDOW%" goto not_ready
rem pythonw.exe shows no error, so check the environment first.
"%RMM_PYTHON%" -I -c "" >nul 2>&1
if not "%ERRORLEVEL%"=="0" goto broken

if "%~1"=="" goto no_file
start "" "%RMM_WINDOW%" -I -X utf8 -m retro_music_master.gui "%~f1"
goto started

:no_file
start "" "%RMM_WINDOW%" -I -X utf8 -m retro_music_master.gui

:started
if defined RMM_FOUND exit /b 0
call :show_python
pause
exit /b 0

:not_ready
call :show_python
echo Run setup.bat first.
pause
exit /b 4

:broken
call :show_python
echo The Python used to create .venv was not found. Run setup.bat again.
pause
exit /b 4

:show_python
if defined RMM_FOUND echo Python on PATH: "%RMM_FOUND%"
if not defined RMM_FOUND echo WARNING: Python was not found on PATH.
exit /b 0
