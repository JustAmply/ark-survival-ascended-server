"""Checks for contracts shared by the package, image and Compose examples."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tomllib

import pytest

from asa_ctrl.common.config import AsaSettings
from server_runtime.constants import CLUSTER_DIR, SERVER_FILES_DIR, STEAM_HOME_DIR, STEAMCMD_DIR


ROOT = Path(__file__).resolve().parents[1]


def test_python_runtime_has_no_third_party_dependencies():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert not project.get("dependencies", []), "Keep third-party packages in development extras"


def test_default_compose_launch_contract(tmp_path):
    docker = shutil.which("docker")
    compose = [docker, "compose"] if docker is not None else []
    if not compose or subprocess.run([*compose, "version"], capture_output=True, timeout=15).returncode:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("Docker Compose is required to validate the default configuration in CI")
        pytest.skip("Docker Compose is required to resolve the example")

    env_file = tmp_path / "compose.env"
    env_file.write_text("ASA_SERVER_ADMIN_PASSWORD=compose-test-password\n", encoding="utf-8")
    env = os.environ.copy()
    env.pop("ASA_SERVER_ADMIN_PASSWORD", None)
    result = subprocess.run(
        [*compose, "--env-file", str(env_file), "-f", str(ROOT / "docker-compose.yml"),
         "config", "--format", "json"],
        env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr

    server = json.loads(result.stdout)["services"]["asa-server-1"]
    settings = AsaSettings(server["environment"])
    launch = settings.launch_configuration()
    rcon_port, password = settings.rcon_endpoint()
    assert (rcon_port, password) == (27020, "compose-test-password")
    assert launch.value("ClusterDirOverride") == CLUSTER_DIR
    ports = {
        (str(port["target"]), port["protocol"]) for port in server["ports"]
    }
    assert (launch.value("Port"), "udp") in ports
    assert str(rcon_port) not in {target for target, _ in ports}
    assert {mount["target"] for mount in server["volumes"]} >= {
        CLUSTER_DIR, SERVER_FILES_DIR, STEAM_HOME_DIR, STEAMCMD_DIR,
    }
