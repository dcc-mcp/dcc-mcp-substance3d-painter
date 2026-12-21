"""Regression coverage for the Painter diagnostics ping identity attestations."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SKILLS = Path(__file__).parent.parent / "src" / "dcc_mcp_substance3d_painter" / "skills"
BOOTSTRAP_MODULE = "dcc_mcp_substance3d_painter_bootstrap"


def _load_ping() -> ModuleType:
    path = SKILLS / "painter-diagnostics" / "scripts" / "ping.py"
    spec = importlib.util.spec_from_file_location("painter_diagnostics_ping", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def ping(monkeypatch) -> ModuleType:
    """Load ping with a synthetic Painter host and a clean module namespace."""
    painter = ModuleType("substance_painter")
    application = ModuleType("substance_painter.application")
    application.version_info = lambda: (11, 0, 1)  # type: ignore[attr-defined]
    application.version = lambda: "11.0.1"  # type: ignore[attr-defined]
    painter.application = application  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "substance_painter", painter)
    monkeypatch.delitem(sys.modules, BOOTSTRAP_MODULE, raising=False)
    module = _load_ping()
    # Keep the probe from reading the real host process unless a test opts in.
    monkeypatch.setattr(module, "_observe_process_identity", lambda _pid: None)
    return module


def _set_bootstrap(monkeypatch, *, file: str | None) -> None:
    module = ModuleType(BOOTSTRAP_MODULE)
    if file is not None:
        module.__file__ = file  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, BOOTSTRAP_MODULE, module)


def _set_identity(monkeypatch, module: ModuleType, *, available: bool) -> None:
    identity = {
        "pid": 4242,
        "executable": "synthetic-painter-executable",
        "start_identity": "windows-filetime:1",
    }
    monkeypatch.setattr(
        module,
        "_observe_process_identity",
        lambda _pid: identity if available else None,
    )


def test_missing_bootstrap_is_reported_as_installer_identity_failure(ping, monkeypatch):
    _set_identity(monkeypatch, ping, available=True)
    # No bootstrap module in sys.modules: live host dispatch is fine, but the
    # installer-managed identity cannot be attested.
    result = ping.main()

    assert result["success"] is False
    assert result["error"] == "PAINTER_BOOTSTRAP_IDENTITY_UNAVAILABLE"
    context = result["context"]
    assert context["process_identity_available"] is True
    assert context["bootstrap_identity_available"] is False
    assert "bootstrap" in result["message"].lower()


def test_bootstrap_without_file_is_reported_as_installer_identity_failure(ping, monkeypatch):
    _set_identity(monkeypatch, ping, available=True)
    _set_bootstrap(monkeypatch, file=None)

    result = ping.main()

    assert result["success"] is False
    assert result["error"] == "PAINTER_BOOTSTRAP_IDENTITY_UNAVAILABLE"
    assert result["context"]["bootstrap_identity_available"] is False


def test_failed_process_probe_is_reported_as_host_identity_failure(ping, monkeypatch):
    _set_identity(monkeypatch, ping, available=False)
    _set_bootstrap(monkeypatch, file="synthetic-bootstrap/__init__.py")

    result = ping.main()

    assert result["success"] is False
    assert result["error"] == "PAINTER_PROCESS_IDENTITY_UNAVAILABLE"
    context = result["context"]
    assert context["process_identity_available"] is False
    assert context["bootstrap_identity_available"] is True
    assert "process identity" in result["message"].lower()


def test_both_identity_checks_failing_reports_combined_failure(ping, monkeypatch):
    _set_identity(monkeypatch, ping, available=False)

    result = ping.main()

    assert result["success"] is False
    assert result["error"] == "PAINTER_IDENTITY_UNAVAILABLE"
    context = result["context"]
    assert context["process_identity_available"] is False
    assert context["bootstrap_identity_available"] is False


def test_verified_attestations_return_success_with_full_context(ping, monkeypatch, tmp_path):
    _set_identity(monkeypatch, ping, available=True)
    bootstrap_path = tmp_path / "dcc_mcp_substance3d_painter_bootstrap" / "__init__.py"
    bootstrap_path.parent.mkdir(parents=True)
    bootstrap_path.write_text("# installer-owned bootstrap\n", encoding="utf-8")
    _set_bootstrap(monkeypatch, file=str(bootstrap_path))

    result = ping.main()

    assert result["success"] is True
    context = result["context"]
    assert context["host_dispatch_ready"] is True
    assert context["host"] == "substance3d_painter"
    assert context["host_pid"] >= 1
    assert context["process_start_identity"] == "windows-filetime:1"
    assert context["bootstrap_module_path"] == str(bootstrap_path.resolve())
    assert context["version"] == "11.0.1"


def test_version_uses_documented_application_api(ping, monkeypatch):
    painter = sys.modules["substance_painter"]
    application = painter.application
    monkeypatch.delattr(application, "version_info")
    assert ping._host_version(painter) == "11.0.1"
    monkeypatch.delattr(application, "version")
    assert ping._host_version(painter) == "unknown"


def test_identity_failure_helper_rejects_two_valid_attestations(ping):
    identity = {"executable": "Painter.exe", "start_identity": "id"}
    with pytest.raises(ValueError):
        ping._identity_failure(identity=identity, bootstrap_file="bootstrap.py")
