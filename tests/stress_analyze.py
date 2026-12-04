# -*- coding: utf-8 -*-
"""压测结果分析：效率 + 正确率 + 漏洞归类"""
import json
import os
import statistics
import sys
from collections import Counter, defaultdict

RESULT = r"E:\工作空间\eda-agent\tests\stress_results.jsonl"
if "--file" in sys.argv:
    RESULT = sys.argv[sys.argv.index("--file") + 1]


def load():
    recs = []
    with open(RESULT, encoding="utf-8") as f:
        for line in f:
            try:
                recs.append(json.loads(line))
            except Exception:
                pass
    return recs


def pct(a, b):
    return 100.0 * a / b if b else 0.0


def main():
    recs = load()
    ok = [r for r in recs if r.get("judge")]
    errs = [r for r in recs if not r.get("judge")]
    print(f"=== 样本 {len(recs)} | 有效 {len(ok)} | 失败 {len(errs)} ===")

    if errs:
        print("\n-- 失败样本 --")
        for r in errs:
            print(f"  {r['id']}: {r.get('error','')[:120]}")

    # 效率
    el = [r["elapsed"] for r in ok if r.get("elapsed")]
    if el:
        print(f"\n=== 效率 ===")
        print(f"  平均 {statistics.mean(el):.1f}s | 中位 {statistics.median(el):.1f}s | "
              f"最快 {min(el):.1f}s | 最慢 {max(el):.1f}s")
        print(f"  P90 {sorted(el)[int(len(el)*0.9)]:.1f}s")

    # 正确率
    chip_ok = sum(r["judge"]["chip_ok"] for r in ok)
    chip_tot = sum(r["judge"]["chip_total"] for r in ok)
    net_ok = sum(r["judge"]["net_ok"] for r in ok)
    net_tot = sum(r["judge"]["net_total"] for r in ok)
    feat_ok = sum(r["judge"]["feat_ok"] for r in ok)
    feat_tot = sum(r["judge"]["feat_total"] for r in ok)
    wire_ok = sum(1 for r in ok if r["judge"]["wire_ok"])
    boards_chip = sum(1 for r in ok if r["judge"]["chip_ok"] == r["judge"]["chip_total"])
    boards_feat = sum(1 for r in ok if r["judge"]["feat_ok"] == r["judge"]["feat_total"])
    boards_all = sum(1 for r in ok if (
        r["judge"]["chip_ok"] == r["judge"]["chip_total"]
        and r["judge"]["feat_ok"] == r["judge"]["feat_total"]
        and r["judge"]["wire_ok"]
    ))
    print(f"\n=== 正确率 ===")
    print(f"  元件选取（芯片级）  {chip_ok}/{chip_tot} = {pct(chip_ok,chip_tot):.1f}%")
    print(f"  元件选取（整板全中） {boards_chip}/{len(ok)} = {pct(boards_chip,len(ok)):.1f}%")
    print(f"  关键网络命中       {net_ok}/{net_tot} = {pct(net_ok,net_tot):.1f}%")
    print(f"  功能实现（特征级）  {feat_ok}/{feat_tot} = {pct(feat_ok,feat_tot):.1f}%")
    print(f"  功能实现（整板全中） {boards_feat}/{len(ok)} = {pct(boards_feat,len(ok)):.1f}%")
    print(f"  连线正确（整板）    {wire_ok}/{len(ok)} = {pct(wire_ok,len(ok)):.1f}%")
    print(f"  三项全达标          {boards_all}/{len(ok)} = {pct(boards_all,len(ok)):.1f}%")

    # 分类正确率
    print(f"\n=== 分品类正确率 ===")
    cats = defaultdict(list)
    for r in ok:
        cats[r["category"]].append(r)
    for cat, rs in sorted(cats.items()):
        c = sum(x["judge"]["chip_ok"] for x in rs)
        ct = sum(x["judge"]["chip_total"] for x in rs)
        w = sum(1 for x in rs if x["judge"]["wire_ok"])
        print(f"  {cat:6s} n={len(rs):3d} 芯片 {pct(c,ct):5.1f}% 连线 {pct(w,len(rs)):5.1f}%")

    # 自检得分
    scores = [r["score"] for r in ok if r.get("score") is not None]
    if scores:
        print(f"\n=== 自检得分 ===")
        print(f"  平均 {statistics.mean(scores):.1f} | 中位 {statistics.median(scores):.1f} | "
              f"最低 {min(scores)}")
        print(f"  满分板 {sum(1 for s in scores if s==100)}/{len(scores)}")

    # 漏洞：未选中的芯片排行
    print(f"\n=== 高频缺失芯片 ===")
    miss = Counter()
    for r in ok:
        for chip, hit in r["judge"]["chip_hits"].items():
            if not hit:
                miss[chip] += 1
    for chip, n in miss.most_common(20):
        print(f"  {chip:16s} 缺失 {n} 次")

    # 漏洞：连线问题
    print(f"\n=== 连线问题分布 ===")
    uw = sum(r["judge"]["unwired"] for r in ok)
    sp = sum(r["judge"]["single_pin"] for r in ok)
    sh = sum(r["judge"]["short_pins"] for r in ok)
    print(f"  悬空元件 {uw} | 单引脚网络 {sp} | 跨网短路 {sh}")
    ng = [r for r in ok if not r["judge"]["wire_ok"]]
    for r in ng[:15]:
        print(f"  {r['id']} {r['name'][:24]:24s} score={r.get('score')} "
              f"power={r.get('power_ok')} uw={r['judge']['unwired']} sp={r['judge']['single_pin']}")

    # 降级统计
    print(f"\n=== 生成模式 ===")
    for m, n in Counter(r.get("mode", "") for r in ok).most_common():
        print(f"  {m:32s} {n}")

    # 功能缺失
    print(f"\n=== 高频缺失功能 ===")
    fm = Counter()
    for r in ok:
        for feat, hit in r["judge"]["feat_hits"].items():
            if not hit:
                fm[feat] += 1
    for feat, n in fm.most_common(15):
        print(f"  {feat:14s} 缺失 {n} 次")


if __name__ == "__main__":
    main()
