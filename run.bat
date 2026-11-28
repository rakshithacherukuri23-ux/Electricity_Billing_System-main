@echo off
setlocal enabledelayedexpansion
title Voltaic Power - Electricity Billing System
cd /d "%~dp0"

:: Detect Python or Py launcher
where python >nul 2>&1
if %errorlevel% equ 0 (
    set "PY_CMD=python"
) else (
    where py >nul 2>&1
    if %errorlevel% equ 0 (
        set "PY_CMD=py"
    ) else (
        echo.
        echo [ERROR] Python is not found in your system PATH.
        echo Please make sure Python 3 is installed.
        echo.
        pause
        exit /b 1
    )
)

:menu
cls
echo ========================================================================
echo   ELECTRICITY BILL CALCULATION SYSTEM
echo   Specification: Read unit consumption tiers from a file or user input,
echo                  apply commercial vs. domestic rates, and generate invoices.
echo ========================================================================
echo.
echo Select Mode to Run:
echo   [1] Start Fullstack Web Platform (Backend API + Browser)
echo   [2] Launch Desktop GUI Window (Tkinter Application)
echo   [3] Open Standalone Web App Directly (Offline index.html)
echo   [4] Run Live Calculation Demo (Console Verification)
echo   [5] Interactive Console Menu (Full Feature CLI)
echo   [6] Run Automated Unit Tests (6/6 Passing)
echo   [7] Exit
echo.
set /p choice="Enter option (1-7): "

if "!choice!"=="1" goto opt_web
if "!choice!"=="2" goto opt_gui
if "!choice!"=="3" goto opt_html
if "!choice!"=="4" goto opt_demo
if "!choice!"=="5" goto opt_cli
if "!choice!"=="6" goto opt_test
if "!choice!"=="7" goto opt_exit

echo.
echo Invalid option selected. Please choose between 1 and 7.
timeout /t 2 >nul
goto menu

:opt_web
cls
echo ==========================================================
echo   STARTING VOLTAIC FULLSTACK WEB SERVER (BACKEND + FRONTEND)
echo ==========================================================
echo Address: http://127.0.0.1:5000
echo Address: http://localhost:5000
echo.
echo >> Opening browser automatically...
echo >> Keep this terminal open while using the web application.
echo >> Press Ctrl+C to stop the server when finished.
echo ==========================================================
echo.
%PY_CMD% billing_system.py --web
pause
goto menu

:opt_gui
cls
echo Starting Desktop GUI Application...
%PY_CMD% billing_system.py --gui
goto menu

:opt_html
cls
echo Opening Standalone Web Application in your default browser...
start "" "%~dp0index.html"
goto menu

:opt_demo
cls
%PY_CMD% run_demo.py
echo.
pause
goto menu

:opt_cli
cls
%PY_CMD% billing_system.py --cli
echo.
pause
goto menu

:opt_test
cls
%PY_CMD% test_billing.py
echo.
pause
goto menu

:opt_exit
exit /b 0
