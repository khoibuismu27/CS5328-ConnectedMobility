# Sprint 2 proposed integration contract

**Status:** local reference implementation, pending acceptance by Teams 1–3 and 5. This is not evidence of those teams' deployed API contracts.

## TCP / RPC

Transport: IPv4 TCP connection per request; four-byte unsigned big-endian length, then UTF-8 JSON (same framing as Sprint 1). One request and one ACK per connection. RPC JSON maximum 65,536 bytes; underlying Sprint 1 frame parser cap 8 MiB. Default receiver maximum message age 2 s, allowed future skew 0.5 s. Sender and receiver must use synchronized wall clocks; twin freshness also uses monotonic elapsed receipt time. Example (timestamps are illustrative):

```json
{"protocol":"cm-rpc/1","session_id":"2e04f38a-0b10-4ce6-a8a1-2e1c012dfe01","started_ns":1796070000000000000,"message":{"schema_version":0,"msg_type":"state","sender_id":"car-1","seq":1,"sent_ts":1796070000.0,"body":{"x":4.0,"y":0.0,"yaw":0.0,"speed":2.0,"simulation":true}}}
```

`message` is the validated Sprint 1 envelope. `dst` optional (absent or BROADCAST = all; logical ID or receiver IP supported). `x`, `y` in meters in the **local synthetic** intersection frame, `yaw` in radians, `speed` m/s optional in schema. Sender timestamp epoch seconds; sequence nonnegative integer; publisher increments for all types. `hello` requires body.host and body.port but Sprint 2 uses a static registry; heartbeats do not refresh pose. Extra `body` metadata includes `simulation`, `decision` and `reason`; not a physical command. No direct actuation. Known senders and routing checked; not authenticated.

ACK fields: `protocol`, `session_id`, `sender_id`, `seq`, `receiver_id`, `digest` (SHA-256 of exact request bytes), `status`, `detail`. The sender checks correlation before considering success. `accepted`: applied and, for relay, intended downstream peers ACKed; `duplicate`: same latest bytes already completed; `retry`: transient adapter/relay failure; `rejected`: wrong destination, invalid session, changed payload or invalid clock; `superseded`: older sequence or retired session; `expired`: too old; `failed`: local client exhausted attempts without a valid positive/terminal ACK. Unknown/malformed frames are dropped and counted. No ACK is a transport ambiguity, not proof the operation failed. Retry up to configured attempts using bounded exponential backoff; no resend of a newer request as if it were an old one. Relay preserves original message, session, sequence, timestamp, destination, and excludes origin and self. The demo central does not forward targeted-to-central messages; targeted-to-car messages are relayed without local twin apply. Relay waits for all intended recipient ACKs. An incomplete relay retry does not repeat central local application; recipients deduplicate the same exact request. Newer state supersedes older incomplete state, so this mechanism is **not** for commands requiring guaranteed delivery.

## HTTP read-only endpoints

All JSON responses are UTF-8. Default 127.0.0.1:8080. GET only, no authentication. Use same-origin reference dashboard or a backend proxy for separate frontend origins. Cross-origin browser requests are not enabled. All data are transient except event log; `api_version` 1.

| Endpoint | Intended consumer | Response |
|---|---|---|
| `/v1/twin` | Team 3 and Team 1 | `{api_version, intersection_id, entities}`; entity map keyed by logical ID |
| `/v1/traffic` | Team 2 | Same snapshot plus `events` (latest 256 accepted state events) |
| `/metrics` | Team 5 | `{api_version, counters}` process-local counts |
| `/health` | Team 5 | `200 {status:ok,scope:...}` or `503` if capture failed; not full system readiness |
| `/` | Team 1 | Reference HTML/SVG dashboard; polls the twin and metrics every 200 ms |

Example snapshot entity (values illustrative):

```json
{"api_version":1,"intersection_id":"I-01","entities":{"car-2":{"entity_id":"car-2","session_id":"2e04f38a-0b10-4ce6-a8a1-2e1c012dfe01","last_seq":6,"state_seq":6,"pose":{"x":0.0,"y":-1.2,"yaw":1.57079632679,"speed":0.8,"decision":"PROCEED","reason":"car_a_clear","simulation":true},"sent_ts":1796070000.0,"connected":true,"stale":false,"state_age_s":0.05}}}
```

`pose` and `state_seq` can be null after a new session announces itself without state. `state_age_s` includes initial sender age and elapsed monotonic time; missing age is null. `connected` describes recent accepted communication, not a persistent socket. `stale` true means don't use pose for control. Event fields: `event_version`, `event_type` (`mobility.state`), `intersection_id`, `entity_id`, `session_id`, `seq`, `sent_ts`, `pose`, `event_id` (`entity_id:session_id:seq`). Consumers must deduplicate by event ID and preserve session ordering; polling may miss events if more than 256 arrive between polls. Snapshot is latest state, not a replay log. `metrics` includes `tx_attempt`, `ack_received`, `tx_error`, `retry`, `delivery_failed`, `rx_request`, `rx_result`, `applied` (accepted stream record, including routing-only), `invalid_request`, `transport_log`, `log_errors` when applicable, and fault-injection counter `ack_dropped_test` only in demo. Absent counters mean zero. JSONL includes inbound full valid message payloads and routing/retry results; not raw malformed bytes or packet capture.

## Handoff and acceptance with other teams

- Team 3: provide real twin client/endpoint and coordinate coordinate-frame conversion, entity IDs, session/version, and sole ownership of QLabs actor updates. `TwinStore(sink=callback)` calls a supplied adapter with each state event before local commit, must be bounded/idempotent using event_id; on exception retry is allowed. Or consume snapshot over HTTP. No Team 3 service code was present in the reviewed runtime folder.
- Team 2: agree event/polling rate, stale behavior, intersection geometry, and intersection decision ownership; use `/v1/traffic` as a first contract test. Replace toy policy with approved simulated traffic policy only after integration.
- Team 1: consume `/v1/twin` and indicate stale/disconnected states explicitly; replace reference UI with company dashboard. Confirm proxy and deployment path.
- Team 5: set static endpoints, synchronized clocks, health/readiness policy, retention, CI and run across separate lab hosts. Keep RPC and HTTP off the public internet until authenticated and secured.

## Sprint 3 priorities

Confirm these contracts, integrate actual teams' services, verify real lab and QLabs data flow, add durable/restart semantics where required, perform load/fault testing, add command validation/authorization if in scope, and produce deployment/handover evidence. A future transport for commands must not use latest-state supersession semantics. Do not enable physical actuation without an approved safety architecture and supervised lab validation.
