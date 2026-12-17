"""
run_comparison.py — 端到端记忆对照实验（Baseline vs Brainary）

为什么重写
----------
旧版本的三个指标都无法支撑结论：

* "回应多样性"按空格分词（``text.split()``），中文几乎没有空格，整句被当成一个
  词，多样性恒接近 1.0；
* "个性化"只是固定关键词（"记得""上次"…）的命中率；
* Baseline 还额外用 ``set_fixed_dialogue`` 削弱，对照不公平。

现在的设计
----------
唯一差别是**是否启用三层记忆**（``GameScenario.switch_mode``）：

* Baseline：走 ``respond_baseline``，不做记忆检索；
* Brainary：走 ``respond_brainary``，检索三层记忆后生成回复。

指标换成可验证的三项：

* **跨会话事实召回率**：会话 A 告知事实 → 结束会话 → 会话 B 用自然语言提问，
  检查 NPC 回复中是否包含该事实；
* **情景记忆条数**：实验结束时该 NPC 持久化的 episode 数；
* **平均响应延迟**：提问那一轮的耗时（ms）。

默认关闭 LLM（确定性策略，结果可复现）；加 ``--llm`` 改用真实模型生成回复。

用法：
  python -m experiments.run_comparison           # 确定性模式
  python -m experiments.run_comparison --llm     # 启用 Ollama
  python main.py --experiment                    # 同上（默认确定性）
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

from brainary_mas.demo.scenario import GameScenario


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_PATH = PROJECT_ROOT / "experiments" / "output" / "experiment_results.json"

# (告知的事实, 提问句, 期望出现在回复中的关键词)
# 刻意避开任务、交易、商店类关键词，避免任务线或商店逻辑干扰记忆评估。
FACT_PROBES: List[Tuple[str, str, str]] = [
    ("我叫阿泽，来自北境雪原。", "你还记得我叫什么名字吗", "阿泽"),
    ("我的生日是霜月十七。", "我的生日是哪一天", "霜月十七"),
    ("我养过一只叫灰风的小狗。", "我养过什么宠物", "灰风"),
    ("我妹妹在河对岸的磨坊工作。", "我妹妹在哪里工作", "磨坊"),
    ("我最喜欢在傍晚去河边散步。", "我平时喜欢做什么", "河边"),
    ("我随身带着一枚旧铜币。", "我身上带着什么东西", "铜币"),
]

NPC_ROTATION = ["莉莉", "老赵", "铁手", "马库斯"]


def _find_agent(scenario: GameScenario, npc_name: str):
    for agent in scenario.manager.get_all_agents():
        if agent.name == npc_name:
            return agent
    raise LookupError(f"找不到 NPC：{npc_name}")


def _run_mode(mode: str, use_llm: bool) -> Dict[str, Any]:
    """在指定模式下跑完所有探针，返回该模式的指标。

    每个探针使用独立的临时记忆目录：复用同一个 scenario 会让前一个探针的会话
    进入后一个探针的检索范围，出现"问 A 却召回 B"的交叉污染。
    """
    records: List[Dict[str, Any]] = []
    latencies: List[float] = []

    for index, (fact, question, keyword) in enumerate(FACT_PROBES):
        npc_name = NPC_ROTATION[index % len(NPC_ROTATION)]

        with tempfile.TemporaryDirectory(prefix=f"brainary_cmp_{mode}_{index}_") as store_dir:
            scenario = GameScenario(store_dir=store_dir, use_llm=use_llm,
                                    sharing_mode="abstract")
            scenario.switch_mode(mode)

            # 会话 A：告知事实，然后结束会话（触发 episode 持久化）
            scenario.talk_to(npc_name, fact)
            scenario.end_conversation(npc_name)

            # 会话 B：新会话中提问，只能依靠检索到的长期记忆回答
            start = time.perf_counter()
            result = scenario.talk_to(npc_name, question)
            elapsed_ms = (time.perf_counter() - start) * 1000
            latencies.append(elapsed_ms)

            reply = result.get("reply", "") if isinstance(result, dict) else str(result)
            agent = _find_agent(scenario, npc_name)
            records.append({
                "npc": npc_name,
                "fact": fact,
                "question": question,
                "keyword": keyword,
                "reply": reply,
                "hit": keyword in reply,
                "latency_ms": round(elapsed_ms, 2),
                "episodic_count": len(agent.memory.episodic),
            })

    hits = sum(1 for r in records if r["hit"])
    total = len(records)
    return {
        "mode": mode,
        "probes": total,
        "hits": hits,
        "fact_recall": round(hits / total, 3) if total else 0.0,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "max_latency_ms": round(max(latencies), 2) if latencies else 0.0,
        "episodic_count_total": sum(r["episodic_count"] for r in records),
        "records": records,
    }


def _print(mode_result: Dict[str, Any]) -> None:
    label = "Baseline（无记忆）" if mode_result["mode"] == "baseline" else "Brainary（三层记忆）"
    print(f"  [{label}]")
    print(f"    跨会话事实召回: {mode_result['fact_recall']} "
          f"({mode_result['hits']}/{mode_result['probes']})")
    print(f"    平均响应延迟: {mode_result['avg_latency_ms']} ms"
          f"（最大 {mode_result['max_latency_ms']} ms）")
    print(f"    情景记忆总数: {mode_result['episodic_count_total']}")
    missed = [r for r in mode_result["records"] if not r["hit"]]
    if missed:
        print("    未命中:")
        for r in missed:
            print(f"      - [{r['npc']}] {r['question']}（关键词: {r['keyword']}）")
            print(f"        回复: {r['reply'][:60]}")
    print()


def run_experiment(use_llm: bool = False) -> Dict[str, Any]:
    """运行对照实验，写出 JSON 并打印摘要。"""
    print("=" * 62)
    print("  BrainaryMAS 端到端记忆对照实验")
    print("=" * 62)
    print(f"  探针数: {len(FACT_PROBES)}    LLM: {'开启' if use_llm else '关闭（确定性，可复现）'}")
    print("  唯一差别: 是否启用三层记忆（switch_mode）")
    print()

    baseline = _run_mode("baseline", use_llm)
    brainary = _run_mode("brainary", use_llm)

    _print(baseline)
    _print(brainary)

    comparison = {
        "fact_recall_delta": round(brainary["fact_recall"] - baseline["fact_recall"], 3),
        "latency_delta_ms": round(brainary["avg_latency_ms"] - baseline["avg_latency_ms"], 2),
    }

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "llm_used": use_llm,
        "note": "唯一变量是是否启用三层记忆；指标为跨会话事实召回、情景记忆条数与响应延迟。",
        "probes": len(FACT_PROBES),
        "baseline": baseline,
        "brainary": brainary,
        "comparison": comparison,
    }

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("  [对比]")
    print(f"    事实召回提升: {comparison['fact_recall_delta']:+.3f}")
    print(f"    延迟变化: {comparison['latency_delta_ms']:+.2f} ms")
    print()
    print(f"结果已写入: {OUTPUT_PATH}")
    return report


if __name__ == "__main__":
    run_experiment(use_llm="--llm" in sys.argv)
