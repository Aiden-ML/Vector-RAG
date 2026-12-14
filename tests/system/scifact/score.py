"""从固定排名和逐题判定重算指标。仅依赖标准库，不运行模型或访问外部服务。"""

import csv
import json
from collections import Counter
from math import log2
from pathlib import Path
from statistics import mean


def load_rows(name, size):
    """按题号读取运行记录，拒绝缺题和重复题号。"""
    with Path(__file__).with_name(name).open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != size or len({row["id"] for row in rows}) != size:
        raise ValueError(f"{name} 题数或题号异常")
    return rows


def retrieval(rows, column):
    """按二元相关性计算每题前十名的指标，再对全部查询等权平均。"""
    metrics = []
    for row in rows:
        gold = set(row["relevant"].split())
        docs = row[column].split()
        if not gold or len(docs) != 10 or len(set(docs)) != 10:
            raise ValueError(f"排名异常 {row['id']}")
        ranks = [rank for rank, doc in enumerate(docs, 1) if doc in gold]
        ideal = sum(1 / log2(rank + 1) for rank in range(1, min(len(gold), 10) + 1))
        metrics.append(
            {
                "recall": len(ranks) / len(gold),
                "hit": bool(ranks),
                "mrr": 1 / ranks[0] if ranks else 0,
                "ndcg": sum(1 / log2(rank + 1) for rank in ranks) / ideal,
            }
        )
    return {key: round(mean(row[key] for row in metrics), 6) for key in metrics[0]}


def summarize():
    """核对两组题号和样本分布。只统计外部生成模型的调用与词元用量。"""
    ranked = load_rows("retrieval.csv", 300)
    rows = load_rows("verification.csv", 60)
    labels = {"SUPPORT", "CONTRADICT", "INSUFFICIENT"}
    if Counter(row["gold"] for row in rows) != {key: 20 for key in labels}:
        raise ValueError("事实核验样本类别不平衡")
    top = {row["id"]: set(row["top10"].split()) for row in ranked}
    for row in rows:
        if not {row[key] for key in ("baseline", "verifier", "final")} <= labels:
            raise ValueError("未知判定")
        if not set(row["cited"].split()) <= top[row["id"]]:
            raise ValueError("引用超出本题前十名")
    counts = {
        key: sum(row[key] == row["gold"] for row in rows)
        for key in ("baseline", "verifier", "final")
    }
    costs = {
        key: sum(int(row[key]) for row in rows)
        for key in ("baseline_calls", "calls", "baseline_tokens", "tokens")
    }
    return {
        "baseline_at_10": retrieval(ranked, "baseline"),
        "current_at_10": retrieval(ranked, "top10"),
        "correct": counts,
        "answerable_with_evidence": sum(
            bool(set(row["evidence"].split()) & top[row["id"]]) for row in rows
        ),
        "correct_with_gold_citation": sum(
            row["final"] == row["gold"]
            and bool(set(row["cited"].split()) & set(row["evidence"].split()))
            for row in rows
        ),
        "correct_abstentions": sum(
            row["final"] == row["gold"] == "INSUFFICIENT" for row in rows
        ),
        "skipped_generation": sum(int(row["calls"]) == 0 for row in rows),
        "usage": costs,
    }


if __name__ == "__main__":
    print(json.dumps(summarize(), indent=2))
