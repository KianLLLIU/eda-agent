# -*- coding: utf-8 -*-
"""高难度绘板压测执行器

并发调用 /api/design，采集每块板的：
  - 生成耗时、生成模式（是否降级）
  - 元件选取：design.components 里的型号
  - 连线正确性：selfcheck 的 error/warning、通电模拟、ERC/DRC
  - 功能实现：expect_features 是否在元件/网络/讲解文档中出现

结果逐块落盘 JSONL，中断可续跑。
"""
import concurrent.futures
import json
import os
import re
import sys
import time
import traceback

import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stress_cases import CASES
CASES_BY_MODULE = {"stress_cases": CASES}

BASE = "http://127.0.0.1:8123"
RESULT = r"E:\工作空间\eda-agent\tests\stress_results.jsonl"
MAX_WORKERS = 4
TIMEOUT = 900  # v2.9.2：服务端超时重试链变长（280s×2 + 自纠），客户端等足


def already_done():
    done = set()
    if os.path.isfile(RESULT):
        with open(RESULT, encoding="utf-8") as f:
            for line in f:
                try:
                    done.add(json.loads(line)["id"])
                except Exception:
                    pass
    return done


def judge(case, result):
    """按用例期望判定三项正确率。"""
    design = result.get("design") or {}
    comps = design.get("components") or []
    nets = design.get("nets") or []
    selfcheck = result.get("selfcheck") or {}
    explain = result.get("explain_md") or ""

    comp_text = " ".join(
        str(c.get(k, "")) for c in comps for k in ("ref", "value", "symbol", "lib")
    ).upper()
    net_names = " ".join(str(n.get("name", "")) for n in nets).upper()
    all_text = comp_text + " " + net_names + " " + explain.upper()

    # 1) 芯片选取：期望芯片名出现在元件文本里（去掉空格、大写比对）
    norm_comp = re.sub(r"[^A-Z0-9]", "", comp_text)
    chip_hits = {}
    for chip in case["expect_chips"]:
        key = re.sub(r"[^A-Z0-9]", "", chip.upper())
        chip_hits[chip] = key in norm_comp
    chip_ok = sum(chip_hits.values())
    chip_total = len(chip_hits)

    # 2) 网络存在（电源网络允许 VCC_5V / +5V / 5V_OUT 等命名变体：
    #    纯数字网络名取 token 精确匹配，带字母的还是包含匹配）
    # 二轮口径补充：FIVE_VOLT / THREE_VOLT 等 spelled-out 电压名等价于 5V / 3V
    # 三轮口径补充：MOTOR_A / MOTOR_B 等全称等价于 M1 / M2（W02 电机输出命名）
    spelled = (net_names.replace("FIVE", "5V").replace("TWELVE", "12V")
               .replace("THREE", "3V").replace("VOLT", "V"))
    spelled = re.sub(r"MOTOR_?([A-Z])", lambda m: "M" + str(ord(m.group(1)) - 64), spelled)
    norm_nets = re.sub(r"[^A-Z0-9]", " ", spelled).split()
    net_hits = {}
    for net in case["expect_nets"]:
        key = re.sub(r"[^A-Z0-9]", "", net.upper())
        if key.isdigit():
            # 5V / 3V3 / 12V 这类：匹配 token 中含该数字串的网络名
            net_hits[net] = any(key in t for t in norm_nets)
        else:
            net_hits[net] = any(key in t or t in key for t in norm_nets if t)
    net_ok = sum(net_hits.values())

    # 3) 功能实现：特征词在元件/网络/讲解文档中出现
    feat_hits = {}
    for feat in case["expect_features"]:
        feat_hits[feat] = feat.upper() in all_text or feat in all_text
    feat_ok = sum(feat_hits.values())

    # 4) 连线正确性：0 error + 通电 ok + ERC/DRC 0 error
    power = selfcheck.get("power_on") or {}
    kicad = selfcheck.get("kicad") or {}
    erc_err = (kicad.get("erc") or {}).get("errors")
    drc_err = (kicad.get("drc") or {}).get("errors")
    wire_ok = (
        selfcheck.get("error_count", 99) == 0
        and bool(power.get("ok"))
        and (erc_err in (0, None))
        and (drc_err in (0, None))
    )

    # 5) 悬空/单引脚网络统计（连线质量细分）
    issues = selfcheck.get("issues") or []
    unwired = sum(1 for i in issues if i.get("code") == "UNWIRED_COMPONENT")
    single_pin = sum(1 for i in issues if i.get("code") == "SINGLE_PIN_NET")
    short_pins = sum(1 for i in issues if i.get("code") == "PIN_IN_TWO_NETS")

    return {
        "chip_hits": chip_hits, "chip_ok": chip_ok, "chip_total": chip_total,
        "net_hits": net_hits, "net_ok": net_ok, "net_total": len(net_hits),
        "feat_hits": feat_hits, "feat_ok": feat_ok, "feat_total": len(feat_hits),
        "wire_ok": wire_ok,
        "unwired": unwired, "single_pin": single_pin, "short_pins": short_pins,
    }


def run_one(case):
    t0 = time.time()
    rec = {
        "id": case["id"], "category": case["category"], "name": case["name"],
        "requirement": case["requirement"], "expect_chips": case["expect_chips"],
        "expect_nets": case["expect_nets"], "expect_features": case["expect_features"],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            resp = client.post(
                BASE + "/api/design",
                json={"requirement": case["requirement"],
                      "difficulty": "advanced", "use_llm": True},
            )
        rec["http_status"] = resp.status_code
        if resp.status_code != 200:
            rec["error"] = resp.text[:400]
            rec["elapsed"] = round(time.time() - t0, 1)
            return rec
        d = resp.json()
        rec["elapsed"] = round(time.time() - t0, 1)
        rec["mode"] = d.get("mode", "")
        design = d.get("design") or {}
        sc = d.get("selfcheck") or {}
        rec["components_count"] = len(design.get("components", []))
        rec["nets_count"] = len(design.get("nets", []))
        rec["refs"] = [c.get("ref") for c in design.get("components", [])]
        rec["values"] = [c.get("value") for c in design.get("components", [])]
        rec["score"] = sc.get("score")
        rec["error_count"] = sc.get("error_count")
        rec["warning_count"] = sc.get("warning_count")
        rec["power_ok"] = (sc.get("power_on") or {}).get("ok")
        rec["power_reached"] = (sc.get("power_on") or {}).get("components_reached")
        rec["power_total"] = (sc.get("power_on") or {}).get("components_total")
        rec["kicad"] = sc.get("kicad")
        rec["fixes"] = sc.get("fixes")
        rec["judge"] = judge(case, d)
        # 讲解文档大小（功能实现的文本证据）
        rec["explain_len"] = len(d.get("explain_md") or "")
    except Exception as e:
        rec["error"] = repr(e)[:400]
        rec["trace"] = traceback.format_exc()[-600:]
        rec["elapsed"] = round(time.time() - t0, 1)
    return rec


def main():
    """支持 --ids X04,H02 与 --out <jsonl> 做定点复测。"""
    global RESULT, MAX_WORKERS, CASES
    argv = sys.argv[1:]
    selected = None
    if "--out" in argv:
        RESULT = argv[argv.index("--out") + 1]
    if "--workers" in argv:
        MAX_WORKERS = max(1, int(argv[argv.index("--workers") + 1]))
    if "--cases" in argv:
        mod = argv[argv.index("--cases") + 1]
        if mod not in CASES_BY_MODULE:
            CASES_BY_MODULE[mod] = __import__(mod).CASES
        CASES = CASES_BY_MODULE[mod]
    if "--ids" in argv:
        selected = {x.strip() for x in argv[argv.index("--ids") + 1].split(",") if x.strip()}
    done = set() if selected else already_done()
    todo = [c for c in CASES
            if (selected is None or c["id"] in selected) and c["id"] not in done]
    print(f"total={len(CASES)} done={len(done)} todo={len(todo)}", flush=True)
    if not todo:
        return

    with open(RESULT, "a", encoding="utf-8") as f:
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
            futs = {ex.submit(run_one, c): c for c in todo}
            for i, fut in enumerate(concurrent.futures.as_completed(futs), 1):
                case = futs[fut]
                try:
                    rec = fut.result()
                except Exception as e:
                    rec = {"id": case["id"], "error": repr(e),
                           "elapsed": 0, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                j = rec.get("judge") or {}
                print(
                    f"[{i}/{len(todo)}] {rec['id']} {case['name'][:22]:22s} "
                    f"{rec.get('elapsed', 0):6.1f}s "
                    f"mode={rec.get('mode','ERR'):20s} "
                    f"score={rec.get('score')} "
                    f"chip={j.get('chip_ok',0)}/{j.get('chip_total',0)} "
                    f"wire={'OK' if j.get('wire_ok') else 'NG'} "
                    f"{rec.get('error','')[:40]}",
                    flush=True,
                )


if __name__ == "__main__":
    main()
