@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUNBUFFERED=1
set PYTHONUTF8=1
echo png2webp - accepted PNG to 512/256/128/64 WebP
python png2webp\convert.py --src "assets\zhiyu\words\png_caiyong" --out "assets\zhiyu\words\webp_caiyong" %*
set CODE=%ERRORLEVEL%
echo.
echo exit code %CODE%
pause
exit /b %CODE%
