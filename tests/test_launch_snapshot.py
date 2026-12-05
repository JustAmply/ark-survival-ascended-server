"""Shutdown discovery must use the configuration actually launched."""

import logging
import signal
from unittest.mock import MagicMock, Mock

from asa_ctrl.common.config import AsaSettings
from asa_ctrl.common.launch_config import LaunchConfiguration, discrete_env_vars
from asa_ctrl.core import rcon
from server_runtime import supervisor as runtime
from server_runtime.constants import RuntimeSettings
from server_runtime.launch_env import LaunchEnvironment
from server_runtime.proton import ORIGIN_PINNED, ProtonSelection
from server_runtime.supervisor import ServerSupervisor


def test_rotated_secret_does_not_change_shutdown_credentials(tmp_path, monkeypatch):
    secret = tmp_path / "admin-password"
    secret.write_text("original-password\n", encoding="utf-8")
    source = {
        "ASA_SERVER_ADMIN_PASSWORD_FILE": str(secret),
        "ASA_RCON_PORT": "27021",
        "ASA_MAP": "TheIsland_WP",
        "ASA_EXTRA_FLAGS": "-mods=123",
        "ASA_LOG_LEVEL": "DEBUG",
    }
    line = LaunchConfiguration.from_env(source).render()
    monkeypatch.setattr("server_runtime.launch_env._resolve_runtime_dir", lambda base: str(tmp_path))
    env = LaunchEnvironment(source, RuntimeSettings.from_env({})).for_server(line)
    secret.write_text("rotated-password\n", encoding="utf-8")

    supervisor = object.__new__(ServerSupervisor)
    supervisor.server_env = env
    shutdown = supervisor._rcon_settings()
    assert shutdown.get_start_param_value("ServerAdminPassword") == "original-password"
    assert shutdown.get_start_param_value("RCONPort") == "27021"
    assert env["ASA_START_PARAMS"] == line
    assert all(name not in env for name in discrete_env_vars())
    assert env["ASA_LOG_LEVEL"] == "DEBUG"
    assert source["ASA_SERVER_ADMIN_PASSWORD_FILE"] == str(secret)
    assert AsaSettings(source).get_start_param_value("ServerAdminPassword") == "rotated-password"


def test_disappearing_secret_does_not_break_shutdown_discovery(tmp_path, monkeypatch):
    secret = tmp_path / "admin-password"
    secret.write_text("original-password", encoding="utf-8")
    source = {"ASA_SERVER_ADMIN_PASSWORD_FILE": str(secret)}
    line = LaunchConfiguration.from_env(source).render()
    monkeypatch.setattr("server_runtime.launch_env._resolve_runtime_dir", lambda base: str(tmp_path))
    env = LaunchEnvironment(source, RuntimeSettings.from_env({})).for_server(line)
    secret.unlink()
    assert AsaSettings(env).get_start_param_value("ServerAdminPassword") == "original-password"


def test_environment_without_resolved_line_keeps_overlay_inputs(tmp_path, monkeypatch):
    source = {"ASA_SERVER_ADMIN_PASSWORD_FILE": "/run/secrets/password", "ASA_MAP": "Map"}
    monkeypatch.setattr("server_runtime.launch_env._resolve_runtime_dir", lambda base: str(tmp_path))
    env = LaunchEnvironment(source, RuntimeSettings.from_env({})).for_server()
    assert env["ASA_SERVER_ADMIN_PASSWORD_FILE"] == source["ASA_SERVER_ADMIN_PASSWORD_FILE"]
    assert env["ASA_MAP"] == "Map"


def test_scheduled_save_uses_launched_password_and_game_written_ini_port(tmp_path, monkeypatch):
    secret = tmp_path / "admin-password"
    secret.write_text("launched-password", encoding="utf-8")
    ini = tmp_path / "GameUserSettings.ini"
    mods = tmp_path / "mods.json"
    mods.write_text("[]", encoding="utf-8")
    source = {
        "ASA_START_PARAMS": "TheIsland_WP?listen",
        "ASA_SERVER_ADMIN_PASSWORD_FILE": str(secret),
        "ASA_GAME_USER_SETTINGS_PATH": str(ini),
        "ASA_MOD_DATABASE_PATH": str(mods),
        "ASA_REQUIRE_ADMIN_PASSWORD": "1",
    }
    for name in discrete_env_vars():
        monkeypatch.delenv(name, raising=False)
    for name, value in source.items():
        monkeypatch.setenv(name, value)

    settings = RuntimeSettings.from_env({**source, "ASA_TRANSLATOR_MODE": "none"})
    supervisor = ServerSupervisor(settings, logging.getLogger(__name__))

    process = Mock(pid=1234)
    process.poll.return_value = None
    process.wait.return_value = 0
    monkeypatch.setattr("server_runtime.launch_env._resolve_runtime_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(runtime, "PID_FILE", str(tmp_path / "server.pid"))
    monkeypatch.setattr(runtime, "should_update", lambda *_: False)
    monkeypatch.setattr(runtime, "prepare_proton", lambda *args, **kwargs: ProtonSelection("test", ORIGIN_PINNED))
    monkeypatch.setattr(runtime, "ensure_proton_compat_data", Mock())
    monkeypatch.setattr(runtime, "configure_wine_sync", Mock())
    monkeypatch.setattr(runtime, "resolve_launch_binary", lambda _: "ArkAscendedServer.exe")
    monkeypatch.setattr(runtime.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(supervisor, "_build_launch_command", lambda *_: ["proton"])
    monkeypatch.setattr(supervisor, "_start_log_streamer", Mock())
    monkeypatch.setattr(supervisor, "_stop_server_process", Mock())
    monkeypatch.setattr(runtime.time, "sleep", Mock())

    client = MagicMock()
    client.__enter__.return_value = client
    client_factory = Mock(return_value=client)
    monkeypatch.setattr(rcon, "RconClient", client_factory)
    monkeypatch.setattr(runtime, "RconClient", client_factory, raising=False)

    assert supervisor._launch_server_once() == 0
    assert LaunchConfiguration.parse(supervisor.server_env["ASA_START_PARAMS"]).value("RCONPort") is None
    ini.write_text("[ServerSettings]\nRCONPort=27123\nServerAdminPassword=ini-password\n", encoding="utf-8")
    secret.write_text("rotated-password", encoding="utf-8")
    supervisor._handle_restart_signal(getattr(signal, "SIGUSR1", signal.SIGTERM), None)

    assert client_factory.call_count == 1
    assert client_factory.call_args.kwargs["port"] == 27123
    assert client_factory.call_args.kwargs["password"] == "launched-password"
    client.execute_command.assert_called_once_with("saveworld", operation_timeout=runtime.SAVEWORLD_TIMEOUT_SECONDS)
    supervisor._stop_server_process.assert_called_once_with(process)
