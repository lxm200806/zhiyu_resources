@echo off
setlocal
cd /d "%~dp0"
rem exp100 library: generate images + review site
set "BASH=%ProgramFiles%\Git\bin\bash.exe"
if not exist "%BASH%" set "BASH=%LOCALAPPDATA%\Programs\Git\bin\bash.exe"
if not exist "%BASH%" (
  where bash >nul 2>nul
  if errorlevel 1 (
    echo Git Bash not found in PATH. Run the .sh script from Git Bash.
    pause
    exit /b 1
  )
  set "BASH=bash"
)
"%BASH%" "%~dp0zhiyu_auto_images.sh" %*
set CODE=%ERRORLEVEL%
echo.
echo exit code %CODE%
pause
exit /b %CODE%
