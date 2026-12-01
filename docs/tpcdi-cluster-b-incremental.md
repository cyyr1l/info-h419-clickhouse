# Cluster B incremental updates (role 3)

Implements Customer.txt and Account.txt CDC, customer-driven account versions,
and Prospect updates for Batch2 and Batch3. Requires corrected PR #14 (e896d80)
and the shared staging/reference schemas. The old `dimaccount_incremental.sql`
remains the synthetic prototype; the real file is `dimaccount_batch_incremental.sql`.

## Verification status (1 December 2026)

- Passed locally on embedded ClickHouse 26.11.1.1: real SQL through historical load,
  Batch2 and Batch3, expected values, full-snapshot clearing, last CDC_DSN wins,
  one version per day, new customers/accounts, missing gender -> U, customer-only
  account cascades, Prospect-only demographic changes, and unchanged customers.
- Passed: surrogate-key preservation and old attributes/BatchIDs unchanged,
  expired/current intervals, account/customer interval containment, Prospect
  insert/update counts and the distinction between record and update dates.
- Passed: replay and batch-order rejection, bad lookup leaves published targets
  unchanged, injected candidate failure leaves published targets unchanged, and
  interrupted-publication marker blocks an automatic retry.
- The production CDC CSV reader was exercised locally with all 33 customer / 8
  account fields, empty fields becoming NULL and spaces preserved.
- **Not yet verified:** the pinned Docker version 26.8.24.9, real SF 10 Batch2/3,
  real Cluster C after these updates, complete Appendix A, and the timed
  orchestrator. Run the tests below before claiming any of these passed.

## First check: isolated synthetic integration

From the repository containing corrected PR #14:

```bash
python3 part2-tpcdi/tests/test_cluster_b_incremental.py
```

Uses the running Docker ClickHouse over HTTP (default password `infoh419`). It
creates a unique `tpcdi_b_incremental_*` database, removes it on success and keeps
it on failure. It does not change `tpcdi_sf10`. No extra Python packages required.
Optional contributor-only embedded test: `--embedded` (requires chDB).

## Real SF 10 integration with Cluster C

Integrate the latest main (the supplied snapshot was 2aa4162), including Cluster C
incremental SQL, into the incremental branch first. Keep historical PR #14 focused
on its own fixes. Data must already be under `data/tpcdi/sf10/Batch1`, `Batch2`,
`Batch3` and mounted into ClickHouse as in the repository's Docker Compose file.

```bash
python3 part2-tpcdi/tests/test_cluster_b_pipeline.py --sf 10
```

Creates a unique `tpcdi_bc_pipeline_*` database and runs:

1. Cluster A historical loader, Cluster B Batch1 staging and corrected historical load.
2. Cluster C historical load against these real dimensions.
3. Cluster B then Cluster C Batch2, followed by Cluster B then Cluster C Batch3.
4. Cluster B source/candidate checks and Cluster C's correctness checks. Assertions
   beginning `some ...` are excluded because they depend on its old stand-in key
   formula/forced fixture changes, rather than a correctness rule.

Success drops the isolated database (or pass `--keep`). Failure keeps it for
inspection and stops downstream execution. This does not run FactWatches,
FactMarketHistory or the complete Appendix A/PCR protocol. It is not a benchmark.

## Development runner and shared pipeline order

For an existing development database that has successfully completed Batch1:

```bash
python3 part2-tpcdi/scripts/load_cluster_b_incremental.py --sf 10 --batch 2
python3 part2-tpcdi/scripts/load_cluster_b_incremental.py --sf 10 --batch 3
```

Run Cluster C **after B for each batch**, before proceeding to the next batch.
The isolated pipeline test does this automatically. `--database` selects another
existing database. `--skip-staging` uses caller-prepared staging for the current
batch. Both raw source files and Prospect must correspond to that batch.

The API for a caller with exclusive database access is:

```python
import load_cluster_b_incremental as b
b.load(client, database, batch, batch_date, audit_values_for_this_batch)
```

The client provides the team's `query(sql, database, params=None, data=None)`
interface. The timed orchestrator should wrap its query client to attach the
step's `query_id` to every query and own the timing context. This development
runner itself does not emit benchmark result files or validation/PCR messages.

Initialize `ddl/staging_cluster_b_incremental.sql` and the `_bi_runs` auxiliary
ledger (see `init()` in the runner) during initialization, before a measured run.
No extra columns are introduced into DW tables.

| Order | File / operation | Parameters |
|---|---|---|
| 1 | Preflight: preceding batch, date and ledger | batch, batch_date |
| 2 | `staging_cluster_b_incremental.sql`, then existing `staging_prospect.sql` | batch_dir |
| 3 | Source contracts and supplied DIGen metadata counters | batch_date |
| 4 | `cluster_b_prepare_incremental.sql`, then prepared checks | batch, batch_date |
| 5 | `dimcustomer_batch_incremental.sql` | batch, batch_date |
| 6 | `dimaccount_batch_incremental.sql` | batch, batch_date |
| 7 | `prospect_incremental.sql`, then all candidate checks | batch, batch_date |
| 8 | STARTED ledger marker, `cluster_b_publish_incremental.sql` | batch, batch_date |
| 9 | `cluster_b_incremental_messages.sql`, COMPLETED marker | batch, batch_date |
| 10 | Cluster C steps, remaining clusters and shared validation | team's protocol |

`batch_dir` is relative to ClickHouse user_files, e.g. `data/tpcdi/sf10/Batch2`.
`batch` is UInt32; `batch_date` is a YYYY-MM-DD String. Names `_bi_*` are reserved.

## Transformation choices

- Customer/Account CDC records are complete snapshots. Highest CDC_DSN per key
  wins, including NULL values. Empty fields clear prior values; no XML carry-forward.
  I followed by U in one batch creates one final daily row. Invalid CDC/key/lookup
  contracts fail before publication.
- New surrogate keys are above the old maximum. Prior keys, contents, EffectiveDate
  and BatchID survive. Only the prior current row's IsCurrent/EndDate close. EndDate
  is exclusive, at BatchDate; the new row starts on that date.
- Every customer version change generates a new version of all its current accounts.
  A direct Account.txt update and customer change produce one consolidated account
  row. Inactive customers force associated current accounts to Inactive.
- Prospect is upserted by AgencyID; records absent from a later input remain.
  RecordDate follows each input occurrence. UpdateDate changes only for a new
  AgencyID or changed source attribute, not an IsCustomer-only change.
- Demographics come from the latest retained Prospect row for each AgencyID,
  matched on the five uppercased identity fields (NULL AddressLine2 like empty).
  Ambiguous matches are rejected. Current customers whose demographic attributes
  change get a version even without Customer.txt CDC, so old history stays intact.
  No match clears enrichment. IsCustomer is recomputed against active/current
  customers after these changes. Nameplate tag order follows the specification.
- Incremental alerts are emitted once per input Customer.txt CDC record, for both
  I and U, before daily consolidation. They are not emitted per generated SCD2
  version. This differs from historical XML's NEW-only alert rule. The real SF 10
  Batch2 source confirms 2 invalid inserted tiers plus 1 invalid updated tier,
  matching C_TIER_INV = 3. Supplied C_TIER_INV and C_DOB_TO + C_DOB_TY counters
  are checked before publication. Source insert counters C_NEW/CA_ADDACCT still
  count I only. Prospect emits Source rows / Inserted rows / Updated rows.


## Publication and recovery boundaries

Single writer only. All three replacement tables are built and validated before
any published target changes. Each EXCHANGE is atomic; the three EXCHANGEs are
**not a transaction**. Readers can observe intermediate cross-table combinations
while publication runs. Schedule downstream consumers only after successful return.

The previous tables remain under `_bi_customer_next`, `_bi_account_next` and
`_bi_prospect_next` after success. A STARTED marker without COMPLETED blocks later
calls, including a retry after a network error, partial publication or message
failure. Stop the pipeline, inspect which EXCHANGEs completed, and restore one
consistent pre-batch database snapshot before retrying. Do not remove the marker
as a substitute for recovery. There is no automatic cross-table rollback.

Failures during staging, preparation or candidate validation leave DW targets
unchanged and can be retried after correcting the cause. Successful batches cannot
be replayed. Keep raw data and test/benchmark outputs outside Git as configured.

## Observed SF 10 Batch2 DOB audit discrepancy

Source inspection on the team's SF 10 files found an earliest DOB of 1917-10-27
(CustomerID 15311, I) and one future DOB of 2042-11-12 (15314, I). BatchDate is
2017-07-08, so the 100-year cutoff is 1917-07-08. The earliest DOB is after the
cutoff and does not qualify as too old. The source therefore gives 1 DOB alert,
but C_DOB_TO=1 and C_DOB_TY=1 request 2. The generator's reason is not yet known.
Do not change source dates or invent an alert to match this counter.

The development runner and normal integration test still reject this mismatch.
To investigate other pipeline behavior while the team reviews it:

```bash
python3 part2-tpcdi/tests/test_cluster_b_pipeline.py --sf 10 --diagnose-dob-audit
```

This explicit option is only exposed on the isolated test. DOB alert SQL remains
unchanged. Disagreements are printed, other checks still fail normally, and the
test database is retained. A run with disagreements reports DIAGNOSTIC COMPLETED,
not SUCCESS or an official audit pass. The option is not a benchmark exemption.
Share the observed source dates and audit counters with the protocol/audit owners.
