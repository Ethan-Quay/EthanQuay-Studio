@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" tests\run_tests.py
if errorlevel 1 goto failed
".venv\Scripts\python.exe" scripts\generate_report.py
if errorlevel 1 goto failed
echo Completed. Open results\report.html. Evidence: results\validation.json.
pause
exit /b 0
:failed
echo Validation failed. Read the error above. Rebuild host DLLs if source changed.
pause
exit /b 1
