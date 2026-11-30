# Audit, validation and DImessages (role 4, cluster D)

Ports of the TPC-DI v1.1.0 appendices to ClickHouse 26.8, plus the `Audit` loader.
The original SQL comes from github.com/shannon-barrow/databricks-tpc-di
(`src/incremental_batches/audit_validation/Appendix_v1.1.0`).

| File | What it does | When the orchestrator runs it |
|---|---|---|
| `../../ddl/dimessages_audit.sql` | Creates `DImessages` and `Audit` | Once, with the rest of the DW DDL |
| `load_audit.py` | Loads every `*_audit.csv` from the DIGen output into `Audit` (standard library only: `python3 part2-tpcdi/scripts/audit/load_audit.py --sf 10`) | Once, before the audit (it truncates `Audit` first) |
| `validation.sql` | Appendix B: 24 `Validation` messages + the Phase Complete Record (PCR) | At the end of every batch, **including batch 0** (empty DW, before Batch1) |
| `visibility_1.sql`, `visibility_2.sql` | Appendix C: row counts during a load | Periodically while a batch loads |
| `audit.sql` | Appendix A: 130 tests in one `SELECT` that returns `(Test, Batch, Result, Description)`. Every row should say `OK` | After each batch and its `validation.sql`, with `--param_upto` = that batch (1, 2, 3) |

## Rules the rest of the pipeline must follow

- **Batch 0.** The audit expects BatchIDs 0, 1, 2 and 3 in `DImessages`. Run `validation.sql` once on the empty DW before Batch1 (`max(BatchID)` of an empty table is 0).
- **Status message first.** At the start of each batch, insert a `Status` message with the new BatchID, because the queries take `max(BatchID)` from `DImessages`.
  ```sql
  INSERT INTO DImessages SELECT now64(3), 1, 'Orchestrator', 'Batch started', 'Status', NULL;
  ```
- **One statement per query.** Each file is a single `INSERT … SELECT` (plus the PCR in `validation.sql`). The audit pairs `Row count` with `Row count joined` by identical `MessageDateAndTime`, and `now64(3)` is only constant inside one statement. Do not split them.
- **Alert texts.** The audit counts alerts by exact `MessageText`: `DOB out of range`, `Invalid customer tier` (DimCustomer), `Invalid trade commission`, `Invalid trade fee` (DimTrade). Use `MessageType = 'Alert'`.
- **Dates.** Use `Date32`, not `Date`: ClickHouse `Date` starts in 1970, and TPC-DI dates start in 1950 (Batch1 `FirstDay` = 1950-01-01, `DimBroker.EffectiveDate` = 1950-01-01).
- **Column names are case-sensitive in ClickHouse**, e.g. `SK_DateID_DateRemoved` (the original Appendix B writes `SK_DATEID_DATEREMOVED`).

## Changes from the original SQL

- `CURRENT_TIMESTAMP` → `now64(3)` (0.1 s precision required).
- `x join y on 1=1` → `CROSS JOIN`; `FROM DUMMY TABLE` removed.
- `UNION` → `UNION ALL` (each row has a different source/text, so the result is the same).
- `count(*)` → `toString(count())`, since `MessageData` is a string.
- Correlated scalar subqueries (`(SELECT count() ... WHERE BatchID = a.BatchID)`) return NULL instead of 0 in ClickHouse 26.8 when nothing matches, so they are wrapped in `coalesce(..., 0)`. The Appendix A port does not use them (see below).
- `SETTINGS final = 1`, so `DimTrade` (ReplacingMergeTree) is counted after deduplication. Tested: without it, a trade with two versions is counted twice.

## Appendix A (`audit.sql`)

```bash
# upto = the last batch loaded: 1 after the historical load, 2 after IU1, 3 after IU2
docker exec -i infoh419-clickhouse clickhouse client --password infoh419 -d tpcdi_sf10 --param_upto=1 --multiquery < part2-tpcdi/scripts/audit/audit.sql
```

It needs every DW table (`FactWatches` is in `ddl/cluster_d.sql`), and the `DImessages` of batches 0 to `upto`.
Same 130 tests as the original, with the same names and messages. With `upto = 3` it is exactly the original audit,
which the spec runs once, at the end. Changes from the original, on top of the ones above:

- **Parameter `upto`** (the original always uses 3): the per-batch tests only look at batches `<= upto`, the
  `... batches` tests expect `upto` batches (`upto + 1` in DImessages, with batch 0), and the DimTrade totals
  (canceled trades, commission and charge alerts) only add the Audit values of batches `<= upto`.
- **No correlated subqueries.** The tests that loop over the batches (`select distinct BatchID ... from Audit a`) join a
  `batches` CTE with per-batch values: `audit_b` (one column per Audit attribute, NULL when the attribute is missing,
  like the original scalar subquery) and `msg_b` (one column per `Validation` message). Per-batch counts are wrapped in
  `coalesce(..., 0)`.
- Lookups like `(select DateValue from DimDate where SK_DateID = x)` become a join with `DimDate`.
- Non-equality conditions of an `INNER JOIN` are moved to `WHERE` (same result for an inner join).
- `SETTINGS join_use_nulls = 1`, so a missing value gives NULL and the test says `Mismatch`, as in the original.
- Kept as in the original, even where it looks odd: `DimCompany row count` uses `<=`, `DimAccount row count` for Batch1
  uses a strict `>`, and `DimAccount inactive customers` can never fail (`having count(*) < 1`).

Bao Anh's `cluster_a_audit_tests.py` (35 tests on the cluster A tables, 35/35 OK at SF 10 on PR #12) was the starting point.

## Tests

```bash
part2-tpcdi/tests/audit/run_tests.sh                     # uses "clickhouse client"
part2-tpcdi/tests/audit/run_tests.sh "docker exec -i infoh419-clickhouse clickhouse client --password infoh419"
```
It creates a throwaway database `role4_test` with stub DW tables (only the key columns), runs batch 0 and a toy Batch1, checks 20 expected values, then drops the database. `load_audit.py` was also tested on the real DIGen SF 10 audit files: 1,402 rows (1,344 in Batch1, 29 in Batch2, 29 in Batch3), the same number as in the files, and a reload does not duplicate them.

`tests/audit/appendix_a/difftest.py` checks `audit.sql` (with `upto = 3`) against the original Appendix A. It generates
random DW data with injected faults, runs the original SQL on DuckDB and the port on ClickHouse (chdb), and compares the
result of every test. 80 random databases gave identical results.
```bash
pip install chdb duckdb
python3 part2-tpcdi/tests/audit/appendix_a/difftest.py part2-tpcdi <original tpcdi_audit.sql> part2-tpcdi/scripts/audit/audit.sql 240
```
The original is `src/incremental_batches/audit_validation/Appendix_v1.1.0/AppendixA/tpcdi_audit.sql` of databricks-tpc-di.
The generator never writes two DimTrade rows with the same TradeID: ClickHouse merges them (ReplacingMergeTree + `final = 1`).
