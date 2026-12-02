@echo off
setlocal
cd /d "%~dp0"

set "PYTHON=.venv\Scripts\python.exe"

if not exist "%PYTHON%" (
  echo Python virtual environment was not found at %PYTHON%.
  echo Create .venv and install ui-tests\requirements.txt first.
  exit /b 1
)

"%PYTHON%" -c "import playwright, pytest" >nul 2>&1
if errorlevel 1 (
  echo Playwright test dependencies are missing.
  echo Run: %PYTHON% -m pip install -r ui-tests\requirements.txt
  exit /b 1
)

if not defined UI_HEADLESS set "UI_HEADLESS=false"
if not defined UI_SLOW_MO set "UI_SLOW_MO=500"
if not defined UI_BROWSER_CHANNEL set "UI_BROWSER_CHANNEL=chrome"

echo Starting isolated MangaLibre test stack...
docker compose -p mangalibre-ui-smoke up -d --build --wait --wait-timeout 240 db redis backend frontend nginx
if errorlevel 1 goto stack_failed

echo Running Playwright UI smoke tests...
"%PYTHON%" -m pytest -p no:cacheprovider -s ui-tests %*
set "TEST_EXIT=%ERRORLEVEL%"
goto cleanup

:stack_failed
set "TEST_EXIT=%ERRORLEVEL%"
echo Failed to start the isolated MangaLibre test stack.

:cleanup
echo Stopping isolated MangaLibre test stack...
docker compose -p mangalibre-ui-smoke down
exit /b %TEST_EXIT%
