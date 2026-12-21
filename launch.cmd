@echo off
setlocal
cd /d "%~dp0"
if defined TZ_PYTHON (
    set "PY_EXE=%TZ_PYTHON%"
) else if exist "%~dp0.venv\Scripts\python.exe" (
    set "PY_EXE=%~dp0.venv\Scripts\python.exe"
) else (
    set "PY_EXE=python"
)
"%PY_EXE%" -X utf8 "%~dp0bootstrap.py" %*
