@echo off
rem Builds dist\PhoneSteeringWheel\ (the app) and, if Inno Setup 6 is installed, dist\PhoneSteeringWheelSetup.exe.
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller -r requirements.txt || goto :fail
python packaging\build.py || goto :fail
echo.
echo Done. See the dist folder.
pause
exit /b 0
:fail
echo.
echo Build failed. See the messages above.
pause
exit /b 1
