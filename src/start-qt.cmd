@echo off
setlocal
set ROOT=%~dp0
if "%PYTHON%"=="" set PYTHON=python
set PYTHONPATH=%ROOT%;%PYTHONPATH%
"%PYTHON%" -B "%ROOT%core\studio_exe.py" %*
exit /b %errorlevel%
