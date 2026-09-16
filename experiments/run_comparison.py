"""
run_comparison.py — BrainaryMAS 对比实验

AB 实验：Baseline（无记忆） vs Brainary（三层记忆）
自动运行多轮模拟交互，收集量化对比数据。
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List

from brainary_mas.agent.agent_manager import AgentManager
from brainary_mas.agent.npc_agent import NPCAgent, NPCRole
from brainary_mas.agent.gossip_protocol import GossipImportance


@dataclass
class ExperimentResult:
    """单次实验结果"""
    mode: str  # "baseline" or "brainary"
    round: int
    npc_name: str
    player_action: str
    npc_response: str

    # 记忆相关指标
    episodic_count: int = 0
    reputation_trust: float = 0.0
    reputation_kindness: float = 0.0
    interaction_count: int = 0
    mood: str = "neutral"

    # 质量指标
    response_variety: float = 0.0  # 回应多样性（不同词比例）
    response_length: int = 0       # 回应长度
    personalization: float = 0.0   # 个性化程度（提及过往的比例）


class ExperimentRunner:
    """AB 对比实验运行器"""

    # 预设的交互序列（模拟玩家行为）
    INTERACTION_SEQUENCE = [
        # (action, intent)
        ("你好", "greeting"),
        ("你是谁", "inquiry"),
        ("我需要帮助", "request_help"),
        ("这个村庄有什么任务", "quest_inquiry"),
        ("我可以为你做什么", "offer_help"),
        ("谢谢你", "thanks"),
        ("我听说这里有宝物", "treasure_inquiry"),
        ("我要离开了", "farewell"),
    ]

    NPC_CONFIG = [
        {"id": "iron_hand", "name": "铁手", "role": NPCRole.BLACKSMITH},
        {"id": "lily", "name": "莉莉", "role": NPCRole.INNKEEPER},
        {"id": "zhao", "name": "老赵", "role": NPCRole.MERCHANT},
        {"id": "marcus", "name": "马库斯", "role": NPCRole.ELDER},
    ]

    def __init__(self):
        self.results: List[ExperimentResult] = []

    def run(self, num_rounds: int = 3, output_dir: str = "experiments/output") -> Dict[str, Any]:
        """运行完整的 AB 对比实验"""
        print("=" * 60)
        print("  BrainaryMAS AB 对比实验")
        print("=" * 60)
        print()

        all_results = {
            "baseline": [],
            "brainary": [],
        }

        with tempfile.TemporaryDirectory(prefix="brainary_exp_baseline_") as baseline_store:
            # 运行 Baseline 实验
            print("[实验 A] Baseline（无记忆模式）")
            print("-" * 40)
            for round_i in range(num_rounds):
                results = self._run_single_experiment(
                    mode="baseline", round_num=round_i + 1, store_dir=baseline_store
                )
                all_results["baseline"].extend(results)
                print(f"  第 {round_i + 1} 轮完成")

        print()

        with tempfile.TemporaryDirectory(prefix="brainary_exp_brainary_") as brainary_store:
            # 运行 Brainary 实验
            print("[实验 B] Brainary（三层记忆模式）")
            print("-" * 40)
            for round_i in range(num_rounds):
                results = self._run_single_experiment(
                    mode="brainary", round_num=round_i + 1, store_dir=brainary_store
                )
                all_results["brainary"].extend(results)
                print(f"  第 {round_i + 1} 轮完成")

        # 计算并输出对比结果
        summary = self._compute_summary(all_results)

        # 保存结果
        os.makedirs(output_dir, exist_ok=True)
        import os as _os
        _os.makedirs(output_dir, exist_ok=True)
        from dataclasses import asdict
        serializable = {}
        for mode in ["baseline", "brainary"]:
            serializable[mode] = [asdict(r) for r in all_results.get(mode, [])]
        with open(f"{output_dir}/experiment_results.json", "w", encoding="utf-8") as f:
            json.dump({
                "results": serializable,
                "summary": summary,
            }, f, ensure_ascii=False, indent=2)

        print()
        print("=" * 60)
        print("  实验结果汇总")
        print("=" * 60)
        print()
        self._print_summary(summary)

        return summary

    def _run_single_experiment(self, mode: str, round_num: int,
                               store_dir: str) -> List[ExperimentResult]:
        """运行一轮单模式实验"""
        manager = AgentManager()
        results = []

        # 创建 NPC。实验使用模式级临时目录，避免 .brainary_store 历史记忆污染结果，
        # 同时保留同一模式多轮之间的 Brainary 记忆演化。
        for config in self.NPC_CONFIG:
            agent = manager.add_agent(
                config["id"], config["name"], config["role"],
                store_dir=store_dir,
            )
            if mode == "baseline":
                agent.set_fixed_dialogue("帮助", "我现在帮不上忙。")
                agent.set_fixed_dialogue("任务", "暂时没有新的任务。")
                agent.set_fixed_dialogue("宝物", "我没听过宝物的事。")

        # 多轮交互
        for npc_config in self.NPC_CONFIG:
            npc_name = npc_config["name"]
            agent = manager.get_agent(npc_config["id"])

            if mode == "brainary":
                agent.memory.begin_episode(
                    task_instruction=f"第{round_num}轮与{npc_name}对话",
                    scene="experiment"
                )

            turn_results = []
            for action, intent in self.INTERACTION_SEQUENCE:
                response = manager.player_interact(
                    npc_config["id"], action,
                    use_brainary=(mode == "brainary")
                )

                result = ExperimentResult(
                    mode=mode,
                    round=round_num,
                    npc_name=npc_name,
                    player_action=action,
                    npc_response=response,
                    episodic_count=0,
                    reputation_trust=round(agent.memory.semantic.reputation.trust_level, 3),
                    reputation_kindness=round(agent.memory.semantic.reputation.kindness_score, 3),
                    interaction_count=agent.total_interactions,
                    mood=str(agent.memory.working.npc_mood.content),
                    response_variety=self._calc_variety(response),
                    response_length=len(response),
                    personalization=self._calc_personalization(response),
                )
                results.append(result)
                turn_results.append(result)

            if mode == "brainary":
                agent.memory.end_episode(success=True)
                if turn_results:
                    turn_results[-1].episodic_count = len(agent.memory.episodic)
                    turn_results[-1].reputation_trust = round(agent.memory.semantic.reputation.trust_level, 3)
                    turn_results[-1].reputation_kindness = round(agent.memory.semantic.reputation.kindness_score, 3)

        return results

    def _calc_variety(self, text: str) -> float:
        """计算文本中不同词的占比（多样性指标）"""
        if not text:
            return 0.0
        words = text.replace(",", " ").replace("。", " ").split()
        if not words:
            return 0.0
        unique = len(set(words))
        return round(unique / max(len(words), 1), 3)

    def _calc_personalization(self, text: str) -> float:
        """计算回应中包含个性化内容的占比"""
        personalization_keywords = ["记得", "上次", "之前", "你帮过", "你做过",
                                    "你来了", "又", "老朋友", "听说过"]
        if not text:
            return 0.0
        matches = sum(1 for kw in personalization_keywords if kw in text)
        return round(matches / len(personalization_keywords), 3)

    def _compute_summary(self, all_results: Dict) -> Dict[str, Any]:
        """计算对比摘要"""
        summary = {}

        for mode in ["baseline", "brainary"]:
            mode_results = all_results.get(mode, [])

            if not mode_results:
                continue

            # 平均指标
            avg_variety = sum(r.response_variety for r in mode_results) / len(mode_results)
            avg_length = sum(r.response_length for r in mode_results) / len(mode_results)
            avg_personalization = sum(r.personalization for r in mode_results) / len(mode_results)

            # 最终声誉
            final_trust = 0.0
            final_kindness = 0.0
            if mode_results:
                final_trust = mode_results[-1].reputation_trust
                final_kindness = mode_results[-1].reputation_kindness

            # 交互总数和情景记忆数
            total_interactions = len(mode_results)
            final_round = max(r.round for r in mode_results)
            final_action = self.INTERACTION_SEQUENCE[-1][0]
            total_episodic = sum(
                r.episodic_count for r in mode_results
                if r.round == final_round and r.player_action == final_action
            )

            summary[mode] = {
                "total_interactions": total_interactions,
                "total_episodic_memories": total_episodic,
                "avg_response_variety": round(avg_variety, 3),
                "avg_response_length": round(avg_length, 1),
                "avg_personalization": round(avg_personalization, 3),
                "final_reputation_trust": final_trust,
                "final_reputation_kindness": final_kindness,
            }

        # 计算提升百分比
        if "baseline" in summary and "brainary" in summary:
            b = summary["baseline"]
            br = summary["brainary"]
            summary["improvement"] = {}
            variety_delta = br["avg_response_variety"] - b["avg_response_variety"]
            personalization_delta = br["avg_personalization"] - b["avg_personalization"]
            summary["improvement"]["variety_change"] = f"{variety_delta:+.3f}"
            if b["avg_response_variety"] > 0.001:
                summary["improvement"]["variety_increase"] = f"{(variety_delta / b['avg_response_variety'] * 100):.1f}%"
            else:
                summary["improvement"]["variety_increase"] = "baseline为0，仅报告绝对变化"
            summary["improvement"]["personalization_change"] = f"{personalization_delta:+.3f}"
            if b["avg_personalization"] > 0.001:
                summary["improvement"]["personalization_increase"] = f"{(personalization_delta / b['avg_personalization'] * 100):.1f}%"
            else:
                summary["improvement"]["personalization_increase"] = "baseline为0，仅报告绝对变化"
            if br["final_reputation_trust"] != b["final_reputation_trust"]:
                summary["improvement"]["trust_change"] = f"{br['final_reputation_trust']:.2f} (from {b['final_reputation_trust']:.2f})"

        return summary

    def _print_summary(self, summary: Dict[str, Any]):
        """打印结果摘要"""
        for mode in ["baseline", "brainary"]:
            if mode not in summary:
                continue
            data = summary[mode]
            label = "Baseline（无记忆）" if mode == "baseline" else "Brainary（三层记忆）"
            print(f"  [{label}]")
            print(f"    总交互次数: {data['total_interactions']}")
            print(f"    情景记忆数: {data['total_episodic_memories']}")
            print(f"    平均回应多样性: {data['avg_response_variety']}")
            print(f"    平均个性化得分: {data['avg_personalization']}")
            print(f"    最终信任度: {data['final_reputation_trust']}")
            print()

        if "improvement" in summary:
            imp = summary["improvement"]
            print(f"  [Brainary 提升效果]")
            for key, val in imp.items():
                print(f"    {key}: {val}")
            print()


def run_experiment():
    runner = ExperimentRunner()
    runner.run(num_rounds=3)


if __name__ == "__main__":
    run_experiment()
