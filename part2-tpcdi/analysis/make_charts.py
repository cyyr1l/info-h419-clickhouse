"""Charts for Section 7 (Results) of the Part II report (role 4).
Run from the repo root: python3 part2-tpcdi/analysis/make_charts.py part2-tpcdi/results report/part2
It writes fig_phase_times, fig_hl_clusters, fig_scaling and fig_clock_ei1 as PDF (for LaTeX) and PNG."""
import csv, glob, statistics as st, collections, sys
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

RES = Path(sys.argv[1]); OUT = Path(sys.argv[2]); OUT.mkdir(parents=True, exist_ok=True)
SFS = [10, 20, 50, 100]
TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"
BLUE, ORANGE, AQUA, YELLOW, GREY = "#257de0", "#f47230", "#00b894", "#f2a600", "#9e9e9e"
CL_COLOR = {"A": BLUE, "B": ORANGE, "C": AQUA, "D": YELLOW, "Other": GREY}
CL_NAME = {"A": "Cluster A (reference, DimCompany, DimSecurity, Financial)", "B": "Cluster B (DimCustomer, DimAccount, Prospect)",
           "C": "Cluster C (DimTrade, FactCashBalances, FactHoldings)", "D": "Cluster D (FactMarketHistory, FactWatches)",
           "Other": "Status messages, batch validation"}
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": TEXT2, "axes.labelcolor": TEXT,
                     "xtick.color": TEXT2, "ytick.color": TEXT2, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True,
                     "legend.frameon": False, "savefig.bbox": "tight", "pdf.fonttype": 42})

SERIES = RES / "series" / (sys.argv[3] if len(sys.argv) > 3 else "20261203-012618")
series = list(csv.DictReader(open(SERIES / "series.csv")))
RUN_IDS = {r["run_id"] for r in series}
def runs_of(sf): return [r for r in series if int(r["sf"]) == sf]
def cluster(step):
    s = step.lower()
    if s.startswith(("factmarkethistory", "factwatches")): return "D"
    if s.startswith("cluster_a"): return "A"
    if s.startswith(("staging_cluster_c", "dimtrade", "factcashbalances", "factholdings")): return "C"
    if s.startswith(("cluster_b", "dimcustomer", "dimaccount", "prospect", "staging_prospect", "customermgmt", "staging_cluster_b")): return "B"
    return "Other"
def hl_by_cluster(sf):
    per = collections.defaultdict(list)
    for f in sorted(RES.glob(f"sf{sf}/*/steps.csv")):
        if f.parent.name not in RUN_IDS: continue
        acc = collections.Counter()
        for s in csv.DictReader(open(f)):
            if s["phase"] == "HL": acc[cluster(s["step"])] += float(s["elapsed_s"])
        for k in CL_COLOR: per[k].append(acc[k])
    return {k: st.median(v) for k, v in per.items()}

def med_rng(sf, col):
    v = [float(r[col]) for r in runs_of(sf)]
    return st.median(v), min(v), max(v)

# ---------- Figure 1: phase times per SF (median, min-max) ----------
fig, (a1, a2) = plt.subplots(1, 2, figsize=(7.2, 2.9), gridspec_kw={"width_ratios": [1, 1.35]})
x = range(len(SFS))
m = [med_rng(sf, "EH_mono") for sf in SFS]
a1.bar(x, [v[0] for v in m], width=0.55, color=BLUE, edgecolor="white", linewidth=1)
a1.errorbar(x, [v[0] for v in m], yerr=[[v[0]-v[1] for v in m], [v[2]-v[0] for v in m]], fmt="none", ecolor=TEXT, elinewidth=1, capsize=3)
for i, v in enumerate(m): a1.text(i, v[2] + 4, f"{v[0]:.1f}", ha="center", va="bottom", color=TEXT, fontsize=8)
a1.set_xticks(list(x), [f"SF-{s}" for s in SFS]); a1.set_ylabel("Elapsed time (s)"); a1.set_ylim(0, 200)
a1.set_title("Historical Load ($E_H$)", color=TEXT, fontsize=9.5, loc="left")
w = 0.36
for j, (col, colr, lab) in enumerate([("EI1_mono", ORANGE, "Incremental Update 1 ($E_{I1}$)"), ("EI2_mono", AQUA, "Incremental Update 2 ($E_{I2}$)")]):
    mm = [med_rng(sf, col) for sf in SFS]; xs = [i + (j - 0.5) * (w + 0.02) for i in x]
    a2.bar(xs, [v[0] for v in mm], width=w, color=colr, edgecolor="white", linewidth=1, label=lab)
    a2.errorbar(xs, [v[0] for v in mm], yerr=[[v[0]-v[1] for v in mm], [v[2]-v[0] for v in mm]], fmt="none", ecolor=TEXT, elinewidth=1, capsize=2.5)
    for xi, v in zip(xs, mm): a2.text(xi, v[0] / 2, f"{v[0]:.1f}", ha="center", va="center", color="white" if colr == ORANGE else TEXT, fontsize=7)
a2.set_xticks(list(x), [f"SF-{s}" for s in SFS]); a2.set_ylim(0, 40); a2.set_ylabel("Elapsed time (s)")
a2.set_title("Incremental Updates", color=TEXT, fontsize=9.5, loc="left")
a2.legend(loc="upper left", fontsize=7.5)
fig.text(0.0, -0.04, "Median of five runs on the monotonic clock; whiskers: minimum and maximum. The two panels have different scales.", color=TEXT2, fontsize=7.5)
fig.savefig(OUT / "fig_phase_times.pdf"); fig.savefig(OUT / "fig_phase_times.png", dpi=200); plt.close(fig)

# ---------- Figure 2: Historical Load time per cluster (stacked) ----------
hl = {sf: hl_by_cluster(sf) for sf in SFS}
order = ["D", "C", "B", "A", "Other"]
fig, ax = plt.subplots(figsize=(7.2, 2.8))
y = list(range(len(SFS)))[::-1]
left = [0.0] * len(SFS)
for k in order:
    vals = [hl[sf][k] for sf in SFS]
    ax.barh(y, vals, left=left, height=0.6, color=CL_COLOR[k], edgecolor="white", linewidth=1.5, label=CL_NAME[k])
    for yi, l, v, sf in zip(y, left, vals, SFS):
        tot = sum(hl[sf].values())
        if v >= 9:
            ax.text(l + v / 2, yi, f"{v:.0f} s ({v/tot:.0%})" if v >= 18 else f"{v/tot:.0%}", ha="center", va="center",
                    color="white" if k in ("A",) else TEXT, fontsize=7)
    left = [l + v for l, v in zip(left, vals)]
for yi, sf in zip(y, SFS): ax.text(left[SFS.index(sf)] + 1.5, yi, f"{sum(hl[sf].values()):.0f} s", va="center", color=TEXT, fontsize=8)
ax.set_yticks(y, [f"SF-{s}" for s in SFS]); ax.set_xlabel("Sum of the step times in the Historical Load (s), median of five runs")
ax.grid(axis="y", visible=False); ax.set_xlim(0, 160)
ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.25), ncol=2, fontsize=7.2)
fig.savefig(OUT / "fig_hl_clusters.pdf"); fig.savefig(OUT / "fig_hl_clusters.png", dpi=200); plt.close(fig)

# ---------- Figure 3: scaling, indexed to SF-10 ----------
fig, ax = plt.subplots(figsize=(5.2, 3.2))
ax.plot(SFS, [sf / 10 for sf in SFS], color=TEXT2, linestyle="--", linewidth=1.2, label="Linear scaling (time ∝ SF)")
for k in ["A", "B", "C", "D"]:
    idx = [hl[sf][k] / hl[10][k] for sf in SFS]
    ax.plot(SFS, idx, color=CL_COLOR[k], linewidth=2, marker="o", markersize=5, markeredgecolor="white", label=f"Cluster {k}")
    ax.annotate(f"{k}  ×{idx[-1]:.1f}", (100, idx[-1]), xytext=(6, 0), textcoords="offset points", va="center", color=TEXT, fontsize=8)
eh = [med_rng(sf, "EH_mono")[0] for sf in SFS]
ax.plot(SFS, [v / eh[0] for v in eh], color=TEXT, linewidth=1.2, marker="s", markersize=4, label="Whole Historical Load ($E_H$)")
ax.set_xscale("log"); ax.set_yscale("log")
ax.set_xticks(SFS, [f"SF-{s}" for s in SFS]); ax.set_xlim(8.5, 150); ax.minorticks_off()
ax.set_yticks([1, 2, 5, 10, 20], ["1", "2", "5", "10", "20"]); ax.set_ylim(0.85, 22)
ax.set_ylabel("Time relative to SF-10 (log scale)"); ax.set_xlabel("Scale factor (log scale)")
ax.legend(loc="upper left", fontsize=7.5)
fig.savefig(OUT / "fig_scaling.pdf"); fig.savefig(OUT / "fig_scaling.png", dpi=200); plt.close(fig)

# ---------- Figure 4: official vs monotonic E_I1 per run ----------
fig, ax = plt.subplots(figsize=(7.2, 2.6))
xs, lbl = [], []
for i, sf in enumerate(SFS):
    for j, r in enumerate(runs_of(sf)):
        xi = i * 6 + j; xs.append(xi); lbl.append(str(j + 1))
        o, mo = float(r["EI1"]), float(r["EI1_mono"])
        ax.plot([xi - 0.18, xi + 0.18], [mo, o], color="#bdbdbd", linewidth=1, zorder=1)
        ax.scatter([xi - 0.18], [mo], s=28, color=BLUE, edgecolor="white", linewidth=0.8, zorder=3, label="Monotonic clock (ours)" if xi == 0 else None)
        ax.scatter([xi + 0.18], [o], s=28, marker="D", color=ORANGE, edgecolor="white", linewidth=0.8, zorder=3, label="Official (PCR timestamps)" if xi == 0 else None)
    ax.text(i * 6 + 2, -0.13, f"SF-{sf}", ha="center", va="top", color=TEXT, fontsize=8.5, transform=ax.get_xaxis_transform())
ax.axhline(0, color=TEXT2, linewidth=0.8)
ax.set_xticks(xs, lbl, fontsize=7); ax.set_ylabel("$E_{I1}$ (s)"); ax.set_ylim(-5, 40)
ax.set_xlabel("Run", color=TEXT2, fontsize=7.5, labelpad=2)
ax.xaxis.set_label_coords(-0.03, -0.05)
ax.legend(loc="upper left", fontsize=7.5)
fig.savefig(OUT / "fig_clock_ei1.pdf"); fig.savefig(OUT / "fig_clock_ei1.png", dpi=200); plt.close(fig)

# numbers for the text
for sf in SFS: print(sf, {k: round(v, 1) for k, v in hl[sf].items()}, "sum", round(sum(hl[sf].values()), 1))
