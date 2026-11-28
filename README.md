# Mini CI/CD Platform

Self-hosted local CI/CD runner built in Python (src/ci.py) that clones a GitHub repository, runs static linting (uff), enforces fail-fast unit testing (pytest), packages versioned .tar.gz artifacts with SHA-256 checksums, generates HTML/JSON run reports, and serves a run history and artifact download dashboard via Flask.

## Architecture & Pipeline Stages
checkout -> lint (non-blocking) -> test (fail-fast gate) -> build -> package (.tar.gz + SHA-256) -> publish -> report
- **Orchestrator (src/ci.py):** Runs each execution inside an isolated workspaces/<run_id> directory and writes immutable outputs to rtifacts/<run_id> and eports/<run_id>.
- **Web Dashboard (src/ci.py serve):** Serves run history (/), per-run HTML reports (/reports/<run_id>), and artifact downloads (/download/<run_id>/<filename>).

## Technologies & Tools Used
- **Language & Web Framework:** Python 3, Flask
- **Code Quality & Testing:** Ruff (linter), Pytest (unit test runner)
- **Packaging & Registry:** Tarfile + SHA-256 checksums, Docker / egistry:2 (docker-compose.yml)

## Run in Under 3 Commands (Docker-Installed Machine)
1. `docker compose up -d && pip install -r requirements.txt`
2. `python src/ci.py run --repo https://github.com/pamelafox/simple-flask-api-container --ref main`
3. `python src/ci.py serve --port 8080`

*(Note: On Windows environments without python on PATH, substitute C:\Users\zycus\AppData\Local\Python\bin\python.exe for python.)*

## Failure-Path Testing
- https://github.com/pamelafox/simple-flask-api-container (main): Passes all stages and publishes artifacts.
- https://github.com/prabhat4002/simple-flask-api-container (lint-issues): Records uff warnings in the report without blocking tests or packaging.
- https://github.com/prabhat4002/simple-flask-api-container (roken-tests): Fails fast at pytest, skips packaging/publishing, and records the failure report.

## Limitations
- Docker is not installed on the local demo machine, so container image build and local registry push stages gracefully skip when docker is absent while .tar.gz artifacts and SHA-256 checksums are generated locally.
