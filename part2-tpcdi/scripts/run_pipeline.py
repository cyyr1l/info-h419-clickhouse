#!/usr/bin/env python3
"""TPC-DI orchestrator: one command runs a Benchmark Run (docs/benchmark-protocol-part2.md).

Usage (from the repository root, ClickHouse running, DIGen output in data/tpcdi/sf<SF>/):
  python3 part2-tpcdi/scripts/run_pipeline.py --sf 10                      # measured run
  python3 part2-tpcdi/scripts/run_pipeline.py --sf 10 --no-cold-reset --audit-each-batch   # development

What it does, in order:
  1. Clean start (protocol, section 3): drop the database tpcdi_sf<SF>, then a cold reset
     (stop ClickHouse, drop the page cache, start it again), as in Part I.
  2. Initialization, BatchID 0: create every staging and DW table, 'Status' message,
     validation.sql (24 'Validation' messages + PCR -> CT0). Reads no source file.
  3. Historical Load, BatchID 1: 'Status' message, HL_STEPS in dependency order, validation.sql (CT1).
  4. Incremental Updates IU1 (BatchID 2) and IU2 (BatchID 3): 'Status' message, IU_STEPS,
     validation.sql (CT2, CT3). From the start of IU1 to the end of IU2, a separate thread runs
     data visibility 1, then data visibility 2 every 60 s (protocol, section 4.4).
  5. Automated Audit (not timed): data visibility 1 once more, every *_audit.csv into Audit, then
     audit.sql (Appendix A) -> audit.csv. The run is valid only if every test is OK.

Each SQL file gets the query parameters {batch_dir:String}, {batch:UInt32} and {batch_date:String}
of its phase. Steps whose file is not written yet are skipped with a note (see PENDING).

Timing (timing.py, owned by role 2): every step is timed and every query carries the step's
query_id, so steps.csv gets rows, bytes and peak memory from system.query_log. Each INSERT of
a SQL file is one step, named after its target table. Results go to
part2-tpcdi/results/sf<SF>/<run_id>/ (steps.csv, summary.json, environment.json,
dimessages.csv, digen_report.txt, rowcounts.csv, audit.csv).

--audit-each-batch runs the audit after every phase too (development check). It then runs
between two phases, so it adds its time (a few seconds) to the next phase: never use it for a
measured run.

A failed step stops the run (protocol, section 5); the result files are still written.
Standard library only.
"""

import argparse
import csv
import http.client
import json
import re
import subprocess
import sys
import threading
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
    "ddl/staging_cluster_b_incremental.sql",                   # role 3 (stg_Customer, stg_Account), PR #17
    "ddl/staging_cluster_c.sql", "ddl/cluster_c.sql",          # role 2
    "ddl/cluster_d.sql", "ddl/dimessages_audit.sql",           # role 4
]

# Steps of each phase, in dependency order (protocol, section 3; docs/tpcdi-cluster-c.md, section 8).
# ("sql", file): each INSERT of the file is one step. ("xml", None): CustomerMgmt.xml (Python).
# A file that does not exist yet is skipped with a note, so that the steps of a pull request
# start running as soon as it is merged.
HL_STEPS = [
    ("sql", "etl/cluster_a_historical.sql"),            # A (role 1): reference tables, DimBroker, FINWIRE
    ("xml", None),                                      # B staging (role 1): CustomerMgmt.xml
    ("sql", "etl/staging_prospect.sql"),                # B staging (role 1): Prospect.csv
    ("sql", "etl/cluster_b_prepare_historical.sql"),    # B (role 3, PR #14)
    ("sql", "etl/dimcustomer_historical.sql"),
    ("sql", "etl/dimaccount_batch1.sql"),
    ("sql", "etl/prospect_historical.sql"),
    ("sql", "etl/cluster_b_customer_alerts.sql"),
    ("sql", "etl/staging_cluster_c_historical.sql"),    # C (role 2): needs DimSecurity and DimAccount
    ("sql", "etl/dimtrade_historical.sql"),
    ("sql", "etl/factcashbalances_historical.sql"),
    ("sql", "etl/factholdings_historical.sql"),
    ("sql", "etl/factmarkethistory_historical.sql"),    # D (role 4): needs DimSecurity, DimCompany, Financial
    ("sql", "etl/factwatches_historical.sql"),          # D (role 4): needs DimCustomer, DimSecurity
]
IU_STEPS = [
    ("sql", "etl/staging_cluster_b_incremental.sql"),   # B staging (role 3, PR #17): Customer.txt, Account.txt
    ("sql", "etl/staging_prospect.sql"),                # B staging (role 1): Prospect.csv
    ("sql", "etl/cluster_b_prepare_incremental.sql"),   # B (role 3, PR #17), in this order
    ("sql", "etl/dimcustomer_batch_incremental.sql"),
    ("sql", "etl/dimaccount_batch_incremental.sql"),
    ("sql", "etl/prospect_incremental.sql"),
    ("sql", "etl/cluster_b_publish_incremental.sql"),   # EXCHANGE TABLES: DimCustomer, DimAccount, Prospect
    ("sql", "etl/cluster_b_incremental_messages.sql"),
    ("sql", "etl/staging_cluster_c_incremental.sql"),   # C (role 2)
    ("sql", "etl/dimtrade_incremental.sql"),            # needs the DimAccount update of the batch
    ("sql", "etl/factcashbalances_incremental.sql"),
    ("sql", "etl/factholdings_incremental.sql"),
    ("sql", "etl/factmarkethistory_incremental.sql"),   # D (role 4)
    ("sql", "etl/factwatches_incremental.sql"),
]
# Steps whose SQL file does not exist yet, by owner. Move them into the lists above (at the
# place given here) when the file is merged.
PENDING = {
    "HL": [],
    "IU": [],
}

VALIDATION = "scripts/audit/validation.sql"
VISIBILITY_1 = "scripts/audit/visibility_1.sql"
VISIBILITY_2 = "scripts/audit/visibility_2.sql"
AUDIT = "scripts/audit/audit.sql"
VISIBILITY_PERIOD_S = 60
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

    def query(self, sql, query_id=None, params=None, data=None, database=True, extra=None):
        args = dict(SETTINGS)
        args.update(extra or {})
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
        except (RuntimeError, SystemExit, OSError, http.client.HTTPException):
            # while ClickHouse starts, Docker's port proxy accepts the connection and resets it
            pass
        time.sleep(1)
    raise RuntimeError(f"{CONTAINER} did not answer after {wait_s} s")


class Visibility(threading.Thread):
    """Data visibility queries in their own thread and HTTP session (protocol, section 4.4):
    visibility_1.sql once, visibility_2.sql right after, then visibility_2.sql every 60 s until
    stop(). Its queries are not steps: they only slow the phases down, as the spec intends."""

    def __init__(self, ch):
        super().__init__(daemon=True)
        self.ch, self.done, self.error, self.runs = ch, threading.Event(), None, 0
        self.sql_1 = split_sql((PART2 / VISIBILITY_1).read_text())
        self.sql_2 = split_sql((PART2 / VISIBILITY_2).read_text())

    def execute(self, statements):
        for sql in statements:
            self.ch.query(sql)
        self.runs += 1

    def run(self):
        try:
            self.execute(self.sql_1)
            self.execute(self.sql_2)
            while not self.done.wait(VISIBILITY_PERIOD_S):
                self.execute(self.sql_2)
        except BaseException as error:          # reported by stop(), the run then fails
            self.error = error

    def stop(self):
        self.done.set()
        self.join()
        if self.error:
            raise RuntimeError(f"data visibility query failed: {self.error}")


class Pipeline:
    PHASES = {"hl": ("HL", 1), "iu1": ("IU1", 2), "iu2": ("IU2", 3)}

    def __init__(self, args):
        self.args = args
        self.db = f"tpcdi_sf{args.sf}"
        self.data_dir = REPO / "data" / "tpcdi" / f"sf{args.sf}"
        self.ch = ClickHouse(args.url, args.user, args.password, self.db)
        self.run = timing.Run(sf=args.sf, ch=timing.ClickHouse(args.url, args.user, args.password, self.db))
        self.visibility = None
        self.audit_loaded = False
        self.audits = {}                      # upto -> (ok, failed test names)

    def params(self, batch):
        """Query parameters of a phase. batch_dir is relative to ClickHouse's user_files."""
        params = {"batch_dir": f"data/tpcdi/sf{self.args.sf}/Batch{batch}", "batch": batch}
        if batch:
            params["batch_date"] = (self.data_dir / f"Batch{batch}" / "BatchDate.txt").read_text().strip()
        return params

    def step(self, phase, batch, name, target, statements, pcr=False, params=None):
        start = time.perf_counter()
        with self.run.step(phase, batch, name, target, pcr=pcr) as st:
            for sql in statements:
                self.ch.query(sql, query_id=st.query_id(), params=params)
        print(f"  {phase:4s} {name:58s} {time.perf_counter() - start:8.2f} s", flush=True)

    def sql_file(self, phase, batch, relpath):
        for target, statements in file_steps(PART2 / relpath):
            name = f"{Path(relpath).name}: {target}" if target else Path(relpath).name
            self.step(phase, batch, name, target, statements,
                      params=self.params(batch))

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

    def run_steps(self, phase, batch, steps, pending_key):
        for kind, relpath in steps:
            if kind == "xml":
                self.customer_mgmt(phase, batch)
            elif (PART2 / relpath).is_file():
                self.sql_file(phase, batch, relpath)
            else:
                print(f"  {phase:4s} note: {relpath} does not exist yet, skipped", flush=True)
        for item in PENDING[pending_key]:
            print(f"  {phase:4s} note: not in the pipeline yet: {item}", flush=True)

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
        for f in DDL_FILES:
            if not (PART2 / f).is_file():
                print(f"  note: {f} does not exist yet, skipped", flush=True)
        statements = [s for f in DDL_FILES if (PART2 / f).is_file() for s in split_sql((PART2 / f).read_text())]
        self.step("Init", 0, "DDL: staging and DW tables", "", statements)
        self.status("Init", 0)
        self.validation("Init", 0)

    def load_phase(self, key):
        phase, batch = self.PHASES[key]
        print(f"{phase} (BatchID {batch}, Batch{batch}, {self.params(batch)['batch_date']})", flush=True)
        self.status(phase, batch)
        if key == "iu1":                      # visibility runs from the start of IU1 to the end of IU2
            self.visibility = Visibility(ClickHouse(self.args.url, self.args.user, self.args.password, self.db))
            self.visibility.start()
        if key == "hl":
            self.run_steps(phase, batch, HL_STEPS, "HL")
        else:
            self.run_steps(phase, batch, IU_STEPS, "IU")
        self.validation(phase, batch)
        if key == "iu2" and self.visibility:
            self.visibility.stop()
            print(f"  visibility queries: {self.visibility.runs} runs during IU1 and IU2", flush=True)
            self.visibility = None

    # ---------------------------------------------------------------- audit (not timed)

    def load_audit_table(self):
        if not self.audit_loaded:
            rows = load_audit.load_audit(self.args.url, self.args.user, self.args.password, self.db, self.data_dir)
            print(f"  Audit table: {rows} rows", flush=True)
            self.audit_loaded = True

    def audit(self, upto, final):
        """audit.sql (Appendix A) for the batches <= upto. Writes audit.csv (final) or audit_upto<N>.csv."""
        if not (PART2 / AUDIT).is_file():
            print("  audit.sql (Appendix A) is not merged yet: audit skipped", flush=True)
            return
        self.load_audit_table()
        start = time.perf_counter()
        text = self.ch.query(split_sql((PART2 / AUDIT).read_text())[0], params={"upto": upto},
                             extra={"default_format": "TabSeparatedWithNames"})
        rows = list(csv.reader(text.splitlines(), delimiter="\t"))
        header, rows = rows[0], rows[1:]
        name = "audit.csv" if final else f"audit_upto{upto}.csv"
        with (self.run.dir / name).open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(rows)
        result = header.index("Result")
        failed = [f"{r[0]} (batch {r[1]}): {r[result]}" for r in rows if r[result] != "OK"]
        self.audits[upto] = (len(rows) - len(failed), failed)
        print(f"  audit upto batch {upto}: {len(rows) - len(failed)}/{len(rows)} OK "
              f"in {time.perf_counter() - start:.2f} s -> {name}", flush=True)
        for line in failed[:15]:
            print(f"    FAIL {line}", flush=True)
        if len(failed) > 15:
            print(f"    ... {len(failed) - 15} more in {name}", flush=True)

    def final_audit(self, last_batch):
        print("Automated Audit (not timed)", flush=True)
        if last_batch == 3:
            for sql in split_sql((PART2 / VISIBILITY_1).read_text()):   # one last time (protocol, section 3)
                self.ch.query(sql)
        self.audit(last_batch, final=True)

    def row_counts(self):
        """rowcounts.csv from the 'Row count' messages that validation.sql wrote per batch
        (read after the run, so it costs no phase time)."""
        text = self.ch.query("SELECT BatchID, MessageSource, MessageData FROM DImessages "
                             "WHERE MessageType = 'Validation' AND MessageText = 'Row count' "
                             "ORDER BY MessageSource, BatchID FORMAT TabSeparated")
        lines = [line.split("\t") for line in text.splitlines()]
        with (self.run.dir / "rowcounts.csv").open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["batch_id", "table", "rows"])
            writer.writerows(lines)
        batches = sorted({int(b) for b, _, _ in lines})
        counts = {(t, int(b)): int(n) for b, t, n in lines}
        print("Row counts after each batch:", flush=True)
        print(f"  {'':20s}" + "".join(f"{'batch ' + str(b):>13s}" for b in batches), flush=True)
        for table in sorted({t for _, t, _ in lines}):
            print(f"  {table:20s}" + "".join(f"{counts.get((table, b), 0):>13,}" for b in batches), flush=True)

    def update_summary(self, summary):
        if self.audits:
            upto = max(self.audits)
            ok, failed = self.audits[upto]
            summary["audit"] = {"upto": upto, "ok": ok, "failed": len(failed), "failed_tests": failed}
        (self.run.dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sf", type=int, required=True)
    parser.add_argument("--until", choices=["hl", "iu1", "iu2"], default="iu2",
                        help="last phase to run (default iu2: the whole Benchmark Run)")
    parser.add_argument("--no-cold-reset", dest="cold_reset", action="store_false",
                        help="skip the ClickHouse restart and page cache drop (development only)")
    parser.add_argument("--audit-each-batch", action="store_true",
                        help="also run the audit after every phase (development only, adds time to the next phase)")
    parser.add_argument("--drift-seconds", type=int, default=60,
                        help="length of each drift measurement against the Windows clock (WSL only)")
    parser.add_argument("--url", default="http://localhost:8123")
    parser.add_argument("--user", default="default")
    parser.add_argument("--password", default="infoh419")
    args = parser.parse_args(argv)

    data_dir = REPO / "data" / "tpcdi" / f"sf{args.sf}"
    if not (data_dir / "digen_report.txt").is_file():
        raise SystemExit(f"No DIGen output in {data_dir}: run gen_data.py --sf {args.sf} first.")
    phases = ["hl", "iu1", "iu2"]
    phases = phases[:phases.index(args.until) + 1]

    pipeline = Pipeline(args)
    print(f"Benchmark Run {pipeline.run.run_id}, SF {args.sf}, database {pipeline.db}", flush=True)
    if args.audit_each_batch:
        print("--audit-each-batch: the audits between phases add time to the phases (development run)", flush=True)
    pipeline.clean_start()
    pipeline.run.measure_drift("before", args.drift_seconds)
    failed, last = None, 0
    try:
        pipeline.initialization()
        for key in phases:
            pipeline.load_phase(key)
            last = Pipeline.PHASES[key][1]
            if args.audit_each_batch and key != phases[-1]:
                pipeline.audit(last, final=False)
    except (RuntimeError, OSError, ValueError) as error:
        failed = error
        print(f"FAILED: {error}", flush=True)
        if pipeline.visibility:
            pipeline.visibility.done.set()
    pipeline.run.measure_drift("after", args.drift_seconds)
    summary = pipeline.run.finish()
    if failed:
        raise SystemExit("The run stopped at the failed step (see steps.csv).")
    pipeline.final_audit(last)
    pipeline.update_summary(summary)
    pipeline.row_counts()
    for key in ("EH", "EI1", "EI2", "TPC_DI_RPS"):
        if key in summary:
            print(f"{key}: {summary[key]}")
    audit = summary.get("audit")
    verdict = "audit not run" if not audit else (
        "audit: all tests OK" if not audit["failed"] else f"audit: {audit['failed']} test(s) failed")
    print(f"DONE  Benchmark Run {pipeline.run.run_id} of SF {args.sf} up to {args.until.upper()}, {verdict}")


if __name__ == "__main__":
    sys.exit(main())
