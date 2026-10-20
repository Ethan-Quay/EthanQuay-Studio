@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" replay.py %*
if errorlevel 1 goto failed
echo Completed. Read results\demo_controlled\pdc_output.csv and distance_plot.svg.
pause
exit /b 0
:failed
echo Replay failed. Read the error above. Rebuild host DLLs if source changed.
pause
exit /b 1
