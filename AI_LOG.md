# AI Usage Log

## Key Prompts Used
1. "Build a self-hosted Python CI/CD orchestrator (src/ci.py) with isolated run workspaces, per-stage timings, uff lint reporting, and pytest fail-fast gating."
2. "Add versioned .tar.gz artifact packaging with SHA-256 checksums and HTML/JSON run reports."
3. "Create a Flask dashboard (serve) to list run history, render HTML reports, and serve artifact downloads."
4. "Handle missing Docker daemons and Windows Store Python alias conflicts cleanly during local execution."

## Where AI Was Wrong / Overcomplicated & How I Fixed It
1. **Assumed Docker and python alias worked out of the box:** Initial commands assumed Docker was installed and python resolved to the Python interpreter rather than the Windows Microsoft Store stub. Fixed by explicitly targeting C:\Users\zycus\AppData\Local\Python\bin\python.exe and skipping container build/push stages cleanly when docker is absent.
2. **Blocking pipeline execution on lint errors:** Failing immediately on uff exit codes prevented pytest execution and masked test failure behavior on the lint-issues branch. Changed lint to non-blocking (WARN recorded in the report) while keeping 	est (pytest) as a strict fail-fast gate before packaging or publishing.
3. **Embedding credentials or using cached Git accounts:** Initial git push attempts hit a cached local GitHub account or rejected account passwords. Fixed by pushing via a temporary Personal Access Token URL and immediately resetting origin back to a clean credential-free HTTPS URL.
