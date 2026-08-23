@echo off
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (
    echo Erstelle venv und installiere Flask...
    python -m venv venv
    call venv\Scripts\activate.bat
    pip install -r requirements.txt
) else (
    call venv\Scripts\activate.bat
)
echo Panel Shop: http://127.0.0.1:5000
echo Admin:      http://127.0.0.1:5000/admin
python app.py
pause
