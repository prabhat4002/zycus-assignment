import argparse
import hashlib
import html
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from flask import Flask, Response, abort, send_file

ROOT = Path(__file__).resolve().parent.parent
WORKSPACES = ROOT / "workspaces"
ARTIFACTS = ROOT / "artifacts"
REPORTS = ROOT / "reports"
HISTORY_FILE = REPORTS / "history.json"
REGISTRY = os.getenv("LOCAL_REGISTRY", "localhost:5000")
VERSION = os.getenv("APP_VERSION", "0.1.0")


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def run_cmd(cmd, cwd=None):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except FileNotFoundError as exc:
        return 127, "", str(exc)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def get_tool_versions():
    tools = {"python": platform.python_version()}
    for name, cmd in [
        ("docker", ["docker", "--version"]),
        ("ruff", [sys.executable, "-m", "ruff", "--version"]),
        ("pytest", [sys.executable, "-m", "pytest", "--version"]),
    ]:
        rc, out, err = run_cmd(cmd)
        tools[name] = out if rc == 0 else f"not installed ({err or 'exit ' + str(rc)})"
    return tools


def record_stage(stages, name, fn):
    start_dt = now_iso()
    t0 = time.perf_counter()
    status, details = fn()
    dur = round(time.perf_counter() - t0, 3)
    stages.append({
        "stage": name,
        "status": status,
        "start_time": start_dt,
        "end_time": now_iso(),
        "duration_sec": dur,
        "details": details,
    })
    return status, details


def execute_pipeline(repo_url: str, ref: str):
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    ws_dir = WORKSPACES / run_id
    repo_dir = ws_dir / "repo"
    art_dir = ARTIFACTS / run_id
    rep_dir = REPORTS / run_id
    for d in (ws_dir, art_dir, rep_dir):
        d.mkdir(parents=True, exist_ok=True)

    stages = []
    meta = {
        "run_id": run_id,
        "trigger_time": now_iso(),
        "repo": repo_url,
        "branch": ref,
        "commit_sha": "unknown",
        "author": "unknown",
        "commit_message": "",
        "status": "FAILED",
    }
    lint_report = {"linter": "ruff", "policy": "non-blocking (recorded)", "errors": 0, "warnings": 0, "top_issues": []}
    test_report = {"runner": "pytest", "run": 0, "passed": 0, "failed": 0, "skipped": 0, "summary": ""}
    artifacts_info = {"image": None, "digest": None, "image_size": None, "files": []}

    def stage_checkout():
        rc, _, err = run_cmd(["git", "clone", "--branch", ref, "--single-branch", repo_url, str(repo_dir)])
        if rc != 0:
            rc2, _, _ = run_cmd(["git", "clone", repo_url, str(repo_dir)])
            if rc2 != 0:
                return "FAILED", f"Clone failed: {err}"
            rc3, _, err3 = run_cmd(["git", "checkout", ref], cwd=repo_dir)
            if rc3 != 0:
                return "FAILED", f"Checkout failed: {err3}"
        _, sha, _ = run_cmd(["git", "rev-parse", "HEAD"], cwd=repo_dir)
        _, author, _ = run_cmd(["git", "log", "-1", "--format=%an <%ae>"], cwd=repo_dir)
        _, msg, _ = run_cmd(["git", "log", "-1", "--format=%s"], cwd=repo_dir)
        meta["commit_sha"] = sha
        meta["author"] = author
        meta["commit_message"] = msg
        return "PASSED", f"Checked out {sha[:12]}"

    st, _ = record_stage(stages, "checkout", stage_checkout)
    if st == "FAILED":
        return finalize_report(meta, stages, lint_report, test_report, artifacts_info, rep_dir)

    def stage_lint():
        rc, out, err = run_cmd([sys.executable, "-m", "ruff", "check", "."], cwd=repo_dir)
        lines = [l for l in (out + "\n" + err).splitlines() if l.strip() and not l.startswith("Found ")]
        lint_report["errors"] = len(lines) if rc != 0 else 0
        lint_report["top_issues"] = lines[:10]
        return ("PASSED" if rc == 0 else "WARN"), f"{lint_report['errors']} lint issue(s)"

    record_stage(stages, "lint", stage_lint)

    def stage_test():
        req = repo_dir / "src" / "requirements.txt"
        if not req.exists():
            req = repo_dir / "requirements.txt"
        if req.exists():
            run_cmd([sys.executable, "-m", "pip", "install", "-q", "-r", str(req)], cwd=repo_dir)
        rc, out, err = run_cmd([sys.executable, "-m", "pytest", "-q"], cwd=repo_dir)
        combined = (out + "\n" + err).strip()
        test_report["summary"] = "\n".join(combined.splitlines()[-10:])
        for key in ("passed", "failed", "skipped"):
            m = re.search(rf"(\d+)\s+{key}", combined)
            if m:
                test_report[key] = int(m.group(1))
        test_report["run"] = test_report["passed"] + test_report["failed"] + test_report["skipped"]
        return ("PASSED" if rc == 0 else "FAILED"), test_report["summary"] or f"exit {rc}"

    st, _ = record_stage(stages, "test", stage_test)
    if st == "FAILED":
        for skipped in ("build", "package", "publish"):
            stages.append({
                "stage": skipped,
                "status": "SKIPPED",
                "start_time": now_iso(),
                "end_time": now_iso(),
                "duration_sec": 0.0,
                "details": "Skipped due to test failure",
            })
        return finalize_report(meta, stages, lint_report, test_report, artifacts_info, rep_dir)

    short_sha = meta["commit_sha"][:12]
    repo_slug = repo_url.rstrip("/").split("/")[-1].replace(".git", "").lower()
    tag_sha = f"{REGISTRY}/{repo_slug}:{short_sha}"
    tag_ver = f"{REGISTRY}/{repo_slug}:{VERSION}-{short_sha}"
    docker_available = shutil.which("docker") is not None

    def stage_build():
        if not docker_available:
            return "SKIPPED", "Docker not installed on this host; skipping container image build"
        dockerfile = repo_dir / "src" / "Dockerfile"
        context = repo_dir / "src"
        if not dockerfile.exists():
            dockerfile = repo_dir / "Dockerfile"
            context = repo_dir
        if not dockerfile.exists():
            return "FAILED", "No Dockerfile found"
        rc, _, err = run_cmd(["docker", "build", "-f", str(dockerfile), "-t", tag_sha, "-t", tag_ver, str(context)])
        return ("PASSED" if rc == 0 else "FAILED"), err if rc != 0 else f"Built {tag_sha}"

    st, _ = record_stage(stages, "build", stage_build)
    if st == "FAILED":
        return finalize_report(meta, stages, lint_report, test_report, artifacts_info, rep_dir)

    tar_name = f"{repo_slug}-{VERSION}-{short_sha}.tar.gz"
    tar_path = art_dir / tar_name

    def stage_package():
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(repo_dir, arcname=repo_slug, filter=lambda ti: None if ".git" in ti.name else ti)
        checksum = sha256_file(tar_path)
        (art_dir / f"{tar_name}.sha256").write_text(f"{checksum}  {tar_name}\n")
        artifacts_info["files"].append({
            "name": tar_name,
            "version": f"{VERSION}-{short_sha}",
            "size_bytes": tar_path.stat().st_size,
            "sha256": checksum,
            "run_id": run_id,
            "download_url": f"/download/{run_id}/{tar_name}",
        })
        return "PASSED", f"Packaged {tar_name} ({tar_path.stat().st_size} bytes)"

    record_stage(stages, "package", stage_package)

    def stage_publish():
        if not docker_available:
            return "SKIPPED", "Docker not installed; tarball artifact published locally"
        for t in (tag_sha, tag_ver):
            rc, _, err = run_cmd(["docker", "push", t])
            if rc != 0:
                return "FAILED", f"Registry push failed for {t}: {err}"
        _, digest, _ = run_cmd(["docker", "inspect", "--format={{index .RepoDigests 0}}", tag_sha])
        _, size, _ = run_cmd(["docker", "inspect", "--format={{.Size}}", tag_sha])
        artifacts_info["image"] = f"{tag_sha}, {tag_ver}"
        artifacts_info["digest"] = digest or "N/A"
        artifacts_info["image_size"] = f"{round(int(size)/1_048_576, 2)} MB" if size.isdigit() else size
        return "PASSED", f"Pushed {tag_sha} and {tag_ver}"

    st, _ = record_stage(stages, "publish", stage_publish)
    if st != "FAILED":
        meta["status"] = "PASSED"

    return finalize_report(meta, stages, lint_report, test_report, artifacts_info, rep_dir)


def finalize_report(meta, stages, lint_report, test_report, artifacts_info, rep_dir: Path):
    t0 = time.perf_counter()
    total_dur = round(sum(s["duration_sec"] for s in stages), 3)
    report = {
        "metadata": {**meta, "total_duration_sec": total_dur},
        "lint": lint_report,
        "test": test_report,
        "timings": stages,
        "artifacts": artifacts_info,
        "environment": get_tool_versions(),
    }
    report["timings"].append({
        "stage": "report",
        "status": "PASSED",
        "start_time": now_iso(),
        "end_time": now_iso(),
        "duration_sec": round(time.perf_counter() - t0, 3),
        "details": "Generated JSON & HTML reports",
    })
    (rep_dir / "report.json").write_text(json.dumps(report, indent=2))
    (rep_dir / "report.html").write_text(render_html(report), encoding="utf-8")

    history = json.loads(HISTORY_FILE.read_text()) if HISTORY_FILE.exists() else []
    history.insert(0, report["metadata"])
    HISTORY_FILE.write_text(json.dumps(history, indent=2))
    print(f"\n[{meta['status']}] Run {meta['run_id']} | Commit {meta['commit_sha'][:12]} | Report: {rep_dir / 'report.html'}")
    return report


def render_html(r):
    m, l, t, a, env = r["metadata"], r["lint"], r["test"], r["artifacts"], r["environment"]
    rows_timings = "".join(
        f"<tr><td>{s['stage']}</td><td>{s['status']}</td><td>{s['start_time']}</td><td>{s['end_time']}</td><td>{s['duration_sec']}s</td><td>{html.escape(s['details'])}</td></tr>"
        for s in r["timings"]
    )
    rows_art = "".join(
        f"<tr><td>{f['name']}</td><td>{f['version']}</td><td>{f['size_bytes']} B</td><td><code>{f['sha256']}</code></td><td>{f['run_id']}</td><td><a href='{f['download_url']}'>Download</a></td></tr>"
        for f in a["files"]
    ) or "<tr><td colspan='6'>No artifacts published</td></tr>"
    issues = "<br>".join(html.escape(i) for i in l["top_issues"]) or "None"
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>Run {m['run_id']}</title>
<style>body{{font-family:sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem}}table{{border-collapse:collapse;width:100%;margin:1rem 0}}th,td{{border:1px solid #ccc;padding:8px;text-align:left}}.PASSED{{color:green;font-weight:bold}}.FAILED{{color:red;font-weight:bold}}.WARN{{color:#b45309;font-weight:bold}}</style></head>
<body><h1>Mini CI/CD Run Report — <span class='{m['status']}'>{m['status']}</span></h1>
<p><a href='/'>All Runs & Downloads</a></p>
<h2>Run Metadata</h2><table>
<tr><th>Run ID</th><td>{m['run_id']}</td><th>Trigger Time</th><td>{m['trigger_time']}</td></tr>
<tr><th>Repo</th><td>{html.escape(m['repo'])}</td><th>Branch/Ref</th><td>{html.escape(m['branch'])}</td></tr>
<tr><th>Commit SHA</th><td><code>{m['commit_sha']}</code></td><th>Author</th><td>{html.escape(m['author'])}</td></tr>
<tr><th>Message</th><td colspan='3'>{html.escape(m['commit_message'])}</td></tr></table>
<h2>Lint Report ({l['linter']})</h2><p>Policy: {l['policy']} | Issues: {l['errors']}</p><pre>{issues}</pre>
<h2>Test Report ({t['runner']})</h2><p>Run: {t['run']} | Passed: {t['passed']} | Failed: {t['failed']} | Skipped: {t['skipped']}</p><pre>{html.escape(t['summary'])}</pre>
<h2>Stage Timings (Total: {m['total_duration_sec']}s)</h2><table><tr><th>Stage</th><th>Status</th><th>Start</th><th>End</th><th>Duration</th><th>Details</th></tr>{rows_timings}</table>
<h2>Published Artifacts</h2><p><b>Image:</b> {html.escape(str(a['image']))} | <b>Digest:</b> <code>{html.escape(str(a['digest']))}</code> | <b>Size:</b> {a['image_size']}</p>
<table><tr><th>Name</th><th>Version</th><th>Size</th><th>SHA-256</th><th>Run ID</th><th>Link</th></tr>{rows_art}</table>
<h2>Environment</h2><pre>{html.escape(json.dumps(env, indent=2))}</pre></body></html>"""


app = Flask(__name__)


@app.get("/")
def index():
    history = json.loads(HISTORY_FILE.read_text()) if HISTORY_FILE.exists() else []
    rows = "".join(
        f"<tr><td><a href='/reports/{h['run_id']}'>{h['run_id']}</a></td><td>{h['status']}</td><td>{html.escape(h['repo'])}</td><td>{html.escape(h['branch'])}</td><td><code>{h['commit_sha'][:12]}</code></td><td>{h['total_duration_sec']}s</td></tr>"
        for h in history
    )
    art_rows = []
    for rep_json in sorted(REPORTS.glob("*/report.json"), reverse=True):
        data = json.loads(rep_json.read_text())
        for f in data.get("artifacts", {}).get("files", []):
            art_rows.append(
                f"<tr><td>{f['name']}</td><td>{f['version']}</td><td>{f['size_bytes']} B</td><td><code>{f['sha256']}</code></td><td>{f['run_id']}</td><td><a href='{f['download_url']}'>Download</a></td></tr>"
            )
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>Mini CI/CD</title>
<style>body{{font-family:sans-serif;max-width:1000px;margin:2rem auto}}table{{border-collapse:collapse;width:100%;margin:1rem 0}}th,td{{border:1px solid #ccc;padding:8px}}</style></head>
<body><h1>Mini CI/CD Dashboard & Artifact Downloads</h1>
<h2>Run History</h2><table><tr><th>Run ID</th><th>Status</th><th>Repo</th><th>Ref</th><th>Commit</th><th>Duration</th></tr>{rows or '<tr><td colspan=6>No runs yet</td></tr>'}</table>
<h2>Published Artifacts</h2><table><tr><th>Name</th><th>Version</th><th>Size</th><th>SHA-256</th><th>Run ID</th><th>Download</th></tr>{''.join(art_rows) or '<tr><td colspan=6>No artifacts yet</td></tr>'}</table></body></html>"""


@app.get("/reports/<run_id>")
def view_report(run_id):
    p = REPORTS / run_id / "report.html"
    return Response(p.read_text(encoding="utf-8"), mimetype="text/html") if p.exists() else abort(404)


@app.get("/download/<run_id>/<filename>")
def download_artifact(run_id, filename):
    p = ARTIFACTS / run_id / filename
    return send_file(p, as_attachment=True) if p.exists() else abort(404)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Self-hosted Mini CI/CD Runner")
    sub = parser.add_subparsers(dest="cmd", required=True)
    run_p = sub.add_parser("run")
    run_p.add_argument("--repo", required=True)
    run_p.add_argument("--ref", default="main")
    srv_p = sub.add_parser("serve")
    srv_p.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    if args.cmd == "run":
        res = execute_pipeline(args.repo, args.ref)
        sys.exit(0 if res["metadata"]["status"] == "PASSED" else 1)
    elif args.cmd == "serve":
        app.run(host="0.0.0.0", port=args.port)