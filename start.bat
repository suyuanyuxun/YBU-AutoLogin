@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title YBU AutoLogin (source mode)

rem Native desktop entry. Add --demo to preview with fictional in-memory data only.
rem Optional: set YBU_PYTHON to a specific python.exe (or create .venv for source runs).
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -X utf8 ybu_app.py %*
  goto :done
)
if defined YBU_PYTHON goto :try_custom
where py >nul 2>nul
if errorlevel 1 goto :try_python
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 goto :try_python
py -3 -X utf8 ybu_app.py %*
goto :done

:try_python
where python >nul 2>nul
if errorlevel 1 goto :missing
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 goto :missing
python -X utf8 ybu_app.py %*
goto :done

:try_custom
if not exist "%YBU_PYTHON%" goto :missing
"%YBU_PYTHON%" -X utf8 ybu_app.py %*
goto :done

:missing
echo.
echo  [YBU AutoLogin] Python 3.10 or newer was not found.
echo  Install it from https://www.python.org/downloads/windows/
echo  and enable "Add python.exe to PATH" during setup.
echo  Or download YBU-AutoLogin-Lite-win64.zip from Releases: no Python needed.
echo.
pause
exit /b 1

:done
endlocal
