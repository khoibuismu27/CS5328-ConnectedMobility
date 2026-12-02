# Connected Mobility — Sprint 2 release candidate

Team 4 · Lyle-CS · CS 5328 · Smart City Digital Twin Platform V1.0  
Date: November 30, 2026. **Simulation-only, locally tested release candidate**. No physical QCar control. Sprint 1 remains unchanged in Drive; this directory is standalone.

## Quick start

Python 3.10+ (tested with Python 3.13); runtime uses only the standard library.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
python demo.py --mode relay --step-delay 0.4 --serve-seconds 30
```

Open http://127.0.0.1:8080/ during the demo to observe the intersection. Use `--api-port 0` for a randomly assigned port or a different fixed port if 8080 is busy. The demonstration prints the actual URL. `--mode direct` runs the same scenario without the central relay. The demo deliberately drops one application ACK. It writes `evidence/<mode>_summary.json`, `<mode>_events.jsonl` and prints a timeline; redirect stdout to save your own log. Existing mode evidence in the selected output directory is replaced; use `--output new_evidence` for a new run. The scenario uses one simulated second per step; wall-clock demo playback and network freshness are intentionally separate. No robot or QLabs installation required.

### Three independent processes (or trusted lab hosts)

In three terminals from this directory, start the central node, then Car B, then Car A. Start the last two promptly. All use the same `registry.sprint2.example.json`.

```sh
python node_service.py central --duration 0
python node_service.py car-2 --duration 0
python node_service.py car-1 --duration 15
```

Observe the reference dashboard at http://127.0.0.1:8080/. Car A moves east once then remains at x=8 until duration ends. Car B waits at y=-2, moves north after fresh A telemetry confirms x>=3, stops on stale telemetry or at y=4. Ctrl-C stops the remaining processes. Use `--mode direct` on all three for direct peer fan-out. For multiple hosts, copy the same registry to all hosts and edit addresses/ports to actual reachable IPv4 addresses; choose `--bind-host 0.0.0.0` or the local interface. Keep HTTP on loopback unless approved; use `--api-host` only on a trusted network. Verify firewalls, time synchronization, and timeout budgets. No multi-host lab run was performed.

## Sprint 2 acceptance scope

| Planned goal | Local evidence | External status |
|---|---|---|
| Car B reacts to Car A | Both modes, HOLD / PROCEED / stale fallback | Synthetic intersection only |
| First Traffic Mgmt / Dashboard integration | Actual HTTP GETs against versioned handoff; reference dashboard HTML | Team 1/2 code and endpoints not supplied; confirm contract and connect |
| Digital Twin sync | In-memory twin adapter and event sink seam; states updated over actual TCP | Team 3 live service not connected |
| Observability | JSONL capture, counters, health and freshness | Team 5 monitoring hookup not verified |
| Retry and central relay | Lost ACK retry, partial failure recovery, deduplication and routing | Trusted loopback tested; lab network pending |
| Demo: cooperative intersection in twin | Synthetic reference twin, dashboard, both modes and three-process test | QLabs/physical QCar not executed |

## Architecture

```
Direct: Car A -> Car B, Central (TCP fan-out)
Relay:  Car A -> Central -> Car B (TCP; original sender/session/seq preserved)
        Car B -> Central -> Car A (B pose + decision)
Central -> TwinStore -> /v1/twin, /v1/traffic, /metrics, /health
                    -> optional Team 3 event sink
                    -> reference Dashboard (/)
```

Files: `schema.py`, `wire.py`, `registry.py`, `sync_channel.py`, `test_comms.py` are carried forward from corrected Sprint 1. `node.py` adds an optional raw request handler while preserving original v0 Node behavior and tests. `reliable.py` implements RPC, session, ACK, retry, relay and counters. `intersection.py` provides the reference twin and deterministic simulation policy. `api.py`, `dashboard.html` provide read-only integration. `demo.py`, `node_service.py` are runnable entrypoints. `test_sprint2.py` contains 16 additional tests. `evidence/` contains captured executions, not generated claims. `registry_seed.example.json` is the original lab seed (example only), not the default Sprint 2 configuration.

## Contract and protocol decisions

See `INTEGRATION_CONTRACT.md` for exact wire format, HTTP shapes, team responsibilities, failure semantics and integration checklist. Preserve Sprint 1 schema v0 payload names; new RPC wrapper `cm-rpc/1` is explicitly versioned and **not wire-compatible with bare Sprint 1 receivers**. All peers must be upgraded together. Use logical IDs `car-1`, `car-2`, `central` rather than destination IP when multiple processes share one host. Static registry for this sprint; no auto-discovery. Session UUID and start epoch allow a newer process to restart sequence numbering; receiver rejects retired sessions while it remains running. Restarting receiver loses the in-memory ledger. Clocks must be synchronized; a sender clock moving backwards can require coordinated reset. A positive ACK means receiver accepted (and relay downstream acknowledged) or exact duplicate of its latest completed request, not durable or physical execution. Failed delivery is ambiguous (the receiver may already have applied it). Retry uses the exact same bytes; latest-state data can supersede an incomplete older relay. No durable queue, cryptographic auth, or guaranteed exactly-once semantics.

## Safety and limitations

This is a simple scripted geometry in meters and radians with A eastbound and B northbound, not a general traffic controller. It assumes A passes once, no other conflicts, pedestrians or reversing. `decide_b` holds if A's pose is missing/stale or x<3 m. Do not use this policy for physical motion or safety decisions. No command API or motor/sensor coupling. Team 3 must own twin actor writes; Team 2 owns traffic policy; confirm responsibilities before replacing the reference adapter. Receiver checks payload and clock freshness; no authentication, source-IP enforcement, TLS or spoof prevention. The read-only HTTP server is not production-hardened. Synchronous capture and relay are acceptable at demo rates, not benchmarked for higher rates. Counters are process-local and reset on restart, events retain last 256 in memory, JSONL logs append (no rotation). No GitHub commit, deployment, live team service or Quanser lab verification was possible from the supplied folder.

## Reproduction and handoff

See `TEST_REPORT.md` and evidence. Team 5 should add `python -m pytest -q` to the real repository CI, pin the chosen Python version, configure services and logs, validate multi-host connectivity and measure latency. Commit this candidate only after code review and schema agreement. Preserve the Sprint 1 snapshot for rollback.
