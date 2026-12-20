# INFO-H-419 Data Warehouses: TPC-DS and TPC-DI on ClickHouse

**Team:** Bao Anh Tran, Anabelle Meli, Cyril Stembert, Paula Ventura
**Course:** INFO-H-419 Data Warehouses (ULB), Prof. Esteban Zimányi

Results in this repository are *derived from* TPC-DS and TPC-DI. They are not official TPC results.

Part I (TPC-DS) is complete: the steps below rebuild it from scratch, from the data generation to the
charts of the report. For Part II (TPC-DI), [its section](#part-ii-tpc-di) generates the data, runs the
whole ETL with its audit, and reruns our measurement campaign.

## Quick start: one command

```bash
git clone https://github.com/cyyr1l/info-h419-clickhouse.git
cd info-h419-clickhouse
./run.sh          # the whole benchmark: check at SF 1, then SF 12, 20, 30 and 50, then the charts (about 3 hours)
```

`./run.sh 1` does a quick run at SF 1 only (about 10 minutes). `run.sh` runs the steps of
[Part I](#part-i-tpc-ds) below in order and stops at the first error with a message. It needs Docker and
Python 3.10 or later (see [Requirements](#requirements)): everything else, the TPC-DS tools included, is in
the repository or is downloaded by Docker. Each campaign writes its results to
`part1-tpcds/results/sf<SF>/<run_id>/`, and the log of the run goes to `data/run-<time>.log`. On Windows,
run it in a WSL2 terminal.

## Repository layout

```
info-h419-clickhouse/
├── README.md                  # this file: how to reproduce
├── run.sh                     # the whole Part I benchmark in one command
├── docker/
│   ├── docker-compose.yml     # ClickHouse 26.8.24.9 server + the TPC-DS tools image
│   └── tpcds-kit/             # Dockerfile that builds dsdgen/dsqgen from the TPC zip, rowcounts.c helper
├── docs/                      # benchmark protocol, schema notes, project roadmap
├── part1-tpcds/
│   ├── ddl/schema.sql         # the 24 tables (MergeTree)
│   ├── settings.json          # settings profile sent with every query
│   ├── queries/               # our query templates, original queries, CHANGES.md (every query change)
│   ├── reference/             # reference answers at SF 1 (DuckDB), used to validate the queries
│   ├── scripts/               # gen_data, load, gen_queries, harness (benchmark driver), compare, tests
│   ├── results/               # raw results of our runs (SF 12, 20, 30, 50), one folder per run
│   ├── analysis/              # charts and tables of the report, EXPLAIN of the slowest queries
│   └── query_status.md        # validation status of the 99 queries
├── part2-tpcdi/
│   ├── ddl/                   # staging and data warehouse tables per cluster (A to D), DImessages and Audit
│   ├── etl/                   # one SQL file per target table, for the historical load and the incremental updates
│   ├── scripts/               # gen_data (DIGen), loaders, run_pipeline (orchestrator), timing, run_series, tests
│   │   └── audit/             # audit query (Appendix A), batch validation (B), data visibility (C), audit loader
│   ├── tests/                 # tests of cluster B and of the audit queries
│   ├── results/               # our campaign: one folder per run (sf<SF>/<run_id>/) and per series (series/<id>/)
│   └── analysis/              # make_charts.py: the charts of the report
├── report/                    # Part I: output folder of the charts (part1/figures/); Part II: LaTeX source and charts (part2/); the reports are submitted as PDF
└── tools/                     # TPC-DS Tools v4.0.0 (TPC licence, see tools/README.md); the TPC-DI tools go here, not in Git
```

Generated files go to `data/` (raw data, generated queries, validation output, logs), which is not versioned.

## Requirements

| | Check at SF 1 | Our benchmark (SF 12 to 50) |
|---|---|---|
| Processor | any | 16 threads (Intel Core i5-12600KF) |
| Memory | 8 GB | 32 GB, of which 24 GB for Docker/WSL2 |
| Free disk | about 5 GB | about 160 GB for SF 50 (see [time and disk](#expected-time-and-disk-use)), on an SSD |
| Time | about 10 minutes | about 3 hours for the four scale factors |

- **Docker** with Docker Compose v2: Docker Desktop on Windows and macOS, Docker Engine on Linux.
  ClickHouse and the TPC-DS tools run in containers, so no compiler and no local ClickHouse are needed.
  The first run downloads the images (ClickHouse, Debian for the TPC-DS tools, Alpine for the cold runs),
  so it needs internet access.
- **Python 3.10 or later** (we used 3.12). The benchmark scripts only use the standard library.
  Two optional steps need packages: `pandas` and `matplotlib` for the charts (step 6), `duckdb` to rebuild
  the reference answers, which are already in the repository.
- **Windows:** run every command in a WSL2 terminal (Ubuntu), with the repository inside the WSL2 file
  system (e.g. `~/info-h419-clickhouse`), not on a Windows drive (`C:\` or `/mnt/c`): from a Windows drive,
  data generation is about 30 times slower. In Docker Desktop, enable the WSL integration for your
  distribution (Settings → Resources → WSL integration). WSL2 gets only half of the RAM by default; for
  the benchmark, raise it in `%UserProfile%\.wslconfig`, then run `wsl --shutdown` and restart Docker Desktop:
  ```
  [wsl2]
  memory=24GB
  processors=16
  ```
- **macOS:** in Docker Desktop, Settings → Resources, raise the memory, the CPUs and the disk size limit.

## Part I: TPC-DS

Run every command from the root of the repository.

### 1. The TPC-DS tools

**THE TPC SOFTWARE IS AVAILABLE WITHOUT CHARGE FROM TPC.** The TPC-DS Tools v4.0.0 are included in
`tools/DSGen-software-code-4.0.0/`, unmodified, under clause 9 of the TPC licence (its full text is in
`tools/DSGen-software-code-4.0.0/EULA.txt`; see [`tools/README.md`](tools/README.md)). There is nothing to
download. The scripts build `dsdgen` and `dsqgen` from this folder in a Docker image the first time they
need them (about 1 to 2 minutes).

### 2. Start ClickHouse

```bash
mkdir -p data                     # before the first start, otherwise Docker creates data/ as root
docker compose -f docker/docker-compose.yml up -d --wait     # returns once the server is "healthy"
docker compose -f docker/docker-compose.yml exec clickhouse clickhouse-client --password infoh419 --query "SELECT version()"
```

The last command must print `26.8.24.9`, the version pinned in `docker/docker-compose.yml`. ClickHouse
only listens on 127.0.0.1 (ports 8123 and 9000) and keeps its databases in a Docker volume
(`docker compose -f docker/docker-compose.yml down -v` deletes them). The generated data in `data/` is
mounted read-only into the container, so that ClickHouse reads the files itself during the load.

### 3. Check the setup at SF 1 (about 10 minutes)

Generate and load SF 1, then run the 99 queries once and compare their results with the reference
answers:

```bash
python3 part1-tpcds/scripts/gen_data.py --sf 1      # data/tpcds/sf1/, then checks the 24 tables
python3 part1-tpcds/scripts/load.py --sf 1          # database tpcds_sf1, then checks the row counts
python3 part1-tpcds/scripts/gen_queries.py validation
python3 part1-tpcds/scripts/harness.py validate --sf 1 --queries data/queries/validation --out data/validation/sf1
python3 part1-tpcds/scripts/compare.py part1-tpcds/reference/sf1 data/validation/sf1
```

`gen_data.py` and `load.py` end with an `OK` line, or stop with an error that names the table at fault.
`compare.py` prints one status per SQL statement (103 for the 99 queries): all of them must be `OK`,
`OK (different order)` or `OK (both empty)`. The reference answers were computed by DuckDB on the same
data (report, Section 5.3).

Ten reference results are empty with these parameters, which is a weak check. The templates concerned are
also checked with the official qualification parameters, with which they return rows:

```bash
python3 part1-tpcds/scripts/gen_qualify.py
python3 part1-tpcds/scripts/harness.py validate --sf 1 --queries data/queries/qualify --out data/validation/sf1_qualify
python3 part1-tpcds/scripts/compare.py part1-tpcds/reference/sf1_qualify data/validation/sf1_qualify
```

The details, and how to rebuild the reference answers, are in
[`part1-tpcds/scripts/README_validation.md`](part1-tpcds/scripts/README_validation.md).

### 4. Benchmark one scale factor

```bash
N=12
python3 part1-tpcds/scripts/gen_data.py --sf $N
python3 part1-tpcds/scripts/gen_queries.py streams --sf $N    # data/queries/sf12/query_0.sql … query_4.sql
python3 part1-tpcds/scripts/harness.py campaign --sf $N --streams-dir data/queries/sf$N \
        --load-cmd "python3 part1-tpcds/scripts/load.py --sf $N"
```

The `campaign` command runs the whole protocol of the report (Section 6) for one scale factor:

1. the load test: `load.py` followed by `OPTIMIZE TABLE … FINAL` on every table, timed as T_Load;
2. the power test: stream 0, the 99 queries one after the other (T_Power);
3. the throughput test: streams 1 to 4 at the same time (T_TT1);
4. one cold power run (ClickHouse restarted and the Linux page cache dropped), then three warm power runs.

A campaign takes about T_Load + 9 × T_Power. The results go to `part1-tpcds/results/sf<N>/<run_id>/`: one
CSV file per test with one row per SQL statement, `load.csv`, `summary.json` (T_Load, T_Power, T_TT1,
failures, simplified metric) and `environment.json` (machine, versions, settings, SHA-256 of the query
files). [`part1-tpcds/scripts/README_harness.md`](part1-tpcds/scripts/README_harness.md) describes the
files and the single commands (`load`, `power`, `throughput`).

For a measured run, close other applications, keep the computer on mains power in its highest
performance mode, and stop every other container: `docker ps` must list only `infoh419-clickhouse`.
ClickHouse sets its memory limit from the free memory, so another container would change the results;
the harness warns if one is running.

### 5. Our series: SF 12, 20, 30 and 50

The report uses SF 50 as the reference and SF 12, 20 and 30 as the smaller scale factors (report,
Section 4.3). To rerun all four, from the smallest to the largest:

```bash
for N in 12 20 30 50; do
  python3 part1-tpcds/scripts/gen_data.py --sf $N
  python3 part1-tpcds/scripts/gen_queries.py streams --sf $N
  python3 part1-tpcds/scripts/harness.py campaign --sf $N --streams-dir data/queries/sf$N \
          --load-cmd "python3 part1-tpcds/scripts/load.py --sf $N"
  rm data/tpcds/sf$N/*.dat          # free the disk; keep manifest.json
  docker compose -f docker/docker-compose.yml exec clickhouse \
          clickhouse-client --password infoh419 --query "DROP DATABASE tpcds_sf$N"
done
```

The last two commands of the loop free the disk. The raw files can be deleted once a campaign is over,
because `dsdgen` is deterministic: `gen_data.py` regenerates exactly the same files. Keep the database of
SF 50 if you want to run `explain_queries.py` afterwards (step 6). Our own results are in
`part1-tpcds/results/` (one run per scale factor); a new run gets a new `<run_id>` folder next to them.

#### Expected time and disk use

Measured on our machine, with the times as recorded by the harness (its clock ran about 8% fast, see the
report, Section 4.1):

| SF | Generation | Raw files | T_Load | Database on disk | T_Power | Whole campaign |
|---|---|---|---|---|---|---|
| 1 | 37 s | 1.2 GB | 12 s | 0.7 GB | 15 s | 2.6 min |
| 12 | 2.3 min | 11.2 GB | 1.3 min | 7.0 GB | 1.6 min | 13 min |
| 20 | 1.8 min | 18.7 GB | 3.0 min | 11.7 GB | 3.1 min | 24 min |
| 30 | 3.2 min | 28.2 GB | 7.1 min | 17.7 GB | 5.7 min | 47 min |
| 50 | 4.0 min | 47.4 GB | 13.5 min | 30.0 GB | 11.0 min | 84 min |

During the load, `OPTIMIZE TABLE … FINAL` writes a new copy of every table, and ClickHouse keeps the old
parts for a few minutes, so the disk use peaks above the final database size. On Windows, the virtual disk
of Docker grows by this peak and does not give the space back by itself: during the SF 50 campaign, it grew
by about 113 GB. With the 47 GB of raw files, plan about 160 GB of free space for SF 50.

Memory: ClickHouse may use 90% of the memory it sees, about 20 GiB with 24 GB given to WSL2. The largest
query (Q69) needs 15.3 GiB alone at SF 50, and three of its executions in the throughput tests at SF 30 and
SF 50 ran out of memory (report, Section 7.5). With less memory, choose smaller scale factors.

### 6. Charts and tables of the report

The figures and tables of the report's Results section are generated from the results folders, without
ClickHouse:

```bash
python3 -m venv .venv             # on Debian/Ubuntu, this needs: sudo apt install python3-venv
.venv/bin/pip install pandas matplotlib
.venv/bin/python part1-tpcds/analysis/make_charts.py      # writes report/part1/figures/
```

It takes the latest run of every scale factor in `part1-tpcds/results/`. To get exactly our figures after
other runs, move the folders of other scale factors out of `part1-tpcds/results/` (e.g. `sf1/` after
`./run.sh 1`), and if you ran SF 12 to 50 again, pick our runs with `--run SF=RUN_ID` (e.g.
`--run 12=20261026-193856`). [`part1-tpcds/analysis/README.md`](part1-tpcds/analysis/README.md) explains
each chart and the rules used.

With a scale factor loaded and its streams generated, `explain_queries.py` saves the execution plans and
the `system.query_log` values of the slowest queries (report, Section 8), in `data/explain/sf<N>/`:

```bash
python3 part1-tpcds/analysis/explain_queries.py --sf 50
```

### 7. Tests

```bash
python3 -m unittest part1-tpcds/scripts/test_harness.py part1-tpcds/scripts/test_compare.py
```

The tests that need ClickHouse are skipped when no server answers on `localhost:8123`.

### Common problems

| Symptom | Cause and fix |
|---|---|
| `docker compose build tpcds-kit failed` | The first build downloads Debian packages, so it needs internet access; `tools/DSGen-software-code-4.0.0/` must also be complete (step 1). |
| `cannot reach ClickHouse at http://localhost:8123/` | ClickHouse is not running: `docker compose -f docker/docker-compose.yml up -d --wait`. |
| `load.py` finds no files although `gen_data.py` succeeded | The ClickHouse container was created from another copy of the repository, so it mounts another `data/` folder. Recreate it: `docker compose -f docker/docker-compose.yml up -d --force-recreate clickhouse`. |
| `manifest.json not found` | Run `gen_data.py --sf N` before `load.py --sf N`. |
| `PermissionError` on `data/…` from `gen_data.py` | ClickHouse was started before `data/` existed, so Docker created it as root. Stop ClickHouse (`docker compose -f docker/docker-compose.yml stop`), delete the empty folder (`rmdir data`), then run step 2 again from `mkdir -p data`. |
| `dsdgen` cannot open its output files (Linux) | The tools container writes as user 1000. If your user id differs, run `export UID; export GID=$(id -g)` first. |
| Not enough disk during `gen_data.py` or the load | Free disk space, e.g. delete the raw files and the database of a scale factor already measured (step 5). |
| Very slow generation on Windows | The repository is on a Windows drive: clone or unzip it inside the WSL2 file system. |
| `docker: command not found` in WSL2 | Docker Desktop is not running, or its WSL integration is off for this distribution. |
| Queries fail with a memory error (code 241) at large scale factors | Docker or WSL2 has too little memory, or other containers run and lower ClickHouse's limit: stop them. |

### Further documentation

- [`docs/benchmark-protocol.md`](docs/benchmark-protocol.md): what we measure and how (tests, cold and warm runs, timeouts).
- [`docs/schema-notes.md`](docs/schema-notes.md): data types, nullability and sorting keys of the schema.
- [`part1-tpcds/queries/CHANGES.md`](part1-tpcds/queries/CHANGES.md): every change to a TPC-DS query, with its reason.
- [`part1-tpcds/query_status.md`](part1-tpcds/query_status.md): validation status of the 99 queries.

## Part II: TPC-DI

Run every command from the root of the repository. The method is described in
[`docs/benchmark-protocol-part2.md`](docs/benchmark-protocol-part2.md) and in Section 6 of the report.

**Requirements:** the same as for [Part I](#requirements): Docker and Python 3.10 or later (standard library
only), and WSL2 on Windows. At SF 10, the largest query uses about 1 GiB and WSL2 used at most 4.2 GB. For
our series up to SF 100, plan about 30 GB of free disk; we gave WSL2 24 GB of memory, and the largest query at
SF 100 uses about 8 GiB ([details](#expected-time-and-disk-use-part-ii)).

### 1. The TPC-DI tools (DIGen)

Unlike the TPC-DS kit, the TPC-DI tools are not in the repository: the licence of PDGF, the data generator
inside DIGen, does not allow redistribution. Download **TPC-DI Tools v1.1.0** for free from the TPC website
(https://www.tpc.org, TPC-DI in the current specifications) and put the zip, unchanged, in `tools/`. Its name
ends with `-TPC-DI-Tool.zip`, and Git ignores it.

Running `gen_data.py` means accepting the PDGF licence (`PDGF/LICENSE.txt` in the zip), because the script
answers DIGen's licence prompt for you: PDGF may only be used to generate TPC-DI data, for internal, academic
or research purposes. The first run builds a Docker image with Java 8 and DIGen
(`infoh419/tpcdi-digen:1.1.0`), so it needs internet access; later runs reuse it.

### 2. Start ClickHouse

As in [step 2 of Part I](#2-start-clickhouse). Both parts use the same server.

### 3. Generate the data

```bash
python3 part2-tpcdi/scripts/gen_data.py --sf 10      # data/tpcdi/sf10/, about 15 s
```

It writes `Batch1/`, `Batch2/`, `Batch3/`, the `*_audit.csv` files and `digen_report.txt`, then checks them,
because DIGen exits with code 0 even when it fails. This folder is the Staging Area of the benchmark: never
change it. The SF must be at least 3. An existing folder is never overwritten: DIGen is deterministic, so to
regenerate a data set, delete its folder and run the script again.

### 4. One Benchmark Run

```bash
python3 part2-tpcdi/scripts/run_pipeline.py --sf 10      # about 2.5 minutes
```

The orchestrator performs a whole Benchmark Run without any manual step:

1. a clean start: it drops the database `tpcdi_sf10`, restarts ClickHouse and drops the page cache, so every
   run is a cold run;
2. Initialization: it creates every table;
3. the Historical Load (`Batch1/`), then Incremental Updates 1 and 2 (`Batch2/`, `Batch3/`). Each phase ends
   with the batch validation query, which writes the phase completion record. During the incremental
   updates, a second session runs the data visibility queries;
4. the Automated Audit: it loads the audit files and runs the audit query (Appendix A of the specification).

It also measures the drift of the clock for 60 s before and after the run, because the clock of WSL2 can
run fast (report, Section 6.1).

The last line reads, for example, `DONE  Benchmark Run 20261203-012618 of SF 10 up to IU2, audit: 1 test(s)
failed`. The generated data itself makes a few audit tests fail, whatever the implementation (report,
Section 6.7). These are the failures to expect:

| SF | Failed audit tests |
|---|---|
| 10 | 1: DimCustomer age range alerts (batch 2) |
| 20 | 4: FactWatches row count (batch 1), FactWatches active watches (batches 1 to 3) |
| 50 | 7: the 4 of SF 20, DimCustomer age range alerts (batches 2 and 3), DimCustomer row count (batch 1) |
| 100 | 9: the 7 of SF 50, FactWatches row count (batches 2 and 3) |

The results go to `part2-tpcdi/results/sf<SF>/<run_id>/`:

- `summary.json`: the phase times E_H, E_I1 and E_I2, the throughputs and TPC_DI_RPS, both from the
  monotonic clock (under `monotonic`, our main values) and from the timestamps of the phase completion
  records (the official definition), plus the result of the audit;
- `steps.csv`: one row per step, with its time, the rows and bytes it read and wrote, and its peak memory;
- `audit.csv` (one row per audit test), `rowcounts.csv`, `environment.json` (machine, versions, clock
  drift, git commit) and a copy of `digen_report.txt`;
- `dimessages.csv`, the whole DImessages table. It is not committed, because it takes up to 93 MB per run.

For development, `--no-cold-reset` skips the restart, `--audit-each-batch` runs the audit after every phase
and `--until hl` (or `iu1`) stops early. A measured run never uses these options.

### 5. Our campaign: SF 10, 20, 50 and 100, five runs each

```bash
for N in 10 20 50 100; do python3 part2-tpcdi/scripts/gen_data.py --sf $N; done
python3 part2-tpcdi/scripts/run_series.py --sf 10 20 50 100 --check      # checks the machine, runs nothing
python3 part2-tpcdi/scripts/run_series.py --sf 10 20 50 100              # about 70 minutes
```

`run_series.py` runs `run_pipeline.py` five times per SF, one after the other. It refuses to start if
another container is running, if the disk has less than 20 GB free, or, on WSL2, if Windows has less than
14 GB of free memory; it then says what to close. During the series it records the memory every 5 seconds.
Do not use the computer during a series: at SF 100 the page cache of the virtual machine fills the memory
given to WSL2, and Windows keeps only about 2 GB.

The tables of a series go to `part2-tpcdi/results/series/<id>/`: `series.csv` (one row per run),
`summary.csv` (median, minimum, maximum and spread per SF, on both clocks) and `memory.csv`. Our campaign
is `series/20261203-012618` (3 December 2026). `run_series.py --summarize <folder>` rebuilds its tables
from the runs' `summary.json` files.

#### Expected time and disk use (Part II)

Measured in our campaign. One run includes the clean start, the two clock measurements (2 minutes in all)
and the audit.

| SF | Generation | Raw files | Database | One run | E_H (median) |
|---|---|---|---|---|---|
| 10 | 14 s | 0.96 GiB | 0.63 GiB | 2.4 min | 13.2 s |
| 20 | 20 s | 1.91 GiB | 1.28 GiB | 2.6 min | 23.4 s |
| 50 | 38 s | 4.80 GiB | 3.23 GiB | 3.4 min | 58.3 s |
| 100 | 83 s | 9.6 GiB | 6.44 GiB | 5.1 min | 145.3 s |

The largest query uses 0.9, 2.1, 4.3 and 7.8 GiB at SF 10, 20, 50 and 100. At SF 100, WSL2 used up to
10.6 GB, page cache excluded. The raw files and the databases of the four SFs take about 30 GB.

### 6. Charts and report

The four charts of the report's Results section are generated from the results folders, without
ClickHouse. The script needs `matplotlib`:

```bash
python3 -m venv .venv             # on Debian/Ubuntu, this needs: sudo apt install python3-venv
.venv/bin/pip install matplotlib
.venv/bin/python part2-tpcdi/analysis/make_charts.py part2-tpcdi/results report/part2
```

It reads our campaign (`series/20261203-012618`) and writes `fig_*.pdf`, which the report includes, and
`fig_*.png` to `report/part2/`. To chart another series, add its id as a third argument. The source of the
report is `report/part2/main.tex`; we compile it with [Tectonic](https://tectonic-typesetting.github.io)
(`tectonic main.tex` in that folder).

### 7. Tests

```bash
python3 part2-tpcdi/scripts/timing.py --self-test              # the timing module, on a fake run
python3 part2-tpcdi/scripts/test_cluster_c.py --sf 10          # cluster C: HL, IU1, IU2 against DIGen's audit values
python3 part2-tpcdi/tests/test_cluster_b_pipeline.py --sf 10   # clusters A, B and C together on the SF 10 data
python3 part2-tpcdi/tests/test_cluster_b_historical.py         # cluster B on synthetic data
python3 part2-tpcdi/tests/test_cluster_b_incremental.py
part2-tpcdi/tests/audit/run_tests.sh "docker exec -i infoh419-clickhouse clickhouse client --password infoh419"
```

They work in throwaway databases, take a few seconds each, and end with `SUCCESS` or `All tests passed`.
The two tests with `--sf 10` need the SF 10 data (step 3).

### Common problems (Part II)

| Symptom | Cause and fix |
|---|---|
| `no *TPC-DI-Tool.zip in tools/` | Download the TPC-DI tools (step 1). |
| `No DIGen output in data/tpcdi/sf10` | Run `gen_data.py --sf 10` first (step 3). |
| `data/tpcdi/sf10 already exists` | The data set is already there. Delete the folder only to regenerate it. |
| `run_series.py` prints `NOT STARTED` | It names the cause: stop the other containers, close applications, or free some disk. |
| `docker: command not found` after Windows restarts | Docker Desktop did not start by itself: start it, then start ClickHouse again (step 2). |
| A negative official E_I in `summary.json`, or a failed `gap_check` | The realtime clock of WSL2 stepped back during the phase. Use the values under `monotonic` (report, Section 6.4). |

### Further documentation (Part II)

- [`docs/benchmark-protocol-part2.md`](docs/benchmark-protocol-part2.md): what we measure and how, the scale
  factors, the clock, the campaign and every decision.
- [`docs/tpcdi-cluster-b.md`](docs/tpcdi-cluster-b.md), [`docs/tpcdi-cluster-b-incremental.md`](docs/tpcdi-cluster-b-incremental.md)
  and [`docs/tpcdi-cluster-c.md`](docs/tpcdi-cluster-c.md): transformation notes of clusters B and C.
- [`part2-tpcdi/scripts/audit/README.md`](part2-tpcdi/scripts/audit/README.md): the ported audit, validation
  and visibility queries.

## Team conventions

- Never commit generated data; only commit the scripts that generate it.
- Every query change goes into `part1-tpcds/queries/CHANGES.md`.
- Every benchmark run saves its results with metadata (SF, ClickHouse version, settings, machine, time of the run).
- Work on a branch and open a pull request. Merge into `main` only after one review.
