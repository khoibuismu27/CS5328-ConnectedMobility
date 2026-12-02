# Sprint 2 — local test and acceptance report

Date: 2026-11-30 · Team 4 Connected Mobility

**Result:** 34 automated tests passed (18 retained from Sprint 1, 16 added). Real operating-system TCP loopback sockets were used. Both cooperative intersection demos passed, and three separately launched Python processes passed a central-relay smoke test. This is **not** live Quanser, QLabs, or other teams' service evidence. The assignment mock package and original Sprint 1 evidence were not modified.

## Test matrix

| Test | Result | Evidence |
|---|---|---|
| Sprint 1 original regression suite (18) | PASS | `evidence/test_run.log` |
| ACK loss: retry and one applied update | PASS | `test_ack_loss_is_idempotent` |
| Older seq and altered duplicate rejected | PASS | `test_old_sequence_and_changed_duplicate_rejected` |
| New sender session and retired session rejection | PASS | `test_restart_and_retired_session` |
| Delayed and future timestamps | PASS | `test_delayed_and_future_message_rejected` |
| Heartbeat never refreshes pose | PASS | `test_heartbeat_does_not_refresh_pose` |
| Destination and unknown sender handling | PASS | `test_destination_and_unknown_sender` |
| Transient adapter error retried with same event ID | PASS | `test_adapter_failure_retry` |
| Partial relay retry without repeat central apply | PASS | `test_partial_relay_retry_no_double_apply` |
| Targeted relay excludes central twin apply | PASS | `test_targeted_relay_does_not_update_central` |
| Malformed RPC recovery | PASS | `test_malformed_rpc_recovery` |
| Wrong ACK correlation fails | PASS | `test_wrong_ack_is_not_success` |
| HTTP endpoints and HTML response | PASS | `test_http_api_and_dashboard` |
| Capture failure visible via health | PASS | `test_capture_failure_visible` |
| HOLD on missing/uncleared A | PASS | `test_policy_holds_missing_and_before_clear` |
| Full cooperative scenario relay mode | PASS | `test_full_relay_demo`, relay evidence |
| Full cooperative scenario direct mode | PASS | `test_full_direct_demo`, direct evidence |
| Separate process smoke | PASS | `evidence/multiprocess_summary.json`, role logs |

The dashboard HTML endpoint and JSON data are tested; browser visual interaction was not independently automated. The direct and relay scripted demos validate the simulated motion and API assertions; no physical safety certification. The scripted sequence produces 22 state events at central in each mode: 10 from A, 12 from B. B begins at y=-2, remains at the stop line until A x=4, advances to y=2.8, and holds there when A stops sending. Deliberate dropped ACK is recorded and retried, with no duplicate central event. The separate process smoke sampled after 6.5 seconds and verified HOLD, PROCEED and progress; it is not a performance benchmark.

## Open acceptance tests (must be executed in Sprint 2 review or Sprint 3)

- On distinct lab hosts, verify correct interface bind, firewall, IP configuration, clock skew, packet loss and recovery, reconnect, and agreed telemetry frequency.
- Team 3 actual QLabs/twin state update; validate pose units and coordinate transforms.
- Team 2 live traffic event consumption; Team 1 live dashboard consumption and stale UI; Team 5 CI/deployment/monitoring integration.
- Verify cooperative scenario with actual simulated QLabs assets under team-approved ownership, without physical commands; record lab evidence separately.
- Measure latency under load, test persistent receiver restart and clock drift, log rotation and production readiness; validate safety architecture before any physical actuation.

Re-run: `python -m pytest -q`; `python demo.py --mode relay --api-port 0 --output new_evidence`; repeat with `--mode direct`. Captured output may have different timing/ports/UUIDs on rerun.
