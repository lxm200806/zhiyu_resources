@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUNBUFFERED=1
set PYTHONUTF8=1
if "%~1"=="" goto :help
if /i "%~1"=="--help" goto :help
if /i "%~1"=="-h" goto :help
if /i "%~1"=="help" goto :help
echo exp100 - zhiyu global vocabulary library
python -m image_gen.exp100 %*
if errorlevel 1 (
  echo FAILED
  pause
  exit /b 1
)
echo DONE
pause
exit /b 0

:help
echo exp100 - zhiyu global vocabulary library
echo.
echo Requirements:
echo   - ComfyUI running at http://127.0.0.1:8188
echo   - DeepSeek API key (see image_gen\exp100\README.md)
echo.
echo Two long-running commands:
echo   exp100.bat library prompts --style mixed
echo   exp100.bat library images --style mixed --serve --port 8766
echo.
echo Review-only web:
echo   exp100.bat library serve --style mixed --port 8766
echo.
echo Progress and export:
echo   exp100.bat library status --style mixed
echo   exp100.bat library progress --style mixed
echo   exp100.bat library export --style mixed
echo   exp100.bat library export-flat --style mixed
echo   exp100.bat library export-flat --style mixed --accepted-only
echo.
echo One-click scripts:
echo   zhiyu_auto_prompts.bat
echo   zhiyu_auto_images.bat
echo   zhiyu_jiaodui_web.bat
echo   zhiyu_auto_export.bat
echo   zhiyu_images_export.bat
echo   zhiyu_images_export_caiyong.bat
echo.
echo Full options:
python -m image_gen.exp100 --help
echo.
echo Detailed documentation: image_gen\exp100\README.md
pause
exit /b 0
