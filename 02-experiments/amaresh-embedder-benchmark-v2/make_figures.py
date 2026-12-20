import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
PROFILE = sys.argv[1] if len(sys.argv) > 1 else "kaggle"
RES = HERE / "results" / PROFILE
OUT = HERE / "figures"
OUT.mkdir(exist_ok=True)

SPLITS = ["original", "hard_all", "lexical_gap", "multi_hop", "no_anchor", "reasoning"]
TYPES = ["lexical_gap", "multi_hop", "no_anchor", "reasoning"]
SETTINGS = {"questions_only": "137 papers", "full_with_decoys": "full corpus (64,965 chunks)"}
COLORS = {"BM25": "#8a8f98", "BGE small v1.5": "#2f6db5", "BM25 + BGE small v1.5": "#d08a2a", "Qwen3 Embedding 0.6B": "#3a9a5b"}

plt.rcParams.update({"figure.dpi": 150, "font.size": 10, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.alpha": 0.25, "axes.axisbelow": True})

lb = pd.read_csv(RES / "leaderboard.csv")
meta = json.loads((RES / "hard_questions_meta.json").read_text())
hard = [json.loads(line) for line in open(RES / "hard_questions.jsonl")]
names = [n for n in COLORS if n in set(lb.name)]


def save(fig, name):
    fig.tight_layout()
    fig.savefig(OUT / f"{name}.png", bbox_inches="tight")
    plt.close(fig)
    print("saved", OUT / f"{name}.png")


def funnel():
    f = pd.DataFrame(meta["funnel"]).T.loc[TYPES]
    stages = [("candidates", "candidates"), ("passed_rules", "passed code rules"), ("judge_kept", "kept by judge"), ("final", "final")]
    x = np.arange(len(TYPES))
    w = 0.2
    fig, ax = plt.subplots(figsize=(8, 4))
    for i, (col, label) in enumerate(stages):
        bars = ax.bar(x + (i - 1.5) * w, f[col], w, label=label, color=plt.cm.Blues(0.35 + 0.18 * i))
        ax.bar_label(bars, fontsize=7, padding=1)
    ax.scatter(x + 2.35 * w, [meta["targets"][t] for t in TYPES], marker="<", s=40, color="#c0392b", zorder=3, label="target")
    ax.set_xticks(x, TYPES)
    ax.set_ylabel("questions")
    ax.set_title("Hard question funnel by type")
    ax.legend(frameon=False, fontsize=8, ncol=5, loc="upper right")
    save(fig, "fig1_question_funnel")


def by_split():
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.2), sharey=True)
    for ax, (setting, title) in zip(axes, SETTINGS.items()):
        sub = lb[lb.setting == setting]
        x = np.arange(len(SPLITS))
        w = 0.8 / len(names)
        for i, n in enumerate(names):
            r = sub[sub.name == n].set_index("group").reindex(SPLITS)
            err = np.vstack([r["ndcg@10"] - r.ci_low, r.ci_high - r["ndcg@10"]])
            ax.bar(x + (i - (len(names) - 1) / 2) * w, r["ndcg@10"], w, yerr=err, capsize=2, label=n, color=COLORS[n], error_kw={"lw": 0.8})
        ax.set_xticks(x, [s.replace("_", "\n") for s in SPLITS])
        ax.set_title(title)
    axes[0].set_ylabel("nDCG@10 (95% CI)")
    axes[0].legend(frameon=False, fontsize=8)
    fig.suptitle("Round 1 retrievers by split", y=1.02)
    save(fig, "fig2_ndcg_by_split")


def original_vs_hard():
    fig, axes = plt.subplots(1, 2, figsize=(9, 4), sharey=True)
    for ax, (setting, title) in zip(axes, SETTINGS.items()):
        sub = lb[lb.setting == setting]
        ends = {0: [], 1: []}
        for n in names:
            r = sub[sub.name == n].set_index("group")
            y = [r.loc["original", "ndcg@10"], r.loc["hard_all", "ndcg@10"]]
            ax.plot([0, 1], y, marker="o", color=COLORS[n], lw=2, label=n)
            ends[0].append(y[0])
            ends[1].append(y[1])
        for side, dx in ((0, -34), (1, 6)):
            placed = []
            for v in sorted(ends[side], reverse=True):
                pos = v
                while any(abs(pos - q) < 0.022 for q in placed):
                    pos -= 0.022
                placed.append(pos)
                ax.annotate(f"{v:.3f}", (side, v), xytext=(dx, (pos - v) * 400), textcoords="offset points", fontsize=8, va="center")
        ax.set_xticks([0, 1], ["original", "hard (all)"])
        ax.set_xlim(-0.35, 1.35)
        ax.set_title(title)
    axes[0].set_ylabel("nDCG@10")
    axes[0].legend(frameon=False, fontsize=8, loc="lower left")
    fig.suptitle("Original vs hard questions: BM25 drops the most", y=1.02)
    save(fig, "fig3_original_vs_hard")


def delta_vs_bm25():
    others = [n for n in names if n != "BM25"]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4), sharey=True)
    for ax, (setting, title) in zip(axes, SETTINGS.items()):
        sub = lb[lb.setting == setting]
        y = np.arange(len(SPLITS))
        h = 0.8 / max(1, len(others))
        for i, n in enumerate(others):
            r = sub[sub.name == n].set_index("group").reindex(SPLITS)
            err = np.vstack([r.delta_vs_bm25 - r.delta_ci_low, r.delta_ci_high - r.delta_vs_bm25])
            ax.barh(y + (i - (len(others) - 1) / 2) * h, r.delta_vs_bm25, h, xerr=err, capsize=2, color=COLORS[n], label=n, error_kw={"lw": 0.8})
        ax.axvline(0, color="black", lw=0.8)
        ax.set_yticks(y, SPLITS)
        ax.invert_yaxis()
        ax.set_title(title)
        ax.set_xlabel("nDCG@10 minus BM25 (95% CI)")
    axes[0].legend(frameon=False, fontsize=8, loc="lower right")
    fig.suptitle("Gain over BM25 per split (paired bootstrap)", y=1.02)
    save(fig, "fig4_delta_vs_bm25")


def decoys():
    fig, ax = plt.subplots(figsize=(8, 4))
    groups = [("original", "questions_only"), ("original", "full_with_decoys"), ("hard_all", "questions_only"), ("hard_all", "full_with_decoys")]
    labels = ["original\n137 papers", "original\nfull corpus", "hard\n137 papers", "hard\nfull corpus"]
    x = np.arange(len(groups))
    w = 0.8 / len(names)
    for i, n in enumerate(names):
        vals = [lb[(lb.name == n) & (lb.group == g) & (lb.setting == s)]["ndcg@10"].iat[0] for g, s in groups]
        bars = ax.bar(x + (i - (len(names) - 1) / 2) * w, vals, w, color=COLORS[n], label=n)
        ax.bar_label(bars, fmt="%.2f", fontsize=7, padding=1)
    ax.set_xticks(x, labels)
    ax.set_ylabel("nDCG@10")
    ax.set_title("Effect of 59,016 decoy chunks")
    ax.legend(frameon=False, fontsize=8)
    save(fig, "fig5_decoy_effect")


def bm25_ranks():
    fig, ax = plt.subplots(figsize=(8, 4))
    bins = [1, 2, 4, 11, 21, 51, 101, 102]
    labels = ["1", "2 to 3", "4 to 10", "11 to 20", "21 to 50", "51 to 100", "not in top 100"]
    for t, c in zip(TYPES, ["#2f6db5", "#d08a2a", "#3a9a5b", "#8e44ad"]):
        ranks = [h["bm25_rank_questions_only"] if h["bm25_rank_questions_only"] is not None else 101 for h in hard if h["type"] == t]
        counts, _ = np.histogram(ranks, bins=bins)
        ax.plot(range(len(labels)), counts / len(ranks), marker="o", color=c, label=f"{t} (n={len(ranks)})")
    ax.set_xticks(range(len(labels)), labels)
    ax.set_ylabel("share of questions")
    ax.set_xlabel("BM25 rank of the gold chunk, 137 papers (recorded only, not used to filter)")
    ax.set_title("BM25 still finds part of the hard questions")
    ax.legend(frameon=False, fontsize=8)
    save(fig, "fig6_bm25_gold_rank")


def hand_check():
    p = RES / "hand_check.csv"
    if not p.exists():
        return
    hc = pd.read_csv(p).fillna("")
    hc = hc[hc.ok.astype(str).str.lower().isin(["y", "n"])]
    if hc.empty:
        return
    share = hc.groupby("type").ok.apply(lambda s: (s.str.lower() == "y").mean()).reindex(TYPES)
    n = hc.groupby("type").size().reindex(TYPES)
    fig, ax = plt.subplots(figsize=(7, 3.6))
    bars = ax.bar(TYPES, share, color=["#2f6db5", "#d08a2a", "#3a9a5b", "#8e44ad"])
    ax.bar_label(bars, labels=[f"{s:.0%} of {k}" for s, k in zip(share, n)], fontsize=8, padding=2)
    ax.axhline(0.9, color="#3a9a5b", ls="--", lw=1, label="90%: publish")
    ax.axhline(0.7, color="#c0392b", ls="--", lw=1, label="70%: below this, stronger generator")
    ax.set_ylim(0, 1)
    ax.set_ylabel("acceptable share")
    total = (hc.ok.str.lower() == "y").mean()
    ax.set_title(f"Hand check: {total:.0%} acceptable of {len(hc)}")
    ax.legend(frameon=False, fontsize=8, loc="upper right")
    save(fig, "fig7_hand_check")


funnel()
by_split()
original_vs_hard()
delta_vs_bm25()
decoys()
bm25_ranks()
hand_check()
