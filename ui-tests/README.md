# Playwright UI smoke tests

For a visible local run, execute `run-ui-tests.bat` from the repository root:

```powershell
.\run-ui-tests.bat
```

The script starts an isolated Compose stack, opens the locally installed Google Chrome, runs the smoke suite with a short delay, and stops the stack afterward. Extra pytest arguments are forwarded, for example:

```powershell
.\run-ui-tests.bat -k registration
```

## Manual setup and run

Install the Python dependencies and the matching Chromium build once:

```powershell
.\.venv\Scripts\python.exe -m pip install -r ui-tests\requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

Start the isolated application stack from the repository root:

```powershell
docker compose -p mangalibre-ui-smoke up -d --build --wait --wait-timeout 240 db redis backend frontend nginx
```

Run the smoke tests in a visible Chromium window with a short delay between actions:

```powershell
$env:UI_HEADLESS = "false"
$env:UI_SLOW_MO = "500"
$env:UI_BROWSER_CHANNEL = "chrome"
.\.venv\Scripts\python.exe -m pytest -s ui-tests
```

`UI_SLOW_MO` is measured in milliseconds. Use a larger value to make each action easier to follow. `UI_BROWSER_CHANNEL=chrome` uses the locally installed Google Chrome for visible runs. Omit these variables for the default headless CI behavior with Playwright's pinned Chromium.

Stop the isolated stack when finished:

```powershell
docker compose -p mangalibre-ui-smoke down
```
