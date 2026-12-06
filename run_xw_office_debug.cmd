@echo off
setlocal

rem Diagnose-Start mit sichtbarer Konsole. Fuer den taeglichen Betrieb bitte
rem die generierte Verknuepfung "XeisWorks Office" aus dem Startmenue nutzen
rem (siehe scripts\setup_windows_shortcuts.ps1). Dieser Start ist fuer
rem Entwickler, Codex und Claude Code gedacht, wenn Live-Ausgabe im Terminal
rem gebraucht wird.

set "ROOT=%~dp0"
set "VENV_PY=%ROOT%.venv\Scripts\python.exe"
set "ENTRYPOINT=%ROOT%scripts\xw_office_gui.pyw"
set "PY_EXE="
set "PY_ARGS="
set "XW_OFFICE_START_MODE=debug"

if exist "%VENV_PY%" (
    set "PY_EXE=%VENV_PY%"
) else (
    call :try_candidate "python" ""
    if "%PY_EXE%"=="" call :try_candidate "py" "-3.14"
    if "%PY_EXE%"=="" call :try_candidate "py" "-3.13"
    if "%PY_EXE%"=="" call :try_candidate "py" "-3.12"
    if "%PY_EXE%"=="" call :try_candidate "py" "-3.11"
    if "%PY_EXE%"=="" call :try_candidate "py" ""
)

if "%PY_EXE%"=="" (
    echo [XW-Office] Kein Python-Interpreter gefunden.
    echo.
    echo Erwarte entweder:
    echo   1^) "%VENV_PY%" oder
    echo   2^) Einen lauffaehigen Python-Interpreter im PATH.
    echo.
    echo Tipp: py -0p zeigt verfuegbare Installationen.
    pause
    exit /b 1
)

pushd "%ROOT%"

rem Support src-layout start without requiring editable install.
set "PYTHONPATH=%ROOT%src;%PYTHONPATH%"
set "DOPPLER_EXE=doppler"
where doppler >nul 2>&1
if errorlevel 1 (
    set "DOPPLER_EXE="
    for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\Doppler.doppler_*") do (
        if exist "%%~fD\doppler.exe" set "DOPPLER_EXE=%%~fD\doppler.exe"
    )
)
if "%DOPPLER_EXE%"=="" (
    echo [XW-Office] Doppler CLI fehlt. Bitte installieren.
    popd
    exit /b 1
)
call "%DOPPLER_EXE%" run --no-fallback --project xw-office-desktop --config prd -- "%PY_EXE%" %PY_ARGS% "%ENTRYPOINT%" --managed
set "EXIT_CODE=%ERRORLEVEL%"

if "%EXIT_CODE%"=="20" (
    popd
    exit /b 2
)

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [XW-Office] Anwendung unerwartet beendet ^(Exit-Code %EXIT_CODE%^).
    echo Dateilog: %ROOT%logs\xw_office.log
    echo Crash-Log: %ROOT%logs\xw_office_crash.log
    echo Falls direkt beim Start ein Importfehler gemeldet wurde:
    echo   python -m venv .venv
    echo   .venv\Scripts\python -m pip install -e ".[dev]"
    pause
)

popd
exit /b %EXIT_CODE%

:try_candidate
set "CAND_EXE=%~1"
set "CAND_ARGS=%~2"

if "%CAND_ARGS%"=="" (
    call "%CAND_EXE%" -c "import sys" >nul 2>&1
) else (
    call "%CAND_EXE%" %CAND_ARGS% -c "import sys" >nul 2>&1
)

if errorlevel 1 goto :eof

set "PY_EXE=%CAND_EXE%"
set "PY_ARGS=%CAND_ARGS%"
goto :eof
