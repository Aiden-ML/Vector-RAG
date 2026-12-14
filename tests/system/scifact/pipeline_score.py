"""复算同一批查询在召回、重排、核验与发布各阶段的指标。"""

import json
from statistics import mean

from score import load_rows, retrieval

LABELS = ("SUPPORT", "CONTRADICT", "INSUFFICIENT")


def classification(rows, stage):
    """按真实类别分行、预测类别分列。每一类对宏平均 F1 的权重相同。"""
    matrix = [
        [
            sum(row["gold"] == gold and row[stage] == predicted for row in rows)
            for predicted in LABELS
        ]
        for gold in LABELS
    ]
    f1 = []
    for index, counts in enumerate(matrix):
        predicted = sum(line[index] for line in matrix)
        f1.append(2 * counts[index] / (sum(counts) + predicted))
    return {
        "correct": sum(row[stage] == row["gold"] for row in rows),
        "macro_f1": mean(f1),
        "matrix": matrix,
    }


def summarize():
    """只对有引用且返回有效评分的结论计算忠实度，单独报告覆盖率。"""
    rows = load_rows("pipeline.csv", 300)
    answered = []
    scores = []
    for row in rows:
        pool = row["candidates"].split()
        ranked = row["top10"].split()
        if len(set(pool)) != 50 or len(pool) != 50 or not set(ranked) <= set(pool):
            raise ValueError(f"候选池异常 {row['id']}")
        if any(row[key] not in LABELS for key in ("gold", "verifier", "final")):
            raise ValueError(f"未知判定 {row['id']}")
        if row["final"] == "INSUFFICIENT":
            if row["citation"] or row["faithfulness"]:
                raise ValueError("拒答不应有引用或忠实度分数")
            continue
        if row["citation"] not in ranked or row["final"] != row["verifier"]:
            raise ValueError(f"引用或判定不一致 {row['id']}")
        answered.append(row)
        if row["faithfulness"]:
            score = float(row["faithfulness"])
            if not 0 <= score <= 1:
                raise ValueError("忠实度分数越界")
            scores.append(score)
    cited = [row for row in answered if row["citation"] in row["evidence"].split()]
    return {
        "queries": len(rows),
        "candidate_recall": mean(
            len(set(row["relevant"].split()) & set(row["candidates"].split()))
            / len(set(row["relevant"].split()))
            for row in rows
        ),
        "reranked_at_10": retrieval(rows, "top10"),
        "verifier": classification(rows, "verifier"),
        "final": classification(rows, "final"),
        "answered": len(answered),
        "correct_with_gold_citation": sum(row["gold"] == row["final"] for row in cited),
        "correct_citations": len(cited),
        "generation_skipped": sum(row["verifier"] == "INSUFFICIENT" for row in rows),
        "generation_tokens": sum(int(row["tokens"]) for row in rows),
        "faithfulness_n": len(scores),
        "faithfulness": mean(scores) if scores else None,
    }


if __name__ == "__main__":
    print(json.dumps(summarize(), indent=2))
