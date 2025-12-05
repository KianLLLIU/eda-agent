# -*- coding: utf-8 -*-
"""评分系统校准脚本（v3.1）。

做法：
  1. 读取 tests/golden_scores.json（模板 + 人工基线分）；
  2. 对每个模板跑离线自检与三维评分；
  3. 输出 MAE / RMSE / Pearson / 等级一致率；
  4. 网格搜索三维权重，找与人工基线最接近的组合；
  5. 可选写入 backend/reports/calibration_weights.json。

用法：
    python tests/calibrate_scoring.py
    python tests/calibrate_scoring.py --write-weights
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.agent import load_template_by_name  # noqa: E402
from backend.agent.selfcheck import run_selfcheck  # noqa: E402
from backend.reports.scoring import (  # noqa: E402
    _grade, default_weights, evaluate,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(ROOT, "tests", "golden_scores.json")
OUT = os.path.join(ROOT, "tests", "calibration_result.json")
WEIGHTS_OUT = os.path.join(ROOT, "backend", "reports", "calibration_weights.json")


def pearson(xs, ys):
    n = len(xs)
    if n < 2:
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return 0.0
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return cov / (vx * vy) ** 0.5


def total_with(ev, weights):
    d = ev["dimensions"]
    return round(
        d["selection"]["score"] / d["selection"]["max"] * weights["selection"]
        + d["wiring"]["score"] / d["wiring"]["max"] * weights["wiring"]
        + d["function"]["score"] / d["function"]["max"] * weights["function"], 1)


def metrics(pred, human):
    errs = [p - h for p, h in zip(pred, human)]
    mae = sum(abs(e) for e in errs) / len(errs)
    rmse = (sum(e * e for e in errs) / len(errs)) ** 0.5
    grades = [_grade(p)[0] for p in pred]
    hgrades = [_grade(h)[0] for h in human]
    agree = sum(g == h for g, h in zip(grades, hgrades)) / len(grades)
    return {"mae": round(mae, 2), "rmse": round(rmse, 2),
            "pearson": round(pearson(pred, human), 4),
            "grade_agreement": round(agree, 4),
            "grade_pairs": list(zip(hgrades, grades))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write-weights", action="store_true")
    args = ap.parse_args()

    with open(GOLDEN, encoding="utf-8") as f:
        data = json.load(f)
    rows = []
    for entry in data["entries"]:
        if entry.get("design"):
            design = entry["design"]
        else:
            design = load_template_by_name(entry["template_id"])
        selfcheck, _ = run_selfcheck(design, {}, auto_fix_enabled=False)
        ev = evaluate(design, entry["requirement"], selfcheck=selfcheck)
        rows.append({"id": entry["id"], "human": float(entry["human_score"]),
                     "evaluation": ev, "selfcheck": {
                         "errors": selfcheck.get("error_count"),
                         "warnings": selfcheck.get("warning_count"),
                         "power_ok": (selfcheck.get("power_on") or {}).get("ok"),
                     }})

    base_weights = default_weights()
    pred = [r["evaluation"]["total"] for r in rows]
    human = [r["human"] for r in rows]
    base = metrics(pred, human)

    best = None
    for sel in range(25, 46, 5):
        for wir in range(25, 46, 5):
            fun = 100 - sel - wir
            if fun < 15 or fun > 45:
                continue
            w = {"selection": sel, "wiring": wir, "function": fun}
            p = [total_with(r["evaluation"], w) for r in rows]
            m = metrics(p, human)
            if best is None or (m["mae"], -m["pearson"]) < (best["metrics"]["mae"], -best["metrics"]["pearson"]):
                best = {"weights": w, "metrics": m, "pred": p}

    result = {
        "golden_set": GOLDEN,
        "count": len(rows),
        "default_weights": base_weights,
        "baseline": base,
        "best": best,
        "rows": [{"id": r["id"], "human": r["human"],
                  "auto": r["evaluation"]["total"],
                  "grade": r["evaluation"]["grade"],
                  "dimensions": {k: v["score"] for k, v in r["evaluation"]["dimensions"].items()},
                  "selfcheck": r["selfcheck"]} for r in rows],
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print("=== 评分校准 ===")
    print(f"样本数: {len(rows)}")
    print(f"默认权重 {base_weights}: MAE={base['mae']} RMSE={base['rmse']} "
          f"Pearson={base['pearson']} 等级一致率={base['grade_agreement']:.0%}")
    print(f"最优权重 {best['weights']}: MAE={best['metrics']['mae']} "
          f"RMSE={best['metrics']['rmse']} Pearson={best['metrics']['pearson']} "
          f"等级一致率={best['metrics']['grade_agreement']:.0%}")
    print("逐样本：")
    for r in result["rows"]:
        print(f"  {r['id']:<18} 人工 {r['human']:.1f} | 自动 {r['auto']:.1f} "
              f"({r['grade']}) | {r['dimensions']}")

    if args.write_weights:
        with open(WEIGHTS_OUT, "w", encoding="utf-8") as f:
            json.dump(best["weights"], f, ensure_ascii=False, indent=2)
        print(f"已写入 {WEIGHTS_OUT}")
        print("启用方式：设置环境变量 EDA_AGENT_SCORE_CALIBRATED=1")
    print(f"结果已写入 {OUT}")


if __name__ == "__main__":
    main()
