"""
Experiment 3: core multi-agent orchestration demo.

The demo is deterministic by default so the generated log can be used as
course evidence: supervisor dispatch, multiple NPC agents, factual lookup,
independent memories, nearby overhearing, and delayed gossip delivery.
"""
from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path
from typing import List

from brainary_mas.agent.collaboration_kernel import CollaborationKernel
from brainary_mas.demo.scenario import GameScenario


PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = PROJECT_ROOT / "docs" / "experiment_03_run_log.md"


def _write(lines: List[str], text: str = ""):
    lines.append(text)


def _talk(lines: List[str], scenario: GameScenario, npc_name: str, player_input: str):
    response = scenario.talk_to(npc_name, player_input)
    _write(lines, f"- 玩家 -> {npc_name}: {player_input}")
    _write(lines, f"- {npc_name} -> 玩家: {response}")
    _write(lines)
    return response


def run_experiment3(log_path: Path = LOG_PATH) -> Path:
    lines: List[str] = []
    store_dir = tempfile.mkdtemp(prefix="brainary_exp3_")
    scenario = GameScenario(store_dir=store_dir, use_llm=False, sharing_mode="realistic")
    kernel = CollaborationKernel()

    _write(lines, "# 实验三运行日志：核心实现（多智能体编排）")
    _write(lines)
    _write(lines, f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    _write(lines, "- 信息共享模式：realistic（近距离旁听 + 远距离延迟传播）")
    _write(lines, "- LLM：关闭，使用确定性策略，便于复现实验结果")
    _write(lines, f"- 临时独立记忆目录：`{store_dir}`")
    _write(lines)

    _write(lines, "## 0. 协作五环节核验")
    _write(lines)
    collaboration_result = kernel.run(
        scenario,
        "修复铁匠的炉钳",
        review_callback=lambda step, output: True,
        failure_injector=lambda step, attempt: step.step_id == "quest.buy_supplies" and attempt == 1,
    )
    _write(lines, collaboration_result.report(anonymize=True))
    _write(lines)

    _write(lines, "## 1. 调度器分发任务")
    _write(lines)
    _talk(lines, scenario, "莉莉", "单人间多少钱")
    _write(lines, "说明：该轮使用事实知识层回答固定价格问题，体现工具/RAG 式事实检索能力。")
    _write(lines)

    _write(lines, "## 2. 触发近距离旁听")
    _write(lines)
    _talk(lines, scenario, "铁手", "我来帮你修复工具")
    scenario.end_conversation("铁手")
    _write(lines, "说明：铁手附近的 NPC 会立即收到事件摘要；远距离或非连接 NPC 不会立即知道。")
    _write(lines)

    _write(lines, "## 3. 相关 Agent 使用收到的事件")
    _write(lines)
    _talk(lines, scenario, "老赵", "我来买东西")
    _write(lines, "说明：老赵根据已收到的事件摘要调整交易态度，形成端到端多 Agent 协作。")
    _write(lines)

    _write(lines, "## 4. 触发远距离延迟传播")
    _write(lines)
    _talk(lines, scenario, "莉莉", "我发现一个秘密")
    _write(lines, f"- 当前待投递消息：`{scenario.manager.get_pending_gossip()}`")
    _write(lines)
    _talk(lines, scenario, "铁手", "天气怎么样")
    delivered = scenario.manager.process_pending_gossip()
    _write(lines, f"- 推进场景时间后的延迟投递：`{delivered}`")
    _write(lines)

    _write(lines, "## 5. 独立记忆自检")
    _write(lines)
    for agent in scenario.manager.get_all_agents():
        ctx = agent.memory.get_planning_context("")
        recent = ctx.get("recent_conversation", [])
        events = ctx.get("world_events", [])
        _write(lines, f"### {agent.name}")
        _write(lines, f"- 私有近期对话条数：{len(recent)}")
        _write(lines, f"- 私有情景记忆条数：{len(agent.memory.episodic)}")
        _write(lines, f"- 已接收世界事件：{events}")
        _write(lines)

    _write(lines, "## 6. 结构化消息日志摘要")
    _write(lines)
    for item in scenario.manager.get_message_log()[-12:]:
        _write(lines, f"- `{item['task_type']}` {item['from']} -> {item['to']} | {item['content']}")
    _write(lines)

    _write(lines, "## 7. 村庄状态报告")
    _write(lines)
    _write(lines, "```text")
    _write(lines, scenario.get_village_report())
    _write(lines, "```")

    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"实验三运行日志已生成: {log_path}")
    return log_path


if __name__ == "__main__":
    run_experiment3()
