# -*- coding: utf-8 -*-
"""Main-text figures of the study 02 restructuring (restruct2.py results): prediction design and participant flow
(Figure 2), 90-day login raster sorted by first-week logins (Figure 3), and prediction performance (Figure 4).
Run from retrospective_study/ after report2.py (summary_02.json: common-cohort and association-analysis counts in the
participant flow) and restruct2.py (restruct_02.pkl), both from the same data cutoff."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "00_common/src"))
import figstyle as FS  # noqa: E402

import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import FancyBboxPatch, Rectangle  # noqa: E402

FS.use()
OUT = ROOT / "02_checkup_metrics/01_Results/analysis"
RS = pd.read_pickle(OUT / "restruct_02.pkl")
FLOW = json.load(open(OUT / "summary_02.json"))["flow"]  # common cohort and association-analysis counts (report2.py)
AQ, VI, YE = FS.S02["valid"], FS.S02["outside"], FS.S02["none"]
MN = {"M0": "Basic characteristics", "M1": "+ checkup results", "M2": "+ first-week logins", "M3": "+ first-week behavior", "M4": "+ first-week behavior\n  + checkup results"}


def save(fig, name):
	fig.savefig(OUT / name, facecolor="white"); plt.close(fig); print("wrote", name)


def box(ax, x, y, w, h, text, col=FS.NEUTRAL, fs=7.6, bold=False):
	ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.08", facecolor=col, edgecolor="none"))
	ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fs, color=FS.INK, fontweight="bold" if bold else None)


def fig_design():
	D = RS["describe"]; C = RS["closure"]
	fig = plt.figure(figsize=(10.2, 4.6))
	gs = fig.add_gridspec(1, 2, width_ratios=[1.25, 1], wspace=0.12)
	ax = fig.add_subplot(gs[0]); ax.set_xlim(-3, 95); ax.set_ylim(-2.4, 4.4); ax.axis("off")
	ax.add_patch(Rectangle((0, 1.6), 8, 0.9, facecolor=VI, alpha=0.85, edgecolor="none"))
	ax.add_patch(Rectangle((8, 1.6), 83, 0.9, facecolor=AQ, alpha=0.55, edgecolor="none"))
	ax.text(3.6, 2.75, "Days 0-7", ha="right", va="bottom", fontsize=7.4, color=VI, fontweight="bold")
	ax.text(49.5, 2.05, "Outcome: login days on days 8-90 (0-83)", ha="center", va="center", fontsize=8, color=FS.INK, fontweight="bold")
	ax.plot([8, 8], [1.45, 3.45], color=FS.INK, lw=1.2, ls=(0, (3, 2)))
	ax.text(9.0, 3.25, "Prediction time: end of day 7", fontsize=7.6, color=FS.INK)
	for x in [0, 30, 60, 90]:
		ax.text(x, 1.25, str(x), ha="center", fontsize=7, color=FS.INK2)
	ax.text(45, 0.75, "Days after registration (day 0)", ha="center", fontsize=7.2, color=FS.INK2)
	ax.text(-2.5, -0.15, "Predictors: day-7 records, with wearable data availability inferred", fontsize=7.6, color=FS.INK, fontweight="bold")
	lines = ["Basic: age, sex, enrollment site, registration quarter",
	         "Checkup results: record entered by day 7, panel items measured and out of range",
	         "First-week behavior: login days; feature-use and response days; lifestyle answers,",
	         "    complete risk calculation, and inferred availability of wearable data by day 7"]
	for k, s in enumerate(lines):
		ax.text(-2.5, -0.65 - 0.42 * k, s, fontsize=7.2, color=FS.INK2)
	FS.panel(ax, "a", "Prediction design")
	ax = fig.add_subplot(gs[1]); ax.set_xlim(0, 10); ax.set_ylim(0, 10); ax.axis("off")
	n_cl, n_op = int(C.loc[True, "n"]), int(C.loc[False, "n"])
	box(ax, 2.2, 8.6, 5.6, 1.0, f"Common cohort: {FLOW['common']} users")
	box(ax, 2.2, 6.6, 5.6, 1.0, f"Recorded age and sex: {n_cl + n_op}")
	box(ax, 2.2, 4.3, 5.6, 1.2, f"90 days observed by the data cutoff:\n{D['users']} (prediction cohort)", col="#cdeee0", bold=True)
	box(ax, 2.2, 1.9, 5.6, 1.2, f"Checkup record entered by day 7:\n{D['k_has_n']} (subgroup analysis)", col="#e3def7")
	for y0, y1 in [(8.6, 7.6), (6.6, 5.5), (4.3, 3.1)]:
		ax.annotate("", xy=(5, y1), xytext=(5, y0), arrowprops=dict(arrowstyle="-|>", color=FS.MUTED, lw=0.9))
	ax.text(8.1, 7.3, f"{FLOW['common'] - n_cl - n_op} without\nage or sex", fontsize=6.8, color=FS.INK2, va="center")
	ax.text(8.1, 5.9, f"{n_op} registered too\nlate for 90 days", fontsize=6.8, color=FS.INK2, va="center")
	ax.text(5, 0.6, f"Prespecified association analysis (separate set):\n{FLOW['analysed']} users with a checkup within 24 months up to registration", ha="center", fontsize=6.8, color=FS.INK2)
	FS.panel(ax, "b", "Participants")
	save(fig, "fig2_prediction_design.png")


def fig_raster():
	M, E = RS["raster"], RS["raster_e"]
	y = RS["y"]
	fig = plt.figure(figsize=(9.6, 5.6))
	gs = fig.add_gridspec(1, 2, width_ratios=[3.2, 1], wspace=0.12)
	ax = fig.add_subplot(gs[0])
	from matplotlib.colors import ListedColormap
	ax.imshow(M, aspect="auto", interpolation="nearest", cmap=ListedColormap(["white", AQ]), extent=(-0.5, M.shape[1] - 0.5, M.shape[0] - 0.5, -0.5))
	ax.axvline(7.5, color=FS.INK, lw=1.1, ls=(0, (3, 2)))
	ax.text(8.5, 0.985 * M.shape[0], "end of day 7", fontsize=7.2, color=FS.INK, va="bottom", bbox=dict(facecolor="white", edgecolor="none", pad=1))
	b = np.r_[0, np.where(np.diff(E) != 0)[0] + 1, len(E)]
	for k in range(len(b) - 1):
		ax.axhline(b[k] - 0.5, color=FS.AXIS, lw=0.5)
		ax.text(-2, (b[k] + b[k + 1] - 1) / 2, f"{int(E[b[k]])}", ha="right", va="center", fontsize=6.6, color=FS.INK2)
	ax.text(-2, -6, "Login days\non days 0-7", ha="right", fontsize=6.6, color=FS.INK2)
	ax.set_yticks([]); ax.set_xlabel("Days after registration"); ax.set_xticks([0, 7, 30, 60, 90])
	ax.set_xlim(-0.5, 90.5)
	FS.panel(ax, "a", f"Daily logins of the {M.shape[0]} users, grouped by first-week login days")
	ax2 = fig.add_subplot(gs[1])
	FS.vgrid(ax2)
	ev = np.unique(E)
	data = [M[E == e, 8:].sum(1) for e in ev]
	pos = np.arange(len(ev))
	for p, dv, e in zip(pos, data, ev):
		q1, md, q3 = np.percentile(dv, [25, 50, 75])
		ax2.hlines(p, q1, q3, color=AQ, lw=4)
		ax2.scatter(md, p, color=FS.INK, s=14, zorder=3)
		ax2.text(86, p, f"n={len(dv)}", va="center", fontsize=6.4, color=FS.INK2)
	ax2.set_yticks(pos); ax2.set_yticklabels([str(int(e)) for e in ev], fontsize=7)
	ax2.set_xlim(0, 100); ax2.set_xticks([0, 20, 40, 60, 80])
	ax2.set_xlabel("Login days on days 8-90\n(median and IQR)")
	FS.panel(ax2, "b", "Outcome by first-week login days")
	save(fig, "fig3_login_raster90.png")


def fig_performance():
	met, cmp, dec = RS["metrics"], RS["compare"], RS["deciles"]
	fig = plt.figure(figsize=(12.2, 4.6))
	gs = fig.add_gridspec(1, 3, width_ratios=[1.15, 1.1, 1], wspace=0.75)
	ax = fig.add_subplot(gs[0]); FS.vgrid(ax)
	ks = ["M0", "M1", "M2", "M3", "M4"]; y = -np.arange(len(ks))
	for yy, k in zip(y, ks):
		for kk, dy, col, mk in [(k, 0.13, AQ, "o"), (k + "r", -0.13, FS.INK2, "s")]:
			r = met.loc[kk]
			ax.hlines(yy + dy, r.mae_min, r.mae_max, color=col, lw=1.2)
			ax.scatter(r.mae, yy + dy, color=col, marker=mk, s=24, zorder=3)
		ax.text(26.9, yy, f"{met.loc[k, 'mae']:.1f}", va="center", ha="right", fontsize=6.8, color=FS.INK)
	ax.set_yticks(y); ax.set_yticklabels([MN[k] for k in ks], fontsize=7.2); ax.tick_params(axis="y", length=0)
	ax.set_xlim(17.5, 27.2); ax.set_xlabel("Mean absolute error, login days")
	ax.legend(handles=[Line2D([], [], marker="o", color=AQ, label="Beta-binomial (primary)"), Line2D([], [], marker="s", color=FS.INK2, label="Ridge")],
	          loc="upper center", bbox_to_anchor=(0.35, -0.17), fontsize=6.8, ncol=2)
	FS.panel(ax, "a", "Cross-validated error")
	ax = fig.add_subplot(gs[1]); FS.vgrid(ax); ax.axvline(0, color=FS.AXIS, lw=0.9)
	pairs = [("M1", "M0", "Checkup results vs basic"), ("M2", "M0", "First-week logins vs basic"), ("M3", "M2", "Other first-week behavior\nvs first-week logins"),
	         ("M4", "M3", "Checkup results added to\nfirst-week behavior")]
	y = -np.arange(len(pairs))
	for yy, (a, b, lab) in zip(y, pairs):
		r = cmp[(cmp.model == a) & (cmp.reference == b)].iloc[0]
		col = FS.MUTED if r.lo <= 0 <= r.hi else AQ
		ax.hlines(yy, r.lo, r.hi, color=col, lw=1.4); ax.scatter(r.d_mae, yy, color=col, s=26, zorder=3)
		ax.text(-2.25, yy + 0.3, f"{r.d_mae:.2f} ({r.lo:.2f} to {r.hi:.2f})".replace("-", "−"), va="center", ha="center", fontsize=6.6, color=FS.INK)
	ax.set_yticks(y); ax.set_yticklabels([p[2] for p in pairs], fontsize=7.2); ax.tick_params(axis="y", length=0)
	ax.set_xlim(-5.5, 1); ax.set_ylim(-3.5, 0.65); ax.set_xlabel("Difference in mean absolute error, days\n(negative: better prediction)")
	FS.panel(ax, "b", "Added value")
	ax = fig.add_subplot(gs[2]); FS.hgrid(ax); FS.vgrid(ax)
	ax.plot([0, 83], [0, 83], color=FS.AXIS, lw=0.9, ls=(0, (3, 2)))
	for k, col, mk in [("M0", FS.MUTED, "s"), ("M2", VI, "^"), ("M3", AQ, "o")]:
		g = dec[dec.model == k]
		ax.plot(g.p, g.y, color=col, marker=mk, ms=4.5, lw=1.1, label=MN[k].replace("+ ", "Basic + "))
	ax.set_xlim(0, 83); ax.set_ylim(0, 83); ax.set_xlabel("Predicted login days (decile mean)"); ax.set_ylabel("Observed login days (decile mean)")
	ax.legend(fontsize=6.6, loc="upper left")
	FS.panel(ax, "c", "Calibration")
	save(fig, "fig4_prediction.png")


if __name__ == "__main__":
	fig_design(); fig_raster(); fig_performance()
