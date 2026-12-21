from __future__ import annotations

import json
import os
import socket
import sys
import time
import types
from pathlib import Path
from urllib.parse import urlparse

import pytest
from dcc_mcp_core.install_lifecycle import query_runtime_state

import dcc_mcp_substance3d_painter._installer as installer
import dcc_mcp_substance3d_painter.server as server
from dcc_mcp_substance3d_painter.__version__ import __version__


def _isolate_runtime(monkeypatch, tmp_path):
    registry_dir = tmp_path / "registry"
    monkeypatch.setenv("DCC_MCP_GATEWAY_PORT", "0")
    monkeypatch.setenv("DCC_MCP_REGISTRY_DIR", str(registry_dir))
    monkeypatch.setenv("DCC_MCP_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("DCC_MCP_DISABLE_FILE_LOGGING", "1")
    monkeypatch.setenv("DCC_MCP_DISABLE_JOB_PERSISTENCE", "1")
    monkeypatch.setenv("DCC_MCP_DISABLE_TELEMETRY", "1")
    server._server = None
    return registry_dir


def _assert_reachable(port):
    with socket.create_connection(("127.0.0.1", port), timeout=2):
        pass


def _assert_listener_is_stopped(port):
    deadline = time.monotonic() + 2
    while True:
        try:
            connection = socket.create_connection(("127.0.0.1", port), timeout=0.1)
        except OSError:
            return
        connection.close()
        if time.monotonic() >= deadline:
            pytest.fail(f"listener on port {port} still accepts connections after stop")
        time.sleep(0.01)


def _assert_registry_is_empty(registry_dir):
    state = query_runtime_state(registry_dir, dcc_type="substance3d_painter", include_dead=True)
    assert state["total"] == 0
    assert state["alive_count"] == 0


def test_start_server_resolves_ephemeral_env_and_explicit_ports(monkeypatch):
    ports = []

    class FakeServer:
        is_running = False

        def __init__(self, _dispatcher, port):
            ports.append(port)

        def register_builtin_actions(self):
            pass

        def start(self):
            self.is_running = True

        def stop(self):
            pass

    monkeypatch.setattr(server, "SubstancePainterMcpServer", FakeServer)
    for env_port, explicit_port in ((None, None), ("9123", None), ("9123", 0)):
        server._server = None
        if env_port is None:
            monkeypatch.delenv("DCC_MCP_SUBSTANCE3D_PAINTER_PORT", raising=False)
        else:
            monkeypatch.setenv("DCC_MCP_SUBSTANCE3D_PAINTER_PORT", env_port)
        server.start_server(object(), explicit_port)

    assert ports == [0, 9123, 0]


def _install_documented_painter(monkeypatch, *, version=(11, 0, 1)):
    """Model the documented `substance_painter.application` module shape."""
    fake_painter = types.ModuleType("substance_painter")
    application = types.ModuleType("substance_painter.application")
    application.version_info = lambda: version  # type: ignore[attr-defined]
    application.version = lambda: ".".join(str(part) for part in version)  # type: ignore[attr-defined]
    fake_painter.application = application  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "substance_painter", fake_painter)
    monkeypatch.setitem(sys.modules, "substance_painter.application", application)
    return fake_painter


def test_server_config_advertises_adapter_and_resolved_host_version(monkeypatch, tmp_path):
    _isolate_runtime(monkeypatch, tmp_path)
    monkeypatch.delenv("DCC_MCP_SUBSTANCE3D_PAINTER_VERSION", raising=False)
    _install_documented_painter(monkeypatch)

    instance = server.SubstancePainterMcpServer(object(), 0)
    assert instance._version_string() == "11.0.1"
    assert instance._config.dcc_version == "11.0.1"
    assert instance._config.adapter_version == __version__
    assert instance._config.server_version == __version__


def test_server_config_uses_application_version_when_version_info_is_absent(monkeypatch, tmp_path):
    _isolate_runtime(monkeypatch, tmp_path)
    monkeypatch.delenv("DCC_MCP_SUBSTANCE3D_PAINTER_VERSION", raising=False)
    painter = _install_documented_painter(monkeypatch)
    monkeypatch.delattr(painter.application, "version_info")

    instance = server.SubstancePainterMcpServer(object(), 0)
    assert instance._version_string() == "11.0.1"


def test_server_config_falls_back_when_host_version_is_unavailable(monkeypatch, tmp_path):
    _isolate_runtime(monkeypatch, tmp_path)
    monkeypatch.delenv("DCC_MCP_SUBSTANCE3D_PAINTER_VERSION", raising=False)
    fake_painter = types.ModuleType("substance_painter")
    monkeypatch.setitem(sys.modules, "substance_painter", fake_painter)

    instance = server.SubstancePainterMcpServer(object(), 0)
    assert instance._version_string() == "unknown"
    assert instance._config.adapter_version == __version__


def test_default_server_starts_when_legacy_port_is_occupied(monkeypatch, tmp_path):
    monkeypatch.delenv("DCC_MCP_SUBSTANCE3D_PAINTER_PORT", raising=False)
    registry_dir = _isolate_runtime(monkeypatch, tmp_path)

    with socket.create_server(("127.0.0.1", 8765)):
        instance = server.start_server(object())
        try:
            port = urlparse(instance.mcp_url).port
            assert instance.is_running
            assert port not in (None, 0, 8765)
            _assert_reachable(port)
        finally:
            server.stop_server()

    assert server.get_server() is None
    _assert_listener_is_stopped(port)
    _assert_registry_is_empty(registry_dir)


def test_explicit_free_port_is_exact_and_reusable_after_repeated_stop(monkeypatch, tmp_path):
    registry_dir = _isolate_runtime(monkeypatch, tmp_path)
    with socket.create_server(("127.0.0.1", 0)) as reservation:
        explicit_port = reservation.getsockname()[1]
    monkeypatch.setenv("DCC_MCP_SUBSTANCE3D_PAINTER_PORT", str(explicit_port))

    for _ in range(2):
        instance = server.start_server(object())
        try:
            assert urlparse(instance.mcp_url).port == explicit_port
            _assert_reachable(explicit_port)
        finally:
            server.stop_server()
        assert server.get_server() is None
        _assert_listener_is_stopped(explicit_port)
        _assert_registry_is_empty(registry_dir)


def test_explicit_occupied_port_fails_without_fallback_or_registry_leak(monkeypatch, tmp_path):
    registry_dir = _isolate_runtime(monkeypatch, tmp_path)
    with socket.create_server(("127.0.0.1", 0)) as occupied:
        explicit_port = occupied.getsockname()[1]
        monkeypatch.setenv("DCC_MCP_SUBSTANCE3D_PAINTER_PORT", str(explicit_port))
        try:
            with pytest.raises(RuntimeError):
                server.start_server(object())

            assert server.get_server() is None
            _assert_registry_is_empty(registry_dir)
        finally:
            server.stop_server()


def test_documented_painter_cold_start_registers_version_and_passes_verify(monkeypatch, tmp_path):
    _isolate_runtime(monkeypatch, tmp_path)
    registry_dir = tmp_path / "cold-start-registry"
    monkeypatch.setenv("DCC_MCP_REGISTRY_DIR", str(registry_dir))
    monkeypatch.delenv("DCC_MCP_GATEWAY_PORT", raising=False)
    monkeypatch.delenv("DCC_MCP_SUBSTANCE3D_PAINTER_VERSION", raising=False)
    monkeypatch.setenv("DCC_MCP_GATEWAY_PROBE_INTERVAL", "1")
    monkeypatch.setenv("DCC_MCP_GATEWAY_PROBE_FAILURES", "1")
    _install_documented_painter(monkeypatch)

    instance = server.start_server(object())
    try:
        assert instance._version_string() == "11.0.1"
        deadline = time.monotonic() + 8
        while True:
            state = query_runtime_state(registry_dir, dcc_type="substance3d_painter", include_dead=False)
            if state["total"] == 1 or time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        assert state["total"] == 1
        entry = state["entries"][0]
        assert entry["version"] == "11.0.1"
        assert entry["parent_pid"] == os.getpid()
        assert entry["runtime_pid"] == os.getpid()
        assert entry["adapter_version"] == __version__

        host_root = tmp_path / "Adobe" / "Adobe Substance 3D Painter 11.0.1"
        host = host_root / ("Adobe Substance 3D Painter.exe" if os.name == "nt" else "Adobe Substance 3D Painter")
        host.parent.mkdir(parents=True, exist_ok=True)
        host.write_bytes(b"synthetic-painter-host")
        profile = tmp_path / "profile"
        loader = profile / "python" / "startup" / "dcc_mcp_substance3d_painter_plugin.py"
        loader.parent.mkdir(parents=True, exist_ok=True)
        loader.write_text("# installer loader\n", encoding="utf-8")
        bootstrap = profile / "python" / "modules" / "dcc_mcp_substance3d_painter_bootstrap" / "__init__.py"
        bootstrap.parent.mkdir(parents=True, exist_ok=True)
        bootstrap.write_text("# installer bootstrap\n", encoding="utf-8")
        ctx = installer.InstallContext(
            host_path=host.resolve(),
            host_version="11.0.1",
            host_version_source="path",
            embedded_python_version=None,
            profile=profile.resolve(),
            python_path=Path(sys.executable).resolve(),
            python_version="{}.{}.{}".format(*sys.version_info[:3]),
            python_root=(tmp_path / "site-packages").resolve(),
            core_version=installer.MIN_CORE_VERSION,
            state="current",
            receipt_path=profile / ".dcc-mcp" / "receipts" / "substance3d_painter.json",
            loader_path=loader,
            bootstrap_root=bootstrap.parent,
            bootstrap_path=bootstrap,
            bootstrap_log_dir=profile / ".dcc-mcp" / "logs",
        )
        ctx.receipt_path.parent.mkdir(parents=True, exist_ok=True)
        ctx.receipt_path.write_text(json.dumps(installer._receipt(ctx, time.time())), encoding="utf-8")
        monkeypatch.setattr(installer, "_query_python", lambda _path: {})
        monkeypatch.setattr(installer, "_endpoint_is_owned_by_process", lambda _url, _pid: True)
        monkeypatch.setattr(
            installer,
            "_observe_process_identity",
            lambda _pid: {
                "pid": os.getpid(),
                "executable": str(host.resolve()),
                "start_identity": "start-11",
            },
        )
        monkeypatch.setattr(
            installer,
            "_probe_runtime_tool",
            lambda *_args, **_kwargs: {
                "success": True,
                "status": "probe_ok",
                "result": {
                    "structuredContent": {
                        "success": True,
                        "context": {
                            "host_dispatch_ready": True,
                            "host": "substance3d_painter",
                            "host_pid": os.getpid(),
                            "process_start_identity": "start-11",
                            "host_executable": str(host.resolve()),
                            "adapter_version": __version__,
                            "core_version": installer.MIN_CORE_VERSION,
                            "bootstrap_module_path": str(bootstrap.resolve()),
                        },
                    }
                },
            },
        )
        environ = {"DCC_MCP_REGISTRY_DIR": str(registry_dir)}
        verify, _next_steps = installer._verify(ctx, environ)
        assert verify["directly_usable"] is True
    finally:
        server.stop_server()
