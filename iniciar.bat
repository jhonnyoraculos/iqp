@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul
  if errorlevel 1 (
    where uv >nul 2>nul
    if errorlevel 1 (
      echo Python 3.11+ ou uv nao foi encontrado. Instale em https://www.python.org/downloads/
      pause
      exit /b 1
    )
    uv venv --python 3.12 .venv
    if errorlevel 1 exit /b 1
    uv pip install --python ".venv\Scripts\python.exe" -r requirements.txt
    if errorlevel 1 exit /b 1
  ) else (
    py -m venv .venv
    call .venv\Scripts\activate.bat
    python -m pip install --upgrade pip
    pip install -r requirements.txt
    if errorlevel 1 exit /b 1
  )
)
call .venv\Scripts\activate.bat
streamlit run app.py
endlocal

