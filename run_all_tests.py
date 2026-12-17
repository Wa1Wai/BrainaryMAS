"""run_all_tests.py — 分层测试报告

为什么重写：旧版本调用了 ``main.py --experiment`` / ``--experiment3``，但 main.py
并没有这两个参数，调用会落到交互模式；报告里的"测试数"也把 pytest 用例、脚本式
断言和入口检查混在一起，无法核对。

现在按对象分层统计，各层口径互不混淆：

  1. pytest 用例      —— ``python -m pytest`` 实际收集并执行的 test_ 函数数量
  2. 脚本式检查项    —— tests/test_api_server.py、tests/test_one_click.py
                         自定义框架里的断言数量（不是 pytest 用例）
  3. 入口检查        —— main.py --auto 等演示入口能否正常退出
  4. 记忆探针评估    —— 确定性指标（recall@3 / 隔离率 / 持久化），不调用 LLM

用法：
  python run_all_tests.py           # 全量
  python run_all_tests.py --quick   # 只跑 pytest 与探针评估
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable


def _run(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def _pytest_layer() -> dict:
    proc = _run([PY, "-m", "pytest", "-q"])
    tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    passed = int(m.group(1)) if (m := re.search(r"(\d+) passed", tail)) else 0
    failed = int(m.group(1)) if (m := re.search(r"(\d+) failed", tail)) else 0
    return {"name": "pytest 用例", "passed": passed, "failed": failed,
            "total": passed + failed, "ok": proc.returncode == 0, "tail": tail}


def _script_layer(script: str, label: str) -> dict:
    try:
        proc = _run([PY, script], timeout=900)
        out = proc.stdout
    except subprocess.TimeoutExpired:
        return {"name": label, "passed": 0, "failed": 0, "total": 0,
                "ok": False, "tail": "超时"}

    passed = int(m.group(1)) if (m := re.search(r"通过 \(Passed\):\s*(\d+)", out)) else 0
    failed = int(m.group(1)) if (m := re.search(r"失败 \(Failed\):\s*(\d+)", out)) else 0
    return {"name": label, "passed": passed, "failed": failed,
            "total": passed + failed, "ok": failed == 0 and passed > 0,
            "tail": f"{passed}/{passed + failed}"}


def _entry_layer() -> dict:
    proc = _run([PY, "main.py", "--auto"], timeout=600)
    return {"name": "入口检查 main.py --auto", "passed": int(proc.returncode == 0),
            "failed": int(proc.returncode != 0), "total": 1,
            "ok": proc.returncode == 0, "tail": f"returncode={proc.returncode}"}


def _probe_layer() -> dict:
    proc = _run([PY, "-m", "experiments.eval_memory_probes", "--json-only"])
    report_path = ROOT / "experiments" / "output" / "eval_memory_probes.json"
    detail = ""
    if report_path.exists():
        data = json.loads(report_path.read_text(encoding="utf-8"))
        recall = data["recall"]
        detail = (f"recall@{recall['top_k']}={recall['recall_at_k']} "
                  f"(修复前 {recall['legacy_recall_at_k']})，"
                  f"隔离率={data['isolation']['isolation_rate']}，"
                  f"重启后 recall={data['persistence']['recall_at_k_after_restart']}")
    # 探针是评估而非断言：只要能跑完并产出报告即视为通过
    return {"name": "记忆探针评估", "passed": int(proc.returncode == 0),
            "failed": int(proc.returncode != 0), "total": 1,
            "ok": proc.returncode == 0, "tail": detail}


def main() -> int:
    quick = "--quick" in sys.argv
    start = time.perf_counter()

    print("=" * 62)
    print("  BrainaryMAS 分层测试报告")
    print("=" * 62)

    layers = [_pytest_layer()]
    if not quick:
        layers.append(_script_layer("tests/test_api_server.py", "脚本式检查项 · API"))
        layers.append(_script_layer("tests/test_one_click.py", "脚本式检查项 · 一键流程"))
        layers.append(_entry_layer())
    layers.append(_probe_layer())

    print()
    for layer in layers:
        status = "PASS" if layer["ok"] else "FAIL"
        print(f"  [{status}] {layer['name']}: "
              f"{layer['passed']}/{layer['total']} 通过"
              f"（失败 {layer['failed']}）  {layer['tail']}")

    all_ok = all(layer["ok"] for layer in layers)
    elapsed = time.perf_counter() - start
    print()
    print(f"  总耗时: {elapsed:.1f}s    结论: {'全部通过' if all_ok else '存在失败项'}")
    print()
    print("  口径说明：pytest 用例数与脚本式检查项数是两类不同对象，不应相加后")
    print("  统称为“测试数”；探针评估是指标而非断言。")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
