# Benchmark protocol: Part II (TPC-DI on ClickHouse)

**Status:** draft, 6 Nov · **Owner:** ② Benchmark & Measurement
**Source:** TPC-DI v1.1.0 specification (https://www.tpc.org/TPC_Documents_Current_Versions/pdf/TPC-DI_v1.1.0.pdf), mainly Clause 7 "Execution Rules & Metrics" (pp. 84–90). The § numbers below refer to the spec.

Our results are *derived from TPC-DI*, not official TPC results. Every deviation from the spec is listed in section 7.

## 1. System under test
- **Machine and software:** the same as in Part I (`docs/benchmark-protocol.md`, section 1): ②'s desktop, WSL2 with 24 GB and 16 CPUs, Docker Desktop, ClickHouse 26.8.24.9. The rules during runs are also the same: only `infoh419-clickhouse` running, AC power, power mode "Best performance", other apps closed, Windows Update paused.
- **Data generator:** DIGen 1.1.0 from the TPC-DI tools. The spec requires the DIGen version to match the spec version (§6.2.3), here both 1.1.0. It needs Java SE 7 or later (§6.2.6); we run it on Java 8 in ①'s Docker image.
- **DI system:** our own, decided on 6 Nov. A Python orchestrator runs SQL files in ClickHouse (ELT), on the same machine.

### 1.1 Clock
§0.3 asks for calibrated measuring equipment. On this machine, every clock of the WSL2 VM runs about 8% fast against the Windows clock. We read Windows time with `[DateTimeOffset]::UtcNow` and compared, on 6 Nov:

| Clocksource of the VM | Monotonic / Windows | Cost of one clock read |
|---|---|---|
| `tsc` (default) | 1.084 | ~60 ns |
| `hyperv_clocksource_tsc_page` | 1.083 | – |
| `hyperv_clocksource_msr` | 1.079 | ~1 µs |
| `acpi_pm` | 1.088 | ~1.8 µs |

- We measured the same factor on 26 Oct (1.084), so Part I's durations are about 8% too long (Part I report, section 4.1).
- All four clocksources drift, so the cause is outside the VM (the Hyper-V time base; a BIOS clock setting is only a guess). It cannot be fixed from WSL. We keep `tsc`, the fastest to read.
- `CLOCK_REALTIME` is pulled back to Windows time by Hyper-V time sync: over one minute it moved 55.73 s while Windows moved 55.74 s. The pull-back happens in steps, though. Once, right after a clocksource switch, it fell 1.9 s behind within 5 s.
- **Consequences:**
  - The official phase times (section 4.1) come from ClickHouse timestamps (`now64()`, which reads the realtime clock). So they follow Windows time, up to the size of one step. On 3 Dec the steps were 2.72 s, so the main phase times come from the monotonic clock instead (section 4.1).
  - Our step durations (section 4.2) use `time.perf_counter()`, which is monotonic and never steps, divided by the drift factor. The run script measures this factor against the Windows clock before and after every run (60 s each) and stores both values in `environment.json`.
  - ClickHouse's `query_duration_ms` is monotonic as well. Divide it by the same factor before comparing it with wall times.
- **1 Dec: the drift has gone.** Windows had updated itself to 11 Pro 26H2 (build 26300.9974; Part I ran on 25H2, build 26200), last restarted on 29 Nov.
  - The factor measured over 60 s was 0.9985. The 10 s measurements of the day's pipeline runs gave 0.997 to 1.001.
  - We do not know whether the update fixed it. The runs keep measuring and applying the factor, so nothing changes in the method.
  - ClickHouse's memory limit is dynamic (`memory_worker_dynamic_hard_limit = 1`): 18.9 GiB on 1 Dec, 19.3 GiB on 24 Oct.
- **2 Dec: the drift is back** after a restart of the machine (same Windows build). The runs of the day measured 1.075 and 1.071 (SF 10), then 1.071 and 1.089 (SF 100), before and after each run.
  - So the drift depends on the boot, not on the Windows version. Measuring the factor in every run is required, not optional.
- **3 Dec (campaign night): the realtime clock steps by 2.72 s.**
  - The factor was 1.0999 in all 40 measurements of the campaign, within ±0.00004 over 65 minutes.
  - We compared the start times of consecutive steps (realtime) with their durations (`perf_counter`). The realtime clock is pulled back by exactly 2.72 s every 13 to 34 s.
  - A phase time read from two `now64()` timestamps is therefore off by up to one step. EI1 came out as −0.6 s and −0.8 s in two SF 10 runs, and 22 of the 60 phase checks of section 4.2 failed (SF 10: 7, SF 20: 2, SF 50: 4, SF 100: 9).
  - Long phases average the steps out: at SF 100 the median EH is 146.1 s official and 145.3 s monotonic.
  - Decision: the main phase times come from the monotonic clock (section 4.1).
  - After the next restart (3 Dec, 11:20) the factor was 1.068: it changes with every boot.

## 2. Scale factors
- **DIGen:** `java -jar DIGen.jar -sf <SF> -o data/tpcdi/sf<SF>`, with SF ≥ 3. It writes `Batch1/`, `Batch2/`, `Batch3/` and `digen_report.txt`.
  - The row counts per batch in `digen_report.txt` feed the metric (§6.3). The file must not be modified.
  - Generation is not timed (§1.2.2.1.1), but we record its time and the size of the files.
- **Limits from the spec:** each incremental update phase must take at most 3600 s (§7.2.1.1.1, §7.2.2). All batches of a run use the same SF (§7.2.1.1.3).
- **Reference SF:** the largest SF that meets all of these:
  1. the raw files and the database fit on disk;
  2. a full run passes the audit, except for failures that come from the generated data itself (each one explained);
  3. both incremental phases stay under 3600 s;
  4. the historical load is short enough for 5 runs per SF (section 4.5).

  Roadmap: try SF 100 at the end of week 7 (historical load only), and decide by Sun 6 Dec.
- **Decided on 1 Dec: reference SF 100, series SF 10, 20, 50, 100.**
  - SF 100 meets the criteria in the trial below: 61 GB left on disk, EH about 3 min, at most 7.6 GiB per query.
  - Its audit failures that remain once every incremental is written come from the generated data (trial of 1 Dec).
  - SF 200 was not tried: it needs about 40 GB more disk than D: has, and DimTrade would need about 15 GiB of the 19.3 GiB limit.
- **SF 100 trial (17 Nov), historical load only.** The machine was in use at the same time, so the times are rough.
  - Steps that existed:
    - cluster A and the cluster B staging;
    - cluster C, with a stand-in DimAccount;
    - FactMarketHistory from Paula's branch (role4/tpcdi-audit).
  - All checks pass at SF 100: cluster A's, the cluster B staging counts, cluster C's 19, and 4 FactMarketHistory audit tests.
  - DIGen took 83 s and wrote 9.6 GiB of raw files. After the load, the database takes 6.8 GiB, staging tables included.
  - The run took 353 s. FactMarketHistory alone took 257 s and peaked at 18.3 GiB, just under ClickHouse's 19.3 GiB limit.
    - Cause: the join optimizer (`query_plan_join_swap_table = 'auto'`) put the 54.5 M DailyMarket rows on the build side of the hash joins (`JoinBuildTableRowCount` 223 M).
    - Those joins then switched to grace join and spilled 10.8 GB to disk.
  - With `query_plan_join_swap_table = false`, the query took 44 s and 5.8 GiB, with the same result.
    - The largest query is then DimTrade (7.6 GiB).
    - The run would take about 140 s.
  - Rule: when a query joins a large CTE with small dimensions, check `JoinBuildTableRowCount` in `system.query_log`. If the large side was built, set `query_plan_join_swap_table = false`.
  - So SF 100 fits on disk, in memory and in time. Still to check: clusters B and D in full, and the incremental phases.
  - DimTrade's memory grows with the SF (0.9 GiB at SF 10). At SF 200 it would take about 15 GiB, so it is the next limit.
- **SF 100 full-pipeline trial (1 Dec).**
  - Setup: Cyril's orchestrator (PR #16) with PR #14 merged locally, `--no-cold-reset`, FactWatches added after FactMarketHistory. The machine was in use; the other containers were stopped.
  - Init → HL → IU1 → IU2 ran without a failed step: EH 180.8 s, EI1 3.9 s, EI2 2.6 s, about 4 min in all. The incremental updates of clusters B and D are not written yet.
  - Slowest HL steps: FactMarketHistory 42 s plus its staging 36 s, DimTrade 22 s, FactWatches 16 s plus its staging 18 s, CustomerMgmt.xml (Python) 15 s.
  - Peak memory per query: DimTrade 7.6 GiB, FactMarketHistory 5.9 GiB, FactWatches 4.1 GiB. WSL used at most 10.3 GB. The database takes 6.3 GiB.
  - Disk on 1 Dec: WSL (`D:\WSL`) and Docker (`D:\Docker`) are both on D:, which has 61 GB free. SF 200 would need about 40 GB more, so it was not tried.
  - Audit: 232/258 OK. 22 failures are the same as at SF 10 (missing incrementals, PR #14's alert counts). 4 more appear only at SF 100:
    - 'DimCustomer age range alerts', batch 3: Batch3's audit expects 6 DOB alerts, but no DOB of the source breaks the rule. DIGen's counter is wrong (see the DOB check below).
    - 'DimCustomer row count', batch 1: 217,898 rows for a minimum of 217,900 (C_NEW + C_INACT + C_UPDCUST).
      - Two customers have two actions on the same day: C_ID 873 has NEW and UPDCUST, C_ID 17988 has UPDCUST and INACT.
      - Daily consolidation (§4.4.1.5, audit test 'DimCustomer consolidation') merges each pair into one version.
      - So on this data these two audit tests cannot both pass.
    - 'FactWatches row count' and 'FactWatches active watches', batch 1: 12,271 of the 24,014,048 watches find no DimSecurity version valid on their placed date, so they are dropped.
      - 11,648 are placed 1 to 110 days before the security's first FINWIRE record.
      - 623 are on 203 symbols that do not appear in FINWIRE at all.
      - At SF 10 there are none.
      - The incremental batches have watches on these symbols too (209 ACTV in Batch2, 221 ACTV and 1 CNCL in Batch3), so with the FactWatches incremental (2 Dec) both tests fail for batches 1, 2 and 3.
  - So at SF 100, criterion 2 cannot be met to the letter: the generated data itself breaks 'DimCustomer row count', the 623 watches and the DOB counters.
- **SF 20 and SF 50 (first full runs in the campaign of 3 Dec)**, checked against the raw files and the databases of the last runs:
  - 'FactWatches row count' (batch 1) and 'FactWatches active watches' (batches 1–3): 22 watches at SF 20 and 991 at SF 50 are placed before the first FINWIRE record of their security, so no DimSecurity version is valid on their placed date.
    - FactWatches has exactly that many rows fewer than WH_ACTIVE of batch 1.
    - No watch of any batch is on a symbol missing from FINWIRE, so the row counts of batches 2 and 3 pass. The active-watch test compares cumulative totals, so it carries the batch 1 difference.
    - Using another DimSecurity version would break the audit test 'FactWatches SK_SecurityID' (EffectiveDate ≤ placed date ≤ EndDate).
  - 'DimCustomer row count' (batch 1) at SF 50: 108,949 rows for a minimum of 108,950. C_ID 442 has NEW and INACT on the same day, and the daily consolidation merges them, as at SF 100.
  - At SF 10 none of this happens (0 such watches, no same-day actions).
- **Audit failures per SF, all caused by the data:** SF 10: 1 (DOB batch 2); SF 20: 4 (FactWatches); SF 50: 7 (DOB batches 2–3, DimCustomer row count, FactWatches); SF 100: 9 (the same, plus the FactWatches row counts of batches 2–3).
- **DOB counters of Batch2 and Batch3 (checked 2 Dec).** The audit test 'DimCustomer age range alerts' compares the 'DOB out of range' alerts with C_DOB_TO + C_DOB_TY. The rule (§4.6.4.5) is DOB < Batch Date − 100 years (too old) or DOB > Batch Date (too young).
  - Source DOBs that break the rule, against DIGen's counters:

    | SF | Batch | Source: too old, too young | Audit: C_DOB_TO, C_DOB_TY |
    |---|---|---|---|
    | 10 | 2 | 0, 1 | **1**, 1 |
    | 10 | 3 | 0, 0 | 0, 0 |
    | 20 | 2 and 3 | 0, 0 | 0, 0 |
    | 50 | 2 | 2, 0 | **7**, 0 |
    | 50 | 3 | 1, 0 | **3**, 0 |
    | 100 | 2 | 0, 0 | **6**, 0 |
    | 100 | 3 | 0, 0 | **6**, 0 |

  - In every case, C_DOB_TO is the number of DOBs before some date between 1918-09-04 and 1918-10-13, about 14 months after the spec's limit (1917-07-08 for Batch2, 1917-07-09 for Batch3).
  - Batch1 (CustomerMgmt.xml) follows the spec's limit: the test passes after the HL at SF 10 and SF 100.
  - So the test fails whatever the implementation: batch 2 at SF 10, batches 2 and 3 at SF 50 and SF 100. We keep the spec's rule and explain these failures.
- **Series:** the reference SF and three smaller SFs (0.1×, 0.2× and 0.5× the reference), all ≥ 3. Part I taught us to check the generator before fixing the series. Using `digen_report.txt` and the audit files, check that every table grows with the SF.
  - Generated on 1 Dec with `gen_data.py`:

    | SF | Records (Batch1 / 2 / 3) | Raw files | DIGen time |
    |---|---|---|---|
    | 10 | 15,980,433 / 67,451 / 67,381 | 0.96 GiB | 14 s |
    | 20 | 32,314,854 / 135,595 / 135,594 | 1.91 GiB | 20 s |
    | 50 | 80,704,451 / 339,139 / 339,137 | 4.80 GiB | 38 s |
    | 100 | 160,873,381 / 677,582 / 677,508 | 9.6 GiB | 83 s (17 Nov) |
  - Growth check:
    - All 94 audit values grow with the SF, except two alert counts of 0–7 (C_DOB_TO, C_DOB_TY in Batch2), which vary at random.
    - The reference files (Date, Time, Industry, StatusType, TaxRate, TradeType, BatchDate) have a fixed size, as the spec defines them.
- **Generation (measured on 10 Nov):**
  - PDGF, the engine behind DIGen, is multi-threaded. SF 3 (267 MiB) and SF 10 (960 MiB) each take about 12 s, so generation is not a bottleneck.
  - Batch2 and Batch3 are tiny, about 0.4% of the Batch1 rows (SF 10: 15,980,433 / 67,451 / 67,381).
- **DIGen on Linux:** four traps.
  1. DIGen runs PDGF from a lowercase `pdgf` folder, while the zip has `PDGF`; a symlink `pdgf -> PDGF` fixes it.
  2. PDGF's licence prompt needs ENTER, then `YES`.
  3. stdin must stay open until `digen_report.txt` exists. At EOF, DIGen feeds "null" commands to PDGF's shell, which aborts.
  4. DIGen exits 0 even when it fails, so check `digen_report.txt` instead of the exit code.
- **Licence:** the PDGF licence forbids redistribution, so DIGen and PDGF stay out of the repository (unlike the TPC-DS kit). People who reproduce our results download the TPC-DI tools from tpc.org.

## 3. Benchmark run (§7.2)
One command starts a Benchmark Run, and the run needs no manual intervention (§7.2.2.2). Each phase starts when the previous one ends (§7.2.2):

| Phase | BatchID | Reads | Timed | Ends with |
|---|---|---|---|---|
| Initialization | 0 | no source files (§7.2.3.4) | no | batch validation + PCR → CT0 |
| Historical Load (HL) | 1 | `Batch1/` | yes: EH | batch validation + PCR → CT1 |
| Incremental Update 1 (IU1) | 2 | `Batch2/` | yes: EI1 ≤ 3600 s | batch validation + PCR → CT2 |
| Incremental Update 2 (IU2) | 3 | `Batch3/` | yes: EI2 ≤ 3600 s | batch validation + PCR → CT3 |
| Automated Audit | – | `*_audit.csv` of the 3 batches | no | audit query, every test "OK" |

PCR is the phase completion record that the batch validation query writes into DImessages.

- **Preparation (before the run, not timed, §7.2.1):** the DIGen output sits in `data/tpcdi/sf<SF>/`. This folder is the Staging Area: no file may be added to it or changed (§2.4.4–2.4.5).
- **Clean start (§7.1, §3.4.9.1, §4.3.7):** no tables, data structures or caches may be left from an earlier run. Before Initialization, the run script:
  - drops the TPC-DI database;
  - restarts the ClickHouse container;
  - drops the page cache of the WSL2 VM (the cold reset of Part I).

  So every run is a cold run.
- **Initialization:**
  - Create the database with all staging and DW tables (Clause 3). ③ writes the DDL of the dimensions; ④ writes DImessages and Audit.
  - Write a 'Status' message with BatchID 0.
  - Run the batch validation query, which writes the PCR.
  - The audit checks that every count at BatchID 0 is 0 ("DImessages initial condition"). So every DW table stays empty here, the reference tables included (DimDate, DimTime, StatusType…): they are loaded in the Historical Load.
- **Everything that reads source files is timed**, because Initialization may not read the Staging Area (§7.2.3.4). This covers loading the files into staging tables, converting `CustomerMgmt.xml` and cutting the FINWIRE records. The XML converter streams its rows into ClickHouse, or writes them outside the Staging Area.
- **Order (§4.3.3):** within a phase, the steps follow the data dependencies. For example, DimSecurity and DimAccount come before DimTrade, and DimTrade before FactHoldings. No phase reads a later batch (§4.3.5.5).
- **From IU1 on, the data warehouse stays queryable (§4.3.5.8):** committed rows must stay visible to other sessions. Section 4.4 explains what this means for our update strategy.
- **Automated Audit (§7.2.6):**
  - Load the audit files of all batches into the Audit table, without their header row.
  - Run data visibility 1 one last time.
  - Run the audit query (Appendix A, ported by ④).

  The run is valid only if every test is "OK" (§7.2.6.7). Otherwise we report the failing tests.

## 4. Timing
### 4.1 Official phase times (§7.5)
- **CT of a phase:** the `MessageDateAndTime` of its PCR row in DImessages (MessageType 'PCR', the BatchID of the phase). The batch validation query writes this row at the end of the phase (Appendix B), and its own run time is part of the phase (§7.4.2).
- **EH = CT1 − CT0, EI1 = CT2 − CT1 and EI2 = CT3 − CT2**, in seconds, reported to 0.1 s and rounded up (§7.1.1). These are the official values.
- **Main values: the monotonic phase times** (decided 3 Dec).
  - The orchestrator measures the same interval: from the end of the step that wrote the previous phase's PCR to the end of the step that wrote this phase's PCR.
  - It uses `time.perf_counter()` divided by the drift factor (section 1.1), reported to 0.1 s and rounded up.
  - The metric of section 4.3 is computed from these times. The official values and their metric are kept next to them, in `summary.json` and in the report.
  - Reason: the realtime clock behind `now64()` steps back by up to 2.72 s (section 1.1). That made some official EI values negative.
  - The two intervals differ only by the time between `now64()` inside the validation query and the return of that query to Python, a few milliseconds.
- **Precision:** in ClickHouse, the spec's `CURRENT_TIMESTAMP` is a `DateTime`, which only has 1-second resolution (checked on 26.8). So `MessageDateAndTime` is a `DateTime64(3)` and the ported queries use `now64(3)` (④, who also writes the DImessages DDL).
- **BatchID of the PCR:** Appendix B takes `max(BatchID)` from DImessages as the BatchID of the phase. A phase that logged no alert would therefore get the BatchID of the previous phase. To avoid this, the orchestrator writes a 'Status' message with the new BatchID at the start of each phase. 'Status' is one of the message types the spec defines (§3.2.8).
- **What the audit checks in DImessages:**
  - 4 distinct BatchIDs (0–3), each with one PCR;
  - exactly 24 'Validation' rows per batch, so the ported validation query keeps all 24 counts and runs once per phase;
  - alerts are counted by exact `MessageText` with MessageType 'Alert', e.g. 'Invalid trade commission'.

### 4.2 Step times (our addition)
The spec only times phases. To see which steps dominate, the orchestrator also times every step:
- **A step** is one loader (one file into a staging table), one SQL file (one target table), the XML conversion, or the batch validation.
- **What we record per step:**
  - phase, BatchID, step name and target table;
  - start time (realtime);
  - duration (monotonic, divided by the drift factor of section 1.1);
  - status;
  - from `system.query_log`, matched on `query_id`: rows and bytes read and written, and peak memory.
- **Check:** per phase, the step times plus the gaps between steps (the monotonic phase time) must match the official EH or EI, within 1% or 1 s, whichever is larger. A larger difference means that the realtime clock stepped during the phase (section 1.1), or an orchestrator problem.
- **Implementation:** `part2-tpcdi/scripts/timing.py` (②). The orchestrator imports it. It implements section 1.1, sections 4.1 to 4.3 and the output files of section 6, except `audit.csv`.
  - `Run.measure_drift("before"/"after")` measures the drift factor for 60 s each.
  - `with run.step(phase, batch_id, step, target_table) as st:` times one step.
    - **Every query of the step must carry `query_id=st.query_id()`**, so that its `query_log` row can be found.
    - The validation step that writes a PCR is marked with `pcr=True`.
  - `run.finish()` writes `steps.csv`, `summary.json` (CT0–CT3, EH, EI1, EI2, the metric, the gap check, and the monotonic phase times with their metric under `monotonic`), `environment.json`, `dimessages.csv` and a copy of `digen_report.txt`.
  - `python3 part2-tpcdi/scripts/timing.py --self-test` runs a fake 4-phase run on a throwaway database and checks every output (11 checks, all pass on 3 Dec). The gap check is recorded but does not fail the test, because a clock step can make it fail.

### 4.3 Metric (§7.5–7.6)
- **Phase times:** the monotonic ones (section 4.1). The same formulas applied to the official phase times give the official metric, reported next to it.
- **Rows:** RH, RI1 and RI2 are the row counts of Batch1, Batch2 and Batch3 in `digen_report.txt` (§7.5.2.2, §7.5.3.2).
- **Throughputs:** TH = RH / EH, TI1 = RI1 / max(EI1, 1800) and TI2 = RI2 / max(EI2, 1800) (§7.5).
- **TPC_DI_RPS = trunc( √(TH × min(TI1, TI2)) ):** the geometric mean of TH and the slower incremental throughput (§7.6.1).
- **The 1800-second floor:** an incremental phase shorter than 30 minutes counts as 1800 s. The spec's rationale is that the benchmark targets incremental phases of at least 1800 s.
  - Batch2 and Batch3 hold about 0.4% of the rows of Batch1, so our incremental phases will take seconds. Then min(TI1, TI2) = RI/1800, and TPC_DI_RPS ≈ √(TH × RI / 1800). The metric then grows with the SF however fast the updates run.
  - We therefore also report RI1/EI1 and RI2/EI2, labelled as our own unfloored throughputs, as well as the phase times themselves.
- **No price/performance metric** (§7.6.2), since there is no pricing.

### 4.4 Data visibility queries (§7.3)
- **When they run:** from the start of IU1 to the end of IU2, a separate thread with its own ClickHouse session (§7.3.7) runs:
  1. data visibility 1 when IU1 starts;
  2. data visibility 2 right after it;
  3. data visibility 2 every 60 s until IU2 ends.

  The spec only requires gaps of at most 5 minutes (§7.3.3–7.3.6). The run right after data visibility 1 guarantees at least one data visibility 2, even when both phases are short.
- These queries run during the timed phases and slow them down a little. The spec intends this.
- **What the audit checks on these rows, and what it means for our design:**
  - **"Row counts must be non-decreasing over time"**, for every table. So committed rows may never disappear, not even for a moment (§4.3.5.8, §3.4.7.2).
    - Rebuilding a dimension is fine: `EXCHANGE TABLES` swaps two tables atomically (checked on 26.8).
    - DimTrade is a `ReplacingMergeTree`. Without FINAL, `count()` also counts the old versions of updated rows until a background merge removes them, and then the count drops. Checked on 26.8: 3 rows without FINAL, 2 with `final = 1`.
    - So the validation, visibility and audit sessions run with the setting `final = 1`.
  - **"Row counts match when joined to dimensions":** a fact row may only become visible after the dimension rows it references. So dimensions are always written before the facts that use them.

### 4.5 Repetitions (our addition)
- The spec runs once. **We run each SF 5 times** (decided on 2 Dec, after the variability check below: with a 25 % spread, the median of 5 runs is steadier than the median of 3). Each run is a full Benchmark Run from a clean start.
- The whole campaign runs in one session, so that every SF has the same machine state: `run_series.py --sf 10 20 50 100 --runs 5`, about 75 min. The machine is not used during the session.
- The 3 runs of the variability check are not campaign runs: they only support the check below. Their output is not committed; it is kept locally in `data/tpcdi/variability-20261202/`.
- We report the median of EH, EI1, EI2 and TPC_DI_RPS with their min and max, and the median time of each step.
- There are no warm runs, because §7.1 forbids caches left from an earlier run.
- A measured run needs a quiet machine. On 2 Dec, the SF 100 runs made while the user was working had twice the CPU-wait share of 1 Dec (0.14 to 0.16 against 0.07, from `OSCPUWaitMicroseconds` / CPU time in `system.query_log`). Their FactMarketHistory query took 69 s and 107 s against 41 s, for the same work: same rows, same disk reads.
- The series are started with `part2-tpcdi/scripts/run_series.py`.
  - It refuses to start while other containers run, while Windows has less than 14 GB of free RAM, or while D: has less than 20 GB free.
  - An SF 100 run takes up to 8 GiB in one query and about 10 GB of WSL memory. The VM's page cache then fills the rest of the WSL limit (24 GB), so Windows keeps only about 2 GB free. Nobody uses the machine during a series.
  - During the series it samples memory. It reports each run's CPU-wait share, the median, min and max, and the spread.
  - At the end it drops the page cache of the Docker VM, so that Windows gets its RAM back.
- **Variability check (2 Dec, quiet machine, 3 runs of SF 100 from main).**

  | Run | EH | EI1 | EI2 | TPC_DI_RPS | CPU-wait share |
  |---|---|---|---|---|---|
  | 1 | 170.4 s | 11.7 s | 13.1 s | 18,850 | 0.080 |
  | 2 | 187.6 s | 11.0 s | 13.1 s | 17,965 | 0.055 |
  | 3 | 145.5 s | 11.0 s | 17.0 s | 20,400 | 0.076 |

  - The slow runs of 2 Dec (EH 241 and 340 s) came from the busy machine: on a quiet machine, EH is back to 146–188 s.
  - The spread of EH is still 25 %. The compute steps are stable: FactMarketHistory 33.0–36.3 s, FactWatches 14.1–15.5 s, CustomerMgmt.xml 14.8–15.4 s.
  - The spread comes from reading the raw files. For the same bytes, the time spent in disk reads (`DiskReadElapsedMicroseconds`) changes a lot:
    - stg_DailyMarket (2.98 GiB): 36.6, 13.6 and 4.3 s;
    - stg_CashTransaction (1.03 GiB): 1.7, 17.9 and 1.2 s;
    - stg_WatchHistory (1.33 GiB): 27.3, 11.8 and 17.2 s.
  - Likely cause: the cold reset empties the VM's page cache, but not Windows' cache of the virtual disk file. Windows has only about 2 GB free during a run, so how much of a file comes from RAM and how much from the SSD varies from run to run.
  - All 9 audit failures of each run come from the data (section 2).
- **Campaign (3 Dec, 01:26–02:35, series `20261203-012618`, results in cc7bf3a).**
  - All 20 runs completed. The audit failures were 1, 4, 7 and 9 at SF 10, 20, 50 and 100, all from the data (section 2).
  - Peak memory: WSL 10.6 GB, ClickHouse 7.8 GiB. Windows free RAM fell to 1.1 GB.
  - Median [min–max] of 5 runs, monotonic phase times (section 4.1), with the official values for comparison:

  | SF | EH (s) | EI1 (s) | EI2 (s) | TPC_DI_RPS | Official EH (s) | Official TPC_DI_RPS |
  |---|---|---|---|---|---|---|
  | 10 | 13.2 [13.0–13.5] | 1.8 [1.8–1.9] | 1.8 [1.7–1.9] | 6,731 [6,656–6,783] | 14.5 [11.6–14.8] | 6,423 [6,357–7,181] |
  | 20 | 23.4 [23.3–24.1] | 2.9 [2.9–3.3] | 2.9 [2.9–3.1] | 10,199 [10,050–10,221] | 23.2 [22.9–25.8] | 10,243 [9,713–10,310] |
  | 50 | 58.3 [56.6–67.5] | 6.1 [5.8–6.6] | 6.2 [5.7–6.8] | 16,149 [15,008–16,390] | 58.7 [55.2–68.7] | 16,094 [14,877–16,597] |
  | 100 | 145.3 [134.3–180.0] | 12.6 [11.5–35.7] | 11.1 [10.9–11.2] | 20,414 [18,341–21,233] | 146.1 [134.1–178.7] | 20,358 [18,407–21,249] |

  - The tables are in `results/series/20261203-012618/`: `series.csv` (one row per run) and `summary.csv` (per SF, both clocks). `run_series.py --summarize <folder>` rebuilds them.
  - At SF 10 and 20 the monotonic EH spread is under 4 %. The official EH spread of 22 % at SF 10 comes from the clock steps.
  - The larger spreads come from reading files from the disk, as in the variability check:
    - SF 50, run 2: loading `stg_WatchHistory` took 10.7 s, against 1.9 s in the other runs.
    - SF 100, runs 2 and 3: IU1 took 35.7 s and 23.8 s, against about 12 s. One step, `cluster_b_prepare_incremental.sql`, took 22.7 s and 8.3 s, against 2.4 to 2.8 s. Its queries waited on disk reads (for example `_bi_prospect_seed`: 40.9 s of disk read time across threads, for 565 MiB) while ClickHouse held 0.4 GiB and Windows had 1.5 to 1.7 GB of free RAM.

## 5. Settings and failures
- **Settings:** one settings profile for the whole DI application, the same for every SF and every run, and versioned in git.
  - Settings inside a SQL file (e.g. `SETTINGS join_algorithm = …`) are part of the DI application. They are the same at every SF and are listed in the report.
- **Caches:** the query cache and the query condition cache are off, as in Part I.
- **Timeouts:** there is no per-query timeout. An incremental phase over 3600 s makes the run invalid (section 2), which means the SF is too large.
- **Failures:** a failed step stops the run, because its phase can no longer complete (§4.3.5.1). The error is recorded. Any fix to the DI application means re-running every SF.

## 6. Output files
For each run, the orchestrator writes these files to `part2-tpcdi/results/sf<SF>/<run_id>/`:
- **`steps.csv`:** one row per step (section 4.2), with the columns `run_id, sf, phase, batch_id, step, target_table, query_id, start_ts, elapsed_s, elapsed_raw_s, read_rows, read_bytes, written_rows, written_bytes, peak_memory_bytes, status, error`. `elapsed_raw_s` is the monotonic value before the clock correction.
- **`dimessages.csv`:** the whole DImessages table at the end of the run. Not committed: 24 MB per run at SF 10 and 93 MB at SF 100, mostly the 'No earnings for company' alerts. The audit results are in `audit.csv`.
- **`audit.csv`:** the output of the audit query.
- **`summary.json`:**
  - CT0–CT3, EH, EI1 and EI2 (official), and under `monotonic` the main phase times with their throughputs and metric (section 4.1);
  - RH, RI1 and RI2;
  - TH, TI1, TI2 and TPC_DI_RPS, plus the unfloored throughputs;
  - the audit result (number of tests OK and failed).
- **`digen_report.txt`:** a copy of DIGen's report for this SF.
- **`environment.json`:** the same as in Part I (host, versions, memory limit, other containers, settings, git commit), plus the clocksource and the drift factor before and after the run.

Charts are generated from these files by scripts only (④).

## 7. Deviations from the spec (expected so far)
- **DI system:** our own Python and SQL, not a commercially available DI product (§4.2.1).
- **Durability and ACID:** we run no durability tests (§2.4.1, §3.4.6, §8.4) and demonstrate no ACID compliance. A result would therefore belong to the OPEN class (§3.4.10.3).
- **Formal requirements:** no pricing (Clause 9), no full disclosure report (Clause 10), no independent auditor (Clause 11).
- **Commits:** ClickHouse has no multi-statement transactions. While a large INSERT runs, its rows become visible part by part. §4.3.5.2 allows this, as long as the visible rows are complete. A phase is complete when all its statements have returned.
- **Ported queries:** the queries of Appendices A–C are ported to ClickHouse (§3.4.11). One change is `now64(3)` instead of `CURRENT_TIMESTAMP`, to get 0.1 s precision. Every change is disclosed.
- **DimTrade BatchID:** an updated trade gets the BatchID of its latest update. §4.6.7.2 says the BatchID of creation, but then the audit test 'DimTrade date check' fails (429 trades at SF 10). Details in `docs/tpcdi-cluster-c.md` §5.
- **Audit failures caused by the data:** a valid run passes every audit test (§7.2.6.7), but the generated data makes some tests fail whatever the implementation (section 2):
  - 'DimCustomer age range alerts': DIGen's DOB counters of Batch2 and Batch3 (SF 10, 50 and 100);
  - 'DimCustomer row count' at SF 50 and SF 100; 'FactWatches row count' and 'FactWatches active watches' at SF 20, SF 50 and SF 100.
- **Phase times:** the main values come from the monotonic clock corrected for drift, not from the PCR timestamps of §7.5, because the realtime clock steps (sections 1.1 and 4.1). The official values are reported next to them.
- **Our additions:** step timing, the clock correction of step times, the unfloored throughputs and 5 runs per SF.
- **Single machine:** the orchestrator, ClickHouse and the Staging Area all run on one machine.

## 8. Decision log
Decided on 6 Nov (group chat):
1. **ETL architecture: ELT inside ClickHouse.** Raw files are loaded into staging tables. One SQL file per target table transforms them. A Python orchestrator runs and times the steps.
2. **SCD2 and updates:**
   - The historical load computes EffectiveDate, EndDate and IsCurrent with window functions.
   - In the incremental batches, a changed dimension is rebuilt into a new table and swapped in with `EXCHANGE TABLES`.
   - DimTrade is a `ReplacingMergeTree` read with FINAL. It has no version column, because §3.4.5 forbids extra columns. Without one, ReplacingMergeTree keeps the last inserted row (checked on 26.8, with FINAL and after a merge).
3. **Report:** LaTeX on OpenAI Prism.

Proposed in this protocol:
4. **Clean start** before every run: drop the database, restart ClickHouse and drop the page cache (section 3).
5. **Timestamps:** `MessageDateAndTime` is a `DateTime64(3)`, written with `now64(3)` (section 4.1).
6. **Status message:** a 'Status' message with the BatchID at the start of every phase (section 4.1).
7. **Data visibility schedule:** data visibility 1 at the start of IU1, data visibility 2 right after it, then data visibility 2 every 60 s (section 4.4).
8. **FINAL reads:** `final = 1` in the validation, visibility and audit sessions (section 4.4).
9. **Step times:** measured with the monotonic clock and divided by the drift factor measured at each run (section 1.1).
10. **Repetitions:** 5 runs per SF (2 Dec; 3 before the variability check), all SFs in one session, reported as the median with min and max (section 4.5).
11. **DimTrade BatchID** (29 Nov): the batch of the latest change, as the audit requires (section 7).
12. **Reference SF** (1 Dec): SF 100, series SF 10, 20, 50, 100 (section 2).
13. **Main phase times** (3 Dec): the monotonic, drift-corrected phase times. The official values from the PCR timestamps are reported next to them (sections 1.1 and 4.1).

## 9. Sources
- TPC-DI Standard Specification, revision 1.1.0, November 2014. TPC now lists TPC-DI among its obsolete workloads.
- Appendices A–C (the audit, batch validation and data visibility queries):
  - The spec says these come as a separate archive from the TPC website.
  - The TPC page now lists only the specification and `TPC-DI_Tools_v1.1.0.zip`. That zip holds DIGen and PDGF, not these files.
  - We use the copy in `shannon-barrow/databricks-tpc-di`, folder `src/incremental_batches/audit_validation/Appendix_v1.1.0/`: `tpcdi_audit.sql`, `tpcdi_validation.sql`, `tpcdi_visibility_1.sql` and `tpcdi_visibility_2.sql`. Several other public TPC-DI implementations have files with the same names.
- Part I protocol: `docs/benchmark-protocol.md`.
- Cluster C reading notes: `docs/tpcdi-cluster-c.md`.
