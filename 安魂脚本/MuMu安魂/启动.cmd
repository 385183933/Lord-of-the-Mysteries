@echo off
setlocal
pushd "%~dp0"
set "ANHUN_ENV=%LOCALAPPDATA%\MuMuAnhun\venv"
set "PYTHONDONTWRITEBYTECODE=1"
if not exist "%ANHUN_ENV%\Scripts\python.exe" (
    py -3.11 -m venv "%ANHUN_ENV%"
    if errorlevel 1 goto failed
)
"%ANHUN_ENV%\Scripts\python.exe" -c "import cv2, rapidocr_onnxruntime, tkinter" >nul 2>&1
if errorlevel 1 (
    "%ANHUN_ENV%\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
start "" "%ANHUN_ENV%\Scripts\pythonw.exe" "%~dp0app.py"
popd
exit /b 0

:failed
echo Setup failed. Install Python 3.11 for Windows and check the output above.
pause
popd
exit /b 1
