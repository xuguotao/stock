# Web Data Ops Route Modularization Design

## Goal

Reduce `src/web/backend/app.py` complexity by moving the first batch of data-ops and Mootdx API route registrations into focused router modules, without changing API paths, payloads, status codes, injected dependencies, or business behavior.

## Scope

This batch moves only:

- data-ops task configuration and manual-request endpoints;
- deprecated minute5/quote monitor, ops-scheduler, and daily-maintenance adapters;
- Mootdx monitor, catalog quality, daily quality, XDXR quality, and daily-gap request endpoints;
- research adjustment refresh audit endpoints.

All other routes remain in `app.py`. No runner, service, database, migration, or deployment behavior changes.

## Architecture

`app.py` remains the application factory and owns lifecycle setup plus all `app.state` dependency assembly. It mounts focused `APIRouter` instances after state initialization. Router handlers obtain injected services and repositories from `Request.app.state`; they do not construct ClickHouse clients.

The route modules are separated by API responsibility:

- `data_ops_routes.py` owns task listing/configuration, run-once/manual-request lookup, and deprecated data-ops compatibility endpoints.
- `mootdx_routes.py` owns Mootdx monitor and quality endpoints, including durable daily-gap manual requests.
- `research_adjustment_routes.py` owns refresh-audit list and detail endpoints.

A small shared module holds request models and compatibility helpers used by more than one router. It preserves existing Pydantic validation and the exact 410 `migration_target` response body.

## Compatibility and Error Handling

Existing endpoint methods and paths remain unchanged. Status mapping is retained: not-found service/repository records produce the same 404 detail, input validation continues to return the same FastAPI/Pydantic responses or explicit 400/422 responses, and deprecated adapters retain 410 with `deprecated`, `migration_target`, and `removal_condition` fields.

`create_app(...)` keeps its current signature and stores the same injected repository/service objects on `app.state`. The module-level lazy ASGI `app` remains available and can serve `/api/health`.

## Verification

Before moving handlers, focused API contract tests cover every requested endpoint family, including representative successful responses, 404/400/422 paths, and all deprecated 410 migration targets. After migration, run the data-ops, Mootdx, research-adjustment, deprecated-adapter, health/ASGI entrypoint tests and `git diff --check`.

## Operational Impact and Rollback

The change has no database writes beyond the existing test doubles, no schema/data changes, and no deployment or scheduler changes. Rollback is a normal Git revert of the implementation commit.
