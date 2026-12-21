"""Prove that the Painter main-thread bridge is servicing requests."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import dcc_mcp_core
from dcc_mcp_core.skill import skill_entry, skill_error, skill_success

import dcc_mcp_substance3d_painter as adapter
from dcc_mcp_substance3d_painter._installer import _observe_process_identity

_BOOTSTRAP_MODULE = "dcc_mcp_substance3d_painter_bootstrap"

# Stable error codes let callers tell a dead/unobservable host process apart
# from a healthy host whose installer-managed bootstrap never loaded. These
# are two independent attestations: neither one is evidence of the other.
_PROCESS_IDENTITY_ERROR = "PAINTER_PROCESS_IDENTITY_UNAVAILABLE"
_BOOTSTRAP_IDENTITY_ERROR = "PAINTER_BOOTSTRAP_IDENTITY_UNAVAILABLE"
_BOTH_IDENTITY_ERROR = "PAINTER_IDENTITY_UNAVAILABLE"


def _identity_failure(
    *,
    identity: Optional[Dict[str, Any]],
    bootstrap_file: Optional[str],
) -> Dict[str, Any]:
    """Report exactly which identity attestation failed without conflating them."""
    process_ok = identity is not None
    bootstrap_ok = bool(bootstrap_file)
    if process_ok and bootstrap_ok:
        raise ValueError("both identity attestations are available")
    if not process_ok and not bootstrap_ok:
        code = _BOTH_IDENTITY_ERROR
        message = "Neither Painter process identity nor the installer bootstrap identity could be verified."
        prompt = "Launch Painter through the installer-managed startup entry and retry the ping."
    elif not process_ok:
        code = _PROCESS_IDENTITY_ERROR
        message = "Installer bootstrap is loaded, but the Painter process identity probe failed; live host identity is unverified."
        prompt = "Confirm the Painter process is running, then retry the ping."
    else:
        code = _BOOTSTRAP_IDENTITY_ERROR
        message = "Painter main-thread dispatch is alive, but the installer bootstrap identity is missing or unusable."
        prompt = "Launch Painter through the installer-managed startup entry so the bootstrap module loads."
    return skill_error(
        message,
        code,
        prompt=prompt,
        host_pid=os.getpid(),
        process_identity_available=process_ok,
        bootstrap_identity_available=bootstrap_ok,
    )


def _host_version(painter: Any) -> str:
    """Read the Painter version through the documented application module API."""
    try:
        application = getattr(painter, "application", None)
        version_info = getattr(application, "version_info", None)
        if callable(version_info):
            components = version_info()
            if isinstance(components, (tuple, list)) and len(components) >= 3:
                return ".".join(str(part) for part in components[:3])
        version = getattr(application, "version", None)
        if callable(version):
            return str(version() or "").strip()
    except Exception:
        pass
    return "unknown"


@skill_entry
def main(**_kwargs):
    import substance_painter  # Lazy import: provided only by Painter.

    identity = _observe_process_identity(os.getpid())
    bootstrap = sys.modules.get(_BOOTSTRAP_MODULE)
    bootstrap_file = getattr(bootstrap, "__file__", None) if bootstrap is not None else None
    if identity is None or not bootstrap_file:
        return _identity_failure(identity=identity, bootstrap_file=bootstrap_file)
    return skill_success(
        "Substance 3D Painter main-thread dispatch is ready.",
        host_dispatch_ready=True,
        host="substance3d_painter",
        version=_host_version(substance_painter),
        host_pid=os.getpid(),
        host_executable=identity["executable"],
        process_start_identity=identity["start_identity"],
        adapter_version=adapter.__version__,
        core_version=dcc_mcp_core.__version__,
        adapter_module_path=str(Path(adapter.__file__).resolve()),
        core_module_path=str(Path(dcc_mcp_core.__file__).resolve()),
        bootstrap_module_path=str(Path(bootstrap_file).resolve()),
    )


if __name__ == "__main__":
    from dcc_mcp_core.skill import run_main

    run_main(main)
