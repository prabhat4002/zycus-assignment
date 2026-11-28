# Mini CI/CD Platform

Self-hosted local CI/CD runner built in Python (`src/ci.py`) that clones a GitHub repository, runs static linting (`ruff`), enforces fail-fast unit testing (`pytest`), packages versioned `.tar.gz` artifacts with SHA-256 checksums, generates HTML/JSON run reports, and serves a run history and artifact download dashboard via Flask.

## Architecture & Pipeline Stages
`checkout -> lint (non-blocking) -> test (fail-fast gate) -> build -> package (.tar.gz + SHA-256) -> publish -> report`

- **Orchestrator (`src/ci.py`):** Runs each execution inside an isolated `workspaces/<run_id>` directory and writes immutable outputs to `artifacts/<run_id>` and `reports/<run_id>`.
- **Web Dashboard (`src/ci.py serve`):** Serves run history (`/`), per-run HTML reports (`/reports/<run_id>`), and artifact downloads (`/download/<run_id>/<filename>`).

## Technologies & Tools Used
- **Language & Web Framework:** Python 3, Flask
- **Code Quality & Testing:** Ruff (linter), Pytest (unit test runner)
- **Packaging & Registry:** Tarfile + SHA-256 checksums, Docker / `registry:2` (`docker-compose.yml`)

## How This Can Be Tested on a New Machine
1. Clone this repository and open a terminal inside it:
   ```text
   git clone [https://github.com/prabhat4002/zycus-assignment.git](https://github.com/prabhat4002/zycus-assignment.git)
   cd zycus-assignment
   ```
2. Install Python dependencies (and start the local Docker registry if Docker is installed):
   ```text
   pip install -r requirements.txt
   ```
   *(Optional when Docker is available: `docker compose up -d`.)*
3. Run `src/ci.py` against a target repository and branch:
   ```text
   python src/ci.py run --repo [https://github.com/prabhat4002/simple-flask-api-container](https://github.com/prabhat4002/simple-flask-api-container) --ref main
   ```
4. Launch the dashboard and open `http://localhost:8080` in a browser:
   ```text
   python src/ci.py serve --port 8080
   ```

*(Note: On Windows environments without `python` on `PATH`, substitute `C:\Users\zycus\AppData\Local\Python\bin\python.exe` for `python`.)*

## How We Tested
Ran `src/ci.py` across each branch on `https://github.com/prabhat4002/simple-flask-api-container` and inspected the generated reports on the dashboard:
- **Passing run (`main`):**
  `python src/ci.py run --repo https://github.com/prabhat4002/simple-flask-api-container --ref main`
  Passes all stages and publishes artifacts.
- **Non-blocking lint check (`lint-issues`):**
  `python src/ci.py run --repo https://github.com/prabhat4002/simple-flask-api-container --ref lint-issues`
  Records `ruff` warnings in the report without blocking tests or packaging.
- **Fail-fast test gate (`broken-tests`):**
  `python src/ci.py run --repo https://github.com/prabhat4002/simple-flask-api-container --ref broken-tests`
  Fails fast at `pytest`, skips packaging/publishing, and records the failure report.

## Limitations
- Docker is not installed on the local demo machine, so container image build and local registry push stages gracefully skip when `docker` is absent while `.tar.gz` artifacts and SHA-256 checksums are generated locally.
