@echo off
setlocal
where py.exe >nul 2>&1
if errorlevel 1 goto plain
py -3 -I -B "%~dp0source\agy_doctor.py"
goto done
:plain
python -I -B "%~dp0source\agy_doctor.py"
:done
set "code=%errorlevel%"
echo.
pause
exit /b %code%
