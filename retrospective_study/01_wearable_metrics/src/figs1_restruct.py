# -*- coding: utf-8 -*-
"""Main-text figures added in the study 01 restructuring (restruct1.py results): wearable records and app use in an
app-dependent synchronization design (Figure 3) and the engagement contrast with the observation-probability-weighted
estimates added (Figure 5). Run from retrospective_study/ after restruct1.py and figs1_main.py."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "00_common/src"))
import figstyle as FS  # noqa: E402

import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch, Rectangle  # noqa: E402

FS.use()
OUT = ROOT / "01_wearable_metrics/01_Results/analysis"
RS = pd.read_pickle(OUT / "restruct_01.pkl")
TB = pd.ExcelFile(OUT / "tables_01.xlsx")
HI, LO = FS.S01["high"], FS.S01["low"]
CA, CB, CC = "#d9d8d2", "#f2b36f", "#6250d6"  # record / no record, login in window / no record, no login in window
RECN = {"step": "Step", "hr": "Heart rate", "ex": "Exercise session", "sleep": "Sleep", "spo2": "Oxygen saturation"}


def save(fig, name):
	fig.savefig(OUT / name, facecolor="white"); plt.close(fig); print("wrote", name)


def schematic(ax):
	ax.set_xlim(-1.5, 31.5); ax.set_ylim(-4.2, 2.2); ax.axis("off")
	for i in range(30):
		ax.add_patch(Rectangle((i, 0), 0.9, 0.9, facecolor=FS.NEUTRAL if i else "#9b9a94", edgecolor="white", lw=0.4))
	ax.text(0.45, 1.25, "d", ha="center", fontsize=8, color=FS.INK, fontweight="bold")
	ax.text(29.45, 1.25, "d+29", ha="center", fontsize=7.5, color=FS.INK2)
	ax.annotate("", xy=(30, 1.7), xytext=(0, 1.7), arrowprops=dict(arrowstyle="<->", color=FS.MUTED, lw=0.8))
	ax.text(15, 1.95, "30-day observation window: any login day? (upload window inferred from the upload records)", ha="center", fontsize=7.2, color=FS.INK2)
	for i in [3, 11, 19]:
		ax.plot(i + 0.45, -0.35, marker="^", color=FS.INK, ms=4.5)
	ax.text(23, -0.45, "▲ login days", fontsize=7, color=FS.INK)
	y = -1.5
	for col, lab in [(CA, "Record on day d"), (CB, "No record, login in the window"), (CC, "No record, no login in the window")]:
		ax.add_patch(Rectangle((0, y - 0.35), 1.4, 0.75, facecolor=col, hatch="////" if col == CC else None, edgecolor="white" if col != CC else "white", lw=0.4))
		ax.text(2.0, y, lab, va="center", fontsize=7.6, color=FS.INK)
		y -= 0.95
	FS.panel(ax, "A", "Classification of each user-day")


def lag_panel(ax):
	FS.hgrid(ax)
	for rec, col, ls in [("step", FS.INK, "-"), ("sleep", CC, "--"), ("ex", "#1baf7a", ":"), ("spo2", "#eda100", "-.")]:
		h = pd.Series(RS["r0"][rec]["lag_hist"]).sort_index()
		h = h / h.sum() * 100
		ax.plot(h.index, h.values, color=col, ls=ls, lw=1.3, label=f"{RECN[rec]} ({RS['r0'][rec]['records']:,} user-days)")
	ax.set_xlabel("Days from measurement to retained upload"); ax.set_ylabel("Records, %")
	ax.set_xlim(-0.5, 31.5); ax.set_ylim(0, None)
	s = RS["r0"]["step"]
	ax.text(1, ax.get_ylim()[1] * 0.92, f"Step records: retained upload day was a login day: {100 * s['share_ins_login_day']:.1f}%\n"
	        f"login day in the window: {100 * s['share_login_in_window']:.1f}%", fontsize=7, color=FS.INK2, va="top")
	ax.legend(loc="center left", fontsize=6.8, bbox_to_anchor=(0.0, 0.55))
	FS.panel(ax, "B", "Upload lag of wearable records")


def class_panel(ax):
	T = RS["r1_tables"]; t = T[T.record == "step"]
	pers = ["1-4", "5-8", "9-12", "13-24", "25+"]
	x, lab = [], []
	xx = 0
	for gi, (g, gl) in enumerate([("high", "High engagement"), ("low", "Low engagement")]):
		for p in pers:
			r = t[(t.group == g) & (t.period == p)].iloc[0]
			b0 = 0
			for k, col in [("A", CA), ("B", CB), ("C", CC)]:
				v = r[f"pct_{k}"]
				ax.bar(xx, v, bottom=b0, width=0.78, color=col, hatch="////" if k == "C" else None, edgecolor="white", lw=0.4)
				b0 += v
			ax.text(xx, 101.5, f"{int(r.users_closed)}", ha="center", fontsize=6.4, color=FS.INK2)
			if r.pct_C >= 3:
				ax.text(xx, 100 - r.pct_C / 2, f"{r.pct_C:.0f}", ha="center", va="center", fontsize=6.6, color=CC, fontweight="bold",
				        bbox=dict(boxstyle="round,pad=0.15", facecolor="white", edgecolor="none"))
			x.append(xx); lab.append(p); xx += 1
		ax.text(xx - 3, -11, gl, ha="center", va="top", fontsize=7.6, color=FS.INK)
		xx += 0.8
	ax.set_xticks(x); ax.set_xticklabels(lab, fontsize=7); ax.set_ylim(0, 106)
	ax.set_ylabel("User-days with a closed window, %")
	ax.text(-0.9, -4.5, "Weeks:", fontsize=6.6, color=FS.INK2, ha="right", va="top")
	ax.text(-0.6, 104.5, "Users:", fontsize=6.4, color=FS.INK2, ha="right")
	ax.legend(handles=[Patch(facecolor=CA, label="Step record"), Patch(facecolor=CB, label="No record, login in the window"),
	                   Patch(facecolor=CC, hatch="////", edgecolor="white", label="No record, no login in the window")],
	          loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=3, fontsize=6.8)
	FS.panel(ax, "C", "Step records by engagement group and weeks since the analysis start")


def assoc_panel(ax):
	S = RS["r12"]
	FS.vgrid(ax); ax.axvline(0, color=FS.AXIS, lw=0.9)
	recs = ["step", "hr", "ex", "sleep", "spo2"]
	y = -np.arange(len(recs)) * 1.0
	for yy, rec in zip(y, recs):
		a = S[(S.part == "R1") & (S.outcome == rec) & (S.spec == "W30")].iloc[0]
		b = S[(S.part == "R2") & (S.outcome == rec) & (S.spec == "L")].iloc[0]
		for r, dy, mk, col in [(a, 0.17, "o", CC), (b, -0.17, "s", FS.INK2)]:
			ax.hlines(yy + dy, 100 * r.lo, 100 * r.hi, color=col, lw=1.3)
			ax.scatter(100 * r.est, yy + dy, marker=mk, s=26, color=col, zorder=3)
			ax.text(104, yy + dy, f"{100 * r.est:.1f}", va="center", fontsize=6.6, color=FS.INK, ha="left", clip_on=False)
	ax.set_yticks(y); ax.set_yticklabels([RECN[r] for r in recs], fontsize=7.4); ax.tick_params(axis="y", length=0)
	ax.set_xlim(-10, 100); ax.set_xlabel("Difference in days with a record, percentage points")
	ax.legend(handles=[Line2D([], [], marker="o", color=CC, label="Login in the 30-day window (all days)"),
	                   Line2D([], [], marker="s", color=FS.INK2, label="Same-day login (days with a login in the window)")],
	          loc="upper center", bbox_to_anchor=(0.45, -0.2), fontsize=6.8)
	FS.panel(ax, "D", "Within-person differences")


def fig_sync():
	fig = plt.figure(figsize=(10.4, 7.6))
	gs = fig.add_gridspec(2, 2, width_ratios=[1.25, 1], height_ratios=[0.8, 1], hspace=0.42, wspace=0.3)
	schematic(fig.add_subplot(gs[0, 0])); lag_panel(fig.add_subplot(gs[0, 1]))
	class_panel(fig.add_subplot(gs[1, 0])); assoc_panel(fig.add_subplot(gs[1, 1]))
	save(fig, "fig3_sync_availability.png")


def fig_adjustment_obs():
	import ana1 as A1  # noqa: F401  (labels and order only)
	t2 = TB.parse("Table2").set_index("indicator"); un = TB.parse("S_unadjusted").set_index("indicator")
	r3 = RS["r3"]; ip = r3[r3.version == "ipcw"].set_index("indicator")
	order = [k for k in A1.ORDER if k in t2.index and t2.loc[k, "tested"]]
	lab = t2.loc[order, "label_en"].str.replace("Exercise minutes per wear day", "Exercise, min/wear day").str.replace("Steps per day", "Steps/day")
	fig, ax = plt.subplots(figsize=(6.4, 4.9))
	FS.vgrid(ax); ax.axvline(0, color=FS.AXIS, lw=0.9)
	y = np.arange(len(order))[::-1]
	for yy, k in zip(y, order):
		m, u = t2.loc[k], un.loc[k]
		if np.isfinite(m.std_lo):
			ax.hlines(yy, m.std_lo, m.std_hi, color=HI, lw=1.4)
		ax.annotate("", xy=(m["std"], yy), xytext=(u["std"], yy + 0.28), arrowprops=dict(arrowstyle="-|>", color=FS.MUTED, lw=0.8, shrinkA=3, shrinkB=4))
		ax.scatter(u["std"], yy + 0.28, s=26, facecolor="white", edgecolor=FS.INK2, lw=1, zorder=3)
		ax.scatter(m["std"], yy, s=34, color=HI, zorder=4)
		if k in ip.index and np.isfinite(ip.loc[k, "std"]):
			ax.scatter(ip.loc[k, "std"], yy - 0.28, s=30, marker="v", color=LO, zorder=4)
		ax.text(0.80, yy, f"{int(m.n_high)}/{int(m.n_low)}", va="center", fontsize=7, color=FS.INK2)
		dg = 0 if abs(m["diff"]) >= 100 else (1 if abs(m["diff"]) >= 1 else 2)
		ci_txt = f" ({m.lo:,.{dg}f} to {m.hi:,.{dg}f})" if np.isfinite(m.lo) else " (CI not reported)"
		ax.text(1.02, yy, (f"{m['diff']:,.{dg}f}" + ci_txt).replace("-", "−"), va="center", fontsize=7, color=FS.INK)
	ax.text(0.80, len(order) - 0.35, "n high/low", fontsize=7, color=FS.INK2)
	ax.text(1.02, len(order) - 0.35, "Adjusted difference, original units", fontsize=7, color=FS.INK2)
	ax.set_yticks(y); ax.set_yticklabels(lab, fontsize=7.8); ax.set_xlim(-0.75, 0.75)
	ax.set_xticks([-0.6, -0.4, -0.2, 0, 0.2, 0.4, 0.6])
	ax.set_xlabel("Standardized difference, high minus low engagement")
	ax.legend(handles=[Line2D([], [], marker="o", ls="", mfc="white", mec=FS.INK2, label="Baseline value only"),
	                   Line2D([], [], marker="o", ls="-", color=HI, label="IPTW + covariates (primary, 95% CI)"),
	                   Line2D([], [], marker="v", ls="", color=LO, label="Observation-probability weighted (post hoc)")],
	          loc="upper center", fontsize=7.0, bbox_to_anchor=(0.45, -0.12), ncol=2)
	save(fig, "fig5_adjustment_obs.png")


if __name__ == "__main__":
	sys.path.insert(0, str(ROOT / "01_wearable_metrics/src")); sys.argv = [sys.argv[0]]
	fig_sync(); fig_adjustment_obs()
