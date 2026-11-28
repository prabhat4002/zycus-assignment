# AI Usage Log

## Key Prompts Used
1. "Build a self-hosted Python CI/CD orchestrator with per-stage timings, ruff lint, pytest fail-fast gating, and HTML/JSON reporting."
2. "Add SHA-256 artifact packaging, run history, and a Flask download/report viewer."
3. "Handle missing Docker and Windows Python alias issues cleanly."

## Where AI Was Wrong / Overcomplicated & How I Fixed It
1. **Assumed Docker and python alias worked directly:** Initial commands assumed Docker was installed and python resolved to the real interpreter instead of the WindowsApps store alias. Fixed by using C:\Users\zycus\AppData\Local\Python\bin\python.exe and skipping Docker stages cleanly when docker is missing.
2. **Blocking on lint before testing:** Blocking on uff exit code hid pytest failure behavior; keeping uff non-blocking in the report while making pytest fail-fast before packaging/publishing made both failure branches easy to inspect.
