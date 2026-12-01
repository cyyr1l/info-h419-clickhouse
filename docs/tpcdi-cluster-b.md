# Cluster B — historical load (role 3)

This implementation targets the staging contracts merged in PR #12 and the
cluster B warehouse DDL merged in PR #11, using TPC-DI 1.1.0 sections 4.4.1,
4.4.2, 4.5.1, 4.5.4 and 4.5.15. It implements Batch 1 only. The earlier
`dimaccount_historical.sql` and `prototype_dimaccount.py` remain separate examples
which accept complete synthetic account states, not the raw staging used here.

## Files and run order

1. `etl/cluster_b_prepare_historical.sql` reconstructs raw patches, consolidates
   daily states and prepares typed prospects in reserved `_b_*` auxiliary tables.
2. `etl/dimcustomer_historical.sql` loads customer versions, tax lookups and
   latest-version demographics.
3. `etl/dimaccount_batch1.sql` intersects account and customer history intervals,
   resolves broker keys and writes the actual account history.
4. `etl/prospect_historical.sql` loads the Prospect snapshot, computes IsCustomer
   against completed active/current customers, and logs its inserted row count.
5. `etl/cluster_b_customer_alerts.sql` writes the prescribed customer alerts.
6. The Python runner validates keys, periods, lookup coverage and source counts.

Each transformation is SQL, executed inside ClickHouse. Python reads BatchDate
and audit metadata, sequences queries and checks the results. It does not parse
or transform the customer/prospect data. It reuses Cyril's stdlib HTTP client.
No changes to the shared staging loader, existing DDL or source data are needed.

## Development use on SF 10

ClickHouse must be running and the generated data must be in
`data/tpcdi/sf10/Batch1`. The user has already run the first two commands below:

```sh
python3 part2-tpcdi/scripts/load_staging_cluster_b.py --sf 10 --init
python3 part2-tpcdi/scripts/load_cluster_a.py --sf 10
```

First exercise the new SQL on isolated synthetic staging:

```sh
python3 part2-tpcdi/tests/test_cluster_b_historical.py
```

Then run the actual development historical load:

```sh
python3 part2-tpcdi/scripts/load_cluster_b.py --sf 10
```

Expected final line starts with `OK  cluster B historical load of SF 10`.
The real output counts must be established by this run, not copied from the
synthetic test. Source action counts and Prospect rows are checked against the
Batch 1 `*_audit.csv` files. Empty dates or other malformed input fail the load.

If an earlier development attempt left populated cluster B tables, inspect the
error before deliberately rerunning with `--rebuild`. This replaces only
DimCustomer, DimAccount and Prospect and their Batch 1 log messages. Rebuilding
is refused when a dependent trade/fact table has data or an incremental batch
is present, because replacing surrogate keys would break those references.
Use a separate development database in that case: run both existing loaders
with `--database <new_name>` first, and pass the same option to this loader.

This helper is NOT the benchmark orchestrator. It creates/recreates the cluster B
DW tables for development and reports uncalibrated elapsed times. Benchmark
initialization must create tables separately, and the timed phase must execute
only the transformation steps, include auxiliary work and prescribed messages,
and use the team's `timing.py` and validation/PCR conventions. Do not use this
script's development timings as measured benchmark results.

## Source-to-target rules

Cyril's `stg_CustomerMgmt` has one Action per row: ActionSeq, ActionType, ActionTS,
raw nullable customer fields and raw account fields. It deliberately rejects
multiple occurrences of the same XML field within one Action. A different
source format supporting several account children per Action would need a
separate child staging table before using this SQL.

| Target | Source / transformation |
| --- | --- |
| DimCustomer.CustomerID | C_ID, converted to UInt64 |
| TaxID, names, DOB, Tier, address, emails | Corresponding C_* fields, carried forward field by field across customer actions |
| Gender | Uppercase M/F retained, all other values including missing or explicitly empty mapped to U |
| Phone1–3 | Accumulate each phone component independently, then build +country (area) local, (area) local or local and append extension verbatim |
| NationalTaxRateDesc / NationalTaxRate | C_NAT_TX_ID joined to TaxRate.TX_ID, taking TX_NAME / TX_RATE |
| LocalTaxRateDesc / LocalTaxRate | C_LCL_TX_ID joined to TaxRate.TX_ID, taking TX_NAME / TX_RATE |
| AgencyID, CreditRating, NetWorth, MarketingNameplate | Stage Prospect data matched on uppercase first/last names, address lines and postal code, only for the current customer version |
| Status | Exact StatusType names Active / Inactive, never uppercase ACTIVE / INACTIVE |
| History columns | Unique surrogate per version, BatchID 1, daily EffectiveDate, next version's start as EndDate, last end 9999-12-31 |
| DimAccount.AccountID, AccountDesc, TaxStatus | CA_ID, accumulated CA_NAME and CA_TAX_ST from account actions |
| SK_BrokerID | Accumulated CA_B_ID joined to static DimBroker.BrokerID |
| SK_CustomerID | Accumulated parent C_ID joined to every intersecting DimCustomer version |
| Account EffectiveDate / EndDate | Intersection of own-account interval and referenced customer interval |
| Account Status | Inactive after CLOSEACCT or when referenced customer is Inactive |
| Prospect source attributes | Typed stg_Prospect columns without trimming or changing their case |
| Prospect date keys | DimDate.SK_DateID for BatchDate.txt, for both RecordDate and UpdateDate |
| Prospect.IsCustomer | Match to an Active, current DimCustomer after processing all customer events |
| Prospect.MarketingNameplate | Applicable tags in spec order: HighValue, Expenses, Boomer, MoneyAlert, Spender, Inherited, joined by +, NULL for no tags |

XML NULL means absent and is skipped during patch reconstruction. XML empty
string means explicitly cleared and becomes SQL NULL. `argMaxIf(tuple(value),
(EventTS, ActionSeq), isNotNull(raw_field))` preserves explicit clears and breaks
timestamp ties by original file order. Daily consolidation occurs AFTER all
fields are reconstructed, so different updates on one day are accumulated.
NEW/UPDCUST/INACT create customer states. Account-only actions do not.

Every customer version boundary splits the history of all existing accounts,
including closed ones, to keep each account interval wholly inside its referenced
customer version. Closing an account changes its status but retains its history.
There is no one-day subtraction from EndDate: all intervals are half-open.

Prospect matching treats a missing optional AddressLine2 like an empty one but
never strips spaces from any string. To avoid arbitrary matching or multiplied
customer rows, the runner rejects duplicate normalized Prospect identity keys
and reports the issue for review. This is a deliberate conservative precondition,
not a general resolution policy supplied by the TPC-DI specification.

Demographics are applied only to the latest customer version, following the
historical-enrichment rationale in 4.5.4.3. No contemporary Prospect information
is applied retroactively to older versions. Required source fields and numeric
conversion errors are rejected instead of silently replaced by defaults.

The Batch 1 customer alerts are evaluated once per NEW action in
stg_CustomerMgmt, using the original C_TIER and C_DOB. They are not repeated
for daily customer versions, inherited errors, INACT or UPDCUST actions.
A missing or invalid NEW tier creates one alert. Alert type is `Alert`; texts
and MessageData prefixes are exactly `Invalid customer tier` /
`C_ID = ..., C_TIER = ...` and `DOB out of range` / `C_ID = ..., C_DOB = ...`.
DOB is compared with BatchDate and BatchDate minus 100 calendar years.
Invalid business values are retained in customer history.

PR #14 review targets on SF 10 (BatchDate 2017-07-07): 792 tier alerts,
35 DOB alerts, and zero NULL genders. These results were verified on ClickHouse 26.8.24.9 on 1 December 2026.
The corrected synthetic integration tests also passed on that version.
The gender check uses ifNull(Gender, '') so NULL cannot silently escape it.

## Validation and limitations

The integration test passes on embedded ClickHouse 26.11.1.1 and Docker ClickHouse 26.8.24.9. It executes
these SQL files and checks explicitly enumerated expected rows for:

- missing vs empty fields, phone variants and timestamp ties;
- two partial customer changes on the same day and one resulting version;
- no demographics in older customer versions, case-insensitive prospect matches;
- a customer-only change propagating to accounts and a closed account staying closed;
- exact periods, exact alerts, DOB boundary, nameplate ordering, NULL nameplate;
- ambiguous-match rejection and reload/downstream protection.

The CLI is also exercised against the embedded engine with generated test audit
metadata. The normal test command uses the user's pinned Docker server over
HTTP and needs no Python packages. `--embedded` is an optional contributor mode
requiring chDB. The real SF 10 historical load also passed all development checks on
Docker ClickHouse 26.8.24.9 on 23 November 2026:

| Table | Rows |
| --- | ---: |
| DimCustomer | 21,790 |
| DimAccount | 56,192 |
| Prospect | 49,940 |

Elapsed time was 4.18 seconds, for development only.
The complete official Appendix A audit remains pending.

Before benchmark integration, compare real source/target fields and run Paula's
complete audit for cluster B. This package does not implement Batch 2/3 customer,
account or Prospect transformations, crash recovery, concurrent writers or the
benchmark phase controller. Do not run two cluster B loaders against one
database at the same time. Auxiliary `_b_*` tables are retained for inspection
and must be included in normal benchmark initialization/reset.

ClickHouse aggregate-function reference:
https://clickhouse.com/docs/sql-reference/aggregate-functions/reference/argmax
