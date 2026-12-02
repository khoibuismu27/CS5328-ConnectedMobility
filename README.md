# Connected Mobility | Team 4

**Lyle-CS · CS 5328 Software Engineering · Fall 2026**

Connected Mobility is the transportation-device communication subsystem of the Smart City Digital Twin Platform V1.0. Team 4 connects simulated and physical transportation assets to the wider platform. The current Sprint 2 release candidate is **simulation-only** and uses actual TCP sockets.

## Current release — Sprint 2

- Cooperative intersection demonstration: Car B holds, proceeds after fresh Car A telemetry clears the intersection, and holds on stale data.
- Versioned TCP RPC with correlated acknowledgments, bounded retries, sender sessions, duplicate suppression, and central relay or direct fan-out.
- Reference Digital Twin, traffic events, dashboard, health and metrics endpoints.
- Recorded verification: 34 automated tests passed (18 retained regressions + 16 new tests), both communication modes passed, and a three-process loopback smoke test passed.

Live Quanser/QLabs, actual consuming-team services and multi-host deployment remain unverified. This is not a physical vehicle safety controller.

## Repository layout

| Directory | Contents |
| --- | --- |
| [sprint1/](sprint1/) | Original Sprint 1 source as previously published on GitHub; preserved unchanged. |
| [sprint2/](sprint2/) | Standalone Sprint 2 candidate, source, configuration, tests and recorded evidence. |
| [docs/](docs/) | Sprint 2 review presentation and technical handoff. |

The original root layout is also preserved on the `archive/pre-sprint2` branch. The Sprint 2 source includes the corrected Sprint 1 baseline, not simply a copy of the historical Sprint 1 folder.

## Quick start

Requires Python 3.10+; the runtime uses the standard library. Clone this repository and run:

```bash
cd sprint2
python -m pip install -r requirements-dev.txt
python -m pytest -q
python demo.py --mode relay --step-delay 0.4 --serve-seconds 30 --output new_evidence
```

Open http://127.0.0.1:8080/ while the demonstration runs. Use `--mode direct` to compare the direct path. Use a separate output directory to preserve the committed evidence.

For configuration, multi-process launch instructions and limitations, see the [Sprint 2 README](sprint2/README.md). Run tests from the `sprint2/` directory to avoid importing the historical Sprint 1 modules.

## Integration and documentation

- [Integration contract](sprint2/INTEGRATION_CONTRACT.md) — cm-rpc/1, HTTP API v1, failure semantics and cross-team responsibilities.
- [Test report](sprint2/TEST_REPORT.md) and [recorded evidence](sprint2/evidence/).
- [Sprint 2 technical handoff (Word)](docs/ConnectedMobility_Sprint2_Documentation.docx).
- [Sprint 2 review (PowerPoint)](docs/ConnectedMobility_Sprint2_Review.pptx).

## Roadmap

Sprint 1: TCP transport, schema, registry and synchronization foundation.  
Sprint 2: cooperative mobility, relay, retry and integration interfaces.  
Sprint 3: live integration, lab validation, deployment, hardening and handover.

Keep this software on a trusted test network. No authentication, TLS, durable delivery or physical actuation support is provided. Agree on the production interface with the other teams before deployment.

The Sprint 2 archive and its captured evidence are preserved byte-for-byte; historical documentation describes the status at the time of packaging.
