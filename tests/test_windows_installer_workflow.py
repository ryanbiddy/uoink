"""The Actions build must verify cached inputs and publish only a workflow artifact."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/windows-installer.yml"


def test_unsigned_workflow():
    yaml = pytest.importorskip("yaml", reason="The portable Mac suite omits PyYAML")
    source = WORKFLOW.read_text(encoding="utf-8")
    workflow = yaml.load(source, Loader=yaml.BaseLoader)
    assert workflow["permissions"] == {"contents": "read"}
    assert set(workflow["on"]) == {"workflow_dispatch", "push", "pull_request"}
    assert workflow["on"]["push"] == {"tags": ["v*"]}
    assert set(workflow["on"]["pull_request"]["paths"]) == {
        ".github/workflows/windows-installer.yml", "build.ps1", "installer/**",
        "requirements-installer-lock.txt", "scripts/check_windows_update.py",
        "tests/test_update_swap.py",
    }
    job = workflow["jobs"]["build"]
    assert "permissions" not in job
    steps = job["steps"]
    assert [s["uses"] for s in steps if "uses" in s] == [
        "actions/checkout@v7", "actions/cache@v6", "actions/upload-artifact@v7",
    ]
    assert "secrets." not in source.lower() and "-releasesigned" not in source.lower()
    setup = next(s["run"] for s in steps if "innosetup-" in s.get("run", ""))
    assert setup.index("Get-FileHash") < setup.index("Start-Process")
    build = next(s for s in steps if "build.ps1 -IsccPath" in s.get("run", ""))
    assert "if" not in build  # Cache hits must also run the build and its hash checks.
    assert "UOINK_ISOLATED_PROFILE" in build["run"] and "UOINK_ISOLATED_PORT" in build["run"]


def test_corrupt_cached_bootstrap_is_rejected(tmp_path):
    shell = shutil.which("powershell") or shutil.which("pwsh")
    if not shell:
        pytest.skip("PowerShell required")
    # Extract the production functions without running the rest of the installer build.
    cached = tmp_path / "get-pip.py"
    cached.write_bytes(b"corrupt")
    result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", r"""
        $ErrorActionPreference = 'Stop'
        foreach ($file in 'build.ps1', 'scripts/installer_signing.ps1') {
            $tree = [Management.Automation.Language.Parser]::ParseFile(
                (Resolve-Path $file).Path, [ref]$null, [ref]$null)
            $tree.FindAll({ param($node)
                $node -is [Management.Automation.Language.FunctionDefinitionAst] -and
                $node.Name -in 'Get-CachedFile','Confirm-Hash','Get-UoinkFileSha256'
            }, $false) | ForEach-Object { . ([scriptblock]::Create($_.Extent.Text)) }
        }
        $path = $env:TEST_CACHED_BOOTSTRAP
        Get-CachedFile 'invalid://must-not-download' $path
        Confirm-Hash $path ('0' * 64) 'get-pip.py'
    """], cwd=ROOT, env={**os.environ, "TEST_CACHED_BOOTSTRAP": str(cached)},
        capture_output=True, text=True, timeout=30)
    assert result.returncode != 0 and "SHA256 mismatch" in result.stderr, result
    assert not cached.exists()
