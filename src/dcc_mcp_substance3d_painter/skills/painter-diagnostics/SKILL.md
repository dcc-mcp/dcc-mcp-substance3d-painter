---
name: painter-diagnostics
description: Read-only readiness diagnostics for a running Substance 3D Painter adapter.
license: MIT
compatibility: "Substance 3D Painter Python API; dcc-mcp-core 0.22.2+"
allowed-tools: Python
metadata:
  dcc-mcp:
    dcc: substance3d_painter
    version: "1.0.0"
    layer: host
    stage: diagnostics
    search-hint: "substance painter readiness ping main thread adapter health"
    tags: "substance,painter,diagnostics,readiness,ping"
    tools: tools.yaml
---

# Painter diagnostics

Use `ping` to prove that the embedded server can dispatch a fresh call on
Painter's main thread. A registry entry or reachable HTTP endpoint alone does
not prove that the host event loop is servicing adapter work.

The tool attests two independent facts: the live process identity of the host
answering the call, and the presence of the installer-managed bootstrap module.
A failure reports which attestation could not be proven via a stable error code:

- `PAINTER_PROCESS_IDENTITY_UNAVAILABLE` — bootstrap is loaded but the host
  process probe failed, so live host identity is unverified.
- `PAINTER_BOOTSTRAP_IDENTITY_UNAVAILABLE` — main-thread dispatch is alive but
  the installer bootstrap module was not loaded; launch Painter through the
  installer-managed startup entry.
- `PAINTER_IDENTITY_UNAVAILABLE` — neither attestation could be proven.

A missing bootstrap is never reported as a healthy install, and no identity
check is relaxed: success still requires both attestations and the full
receipt-bound module paths.
