#!/usr/bin/env python3
"""Run a series of Benchmark Runs (run_pipeline.py) and summarize them (protocol, section 4.5).

Usage (from the repository root, ClickHouse running):
  python3 part2-tpcdi/scripts/run_series.py --sf 10 20 50 100        # the campaign: 5 runs per SF
  python3 part2-tpcdi/scripts/run_series.py --sf 100 --runs 3        # 3 runs of SF 100
  python3 part2-tpcdi/scripts/run_series.py --sf 100 --check           # checks only, runs nothing

Before the first run it checks the machine, and stops if a check fails:
  - no other Docker container is running;
  - Windows has at least --min-free-gb of free RAM. An SF 100 run takes up to about 8 GiB in one
    query and about 10 GB of WSL memory. The VM's page cache then fills the rest of the WSL limit
    (24 GB), so Windows keeps only about 2 GB free: do not use the machine during a series. If
    other apps already hold the RAM, Windows starts paging, the desktop freezes and the times are
    no longer valid. The largest Windows processes are listed;
  - D: (WSL and Docker) has at least --min-disk-gb free;
  - the data of each SF exists (data/tpcdi/sf<SF>/).

During the series a thread samples memory every 5 s: WSL used, ClickHouse's MemoryTracking, and
Windows free RAM every 30 s. Output: part2-tpcdi/results/series/<id>/ with series.csv (one row
per run), memory.csv and one log per run. The runs write their own folders as usual
(results/sf<SF>/<run_id>/).

At the end it prints, per SF: EH, EI1, EI2 and TPC_DI_RPS of each run, the median, the spread
(max - min) / median, and the CPU time spent waiting (OSCPUWaitMicroseconds of the run's queries,
as a share of their CPU time). A high share means that other processes competed for the CPU.
It then drops the page cache of the Docker VM, so that Windows gets its memory back.

Standard library only.
"""

import argparse
import csv
import json
import re
import statistics
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

PART2 = Path(__file__).resolve().parents[1]
REPO = PART2.parent
CONTAINER = "infoh419-clickhouse"
URL = "http://127.0.0.1:8123/"
AUTH = {"X-ClickHouse-User": "default", "X-ClickHouse-Key": "infoh419"}


def ch(sql):
    request = urllib.request.Request(URL + "?" + urllib.parse.urlencode({"use_query_cache": 0}),
                                     data=sql.encode(), headers=AUTH)
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode().strip()


def powershell(command):
    result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command],
                            capture_output=True, text=True, timeout=60)
    return result.stdout.strip()


def windows_free_gb():
    out = powershell("(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory")
    return int(out) / 2**20 if out.isdigit() else None


def windows_top_processes(n=8):
    return powershell("Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First "
                      f"{n} | ForEach-Object {{ '{{0,-28}} {{1,6:N1}} GB' -f $_.ProcessName, ($_.WorkingSet64/1GB) }}")


def d_free_gb():
    out = powershell("(Get-PSDrive D).Free")
    return int(out) / 1e9 if out.isdigit() else None


def checks(args):
    problems = []
    names = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True).stdout.split()
    others = [n for n in names if n != CONTAINER]
    if CONTAINER not in names:
        problems.append(f"{CONTAINER} is not running (cd docker && docker compose up -d)")
    if others:
        problems.append("other containers are running, stop them: docker stop " + " ".join(others))
    free = windows_free_gb()
    print(f"  Windows free RAM: {free:.1f} GB (minimum {args.min_free_gb} GB)" if free is not None
          else "  Windows free RAM: unknown")
    if free is not None and free < args.min_free_gb:
        problems.append(f"Windows has only {free:.1f} GB of free RAM: close apps until at least "
                        f"{args.min_free_gb} GB are free. Largest processes:\n" + windows_top_processes())
    disk = d_free_gb()
    print(f"  D: free: {disk:.1f} GB (minimum {args.min_disk_gb} GB)" if disk is not None else "  D: free: unknown")
    if disk is not None and disk < args.min_disk_gb:
        problems.append(f"D: has only {disk:.1f} GB free")
    for sf in args.sf:
        if not (REPO / "data" / "tpcdi" / f"sf{sf}" / "Batch3").is_dir():
            problems.append(f"no data for SF {sf}: python3 part2-tpcdi/scripts/gen_data.py --sf {sf}")
    return problems


class Sampler(threading.Thread):
    """Memory every 5 s (WSL, ClickHouse), Windows free RAM every 30 s, into memory.csv."""

    def __init__(self, path):
        super().__init__(daemon=True)
        self.path, self.stop_event = path, threading.Event()
        self.peak_wsl = self.peak_ch = 0.0
        self.min_windows = None

    def run(self):
        with self.path.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["time", "wsl_used_gb", "clickhouse_gb", "windows_free_gb"])
            last_windows = 0.0
            while not self.stop_event.is_set():
                info = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
                kb = lambda key: int(info[key].split()[0])
                wsl = (kb("MemTotal") - kb("MemAvailable")) / 2**20
                try:
                    clickhouse = int(ch("SELECT value FROM system.metrics WHERE metric = 'MemoryTracking'")) / 2**30
                except Exception:
                    clickhouse = None
                windows = None
                if time.time() - last_windows >= 30:
                    windows, last_windows = windows_free_gb(), time.time()
                self.peak_wsl = max(self.peak_wsl, wsl)
                if clickhouse is not None:
                    self.peak_ch = max(self.peak_ch, clickhouse)
                if windows is not None:
                    self.min_windows = windows if self.min_windows is None else min(self.min_windows, windows)
                writer.writerow([datetime.now().strftime("%H:%M:%S"), round(wsl, 2),
                                 "" if clickhouse is None else round(clickhouse, 2),
                                 "" if windows is None else round(windows, 2)])
                handle.flush()
                self.stop_event.wait(5)


def cpu_wait_share(run_id):
    """OSCPUWaitMicroseconds of the run's queries / their user + system CPU time."""
    ch("SYSTEM FLUSH LOGS")
    out = ch("SELECT sum(ProfileEvents['OSCPUWaitMicroseconds']), "
             "sum(ProfileEvents['UserTimeMicroseconds'] + ProfileEvents['SystemTimeMicroseconds']) "
             f"FROM system.query_log WHERE type = 'QueryFinish' AND query_id LIKE '{run_id}-%' FORMAT TSV")
    wait, cpu = (int(x) for x in out.split("\t"))
    return wait / cpu if cpu else None


def one_run(sf, log_path):
    command = [sys.executable, str(PART2 / "scripts" / "run_pipeline.py"), "--sf", str(sf)]
    start = time.time()
    with log_path.open("w") as log:
        code = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, cwd=REPO).returncode
    text = log_path.read_text()
    match = re.search(r"^results: (.+)$", text, re.MULTILINE)
    row = {"sf": sf, "exit": code, "wall_s": round(time.time() - start, 1), "log": log_path.name}
    if match:
        run_dir = Path(match.group(1).strip())
        summary = json.loads((run_dir / "summary.json").read_text())
        row.update(run_id=summary["run_id"], failed_steps=summary["failed_steps"])
        for key in ("EH", "EI1", "EI2", "TPC_DI_RPS"):
            row[key] = summary.get(key)
        failed = re.search(r"audit: (\d+) test\(s\) failed", text)
        row["audit_failed"] = int(failed.group(1)) if failed else (0 if "audit: all" in text else None)
        row["cpu_wait_share"] = round(cpu_wait_share(summary["run_id"]) or 0, 3)
    return row


def report(rows):
    print("\nSF   run  EH        EI1     EI2     TPC_DI_RPS  audit failed  CPU wait share")
    for sf in sorted({r["sf"] for r in rows}):
        runs = [r for r in rows if r["sf"] == sf]
        for i, r in enumerate(runs, 1):
            print(f"{sf:<4} {i:<4} {r.get('EH') or '-':<9} {r.get('EI1') or '-':<7} {r.get('EI2') or '-':<7} "
                  f"{r.get('TPC_DI_RPS') or '-':<11} {r.get('audit_failed', '-')!s:<13} {r.get('cpu_wait_share', '-')}")
        for key in ("EH", "EI1", "EI2", "TPC_DI_RPS"):
            values = [r[key] for r in runs if isinstance(r.get(key), (int, float))]
            if len(values) >= 2:
                median = statistics.median(values)
                spread = (max(values) - min(values)) / median * 100 if median else 0
                print(f"     {key}: median {median}, min {min(values)}, max {max(values)}, spread {spread:.1f}%")


def give_memory_back():
    """Drop the page cache of the Docker VM, as the cold reset does, so that Windows gets the RAM back."""
    subprocess.run(["docker", "run", "--rm", "--privileged", "alpine:3.20", "sh", "-c",
                    "sync; echo 3 > /proc/sys/vm/drop_caches"], capture_output=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sf", type=int, nargs="+", required=True)
    parser.add_argument("--runs", type=int, default=5, help="runs per SF (protocol 4.5: 5)")
    parser.add_argument("--min-free-gb", type=float, default=14, help="free Windows RAM needed to start")
    parser.add_argument("--min-disk-gb", type=float, default=20, help="free space on D: needed to start")
    parser.add_argument("--check", action="store_true", help="run the checks only")
    args = parser.parse_args(argv)

    print("Checks:")
    problems = checks(args)
    if problems:
        print("\nNOT STARTED:\n- " + "\n- ".join(problems))
        return 1
    print("  OK")
    if args.check:
        return 0

    series_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = PART2 / "results" / "series" / series_id
    out.mkdir(parents=True)
    sampler = Sampler(out / "memory.csv")
    sampler.start()
    rows = []
    try:
        for sf in args.sf:
            for i in range(1, args.runs + 1):
                print(f"{datetime.now():%H:%M:%S}  SF {sf}, run {i}/{args.runs} ...", flush=True)
                row = one_run(sf, out / f"sf{sf}_run{i}.log")
                rows.append(row)
                print(f"           EH {row.get('EH')}  EI1 {row.get('EI1')}  EI2 {row.get('EI2')}  "
                      f"exit {row['exit']}  audit failed {row.get('audit_failed')}", flush=True)
                if row["exit"] != 0:
                    print(f"run failed, series stopped: see {out / row['log']}")
                    return 1
    finally:
        sampler.stop_event.set()
        sampler.join(timeout=10)
        if rows:
            with (out / "series.csv").open("w", newline="") as handle:
                writer = csv.DictWriter(handle, sorted({k for r in rows for k in r}))
                writer.writeheader()
                writer.writerows(rows)
        give_memory_back()
    report(rows)
    print(f"\nPeak memory: WSL {sampler.peak_wsl:.1f} GB, ClickHouse {sampler.peak_ch:.1f} GiB. "
          f"Lowest Windows free RAM: {sampler.min_windows if sampler.min_windows is None else round(sampler.min_windows, 1)} GB")
    print(f"Series folder: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
