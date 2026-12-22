@echo off
setlocal
cd /d "%~dp0"
rem exp100 library: flat export accepted PNG images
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
"%BASH%" "%~dp0zhiyu_images_export_caiyong.sh" %*
set CODE=%ERRORLEVEL%
echo.
echo exit code %CODE%
pause
exit /b %CODE%
