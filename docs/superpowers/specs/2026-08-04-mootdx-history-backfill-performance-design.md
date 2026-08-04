# Mootdx History-Backfill Performance Design

## Goal

Improve the manual maximum-history backfill so healthy TDX endpoints and
connections are used efficiently, then measure its end-to-end behavior on an
isolated, reproducible 1,000-current-A-share run.

## Scope

- Reuse a source/client for the lifetime of a worker instead of creating one
  for every history page.
- Run 12 bounded workers against 12 distinct servers selected from the healthy
  pool. A worker only creates a replacement source after a failed request and
  rotates through the remaining pool for that replacement.
- Move daily-history writes to one bounded writer queue. The writer groups
  pages before inserting them; it records the matching per-symbol checkpoint
  only after the page batch has been accepted by ClickHouse.
- Add an opt-in table-name namespace for an isolated benchmark, including the
  run, frozen-member, progress, and daily-history tables. Production table
  names remain the defaults.
- Add a manual benchmark CLI that recreates only its explicit temporary table
  namespace, freezes the first 1,000 source members, runs with 12 workers, and
  reports duration, page rate, row rate, retry count, and terminal outcomes.

## Non-goals

- Do not alter the completed production history run or its tables.
- Do not automatically schedule benchmark or history jobs.
- Do not change the 800-row TDX page limit.

## Architecture

`WorkerSourcePool` owns one current source per worker slot.  Initial worker
slots are mapped to distinct healthy servers.  The source is reused for all
pages fetched by that worker.  On a page failure, the pool advances that worker
to the next server in the complete healthy pool and only then constructs a new
source.

Workers push validated pages and their candidate checkpoints into a bounded
queue.  A single `HistoryPageWriter` groups pending pages into bounded batches,
inserts all daily rows, and writes checkpoints afterwards.  Workers wait for
the writer acknowledgement before fetching the next page, so a saved
`next_start` never leads the durable daily rows.  The writer flushes before the
run is marked terminal.

Table names are supplied as a `HistoryBackfillTables` value object.  Default
names are the existing `mootdx_history_*` tables.  Benchmark names use the
fixed `mootdx_history_benchmark_*` prefix and are explicitly recreated by the
benchmark command.

## Failure and Recovery

- A failed source request leaves its page offset unchanged and rotates that
  worker to another health-pool endpoint.
- Writer failures fail the affected worker page without advancing its
  checkpoint.  The run is therefore resumable from the last acknowledged
  checkpoint.
- Recreating benchmark tables is limited to the four exact
  `mootdx_history_benchmark_*` names; it never uses a wildcard and never
  touches production history tables.

## Benchmark Contract

The benchmark command freezes exactly 1,000 current A-share members after
sorting the source list in its established order.  It uses `--workers 12` by
default and records the selected healthy-server pool in the temporary run
ledger.  A successful run must have 1,000 terminal progress rows, zero
`failed` rows, a final run status of `succeeded`, and matching progress/data row
counts per completed symbol.  The report includes elapsed seconds, rows,
pages, pages per second, rows per second, attempts, retries, and no-data count.

## Tests

Unit tests cover source reuse within a worker, failed-page server rotation,
distinct initial server assignment for twelve workers, writer acknowledgement
ordering, batch grouping, temporary-table namespace creation/recreation, and
benchmark CLI defaults.  The live 1,000-stock benchmark additionally verifies
the database acceptance criteria above.
