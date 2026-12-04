# ARK Survival Ascended server

Keep the Docker image small and its Python runtime free of third-party packages. For base OS or Python changes, inspect the target-architecture stage in [Dockerfile](Dockerfile).

## Runtime contracts

- [LaunchConfiguration](asa_ctrl/common/launch_config.py) owns parsing, overlays and rendering. Add query/flag settings to its environment maps. Preserve the exact parse/render round trip, including unknown tokens. Keep legacy `ASA_START_PARAMS` exercised by `docker-compose.dev.yml`. Precedence is extras, named variables, base string, defaults.
- Route CLI environment reads through `AsaSettings` and runtime-only switches through `RuntimeSettings`. For RCON discovery, keep explicit settings, legacy launch values and INI fallbacks in their existing order. Preserve the admin password fallback, the enforced `-nosteam` and the single merged `-mods=` argument. New options must work with the default Compose configuration.
- Preserve startup order in [server_runtime/supervisor.py](server_runtime/supervisor.py), including permission setup before switching to `gameserver` (UID/GID 25000). Ensure files created before the switch have compatible ownership. Coordinate path changes with runtime constants and volume mounts.
- Keep the scheduler's CLI, environment, PID files and signaling contract. Preserve RCON `saveworld` and the configured waits during graceful shutdown.
- Preserve Proton checksum verification and launch preflight, including its cache across relaunches. Update [server_runtime/native_libs.py](server_runtime/native_libs.py) and the Dockerfile apt list together for native dependency changes.
- Use `asa_ctrl/cli.py` and the existing error types for new commands. Reuse `RconClient` for RCON changes and export public helpers through `asa_ctrl/__init__.py`. Append new numeric exit codes without changing existing values. Keep startup-critical CLI paths free of blocking network calls and logging setup idempotent.
- Mutate `ModDatabase` under its lock, persist through `_write_database()` and retain defaults when reading older records. Keep `mods-string` stdout limited to the raw token.

## Verification and documentation

- In a virtual environment install `python -m pip install -e ".[dev]"` and run `python -m pytest -q`. Add targeted regression coverage for changes to RCON, startup or launch-line contracts.
- If packaging or console entry points change, install non-editably in a clean environment and run `python -I scripts/verify_installed_package.py`. For container checks, rebuild with `docker build -t asa-linux-server:dev .` before running Compose with the updated Python code.
- Update [README.md](README.md) and [SETUP.md](SETUP.md) for user-facing contract changes. Use [CONTEXT.md](CONTEXT.md) for domain terms and [docs/adr/](docs/adr/) for design decisions.
