# -*- coding: utf-8 -*-
"""CI 冒烟测试：不依赖真实 LLM，验证离线模板、评分与任务队列主链路。

运行：
    python tests/ci_smoke.py
退出码非 0 表示冒烟失败，可直接作为 GitHub Actions 门禁。
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from backend.jobs import job_manager  # noqa: E402
from backend.main import app  # noqa: E402


def check(name, cond, detail=""):
    if cond:
        print(f"[PASS] {name}")
        return True
    print(f"[FAIL] {name} {detail}")
    return False


def main() -> int:
    client = TestClient(app)
    ok = True

    health = client.get("/api/health")
    ok &= check("health", health.status_code == 200 and "version" in health.json(),
                str(health.status_code))

    templates = client.get("/api/templates")
    items = templates.json().get("templates", []) if templates.status_code == 200 else []
    ok &= check("templates", bool(items), f"status={templates.status_code}")
    if not items:
        return 1

    first_id = items[0]["id"]
    built = client.post("/api/template", json={
        "template_id": first_id, "style": "classic", "difficulty": "intermediate",
    })
    result = built.json().get("result", {}) if built.status_code == 200 else {}
    design = result.get("design", {})
    ok &= check("template_build", built.status_code == 200 and bool(design.get("components")),
                f"status={built.status_code}")
    ok &= check("svg", bool(result.get("svg")), "empty svg")
    evaluation = result.get("evaluation", {})
    ok &= check("evaluation", float(evaluation.get("total", 0)) > 0,
                str(evaluation.get("total")))

    scored = client.post("/api/score", json={
        "design": design, "requirement": result.get("explanation", ""),
    })
    ok &= check("score_api", scored.status_code == 200 and "evaluation" in scored.json(),
                f"status={scored.status_code}")

    devices = client.get("/api/devices", params={"q": "DS18B20"})
    ok &= check("device_kb",
                devices.status_code == 200 and bool(devices.json().get("devices")),
                f"status={devices.status_code}")
    semantic = client.post("/api/knowledge/semantic", json={"query": "测温", "top_k": 3})
    ok &= check("semantic_recall",
                semantic.status_code == 200 and bool(semantic.json().get("hits")),
                f"status={semantic.status_code}")

    # 任务队列：用假处理器验证提交/查询/幂等，不触发真实生成
    job_manager.register_handler("design", lambda job: {"smoke": True})
    submitted = client.post("/api/jobs/submit", json={"requirement": "CI smoke job"})
    job_id = submitted.json().get("job_id") if submitted.status_code == 200 else None
    ok &= check("job_submit", bool(job_id), f"status={submitted.status_code}")
    if job_id:
        deadline = time.time() + 10
        status = ""
        while time.time() < deadline:
            got = client.get(f"/api/jobs/{job_id}").json().get("job", {})
            status = got.get("status", "")
            if status in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(0.1)
        ok &= check("job_finish", status == "succeeded", status)
        again = client.post("/api/jobs/submit", json={"requirement": "CI smoke job"})
        ok &= check("job_idempotent",
                    again.json().get("job_id") == job_id and again.json().get("idempotent_hit"),
                    str(again.json()))

    print(json.dumps({"ok": bool(ok), "templates": len(items)}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
