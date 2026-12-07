# -*- coding: utf-8 -*-
"""Main-text figures added in the study 03 restructuring (restruct3.py results): update-only reclassification by score
on same-input bridge pairs (Figure 3) and engagement and band movement by direction, score and band scheme (Figure 5).
Run from retrospective_study/ after restruct3.py."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "03_irs_risk_rank/src")); sys.path.insert(0, str(ROOT / "00_common/src"))
import figstyle as FS  # noqa: E402

import matplotlib.pyplot as plt  # noqa: E402

FS.use()
OUT = ROOT / "03_irs_risk_rank/01_Results/analysis"
RS = pd.read_pickle(OUT / "restruct_03.pkl")
MET = pd.read_pickle(ROOT / "03_irs_risk_rank/00_Data/frozen_20261119/MET.pkl")
HI, LO = FS.S03["high"], FS.S03["low"]
NAME = {"irs": "IRS", "irsp": "IRS+", "mrs": "MRS", "lrs": "LRS", "prs": "PRS"}
EN = {d: d.replace("_", " ").capitalize() for d in MET.disease.unique()}
EN.update({"type_2_diabetes": "Type 2 diabetes", "chronic_obstructive_pulmonary_disease": "COPD", "alzheimers_disease": "Alzheimer disease",
           "non-alcoholic_fatty_liver_disease": "NAFLD", "benign_prostatic_hyperplasia": "Benign prostatic hyperplasia"})


def save(fig, name):
	fig.savefig(OUT / name, facecolor="white"); plt.close(fig); print("wrote", name)


def reclass_panel(ax, scheme, letter, title, xmax):
	r1 = RS["r1"]; r1 = r1[(r1.sex == "all") & (r1.scheme == scheme)]
	FS.vgrid(ax)
	ypos, ylab, yy = [], [], 0
	for sc in ["irs", "irsp", "mrs", "lrs", "prs"]:
		for kind in ["down", "up"]:
			for when in ["before", "after"]:
				r = r1[(r1.score == sc) & (r1.kind == kind) & (r1.when == when)].iloc[0]
				col = FS.NEUTRAL if when == "before" else (HI if kind == "down" else LO)
				ax.barh(yy, r.pct, height=0.72, color=col, edgecolor="white", hatch="////" if (kind == "up" and when == "after") else None)
				ax.hlines(yy, r.lo, r.hi, color=FS.INK, lw=0.9)
				ax.text(max(r.hi, r.pct) + 0.2, yy, f"{r.pct:.1f}", va="center", fontsize=6.6, color=FS.INK)
				ypos.append(yy); ylab.append(f"{NAME[sc]} {'downward' if kind == 'down' else 'upward'}, {when}")
				yy -= 1
			yy -= 0.3
		yy -= 0.7
	ax.set_yticks(ypos); ax.set_yticklabels(ylab, fontsize=6.6); ax.tick_params(axis="y", length=0)
	ax.set_xlim(0, xmax); ax.set_xlabel("Same-input bridge pairs reclassified, %")
	FS.panel(ax, letter, title)


def fig_reclass():
	fig = plt.figure(figsize=(10.8, 8.2))
	gs = fig.add_gridspec(1, 3, width_ratios=[1.05, 1, 1], wspace=0.55)
	ax = fig.add_subplot(gs[0])
	m = MET[(MET.sex == "all") & (MET.score == "irs")].sort_values("rate")
	y = np.arange(len(m))
	FS.vgrid(ax)
	ax.axvline(95, color=FS.MUTED, lw=0.8, ls=(0, (3, 2)))
	ax.hlines(y, 100 * m.raw_rate, 100 * m.rate, color=FS.NEUTRAL, lw=2.2, zorder=1)
	ax.scatter(100 * m.raw_rate, y, s=24, facecolor="white", edgecolor=FS.INK2, lw=1, zorder=2, label="Before crosswalk")
	ax.scatter(100 * m.rate, y, s=28, color=HI, zorder=3, label="After crosswalk (cross-validated)")
	ax.set_yticks(y); ax.set_yticklabels([EN[d] for d in m.disease], fontsize=6.8)
	ax.set_xlim(5 * np.floor(100 * min(m.raw_rate.min(), m.rate.min()) / 5) - 1, 101); ax.set_ylim(-0.8, len(m) - 0.2)
	ax.set_xlabel("IRS bridge pairs in the same 20-rank band, %")
	ax.text(95.3, len(m) - 0.6, "95%", fontsize=7, color=FS.MUTED)
	FS.panel(ax, "A", "IRS: band agreement by disease")
	h, l = ax.get_legend_handles_labels()
	xm = float(np.ceil(RS["r1"][(RS["r1"].sex == "all")].hi.max() + 1.5))
	reclass_panel(fig.add_subplot(gs[1]), "band5", "B", "Update-only reclassification:\n5 analysis bands", xm)
	reclass_panel(fig.add_subplot(gs[2]), "cat4", "C", "Update-only reclassification:\n4 display categories", xm)
	fig.legend(h, l, loc="lower left", bbox_to_anchor=(0.06, -0.03), ncol=2, fontsize=7.5)
	save(fig, "fig3_reclass_scores.png")


def fig_movement():
	s = RS["summary"]; s = s[s.score.isin(["irs", "irsp"])]
	fig, axes = plt.subplots(1, 3, figsize=(10.2, 4.4), sharey=True, gridspec_kw={"wspace": 0.12})
	rows = [("irs", "band5"), ("irs", "cat4"), ("irsp", "band5"), ("irsp", "cat4")]
	lab = {("irs", "band5"): "IRS, 5 analysis bands", ("irs", "cat4"): "IRS, 4 display categories",
	       ("irsp", "band5"): "IRS+, 5 analysis bands", ("irsp", "cat4"): "IRS+, 4 display categories"}
	y = -np.arange(len(rows))
	lim = float(np.nanmax(np.abs(s[["lo", "hi"]].values))) + 1.5
	for ax, kind, title in zip(axes, ["down", "up", "net"], ["Moved to a lower band", "Moved to a higher band", "Net movement (lower minus higher)"]):
		FS.vgrid(ax)
		ax.axvline(0, color=FS.AXIS, lw=0.9)
		for yy, (sc, scheme) in zip(y, rows):
			r = s[(s.score == sc) & (s.scheme == scheme) & (s.kind == kind)].iloc[0]
			prim = sc == "irs" and scheme == "band5" and kind == "down"
			col = HI if sc == "irsp" else FS.INK2
			ax.hlines(yy, r.lo, r.hi, color=col, lw=1.4)
			ax.scatter(r["diff"], yy, s=40 if prim else 30, marker="D" if prim else "o", color=col if (prim or sc == "irsp") else "white", edgecolor=col, lw=1.2, zorder=3)
			ax.text(lim - 0.2, yy + 0.22, f"{r['diff']:.1f} ({r.lo:.1f} to {r.hi:.1f})".replace("-", "−"), ha="right", fontsize=6.4, color=FS.INK)
		ax.set_xlim(-lim, lim); ax.set_xlabel("High minus low engagement, percentage points")
		ax.set_title(title, fontsize=8.5, loc="left")
	axes[0].set_yticks(y); axes[0].set_yticklabels([lab[r] for r in rows], fontsize=7.4); axes[0].tick_params(axis="y", length=0)
	axes[0].set_ylim(y.min() - 0.7, 0.8)
	fig.text(0.01, -0.02, "Diamond: prespecified primary analysis (IRS, 5 analysis bands, downward movement); other estimates are post hoc.", fontsize=7, color=FS.MUTED)
	save(fig, "fig5_movement_by_direction.png")


if __name__ == "__main__":
	fig_reclass(); fig_movement()
