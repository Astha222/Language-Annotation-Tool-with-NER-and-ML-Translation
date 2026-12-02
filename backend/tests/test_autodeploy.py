"""deploy/oracle/autodeploy.sh: the server updates itself from main only after CI passed. These checks keep the script in step with the CI
workflow (a renamed job would make it wait for ever) and keep its safety steps in order."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "oracle" / "autodeploy.sh"


def _ci_check_names() -> set:
    """The check-run names GitHub shows for .github/workflows/ci.yml: a job's name, or "<name> (<matrix value>)" for each matrix entry."""
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]
    names = set()
    for key, job in jobs.items():
        base = job.get("name", key)
        matrix = (job.get("strategy") or {}).get("matrix") or {}
        values = next(iter(matrix.values()), None) if matrix else None
        names |= {f"{base} ({v})" for v in values} if values else {base}
    return names


def test_the_script_waits_for_exactly_the_checks_ci_produces():
    required = re.search(r'local required="([^"]+)"', SCRIPT.read_text(encoding="utf-8")).group(1).split("|")
    assert set(required) == _ci_check_names() == {"backend (3.11)", "backend (3.12)", "frontend"}


def test_backup_comes_before_the_update_and_a_failure_rolls_back():
    text = SCRIPT.read_text(encoding="utf-8")
    order = [text.index(s) for s in ("flock -n 9", "git status --porcelain", "merge-base --is-ancestor", "check-runs", "pg_dump", "mongodump",
                                     'deploy "$target"', 'deploy "$current"')]
    assert order == sorted(order)
    assert text.rstrip().endswith('main "$@"')                # read completely before it runs, so a pull that changes it is safe
    assert b"\r" not in SCRIPT.read_bytes()


def test_checks_and_backups_go_through_compose_because_the_backend_port_is_not_published():
    """The first real run on the server (2 Dec) waited for 127.0.0.1:8000 on the host, which never answers: in this compose file the backend
    is only exposed to Caddy. The check would have failed after 10 minutes and rolled back a good deploy. Container names depend on the
    compose project name, so they are not written into the script either."""
    services = yaml.safe_load((SCRIPT.parent / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    assert "ports" not in services["backend"]
    text = SCRIPT.read_text(encoding="utf-8")
    assert "docker compose exec -T backend" in text and "curl -fsS http://127.0.0.1:8000" not in text
    assert "docker compose exec -T postgres pg_dump" in text and "docker compose exec -T mongo mongodump" in text
    assert "oracle-" not in text and "docker exec " not in text


def test_the_systemd_units_run_this_script():
    service = (SCRIPT.parent / "autodeploy.service").read_text(encoding="utf-8")
    timer = (SCRIPT.parent / "autodeploy.timer").read_text(encoding="utf-8")
    assert "ExecStart=/bin/bash /home/ubuntu/annotation-tool/deploy/oracle/autodeploy.sh" in service
    assert "OnUnitActiveSec=5min" in timer and "WantedBy=timers.target" in timer


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs bash (Linux CI)")
def test_the_script_parses():
    assert subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True).returncode == 0
