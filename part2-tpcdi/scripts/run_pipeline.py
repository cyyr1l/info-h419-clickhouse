#!/usr/bin/env python3
"""TPC-DI orchestrator: one command runs a Benchmark Run (docs/benchmark-protocol-part2.md).

Usage (from the repository root, ClickHouse running, DIGen output in data/tpcdi/sf<SF>/):
  python3 part2-tpcdi/scripts/run_pipeline.py --sf 10                  # clean start, Init, HL, Audit table
  python3 part2-tpcdi/scripts/run_pipeline.py --sf 10 --no-cold-reset  # development: skip the restart

What it does, in order:
  1. Clean start (protocol, section 3): drop the database tpcdi_sf<SF>, then a cold reset
     (stop ClickHouse, drop the page cache, start it again), as in Part I.
  2. Initialization, BatchID 0: create every staging and DW table, 'Status' message,
     validation.sql (24 'Validation' messages + PCR -> CT0). Reads no source file.
  3. Historical Load, BatchID 1: 'Status' message, the steps of HL_STEPS in dependency order,
     then validation.sql (PCR -> CT1).
  4. Incremental Updates IU1 and IU2: not written yet (weeks 8-9).
  5. Audit table: every *_audit.csv into Audit (not timed). The audit query (Appendix A) runs
     here once it is ported.

Timing (timing.py, owned by role 2): every step is timed and every query carries the step's
query_id, so steps.csv gets rows, bytes and peak memory from system.query_log. Each INSERT of
a SQL file is one step, named after its target table. Results go to
part2-tpcdi/results/sf<SF>/<run_id>/ (steps.csv, summary.json, environment.json,
dimessages.csv, digen_report.txt, rowcounts.csv).

A failed step stops the run (protocol, section 5); the files are still written.
Standard library only.
"""

import argparse
import csv
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
PART2 = SCRIPTS.parent
REPO = PART2.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "audit"))

import timing                                   # noqa: E402  (role 2)
import load_staging_cluster_b as cluster_b      # noqa: E402  (XML converter)
import load_audit                               # noqa: E402  (role 4)

CONTAINER = "infoh419-clickhouse"

# Initialization: every staging and DW table (the audit checks all of them at BatchID 0).
DDL_FILES = [
    "ddl/staging_cluster_a.sql", "ddl/cluster_a.sql",          # role 1
    "ddl/staging_cluster_b.sql", "ddl/cluster_b.sql",          # role 1 (staging), role 3
    "ddl/staging_cluster_c.sql", "ddl/cluster_c.sql",          # role 2
    "ddl/cluster_d.sql", "ddl/dimessages_audit.sql",           # role 4
]

# Tables whose DDL is not written yet: created as stand-ins so that validation.sql can run.
# Remove an entry as soon as its owner adds the real DDL.
STAND_INS = {
    "FactWatches": "CREATE TABLE FactWatches (SK_CustomerID UInt64, SK_SecurityID UInt64, "
                   "SK_DateID_DatePlaced UInt64, SK_DateID_DateRemoved Nullable(UInt64), BatchID UInt32) "
                   "ENGINE = MergeTree ORDER BY (SK_CustomerID, SK_SecurityID)",
}

# Historical Load, in dependency order (protocol, section 3; docs/tpcdi-cluster-c.md, section 8).
# ("sql", file): each INSERT of the file is one step. ("xml", None): CustomerMgmt.xml.
HL_STEPS = [
    ("sql", "etl/cluster_a_historical.sql"),            # A: reference tables, DimBroker, FINWIRE
    ("xml", None),                                      # B staging: CustomerMgmt.xml
    ("sql", "etl/staging_prospect.sql"),                # B staging: Prospect.csv
    # B: DimCustomer, DimAccount, Prospect (role 3): add the files here when they are ready.
    ("sql", "etl/staging_cluster_c_historical.sql"),    # C staging
    ("sql", "etl/dimtrade_historical.sql"),             # C: needs DimSecurity and DimAccount
    ("sql", "etl/factcashbalances_historical.sql"),
    ("sql", "etl/factholdings_historical.sql"),
    ("sql", "etl/factmarkethistory_historical.sql"),    # D: needs DimSecurity, DimCompany, Financial
]
CLUSTER_B_READY = False      # set to True once the cluster B steps are in HL_STEPS

VALIDATION = "scripts/audit/validation.sql"
STATUS_SQL = ("INSERT INTO DImessages (MessageDateAndTime, BatchID, MessageSource, MessageText, MessageType, "
              "MessageData) SELECT now64(3), {batch}, 'Orchestrator', 'Batch started', 'Status', NULL")
# Same settings for every query of the DI application (protocol, section 5).
SETTINGS = {"use_query_cache": 0, "use_query_condition_cache": 0}


def split_sql(text):
    """Split a SQL file into statements on ';', ignoring ';' inside strings, quoted names and
    comments (-- to the end of the line, /* ... */). Comments are removed."""
    statements, buf, i, n = [], [], 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"`":
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == c:
                    if j + 1 < n and text[j + 1] == c:      # '' inside a string
                        j += 2
                        continue
                    break
                j += 1
            buf.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("--", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            buf.append(" ")
        elif c == ";":
            statement = "".join(buf).strip()
            if statement:
                statements.append(statement)
            buf, i = [], i + 1
        else:
            buf.append(c)
            i += 1
    statement = "".join(buf).strip()
    if statement:
        statements.append(statement)
    return statements


def insert_target(statement):
    match = re.match(r"INSERT\s+INTO\s+([A-Za-z_][A-Za-z0-9_]*)", statement, re.IGNORECASE)
    return match.group(1) if match else None


def file_steps(path):
    """[(target table, [statements])]: one step per INSERT. A TRUNCATE (or any other statement)
    goes with the next INSERT; statements after the last INSERT go with it."""
    steps, pending = [], []
    for statement in split_sql(path.read_text()):
        pending.append(statement)
        target = insert_target(statement)
        if target:
            steps.append((target, pending))
            pending = []
    if pending:
        if steps:
            steps[-1][1].extend(pending)
        else:
            steps.append(("", pending))
    return steps


class ClickHouse:
    """HTTP client of the DI application: query parameters, query_id, the common settings."""

    def __init__(self, url, user, password, database):
        self.url, self.database = url.rstrip("/"), database
        self.headers = {"X-ClickHouse-User": user, "X-ClickHouse-Key": password}

    def query(self, sql, query_id=None, params=None, data=None, database=True):
        args = dict(SETTINGS)
        if database:
            args["database"] = self.database
        if query_id:
            args["query_id"] = query_id
        args.update({"param_" + k: str(v) for k, v in (params or {}).items()})
        if data is None:
            body = sql.encode()
        else:
            args["query"], body = sql, data
        request = urllib.request.Request(self.url + "/?" + urllib.parse.urlencode(args),
                                         data=body, headers=self.headers)
        try:
            with urllib.request.urlopen(request, timeout=7200) as response:
                return response.read().decode().strip()
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"{error.read().decode().strip()[:800]}\n--- in query:\n{sql[:600]}") from None
        except urllib.error.URLError as error:
            raise SystemExit(f"cannot reach ClickHouse at {self.url}/ ({error.reason}): "
                             "start it with 'cd docker && docker compose up -d'") from None


def cold_reset(ch, wait_s=180):
    """Stop ClickHouse, drop the page cache of the Docker VM, start it, wait until it answers
    (same as Part I's harness.cold_reset)."""
    print(f"cold reset: stopping {CONTAINER}, dropping the page cache, starting it again", flush=True)
    for command in (["docker", "stop", CONTAINER],
                    ["docker", "run", "--rm", "--privileged", "alpine:3.20", "sh", "-c",
                     "sync; echo 3 > /proc/sys/vm/drop_caches"],
                    ["docker", "start", CONTAINER]):
        subprocess.run(command, check=True, capture_output=True)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        try:
            if ch.query("SELECT 1", database=False) == "1":
                return
        except (RuntimeError, SystemExit):
            pass
        time.sleep(1)
    raise RuntimeError(f"{CONTAINER} did not answer after {wait_s} s")


class Pipeline:
    def __init__(self, args):
        self.args = args
        self.db = f"tpcdi_sf{args.sf}"
        self.data_dir = REPO / "data" / "tpcdi" / f"sf{args.sf}"
        self.ch = ClickHouse(args.url, args.user, args.password, self.db)
        self.run = timing.Run(sf=args.sf, ch=timing.ClickHouse(args.url, args.user, args.password, self.db))

    def batch_dir(self, batch):
        return f"data/tpcdi/sf{self.args.sf}/Batch{batch}"     # relative to ClickHouse's user_files

    def step(self, phase, batch, name, target, statements, pcr=False, params=None):
        start = time.perf_counter()
        with self.run.step(phase, batch, name, target, pcr=pcr) as st:
            for sql in statements:
                self.ch.query(sql, query_id=st.query_id(), params=params)
        print(f"  {phase:4s} {name:58s} {time.perf_counter() - start:8.2f} s", flush=True)

    def sql_file(self, phase, batch, relpath, params=None):
        for target, statements in file_steps(PART2 / relpath):
            self.step(phase, batch, f"{Path(relpath).name}: {target}", target, statements, params=params)

    def status(self, phase, batch):
        self.step(phase, batch, "status message", "DImessages", [STATUS_SQL.format(batch=batch)])

    def validation(self, phase, batch):
        self.step(phase, batch, "validation.sql (PCR)", "DImessages",
                  split_sql((PART2 / VALIDATION).read_text()), pcr=True)

    def customer_mgmt(self, phase, batch):
        xml = self.data_dir / f"Batch{batch}" / "CustomerMgmt.xml"
        start = time.perf_counter()
        with self.run.step(phase, batch, "CustomerMgmt.xml (Python)", "stg_CustomerMgmt") as st:
            counts = {}
            self.ch.query("TRUNCATE TABLE stg_CustomerMgmt", query_id=st.query_id())
            self.ch.query("INSERT INTO stg_CustomerMgmt FORMAT JSONEachRow", query_id=st.query_id(),
                          data=cluster_b.batched(cluster_b.customer_mgmt_rows(xml, counts)))
        print(f"  {phase:4s} {'CustomerMgmt.xml (Python): stg_CustomerMgmt':58s} "
              f"{time.perf_counter() - start:8.2f} s", flush=True)

    # ---------------------------------------------------------------- phases

    def clean_start(self):
        self.ch.query(f"DROP DATABASE IF EXISTS {self.db} SYNC", database=False)
        if self.args.cold_reset:
            cold_reset(self.ch)
        else:
            print("no cold reset (--no-cold-reset): development run, not a measurement", flush=True)

    def initialization(self):
        print("Initialization (BatchID 0)", flush=True)
        self.ch.query(f"CREATE DATABASE {self.db} ENGINE = Atomic", database=False)
        statements = [s for f in DDL_FILES for s in split_sql((PART2 / f).read_text())]
        self.step("Init", 0, "DDL: staging and DW tables", "", statements)
        existing = set(self.ch.query("SELECT name FROM system.tables WHERE database = currentDatabase()").split())
        for table, ddl in STAND_INS.items():
            if table not in existing:
                print(f"  note: {table} has no DDL yet, created as a stand-in", flush=True)
                self.ch.query(ddl)
        self.status("Init", 0)
        self.validation("Init", 0)

    def historical_load(self):
        print("Historical Load (BatchID 1)", flush=True)
        if not CLUSTER_B_READY:
            print("  note: the cluster B steps (DimCustomer, DimAccount, Prospect) are not in the pipeline "
                  "yet, so these tables and DimTrade with its facts stay empty", flush=True)
        params = {"batch_dir": self.batch_dir(1)}
        self.status("HL", 1)
        for kind, relpath in HL_STEPS:
            if kind == "xml":
                self.customer_mgmt("HL", 1)
            else:
                self.sql_file("HL", 1, relpath, params)
        self.validation("HL", 1)

    def audit(self):
        print("Audit (not timed)", flush=True)
        start = time.perf_counter()
        rows = load_audit.load_audit(self.args.url, self.args.user, self.args.password, self.db, self.data_dir)
        print(f"  Audit table: {rows} rows in {time.perf_counter() - start:.2f} s", flush=True)
        audit_sql = PART2 / "scripts" / "audit" / "audit.sql"
        if not audit_sql.is_file():
            print("  the audit query (Appendix A) is not ported yet: skipped", flush=True)

    def row_counts(self):
        """rowcounts.csv from the 'Row count' messages that validation.sql wrote per batch
        (read after the run, so it costs no phase time)."""
        text = self.ch.query("SELECT BatchID, MessageSource, MessageData FROM DImessages "
                             "WHERE MessageType = 'Validation' AND MessageText = 'Row count' "
                             "ORDER BY MessageSource, BatchID FORMAT TabSeparated")
        path = self.run.dir / "rowcounts.csv"
        with path.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["batch_id", "table", "rows"])
            for line in text.splitlines():
                writer.writerow(line.split("\t"))
        last = {}
        for line in text.splitlines():
            batch, table, rows = line.split("\t")
            last[table] = rows
        print("Row counts at the end of the run:", flush=True)
        for table in sorted(last):
            print(f"  {table:20s} {int(last[table]):>12,}", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sf", type=int, required=True)
    parser.add_argument("--no-cold-reset", dest="cold_reset", action="store_false",
                        help="skip the ClickHouse restart and page cache drop (development only)")
    parser.add_argument("--drift-seconds", type=int, default=60,
                        help="length of each drift measurement against the Windows clock (WSL only)")
    parser.add_argument("--url", default="http://localhost:8123")
    parser.add_argument("--user", default="default")
    parser.add_argument("--password", default="infoh419")
    args = parser.parse_args(argv)

    data_dir = REPO / "data" / "tpcdi" / f"sf{args.sf}"
    if not (data_dir / "digen_report.txt").is_file():
        raise SystemExit(f"No DIGen output in {data_dir}: run gen_data.py --sf {args.sf} first.")

    pipeline = Pipeline(args)
    print(f"Benchmark Run {pipeline.run.run_id}, SF {args.sf}, database {pipeline.db}", flush=True)
    pipeline.clean_start()
    pipeline.run.measure_drift("before", args.drift_seconds)
    failed = None
    try:
        pipeline.initialization()
        pipeline.historical_load()
        print("Incremental Updates IU1 and IU2: not written yet", flush=True)
    except (RuntimeError, OSError, ValueError) as error:
        failed = error
        print(f"FAILED: {error}", flush=True)
    pipeline.run.measure_drift("after", args.drift_seconds)
    summary = pipeline.run.finish()
    if failed:
        raise SystemExit("The run stopped at the failed step (see steps.csv).")
    pipeline.audit()
    pipeline.row_counts()
    for key in ("EH", "EI1", "EI2", "TPC_DI_RPS"):
        if key in summary:
            print(f"{key}: {summary[key]}")
    print(f"OK  Benchmark Run {pipeline.run.run_id} of SF {args.sf} (Init + HL)")


if __name__ == "__main__":
    sys.exit(main())
