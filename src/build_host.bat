@echo off
setlocal
for %%I in ("%~dp0..\..\..\..") do set "STUDIO_REPO=%%~fI"
if defined PUBLIC_STUDIO_PYTHON goto run
set "PUBLIC_STUDIO_PYTHON=%STUDIO_REPO%\.public-studio\venv\Scripts\python.exe"
if not exist "%PUBLIC_STUDIO_PYTHON%" goto missing_python
:run
set "PYTHONIOENCODING=utf-8"
"%PUBLIC_STUDIO_PYTHON%" -X utf8 "%~dp0core\sim_app.py" --engine sync --repo "%STUDIO_REPO%"
if errorlevel 1 goto failed
echo Current project host DLL build completed. No MCU firmware was modified.
pause
exit /b 0
:missing_python
echo Studio Python was not found. See the Studio guide to prepare the environment.
pause
exit /b 1
:failed
echo Current project host build failed. See the output above.
pause
exit /b 1
