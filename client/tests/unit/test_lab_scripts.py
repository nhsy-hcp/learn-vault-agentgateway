"""Regression tests for lab automation, run against stub kubectl/k3d binaries in a copy of the files."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def stub(bin_dir: Path, name: str, body: str) -> None:
    bin_dir.mkdir(exist_ok=True)
    path = bin_dir / name
    path.write_text(f"#!/bin/bash\n{body}\n")
    path.chmod(0o755)


def run(cmd: list[str], cwd: Path, **env: str) -> subprocess.CompletedProcess:
    path = f"{cwd / 'bin'}:{os.environ['PATH']}"
    return subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, check=False,
        env=os.environ | {"PATH": path} | env, timeout=60,
    )  # fmt: skip


def rolled_checksum(tmp: Path, config_rv: str) -> str:
    log = tmp / "patch.log"
    log.unlink(missing_ok=True)
    result = run(["scripts/restart-gateway.sh"], tmp, CONFIG_RV=config_rv, PATCH_LOG=str(log))
    assert result.returncode == 0, result.stderr
    return log.read_text()


def test_gateway_roll_follows_applied_configmap_not_local_file(tmp_path):
    shutil.copytree(REPO / "scripts", tmp_path / "scripts")
    shutil.copytree(REPO / "k8s", tmp_path / "k8s")
    stub(
        tmp_path / "bin",
        "kubectl",
        'case "$*" in\n'
        '  *patch*) echo "$*" >"$PATCH_LOG" ;;\n'
        '  *agentgateway-config*) printf "%s" "$CONFIG_RV" ;;\n'
        "  *resourceVersion*) printf 1 ;;\n"
        "esac",
    )
    applied = rolled_checksum(tmp_path, "7")
    with (tmp_path / "k8s/gateway/config.yaml").open("a") as f:
        f.write("# edited, not applied\n")
    assert rolled_checksum(tmp_path, "7") == applied
    assert rolled_checksum(tmp_path, "8") != applied


def test_unseal_waits_for_vault_listener(tmp_path):
    shutil.copytree(REPO / "scripts", tmp_path / "scripts")
    (tmp_path / "vault-init.json").write_text('{"unseal_keys_b64": ["a", "b", "c"]}')
    # No answer to the first status call, sealed after that; unsealing before an answer fails
    stub(
        tmp_path / "bin",
        "kubectl",
        'case "$*" in\n'
        '  *"status -format=json"*)\n'
        "    if [ ! -f asked ]; then touch asked; exit 1; fi\n"
        "    touch up; echo '{\"sealed\": true}'; exit 2 ;;\n"
        "  *sys/unseal*) cat >/dev/null; [ -f up ] ;;\n"
        '  *"vault status"*) echo "Sealed false" ;;\n'
        "esac",
    )
    result = run(["scripts/unseal-vault.sh"], tmp_path)
    assert result.returncode == 0, result.stderr
    assert "waiting for the Vault listener" in result.stderr
    assert "Vault unsealed" in result.stdout


def clean(tmp: Path, k3d_exit: int) -> tuple[int, bool]:
    shutil.copy(REPO / "Taskfile.yml", tmp)
    (tmp / "vault-init.json").write_text("{}")
    stub(tmp / "bin", "k3d", f"exit {k3d_exit}")
    result = run(["task", "--yes", "clean"], tmp)
    return result.returncode, (tmp / "vault-init.json").exists()


def test_clean_keeps_vault_keys_when_cluster_delete_fails(tmp_path):
    rc, kept = clean(tmp_path, 1)
    assert rc != 0
    assert kept


def test_clean_removes_vault_keys_after_cluster_delete(tmp_path):
    assert clean(tmp_path, 0) == (0, False)
