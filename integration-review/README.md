# Integration repair kit — 2026-12-13

This is an additive repair kit for use in an authorized local class checkout, not a replacement application. The existing standalone sprint folders are unchanged. Only newly authored fixes and tests are included; no class repository source, logs, infrastructure details or credentials are copied.

## Migration repair (choose exactly one)

Check the actual revision heads in the class checkout with `cd backend && python -m alembic heads`.

* Main-only: if heads are `0003_mobility` and `0004_traffic_signal_state`, copy the file from `migrations/main-only/` to the class checkout's `backend/alembic/versions/`. This fixes migration topology only; it does not implement the Digital Twin.
* Integrated: after bringing the real twin/dashboard integration and current traffic work together, if heads are `0004_merge_mobility_twin` and `0004_traffic_signal_state`, copy the file from `migrations/full-stack/` to the same destination.
* Do not apply both alternatives. If the main-only fix has already shipped or the heads differ, inspect the new heads and generate a new merge revision using `python -m alembic merge -m "join actual migration heads" <head1> <head2>`. Do not rewrite a previously applied migration. Coordinate with Platform/DevOps.

From the class checkout's backend directory, in the project's Python environment, validate `python -m alembic heads`, then `python -m alembic upgrade head` against a fresh disposable database and a disposable copy of the previous schema. Never downgrade the production database for a test. Check generated API docs/types and the full backend/frontend suite before deployment.

## Regression tests

Copy `tests/test_migration_single_head.py` to `backend/tests/contract/` and run `python -m pytest tests/contract/test_migration_single_head.py -q` from backend. Keep this test in CI to prevent recurrence.

Copy `tests/test_team4_company_integration.py` to `backend/tests/teams/` **after** merging the traffic and real twin implementations. From backend, run `python -m pytest tests/teams/test_team4_company_integration.py -v`. It exercises actual HTTP ingestion, latest telemetry, twin snapshot, traffic source identity, zone counts and stale-sample handling using the existing isolated fixtures. It intentionally fails on an incomplete integration. This is a synthetic software test; no hardware actuation is involved.

## Validation scope

Independently reproduced the multiple-head failure in Alembic using the observed revision IDs and parent relationships, with no-op fixture migrations and SQLite. Both alternative merge revisions were validated for single-head resolution, upgrade from a previous head, downgrade to base and fresh upgrade. This is a revision-graph test, not an execution of the original migration DDL or private application suite. The new company integration test must still be run in the authorized class checkout.

A successful mobility ingestion response alone is insufficient proof that the twin updated. Recheck downstream identity and state, measure successful handoffs separately from stored samples, and report replay versus real telemetry distinctly. Live QLabs, coordinate-frame calibration, production migration, and full-load latency remain separate acceptance checks.
