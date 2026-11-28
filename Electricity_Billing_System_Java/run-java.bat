@echo off
setlocal
cd /d "%~dp0"

where mvn >nul 2>&1
if errorlevel 1 (
    echo Maven was not found. Install Maven 3.8+ and add it to PATH.
    pause
    exit /b 1
)

:menu
echo.
echo ELECTRICITY BILLING SYSTEM - JAVA
echo 1. Start web dashboard
echo 2. Launch desktop GUI
echo 3. Run CLI
echo 4. Run demo
echo 5. Run tests
echo 6. Exit
set /p choice="Select an option: "

if "%choice%"=="1" mvn exec:java -Dexec.args=--web
if "%choice%"=="2" mvn exec:java -Dexec.args=--gui
if "%choice%"=="3" mvn exec:java -Dexec.args=--cli
if "%choice%"=="4" mvn exec:java -Dexec.args=--demo
if "%choice%"=="5" mvn test
if "%choice%"=="6" exit /b 0
goto menu
