@echo off
setlocal
set "RMM_PYTHON=%~dp0.venv\Scripts\python.exe"
rem Messages go to stderr, because stdout must contain only JSON.
set "RMM_FOUND="
for /f "delims=" %%P in ('%SystemRoot%\System32\where.exe $PATH:python 2^>nul') do if not defined RMM_FOUND set "RMM_FOUND=%%P"
if not exist "%RMM_PYTHON%" goto not_ready
if not defined RMM_FOUND echo WARNING: Python was not found on PATH. 1>&2

"%RMM_PYTHON%" -I -X utf8 -m retro_music_master %*
set "RMM_CODE=%ERRORLEVEL%"
rem 103: the Python used to create .venv was removed or updated
if "%RMM_CODE%"=="103" goto broken
exit /b %RMM_CODE%

:not_ready
call :show_python
echo Run setup.bat first. 1>&2
echo {"ok": false, "errors": [{"code": "library_missing", "message": "\u5c02\u7528\u74b0\u5883\u304c\u3042\u308a\u307e\u305b\u3093\u3002setup.bat \u3092\u5b9f\u884c\u3057\u3066\u304f\u3060\u3055\u3044\u3002"}]}
exit /b 4

:broken
call :show_python
echo The Python used to create .venv was not found. Run setup.bat again. 1>&2
echo {"ok": false, "errors": [{"code": "library_missing", "message": "\u5c02\u7528\u74b0\u5883\u306e\u4f5c\u6210\u306b\u4f7f\u3063\u305f Python \u304c\u898b\u3064\u304b\u308a\u307e\u305b\u3093\u3002setup.bat \u3092\u5b9f\u884c\u3057\u76f4\u3057\u3066\u304f\u3060\u3055\u3044\u3002"}]}
exit /b 4

:show_python
if defined RMM_FOUND echo Python on PATH: "%RMM_FOUND%" 1>&2
if not defined RMM_FOUND echo WARNING: Python was not found on PATH. 1>&2
exit /b 0
